"""機器（M5）のセーブの保管と同期の部品。設計は M5BootLoader の docs（セーブの同期）3 章。

置き場は `data/companion/saves/<user_id>/<app>/` の下に `<rev>.cdsv`（束）と `meta.json`。持ち主ごと・アプリごと。
直近 KEEP 版を残し、古いものから消す。束は CDSV（先頭 "CDSV"・ver=1・64KB まで）で、中身の解釈は機器がする
（ここでは先頭・大きさ・sha256 だけを確かめる）。書き込みは一時ファイルから改名（途中で切れても壊れない）。
同じ持ち主・同じ app の更新は lock で直列にする。パスは resolve して置き場の中か確かめる（appdata.py と同じ作法）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException

from app.config import data_dir

MAGIC = b"CDSV"
VERSION = 1
MAX_BYTES = 64 * 1024
KEEP = 10
APP_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
_OWNER_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_locks: dict[tuple[str, str], threading.Lock] = {}
_locks_guard = threading.Lock()


def base() -> Path:
    return data_dir() / "companion" / "saves"


def check_app(app: str) -> str:
    if not isinstance(app, str) or not APP_RE.fullmatch(app):
        raise HTTPException(status_code=400, detail="アプリ名が不正です（a-z 0-9 _ - の 1〜32 字）")
    return app


def _dir(user_id: str, app: str, create: bool = False) -> Path:
    user_id = str(user_id)
    check_app(app)
    if not _OWNER_RE.fullmatch(user_id or ""):
        raise HTTPException(status_code=400, detail="持ち主が不正です")
    root = base()
    path = root / user_id / app
    if create:
        path.mkdir(parents=True, exist_ok=True)
    root_real = root.resolve()
    real = path.resolve()
    if root_real not in real.parents:
        raise HTTPException(status_code=400, detail="パスが置き場の外です")
    return path


def _lock(user_id: str, app: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault((str(user_id), app), threading.Lock())


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_bundle(data: bytes, claimed_sha: str) -> str:
    """束の検査（大きさ・先頭・版・sha256）。通れば sha256 を返す。"""
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail=f"束が大きすぎます（{MAX_BYTES} バイトまで）")
    if len(data) < 8 or data[:4] != MAGIC:
        raise HTTPException(status_code=400, detail="束の先頭が CDSV ではありません")
    if data[4] != VERSION:
        raise HTTPException(status_code=400, detail="束の版に対応していません")
    actual = sha256(data)
    if not claimed_sha or claimed_sha.lower() != actual:
        raise HTTPException(status_code=400, detail="sha256 が束と合いません")
    return actual


def _meta(d: Path) -> dict:
    try:
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        if isinstance(meta, dict) and isinstance(meta.get("revs"), list):
            return meta
    except (OSError, ValueError):
        pass
    return {"revs": []}


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _commit(d: Path, meta: dict, data: bytes, device: str, note: str = "") -> dict:
    revs = meta["revs"]
    rev = (revs[-1]["rev"] if revs else 0) + 1
    _atomic_write(d / f"{rev}.cdsv", data)
    row = {"rev": rev, "sha256": sha256(data), "size": len(data),
           "updated_at": datetime.now(timezone.utc).isoformat(), "device": device[:64]}
    if note:
        row["note"] = note
    revs.append(row)
    dropped = revs[:-KEEP]
    meta["revs"] = revs[-KEEP:]
    _atomic_write(d / "meta.json", json.dumps(meta, ensure_ascii=False).encode("utf-8"))   # 台帳を先に直してから古い束を消す
    for old in dropped:
        (d / f"{old['rev']}.cdsv").unlink(missing_ok=True)
    return row


def put(user_id: str, app: str, data: bytes, claimed_sha: str, base_rev: int, force: bool, device: str) -> dict:
    """束を保存する。返り値 {"status": "saved"|"same"|"conflict", "rev", "sha256"}。"""
    digest = validate_bundle(data, claimed_sha)
    d = _dir(user_id, app, create=True)
    with _lock(user_id, app):
        meta = _meta(d)
        latest = meta["revs"][-1] if meta["revs"] else None
        if latest and latest["sha256"] == digest:
            return {"status": "same", "rev": latest["rev"], "sha256": digest}
        current = latest["rev"] if latest else 0
        if not force and base_rev != current:
            return {"status": "conflict", "rev": current, "sha256": latest["sha256"] if latest else ""}
        row = _commit(d, meta, data, device)
        return {"status": "saved", "rev": row["rev"], "sha256": digest}


def _public(app: str, row: dict) -> dict:
    return {"app": app, "rev": row["rev"], "sha256": row["sha256"], "size": row["size"],
            "updated_at": row["updated_at"], "device": row.get("device", "")}


def list_latest(user_id: str) -> list[dict]:
    out = []
    user_id = str(user_id)
    root = base() / user_id
    if not _OWNER_RE.fullmatch(user_id) or not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        if d.is_dir() and APP_RE.fullmatch(d.name):
            revs = _meta(d)["revs"]
            if revs:
                out.append(_public(d.name, revs[-1]))
    return out


def list_history(user_id: str) -> list[dict]:
    """画面向け: アプリごとの最新と全版（新しい順）。"""
    out = []
    for item in list_latest(user_id):
        revs = _meta(_dir(user_id, item["app"]))["revs"]
        out.append({**item, "versions": [_public(item["app"], r) for r in reversed(revs)]})
    return out


def read(user_id: str, app: str, rev: int | None = None) -> tuple[dict, bytes]:
    """束を読む。rev None は最新。無ければ 404。"""
    d = _dir(user_id, app)
    revs = _meta(d)["revs"]
    row = None
    if rev is None:
        row = revs[-1] if revs else None
    else:
        row = next((r for r in revs if r["rev"] == rev), None)
    if row is None:
        raise HTTPException(status_code=404, detail="セーブがありません")
    path = d / f"{row['rev']}.cdsv"
    try:
        return row, path.read_bytes()
    except OSError:
        raise HTTPException(status_code=404, detail="セーブがありません") from None


def restore(user_id: str, app: str, rev: int, device: str) -> dict:
    """その版を新しい最新にする（前の最新は履歴に残る）。すでに最新と同じ中身なら何もしない。"""
    d = _dir(user_id, app)
    with _lock(user_id, app):
        row, data = read(user_id, app, rev)
        meta = _meta(d)
        latest = meta["revs"][-1]
        if latest["sha256"] == row["sha256"]:
            return {"rev": latest["rev"], "sha256": latest["sha256"], "restored_from": rev, "unchanged": True}
        new = _commit(d, meta, data, device, note=f"restore {rev}")
        return {"rev": new["rev"], "sha256": new["sha256"], "restored_from": rev, "unchanged": False}
