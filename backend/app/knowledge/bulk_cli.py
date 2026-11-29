"""./deck.sh knowledge-import / knowledge-export — ナレッジの一括取り込み・書き出し。

  import COLLECTION PATH [--format ndjson|csv] [--apply]  既定は計画の表示だけ（書き込まない）
  export  COLLECTION PATH [--format ndjson|csv] [--force] 1 文書ずつファイルへ書く（既存は --force で上書き）

計画は ``bulk.import_file(dry_run=True)`` の結果を使い、行数・取り込み・重複（合計と
``duplicates_by`` の識別子／本文の内訳）・壊れた行の数と、壊れた行の最初の 5 件（行番号と理由）を
JSON で出す。保存・読み出し・機密区分の判定は ``bulk`` と
``store`` の既存の処理を使い回し、新しい仕組みは作らない。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from app.knowledge import bulk, store

MAX_PLAN_ERRORS = 5  # 計画に出す壊れた行の例は最初の 5 件だけ


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=1, default=str))


def export_file(collection: str, path: Path, format: str = "", *, force: bool = False) -> dict:
    """文書を 1 件ずつファイルへ書く（全文をメモリに載せない）。既存ファイルは --force が要る。"""
    path = Path(path)
    if path.exists() and not force:
        raise bulk.BulkError(f"ファイルが既にあります: {path}（--force で上書き）")
    fmt = bulk.normalize_format(format) or bulk.NDJSON
    bulk.refuse_export(store.require_collection(collection))  # 無い・守るデータを含むなら空のファイルを作らずに断る
    path.parent.mkdir(parents=True, exist_ok=True)
    # 同じディレクトリの一時ファイルへ書いて最後に差し替える。途中で失敗しても元のファイルは壊れず、
    # 切れたファイルを取り込む事故も防ぐ（.part は失敗時に消す）。
    tmp = path.with_name(path.name + ".part")
    if tmp.exists():
        # 固定名なので、利用者の別ファイルや前回のクラッシュ残骸を上書き・削除しないように断る。
        raise bulk.BulkError(f"一時ファイルが既にあります: {tmp}（消してから再実行してください）")
    written = 0
    try:
        with tmp.open("wb") as fh:
            for chunk in bulk.iter_export(collection, format):
                fh.write(chunk)
                written += 1
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass  # 後始末の失敗で元のエラーが消えないようにする
        raise
    if fmt == bulk.CSV and written:
        written -= 1  # CSV の先頭は見出し行なので文書数から除く
    return {"collection": collection, "format": fmt, "path": str(path), "written": written}


def _import(argv: list[str]) -> None:
    # deck.sh が "import" を外して渡すので、ここでは利用者が打つ引数だけを定義する（subcommand 名は出さない）。
    parser = argparse.ArgumentParser(prog="./deck.sh knowledge-import",
                                     description="ファイルをコレクションへ一括取り込む（既定は計画の表示だけ）")
    parser.add_argument("collection", metavar="COLLECTION")
    parser.add_argument("path", metavar="PATH", type=Path)
    parser.add_argument("--format", default="", help="ndjson か csv（省略時は拡張子と中身から判定）")
    parser.add_argument("--apply", action="store_true", help="取り込む（指定しなければ計画の表示だけ）")
    parser.add_argument("--allow-public", action="store_true",
                        help="機密のコレクションでも、行の sensitivity=public を公開として入れる（既定は機密のまま）")
    args = parser.parse_args(argv)
    result = asyncio.run(bulk.import_file(args.collection, args.path, format=args.format,
                                          dry_run=not args.apply, allow_public=args.allow_public))
    if not args.apply:
        # 計画に出す壊れた行の例は最初の 5 件だけ（それ以上あったことは errors_truncated で伝える）。
        truncated = result["errors_truncated"] or len(result["errors"]) > MAX_PLAN_ERRORS
        result["errors"] = result["errors"][:MAX_PLAN_ERRORS]
        result["errors_truncated"] = truncated
    _print(result)


def _export(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(prog="./deck.sh knowledge-export",
                                     description="コレクションをファイルへ一括書き出す（1 文書ずつ）")
    parser.add_argument("collection", metavar="COLLECTION")
    parser.add_argument("path", metavar="PATH", type=Path)
    parser.add_argument("--format", default="", help="ndjson か csv（省略時は ndjson）")
    parser.add_argument("--force", action="store_true", help="既にあるファイルを上書きする")
    args = parser.parse_args(argv)
    _print(export_file(args.collection, args.path, args.format, force=args.force))


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("import", "export"):
        print("使い方: ./deck.sh knowledge-import COLLECTION PATH [--format ndjson|csv] [--apply]",
              file=sys.stderr)
        print("        ./deck.sh knowledge-export COLLECTION PATH [--format ndjson|csv] [--force]",
              file=sys.stderr)
        return 2
    handler = _import if argv[0] == "import" else _export
    try:
        handler(argv[1:])
    except (bulk.BulkError, store.KnowledgeError, OSError) as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
