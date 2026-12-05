"""コンパニオン機器（M5Stack StopWatch）の口: app/companion/*。

目的:
- 組み付け: 6 桁の番号は 1 回・10 分だけ。番号の誤りが続くと全体で止まる（総当たりの防止）。鍵は 1 度だけ返し、DB には sha256 だけ。
- 鍵の範囲: 機器の鍵は /companion/device/* だけ。通常の API（会話の一覧・設定・ファイル・端末）には通らない。期限切れ・取り消しは 401。
- 話す: 録音 → 文字 → アシスタント → 返事と読み上げの区切り。機器の会話は機器ごとで、秘密の印が付いた会話は機器へ返さない。
- 守り: 機器の LLM は道具なしでローカルだけ（offline.local_target を通る）。
- 状態: ホームの要約を再利用した小さな要約（要対応の数・実行中の仕事・最後の返事）。
評価: 上の各点を API で確かめる（ASR・LLM・TTS は模擬。実機・実モデルは PR に記録）。
対象: route:ui-api-companion, route:companion-device, file:backend/app/companion/service.py, file:backend/app/companion/talk.py
根拠: 2026-12-05 利用者「ControlDeck のコンパニオンを作って M5 StopWatch に入れたい」。機器は LAN の外に持ち出せる小さな端末で、
鍵が盗まれても被害を会話と音声に閉じ、取り消せることが要る。
"""
from __future__ import annotations

import io
import wave
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.companion import service, talk
from app.database import SessionLocal
from app.models import AuditLog, ChatMessage, CompanionDevice, Conversation, utcnow
from tests.conftest import CSRF_HEADERS


def _wipe():
    from app.models import CompanionPairing

    with SessionLocal() as db:
        for model in (CompanionDevice, CompanionPairing):
            for row in db.execute(select(model)).scalars():
                db.delete(row)
        db.commit()


@pytest.fixture(autouse=True)
def _reset():
    service.reset_failures()
    from app.security.rate_limit import api_rate_limiter

    api_rate_limiter.clear()
    talk._turns.clear()
    _wipe()
    yield
    service.reset_failures()
    _wipe()


@pytest.fixture()
def fake_pipeline(monkeypatch):
    calls = {"said": []}

    async def transcribe(wav):
        return {"text": "今日の予定は", "language": "ja"}

    async def answer(said, past):
        calls["said"].append((said, list(past)))
        return "予定は特にありません。ゆっくりしてください。", "local-test"

    async def synth(text):
        return b"\x01\x00" * 100

    monkeypatch.setattr(talk, "transcribe", transcribe)
    monkeypatch.setattr(talk, "answer", answer)
    monkeypatch.setattr(talk, "tts_ready", lambda: True)
    monkeypatch.setattr(talk, "synthesize_pcm", synth)
    return calls


def _pair(admin_client, name="テスト機"):
    code = admin_client.post("/api/v1/companion/pairing-codes", headers=CSRF_HEADERS).json()["code"]
    r = admin_client.post("/api/v1/companion/device/pair", json={"code": code, "name": name, "firmware": "t1"})
    assert r.status_code == 201, r.text
    return r.json()


def _auth(key):
    return {"Authorization": f"Bearer {key}"}


def _pcm(seconds=1.0):
    return b"\x00\x01" * int(16000 * seconds)


def test_pairing_code_is_six_digits_once_and_key_is_hashed(admin_client):
    code = admin_client.post("/api/v1/companion/pairing-codes", headers=CSRF_HEADERS).json()
    assert len(code["code"]) == 6 and code["code"].isdigit() and code["expires_in"] == 600
    r = admin_client.post("/api/v1/companion/device/pair", json={"code": code["code"], "name": "A"})
    key = r.json()["key"]
    assert key.startswith("cdk_")
    again = admin_client.post("/api/v1/companion/device/pair", json={"code": code["code"], "name": "B"})
    assert again.status_code == 403
    with SessionLocal() as db:
        row = db.get(CompanionDevice, r.json()["device_id"])
        assert key not in row.key_hash and len(row.key_hash) == 64
        actions = [a.action for a in db.execute(select(AuditLog)).scalars().all()]
    assert "companion.code.issue" in actions and "companion.pair" in actions


