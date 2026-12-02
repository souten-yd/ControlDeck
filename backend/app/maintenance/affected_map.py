"""試験ハーネス（tools/testharness の `tests run --affected`）へ、ファイルの持ち主とブロックの切り方を渡す。

目的: 標準入力のファイル一覧（JSON 配列。リポジトリからの相対パス）について、持ち主の機能・ルート・API を `owners` に、機能ごとの推定の試験を
`inferred` に、機能のコードの範囲（ブロックの切り方）を `blocks` に JSON で出す。testharness.toml の `[affected] map_command` から呼ばれる。
評価: owners に feature:・route:・api: の札が入り、blocks が `feature:<id>` → glob の一覧になる。標準入力が空でも blocks・inferred は出る。
対象: feature:route-map
根拠: 2026-12-02 利用者「試験って全部やる必要あるか？関連する箇所に絞ってやるハーネス作れないか？」（T5）。
"""
from __future__ import annotations

import json
import sys


def collect(paths: list[str]) -> dict:
    from app import feature_map, route_map
    from app.maintenance import test_ids

    api = feature_map.collect_api()
    routes: dict[str, list[str]] = {}
    for route in route_map.ROUTES:
        for owner in route.owner:
            routes.setdefault(owner, []).append(f"route:{route.id}")
    apis: dict[str, list[str]] = {}
    for row in api:
        path = row["path"]
        full = f"{row['method']} {feature_map.API_PREFIX}{path}" if not path.startswith(feature_map.OUTSIDE_API) else f"{row['method']} {path}"
        apis.setdefault(row["file"], []).append(f"api:{full}")
    owners: dict[str, list[str]] = {}
    for path in paths:
        tags = [f"feature:{f.id}" for f in feature_map.owners(path)] + routes.get(path, []) + apis.get(path, [])
        if tags:
            owners[path] = tags
    data = test_ids.collect()
    return {"owners": owners, "inferred": data["inferred"], "blocks": {f"feature:{f.id}": list(f.code) for f in feature_map.FEATURES if f.code}}


def main() -> int:
    raw = sys.stdin.read().strip() if not sys.stdin.isatty() else ""
    json.dump(collect(json.loads(raw) if raw else []), sys.stdout, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
