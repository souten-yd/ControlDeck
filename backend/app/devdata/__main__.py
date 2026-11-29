"""python -m app.devdata seed   今の設定の data_dir へ見本データを入れる（本番の data は拒む）。"""
from __future__ import annotations

import json
import sys

from app.devdata import seed_all

if __name__ == "__main__":
    if sys.argv[1:2] != ["seed"]:
        print("使い方: python -m app.devdata seed", file=sys.stderr)
        sys.exit(2)
    from app.bootstrap import init_db

    init_db()    # 単独で動かすときも DB の表を用意する（サーバーの起動時は済んでいる）
    print(json.dumps(seed_all(force="--force" in sys.argv), ensure_ascii=False))