def test_expired_code_is_refused(admin_client):
    code = admin_client.post("/api/v1/companion/pairing-codes", headers=CSRF_HEADERS).json()["code"]
    with SessionLocal() as db:
        from app.models import CompanionPairing

        for row in db.execute(select(CompanionPairing)).scalars():
            row.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert admin_client.post("/api/v1/companion/device/pair", json={"code": code}).status_code == 403


def test_wrong_codes_lock_pairing_for_everyone(admin_client):
    good = admin_client.post("/api/v1/companion/pairing-codes", headers=CSRF_HEADERS).json()["code"]
    bad = "000000" if good != "000000" else "111111"
    for _ in range(service.MAX_FAILURES):
        assert admin_client.post("/api/v1/companion/device/pair", json={"code": bad}).status_code == 403
    locked = admin_client.post("/api/v1/companion/device/pair", json={"code": good})
    assert locked.status_code == 429 and "Retry-After" in locked.headers


def test_device_key_cannot_use_normal_api(admin_client, fake_pipeline):
    key = _pair(admin_client)["key"]
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as bare:      # Cookie の無いクライアント。機器の鍵だけを持つ
        assert bare.get("/api/v1/companion/device/status", headers=_auth(key)).status_code == 200
        for path in ("/api/v1/chat/conversations", "/api/v1/home/summary", "/api/v1/speech/engines",
                     "/api/v1/companion/devices"):
            assert bare.get(path, headers=_auth(key)).status_code == 401, path
        assert bare.post("/api/v1/companion/pairing-codes", headers={**_auth(key), **CSRF_HEADERS}).status_code == 401
        assert bare.get("/api/v1/companion/device/status").status_code == 401
        assert bare.get("/api/v1/companion/device/status", headers=_auth("cdk_wrong")).status_code == 401


def test_revoked_and_expired_keys_are_refused(admin_client):
    paired = _pair(admin_client)
    key = paired["key"]
    assert admin_client.get("/api/v1/companion/device/status", headers=_auth(key)).status_code == 200
    expired = _pair(admin_client, "期限")
    with SessionLocal() as db:
        db.get(CompanionDevice, expired["device_id"]).expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert admin_client.get("/api/v1/companion/device/status", headers=_auth(expired["key"])).status_code == 401
    r = admin_client.delete(f"/api/v1/companion/devices/{paired['device_id']}", headers=CSRF_HEADERS)
    assert r.status_code == 204
    assert admin_client.get("/api/v1/companion/device/status", headers=_auth(key)).status_code == 401
    states = {d["id"]: d["state"] for d in admin_client.get("/api/v1/companion/devices").json()["devices"]}
    assert states[paired["device_id"]] == "revoked" and states[expired["device_id"]] == "expired"
    with SessionLocal() as db:
        assert "companion.revoke" in [a.action for a in db.execute(select(AuditLog)).scalars()]


def test_revoke_and_pairing_need_csrf_header(admin_client):
    assert admin_client.post("/api/v1/companion/pairing-codes").status_code == 403


