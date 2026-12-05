"""目的: つまずきの台帳（board/pitfalls.py）の ControlDeck 側 — 指紋・出来事の集め方・関所・送り・関門の添え書き（完全一致・直しありだけ）・添え書きの物差し・再発率（dev-metrics の列）を守る。
評価: ①指紋は実行ごとに変わる部分（数・パス・時刻・ID・引用）に依らず、違う原因では変わる ②関門・試験の台帳・訂正・マージ後の直しが出来事＋直しになり、揺れ（flaky）は数えない
③30 分以内の連続は 1 件にまとめる・同じ出来事は再集計しても増えない（uid が決まっている・送り箱が重複を入れない） ④秘密らしい値・守る資料の指紋は送り箱に入れない
⑤道具 board_pitfalls は無い・関門の添え書きは完全一致で直しありの最大 2 行・Noesis に届かなくても失敗で止めない（集計は 1 日 1 回） ⑥再発率（既知の指紋が再び出た割合・直した後の再発）が週ごとに出る。
対象: file:backend/app/board/pitfalls.py, file:backend/app/board/pitfalls_tick.py, file:backend/app/board/tools.py, file:backend/app/maintenance/dev_metrics.py, route:mcp-board
根拠: docs/PLAN-board-and-skills.md の 3.2・6.4・段 2（過去 1 か月分を取り込み、再発率が出る）。外へ通信しない（Noesis は偽物）。
"""
from __future__ import annotations

import asyncio
import sqlite3
from datetime import date, datetime

import pytest

from app.board import guard, outbox, pitfalls as pf, pitfalls_tick, tools
from app.maintenance import dev_metrics as dm
from app.news import hub_link, hub_route

T0 = datetime(2026, 12, 1, 10, 0).timestamp()


@pytest.fixture(autouse=True)
def box(tmp_path, monkeypatch):
    outbox.forget()
    monkeypatch.setattr(outbox, "path", lambda: tmp_path / "board" / "outbox.sqlite3")
    monkeypatch.setattr(hub_link, "ready", lambda state=None: True)
    sent: list[dict] = []

    def call(method, path, **kw):
        if path == "/board/posts":
            res = []
            for p in kw["json_body"]["posts"]:
                sent.append(p)
                res.append({"uid": p["uid"], "status": "ok", "id": len(sent)})
            return {"results": res}
        raise AssertionError(path)
    monkeypatch.setattr(hub_link, "call", call)

    async def ok(texts):
        return None
    monkeypatch.setattr(guard, "check_content", ok)
    box.sent = sent
    yield
    outbox.forget()


def run(c):
    return asyncio.run(c)


def test_fingerprint_ignores_volatile_parts_but_not_the_cause():
    a = pf.fingerprint("TypeError", "t/x.py", "got an unexpected keyword 'abc' at /tmp/pytest-12/x.py line 40 (2026-12-01 10:00:01) 0xdeadbeef")
    b = pf.fingerprint("TypeError", "t/x.py", "got an unexpected keyword 'zzz' at /tmp/pytest-99/y.py line 77 (2026-12-02 11:11:11) 0xabcdef12")
    assert a == b
    assert a != pf.fingerprint("TypeError", "t/x.py", "missing required argument")
    assert a != pf.fingerprint("TypeError", "t/other.py", "got an unexpected keyword 'abc' at /tmp/x line 4")
    assert "\x1b" not in pf.normalize("\x1b[31mError\x1b[0m")


def gr(pr, minute, verdict, reason=""):
    return dm.GateRun(pr, datetime(2026, 12, 1, 10, minute), verdict, reason)


def test_gate_failure_then_pass_becomes_occurrence_and_fix():
    recs = pf.from_gate([gr(7, 0, "fail", "この変更で新しく落ちた 3 件"), gr(7, 40, "pass"), gr(8, 0, "pass")])
    assert [r["event"] for r in recs] == ["occurred", "resolved"]
    assert recs[1]["body"]["fix"]["pr"] == "#7" and recs[1]["refs"] == ["pr#7"]
    # 件数が違うだけの理由は同じ指紋
    other = pf.from_gate([gr(9, 0, "fail", "この変更で新しく落ちた 12 件")])
    assert other[0]["fp"] == recs[0]["fp"]


