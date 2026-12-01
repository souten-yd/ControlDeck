"""JSON を壊さずに書く共通の関数（app.jsonfile.write_json）。

目的と根拠: 同じ「tmp に書いて置き換える」処理が 5 か所に重複していた（2026-12-01 の重複の点検）。
1 つにまとめ、どの呼び出しでも次を守る:
- 一時ファイルは最初から 0600 で作る（鍵の保存庫は書いてから chmod していて、umask しだいで一瞬他人に読めた）。
- 置き換えの途中で失敗しても一時ファイルを残さない。
- 一時ファイルの名前に symlink が置かれていても辿らない（O_NOFOLLOW・O_EXCL）。
- 同じ処理の中の別スレッドが同時に書いても名前がぶつからない。
"""
import json
import os
import stat
import threading

import pytest

from app import jsonfile
from app.security import keystore


def test_temp_file_is_private_from_creation(tmp_path, monkeypatch):
    seen = {}
    real_fsync = os.fsync

    def spy(fd):      # 中身を書き終えた瞬間（置き換えの前）の権限を見る
        seen["mode"] = stat.S_IMODE(os.fstat(fd).st_mode)
        real_fsync(fd)

    monkeypatch.setattr(jsonfile.os, "fsync", spy)
    old = os.umask(0o022)
    try:
        keystore.write_json(tmp_path / "sub" / "keys.json", {"keys": {"a": "秘密"}})
    finally:
        os.umask(old)
    assert seen["mode"] == 0o600
    assert stat.S_IMODE((tmp_path / "sub" / "keys.json").stat().st_mode) == 0o600
    assert keystore.read_json(tmp_path / "sub" / "keys.json") == {"keys": {"a": "秘密"}}


def test_failed_replace_leaves_no_temp_and_keeps_old(tmp_path, monkeypatch):
    target = tmp_path / "conf.json"
    jsonfile.write_json(target, {"v": 1})

    def boom(src, dst):
        raise OSError("disk")

    monkeypatch.setattr(jsonfile.os, "replace", boom)
    with pytest.raises(OSError):
        jsonfile.write_json(target, {"v": 2})
    assert json.loads(target.read_text()) == {"v": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["conf.json"]


def test_symlink_at_temp_name_is_not_followed(tmp_path):
    target = tmp_path / "conf.json"
    victim = tmp_path / "victim"
    victim.write_text("keep")
    temp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    temp.symlink_to(victim)
    with pytest.raises(FileExistsError):
        jsonfile.write_json(target, {"v": 1})
    assert victim.read_text() == "keep"


def test_threads_writing_at_once_do_not_collide(tmp_path):
    target = tmp_path / "conf.json"
    errors = []

    def work(n):
        try:
            for _ in range(20):
                jsonfile.write_json(target, {"n": n})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert json.loads(target.read_text())["n"] in range(4)
    assert [p.name for p in tmp_path.iterdir()] == ["conf.json"]


def test_compact_and_indented_forms(tmp_path):
    jsonfile.write_json(tmp_path / "a.json", {"x": "日本"}, indent=None)
    jsonfile.write_json(tmp_path / "b.json", {"x": "日本"})
    assert (tmp_path / "a.json").read_text() == '{"x":"日本"}'
    assert (tmp_path / "b.json").read_text() == '{\n  "x": "日本"\n}\n'
