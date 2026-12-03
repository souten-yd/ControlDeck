"""Nexarch の AI チームのスウォーム（担い手の自動の増減・分割・fanout・受け渡し・守り）の試験。

目的: 利用者（2026-12-03）「swarm 機能をつけて。今は推論 PC しか使っていないが、今後は司令塔を分離し、Mac mini M5 とゲーム用の PC を
増強する」の要件を仕組みで守る（既定は切。切なら今までと同じ）。
- 増減: 枠が空けば増え、空かなければ増えない・swarm_max の上限・閉じたチームは外のモデルを起こさない・回復待ちの定額は使わない・
  空いた担い手は畳む。枠はノードごと（models_mgmt/capacity.py の node_slots・free_by_node）。
- 分割: 依存の済んだ子だけを配る・子がそろえば親を統合の仕事として戻す・深さ・数・回数の上限。
- fanout: N 人で解き、試験とレビューで 1 つを採り、残りは理由つきで取り下げる（リーダーの元の run_id は採った仕事へ付け替わる）。
- 受け渡し: 次の役割へ本文を渡す・連なりと往復の上限。
- 守り: 1 日・1 仕事のトークンの上限を超えたら増やさない。再起動（teams.json の読み直し）のあとも続きから。
根拠: docs/PLAN-nexarch-team.md「スウォーム」。CLI は本物を呼ばない（hold で実行を始めた状態のまま止める）。
隔離テストは env -u CONTROL_DECK_CONFIG で流す。
"""
from __future__ import annotations

import time

import pytest

from app.commander import leader_mcp, team_dispatch, team_roles, team_runner, team_swarm, teams
from app.models_mgmt import capacity
from tests.test_commander_team_t3a import _clean_store, env, get_task, get_team, hold  # noqa: F401 - fixture
from tests.test_commander_team_t3b import EP, _clean_settings_and_models, role  # noqa: F401 - fixture
from tests.test_commander_team_t3c import commit_seed, mk_leader_team, tier_roles


def node(slots: int, busy: int = 0, **kw) -> list[dict]:
    return [{"node_id": "local", "trust": "local", "kind": "linux", "models": ["m"], "slots_total": slots, "slots_busy": busy,
             "latency_ms": 0, "healthy": True, "free": max(0, slots - busy), **kw}]


@pytest.fixture()
def one_node(monkeypatch):
    state = {"nodes": node(2)}
    monkeypatch.setattr(team_swarm, "nodes", lambda extra=None: state["nodes"])
    return state


def swarm_team(roles=None, **settings) -> dict:
    team = mk_leader_team(roles, swarm=True, **settings)
    commit_seed(team)
    return get_team(team["id"])


def delegate(team_id: str, title: str, tier: str = "implement", **kw) -> int:
    out = leader_mcp.call_tool(team_id, "delegate", {"title": title, "instructions": "やる", "tier": tier, **kw})
    return int(out["run_id"])


def go(team_id: str) -> int:
    """配って、いま走っている数を返す（delegate が先に配ることがあるので、数えるのは走っている数）。"""
    team_dispatch.dispatch_team(team_id)
    return sum(1 for t in get_team(team_id)["tasks"] if t["status"] == "doing")


def status(team_id: str, tid: int) -> str:
    return get_task(team_id, tid)["status"]


def finish(team_id: str, tid: int, files=("a.py",), checks="") -> None:
    """走っている仕事が報告を出して review になった状態にする。"""
    def save(t):
        task = teams._find_task(t, tid)
        task["status"] = "review"
        task["report"] = {"summary": f"{tid} 完了", "changed_files": list(files), "tests": "x", "verify": "y", "remaining": ""}
        if checks:
            task["checks_result"] = {"status": checks, "results": []}
    leader_mcp._mutate(team_id, save)


# ---------------------------------------------------------------- 設定

