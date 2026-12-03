"""資料の串刺し検索エンジン（knowledge/unified_search・search_index・GET /api/v1/search）。

目的（根拠: 2026-12-02 利用者「資料の串刺し検索エンジンを強化」「揺らぎ・請求項・高速化」。評価は ~/ControlDeck-評価/2026-12-02-串刺し検索エンジンの評価.md）:
- 番号の完全一致（表記ゆれ）が最上位に来ること。
- 守る資料（非公開の特許・規格・confidential）が手元の上位か範囲にあるとき Noesis へ問わないこと／公開だけなら問うこと。
- 種類の偏り（ニュースが件数で上を占める）を防ぐこと。
- 訳が予算内に返らないときは使わず、返った訳は覚えること。
- 古い入口（POST /knowledge/find）が同じ結果を返すこと。
- 表記ゆれ（長音・半角全角・ひらがな）・打ち間違い・請求項ごとの当たり（番号つき）・"句"・-除外。
- cloud（MCP）では守る資料・機密を返さないこと。
"""
from __future__ import annotations

import asyncio
import shutil
import time

import pytest

from app.config import data_dir
from tests.conftest import CSRF_HEADERS


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    from app.knowledge import context, federated, search_index, storage, store, unified_search as U

    shutil.rmtree(data_dir() / "knowledge", ignore_errors=True)
    storage.config_path().unlink(missing_ok=True)
    storage._cache = None
    store._schema_ready.clear()
    search_index._state.update(checked=0.0, path="")
    U._rows_cache.update(at=0.0, rows={}, stamp=None)
    U._names_cache.update(at=0.0, names={}, stamp=None)
    U._embed_cache.clear()
    U._result_cache.clear()
    U._noesis_late.clear()
    U._translations.clear()

    async def no_vector(question):
        return None, ""

    monkeypatch.setattr(context, "query_vector", no_vector)
    monkeypatch.setattr(federated, "enabled", lambda: False)
    yield
    store._schema_ready.clear()


def _run(q, **kw):
    from app.knowledge import unified_search as U

    p = U.Params(q=q, rerank=False, translate=kw.pop("translate", False), noesis=kw.pop("noesis", False), **kw)
    return asyncio.run(U.search(p, use_cache=False))


def _patent(name, number, title, claims=None, sensitivity="public", **extra):
    from app.knowledge import store

    meta = {"category": "patent", "pub_number": number, "title": title, "assignees": ["Acme"], "section": "G",
            "pub_date": "2020-01-02", "claims": claims or [], **extra}
    r = store.add_document(name, [store.NewChunk(title + " の説明。" + number)], title=f"{number} {title}", meta=meta,
                           sensitivity=sensitivity, identifiers=[])
    return f"patents:{r['doc_id']}"


def test_number_variants_rank_first():
    from app.knowledge import store

    store.create_collection("pub", shard="patents", kind="patent", sensitivity="public")
    a = _patent("pub", "JP2026116114A", "半導体装置")
    _patent("pub", "US6285999B1", "ノード順位づけ方法")
    for q in ("JP2026116114A", "JP2026116114", "jp2026-116114 の公報"):
        out = _run(q, types=("patent",))
        assert out["items"][0]["local_ref"] == a, q


