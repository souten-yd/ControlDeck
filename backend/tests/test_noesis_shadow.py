"""目的: 影の読み（app/knowledge/noesis_shadow.py・計画 N7 の土台）の試験。Noesis は模擬。
根拠: 2026-11-30 利用者の依頼（Noesis からも引いて結果を比べる・既定は切・答えには使わず一致率・遅さ・欠けを記録するだけ・守る資料の検索では呼ばない・新しい外への道を作らない）。
守ること: 既定は切で Noesis へ問い合わせない／守る資料の検索（範囲が不明・守るコレクション・守る文書を含む結果）では呼ばない／失敗しても本流（検索結果）に響かない／記録に問いの文を残さない。
"""
from __future__ import annotations

import asyncio

import pytest

from app.knowledge import context, noesis_migrate, noesis_shadow as ns
from app.news import hub_link, settings as news_settings


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setattr(ns, "_log_path", lambda: tmp_path / "shadow.jsonl")
    state = {"on": False, "ready": True}
    monkeypatch.setattr(ns, "enabled", lambda: state["on"] and state["ready"])
    return state


def test_default_is_off_in_settings():
    assert news_settings.normalize({})["hub"]["features"]["shadow_read"] is False
    assert news_settings.normalize({"hub": {"features": {"shadow_read": True}}})["hub"]["features"]["shadow_read"] is True


def test_compare_overlap_top1_and_missing():
    r = ns.compare(["a", "b", "c", "d", "e", "f"], ["b", "a", "x", "c"])
    assert r["overlap5"] == 0.6 and r["top1_same"] is False and r["missing"] == 3 and r["n_cd"] == 6
    assert ns.compare([], ["a"])["overlap10"] is None


def test_eligibility_never_includes_protected_searches(monkeypatch):
    """守る資料の検索では呼ばない: 範囲が不明（names なし）で保護除外も無い・守るコレクション・守る文書を含む結果。"""
    monkeypatch.setattr(ns.protection, "protected_collections", lambda names: [n for n in names if n == "secret"])
    pub = {"ref": "general:1", "ai_use": "allowed", "sensitivity": "public", "collection": "pub"}
    assert ns.eligible(None, [pub], False) is False
    assert ns.eligible(["pub"], [pub], False) is True
    assert ns.eligible(["pub", "secret"], [pub], False) is False
    assert ns.eligible(None, [pub], True) is True
    assert ns.eligible(None, [{**pub, "ai_use": "local_only"}], True) is False
    assert ns.eligible(None, [{"ref": "standards:3", "ai_use": "allowed", "sensitivity": "public"}], True) is False


def test_observe_records_without_question_text_and_swallows_errors(monkeypatch):
    monkeypatch.setattr(ns, "idents_of", lambda refs: ["controldeck:pub/a", "controldeck:pub/b"])
    monkeypatch.setattr(hub_link, "call", lambda *a, **k: {"hits": [{"doc": {"ident": "controldeck:pub/b"}}, {"doc": {"ident": "controldeck:pub/a"}}]})
    e = ns.observe("秘密っぽい問いの文", ["general:1", "general:2"], 12.0)
    assert e["overlap10"] == 1.0 and e["top1_same"] is False and e["error"] == ""

    def boom(*a, **k):
        raise hub_link.HubError("届きません", 0)
    monkeypatch.setattr(hub_link, "call", boom)
    assert ns.observe("問い", ["general:1"], 1.0)["error"] == "届きません"
    raw = ns._log_path().read_text(encoding="utf-8")
    assert "秘密っぽい" not in raw and "問い" not in raw
    s = ns.summary()
    assert s["runs"] == 2 and s["errors"] == 1 and s["overlap10"] == 1.0


def test_schedule_is_off_by_default_and_does_not_block_search(_env, monkeypatch):
    calls = []
    monkeypatch.setattr(ns, "observe", lambda *a: calls.append(a))
    ranked = [{"ref": "general:1", "ai_use": "allowed", "sensitivity": "public", "collection": "pub"}]

    async def go():
        assert ns.schedule("q", ranked, names=["pub"], exclude_protected=False, cd_ms=1.0) is False      # 既定は切
        _env["on"] = True
        assert ns.schedule("q", ranked, names=None, exclude_protected=False, cd_ms=1.0) is False         # 範囲が不明
        assert ns.schedule("q", ranked, names=["pub"], exclude_protected=False, cd_ms=1.0) is True
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert len(calls) == 1 and calls[0][1] == ["general:1"]


def test_ident_lookup_matches_migration_ident(tmp_path, monkeypatch):
    """検索の結果（general:ID）から引いた識別子が、移行が付けた識別子と同じ（比べる前提）。"""
    import sqlite3
    from app.knowledge import store
    db = tmp_path / "general.sqlite3"
    c = sqlite3.connect(db)
    c.executescript(store.SCHEMA)
    c.execute("INSERT INTO collections(name, created, updated) VALUES('pub', 0, 0)")
    c.execute("INSERT INTO documents(collection_id, ext_id, created, updated) VALUES(1, 'x y', 0, 0)")
    c.commit(); c.close()
    monkeypatch.setattr(store, "shard_path", lambda shard: db)
    assert ns.idents_of(["general:1", "patents:5", "general:99"]) == [noesis_migrate.ident_of("pub", "x y", 1)]


def test_eval_questions_are_deterministic_and_single_line():
    """検索の評価（noesis_shadow_eval）の問いは、同じ種なら同じ。文の問いは 1 行の中から（改行をまたがない）。根拠: 実データで改行をまたぐ問いが Noesis の空白の畳みで当たらず、差が測れなかった（2026-11-30）。"""
    from app.knowledge import noesis_shadow_eval as ev

    def item(n):
        text = f"題{n}\nこれは文書{n}の本文であり、十分に長い一行がここに入っています。{'あいう' * 8}\nURL: http://x/{n}"
        return noesis_migrate.Item(f"controldeck:p/{n}", n, {"title": f"タイトル{n}", "chunks": [{"text": text, "locator": {}}]}, "", "", 0, "none")
    items = [item(n) for n in range(10)]
    a, b = ev.make_questions(items, 5, 1), ev.make_questions(items, 5, 1)
    assert a == b and {q["type"] for q in a} >= {"title", "sentence"}
    assert all("\n" not in q["q"] for q in a)
