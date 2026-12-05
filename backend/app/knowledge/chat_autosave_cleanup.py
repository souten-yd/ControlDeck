"""会話コレクション（chat-<会話ID>）に溜まった「自動登録」の文書を数えて、ごみ箱へ移す（2026-12-05 利用者の依頼）。

以前は会話の答え・検索の抜粋・Deep のレポートが自動で会話コレクションへ入っていた（今は入れない）。
添付ファイル（ファイル名が source）は残し、**自動の物だけ**を選ぶ。選び方は source の書式（chat_persist が付けていた形）:
  ``deep: …`` / ``web検索: …`` / ``academic検索: …`` / ``research検索: …`` / ``web回答: …`` / ``research回答: …`` / ``参照文献: …``
移す先は既存のごみ箱（knowledge/trash.py・30 日で消える）。既定は dry-run（数と一覧だけ・何も書かない）。

  ./deck.sh knowledge-chat-autosave            # dry-run（数と種類別）
  ./deck.sh knowledge-chat-autosave --list     # 文書の一覧も出す
  ./deck.sh knowledge-chat-autosave --apply    # ごみ箱へ移す（利用者の確認のあとだけ）
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter

from app.knowledge import store, trash

# 種類名 → source の正規表現。chat_persist が付けていた書式だけ（添付のファイル名とは混ざらない）
AUTO_KINDS: dict[str, re.Pattern[str]] = {
    "deep レポート": re.compile(r"^deep: "),
    "検索の抜粋": re.compile(r"^(web|academic|deep|research)検索: "),
    "答え": re.compile(r"^(web|academic|deep|research)回答: "),
    "参照文献": re.compile(r"^参照文献: "),
}


def classify_source(source: str) -> str | None:
    """自動登録の source なら種類名、そうでなければ None（添付など）。"""
    text = str(source or "")
    for kind, pattern in AUTO_KINDS.items():
        if pattern.match(text):
            return kind
    return None


def scan() -> dict:
    """読み取りだけ。返り: {conversations, documents, by_kind, kept_attachments, items:[{ref, collection, source, kind}]}。"""
    items: list[dict] = []
    colls_with_auto: set[str] = set()
    kept = 0
    chat_colls = [c for c in store.list_collections() if c["kind"] == "conversation" or c["collection"].startswith("chat-")]
    for c in chat_colls:
        for d in store.list_documents(c["collection"]):
            kind = classify_source(d.get("source") or "")
            if kind is None:
                kept += 1
                continue
            colls_with_auto.add(c["collection"])
            items.append({"ref": f"{c['shard']}:{d['id']}", "collection": c["collection"],
                          "source": d.get("source"), "kind": kind})
    return {"conversation_collections": len(chat_colls), "conversations": len(colls_with_auto), "documents": len(items),
            "by_kind": dict(Counter(i["kind"] for i in items)), "kept_attachments": kept, "items": items}


def move_to_trash(*, apply: bool = False) -> dict:
    """自動の物だけをごみ箱へ移す。apply=False（既定）は何も書かず scan の結果を返す。"""
    found = scan()
    if not apply:
        return {**found, "applied": False}
    refs = [i["ref"] for i in found["items"]]
    trashed = 0
    for start in range(0, len(refs), trash.MAX_REFS):
        trashed += len(trash.trash(refs[start:start + trash.MAX_REFS])["trashed"])
    return {**found, "applied": True, "trashed": trashed}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="ごみ箱へ移す（既定は dry-run）")
    ap.add_argument("--list", action="store_true", help="文書の一覧も出す")
    args = ap.parse_args(argv)
    result = move_to_trash(apply=args.apply)
    if not args.list:
        result = {**result, "items": f"{len(result['items'])} 件（--list で一覧）"}
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