def test_folding_and_typos_and_claim_numbers():
    from app.knowledge import search_index as si, store, unified_search as U

    store.create_collection("pub", shard="patents", kind="patent", sensitivity="public")
    a = _patent("pub", "US1A", "サーバー装置", claims=[
        {"n": 1, "independent": True, "text": "ネットワークに接続されるサーバを備える装置"},
        {"n": 2, "independent": False, "text": "前記装置は電源を備える"},
        {"n": 3, "independent": False, "text": "前記電源はバッテリーである"}])
    assert si.fold("サーバー") == si.fold("サーバ") == si.fold("さーばー") and si.fold("ｻｰﾊﾞｰ") == si.fold("サーバ")
    out = _run("サーバ", types=("patent",), fields=("claims",))
    it = out["items"][0]
    assert it["local_ref"] == a and 1 in it["claims_hit"]
    assert _run("バッテリ", types=("patent",), fields=("claims",))["items"][0]["claims_hit"] == [3]
    assert _run("バッテリ", types=("patent",), fields=("claims",), claims="independent")["items"] == []     # 独立請求項だけ
    assert _run("ネットワーク サーバー装置", types=("patent",))["items"][0]["local_ref"] == a
    assert _run("ネットワクー", types=("patent",), fields=("claims",))["items"][0]["local_ref"] == a        # 打ち間違い（trigram の重なり）
    assert _run('"サーバー装置" -バッテリー', types=("patent",))["items"][0]["local_ref"] == a
    assert _run('"サーバー装置" -ネットワーク', types=("patent",), fields=("claims",))["items"] == []        # 除外
    assert U.Params(q="x").fields == ()


def test_protected_docs_are_not_sent_to_noesis(monkeypatch):
    from app.knowledge import federated, store, unified_search as U

    monkeypatch.setattr(federated, "enabled", lambda: True)
    asked = []

    def fake(q, limit=40):
        asked.append(q)
        return []

    store.create_collection("mine", shard="patents", kind="patent", sensitivity="confidential")      # 守る資料（非公開の特許）
    store.create_collection("pub", shard="patents", kind="patent", sensitivity="public")
    _patent("mine", "JP1A", "秘密のインバータ", sensitivity="confidential")
    out = asyncio.run(U.search(U.Params(q="秘密のインバータ", rerank=False, translate=False), noesis_fn=fake, use_cache=False))
    assert asked == [] and any("守る資料" in n for n in out["notes"])
    assert out["items"][0]["protected"] is True                      # 手元の結果には出る
    pub = _patent("pub", "US2A", "冷却ファン")
    out = asyncio.run(U.search(U.Params(q="冷却ファン", rerank=False, translate=False), noesis_fn=fake, use_cache=False))
    assert asked == ["冷却ファン"] and out["items"][0]["local_ref"] == pub
    asked.clear()      # 範囲に守るコレクションを指定したら、結果が公開でも問わない
    asyncio.run(U.search(U.Params(q="冷却ファン", rerank=False, translate=False, collections=("mine",)), noesis_fn=fake, use_cache=False))
    assert asked == []


def test_cloud_consumer_never_gets_protected_or_confidential():
    from app.knowledge import store

    store.create_collection("mine", shard="patents", kind="patent", sensitivity="confidential")
    store.create_collection("pub", shard="patents", kind="patent", sensitivity="public")
    _patent("mine", "JP1A", "共通語 秘密", sensitivity="confidential")
    pub = _patent("pub", "US2A", "共通語 公開")
    refs = [i["local_ref"] for i in _run("共通語", consumer="cloud")["items"]]
    assert refs == [pub]


def test_types_are_balanced_against_news():
    from app.knowledge import store

    store.create_collection("news", shard="news", kind="news", sensitivity="public")
    for i in range(20):
        store.add_document("news", [store.NewChunk(f"電源回路のニュース {i} 電源 電源 電源 電源")], title=f"電源ニュース{i}", url=f"https://n/{i}", ext_id=f"n{i}")
    store.create_collection("pub", shard="patents", kind="patent", sensitivity="public")
    pats = [_patent("pub", f"US3{c}", "電源回路") for c in "ABC"]
    out = _run("電源", per_page=6)
    assert set(pats) <= {i["local_ref"] for i in out["items"][:6]}
    assert sum(1 for i in out["items"][:6] if i["type"] == "news") <= 3        # 1 ページの半分まで（他の種類が足りなければ埋める）
    assert out["facets"]["types"]["news"] == 20 and out["facets"]["types"]["patent"] == 3


