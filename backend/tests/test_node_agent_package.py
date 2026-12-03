"""ノードの代理（node-agent/）の「配れる形」（パッケージ・署名・入れる側）の試験。一時のホームで模擬し、実機（SteamOS）・本番・外へは触れない。
目的: (1) パッケージに実行に要るものだけが入り（試験・packaging・開発のファイルは入らない）、同じ入力から同じ sha256 になること
  (2) SHA256SUMS と署名（Ed25519）が正しく、改ざん・別の鍵・署名なしは入れる側が断ること（公開鍵の無い install.sh は署名なしを黙って通さない）
  (3) install-pkg が版ごとのフォルダ＋current のリンクへ展開し、前の版を 1 つだけ残し、設定・鍵の sha256・証明書を版が変わっても残し、動いていれば起こし直すこと
  (4) rollback で前の版へ戻れる（もう一度で元へ）・uninstall が代理だけ消し設定を残す（--purge で全部）こと。
根拠: 利用者 2026-12-03「steamOS 用の軽量 API サーバーは…パッケージになってる？」→ 署名つきで配り、入れる・戻す・消すを 1 つの台本で。
  同じ観点の試験は無い（./deck.sh test-catalog で確認済み・test_node_agent.py は代理の動作で、配布は見ない）。
"""
from __future__ import annotations

import base64
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

SRC = Path(__file__).resolve().parents[2] / "node-agent"
_spec = importlib.util.spec_from_file_location("node_agent_package", SRC / "packaging" / "package.py")
pkg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pkg)


def _keypair(tmp: Path) -> tuple[Path, str]:
    key = Ed25519PrivateKey.generate()
    path = tmp / "test-release.pem"
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return path, base64.b64encode(pub).decode()


def _tree(tmp: Path, name: str, version: str = "0.1.0", pub: str = "") -> Path:
    """node-agent の写し（版と公開鍵だけ差し替える）。"""
    dst = tmp / name
    shutil.copytree(SRC, dst, ignore=shutil.ignore_patterns("__pycache__"))
    na = dst / "nodeagent.py"
    na.write_text(na.read_text().replace('__version__ = "0.1.0"', f'__version__ = "{version}"', 1))
    sh = dst / "install.sh"
    # 本物の公開鍵が入っていても（2026-12-03 から）、試験の鍵へ差し替える
    sh.write_text(re.sub(r'^PUBLIC_KEY_B64="[^"]*"', f'PUBLIC_KEY_B64="{pub}"', sh.read_text(), count=1, flags=re.M))
    return dst


def _shims(tmp: Path) -> dict:
    """HOME を一時にし、systemctl・loginctl は呼ばれた引数を記録するだけの偽物にする（実機の unit に触れない）。"""
    home = tmp / "home"
    (home / "bin").mkdir(parents=True)
    log = home / "calls.log"
    (home / "bin" / "systemctl").write_text(
        f'#!/bin/sh\necho "$@" >> "{log}"\ncase "$*" in *is-active*) [ -f "{home}/active" ] && exit 0 || exit 3;; esac\nexit 0\n')
    (home / "bin" / "loginctl").write_text("#!/bin/sh\nexit 0\n")
    for f in ("systemctl", "loginctl"):
        (home / "bin" / f).chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k not in ("CONTROL_DECK_CONFIG", "CONTROLDECK_NODE_ALLOW_UNSIGNED")}
    env.update(HOME=str(home), PATH=f"{home}/bin:{os.environ['PATH']}", USER="tester")
    return env


def _run(args: list, env: dict, cwd: Path, ok: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["bash", *map(str, args)], env=env, cwd=cwd, capture_output=True, text=True, timeout=120)
    if ok:
        assert r.returncode == 0, r.stdout + r.stderr
    return r


