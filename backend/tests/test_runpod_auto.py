"""RunPod のお任せの配線: Pod の推論ノード登録・仕事から自動の準備と片付け・一括処理の口。

目的: (1) 手動・お任せで作った vLLM の Pod は、作った時点で推論ノード（trust=external）へ「起動中」で登録され、
    vLLM が答えたら使え、消せば外れる。宛先は `https://{podId}-{port}.proxy.runpod.net/v1` で、ControlDeck が作った Pod の id の形だけ（任意のホストは断る）
(2) 推論の鍵は Pod ごとに新しい乱数・暗号化して保存し、推論のときだけ付ける。ControlDeck・ゲートウェイ・RunPod の鍵は Pod へ送らず、
    Pod の鍵は監査・ログ・保存ファイルの平文に出ない
(3) 仕事から自動で準備するのは「目録の印」か「手元の GPU に載らない大きさ」で、要求が送ってよい区分（public・open・dev）を名乗るときだけ。
    区分を付けない要求（分からない）・守る区分は RunPod へ回さず断る（決まり「分からない区分は断る」）
(4) 費用の守り（1 日の上限）は自動の準備でも必ず通る。使い終わった Pod は止めて削除・期限切れも削除・推論の最中は止めない
(5) 一括処理の口（batch）は prepare → 使う → release で、例外でも片付け、守る区分は最初に断る
根拠: 2026-12-04 利用者「RunPod の操作を一切せずに ControlDeck からいい感じに操作したい」。1 日 5 ドルの上限が最優先。
RunPod は模擬（httpx.MockTransport）。実際の RunPod へは通信しない（鍵は未入力・費用がかかる）。
対象: feature:ai-gateway, file:backend/app/models_mgmt/runpod_auto.py, file:backend/app/models_mgmt/runpod_lifecycle.py, file:backend/app/models_mgmt/nodes.py
"""
from __future__ import annotations

import asyncio
import json
import logging

import pytest
from fastapi import HTTPException

from app.addons import agent_mcp
from app.models_mgmt import node_router, nodes, runpod, runpod_auto, runpod_lifecycle as life
from tests.conftest import CSRF_HEADERS
from tests.test_runpod import KEY
from tests.test_runpod_lifecycle import lf, run  # noqa: F401 - fixture


def _serve_pod(lf, **kw):
    return run(life.create_pod(name="vllm", image="vllm/vllm-openai:latest", gpu_type_id="GPU-24", serve_model="org/small-8b", **kw))


def _node(pod_id):
    return nodes.get(runpod.POD_NODE_PREFIX + pod_id)


# ---- 1. Pod の推論ノードの登録と解除 ----

def test_serve_pod_registers_pending_external_node_then_ready_then_delete_removes(lf):
    made = _serve_pod(lf)
    node = _node(made["id"])
    assert node and made["node_id"] == node["id"]
    assert node["trust"] == "external" and node["provider"] == "runpod" and node["pending"] is True
    assert node["base_url"] == f"https://{made['id']}-8000.proxy.runpod.net/v1"
    view = nodes.view(node)
    assert view["status"] == "warming" and view["effective_trust"] == "external"          # 準備中は「起動中」の見せ方
    assert nodes.is_available(node) is False                                                 # 準備中は振らない
    assert nodes.nodes_serving("org/small-8b")[0]["id"] == node["id"]
    assert runpod.is_runpod_model("org/small-8b")                                            # 閉じたチームの関所も外の GPU と見分けられる
    result = run(life.reconcile_pod_nodes())
    assert result["ready"] == [made["id"]] and _node(made["id"])["pending"] is False
    assert nodes.is_available(_node(made["id"])) and nodes.view(_node(made["id"]))["status"] != "warming"
    run(life.delete_pod(made["id"]))
    assert _node(made["id"]) is None and runpod.pod_key(made["id"]) == ""                  # 消したら外れ、鍵も消える