def test_swarm_is_off_by_default_and_validated(env):
    team = teams.create_team("班")
    assert team["swarm"] is False and team["swarm_max"] == 6
    ok = teams.update_team(team["id"], {"swarm": True, "swarm_max": 4, "swarm_day_tokens": 50_000, "swarm_task_tokens": 20_000})
    assert (ok["swarm"], ok["swarm_max"]) == (True, 4)
    for bad in ({"swarm": "x"}, {"swarm_max": 0}, {"swarm_max": 99}, {"swarm_day_tokens": 5}, {"swarm_task_tokens": True}):
        with pytest.raises(teams.TeamError):
            teams.update_team(team["id"], bad)
    tid = teams.create_task(team["id"], {"title": "x", "fanout": 3, "depends_on": []}, "t")["id"]
    assert get_task(team["id"], tid)["fanout"] == 3
    for bad in ({"fanout": 5}, {"fanout": 0}, {"depends_on": [999]}):
        with pytest.raises(teams.TeamError):
            teams.create_task(team["id"], {"title": "y", **bad}, "t")


def test_node_slots_shape_and_extra_nodes():
    """枠の部品はノードごとの形で返す（今は local だけ・後から Mac を足せる）。"""
    rows = capacity.free_by_node([{"node_id": "mac", "trust": "home_lan", "kind": "mac", "models": ["x"], "slots_total": 3, "slots_busy": 1}],
                                 in_use={"local": 0})
    assert [r["node_id"] for r in rows] == ["local", "mac"]
    assert set(rows[0]) == {"node_id", "trust", "kind", "models", "slots_total", "slots_busy", "latency_ms", "healthy", "free"}
    assert rows[0]["trust"] == "local" and rows[1]["trust"] == "home_lan" and rows[1]["free"] == 2


# ---------------------------------------------------------------- 増減

def test_off_keeps_role_count_and_on_scales_to_swarm_max(env, monkeypatch, one_node):
    hold(monkeypatch)
    roles = tier_roles(implement=EP("claude"))
    off = mk_leader_team(roles)
    commit_seed(off)
    for i in range(4):
        delegate(off["id"], f"o{i}")
    assert go(off["id"]) == 3          # 役割の数 3・max_parallel 3（今まで通り）
    # 定額アカウント 1 つは ACCOUNT_PARALLEL（3）まで。足りなければ次の候補（codex）を起こす
    on = swarm_team([role(n, 3, EP("claude"), [EP("codex")]) for n in team_roles.TIERS], swarm_max=5)
    for i in range(6):
        delegate(on["id"], f"s{i}")
    assert go(on["id"]) == 5           # 待ちの数に合わせて swarm_max まで増える
    members = [m for m in get_team(on["id"])["members"] if m.get("swarm")]
    assert len(members) == 5 and get_team(on["id"])["swarm_state"]["spawned"] == 5


def test_local_endpoint_follows_node_free_slots(env, monkeypatch, one_node):
    hold(monkeypatch)
    team = swarm_team(tier_roles(implement=EP("opencode")))
    for i in range(4):
        delegate(team["id"], f"l{i}")
    one_node["nodes"] = node(2)
    assert go(team["id"]) == 2          # 枠 2 なら 2 つまで
    team2 = swarm_team(tier_roles(implement=EP("opencode")))
    delegate(team2["id"], "l")
    one_node["nodes"] = node(2, busy=2)
    assert team_swarm.endpoint_room(get_team(team2["id"]), EP("opencode"), time.time(), one_node["nodes"]) >= 0
    monkeypatch.setattr(team_swarm, "_running_local", lambda: 2)
    assert team_swarm.endpoint_room(get_team(team2["id"]), EP("opencode"), time.time(), one_node["nodes"]) == 0   # 空きが無ければ増やさない


