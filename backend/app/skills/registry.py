"""導入したスキルの出し入れ。

置き場は ControlDeck のデータ配下だけにする。利用者の `~/.claude/skills` や
`~/.config/opencode` へは書かない。そこは利用者自身のもので、こちらが足したり
消したりしてよい場所ではないし、消し忘れると ControlDeck を使っていない
OpenCode の挙動まで変えてしまう。

読ませ方は OpenCode の `skills.paths` を使う。ControlDeck が起動のたびに作る
runtime config に、有効なスキルの置き場を並べる。だから「無効化」は設定から
外すだけで済み、ファイルはそのまま残る（もう一度有効にしても取り直さない）。

    <data>/skills/state.json                  何を入れたか（中身のハッシュ・検査の要約・許可した人を含む）
    <data>/skills/quarantine/<id>/<key>/      隔離の置き場（取り込んだものはまずここ。許可までスキルの置き場へ入れない）
        content/                              取り込んだ中身（検査の対象。許可の後に消す）
        record.json                           検査の結果（判定・所見・全ファイルの台帳・ハッシュ）
    <data>/skills/versions/<id>/<version>/    実体

取り込み → 検査 → 許可（docs/design-skill-system.md 6.2・8 章・11 章の段 1）。導入した後も中身のハッシュを覚え、
合わなくなったら自動で無効にする（`enabled_paths` が OpenCode へ渡す前に照らす）。
"""

from __future__ import annotations

import json
import fcntl
import functools
import logging
import os
import re
import shutil
import tempfile
import threading
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Callable
from typing import ParamSpec, TypeVar

from app.config import data_dir
from app.skills import catalog, fetch, scan

_LOCK = threading.RLock()
logger = logging.getLogger(__name__)
P = ParamSpec("P")
T = TypeVar("T")


class SkillError(RuntimeError):
    pass


def skills_root() -> Path:
    raw = data_dir().resolve() / "skills"
    if raw.is_symlink() or raw.resolve() != raw:
        raise SkillError("skill管理先をsymlinkにはできません")
    return raw


def _contained(path: Path) -> Path:
    root = skills_root()
    if path.is_symlink() or path.resolve() != path or not path.is_relative_to(root) or path == root:
        raise SkillError("skillの管理先が不正です")
    return path


def _mutating(function: Callable[P, T]) -> Callable[P, T]:
    @functools.wraps(function)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
        with _LOCK:
            root = skills_root()
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
            descriptor = os.open(root / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX)
                return function(*args, **kwargs)
            finally:
                os.close(descriptor)
    return wrapped


def _versions_root() -> Path:
    return _contained(skills_root() / "versions")


def _state_path() -> Path:
    return _contained(skills_root() / "state.json")


def _read_state() -> dict:
    try:
        raw = json.loads(_state_path().read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as exc:
        raise SkillError("skillの導入記録を読み込めません") from exc


def _write_state(state: dict) -> None:
    root = skills_root()
    root.mkdir(parents=True, exist_ok=True)
    path = _state_path()
    temp = _contained(path.with_suffix(".tmp"))
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def _entry(skill_id: str) -> catalog.SkillEntry:
    found = catalog.BY_ID.get(skill_id)
    if found is None:
        raise SkillError(f"未知のskillです: {skill_id}")
    return found


def _install_dir(skill_id: str, version: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._+-]{0,95}", version):
        raise SkillError("skillの版数が不正です")
    return _contained(_versions_root() / skill_id / version)


def has_skill_document(root: Path) -> bool:
    """その配下に SKILL.md が 1 つでもあるか。

    取り込みが空振りしても気付けるようにする。OpenCode は黙って無視するので、
    導入したのに何も起きない、という形の失敗になりやすい。
    """
    return any(root.rglob("SKILL.md"))


def _copy_bundled(entry: catalog.SkillEntry, target: Path) -> None:
    source = catalog.bundled_source(entry.id)
    if not source.is_dir():
        raise SkillError(f"同梱skillが見つかりません: {entry.id}")
    shutil.copytree(source, target, symlinks=True, dirs_exist_ok=True)


def _quarantine_dir(entry: catalog.SkillEntry) -> Path:
    key = entry.ref or entry.version
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._+-]{0,95}", key):
        raise SkillError("skillの版数が不正です")
    return _contained(skills_root() / "quarantine" / entry.id / key)


