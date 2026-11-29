"""設定 →「画面表示」の入・切と使用量（settings.manage だけ。変更は監査に残す）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from app.audit import service as audit
from app.database import get_db
from app.display_power import service
from app.models import User
from app.security.deps import require_permission

router = APIRouter(prefix="/settings/display", tags=["settings"])


class DisplayBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


# def にして threadpool で動かす（subprocess・待ちが event loop を止めない。AGENTS.md ルール 9）。
@router.get("")
def get_display(user: User = Depends(require_permission("settings.manage"))):
    return service.status()


@router.put("")
def put_display(
    body: DisplayBody, request: Request,
    user: User = Depends(require_permission("settings.manage")), db=Depends(get_db),
):
    result = service.set_display(body.enabled)
    audit.record(
        db, "display.enable" if body.enabled else "display.disable",
        user=user, resource_type="settings", resource_id="display", request=request,
        result="success" if result["state"] in ("ok", "skipped") else "failure",
        metadata={"enabled": body.enabled, "state": result["state"], "message": result["message"]},
    )
    return result
