"""AI Commander のアカウント管理（app/commander/accounts.py と /accounts API）の試験。

目的: アカウント = 設定ディレクトリという C1 の根幹を守る。
- CLI の表（環境変数の対応）が公式の方法（CLAUDE_CONFIG_DIR・CODEX_HOME・XDG_*）どおりであること。
- アカウント名の検証・フォルダの権限（0700）・ログイン情報を返さないこと。
- 既定のアカウント（環境変数を付けない）という扱いが壊れないこと。

根拠: c1-spec.md（2026-11-26 の指示書）と docs/PLAN-ai-commander.md C1。
  秘密（auth.json の中身）を読まない・返さないことを、API の返事の形で確かめる。
  既存の Terminal の試験（test_terminals.py）は CLI のアカウントを扱わないので
  同じ観点の試験は無い（./deck.sh test-catalog で確認済み）。
"""
from __future__ import annotations

import stat
from pathlib import Path

import pytest
from sqlalchemy import select

from app.commander import accounts
from app.config import data_dir
from app.database import SessionLocal
from app.models import AuditLog
from tests.conftest import CSRF_HEADERS


def _account_root() -> Path:
    return data_dir() / "ai-commander" / "accounts"


def test_cli_table_matches_official_account_isolation():
    """CLI の表: アカウントを分ける環境変数が公式の方法どおりであること。

    根拠: c1-spec.md「複数アカウントの公式の方法」。表を変えると既存のアカウントが
    見えなくなるので、形を固定する。
    """
    assert list(accounts.CLIS) == ["claude", "codex", "opencode", "gemini"]
    assert accounts.CLIS["claude"].env_targets == (("CLAUDE_CONFIG_DIR", "dir"),)
    assert accounts.CLIS["codex"].env_targets == (("CODEX_HOME", "dir"),)
    # OpenCode は ControlDeck の OpenCode（v2）を OpenCode 画面の API 設定で開く（2026-11-27 利用者）。
    # 接続先は OpenCode の設定が決めるので、アカウントは既定の 1 つだけ。
    assert accounts.CLIS["opencode"].env_targets == ()
    assert accounts.CLIS["opencode"].connector == accounts.CONNECTOR_CONTROLDECK_OPENCODE
    assert accounts.CLIS["gemini"].env_targets == ()
    # コマンドは表の実行ファイル名だけ。gemini は未導入でも表にある（画面で断るため）。
    assert accounts.CLIS["claude"].executable == "claude"
    assert accounts.CLIS["gemini"].executable == "gemini"


def test_account_folder_permissions_and_login_check():
    """アカウントのフォルダは 0700 で作られる。ログイン済みはファイルの有無だけ。

    根拠: アカウントのフォルダには CLI のログイン情報（鍵・トークン）が入る。
    他人に読める権限では置けない（AGENTS.md 秘密の扱い）。ログイン判定で
    ファイルの中身を読まないことを、空ファイルで判定できることで確かめる。
    """
    claude = accounts.CLIS["claude"]
    directory = accounts.create_account(claude, "login-probe")
    assert directory == _account_root() / "claude" / "login-probe"
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert accounts.logged_in(claude, directory) is False
    (directory / ".credentials.json").write_text("", encoding="utf-8")
    assert accounts.logged_in(claude, directory) is True
    # codex は auth.json
    codex = accounts.CLIS["codex"]
    codex_dir = accounts.create_account(codex, "login-probe")
    assert accounts.logged_in(codex, codex_dir) is False
    (codex_dir / "auth.json").write_text("", encoding="utf-8")
    assert accounts.logged_in(codex, codex_dir) is True
    # opencode は ControlDeck の API で開くので、アカウントのフォルダを作らない
    with pytest.raises(ValueError):
        accounts.create_account(accounts.CLIS["opencode"], "login-probe")


def test_account_name_validation_and_reserved_default():
    """アカウント名の検証: 名前は folders の名前になるので素朴な形だけ。「default」は reserved。

    根拠: c1-spec.md の名前の規則 ^[a-z0-9][a-z0-9_-]{0,31}$。「default」は
    既定のアカウントを表す予約語なので、フォルダを作られても居場所が無い。
    """
    claude = accounts.CLIS["claude"]
    for bad in ("Bad", "あいう", "a" * 33, "-x", "x y", "", "UPPER"):
        with pytest.raises(ValueError):
            accounts.validate_name(bad)
    for good in ("a", "work-2", "sub_account", "0z9"):
        accounts.validate_name(good)
    with pytest.raises(ValueError):
        accounts.create_account(claude, "default")
    # gemini はアカウントを分けられない
    with pytest.raises(ValueError):
        accounts.create_account(accounts.CLIS["gemini"], "work")


