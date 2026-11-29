"""本番の操作の道具（control_deck.ops_*。addons/ops_tools.py）の許可・断り・秘密の伏せ・更新と戻しの失敗時の復元。

目的（何を守るか）:
- 許可の無い箱・権限の無い利用者・AI チームの担い手からは、一覧に出ず呼べない（404。有無を教えない）。
- 許可外の unit（sshd・更新ジョブ・箱の中継）は再起動もログの閲覧もできない。
- ログ・履歴の出力に鍵・トークンが出ない。
- 本体の更新・戻しは dry_run で何も始めない。戻しが途中で失敗したら元の版へ自動で戻る（模擬）。DB の移行を含む範囲は戻さない。
- 操作は成否とも監査（ops.tool）に残り、reason が要る。
- 箱の中継は ops の箱にだけ ops の道具を通す（OPS_TOOLS は ops_tools の集合と同じ）。

根拠: 2026-11-29 利用者「本番更新したらもう動かなくなって手動で何とかしないといけないのが面倒」。本番の操作を道具で渡す以上、
許可の外し忘れ・unit の取り違え・秘密の漏れ・更新の失敗が、そのまま本番の事故になる。
本番の systemctl・self_update は呼ばない（すべて模擬）。
"""
import asyncio
import json
import subprocess

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.addons import agent_mcp, ops_tools
from app.database import SessionLocal, get_db
from app.maintenance import sandbox, sandbox_gateway as gw, self_update, workspaces
from app.models import AuditLog, Role, User

BASE = "/api/v1/addons/agent-mcp"


class FakeBox:
    def __init__(self, caps):
        self.capabilities = frozenset(caps)


@pytest.fixture
def ops(admin_client, monkeypatch):
    boxes = {"ops-box": FakeBox({"llm", "tools", "ops"}), "plain-box": FakeBox({"llm", "tools"})}
    monkeypatch.setattr(sandbox, "load", lambda name, **kw: boxes[name])
    users = {}
    with SessionLocal() as db:
        role = db.execute(select(Role).where(Role.name == "role-ops-plain")).scalar_one_or_none()
        if role is None:
            role = Role(name="role-ops-plain", permissions_json=json.dumps(["workflows.run"]))
            db.add(role)
            db.commit()
        user = db.execute(select(User).where(User.username == "ops-plain")).scalar_one_or_none()
        if user is None:
            user = User(username="ops-plain", password_hash="x", role_id=role.id)
            db.add(user)
            db.commit()
        users["plain"] = user.id
        users["admin"] = db.execute(select(User).where(User.username == "admin")).scalar_one().id
        db.query(AuditLog).filter(AuditLog.action == "ops.tool").delete()
        db.commit()
    app = FastAPI()
    app.include_router(agent_mcp.router, prefix="/api/v1")

    def database():
        with SessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = database
    http = TestClient(app)

    def headers(who="admin", box="ops-box", token=None):
        token = token or agent_mcp.issue_opencode_token(users[who], f"sandbox-{box}" if box else "ops-test")
        out = {"Authorization": f"Bearer {token}", "X-Requested-With": "ControlDeck"}
        if box:
            out["x-control-deck-sandbox"] = box
        return out

    def call(name, arguments=None, **kw):
        return http.post(f"{BASE}/call", headers=headers(**kw), json={"name": name, "arguments": arguments or {}})

    def tools(**kw):
        return [t["name"] for t in http.get(f"{BASE}/tools", headers=headers(**kw)).json()["tools"]]

    return type("Ops", (), {"call": staticmethod(call), "tools": staticmethod(tools), "users": users,
                            "headers": staticmethod(headers)})


def _audits():
    with SessionLocal() as db:
        return db.execute(select(AuditLog).where(AuditLog.action == "ops.tool")).scalars().all()


def _fake_run(monkeypatch, stdout="", returncode=0, record=None):
    def run(argv, **kw):
        if record is not None:
            record.append(list(argv))
        return subprocess.CompletedProcess(argv, returncode, stdout, "")

    monkeypatch.setattr(ops_tools, "_run", run)


