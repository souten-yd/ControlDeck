"""守るデータ（自分のアイデア・案件・規格）をローカル LLM だけに限る守り（knowledge/protection.py）。

目的:
- allowed_for / 横断検索: 規格・patents の分野の非公開の文書は、会話に結び付けた（bound）例外でもクラウドへ返さない。
  公開・一般の bound は今までどおり。
- G1: 守るコレクションを使う LLM の呼び出し（HyDE・グラフ構築・ワークフローの LLM ノードとエージェント・Deep Research の
  RAG 源）は、接続先がローカルでなければ LLM を呼ぶ前に断る。ローカルなら通る。守らないコレクションは今までどおり。
- G2: 会話で守るデータがモデルへ渡ったら、会話に秘密の印が自動で付き（監査つき）、次の送信でクラウドのモデルを選んでも
  ローカルへ替わる。守らない結果では付かない。
- G6: 機密の要求（confidential）は、外部 URL の直叩きも拒否する。
- G8: 守るデータを含むコレクションは、API・CLI のどちらでも書き出せない。
- G5: 案件の課題などの欄の 25 文字の連続一致で、検索語を外へ送る前に止める。

根拠: 2026-11-29 利用者「新しいアイデアは絶対に外に出してはいけない。…AI アシスタントがロックされた時はローカル LLM 以外は
使えない。規格データも外に出してはいけない」。docs/ISSUES.md の G1〜G8。
"""
from __future__ import annotations

import asyncio
import json
import shutil

import pytest

from app.config import data_dir
from tests.conftest import CSRF_HEADERS

LOCAL = ("http://127.0.0.1:18080/v1", "local-llm")
EXTERNAL = ("https://api.example.invalid/v1", "gpt-x")


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    from app.knowledge import protection, storage, store

    shutil.rmtree(data_dir() / "knowledge", ignore_errors=True)
    storage.config_path().unlink(missing_ok=True)
    storage._cache = None
    store._schema_ready.clear()
    # 接続先がローカルかは URL で決める（実機の GGUF の登録に依らない）
    monkeypatch.setattr(protection, "is_local_endpoint", lambda base_url, model: base_url.startswith("http://127.0.0.1:18080"))
    yield
    store._schema_ready.clear()


def _collections():
    """守る 2 つ（patents・standards）と守らない 1 つ（general）。"""
    from app.knowledge import store

    store.create_collection("idea-lit", shard="patents", kind="patent")
    store.create_collection("std", shard="standards", kind="standard")
    store.create_collection("gen")
    for name in ("idea-lit", "std", "gen"):
        store.add_document(name, [store.NewChunk("インバータの静電気放電試験")], title=f"{name} 文書",
                           body="インバータの静電気放電試験")


def test_allowed_for_never_gives_protected_docs_to_cloud_even_when_bound():
    from app.knowledge import documents

    std = {"ref": "standards:1", "collection": "std", "sensitivity": "public", "ai_use": "allowed"}
    idea = {"ref": "patents:1", "collection": "mine", "sensitivity": "confidential", "ai_use": "allowed"}
    pub_patent = {"ref": "patents:2", "collection": "pub", "sensitivity": "public", "ai_use": "allowed"}
    general_conf = {"ref": "general:1", "collection": "chat-1", "sensitivity": "confidential", "ai_use": "allowed"}
    general_pub = {"ref": "general:2", "collection": "web", "sensitivity": "public", "ai_use": "allowed"}
    for doc in (std, idea):
        assert documents.allowed_for(doc, "cloud", bound=[doc["collection"]]) is False
        assert documents.allowed_for(doc, "local", bound=[doc["collection"]]) is True
    assert documents.allowed_for(pub_patent, "cloud") is True
    assert documents.allowed_for(general_pub, "cloud") is True
    assert documents.allowed_for(general_conf, "cloud") is False
    assert documents.allowed_for(general_conf, "cloud", bound=["chat-1"]) is True    # 従来の例外は守らないデータだけに残る


