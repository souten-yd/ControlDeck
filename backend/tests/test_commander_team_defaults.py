"""Nexarch の全体の既定とチームごとの上書き（app/commander/team_defaults.py・PUT /commander/settings/team-default-values・
PUT /commander/teams/{id} の reset）の試験。

目的: 設定を「全体の既定」と「このチームだけ」に分けても、①届き方が利用者の判断どおり（進め方・通知は動いているチームにも
すぐ届く／守り・担い手・上限と並列は次に頼むときから）②このチームだけ変えた値を既定の変更で上書きしない ③前からあるチーム
（overrides が無い）の手で変えた値を守る ④保存の形は前の版でも読める（チームの項目には実際に効く値が入ったまま・足すのは
overrides と team_defaults だけ）こと。
評価: 保存された teams.json・settings.json を直接読んで、値と印を確かめる。前の版の読み方（`team.get("autonomy")` など）で
同じ値が読めることを確かめる。閉じたチーム（守り）は、既定を変えても頼むまで変わらないことを確かめる。
根拠: 2026-12-04 利用者の判断「全体の既定の届き方: 項目で分ける。進め方と通知は動いているチームにも届かせる。守り（閉じた
チーム）と担い手は次に頼むときから効かせる」「段 3 はデータの形を前の版でも読めるようにし、戻しても壊れないようにする」。
それまでは設定 16 個のうち全体の既定を持つのは 2 個で、新しいチームのたびにチームごとに変えていた。
対象: feature:nexarch, api:PUT /commander/settings/team-default-values, api:GET /commander/settings/team-default-values,
api:PUT /commander/teams/{team_id}, file:backend/app/commander/team_defaults.py
"""
from __future__ import annotations

import json

import pytest

from app.commander import consoles, settings as commander_settings, team_defaults, team_leader, teams
from tests.conftest import CSRF_HEADERS

API = "/api/v1/commander"


class _Manager:
    sessions: dict = {}

    def list_sessions(self):
        return []

    def __getattr__(self, name):
        return lambda *a, **k: None