def test_slow_translation_is_skipped_then_remembered(monkeypatch):
    from app.knowledge import unified_search as U

    async def slow(q):
        await asyncio.sleep(0.4)
        return "power protection"

    monkeypatch.setattr(U, "translator", slow)
    monkeypatch.setattr(U, "cache_path", None)

    async def go():
        en, state = await U.translate_with_budget("電源保護", 0.05)
        assert (en, state) == ("", "skipped:slow")
        await asyncio.sleep(0.6)                                       # 裏で続けて覚える
        return await U.translate_with_budget("電源保護", 0.05)

    assert asyncio.run(go()) == ("power protection", "cached")
    en, state = asyncio.run(U.translate_with_budget("English only", 0.05))
    assert state == "off"


def test_translation_adds_english_terms(monkeypatch):
    from app.knowledge import store, unified_search as U

    async def fast(q):
        return "lightning protection"

    monkeypatch.setattr(U, "translator", fast)
    store.create_collection("pub", shard="patents", kind="patent", sensitivity="public")
    a = _patent("pub", "US9A", "Lightning protection circuit")
    out = _run("雷保護", types=("patent",), translate=True)
    assert out["query"]["q_en"] == "lightning protection" and out["items"][0]["local_ref"] == a


def test_old_find_entrance_returns_the_engine_result(admin_client):
    from app.knowledge import store

    store.create_collection("pub", shard="patents", kind="patent", sensitivity="public")
    a = _patent("pub", "US5A", "電力変換の装置")
    _patent("pub", "US6A", "別の発明")
    mine = _run("電力変換", types=("patent",))
    old = admin_client.post("/api/v1/knowledge/find", json={"query": "電力変換", "scope": "patents", "include_noesis": False}, headers=CSRF_HEADERS).json()
    assert [r["ref"] for r in old["results"]] == [i["local_ref"] for i in mine["items"]] and old["results"][0]["ref"] == a
    new = admin_client.get("/api/v1/search", params={"q": "電力変換", "types": "patent"}).json()
    assert [i["local_ref"] for i in new["items"]] == [r["ref"] for r in old["results"]]
    assert {"items", "facets", "took_ms", "notes", "timing_ms"} <= set(new) and "_cands" not in new
    assert admin_client.get("/api/v1/search", params={"q": "x", "types": "bogus"}).status_code == 422
    assert admin_client.get("/api/v1/search", params={"q": "x", "fields": "bogus"}).status_code == 422


def test_result_cache_is_dropped_when_data_changes():
    from app.knowledge import store, unified_search as U

    store.create_collection("pub", shard="patents", kind="patent", sensitivity="public")
    _patent("pub", "US7A", "冷却ファン")
    p = lambda: U.Params(q="冷却ファン", rerank=False, translate=False, noesis=False, types=("patent",))
    first = asyncio.run(U.search(p()))
    assert asyncio.run(U.search(p()))["cached"] is True
    time.sleep(0.01)
    _patent("pub", "US8A", "冷却ファンの制御")
    again = asyncio.run(U.search(p()))
    assert not again.get("cached") and again["total"] == first["total"] + 1


def test_find_keeps_one_hop_relations(admin_client):
    """find は上位の文書から書誌の関係（引用する）を 1 段だけ足す（元の search_documents の 1 hop と同じ）。"""
    from app.knowledge import documents, store

    store.create_collection("lit", shard="patents", kind="patent", sensitivity="public")
    a = store.add_document("lit", [store.NewChunk("スイッチング損失を減らす。先行技術: 特許第7123456号")], title="特開2026-116114 インバータ",
                           body="【書誌事項】特開2026-116114\\n先行技術: 特許第7123456号")
    b = store.add_document("lit", [store.NewChunk("ゲート駆動回路")], title="特許第7123456号 電力変換装置", body="【書誌事項】特許第7123456号")
    ra, rb = f"patents:{a['doc_id']}", f"patents:{b['doc_id']}"
    old = documents.search_documents("スイッチング損失", names=["lit"], consumer="human", mode="fulltext")
    new = admin_client.post("/api/v1/knowledge/find", json={"query": "スイッチング損失", "scope": "patents", "include_noesis": False}, headers=CSRF_HEADERS).json()
    assert [(d["ref"], d["relation"]) for d in old] == [(r["ref"], r["relation"]) for r in new["results"]]
    assert (rb, "cites") in [(r["ref"], r["relation"]) for r in new["results"]] and new["results"][0]["ref"] == ra


