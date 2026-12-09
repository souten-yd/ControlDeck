"""Project Lab「声と立ち絵」の声のプリセット（採用した声の正本）。

置き場は <プロジェクト>/.controldeck/cast/ の中だけ。
  presets/<id>.json        1 人 1 ファイル。正本。いまの版と、前の版の一覧（previous）
  presets/index.json       全員の要約（id・name・voice_name・version・at）
  adopted/<id>/            いまの版の音（voice-sample.*・lines/）と voice.json（互換のため書き続ける）
  adopted/<id>/v<N>/       前の版の音と voice.json（再採用で上書きする前に移す）
SonicForge の声の実体（voice_id）が消えても、保管した見本の音から同じ名前で作り直せる（cast_flow の reregister）。
"""
from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from typing import Any

from app.jsonfile import write_json
from app.project_lab import cast_store
from app.project_lab.cast_store import CastError

logger = logging.getLogger("controldeck.project_lab.cast")

PRESETS_DIRNAME = "presets"
SCHEMA = 1
ENGINE_KEYS = ("engine", "model", "revision")
REPORT_NAME = "lines-report.json"
SNAPSHOT_KEYS = ("lines_report", "version", "at", "voice_name", "voice_id", "caption", "ref_text", "seed", "round", "candidate",
                 "caption_source", "engine", "sample", "lines")


def presets_dir(project: Path, *, create: bool = False) -> Path:
    target = cast_store.cast_dir(project, create=create) / PRESETS_DIRNAME
    if create:
        target.mkdir(parents=True, exist_ok=True)
    resolved = target.resolve()
    if not cast_store.inside(resolved, cast_store.cast_dir(project)):
        raise CastError("presets の置き場が cast の外を指しています")
    return resolved


def load_preset(project: Path, pid: str) -> dict[str, Any] | None:
    cast_store.person_id(pid)
    path = presets_dir(project) / f"{pid}.json"
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def summary(preset: dict[str, Any], name: str = "") -> dict[str, Any]:
    return {"id": preset.get("id"), "name": name or preset.get("name") or preset.get("id"),
            "voice_name": preset.get("voice_name"), "version": preset.get("version"), "at": preset.get("at")}


def _names(project: Path) -> dict[str, str]:
    try:
        return {str(p.get("id")): str(p.get("name") or "") for p in cast_store.load_cast(project)}
    except CastError:
        return {}


def _write_index(project: Path) -> None:
    directory = presets_dir(project)
    names = _names(project)
    rows = []
    for path in sorted(directory.glob("*.json")):
        if path.name == "index.json":
            continue
        preset = load_preset(project, path.stem)
        if preset:
            rows.append(summary(preset, names.get(path.stem, "")))
    write_json(directory / "index.json", {"schema": SCHEMA, "presets": rows})


def save_preset(project: Path, preset: dict[str, Any]) -> None:
    pid = cast_store.person_id(preset.get("id"))
    with cast_store._LOCK:
        directory = presets_dir(project, create=True)
        write_json(directory / f"{pid}.json", preset)
        _write_index(project)


def _sources(project: Path, pid: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """台帳の人物と state の声の流れ（無ければ空）。"""
    person: dict[str, Any] = {}
    flow: dict[str, Any] = {}
    try:
        person = cast_store.find_person(project, pid)
    except CastError:
        pass
    try:
        flow = ((cast_store.load_state(project)["people"].get(pid) or {}).get("flow") or {}).get("voice") or {}
    except CastError:
        pass
    return person, flow


def _engine(raw: object) -> dict[str, str]:
    source = raw if isinstance(raw, dict) else {}
    return {k: str(source[k])[:240] for k in ENGINE_KEYS if isinstance(source.get(k), str) and source[k]}


def import_existing(project: Path) -> int:
    """presets が無いのに adopted/<id>/voice.json がある人物の presets を作る（既存の採用の取り込み）。"""
    adopted = cast_store.cast_dir(project) / "adopted"
    if not adopted.is_dir():
        return 0
    made = 0
    for folder in sorted(adopted.iterdir()):
        record_path = folder / "voice.json"
        if not folder.is_dir() or not record_path.is_file() or not cast_store.ID_PATTERN.fullmatch(folder.name):
            continue
        pid = folder.name
        if (presets_dir(project) / f"{pid}.json").is_file():
            continue
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict) or not record.get("voice_name"):
            continue
        person, flow = _sources(project, pid)
        chosen = next((c for c in flow.get("candidates") or [] if c.get("seed") == record.get("seed")), None)
        preset = {
            "schema": SCHEMA, "id": pid, "name": person.get("name") or pid, "version": 1,
            "voice_name": record.get("voice_name"), "voice_id": record.get("voice_id"),
            "caption": record.get("caption") or "", "ref_text": record.get("ref_text") or "",
            "seed": record.get("seed"), "round": record.get("round"),
            "candidate": chosen.get("index") if chosen else None,
            "gender": person.get("gender") or "", "age": person.get("age"),
            "readings": list(flow.get("readings") or []),
            "caption_source": _caption_source(flow), "engine": {},
            "at": record.get("at"), "sample": record.get("sample") or "",
            "lines": [{"text": r.get("text"), "file": r.get("file") or ""} for r in record.get("lines") or []
                      if isinstance(r, dict)],
            "previous": [], "imported": True,
        }
        save_preset(project, preset)
        made += 1
    return made