def test_env_for_default_account_is_none():
    """既定のアカウントは環境変数を付けない（利用者の普段の ~/.claude などを使う）。

    根拠: c1-spec.md「既定のアカウント（環境変数を付けない＝利用者の普段の
    ~/.claude など）も選べるようにする」。None を返すことが「付けない」の表現。
    """
    claude = accounts.CLIS["claude"]
    accounts.create_account(claude, "env-probe")
    assert accounts.env_for(claude, "default") is None
    env = accounts.env_for(claude, "env-probe")
    assert env == {"CLAUDE_CONFIG_DIR": str(_account_root() / "claude" / "env-probe")}
    assert accounts.env_for(accounts.CLIS["opencode"], "default") is None
    # 無いアカウント・gemini のアカウントは断る
    with pytest.raises(FileNotFoundError):
        accounts.env_for(claude, "ghost")
    with pytest.raises(ValueError):
        accounts.env_for(accounts.CLIS["gemini"], "work")


def test_accounts_api_create_list_delete_and_audit(admin_client):
    """アカウントの API: 作成・一覧・削除と監査ログ。返事に秘密（中身）を含めない。

    根拠: アカウントの削除はログイン情報ごと消す破壊的操作なので監査ログ必須
    （AGENTS.md）。一覧は名前と「ログイン済み」だけを返す。
    """
    # 名前の検証は schema（422）と module（400）の両方で守る
    assert admin_client.post(
        "/api/v1/commander/accounts/claude", headers=CSRF_HEADERS, json={"name": "Bad Name"},
    ).status_code == 422
    assert admin_client.post(
        "/api/v1/commander/accounts/claude", headers=CSRF_HEADERS, json={"name": "default"},
    ).status_code == 400
    assert admin_client.post(
        "/api/v1/commander/accounts/gemini", headers=CSRF_HEADERS, json={"name": "work"},
    ).status_code == 400

    created = admin_client.post(
        "/api/v1/commander/accounts/claude", headers=CSRF_HEADERS, json={"name": "work"},
    )
    assert created.status_code == 201, created.text
    assert created.json() == {"name": "work", "logged_in": False}
    # 同名は 409
    assert admin_client.post(
        "/api/v1/commander/accounts/claude", headers=CSRF_HEADERS, json={"name": "work"},
    ).status_code == 409

    listed = admin_client.get("/api/v1/commander/accounts/claude")
    assert listed.status_code == 200
    body = listed.json()
    assert body["cli"]["id"] == "claude"
    names = [row["name"] for row in body["accounts"]]
    assert names[0] == "default" and "work" in names
    # 返事は名前・既定か・ログイン済み・画面の名前だけ（鍵・トークン・中身は無い）
    assert set(body["accounts"][0]) == {"name", "default", "logged_in", "label", "usage", "usage_statusline", "login_name",
                                         "in_use", "same_login_as", "duplicate_login"}

    # 既定のアカウントは「Nexarch の一覧から外す」だけ（資格情報は消さない）。戻せる
    assert admin_client.delete(
        "/api/v1/commander/accounts/claude/default", headers=CSRF_HEADERS,
    ).status_code == 204
    hidden = admin_client.get("/api/v1/commander/accounts/claude").json()
    assert hidden["default_hidden"] is True and "default" not in [r["name"] for r in hidden["accounts"]]
    assert admin_client.post(
        "/api/v1/commander/accounts/claude/default/restore", headers=CSRF_HEADERS,
    ).status_code == 204
    shown = admin_client.get("/api/v1/commander/accounts/claude").json()
    assert shown["default_hidden"] is False and shown["accounts"][0]["name"] == "default"

    # 削除はフォルダごと
    account_dir = _account_root() / "claude" / "work"
    assert account_dir.is_dir()
    deleted = admin_client.delete(
        "/api/v1/commander/accounts/claude/work", headers=CSRF_HEADERS,
    )
    assert deleted.status_code == 204
    assert not account_dir.exists()
    assert admin_client.delete(
        "/api/v1/commander/accounts/claude/work", headers=CSRF_HEADERS,
    ).status_code == 404

    with SessionLocal() as db:
        rows = db.execute(
            select(AuditLog)
            .where(AuditLog.resource_id == "claude/work", AuditLog.action.like("commander.account.%"))
            .order_by(AuditLog.id)
        ).scalars().all()
        # 他の試験（コンソール）が同じ名前のアカウントを作って消した記録もあり得るので、最後の 2 件を見る
        assert [r.action for r in rows][-2:] == [
            "commander.account.create", "commander.account.delete",
        ]
        assert all(r.username for r in rows)