@pytest.fixture
def signed(tmp_path):
    """署名つきのパッケージ 2 つ（0.1.0・0.2.0）と、それを入れる一時のホーム。"""
    key, pub = _keypair(tmp_path)
    out = {}
    for ver in ("0.1.0", "0.2.0", "0.3.0"):
        tree = _tree(tmp_path, f"src-{ver}", ver, pub)
        d = tmp_path / f"dist-{ver}"
        r = pkg.package(tree, d, ver, key)
        assert r["signed"] and not r["warnings"]
        out[ver] = d
    return {"key": key, "pub": pub, "dist": out, "env": _shims(tmp_path), "tmp": tmp_path}


def _tarpath(d: Path) -> Path:
    return next(d.glob("*.tar.gz"))


def test_package_has_only_what_runs_and_is_reproducible(tmp_path):
    a = pkg.package(SRC, tmp_path / "a")
    b = pkg.package(SRC, tmp_path / "b")
    assert a["version"] == pkg.read_version(SRC)
    with tarfile.open(a["tar"]) as tf:
        names = sorted(m.name for m in tf.getmembers() if m.isfile())
    top = f"controldeck-node-agent-{a['version']}"
    assert names == sorted(f"{top}/{n}" for n in ("README.md", "VERSION", "gamedetect.py", "install.sh", "nodeagent.py"))
    assert not any("test" in n or "packaging" in n or "__pycache__" in n for n in names)
    assert a["tar"].read_bytes() == b["tar"].read_bytes()   # 同じ入力から同じバイト列（sha256）


def test_sha256sums_and_unsigned_warning(tmp_path):
    r = pkg.package(SRC, tmp_path / "o", key_path=tmp_path / "no-such.pem")
    assert not r["signed"] and r["warnings"]                   # 鍵が無ければ署名なしで作り、警告する
    assert not list((tmp_path / "o").glob("*.manifest.*"))
    check = subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=tmp_path / "o", capture_output=True, text=True)
    assert check.returncode == 0, check.stdout + check.stderr
    assert {line.split()[1] for line in (tmp_path / "o" / "SHA256SUMS").read_text().splitlines()} == {r["tar"].name, "install.sh"}


def test_version_has_one_source_and_mismatch_is_refused(tmp_path):
    with pytest.raises(ValueError, match="__version__"):
        pkg.package(SRC, tmp_path / "o", "9.9.9")


def test_signature_matches_embedded_key_and_wrong_key_is_refused(tmp_path, signed):
    d = signed["dist"]["0.1.0"]
    manifest = (d / (_tarpath(d).name + ".manifest.json")).read_bytes()
    sig = (d / (_tarpath(d).name + ".manifest.sig")).read_text().strip()
    assert pkg.verify(signed["pub"], manifest, sig)
    assert not pkg.verify(signed["pub"], manifest + b" ", sig)           # 改ざん
    (tmp_path / "x").mkdir()
    other, _ = _keypair(tmp_path / "x")
    with pytest.raises(ValueError, match="対になっていません"):          # 鍵の取り違えのまま作らない
        pkg.package(_tree(tmp_path, "s2", "0.1.0", signed["pub"]), tmp_path / "o2", key_path=other)


def test_empty_public_key_in_installer_refuses_to_sign(tmp_path):
    key, pub = _keypair(tmp_path)
    with pytest.raises(ValueError, match="PUBLIC_KEY_B64 が空"):
        pkg.package(_tree(tmp_path, "s", "0.1.0", ""), tmp_path / "o", key_path=key)


