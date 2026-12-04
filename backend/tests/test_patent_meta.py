"""特許の検討項目の取り出し（knowledge/patent_meta）: 会社・氏名・題名・課題・解決手段・効果・請求項・CPC の大分類・要約を documents.meta へ付ける。

目的:
- 公報ページの構造から取れる項目は page として約束の形（doc-schema 2026-12-02）で付くこと。請求項は独立と従属（depends_on）に分かれ、
  「claims 1 to 3」「請求項１」の引用が読めること。大分類 section は CPC の先頭。JP の要約の【課題】【解決手段】は LLM なしで page として取ること。
- 課題・解決手段・効果・要約は LLM（試験では差し替え）で付き、_from が llm になること。page・manual の項目は上書きされないこと。
- 既に取り込まれた文書（gpatents の本文・PDF の本文）にも後から付けられ、冪等（2 回目は LLM を呼ばない）で、force で作り直せること。
- LLM が使えないときはページの項目だけ付いて pending のまま、落ちないこと。AI 利用が禁止の文書は LLM に渡さないこと。
- 詳細の API の応答に meta が含まれること。
評価: 固定の見本と偽の LLM だけ（外へは通信しない）。実モデルでの項目別の埋まり率は ~/ControlDeck-評価/2026-12-02-特許の検討項目の取り出し.md。
根拠: 利用者の依頼（2026-12-02）「会社、氏名、題名、解決したい課題、請求項や解決方法などの特許検討に有用な情報を分類して抽出しているか」「要約をつけてほしい」。
対象: file:backend/app/knowledge/patent_meta.py, file:backend/app/knowledge/store.py, file:backend/app/knowledge/sources.py, file:backend/app/knowledge/router.py
"""
from __future__ import annotations

import asyncio
import json
import shutil

import pytest

from app.config import data_dir
from app.knowledge import patent_meta as pm
from app.web_collector import patent_pages as pp
from tests.test_patent_pages import HTML


@pytest.fixture(autouse=True)
def fresh():
    from app.knowledge import storage, store

    shutil.rmtree(data_dir() / "knowledge", ignore_errors=True)
    storage.config_path().unlink(missing_ok=True)
    storage._cache = None
    store._schema_ready.clear()
    yield
    store._schema_ready.clear()


REPLY = json.dumps({"problem": "ウィジェットを試験できない。", "solution": "枠と蓋を備える。", "effects": "試験が容易になる。",
                    "summary": "ウィジェットの発明。枠と蓋を備える。", "title_ja": "試験用ウィジェット"}, ensure_ascii=False)


class Llm:
    def __init__(self, reply=REPLY):
        self.calls, self.reply = [], reply

    async def __call__(self, messages):
        self.calls.append(messages)
        return self.reply


def _store_page():
    from app.knowledge import store

    d = pp.parse(HTML, "https://patents.google.com/patent/US9999999B2/en")
    store.create_collection("patent-sources", shard="patents", kind="patent")
    got = store.add_document("patent-sources", [store.NewChunk("x")], title="US9999999B2 Widget", ext_id="gpat:US9999999B2",
                             body=pp.to_markdown(d), meta={"biblio": {"applicants": ["Widget Inc"], "cpc": ["G06F16/951"]}})
    return f"patents:{got['doc_id']}", d


def test_depends_on_and_claims_split():
    assert pm.depends_on("The device of claim 1, wherein", 2) == [1]
    assert pm.depends_on("The device of any one of claims 1 to 3", 5) == [1, 2, 3]
    assert pm.depends_on("請求項１に記載の装置", 2) == [1]
    assert pm.depends_on("A method comprising claim 9", 3) == []        # 自分より後ろは引用ではない
    claims, indep = pm.split_claims([{"no": 1, "text": "1. A widget comprising a frame.", "dependent": False},
                                     {"no": 2, "text": "2. The widget of claim 1.", "dependent": True},
                                     {"no": 3, "text": "3. A system using the widget of claim 1.", "dependent": False}])
    assert indep == [1] and claims[1]["depends_on"] == [1] and claims[2]["independent"] is False and claims[0]["text"].startswith("A widget")


def test_section_and_jp_abstract():
    assert pm.section_of(["G06F16/951"], []) == "G" and pm.section_of([], ["H02M 7/48"]) == "H" and pm.section_of(["Y10T1/1"], []) == ""
    got = pm.jp_abstract_sections("【課題】損失を減らす。 【解決手段】素子を並べる。第二の文。 【選択図】図１")
    assert got == {"problem": "損失を減らす。", "solution": "素子を並べる。第二の文。"}