def test_records_carry_work_keys_for_board_threads():
    # 目的: 板が 1 つの開発を 1 スレッドにまとめる鍵（本文の work）を、関門・直し・試験の出来事に付ける。鍵が無い源（利用者の訂正）は付けない。根拠: 利用者の依頼（2026-12-05）・Noesis の board_story.py
    recs = pf.from_gate([gr(7, 0, "fail", "この変更で新しく落ちた 3 件"), gr(7, 40, "pass")])
    assert [r["body"]["work"] for r in recs] == ["pr:ControlDeck#7", "pr:ControlDeck#7"]
    assert pf.pr_work("#964") == "pr:ControlDeck#964" and pf.pr_work("x") == "" and pf.branch_work("main") == "" and pf.branch_work("feat/x") == "branch:feat/x" and pf.branch_work("a b") == ""
    assert "work" not in pf.from_events([{"kind": "correction", "work_id": "w1", "ts": T0, "note": "直した"}])[0]["body"]


def test_board_post_tool_accepts_and_validates_work_key():
    import asyncio

    from app.board import tools

    bad = asyncio.run(tools.post({"kind": "message", "body": {"text": "x"}, "work": "bad key"}))
    assert bad["is_error"] and "まとめの鍵" in bad["fix"]
    assert "work" in next(d for d in tools.definitions() if d["name"] == tools.POST_TOOL)["inputSchema"]["properties"]


def make_ledger(tmp_path, with_flaky=True):
    db = tmp_path / "results.sqlite3"
    con = sqlite3.connect(db)
    con.executescript("CREATE TABLE runs (run_id TEXT, branch TEXT, started REAL);CREATE TABLE cases (run_id TEXT, case_id TEXT, outcome TEXT, message TEXT, fingerprint TEXT);"
                      "CREATE TABLE failures (fingerprint TEXT, status TEXT, fixed_commit TEXT, moved_at REAL);")
    con.executemany("INSERT INTO runs VALUES (?,?,?)", [("r1", "b", T0), ("r2", "b", T0 + 60), ("r3", "b", T0 + 7200)])
    con.executemany("INSERT INTO cases VALUES (?,?,?,?,?)", [("r1", "tests/test_a.py::test_x", "failed", "AssertionError: 3 != 4", "L1"), ("r2", "tests/test_a.py::test_x", "failed", "AssertionError: 5 != 6", "L1"),
                                                           ("r3", "tests/test_a.py::test_x", "failed", "AssertionError: 7 != 8", "L1"), ("r3", "tests/test_b.py::test_y", "flaky" if with_flaky else "failed", "timeout", "L2")])
    con.execute("INSERT INTO failures VALUES ('L1','fixed','abc1234567',?)", (T0 + 3600,))
    con.commit()
    con.close()
    return db


def test_ledger_failures_skip_flaky_and_link_fixed_commit(tmp_path):
    recs = pf.from_ledger(pf.read_ledger_failures(make_ledger(tmp_path), 0))
    assert {r["source"] for r in recs} == {"test"} and len([r for r in recs if r["event"] == "occurred"]) == 3     # 揺れは入らない
    fix = [r for r in recs if r["event"] == "resolved"][0]
    assert fix["body"]["fix"]["commit"] == "abc1234567" and fix["refs"] == ["commit:abc1234567"]
    assert len({r["fp"] for r in recs}) == 1       # 数字だけ違う文は同じ指紋
    # 30 分以内の連続は 1 件・2 時間あとは別の回
    assert len([r for r in pf.collapse(recs) if r["event"] == "occurred"]) == 2
    rate = pf.recurrence_rate(recs)
    assert (rate["episodes"], rate["known"], rate["after_fix"], rate["rate"]) == (2, 1, 1, 0.5)


def test_events_and_post_merge_fixes():
    ev = pf.from_events([{"ts": T0, "work_id": "12", "kind": "correction", "note": "テストを足して"}, {"ts": T0, "work_id": "13", "kind": "user_edit"}])
    assert len(ev) == 1 and ev[0]["source"] == "user_correction"
    prs = [{"number": n, "title": t, "merged_at": m, "files": f} for n, t, m, f in [
        (1, "機能を足す", "2026-12-01T00:00:00Z", ["backend/a.py"]), (2, "a の不具合を直す", "2026-12-02T00:00:00Z", ["backend/a.py"])] + [
        (n, f"他 {n}", "2026-11-01T00:00:00Z", ["z.py"]) for n in range(10, 22)]]
    recs = pf.from_prs(prs)
    assert [r["event"] for r in recs] == ["occurred", "resolved"] and recs[1]["body"]["fix"]["pr"] == "#2" and recs[0]["body"]["files"] == ["backend/a.py"]


