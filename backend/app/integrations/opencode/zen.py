"""OpenCode Zen（無料モデル）の API キーの窓口。

Zen の無料モデルは OpenCode の中からしか使えない（他の道具は 403）ので、ControlDeck のゲートウェイは通らない。
開発用サンドボックスの箱の OpenCode が opencode.ai へ直接繋ぐときだけ、環境変数 OPENCODE_API_KEY で渡す。
保存は cloud.py のキーと同じ部品（security/crypto の暗号化・0600・原子的な置き換え）。値は返さず末尾 4 文字だけ。
"""
from __future__ import annotations

from pathlib import Path

from app.config import data_dir
from app.security import keystore

MAX_LENGTH = 512


class ZenKeyError(ValueError):
    pass


def _path() -> Path:
    return data_dir() / "opencode-zen.json"


def _read() -> dict:
    return keystore.read_json(_path())


def get() -> str:
    """復号したキー。無ければ空（秘密鍵が変わった等も空。値は出さない）。"""
    return keystore.unseal(_read().get("key"))


def hint() -> str:
    return str(_read().get("key_hint") or "")


def configured() -> bool:
    return bool(_read().get("key"))


def set(key: str) -> None:  # noqa: A001
    key = (key or "").strip()
    if not key:
        clear()
        return
    if len(key) > MAX_LENGTH or any(ch.isspace() for ch in key):
        raise ZenKeyError("キーの形が正しくありません")
    keystore.write_json(_path(), {"key": keystore.seal(key), "key_hint": key[-4:]})


def clear() -> None:
    try:
        _path().unlink()
    except FileNotFoundError:
        pass
