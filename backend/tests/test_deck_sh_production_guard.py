"""deck.sh の守り: 本番の置き場以外では、依存の取得（pip・npm）と本番の起動設定（systemd の unit）の書き換えをしない。

目的と根拠: 2026-11-29 本番。作業場所（git worktree）で ./deck.sh の起動系や dev-check を流すと、venv・node_modules が無い
ため PyPI・npm から許可なく取得し、さらに本番の起動設定が作業場所を指すように書き換わった（作業場所を消すと本番の
起動前の検査が失敗する状態）。本番の置き場は systemd の上書き設定 *.conf の WorkingDirectory から読む。
試験は deck.sh から関数だけを取り出して、偽の HOME で動かす（起動系のコマンドは実行しない）。"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

DECK = Path(__file__).resolve().parents[2] / "deck.sh"


def _functions() -> str:
    text = DECK.read_text(encoding="utf-8")
    out = []
    for name in ("die", "production_root", "require_production_root"):
        m = re.search(rf"^{name}\(\)\s*\{{.*?^\}}", text, re.S | re.M) or re.search(rf"^{name}\(\)\s*\{{[^\n]*\}}", text, re.M)
        assert m, name
        out.append(m.group(0))
    return "\n".join(out)


def _run(tmp_path: Path, repo_root: str, workdir: str | None, allow: str = "") -> subprocess.CompletedProcess:
    home = tmp_path / "home"
    drop = home / ".config/systemd/user/control-deck-web.service.d"
    drop.mkdir(parents=True, exist_ok=True)
    if workdir:
        (drop / "90-local-deployment.conf").write_text(f"[Service]\nWorkingDirectory={workdir}\n", encoding="utf-8")
    script = f'SERVICE=control-deck-web\nREPO_ROOT="{repo_root}"\n{_functions()}\nrequire_production_root "依存の取得"\necho 通った\n'
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
    if allow:
        env["CONTROL_DECK_ALLOW_FETCH"] = allow
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=30, check=False)


def test_production_root_may_fetch(tmp_path):
    r = _run(tmp_path, "/srv/app-strata", "/srv/app-strata/backend")
    assert r.returncode == 0 and "通った" in r.stdout


def test_a_worktree_may_not_fetch_or_rewrite_the_unit(tmp_path):
    r = _run(tmp_path, "/srv/wt-feature", "/srv/app-strata/backend")
    assert r.returncode != 0 and "本番の置き場" in r.stderr and "通った" not in r.stdout


def test_explicit_permission_allows_fetching_in_a_worktree(tmp_path):
    assert _run(tmp_path, "/srv/wt-feature", "/srv/app-strata/backend", allow="1").returncode == 0


def test_first_install_without_a_drop_in_is_not_blocked(tmp_path):
    assert _run(tmp_path, "/srv/new-install", None).returncode == 0


def test_the_guard_is_called_before_pip_npm_and_unit_writing():
    text = DECK.read_text(encoding="utf-8")
    venv = text[text.index("ensure_venv() {"):text.index("\n}\n", text.index("ensure_venv() {"))]
    assert venv.count("require_production_root") == 2 and venv.index("require_production_root") < venv.index("pip")
    deps = text[text.index("ensure_frontend_deps() {"):text.index("\n}\n", text.index("ensure_frontend_deps() {"))]
    assert deps.index("require_production_root") < deps.index("npm ci")
    unit = text[text.index("install_web_unit() {"):text.index("\n}\n", text.index("install_web_unit() {"))]
    assert unit.index("production_root") < unit.index("mv ")
