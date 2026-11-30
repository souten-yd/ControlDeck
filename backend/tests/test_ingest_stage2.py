"""取り込みの統廃合 段 2: 後の段は入口が付けた方針を「読むだけ」・段の版の記録と、版が変わった段以降だけの作り直し。

根拠: 2026-11-30 利用者の依頼（棚卸し 6.1 の「後段が ai_use を自分で見て飛ばす 5 か所」を方針の参照に統一・10.2/D11 の段の版）。
目的は 4 つ。
1. 後の段（作り直し・要旨・分析・API）が `ai_use == "prohibited"` を自分で判定せず、intake.effective_policy を読むこと（コードの検査）。
   方針の無い古い文書・列と食い違う方針は今までと同じ結果（列の値）になること（読み替えは 1 か所）。
2. 方針を読む形にした後も、prohibited の文書・守る資料が埋め込み・外部 LLM に使う道・要旨・分析へ流れないこと。
3. 文書ごとに parser・splitter・埋め込みモデル・方針の版と各段の完了印が付き、DB の追加は冪等で既存を壊さないこと。
4. rebuild --changed-only が版の変わった段以降だけを選ぶこと（既定の plan は変わらない・記録の無い文書は対象外）。
"""
from __future__ import annotations

import asyncio
import re
import shutil
from pathlib import Path

import numpy as np
import pytest

from app.config import data_dir


@pytest.fixture(autouse=True)
def fresh():
    from app.knowledge import storage, store

    shutil.rmtree(data_dir() / "knowledge", ignore_errors=True)
    storage.config_path().unlink(missing_ok=True)
    storage._cache = None
    store._schema_ready.clear()
    yield
    store._schema_ready.clear()


def _fake_embed(monkeypatch, model="m1"):
    from app.knowledge import ingest
    from app.workflows import rag

    async def fake(chunks, collection):
        for c in chunks:
            c.vector = np.ones(4, dtype=np.float32)
        return model, True

    async def batched(texts, cfg, api_key):
        return [np.ones(4, dtype=np.float32) for _ in texts]

    monkeypatch.setattr(ingest, "_embed", fake)
    monkeypatch.setattr(rag, "_embed_batched", batched)
    monkeypatch.setattr(rag, "_managed_embed_defaults", lambda: {"embed_model": model})


def _ingest(collection, text, **kw):
    from app.knowledge import ingest

    return asyncio.run(ingest.ingest_text(collection, text, title=kw.pop("title", "t"), **kw))


def _strip_policy(ref: str) -> None:
    """古い文書（方針が無い）を作る。"""
    import json

    from app.knowledge import documents, store

    shard, doc_id = documents.parse_ref(ref)
    conn = store.connect(shard)
    try:
        meta = json.loads(conn.execute("SELECT meta FROM documents WHERE id=?", (doc_id,)).fetchone()[0])
        meta.pop("policy", None)
        conn.execute("UPDATE documents SET meta=? WHERE id=?", (json.dumps(meta), doc_id))
        conn.commit()
    finally:
        conn.close()


def test_later_stages_read_the_policy_and_never_judge_ai_use_themselves():
    """目的: 後の段が `["ai_use"] == "prohibited"` を自分で判定するコードを書き戻さない（コードの検査）。読むのは intake.effective_policy だけ。"""
    app_dir = Path(__file__).resolve().parents[1] / "app"
    pattern = re.compile(r"(?<!\))\[\s*[\"']ai_use[\"']\s*\]\s*[!=]=\s*[\"']prohibited[\"']")
    allowed = {"knowledge/intake.py", "knowledge/protection.py", "knowledge/store.py", "knowledge/standards_license.py"}
    found = []
    for path in app_dir.rglob("*.py"):
        rel = path.relative_to(app_dir).as_posix()
        if rel in allowed or not rel.startswith(("knowledge/", "workflows/", "news/", "patents/", "web_collector/")):
            continue
        text = path.read_text(encoding="utf-8")
        found += [(rel, text[: m.start()].count("\n") + 1) for m in pattern.finditer(text)]
    assert found == [], found


