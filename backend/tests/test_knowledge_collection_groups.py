"""Knowledge の置き場所（コレクション）の一覧を、利用者に分かるカテゴリのまとまりで返すこと（knowledge/collection_groups.py・GET /knowledge/collections）。

目的:
- 内部の名前（books・patent-sources・chat-<会話ID> …）を、本・特許・規格・調査・Deep Research・自分で作った置き場・会話・その他のカテゴリと表示名へ振り分ける。
  名前の規則 → meta（kind・分野）の順で決め、分からないものは「その他」。会話の置き場は会話の題名で出し、会話が消えていれば「消えた会話（日付）」で置き場は残す。
- API の既存の項目（collection・documents・chunks …）は消さず、category・category_label・label を足すだけ。データは動かさない・消さない。
評価: 純粋な分類は表で確かめ、API は隔離した data に作り物の置き場と会話を作って確かめる。LLM・埋め込みは呼ばない。
対象: feature:knowledge, api:GET /api/v1/knowledge/collections, file:backend/app/knowledge/collection_groups.py
根拠: 2026-12-05 利用者「books・chat-… と内部の名前のまま並び何が何だか分からない。特許は特許でまとめて、調査・Deep Research・規格とカテゴリごとに。会話は『会話』という文言で残して」。
"""
from __future__ import annotations

import shutil

import pytest

from app.config import data_dir
from app.knowledge import collection_groups as cg
from app.knowledge import store
from tests.conftest import CSRF_HEADERS


@pytest.mark.parametrize("name,kind,shard,cat,label", [
    ("books", "book", "general", "book", "本"),
    ("standards", "standard", "standards", "standard", "規格"),
    ("patent-sources", "patent", "patents", "patent", "特許（公開データ）"),
    ("patent-literature", "patent", "patents", "patent", "特許（文献）"),
    ("rdh-fa", "generic", "patents", "patent", "特許（fa）"),
    ("my-law", "law", "general", "patent", "審査基準・法令（my-law）"),
    ("research", "general", "general", "research", "調査の結果（AI の答え）"),
    ("research-sources", "general", "general", "research", "調査の根拠（Web ページ）"),
    ("news", "news", "news", "research", "ニュース"),
    ("papers", "general", "general", "research", "論文（公開データ）"),
    ("deep-research-x", "general", "general", "deep_research", "deep-research-x"),
    ("notes", "general", "general", "own", "notes"),
    ("old-rag", "legacy", "general", "own", "old-rag"),
    ("mystery", "weird", "general", "other", "mystery"),
    ("mystery2", "general", "elsewhere", "other", "mystery2"),
])
def test_classify_each_kind_and_unknown_goes_to_other(name, kind, shard, cat, label):
    assert cg.classify(name, kind, shard) == (cat, label)


def test_conversation_by_name_or_kind_and_every_category_has_a_heading():
    assert cg.classify("chat-abc", "general", "general")[0] == "conversation"
    assert cg.classify("x", "conversation", "general")[0] == "conversation"
    assert {c for c, _ in cg.CATEGORIES} >= {"book", "patent", "standard", "research", "deep_research", "own", "conversation", "other"}


def test_annotate_uses_the_conversation_title_or_marks_a_gone_conversation():
    items = [{"collection": "chat-aaa", "kind": "conversation", "shard": "general", "updated": 1796285434.0},
             {"collection": "chat-bbb", "kind": "conversation", "shard": "general", "updated": 1796285434.0},
             {"collection": "chat-ccc", "kind": "conversation", "shard": "general"},
             {"collection": "books", "kind": "book", "shard": "general", "documents": 3}]
    out = cg.annotate(items, {"aaa": "特許の相談"})
    assert out[0]["label"] == "特許の相談" and out[0]["conversation_gone"] is False and out[0]["conversation_id"] == "aaa"
    assert out[1]["label"] == "消えた会話（2026-12-03）" and out[1]["conversation_gone"] is True
    assert out[2]["label"] == "消えた会話"          # 日付が分からないときは日付なし
    assert out[3]["category"] == "book" and out[3]["category_label"] == "本" and out[3]["documents"] == 3   # 既存の項目は残る
    assert out[0]["category_label"] == "会話"


@pytest.fixture
def fresh():
    shutil.rmtree(data_dir() / "knowledge", ignore_errors=True)
    store._schema_ready.clear()
    yield
    store._schema_ready.clear()


def test_api_returns_category_and_label_and_keeps_existing_fields(admin_client, fresh):
    conv = admin_client.post("/api/v1/chat/conversations", headers=CSRF_HEADERS).json()["id"]
    admin_client.patch(f"/api/v1/chat/conversations/{conv}", json={"title": "作り物の会話"}, headers=CSRF_HEADERS)
    store.create_collection(f"chat-{conv}", kind="conversation")
    store.create_collection("chat-0000000000000000", kind="conversation")     # 会話の DB に無い = 消えた会話
    store.create_collection("books", kind="book")
    store.create_collection("mine")
    rows = {r["collection"]: r for r in admin_client.get("/api/v1/knowledge/collections").json()}
    for r in rows.values():
        assert {"documents", "chunks", "strategy", "kind", "shard", "category", "category_label", "label"} <= set(r)
    assert rows["books"]["category"] == "book" and rows["books"]["label"] == "本"
    assert rows["mine"]["category"] == "own"
    mine = rows[f"chat-{conv}"]
    assert mine["category"] == "conversation" and mine["conversation_gone"] is False and mine["label"] == "作り物の会話"
    assert rows["chat-0000000000000000"]["conversation_gone"] is True
    assert rows["chat-0000000000000000"]["label"].startswith("消えた会話")
    assert "0000000000000000" not in rows["chat-0000000000000000"]["label"]       # 内部の ID を見出しに出さない
