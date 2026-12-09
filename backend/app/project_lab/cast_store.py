"""Project Lab「声と立ち絵」の保存層（人物の台帳・状態・生成物の置き場）。

置き場は <プロジェクト>/.controldeck/cast/ だけ。別のプロジェクトとは混ざらない。
  cast.json                 人物の台帳（取り込み口 import_cast が書く）
  state.json                人物ごとの状態（status・request・flow・result・current・history）
  rounds/<id>/voice-N/      声の候補（cand-K.*）と試作の台詞（trial-K.*）
  rounds/<id>/image-N/      立ち絵の案（cand-K.*）
  adopted/<id>/             採用した声（voice.json・サンプル・台詞）と立ち絵
パスは全部 resolve（realpath）した後にプロジェクトの中か確かめる（AGENTS.md の絶対ルール 3）。
"""
from __future__ import annotations

import json
import re
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from app.jsonfile import write_json
from app.project_lab import service

CAST_DIRNAME = "cast"
MAX_CAST_BYTES = 2 * 1024 * 1024
MAX_PEOPLE = 200
MAX_LINES = 20                 # 試作・画面の一覧に出す行数
MAX_ALL_LINES = 2000           # 全台詞の作り直しで読み込む行数
MAX_LINES_BYTES = 2 * 1024 * 1024
ID_PATTERN = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
MEDIA_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".wav", ".ogg", ".opus", ".mp3", ".m4a", ".flac"}
TEXT_FIELDS = {"name": 120, "group": 120, "role": 120, "profile": 2000, "look": 1000, "caption": 1000,
               "ref_text": 400, "personality": 1000, "speech_style": 1000}

_LOCK = threading.RLock()


class CastError(ValueError):
    """利用者に見せてよい理由つきの失敗。"""


def project_dir(project_id: str) -> Path:
    try:
        return service.resolve_project(project_id)
    except service.ProjectLabError as exc:
        raise CastError(str(exc)) from exc


def inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def safe_relative(project: Path, relative: object, *, must_exist: bool = False,
                  suffixes: set[str] | None = None) -> Path:
    """プロジェクト相対の文字列を、プロジェクトの中の実体パスへ。外へ出るもの・絶対パス・.. は断る。"""
    if not isinstance(relative, str) or not relative or len(relative) > 512 or "\x00" in relative or "\\" in relative:
        raise CastError("パスが不正です")
    if relative.startswith(("/", "~")) or any(part in {"", ".", ".."} for part in relative.split("/")):
        raise CastError("プロジェクトの中の相対パスだけ指定できます")
    resolved = (project / relative).resolve()
    if not inside(resolved, project):
        raise CastError("プロジェクトの外は指定できません")
    if suffixes is not None and resolved.suffix.lower() not in suffixes:
        raise CastError("扱えない種類のファイルです")
    if must_exist and not resolved.is_file():
        raise CastError("ファイルが見つかりません")
    return resolved


def cast_dir(project: Path, *, create: bool = False) -> Path:
    base = project / ".controldeck"
    target = base / CAST_DIRNAME
    if create:
        target.mkdir(parents=True, exist_ok=True)
    resolved = target.resolve()
    if not inside(resolved, project):
        raise CastError("cast の置き場がプロジェクトの外を指しています")
    return resolved


def person_id(value: object) -> str:
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise CastError("人物 ID が不正です")
    return value


def relative_to_project(project: Path, path: Path) -> str:
    return path.resolve().relative_to(project).as_posix()


# ---- 台帳 (cast.json) ----

SOURCE_BY = {"manual", "import", "llm"}


def clean_source(raw: object, default: str) -> dict[str, Any]:
    """人物・台詞の出どころ。by=manual（手入力）/ import（取り込み）/ llm（生成。model 名つき）。"""
    if not isinstance(raw, dict):
        return {"by": default}
    by = raw.get("by") if raw.get("by") in SOURCE_BY else default
    out: dict[str, Any] = {"by": by}
    for key in ("model", "at", "note"):
        value = raw.get(key)
        if isinstance(value, str) and value:
            out[key] = value[:200]
    return out


ASR_STATUS = ("ok", "rejected", "unchecked")


