"""データの置き場（data ディレクトリ）の権限を、起動時に 0700 / 0600 へ作る・直す。

DB（パスワードのハッシュ・passkey・暗号化済みの TOTP・会話の本文）や鍵が、同じ機械の他のユーザーから
読めないようにする（2026-11-29 安全の監査 §2.1: data が 0775、DB が 0644 だった）。
- data ディレクトリ自体を 0700 にする（中の全部へ他ユーザーが入れなくなる）。
- 直下のファイル（DB・鍵・設定 JSON）と news/ の直下のファイルは、グループ・その他の権限を外す（0600 相当）。
- 全体の umask は変えない（端末・Files・Git で利用者が作るファイルまで 0600 になるため）。
所有者が自分でないものは触らない。失敗しても起動は止めない（ログだけ）。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger("control_deck.security")

_SUBDIRS_WITH_FILES = ("news",)


def _strip_group_other(path: Path, uid: int) -> bool:
    try:
        st = path.lstat()
    except OSError:
        return False
    if st.st_uid != uid or not (st.st_mode & 0o077) or path.is_symlink():
        return False
    try:
        path.chmod(st.st_mode & 0o7700)
    except OSError as exc:
        logger.warning("権限を直せません: %s (%s)", path.name, exc)
        return False
    return True


def harden(data: Path) -> dict[str, int]:
    """data 以下の権限を直し、直した数を返す。"""
    uid = os.geteuid()
    fixed = {"directory": 0, "files": 0}
    try:
        st = data.stat()
        if st.st_uid == uid and (st.st_mode & 0o777) != 0o700:
            data.chmod(0o700)
            fixed["directory"] = 1
    except OSError as exc:
        logger.warning("data ディレクトリの権限を直せません: %s", exc)
        return fixed
    folders = [data, *(data / name for name in _SUBDIRS_WITH_FILES)]
    for folder in folders:
        if not folder.is_dir():
            continue
        if folder != data:
            _strip_group_other(folder, uid)
        for child in folder.iterdir():
            if child.is_file() and not child.is_symlink() and _strip_group_other(child, uid):
                fixed["files"] += 1
    if fixed["directory"] or fixed["files"]:
        logger.info("data の権限を直しました（ディレクトリ %d・ファイル %d）", fixed["directory"], fixed["files"])
    return fixed

