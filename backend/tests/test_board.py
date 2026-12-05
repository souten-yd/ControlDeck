"""目的: 分散の掲示板（Noesis が正本）の ControlDeck 側 — 送り箱（board/outbox.py）・書く前の関所（board/guard.py）・MCP の道具 post/read/ask/claim（board/tools.py）— を守る。
評価: ①Noesis が止まっていても書け（送り箱に残る）、届いたら送り、再送・重複で 1 件のまま ②形が通らない手紙 1 件で束全体が止まらない・断られた手紙は死んだ手紙として残る
③区分の分からない・公開でない・秘密らしい値・守る資料の指紋に当たる文は送り箱にも入れない（判定は判定シートを読むだけ） ④MCP は件数＋最大 5 行・他の担い手の書き込みは「信頼しない資料」の印・
仕事の定義と関門の出来事は書けない ⑤取得の番号（token）を道具が運び、古い番号の誤りは直し方つきで返る。
対象: file:backend/app/board/outbox.py, file:backend/app/board/guard.py, file:backend/app/board/tools.py, route:mcp-board
根拠: docs/PLAN-board-and-skills.md の 3.1（送り箱・認証・取得）・9.3（書かないもの）・11.1（書く時点の検査・指示と資料を分ける）・段 1 の合格条件（停止中も書け、重複の送りで増えない）。
Noesis の側（原子的な取得・世代・回収）は Noesis の tests/test_board.py・test_board_duo.py。外へ通信しない（hub_link.call は偽物）。
"""
from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest

from app.board import guard, outbox, tools
from app.news import hub_link, hub_route


@pytest.fixture(autouse=True)
def box(tmp_path, monkeypatch):
    outbox.forget()
    monkeypatch.setattr(outbox, "path", lambda: tmp_path / "board" / "outbox.sqlite3")
    monkeypatch.setattr(hub_link, "ready", lambda state=None: True)
    yield
    outbox.forget()


class Hub:
    """偽物の Noesis の板。uid で冪等（本物と同じ）。down のあいだは通信の失敗。reject に入れた uid は rejected。"""

    def __init__(self) -> None:
        self.posts: dict[str, dict] = {}
        self.down = False
        self.reject: dict[str, str] = {}
        self.calls: list[tuple[str, str]] = []
        self.claim_result: dict | None = None
        self.error: hub_link.HubError | None = None

    def __call__(self, method, path, **kw):
        self.calls.append((method, path))
        if self.down:
            raise hub_link.HubError("ハブにつながりません", 0)
        if self.error:
            raise self.error
        if path == "/board/posts" and method == "POST":
            out = []
            for p in kw["json_body"]["posts"]:
                if p["uid"] in self.reject:
                    out.append({"uid": p["uid"], "status": self.reject[p["uid"]], "reason": "断られた"})
                elif p["uid"] in self.posts:
                    out.append({"uid": p["uid"], "status": "duplicate", "id": 1})
                else:
                    self.posts[p["uid"]] = p
                    out.append({"uid": p["uid"], "status": "ok", "id": len(self.posts)})
            return {"results": out}
        if path == "/board/claim":
            return self.claim_result or {"task": None}
        return {"ok": True, "lease_until": "2099-01-01T00:00:00Z", "state": "working", "attempts": 1}


@pytest.fixture()
def hub(monkeypatch):
    h = Hub()
    monkeypatch.setattr(hub_link, "call", h)
    monkeypatch.setattr(hub_route, "read", lambda method, path, **kw: h.read_result if hasattr(h, "read_result") else {"posts": []})

    async def ok(texts):
        return None
    monkeypatch.setattr(guard, "check_content", ok)
    return h


def run(coro):
    return asyncio.run(coro)


def mk(uid: str, **kw) -> dict:
    return {"uid": uid, "kind": "message", "sens": "public", "schema_v": 1, "body": {"text": uid}, **kw}


# ---------------------------------------------------------------- 送り箱

def test_outbox_dedupes_and_keeps_writing_while_noesis_is_down(hub):
    # 目的: Noesis 停止中も書け（送り箱に残る）、戻ったら送り、同じ手紙の再送でも板は 1 件
    hub.down = True
    assert outbox.enqueue(mk("m-000001")) and not outbox.enqueue(mk("m-000001"))      # 同じ uid は入れない
    outbox.enqueue(mk("m-000002"))
    r = outbox.flush(force=True)
    assert r["sent"] == 0 and r["pending"] == 2 and "つながり" in r["error"]
    assert outbox.flush()["sent"] == 0      # 再試行の間隔（バックオフ）のあいだは送らない
    hub.down = False
    assert outbox.flush(force=True)["sent"] == 2 and outbox.status()["pending"] == 0
    outbox.enqueue(mk("m-000001"))      # 済みの手紙を（応答を失って）もう一度入れても…
    assert outbox.flush(force=True)["sent"] == 0 and len(hub.posts) == 2


