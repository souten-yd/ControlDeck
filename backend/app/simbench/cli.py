"""./deck.sh simbench list|show <id>|judge <id> <出力の JSON>"""
from __future__ import annotations

import argparse
import json
import sys

from . import catalog, judge as judge_mod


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
    a = ap.parse_args(argv)
    try:
        if a.cmd == "list":
            for b in catalog.search(a.domain, a.concept, a.status):
                print(f"{b.id:34} {b.domain:6} {b.status:9} {b.cost:7} {b.title}")
            return 0
        if a.cmd == "show":
            print(json.dumps(catalog.get(a.id).model_dump(mode="json"), ensure_ascii=False, indent=2))
            return 0
        raw = sys.stdin.read() if a.output == "-" else open(a.output, encoding="utf-8").read()
        result = judge_mod.judge(a.id, json.loads(raw))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if result["overall"] == "fail" else 0
    except (KeyError, ValueError, OSError) as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
