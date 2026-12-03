"""本（購入した PDF・EPUB）の入口（利用者 2026-12-04「DRM フリーの買った本の PDF を、規格などと同じ統一の抽出機能で図書として保存したい。
データは調査・検索に再利用したい」）。

- 本は資料集「books」（分野 general・種類 book）に入れる。作る道はここだけ（standards.ensure_collection と同じ形）。
- 読み取りは新しい系統を作らない: reader/register.ingest_file（種類 book → 入口の方針 intake.admit(kind="book") と profile book）を通る。
  方針は常に機密・ai_use=local_only（クラウドの LLM・クラウド向けの検索へは渡らない。守りは protection.py が文書の方針を読むだけ）。
- 画面・API からの取り込みは router の POST /knowledge/books/pdf-jobs（既存の pdf-jobs と同じ Job・塊ごとの再開）。
"""
from __future__ import annotations

from app.knowledge import intake, store

COLLECTION = "books"


def ensure_collection() -> store.CollectionRef:
    ref = store.find_collection(COLLECTION)
    if ref is None:
        from app.workflows import rag

        ref = intake.create_collection(COLLECTION, policy_kind="book", shard="general", kind="book",
                                       config=dict(rag.DEFAULT_CONFIG), description="本（購入した PDF・EPUB。手元の LLM だけで使う）")
    elif ref.kind != "book":
        raise store.KnowledgeError(f"資料集 {COLLECTION} は本の資料集ではありません（種類: {ref.kind}）")
    return ref