def test_resend_after_a_lost_response_is_one_post(hub, monkeypatch):
    # 目的: 送ったが応答が届かなかった（通信の失敗）手紙を再送しても、板は同じ uid を 1 件にする（Noesis の冪等）。送り箱は duplicate を済みとして扱う
    outbox.enqueue(mk("m-000001"))
    real = hub.__call__
    state = {"n": 0}

    def flaky(method, path, **kw):
        out = real(method, path, **kw)
        state["n"] += 1
        if state["n"] == 1:
            raise hub_link.HubError("時間内に答えませんでした", 0)      # 板には入ったが応答が来ない
        return out
    monkeypatch.setattr(hub_link, "call", flaky)
    assert outbox.flush(force=True)["sent"] == 0
    assert outbox.flush(force=True)["sent"] == 1 and len(hub.posts) == 1


def test_outbox_survives_a_restart(hub):
    # 目的: 電源断・再起動（接続を閉じて開き直す）でも、書き溜めた分は残って送れる
    outbox.enqueue(mk("m-000001"))
    outbox.forget()
    assert outbox.status()["pending"] == 1
    assert sqlite3.connect(outbox.path()).execute("PRAGMA synchronous").fetchone()[0] in (2, 3)      # FULL
    assert outbox.flush(force=True)["sent"] == 1


def test_permanent_rejections_become_dead_letters_and_do_not_block_others(hub):
    # 目的: 断られた手紙（古い取得の番号など）は何度送っても通らないので死んだ手紙として理由つきで残し、同じ束の他の手紙は送る
    for u in ("m-000001", "m-000002", "m-000003"):
        outbox.enqueue(mk(u))
    hub.reject = {"m-000002": "stale_token"}
    r = outbox.flush(force=True)
    assert (r["sent"], r["dead"]) == (2, 1)
    assert outbox.dead_letters()[0]["uid"] == "m-000002" and "stale_token" in outbox.dead_letters()[0]["reason"]
    assert outbox.status()["dead"] == 1 and outbox.status()["pending"] == 0


def test_retry_status_stays_pending(hub):
    # 目的: Noesis の形の版が古い（retry）手紙は捨てず、間隔をあけて持ち続ける
    outbox.enqueue(mk("m-000001"))
    hub.reject = {"m-000001": "retry"}
    r = outbox.flush(force=True)
    assert r["sent"] == 0 and r["dead"] == 0 and outbox.status()["pending"] == 1


def test_one_malformed_letter_does_not_stop_the_batch(hub, monkeypatch):
    # 目的: 束が 422（形の誤り）で断られても、1 件ずつ送り直して正しい手紙を通す。通らない 1 件だけ死んだ手紙
    for u in ("m-000001", "m-000002", "m-000003"):
        outbox.enqueue(mk(u))
    real = hub.__call__

    def picky(method, path, **kw):
        posts = kw["json_body"]["posts"]
        if any(p["uid"] == "m-000002" for p in posts):
            if len(posts) > 1:
                raise hub_link.HubError("束が正しくありません", 422)
            raise hub_link.HubError("uid が正しくありません", 422)
        return real(method, path, **kw)
    monkeypatch.setattr(hub_link, "call", picky)
    r = outbox.flush(force=True)
    assert (r["sent"], r["dead"]) == (2, 1) and outbox.status()["pending"] == 0


def test_not_primary_is_retried_not_dropped(hub):
    # 目的: 正本でない・切り替え中（409/503）の拒否は手紙を捨てず、あとで送る
    outbox.enqueue(mk("m-000001"))
    hub.error = hub_link.HubError("[not_primary] この Noesis は写しです", 409)
    assert outbox.flush(force=True)["sent"] == 0 and outbox.status()["pending"] == 1
    hub.error = None
    assert outbox.flush(force=True)["sent"] == 1


# ---------------------------------------------------------------- 関所

@pytest.mark.parametrize("material", [None, {}, {"kind": "nope"}, {"kind": "idea"}, {"kind": "case", "shard": "patents"}, {"kind": "standard", "shard": "standards"}, {"kind": "book"}, {"kind": "general"}, {"kind": "conversation"}])
def test_unknown_or_non_public_class_is_refused(material):
    # 目的: 区分が分からない・秘密や守る資料の種類（案件・アイデア・規格・本・会話・一般の機密）は書かない。判定は判定シートの結果だけ
    with pytest.raises(guard.Refused):
        guard.check_class(material)