def clean_asr(raw: object) -> dict[str, Any] | None:
    """台詞 1 行の今の音の評価（任意）。{status: ok|rejected|unchecked, cer, heard, misread[]}。無ければ None。"""
    if not isinstance(raw, dict):
        return None
    status = raw.get("status") if raw.get("status") in ASR_STATUS else "unchecked"
    cer = raw.get("cer")
    cer = round(float(cer), 4) if isinstance(cer, (int, float)) and not isinstance(cer, bool) and cer >= 0 else None
    heard = str(raw.get("heard") or "")[:400]
    misread = [str(m)[:80] for m in raw.get("misread") or [] if isinstance(m, (str, int, float))][:12] \
        if isinstance(raw.get("misread"), list) else []
    return {"status": status, "cer": cer, "heard": heard, "misread": misread}


def _clean_person(project: Path, raw: object, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise CastError(f"{index + 1} 人目が object ではありません")
    pid = person_id(raw.get("id"))
    out: dict[str, Any] = {"id": pid}
    for key, limit in TEXT_FIELDS.items():
        value = raw.get(key, "")
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise CastError(f"{pid}: {key} は文字列にしてください")
        out[key] = value.strip()[:limit]
    if not out["name"]:
        out["name"] = pid
    gender = raw.get("gender", "")
    if gender not in ("", "男", "女", "中性"):
        raise CastError(f"{pid}: gender は 男・女・中性 のどれかです")
    out["gender"] = gender
    age = raw.get("age")
    if age is not None and (isinstance(age, bool) or not isinstance(age, int) or not 1 <= age <= 120):
        raise CastError(f"{pid}: age は 1〜120 の整数です")
    out["age"] = age
    for key in ("image", "lines", "voice_audio"):
        value = raw.get(key)
        if value in (None, ""):
            out[key] = ""
            continue
        safe_relative(project, value)   # 中に収まることだけ見る（無くてもよい）
        out[key] = value
    out["origin"] = "new" if raw.get("origin") == "new" else "existing"
    out["source"] = clean_source(raw.get("source"), "manual")
    return out


def validate_cast(project: Path, raw: object) -> list[dict[str, Any]]:
    people = raw.get("characters") if isinstance(raw, dict) else raw
    if not isinstance(people, list) or not people:
        raise CastError("characters が空です（人物の配列、または {\"characters\": [...]} の形にしてください）")
    if len(people) > MAX_PEOPLE:
        raise CastError(f"人物は {MAX_PEOPLE} 人までです")
    cleaned = [_clean_person(project, item, i) for i, item in enumerate(people)]
    ids = [item["id"] for item in cleaned]
    if len(set(ids)) != len(ids):
        raise CastError("人物 ID が重複しています")
    return cleaned


def load_cast(project: Path) -> list[dict[str, Any]]:
    path = cast_dir(project) / "cast.json"
    if not path.is_file():
        return []
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CastError("cast.json を読めません") from exc
    people = value.get("characters") if isinstance(value, dict) else None
    return people if isinstance(people, list) else []


def save_cast(project: Path, people: list[dict[str, Any]]) -> None:
    directory = cast_dir(project, create=True)
    with _LOCK:
        write_json(directory / "cast.json", {"version": 1, "characters": people})


def collect_cast_errors(project: Path, relative: str) -> tuple[Any, list[str]]:
    """取り込む前の点検。最初の 1 件で止めず、人物ごとの誤りを全部集める（MCP の道具が一度で直せるように）。
    返り値は (読めた JSON か None, 誤りの文の一覧)。誤りが空なら import_cast は通る。"""
    try:
        source = safe_relative(project, relative, must_exist=True, suffixes={".json"})
        if source.stat().st_size > MAX_CAST_BYTES:
            return None, ["JSON が大きすぎます（2MB まで）"]
        raw = json.loads(source.read_text(encoding="utf-8"))
    except CastError as exc:
        return None, [str(exc)]
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None, ["JSON として読めません"]
    people = raw.get("characters") if isinstance(raw, dict) else raw
    if not isinstance(people, list) or not people:
        return raw, ["characters が空です（人物の配列、または {\"characters\": [...]} の形にしてください）"]
    errors: list[str] = []
    if len(people) > MAX_PEOPLE:
        errors.append(f"人物は {MAX_PEOPLE} 人までです")
    ids: list[str] = []
    for index, item in enumerate(people[:MAX_PEOPLE]):
        try:
            ids.append(_clean_person(project, item, index)["id"])
        except CastError as exc:
            errors.append(str(exc))
    if len(set(ids)) != len(ids):
        errors.append("人物 ID が重複しています")
    return raw, errors


def import_cast(project: Path, relative: str) -> list[dict[str, Any]]:
    """プロジェクト内の JSON を読んで台帳にする。既存の人物の状態は id が同じなら残す。"""
    source = safe_relative(project, relative, must_exist=True, suffixes={".json"})
    if source.stat().st_size > MAX_CAST_BYTES:
        raise CastError("JSON が大きすぎます（2MB まで）")
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise CastError("JSON として読めません") from exc
    people = validate_cast(project, raw)
    save_cast(project, people)
    return people


_SKIP_DIRS = {"node_modules", "__pycache__", "venv", "dist", "build"}


def _looks_like_cast(raw: object) -> bool:
    items = raw.get("characters") if isinstance(raw, dict) else raw
    return (isinstance(items, list) and bool(items)
            and all(isinstance(item, dict) and isinstance(item.get("id"), str) for item in items[:5]))


def import_candidates(project: Path, *, max_depth: int = 3, max_files: int = 400, limit: int = 30) -> list[dict[str, Any]]:
    """取り込みの欄で選べる、プロジェクト内の人物の台帳らしい JSON（隠しフォルダ・依存は見ない）。"""
    found: list[dict[str, Any]] = []
    scanned = 0
    stack: list[tuple[Path, int]] = [(project, 0)]
    while stack and scanned < max_files and len(found) < limit:
        folder, depth = stack.pop()
        try:
            entries = sorted(folder.iterdir(), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith(".") or entry.is_symlink():
                continue
            if entry.is_dir():
                if depth < max_depth and entry.name not in _SKIP_DIRS:
                    stack.append((entry, depth + 1))
                continue
            if entry.suffix.lower() != ".json":
                continue
            scanned += 1
            try:
                if entry.stat().st_size > MAX_CAST_BYTES:
                    continue
                raw = json.loads(entry.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                continue
            if _looks_like_cast(raw):
                items = raw.get("characters") if isinstance(raw, dict) else raw
                found.append({"path": relative_to_project(project, entry), "people": len(items)})
            if scanned >= max_files or len(found) >= limit:
                break
    return sorted(found, key=lambda item: (item["path"].count("/"), item["path"]))


def add_person(project: Path, raw: dict[str, Any]) -> dict[str, Any]:
    """「新しい人物」を台帳へ足す（id が既にあれば断る）。"""
    person = _clean_person(project, {**raw, "origin": "new"}, 0)
    with _LOCK:
        people = load_cast(project)
        if any(item.get("id") == person["id"] for item in people):
            raise CastError("同じ ID の人物が既にいます")
        if len(people) >= MAX_PEOPLE:
            raise CastError(f"人物は {MAX_PEOPLE} 人までです")
        people.append(person)
        save_cast(project, people)
    return person


def update_person(project: Path, pid: str, fields: dict[str, Any]) -> dict[str, Any]:
    """台帳の 1 人の文字の項目（設定・声の説明文など）を直す。"""
    with _LOCK:
        people = load_cast(project)
        for item in people:
            if item.get("id") == pid:
                for key, value in fields.items():
                    if key in TEXT_FIELDS:
                        if not isinstance(value, str):
                            raise CastError(f"{key} は文字列にしてください")
                        item[key] = value.strip()[:TEXT_FIELDS[key]]
                    elif key == "image":
                        safe_relative(project, value)
                        item[key] = value
                save_cast(project, people)
                return item
    raise CastError("人物が見つかりません")


def find_person(project: Path, pid: str) -> dict[str, Any]:
    for item in load_cast(project):
        if item.get("id") == pid:
            return item
    raise CastError("人物が見つかりません")


def load_lines(project: Path, person: dict[str, Any], limit: int = MAX_ALL_LINES) -> list[dict[str, Any]]:
    """台詞の一覧（JSON: 文字列の配列、または {text|t, audio|a} の配列。2MB・2000 行まで）。無ければ空。

    試作は先頭から選ぶだけ、画面の一覧は limit=MAX_LINES、全台詞の作り直しは全部を使う。
    """
    relative = person.get("lines")
    if not relative:
        return []
    try:
        path = safe_relative(project, relative, must_exist=True, suffixes={".json"})
        if path.stat().st_size > MAX_LINES_BYTES:
            return []
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (CastError, OSError, json.JSONDecodeError):
        return []
    if isinstance(raw, dict):
        raw = raw.get("lines")
    out: list[dict[str, Any]] = []
    for index, item in enumerate(raw if isinstance(raw, list) else []):
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or item.get("t") or "").strip()
        if not text:
            continue
        kind = item.get("kind") if item.get("kind") in ("line", "monologue", "cry") else "line"
        out.append({
            "id": str(item.get("id") or f"l{index + 1}")[:64],
            "speaker": str(item.get("speaker") or person.get("id") or "")[:64],
            "text": text[:400],
            "audio": str(item.get("audio") or item.get("a") or ""),
            "kind": kind,
            "source": clean_source(item.get("source"), "manual"),
            "asr": clean_asr(item.get("asr")),
        })
        if len(out) >= limit:
            break
    return out


# ---- 状態 (state.json) ----

def _empty_state() -> dict[str, Any]:
    return {"version": 1, "people": {}}


def load_state(project: Path) -> dict[str, Any]:
    path = cast_dir(project) / "state.json"
    if not path.is_file():
        return _empty_state()
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise CastError("state.json を読めません（壊れています）") from None
    if not isinstance(value, dict) or not isinstance(value.get("people"), dict):
        return _empty_state()
    return value


@contextmanager
def mutate(project: Path) -> Iterator[dict[str, Any]]:
    """state.json を排他で読み、例外なく抜けたら書き戻す。"""
    with _LOCK:
        state = load_state(project)
        yield state
        directory = cast_dir(project, create=True)
        write_json(directory / "state.json", state)


def round_dir(project: Path, pid: str, kind: str, number: int, *, create: bool = True) -> Path:
    person_id(pid)
    if kind not in ("voice", "image") or number < 1:
        raise CastError("round の指定が不正です")
    target = cast_dir(project, create=True) / "rounds" / pid / f"{kind}-{number}"
    if create:
        target.mkdir(parents=True, exist_ok=True)
    resolved = target.resolve()
    if not inside(resolved, cast_dir(project)):
        raise CastError("置き場が cast の外を指しています")
    return resolved


def adopted_dir(project: Path, pid: str) -> Path:
    person_id(pid)
    target = cast_dir(project, create=True) / "adopted" / pid
    target.mkdir(parents=True, exist_ok=True)
    resolved = target.resolve()
    if not inside(resolved, cast_dir(project)):
        raise CastError("置き場が cast の外を指しています")
    return resolved


def sniff_suffix(data: bytes) -> str:
    if data.startswith(b"\x89PNG"):
        return ".png"
    if data.startswith(b"\xff\xd8"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:4] == b"RIFF":
        return ".wav"
    if data.startswith(b"OggS"):
        return ".ogg"
    if data.startswith(b"fLaC"):
        return ".flac"
    if data.startswith((b"ID3", b"\xff\xfb", b"\xff\xf3")):
        return ".mp3"
    raise CastError("受け取ったデータの形式を判別できません")


def store_bytes(project: Path, directory: Path, stem: str, data: bytes) -> str:
    """生成物を directory（cast の中）へ書き、プロジェクト相対のパスを返す。"""
    if not inside(directory.resolve(), cast_dir(project)):
        raise CastError("保存先が cast の外です")
    suffix = sniff_suffix(data)
    target = directory / f"{stem}{suffix}"
    target.write_bytes(data)
    return relative_to_project(project, target)


# ---- 設定（手元の LLM のモデル） ----

def load_settings(project: Path) -> dict[str, Any]:
    """llm_model: 空ならゲートウェイが選んだ手元のモデル（既定）。voice_prefix: 既存の声を探す名前の接頭辞。
    auto_lines_after_adopt: 声を採用したら、その人の全台詞の作り直しも自動で積むか（既定 false。まとめては一覧の大きなボタンで作る）。"""
    path = cast_dir(project) / "settings.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, json.JSONDecodeError):
        value = {}
    value = value if isinstance(value, dict) else {}
    model, prefix = value.get("llm_model"), value.get("voice_prefix")
    return {"llm_model": model if isinstance(model, str) else "", "voice_prefix": prefix if isinstance(prefix, str) else "",
            "auto_lines_after_adopt": value.get("auto_lines_after_adopt") is True}


def save_settings(project: Path, llm_model: str | None = None, voice_prefix: str | None = None,
                  auto_lines_after_adopt: bool | None = None) -> dict[str, Any]:
    for value in (llm_model, voice_prefix):
        if value is not None and (len(value) > 200 or any(ord(c) < 32 for c in value)):
            raise CastError("設定の文字列が不正です")
    with _LOCK:
        cur = load_settings(project)
        if llm_model is not None:
            cur["llm_model"] = llm_model.strip()
        if voice_prefix is not None:
            cur["voice_prefix"] = voice_prefix.strip()
        if auto_lines_after_adopt is not None:
            cur["auto_lines_after_adopt"] = bool(auto_lines_after_adopt)
        write_json(cast_dir(project, create=True) / "settings.json", cur)
    return load_settings(project)
