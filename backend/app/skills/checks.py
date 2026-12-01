"""取り込んだスキルの重い検査（ローカル LLM の読み取り・箱の試し・精密検査）を Job として動かす（設計書 8 章・段 2・2b）。

- 取り込み（`registry.intake`）と静的な検査は速いので、その場で済む。ここは分単位かかるものだけ。
- 結果は `registry.store_layer` が隔離の記録（record.json）へ書き、判定を合成する（`scan/combine.py`）。検査している間に
  取り込み直されたら、古い結果は捨てる（ハッシュが合わない）。
- 進みは `PROGRESS`（メモリ）に持ち、結果の画面が見る。同じスキルの同じ検査は同時に 1 つだけ。
- 監査: `skill.scan_llm`・`skill.scan_box`・`skill.deep_check`（押した人・結果・担い手とモデルを残す）。
"""
from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from app.skills import deep_check, registry
from app.skills.scan import box, combine, llm

logger = logging.getLogger(__name__)

PROGRESS: dict[str, dict[str, dict]] = {}
MODEL_WAIT_SECONDS = 2 * 3600       # 載っているモデルが無いとき、載るのを待つ上限（載せ替えは起こさない）
MODEL_POLL_SECONDS = 20.0
KINDS = ("llm", "box", "deep")


def progress_of(skill_id: str) -> dict:
    return {kind: dict(value) for kind, value in (PROGRESS.get(skill_id) or {}).items()}


def is_running(skill_id: str, kind: str) -> bool:
    """動いているか。Job が（待ちの間に取り消されるなどして）動かないまま終わっていたら、動いていないとみなす。"""
    state = (PROGRESS.get(skill_id) or {}).get(kind) or {}
    if not state.get("running"):
        return False
    if state.get("job_id"):
        from app.jobs import service as jobs

        job = jobs.get(state["job_id"])
        if job is not None and job.status not in ("queued", "running"):
            state["running"] = False
            return False
    return True


def _set(skill_id: str, kind: str, **values) -> None:
    PROGRESS.setdefault(skill_id, {}).setdefault(kind, {}).update(values)


def begin(skill_id: str, kind: str, *, by: str, job_id: str = "") -> None:
    """同じ検査が動いていれば断る。動き出したことを記録する。"""
    if is_running(skill_id, kind):
        raise registry.SkillError("同じ検査がすでに動いています")
    PROGRESS.setdefault(skill_id, {})[kind] = {"running": True, "phase": "queued", "done": 0, "total": 0, "by": by,
                                               "job_id": job_id, "started_at": _now()}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _audit(action: str, by: str, skill_id: str, metadata: dict) -> None:
    try:
        from app.audit import service as audit
        from app.database import SessionLocal

        with SessionLocal() as db:
            audit.record(db, action, username=by, resource_type="skill", resource_id=skill_id, metadata=metadata)
    except Exception:  # noqa: BLE001 - 監査の失敗で検査の結果を捨てない（ログには残す）
        logger.exception("skillの監査記録に失敗しました: %s", action)


def _stopper(job):
    return lambda: getattr(job, "status", "") == "canceled"


# ---------------------------------------------------------------- ローカル LLM の読み取り
async def run_llm(job, skill_id: str, by: str, *, ask=llm.ask_gateway, pick=llm.pick_loaded_model) -> dict:
    """全部の文字を、いま載っているローカルのモデルに読ませる。載っていなければ載るのを待つ（載せ替えは起こさない）。"""
    _set(skill_id, "llm", running=True, phase="waiting_model")
    try:
        deadline = time.monotonic() + MODEL_WAIT_SECONDS
        while True:
            try:
                model = pick()
                break
            except llm.NoModelLoaded:
                if time.monotonic() >= deadline or _stopper(job)():
                    raise
                job.set_progress("ローカルのモデルが載るのを待っています（載せ替えは起こしません）", 0, 1)
                await asyncio.sleep(MODEL_POLL_SECONDS)
        entry, content, record = await asyncio.to_thread(registry.layer_input, skill_id)
        tree = str(record.get("tree_sha256"))
        started = _now()
        _set(skill_id, "llm", phase="reading", model=model)

        def progress(done: int, total: int) -> None:
            _set(skill_id, "llm", done=done, total=total)

        job.set_progress("ローカルのモデルが読んでいます", 0, 1)
        try:
            result = await asyncio.to_thread(
                llm.scan, content, name=entry.id, store=registry.replies_dir(skill_id, "llm"), model=model, ask=ask,
                progress=progress, should_stop=_stopper(job))
        except llm.ScanCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - 失敗も記録に残す（合成には使われない。画面に理由を出す）
            result = {"status": "failed", "model": model, "error": f"{type(exc).__name__}: {exc}"[:300]}
        result.update(tree_sha256=tree, by=by, started_at=started, finished_at=_now())
        await asyncio.to_thread(registry.store_layer, skill_id, "llm", result)
        await asyncio.to_thread(_audit, "skill.scan_llm", by, skill_id,
                                {"verdict": result.get("verdict"), "status": result["status"], "model": model,
                                 "calls": result.get("calls"), "seconds": result.get("wall_seconds"), "tree_sha256": tree})
        job.set_progress("完了", 1, 1)
        return {"status": result["status"], "verdict": result.get("verdict")}
    except llm.NoModelLoaded as exc:
        await asyncio.to_thread(_audit, "skill.scan_llm", by, skill_id, {"status": "no_model"})
        raise registry.SkillError(f"ローカルのモデルが載らないまま待ち時間が過ぎました: {exc}") from exc
    finally:
        _set(skill_id, "llm", running=False, phase="finished")