def test_verify_accepts_good_and_refuses_tamper_and_missing_signature(signed):
    env, tmp = signed["env"], signed["tmp"]
    d = signed["dist"]["0.1.0"]
    sh, tar = d / "install.sh", _tarpath(d)
    assert "署名を確認しました" in _run([sh, "verify", tar], env, tmp).stdout
    # パッケージの改ざん（1 バイト足す）→ sha256 が署名つきの manifest と合わない
    bad = tmp / "bad"; bad.mkdir()
    for f in d.iterdir():
        shutil.copy(f, bad / f.name)
    _tarpath(bad).write_bytes(tar.read_bytes() + b"x")
    r = _run([sh, "verify", _tarpath(bad)], env, tmp, ok=False)
    assert r.returncode != 0 and "合いません" in r.stderr
    # manifest の改ざん → 署名が合わない
    m = bad / (tar.name + ".manifest.json"); m.write_bytes(m.read_bytes().replace(b"0.1.0", b"0.1.1"))
    _tarpath(bad).write_bytes(tar.read_bytes())
    assert _run([sh, "verify", _tarpath(bad)], env, tmp, ok=False).returncode != 0
    # 署名なし
    (bad / (tar.name + ".manifest.sig")).unlink()
    r = _run([sh, "verify", _tarpath(bad)], env, tmp, ok=False)
    assert r.returncode != 0 and "署名がありません" in r.stderr
    # 別の鍵の署名（正しい形でも、install.sh の公開鍵と違えば断る）
    (bad / (tar.name + ".manifest.json")).write_bytes((d / (tar.name + ".manifest.json")).read_bytes())
    (tmp / "y").mkdir()
    other, _ = _keypair(tmp / "y")
    sig, _ = pkg.sign(other, (bad / (tar.name + ".manifest.json")).read_bytes())
    (bad / (tar.name + ".manifest.sig")).write_text(sig + "\n")
    r = _run([sh, "verify", _tarpath(bad)], env, tmp, ok=False)
    assert r.returncode != 0 and "署名が合いません" in r.stderr


def test_installer_without_public_key_refuses_unless_explicitly_allowed(tmp_path):
    env = _shims(tmp_path)
    r = pkg.package(SRC, tmp_path / "o")      # リポジトリの install.sh は鍵を作るまで公開鍵が空
    if pkg.embedded_public_key(SRC):
        pytest.skip("公開鍵が入った後は、署名なしを断る側は別の試験が見る")
    sh, tar = tmp_path / "o" / "install.sh", r["tar"]
    out = _run([sh, "install-pkg", tar, "--tls", "off"], env, tmp_path, ok=False)
    assert out.returncode != 0 and "公開鍵がありません" in out.stderr
    assert not (Path(env["HOME"]) / "controldeck-node").exists()          # 何も置かない
    env2 = dict(env, CONTROLDECK_NODE_ALLOW_UNSIGNED="1")
    ok = _run([sh, "install-pkg", tar, "--tls", "off"], env2, tmp_path)
    assert "警告: 署名を確かめていません" in ok.stderr
    (tmp_path / "o" / "SHA256SUMS").write_text("0" * 64 + f"  {tar.name}\n")  # sha256 が違えば許可があっても断る
    assert _run([sh, "install-pkg", tar, "--tls", "off"], env2, tmp_path, ok=False).returncode != 0


def _app(env) -> Path:
    return Path(env["HOME"]) / "controldeck-node"