def test_commander_api_requires_authentication(client):
    """認証の無い呼び出しは 401。Terminal と同じ権限で守る。"""
    client.cookies.clear()
    for method, path in (
        ("get", "/api/v1/commander/clis"),
        ("get", "/api/v1/commander/accounts/claude"),
        ("post", "/api/v1/commander/accounts/claude"),
        ("delete", "/api/v1/commander/accounts/claude/work"),
        ("get", "/api/v1/commander/consoles"),
        ("post", "/api/v1/commander/consoles"),
        ("delete", "/api/v1/commander/consoles/0123abcd"),
    ):
        if method == "get":
            r = client.get(path)
        elif method == "delete":
            r = client.delete(path, headers=CSRF_HEADERS)
        else:
            r = client.post(path, headers=CSRF_HEADERS, json={})
        assert r.status_code == 401, (method, path, r.status_code)


def test_cli_list_reports_installed_state(admin_client):
    """/clis は導入済みか・アカウントを分けられるかを返す（gemini は分けられない）。"""
    body = admin_client.get("/api/v1/commander/clis").json()
    by_id = {row["id"]: row for row in body["clis"]}
    assert set(by_id) == {"claude", "codex", "opencode", "gemini"}
    for row in body["clis"]:
        assert isinstance(row["installed"], bool)
    assert by_id["gemini"]["multi_account"] is False
    assert by_id["opencode"]["multi_account"] is False
    assert by_id["opencode"]["connector"] == accounts.CONNECTOR_CONTROLDECK_OPENCODE
    assert by_id["gemini"]["name"] == "Gemini CLI"


def test_delete_account_refuses_symlinked_folder(tmp_path):
    """アカウントのフォルダがリンクなら削除しない（リンク先＝accounts の外を消さない）。

    根拠: 2026-11-27 の Opus の監査。delete は rmtree なので、入口がリンクだと
    利用者の普段の ~/.claude などを消す恐れがある。
    """
    claude = accounts.CLIS["claude"]
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("x")
    root = _account_root() / "claude"
    root.mkdir(parents=True, exist_ok=True)
    link = root / "linked"
    link.symlink_to(outside, target_is_directory=True)
    try:
        with pytest.raises(ValueError):
            accounts.delete_account(claude, "linked")
        assert (outside / "keep.txt").exists()
    finally:
        link.unlink()


def test_account_labels_including_the_default_account(admin_client):
    """アカウントに画面の名前を付けられる。既定のアカウントにも付けられ、消すと外れる。

    根拠: 2026-11-27 利用者「既定のアカウントにも名前を付けてほしい」。名前はフォルダの名前と別に
    labels.json（0600）へ置く。制御文字は一覧の表示を壊すので断る。
    """
    accounts.create_account(accounts.CLIS["codex"], "label-probe")
    r = admin_client.put("/api/v1/commander/accounts/codex/default/label", headers=CSRF_HEADERS,
                         json={"label": "仕事用（Plus）"})
    assert r.status_code == 200, r.text
    assert admin_client.put("/api/v1/commander/accounts/codex/label-probe/label", headers=CSRF_HEADERS,
                            json={"label": "個人"}).status_code == 200
    rows = {row["name"]: row for row in admin_client.get("/api/v1/commander/accounts/codex").json()["accounts"]}
    assert rows["default"]["label"] == "仕事用（Plus）" and rows["label-probe"]["label"] == "個人"
    assert stat.S_IMODE((data_dir() / "ai-commander" / "labels.json").stat().st_mode) == 0o600
    # 既定のアカウントしか無い CLI（gemini）でも既定には名前を付けられる
    assert admin_client.put("/api/v1/commander/accounts/gemini/default/label", headers=CSRF_HEADERS,
                            json={"label": "Google"}).status_code == 200
    # 無いアカウント・制御文字は断る
    assert admin_client.put("/api/v1/commander/accounts/codex/ghost/label", headers=CSRF_HEADERS,
                            json={"label": "x"}).status_code == 404
    assert admin_client.put("/api/v1/commander/accounts/codex/default/label", headers=CSRF_HEADERS,
                            json={"label": "a\tb"}).status_code == 400
    # 空で外す・アカウントを消すと名前も消える
    assert admin_client.put("/api/v1/commander/accounts/codex/default/label", headers=CSRF_HEADERS,
                            json={"label": ""}).json()["label"] == ""
    assert admin_client.delete("/api/v1/commander/accounts/codex/label-probe", headers=CSRF_HEADERS).status_code == 204
    assert "label-probe" not in accounts.labels_for("codex")
    assert "default" not in accounts.labels_for("codex")