# ---------------------------------------------------------------- 許可
def test_tools_listed_only_for_ops_box_and_settings_manage(ops):
    assert set(ops_tools.OPS_TOOLS) <= set(ops.tools())
    assert not set(ops_tools.OPS_TOOLS) & set(ops.tools(box="plain-box")), "ops の無い箱には出さない"
    assert not set(ops_tools.OPS_TOOLS) & set(ops.tools(box=None)), "箱の頭が無い（箱の外から直接）なら出さない"
    assert not set(ops_tools.OPS_TOOLS) & set(ops.tools(who="plain")), "settings.manage の無い利用者には出さない"


@pytest.mark.parametrize("kwargs", [{"box": "plain-box"}, {"box": None}, {"who": "plain"}, {"box": "no-such-box!"}])
def test_call_is_refused_without_permission_as_if_missing(ops, monkeypatch, kwargs):
    _fake_run(monkeypatch, "x")
    for name in ops_tools.OPS_TOOLS:
        response = ops.call(name, {"unit": "control-deck-web.service", "reason": "試験のため"}, **kwargs)
        assert response.status_code == 404, name
    assert _audits() == []


def test_header_of_another_box_with_a_different_token_is_refused(ops, monkeypatch):
    """箱の名前の頭を偽っても通らない: token の持ち主（中継が箱の名前で発行）と頭の箱が同じときだけ。
    根拠: 2026-11-29 Claude のレビュー。AI アシスタントの OpenCode（network host）は管理者の MCP の token を持ち、
    頭だけなら ops の箱を名乗れた。"""
    _fake_run(monkeypatch, "x")
    for correlation in ("assistant-chat-1", "sandbox-plain-box"):
        token = agent_mcp.issue_opencode_token(ops.users["admin"], correlation)
        assert ops.call(ops_tools.OPS_STATUS_TOOL, token=token).status_code == 404, correlation
        assert not set(ops_tools.OPS_TOOLS) & set(ops.tools(token=token))


def test_team_worker_token_cannot_use_ops(ops, monkeypatch):
    _fake_run(monkeypatch, "x")
    token = agent_mcp.issue_worker_token(ops.users["admin"], "t0123abcd", 1)
    assert ops.call(ops_tools.OPS_STATUS_TOOL, token=token).status_code == 404
    assert not set(ops_tools.OPS_TOOLS) & set(ops.tools(token=token))


# ---------------------------------------------------------------- unit の許可
@pytest.mark.parametrize("unit", ["sshd.service", "control-deck-update-abc123.service", "cd-sandbox-box-gateway.service",
                                  "control-deck-web.service;reboot", "../x.service", "", 5])
def test_restart_refuses_units_outside_the_allowlist(ops, monkeypatch, unit):
    seen = []
    _fake_run(monkeypatch, "LoadState=loaded", record=seen)
    response = ops.call(ops_tools.OPS_RESTART_TOOL, {"unit": unit, "reason": "試験のため"})
    assert response.status_code == 403
    assert not any("restart" in argv for argv in seen), "断った unit に systemctl restart を打たない"


@pytest.mark.parametrize("unit", ["sshd.service", "nginx.service", "x.service\n-n 1"])
def test_logs_refuse_units_outside_managed_set(ops, monkeypatch, unit):
    seen = []
    _fake_run(monkeypatch, "", record=seen)
    assert ops.call(ops_tools.OPS_LOGS_TOOL, {"unit": unit}).status_code == 403
    assert seen == []


def test_restart_of_other_unit_runs_systemctl_and_audits(ops, monkeypatch):
    seen = []
    _fake_run(monkeypatch, "LoadState=loaded\nActiveState=active\nSubState=running\nNRestarts=0\nMainPID=1", record=seen)
    response = ops.call(ops_tools.OPS_RESTART_TOOL, {"unit": "qnapnewshub.service", "reason": "Noesis が止まった"})
    assert response.status_code == 200 and response.json()["restarted"] is True
    assert ["systemctl", "--user", "restart", "qnapnewshub.service"] in seen
    rows = _audits()
    assert len(rows) == 1 and rows[0].result == "success"
    assert json.loads(rows[0].metadata_json or "{}")["unit"] == "qnapnewshub.service"


