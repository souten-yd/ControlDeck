"""Files の拒否リスト。

目的: 秘密（認証情報・署名鍵・鍵の保存庫）は読むのも書くのも拒否し、本番の起動設定（systemd の unit・
シェルの rc・autostart）は書くのだけ拒否する。判定はパスの正規化（symlink・..）の後で行う。
根拠: 2026-11-29 全体の監査 §2.4（~/.claude・~/.codex・~/.keys・~/.config/gh などが読めた）。
"""
import os

import pytest

from app.files import service


@pytest.fixture()
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(service.Path, "home", classmethod(lambda cls: home))
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(service, "data_dir", lambda: data)
    monkeypatch.setattr(service, "allowed_roots", lambda: [home.resolve(), data.resolve()])
    return home


SECRETS = [".claude/.credentials.json", ".codex/auth.json", ".keys/media-forge.pem", ".config/gh/hosts.yml",
           ".config/sonicforge/release/key.pem", ".local/share/opencode/auth.json", ".ssh/id_ed25519",
           ".gnupg/pubring.kbx", ".npmrc", ".netrc", ".git-credentials", ".config/google-chrome/Default/Cookies",
           ".mozilla/firefox/x/logins.json"]


@pytest.mark.parametrize("relative", SECRETS)
def test_secrets_are_denied_for_read_and_write(home, relative):
    target = home / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x")
    with pytest.raises(service.FileAccessError):
        service.resolve(str(target))
    with pytest.raises(service.FileAccessError):
        service.read_text(str(target))
    with pytest.raises(service.FileAccessError):
        service.resolve(str(target), must_exist=False)


@pytest.mark.parametrize("relative", ["secret.key", "addon-token.key", "grd-tls.key", "control-deck.db"])
def test_data_key_store_is_denied(home, tmp_path, relative):
    target = tmp_path / "data" / relative
    target.write_text("x")
    with pytest.raises(service.FileAccessError):
        service.resolve(str(target))


def test_systemd_units_and_shell_rc_are_write_only_denied(home):
    unit = home / ".config" / "systemd" / "user" / "controldeck.service.d" / "x.conf"
    unit.parent.mkdir(parents=True)
    unit.write_text("[Service]\n")
    rc = home / ".bashrc"
    rc.write_text("")
    service.resolve(str(unit))           # 読むのは可
    for path in (unit, rc, home / ".config" / "autostart" / "a.desktop"):
        with pytest.raises(service.FileAccessError):
            service.write_text(str(path), "evil")
    with pytest.raises(service.FileAccessError):
        service.delete(str(rc))
    assert rc.read_text() == ""


def test_deny_is_checked_after_normalization(home):
    (home / ".claude").mkdir()
    (home / ".claude" / "c.json").write_text("x")
    (home / "docs").mkdir()
    # .. で抜ける
    with pytest.raises(service.FileAccessError):
        service.resolve(str(home / "docs" / ".." / ".claude" / "c.json"))
    # symlink で抜ける（読み・新規書き込み先が既存の symlink）
    os.symlink(home / ".claude" / "c.json", home / "docs" / "link.json")
    with pytest.raises(service.FileAccessError):
        service.resolve(str(home / "docs" / "link.json"))
    with pytest.raises(service.FileAccessError):
        service.write_text(str(home / "docs" / "link.json"), "evil")
    assert (home / ".claude" / "c.json").read_text() == "x"
    # 拒否の場所そのものが symlink でも拒否
    (home / "elsewhere").mkdir()
    (home / "elsewhere" / "k").write_text("x")
    (home / ".keys").symlink_to(home / "elsewhere")
    with pytest.raises(service.FileAccessError):
        service.resolve(str(home / "elsewhere" / "k"))


def test_ordinary_files_still_work(home):
    (home / "docs").mkdir()
    service.write_text(str(home / "docs" / "a.txt"), "hello")
    assert service.read_text(str(home / "docs" / "a.txt")) == "hello"
    assert service.rename(str(home / "docs" / "a.txt"), "b.txt").endswith("b.txt")
