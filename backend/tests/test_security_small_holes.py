"""細かい穴（2026-11-29 全体の監査 §2.6・§1.1）。

目的: git ノードの引数注入、OCR の言語指定、ssh の host、SMTP の出口、未ログインの /meta を塞ぐ。
根拠: 監査 7。ノード・通知は管理者が設定するが、守るデータを読んだ実行や取り込んだ文章が引数・宛先に混ざる形を断つ。
"""
import asyncio
import dataclasses

import pytest

from app.workflows import nodes
from app.workflows.nodes import NodeError, git_safe_args


@pytest.mark.parametrize("sub, args", [
    ("clone", ["--upload-pack=touch /tmp/x", "https://example.com/r.git"]),
    ("clone", ["--upload-pack", "sh", "r"]),
    ("clone", ["-u", "sh", "r"]),
    ("clone", ["-qu", "sh", "r"]),
    ("clone", ["-c", "core.sshCommand=sh", "r"]),
    ("clone", ["--config=core.sshCommand=sh", "r"]),
    ("fetch", ["-u", "sh", "origin"]),
    ("pull", ["--upload-pack=sh"]),
    ("push", ["--receive-pack=sh", "origin"]),
    ("push", ["--exec=sh"]),
    ("diff", ["--output=/home/x/.bashrc"]),
    ("log", ["--output", "/tmp/x"]),
    ("clone", ["ext::sh -c touch% /tmp/x"]),
    ("remote", ["add", "x", "fd::3"]),
    ("diff", ["--ext-diff"]),
])
def test_git_dangerous_arguments_are_refused(sub, args):
    with pytest.raises(NodeError):
        git_safe_args(sub, args)


@pytest.mark.parametrize("sub, args", [
    ("status", ["--short"]), ("log", ["--oneline", "-n", "5"]), ("commit", ["-m", "メッセージ", "--no-verify"]),
    ("checkout", ["-b", "feature"]), ("push", ["-u", "origin", "main"]), ("clone", ["--depth", "1", "https://example.com/r.git", "d"]),
    ("add", ["--", "-weird-file"]), ("reset", ["--hard", "HEAD~1"]), ("diff", ["--stat", "main..HEAD"]),
])
def test_ordinary_git_arguments_still_pass_in_order(sub, args):
    assert git_safe_args(sub, args) == args


def test_node_git_refuses_before_running(monkeypatch):
    ran = []

    async def fake_run(argv, cwd, timeout):
        ran.append(argv)
        return {"ok": True}

    monkeypatch.setattr(nodes, "_run_command", fake_run)
    with pytest.raises(NodeError):
        asyncio.run(nodes.node_git({"subcommand": "clone", "args": "--upload-pack='sh -c x' repo"}, {}))
    assert ran == []
    asyncio.run(nodes.node_git({"subcommand": "status", "args": "--short"}, {}))
    assert ran == [["git", "status", "--short"]]


@pytest.mark.parametrize("lang", ["-psm", "--tessdata-dir", "jpn;rm", "jpn eng", "../x", "", "j", "jpn+", "jpn+eng+-c"])
def test_ocr_lang_rejects_non_language_codes(lang):
    assert not nodes._OCR_LANG.fullmatch(lang)


@pytest.mark.parametrize("lang", ["jpn", "eng", "jpn+eng", "chi_sim", "jpn_vert+eng"])
def test_ocr_lang_accepts_language_codes(lang):
    assert nodes._OCR_LANG.fullmatch(lang)


def test_ssh_host_cannot_start_with_dash(monkeypatch):
    async def fake_run(argv, cwd, timeout):
        raise AssertionError("must not run")

    monkeypatch.setattr(nodes, "_run_command", fake_run)
    for host in ("-V", "-oProxyCommand"):
        with pytest.raises(NodeError):
            asyncio.run(nodes.node_ssh({"host": host, "command": "ls"}, {}))


def _email_settings(host):
    return {"host": host, "port": 587, "security": "starttls", "from_address": "a@example.com",
            "to_addresses": ["b@example.com"], "username": "", "password": ""}


@pytest.mark.parametrize("host", ["127.0.0.1", "169.254.169.254", "192.168.68.10", "localhost", "10.0.0.5"])
def test_smtp_does_not_connect_to_internal_addresses(host, monkeypatch):
    """目的: SMTP も egress の関所を通す。許可していない内部の宛先へは接続を試みない。"""
    from app.alerts import notify
    from app.web_collector import egress

    attempts = []
    monkeypatch.setattr(notify.smtplib.SMTP, "_get_socket", lambda *a, **k: attempts.append(a) or (_ for _ in ()).throw(OSError("blocked in test")))
    with pytest.raises(egress.EgressRejected):
        notify._send_email(_email_settings(host), "t", "m")
    assert attempts == []


def test_smtp_lan_host_needs_the_admin_allow_list(monkeypatch):
    from app.alerts import notify
    from app.web_collector import egress

    seen = []
    monkeypatch.setattr(egress, "configured_lan_policy", lambda: egress.lan_policy(["192.168.68.10"]))

    def fake_connect(self, host, port, timeout):
        seen.append((host, port))
        raise OSError("stop")

    monkeypatch.setattr(notify.smtplib.SMTP, "_get_socket", fake_connect)
    # 許可した LAN の宛先は検査を通り、固定したアドレスへ接続しようとする（ここで OSError で止める）
    with pytest.raises(OSError):
        notify._send_email(_email_settings("192.168.68.10"), "t", "m")
    assert seen == [("192.168.68.10", 587)]
    with pytest.raises(egress.EgressRejected):
        notify._send_email(_email_settings("192.168.68.11"), "t", "m")


def test_smtp_ports_are_limited(monkeypatch):
    from app.alerts import notify
    from app.web_collector import egress

    settings = _email_settings("203.0.113.9")
    settings["port"] = 22
    with pytest.raises(egress.EgressRejected):
        notify._send_email(settings, "t", "m")
    assert dataclasses.is_dataclass(egress.Policy)


def test_meta_is_minimal_without_login_and_full_with_login(client, admin_client):
    from fastapi.testclient import TestClient

    from app.main import app

    anonymous = TestClient(app).get("/api/v1/meta")
    assert anonymous.status_code == 200
    body = anonymous.json()
    assert body["enabled_features"] == [] and body["plugin_navigation"] == []
    assert {"app_name", "accent_color", "default_theme"} <= set(body)
    full = admin_client.get("/api/v1/meta").json()
    assert full["enabled_features"], "ログイン済みには機能の一覧を返す"