def test_restart_web_is_delayed_and_refused_during_an_update(ops, monkeypatch):
    seen = []
    _fake_run(monkeypatch, "LoadState=loaded", record=seen)
    monkeypatch.setattr(self_update, "_saved_state", lambda: {"phase": "running"})
    assert ops.call(ops_tools.OPS_RESTART_TOOL, {"unit": "control-deck-web.service", "reason": "試験のため"}).status_code == 409
    assert not any(argv[0] == "systemd-run" for argv in seen)
    monkeypatch.setattr(self_update, "_saved_state", lambda: {})
    body = ops.call(ops_tools.OPS_RESTART_TOOL, {"unit": "control-deck-web.service", "reason": "試験のため"}).json()
    assert body["scheduled"] is True
    delayed = next(argv for argv in seen if argv[0] == "systemd-run")
    assert "--on-active=3s" in delayed, "自分自身は遅らせた独立のジョブから再起動する"
    assert not any(argv[:3] == ["systemctl", "--user", "restart"] for argv in seen), "要求の中で直接止めない"


def test_mutating_tools_require_a_reason_and_failures_are_audited(ops, monkeypatch):
    _fake_run(monkeypatch, "LoadState=loaded", returncode=1)
    assert ops.call(ops_tools.OPS_RESTART_TOOL, {"unit": "qnapnewshub.service"}).status_code == 422
    assert ops.call(ops_tools.OPS_RESTART_TOOL, {"unit": "qnapnewshub.service", "reason": "試験のため"}).status_code == 502
    rows = _audits()
    assert [r.result for r in rows] == ["failure", "failure"], "断りも実行の失敗も、操作の道具は failure で監査に残す"


# ---------------------------------------------------------------- 秘密
def test_logs_redact_secrets_and_bound_output(ops, monkeypatch):
    secret = "sk" + "-" + "abcdef1234567890ABCDEF"   # 見本の鍵は実行時に組み立てる（関門の「秘密の値」に当たらないように）
    KEY, BEARER = "api" + "_key", "Bea" + "rer"
    raw = "\n".join([f"Nov 29 12:00:0{i} host x: {KEY}=hunter2hunter2 Authorization: {BEARER} abcdefghijklmnop {secret}" for i in range(9)]
                    + ["ordinary line"])
    _fake_run(monkeypatch, raw)
    body = ops.call(ops_tools.OPS_LOGS_TOOL, {"unit": "control-deck-web.service", "contains": "ordinary"}).json()
    assert body["log"].endswith("ordinary line") and body["lines"] == 1
    body = ops.call(ops_tools.OPS_LOGS_TOOL, {"unit": "control-deck-web.service"}).json()
    assert secret not in json.dumps(body) and "hunter2hunter2" not in body["log"] and "abcdefghijklmnop" not in body["log"]
    assert ops.call(ops_tools.OPS_LOGS_TOOL, {"unit": "control-deck-web.service", "lines": 100000}).status_code == 422
    assert ops.call(ops_tools.OPS_LOGS_TOOL, {"unit": "control-deck-web.service", "extra": 1}).status_code == 422


def test_history_hides_secret_in_error(ops, monkeypatch):
    monkeypatch.setattr(self_update, "status", lambda refresh=True: {"current_sha": "a" * 40, "job": {"phase": "failed", "error": "token=abcd1234efgh5678"}})
    monkeypatch.setattr(self_update, "history", lambda: [{"phase": "failed", "error": "password: supersecretvalue1", "old_sha": "a" * 40}])
    text = json.dumps(ops.call(ops_tools.OPS_HISTORY_TOOL).json())
    assert "supersecretvalue1" not in text


# ---------------------------------------------------------------- 更新・戻し
def _status(available=True):
    return {"error": "", "can_update": True, "current_release_tag": "ControlDeck_v0.223", "release_tag": "ControlDeck_v0.224",
            "update_available": available, "remote_sha": "b" * 40, "current_sha": "a" * 40, "job": {}}