# ---------------------------------------------------------------- 箱の試し
async def run_box(job, skill_id: str, by: str, *, runner=box._run) -> dict:  # noqa: SLF001
    _set(skill_id, "box", running=True, phase="running")
    work = Path(tempfile.mkdtemp(prefix=".box-", dir=registry.skills_root()))
    try:
        if runner is box._run and not box.available():  # noqa: SLF001
            raise registry.SkillError("箱（podman・strace）が使えないため、箱の試しはできません")
        entry, content, record = await asyncio.to_thread(registry.layer_input, skill_id)
        tree = str(record.get("tree_sha256"))
        started = _now()

        def progress(done: int, total: int) -> None:
            _set(skill_id, "box", done=done, total=total)
            job.set_progress("箱で台本を試しています", done, total)

        try:
            result = await asyncio.to_thread(box.trial, content, work, runner=runner, progress=progress, should_stop=_stopper(job))
        except Exception as exc:  # noqa: BLE001
            result = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:300]}
        result.update(tree_sha256=tree, by=by, started_at=started, finished_at=_now())
        await asyncio.to_thread(registry.store_layer, skill_id, "box", result)
        await asyncio.to_thread(_audit, "skill.scan_box", by, skill_id,
                                {"verdict": result.get("verdict"), "status": result["status"], "runs": result.get("runs"),
                                 "tree_sha256": tree})
        return {"status": result["status"], "verdict": result.get("verdict")}
    finally:
        shutil.rmtree(work, ignore_errors=True)
        _set(skill_id, "box", running=False, phase="finished")


# ---------------------------------------------------------------- 精密検査
async def run_deep(job, skill_id: str, cli_id: str, by: str, *, launch=deep_check.launch_in_box,
                   guard=deep_check.guard_outgoing) -> dict:
    """不合格のスキルを、定額の Claude か Codex に箱の中で読ませる（設計書 8.6）。結果は record["deep_check"] と監査に残す。"""
    if cli_id not in deep_check.CLIS:
        raise registry.SkillError("担い手は claude か codex を選んでください")
    started = time.monotonic()
    _set(skill_id, "deep", running=True, phase="checking", cli=cli_id)
    work: Path | None = None
    try:
        entry, content, record = await asyncio.to_thread(registry.layer_input, skill_id)
        tree = str(record.get("tree_sha256"))
        combined = combine.combine(str(record.get("static_verdict") or record.get("verdict")), list(record.get("findings") or []), tree,
                                   llm=record.get("llm"), box=record.get("box"))
        existing = await asyncio.to_thread(registry.deep_ng_record, skill_id, tree)
        if existing:
            return {"result": "ng", "again": True}                  # NG は確定。押し直しても同じ記録を返す（担い手を変えても通さない）
        if combined["base_verdict"] != "不合格":
            raise registry.SkillError("精密検査は、不合格のときだけ受け付けます")
        ok, reason = registry.deep_scope(entry)
        base = {"cli": cli_id, "by": by, "tree_sha256": tree, "started_at": _now()}
        if not ok:
            return await _finish_deep(skill_id, by, {**base, "result": "excluded", "reason": reason, "at": _now()}, None)
        if combined["hard_rules"]:
            reason = ("この種類の不合格（" + "・".join(combined["hard_rules"]) + "）は、中身を読んでも変わらないため下げられません"
                      "（CLI は呼んでいません）")
            return await _finish_deep(skill_id, by, {**base, "result": "undowngradable", "reason": reason, "at": _now()}, None)
        work = Path(tempfile.mkdtemp(prefix=".deep-", dir=registry.skills_root()))
        prepared, texts = await asyncio.to_thread(deep_check.prepare, content, record, work)
        try:
            await guard(texts)                                      # 渡す直前の関所（守る資料の写しがあれば断る）
        except deep_check.Refused as exc:
            return await _finish_deep(skill_id, by, {**base, "result": "blocked", "reason": str(exc), "at": _now()}, None)
        job.set_progress(f"{cli_id} が箱の中で読んでいます", 0, 1)
        try:
            reply, model = await asyncio.wait_for(asyncio.to_thread(launch, cli_id, work, deep_check.PROMPT), deep_check.TIMEOUT_SECONDS + 60)
            decision = deep_check.decide(reply, prepared["findings"])
        except (deep_check.DeepCheckError, asyncio.TimeoutError, OSError) as exc:
            reply, model = "", ""
            decision = {"result": "error", "reason": f"精密検査を完了できませんでした（不合格のまま）: {exc}"[:300]}
        data = {**base, **decision, "rows": prepared["findings"], "model": model or "（CLI の既定）", "seconds": round(time.monotonic() - started, 1), "at": _now()}
        return await _finish_deep(skill_id, by, data, reply)
    finally:
        if work:
            shutil.rmtree(work, ignore_errors=True)
        _set(skill_id, "deep", running=False, phase="finished")


async def _finish_deep(skill_id: str, by: str, data: dict, reply: str | None) -> dict:
    if reply is not None:
        directory = registry.replies_dir(skill_id, "deep")
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "reply.txt").write_text(reply, encoding="utf-8")
    await asyncio.to_thread(registry.store_layer, skill_id, "deep_check", data)
    await asyncio.to_thread(_audit, "skill.deep_check", by, skill_id,
                            {"result": data.get("result"), "cli": data.get("cli"), "model": data.get("model", ""),
                             "tree_sha256": data.get("tree_sha256"), "reason": str(data.get("reason", ""))[:200]})
    return {"result": data.get("result")}