def test_pod_gone_or_stopped_removes_the_node(lf):
    made = _serve_pod(lf)
    run(life.reconcile_pod_nodes())
    next(p for p in lf.pods if p["id"] == made["id"])["status"] = "EXITED"
    assert run(life.reconcile_pod_nodes())["removed"] == [made["id"]]
    assert _node(made["id"]) is None


def test_sync_endpoints_does_not_drop_pod_nodes(lf):
    made = _serve_pod(lf)
    run(runpod.sync_nodes())                     # endpoint の同期は Pod のノードを消さない
    assert _node(made["id"]) is not None


def test_pod_not_serving_yet_stays_pending(lf):
    lf.proxy_ready = False
    made = _serve_pod(lf)
    assert run(life.reconcile_pod_nodes())["ready"] == [] and _node(made["id"])["pending"] is True


# ---- 2. Pod ごとの鍵 ----

def test_pod_key_is_random_per_pod_encrypted_and_never_logged(lf, caplog):
    caplog.set_level(logging.DEBUG)
    first, second = _serve_pod(lf), _serve_pod(lf, expected_hours=1.0)
    k1, k2 = lf.pod_key_of(first["id"]), lf.pod_key_of(second["id"])
    assert k1.startswith("pk-") and k2.startswith("pk-") and k1 != k2
    assert runpod.pod_key(first["id"]) == k1 and runpod.pod_key(second["id"]) == k2
    for key in (k1, k2):
        assert key not in runpod._path().read_text()  # noqa: SLF001 - 暗号化して保存
        assert key not in nodes._path().read_text()  # noqa: SLF001 - ノードには持たせない
        assert key not in caplog.text and key not in json.dumps(first) and key not in json.dumps(nodes.view(_node(first["id"])))
    assert "--api-key" in lf.posts[0][1]["cmd"]
    run(life.delete_pod(first["id"]))
    assert runpod.pod_key(first["id"]) == "" and runpod.pod_key(second["id"]) == k2


def test_inference_sends_only_the_pod_key_never_controldeck_or_runpod_keys(lf):
    from app.models_mgmt import gateway

    made = _serve_pod(lf)
    run(life.reconcile_pod_nodes())
    plan = node_router.plan_sync("org/small-8b", "chat", False, "public")
    resp = run(node_router.dispatch(None, {"model": "org/small-8b", "messages": []}, plan, confidential=False))
    assert resp.status_code == 200 and json.loads(resp.body)["choices"][0]["message"]["content"] == "from-pod"
    sent = [a for host, path, a in lf.proxy_calls if path == "/v1/chat/completions"]
    assert sent == [f"Bearer {lf.pod_key_of(made['id'])}"]
    assert KEY not in sent[0] and gateway.get_api_key(create=True) not in sent[0]
    assert all(KEY not in a for _h, _p, a in lf.proxy_calls)


def test_user_cannot_pass_their_own_api_key_flag(lf):
    with pytest.raises(runpod.RunpodError):
        run(life.create_pod(name="x", image="vllm/vllm-openai:latest", gpu_type_id="GPU-24", serve_model="org/small-8b",
                            cmd=["--model", "org/small-8b", "--api-key", "mine"]))
    assert not lf.posts


# ---- 3. 中継のホストの検査 ----

