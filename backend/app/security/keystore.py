"""鍵の保存庫の共通部品（2026-11-29 利用者「同じことをする部品は 1 つに」）。

`research_keys`・`knowledge/sources`・`integrations/opencode/zen`・`models_mgmt/hf` が各自に書いていた
「JSON ファイルに Fernet で暗号化した値を置く・0600 で原子的に書く・壊れた鍵は未設定として扱う・末尾 4 文字のヒント」を 1 か所にまとめた。
暗号そのものは `security/crypto`（data_dir/secret.key の Fernet）。保存の形（ファイルの場所・中身・暗号文）は呼び出し側が決めたまま変えない。
値はログ・例外に出さない（復号の失敗は空文字として握る）。
"""
from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from pathlib import Path


def seal(plain: str) -> str:
    from app.security.crypto import encrypt_text

    return encrypt_text(plain)


def unseal(token: object) -> str:
    """復号した値。無い・壊れている・秘密鍵が変わった場合は空（値も理由も出さない）。"""
    if not token:
        return ""
    from app.security.crypto import decrypt_text

    try:
        return decrypt_text(str(token))
    except Exception:  # noqa: BLE001 - 壊れた鍵は未設定として扱う
        return ""


def tail_hint(value: str, *, minimum: int = 12) -> str:
    """末尾 4 文字（短い値は出さない）。"""
    return f"••••{value[-4:]}" if len(value) >= minimum else ("••••" if value else "")


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def write_json(path: Path, raw: dict) -> None:
    """tmp に書いて 0600 にして置き換える（途中で読まれても壊れない）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(raw), encoding="utf-8")
    tmp.chmod(0o600)
    os.replace(tmp, path)


class NamedKeys:
    """`{"keys": {名前: 暗号文}, ...}` の形の保存庫（調査・公開データの鍵）。他のトップレベル項目は呼び出し側が持つ。"""

    def __init__(self, path: Callable[[], Path]) -> None:
        self._path = path
        self.lock = threading.Lock()

    def load(self) -> dict:
        return read_json(self._path())

    def save(self, raw: dict) -> None:
        write_json(self._path(), raw)

    def secret(self, name: str) -> str:
        return unseal(self.load().get("keys", {}).get(name))

    def set_many(self, values: dict[str, str], *, known: Callable[[str], bool], unknown: Callable[[str], Exception],
                 strip_empty: bool = True) -> None:
        """空は削除。知らない名前は unknown(name) の例外で拒む。strip_empty=False は空白だけの値も保存する（従来の sources の挙動）。"""
        with self.lock:
            raw = self.load()
            keys = raw.setdefault("keys", {})
            for name, value in values.items():
                if not known(name):
                    raise unknown(name)
                if (str(value).strip() if strip_empty else value):
                    keys[name] = seal(str(value).strip())
                else:
                    keys.pop(name, None)
            self.save(raw)
