"""スキルの出どころを広げる（設計書 7.1・段 3）: GitHub の URL・ライブラリ（公開の集まり）・手元のフォルダ。

どの出どころも、ここでは「何が取れるか」を調べるだけで、導入はしない。取り込み（隔離）→ 3 つの検査 → 画面 → 許可は registry の道。
- GitHub: 取得は `fetch.py`（外への出口の関所）だけ。URL の branch・tag は、その時点の commit（40 桁）に直して固定する。
- ライブラリ: 登録した集まりの木を GitHub の API で読み、SKILL.md のあるフォルダを一覧にする（読むだけ・1 日覚える）。中身は取らない。
- 手元のフォルダ: Files の許可ルートの中だけ（`files.service.resolve` と同じ検証）。隔離へ写してから検査する。守る資料として扱い、外へは送らない
  （精密検査の対象外・LLM はローカルのモデルだけ）。
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from app.skills import fetch, scan

DEFAULT_LIBRARIES = ("anthropics/skills", "obra/superpowers")
LIBRARY_TTL_SECONDS = 24 * 3600
MAX_FOLDER_FILES = 20000
MAX_FOLDER_BYTES = 200 * 1024 * 1024
_SLUG = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")


class SourceError(RuntimeError):
    pass


def skill_slug(name: str) -> str:
    """フォルダ名から導入の id を作る（OpenCode のスキル名の決まり: 小文字・数字・ハイフン）。"""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:63].strip("-")
    if not slug:
        raise SourceError("フォルダの名前からスキルの id を作れません（英数字を含む名前にしてください）")
    return slug


def display_name(folder: str) -> str:
    return folder.rsplit("/", 1)[-1]


# ---------------------------------------------------------------- GitHub
def preview_github(url: str) -> dict:
    """URL（リポジトリか、その中のフォルダ）を commit に固定し、中のスキル（SKILL.md のあるフォルダ）を一覧にする。"""
    try:
        parsed = fetch.parse_github_url(url)
        owner, repo = parsed["owner"], parsed["repo"]
        ref, path = fetch.split_ref_and_path(owner, repo, parsed["rest"])
        if path.endswith("SKILL.md"):
            path = path[: -len("SKILL.md")].rstrip("/")
        commit = fetch.resolve_commit(owner, repo, ref)
        folders = fetch.skill_folders(owner, repo, commit)
    except fetch.FetchError as exc:
        raise SourceError(str(exc)) from exc
    if path:
        folders = [f for f in folders if f == path or f.startswith(path + "/")]
    return _listing(owner, repo, commit, ref or "HEAD", folders)


def _listing(owner: str, repo: str, commit: str, ref_name: str, folders: list[str]) -> dict:
    skills = [{"path": f, "name": display_name(f), "addable": bool(f)} for f in folders]
    return {"repository": f"https://github.com/{owner}/{repo}", "commit": commit, "ref_name": ref_name, "skills": skills,
            "note": "" if skills else "SKILL.md のあるフォルダが見つかりませんでした"}


def resolve_git(repository: str, ref: str, path: str) -> dict:
    """追加の前に、リポジトリ・commit・フォルダの道を確かめる。branch・tag は commit に直す。"""
    try:
        owner, repo = fetch.github_slug(repository)
        commit = fetch.resolve_commit(owner, repo, ref)
        folders = fetch.skill_folders(owner, repo, commit)
    except fetch.FetchError as exc:
        raise SourceError(str(exc)) from exc
    clean = path.strip("/")
    if not clean:
        raise SourceError("リポジトリの直下ではなく、SKILL.md のあるフォルダを選んでください")
    if clean not in folders:
        raise SourceError(f"その commit に、SKILL.md のあるフォルダ {clean} がありません")
    return {"repository": f"https://github.com/{owner}/{repo}", "ref": commit, "path": clean}


def latest_commit(repository: str, ref_name: str = "") -> str:
    try:
        owner, repo = fetch.github_slug(repository)
        return fetch.resolve_commit(owner, repo, ref_name if ref_name not in ("", "HEAD") else "")
    except fetch.FetchError as exc:
        raise SourceError(str(exc)) from exc


# ---------------------------------------------------------------- ライブラリ
def _library_file(root: Path) -> Path:
    return root / "libraries.json"


def _read_libraries(root: Path) -> dict:
    try:
        raw = json.loads(_library_file(root).read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_libraries(root: Path, data: dict) -> None:
    root.mkdir(parents=True, exist_ok=True)
    path = _library_file(root)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temp, path)


def libraries(root: Path) -> list[str]:
    value = _read_libraries(root).get("libraries")
    return list(value) if isinstance(value, list) else list(DEFAULT_LIBRARIES)


def add_library(root: Path, slug: str) -> list[str]:
    slug = slug.strip().removeprefix("https://github.com/").strip("/")
    if not _SLUG.fullmatch(slug):
        raise SourceError("ライブラリは owner/repo の形（GitHub のリポジトリ）で入れてください")
    data = _read_libraries(root)
    current = libraries(root)
    if slug not in current:
        current.append(slug)
    _write_libraries(root, {**data, "libraries": current})
    return current


def remove_library(root: Path, slug: str) -> list[str]:
    data = _read_libraries(root)
    current = [item for item in libraries(root) if item != slug]
    cache = {k: v for k, v in (data.get("cache") or {}).items() if k != slug}
    _write_libraries(root, {**data, "libraries": current, "cache": cache})
    return current


def library_listing(root: Path, slug: str, *, refresh: bool = False, now: float | None = None) -> dict:
    """ライブラリの SKILL.md のあるフォルダの一覧。GitHub の API で木だけを読み、1 日覚える。"""
    if slug not in libraries(root):
        raise SourceError("登録していないライブラリです")
    data = _read_libraries(root)
    cached = (data.get("cache") or {}).get(slug)
    clock = time.time() if now is None else now
    if cached and not refresh and clock - float(cached.get("fetched_at", 0)) < LIBRARY_TTL_SECONDS:
        return {**cached["listing"], "fetched_at": cached["fetched_at"], "cached": True}
    owner, repo = slug.split("/")
    try:
        commit = fetch.resolve_commit(owner, repo, "")
        folders = fetch.skill_folders(owner, repo, commit)
    except fetch.FetchError as exc:
        if cached:     # 読めなければ前の一覧を出す（古いと分かるように cached を立てる）
            return {**cached["listing"], "fetched_at": cached["fetched_at"], "cached": True, "error": str(exc)}
        raise SourceError(str(exc)) from exc
    listing = _listing(owner, repo, commit, "HEAD", folders)
    cache = dict(data.get("cache") or {})
    cache[slug] = {"fetched_at": clock, "listing": listing}
    _write_libraries(root, {**data, "libraries": libraries(root), "cache": cache})
    return {**listing, "fetched_at": clock, "cached": False}


# ---------------------------------------------------------------- 手元のフォルダ
def validate_folder(path: str, *, forbidden: Path | None = None) -> Path:
    """Files の許可ルートの中のフォルダで、直下に SKILL.md があり、大きすぎず、管理領域の中でないこと。"""
    from app.files import service as files

    try:
        folder = files.resolve(path, must_exist=True, write=False)
    except (files.FileAccessError, FileNotFoundError, OSError) as exc:
        raise SourceError(str(exc)) from exc
    if not folder.is_dir() or folder.is_symlink():
        raise SourceError("フォルダを指定してください")
    if forbidden is not None and (folder == forbidden or folder.is_relative_to(forbidden) or forbidden.is_relative_to(folder)):
        raise SourceError("スキルの管理領域は指定できません")
    if not (folder / "SKILL.md").is_file():
        raise SourceError("フォルダの直下に SKILL.md がありません")
    count = total = 0
    for current, _dirs, names in os.walk(folder, followlinks=False):
        for name in names:
            count += 1
            try:
                total += os.lstat(os.path.join(current, name)).st_size
            except OSError:
                continue
        if count > MAX_FOLDER_FILES or total > MAX_FOLDER_BYTES:
            raise SourceError("フォルダが大きすぎます（ファイル数か大きさの上限を超えました）")
    return folder


def folder_fingerprint(folder: Path) -> str:
    """フォルダの中身の指紋（更新の確かめと、取り込む直前の「変わっていないか」に使う）。"""
    return "local-" + scan.tree_hash(folder)[:12]