def test_talk_runs_asr_assistant_and_returns_speech_chunks(admin_client, fake_pipeline):
    key = _pair(admin_client)["key"]
    r = admin_client.post("/api/v1/companion/device/talk", content=_pcm(), headers={**_auth(key), "content-type": "application/octet-stream"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["said"] == "今日の予定は" and "予定は" in body["reply"] and body["chunks"] >= 1 and body["speech"]
    pcm = admin_client.get(f"/api/v1/companion/device/turns/{body['turn']}/speech/0", headers=_auth(key))
    assert pcm.status_code == 200 and pcm.headers["x-sample-rate"] == "24000" and len(pcm.content) == 200
    assert admin_client.get(f"/api/v1/companion/device/turns/{body['turn']}/speech/99", headers=_auth(key)).status_code == 404
    hist = admin_client.get("/api/v1/companion/device/history", headers=_auth(key)).json()["messages"]
    assert [m["role"] for m in hist[-2:]] == ["user", "assistant"]
    status = admin_client.get("/api/v1/companion/device/status", headers=_auth(key)).json()
    assert status["last_reply"].startswith("予定は") and status["speech"] is True and "attention" in status
    with SessionLocal() as db:
        talks = [a for a in db.execute(select(AuditLog).where(AuditLog.action == "companion.talk")).scalars()]
        assert talks and "今日の予定" not in talks[-1].metadata_json     # 話した内容は監査に入れない


def test_other_device_cannot_fetch_speech(admin_client, fake_pipeline):
    a, b = _pair(admin_client, "A")["key"], _pair(admin_client, "B")["key"]
    turn = admin_client.post("/api/v1/companion/device/ask", json={"text": "こんにちは"}, headers=_auth(a)).json()["turn"]
    assert admin_client.get(f"/api/v1/companion/device/turns/{turn}/speech/0", headers=_auth(b)).status_code == 404


def test_wav_and_raw_pcm_are_accepted_and_bad_recordings_refused(admin_client, fake_pipeline):
    key = _pair(admin_client)["key"]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(_pcm())
    ok = admin_client.post("/api/v1/companion/device/talk", content=buf.getvalue(), headers={**_auth(key), "content-type": "audio/wav"})
    assert ok.status_code == 200
    assert admin_client.post("/api/v1/companion/device/talk", content=b"\x00" * 100, headers=_auth(key)).status_code == 422
    assert admin_client.post("/api/v1/companion/device/talk", content=b"\x00" * (talk.MAX_PCM_BYTES + 10_000),
                             headers=_auth(key)).status_code == 413


def test_confidential_conversation_is_not_returned_to_the_device(admin_client, fake_pipeline):
    paired = _pair(admin_client)
    key = paired["key"]
    admin_client.post("/api/v1/companion/device/ask", json={"text": "覚えて: 試験の言葉"}, headers=_auth(key))
    with SessionLocal() as db:
        conv_id = db.get(CompanionDevice, paired["device_id"]).conversation_id
        db.get(Conversation, conv_id).confidential_at = utcnow()
        db.commit()
    assert admin_client.get("/api/v1/companion/device/history", headers=_auth(key)).json()["messages"] == []
    admin_client.post("/api/v1/companion/device/ask", json={"text": "次の話"}, headers=_auth(key))
    past = fake_pipeline["said"][-1][1]
    assert past == []                                   # 秘密になった会話の履歴は LLM にも渡さない
    with SessionLocal() as db:
        assert db.get(CompanionDevice, paired["device_id"]).conversation_id != conv_id


def test_history_uses_only_device_messages(admin_client, fake_pipeline):
    paired = _pair(admin_client)
    key = paired["key"]
    admin_client.post("/api/v1/companion/device/ask", json={"text": "一つ目"}, headers=_auth(key))
    with SessionLocal() as db:
        conv_id = db.get(CompanionDevice, paired["device_id"]).conversation_id
        db.add(ChatMessage(id="x" * 32, conversation_id=conv_id, role="user", content="持ち主が PC から足した発言",
                           status="completed"))
        db.commit()
    admin_client.post("/api/v1/companion/device/ask", json={"text": "二つ目"}, headers=_auth(key))
    past = fake_pipeline["said"][-1][1]
    assert all("PC から" not in m["content"] for m in past) and any(m["content"] == "一つ目" for m in past)


def test_assistant_answer_uses_local_target_only(monkeypatch):
    """機器の LLM 呼び出しはローカルの行き先に限り、道具を渡さない（_llm は messages だけ）。"""
    import asyncio

    from app.security import offline
    from app.workflows import chat_router

    seen = {}

    def local_target(base_url, model):
        seen["target"] = (base_url, model)
        return "http://127.0.0.1:1/v1", "m"

    async def fake_llm(messages, base_url, model, api_key, **kw):
        seen["llm"] = (base_url, model, kw)
        return "<think>x</think>**はい**。了解です"

    monkeypatch.setattr(offline, "local_target", local_target)
    monkeypatch.setattr(chat_router, "_llm", fake_llm)
    reply, model = asyncio.run(talk.answer("こんにちは", []))
    assert reply == "はい。了解です" and seen["llm"][0] == "http://127.0.0.1:1/v1" and "tools" not in seen["llm"][2]


def test_split_sentences_and_clean_reply():
    chunks = talk.split_sentences("こんにちは。今日はいい天気ですね！" + "あ" * 130 + "。")
    assert 1 <= len(chunks) <= talk.MAX_CHUNKS and all(len(c) <= 100 for c in chunks)
    assert "```" not in talk.clean_reply("前\n```code```\n後")


def test_status_works_without_tts(admin_client, monkeypatch):
    key = _pair(admin_client)["key"]
    monkeypatch.setattr(talk, "tts_ready", lambda: False)
    body = admin_client.get("/api/v1/companion/device/status", headers=_auth(key)).json()
    assert body["speech"] is False and isinstance(body["now"], int) and body["jobs_running"] >= 0
