"""./deck.sh knowledge search — 手元の Knowledge（と連携した Noesis）を串刺し検索の同じ関数で引く CLI。

  ./deck.sh knowledge search "<問い>" [--field 欄] [--collection 名] [--limit N] [--consumer cloud|local|human] [--json]

画面（GET /api/v1/search）・MCP（knowledge_search）・Deep Research と同じ ``unified_search.search`` を直接呼ぶ（HTTP は経ない・新しいルートは作らない）。
結果は 1 行 1 件: 題 | 出典 | 場所 | 抜粋。守りは ``--consumer`` で決まる。既定の cloud は MCP と同じ（機密・AI 利用の許されない資料・守る資料を出さない）。
利用者本人が端末で見るときだけ ``--consumer human``（全部見える）。--field は欄（number・title・abstract・claims・problem・solution・effects・body・scope）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

from app.knowledge import search_index, store, unified_search

CONSUMERS = ("cloud", "local", "human")


def _one_line(text: str, width: int) -> str:
    return " ".join(str(text or "").split())[:width]


def format_line(item: dict) -> str:
    """結果 1 件を 1 行にする（題・出典・場所・抜粋）。"""
    origin = item.get("origin") or {}
    where_from = "・".join(x for x in ("手元" if origin.get("local") else "", "Noesis" if origin.get("noesis") else "") if x)
    source = " ".join(x for x in (item.get("type"), where_from, item.get("collection") or origin.get("acquired_from") or "") if x)
    loc = item.get("locator") or {}
    place = item.get("local_ref") or item.get("noesis_ref") or (item.get("open") or {}).get("ref") or ""
    if loc.get("page"):
        place += f" p.{loc['page']}"
    return " | ".join((_one_line(item.get("title"), 80), _one_line(source, 60), _one_line(place, 60), _one_line(item.get("excerpt"), 120)))


def run(query: str, *, field: str = "", collections: tuple[str, ...] = (), limit: int = 10, consumer: str = "cloud") -> dict:
    """検索の本体（試験もこれを呼ぶ）。戻りは unified_search.search の結果。"""
    fields = tuple(f.strip() for f in field.split(",") if f.strip())
    bad = [f for f in fields if f not in search_index.FIELDS]
    if bad:
        raise unified_search.SearchError(f"--field に未知の欄があります: {bad}。{list(search_index.FIELDS)} から選びます")
    if consumer not in CONSUMERS:
        raise unified_search.SearchError(f"--consumer は {list(CONSUMERS)}")
    params = unified_search.Params(q=query, fields=fields, collections=tuple(collections), per_page=max(1, min(limit, 50)),
                                   consumer=consumer, rerank=False)
    return asyncio.run(unified_search.search(params))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="./deck.sh knowledge search", description="手元の Knowledge を串刺し検索する（1 行 1 件）")
    parser.add_argument("query")
    parser.add_argument("--field", default="", help="欄の指定（カンマ区切り）")
    parser.add_argument("--collection", action="append", default=[], help="資料集の名前（複数可）")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--consumer", default="cloud", choices=CONSUMERS)
    parser.add_argument("--json", action="store_true", help="結果の全体を JSON で出す")
    args = parser.parse_args(argv)
    try:
        out = run(args.query, field=args.field, collections=tuple(args.collection), limit=args.limit, consumer=args.consumer)
    except (unified_search.SearchError, store.KnowledgeError) as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 1
    items = out.get("items", [])
    if args.json:
        print(json.dumps({k: v for k, v in out.items() if not k.startswith("_")}, ensure_ascii=False, indent=1, default=str))
    else:
        for it in items:
            print(format_line(it))
        print(f"# {out.get('total', len(items))} 件中 {len(items)} 件", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