def test_cooling_subscription_is_not_used_and_falls_to_next(env, monkeypatch, one_node):
    hold(monkeypatch)
    team = swarm_team([role(n, 2, EP("claude"), [EP("codex")]) for n in team_roles.TIERS])
    now = time.time()
    leader_mcp._mutate(team["id"], lambda t: team_roles.mark_limited(t, EP("claude"), now + 3600, now))  # noqa: SLF001
    tid = delegate(team["id"], "c")
    assert go(team["id"]) == 1
    run = get_task(team["id"], tid)["runs"][-1]
    assert run["cli"] == "codex"                                    # 5 時間の上限で止まった claude は使わない


def test_closed_team_never_spawns_external_models(env, monkeypatch, one_node):
    hold(monkeypatch)
    team = swarm_team([role(n, 2, EP("claude"), [EP("opencode")]) for n in team_roles.TIERS], local_only=True)
    delegate(team["id"], "closed")
    team_dispatch.dispatch_team(team["id"])
    clis = {m["cli"] for m in get_team(team["id"])["members"] if m.get("auto")}
    assert clis <= {"opencode"}
    assert team_swarm.endpoint_room(get_team(team["id"]), EP("claude"), time.time()) == 0


def test_idle_swarm_members_are_reaped_but_waiting_roles_keep_theirs(env, monkeypatch, one_node):
    hold(monkeypatch)
    team = swarm_team(tier_roles(implement=EP("claude")), swarm_max=3)
    ids = [delegate(team["id"], f"r{i}") for i in range(3)]
    team_dispatch.dispatch_team(team["id"])
    assert team_swarm.reap(team["id"]) == 0                          # 走っている間は畳まない
    for tid in ids:
        teams.update_task(team["id"], tid, {"status": "done"}, "t")
    assert team_swarm.reap(team["id"]) == 3
    assert not [m for m in get_team(team["id"])["members"] if m.get("swarm")]
    assert get_team(team["id"])["swarm_state"]["reaped"] == 3


def test_budget_stops_adding_but_not_running_one(env, monkeypatch, one_node):
    hold(monkeypatch)
    team = swarm_team(tier_roles(implement=EP("claude")), swarm_day_tokens=10_000)
    a, b = delegate(team["id"], "a"), delegate(team["id"], "b")
    assert go(team["id"]) == 2
    teams.update_task(team["id"], b, {"status": "todo"}, "t")
    team_runner._active.pop((team["id"], b), None)
    leader_mcp._mutate(team["id"], lambda t: teams._find_task(t, a).update(runs=[{"started_at": time.time(), "usage": {"input_tokens": 9000, "output_tokens": 2000}}]))  # noqa: SLF001
    assert team_swarm.day_over(get_team(team["id"]))
    assert go(team["id"]) == 1               # 2 つ目は増やさない
    assert "上限" in team_dispatch.wait_reason(team["id"], b)
    assert status(team["id"], a) == "doing"                           # 走っている 1 つは止めない


# ---------------------------------------------------------------- 分割・統合

def _start(team_id: str, tid: int) -> None:
    assert team_dispatch.dispatch_team(team_id) >= 0
    assert status(team_id, tid) == "doing"


