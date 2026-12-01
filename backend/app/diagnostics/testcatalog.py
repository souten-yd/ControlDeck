"""診断の「試験」欄の脇に出す、試験の目録の数（目的の未記入・対象の消えた試験）。数だけで、要対応（ホーム）には出さない。

- 集計は汎用の道具 tools/testharness の catalogtool（`./deck.sh tests catalog|orphans` と同じ）。ControlDeck の機能・ルートの id は
  `app.maintenance.test_ids.collect()`（feature_map・route_map）を同じプロセスの中で呼ぶ。
- 試験ファイル数百を読むので 10 分は使い回す。リポジトリの試験が無い環境（配布先など）は available=False。
"""
from __future__ import annotations

import sys
import threading
import time

from app.config import REPO_ROOT

_TTL = 600.0
_lock = threading.Lock()
_cache: dict = {}


def summary() -> dict:
    now = time.monotonic()
    with _lock:
        if _cache and now - _cache["at"] < _TTL:
            return _cache["data"]
    tool = str(REPO_ROOT / "tools" / "testharness")
    if not (REPO_ROOT / "testharness.toml").is_file():
        return {"available": False}
    if tool not in sys.path:
        sys.path.append(tool)
    try:
        from testharness import catalogtool, config as cfgmod  # noqa: PLC0415 - 標準ライブラリだけの汎用の道具

        from app.maintenance import test_ids

        cfg = cfgmod.load(REPO_ROOT / "testharness.toml")
        files = catalogtool.collect(cfg)
        ids = catalogtool.apply_ids(files, test_ids.collect())
        data = {"available": True, **catalogtool.summary(files, ids, REPO_ROOT)}
    except Exception as exc:  # noqa: BLE001 - 診断の画面を壊さない
        data = {"available": False, "reason": f"{type(exc).__name__}"}
    with _lock:
        _cache.update(at=now, data=data)
    return data