def test_update_dry_run_starts_nothing_and_mismatch_is_refused(ops, monkeypatch):
    started = []
    monkeypatch.setattr(self_update, "status", lambda refresh=True: _status())
    monkeypatch.setattr(self_update, "start", lambda sha, **kw: started.append(sha) or {"unit": "u"})
    body = ops.call(ops_tools.OPS_UPDATE_TOOL, {"reason": "確認のため", "dry_run": True}).json()
    assert body["started"] is False and body["plan"]["release"] == "ControlDeck_v0.224" and started == []
    assert ops.call(ops_tools.OPS_UPDATE_TOOL, {"reason": "試験のため", "expected_release": "ControlDeck_v0.999"}).status_code == 409
    assert started == []
    body = ops.call(ops_tools.OPS_UPDATE_TOOL, {"reason": "v0.224 を入れる", "expected_release": "ControlDeck_v0.224"}).json()
    assert body["started"] is True and started == ["b" * 40]
    assert ops.call(ops_tools.OPS_UPDATE_TOOL, {"reason": "試験のため", "expected_release": "main; rm -rf /"}).status_code == 422


def test_update_when_already_latest_does_not_start(ops, monkeypatch):
    started = []
    monkeypatch.setattr(self_update, "status", lambda refresh=True: _status(available=False))
    monkeypatch.setattr(self_update, "start", lambda sha, **kw: started.append(sha))
    assert ops.call(ops_tools.OPS_UPDATE_TOOL, {"reason": "試験のため"}).json()["started"] is False and started == []


def test_rollback_dry_run_and_schema_refusal(ops, monkeypatch):
    started = []
    plan = {"target_sha": "a" * 40, "release_tag": "ControlDeck_v0.222", "current_sha": "b" * 40, "current_release_tag": "ControlDeck_v0.223"}
    monkeypatch.setattr(self_update, "rollback_target", lambda target="previous": plan)
    monkeypatch.setattr(self_update, "start_rollback", lambda sha, **kw: started.append(sha) or {"unit": "u"})
    assert ops.call(ops_tools.OPS_ROLLBACK_TOOL, {"reason": "確認のため", "dry_run": True}).json()["plan"] == plan and started == []
    assert ops.call(ops_tools.OPS_ROLLBACK_TOOL, {"reason": "更新で壊れた"}).json()["started"] is True and started == ["a" * 40]
    assert ops.call(ops_tools.OPS_ROLLBACK_TOOL, {"reason": "試験のため", "target": "HEAD~1"}).status_code == 422

    def refuse(target="previous"):
        raise self_update.SelfUpdateError("この範囲には DB の移行が含まれます")

    monkeypatch.setattr(self_update, "rollback_target", refuse)
    started.clear()
    assert ops.call(ops_tools.OPS_ROLLBACK_TOOL, {"reason": "試験のため"}).status_code == 409 and started == []


