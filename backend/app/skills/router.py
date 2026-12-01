"""推奨スキルの導入・更新・無効化・削除と、取り込み → 検査の結果 → 許可（管理者だけ。settings.manage）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from sqlalchemy.orm import Session

from app.audit import service as audit
from app.database import get_db
from app.models import User
from app.security.deps import require_permission
from app.skills import registry

router = APIRouter(prefix="/skills", tags=["skills"])


class SkillActionBody(BaseModel):
    action: str = Field(pattern="^(install|update|enable|disable|remove)$")


class ApproveBody(BaseModel):
    # 要確認のとき、所見を読んだ上で許可する印。合格には要らず、不合格には効かない（断る）。
    acknowledge: bool = False


def _fail(exc: registry.SkillError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


@router.get("")
def list_skills(user: User = Depends(require_permission("settings.manage"))):
    return {"items": registry.list_skills()}


@router.post("/{skill_id}/intake")
def intake(
    skill_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("settings.manage")),
):
    """隔離の置き場へ取り込んで静的に検査する。導入はしない。"""
    try:
        result = registry.intake(skill_id, by=user.username)
    except registry.SkillError as exc:
        raise _fail(exc) from exc
    audit.record(db, "skill.intake", user=user, resource_type="skill", resource_id=skill_id, request=request,
                 metadata={"verdict": result.get("verdict"), "tree_sha256": result.get("tree_sha256"),
                           "ref": result.get("ref")})
    return result


@router.get("/{skill_id}/scan")
def scan_result(
    skill_id: str,
    files: bool = False,
    user: User = Depends(require_permission("settings.manage")),
):
    """隔離の置き場にある検査の結果（所見はファイルと行つき）。"""
    try:
        return registry.scan_result(skill_id, files=files)
    except registry.SkillError as exc:
        raise _fail(exc) from exc


@router.post("/{skill_id}/approve")
def approve(
    skill_id: str,
    body: ApproveBody,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("settings.manage")),
):
    """検査を通った隔離の中身を導入する。不合格は断る。要確認は acknowledge が要る。"""
    try:
        result = registry.approve(skill_id, acknowledge=body.acknowledge, by=user.username)
    except registry.SkillError as exc:
        raise _fail(exc) from exc
    audit.record(db, "skill.approve", user=user, resource_type="skill", resource_id=skill_id, request=request,
                 metadata={"acknowledged": body.acknowledge, "tree_sha256": result.get("tree_sha256")})
    return result


@router.post("/{skill_id}")
def apply(
    skill_id: str,
    body: SkillActionBody,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("settings.manage")),
):
    try:
        if body.action in {"install", "update"}:
            # 更新は入れ直しと同じ。版ごとに別の場所へ置くので、失敗しても
            # 前のものが残る。
            result = registry.install(skill_id, by=user.username)
        elif body.action == "enable":
            result = registry.set_enabled(skill_id, True)
        elif body.action == "disable":
            result = registry.set_enabled(skill_id, False)
        else:
            result = registry.remove(skill_id)
    except registry.SkillError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.record(db, f"skill.{body.action}", user=user, resource_type="skill",
                 resource_id=skill_id, request=request)
    return result