def test_login_name_from_claude_metadata_and_codex_status(monkeypatch, tmp_path):
    """既定のアカウントの見せ方を、ログインしている名前にする（Claude はメール、Codex はログインの方法）。

    根拠: 2026-11-27 利用者「既定のアカウントではなくログインアカウント名にならないか」。Claude は
    .claude.json の oauthAccount.emailAddress（鍵ではない）。Codex のメールは鍵のファイルにしか無いので読まず、
    `codex login status` の方法だけ出す。
    """
    import json as json_mod
    import subprocess

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    (tmp_path / ".claude.json").write_text(json_mod.dumps({
        "oauthAccount": {"emailAddress": "me@example.com", "organizationName": "x"}, "projects": {}}))
    accounts._login_cache.clear()
    assert accounts.login_name("claude", "default") == "m•••@e•••.com"   # 生のメールは返さない（伏せる）
    monkeypatch.setattr(accounts, "executable_path", lambda cli: "/usr/bin/codex")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "Logged in using ChatGPT\n", ""))
    assert accounts.login_name("codex", "default") == "ChatGPT でログイン"
    assert accounts.login_name("gemini", "default") == ""
    accounts._login_cache.clear()


# ---- 2026-12-03: 同じアカウントの重複・メールを伏せる・既定の外し方・使っている先 -------------------

def test_mask_email_keeps_first_char_and_tld_only():
    """伏せる関数: 先頭 1 文字と最上位の区切りだけ残す。メールでないものは空（生の値を返さない）。

    根拠: 利用者（2026-12-03）「メアドは記録せず伏せてね」。
    """
    assert accounts.mask_email("kenta@gmail.com") == "k•••@g•••.com"
    assert accounts.mask_email("a.b@mail.example.co.jp") == "a•••@m•••.jp"
    assert accounts.mask_email("x@localhost") == "x•••@l•••"
    assert accounts.mask_email("not-an-email") == "" and accounts.mask_email("") == ""
    assert "kenta" not in accounts.mask_email("kenta@gmail.com")


def _claude_login_file(path, email, uuid):
    import json as json_mod

    path.mkdir(parents=True, exist_ok=True)
    (path / ".claude.json").write_text(json_mod.dumps(
        {"oauthAccount": {"emailAddress": email, "accountUuid": uuid}}))