def test_split_dispatches_only_ready_children_then_integrates_parent(env, monkeypatch, one_node):
    hold(monkeypatch)
    team = swarm_team(tier_roles(implement=EP("claude")))
    tid = delegate(team["id"], "親")
    _start(team["id"], tid)
    out = team_swarm.split_task(team["id"], tid, [
        {"id": "a", "title": "A", "instructions": "A をやる", "files": ["a.py"]},
        {"id": "b", "title": "B", "instructions": "B をやる", "depends_on": ["a"]}])
    a, b = (int(r["run_id"]) for r in out["children"])
    assert get_task(team["id"], b)["depends_on"] == [a] and get_task(team["id"], a)["parent_id"] == tid
    # 親の実行が終わる → 子の完了待ちへ
    leader_mcp._mutate(team["id"], lambda t: team_swarm.park_for_children(t, teams._find_task(t, tid), {"summary": "分けた"}))  # noqa: SLF001
    assert status(team["id"], tid) == "todo"
    team_runner._active.pop((team["id"], tid), None)             # 親の実行のスレッドは終わった（hold は後始末をしない）
    team_dispatch.dispatch_team(team["id"])
    assert status(team["id"], a) == "doing" and status(team["id"], b) == "todo"    # 依存の済んだ子だけ
    assert "#%d" % a in team_dispatch.wait_reason(team["id"], b)
    finish(team["id"], a)
    team_dispatch.dispatch_team(team["id"])
    assert status(team["id"], b) == "doing" and status(team["id"], tid) == "todo"
    finish(team["id"], b)
    team_dispatch.dispatch_team(team["id"])
    parent = get_task(team["id"], tid)
    assert parent["status"] == "doing" and parent["split"]["integrated"] is True and parent["integration"] is True   # 統合として戻る
    assert get_task(team["id"], a)["status"] == "done" and get_task(team["id"], b)["status"] == "done"
    assert parent["assignee"] == get_task(team["id"], a)["assignee"] or parent["assignee"]


def test_split_limits_depth_count_size_and_swarm_off(env, monkeypatch, one_node):
    hold(monkeypatch)
    team = swarm_team(tier_roles(implement=EP("claude")))
    tid = delegate(team["id"], "親")
    _start(team["id"], tid)
    kid = {"id": "a", "title": "A", "instructions": "x"}
    with pytest.raises(teams.TeamError):
        team_swarm.split_task(team["id"], tid, [{**kid, "id": str(i)} for i in range(9)])        # 1 回 8 個まで
    with pytest.raises(teams.TeamError):
        team_swarm.split_task(team["id"], tid, [{**kid, "depends_on": ["zzz"]}])                  # 先に書いた子だけ
    team_swarm.split_task(team["id"], tid, [kid])
    team_swarm.split_task(team["id"], tid, [kid])
    with pytest.raises(teams.TeamError, match="2 回"):
        team_swarm.split_task(team["id"], tid, [kid])                                             # 同じ仕事の繰り返しを止める
    child = int(get_task(team["id"], tid)["split"]["children"][0])
    leader_mcp._mutate(team["id"], lambda t: teams._find_task(t, child).update(status="doing"))  # noqa: SLF001
    team_swarm.split_task(team["id"], child, [kid])                                               # 深さ 2 まで
    grand = int(get_task(team["id"], child)["split"]["children"][0])
    leader_mcp._mutate(team["id"], lambda t: teams._find_task(t, grand).update(status="doing"))  # noqa: SLF001
    with pytest.raises(teams.TeamError, match="深さ"):
        team_swarm.split_task(team["id"], grand, [kid])
    off = mk_leader_team(tier_roles(implement=EP("claude")))
    commit_seed(off)
    t2 = delegate(off["id"], "x")
    team_dispatch.dispatch_team(off["id"])
    with pytest.raises(teams.TeamError, match="切"):
        team_swarm.split_task(off["id"], t2, [kid])


def test_blocked_child_is_reported_as_wait_reason(env, monkeypatch, one_node):
    hold(monkeypatch)
    team = swarm_team(tier_roles(implement=EP("claude")))
    tid = delegate(team["id"], "親")
    _start(team["id"], tid)
    a = int(team_swarm.split_task(team["id"], tid, [{"id": "a", "title": "A", "instructions": "x"}])["children"][0]["run_id"])
    leader_mcp._mutate(team["id"], lambda t: (teams._find_task(t, a).update(status="blocked"), team_swarm.park_for_children(t, teams._find_task(t, tid), {})))  # noqa: SLF001
    team_dispatch.dispatch_team(team["id"])
    assert "止まって" in team_dispatch.wait_reason(team["id"], tid)


# ---------------------------------------------------------------- fanout

