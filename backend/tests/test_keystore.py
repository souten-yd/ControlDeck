"""鍵の保存庫の共通部品（security/keystore）と、それを使う 4 か所の保存の形が変わっていないことの試験。

目的: 部品を 1 つにまとめても既存の鍵のファイル（場所・JSON の形・Fernet の暗号文・0600）がそのまま読める・書けること。
根拠: 2026-11-29 の統合（docs/route-consolidation.md #15）。保存の形が変わると本番の既存の鍵が読めなくなる。
"""
from __future__ import annotations

import json
import stat

import pytest

VALUE = "-".join(["val", "abcdefghijkl"])   # 実行時に組み立てる見本（秘密の値の検査に載らないように）
PLAIN = "".join(["abc", "123456789"])
ZEN = "-".join(["zen", "key", "123456"])


@pytest.fixture
def data():
    """試験用の data_dir（conftest が隔離済み）。対象のファイルを前後で消す。"""
    import shutil

    from app.config import data_dir

    root = data_dir()

    def clean():
        shutil.rmtree(root / "research", ignore_errors=True)
        shutil.rmtree(root / "sub", ignore_errors=True)
        for name in ("opencode-zen.json", "opencode-zen.tmp"):
            (root / name).unlink(missing_ok=True)
        from app.knowledge import sources
        sources._path().unlink(missing_ok=True)

    clean()
    yield root
    clean()


def test_seal_roundtrip_and_broken_token_is_empty(data):
    from app.security import keystore

    token = keystore.seal(VALUE)
    assert token != VALUE and keystore.unseal(token) == VALUE
    assert keystore.unseal("") == "" and keystore.unseal(None) == "" and keystore.unseal("壊れた") == ""
    assert keystore.tail_hint(VALUE) == "••••ijkl" and keystore.tail_hint("short") == "••••"
    assert keystore.tail_hint("") == ""


def test_write_json_is_0600_atomic_and_read_json_tolerates_garbage(data):
    from app.security import keystore

    path = data / "sub" / "k.json"
    keystore.write_json(path, {"a": 1})
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and not path.with_suffix(".tmp").exists()
    assert keystore.read_json(path) == {"a": 1}
    path.write_text("[1]")
    assert keystore.read_json(path) == {}
    path.write_text("{壊れ")
    assert keystore.read_json(path) == {}


def test_research_keys_file_shape_is_unchanged(data):
    from app.security.crypto import decrypt_text
    from app.workflows import research_keys

    research_keys.set_keys({"reddit_client_id": f" {PLAIN} "})
    file = data / "research" / "keys.json"
    raw = json.loads(file.read_text())
    assert list(raw) == ["keys"] and decrypt_text(raw["keys"]["reddit_client_id"]) == PLAIN
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert research_keys.secret("reddit_client_id") == PLAIN and research_keys.hint("reddit_client_id") == "••••6789"
    research_keys.set_extra_forums(["forum.example.org"])           # 他の項目は消えない
    assert json.loads(file.read_text())["keys"] and research_keys.extra_forums() == ["forum.example.org"]
    with pytest.raises(research_keys.ResearchKeyError):
        research_keys.set_keys({"nope": "x"})
    research_keys.set_keys({"reddit_client_id": ""})
    assert research_keys.secret("reddit_client_id") == ""


def test_knowledge_sources_keys_unchanged(data):
    from app.knowledge import sources
    from app.security.crypto import decrypt_text

    sources.set_keys({"epo_key": "k-1"})
    raw = json.loads(sources._path().read_text())
    assert decrypt_text(raw["keys"]["epo_key"]) == "k-1" and sources._secret("epo_key") == "k-1"
    with pytest.raises(sources.SourceError):
        sources.set_keys({"zzz": "x"})
    sources.set_keys({"epo_key": ""})
    assert sources._secret("epo_key") == ""


def test_zen_file_shape_is_unchanged(data):
    from app.integrations.opencode import zen
    from app.security.crypto import decrypt_text

    zen.set(ZEN)
    raw = json.loads((data / "opencode-zen.json").read_text())
    assert set(raw) == {"key", "key_hint"} and raw["key_hint"] == "3456" and decrypt_text(raw["key"]) == ZEN
    assert zen.get() == ZEN and zen.configured() and zen.hint() == "3456"
    with pytest.raises(zen.ZenKeyError):
        zen.set("has space")
    zen.clear()
    assert zen.get() == "" and not zen.configured()


def test_old_ciphertext_written_before_the_refactor_is_still_readable(data):
    """統合前のコードと同じ形（Fernet・crypto.encrypt_text）で書いた鍵のファイルを読める。"""
    from app.security.crypto import encrypt_text
    from app.workflows import research_keys

    d = data / "research"
    d.mkdir()
    (d / "keys.json").write_text(json.dumps({"keys": {"stackexchange_key": encrypt_text("se-key-0000")}, "forums": ["a.example.org"]}))
    assert research_keys.secret("stackexchange_key") == "se-key-0000"
