"""推論ノード（登録した別の機械）の API。登録・変更・削除・信頼の昇格は settings.manage で、すべて監査に残す（鍵の値は残さない・返さない）。

設計は models_mgmt/nodes.py の docstring。trust を home_lan（手元）にするのは trust_ack（利用者の明示）がある要求だけ。
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.audit import service as audit
from app.database import get_db
from app.models import User
from app.models_mgmt import node_router, node_wake, nodes
from app.security.deps import require_permission

router = APIRouter(prefix="/inference-nodes", tags=["inference-nodes"])
MANAGE = Depends(require_permission("settings.manage"))
VIEW = Depends(require_permission("system.view"))


class NodeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60)
    base_url: str = Field(min_length=1, max_length=300)
    api_key: str = Field(default="", max_length=500, repr=False)
    kind: str = "linux"
    trust: str = "external"
    trust_ack: bool = False
    slots: int = Field(default=0, ge=0, le=64)
    on_demand: bool = False
    tunnel: str = Field(default="", max_length=20)
    id: str = Field(default="", max_length=31)
    power: dict | None = None
    tls_fingerprint: str | None = Field(default=None, max_length=120)


class NodePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=60)
    base_url: str | None = Field(default=None, max_length=300)
    api_key: str | None = Field(default=None, max_length=500, repr=False)
    clear_key: bool = False
    kind: str | None = None
    trust: str | None = None
    trust_ack: bool = False
    slots: int | None = Field(default=None, ge=0, le=64)
    on_demand: bool | None = None
    tunnel: str | None = Field(default=None, max_length=20)
    enabled: bool | None = None
    power: dict | None = None
    tls_fingerprint: str | None = Field(default=None, max_length=120)


class NodeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chat_main_node: str = Field(default="", max_length=31)


def _out() -> dict:
    local = nodes.local_view()
    local.update({"status": "up", "has_key": False, "enabled": True, "base_url": "", "effective_trust": "local",
                  "trust_reason": "", "on_demand": False, "slots": 0, "secure_transport": True, "latency_ms": None})
    return {"local": local, "nodes": [nodes.view(n) for n in nodes.list_nodes()], "settings": nodes.settings(),
            "decisions": node_router.decisions()}


@router.get("")
async def list_all(user: User = VIEW):
    return await asyncio.to_thread(_out)


@router.get("/capacity")
async def capacity(user: User = VIEW):
    """ノードごとの空き枠 {node_id・trust・kind・models・slots_total・slots_busy・latency_ms・healthy}。"""
    return {"nodes": await asyncio.to_thread(nodes.capacity)}


@router.post("", status_code=201)
async def create(body: NodeCreate, request: Request, db: Session = Depends(get_db), user: User = MANAGE):
    try:
        node = await asyncio.to_thread(nodes.create, name=body.name, base_url=body.base_url, api_key=body.api_key,
                                       kind=body.kind, trust=body.trust, trust_ack=body.trust_ack, slots=body.slots,
                                       on_demand=body.on_demand, tunnel=body.tunnel, node_id=body.id, username=user.username,
                                       power=body.power, tls_fingerprint=body.tls_fingerprint or "")
    except nodes.NodeError as exc:
        audit.record(db, "inference_node.create", user=user, resource_type="inference_node", result="denied",
                     request=request, metadata={"base_url": body.base_url[:200], "reason": str(exc)})
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    audit.record(db, "inference_node.create", user=user, resource_type="inference_node", resource_id=node["id"],
                 request=request, metadata={"base_url": node["base_url"], "kind": node["kind"], "trust": node["trust"],
                                            "has_key": bool(node["key"])})
    await nodes.probe(node)           # 登録の直後に 1 回確かめて、モデルの一覧と状態を出す
    return nodes.view(nodes.get(node["id"]) or node)


@router.patch("/{node_id}")
async def patch(node_id: str, body: NodePatch, request: Request, db: Session = Depends(get_db), user: User = MANAGE):
    data = body.model_dump(exclude_unset=True)
    try:
        node, changed = await asyncio.to_thread(nodes.update, node_id, data, username=user.username)
    except nodes.NodeError as exc:
        audit.record(db, "inference_node.update", user=user, resource_type="inference_node", resource_id=node_id,
                     result="denied", request=request, metadata={"reason": str(exc)})
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    # 鍵・宛先・信頼の変更は重要な操作。値は残さず、変えた項目の名前だけ残す
    audit.record(db, "inference_node.trust" if "trust" in changed else "inference_node.update", user=user,
                 resource_type="inference_node", resource_id=node_id, request=request,
                 metadata={"changed": changed, **({"trust": node["trust"]} if "trust" in changed else {})})
    if {"base_url", "key", "enabled", "tls_fingerprint"} & set(changed):
        await nodes.probe(node)
    return nodes.view(nodes.get(node_id) or node)


@router.delete("/{node_id}")
async def remove(node_id: str, request: Request, db: Session = Depends(get_db), user: User = MANAGE):
    try:
        await asyncio.to_thread(nodes.delete, node_id)
    except nodes.NodeError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    audit.record(db, "inference_node.delete", user=user, resource_type="inference_node", resource_id=node_id, request=request)
    return {"ok": True}


@router.post("/{node_id}/probe")
async def probe_now(node_id: str, user: User = MANAGE):
    node = await asyncio.to_thread(nodes.get, node_id)
    if node is None:
        raise HTTPException(status_code=404, detail="登録されていないノードです")
    result = await nodes.probe(node)
    return {"result": {k: v for k, v in result.items() if k != "models"}, "node": nodes.view(nodes.get(node_id) or node)}


@router.post("/{node_id}/wake", status_code=202)
async def wake_now(node_id: str, request: Request, db: Session = Depends(get_db), user: User = MANAGE):
    """Wake-on-LAN で起こす（待たずに 202 を返し、起きるまでの確認は裏で続ける。画面は status=waking を見る）。"""
    node = await asyncio.to_thread(nodes.get, node_id)
    if node is None:
        raise HTTPException(status_code=404, detail="登録されていないノードです")
    view = nodes.view(node)
    if view["status"] == "up":
        raise HTTPException(status_code=409, detail="すでに起きています")
    try:
        node_wake.target_of(node)          # MAC・送り先の検査（通らなければここで 422）
    except node_wake.WakeError as exc:
        audit.record(db, "inference_node.wake", user=user, resource_type="inference_node", resource_id=node_id,
                     result="denied", request=request, metadata={"reason": str(exc)})
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    audit.record(db, "inference_node.wake", user=user, resource_type="inference_node", resource_id=node_id, request=request)
    node_wake.start(node)
    return nodes.view(nodes.get(node_id) or node)


@router.put("/settings")
async def put_settings(body: NodeSettings, request: Request, db: Session = Depends(get_db), user: User = MANAGE):
    try:
        saved = await asyncio.to_thread(nodes.set_chat_main, body.chat_main_node)
    except nodes.NodeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    audit.record(db, "inference_node.settings", user=user, resource_type="inference_node", request=request,
                 metadata={"chat_main_node": saved["chat_main_node"]})
    return saved