def test_fanout_picks_one_by_checks_and_drops_the_rest_with_reason(env, monkeypatch, one_node):
    hold(monkeypatch)
    team = swarm_team(tier_roles(implement=EP("claude"), review=None), swarm_max=4)
    leader_mcp._mutate(team["id"], lambda t: [r.update(primary=None, secondary=[]) for r in t["roles"] if r["name"] == "review"])  # noqa: SLF001
    orig = delegate(team["id"], "難しい仕事", fanout=3)
    team_dispatch.dispatch_team(team["id"])
    state = get_task(team["id"], orig)["fanout_state"]
    assert state["n"] == 3 and len(state["ids"]) == 3
    assert all(status(team["id"], i) == "doing" for i in state["ids"])
    # 別々の worktree で解く
    cwds = {get_task(team["id"], i)["cwd"] for i in state["ids"]}
    assert len(cwds) == 3
    first, second, third = state["ids"]
    finish(team["id"], first, checks="failed")
    finish(team["id"], second, checks="passed")
    finish(team["id"], third, files=("a.py", "b.py", "c.py"), checks="passed")
    team_dispatch.dispatch_team(team["id"])
    decided = get_task(team["id"], orig)["fanout_state"]["decided"]
    assert decided["winner"] == second and "試験が合格" in decided["reason"]        # 試験が合格で、変更が小さい方
    assert status(team["id"], first) == "dropped" and status(team["id"], third) == "dropped"
    assert "採用 #%d" % second in get_task(team["id"], third)["dropped_reason"]
    assert status(team["id"], second) == "review"
    # リーダーが元の run_id で読んでも、採った仕事が返る
    assert leader_mcp._find(get_team(team["id"]), str(orig))["id"] == second  # noqa: SLF001


def test_fanout_uses_review_role_verdict_when_several_pass(env, monkeypatch, one_node):
    hold(monkeypatch)
    team = swarm_team(tier_roles(implement=EP("claude"), review=EP("codex")), swarm_max=4)
    orig = delegate(team["id"], "難しい", fanout=2)
    team_dispatch.dispatch_team(team["id"])
    a, b = get_task(team["id"], orig)["fanout_state"]["ids"]
    finish(team["id"], a, checks="passed")
    finish(team["id"], b, files=("x.py", "y.py"), checks="passed")
    team_dispatch.dispatch_team(team["id"])                              # レビュー役の仕事を作って配る
    review = get_task(team["id"], orig)["fanout_state"]["review_task"]
    assert get_task(team["id"], review)["tier"] == "review" and status(team["id"], review) == "doing"
    finish(team["id"], review)
    leader_mcp._mutate(team["id"], lambda t: teams._find_task(t, review)["report"].update(summary=f"差分を読んだ。採用: #{b}"))  # noqa: SLF001
    team_dispatch.dispatch_team(team["id"])
    decided = get_task(team["id"], orig)["fanout_state"]["decided"]
    assert decided["winner"] == b and "レビュー役の判定" in decided["reason"]


def test_fanout_ignored_when_swarm_off_and_capped_by_budget(env, monkeypatch, one_node):
    hold(monkeypatch)
    off = mk_leader_team(tier_roles(implement=EP("claude")))
    commit_seed(off)
    t = delegate(off["id"], "x", fanout=3)
    team_dispatch.dispatch_team(off["id"])
    assert "fanout_state" not in get_task(off["id"], t) and len(get_team(off["id"])["tasks"]) == 1
    cheap = swarm_team(tier_roles(implement=EP("claude")), swarm_day_tokens=10_000)
    leader_mcp._mutate(cheap["id"], lambda tt: tt.update(tasks=[{"id": 90, "title": "古", "status": "done", "runs": [  # noqa: SLF001
        {"started_at": time.time(), "usage": {"input_tokens": 20_000, "output_tokens": 0}}]}]))
    t2 = delegate(cheap["id"], "y", fanout=3)
    team_dispatch.dispatch_team(cheap["id"])
    assert get_task(cheap["id"], t2)["fanout_state"]["n"] == 1             # 予算を超えていれば増やさない


