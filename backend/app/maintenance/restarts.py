"""直前の再起動が本体の更新（計画どおり）か。自動の再開の回数に数えないために使う。

本体の更新は、適用の前に data/updates/backup-<時刻> を作る。直前 15 分に控えがあれば、計画どおりの再起動と見る。
2026-11-28: Claude の Release が続き、AI チーム（30 分に 2 回）と取得の Job（3 回）の自動の再開が上限で止まった。
上限は「落ちて再起動を繰り返す」のを止めるためのもので、更新の再起動は数えない。
"""
from __future__ import annotations

import time

PLANNED_UPDATE_WINDOW = 15 * 60


def planned_update_restart(now: float | None = None) -> bool:
    from app.config import data_dir

    now = time.time() if now is None else now
    try:
        stamps = [int(p.name.split("-", 1)[1]) for p in (data_dir() / "updates").glob("backup-*")
                  if p.name.split("-", 1)[1].isdigit()]
    except OSError:
        return False
    return bool(stamps) and now - max(stamps) < PLANNED_UPDATE_WINDOW
