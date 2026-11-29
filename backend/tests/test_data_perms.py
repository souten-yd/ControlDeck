"""data ディレクトリの権限の是正。

目的: 起動時に data を 0700、DB・鍵・設定 JSON を 0600 相当にする。既存の 0775 / 0644 を直し、
所有者が違うもの・symlink は触らず、全体の umask は変えない。根拠: 2026-11-29 全体の監査 §2.1。
"""
import os
import stat

from app.security import data_perms


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_harden_fixes_directory_db_and_keys(tmp_path):
    data = tmp_path / "data"
    (data / "news").mkdir(parents=True)
    files = [data / "control-deck.db", data / "secret.key", data / "remote_desktop.json", data / "news" / "news.sqlite3"]
    for f in files:
        f.write_text("x")
        f.chmod(0o664)
    data.chmod(0o775)
    result = data_perms.harden(data)
    assert mode(data) == 0o700
    assert all(mode(f) == 0o600 for f in files)
    assert result["directory"] == 1 and result["files"] == 4
    assert data_perms.harden(data) == {"directory": 0, "files": 0}      # 2 回目は何もしない


def test_harden_keeps_owner_exec_bits_and_does_not_follow_symlinks(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    script = data / "run.sh"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    outside = tmp_path / "outside.txt"
    outside.write_text("x")
    outside.chmod(0o644)
    (data / "link").symlink_to(outside)
    data_perms.harden(data)
    assert mode(script) == 0o700
    assert mode(outside) == 0o644


def test_harden_does_not_change_process_umask(tmp_path):
    before = os.umask(0o022)
    try:
        data_perms.harden(tmp_path)
        assert os.umask(0o022) == 0o022
    finally:
        os.umask(before)


def test_harden_missing_directory_does_not_raise(tmp_path):
    assert data_perms.harden(tmp_path / "nope") == {"directory": 0, "files": 0}
