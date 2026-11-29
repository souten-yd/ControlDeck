"""機能マップの API。正本は feature_map.py（コードから作る）。ここは JSON にして返すだけ（手で写さない）。

目的: 画面（ルートマップの「機能」）が、機能の一覧・検索・詳細をこの 1 本の応答から描く。管理者（settings.manage）だけが読める。
根拠: 2026-11-29 利用者「機能マップのようなものがあれば開発が効率的にならないか」。
"""
from __future__ import annotations

from functools import lru_cache

from fastapi import APIRouter, Depends

from app import feature_map
from app.models import User
from app.security.deps import require_permission

router = APIRouter(prefix="/feature-map", tags=["feature-map"])
ADMIN = require_permission("settings.manage")


@lru_cache(maxsize=1)
def _cached() -> dict:
    # コードは再起動まで変わらない（ファイルの置き場所・経路は起動時の姿）。API の経路の収集は重いので 1 回だけ
    return feature_map.build()


@router.get("")
def get_feature_map(user: User = Depends(ADMIN)):
    del user
    return _cached()