def test_conversation_notes_are_demoted_and_news_cues_help():
    from app.knowledge import store

    store.create_collection("chat-abc", shard="general", kind="general", sensitivity="confidential")
    store.add_document("chat-abc", [store.NewChunk("リリース 新機能 発表 のメモ")], title="参照文献: リリースの質問")
    store.create_collection("news", shard="news", kind="news", sensitivity="public")
    store.add_document("news", [store.NewChunk("リリース 新機能 発表")], title="新機能のリリース", url="https://n/1", ext_id="n1")
    out = _run("リリース 新機能 発表")
    assert out["items"][0]["type"] == "news"                       # 会話のメモは明示しない限り下がる
    out = _run("参照文献 リリース 新機能 発表")
    assert {i["type"] for i in out["items"]} == {"news", "general"}


def test_index_is_updated_after_intake_write_not_at_search_time(monkeypatch):
    import time as _t

    from app.knowledge import intake, search_index as si, store

    monkeypatch.setattr(si, "DEBOUNCE_S", 0.05)
    store.create_collection("pub", shard="patents", kind="patent", sensitivity="public")
    intake.write(intake.admit("pub", kind="document", sensitivity="public"), [store.NewChunk("冷却ファンの制御方法")], title="冷却ファン", meta={"category": "patent"})
    _t.sleep(0.6)
    assert any("patents:" in r["ref"] for r in si.search("冷却ファン", types=None))
    calls = []
    monkeypatch.setattr(si, "refresh", lambda *a, **k: calls.append(1))
    _run("冷却ファン")                                                 # 検索は印が同じなら更新しない
    _run("冷却ファン 制御")
    assert calls == []


def test_slow_embedding_returns_words_first_then_remembers(monkeypatch):
    from app.knowledge import store, unified_search as U

    store.create_collection("pub", shard="patents", kind="patent", sensitivity="public")
    a = _patent("pub", "US5A", "冷却ファン")
    monkeypatch.setattr(U, "EMBED_WAIT_S", 0.05)

    async def slow_query_vector(question):
        import numpy as np

        await asyncio.sleep(1.5)
        return np.ones(1024, dtype="float32"), "embed-bge-m3"

    from app.knowledge import context

    monkeypatch.setattr(context, "query_vector", slow_query_vector)

    async def go():
        first = await U.search(U.Params(q="冷却ファン", rerank=False, translate=False, noesis=False), use_cache=True)
        await asyncio.sleep(1.8)
        second = await U.search(U.Params(q="冷却ファン", rerank=False, translate=False, noesis=False), use_cache=True)
        return first, second

    first, second = asyncio.run(go())
    assert first["items"][0]["local_ref"] == a and any("間に合わなかった" in n for n in first["notes"])
    assert not any("間に合わなかった" in n for n in second["notes"]) and not second.get("cached")


# ---- 段 1 の改善（2026-12-03。評価は ~/ControlDeck-評価/2026-12-03-検索の改善の段1.md）----

def test_classify_query_kinds():
    """問いの種類: 番号の完全一致があれば id・短い語は short・長い文や語の多い問いは sentence（意味の検索の比と待ちを変える）。"""
    from app.knowledge import unified_search as U

    assert U.classify_query("US6285999B1", has_exact=True) == "id"
    assert U.classify_query("電源回路") == "short"
    assert U.classify_query("スマートフォンの画面ロックを指でなぞって解除する仕組み") == "sentence"
    assert U.classify_query("lightning protection of aircraft electrical systems") == "sentence"
    assert U.classify_query('"電源回路" -ノイズ') == "short"