def test_effective_policy_reads_the_policy_and_legacy_gives_the_same_answer_as_the_column():
    """目的: 方針があればそれ、無い・列と食い違う・壊れているときは列の値（今までと同じ結果）になる。読み替えは intake.effective_policy の 1 か所。"""
    from app.knowledge import intake

    pol = {"v": 1, "kind": "document", "shard": "general", "sensitivity": "confidential", "ai_use": "prohibited",
           "protected": True, "store_fulltext": True}
    assert intake.effective_policy({"ai_use": "prohibited", "sensitivity": "confidential", "meta": {"policy": pol}})["v"] == 1
    # meta が JSON 文字列のまま（rebuild の行）でも読める
    assert intake.effective_policy({"ai_use": "prohibited", "sensitivity": "confidential",
                                    "meta": '{"policy": {"v": 1, "protected": true, "sensitivity": "confidential", '
                                            '"ai_use": "prohibited"}}'})["v"] == 1
    # 方針が「allowed」と言っていても列が prohibited なら列が勝つ（古い方針を信じない）
    stale = {**pol, "ai_use": "allowed"}
    got = intake.effective_policy({"ai_use": "prohibited", "sensitivity": "confidential", "meta": {"policy": stale}})
    assert got["legacy"] and got["ai_use"] == "prohibited" and got["protected"] is True
    # 方針なし・壊れた meta
    for doc in ({"ai_use": "local_only"}, {"ai_use": "local_only", "meta": "{broken"}, {"ai_use": "local_only", "meta": {}}):
        assert intake.effective_policy(doc)["ai_use"] == "local_only"
    assert intake.effective_policy({})["ai_use"] == "allowed"
    # 規格・特許の分野は、方針が無くても今までどおり守る
    assert intake.effective_policy({"shard": "standards", "sensitivity": "public", "ai_use": "allowed"})["protected"] is True
    assert intake.effective_policy({"shard": "general", "sensitivity": "public", "ai_use": "allowed"})["protected"] is False


def test_prohibited_docs_do_not_flow_to_analysis_essence_or_embedding_with_or_without_policy(monkeypatch):
    """目的: 方針を読む形にした後も、prohibited の文書は要旨・分析・埋め込みへ流れない。方針の有る文書・無い古い文書・方針が
    allowed に書き換えられた文書のどれでも同じ（列と食い違えば列＝安全側）。"""
    import json

    from app.knowledge import analysis, documents, essence, ingest, store

    _fake_embed(monkeypatch)
    store.create_collection("lit")
    embedded = []
    orig = ingest._embed

    async def spy(chunks, collection):
        embedded.append(len(chunks))
        return await orig(chunks, collection)

    monkeypatch.setattr(ingest, "_embed", spy)
    refs = []
    for i, mode in enumerate(("policy", "legacy", "tampered")):
        res = _ingest("lit", f"禁止の資料 {i}。", ai_use="prohibited", ext_id=f"p{i}", title=f"p{i}")
        ref = f"general:{res['doc_id']}"
        refs.append(ref)
        if mode == "legacy":
            _strip_policy(ref)
        if mode == "tampered":
            conn = store.connect("general")
            try:
                meta = json.loads(conn.execute("SELECT meta FROM documents WHERE id=?", (res["doc_id"],)).fetchone()[0])
                meta["policy"].update(ai_use="allowed", protected=False)
                conn.execute("UPDATE documents SET meta=? WHERE id=?", (json.dumps(meta), res["doc_id"]))
                conn.commit()
            finally:
                conn.close()
    assert embedded == []     # 禁止の資料は埋め込みへ送らない
    from app.patents import service as ps

    async def target():
        return object()

    monkeypatch.setattr(ps, "resolve_local_target", target)
    job = type("J", (), {"id": "j", "set_progress": lambda *a, **k: None})()
    for ref in refs:
        assert documents.get_document(ref)["ai_use"] == "prohibited"
        with pytest.raises(store.KnowledgeError):
            essence.start(ref)
        with pytest.raises(analysis.AnalysisUnavailable):
            asyncio.run(analysis.run(job, ref, "summary"))


def test_rebuild_plan_skips_prohibited_docs_for_embedding(monkeypatch):
    """目的: 作り直しの計画（既定も --changed-only も）が prohibited の文書を埋め込みへ回さない。"""
    from app.knowledge import rebuild, stages, store

    _fake_embed(monkeypatch, "old-model")
    store.create_collection("lit")
    _ingest("lit", "禁止の資料。", ai_use="prohibited", ext_id="p")
    _ingest("lit", "許す資料。", ext_id="a")
    _fake_embed(monkeypatch, "new-model")     # 今のモデルが変わった
    assert rebuild.plan()["reembed"] == ["general:2"]
    assert rebuild.plan_changed()["reembed"] == ["general:2"]
    assert stages.get("general", 1)["embed_model"] == ""


