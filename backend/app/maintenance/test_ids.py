"""試験の目録（tools/testharness の `tests catalog`）へ、照合の元になる id の一覧を渡す。

目的: 試験の「対象」に書かれた feature:・route:・api: が実在するかを照らす元（機能・ルートマップ・API の実在の一覧）と、
機能ごとの試験の推定（feature_map がコードから作る）を JSON で出す。testharness.toml の `[catalog] ids_command` から呼ばれる。
評価: ids に feature・route・api の 3 種類が入り、inferred が `feature:<id>` → 試験のパスの一覧になる。
対象: feature:route-map
根拠: 2026-12-01 利用者「テストの目的と評価項目と対象を示して、重複なく統廃合を管理できるようにしたい」（T3）。
"""
from __future__ import annotations

import json
import sys


def collect() -> dict:
    from app import feature_map, route_map

    api = feature_map.collect_api()
    data = feature_map.build(api=api)
    inferred = {f"feature:{row['id']}": [*row.get("tests", []), *row.get("e2e", [])] for row in data["features"]}
    return {"ids": {"feature": [f.id for f in feature_map.FEATURES], "route": [r.id for r in route_map.ROUTES],
                    "api": [f"{row['method']} {feature_map.API_PREFIX}{row['path']}" if not row["path"].startswith(feature_map.OUTSIDE_API)
                            else f"{row['method']} {row['path']}" for row in api]},
            "inferred": inferred}


def main() -> int:
    json.dump(collect(), sys.stdout, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