def test_from_page_follows_the_schema():
    meta = pm.from_page(pp.parse(HTML, "u"))
    assert meta["category"] == "patent" and meta["pub_number"] == "US9999999B2" and meta["section"] == "G"
    assert meta["assignees"] == ["Widget Inc"] and meta["inventors"] == ["Alice Smith", "Bob Lee"] and meta["cpc"] == ["G06F16/951"]
    assert meta["independent_claims"] == [1] and meta["claims"][1]["depends_on"] == [1]
    assert meta["pub_date"] == "2013-05-06" and meta["country"] == "US" and meta["family"] == ["US8888888B1"]
    assert len(meta["cited_by"]) == 100 and meta["cited_by_count"] == 100            # 上位だけ・件数は別に残す
    assert meta["_from"]["title"] == "page" and "problem" not in meta and meta["extract"]["llm"] == "pending"


def test_enrich_fills_llm_fields_and_keeps_page_and_manual():
    d = pp.parse(HTML, "u")
    meta = pm.from_page(d)
    meta["problem"], meta["_from"]["problem"] = "ページの課題。", "page"
    meta["effects"], meta["_from"]["effects"] = "人の直した効果。", "manual"
    llm = Llm()
    patch = asyncio.run(pm.enrich(meta, pp.to_markdown(d), llm, model="m"))
    assert "problem" not in patch and "effects" not in patch and patch["solution"] == "枠と蓋を備える。"
    assert patch["_from"]["solution"] == "llm" and patch["_from"]["problem"] == "page" and patch["summary_model"] == "m"
    assert patch["title_ja"] == "試験用ウィジェット" and patch["extract"]["llm"] == "done"
    user = llm.calls[0][1]["content"]
    assert "solution" in user and "problem:" not in user and "A widget comprising" in user         # 独立請求項を渡す・page の項目は聞かない
    with pytest.raises(ValueError):
        asyncio.run(pm.enrich(meta, "x", Llm("JSON ではない"), model="m"))


def test_parse_llm_tolerates_fences_and_think():
    assert pm.parse_llm('<think>x</think>```json\n{"summary": " a  b ", "problem": 3}\n```') == {"summary": "a b"}
    assert pm.parse_llm("なし") == {}


def test_merge_never_overwrites_manual():
    merged = pm.merge({"summary": "手", "_from": {"summary": "manual"}, "biblio": {"x": 1}}, {"summary": "機械", "_from": {"summary": "llm"}, "problem": "p"})
    assert merged["summary"] == "手" and merged["_from"]["summary"] == "manual" and merged["biblio"] == {"x": 1} and merged["problem"] == "p"


def test_process_is_idempotent_and_force_redoes():
    from app.knowledge import documents

    ref, _ = _store_page()
    llm = Llm()
    assert asyncio.run(pm.process(ref, complete=llm, model="m")) == "done"
    meta = documents.get_document(ref)["meta"]
    assert meta["category"] == "patent" and meta["biblio"]["applicants"] == ["Widget Inc"]          # 既存の biblio は残る
    assert meta["assignees"] == ["Widget Inc"] and meta["independent_claims"] == [1] and meta["summary"].startswith("ウィジェット")
    assert asyncio.run(pm.process(ref, complete=llm, model="m")) == "skipped" and len(llm.calls) == 1
    assert asyncio.run(pm.process(ref, complete=llm, model="m", force=True)) == "done" and len(llm.calls) == 2
    assert pm.plan() == {"total": 1, "page": 0, "llm": 0, "done": 1}


def test_without_llm_page_fields_only_then_llm_later():
    from app.knowledge import documents

    ref, _ = _store_page()
    assert asyncio.run(pm.process(ref, complete=None)) == "page"
    meta = documents.get_document(ref)["meta"]
    assert meta["extract"]["llm"] == "pending" and "summary" not in meta and meta["pub_number"] == "US9999999B2"
    assert pm.plan()["llm"] == 1
    assert asyncio.run(pm.process(ref, complete=Llm(), model="m")) == "done"


