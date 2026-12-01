"""テスト管理ハーネスの台帳（tools/testharness の SQLite）を読むだけの口。診断の「試験」欄とホームの要対応が使う。

- 台帳の置き場は設定 `testharness_store`（既定 ~/.local/share/testharness/ControlDeck/）。ControlDeck 自身の data_dir ではない。
- 読み取り専用（`mode=ro`）で開き、要約は道具の `triage.status`（`tests status --json` と同じ中身）を使う。計算は台帳の小さな表を読むだけで、
  台帳の更新時刻が変わるか 15 秒たつまで使い回す（ホームの要約が 15 秒ごとに呼んでも負荷にならない）。
- 失敗の成果物（ログ・trace・画面写真）の中身を出すのは「台帳の artifacts に載っていて、台帳の成果物の置き場の下にある」ファイルだけ（realpath で確かめる）。
"""
from __future__ import annotations

import logging
import sqlite3
import sys
import threading
import time
from pathlib import Path

from app.config import REPO_ROOT, get_config

logger = logging.getLogger("control_deck.diagnostics.testledger")
_TTL = 15.0
_lock = threading.Lock()
_cache: dict = {}
MAX_TEXT_BYTES = 64 * 1024
TEXT_KINDS = ("tail", "log")


def store_dir() -> Path:
    configured = str(get_config().testharness_store or "").strip()
    return Path(configured).expanduser() if configured else Path.home() / ".local" / "share" / "testharness" / "ControlDeck"


def _triage_module():
    tool = str(REPO_ROOT / "tools" / "testharness")
    if tool not in sys.path:
        sys.path.append(tool)
    from testharness import triage  # noqa: PLC0415 - 道具は標準ライブラリだけ・app を import しない汎用の作り

    return triage


def _connect(root: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{root / 'results.sqlite3'}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _signature(root: Path) -> tuple:
    sig = []
    for name in ("results.sqlite3", "results.sqlite3-wal"):
        try:
            stat = (root / name).stat()
            sig.append((stat.st_mtime_ns, stat.st_size))
        except OSError:
            sig.append(None)
    return tuple(sig)


def summary() -> dict:
    """`tests status --json` と同じ中身。台帳が無い・読めないときは {"available": False, "reason": …}（診断を壊さない）。"""
    root = store_dir()
    sig = _signature(root)
    if sig[0] is None:
        return {"available": False, "reason": f"台帳がありません（{root}）。`./deck.sh tests run` で流すと作られます"}
    now = time.monotonic()
    with _lock:
        hit = _cache.get(str(root))
        if hit and hit[0] == sig and now - hit[1] < _TTL:
            return hit[2]
    try:
        conn = _connect(root)
        try:
            data = _triage_module().status(conn, repo=root.name, store=str(root))
        finally:
            conn.close()
        data["available"] = True
    except (sqlite3.Error, ImportError) as exc:
        logger.warning("試験の台帳を読めません: %s", exc)
        return {"available": False, "reason": "台帳を読めません（版が古いか壊れています）"}
    with _lock:
        _cache[str(root)] = (sig, now, data)
    return data


def notices() -> list[dict]:
    """ホームの要対応へ出す行。この変更で新しく落ちた試験・期限切れの隔離・3 日動かない失敗（それぞれ 1 行にまとめる）。"""
    data = summary()
    if not data.get("available"):
        return []
    out: list[dict] = []
    fresh = [f for f in data["new_failures"] if f["classification"] == "new_here"]
    for key, level, title, rows, hint in (
        ("new", "error", "試験: この変更で新しく落ちた", fresh, "main では通る試験です"),
        ("expired", "warning", "試験: 期限切れの隔離", data["quarantine_expired"], "直すか、理由を添えて隔離を延ばしてください"),
        ("stalled", "attention", "試験: 3 日動かない失敗", data["stalled"], "担当を決めて直すか、期限つきで隔離してください"),
    ):
        if not rows:
            continue
        ids = ",".join(str(r["id"]) for r in rows)
        first = rows[0]
        out.append({"key": f"tests:{key}:{ids}"[:80], "level": level, "title": f"{title} {len(rows)} 件",
                    "message": f"{(first['case_ids'] or [first['message'] or ''])[0]}{' ほか' if len(rows) > 1 or first['case_count'] > 1 else ''}。{hint}",
                    "to": "/diagnostics#tests", "at": float(max(r["last_seen"] or 0 for r in rows))})
    return out


def read_artifact(artifact_id: int) -> dict:
    """台帳に載った成果物 1 件。ログ（tail）は中身（最大 64KB の末尾）も返し、trace・画面写真はパスだけ。置き場の外は読まない。"""
    root = store_dir()
    base = (root / "artifacts").resolve()
    conn = _connect(root)
    try:
        row = conn.execute("SELECT id, kind, path, case_id, size FROM artifacts WHERE id=?", (artifact_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise FileNotFoundError("成果物がありません")
    path = Path(row["path"]).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise PermissionError("成果物の置き場の外、または消えています")
    result = {"id": row["id"], "kind": row["kind"], "path": str(path), "case_id": row["case_id"], "size": row["size"], "text": None}
    if row["kind"] in TEXT_KINDS:
        with path.open("rb") as handle:
            handle.seek(max(0, path.stat().st_size - MAX_TEXT_BYTES))
            result["text"] = handle.read().decode("utf-8", errors="replace")
    return result
