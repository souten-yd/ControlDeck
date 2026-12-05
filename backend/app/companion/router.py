"""コンパニオン機器の API。

- 画面側（Cookie のセッション。CSRF あり）: `POST /companion/pairing-codes`（6 桁の番号を出す）・`GET /companion/devices`・
  `DELETE /companion/devices/{id}`（取り消し）。
- 機器側（`Authorization: Bearer cdk_…`。Cookie は見ない。CSRF の対象外）: `/companion/device/*`
  - `POST /pair`（番号 → 鍵。鍵は認証なし・番号が証明）
  - `POST /talk`（録音 → 文字 → 返事 → 読み上げの区切りの数）・`POST /ask`（文字で聞く）
  - `GET /turns/{turn}/speech/{n}`（読み上げの区切り。生 PCM s16le・24 kHz）
  - `GET /status`（時計の画面に出す小さな要約）・`GET /history`
"""
from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.companion import service, talk
from app.database import SessionLocal, get_db
from app.models import CompanionDevice, User
from app.security.deps import require_permission
from app.security.rate_limit import api_rate_limiter

router = APIRouter(prefix="/companion", tags=["companion"])

TALKS_PER_MINUTE = 12
MIN_TEXT_CHARS = 1
MAX_ASK_CHARS = 500


# ---------------------------------------------------------------- 画面側（持ち主）


@router.post("/pairing-codes", status_code=201)
def create_pairing_code(request: Request, user: User = Depends(require_permission("workflows.run")),
                        db: Session = Depends(get_db)):
    return service.issue_code(db, user, request)


@router.get("/devices")
def list_devices(user: User = Depends(require_permission("workflows.run")), db: Session = Depends(get_db)):
    rows = db.execute(select(CompanionDevice).where(CompanionDevice.user_id == user.id)
                      .order_by(CompanionDevice.created_at.desc())).scalars().all()
    return {"devices": [service.device_out(d) for d in rows]}


@router.delete("/devices/{device_id}", status_code=204)
def revoke_device(device_id: str, request: Request, user: User = Depends(require_permission("workflows.run")),
                  db: Session = Depends(get_db)):
    service.revoke(db, user, device_id, request)
    return Response(status_code=204)


# ---------------------------------------------------------------- 機器側


class PairBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(pattern=r"^\d{6}$")
    name: str = Field(default="StopWatch", max_length=64)
    firmware: str = Field(default="", max_length=32)


@router.post("/device/pair", status_code=201)
def device_pair(body: PairBody, request: Request, db: Session = Depends(get_db)):
    ok, wait = api_rate_limiter.check("companion-pair", request.client.host if request.client else "-", 20)
    if not ok:
        raise HTTPException(status_code=429, detail="組み付けの要求が多すぎます", headers={"Retry-After": str(wait)})
    return service.pair(db, body.code, body.name, body.firmware, request)


def _limit(ctx: service.DeviceContext) -> None:
    ok, wait = api_rate_limiter.check("companion-talk", ctx.device.id, TALKS_PER_MINUTE)
    if not ok:
        raise HTTPException(status_code=429, detail="話しかけが多すぎます。少し待ってください", headers={"Retry-After": str(wait)})


def _audit_talk(ctx: service.DeviceContext, kind: str, chars: int, result: str = "success") -> None:
    """機器ごとの監査。話した内容は入れない（会話に残る）。長さだけ。"""
    with SessionLocal() as db:
        audit.record(db, "companion.talk", username="(device)", resource_type="companion", resource_id=ctx.device.id,
                     result=result, metadata={"kind": kind, "chars": chars, "owner": ctx.user.id})


@router.post("/device/talk")
async def device_talk(request: Request, ctx: service.DeviceContext = Depends(service.current_device)):
    """録音（audio/wav か application/octet-stream の生 PCM s16le 16 kHz mono）を送る。"""
    _limit(ctx)
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > talk.MAX_PCM_BYTES + 4096:
        raise HTTPException(status_code=413, detail="録音は 30 秒までです")
    body = bytearray()
    async for part in request.stream():
        body += part
        if len(body) > talk.MAX_PCM_BYTES + 4096:
            raise HTTPException(status_code=413, detail="録音は 30 秒までです")
    wav = talk.to_wav(bytes(body), request.headers.get("content-type", ""))
    heard = await talk.transcribe(wav)
    said = str(heard.get("text", "")).strip()
    if not said:
        raise HTTPException(status_code=422, detail="音声を認識できませんでした")
    result = await talk.turn(ctx.device.id, ctx.user.id, ctx.device.name, said)
    await asyncio.to_thread(_audit_talk, ctx, "voice", len(said))
    return result | {"language": heard.get("language", "")}


class AskBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=MIN_TEXT_CHARS, max_length=MAX_ASK_CHARS)


@router.post("/device/ask")
async def device_ask(body: AskBody, ctx: service.DeviceContext = Depends(service.current_device)):
    """文字で聞く（録音の無い試験・文字入力の将来用）。"""
    _limit(ctx)
    result = await talk.turn(ctx.device.id, ctx.user.id, ctx.device.name, body.text.strip())
    await asyncio.to_thread(_audit_talk, ctx, "text", len(body.text))
    return result


@router.get("/device/turns/{turn_id}/speech/{index}")
async def device_speech(turn_id: str, index: int, ctx: service.DeviceContext = Depends(service.current_device)):
    pcm = await talk.speech_chunk(ctx.device.id, turn_id, index)
    return Response(content=pcm, media_type="application/octet-stream",
                    headers={"Cache-Control": "no-store", "X-Sample-Rate": str(talk.SPEECH_RATE), "X-Sample-Format": "s16le-mono"})


@router.get("/device/history")
async def device_history(ctx: service.DeviceContext = Depends(service.current_device)):
    return {"messages": await asyncio.to_thread(talk.history, ctx.device.id, ctx.user.id)}


@router.get("/device/status")
async def device_status(ctx: service.DeviceContext = Depends(service.current_device)):
    """時計の画面に出す小さな要約。ホームの要約（home/summary.build）を再利用し、持ち主の権限で見える分だけ。"""
    from app.home import summary

    body = await summary.build(ctx.user)
    sections = body["sections"]
    attention = sections.get("attention") or {"items": [], "total": 0}
    items = attention.get("items", [])
    jobs = sections.get("jobs") or {}
    messages = await asyncio.to_thread(talk.history, ctx.device.id, ctx.user.id, 1)
    last = next((m["text"] for m in reversed(messages) if m["role"] == "assistant"), "")
    now = time.time()
    offset = -time.timezone if not time.localtime(now).tm_isdst else -time.altzone
    return {
        "now": int(now), "utc_offset_min": offset // 60, "name": ctx.device.name,
        "attention": {"total": int(attention.get("total", 0)),
                      "top": str(items[0].get("title", ""))[:60] if items else "",
                      "level": str(items[0].get("level", "")) if items else ""},
        "jobs_running": int(jobs.get("running", 0)),
        "busy": bool(body.get("busy")), "last_reply": last[:120],
        "speech": await asyncio.to_thread(talk.tts_ready),
        "key_expires_at": service._aware(ctx.device.expires_at).isoformat(),
    }
