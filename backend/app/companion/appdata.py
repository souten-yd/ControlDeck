"""アプリの素材（画像・音・設定など）の置き場と配信の部品。設計は docs/design-companion-stopwatch.md 14 章。

置き場は `data/companion/apps/<app_id>/data/` の下。機器（ランチャー入りの StopWatch・CoreS3）が HEAD で大きさを見て、
Range で分けて取り寄せる（ChaosHead など。Content-Length 必須・chunked 不可）。入れるのは管理者だけ（zip を展開して丸ごと入れ替え）と、
GitHub Release の取り込み（apps.import_latest が bin と対で。stage_zip_file → swap_in → finish/rollback）。
パスは resolve して置き場の中か確かめる（`..`・絶対パス・symlink で外へ出るものは拒否）。
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import shutil
import stat
import threading
import uuid
import zipfile
import zlib
from pathlib import Path, PurePosixPath

from fastapi import HTTPException

from app.config import data_dir

# ChaosHead は台詞の声（約 2,300 本・約 400MB の 16 kHz WAV）を足すと、包み 約 310MB・展開後 約 460MB・約 4,100 件になる（2026-12-08）。
# 置き場は 1 アプリ 1 つで管理者だけが入れる。上限は zip 爆弾と取り違えを止めるためのもの。
MAX_ZIP_BYTES = 768 * 1024 * 1024       # 包み（zip）の大きさ
MAX_TOTAL_BYTES = 1024 * 1024 * 1024    # 展開後の合計
MAX_FILES = 8192
CHUNK = 64 * 1024
CRC_CHUNK = 1024 * 1024                 # 目録の CRC32 を 1MB ずつ計算する
INDEX_MAGIC = "CDIDX1"
log = logging.getLogger(__name__)
_index_lock = threading.Lock()          # 目録の作り直しは同時に 1 本（532MB で数秒かかるため、重複を避ける）
_HEADER = re.compile(r"^CDIDX1 count=(\d+) bytes=(\d+) rev=([0-9a-f]{16}) root=(\S*) last=(.*)$")


def root(app_id: str) -> Path:
    return data_dir() / "companion" / "apps" / app_id / "data"


def check_app(app_id: str) -> None:
    """app_id は目録（apps.APPS）の device のアプリだけ。同じ規則を 1 か所に。"""
    from app.companion import apps

    apps.sync()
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


def _extract(zf: zipfile.ZipFile, infos: list[zipfile.ZipInfo], stage: Path) -> int:
    """検査しながら stage へ展開する（symlink・不正なパス・置き場の外・展開後の過大は 422/413）。返すのは書いた合計バイト数。
    import_zip と stage_zip_file の共通部分。"""
    total = 0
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
    return total


def _new_stage(app_id: str) -> Path:
    parent = root(app_id).parent
    parent.mkdir(parents=True, exist_ok=True)
    stage = parent / f".data-new-{uuid.uuid4().hex[:8]}"
    stage.mkdir()
    return stage


def _swap(app_id: str, stage: Path) -> Path | None:
    """stage を置き場と入れ替える（rename）。古い置き場の行き先（無ければ None）を返す。目録は作り直す（失敗しても入れ替えは成功）。"""
    base = root(app_id)
    old = None
    if base.exists():
        old = base.parent / f".data-old-{uuid.uuid4().hex[:8]}"
        base.rename(old)
    stage.rename(base)
    try:
        with _index_lock:
            write_index(app_id)
    except Exception:      # 目録が作れなくても入れ替えは成功（次の要求で作り直す）
        log.exception("素材の目録を作れませんでした: %s", app_id)
    return old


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
    stage = _new_stage(app_id)
    try:
        total = _extract(zf, infos, stage)
        old = _swap(app_id, stage)
        if old is not None:
            shutil.rmtree(old, ignore_errors=True)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return {"files": len(infos), "bytes": total}


# ---- 本体（bin）と素材を対で取り込む部品（apps.import_latest が使う）----
# 順: stage_zip_file（一時の場所へ展開・照合）→ swap_in（置き場を入れ替え・古い置き場は残す）→ bin を公開
#     → 成功なら finish（古い置き場を捨てる）、失敗なら rollback（古い置き場を戻す）。途中で失敗したら discard で一時の物を捨てる。

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(CRC_CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def catalog_crc_of_json(directory: Path, prefix: str) -> int | None:
    """`<directory>/<prefix>manifest.json` の catalogCrc（無い・読めない・整数でない → None）。"""
    try:
        value = json.loads((directory / prefix / "manifest.json").read_text(encoding="utf-8")).get("catalogCrc")
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _crc_of_bin(directory: Path, prefix: str) -> int | None:
    """`<directory>/<prefix>manifest.bin`（先頭 magic `CHMF`・オフセット 16 から uint32 LE）の CRC。形が違えば None。"""
    try:
        head = (directory / prefix / "manifest.bin").open("rb").read(20)
    except OSError:
        return None
    if len(head) < 20 or head[:4] != b"CHMF":
        return None
    return int.from_bytes(head[16:20], "little")


def verify_catalog(directory: Path, prefix: str, crc: int | None) -> None:
    """ChaosHead の形（manifest.json か manifest.bin が展開先にある）のときだけ、両方の目録 CRC が crc と一致するか確かめる。
    どちらも無い zip・crc の指定が無いときは飛ばす（数・大きさ・sha256 の照合だけ）。"""
    if crc is None:
        return
    has_json = (directory / prefix / "manifest.json").is_file()
    has_bin = (directory / prefix / "manifest.bin").is_file()
    if not (has_json or has_bin):
        return
    if catalog_crc_of_json(directory, prefix) != crc:
        raise HTTPException(status_code=422, detail="素材の manifest.json の catalogCrc が Release の宣言と合いません。登録しません")
    if _crc_of_bin(directory, prefix) != crc:
        raise HTTPException(status_code=422, detail="素材の manifest.bin の目録 CRC が Release の宣言と合いません。登録しません")


def current_matches(app_id: str, prefix: str, files: int, total: int, crc: int | None) -> bool:
    """今の置き場が宣言と同じか（取り直し不要か）。目録の count・bytes が files・bytes と同じで、かつ catalogCrc が指定されていて
    今の `<prefix>manifest.json` のそれと同じときだけ True（CRC の指定が無ければ中身を判別できないので False）。"""
    if crc is None:
        return False
    try:
        m = _HEADER.match(get_index(app_id).split("\n", 1)[0])
    except HTTPException:
        return False
    if not m or int(m.group(1)) != files or int(m.group(2)) != total:
        return False
    return catalog_crc_of_json(root(app_id), prefix) == crc


def stage_zip_file(app_id: str, zip_path: Path, prefix: str, files: int, total: int, crc: int | None) -> Path:
    """ファイルの zip から prefix で始まる項目だけを一時の場所（置き場の親の `.data-new-*`）へ展開し、数・合計・目録 CRC を照合する。
    検査（zip slip・symlink・過大・数の上限）は import_zip と同じ。不一致・不正は一時の物を捨てて 422/413。成功なら一時の場所を返す。"""
    check_app(app_id)
    try:
        zf = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError):
        raise HTTPException(status_code=422, detail="zip として読めません") from None
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir() and i.filename.startswith(prefix)]
        if not infos or len(zf.infolist()) > MAX_FILES:
            raise HTTPException(status_code=422, detail="包みに素材がないか、ファイル数が多すぎます")
        if sum(i.file_size for i in infos) > MAX_TOTAL_BYTES:
            raise HTTPException(status_code=413, detail="展開後が大きすぎます")
        stage = _new_stage(app_id)
        try:
            written = _extract(zf, infos, stage)
            if len(infos) != files or written != total:
                raise HTTPException(status_code=422, detail=f"素材の数・大きさが Release の宣言と合いません（{len(infos)} 件 {written} B）。登録しません")
            verify_catalog(stage, prefix, crc)
        except BaseException:
            shutil.rmtree(stage, ignore_errors=True)
            raise
    return stage


def swap_in(app_id: str, stage: Path) -> Path | None:
    """一時の場所を置き場と入れ替えて目録を作り直す。古い置き場（rollback / finish へ渡す）を残して返す。"""
    return _swap(app_id, stage)


def finish(old: Path | None) -> None:
    if old is not None:
        shutil.rmtree(old, ignore_errors=True)


def rollback(app_id: str, old: Path | None) -> None:
    """swap_in を元に戻す（今の置き場を捨て、古い置き場を戻して目録を作り直す。古い置き場が無かったなら置き場と目録を消す）。"""
    base = root(app_id)
    shutil.rmtree(base, ignore_errors=True)
    if old is not None:
        old.rename(base)
        try:
            with _index_lock:
                write_index(app_id)
        except Exception:
            log.exception("素材の目録を作れませんでした: %s", app_id)
    else:
        index_path(app_id).unlink(missing_ok=True)


def discard(path: Path | None) -> None:
    if path is not None:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)


# ---- 素材の目録（ランチャーが SD の素材を Wi-Fi で差分更新するための一覧）----
# 契約（ランチャー側と共有。変えない）: 1 行目 `CDIDX1 count=<件数> bytes=<合計> rev=<16 桁 hex> root=<SD の置き場>`、
# 2 行目以降 `<size> <crc32 8 桁 hex 小文字> <置き場からの相対パス>`（パスのバイト順の昇順・改行は \n）。
# rev は 2 行目以降を連結した本文の sha256 の先頭 16 桁。置き場の外（data-index.txt）へ原子的に書いて使い回す。

def index_path(app_id: str) -> Path:
    return root(app_id).parent / "data-index.txt"


def _crc32(path: Path) -> int:
    crc = 0
    with path.open("rb") as f:
        while True:
            chunk = f.read(CRC_CHUNK)
            if not chunk:
                break
            crc = zlib.crc32(chunk, crc)
    return crc & 0xFFFFFFFF


def _safe_rel(rel: str) -> bool:
    """目録に載せてよい相対パスか。空白・改行・制御文字・`..`・先頭 `/`・`\\` を含むものは載せない（1 行 3 項目の形が壊れるため）。"""
    if not rel or rel.startswith("/") or "\\" in rel:
        return False
    if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in rel):
        return False
    return all(p not in ("", ".", "..") for p in rel.split("/"))


def build_index(app_id: str) -> str:
    """置き場を歩いて目録の本文を作る（通常のファイルだけ・symlink は辿らない・怪しいパスはログへ出して載せない）。"""
    from app.companion import apps

    base = root(app_id)
    entries: list[tuple[bytes, int, int, str]] = []
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
        for name in filenames:
            full = Path(dirpath) / name
            rel = full.relative_to(base).as_posix()
            if full.is_symlink() or not full.is_file():
                continue
            if not _safe_rel(rel):
                log.warning("素材の目録に載せないパス（空白・制御文字・不正な段）: %s %r", app_id, rel)
                continue
            entries.append((rel.encode("utf-8"), full.stat().st_size, _crc32(full), rel))
    entries.sort(key=lambda e: e[0])
    body = "".join(f"{size} {crc:08x} {rel}\n" for _, size, crc, rel in entries)
    rev = hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]
    total = sum(e[1] for e in entries)
    present = {e[3] for e in entries}
    last = ",".join(p for p in apps.sd_last(app_id) if p in present)      # 後から置くファイル（置き場に実在する物だけ・この順）
    return f"{INDEX_MAGIC} count={len(entries)} bytes={total} rev={rev} root={apps.sd_root(app_id)} last={last}\n{body}"


def write_index(app_id: str) -> str:
    """目録を作り直して置き場の外へ原子的に書く（temp → os.replace）。返すのは本文。"""
    text = build_index(app_id)
    path = index_path(app_id)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return text


def index_rev(text: str) -> str:
    m = _HEADER.match(text.split("\n", 1)[0])
    return m.group(3) if m else ""


def _header_ok(app_id: str, text: str) -> bool:
    """控えた目録の root・last が今の表と合うか（表を変えたら作り直す。last は実在する物だけなので、表の並びの部分列であること）。"""
    from app.companion import apps

    m = _HEADER.match(text.split("\n", 1)[0])
    if not m or m.group(4) != apps.sd_root(app_id):
        return False
    got = [p for p in m.group(5).split(",") if p]
    want = iter(apps.sd_last(app_id))
    return all(p in want for p in got)


def get_index(app_id: str) -> str:
    """目録の本文。無い・置き場より古い・root が今の表と違う・壊れているときは、作り直してから返す。素材が無いアプリは 404。
    古さは置き場（data/）の更新時刻と目録のそれの比べ（import_zip は入れ替えのたびに目録も作り直すので通常は常に新しい）。"""
    check_app(app_id)
    base = root(app_id)
    if not base.is_dir():
        raise HTTPException(status_code=404, detail="素材がありません")
    path = index_path(app_id)
    try:
        if path.stat().st_mtime_ns >= base.stat().st_mtime_ns:
            text = path.read_text(encoding="utf-8")
            if _header_ok(app_id, text):
                return text
    except (OSError, UnicodeDecodeError):
        pass
    with _index_lock:                    # 待っている間に別の要求が作り終えていれば使う
        try:
            if path.stat().st_mtime_ns >= base.stat().st_mtime_ns:
                text = path.read_text(encoding="utf-8")
                if _header_ok(app_id, text):
                    return text
        except (OSError, UnicodeDecodeError):
            pass
        return write_index(app_id)
