"""コンパニオン機器ごとの「使う LLM」: app/companion/llm.py と router の /device/models・/device/model。

目的:
- 既定（空）は今までどおり手元の LLM の自動。選んだモデルはその機器だけに効き、ほかの機器・アシスタントの設定は変わらない。
- 選べるのは一覧にあるものだけ（なければ 422）。Claude の API・OpenCode（Zen）は一覧に入らない。空で既定へ戻る。
- 秘密の会話では、クラウドを選んでいても手元に落ち、返事に「手元のモデルで答えます」が付く（機器だけ緩めない）。
- 選んだモデルが使えない・途中で失敗したときも手元に落ちて一言付く。選択の変更は監査に残る。
- 画面（Cookie）からも持ち主が同じ検証で選べる。
評価: 模擬の一覧・模擬の会話の本体（行き先の記録）。実モデル・OpenRouter は呼ばない。
対象: route:companion-device-api, route:ui-api-companion, file:backend/app/companion/llm.py, file:backend/app/companion/talk.py
根拠: 2026-12-05 利用者「ウォッチで使う LLM を OpenRouter・ローカルなどから選べるように。設定はウォッチだけ。ControlDeck などは元の設定を維持」。
"""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.companion import llm, talk
from app.database import SessionLocal
from app.models import AuditLog, ChatMessage, CompanionDevice, Conversation, utcnow
from tests.conftest import CSRF_HEADERS
from tests.test_companion import _auth, _pair, _reset  # noqa: F401

CLOUD = "cloud:openrouter/vendor/fast-model"
LOCAL = "qwen-x"


@pytest.fixture()
def env(monkeypatch):
    seen = {"targets": [], "fail_cloud": False}

    async def choices(secret=False):
        def m(i, n, ext, hint="h"):
            return {"id": i, "name": n, "hint": hint, "external": ext, "chat": True, "code": False, "detail": ""}
        return {"groups": [
            {"id": "local", "label": "ローカル", "models": [m("auto", "自動", False), m(LOCAL, "Qwen X", False)]},
            {"id": "openrouter", "label": "OpenRouter", "models": [m(CLOUD, "vendor/fast-model", True)]},
            {"id": "claude", "label": "Claude", "models": [m("cloud:anthropic/claude-x", "Claude X", True)]},
            {"id": "opencode", "label": "OpenCode", "models": [m("opencode-go/glm-5.3", "GLM", True)]},
        ]}

    async def transcribe(wav):
        return {"text": "今日の予定は", "language": "ja"}

    async def send(conv_id, user_id, said, target=None):
        seen["targets"].append(target)
        if target and seen["fail_cloud"]:
            raise HTTPException(status_code=502, detail="上限です")
        with SessionLocal() as db:
            db.add(ChatMessage(id=uuid.uuid4().hex[:16], conversation_id=conv_id, role="user", content=said, status="completed"))
            row = ChatMessage(id=uuid.uuid4().hex[:16], conversation_id=conv_id, role="assistant", model="m",
                              content="予定はありません。", status="completed")
            db.add(row)
            db.commit()
            return row.id

    monkeypatch.setattr("app.workflows.router.build_model_choices", choices)
    monkeypatch.setattr(llm, "usable", lambda model: True)
    monkeypatch.setattr(talk, "transcribe", transcribe)
    monkeypatch.setattr(talk, "send", send)
    monkeypatch.setattr(talk, "tts_ready", lambda: False)
    return seen


def _put(client, key, model):
    return client.put("/api/v1/companion/device/model", json={"model": model}, headers=_auth(key))


def _ask(client, key):
    r = client.post("/api/v1/companion/device/ask", json={"text": "予定は"}, headers=_auth(key))
    assert r.status_code == 200, r.text
    return r.json()


def test_default_is_local_auto_and_list_excludes_claude_api_and_zen(admin_client, env):
    key = _pair(admin_client)["key"]
    body = admin_client.get("/api/v1/companion/device/models", headers=_auth(key)).json()
    ids = [m["id"] for m in body["models"]]
    assert ids == ["", LOCAL, CLOUD]                                  # auto は既定の「空」に、Claude API・Zen は入らない
    assert {m["id"]: m["where"] for m in body["models"]} == {"": "local", LOCAL: "local", CLOUD: "cloud"}
    assert body["current"]["id"] == "" and body["current"]["where"] == "local"
    assert _ask(admin_client, key)["reply"] == "予定はありません。"
    assert env["targets"] == [None]                                   # 今までどおり（手元の自動）