def _caption_source(flow: dict[str, Any]) -> dict[str, str]:
    by = flow.get("caption_by")
    if isinstance(by, dict) and by.get("by"):
        return {k: str(by[k])[:200] for k in ("by", "model") if by.get(k)}
    return {}


def ensure_imported(project: Path) -> None:
    try:
        import_existing(project)
    except (CastError, OSError):
        logger.warning("声のプリセットの取り込みに失敗しました", exc_info=True)


def list_presets(project: Path) -> list[dict[str, Any]]:
    ensure_imported(project)
    directory = presets_dir(project)
    out = []
    for path in sorted(directory.glob("*.json")) if directory.is_dir() else []:
        if path.name == "index.json":
            continue
        preset = load_preset(project, path.stem)
        if preset:
            out.append(public(project, preset))
    return out


def public(project: Path, preset: dict[str, Any]) -> dict[str, Any]:
    names = _names(project)
    out = dict(preset)
    out["name"] = names.get(str(preset.get("id"))) or preset.get("name") or preset.get("id")
    return out


def _snapshot(preset: dict[str, Any]) -> dict[str, Any]:
    return {k: preset.get(k) for k in SNAPSHOT_KEYS}


def _version(preset: dict[str, Any]) -> int:
    value = preset.get("version")
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 1


def _archive(project: Path, directory: Path, previous: dict[str, Any]) -> dict[str, Any]:
    """いまの音と voice.json を adopted/<id>/v<N>/ へ移し、移した先のパスにした前の版を返す。"""
    version = _version(previous)
    target = directory / f"v{version}"
    snap = _snapshot(previous)
    if target.exists():   # 前の試みで移し済み（やり直し）
        return snap
    target.mkdir()
    sample = previous.get("sample")
    if sample:
        src = cast_store.safe_relative(project, sample)
        if src.is_file() and cast_store.inside(src.resolve(), directory.resolve()):   # 取り込んだ声（版 0）の見本は元の素材。動かさない
            shutil.move(str(src), target / src.name)
            snap["sample"] = cast_store.relative_to_project(project, target / src.name)
    lines_src = directory / "lines"
    moved_lines = []
    if lines_src.is_dir():
        shutil.move(str(lines_src), target / "lines")
    for row in previous.get("lines") or []:
        item = dict(row)
        if item.get("file"):
            name = Path(item["file"]).name
            moved = target / "lines" / name
            item["file"] = cast_store.relative_to_project(project, moved) if moved.is_file() else ""
        moved_lines.append(item)
    snap["lines"] = moved_lines
    report_src = directory / REPORT_NAME
    if report_src.is_file():
        shutil.move(str(report_src), target / REPORT_NAME)
    if isinstance(snap.get("lines_report"), dict) and snap["lines_report"].get("path"):
        snap["lines_report"] = {**snap["lines_report"], "path": cast_store.relative_to_project(project, target / REPORT_NAME)}
    write_json(target / "voice.json", {k: snap.get(k) for k in (
        "voice_name", "voice_id", "caption", "ref_text", "seed", "round", "at", "sample", "lines")})
    return snap


def adopt(project: Path, pid: str, *, voice_name: str, voice_id: str, caption: str, ref_text: str, seed: Any,
          round_no: Any, candidate: Any, gender: str, age: Any, readings: list[str], caption_source: dict[str, Any],
          engine: dict[str, Any], at: str, sample_src: Path, trial_lines: list[dict[str, Any]],
          name: str = "") -> dict[str, Any]:
    """採用を保管する。前の版があれば adopted/<id>/v<N>/ へ移してから、新しい版を書く。"""
    with cast_store._LOCK:
        ensure_imported(project)
        directory = cast_store.adopted_dir(project, pid)
        previous = load_preset(project, pid)
        history: list[dict[str, Any]] = list(previous.get("previous") or []) if previous else []
        version = 1
        if previous:
            version = _version(previous) + 1
            history.append(_archive(project, directory, previous))
        sample = directory / f"voice-sample{sample_src.suffix.lower()}"
        shutil.copyfile(sample_src, sample)
        (directory / "lines").mkdir(exist_ok=True)
        lines_out = []
        for i, row in enumerate(trial_lines):
            item = {"text": row.get("text"), "file": ""}
            if row.get("file"):
                src = cast_store.safe_relative(project, row["file"], must_exist=True)
                dst = directory / "lines" / f"line-{i + 1}{src.suffix.lower()}"
                shutil.copyfile(src, dst)
                item["file"] = cast_store.relative_to_project(project, dst)
            lines_out.append(item)
        sample_rel = cast_store.relative_to_project(project, sample)
        legacy = {"voice_name": voice_name, "voice_id": voice_id, "caption": caption, "ref_text": ref_text,
                  "seed": seed, "round": round_no, "at": at, "sample": sample_rel, "lines": lines_out}
        write_json(directory / "voice.json", legacy)   # 互換。正本は presets
        preset = {
            "schema": SCHEMA, "id": pid, "name": name or pid, "version": version,
            "voice_name": voice_name, "voice_id": voice_id, "caption": caption, "ref_text": ref_text,
            "seed": seed, "round": round_no, "candidate": candidate, "gender": gender, "age": age,
            "readings": list(readings), "caption_source": dict(caption_source), "engine": _engine(engine),
            "at": at, "sample": sample_rel, "lines": lines_out, "previous": history[-20:],
        }
        save_preset(project, preset)
    return preset


