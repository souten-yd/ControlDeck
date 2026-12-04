"""RunPod（外部の GPU）の組み込み: 鍵を出さない・external 固定・守る資料が渡らない・費用の上限・冷えた起動の待ち。

目的: (1) API キーは暗号化して保存し、API・画面・監査・ログへ中身を出さない（「設定済み」だけ）
(2) RunPod の endpoint は trust=external・on_demand の推論ノードになり、昇格できず、守る資料・秘密の仕事は振られない
    （守るデータの指紋と一致した本文も外へは出ない）
(3) 1 日の上限が未設定なら何も起動せず「上限を決めてください」、上限に達したら新しい要求を断り ControlDeck が起動した Pod を止める
(4) 冷えた起動の間、要求は待って流れ（エラーにしない）、待つ間は「起動中」と見える
(5) health の確認は worker を起こさない（/openai/v1/models を叩かない）
根拠: 2026-12-03 利用者の決定（RunPod は公開の重みの LLM だけ・家の秘密は渡さない・通信は家から始めるだけ）と最終計画 3.5 節。
RunPod の API は模擬（httpx.MockTransport）。実際の RunPod へは呼ばない（鍵が無い・費用がかかる）。
対象: feature:ai-gateway, api:PUT /api/v1/runpod/settings, file:backend/app/models_mgmt/runpod.py, file:backend/app/models_mgmt/runpod_api.py
"""
from __future__ import annotations

import asyncio
import json
import logging

import httpx
import pytest
from fastapi import HTTPException

from app.models_mgmt import node_router, nodes, runpod
from tests.conftest import CSRF_HEADERS

KEY = "rpa_TESTKEY_abcdef123456"


class Fake:
    """模擬の RunPod。呼ばれた (method, path) と認可ヘッダーを記録する。"""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.auth: list[str] = []
        self.spend_pods = 0.0
        self.spend_serverless = 0.0
        self.pods = [{"id": "pod1", "name": "p1", "status": "RUNNING", "cost": 0.5, "gpu": {"displayName": "RTX 4090"}},
                     {"id": "other", "name": "unmanaged", "status": "RUNNING", "cost": 0.3}]
        self.cold_delay = 0.0
        self.models_env = "org/public-model"
        self.status = 200

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append((request.method, path))
        self.auth.append(request.headers.get("authorization", ""))
        if request.headers.get("authorization") != f"Bearer {KEY}":
            return httpx.Response(401, json={"title": "unauthorized"})
        if path == "/v2/billing/balance":
            return httpx.Response(200, json={"balanceAmount": 42.18, "billingMode": "PREPAID"})
        if path == "/v2/serverless":
            return httpx.Response(200, json={"endpoints": [
                {"id": "ep1", "name": "vllm", "workers": {"min": 0, "max": 2}, "env": {"MODEL_NAME": self.models_env}}],
                "pagination": {"hasNextPage": False}})
        if path == "/v2/pods":
            return httpx.Response(200, json={"pods": self.pods, "pagination": {"hasNextPage": False}})
        if path.startswith("/v2/pods/") and path.endswith("/action"):
            body = json.loads(request.content)
            pod = next(p for p in self.pods if p["id"] == path.split("/")[3])
            pod["status"] = "RUNNING" if body["action"] == "start" else "EXITED"
            return httpx.Response(200, json=pod)
        if path == "/v2/billing/serverless":
            return httpx.Response(200, json={"records": [{"serverlessId": "ep1", "totalAmount": self.spend_serverless}]})
        if path == "/v2/billing/pods":
            return httpx.Response(200, json={"records": [{"podId": "pod1", "totalAmount": self.spend_pods}]})
        if path == "/v2/ep1/health":
            return httpx.Response(200, json={"workers": {"idle": 0, "running": 0}, "jobs": {"inQueue": 0}})
        if path == "/v2/ep1/openai/v1/chat/completions":
            return httpx.Response(self.status, json={"choices": [{"message": {"content": "from-runpod"}}]})
        return httpx.Response(404, json={})


@pytest.fixture()
def rp(tmp_path):
    fake = Fake()
    runpod.reset()
    nodes.reset()
    node_router.reset()
    for n in nodes.list_nodes():
        nodes.delete(n["id"])
    runpod._path().unlink(missing_ok=True)  # noqa: SLF001
    runpod._transport = httpx.MockTransport(fake.handler)  # noqa: SLF001
    runpod.update_settings(api_key_value=KEY)
    yield fake
    runpod._path().unlink(missing_ok=True)  # noqa: SLF001
    for n in nodes.list_nodes():
        nodes.delete(n["id"])
    runpod.reset()
    nodes.reset()
    node_router.reset()