def test_cross_search_for_cloud_drops_protected_docs_in_bound_collections():
    from app.knowledge import store

    _collections()
    hits = store.search_all("インバータ", consumer="cloud", bound=["idea-lit", "std", "gen"], mode="fulltext")
    assert {h["collection"] for h in hits} <= {"gen"}
    local = store.search_all("インバータ", consumer="local", bound=["idea-lit", "std", "gen"], mode="fulltext")
    assert {h["collection"] for h in local} == {"idea-lit", "std", "gen"}


def test_protected_collection_definition():
    from app.knowledge import protection

    _collections()
    assert protection.is_protected_collection("idea-lit") and protection.is_protected_collection("std")
    assert not protection.is_protected_collection("gen") and not protection.is_protected_collection("nope")
    with pytest.raises(protection.ProtectedLocalOnly, match="ローカル LLM だけ"):
        protection.require_local_for(["gen", "std"], *EXTERNAL)
    protection.require_local_for(["gen", "std"], *LOCAL)
    protection.require_local_for(["gen"], *EXTERNAL)


def test_hyde_and_graph_refuse_before_calling_the_llm(monkeypatch):
    from app.workflows import rag, rag_graph

    _collections()

    async def boom(*a, **k):
        raise AssertionError("LLM を呼んだ")

    monkeypatch.setattr(rag, "_llm_complete", boom)
    monkeypatch.setattr(rag_graph, "_extract", boom)
    for name in ("idea-lit", "std"):
        with pytest.raises(rag.RagError, match="ローカル LLM だけ"):
            asyncio.run(rag.search_enhanced(name, "インバータ", 3, hyde=True, llm_base_url=EXTERNAL[0], llm_model=EXTERNAL[1]))
        with pytest.raises(rag.RagError, match="ローカル LLM だけ"):
            asyncio.run(rag.search_enhanced(name, "インバータ", 3, multi_query=2, llm_base_url="cloud:x", llm_model="cloud:m"))
        with pytest.raises(rag.RagError, match="ローカル LLM だけ"):
            asyncio.run(rag_graph.build_graph(name, EXTERNAL[0], EXTERNAL[1], ""))
    # ローカルなら断らない（LLM まで進む）。守らないコレクションは外部でも今までどおり
    with pytest.raises(AssertionError):
        asyncio.run(rag.search_enhanced("std", "インバータ", 3, hyde=True, llm_base_url=LOCAL[0], llm_model=LOCAL[1]))
    with pytest.raises(AssertionError):
        asyncio.run(rag.search_enhanced("gen", "インバータ", 3, hyde=True, llm_base_url=EXTERNAL[0], llm_model=EXTERNAL[1]))


def test_workflow_llm_node_and_agent_are_local_only_after_reading_protected_collection(monkeypatch):
    from app.models_mgmt import runtime_provider
    from app.workflows import nodes

    _collections()
    monkeypatch.setattr(runtime_provider, "resolve_target", lambda b, m: (b, m))

    async def fake_search(**k):
        return {"matches": [], "context": "規格の本文", "count": 1}

    monkeypatch.setattr("app.workflows.rag.search", lambda **k: fake_search(**k))
    out = asyncio.run(nodes.node_rag_query({"collection": "std", "question": "試験"}, {}))
    assert out["protected"] is True
    plain = asyncio.run(nodes.node_rag_query({"collection": "gen", "question": "試験"}, {}))
    assert "protected" not in plain
    ctx = {"n1": {"status": "SUCCEEDED", "output": out}}
    assert nodes.ctx_protected(ctx) and not nodes.ctx_protected({"n1": {"output": plain}})
    assert nodes.ctx_protected({"__vars__": {"v": out}})
    with pytest.raises(nodes.NodeError, match="ローカル LLM だけ"):
        asyncio.run(nodes.node_llm({"base_url": EXTERNAL[0], "model": EXTERNAL[1], "prompt": "{{n1.context}}"}, ctx))
    # エージェントの rag_query ツール: 外部の LLM には守るコレクションを引かせない
    refused = asyncio.run(nodes._agent_call_tool("rag_query", {"collection": "std", "question": "試験"},
                                                 {"__llm_endpoint__": EXTERNAL}))
    assert "ローカル LLM だけ" in refused
    allowed = asyncio.run(nodes._agent_call_tool("rag_query", {"collection": "std", "question": "試験"},
                                                 {"__llm_endpoint__": LOCAL}))
    assert "規格の本文" in allowed


