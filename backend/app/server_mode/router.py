"""設定 →「サーバーモード」（settings.manage だけ。変更は監査に残す）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from app.audit import service as audit
from app.database import get_db
from app.models import User
from app.security.deps import require_permission
from app.server_mode import leftovers, service

router = APIRouter(prefix="/settings/server-mode", tags=["settings"])


class ModeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


# def にして threadpool で動かす（subprocess・待ちが event loop を止めない。AGENTS.md ルール 9）。
@router.get("")
def get_server_mode(user: User = Depends(require_permission("settings.manage"))):
    return service.status()


@router.put("")
def put_server_mode(body: ModeBody, request: Request,
                    user: User = Depends(require_permission("settings.manage")), db=Depends(get_db)):
    result = service.set_server_mode(body.enabled)
    audit.record(
        db, "server_mode.enable" if body.enabled else "server_mode.disable",
        user=user, resource_type="settings", resource_id="server-mode", request=request,
        result="success" if result["state"] in ("ok", "skipped") else "failure",
        metadata={"enabled": body.enabled, "state": result["state"], "message": result["message"]},
    )
    return result


@router.post("/leftovers/cleanup")
def cleanup_leftovers(request: Request, user: User = Depends(require_permission("settings.manage")), db=Depends(get_db)):
    result = leftovers.cleanup()
    audit.record(db, "server_mode.cleanup", user=user, resource_type="settings", resource_id="server-mode",
                 request=request, result="success" if not result["remaining"] else "failure", metadata=result)
    return {**result, "leftovers": leftovers.summary()}
