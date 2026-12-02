"""P1（一覧の使い回し）の効果を、本番のモデル・ゲートウェイへ要求を投げずに測る。

ゲートウェイの _gateway_chat をそのまま（調停役・借り受け・resolve も本物）走らせ、次だけ差し替える:
  - 転送先: httpx.MockTransport（即答）
  - 起動の確認・受け入れ: 即 True
  - 一覧の元（_llama_instances など）: 1 回あたり --list-ms（実機で list_instances の中央値 19 ms を読み取りで実測）かかる 9 件
段 1 の鎖（llm_trace）の pre_total・list_n を、設定の切／入それぞれ N 要求ぶん集計して出す。
  --spaced: 要求の間で使い回しを捨てる（1 秒より間が空く通常の使い方）。無しは連打（1 秒内に続く要求も使い回す）。
使い方: cd backend && ../.venv/bin/python ../tools/llm-route-eval/measure_p1_reuse.py [--n 200] [--list-ms 19] [--spaced]"""
import argparse, asyncio, json, statistics as st, sys, time
import httpx

sys.path.insert(0, ".")
from app.models_mgmt import gateway, llm_trace, local_llm, resource_provider
from app.resources import broker as broker_module
from app.resources.broker import ResourceBroker
from app.resources.devices import fake_devices
from app.resources.schema import ResourceRequest

ap = argparse.ArgumentParser()
ap.add_argument("--n", type=int, default=200)
ap.add_argument("--list-ms", type=float, default=19.0)
ap.add_argument("--spaced", action="store_true")
args = ap.parse_args()


class Req:
    headers = {gateway.CLIENT_HEADER: "p1-measure"}
    async def json(self): return {"model": "chat", "messages": [{"role": "user", "content": "1"}], "max_tokens": 1}
    async def is_disconnected(self): return False


def rows():
    out = [{"alias": f"m{i}", "port": 8100 + i, "role": "llm", "loaded": False, "runtime": "llama.cpp"} for i in range(8)]
    return out + [{"alias": "chat", "port": 8090, "role": "llm", "loaded": True, "runtime": "llama.cpp"}]


def slow_llama():
    time.sleep(args.list_ms / 1000)
    return rows()


def setup():
    broker = ResourceBroker(fake_devices(100))
    adapter = resource_provider.LocalLlmCapacityProvider(broker.devices, broker.telemetry)
    resource_provider._provider = adapter
    broker_module.broker = broker
    gateway._authorize = lambda request: None
    gateway._record_gateway_oom = lambda *a: None
    local_llm._llama_instances = slow_llama
    local_llm._strata_instances = lambda: []
    local_llm._maya_s_instances = lambda: []
    local_llm._container_instances = lambda runtime: []
    local_llm.residency_key_for_alias = lambda alias: "llama:chat"
    adapter.resource_request = lambda alias, job_id: ResourceRequest.model_validate({
        "owner": f"llm:{alias}", "job_id": job_id, "device": "gpu0",
        "vram": {"resident_bytes": 1, "execution_peak_bytes": 1, "cold_load_peak_bytes": 1, "headroom_bytes": 0, "confidence": "measured"},
        "compute_mode": "endpoint-managed", "residency_key": "llama:chat"})

    async def ready(alias, timeout_seconds): return True
    async def admit(*a): return {"accepting": True}
    local_llm.ensure_ready = ready
    gateway._admit = admit
    real = httpx.AsyncClient
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"choices": []}))
    gateway.httpx.AsyncClient = lambda **kw: real(**{**kw, "transport": transport})


_made = []
_orig_begin = llm_trace.begin_chain
llm_trace.begin_chain = lambda: (_made.append(_orig_begin()) or _made[-1])      # gateway_chat が作る鎖を拾う


async def one():
    await gateway.gateway_chat(Req())
    return _made[-1]


def run(flag: bool):
    local_llm._reuse_enabled = lambda: flag
    local_llm.invalidate_instances()
    pre, ln, lm = [], [], []
    for _ in range(args.n):
        if args.spaced:
            local_llm.invalidate_instances()
        c = asyncio.run(one())
        pre.append(sum(v for k, v in c.stages.items() if k not in ("forward", "first_token")))
        ln.append(c.list_n); lm.append(c.list_ms)
    p95 = lambda x: sorted(x)[int(len(x) * 0.95) - 1]
    return {"flag": "入" if flag else "切", "n": args.n, "pre_total_p50_ms": round(st.median(pre), 1), "pre_total_p95_ms": round(p95(pre), 1),
            "list_n_p50": st.median(ln), "list_n_mean": round(st.mean(ln), 2), "list_ms_p50": round(st.median(lm), 1)}


setup()
asyncio.run(one())      # 温め
print(json.dumps({"list_ms_each": args.list_ms, "spaced": args.spaced, "results": [run(False), run(True)]}, ensure_ascii=False, indent=1))
