"""./deck.sh simbench list|show <id>|judge <id> <出力の JSON>|push [--dry-run]（Noesis の engineering へ送る）"""
from __future__ import annotations

import argparse
import json
import sys

from app.news import hub_link

from . import bench_push, catalog, judge as judge_mod
from .noesis_push import PushError, push as push_docs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="deck.sh simbench")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list", help="一覧")
    p.add_argument("--domain")
    p.add_argument("--concept")
    p.add_argument("--status")
    p = sub.add_parser("show", help="1 問を JSON で表示")
    p.add_argument("id")
    p = sub.add_parser("judge", help="出力の JSON と比べて合否を返す（不合格は終了コード 1）")
    p.add_argument("id")
    p.add_argument("output", help="出力の JSON ファイル（量の名前 → 値）。- で標準入力")
    p = sub.add_parser("push", help="ベンチマークを Noesis（分野 engineering・種類 benchmark）へ送り、概念へ結ぶ。何度送っても同じ")
    p.add_argument("--dry-run", action="store_true", help="通信せず、送る件数と形の検査だけ")
    p.add_argument("--no-link", action="store_true", help="概念への結びを作らない")
    p.add_argument("--no-lookup", action="store_true", help="概念の辞書の照会をしない（名前だけで結ぶ）")
    p.add_argument("--domain", choices=["fluid", "em", "motor"])
    p.add_argument("--id", help="1 問だけ")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "list":
            for b in catalog.search(a.domain, a.concept, a.status):
                print(f"{b.id:34} {b.domain:6} {b.status:9} {b.cost:7} {b.title}")
            return 0
        if a.cmd == "show":
            print(json.dumps(catalog.get(a.id).model_dump(mode="json"), ensure_ascii=False, indent=2))
            return 0
        if a.cmd == "push":
            report = push_docs(bench_push.documents(a.domain, a.id), dry_run=a.dry_run, link=not a.no_link, lookup=not a.no_lookup)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 1 if (report.get("documents") or {}).get("failed") or (report.get("concepts") or {}).get("rejected") else 0
        raw = sys.stdin.read() if a.output == "-" else open(a.output, encoding="utf-8").read()
        result = judge_mod.judge(a.id, json.loads(raw))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if result["overall"] == "fail" else 0
    except (KeyError, ValueError, OSError, PushError, hub_link.HubError) as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