def test_duplicate_login_detected_by_hash_and_api_has_no_raw_email(admin_client, monkeypatch, tmp_path):
    """同じ CLI の別のアカウントが同じアカウントにログインしていたら、両方に印を付け、使用率は先頭にだけ出す。

    根拠: 2026-12-03 利用者の写真（Claude Code の 2 アカウントが同じメール・同じ使用率）。ブラウザが 1 つ目のアカウントで
    サインイン済みのまま承認すると起きる。API の返事・labels.json・監査に生のメールが無いことも確かめる。
    """
    raw = "user@example.com"
    default_cfg = tmp_path / "default-cfg"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(default_cfg))
    _claude_login_file(default_cfg, raw, "uuid-same")
    claude = accounts.CLIS["claude"]
    accounts.create_account(claude, "account-2")
    accounts.create_account(claude, "account-3")
    _claude_login_file(accounts.account_dir(claude, "account-2"), raw, "uuid-same")
    _claude_login_file(accounts.account_dir(claude, "account-3"), "other@example.org", "uuid-other")
    accounts._login_cache.clear()
    from app.commander import usage

    monkeypatch.setattr(usage, "usage_for", lambda cli, acct: {"five_hour": {"used_percent": 100, "resets_at": None},
                                                                   "seven_day": None})
    response = admin_client.get("/api/v1/commander/accounts/claude")
    rows = {r["name"]: r for r in response.json()["accounts"]}
    assert rows["default"]["duplicate_login"] and rows["account-2"]["duplicate_login"]
    assert rows["account-2"]["same_login_as"] == "default" and rows["default"]["same_login_as"] == ""
    assert not rows["account-3"]["duplicate_login"]
    assert rows["default"]["usage"] and rows["account-2"]["usage"] is None   # 同じ使用率は 1 つにまとめる
    assert rows["default"]["login_name"] == "u•••@e•••.com"
    # 生のメール・識別子は返さない
    assert "user@example.com" not in response.text and "other@example.org" not in response.text
    assert "uuid-same" not in response.text
    # 削除（監査に生のメールは残さない・名前だけ）と、残ったほうの重複の印が消える
    assert admin_client.delete("/api/v1/commander/accounts/claude/account-2", headers=CSRF_HEADERS).status_code == 204
    accounts._login_cache.clear()
    rows = {r["name"]: r for r in admin_client.get("/api/v1/commander/accounts/claude").json()["accounts"]}
    assert not rows["default"]["duplicate_login"]
    with SessionLocal() as db:
        logs = db.scalars(select(AuditLog).where(AuditLog.action.like("commander.account.%"))).all()
    assert logs and all("@" not in str(vars_) for vars_ in ((r.resource_id, r.metadata_json) for r in logs))
    assert "user@example.com" not in (accounts.accounts_root().parent / "labels.json").read_text() \
        if (accounts.accounts_root().parent / "labels.json").exists() else True
    accounts._login_cache.clear()


def test_label_refuses_email_and_startup_scrub_removes_recorded_emails(admin_client):
    """名前にメールは付けられない。既に labels.json に入っていたメールは起動の掃除で消える（件数だけ返す）。"""
    assert admin_client.put("/api/v1/commander/accounts/claude/default/label", headers=CSRF_HEADERS,
                            json={"label": "me@example.com"}).status_code == 400
    import json as json_mod

    path = accounts._labels_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json_mod.dumps({"claude": {"default": "me@example.com", "work": "仕事用"}}))
    assert accounts.scrub_recorded_emails() == 1
    assert accounts.labels_for("claude") == {"work": "仕事用"}
    assert "@" not in path.read_text()
    assert accounts.scrub_recorded_emails() == 0
    path.unlink()


def test_hiding_default_never_touches_credentials(monkeypatch, tmp_path):
    """既定のアカウントを一覧から外しても、CLI 自身の設定フォルダ・資格情報は消さない。"""
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / ".credentials.json").write_text("{}")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    claude = accounts.CLIS["claude"]
    accounts.hide_default(claude)
    try:
        assert "default" not in [r["name"] for r in accounts.list_accounts(claude)]
        assert (cfg / ".credentials.json").exists()
    finally:
        accounts.restore_default(claude)
    assert accounts.list_accounts(claude)[0]["name"] == "default"


def test_in_use_counts_consoles_and_team_slots(monkeypatch):
    """削除の前に知らせるため、そのアカウントを使うコンソールとチームの担い手の件数を返す（名前と件数だけ）。"""
    from app.commander import teams
    from app.terminals.manager import manager

    monkeypatch.setattr(manager, "list_sessions", lambda: [
        {"commander_cli": "claude", "commander_account": "work"},
        {"commander_cli": "codex", "commander_account": "work"}])
    monkeypatch.setattr(teams, "_load", lambda: [{
        "members": [{"cli": "claude", "account": "work"}],
        "roles": [{"primary": {"cli": "claude", "account": "work"}, "secondary": [{"cli": "claude", "account": "default"}]}]}])
    counts = accounts.in_use_counts("claude")
    assert counts["work"] == {"consoles": 1, "team_slots": 2}
    assert counts["default"] == {"consoles": 0, "team_slots": 1}