def _fill_quarantine(entry: catalog.SkillEntry, content: Path) -> None:
    """取り込む。外から取るものは外への出口の関所（fetch.download）だけを通す。git の subprocess は使わない。"""
    if entry.source == "bundled":
        _copy_bundled(entry, content)
        return
    try:
        data = fetch.download(entry.repository, entry.ref)
        fetch.extract(data, content, ref=entry.ref, subpaths=entry.subpaths, need_license=bool(entry.adapter))
    except fetch.FetchError as exc:
        raise SkillError(f"skillの取得に失敗しました: {exc}") from exc
    except OSError as exc:
        raise SkillError(f"skillの展開に失敗しました: {exc}") from exc


def _prepare_adapter(entry: catalog.SkillEntry, target: Path) -> None:
    if not entry.adapter:
        return
    source = target / "skills"
    if not (source / "blender-director" / "SKILL.md").is_file():
        raise SkillError("上流directorが見つかりません")
    upstream = target / "upstream"
    upstream.mkdir()
    source.replace(upstream / "skills")
    adapter = Path(__file__).parent / "adapters" / entry.adapter
    shutil.copytree(adapter, target / "runtime")
    if not has_skill_document(target / "runtime"):
        raise SkillError("実行用adapterがありません")
    (target / "adapter.json").write_text(json.dumps({"adapter": entry.adapter, "version": entry.version,
        "upstream_ref": entry.ref}), encoding="utf-8")


def _cleanup(path: Path) -> None:
    if path.exists():
        try:
            shutil.rmtree(_contained(path))
        except OSError:
            logger.warning("skillの一時directoryを回収できませんでした", exc_info=True)