def _sync_and_limit(limit=10.0):
    runpod.update_settings(daily_limit_usd=limit)
    asyncio.run(runpod.sync_nodes())
    asyncio.run(runpod.refresh_spend())


def test_key_is_encrypted_never_returned_or_logged(rp, admin_client, caplog):
    caplog.set_level(logging.DEBUG)
    res = admin_client.put("/api/v1/runpod/settings", headers=CSRF_HEADERS, json={"api_key": KEY, "daily_limit_usd": 5})
    assert res.status_code == 200 and res.json()["key_set"] is True
    assert KEY not in res.text and KEY not in admin_client.get("/api/v1/runpod").text
    assert KEY not in runpod._path().read_text()  # noqa: SLF001
    assert admin_client.post("/api/v1/runpod/verify", headers=CSRF_HEADERS).json()["balance_usd"] == 42.18
    assert KEY not in admin_client.get("/api/v1/runpod/overview").text
    assert KEY not in caplog.text
    from app.database import SessionLocal
    from app.models import AuditLog

    db = SessionLocal()
    try:
        rows = db.query(AuditLog).filter(AuditLog.action.like("runpod.%")).all()
    finally:
        db.close()
    assert rows and all(KEY not in (r.metadata_json or "") for r in rows)
    assert {"runpod.settings", "runpod.verify"} <= {r.action for r in rows}


def test_wrong_key_is_explained_without_leaking(rp):
    runpod.update_settings(api_key_value="rpa_WRONGKEY_000000000")
    with pytest.raises(runpod.RunpodError) as exc:
        asyncio.run(runpod.verify())
    assert "鍵が受け付けられません" in str(exc.value) and "WRONGKEY" not in str(exc.value)


def test_endpoints_become_external_on_demand_nodes_and_cannot_be_promoted(rp):
    _sync_and_limit()
    node = nodes.get("runpod-ep1")
    assert node["trust"] == "external" and node["on_demand"] is True and node["models"] == ["org/public-model"]
    assert node["base_url"] == "https://api.runpod.ai/v2/ep1/openai/v1" and node["key"] == ""
    assert nodes.effective_trust(node)[0] == "external" and not nodes.is_hand(node)
    with pytest.raises(nodes.NodeError):
        nodes.update("runpod-ep1", {"trust": "home_lan", "trust_ack": True})
    with pytest.raises(nodes.NodeError):
        nodes.update("runpod-ep1", {"base_url": "http://127.0.0.1:9"})
    assert nodes.api_key_of(node) == KEY
    view = nodes.view(node)
    assert view["provider"] == "runpod" and view["has_key"] is True and KEY not in json.dumps(view)
    assert nodes.hand_serves("org/public-model") is False


def test_health_probe_does_not_wake_workers(rp):
    _sync_and_limit()
    rp.calls.clear()
    asyncio.run(nodes.probe(nodes.get("runpod-ep1")))
    assert rp.calls == [("GET", "/v2/ep1/health")]
    assert nodes.state("runpod-ep1").healthy is True


def test_no_limit_blocks_everything_with_message(rp):
    asyncio.run(runpod.sync_nodes())
    assert runpod.block_reason() == runpod.NEED_LIMIT
    with pytest.raises(HTTPException) as exc:
        node_router.plan_sync("org/public-model", "chat", False, "public")
    assert exc.value.status_code == 503 and "上限を決めてください" in exc.value.detail
    with pytest.raises(runpod.RunpodError) as pod:
        asyncio.run(runpod.pod_action("pod1", "start"))
    assert "上限を決めてください" in str(pod.value)
    asyncio.run(runpod.pod_action("pod1", "stop"))          # 止めるのは上限が無くてもできる


def test_limit_reached_refuses_requests_and_stops_managed_pods_only(rp):
    _sync_and_limit(5.0)
    asyncio.run(runpod.pod_action("pod1", "start"))        # ControlDeck が起動した Pod（管理下）
    assert [c.id for c in node_router.plan_sync("org/public-model", "chat", False, "public")] == ["runpod-ep1"]
    rp.spend_serverless, rp.spend_pods = 3.0, 2.5
    result = asyncio.run(runpod.guard_once())
    assert result["over"] is True and result["stopped"] == ["pod1"]          # 管理外の Pod（other）は止めない
    assert next(p for p in rp.pods if p["id"] == "other")["status"] == "RUNNING"
    with pytest.raises(HTTPException) as exc:
        node_router.plan_sync("org/public-model", "chat", False, "public")
    assert exc.value.status_code == 503 and "上限" in exc.value.detail
    with pytest.raises(runpod.RunpodError):
        asyncio.run(runpod.pod_action("pod1", "start"))