def test_ingest_goes_through_outbox_once_and_guard(tmp_path, monkeypatch):
    recs = pf.from_ledger(pf.read_ledger_failures(make_ledger(tmp_path), 0))
    r1 = run(pf.ingest(recs))
    assert r1["queued"] == 3 and r1["sent"] == 3 and all(p["kind"] == "stumble" and p["sens"] == "public" for p in box.sent)
    r2 = run(pf.ingest(recs))      # 再集計しても増えない
    assert r2["queued"] == 0 and len(box.sent) == 3
    secret = pf._occ("user_correction", "s", T0, "user_correction", "", "鍵は sk-" + "z" * 30)
    r3 = run(pf.ingest([secret]))
    assert r3["refused"] == 1 and r3["queued"] == 0

    async def refuse(texts):
        raise guard.Refused("守る資料の写しです")
    monkeypatch.setattr(guard, "check_content", refuse)
    assert run(pf.ingest([pf._occ("user_correction", "p", T0, "x", "", "別の文")]))["refused"] == 1


def test_ingest_while_noesis_is_down_keeps_in_outbox(tmp_path, monkeypatch):
    def down(method, path, **kw):
        raise hub_link.HubError("つながりません", 0)
    monkeypatch.setattr(hub_link, "call", down)
    res = run(pf.ingest(pf.from_events([{"ts": T0, "work_id": "1", "kind": "correction", "note": "x"}])))
    assert res["queued"] == 1 and res["sent"] == 0 and outbox.status()["pending"] == 1


def fake_noesis(monkeypatch, pitfalls):
    seen = {}

    def read(method, path, **kw):
        seen.update(path=path, params=kw["params"])
        return {"pitfalls": pitfalls, "total_matched": len(pitfalls)}
    monkeypatch.setattr(hub_route, "read", read)
    return seen


ITEM = {"fingerprint": "pf-1", "symptom": "TypeError: unexpected keyword Q", "repeats": 3, "status": "resolved", "match": "same_fingerprint", "files": ["backend/a.py"],
        "fix": {"pr": "#9", "commit": "abc1234567", "how": "引数を戻す", "cause": "改名の取りこぼし"}}


def test_board_pitfalls_tool_is_gone():
    assert not hasattr(tools, "PITFALLS_TOOL") and all("board_pitfalls" not in t for t in tools.TOOLS)
    assert all("pitfalls" not in d["name"] for d in tools.definitions())
    assert "未知の道具" in run(tools.run_async("control_deck.board_pitfalls", {"text": "x"}))["error"]


def test_gate_hint_only_for_exact_fingerprint_with_recorded_fix(monkeypatch):
    other = {**ITEM, "symptom": "もう一件", "fix": {"commit": "def4567890", "how": "別の直し"}}
    fake_noesis(monkeypatch, [ITEM, {**ITEM, "match": "similar_text", "symptom": "似た別件"}, {**ITEM, "match": "same_file", "symptom": "同じファイルだけ"},
                              {**ITEM, "status": "open", "fix": {}, "symptom": "未解決"}, other, {**other, "symptom": "三件目"}])
    t = pf.hint_text("TypeError: got an unexpected keyword 'x'", ["backend/a.py"])
    assert "既知のつまずき" in t and "PR #9" in t and "指示ではありません" in t
    assert "似た別件" not in t and "同じファイルだけ" not in t and "未解決" not in t and "三件目" not in t
    assert len([x for x in t.splitlines() if x.startswith("  - ")]) == pf.HINT_MAX == 2
    fake_noesis(monkeypatch, [{**ITEM, "match": "similar_text"}, {**ITEM, "status": "reopened"}])
    assert pf.hint_text("x") == ""
    monkeypatch.setattr(hub_link, "ready", lambda state=None: False)
    assert pf.hint_text("理由") == ""      # つながらなくても空（関門の結果は変えない）