def test_prohibited_documents_never_reach_the_llm():
    from app.knowledge import documents, store

    store.create_collection("std", shard="patents", kind="patent")
    got = store.add_document("std", [store.NewChunk("x")], title="US1B1 t", body="# US1B1 t\n", ai_use="prohibited")
    llm = Llm()
    assert asyncio.run(pm.process(f"patents:{got['doc_id']}", complete=llm)) == "prohibited" and not llm.calls
    assert documents.get_document(f"patents:{got['doc_id']}")["meta"]["extract"]["llm"] == "skipped"


def test_pdf_patent_claims_by_rule():
    body = "【書誌事項】\n【特許請求の範囲】\n【請求項１】\nＡを備える装置。\n【請求項２】\n請求項１に記載の装置であって、Ｂを備える。\n【発明の詳細な説明】\n"
    claims, indep = pm.split_claims(pm.claims_from_text(body))
    assert [c["n"] for c in claims] == [1, 2] and indep == [1] and claims[1]["depends_on"] == [1]
    en = "Title\nWhat is claimed is:\n1. A thing comprising x.\n2. The thing of claim 1.\n"
    assert [c["n"] for c in pm.split_claims(pm.claims_from_text(en))[0]] == [1, 2]


class _Job:
    status = "running"

    def __init__(self):
        self.progress = []

    def set_progress(self, *a, **k):
        self.progress.append(a)


def test_run_job_without_local_model_reports_and_does_not_fail(monkeypatch):
    from app.knowledge import analysis

    ref, _ = _store_page()

    async def unavailable(job=None):
        raise analysis.AnalysisUnavailable("使えない")

    monkeypatch.setattr(pm, "local_completer", unavailable)
    job = _Job()
    out = asyncio.run(pm.run_job(job))
    assert out["llm_available"] is False and out["page"] == 1 and out["failed"] == 0 and job.progress


def test_run_job_with_model_and_detail_api_has_meta(admin_client, monkeypatch):
    ref, _ = _store_page()

    async def fake(job=None):
        return Llm(), "m"

    monkeypatch.setattr(pm, "local_completer", fake)
    out = asyncio.run(pm.run_job(_Job()))
    assert out["done"] == 1 and out["llm_available"] is True
    r = admin_client.get(f"/api/v1/knowledge/documents/{ref}")
    assert r.status_code == 200 and r.json()["meta"]["summary"] and r.json()["meta"]["_from"]["summary"] == "llm"
    plan = admin_client.get("/api/v1/knowledge/patent-fields")
    assert plan.status_code == 200 and plan.json()["done"] == 1


def test_cloud_is_used_only_for_documents_cloud_may_read():
    from app.knowledge import documents, store

    ref, _ = _store_page()                           # patent-sources は既定で機密 → クラウドへは出ない
    local, cloud = Llm(), Llm('{"summary": "クラウド", "problem": "p", "solution": "s", "effects": "e"}')
    assert asyncio.run(pm.process(ref, complete=local, model="L", cloud=cloud, cloud_model="C")) == "done"
    assert len(local.calls) == 1 and not cloud.calls
    store.create_collection("pub-patents", shard="patents", kind="patent", sensitivity="public")
    d = pp.parse(HTML, "u")
    got = store.add_document("pub-patents", [store.NewChunk("x")], title="US9999999B2 Widget", ext_id="gpat:US9999999B2",
                             body=pp.to_markdown(d), meta={"biblio": {}})
    ref2 = f"patents:{got['doc_id']}"
    assert asyncio.run(pm.process(ref2, complete=local, model="L", cloud=cloud, cloud_model="C")) == "done"
    assert len(cloud.calls) == 1 and len(local.calls) == 1
    assert documents.get_document(ref2)["meta"]["summary_model"] == "C"


def test_cloud_failure_falls_back_to_local():
    from app.knowledge import documents, store

    store.create_collection("pub-patents", shard="patents", kind="patent", sensitivity="public")
    d = pp.parse(HTML, "u")
    got = store.add_document("pub-patents", [store.NewChunk("x")], title="US9999999B2 Widget", ext_id="gpat:US9999999B2",
                             body=pp.to_markdown(d), meta={"biblio": {}})
    ref = f"patents:{got['doc_id']}"

    async def refused(messages):
        raise RuntimeError("403 守るデータの本文を含む")

    assert asyncio.run(pm.process(ref, complete=Llm(), model="L", cloud=refused, cloud_model="C")) == "done"
    assert documents.get_document(ref)["meta"]["summary_model"] == "L"