def test_idle_managed_pod_is_stopped(rp):
    _sync_and_limit(50.0)
    runpod.update_settings(idle_stop_min=5)
    asyncio.run(runpod.pod_action("pod1", "start"))
    runpod._touch["pod1"] -= 6 * 60  # noqa: SLF001
    assert asyncio.run(runpod.guard_once())["stopped"] == ["pod1"]


def test_confidential_work_never_reaches_runpod(rp, monkeypatch):
    _sync_and_limit()
    assert node_router.plan_sync("org/public-model", "chat", False, "public")       # 通常の仕事は振られる
    monkeypatch.setattr(node_router, "_local_candidate", lambda model: None)
    with pytest.raises(HTTPException) as exc:
        node_router.plan_sync("org/public-model", "chat", True, "public")           # 守る資料・秘密の印
    assert exc.value.status_code == 503 and "クラウドへは回しません" in exc.value.detail
    assert not [c for c in (node_router.plan_sync("org/public-model", "chat", False, "public") or []) if c.hand]


def test_protected_text_is_removed_from_external_candidates(rp, monkeypatch):
    from app.models_mgmt import content_guard

    _sync_and_limit()
    plan = node_router.plan_sync("org/public-model", "chat", False, "public")

    async def ready():
        return object()

    monkeypatch.setattr(content_guard, "ensure_ready", ready)
    monkeypatch.setattr(content_guard, "inspect", lambda payload, index: (3, 1))

    async def refuse(request, payload):
        raise HTTPException(status_code=403, detail=content_guard.REFUSAL)

    monkeypatch.setattr(content_guard, "refuse_protected_content", refuse)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(node_router.guard_external(None, {"model": "m", "messages": []}, plan))
    assert exc.value.status_code == 403
    monkeypatch.setattr(content_guard, "inspect", lambda payload, index: (0, 0))
    assert asyncio.run(node_router.guard_external(None, {"model": "m", "messages": []}, plan)) == plan


def test_cold_start_waits_and_shows_warming(rp):
    _sync_and_limit()
    seen: dict[str, bool] = {}
    node = nodes.get("runpod-ep1")

    def slow(request: httpx.Request) -> httpx.Response:
        return rp.handler(request)

    async def delayed(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            seen["warming"] = runpod.is_warming("runpod-ep1")
            seen["status"] = nodes.view(nodes.get("runpod-ep1"))["status"]
            await asyncio.sleep(0.4)             # worker が起きるまで待たされる（冷えた起動の代わり）
        return slow(request)

    runpod._transport = httpx.MockTransport(delayed)  # noqa: SLF001
    response = asyncio.run(node_router.dispatch(None, {"model": "org/public-model", "messages": []},
                                                node_router.plan_sync("org/public-model", "chat", False, "public"), confidential=False))
    assert response.status_code == 200 and json.loads(response.body)["choices"][0]["message"]["content"] == "from-runpod"
    assert seen == {"warming": True, "status": "warming"}
    assert runpod.is_warming("runpod-ep1") is False and node["id"] == "runpod-ep1"


def test_gateway_lists_runpod_models_with_mark_even_when_blocked(rp, admin_client):
    asyncio.run(runpod.sync_nodes())          # 上限未設定（使えない）でも一覧には並ぶ
    key = admin_client.post("/api/v1/models/llm-gateway/key", headers=CSRF_HEADERS).json()["api_key"]
    rows = admin_client.get("/api/v1/llm/v1/models", headers={"Authorization": f"Bearer {key}"}).json()["data"]
    row = next(r for r in rows if r["id"] == "org/public-model")
    assert row["provider"] == "runpod" and row["external"] is True and row["state"] == "blocked"


def test_closed_team_and_roles_cannot_choose_runpod(rp):
    from app.commander import models, teams

    _sync_and_limit()
    assert "閉じたチーム" in teams.local_model_problem("opencode", "default", "org/public-model")
    assert teams.member_is_local({"kind": "headless", "cli": "opencode", "account": "default", "model": "org/public-model"}) is False
    groups = {c["id"].split(":", 2)[2]: c["group"] for c in models.role_choices()["choices"]}
    assert groups.get("org/public-model") == "runpod"


def test_overview_shape_and_no_key(rp):
    _sync_and_limit(10.0)
    rp.spend_serverless = 1.25
    view = asyncio.run(runpod.overview())
    assert view["balance_usd"] == 42.18 and view["spend_today"] == 1.25 and view["remaining_usd"] == 8.75
    ep = view["endpoints"][0]
    assert ep["state"] == "idle" and ep["models"] == ["org/public-model"] and ep["spend_today"] == 1.25
    assert {p["id"]: p["managed"] for p in view["pods"]} == {"pod1": False, "other": False}
    assert KEY not in json.dumps(view)