class _Git:
    """self_update._git / _cmd の模擬。呼ばれた順を残し、指定の段で失敗させる。"""

    def __init__(self, monkeypatch, tmp_path, fail_health_first=True):
        self.calls = []
        self.health = 0
        self.fail_health_first = fail_health_first
        monkeypatch.setattr(self_update, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(self_update, "_state_path", lambda: tmp_path / "updates" / "control-deck.json")
        monkeypatch.setattr(self_update, "_history_path", lambda: tmp_path / "updates" / "history.json")
        monkeypatch.setattr(self_update, "_preflight", lambda: "a" * 40)
        monkeypatch.setattr(self_update, "_git", self.git)
        monkeypatch.setattr(self_update, "_cmd", self.cmd)
        monkeypatch.setattr(self_update, "_prepare", lambda: self.calls.append("prepare"))
        monkeypatch.setattr(self_update, "_health_check", self.check)

    def git(self, *args, **kw):
        self.calls.append("git " + " ".join(args))
        return "commit" if args[:1] == ("cat-file",) else ""

    def cmd(self, argv, **kw):
        self.calls.append(" ".join(argv[:3]))
        return "active"

    def check(self):
        self.health += 1
        self.calls.append("health")
        if self.fail_health_first and self.health == 1:
            raise self_update.SelfUpdateError("更新後のControlDeckが正常応答しません")


def test_rollback_restores_old_version_when_health_check_fails(tmp_path, monkeypatch):
    fake = _Git(monkeypatch, tmp_path)
    with pytest.raises(self_update.SelfUpdateError):
        self_update.rollback("c" * 40)
    resets = [c for c in fake.calls if c.startswith("git reset --hard")]
    assert resets == [f"git reset --hard {'c' * 40}", f"git reset --hard {'a' * 40}"], "戻し先へ移し、失敗したら元の版へ戻す"
    assert fake.calls.index("health") < fake.calls.index(resets[1]) and fake.health == 2, "戻した後にもう一度健康確認する"
    state = json.loads((tmp_path / "updates" / "control-deck.json").read_text())
    assert state["phase"] == "failed" and state["kind"] == "rollback"
    assert any("deck.sh backup" in c or c.startswith("bash") for c in fake.calls), "移す前にバックアップを取る"


def test_rollback_success_records_history(tmp_path, monkeypatch):
    fake = _Git(monkeypatch, tmp_path, fail_health_first=False)
    self_update.rollback("c" * 40)
    state = json.loads((tmp_path / "updates" / "control-deck.json").read_text())
    assert state["phase"] == "succeeded" and state["new_sha"] == "c" * 40 and state["kind"] == "rollback"
    assert self_update.history()[0]["kind"] == "rollback"
    assert fake.health == 1


def test_rollback_target_refuses_schema_changes_and_non_ancestors(tmp_path, monkeypatch):
    head, older = "b" * 40, "a" * 40
    monkeypatch.setattr(self_update, "_preflight", lambda: head)
    monkeypatch.setattr(self_update, "_release_names", lambda: {older: "ControlDeck_v0.222", head: "ControlDeck_v0.223"})
    monkeypatch.setattr(self_update, "history", lambda: [{"phase": "succeeded", "old_sha": older, "new_sha": head}])
    diff = {"value": "backend/alembic/versions/x_new.py"}
    monkeypatch.setattr(self_update, "_git", lambda *a, **k: diff["value"] if a[0] == "diff" else "")
    ancestor = {"code": 0}
    monkeypatch.setattr(self_update.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, ancestor["code"], b"", b""))
    with pytest.raises(self_update.SelfUpdateError, match="DB の移行"):
        self_update.rollback_target("previous")
    diff["value"] = ""
    assert self_update.rollback_target("previous")["target_sha"] == older
    assert self_update.rollback_target("ControlDeck_v0.222")["release_tag"] == "ControlDeck_v0.222"
    ancestor["code"] = 1
    with pytest.raises(self_update.SelfUpdateError, match="より前"):
        self_update.rollback_target("previous")
    with pytest.raises(self_update.SelfUpdateError):
        self_update.rollback_target("HEAD~3")