def import_voice(project: Path, pid: str, *, voice_id: str, voice_name: str, person: dict[str, Any], at: str) -> dict[str, Any]:
    """SonicForge にある既存の声を「取り込んだ声（版 0）」として登録する。声は作り直さず、voice_id と名前だけ記録する。

    見本の音は人物の voice_audio（元の素材）を指すだけで、動かさない。採用すると版 1 になり、版 0 は previous へ残る。
    """
    pid = cast_store.person_id(pid)
    with cast_store._LOCK:
        if load_preset(project, pid) is not None:
            raise CastError("この人物にはもう声のプリセットがあります")
        preset = {
            "schema": SCHEMA, "id": pid, "name": person.get("name") or pid, "version": 0,
            "voice_name": voice_name, "voice_id": voice_id, "caption": person.get("caption") or "",
            "ref_text": person.get("ref_text") or "", "seed": None, "round": None, "candidate": None,
            "gender": person.get("gender") or "", "age": person.get("age"), "readings": [],
            "caption_source": {}, "engine": {}, "at": at, "sample": person.get("voice_audio") or "",
            "lines": [], "previous": [], "imported_voice": True,
        }
        save_preset(project, preset)
    return preset


def set_voice_id(project: Path, pid: str, voice_id: str, engine: dict[str, Any], at: str) -> dict[str, Any]:
    """登録し直した声の voice_id を書く（版は増やさない。いつ作り直したかを残す）。"""
    with cast_store._LOCK:
        preset = load_preset(project, pid)
        if preset is None:
            raise CastError("声のプリセットが見つかりません")
        preset["voice_id"] = voice_id
        if engine:
            preset["engine"] = _engine(engine)
        preset["reregistered_at"] = at
        save_preset(project, preset)
        directory = cast_store.cast_dir(project) / "adopted" / pid
        legacy = directory / "voice.json"
        if legacy.is_file():
            try:
                record = json.loads(legacy.read_text(encoding="utf-8"))
                if isinstance(record, dict):
                    record["voice_id"] = voice_id
                    write_json(legacy, record)
            except (OSError, json.JSONDecodeError):
                pass
    return preset


# ---- 全台詞の作り直しの報告（adopted/<id>/lines-report.json） ----

def lines_dir(project: Path, pid: str) -> Path:
    directory = cast_store.adopted_dir(project, pid) / "lines"
    directory.mkdir(exist_ok=True)
    return directory


def load_report(project: Path, pid: str) -> dict[str, Any] | None:
    cast_store.person_id(pid)
    path = cast_store.cast_dir(project) / "adopted" / pid / REPORT_NAME
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def lines_stale(preset: dict[str, Any] | None, report: dict[str, Any] | None) -> bool:
    """声を採用し直したのに、台詞がまだ前の声のまま（台詞の報告の版が声の版と違う）か。取り込んだ声（版 0）は対象外。"""
    if not (preset and preset.get("voice_id")) or int(preset.get("version") or 0) < 1:
        return False
    return report is None or report.get("version") != preset.get("version")


def todo_why(preset: dict[str, Any] | None, report: dict[str, Any] | None) -> str | None:
    """「台詞を作る・作り直す」の対象になる理由。stale（声を変えたのに台詞が前の声のまま）・
    missing（取り込んだ声で台詞の報告がまだ無い）・incomplete（前の作り直しが途中で止まった）。対象でなければ None。"""
    if not (preset and preset.get("voice_id")):
        return None
    if lines_stale(preset, report):
        return "stale"
    if report is None:
        return "missing"
    if report.get("complete") is False:
        return "incomplete"
    return None


def report_counts(report: dict[str, Any] | None) -> dict[str, int]:
    rows = (report or {}).get("rows") or []
    counts = {"ok": 0, "review": 0, "skipped": 0, "pending": 0}
    for row in rows:
        counts[row.get("status") if row.get("status") in counts else "pending"] += 1
    counts["total"] = len(rows)
    return counts


def save_report(project: Path, pid: str, report: dict[str, Any]) -> None:
    """報告を書き、presets の要約（lines_report）も合わせる。"""
    with cast_store._LOCK:
        directory = cast_store.adopted_dir(project, pid)
        write_json(directory / REPORT_NAME, report)
        preset = load_preset(project, pid)
        if preset is not None:
            preset["lines_report"] = {
                "path": cast_store.relative_to_project(project, directory / REPORT_NAME),
                "at": report.get("at"), "complete": bool(report.get("complete")), **report_counts(report)}
            save_preset(project, preset)
