"""つまずきの出来事を 1 日 1 回集めて送り箱へ（news_loop から 1 分ごとに呼ばれ、間隔が来たときだけ動く。評価 2026-12-05 で 1 時間ごとは過剰と判断）。重い読みは 1 日 1 回・直近 3 日だけ（GitHub は読まない）。
同じ出来事は uid が決まっているので、送り箱が重複を入れない（再集計で増えない）。"""
from __future__ import annotations

import asyncio
import time

INTERVAL = 86400.0
DAYS = 3.0
_last = 0.0


async def tick(now: float | None = None) -> dict | None:
    global _last
    t = time.time() if now is None else now
    if t - _last < INTERVAL:
        return None
    _last = t
    from app.board import pitfalls

    recs = await asyncio.to_thread(pitfalls.collect_local, DAYS)
    return await pitfalls.ingest(recs) if recs else None
