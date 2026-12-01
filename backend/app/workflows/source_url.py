"""資料の URL を同じものとして比べるための正規化（重複の整理・2026-12-01）。

文献の台帳（reference_registry）の重複の鍵はこの結果のハッシュで、保存済み。
形を変えると既存の文献と重ならなくなるので、変えるときは台帳の移行を一緒に行う。
"""
from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit


def canonical_url(url: str) -> str:
    """scheme・host を小文字に、末尾の / と #以降を落とす。読めない値はそのまま返す。"""
    value = url.strip()
    if not value:
        return ""
    try:
        parts = urlsplit(value)
        path = parts.path.rstrip("/") or "/"
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))
    except ValueError:
        return value
