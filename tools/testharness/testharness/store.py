"""台帳の置き場。リポジトリの設定（`[harness] store`）で決める。既定は `~/.local/share/testharness/<リポジトリ名>/`。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Store:
    root: Path

    def sub(self, name: str) -> Path:
        path = self.root / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def live(self) -> Path:          # 動いている実行の印（掃除が止めてはいけない範囲）
        return self.sub("live")

    @property
    def ports(self) -> Path:         # ポートの予約の印
        return self.sub("ports")

    @property
    def artifacts(self) -> Path:     # 失敗の成果物
        return self.sub("artifacts")

    @property
    def db(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        return self.root / "results.sqlite3"
