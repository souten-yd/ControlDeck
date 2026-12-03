"""RunPod（外部の GPU）の設定と管理の API。設計は models_mgmt/runpod.py。

- 設定・同期・Pod の操作は settings.manage、読むだけ（概要）は terminal.use（Nexarch の RunPod のタイルが読む）。
- API キーは暗号化して保存し、返さない（「設定済み」だけ）・監査にも残さない（変えた項目の名前だけ）。
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.database import get_db
from app.models import User
from app.models_mgmt import runpod
from app.security.deps import require_permission

router = APIRouter(prefix="/runpod", tags=["runpod"])
MANAGE = Depends(require_permission("settings.manage"))
USE = Depends(require_permission("terminal.use"))


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_key: str | None = Field(default=None, max_length=300, repr=False)
    clear_key: bool = False
    daily_limit_usd: float | None = Field(default=None, ge=0, le=100000)
    idle_stop_min: int | None = Field(default=None, ge=1, le=1440)
    cold_start_wait_s: int | None = Field(default=None, ge=30, le=1800)


class PodAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(pattern="^(start|stop)$")


def _fail(exc: Exception, status: int = 422):
    raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.get("")
async def get_status(user: User = USE):
    """鍵の有無・設定・ブロックの状態（RunPod へは問い合わせない）。"""
    return await asyncio.to_thread(runpod.public_status)


@router.get("/overview")
async def get_overview(refresh: bool = True, user: User = USE):
    return await runpod.overview(refresh=refresh)


@router.put("/settings")
async def put_settings(body: SettingsBody, request: Request, db: Session = Depends(get_db), user: User = MANAGE):
    fields = body.model_fields_set
    try:
        saved, changed = await asyncio.to_thread(
            runpod.update_settings, api_key_value=body.api_key, clear_key=body.clear_key,
            daily_limit_usd=body.daily_limit_usd if "daily_limit_usd" in fields else "keep",
            idle_stop_min=body.idle_stop_min, cold_start_wait_s=body.cold_start_wait_s)
    except runpod.RunpodError as exc:
        audit.record(db, "runpod.settings", user=user, resource_type="runpod", result="denied", request=request,
                     metadata={"reason": str(exc)})
        _fail(exc)
    audit.record(db, "runpod.settings", user=user, resource_type="runpod", request=request, metadata={"changed": changed})
    return {**saved, **runpod.public_status()}


@router.post("/verify")
async def verify(request: Request, db: Session = Depends(get_db), user: User = MANAGE):
    try:
        result = await runpod.verify()
    except runpod.RunpodError as exc:
        audit.record(db, "runpod.verify", user=user, resource_type="runpod", result="denied", request=request,
                     metadata={"reason": str(exc)})
        _fail(exc)
    audit.record(db, "runpod.verify", user=user, resource_type="runpod", request=request)
    return result


@router.post("/sync")
async def sync(request: Request, db: Session = Depends(get_db), user: User = MANAGE):
    try:
        result = await runpod.sync_nodes()
    except runpod.RunpodError as exc:
        _fail(exc)
    audit.record(db, "runpod.sync", user=user, resource_type="runpod", request=request,
                 metadata={"added": result["added"], "removed": result["removed"]})
    return result


@router.post("/endpoints/{endpoint_id}/models")
async def refresh_models(endpoint_id: str, request: Request, db: Session = Depends(get_db), user: User = MANAGE):
    """`/v1/models` でモデルを確かめる（worker が起きる＝冷えた起動 1 回分の課金）。"""
    try:
        ids = await runpod.refresh_models(endpoint_id)
    except runpod.RunpodError as exc:
        _fail(exc)
    audit.record(db, "runpod.models_refresh", user=user, resource_type="runpod", resource_id=endpoint_id, request=request)
    return {"models": ids}


@router.post("/pods/{pod_id}/action")
async def pod_action(pod_id: str, body: PodAction, request: Request, db: Session = Depends(get_db), user: User = MANAGE):
    try:
        result = await runpod.pod_action(pod_id, body.action)
    except runpod.RunpodError as exc:
        audit.record(db, f"runpod.pod.{body.action}", user=user, resource_type="runpod_pod", resource_id=pod_id,
                     result="denied", request=request, metadata={"reason": str(exc)})
        _fail(exc, 409 if "上限" in str(exc) else 422)
    audit.record(db, f"runpod.pod.{body.action}", user=user, resource_type="runpod_pod", resource_id=pod_id, request=request)
    return result


@router.post("/pods/{pod_id}/touch")
async def touch(pod_id: str, user: User = MANAGE):
    """使っている印（自動停止の時計を戻す）。"""
    await asyncio.to_thread(runpod.touch_pod, pod_id)
    return {"ok": True}