def test_rerank_head_keeps_each_types_best(monkeypatch):
    """並べ直しの対象に、種類ごとの上位が入る（語の当たる種類が 30 件を埋めても、意味だけで当たった別の種類の本命が落ちない）。"""
    from app.knowledge import unified_search as U

    ordered = [U.Cand(ref=f"news:{i}", type="news") for i in range(40)] + [U.Cand(ref="patents:1", type="patent"), U.Cand(ref="patents:2", type="patent")]
    monkeypatch.setattr(U, "RERANK_PER_TYPE", 0)
    assert "patents:1" not in {c.ref for c in U._rerank_head(ordered)}
    monkeypatch.setattr(U, "RERANK_PER_TYPE", 2)
    head = U._rerank_head(ordered)
    assert {"patents:1", "patents:2"} <= {c.ref for c in head} and len(head) == U.RERANK_POOL and len({c.ref for c in head}) == len(head)


def test_clean_translation_keeps_english_around_japanese_names():
    """訳に日本語の固有名詞が混ざっても、英語の語だけ使う（捨てると英語の資料への橋が無くなる）。日本語だけなら使わない。"""
    from app.knowledge import unified_search as U

    assert U._clean_translation("NVIDIA の Cosmos 3 VLM local deployment") == "NVIDIA Cosmos 3 VLM local deployment"
    assert U._clean_translation("<think>x</think>\nnode ranking method") == "node ranking method"
    assert U._clean_translation("日本語だけ") == ""


def test_recency_lifts_new_news_only_for_time_cues(monkeypatch):
    from datetime import date, timedelta

    from app.knowledge import unified_search as U

    monkeypatch.setattr(U, "RECENCY_BOOST", 1.0)
    new = U.Cand(ref="news:1", type="news", row={"date": date.today().isoformat()})
    old = U.Cand(ref="news:2", type="news", row={"date": (date.today() - timedelta(days=400)).isoformat()})
    pat = U.Cand(ref="patents:1", type="patent", row={"date": date.today().isoformat()})
    now = time.time()
    assert U._recency(new, "最新のリリース", now) > 1.9 and U._recency(old, "最新のリリース", now) < 1.01
    assert U._recency(new, "電源回路", now) == 1.0           # 時事の語が無い問いは変えない
    assert U._recency(pat, "最新のリリース", now) == 1.0     # ニュース・物・出来事だけ


def test_weak_lexical_match_waits_longer_for_the_embedding(monkeypatch):
    """語がほとんど当たらない問い（言い換え）は意味が頼り。意味が少し遅れても待つ（既定の待ちなら語だけで先に返す）。"""
    import numpy as np

    from app.knowledge import context, store, unified_search as U

    store.create_collection("pub", shard="patents", kind="patent", sensitivity="public")
    _patent("pub", "US5A", "冷却ファン")
    monkeypatch.setattr(U, "EMBED_WAIT_S", 0.05)

    async def slowish(question):
        await asyncio.sleep(0.4)
        return np.ones(1024, dtype="float32"), "embed-bge-m3"

    monkeypatch.setattr(context, "query_vector", slowish)

    def run():
        return asyncio.run(U.search(U.Params(q="空気を送って熱を逃がす装置の仕組みについて", rerank=False, translate=False, noesis=False), use_cache=False))

    monkeypatch.setattr(U, "EMBED_WAIT_WEAK_S", None)
    assert any("間に合わなかった" in n for n in run()["notes"])
    monkeypatch.setattr(U, "EMBED_WAIT_WEAK_S", 1.5)
    assert not any("間に合わなかった" in n for n in run()["notes"])
