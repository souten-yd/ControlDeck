"""開発用の見本データ（特許・規格・アイデア・資料・ニュース・会話）の生成と自動投入。

利用者の決定（2026-11-29）: 企画・特許のワークフローや UI を Claude・Codex が改修できるように、本物の守るデータ
（自分の案件・アイデア・規格の本文）は開発の環境へ入れない。代わりに **架空の見本データ**で、特許・規格の機能を
中身の入った状態で動かし・試験し・写しを撮れるようにする。利用者の操作は要らない。

- 中身はすべて架空（番号は 2099 年・DEMO-STD。実在の公報・規格・案件とは無関係）。外部から取得しない。
- 本物の守るデータを読まない・写さない。データの置き場（data_dir）は今の設定のものだけを開き、
  本番の置き場なら何もしない（``guard.assert_not_production``）。
- 決定的: 乱数は固定の種。同じ入力から同じ件数・同じ文面になる。
- 規格は本物と同じ入口（``knowledge.standards.register`` → ``intake``）を通して登録する（ライセンスの判定も同じ道）。

入る場所: 検証用インスタンス（``./deck.sh e2e``・箱の中の複製 ``mirror``＝どちらも CONTROL_DECK_ISOLATED=1）が
起動したとき、データが空なら 1 回だけ（``auto_seed``）。試験・手動は ``python -m app.devdata seed``（今の設定の data_dir へ）。
入らない場所: 本番の data（``guard`` が拒む）・CONTROL_DECK_ISOLATED でない起動。
"""
from __future__ import annotations

from app.devdata.guard import ProductionDataError, assert_not_production, is_production_data
from app.devdata.seed import SEED, auto_seed, seed_all, seed_conversations

__all__ = ["SEED", "ProductionDataError", "assert_not_production", "auto_seed", "is_production_data", "seed_all",
           "seed_conversations"]
