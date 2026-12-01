"""推奨スキルの導入・更新・無効化・削除と、取り込み → 検査の結果 → 許可（管理者だけ。settings.manage）。"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from sqlalchemy.orm import Session

from app.audit import service as audit
from app.database import get_db
from app.models import User
from app.security.deps import require_permission
from app.skills import checks, registry

router = APIRouter(prefix="/skills", tags=["skills"])


class SkillActionBody(BaseModel):
    action: str = Field(pattern="^(install|update|enable|disable|remove)$")


class ApproveBody(BaseModel):
    # 要確認のとき、所見を読んだ上で許可する印。合格には要らず、不合格には効かない（断る）。
    acknowledge: bool = False
    # 許可の範囲（どの担い手に使わせるか・台本も渡すか）。省くと既定（OpenCode・箱の CLI・AI アシスタント。台本は合格なら入・要確認なら切）
    scope: list[str] | None = None
    scripts: bool | None = None


class DeepCheckBody(BaseModel):
    cli: str = Field(pattern="^(claude|codex)$")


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
        result = registry.scan_result(skill_id, files=files)
    except registry.SkillError as exc:
        raise _fail(exc) from exc
    result["jobs"] = checks.progress_of(skill_id)
    return result


@router.get("/{skill_id}/file")
def file_view(
    skill_id: str,
    path: str,
    user: User = Depends(require_permission("settings.manage")),
):
    """スキルの 1 ファイルの中身（読むだけ。見えない文字は印を付けて返す）。"""
    try:
        return registry.file_view(skill_id, path)
    except registry.SkillError as exc:
        raise _fail(exc) from exc


async def _start(kind: str, skill_id: str, title: str, run, request: Request, db: Session, user: User, **meta) -> dict:
    """重い検査を Job として始める（同じ検査は同時に 1 つ）。"""
    from app.jobs import service as jobs

    try:
        await asyncio.to_thread(registry.layer_input, skill_id)          # 取り込み済み・中身が変わっていないことを先に確かめる
        checks.begin(skill_id, kind, by=user.username)
    except registry.SkillError as exc:
        raise _fail(exc) from exc
    try:
        job = jobs.create(f"skills.{kind}", title, run, owner_user_id=user.id)
    except Exception:
        checks.PROGRESS[skill_id][kind]["running"] = False
        raise
    checks.PROGRESS[skill_id][kind]["job_id"] = job.id
    audit.record(db, f"skill.scan_{kind}" if kind != "deep" else "skill.deep_check", user=user, resource_type="skill",
                 resource_id=skill_id, request=request, metadata={"phase": "start", "job_id": job.id, **meta})
    return {"job_id": job.id}


@router.post("/{skill_id}/scan/llm")
async def scan_llm(skill_id: str, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_permission("settings.manage"))):
    """ローカル LLM に全部の文字を読ませる（Job。いま載っているモデルだけを使い、載っていなければ載るのを待つ）。"""
    async def run(job):
        return await checks.run_llm(job, skill_id, user.username)

    return await _start("llm", skill_id, f"スキルの読み取り検査: {skill_id}", run, request, db, user)


@router.post("/{skill_id}/scan/box")
async def scan_box(skill_id: str, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_permission("settings.manage"))):
    """台本を箱（ネットワークなし）の中で試す（Job）。"""
    async def run(job):
        return await checks.run_box(job, skill_id, user.username)

    return await _start("box", skill_id, f"スキルの箱の試し: {skill_id}", run, request, db, user)


@router.post("/{skill_id}/deep-check")
async def deep_check_start(skill_id: str, body: DeepCheckBody, request: Request, db: Session = Depends(get_db),
                           user: User = Depends(require_permission("settings.manage"))):
    """精密検査（不合格のときだけ）。担い手（Claude か Codex。定額の CLI を箱の中で・API キーなし）に全部の中身を読ませる。
    公開の出どころのスキルだけ・送る前に守る資料の関所を通す（設計書 8.6）。"""
    async def run(job):
        return await checks.run_deep(job, skill_id, body.cli, user.username)

    return await _start("deep", skill_id, f"スキルの精密検査（{body.cli}）: {skill_id}", run, request, db, user, cli=body.cli)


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
        result = registry.approve(skill_id, acknowledge=body.acknowledge, by=user.username, scope=body.scope,
                                  scripts=body.scripts)
    except registry.SkillError as exc:
        raise _fail(exc) from exc
    audit.record(db, "skill.approve", user=user, resource_type="skill", resource_id=skill_id, request=request,
                 metadata={"acknowledged": body.acknowledge, "tree_sha256": result.get("tree_sha256"),
                           "grants": result.get("grants")})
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
