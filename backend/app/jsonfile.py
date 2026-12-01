"""JSON を壊さずに書く共通の関数（重複の整理・2026-12-01）。

一時ファイルを最初から決めた権限（既定 0600）で O_EXCL・O_NOFOLLOW で作り、fsync してから置き換える。
途中で止まっても半端なファイルを残さず、書いている間も他の利用者に読める瞬間を作らない。
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path


def write_json(path: Path, value: object, *, mode: int = 0o600, indent: int | None = 2,
               make_parents: bool = False) -> None:
    """value を path へ原子的に書く。indent=None のときは詰めて書く。"""
    path = Path(path)
    if make_parents:
        path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            if indent is None:
                json.dump(value, stream, ensure_ascii=False, separators=(",", ":"))
            else:
                json.dump(value, stream, ensure_ascii=False, indent=indent)
                stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
