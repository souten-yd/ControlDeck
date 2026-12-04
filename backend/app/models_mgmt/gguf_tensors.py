"""GGUF のテンソル表（ヘッダだけ）から、GPU に載らないテンソルの大きさを数える。

llama.cpp の --lazy-mode auto（既定）では、Qwen4（qwen4exp）の N-gram の表（per_layer_token_embd.weight）は
GPU へ載らずディスクから読まれる。ファイルの大きさをそのまま VRAM の見積りにすると、実測の約 25.7GB に対し
36GB と見て、32GB の GPU では「置ける見込みなし」と即座に断ってしまう（2026-12-04 本番）。
テンソルの中身は読まない。名前・形・位置（オフセット）だけを読み、大きさは隣のオフセットとの差で出す。
"""
from __future__ import annotations

import struct
from pathlib import Path

# GPU へ載らない（lazy でディスクから読まれる）テンソル名の部分一致。
LAZY_TENSOR_MARKERS = ("per_layer_token_embd",)

_SCALAR = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
_cache: dict[tuple[str, int, int], int] = {}


def _lazy_bytes_uncached(path: Path, size: int) -> int:
    with path.open("rb") as f:
        if f.read(4) != b"GGUF":
            return 0
        f.read(4)
        n_tensors, n_kv = struct.unpack("<QQ", f.read(16))
        if n_tensors > 1_000_000 or n_kv > 1_000_000:
            return 0

        def text() -> str:
            (n,) = struct.unpack("<Q", f.read(8))
            return f.read(min(n, 1 << 20)).decode("utf-8", "replace")

        def skip(kind: int) -> int | None:
            if kind == 8:
                text()
            elif kind == 9:
                (item,) = struct.unpack("<I", f.read(4))
                (n,) = struct.unpack("<Q", f.read(8))
                if item in _SCALAR:
                    f.seek(_SCALAR[item] * n, 1)
                else:
                    for _ in range(n):
                        skip(item)
            else:
                raw = f.read(_SCALAR[kind])
                return int.from_bytes(raw, "little") if kind in (4, 10) else None
            return None

        alignment = 32
        for _ in range(n_kv):
            key = text()
            (kind,) = struct.unpack("<I", f.read(4))
            got = skip(kind)
            if key == "general.alignment" and got:
                alignment = int(got)
        tensors: list[tuple[str, int]] = []
        for _ in range(n_tensors):
            name = text()
            (dims,) = struct.unpack("<I", f.read(4))
            f.seek(8 * dims + 4, 1)
            (offset,) = struct.unpack("<Q", f.read(8))
            tensors.append((name, offset))
        pos = f.tell()
    data_start = (pos + alignment - 1) // alignment * alignment
    ends = sorted(offset for _name, offset in tensors) + [max(0, size - data_start)]
    total = 0
    for name, offset in tensors:
        if any(marker in name for marker in LAZY_TENSOR_MARKERS):
            nxt = next(end for end in ends if end > offset)
            total += nxt - offset
    return total


def lazy_tensor_bytes(path: str) -> int:
    """GPU へ載らないテンソルの合計バイト数。読めない・GGUF でないときは 0（差し引かない側に倒す）。"""
    try:
        p = Path(path)
        stat = p.stat()
        key = (str(p), stat.st_size, stat.st_mtime_ns)
        if key not in _cache:
            if len(_cache) > 256:
                _cache.clear()
            _cache[key] = _lazy_bytes_uncached(p, stat.st_size)
        return _cache[key]
    except (OSError, struct.error, KeyError, ValueError, StopIteration):
        return 0