def test_only_proxy_hosts_of_created_pod_ids_are_accepted(lf):
    made = _serve_pod(lf)
    pid = made["id"]
    ok = {"pod_id": pid, "provider": "runpod", "base_url": f"https://{pid}-8000.proxy.runpod.net/v1"}
    assert runpod.node_base_url(ok) == ok["base_url"]
    bad_urls = [
        f"https://{pid}-8000.proxy.runpod.net.evil.example/v1",    # 後ろへ足したホスト
        f"https://evil.example/{pid}-8000.proxy.runpod.net/v1",
        "https://notmine-8000.proxy.runpod.net/v1",               # 記録のない Pod の id
        f"https://{pid}-8.proxy.runpod.net/v1",                    # ポートの形が違う
        f"http://{pid}-8000.proxy.runpod.net/v1",                  # https 以外
        f"https://{pid}-8000.proxy.runpod.net:8443/v1",
        f"https://a.{pid}-8000.proxy.runpod.net/v1",
        f"https://{pid}-8000.proxy.runpod.net/v1/../x",
        "https://127.0.0.1/v1", "https://169.254.169.254/v1", "https://api.runpod.ai.evil.example/v2/x/openai/v1",
    ]
    for url in bad_urls:
        with pytest.raises(ValueError):
            runpod.node_base_url({**ok, "base_url": url})
    with pytest.raises(ValueError):                                   # 別の Pod の宛先を自分のノードへ
        runpod.node_base_url({**ok, "pod_id": "other", "base_url": f"https://{pid}-8000.proxy.runpod.net/v1"})
    with pytest.raises(ValueError):                                   # 利用者が RunPod の画面で作った Pod（記録なし）は登録できない
        nodes.register_pod_node("other", model="org/small-8b", name="foreign")
    with pytest.raises(ValueError):
        runpod.pod_proxy_url(pid, 22)                                 # 範囲外のポート
    with pytest.raises(ValueError):
        runpod.pod_proxy_url("../x")


def test_relay_refuses_a_tampered_pod_node(lf):
    made = _serve_pod(lf)
    run(life.reconcile_pod_nodes())
    before = len(lf.proxy_calls)
    data = json.loads(nodes._path().read_text())  # noqa: SLF001
    for n in data["nodes"]:
        n["base_url"] = "https://evil.example/v1"
    nodes._path().write_text(json.dumps(data))  # noqa: SLF001
    nodes._cache = None  # noqa: SLF001
    plan = node_router.plan_sync("org/small-8b", "chat", False, "public")
    with pytest.raises(HTTPException) as exc:
        run(node_router.dispatch(None, {"model": "org/small-8b", "messages": []}, plan, confidential=False))
    assert exc.value.status_code == 503 and len(lf.proxy_calls) == before and made


# ---- 4. 区分の判定 ----

def test_class_helpers_allow_only_public_open_dev():
    assert all(runpod_auto.is_public(c) for c in ("public", "OPEN", " dev "))
    assert not any(runpod_auto.is_public(c) for c in ("", "unknown", "internal", "confidential", None, "public2"))
    assert all(runpod_auto.is_protected(c) for c in ("confidential", "local_only", "standards", "Patents"))
    assert not runpod_auto.is_protected("") and not runpod_auto.is_protected("public")


def test_pod_node_is_not_used_when_the_request_does_not_name_a_public_class(lf):
    _serve_pod(lf)
    run(life.reconcile_pod_nodes())
    for cls in ("", "unknown", "internal"):
        with pytest.raises(HTTPException) as exc:
            node_router.plan_sync("org/small-8b", "chat", False, cls)
        assert exc.value.status_code == 403 and "区分が分からない" in exc.value.detail
    with pytest.raises(HTTPException):
        node_router.plan_sync("org/small-8b", "chat", False)                # 区分を付けない旧来の呼び方も同じ
    assert node_router.plan_sync("org/small-8b", "chat", False, "dev")      # 名乗れば振られる
    with pytest.raises(HTTPException) as exc:
        node_router.plan_sync("org/small-8b", "chat", True, "public")       # 守る印があれば手元だけ（RunPod は外れる）
    assert exc.value.status_code == 503


def test_manually_made_endpoint_also_requires_a_public_class(lf):
    run(runpod.sync_nodes())                                                # ep1（利用者が RunPod の画面で作った物）
    for cls in ("", "unknown"):
        with pytest.raises(HTTPException) as exc:
            node_router.plan_sync("org/public-model", "chat", False, cls)
        assert exc.value.status_code == 403
    assert node_router.plan_sync("org/public-model", "chat", False, "public")


