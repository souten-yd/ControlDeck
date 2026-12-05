"""掲示板まわりの切り替え（`data/board/settings.json`・環境変数が優先）。既定はどれも「今まで通り」。

- `scope_mode`（環境変数 CONTROL_DECK_BOARD_SCOPE_MODE）: 担当範囲の外を編集しようとしたとき。`warn`（既定: 警告と記録だけ）・`block`（止める）・`off`（見ない）。
- `swarm_claim`（CONTROL_DECK_BOARD_SWARM_CLAIM=1）: Nexarch の swarm の仕事の割り振りを、掲示板の取得（claim_next・期限・延長）に乗せる。既定は切（今のまま）。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from app.config import data_dir

SCOPE_MODES = ("warn", "block", "off")
_TRUE = ("1", "true", "yes", "on")


def _path() -> Path:
    return data_dir() / "board" / "settings.json"


def _read() -> dict:
    try:
        raw = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def scope_mode() -> str:
    value = str(os.environ.get("CONTROL_DECK_BOARD_SCOPE_MODE") or _read().get("scope_mode") or "warn").lower()
    return value if value in SCOPE_MODES else "warn"


def swarm_claim() -> bool:
    env = os.environ.get("CONTROL_DECK_BOARD_SWARM_CLAIM")
    if env is not None:
        return env.strip().lower() in _TRUE
    return _read().get("swarm_claim") is True


def update(**fields: object) -> dict:
    data = _read()
    if "scope_mode" in fields:
        if fields["scope_mode"] not in SCOPE_MODES:
            raise ValueError(f"scope_mode は {list(SCOPE_MODES)} のどれかです")
        data["scope_mode"] = fields["scope_mode"]
    if "swarm_claim" in fields:
        data["swarm_claim"] = bool(fields["swarm_claim"])
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)
    return data