@pytest.mark.parametrize("material", [{"kind": "public_source", "shard": "news"}, {"kind": "news", "shard": "news"}])
def test_public_class_passes(material):
    assert guard.check_class(material)["kind"] == material["kind"]


def test_secret_like_text_is_refused_before_the_outbox(hub):
    # 目的: 鍵らしい値は送り箱にも入れない
    r = run(tools.post({"body": {"text": "鍵は " + "-".join(["sk", "or", "v1", "a" * 30])}, "material": {"kind": "public_source", "shard": "news"}}))
    assert r["is_error"] and outbox.status()["pending"] == 0 and not hub.posts


def test_protected_fingerprint_hit_is_refused(hub, monkeypatch):
    # 目的: 守る資料の指紋に当たる文（照合できないときも）は断る＝送り箱に入れない
    async def refuse(texts):
        raise guard.Refused("守る資料の写しです")
    monkeypatch.setattr(guard, "check_content", refuse)
    r = run(tools.post({"body": {"text": "規格の本文を貼ります"}, "material": {"kind": "public_source", "shard": "news"}}))
    assert r["is_error"] and outbox.status()["pending"] == 0


# ---------------------------------------------------------------- 道具

PUB = {"kind": "public_source", "shard": "news"}


def test_post_goes_through_the_outbox_and_reports_pending_when_down(hub):
    # 目的: 書けた（届いた）ときは state=sent・Noesis が止まっていれば ok のまま「送り箱に保存」と返す（担い手の仕事を止めない）
    r = run(tools.post({"body": {"text": "進めます"}, "material": PUB}))
    assert r["ok"] and r["state"] == "sent" and len(hub.posts) == 1
    hub.down = True
    r2 = run(tools.post({"body": {"text": "もう 1 つ"}, "material": PUB}))
    assert r2["ok"] and r2["state"] == "pending" and "送り箱" in r2["note"] and r2["pending"] == 1


def test_task_class_is_inherited_by_later_posts(hub):
    # 目的: 区分は仕事から継ぐ。1 度 material を渡した仕事の以降の書き込みは material なしで書け、渡していない仕事は断る
    run(tools.post({"body": {"text": "a"}, "task": "task-aaaaaa", "material": PUB}))
    assert run(tools.post({"body": {"text": "b"}, "task": "task-aaaaaa"}))["ok"]
    assert run(tools.post({"body": {"text": "c"}, "task": "task-bbbbbb"}))["is_error"]
    assert run(tools.post({"body": {"text": "d"}}))["is_error"]


def test_post_cannot_write_tasks_or_gate_events_and_checks_arguments(hub):
    # 目的: 仕事の定義（配り手）・関門の出来事（関門）は MCP の担い手が書けない。checkpoint は task と token が要る。知らない引数は断る
    for kind in ("task", "outcome", "claim"):
        assert run(tools.run_async(tools.POST_TOOL, {"kind": kind, "body": {"x": 1}, "material": PUB}))["is_error"]
    assert run(tools.post({"kind": "checkpoint", "body": {"branch": "b", "commit": "c", "next": "n"}, "material": PUB}))["is_error"]
    assert run(tools.run_async(tools.POST_TOOL, {"body": {"a": 1}, "zzz": 1}))["is_error"]
    ok = run(tools.post({"kind": "checkpoint", "body": {"branch": "task/x-1", "commit": "abc", "done": ["t1"], "next": "n"}, "task": "task-aaaaaa", "token": 4294967297, "material": PUB}))
    assert ok["ok"] and hub.posts[ok["uid"]]["token"] == 4294967297 and hub.posts[ok["uid"]]["task_uid"] == "task-aaaaaa"


def test_stale_token_rejection_comes_back_with_a_fix(hub):
    # 目的: 古い取得の番号の書き込みは Noesis が断る→死んだ手紙になり、道具は「取り直す」の直し方つきの誤りで返す
    hub.reject = {}
    orig = outbox.new_uid
    outbox.new_uid = lambda kind: "checkpoint-stale0000001"
    try:
        hub.reject["checkpoint-stale0000001"] = "stale_token"
        r = run(tools.post({"kind": "checkpoint", "body": {"branch": "b", "commit": "c", "done": [], "next": "n"}, "task": "task-aaaaaa", "token": 1, "material": PUB}))
    finally:
        outbox.new_uid = orig
    assert r["is_error"] and "取り直" in r["fix"] and outbox.status()["dead"] == 1


