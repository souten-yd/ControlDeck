"""監査ログ記録。秘密値を metadata に含めないこと。"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, User

logger = logging.getLogger("control_deck.audit")

# Add-on の定常の呼び出し（token の照会・Job の途中経過・lease の延長・橋の呼び出し）。成功は 1 件ずつ残さず、
# 時間ごとの件数に集計する（2026-11-29 監査: 記録の 96% がこれで、本物の管理操作が埋もれ、肥大していた）。
# 失敗・拒否・Job の終了（terminal_status あり）は今までどおり 1 件ずつ残す。
ROUTINE_SUCCESS_ACTIONS = frozenset({
    "addon.runtime.token.introspect", "addon.runtime.job.update", "addon.runtime.resource.lease.renew", "addon.bridge",
})
_aggregate_lock = threading.Lock()


def is_routine(action: str, result: str, metadata: dict | None) -> bool:
    if action not in ROUTINE_SUCCESS_ACTIONS or result != "success":
        return False
    return not (action == "addon.runtime.job.update" and (metadata or {}).get("terminal_status"))


def _record_aggregate(db: Session, action: str, *, user: User | None, username: str, resource_type: str) -> None:
    """(行為・利用者・時間) ごとに 1 行。resource_id は hour:<UTC の時刻>、metadata に件数。"""
    name = user.username if user else username
    hour = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H")
    resource_id = f"hour:{hour}"
    with _aggregate_lock:
        row = db.execute(select(AuditLog).where(
            AuditLog.action == action, AuditLog.username == name, AuditLog.resource_id == resource_id, AuditLog.result == "success",
        )).scalars().first()
        if row is None:
            db.add(AuditLog(user_id=user.id if user else None, username=name, action=action, resource_type=resource_type,
                            resource_id=resource_id, result="success",
                            metadata_json=json.dumps({"aggregated": True, "hour": hour, "count": 1}, ensure_ascii=False)))
        else:
            data = json.loads(row.metadata_json or "{}")
            data["count"] = int(data.get("count", 0)) + 1
            row.metadata_json = json.dumps(data, ensure_ascii=False)
        db.commit()


def record(
    db: Session,
    action: str,
    *,
    user: User | None = None,
    username: str = "",
    resource_type: str = "",
    resource_id: str = "",
    result: str = "success",
    request: Request | None = None,
    metadata: dict | None = None,
) -> None:
    if is_routine(action, result, metadata):
        _record_aggregate(db, action, user=user, username=username, resource_type=resource_type)
        return
    ip = ""
    ua = ""
    if request is not None:
        ip = request.client.host if request.client else ""
        ua = request.headers.get("user-agent", "")[:256]
    entry = AuditLog(
        user_id=user.id if user else None,
        username=user.username if user else username,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id),
        result=result,
        ip_address=ip,
        user_agent=ua,
        metadata_json=json.dumps(metadata or {}, ensure_ascii=False),
    )
    db.add(entry)
    db.commit()
    logger.info("audit action=%s user=%s result=%s resource=%s/%s", action, entry.username, result, resource_type, resource_id)