def test_gateway_reads_class_from_header_and_treats_protected_as_confidential():
    class H(dict):
        def get(self, k, d=None):
            return super().get(k.lower(), d)
    assert runpod_auto.class_of(H({"x-control-deck-data-class": " Public "})) == "public"
    assert runpod_auto.class_of(H({})) == ""
    import inspect
    from app.models_mgmt import gateway
    src = inspect.getsource(gateway._gateway_chat)
    assert "runpod_auto.is_protected(data_class)" in src and "confidential = True" in src and "ensure_for_request" in src


# ---- 5. 自動の準備 ----

def _set_vram(monkeypatch, gb):
    monkeypatch.setattr(runpod_auto, "_local_vram_gb", lambda: gb)
    from app.models_mgmt import local_llm
    monkeypatch.setattr(local_llm, "find", lambda alias: None)


def test_registered_model_with_public_class_is_prepared_and_registered_as_warming_node(lf, monkeypatch):
    _set_vram(monkeypatch, 32.0)
    runpod.set_run_model("org/small-8b", True)
    assert runpod.is_run_model("org/small-8b")
    assert run(runpod_auto.ensure_for_request("org/small-8b", "public")) == "prepared"
    eps = [p for p in lf.posts if p[0] == "/v2/serverless"]
    assert len(eps) == 1 and eps[0][1]["workers"]["min"] == 0
    node = next(n for n in nodes.list_nodes() if "org/small-8b" in n["models"] and n["id"] != "runpod-ep1")
    assert node["trust"] == "external" and runpod.requires_class(node)
    assert run(runpod_auto.ensure_for_request("org/small-8b", "public")) == "ready"       # 2 回目は作らない
    assert len([p for p in lf.posts if p[0] == "/v2/serverless"]) == 1
    # 区分を名乗らない次の要求は、作ってあっても RunPod へ回さない
    with pytest.raises(HTTPException) as exc:
        run(runpod_auto.ensure_for_request("org/small-8b", ""))
    assert exc.value.status_code == 403


def test_model_too_big_for_local_gpu_is_prepared_only_when_auto_is_on(lf, monkeypatch):
    _set_vram(monkeypatch, 32.0)
    assert run(runpod_auto.ensure_for_request("org/huge-70b", "dev")) == "prepared"
    assert lf.posts[-1][1]["gpu"]["count"] >= 2                                # 手元に載らない大きさ（約 170 GB）の GPU が選ばれる
    runpod.update_settings(auto_enabled=False)
    lf.posts.clear()
    assert run(runpod_auto.ensure_for_request("org/other-70b", "dev")) == ""    # お任せが切れていれば何もしない
    assert not lf.posts


def test_models_that_fit_locally_or_exist_locally_or_unknown_vram_are_left_alone(lf, monkeypatch):
    _set_vram(monkeypatch, 32.0)
    assert run(runpod_auto.ensure_for_request("org/small-8b", "public")) == ""       # 載る大きさで目録の印もない
    assert run(runpod_auto.ensure_for_request("auto", "public")) == ""
    assert run(runpod_auto.ensure_for_request("cloud:openrouter/x", "")) == ""
    _set_vram(monkeypatch, None)
    assert run(runpod_auto.ensure_for_request("org/huge-70b", "public")) == ""       # 手元の GPU の大きさが読めなければ推測で課金しない
    runpod.set_run_model("org/mine-8b", True)
    from app.models_mgmt import local_llm
    monkeypatch.setattr(local_llm, "find", lambda alias: {"alias": alias})
    assert run(runpod_auto.ensure_for_request("org/mine-8b", "public")) == ""        # 手元にあれば手元で処理する
    assert not lf.posts


