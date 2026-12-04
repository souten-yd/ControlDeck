"""RunPod の「準備から片付けまで」（作成・削除・お任せ）の試験。

目的: (1) 作った物に cd- の印と記録が付き、**削除・自動削除は ControlDeck が作った物だけ**（利用者が RunPod で作った物は force_foreign が要る）
(2) 費用の守りが backend で掛かる: 見込み額が今日の残りを超えれば断る・同時の Pod の数・止まったまま N 時間の Pod は削除・Serverless の worker 最小は 0 固定
(3) 環境変数に ControlDeck・ゲートウェイ・RunPod の鍵を入れさせない
(4) お任せの判断（形・GPU・上限・片付け）: 短い推論は Serverless・30 分以上は Pod・必要 VRAM を満たす最安・在庫なしは次・上限に収まらなければ作らない・
    守る区分の資料は送り先を選ぶ段で断る・作った endpoint は推論ノードに登録され、消せば外れる
(5) 全操作が監査に残り、鍵・環境変数の値は残らない
根拠: 2026-12-04 利用者「Pod を作ったり…準備を丸々やってほしい／ユーザは RunPod の操作を一切せずに ControlDeck からいい感じに操作したい」。1 日 5 ドルの上限が最優先。
RunPod の API は模擬（httpx.MockTransport）。実際の RunPod へは呼ばない（鍵が無い・費用がかかる）。
対象: feature:ai-gateway, api:POST /api/v1/runpod/pods, file:backend/app/models_mgmt/runpod_lifecycle.py
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.addons import agent_mcp
from app.models_mgmt import node_router, nodes, runpod, runpod_lifecycle as life
from tests.conftest import CSRF_HEADERS
from tests.test_runpod import KEY, Fake

# 本物の /v2/catalog/gpus の形（2026-12-04 に本番で確認）: name・memory(GB)・pool・price.*（0＝その形では使えない）・availability（include 付き）
GPUS = [
    {"id": "GPU-24", "name": "RTX 24", "pool": "ADA_24", "memory": 24, "community": True, "secure": True, "manufacturer": "NVIDIA",
     "maxCount": {"community": 8, "secure": 8}, "price": {"secure": 0.40, "community": 0.30, "serverless": 0.50}, "availability": "LOW",
     "cudaVersions": [{"available": True, "version": "12.8"}]},
    {"id": "GPU-CHEAP-GONE", "name": "RTX Gone", "pool": "X", "memory": 24, "price": {"secure": 0.10, "community": 0.10, "serverless": 0.10}, "availability": "NONE"},
    {"id": "GPU-48", "name": "A 48", "pool": "AMPERE_48", "memory": 48, "price": {"secure": 0.80, "community": 0.60, "serverless": 0.90}, "availability": "HIGH"},
    {"id": "GPU-80", "name": "H 80", "pool": "HOPPER_80", "memory": 80, "price": {"secure": 2.0, "community": 1.5, "serverless": 2.5}, "availability": "MEDIUM"},
    {"id": "GPU-POD-ONLY", "name": "Pod only", "pool": "P", "memory": 24, "price": {"secure": 0.45, "community": 0.0, "serverless": 0}, "availability": "HIGH"},
]


class LifeFake(Fake):
    def __init__(self):
        super().__init__()
        self.posts: list[tuple[str, dict]] = []
        self.deleted: list[str] = []
        self.patched: list[tuple[str, dict]] = []
        self.eps = [{"id": "ep1", "name": "vllm", "workers": {"min": 0, "max": 2}, "env": {"MODEL_NAME": "org/public-model"}}]
        self.fail_gpu: set[str] = set()
        self.pod_status_after_create = "RUNNING"
        self.seq = 0
        self.pod_keys: dict[str, str] = {}
        self.proxy_ready = True            # Pod の vLLM が /v1/models に答えるか
        self.proxy_calls: list[tuple[str, str, str]] = []     # (host, path, authorization)

    def pod_key_of(self, pod_id: str) -> str:
        """作成の本文の cmd に付いた --api-key（Pod ごとの鍵）。"""
        return self.pod_keys.get(pod_id, "")

    def handler(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if request.url.host.endswith(".proxy.runpod.net"):
            # Pod の中継（vLLM）。RunPod の管理用の鍵ではなく、Pod ごとの鍵だけを受け付ける
            auth = request.headers.get("authorization", "")
            self.proxy_calls.append((request.url.host, path, auth))
            pod_id = request.url.host.split(".")[0].rsplit("-", 1)[0]
            if not self.proxy_ready:
                return httpx.Response(503, json={})
            if auth != f"Bearer {self.pod_key_of(pod_id)}" or not auth.endswith(self.pod_key_of(pod_id)) or not self.pod_key_of(pod_id):
                return httpx.Response(401, json={})
            if path == "/v1/models":
                return httpx.Response(200, json={"data": [{"id": "org/small-8b"}]})
            if path == "/v1/chat/completions":
                return httpx.Response(200, json={"choices": [{"message": {"content": "from-pod"}}]})
            return httpx.Response(404, json={})
        if request.headers.get("authorization") != f"Bearer {KEY}":
            return httpx.Response(401, json={})
        body = json.loads(request.content) if request.content else {}
        if path == "/v2/catalog/gpus":
            self.calls.append((method, path))
            query = dict(request.url.params)
            if "include" in query and query.get("product") not in ("POD", "SERVERLESS", "CLUSTER"):
                return httpx.Response(400, json={"detail": "product is required with include=AVAILABILITY"})    # 本物と同じ
            return httpx.Response(200, json={"gpus": GPUS})
        if path == "/v2/serverless" and method == "GET":
            return httpx.Response(200, json={"endpoints": self.eps})
        if path == "/v2/serverless" and method == "POST":
            self.posts.append((path, body))
            if body["gpu"]["pools"][0] in {g["pool"] for g in GPUS if g["id"] in self.fail_gpu}:
                return httpx.Response(409, json={})
            self.seq += 1
            eid = f"epnew{self.seq}"
            self.eps.append({"id": eid, "name": body["name"], "workers": body["workers"], "env": body["env"]})
            return httpx.Response(200, json={"id": eid})
        if path.startswith("/v2/serverless/") and method in ("DELETE", "PATCH"):
            eid = path.split("/")[3]
            if method == "PATCH":
                self.patched.append((eid, body))
                return httpx.Response(200, json={})
            self.deleted.append(eid)
            self.eps = [e for e in self.eps if e["id"] != eid]
            return httpx.Response(204)
        if path == "/v2/pods" and method == "POST":
            self.posts.append((path, body))
            if body.get("gpu", {}).get("id") in self.fail_gpu:
                return httpx.Response(409, json={})
            self.seq += 1
            pod = {"id": f"podnew{self.seq}", "name": body["name"], "status": self.pod_status_after_create, "cost": 0.4}
            self.pods.append(pod)
            if "--api-key" in body.get("cmd", []):
                self.pod_keys[pod["id"]] = body["cmd"][body["cmd"].index("--api-key") + 1]
            return httpx.Response(200, json=pod)
        if path.startswith("/v2/pods/") and method == "DELETE":
            pid = path.split("/")[3]
            self.deleted.append(pid)
            self.pods = [p for p in self.pods if p["id"] != pid]
            return httpx.Response(204)
        if path == "/v2/templates" and method == "POST":
            self.posts.append((path, body))
            return httpx.Response(200, json={"id": "tpl1"})
        if path == "/v2/network-volumes" and method == "POST":
            self.posts.append((path, body))
            return httpx.Response(200, json={"id": "vol1"})
        if path.startswith(("/v2/templates/", "/v2/network-volumes/")) and method == "DELETE":
            self.deleted.append(path.split("/")[3])
            return httpx.Response(204)
        return super().handler(request)


@pytest.fixture()
def lf():
    fake = LifeFake()
    runpod.reset()
    life.reset()
    nodes.reset()
    node_router.reset()
    for n in nodes.list_nodes():
        nodes.delete(n["id"])
    runpod._path().unlink(missing_ok=True)  # noqa: SLF001
    runpod._transport = httpx.MockTransport(fake.handler)  # noqa: SLF001
    runpod.update_settings(api_key_value=KEY, daily_limit_usd=5.0, max_pods=5)

    async def no_wait(_s):
        return None

    life._sleep = no_wait  # noqa: SLF001
    yield fake
    life._sleep = asyncio.sleep  # noqa: SLF001
    runpod._path().unlink(missing_ok=True)  # noqa: SLF001
    for n in nodes.list_nodes():
        nodes.delete(n["id"])
    runpod.reset()
    life.reset()
    nodes.reset()
    node_router.reset()


def run(coro):
    return asyncio.run(coro)


def pod(**kw):
    return run(life.create_pod(name=kw.pop("name", "job"), image="vllm/vllm-openai:latest", **kw))


# ---- 単価の一覧 ----

def test_gpu_catalog_lists_price_vram_sorted_cheapest_first(lf):
    gpus = run(life.gpu_catalog())
    assert [g["id"] for g in gpus][0] == "GPU-CHEAP-GONE" and gpus[0]["available"] is False
    g24 = next(g for g in gpus if g["id"] == "GPU-24")
    assert g24["vram_gb"] == 24 and g24["price_community"] == 0.30 and g24["price_serverless"] == 0.50 and g24["pool"] == "ADA_24"
    only = next(g for g in gpus if g["id"] == "GPU-POD-ONLY")
    assert only["price_community"] is None and only["price_serverless"] is None and only["price_secure"] == 0.45   # 0 は「使えない」


def test_gpu_catalog_sends_product_and_decide_uses_price_of_the_shape(lf):
    """目的: include=AVAILABILITY には product が必須（無いと 400）。形ごとの単価で比べ、使えない形（0）の GPU は候補にしない。"""
    run(life.gpu_catalog())
    run(life.gpu_catalog(product="SERVERLESS"))
    short = life.decide(model="org/m", catalog=run(life.gpu_catalog(product="SERVERLESS")), vram_gb=20, duration_min=10, remaining_usd=5)
    assert "GPU-POD-ONLY" not in [c["gpu_id"] for c in short["candidates"]]
    long = life.decide(model="org/m", catalog=run(life.gpu_catalog()), vram_gb=20, duration_min=90, remaining_usd=5)
    pod_only = next(c for c in long["candidates"] if c["gpu_id"] == "GPU-POD-ONLY")
    assert pod_only["cloud"] == "SECURE" and pod_only["rate_per_hr"] == 0.45       # community が 0 なので secure で比べる


def test_list_templates_reads_real_shape(lf):
    """本物の応答 {"pagination":{...},"templates":[...]} を読める。"""
    lf_handler = lf.handler

    def handler(request):
        if request.url.path == "/v2/templates" and request.method == "GET":
            return httpx.Response(200, json={"pagination": {"hasNextPage": False}, "templates": [{"id": "t1", "name": "tpl", "image": "x/y:1"}]})
        return lf_handler(request)

    runpod._transport = httpx.MockTransport(handler)  # noqa: SLF001
    assert [t["id"] for t in run(life.list_templates())] == ["t1"]


# ---- 作成と ControlDeck の印 ----

def test_pod_create_marks_name_records_id_and_supports_cpu(lf):
    made = pod(name="batch", gpu_type_id="GPU-24", expected_hours=2)
    assert made["name"] == "cd-batch" and runpod.is_created(made["id"])
    body = lf.posts[-1][1]
    assert body["gpu"] == {"id": "GPU-24", "count": 1} and body["name"].startswith("cd-")
    cpu = pod(name="cpu", cpu_id="cpu3c", vcpu_count=4, expected_hours=1)
    assert cpu["cpu"] is True and lf.posts[-1][1]["cpu"] == {"id": "cpu3c", "vcpuCount": 4} and "gpu" not in lf.posts[-1][1]


def test_dry_run_creates_nothing_and_returns_estimate(lf):
    plan = pod(gpu_type_id="GPU-48", expected_hours=3, dry_run=True)
    assert plan["dry_run"] is True and plan["est_usd"] == pytest.approx(2.4) and not lf.posts


# ---- 費用の守り ----

def test_estimate_over_remaining_budget_is_refused_in_japanese_without_calling_runpod(lf):
    with pytest.raises(runpod.RunpodError) as exc:
        pod(gpu_type_id="GPU-80", expected_hours=4)            # 2.0 × 4 = 8 ドル > 上限 5 ドル
    assert "収まりません" in str(exc.value) and "上限" in str(exc.value)
    assert not [p for p in lf.posts if p[0] == "/v2/pods"]


def test_todays_spend_counts_toward_the_estimate(lf):
    lf.spend_pods = 4.5
    with pytest.raises(runpod.RunpodError):
        pod(gpu_type_id="GPU-24", expected_hours=2)            # 0.4×2=0.8 + 使用済み 4.5 > 5
    assert not lf.posts


def test_no_limit_set_means_nothing_is_created(lf):
    runpod.update_settings(daily_limit_usd=None)
    with pytest.raises(runpod.RunpodError) as exc:
        pod(gpu_type_id="GPU-24")
    assert "上限" in str(exc.value) and not lf.posts


def test_concurrent_pod_limit_is_enforced_and_configurable(lf):
    runpod.update_settings(max_pods=1)
    pod(gpu_type_id="GPU-24")
    with pytest.raises(runpod.RunpodError) as exc:
        pod(name="second", gpu_type_id="GPU-24")
    assert "同時に動かす Pod の上限（1 個）" in str(exc.value)
    runpod.update_settings(max_pods=2)
    assert pod(name="second", gpu_type_id="GPU-24")["id"]


def test_starting_an_existing_pod_goes_through_the_same_guard(lf):
    runpod.update_settings(max_pods=1)
    pod(gpu_type_id="GPU-24")                                  # ControlDeck の Pod が 1 個動いている
    runpod._remember_pod("pod1", True)  # noqa: SLF001
    next(p for p in lf.pods if p["id"] == "pod1")["status"] = "EXITED"
    with pytest.raises(runpod.RunpodError) as exc:
        asyncio.run(runpod.pod_action("pod1", "start"))
    assert "上限" in str(exc.value)


def test_serverless_min_workers_is_forced_to_zero_and_registered_as_external_node(lf):
    made = run(life.create_endpoint(name="qwen", model="Qwen/Qwen3-8B", gpu_id="GPU-24", workers_max=2, idle_timeout_s=20))
    body = lf.posts[-1][1]
    assert body["workers"] == {"min": 0, "max": 2, "idleTimeout": 20} and body["name"] == "cd-qwen"
    assert body["env"]["MODEL_NAME"] == "Qwen/Qwen3-8B"
    node = nodes.get(made["node_id"])
    assert node["trust"] == "external" and node["provider"] == "runpod" and node["models"] == ["Qwen/Qwen3-8B"]
    update = run(life.update_endpoint(made["id"], workers_max=3))
    assert update["workers"]["min"] == 0 and lf.patched[-1][1]["workers"]["min"] == 0
    run(life.delete_endpoint(made["id"]))
    assert nodes.get(made["node_id"]) is None and not runpod.is_created(made["id"])


# ---- 情報の守り（環境変数） ----

def test_env_with_controldeck_or_gateway_or_runpod_keys_is_refused(lf):
    from app.models_mgmt import gateway

    gw = gateway.get_api_key(create=True)
    for env in ({"CONTROL_DECK_TOKEN": "x"}, {"MY_API_KEY": "x"}, {"NOTE": f"k={gw}"}, {"NOTE": KEY}):
        with pytest.raises(runpod.RunpodError):
            pod(gpu_type_id="GPU-24", env=env)
    assert not lf.posts
    assert pod(gpu_type_id="GPU-24", env={"HF_TOKEN": "hf_public_dl", "MAX_MODEL_LEN": "4096"})["id"]


# ---- 削除は ControlDeck が作った物だけ ----

def test_delete_is_limited_to_created_things_unless_forced(lf):
    mine = pod(gpu_type_id="GPU-24")["id"]
    with pytest.raises(runpod.RunpodError) as exc:
        run(life.delete_pod("other"))                          # 利用者が RunPod の画面で作った Pod
    assert "force_foreign" in str(exc.value) and "other" not in lf.deleted
    assert run(life.delete_pod(mine))["deleted"] and mine in lf.deleted
    assert run(life.delete_pod("other", force_foreign=True))["foreign"] is True and "other" in lf.deleted
    for fn, ident in ((life.delete_template, "tplx"), (life.delete_volume, "volx"), (life.delete_endpoint, "ep1")):
        with pytest.raises(runpod.RunpodError):
            run(fn(ident))


def test_template_and_volume_create_and_delete(lf):
    tpl = run(life.create_template(name="vllm", image="vllm/vllm-openai:latest"))
    vol = run(life.create_volume(name="models", size_gb=100, data_center="EU-RO-1"))
    assert tpl["name"] == "cd-vllm" and vol["est_usd_per_month"] == pytest.approx(7.0)
    assert run(life.delete_template(tpl["id"]))["deleted"] and run(life.delete_volume(vol["id"]))["deleted"]
    assert {"tpl1", "vol1"} <= set(lf.deleted)


# ---- 止まったままの Pod の削除 ----

def _stopped_pod(lf, hours_ago, *, auto=False):
    made = pod(gpu_type_id="GPU-24", auto=auto)
    next(p for p in lf.pods if p["id"] == made["id"])["status"] = "EXITED"
    runpod.update_created(made["id"], stopped_at=__import__("time").time() - hours_ago * 3600)
    return made["id"]


def test_stopped_pods_are_deleted_after_n_hours_only_for_controldeck_pods(lf):
    old = _stopped_pod(lf, 30)
    fresh = _stopped_pod(lf, 2)
    lf.pods.append({"id": "foreign", "name": "x", "status": "EXITED", "cost": 0.1})
    assert run(life.cleanup_stopped()) == [old]
    assert fresh not in lf.deleted and "foreign" not in lf.deleted


def test_stopped_deletion_can_be_disabled_and_guard_runs_it(lf):
    old = _stopped_pod(lf, 100)
    runpod.update_settings(delete_stopped_after_h=0)
    assert run(life.cleanup_stopped()) == []
    runpod.update_settings(delete_stopped_after_h=24)
    assert run(runpod.guard_once())["deleted"] == [old]


def test_auto_pod_is_deleted_as_soon_as_it_stops(lf):
    pid = _stopped_pod(lf, 0, auto=True)
    assert run(life.cleanup_stopped()) == [pid]


# ---- お任せの判断（純粋な関数） ----

def cat():
    return run(life.gpu_catalog())


def test_decide_shape_by_duration_and_cheapest_gpu_meeting_vram(lf):
    short = life.decide(model="org/m-7b", catalog=cat(), vram_gb=20, duration_min=10, remaining_usd=5)
    assert short["shape"] == "serverless" and short["candidates"][0]["gpu_id"] == "GPU-24"     # 在庫なしの安い物は飛ばす
    long = life.decide(model="org/m-7b", catalog=cat(), vram_gb=20, duration_min=90, remaining_usd=5)
    assert long["shape"] == "pod" and long["candidates"][0]["cloud"] == "COMMUNITY"
    big = life.decide(model="org/m-30b", catalog=cat(), vram_gb=40, duration_min=10, remaining_usd=5)
    assert big["candidates"][0]["gpu_id"] == "GPU-48"
    huge = life.decide(model="org/m-70b", catalog=cat(), vram_gb=90, duration_min=10, remaining_usd=50)
    assert huge["candidates"][0]["count"] == 2


def test_decide_refuses_when_over_budget_or_pods_full_or_no_gpu(lf):
    poor = life.decide(model="org/m", catalog=cat(), vram_gb=20, duration_min=600, remaining_usd=0.5)
    assert not poor["ok"] and "手元の GPU" in poor["reason"] and "足りません" in poor["reason"]
    full = life.decide(model="org/m", catalog=cat(), vram_gb=20, duration_min=90, remaining_usd=5, active_pods=1, max_pods=1)
    assert not full["ok"] and "上限" in full["reason"]
    none = life.decide(model="org/m", catalog=cat(), vram_gb=500, duration_min=10, remaining_usd=5)
    assert not none["ok"] and "手元の GPU" in none["reason"]


def test_estimate_vram_from_model_name():
    assert life.estimate_vram_gb("Qwen/Qwen3-8B") == pytest.approx(21.2)
    assert life.estimate_vram_gb("x/Model-70B-AWQ") < life.estimate_vram_gb("x/Model-70B")
    assert life.estimate_vram_gb("x/unknown") == 24.0


# ---- お任せの実行 ----

def test_auto_prepare_creates_serverless_and_registers_node_then_reuses_it(lf):
    first = run(life.prepare(model="org/small-8b", duration_min=10, data_class="public"))
    assert first["shape"] == "serverless" and nodes.get(first["node_id"]) is not None
    assert lf.posts[-1][1]["workers"]["min"] == 0
    again = run(life.prepare(model="org/small-8b", duration_min=5, data_class="public"))
    assert again["reused"] is True and len([p for p in lf.posts if p[0] == "/v2/serverless"]) == 1
    run(life.release(first["id"]))
    assert nodes.get(first["node_id"]) is None
    assert any("endpoint" in e["what"] for e in runpod.auto_log())     # 何を・なぜ・いくらが記録に残る


def test_auto_prepare_long_job_makes_pod_waits_ready_and_release_deletes(lf):
    made = run(life.prepare(model="org/small-8b", duration_min=120, data_class="public"))
    assert made["shape"] == "pod" and made["ready"] is True and runpod.created_items()[made["id"]]["auto"] is True
    assert lf.posts[-1][1]["cmd"][:2] == ["--model", "org/small-8b"]
    run(life.release(made["id"]))
    assert made["id"] in lf.deleted


def test_auto_prepare_pod_not_ready_is_deleted_to_stop_billing(lf, monkeypatch):
    lf.pod_status_after_create = "PROVISIONING"
    runpod.update_settings(cold_start_wait_s=30)
    ticks = iter(range(0, 10_000, 20))
    monkeypatch.setattr(life, "_mono", lambda: next(ticks))
    with pytest.raises(runpod.RunpodError):
        run(life.prepare(model="org/small-8b", duration_min=120, data_class="public"))
    assert not [p for p in lf.pods if p["name"].startswith("cd-")]


def test_auto_prepare_falls_back_to_next_cheapest_gpu_when_out_of_stock(lf):
    lf.fail_gpu = {"GPU-24"}
    made = run(life.prepare(model="org/small-8b", duration_min=10, data_class="public"))
    assert made["gpu"] == "A 48" and lf.posts[-1][1]["gpu"]["pools"] == ["AMPERE_48"]


def test_auto_prepare_never_exceeds_the_daily_limit(lf):
    runpod.update_settings(daily_limit_usd=0.3)
    with pytest.raises(runpod.RunpodError) as exc:
        run(life.prepare(model="org/small-8b", duration_min=240, data_class="public"))
    assert "手元の GPU" in str(exc.value) and not lf.posts


def test_auto_prepare_refuses_protected_data_before_any_call(lf):
    for cls in ("confidential", "local_only", "standards", "patents"):
        with pytest.raises(runpod.RunpodError) as exc:
            run(life.prepare(model="org/small-8b", duration_min=10, data_class=cls))
        assert "守る区分" in str(exc.value)
    assert not lf.posts and not lf.calls


def test_auto_prepare_refuses_unknown_data_class_before_any_call(lf):
    """目的: 区分が分からない（空・未知）の仕事を RunPod へ送らない。根拠: 決まり「外部の機械は分からない区分を断る」（2026-12-04 Opus の確認で禁止の一覧から許可の一覧へ）。"""
    for cls in (None, "", "unknown", "internal"):
        with pytest.raises(runpod.RunpodError) as exc:
            run(life.prepare(model="org/small-8b", duration_min=10, data_class=cls))
        assert "区分が分からない" in str(exc.value)
    assert not lf.posts and not lf.calls


def test_auto_can_be_switched_off(lf):
    runpod.update_settings(auto_enabled=False)
    with pytest.raises(runpod.RunpodError) as exc:
        run(life.prepare(model="org/small-8b", duration_min=10, data_class="public"))
    assert "お任せ" in str(exc.value)


def test_emergency_stop_stops_managed_pods_scales_endpoints_and_turns_auto_off(lf):
    made = pod(gpu_type_id="GPU-24")["id"]
    ep = run(life.create_endpoint(name="x", model="org/small-8b", gpu_id="GPU-24"))["id"]
    out = run(life.emergency_stop())
    assert out["stopped"] == [made] and out["scaled_down"] == [ep] and lf.patched[-1][1]["workers"] == {"min": 0, "max": 0}
    assert runpod.settings()["auto_enabled"] is False
    assert next(p for p in lf.pods if p["id"] == "other")["status"] == "RUNNING"        # 利用者の Pod は触らない


# ---- API・監査・MCP ----

def test_api_create_delete_audited_without_secrets(lf, admin_client):
    res = admin_client.post("/api/v1/runpod/pods", headers=CSRF_HEADERS,
                            json={"name": "web", "image": "vllm/vllm-openai:latest", "gpu_type_id": "GPU-24", "env": {"MAX_MODEL_LEN": "SECRET-VALUE-123"}})
    assert res.status_code == 200, res.text
    pid = res.json()["id"]
    denied = admin_client.delete("/api/v1/runpod/pods/other", headers=CSRF_HEADERS)
    assert denied.status_code == 409 and "force_foreign" in denied.json()["detail"]
    assert admin_client.delete(f"/api/v1/runpod/pods/{pid}", headers=CSRF_HEADERS).status_code == 200
    over = admin_client.post("/api/v1/runpod/pods", headers=CSRF_HEADERS,
                             json={"name": "big", "image": "x/y", "gpu_type_id": "GPU-80", "expected_hours": 10})
    assert over.status_code == 409 and "収まりません" in over.json()["detail"]
    from app.database import SessionLocal
    from app.models import AuditLog

    db = SessionLocal()
    try:
        rows = db.query(AuditLog).filter(AuditLog.action.like("runpod.%")).all()
    finally:
        db.close()
    actions = [(r.action, r.result) for r in rows]
    assert ("runpod.pod.create", "success") in actions and ("runpod.pod.delete", "denied") in actions
    assert all("SECRET-VALUE-123" not in (r.metadata_json or "") and KEY not in (r.metadata_json or "") for r in rows)


def test_mcp_tools_are_thin_and_return_refusals_as_errors(lf):
    names = {t["name"] for t in agent_mcp._runpod_tool_definitions()}  # noqa: SLF001
    assert names == set(agent_mcp.RUNPOD_TOOLS)
    out = run(agent_mcp._run_runpod_tool(agent_mcp.RUNPOD_CREATE_POD_TOOL, {"name": "x", "image": "a/b", "gpu_type_id": "GPU-80", "expected_hours": 40}))  # noqa: SLF001
    assert out["is_error"] is True and "収まりません" in out["error"]
    gone = run(agent_mcp._run_runpod_tool(agent_mcp.RUNPOD_DELETE_TOOL, {"kind": "pod", "id": "other"}))  # noqa: SLF001
    assert gone["is_error"] is True and "other" not in lf.deleted                                   # MCP からは利用者の物を消せない
    assert run(agent_mcp._run_runpod_tool(agent_mcp.RUNPOD_GPUS_TOOL, {}))["gpus"][0]["id"]  # noqa: SLF001
