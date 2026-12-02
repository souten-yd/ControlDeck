"""経路（宛先）ごとの時間の受け身の記録: 指数移動平均 EMA・直近 50 件の p95・失敗・続けて遅い回数。

Noesis の複数のつなぎ先の使い分け（news/hub_route.py）が先に作った部品を、推論ノードの振り分け
（models_mgmt/nodes.py）と共有するために切り出した（再発明しない。二重に作らない）。確かめのための通信は足さず、
通信のたびに呼び出し側が値を渡す。
"""
from __future__ import annotations

from collections import deque

RING = 50


class Stat:
    __slots__ = ("ema", "ring", "n", "errors", "slow_streak", "last_ms", "last_at", "last_status", "hedge_wins", "chosen")

    def __init__(self) -> None:
        self.ema: float | None = None
        self.ring: deque[float] = deque(maxlen=RING)
        self.n = self.errors = self.slow_streak = self.hedge_wins = self.chosen = 0
        self.last_ms = 0.0
        self.last_at = 0.0
        self.last_status = 0

    def observe(self, ms: float, status: int, *, slow_ms: float | None = None, count_slow: bool = True) -> bool:
        """1 回の通信を記録する。失敗（status 0 か 5xx）かどうかを返す。slow_ms を超えるか失敗が続くと slow_streak が増える。"""
        import time

        self.n += 1
        self.last_ms, self.last_at, self.last_status = ms, time.time(), status
        failed = status == 0 or status >= 500
        if failed:
            self.errors += 1
        else:
            self.ema = ms if self.ema is None else self.ema * 0.8 + ms * 0.2
            self.ring.append(ms)
        if count_slow:
            self.slow_streak = self.slow_streak + 1 if (failed or (slow_ms is not None and ms > slow_ms)) else 0
        return failed

    def p95(self) -> float | None:
        if not self.ring:
            return None
        rows = sorted(self.ring)
        return rows[min(len(rows) - 1, int(round(0.95 * (len(rows) - 1))))]

    def view(self) -> dict:
        return {"n": self.n, "errors": self.errors, "ema_ms": round(self.ema, 1) if self.ema is not None else None, "p95_ms": round(self.p95(), 1) if self.ring else None,
                "last_ms": round(self.last_ms, 1), "slow_streak": self.slow_streak, "hedge_wins": self.hedge_wins, "chosen": self.chosen}