def test_unknown_or_protected_class_is_refused_without_any_runpod_call(lf, monkeypatch):
    _set_vram(monkeypatch, 32.0)
    runpod.set_run_model("org/small-8b", True)
    for cls in ("", "unknown", "internal", "confidential", "local_only", "standards", "patents"):
        with pytest.raises(HTTPException) as exc:
            run(runpod_auto.ensure_for_request("org/small-8b", cls))
        assert exc.value.status_code == 403 and "RunPod へ回せません" in exc.value.detail
    assert not lf.posts and not lf.calls


def test_concurrent_requests_for_the_same_model_prepare_once(lf, monkeypatch):
    _set_vram(monkeypatch, 32.0)
    runpod.set_run_model("org/small-8b", True)

    async def both():
        return await asyncio.gather(*[runpod_auto.ensure_for_request("org/small-8b", "public") for _ in range(3)])

    out = asyncio.run(both())
    assert "prepared" in out and len([p for p in lf.posts if p[0] == "/v2/serverless"]) == 1


def test_run_models_api_validates_and_lists(lf, admin_client):
    assert admin_client.put("/api/v1/runpod/run-models", headers=CSRF_HEADERS, json={"model": "../x", "on": True}).status_code == 422
    res = admin_client.put("/api/v1/runpod/run-models", headers=CSRF_HEADERS, json={"model": "org/small-8b", "on": True})
    assert res.status_code == 200 and res.json()["models"] == ["org/small-8b"]
    assert admin_client.get("/api/v1/runpod/run-models").json()["models"] == ["org/small-8b"]
    assert admin_client.put("/api/v1/runpod/run-models", headers=CSRF_HEADERS, json={"model": "org/small-8b", "on": False}).json()["models"] == []


# ---- 6. 上限で断る ----

def test_daily_limit_refuses_the_automatic_prepare_with_503(lf, monkeypatch):
    _set_vram(monkeypatch, 32.0)
    runpod.set_run_model("org/small-8b", True)
    runpod.update_settings(daily_limit_usd=0.05)
    with pytest.raises(HTTPException) as exc:
        run(runpod_auto.ensure_for_request("org/small-8b", "public"))
    assert exc.value.status_code == 503 and "RunPod を使えません" in exc.value.detail
    assert not [p for p in lf.posts if p[0] in ("/v2/serverless", "/v2/pods")]


def test_no_limit_set_or_no_key_refuses_the_automatic_prepare(lf, monkeypatch):
    _set_vram(monkeypatch, 32.0)
    runpod.set_run_model("org/small-8b", True)
    runpod.update_settings(daily_limit_usd=None)
    with pytest.raises(HTTPException) as exc:
        run(runpod_auto.ensure_for_request("org/small-8b", "public"))
    assert exc.value.status_code == 503 and "上限" in exc.value.detail and not lf.posts


def test_pod_slot_limit_refuses_a_batch_pod(lf):
    runpod.update_settings(max_pods=1)
    _serve_pod(lf)
    with pytest.raises(runpod.RunpodError) as exc:
        run(life.prepare(model="org/small-8b", duration_min=120, data_class="public"))
    assert "Pod の上限" in str(exc.value)


# ---- 7. 片付け ----

def test_idle_auto_pod_is_stopped_then_deleted_and_node_removed_but_busy_pod_is_kept(lf):
    made = run(life.prepare(model="org/small-8b", duration_min=120, data_class="public"))
    assert made["shape"] == "pod" and _node(made["id"])["pending"] is False
    runpod._touch[made["id"]] = 0.0  # noqa: SLF001 - ずっと使われていない
    nodes.state(made["node_id"]).inflight = 1
    out = run(runpod.guard_once())
    assert made["id"] not in out["stopped"]                                  # 推論の最中は止めない
    nodes.state(made["node_id"]).inflight = 0
    runpod._touch[made["id"]] = 0.0  # noqa: SLF001
    out = run(runpod.guard_once())
    assert made["id"] in out["stopped"]
    run(runpod.guard_once())                                                 # 止まった auto の Pod は削除・ノードも外れる
    assert made["id"] in lf.deleted and _node(made["id"]) is None


