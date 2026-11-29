"""Files のルートに /data1tb・/data2tb（データディスクの根）を足したときの守り。

目的:
- 根が存在すれば開始位置（presets）と許可ルートに出て、存在しなければ出ない。
- 根から辿っても、ControlDeck の data（DB・鍵・守る資料 knowledge の patents・standards・Add-on の認証情報）は
  読むのも書くのも拒否。明示のルート（Add-on のライブラリ）の中だけは通る。
- 本番の checkout（app-strata・app-latest）は読めるが書けない（再起動・自動更新の後に任意のコードが動くのを防ぐ）。
- 秘密の拒否（~/.ssh など）は新しい根でも効く。判定は symlink・.. の解決の後で、根の外へ出られない。
根拠: 利用者の依頼（2026-11-30）「Files にて /data1tb、/data2tb をルートとして選択できるように」、
および「守る資料の置き場・DB・鍵は拒否のまま」。
"""
import os

import pytest

from app.files import service


@pytest.fixture()
def disk(tmp_path, monkeypatch):
    """/data1tb の代わりの tmp。data は <disk>/ControlDeck/data、home は別の場所。"""
    disk = (tmp_path / "data1tb").resolve()
    (disk / "ControlDeck" / "data" / "knowledge" / "patents").mkdir(parents=True)
    (disk / "ControlDeck" / "app-strata").mkdir()
    (disk / "LLM").mkdir()
    other = (tmp_path / "data2tb").resolve()
    other.mkdir()
    home = (tmp_path / "home").resolve()
    (home / ".ssh").mkdir(parents=True)
    monkeypatch.setattr(service.Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(service, "data_dir", lambda: disk / "ControlDeck" / "data")
    cfg = service.get_config()
    monkeypatch.setattr(cfg.files, "mount_roots", [str(disk), str(other), str(tmp_path / "missing")])
    monkeypatch.setattr(cfg.files, "allowed_roots", [str(home)])
    monkeypatch.setattr(service, "addon_library_roots", lambda: [])
    return disk


def test_existing_mount_roots_are_selectable_and_missing_are_not(disk, tmp_path):
    paths = [r["path"] for r in service.presets()]
    assert str(disk) in paths and str(tmp_path / "data2tb") in paths
    assert not any("missing" in p for p in paths)
    assert str(tmp_path / "missing") not in [str(r) for r in service.allowed_roots()]
    assert service.list_dir(str(disk))["entries"]


@pytest.mark.parametrize("relative", [
    "ControlDeck/data/control-deck.db", "ControlDeck/data/secret.key", "ControlDeck/data/knowledge/patents/doc.json",
    "ControlDeck/data/knowledge/standards/x.pdf", "ControlDeck/data/feature-data/a/credentials.json"])
def test_data_dir_is_denied_for_read_and_write_through_the_new_root(disk, relative):
    target = disk / "ControlDeck" / "data" / relative.split("data/", 1)[1]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x")
    with pytest.raises(service.FileAccessError):
        service.resolve(str(target))
    with pytest.raises(service.FileAccessError):
        service.read_text(str(target))
    with pytest.raises(service.FileAccessError):
        service.resolve(str(target.parent / "new.txt"), must_exist=False)
    with pytest.raises(service.FileAccessError):
        service.resolve(str(target.parent))


def test_explicit_addon_library_inside_data_stays_reachable(disk, monkeypatch):
    library = disk / "ControlDeck" / "data" / "feature-data" / "media" / "assets"
    library.mkdir(parents=True)
    (library / "a.png").write_text("x")
    monkeypatch.setattr(service, "addon_library_roots", lambda: [library])
    assert service.resolve(str(library / "a.png")).name == "a.png"
    sibling = library.parent / "credentials.json"
    sibling.write_text("x")
    with pytest.raises(service.FileAccessError):
        service.resolve(str(sibling))


def test_production_checkout_is_read_only(disk):
    f = disk / "ControlDeck" / "app-strata" / "x.py"
    f.write_text("x")
    assert service.read_text(str(f)) == "x"
    with pytest.raises(service.FileAccessError):
        service.resolve(str(f), write=True)
    with pytest.raises(service.FileAccessError):
        service.resolve(str(f.parent / "new.py"), must_exist=False)
    # ほかの置き場は書ける
    assert service.resolve(str(disk / "LLM" / "m.gguf"), must_exist=False)


def test_symlink_and_dotdot_cannot_reach_data_or_leave_the_roots(disk, tmp_path):
    link = disk / "LLM" / "to-data"
    os.symlink(disk / "ControlDeck" / "data", link)
    (disk / "ControlDeck" / "data" / "control-deck.db").write_text("x")
    with pytest.raises(service.FileAccessError):
        service.resolve(str(link / "control-deck.db"))
    with pytest.raises(service.FileAccessError):
        service.resolve(str(disk / "LLM" / ".." / "ControlDeck" / "data" / "control-deck.db"))
    outside = tmp_path / "outside"
    outside.mkdir()
    esc = disk / "LLM" / "esc"
    os.symlink(outside, esc)
    with pytest.raises(service.FileAccessError):
        service.resolve(str(esc))
    with pytest.raises(service.FileAccessError):
        service.resolve(str(disk / ".." / "outside"))


def test_home_secret_deny_still_applies_with_mount_roots(disk, tmp_path):
    with pytest.raises(service.FileAccessError):
        service.resolve(str(tmp_path / "home" / ".ssh"))
    # 根を home の下にも置いた場合でも拒否は残る
    cfg = service.get_config()
    cfg.files.mount_roots.append(str(tmp_path / "home"))
    with pytest.raises(service.FileAccessError):
        service.resolve(str(tmp_path / "home" / ".ssh"))
