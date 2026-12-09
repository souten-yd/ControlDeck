"""Project Lab「声と立ち絵」の全員の台詞（一覧・取り込み・まとめての操作）。

- 取り込み: SonicForge にある既存の声を、名前の決まり（<接頭辞><人物 id>）で探して「取り込んだ声（版 0）」として
  presets に登録する。声は作り直さず voice_id と名前だけ記録する。台詞の `asr`（過去の評価）は lines-report（版 0）に直す。
- 一覧: 人ごとの合格・要確認・外した・未評価の数と合計。
- まとめて: 「要確認の行だけ読み直す」「全台詞を作り直す」「今の音を ASR で評価し直す」を、人ごとに作業列へ積む
  （GPU は 1 本の列のまま）。押す前に plan で人数・行数・見込み時間を出す。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.project_lab import cast_exec, cast_flow, cast_presets, cast_store
from app.project_lab.cast_store import CastError

ACTIONS = ("review", "rebuild", "asr")
SECONDS_PER_LINE = 5     # 見込み時間の概算（1 行 5 秒。読み直しや混雑で延びる）
ACTION_KIND = {"review": "lines_rebuild", "rebuild": "lines_rebuild", "asr": "lines_asr"}


def _targets(project: Path, ids: list[str] | None) -> list[dict[str, Any]]:
    people = cast_store.load_cast(project)
    if ids is None:
        return people
    wanted = {cast_store.person_id(i) for i in ids}
    unknown = wanted - {p["id"] for p in people}
    if unknown:
        raise CastError(f"人物が見つかりません: {', '.join(sorted(unknown))}")
    return [p for p in people if p["id"] in wanted]


def _counts(project: Path, pid: str, lines: list[dict[str, Any]], report: dict[str, Any] | None) -> dict[str, int]:
    """報告があればその数。無ければ台詞の一覧から「外す行」と「未評価」を数える。"""
    if report is not None:
        counts = cast_presets.report_counts(report)
        known = {r.get("id") for r in report.get("rows") or []}
        extra = [item for item in lines if item["id"] not in known]
        counts["pending"] += sum(1 for item in extra if not cast_flow.skip_reason(item))
        counts["skipped"] += sum(1 for item in extra if cast_flow.skip_reason(item))
        counts["total"] += len(extra)
        return counts
    skipped = sum(1 for item in lines if cast_flow.skip_reason(item))
    return {"ok": 0, "review": 0, "skipped": skipped, "pending": len(lines) - skipped, "total": len(lines)}


def lines_stale(preset: dict[str, Any] | None, report: dict[str, Any] | None) -> bool:
    """声を採用し直したのに、台詞がまだ前の声のまま（台詞の報告の版が声の版と違う）か。取り込んだ声（版 0）は対象外。"""
    if not (preset and preset.get("voice_id")) or int(preset.get("version") or 0) < 1:
        return False
    return report is None or report.get("version") != preset.get("version")


def overview(project: Path) -> dict[str, Any]:
    """全員の台詞の一覧。要確認の多い順（同数なら未評価の多い順）。"""
    state = cast_store.load_state(project)
    cast_presets.ensure_imported(project)
    rows = []
    for person in cast_store.load_cast(project):
        pid = person["id"]
        lines = cast_store.load_lines(project, person)
        if not lines:
            continue
        report = cast_presets.load_report(project, pid)
        preset = cast_presets.load_preset(project, pid)
        fl = ((state["people"].get(pid) or {}).get("flow") or {}).get("lines") or {}
        job = fl.get("job")
        rows.append({
            "id": pid, "name": person.get("name") or pid, **_counts(project, pid, lines, report),
            "has_voice": bool(preset and preset.get("voice_id")),
            "version": preset.get("version") if preset else None,
            "imported_voice": bool(preset and preset.get("imported_voice")),
            "evaluated_at": (report or {}).get("at"), "has_report": report is not None,
            "stale": lines_stale(preset, report),
            "job": {"kind": job.get("kind"), "state": job.get("state")} if job else None,
            "progress": fl.get("progress") if job else None, "error": fl.get("error"),
        })
    rows.sort(key=lambda r: (-r["review"], -r["pending"], r["id"]))
    total = {k: sum(r[k] for r in rows) for k in ("ok", "review", "skipped", "pending", "total")}
    total.update(people=len(rows), with_voice=sum(1 for r in rows if r["has_voice"]),
                 with_review=sum(1 for r in rows if r["review"] > 0), working=sum(1 for r in rows if r["job"]),
                 stale=sum(1 for r in rows if r["stale"]))
    return {"people": rows, "total": total, "voice_prefix": cast_store.load_settings(project)["voice_prefix"]}


def plan(project: Path, action: str, ids: list[str] | None) -> dict[str, Any]:
    """押す前の見積り。対象の人数・行数・見込み時間と、対象にならない人とその理由。"""
    if action not in ACTIONS:
        raise CastError("操作の種類が不正です")
    state = cast_store.load_state(project)
    included: list[dict[str, Any]] = []
    excluded: list[dict[str, str]] = []
    for person in _targets(project, ids):
        pid = person["id"]
        name = person.get("name") or pid
        lines = cast_store.load_lines(project, person)
        fl = ((state["people"].get(pid) or {}).get("flow") or {}).get("lines") or {}
        reason = None
        only: list[str] | None = None
        rows = 0
        report = cast_presets.load_report(project, pid)
        preset = cast_presets.load_preset(project, pid)
        if not lines:
            reason = "台詞の一覧がありません"
        elif fl.get("job"):
            reason = "台詞の作業の途中です"
        elif action in ("review", "rebuild") and not (preset and preset.get("voice_id")):
            reason = "採用した声も取り込んだ声もありません"
        elif action == "review":
            only = [r["id"] for r in (report or {}).get("rows") or [] if r.get("status") == "review"]
            rows = len(only)
            if not only:
                reason = "要確認の行がありません"
        elif action == "rebuild" and ids is None and not lines_stale(preset, report):
            # 人を選ばずに押したときは「声を作り直したのに台詞が前の声のまま」の人だけ（全員を作り直すのは、人を選んだときだけ）
            reason = "台詞は今の声で作ってあります（作り直すなら人を選んでください）"
        elif action == "rebuild":
            rows = sum(1 for item in lines if not cast_flow.skip_reason(item))
            if not rows:
                reason = "読ませる行がありません"
        else:
            prior = {r.get("id"): r for r in (report or {}).get("rows") or []}
            rows = sum(1 for item in lines if not cast_flow.skip_reason(item)
                       and ((prior.get(item["id"]) or {}).get("file") or (item["id"] not in prior and item.get("audio"))))
            if not rows:
                reason = "今の音（audio）の付いた行がありません"
        if reason:
            excluded.append({"id": pid, "name": name, "reason": reason})
        else:
            included.append({"id": pid, "name": name, "rows": rows, "only": only})
    rows_total = sum(p["rows"] for p in included)
    return {"action": action, "people": [{k: v for k, v in p.items() if k != "only"} for p in included],
            "excluded": excluded, "rows": rows_total, "seconds": rows_total * SECONDS_PER_LINE,
            "seconds_per_line": SECONDS_PER_LINE, "_only": {p["id"]: p["only"] for p in included}}


def start(project: Path, project_id: str, action: str, ids: list[str] | None, user_id: int) -> dict[str, Any]:
    """計画どおり、人ごとに作業列へ積む。積んだ (人物 id, 種類) の一覧を queued に返す（呼び出し側が enqueue する）。"""
    made = plan(project, action, ids)
    only_map = made.pop("_only")
    queued: list[tuple[str, str]] = []
    skipped: list[dict[str, str]] = list(made["excluded"])
    for person in made["people"]:
        pid = person["id"]
        try:
            if action == "asr":
                kinds = cast_flow.lines_asr(project, project_id, pid, user_id)
            else:
                kinds = cast_flow.lines_rebuild(project, project_id, pid, user_id, only=only_map.get(pid))
        except CastError as exc:   # 1 人の失敗で他の人を止めない
            skipped.append({"id": pid, "name": person["name"], "reason": str(exc)})
            continue
        queued += [(pid, kind) for kind in kinds]
    made["excluded"] = skipped
    made["queued"] = queued
    return made


def cancel_all(project: Path, project_id: str) -> int:
    """順番待ちの人は外し、動いている人はいまの 20 行を終えたところで止める。止めた人数を返す。"""
    state = cast_store.load_state(project)
    stopped = 0
    for pid, ps in state["people"].items():
        if ((ps.get("flow") or {}).get("lines") or {}).get("job"):
            try:
                cast_flow.lines_cancel(project, project_id, pid)
                stopped += 1
            except CastError:
                continue
    return stopped


# ---- 取り込み（版 0） ----

def import_report(project: Path, person: dict[str, Any], preset: dict[str, Any] | None, at: str) -> int:
    """台詞の `asr`（過去の評価）と audio（今の音）から lines-report（版 0）を作る。報告が既にあれば触らない。行数を返す。"""
    pid = person["id"]
    lines = cast_store.load_lines(project, person)
    if not lines or cast_presets.load_report(project, pid) is not None:
        return 0
    stems = cast_flow.line_stems(lines)
    rows = []
    for item, stem in zip(lines, stems):
        file = ""
        if item.get("audio"):
            try:
                file = cast_store.relative_to_project(project, cast_store.safe_relative(
                    project, item["audio"], must_exist=True, suffixes=cast_store.MEDIA_SUFFIXES))
            except CastError:
                file = ""
        rows.append(cast_flow.report_row(item, stem, file=file, asr=item.get("asr")))
    report = {"schema": 1, "voice_name": (preset or {}).get("voice_name"), "voice_id": (preset or {}).get("voice_id"),
              "version": 0, "at": at, "complete": True, "rows": rows, "chunk": cast_flow.LINE_CHUNK, "imported": True}
    cast_presets.save_report(project, pid, report)
    return len(rows)


async def import_voices(project: Path, user: dict[str, Any], ids: list[str] | None, prefix: str | None) -> dict[str, Any]:
    """採用した声が無い人物に、SonicForge の既存の声（名前 = 接頭辞 + 人物 id）を「取り込んだ声（版 0）」で登録する。"""
    import asyncio

    if prefix is not None:
        await asyncio.to_thread(cast_store.save_settings, project, None, prefix)
    prefix = (prefix if prefix is not None else (await asyncio.to_thread(cast_store.load_settings, project))["voice_prefix"]).strip()
    if not prefix:
        raise CastError("声の名前の接頭辞を入れてください（例: プロジェクト名-）")
    await asyncio.to_thread(cast_presets.ensure_imported, project)
    voices = await cast_exec.executors.voice_list(user)
    by_name: dict[str, list[dict[str, Any]]] = {}
    for voice in voices:
        by_name.setdefault(str(voice.get("name")), []).append(voice)

    def apply() -> dict[str, Any]:
        out: dict[str, list[Any]] = {"imported": [], "missing": [], "ambiguous": [], "has_preset": []}
        at = cast_flow.now()
        for person in _targets(project, ids):
            pid = person["id"]
            if cast_presets.load_preset(project, pid) is not None:
                out["has_preset"].append(pid)
                continue
            name = prefix + pid
            found = by_name.get(name) or []
            if not found:
                out["missing"].append(pid)
            elif len(found) > 1 or not found[0].get("voice_id"):
                out["ambiguous"].append(pid)
            else:
                preset = cast_presets.import_voice(project, pid, voice_id=found[0]["voice_id"], voice_name=name, person=person, at=at)
                rows = import_report(project, person, preset, at)
                out["imported"].append({"id": pid, "voice_name": name, "rows": rows})
        return out

    result = await asyncio.to_thread(apply)
    result["prefix"] = prefix
    return result