# ---------------------------------------------------------------- 受け渡し

def test_handoff_passes_text_to_next_role_and_stops_runaway(env, monkeypatch, one_node):
    hold(monkeypatch)
    team = swarm_team(tier_roles(**{t: EP("claude") for t in team_roles.TIERS}))
    src = delegate(team["id"], "調べる", tier="explore")
    team_dispatch.dispatch_team(team["id"])
    out = team_swarm.handoff_task(team["id"], src, "implement", "A を直す。場所は x.py", "A を直す")
    nxt = int(out["run_id"])
    task = get_task(team["id"], nxt)
    assert task["tier"] == "implement" and task["handoff_from"] == src and "x.py" in task["goal"]
    assert get_task(team["id"], src)["handed_off_to"] == [nxt]
    assert any(r["kind"] == "handoff" for r in get_team(team["id"])["timeline"])      # リーダーには時系列で知らせるだけ
    # 往復・連なりの止め
    cur = nxt
    for to in ("review", "implement"):
        cur = int(team_swarm.handoff_task(team["id"], cur, to, "続き")["run_id"])
    with pytest.raises(teams.TeamError, match="往復"):
        team_swarm.handoff_task(team["id"], cur, "review", "また")
        team_swarm.handoff_task(team["id"], cur, "implement", "また")
    with pytest.raises(teams.TeamError):
        team_swarm.handoff_task(team["id"], src, "nowhere", "x")
    with pytest.raises(teams.TeamError):
        team_swarm.handoff_task(team["id"], src, "review", "")


def test_handoff_chain_length_limit(env, monkeypatch, one_node):
    hold(monkeypatch)
    team = swarm_team(tier_roles(**{t: EP("claude") for t in team_roles.TIERS}))
    cur = delegate(team["id"], "起点", tier="explore")
    seq = ["implement", "review", "hard", "explore", "review"]
    for to in seq:
        cur = int(team_swarm.handoff_task(team["id"], cur, to, "続き")["run_id"])
    with pytest.raises(teams.TeamError, match="6 回"):
        team_swarm.handoff_task(team["id"], cur, "hard", "続き")


# ---------------------------------------------------------------- 再開・道具

def test_state_survives_restart_from_teams_json(env, monkeypatch, one_node):
    hold(monkeypatch)
    team = swarm_team(tier_roles(implement=EP("claude")))
    tid = delegate(team["id"], "親")
    _start(team["id"], tid)
    a = int(team_swarm.split_task(team["id"], tid, [{"id": "a", "title": "A", "instructions": "x"}])["children"][0]["run_id"])
    leader_mcp._mutate(team["id"], lambda t: team_swarm.park_for_children(t, teams._find_task(t, tid), {"summary": "s"}))  # noqa: SLF001
    team_dispatch._wait_reasons.clear()                                  # 再起動（メモリは空・保存だけが残る）
    again = get_team(team["id"])
    assert team_swarm.dep_block(again, teams._find_task(again, tid)).startswith(f"#{a}")      # noqa: SLF001
    team_dispatch.dispatch_team(team["id"])
    assert status(team["id"], a) == "doing" and status(team["id"], tid) == "todo"


def test_worker_tools_only_for_swarm_on_team_workers(env, one_node):
    from app.addons import agent_mcp

    on = swarm_team()
    off = mk_leader_team()
    assert [t["name"] for t in agent_mcp._swarm_tools({"team": on["id"], "task": 1, "readonly": False})] == list(agent_mcp.SWARM_TOOLS)  # noqa: SLF001
    assert agent_mcp._swarm_tools({"team": off["id"], "task": 1, "readonly": False}) == []   # noqa: SLF001
    assert agent_mcp._swarm_tools(None) == []                            # noqa: SLF001