_SEVERITY_NAME = {"critical": "重大", "high": "高", "medium": "中", "low": "低", "info": "情報"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _summary(report: scan.Report) -> dict:
    counts: dict[str, int] = {}
    for finding in report.findings:
        counts[finding.severity] = counts.get(finding.severity, 0) + 1
    return {"verdict": report.verdict, "counts": counts, "layers": ["static"], "scanned_at": _now()}


def _view(record: dict, *, files: bool = False, limit: int = 300) -> dict:
    """API へ返す形。全ファイルの台帳は求められたときだけ。"""
    findings = list(record.get("findings") or [])
    view = {key: value for key, value in record.items() if key not in ("files", "findings")}
    view["findings"] = findings[:limit]
    view["findings_total"] = len(findings)
    view["file_count"] = len(record.get("files") or [])
    if files:
        view["files"] = (record.get("files") or [])[:2000]
    return view


def _read_record(directory: Path) -> dict:
    try:
        raw = json.loads((directory / "record.json").read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise SkillError("取り込み済みの検査結果がありません。先に取り込んでください") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise SkillError("検査結果を読み込めません") from exc
    return raw if isinstance(raw, dict) else {}


def _intake(entry: catalog.SkillEntry, by: str) -> dict:
    """隔離の置き場へ取り込み、静的に検査して、結果を record.json に残す（導入はしない）。"""
    qdir = _quarantine_dir(entry)
    qdir.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".intake-", dir=qdir.parent))
    try:
        content = work / "content"
        _fill_quarantine(entry, content)
        if not has_skill_document(content):
            raise SkillError("取得した中に SKILL.md がありません")
        report = scan.scan(content, collection=entry.source == "git", name=entry.id)
        ordered = sorted(report.findings, key=lambda f: (-scan.ORDER[f.severity], f.file, f.line))
        record = {
            "id": entry.id, "key": qdir.name, "source": entry.source, "repository": entry.repository,
            "ref": entry.ref, "version": entry.version, "status": "pending", "intake_by": by,
            "tree_sha256": report.tree_sha256, "capabilities": report.capabilities,
            "findings": [asdict(f) for f in ordered[:500]], "files": report.files,
            **_summary(report),
        }
        (work / "record.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
        if qdir.exists():
            shutil.rmtree(_contained(qdir))
        work.replace(qdir)
    finally:
        _cleanup(work)
    return record


def _approve(entry: catalog.SkillEntry, *, acknowledge: bool, by: str, via: str) -> dict:
    """隔離の中身を検査し直し、通ったものだけスキルの置き場へ入れる。"""
    qdir = _quarantine_dir(entry)
    record = _read_record(qdir)
    content = qdir / "content"
    if record.get("status") == "approved" or not content.is_dir():
        raise SkillError("この取り込みは許可済みです。もう一度取り込んでください")
    if scan.tree_hash(content) != record.get("tree_sha256"):
        raise SkillError("隔離している間に中身が変わりました。取り込み直してください")
    report = scan.scan(content, collection=entry.source == "git", name=entry.id)
    if report.tree_sha256 != record.get("tree_sha256"):
        raise SkillError("検査した中身と一致しません。取り込み直してください")
    verdict = report.verdict
    if verdict == "不合格":
        top = "、".join(dict.fromkeys(f.rule for f in report.findings if f.severity == "critical"))
        raise SkillError(f"検査に通らなかったため導入できません（不合格: {top}）")
    # 同梱は ControlDeck のリポジトリの中身（PR の審査を通っている）。ほかは、要確認なら所見を読んだ上での許可が要る。
    if verdict == "要確認" and entry.source != "bundled" and not acknowledge:
        raise SkillError("要確認です。所見を読んで、確かめた上で許可してください（acknowledge）")
    target = _install_dir(entry.id, entry.version)
    target.parent.mkdir(parents=True, exist_ok=True)
    backup = _contained(target.with_name(target.name + ".previous"))
    if backup.exists():
        raise SkillError("前回の復旧用directoryが残っています。上書きせず診断してください")
    state = _read_state()
    installed = dict(state.get("installed") or {})
    previous = installed.get(entry.id) or {}
    staging = Path(tempfile.mkdtemp(prefix=f".{entry.version}.staging-", dir=target.parent))
    try:
        shutil.copytree(content, staging, symlinks=True, dirs_exist_ok=True)
        # 検査した中身がそのまま置かれることを、置く直前にもう一度確かめる。
        if scan.tree_hash(staging) != record.get("tree_sha256"):
            raise SkillError("検査した中身とは違うものになりました。取り込み直してください")
        _prepare_adapter(entry, staging)
        tree_sha256 = scan.tree_hash(staging)
        # 出来上がってから差し替える。途中で失敗したものを OpenCode に読ませない。
        if target.exists():
            target.replace(backup)
        try:
            staging.replace(target)
            installed[entry.id] = {
                "version": entry.version,
                "enabled": bool(previous.get("enabled", True)),
                "installed_at": _now(),
                "source": entry.source, "ref": entry.ref,
                "tree_sha256": tree_sha256,
                "scan": {**_summary(report), "acknowledged": bool(acknowledge)},
                "approved_by": by, "approved_via": via,
            }
            _write_state({**state, "installed": installed})
        except Exception:
            if target.exists():
                target.replace(staging)
            if backup.exists():
                backup.replace(target)
            raise
        _cleanup(backup)
    finally:
        _cleanup(staging)
    record.update(status="approved", approved_by=by, approved_at=_now(), approved_via=via)
    (qdir / "record.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    shutil.rmtree(_contained(content), ignore_errors=True)
    return status(entry.id)


@_mutating
def intake(skill_id: str, *, by: str = "") -> dict:
    """取り込んで検査する。導入はしない。結果は `scan_result` で読む。"""
    return _view(_intake(_entry(skill_id), by))


def scan_result(skill_id: str, *, files: bool = False) -> dict:
    """隔離の置き場にある検査の結果。中身が残っていれば、いまもハッシュが合うかを添える。"""
    entry = _entry(skill_id)
    qdir = _quarantine_dir(entry)
    record = _read_record(qdir)
    content = qdir / "content"
    view = _view(record, files=files)
    view["content_present"] = content.is_dir()
    view["content_intact"] = bool(content.is_dir() and scan.tree_hash(content) == record.get("tree_sha256"))
    return view


@_mutating
def approve(skill_id: str, *, acknowledge: bool = False, by: str = "") -> dict:
    """検査を通った隔離の中身を導入する。不合格は断る。要確認は acknowledge（所見を読んだ上の許可）が要る。"""
    return _approve(_entry(skill_id), acknowledge=acknowledge, by=by, via="user")


@_mutating
def install(skill_id: str, *, by: str = "") -> dict:
    """目録のスキルを、取り込み → 検査 → 導入まで通す。すでに入っていれば、その版を入れ直す（修復を兼ねる）。

    目録（ControlDeck が commit を固定して審査したもの）の導入ボタンはここ。不合格は断る。
    要確認は目録の固定を許可とみなして進める（画面で所見を読ませる許可は段 2 で付ける。段 1 では導入済みの
    blender-skills の入れ直しを止めないため）。利用者が足す URL・フォルダ（段 3）はこの道を使わず `approve` を通す。
    """
    entry = _entry(skill_id)
    _intake(entry, by)
    return _approve(entry, acknowledge=True, by=by, via="catalog")


def integrity(skill_id: str) -> str:
    """導入した中身が、導入のときのハッシュと合うか。ok / mismatch / unrecorded（記録が無い旧い導入）/ missing（実体が無い）。"""
    entry = _entry(skill_id)
    record = (_read_state().get("installed") or {}).get(entry.id) or {}
    version = str(record.get("version") or "")
    path = _install_dir(entry.id, version) if version else None
    if not path or not path.is_dir():
        return "missing"
    expected = str(record.get("tree_sha256") or "")
    if not expected:
        return "unrecorded"
    return "ok" if scan.tree_hash(path) == expected else "mismatch"


@_mutating
def _auto_disable(skill_id: str, reason: str) -> None:
    state = _read_state()
    installed = dict(state.get("installed") or {})
    record = dict(installed.get(skill_id) or {})
    if not record or not record.get("enabled"):
        return
    record.update(enabled=False, disabled_reason=reason, disabled_at=_now())
    installed[skill_id] = record
    _write_state({**state, "installed": installed})
    logger.error("skillの中身が導入時と違うため無効にしました: %s（%s）", skill_id, reason)


@_mutating
def set_enabled(skill_id: str, enabled: bool) -> dict:
    """有効・無効を切り替える。ファイルは消さない。"""
    entry = _entry(skill_id)
    state = _read_state()
    installed = dict(state.get("installed") or {})
    if entry.id not in installed:
        raise SkillError("導入されていないskillです")
    record = dict(installed[entry.id])
    if enabled and integrity(entry.id) == "mismatch":
        raise SkillError("中身が導入したときと変わっているため有効にできません。入れ直してください")
    record["enabled"] = bool(enabled)
    if enabled:
        record.pop("disabled_reason", None)
        record.pop("disabled_at", None)
    installed[entry.id] = record
    state["installed"] = installed
    _write_state(state)
    return status(entry.id)


@_mutating
def remove(skill_id: str) -> dict:
    """消す。実体も記録も残さない。"""
    entry = _entry(skill_id)
    target = _contained(_versions_root() / entry.id)
    state = _read_state()
    installed = dict(state.get("installed") or {})
    installed.pop(entry.id, None)
    state["installed"] = installed
    _write_state(state)
    if target.exists():
        shutil.rmtree(target)
    quarantine = _contained(skills_root() / "quarantine" / entry.id)
    if quarantine.exists():
        shutil.rmtree(quarantine)
    return status(entry.id)


def status(skill_id: str) -> dict:
    entry = _entry(skill_id)
    record = (_read_state().get("installed") or {}).get(entry.id) or {}
    installed_version = str(record.get("version") or "")
    path = _install_dir(entry.id, installed_version) if installed_version else None
    present = bool(path and path.is_dir())
    readiness = _readiness(entry, path if present else None)
    check = integrity(entry.id) if present else "missing"
    return {
        "id": entry.id,
        "name": entry.name,
        "summary": entry.summary,
        "source": entry.source,
        "requires": entry.requires,
        "license": entry.license,
        "repository": entry.repository,
        "available_version": entry.version,
        "installed_version": installed_version if present else "",
        "installed": present,
        "enabled": present and bool(record.get("enabled")),
        "update_available": present and installed_version != entry.version,
        "installed_at": str(record.get("installed_at") or ""),
        "execution": readiness,
        "integrity": check,
        "tree_sha256": str(record.get("tree_sha256") or ""),
        "scan": record.get("scan") or {},
        "approved_by": str(record.get("approved_by") or ""),
        "disabled_reason": str(record.get("disabled_reason") or ""),
        "effective": present and bool(record.get("enabled")) and readiness["state"] == "ready" and check != "mismatch",
    }


def _readiness(entry: catalog.SkillEntry, path: Path | None) -> dict[str, object]:
    from app.skills import execution
    if path and entry.adapter and not (path / "runtime" / "blender-director" / "SKILL.md").is_file():
        return {"state": "update_required", "message": "旧版の実行手順はBlenderMCP向けです。対応版へ更新してください。"}
    return execution.check(entry)


def list_skills() -> list[dict]:
    return [status(entry.id) for entry in catalog.ALL]


def enabled_paths() -> list[str]:
    """OpenCode の `skills.paths` へ並べる置き場。

    実体があって、かつ有効なものだけ。記録だけ残って中身が無いものを渡すと、
    OpenCode は黙って無視するので、こちらで落としておく。
    """
    values: list[str] = []
    for entry in catalog.ALL:
        record = (_read_state().get("installed") or {}).get(entry.id) or {}
        if not record.get("enabled"):
            continue
        version = str(record.get("version") or "")
        if not version:
            continue
        path = _install_dir(entry.id, version)
        if path.is_dir() and integrity(entry.id) == "mismatch":
            # 置いた後に書き換わった。OpenCode へ渡さず、無効にして残す（調べられるようにファイルは消さない）。
            _auto_disable(entry.id, "integrity")
            continue
        if path.is_dir() and _readiness(entry, path)["state"] == "ready":
            values.append(str(_contained(path / "runtime") if entry.adapter else path))
    return values