def test_install_layout_keeps_config_key_cert_and_restarts_when_running(signed):
    env, tmp, dist = signed["env"], signed["tmp"], signed["dist"]
    home = Path(env["HOME"]); app = _app(env)
    out = _run([dist["0.1.0"] / "install.sh", "install-pkg", _tarpath(dist["0.1.0"]), "--port", "8899"], env, tmp).stdout
    assert "鍵         :" in out and "証明書 sha256" in out
    assert (app / "releases" / "0.1.0" / "nodeagent.py").is_file()
    assert os.readlink(app / "current") == "releases/0.1.0" and not (app / "previous").exists()
    assert "ExecStart=/usr/bin/python3 %s/current/nodeagent.py" % app in (home / ".config/systemd/user/controldeck-node.service").read_text()
    conf = home / ".config/controldeck-node/config.json"
    cert_dir = home / ".local/share/controldeck-node"
    before = (conf.read_bytes(), sorted(p.name for p in cert_dir.iterdir()), {p.name: p.read_bytes() for p in cert_dir.iterdir() if p.suffix in (".pem", ".crt", ".key")})
    assert json.loads(conf.read_text())["listen_port"] == 8899 and "api_key_sha256" in conf.read_text()
    (app / "models").mkdir(exist_ok=True); (app / "models" / "m.gguf").write_text("model")   # モデルは残る
    (home / "active").write_text("")            # 動いている
    (home / "calls.log").write_text("")
    out2 = _run([dist["0.2.0"] / "install.sh", "install-pkg", _tarpath(dist["0.2.0"])], env, tmp).stdout
    assert "起こし直しました" in out2 and "鍵         : （作成済み" in out2   # 鍵は作り直さない（表示もしない）
    assert "restart controldeck-node.service" in (home / "calls.log").read_text()
    assert os.readlink(app / "current") == "releases/0.2.0" and os.readlink(app / "previous") == "releases/0.1.0"
    after = (conf.read_bytes(), sorted(p.name for p in cert_dir.iterdir()), {p.name: p.read_bytes() for p in cert_dir.iterdir() if p.suffix in (".pem", ".crt", ".key")})
    assert after == before                                   # 設定・鍵の sha256・証明書は版が変わっても同じ
    assert (app / "models" / "m.gguf").read_text() == "model"
    # 3 つ目で、いちばん古い 0.1.0 は消え、残るのは current と previous だけ
    _run([dist["0.3.0"] / "install.sh", "install-pkg", _tarpath(dist["0.3.0"])], env, tmp)
    assert sorted(p.name for p in (app / "releases").iterdir()) == ["0.2.0", "0.3.0"]


def test_not_running_and_nothing_to_serve_does_not_start(signed):
    env, tmp, dist = signed["env"], signed["tmp"], signed["dist"]
    out = _run([dist["0.1.0"] / "install.sh", "install-pkg", _tarpath(dist["0.1.0"]), "--tls", "off"], env, tmp).stdout
    assert "まだ無いので起動していません" in out
    assert "restart" not in (Path(env["HOME"]) / "calls.log").read_text()


def test_rollback_swaps_and_restarts_and_uninstall_keeps_config(signed):
    env, tmp, dist = signed["env"], signed["tmp"], signed["dist"]
    home = Path(env["HOME"]); app = _app(env)
    for v in ("0.1.0", "0.2.0"):
        _run([dist[v] / "install.sh", "install-pkg", _tarpath(dist[v]), "--tls", "off"], env, tmp)
    (home / "active").write_text("")
    r = _run([app / "current" / "install.sh", "rollback"], env, tmp)
    assert "0.2.0 → 0.1.0" in r.stdout and "起こし直しました" in r.stdout
    assert os.readlink(app / "current") == "releases/0.1.0" and os.readlink(app / "previous") == "releases/0.2.0"
    assert (app / "current" / "VERSION").read_text().strip() == "0.1.0"
    _run([app / "current" / "install.sh", "rollback"], env, tmp)
    assert os.readlink(app / "current") == "releases/0.2.0"          # もう一度で元へ
    conf = home / ".config/controldeck-node/config.json"
    _run([app / "current" / "install.sh", "uninstall"], env, tmp)
    assert not (app / "current").exists() and not (app / "releases").exists()
    assert not (home / ".config/systemd/user/controldeck-node.service").exists()
    assert conf.is_file()                                           # 設定は残す
    # 前の版が無いときの rollback は断る
    _run([dist["0.1.0"] / "install.sh", "install-pkg", _tarpath(dist["0.1.0"]), "--tls", "off"], env, tmp)
    assert _run([app / "current" / "install.sh", "rollback"], env, tmp, ok=False).returncode != 0


def test_install_from_unpacked_folder_still_works_and_old_layout_is_migrated(tmp_path):
    env = _shims(tmp_path); app = _app(env)
    (app / "agent").mkdir(parents=True); (app / "agent" / "nodeagent.py").write_text("old")      # 旧い配置
    _run([SRC / "install.sh", "install", "--tls", "off"], env, tmp_path)
    assert not (app / "agent").exists()
    assert os.readlink(app / "current") == f"releases/{pkg.read_version(SRC)}"