def test_codex_auth_json_is_never_opened(monkeypatch, tmp_path):
    """Codex は鍵・トークンの入った auth.json を開かない。同じアカウントの判定はしない（識別できない）。"""
    codex = accounts.CLIS["codex"]
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "auth.json").write_text('{"tokens": {"account_id": "acc-1", "access_token": "SECRET"}}')
    accounts.create_account(codex, "second")
    (accounts.account_dir(codex, "second") / "auth.json").write_text('{"tokens": {"account_id": "acc-1"}}')
    monkeypatch.setattr(accounts, "executable_path", lambda cli: None)
    opened: list[str] = []
    real = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (opened.append(self.name), real(self, *a, **k))[1])
    accounts._login_cache.clear()
    rows = {r["name"]: r for r in accounts.list_accounts(codex)}
    assert "auth.json" not in opened
    assert accounts.login_identity("codex", "default") == ""
    assert not rows["default"]["duplicate_login"] and rows["second"]["same_login_as"] == ""
    accounts.delete_account(codex, "second")
    accounts._login_cache.clear()


# ---- 2026-12-07: Codex の別アカウントでログインしても同じアカウントになる件 --------------------------------

def test_codex_account_dir_pins_file_store_and_keeps_user_value(tmp_path, monkeypatch):
    """Codex のアカウントのフォルダは config.toml で保存先を file に固定する。利用者が書いた値は尊重し、auth.json は触らない。

    根拠: 公式の認証の文書（cli_auth_credentials_store は file・keyring・auto・ephemeral。file は CODEX_HOME の
    auth.json、keyring・auto は OS の鍵束）。アカウントごとの資格情報をそのフォルダの外へ出さないため。
    """
    codex = accounts.CLIS["codex"]
    directory = accounts.create_account(codex, "store-probe")
    text = (directory / "config.toml").read_text(encoding="utf-8")
    assert 'cli_auth_credentials_store = "file"' in text
    (directory / "auth.json").write_text("SECRET", encoding="utf-8")
    (directory / "config.toml").write_text('cli_auth_credentials_store = "keyring"\n', encoding="utf-8")
    accounts.env_for(codex, "store-probe")
    assert (directory / "config.toml").read_text(encoding="utf-8") == 'cli_auth_credentials_store = "keyring"\n'
    assert (directory / "auth.json").read_text(encoding="utf-8") == "SECRET"
    # 既存のアカウント（config.toml が無い）も開くときに固定される
    (directory / "config.toml").unlink()
    accounts.env_for(codex, "store-probe")
    assert 'cli_auth_credentials_store = "file"' in (directory / "config.toml").read_text(encoding="utf-8")
    accounts.delete_account(codex, "store-probe")


def test_codex_same_account_suspected_by_window_fingerprint(monkeypatch):
    """Codex は auth.json を読まず、使用率の窓の終わり（秒）が同じなら同じアカウントを疑う。窓が無ければ判定しない。"""
    from app.commander import usage

    def fake(account):
        return {"a": "100|200", "b": "100|200", "c": "100|300", "d": ""}[account]

    monkeypatch.setattr(usage, "codex_window_fingerprint", fake)
    monkeypatch.setattr(accounts, "_codex_login", lambda account: "ChatGPT でログイン")
    accounts._login_cache.clear()
    assert accounts.login_identity("codex", "a") == accounts.login_identity("codex", "b") != ""
    assert accounts.login_identity("codex", "c") != accounts.login_identity("codex", "a")
    assert accounts.login_identity("codex", "d") == ""
    accounts._login_cache.clear()


def test_codex_window_fingerprint_needs_both_windows(tmp_path, monkeypatch):
    from app.commander import usage

    monkeypatch.setattr(usage, "codex_usage", lambda account: {
        "five_hour": {"resets_at": 1000.4}, "seven_day": {"resets_at": 2000.9}})
    assert usage.codex_window_fingerprint("x") == "1000|2000"
    monkeypatch.setattr(usage, "codex_usage", lambda account: {
        "five_hour": {"resets_at": None}, "seven_day": {"resets_at": 2000}})
    assert usage.codex_window_fingerprint("x") == ""
    monkeypatch.setattr(usage, "codex_usage", lambda account: None)
    assert usage.codex_window_fingerprint("x") == ""