def test_deep_research_rag_source_requires_local_llm_and_runs_without_external_sources(monkeypatch):
    from fastapi import HTTPException

    from app.security import offline
    from app.workflows import chat_router

    _collections()
    seen = []

    async def impl(body, progress=None):
        seen.append(offline.in_confidential_scope())
        return {"report": "x"}

    monkeypatch.setattr(chat_router, "_deep_search_impl", impl)

    def body(collection, endpoint):
        return chat_router.SearchBody(query="q", mode="deep", rag_collection=collection, base_url=endpoint[0], model=endpoint[1])

    with pytest.raises(HTTPException) as exc:
        asyncio.run(chat_router._deep_search(body("std", EXTERNAL)))
    assert exc.value.status_code == 409 and "ローカル LLM だけ" in exc.value.detail and seen == []
    asyncio.run(chat_router._deep_search(body("std", LOCAL)))
    asyncio.run(chat_router._deep_search(body("gen", EXTERNAL)))
    assert seen == [True, False]      # 守るときだけ外部の情報源を止めるスコープの中


def test_confidential_request_refuses_external_url_direct():
    from app.models_mgmt.runtime_provider import LlmRuntimeProvider, RuntimeChatRequest, RuntimeProviderError

    class P(LlmRuntimeProvider):
        async def _complete_impl(self, request): ...
        async def _stream_impl(self, request, cancel_event): ...

    request = RuntimeChatRequest(base_url=EXTERNAL[0], model="gpt-x", messages=[], confidential=True)
    with pytest.raises(RuntimeProviderError, match="この PC"):
        asyncio.run(P()._prepare(request))


def test_bulk_export_refuses_collections_with_protected_docs_api_and_cli(admin_client, tmp_path):
    from app.knowledge import bulk, bulk_cli, store

    store.create_collection("mine", shard="patents", kind="patent")
    store.add_document("mine", [store.NewChunk("未公開")], title="私の案", body="未公開", sensitivity="confidential")
    store.create_collection("pubpat", shard="patents", kind="patent")
    store.add_document("pubpat", [store.NewChunk("公開")], title="公報", body="公開", sensitivity="public")
    r = admin_client.get("/api/v1/knowledge/collections/mine/export?format=ndjson")
    assert r.status_code == 422 and "書き出しができません" in r.json()["detail"]
    with pytest.raises(bulk.BulkError, match="書き出しができません"):
        bulk_cli.export_file("mine", tmp_path / "o.ndjson")
    assert not (tmp_path / "o.ndjson").exists() and not (tmp_path / "o.ndjson.part").exists()
    assert admin_client.get("/api/v1/knowledge/collections/pubpat/export?format=ndjson").status_code == 200


def test_survey_source_covers_problem_solution_effect_embodiment_notes_title_and_idea():
    from app.patents import egress
    from app.patents import store as pstore

    sentence = "インバータの冷却風路を二重化して故障時にも運転を継続する構造"
    for field in ("problem", "solution", "effect", "embodiment", "notes"):
        case = pstore.create_case(f"案件{field}", data={field: sentence})
        blocked = egress.inspect(f"検索 {sentence} 先行技術", pstore.get_case(case["id"]))
        assert blocked is not None, field
        assert egress.inspect("インバータ 冷却 風路", pstore.get_case(case["id"])) is None
    case = pstore.create_case("非常に固有の名称を持つ電力変換装置の二重冷却風路構造について")
    assert egress.inspect("非常に固有の名称を持つ電力変換装置の二重冷却風路構造について", pstore.get_case(case["id"])) is not None


# ---- G2: 会話の自動の秘密 ----

