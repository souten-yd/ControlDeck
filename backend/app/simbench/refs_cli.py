"""./deck.sh simrefs list|push [--dry-run]（参照の実装の索引を Noesis の software・種類 code_ref へ送る）"""
from __future__ import annotations

import argparse
import json
import sys

from app.news import hub_link

from . import refs
from .noesis_push import PushError, push as push_docs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="deck.sh simrefs")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list", help="選んだ箇所の一覧（repo・区分・ファイル）")
    p.add_argument("--repo")
    p = sub.add_parser("push", help="索引を Noesis へ送り、概念へ結ぶ。何度送っても同じ。写しは読むだけ（実行しない）")
    p.add_argument("--dry-run", action="store_true", help="通信せず、送る件数と形の検査だけ")
    p.add_argument("--no-link", action="store_true", help="概念への結びを作らない")
    p.add_argument("--no-lookup", action="store_true", help="概念の辞書の照会をしない（名前だけで結ぶ）")
    p.add_argument("--repo", help="1 つの repo だけ（owner/repo）")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "list":
            table, manifest = refs.load_table(), refs.load_manifest()
            for repo, _spec, it in refs.items(table):
                if a.repo and repo != a.repo:
                    continue
                print(f"{manifest[repo]['copy_class']:9} {repo:34} {refs.ident_of(repo, it).split(':', 2)[2]}")
            return 0
        report = push_docs(refs.documents(a.repo), dry_run=a.dry_run, link=not a.no_link, lookup=not a.no_lookup)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1 if (report.get("documents") or {}).get("failed") or (report.get("concepts") or {}).get("rejected") else 0
    except (KeyError, ValueError, OSError, PushError, hub_link.HubError) as exc:
        print(f"エラー: {getattr(exc, 'message', None) or exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