# ---------------------------------------------------------------- バックアップ
def test_backup_goes_outside_update_markers_and_never_returns_contents(ops, monkeypatch, tmp_path):
    from app import config

    monkeypatch.setattr(config, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(ops_tools, "_repo", lambda: tmp_path)

    def run(argv, **kw):
        (tmp_path / "backups" / "ops" / "control-deck-backup-1.tar.gz").write_bytes(b"x" * 10)
        return subprocess.CompletedProcess(argv, 0, "SECRET-IN-STDOUT", "")

    monkeypatch.setattr(ops_tools, "_run", run)
    body = ops.call(ops_tools.OPS_BACKUP_CREATE_TOOL, {"reason": "更新の前"}).json()
    assert body["created"] is True and "SECRET" not in json.dumps(body)
    assert not list((tmp_path / "updates").glob("backup-*")), "restarts.planned_update_restart の印（updates/backup-*）を作らない"
    listing = ops.call(ops_tools.OPS_BACKUP_LIST_TOOL).json()
    assert listing["backups"][0]["name"].endswith("control-deck-backup-1.tar.gz")
    assert set(listing["backups"][0]) == {"kind", "name", "size_mb", "created_at"}


def test_git_state_uses_read_only_git_commands(ops, monkeypatch):
    seen = []
    _fake_run(monkeypatch, "main", record=seen)
    assert ops.call(ops_tools.OPS_GIT_TOOL).status_code == 200
    verbs = {argv[3] for argv in seen if argv[0] == "git"}
    assert verbs <= {"status", "rev-parse", "log", "describe", "branch", "rev-list", "worktree"}, verbs
    assert not verbs & {"pull", "checkout", "reset", "fetch", "merge", "clean"}


# ---------------------------------------------------------------- 箱の中継・作業場
class _Chunks(httpx.AsyncByteStream):
    def __init__(self, body):
        self.body = body

    async def __aiter__(self):
        yield self.body


def _json(value):
    return httpx.Response(200, stream=_Chunks(json.dumps(value).encode()))


def _relay(**kwargs):
    seen = []

    def handler(request):
        seen.append(request.url.path)
        if request.url.path.endswith("/tools"):
            names = ["control_deck.report", "control_deck.ops_restart", "control_deck.diagnostics"]
            return _json({"tools": [{"name": n} for n in names]})
        return _json({"ok": True})

    app = gw.create_app(name="box", upstream="http://prod.invalid", transport=httpx.MockTransport(handler), mcp_token="t", **kwargs)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://relay"), seen


def test_relay_passes_ops_tools_only_with_allow_ops():
    async def go(allow_ops):
        client, seen = _relay(allow_ops=allow_ops)
        async with client as c:
            call = await c.post(f"{gw.MCP_API}/call", json={"name": "control_deck.ops_restart", "arguments": {}})
            listed = (await c.get(f"{gw.MCP_API}/tools")).json()["tools"]
            health = (await c.get("/healthz")).json()
        return call.status_code, [t["name"] for t in listed], health["ops"]

    assert asyncio.run(go(False)) == (403, ["control_deck.report"], False)
    assert asyncio.run(go(True)) == (200, ["control_deck.report", "control_deck.ops_restart"], True)

    async def no_tools():
        client, _ = _relay(allow_ops=True, allow_tools=False)
        async with client as c:
            return (await c.post(f"{gw.MCP_API}/call", json={"name": "control_deck.ops_restart"})).status_code

    assert asyncio.run(no_tools()) == 403, "道具を許さない箱は ops も通さない"


def test_relay_ops_names_match_the_tool_module():
    assert gw.OPS_TOOLS == frozenset(ops_tools.OPS_TOOLS)
    assert not gw.OPS_TOOLS & gw.MCP_ALLOWED_TOOLS
    assert {t["name"] for t in ops_tools.tool_definitions()} == set(ops_tools.OPS_TOOLS)


def test_ops_capability_needs_tools_and_settings_manage():
    assert "ops" in sandbox.CAPABILITIES
    assert workspaces.required_permission("llm_app", ["llm", "tools", "ops"]) == "settings.manage"
    assert workspaces.required_permission("app", ["tools"]) == "terminal.use"
    with pytest.raises(sandbox.SandboxError):
        workspaces.plan("controldeck", "llm_app", ["llm", "ops"])
    assert "ops" in workspaces.plan("controldeck", "llm_app", ["tools", "ops"])[1]


def test_gateway_health_distinguishes_ops(monkeypatch):
    import io
    import urllib.request

    def fake(url, timeout=2):
        return io.BytesIO(json.dumps({"llm": True, "tools": True, "mcp": True, "ops": False}).encode())

    class Resp(io.BytesIO):
        status = 200
        __enter__ = lambda self: self
        __exit__ = lambda self, *a: None

    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout=2: Resp(json.dumps({"llm": True, "tools": True, "mcp": True}).encode()))
    assert sandbox._gateway_healthy(1, llm=True, tools=True)
    assert not sandbox._gateway_healthy(1, llm=True, tools=True, ops=True), "ops を付けた箱は、ops 無しの中継を作り直す"


def test_ops_skill_names_only_real_tools_and_is_in_the_catalog():
    """復旧のスキル（controldeck-ops）が、存在しない道具を教えない。第 2 段の道具には印を付ける。"""
    import re
    from pathlib import Path

    from app.skills import catalog

    text = (Path(catalog.bundled_source("controldeck-ops")) / "SKILL.md").read_text(encoding="utf-8")
    named = set(re.findall(r"control_deck\.ops_[a-z_]+", text))
    assert named <= set(ops_tools.OPS_TOOLS) and named, named - set(ops_tools.OPS_TOOLS)
    assert "controldeck-ops" in catalog.BY_ID
    for phrase in ("前の版へ戻す", "本番の checkout を直接書き換えない", "ターミナル", "（第 2 段で追加）", "watchdog"):
        assert phrase in text, phrase