def _chat_provider(monkeypatch, cp, requests, tool_first=True):
    from app.models_mgmt.runtime_provider import RuntimeChunk
    from app.workflows import chat_tools, rag

    class Provider:
        tools_verified = True

        async def stream_chat(self, request, request_id=None):
            requests.append(request)
            if tool_first and len(requests) == 1:
                yield RuntimeChunk("tool_call", tool_calls=[{"id": "c1", "name": chat_tools.SEARCH_KNOWLEDGE,
                                                             "arguments": json.dumps({"query": "インバータ"})}])
            else:
                yield RuntimeChunk("content", content="答え")

        async def cancel(self, request_id):
            return False

    async def fake_ctx(base_url, model):
        return 32768

    async def no_vector(question):
        return None, ""

    monkeypatch.setattr("app.models_mgmt.runtime_provider.provider_for_base_url", lambda base: Provider())
    monkeypatch.setattr(cp, "_context_max", fake_ctx)
    monkeypatch.setattr(rag, "collection_exists", lambda name: False)
    monkeypatch.setattr("app.knowledge.context.query_vector", no_vector)
    monkeypatch.setattr("app.knowledge.context.is_local_model", lambda b, m: b.startswith("http://127.0.0.1:18080"))


def _run(cp, conv, msg):
    from app.jobs import service as jobs

    async def scenario():
        job = jobs.create("chat.completion", "t", lambda j: cp._run_chat_job(
            j, msg, conv, [{"role": "user", "content": "インバータは？"}],
            {"base_url": LOCAL[0], "model": LOCAL[1], "thinking": "off", "max_output_tokens": 128, "mode": "chat"}))
        for _ in range(300):
            await asyncio.sleep(0.02)
            if job.status not in ("queued", "running"):
                break
        return job

    return asyncio.run(scenario())


def _setup_conv(conv, msg):
    from app.database import SessionLocal
    from app.models import ChatMessage, Conversation

    with SessionLocal() as db:
        db.add(Conversation(id=conv, owner_user_id=None))
        db.flush()
        db.add(ChatMessage(id=msg, conversation_id=conv, role="assistant", status="generating"))
        db.commit()


def _confidential(conv) -> bool:
    from app.database import SessionLocal
    from app.models import Conversation

    with SessionLocal() as db:
        return db.get(Conversation, conv).confidential_at is not None


@pytest.mark.parametrize("collection,expected", [("std", True), ("idea-lit", True), ("gen", False)])
def test_chat_conversation_locks_automatically_after_reading_protected_knowledge(client, monkeypatch, collection, expected):
    import app.workflows.chat_persist as cp
    from app.knowledge import store

    store.create_collection("std", shard="standards", kind="standard")
    store.create_collection("idea-lit", shard="patents", kind="patent")
    store.create_collection("gen")
    for name in ("std", "idea-lit", "gen"):
        if name != collection:
            continue
        store.add_document(name, [store.NewChunk("インバータの試験")], title="資料", body="インバータの試験")
    conv, msg = f"pr-cv-{collection}", f"pr-am-{collection}"
    _setup_conv(conv, msg)
    requests: list = []
    _chat_provider(monkeypatch, cp, requests)
    job = _run(cp, conv, msg)
    assert job.status == "succeeded", job.error
    assert _confidential(conv) is expected
    notices = [e for e in job.events if "ローカル LLM だけになりました" in json.dumps(e, ensure_ascii=False)]
    assert bool(notices) is expected
    if expected:
        from app.audit import service as audit  # noqa: F401  監査の action 名を固定する
        from app.database import SessionLocal
        from app.models import AuditLog

        with SessionLocal() as db:
            actions = {row.action for row in db.query(AuditLog).all()}
        assert "conversation.auto_confidential" in actions


def test_auto_lock_is_one_way_and_not_applied_twice(admin_client):
    """自動の印は既存の秘密の印（confidential_at・解除不可）。付いた会話の次の送信は既存の仕組み
    （chat_persist._start_send → offline.local_target・test_offline_research.py）でローカルへ替わる。"""
    from app.workflows import chat_persist as cp

    conv = admin_client.post("/api/v1/chat/conversations", headers=CSRF_HEADERS).json()["id"]
    assert cp._auto_confidential(conv, None) is True and cp._auto_confidential(conv, None) is False
    assert _confidential(conv)
    assert admin_client.post(f"/api/v1/chat/conversations/{conv}/confidential", headers=CSRF_HEADERS,
                             json={"confidential": False}).status_code == 409