def test_choice_applies_to_that_device_only(admin_client, env):
    a, b = _pair(admin_client, "A"), _pair(admin_client, "B")
    r = _put(admin_client, a["key"], CLOUD)
    assert r.status_code == 200 and r.json()["current"]["where"] == "cloud"
    _ask(admin_client, a["key"])
    _ask(admin_client, b["key"])
    assert env["targets"][0][1] == CLOUD and env["targets"][1] is None   # B は変わらない
    assert admin_client.get("/api/v1/companion/device/models", headers=_auth(b["key"])).json()["current"]["id"] == ""
    status = admin_client.get("/api/v1/companion/device/status", headers=_auth(a["key"])).json()
    assert status["model"]["id"] == CLOUD and status["model"]["where"] == "cloud"
    assert _put(admin_client, a["key"], "").json()["current"]["id"] == ""   # 空で既定へ
    _ask(admin_client, a["key"])
    assert env["targets"][-1] is None


def test_unknown_model_is_422_and_nothing_changes(admin_client, env):
    paired = _pair(admin_client)
    assert _put(admin_client, paired["key"], "cloud:anthropic/claude-x").status_code == 422
    assert _put(admin_client, paired["key"], "no-such").status_code == 422
    with SessionLocal() as db:
        assert db.get(CompanionDevice, paired["device_id"]).model == ""


def test_secret_conversation_falls_back_to_local_with_a_note(admin_client, env):
    paired = _pair(admin_client)
    _put(admin_client, paired["key"], CLOUD)
    _ask(admin_client, paired["key"])
    with SessionLocal() as db:
        db.get(Conversation, db.get(CompanionDevice, paired["device_id"]).conversation_id).confidential_at = utcnow()
        db.commit()
    env["targets"].clear()
    body = _ask(admin_client, paired["key"])
    assert env["targets"] == [None]                                    # クラウドへは送らない
    assert body["reply"].startswith("この会話は手元のモデルで答えます。")
    # 手元のモデルを選んでいるなら、秘密の会話でもそのまま（一言は付かない）
    _put(admin_client, paired["key"], LOCAL)
    env["targets"].clear()
    assert not _ask(admin_client, paired["key"])["reply"].startswith("この会話")
    assert env["targets"][0][1] == LOCAL


def test_unusable_model_falls_back_with_a_note(admin_client, env, monkeypatch):
    paired = _pair(admin_client)
    _put(admin_client, paired["key"], CLOUD)
    monkeypatch.setattr(llm, "usable", lambda model: False)
    body = _ask(admin_client, paired["key"])
    assert env["targets"] == [None] and body["reply"].startswith("選んだモデルが使えないので、手元のモデルで答えます。")


def test_failure_while_answering_falls_back_to_local(admin_client, env):
    paired = _pair(admin_client)
    _put(admin_client, paired["key"], CLOUD)
    env["fail_cloud"] = True
    body = _ask(admin_client, paired["key"])
    assert [t is None for t in env["targets"]] == [False, True]        # クラウドで失敗 → 手元で再送
    assert body["reply"].startswith("選んだモデルが使えないので") and "予定はありません" in body["reply"]


def test_change_is_audited_and_screen_can_set_it(admin_client, env):
    paired = _pair(admin_client)
    _put(admin_client, paired["key"], LOCAL)
    listing = admin_client.get("/api/v1/companion/models").json()["models"]
    assert [m["id"] for m in listing] == ["", LOCAL, CLOUD]
    r = admin_client.put(f"/api/v1/companion/devices/{paired['device_id']}/model", json={"model": CLOUD}, headers=CSRF_HEADERS)
    assert r.status_code == 200 and r.json()["device"]["model"] == CLOUD
    assert admin_client.put(f"/api/v1/companion/devices/{paired['device_id']}/model", json={"model": "x"}, headers=CSRF_HEADERS).status_code == 422
    assert admin_client.put("/api/v1/companion/devices/none/model", json={"model": ""}, headers=CSRF_HEADERS).status_code == 404
    with SessionLocal() as db:
        rows = db.execute(select(AuditLog).where(AuditLog.action == "companion.model.set", AuditLog.resource_id == paired["device_id"])).scalars().all()
    assert len(rows) == 2