def test_forgotten_pod_is_deleted_after_its_deadline(lf):
    made = run(life.prepare(model="org/small-8b", duration_min=120, data_class="public"))
    rec = runpod.created_items()[made["id"]]
    assert rec["expires_at"] > 0
    assert run(life.cleanup_expired()) == []
    runpod.update_created(made["id"], expires_at=1.0)
    assert run(life.cleanup_expired()) == [made["id"]] and made["id"] in lf.deleted and _node(made["id"]) is None


# ---- 8. 一括処理の口 ----

def test_batch_prepares_yields_headers_and_always_releases(lf):
    async def go(fail: bool):
        try:
            async with life.batch(model="org/small-8b", duration_min=90, data_class="public") as job:
                assert job["shape"] == "pod" and job["headers"] == {"x-control-deck-data-class": "public"} and _node(job["id"])
                seen.append(job["id"])
                if fail:
                    raise RuntimeError("仕事が失敗した")
        except RuntimeError:
            pass

    seen: list[str] = []
    asyncio.run(go(False))
    asyncio.run(go(True))
    assert len(seen) == 2 and all(pid in lf.deleted for pid in seen) and all(_node(pid) is None for pid in seen)


def test_batch_refuses_protected_or_unknown_class_before_creating_anything(lf):
    for cls in ("confidential", "patents", "", None, "mystery"):
        with pytest.raises(runpod.RunpodError):
            run(life.batch(model="org/small-8b", duration_min=90, data_class=cls).__aenter__())
    assert not lf.posts


def test_nexarch_mcp_tool_returns_how_to_use_and_release(lf):
    out = run(agent_mcp._run_runpod_tool(agent_mcp.RUNPOD_AUTO_TOOL, {"model": "org/small-8b", "duration_min": 90, "data_class": "dev"}))
    assert out["shape"] == "pod" and out["use"]["header"] == {"x-control-deck-data-class": "dev"}
    done = run(agent_mcp._run_runpod_tool(agent_mcp.RUNPOD_AUTO_TOOL, {"release": True, "id": out["id"]}))
    assert done["deleted"] is True and _node(out["id"]) is None
    refused = run(agent_mcp._run_runpod_tool(agent_mcp.RUNPOD_AUTO_TOOL, {"model": "org/small-8b", "duration_min": 90, "data_class": "confidential"}))
    assert refused["is_error"] is True


def test_gateway_end_to_end_refuses_unknown_class_and_prepares_for_public(lf, admin_client, monkeypatch):
    """ゲートウェイの入口で: 目録の印のあるモデルへ、区分なしは 403（RunPod を呼ばない）・public は準備して Serverless へ中継する。"""
    _set_vram(monkeypatch, 32.0)
    runpod.set_run_model("org/small-8b", True)
    key = admin_client.post("/api/v1/models/llm-gateway/key", headers=CSRF_HEADERS).json()["api_key"]
    body = {"model": "org/small-8b", "messages": [{"role": "user", "content": "hi"}]}
    auth = {"Authorization": f"Bearer {key}"}
    res = admin_client.post("/api/v1/llm/v1/chat/completions", headers=auth, json=body)
    assert res.status_code == 403 and "RunPod へ回せません" in res.text and not lf.posts
    res = admin_client.post("/api/v1/llm/v1/chat/completions", headers={**auth, "x-control-deck-data-class": "confidential"}, json=body)
    assert res.status_code in (403, 404, 503) and not lf.posts                  # 守る区分は手元だけ（RunPod は準備しない）
    res = admin_client.post("/api/v1/llm/v1/chat/completions", headers={**auth, "x-control-deck-data-class": "public"}, json=body)
    assert len([p for p in lf.posts if p[0] == "/v2/serverless"]) == 1          # 準備された
    assert any(path.endswith("/openai/v1/chat/completions") and "epnew" in path for _m, path in lf.calls)   # 準備した endpoint へ中継された
