"""コンパニオン機器（M5Stack StopWatch など）の組み付けと鍵の管理。設計は docs/design-companion-stopwatch.md。

- 組み付け: ControlDeck の画面（アカウントの「コンパニオン機器」）で 6 桁の番号を出す（10 分・1 回）。機器がその番号を送ると、
  機器専用の鍵（`cdk_…`）を 1 度だけ返す。DB には sha256 しか残さない。番号は 5 回間違えると 10 分、全体で止める（総当たりを防ぐ）。
- 鍵: 期限（既定 90 日）と取り消しがある。権限は機器の口 `/companion/device/*`（話す・状態・履歴）だけ。通常の API（会話・設定・
  ファイル・端末）は Cookie のセッションしか見ないので、機器の鍵では通らない。
- 監査: 番号の発行・組み付け・取り消し・期限切れで拒んだことを機器ごとに残す。話した内容は監査に入れない（会話に残る）。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.database import get_db
from app.models import CompanionDevice, CompanionPairing, User
from app.security.deps import user_permissions

CODE_TTL = timedelta(minutes=10)
KEY_TTL = timedelta(days=90)
KEY_PREFIX = "cdk_"
MAX_DEVICES_PER_USER = 5
MAX_FAILURES = 5
LOCKOUT_SECONDS = 600
SEEN_INTERVAL = timedelta(seconds=60)
# 機器が使う権限。アシスタントの会話（と音声）だけ。持ち主がこれを持たなくなったら機器も使えない
DEVICE_PERMISSION = "workflows.run"

_lock = threading.Lock()
_failures: list[float] = []        # 組み付けの番号の誤り（全体。番号は誰が出したか分からないので全体で数える）


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def reset_failures() -> None:
    with _lock:
        _failures.clear()


def _locked_seconds() -> int:
    now = time.monotonic()
    with _lock:
        recent = [t for t in _failures if now - t < LOCKOUT_SECONDS]
        _failures[:] = recent
        if len(recent) >= MAX_FAILURES:
            return int(LOCKOUT_SECONDS - (now - recent[0])) + 1
    return 0


def _fail() -> None:
    with _lock:
        _failures.append(time.monotonic())


def issue_code(db: Session, user: User, request: Request | None = None) -> dict:
    """組み付けの番号を出す。この人の未使用の番号は無効にして 1 つだけにする。"""
    active = db.execute(select(CompanionDevice).where(
        CompanionDevice.user_id == user.id, CompanionDevice.revoked_at.is_(None))).scalars().all()
    if len([d for d in active if _aware(d.expires_at) > _now()]) >= MAX_DEVICES_PER_USER:
        raise HTTPException(status_code=409, detail=f"機器は {MAX_DEVICES_PER_USER} 台までです。使わない機器を取り消してください")
    for old in db.execute(select(CompanionPairing).where(
            CompanionPairing.user_id == user.id, CompanionPairing.used_at.is_(None))).scalars().all():
        db.delete(old)
    for _ in range(20):
        code = f"{secrets.randbelow(1_000_000):06d}"
        if db.execute(select(CompanionPairing).where(CompanionPairing.code_hash == _hash(code))).scalar_one_or_none() is None:
            break
    else:  # pragma: no cover - 衝突が 20 回続くことはない
        raise HTTPException(status_code=503, detail="番号を作れませんでした。もう一度")
    now = _now()
    db.add(CompanionPairing(user_id=user.id, code_hash=_hash(code), created_at=now, expires_at=now + CODE_TTL))
    db.commit()
    audit.record(db, "companion.code.issue", user=user, resource_type="companion", request=request)
    return {"code": code, "expires_in": int(CODE_TTL.total_seconds())}


def pair(db: Session, code: str, name: str, firmware: str, request: Request) -> dict:
    """番号を確かめて機器の鍵を作る。値は返す 1 度だけ。"""
    wait = _locked_seconds()
    if wait:
        audit.record(db, "companion.pair", username="(device)", resource_type="companion", result="denied", request=request,
                     metadata={"reason": "locked"})
        raise HTTPException(status_code=429, detail=f"番号の誤りが続いたため、組み付けを {wait} 秒止めています",
                            headers={"Retry-After": str(wait)})
    row = db.execute(select(CompanionPairing).where(CompanionPairing.code_hash == _hash(code))).scalar_one_or_none()
    if row is None or row.used_at is not None or _aware(row.expires_at) <= _now():
        _fail()
        audit.record(db, "companion.pair", username="(device)", resource_type="companion", result="denied", request=request,
                     metadata={"reason": "bad_code"})
        raise HTTPException(status_code=403, detail="番号が違うか、期限が切れています")
    user = db.get(User, row.user_id)
    if user is None or not user.is_active or DEVICE_PERMISSION not in user_permissions(user):
        raise HTTPException(status_code=403, detail="この利用者は機器を使えません")
    row.used_at = _now()
    key, device = _new_device(db, user, name, firmware, request)
    audit.record(db, "companion.pair", user=user, resource_type="companion", resource_id=device.id, request=request,
                 metadata={"name": device.name, "firmware": device.firmware})
    return {"key": key, "device_id": device.id, "expires_at": device.expires_at.isoformat()}


def register_direct(db: Session, user: User, name: str, firmware: str, request: Request | None = None) -> tuple[str, CompanionDevice]:
    """番号を使わずに鍵を作る（持ち主が画面から、USB でつないだ機器へ直接書き込むとき）。台数の上限は番号のときと同じ。"""
    active = db.execute(select(CompanionDevice).where(
        CompanionDevice.user_id == user.id, CompanionDevice.revoked_at.is_(None))).scalars().all()
    if len([d for d in active if _aware(d.expires_at) > _now()]) >= MAX_DEVICES_PER_USER:
        raise HTTPException(status_code=409, detail=f"機器は {MAX_DEVICES_PER_USER} 台までです。使わない機器を取り消してください")
    key, device = _new_device(db, user, name, firmware, request)
    audit.record(db, "companion.pair", user=user, resource_type="companion", resource_id=device.id, request=request,
                 metadata={"name": device.name, "firmware": device.firmware, "via": "usb"})
    return key, device


def active_names(db: Session, user: User, exclude_id: str | None = None) -> list[str]:
    """その利用者の使える機器（取り消し済み・期限切れを除く）の名前。exclude_id の機器は数えない。"""
    rows = db.execute(select(CompanionDevice).where(
        CompanionDevice.user_id == user.id, CompanionDevice.revoked_at.is_(None))).scalars().all()
    return [d.name for d in rows if d.id != exclude_id and _aware(d.expires_at) > _now()]


def _new_device(db: Session, user: User, name: str, firmware: str, request: Request | None) -> tuple[str, CompanionDevice]:
    key = KEY_PREFIX + secrets.token_urlsafe(32)
    now = _now()
    device = CompanionDevice(
        id=uuid.uuid4().hex, user_id=user.id, name=(name.strip() or "StopWatch")[:64], key_hash=_hash(key),
        created_at=now, expires_at=now + KEY_TTL, last_seen_at=now,
        last_ip=(request.client.host if request and request.client else "")[:64], firmware=firmware[:32])
    db.add(device)
    db.commit()
    return key, device


def device_out(d: CompanionDevice) -> dict:
    expires = _aware(d.expires_at)
    state = "revoked" if d.revoked_at else "expired" if expires <= _now() else "active"
    return {"id": d.id, "name": d.name, "kind": d.kind, "state": state, "created_at": d.created_at.isoformat(),
            "expires_at": expires.isoformat(), "last_seen_at": d.last_seen_at.isoformat() if d.last_seen_at else "",
            "last_ip": d.last_ip, "firmware": d.firmware, "model": d.model or "", "voice": d.voice or "", "speech_rate": float(d.speech_rate or 0.0), "update_requested": d.update_requested_at is not None}


def revoke(db: Session, user: User, device_id: str, request: Request | None = None) -> None:
    device = db.get(CompanionDevice, device_id)
    if device is None or device.user_id != user.id:
        raise HTTPException(status_code=404, detail="機器が見つかりません")
    if device.revoked_at is None:
        device.revoked_at = _now()
        db.commit()
    audit.record(db, "companion.revoke", user=user, resource_type="companion", resource_id=device.id, request=request)


class DeviceContext:
    """機器の鍵で認証した結果。`user` は持ち主（権限は機器の口で使う分だけ見る）。"""

    def __init__(self, device: CompanionDevice, user: User) -> None:
        self.device = device
        self.user = user


def current_device(request: Request, db: Session = Depends(get_db)) -> DeviceContext:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.startswith(KEY_PREFIX):
        raise HTTPException(status_code=401, detail="機器の鍵が必要です")
    device = db.execute(select(CompanionDevice).where(CompanionDevice.key_hash == _hash(token))).scalar_one_or_none()
    # 定数時間で照合（DB の一致のあとの念押し）
    if device is None or not hmac.compare_digest(device.key_hash, _hash(token)):
        raise HTTPException(status_code=401, detail="機器の鍵が違います")
    if device.revoked_at is not None:
        raise HTTPException(status_code=401, detail="この機器は取り消されました。組み付けをやり直してください")
    if _aware(device.expires_at) <= _now():
        audit.record(db, "companion.denied", resource_type="companion", resource_id=device.id, result="denied",
                     request=request, metadata={"reason": "expired"}, username="(device)")
        raise HTTPException(status_code=401, detail="機器の鍵の期限が切れました。組み付けをやり直してください")
    user = db.get(User, device.user_id)
    if user is None or not user.is_active or DEVICE_PERMISSION not in user_permissions(user):
        raise HTTPException(status_code=403, detail="この機器の持ち主は、いまアシスタントを使えません")
    seen = _aware(device.last_seen_at)
    if seen is None or _now() - seen > SEEN_INTERVAL:
        device.last_seen_at = _now()
        device.last_ip = (request.client.host if request.client else "")[:64]
        db.commit()
    return DeviceContext(device, user)
