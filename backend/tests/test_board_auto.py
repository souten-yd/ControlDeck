"""目的: 関門・マージの出来事を送り箱へ自動で書く係（board/events.py）と、取得中の仕事の期限を自動で延ばす係（board/heartbeat.py）を守る。
評価: ①関門の記録（q-*.log）から gate_attempt・merged の投稿ができ、何度読んでも 1 件（uid が決まっている）・14 日より古い記録は書かない・記録が変わらなければ読まない
②post_merge_fix は dev_metrics と同じ決まりで元の PR と直しの PR を結ぶ ③理由に秘密らしい値があれば省く ④権限が理由の死んだ手紙だけ送り直しに戻る（権限を与えたあとに届く）
⑤延長は担い手が最近その仕事の道具を呼んでいる間だけ・間隔は期限の 1/3・合計 4 時間まで・断られたら止める（死んだ担い手の期限を延ばし続けない）。
対象: file:backend/app/board/events.py, file:backend/app/board/heartbeat.py, file:backend/app/board/outbox.py, route:mcp-board
根拠: docs/PLAN-board-and-skills.md 3.1・6.3・7（心拍で延長・止まれば自然に失効）・利用者の決定「日々の承認は 0」。外へ通信しない（hub_link.call と gh は偽物）。
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta

import pytest

from app.board import events, heartbeat, outbox, tools
from app.maintenance import dev_metrics
from app.news import hub_link


@pytest.fixture(autouse=True)
def box(tmp_path, monkeypatch):
    outbox.forget()
    monkeypatch.setattr(outbox, "path", lambda: tmp_path / "board" / "outbox.sqlite3")
    monkeypatch.setattr(hub_link, "ready", lambda state=None: True)
    monkeypatch.setattr(events, "gate_dir", lambda: tmp_path / "gate")
    events._state.update(mtime=0.0, slow_at=0.0)
    heartbeat._beats.clear()
    (tmp_path / "gate").mkdir()
    yield
    outbox.forget()
    heartbeat._beats.clear()


LOG = """=== 17:09 #902 開始
判定: 合格（新しく落ちた 0）
#902 MERGED
=== 17:19 #902 終了
=== 17:20 #903 開始
判定: 不合格（この変更で新しく落ちた 1 件。token sk-{secret}）
#903 OPEN
=== 17:30 #903 終了
"""


def write_log(tmp_path, text=LOG, age_days=0):
    p = tmp_path / "gate" / "q-1.log"
    p.write_text(text.replace("{secret}", "a1B2c3D4" * 5), encoding="utf-8")
    t = time.time() - age_days * 86400
    os.utime(p, (t, t))
    return p


def pending():
    rows = outbox._db().execute("SELECT uid, body FROM posts ORDER BY seq").fetchall()
    import json
    return [(u, json.loads(b)) for u, b in rows]


def test_gate_log_becomes_outcome_posts_once(tmp_path):
    write_log(tmp_path)
    assert events.emit_gate() == 3
    rows = pending()
    kinds = [(p["body"]["event"], p["body"]["pr"]) for _, p in rows]
    assert kinds == [("gate_attempt", 902), ("merged", 902), ("gate_attempt", 903)]
    assert all(p["kind"] == "outcome" and p["sens"] == "public" and p["refs"] == [f"pr#{p['body']['pr']}"] for _, p in rows)
    assert rows[0][1]["body"]["passed"] is True and rows[2][1]["body"]["passed"] is False
    assert "sk-" not in rows[2][1]["body"]["reason"] and "省略" in rows[2][1]["body"]["reason"]
    assert events.emit_gate() == 0      # 記録が変わっていない
    events._state["mtime"] = 0.0
    assert events.emit_gate() == 0      # 読み直しても同じ uid は増えない
    assert len(pending()) == 3


def test_old_runs_are_not_backfilled(tmp_path):
    write_log(tmp_path, age_days=30)
    assert events.emit_gate() == 0


def test_post_merge_fix_links_follow_dev_metrics_rule():
    base = datetime(2026, 12, 1, 10, 0)
    prs = [{"number": 10, "title": "機能を足す", "merged_at": base.isoformat() + "+00:00", "files": ["backend/app/a.py"]},
           {"number": 11, "title": "fix: a の誤りを直す", "merged_at": (base + timedelta(days=2)).isoformat() + "+00:00", "files": ["backend/app/a.py"]},
           {"number": 12, "title": "fix: 別の所", "merged_at": (base + timedelta(days=2)).isoformat() + "+00:00", "files": ["backend/app/b.py"]}]
    assert events.emit_post_merge_fixes(lambda repo, since: prs) == 1
    (uid, post), = pending()
    assert uid == "pmf-10-11" and post["body"] == {"event": "post_merge_fix", "pr": 10, "fix_pr": 11, "title": "機能を足す", "work": "pr:ControlDeck#10"}


def test_gate_bodies_carry_work_key_and_shape_noesis_reads():
    # 目的: events.py が書く本文が、まとめの鍵（work）と、Noesis の humanize が読む形（passed・flaky）を持つ。Noesis 側の試験（test_board_story.py）が同じ本文を人の言葉へ通す。根拠: Noesis #191
    at = datetime.now() - timedelta(hours=1)
    runs = [dev_metrics.GateRun(5, at, "fail", "この変更で新しく落ちた 3 件・揺れ 2 件", ""), dev_metrics.GateRun(5, at + timedelta(minutes=9), "pass", "", "MERGED")]
    bodies = [p["body"] for p in events.gate_posts(runs, at - timedelta(days=1))]
    assert bodies[0] == {"event": "gate_attempt", "pr": 5, "passed": False, "verdict": "fail", "reason": "この変更で新しく落ちた 3 件・揺れ 2 件", "flaky": 2, "work": "pr:ControlDeck#5"}
    assert bodies[1]["passed"] is True and "flaky" not in bodies[1] and bodies[2] == {"event": "merged", "pr": 5, "work": "pr:ControlDeck#5"}


def test_requeue_dead_only_for_role_reason():
    outbox.enqueue({"uid": "gate-1-202612050000", "kind": "outcome"})
    outbox.enqueue({"uid": "gate-2-202612050000", "kind": "outcome"})
    con = outbox._db()
    con.execute("UPDATE posts SET state='dead', note='rejected: この機械の鍵には「gate」の権限がありません（権限）' WHERE uid='gate-1-202612050000'")
    con.execute("UPDATE posts SET state='dead', note='rejected: 必須の欄が足りません' WHERE uid='gate-2-202612050000'")
    assert outbox.requeue_dead("権限") == 1
    assert outbox.result_of("gate-1-202612050000")["state"] == "pending" and outbox.result_of("gate-2-202612050000")["state"] == "dead"


class Hub:
    def __init__(self):
        self.calls = []
        self.error = None

    def __call__(self, method, path, **kw):
        self.calls.append((method, path, kw.get("json_body")))
        if self.error:
            raise self.error
        return {"ok": True}


@pytest.fixture()
def hub(monkeypatch):
    h = Hub()
    monkeypatch.setattr(hub_link, "call", h)
    return h


def test_heartbeat_extends_only_while_holder_is_active(hub):
    heartbeat.register("t-aaaaaa", 7, 900)
    t0 = time.time()
    assert heartbeat.tick_once(t0 + 60) == 0                 # 間隔（期限の 1/3＝300 秒）に満たない
    assert heartbeat.tick_once(t0 + 400) == 1
    assert hub.calls[-1][:2] == ("POST", "/board/tasks/t-aaaaaa/extend") and hub.calls[-1][2]["token"] == 7
    assert heartbeat.tick_once(t0 + 500) == 0
    heartbeat.touch("t-aaaaaa", 999)                          # 別の取得の番号は生きている印にならない
    assert heartbeat.tick_once(t0 + 20 * 60 + 100) == 0 and "t-aaaaaa" not in heartbeat.active()   # 20 分呼ばれていない: 打たずに解除


def test_heartbeat_touch_keeps_it_alive_and_cap_stops_it(hub):
    heartbeat.register("t-bbbbbb", 3, 900)
    t0 = time.time()
    b = heartbeat._beats["t-bbbbbb"]
    heartbeat.touch("t-bbbbbb", 3)
    b["touched"] = t0 + 3 * 3600
    assert heartbeat.tick_once(t0 + 3 * 3600) == 1
    b["touched"] = t0 + 5 * 3600
    assert heartbeat.tick_once(t0 + 5 * 3600) == 0 and "t-bbbbbb" not in heartbeat.active()      # 合計 4 時間を超えた


def test_heartbeat_stops_when_noesis_refuses(hub):
    heartbeat.register("t-cccccc", 3, 900)
    hub.error = hub_link.HubError("[stale_token] 古い", 409)
    assert heartbeat.tick_once(time.time() + 400) == 0 and "t-cccccc" not in heartbeat.active()
    heartbeat.register("t-dddddd", 3, 900)
    hub.error = hub_link.HubError("つながらない", 0)
    heartbeat.tick_once(time.time() + 400)
    assert "t-dddddd" in heartbeat.active()                   # 通信の失敗では解除しない


def test_claim_tool_registers_and_transition_drops(hub, monkeypatch):
    def fake(method, path, **kw):
        hub.calls.append((method, path, kw.get("json_body")))
        if path == "/board/claim":
            return {"task": {"uid": "t-eeeeee", "title": "x", "state": "claimed", "acceptance": []}, "token": 5, "branch": "task/t-eeeeee-5", "lease_until": "x", "definition": {"goal": "g"}}
        return {"ok": True, "state": "resume_wait", "attempts": 1}
    monkeypatch.setattr(hub_link, "call", fake)
    r = tools.claim({"action": "next"})
    assert r["token"] == 5 and "t-eeeeee" in heartbeat.active()
    tools.claim({"action": "transition", "task": "t-eeeeee", "token": 5, "to": "working"})
    assert "t-eeeeee" in heartbeat.active()
    tools.claim({"action": "transition", "task": "t-eeeeee", "token": 5, "to": "resume"})
    assert "t-eeeeee" not in heartbeat.active()