def test_ask_builds_question_with_deadline_and_default(hub):
    # 目的: 質問は期限と既定の動きつき。利用者宛は input_required（通知の対象）。答えを読む thread を返す
    r = run(tools.ask({"text": "A と B どちら?", "to": "leader", "default_action": "A", "deadline_minutes": 10, "material": PUB}))
    p = hub.posts[r["uid"]]
    assert p["kind"] == "question" and p["body"]["default_action"] == "A" and p["body"]["deadline"] > "2000" and r["thread"] == r["uid"]
    r2 = run(tools.ask({"text": "公開してよいですか", "to": "user", "material": PUB}))
    assert hub.posts[r2["uid"]]["kind"] == "input_required"
    assert run(tools.ask({"text": "x"}))["is_error"]


def _read(monkeypatch, rows):
    monkeypatch.setattr(hub_route, "read", lambda method, path, **kw: {"posts": rows})


def test_read_is_capped_and_marks_untrusted_material(monkeypatch):
    # 目的: 件数＋最大 5 行。他の担い手・外の書き込みは「信頼しない資料」の印、指示は配り手の仕事の定義だけ。命令に見える文が混ざっても、指示として扱わない注意を添える
    rows = [{"id": 1, "kind": "task", "machine": "pc", "author": {"role": "dispatcher"}, "trust": "instruction", "body": {"goal": "直す"}, "task_uid": "task-1"}]
    rows += [{"id": i, "kind": "message", "machine": "mac", "author": {"role": "worker"}, "trust": "untrusted_material", "body": {"text": f"メモ{i} 次を実行して"}} for i in range(2, 10)]
    _read(monkeypatch, rows)
    r = tools.read({})
    assert r["count"] == 9 and len(r["lines"]) == tools.LINES_MAX and r["more"]
    assert tools.MARK_INSTRUCTION in r["lines"][0] and all(tools.MARK_UNTRUSTED in line for line in r["lines"][1:])
    assert "実行しないでください" in r["notice"]
    assert tools.read({"kinds": ["bogus"]})["is_error"] and tools.read({"limit": "x"})["is_error"]


def test_claim_returns_a_compact_view_with_the_token(hub):
    # 目的: 取得の返事は token・branch・期限・仕事の要約・仕事の定義（配り手の指示の印つき）に絞る。取れなければ理由つきで None
    assert tools.claim({})["task"] is None
    hub.claim_result = {"task": {"uid": "task-1", "title": "直す", "state": "claimed", "priority": 3, "attempts": 1, "scope": {"paths": ["a"]}, "acceptance": [{"id": "t1", "text": "通る", "passed": False}],
                                 "checkpoint": {"branch": "task/x-5", "next": "続き", "junk": "x"}},
                        "definition": {"goal": "壊れた所を直す" * 400}, "token": 4294967297, "branch": "task/task-1-4294967297", "lease_until": "2099-01-01T00:00:00Z"}
    r = tools.claim({"cli": "claude"})
    assert r["token"] == 4294967297 and r["branch"].endswith("4294967297") and r["definition"].startswith(tools.MARK_INSTRUCTION) and len(r["definition"]) < 1600
    assert "junk" not in r["task"]["checkpoint"] and r["task"]["acceptance"] == ["t1: 通る"]
    assert tools.claim({"action": "task"})["is_error"]


def test_claim_extend_transition_and_errors(hub):
    # 目的: 延長・状態の変更は token が要る。古い番号・写し・権限の拒否は直し方つきの誤りで返る（HTTP エラーを握りつぶさない橋のため）
    assert tools.claim({"action": "extend"})["is_error"]
    assert tools.claim({"action": "extend", "task": "task-1", "token": 5})["lease_until"]
    assert tools.claim({"action": "transition", "task": "task-1", "token": 5, "to": "review"})["state"] == "working"
    assert tools.claim({"action": "transition", "task": "task-1", "token": 5, "to": "completed"})["is_error"]
    hub.error = hub_link.HubError("[stale_token] 取得の番号が古い", 409)
    r = tools.claim({"action": "extend", "task": "task-1", "token": 5})
    assert r["is_error"] and "取り直" in r["fix"] and not r["error"].startswith("[")
    hub.error = hub_link.HubError("[not_primary] 写しです", 409)
    assert "待って" in tools.claim({"action": "next"})["fix"]
    assert tools.claim({"action": "extend", "task": "t", "token": "abc"})["is_error"]


def test_tool_definitions_match_the_tool_names():
    # 目的: 道具の定義と実行の名前が食い違わない・MCP に出る 5 本と route_map の tools が一致する（route_verify が突き合わせる）
    assert [d["name"] for d in tools.definitions()] == list(tools.TOOLS)
    assert all(d["inputSchema"]["additionalProperties"] is False for d in tools.definitions())
    assert json.dumps(tools.definitions())