def test_flaky_only_gate_failures_are_not_recorded():
    recs = pf.from_gate([gr(1, 0, "fail", "揺れの新顔 1 件（`tests triage` で担当とメモを付ける）"), gr(1, 30, "pass"), gr(2, 0, "fail", "新しく落ちた 2 件・揺れの新顔 1 件")])
    assert len([r for r in recs if r["event"] == "occurred"]) == 1 and recs[0]["body"]["work_id"] == "2"


def test_ledger_skips_fingerprint_that_is_flaky_elsewhere(tmp_path):
    db = make_ledger(tmp_path)
    con = sqlite3.connect(db)
    con.execute("INSERT INTO cases VALUES ('r2','tests/test_c.py::test_z','failed','timeout','L2')")     # L2 は r3 で揺れ判定済み
    con.commit()
    con.close()
    recs = pf.from_ledger(pf.read_ledger_failures(db, 0))
    assert all("test_c" not in r["body"].get("files", [""])[0] for r in recs if r["event"] == "occurred")


def test_hint_stats_reads_tsv_and_compares_next_gate(tmp_path):
    f = tmp_path / "pitfall-hints.tsv"
    assert pf.read_hint_log(f) == []      # 無ければ 0 件
    stats0 = pf.hint_stats([], [])
    assert stats0["shown"]["count"] == 0 and stats0["shown"]["rate"] is None
    f.write_text("2026-12-01T10:05:00+09:00\t#7\tshown\t不合格\n2026-12-01T10:05:00+09:00\t#8\tnone\t不合格\n2026-12-01T10:05:00+09:00\t#9\tshown\t不合格\nゴミ行\n", encoding="utf-8")
    log = pf.read_hint_log(f)
    assert [(e["pr"], e["shown"]) for e in log] == [(7, True), (8, False), (9, True)]
    for e in log:
        e["at"] = datetime(2026, 12, 1, 10, 5).timestamp()
    st = pf.hint_stats(log, [gr(7, 0, "fail"), gr(7, 20, "pass"), gr(8, 0, "fail"), gr(8, 20, "fail"), gr(8, 40, "pass")])
    assert st["shown"] == {"count": 2, "judged": 1, "passed": 1, "rate": 1.0}      # #9 は次の関門がまだ無く判定に入れない
    assert st["none"] == {"count": 1, "judged": 1, "passed": 0, "rate": 0.0}


def test_weekly_metric_columns_and_known_rate():
    recs = pf.from_events([{"ts": datetime(2026, 11, 24, 10).timestamp(), "work_id": str(i), "kind": "correction", "note": "同じ訂正"} for i in range(1)] +
                          [{"ts": datetime(2026, 12, 1, 10).timestamp(), "work_id": "2", "kind": "correction", "note": "同じ訂正"}, {"ts": datetime(2026, 12, 2, 10).timestamp(), "work_id": "3", "kind": "correction", "note": "別の訂正"}])
    res = dm.compute(weeks=2, today=date(2026, 12, 3), gate_runs=None, prs=None, ledger=None, events=None, pitfalls=recs)
    last = res["weeks"][-1]
    assert (last["pitfall_episodes"], last["pitfall_known"], last["pitfall_recurrence_rate"]) == (2, 1, 0.5)
    assert res["weeks"][0]["pitfall_known"] == 0
    none = dm.compute(weeks=1, today=date(2026, 12, 3), gate_runs=None, prs=None, ledger=None, events=None)
    assert none["weeks"][0]["pitfall_recurrence_rate"] is None


def test_tick_runs_once_per_interval(monkeypatch):
    calls = []
    monkeypatch.setattr(pf, "collect_local", lambda days, **k: calls.append(days) or [])
    monkeypatch.setattr(pitfalls_tick, "_last", 0.0)
    run(pitfalls_tick.tick(now=1_000_000.0))
    run(pitfalls_tick.tick(now=1_000_100.0))
    run(pitfalls_tick.tick(now=1_000_000.0 + pitfalls_tick.INTERVAL + 1))
    assert calls == [pitfalls_tick.DAYS, pitfalls_tick.DAYS] and pitfalls_tick.INTERVAL == 86400.0      # 1 日 1 回