def test_versions_are_recorded_per_document_and_the_db_addition_is_idempotent(monkeypatch):
    """目的: 文書ごとに parser・splitter（と大きさ）・埋め込みモデル・方針の版と各段の完了印が残る。表は追加だけで、既に開いた
    DB・既存の文書を壊さず、何度開いても同じ。"""
    from app.knowledge import intake, stages, store

    _fake_embed(monkeypatch)
    store.create_collection("lit")
    res = _ingest("lit", "本文です。", ext_id="a")
    rec = stages.get("general", res["doc_id"])
    assert (rec["parser"], rec["parser_ver"], rec["splitter"], rec["splitter_ver"]) == ("text", 1, "paragraph", 1)
    assert rec["splitter_params"] == {"size": 1200}
    assert rec["embed_model"] == "m1" and rec["policy_ver"] == intake.POLICY_VERSION
    assert (rec["parse_done"], rec["split_done"], rec["embed_done"], rec["index_done"]) == (1, 1, 1, 1)
    res2 = _ingest("lit", "禁止。", ai_use="prohibited", ext_id="b")
    rec2 = stages.get("general", res2["doc_id"])
    assert rec2["embed_done"] == 0 and rec2["embed_model"] == "" and rec2["index_done"] == 1
    conn = store.connect("general")
    conn.execute("DROP TABLE doc_stages")
    conn.commit()
    conn.close()
    for _ in range(2):
        store._schema_ready.clear()
        conn = store.connect("general")
        try:
            assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 2
            assert conn.execute("SELECT COUNT(*) FROM doc_stages").fetchone()[0] == 0
        finally:
            conn.close()
    assert stages.get("general", res["doc_id"]) is None      # 記録の無い古い文書は None（版は分からない）
    res3 = _ingest("lit", "本文です。変更あり。", ext_id="a")
    assert stages.get("general", res3["doc_id"]) is not None
    conn = store.connect("general")
    try:
        assert conn.execute("SELECT COUNT(*) FROM doc_stages WHERE doc_id NOT IN (SELECT id FROM documents)").fetchone()[0] == 0
    finally:
        conn.close()


def test_rebuild_changed_only_selects_only_the_stages_that_changed(monkeypatch):
    """目的: 版が変わった段以降だけを選ぶ。読みの版→manual（原本 PDF が無い）、埋め込みのモデル→埋め込みだけ、変化なし・記録なしは対象外。
    既定の plan() は版を見ない（今までの振る舞い）。"""
    from app.knowledge import rebuild, stages, store

    _fake_embed(monkeypatch, "m1")
    store.create_collection("lit")
    _ingest("lit", "A の本文。", ext_id="a")
    assert rebuild.plan_changed() == {"reingest_pdf": [], "reembed": [], "manual": []}
    _fake_embed(monkeypatch, "m2")
    got = rebuild.plan_changed()
    assert got["reembed"] == ["general:1"] and got["manual"] == [] and got["reingest_pdf"] == []
    monkeypatch.setitem(stages.PARSER_VER, "text", 2)
    got = rebuild.plan_changed()
    assert got["manual"] == ["general:1"] and got["reembed"] == []
    conn = store.connect("general")
    conn.execute("DELETE FROM doc_stages")
    conn.commit()
    conn.close()
    assert rebuild.plan_changed() == {"reingest_pdf": [], "reembed": [], "manual": []}
    assert rebuild.plan()["reembed"] == ["general:1"]


def test_rebuild_apply_changed_only_reembeds_only_changed_docs(monkeypatch):
    """目的: --changed-only の apply が、版の変わった文書の埋め込みだけを作り直す。"""
    from app.knowledge import rebuild, store

    _fake_embed(monkeypatch, "m1")
    store.create_collection("lit")
    _ingest("lit", "A の本文。", ext_id="a")
    _fake_embed(monkeypatch, "m2")
    out = asyncio.run(rebuild.apply(describe_figures=False, changed_only=True))
    assert out["reembedded"] == 1 and out["errors"] == [] and out["manual"] == []
    conn = store.connect("general")
    try:
        assert {r[0] for r in conn.execute("SELECT model FROM vectors")} == {"m2"}
    finally:
        conn.close()


def test_standards_stay_protected_after_reading_the_policy():
    """目的: 方針を読む形にした後も、規格の分野の文書は ai_use が allowed でも守る資料で、方針が無い古い文書でも同じ。"""
    from app.knowledge import intake, protection

    doc = {"shard": "standards", "sensitivity": "confidential", "ai_use": "allowed"}
    assert intake.effective_policy(doc)["protected"] is True
    assert protection.is_protected_doc(doc) is True
    doc2 = {**doc, "meta": {"policy": {"v": 1, "protected": False, "sensitivity": "confidential", "ai_use": "allowed"}}}
    assert protection.is_protected_doc(doc2) is True
