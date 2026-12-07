"""アプリの素材（画像・音・設定など）の置き場と配信の部品。設計は docs/design-companion-stopwatch.md 14 章。

置き場は `data/companion/apps/<app_id>/data/` の下。機器（ランチャー入りの StopWatch・CoreS3）が HEAD で大きさを見て、
Range で分けて取り寄せる（ChaosHead など。Content-Length 必須・chunked 不可）。入れるのは管理者だけ（zip を展開して丸ごと入れ替え）。
パスは resolve して置き場の中か確かめる（`..`・絶対パス・symlink で外へ出るものは拒否）。
"""
from __future__ import annotations

import io
import shutil
import stat
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from fastapi import HTTPException

from app.config import data_dir

# ChaosHead は台詞の声（約 2,300 本・約 400MB の 16 kHz WAV）を足すと、包み 約 310MB・展開後 約 460MB・約 4,100 件になる（2026-12-08）。
# 置き場は 1 アプリ 1 つで管理者だけが入れる。上限は zip 爆弾と取り違えを止めるためのもの。
MAX_ZIP_BYTES = 768 * 1024 * 1024       # 包み（zip）の大きさ
MAX_TOTAL_BYTES = 1024 * 1024 * 1024    # 展開後の合計
MAX_FILES = 8192
CHUNK = 64 * 1024


def root(app_id: str) -> Path:
    return data_dir() / "companion" / "apps" / app_id / "data"


def check_app(app_id: str) -> None:
    """app_id は目録（apps.APPS）の device のアプリだけ。同じ規則を 1 か所に。"""
    from app.companion import apps

    spec = apps.APPS.get(app_id)
    if spec is None or not spec["device"]:
        raise HTTPException(status_code=404, detail="知らないアプリです")


def _clean(path: str) -> PurePosixPath:
    if not path or "\x00" in path or "\\" in path or path.startswith("/"):
        raise HTTPException(status_code=400, detail="パスが不正です")
    parts = PurePosixPath(path).parts
    if not parts or any(p in ("..", ".", "") for p in parts):
        raise HTTPException(status_code=400, detail="パスが不正です")
    return PurePosixPath(*parts)


def resolve(app_id: str, path: str) -> Path:
    """置き場の中の通常のファイルだけを返す。外へ出る・無い・ファイルでない → 400/404。"""
    check_app(app_id)
    rel = _clean(path)
    base = root(app_id)
    try:
        base_real = base.resolve(strict=True)
    except (FileNotFoundError, OSError):
        raise HTTPException(status_code=404, detail="素材がありません") from None
    target = (base / rel).resolve()
    if base_real != target and base_real not in target.parents:
        raise HTTPException(status_code=400, detail="パスが置き場の外です")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="素材がありません")
    return target


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """`bytes=a-b`・`bytes=a-`・`bytes=-n`（末尾 n バイト）。None は全体。範囲外は 416。複数範囲・不正な形は全体で返す（RFC 9110 は無視してよい）。"""
    if not header:
        return None
    unit, _, spec = header.partition("=")
    if unit.strip().lower() != "bytes" or "," in spec:
        return None
    first, dash, last = spec.strip().partition("-")
    if not dash:
        return None
    try:
        if first == "":
            n = int(last)
            if n <= 0:
                raise ValueError
            start, end = max(size - n, 0), size - 1
        else:
            start = int(first)
            end = int(last) if last != "" else size - 1
    except ValueError:
        return None
    if start < 0 or start >= size or end < start:
        raise HTTPException(status_code=416, detail="範囲が合いません", headers={"Content-Range": f"bytes */{size}"})
    return start, min(end, size - 1)


def iter_range(path: Path, start: int, end: int):
    with path.open("rb") as f:
        f.seek(start)
        left = end - start + 1
        while left > 0:
            chunk = f.read(min(CHUNK, left))
            if not chunk:
                break
            left -= len(chunk)
            yield chunk


def import_zip(app_id: str, blob: bytes) -> dict:
    """zip を一時の場所へ展開し、検査が済んだら置き場を丸ごと入れ替える。zip slip・symlink・過大は拒否して何も変えない。"""
    check_app(app_id)
    if len(blob) > MAX_ZIP_BYTES:
        raise HTTPException(status_code=413, detail="包みが大きすぎます")
    try:
        zf = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile:
        raise HTTPException(status_code=422, detail="zip として読めません") from None
    infos = [i for i in zf.infolist() if not i.is_dir()]
    if not infos or len(zf.infolist()) > MAX_FILES:
        raise HTTPException(status_code=422, detail="包みが空か、ファイル数が多すぎます")
    if sum(i.file_size for i in infos) > MAX_TOTAL_BYTES:
        raise HTTPException(status_code=413, detail="展開後が大きすぎます")
    base = root(app_id)
    parent = base.parent
    parent.mkdir(parents=True, exist_ok=True)
    stage = parent / f".data-new-{uuid.uuid4().hex[:8]}"
    stage.mkdir()
    total = 0
    try:
        for info in infos:
            if stat.S_ISLNK(info.external_attr >> 16):
                raise HTTPException(status_code=422, detail=f"symlink は入れられません: {info.filename}")
            try:
                rel = _clean(info.filename)
            except HTTPException:
                raise HTTPException(status_code=422, detail=f"パスが不正です: {info.filename}") from None
            dest = stage.joinpath(*rel.parts)
            if stage.resolve() not in dest.resolve().parents:
                raise HTTPException(status_code=422, detail=f"置き場の外へ出るパスです: {info.filename}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, dest.open("wb") as out:
                while True:
                    chunk = src.read(CHUNK)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_TOTAL_BYTES:       # 申告の大きさを偽る zip 爆弾
                        raise HTTPException(status_code=413, detail="展開後が大きすぎます")
                    out.write(chunk)
        old = parent / f".data-old-{uuid.uuid4().hex[:8]}"
        if base.exists():
            base.rename(old)
        stage.rename(base)
        shutil.rmtree(old, ignore_errors=True)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return {"files": len(infos), "bytes": total}