@pytest.fixture(autouse=True)
def stored(monkeypatch, tmp_path):
    monkeypatch.setattr(teams, "_path", lambda: tmp_path / "teams.json")
    monkeypatch.setattr(commander_settings, "_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr(teams, "_make_workdir", lambda name: {"workdir": str(tmp_path), "workdir_folder": "w", "workdir_name": "w"})
    monkeypatch.setattr(teams, "_console_ids", lambda: {})
    monkeypatch.setattr(consoles, "manager", _Manager())
    return tmp_path


def _saved(tmp_path, team_id: str) -> dict:
    assert (tmp_path / "teams.json").exists()
    with teams._lock:
        return next(t for t in teams._load() if t["id"] == team_id)   # ファイルから読み直す


def _put(client, path: str, body: dict):
    return client.put(f"{API}{path}", headers=CSRF_HEADERS, json=body)


def test_new_team_copies_defaults_and_builtin_is_unchanged(stored):
    """既定を何も決めていなければ、新しいチームは今までと同じ値で始まる。決めれば、その値で始まる。"""
    before = teams.create_team("前")
    assert {k: before[k] for k in team_defaults.KEYS} == team_defaults.BUILTIN and before["overrides"] == []
    team_defaults.set_defaults({"autonomy": "ask", "local_only": True, "max_parallel": 5})
    after = teams.create_team("後")
    assert (after["autonomy"], after["local_only"], after["max_parallel"], after["overrides"]) == ("ask", True, 5, [])


def test_live_keys_reach_existing_teams_but_guard_waits_for_next_ask(stored, monkeypatch):
    team = teams.create_team("発注")
    own = teams.create_team("帳票")
    teams.update_team(own["id"], {"web_research": False, "local_only": True})          # このチームだけ
    result = team_defaults.set_defaults({"autonomy": "ask", "web_research": True, "notify": False, "local_only": True, "on_limit": "wait"})
    assert result["reached"] == 2
    a, b = _saved(stored, team["id"]), _saved(stored, own["id"])
    # 進め方・通知: すぐ届く。守り・担い手: まだ届かない
    assert (a["autonomy"], a["notify"]) == ("ask", False) and (b["autonomy"], b["notify"]) == ("ask", False)
    assert (a["local_only"], a["on_limit"]) == (False, "handoff")
    # このチームだけ変えた値は上書きしない
    assert b["web_research"] is False and set(b["overrides"]) == {"web_research", "local_only"}

    # 次に頼むとき（頼み足し）に届く
    assert set(team_defaults.apply_on_ask(team["id"])) == {"local_only", "on_limit"}
    a = _saved(stored, team["id"])
    assert (a["local_only"], a["on_limit"]) == (True, "wait")
    # 既定を戻しても、このチームだけ閉じたチームは閉じたまま（守りを勝手に外さない）
    team_defaults.set_defaults({"local_only": False})
    team_defaults.apply_on_ask(own["id"])
    assert _saved(stored, own["id"])["local_only"] is True


def test_running_team_is_not_changed_on_ask_keys(stored):
    team = teams.create_team("走っている")
    with teams._lock:
        rows = teams._load()
        teams._find_team(rows, team["id"])["leader_run"] = {"status": "running"}
        teams._save(rows)
    team_defaults.set_defaults({"local_only": True})
    assert team_defaults.apply_on_ask(team["id"]) == []
    assert _saved(stored, team["id"])["local_only"] is False


def test_legacy_team_keeps_hand_set_values(stored):
    """この段より前のチーム（overrides が無い）: 組み込みの既定と違う値は「このチームだけ」とみなして守る。"""
    legacy = {"id": "t0000aaaa", "name": "前からある", "created_at": 1.0, "members": [], "tasks": [], "next_task_id": 1,
              **team_defaults.BUILTIN, "autonomy": "ask", "local_only": True, "roles": [], "leader": None}
    with teams._lock:
        teams._save([legacy])
    assert set(team_defaults.overrides_of(legacy)) == {"autonomy", "local_only"}
    team_defaults.set_defaults({"autonomy": "high", "web_research": False, "local_only": False})
    saved = _saved(stored, "t0000aaaa")
    assert (saved["autonomy"], saved["web_research"]) == ("ask", False)       # 手で変えた自律は守る・変えていない Web は届く
    assert set(saved["overrides"]) == {"autonomy", "local_only"}              # 値を書き換える前に印を保存する
    team_defaults.apply_on_ask("t0000aaaa")
    assert _saved(stored, "t0000aaaa")["local_only"] is True


def test_stored_shape_is_readable_by_previous_version(stored):
    """戻しても壊れない: チームの項目には実際に効く値が入り、足した鍵は overrides と team_defaults だけ。"""
    team_defaults.set_defaults({"autonomy": "ask", "swarm_max": 4})
    team = teams.create_team("形")
    saved = _saved(stored, team["id"])
    for key, builtin in team_defaults.BUILTIN.items():
        assert type(saved[key]) is type(builtin), key          # 前の版は team[key] をそのまま読む
    assert (saved["autonomy"], saved["swarm_max"], saved["notify"]) == ("ask", 4, True)
    settings = json.loads((stored / "settings.json").read_text(encoding="utf-8"))
    assert settings["team_defaults"] == {"autonomy": "ask", "swarm_max": 4}
    # 前の版の設定の読み方（知らない鍵は無視・保存の往復で消さない）
    commander_settings.set_auto_restore(False)
    assert json.loads((stored / "settings.json").read_text(encoding="utf-8"))["team_defaults"] == {"autonomy": "ask", "swarm_max": 4}
    # 壊れた既定は組み込みへ戻す（落とさない）
    commander_settings.set_team_default_values({"max_parallel": 99})
    assert team_defaults.defaults()["max_parallel"] == 3


def test_reset_returns_to_default_and_validation(stored, admin_client):
    made = admin_client.post(f"{API}/teams", headers=CSRF_HEADERS, json={"name": "戻す"}).json()
    tid = made["id"]
    assert _put(admin_client, f"/teams/{tid}", {"autonomy": "ask", "max_parallel": 6}).status_code == 200
    listed = next(t for t in admin_client.get(f"{API}/teams").json()["teams"] if t["id"] == tid)
    assert set(listed["overrides"]) == {"autonomy", "max_parallel"}
    r = _put(admin_client, "/settings/team-default-values", {"max_parallel": 2})
    assert r.status_code == 200 and r.json()["values"]["max_parallel"] == 2 and r.json()["reached"] == 0
    assert set(r.json()["live"]) == set(team_defaults.LIVE) and "local_only" in r.json()["on_ask"]
    # 既定へ戻す: 印を外し、今の既定の値にすぐなる
    back = _put(admin_client, f"/teams/{tid}", {"reset": ["max_parallel"]}).json()
    assert back["max_parallel"] == 2 and back["overrides"] == ["autonomy"]
    assert _put(admin_client, f"/teams/{tid}", {"reset": ["name"]}).status_code == 400
    # 検証はチームの設定と同じ決まり
    assert _put(admin_client, "/settings/team-default-values", {"max_parallel": 99}).status_code == 400
    assert _put(admin_client, "/settings/team-default-values", {"autonomy": "wild"}).status_code == 400
    assert admin_client.get(f"{API}/settings/team-default-values").json()["values"]["max_parallel"] == 2


def test_roles_follow_default_on_next_ask_unless_edited(stored):
    role = {"name": "実装", "description": "", "count": 1, "primary": None, "secondary": []}
    team = teams.create_team("役割")
    edited = teams.create_team("直した")
    teams.set_roles(edited["id"], [{**role, "name": "自分で決めた"}])
    commander_settings.set_team_defaults(roles=[{**role, "count": 2}])
    # 既定を変えただけでは届かない
    assert [r["name"] for r in _saved(stored, team["id"])["roles"]] != ["実装"] or _saved(stored, team["id"])["roles"][0]["count"] != 2
    assert "roles" in team_defaults.apply_on_ask(team["id"])
    rows = _saved(stored, team["id"])["roles"]
    assert [(r["name"], r["count"]) for r in rows] == [("実装", 2)]
    assert team_defaults.apply_on_ask(team["id"]) == []                      # 同じなら変えない
    team_defaults.apply_on_ask(edited["id"])
    assert [r["name"] for r in _saved(stored, edited["id"])["roles"]] == ["自分で決めた"]


def test_ask_entrances_apply_defaults(stored, admin_client, monkeypatch):
    """頼み足し（POST /leader/run）が「次に頼むとき」。再開は数えない（resume は apply_on_ask を通らない）。"""
    seen: list[dict] = []
    monkeypatch.setattr(team_leader, "start", lambda team_id, goal, **kw: seen.append(_saved(stored, team_id)) or {"id": team_id, "inputs": []})
    team = teams.create_team("入口")
    team_defaults.set_defaults({"local_only": True})
    r = admin_client.post(f"{API}/teams/{team['id']}/leader/run", headers=CSRF_HEADERS, json={"goal": "続きを頼む"})
    assert r.status_code == 200, r.text
    assert seen[0]["local_only"] is True          # チームリーダーが走り出す前に届いている
