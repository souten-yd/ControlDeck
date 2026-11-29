"""監査の記録のノイズ。

目的: Add-on の定常の成功の呼び出し（token の照会・Job の途中経過・lease の延長・橋）は 1 件ずつ残さず、
時間ごとの件数にする。失敗・拒否・Job の終了・管理操作は今までどおり 1 件ずつ。
根拠: 2026-11-29 全体の監査 §1.6（166,759 件中 89,893 件が token 照会の成功で、本物の操作が埋もれ肥大していた）。
"""
import json

from sqlalchemy import select

from app.audit import service as audit
from app.database import SessionLocal
from app.models import AuditLog


def _rows(db, action):
    return db.execute(select(AuditLog).where(AuditLog.action == action)).scalars().all()


def test_routine_successes_become_one_hourly_row_with_a_count(client):
    with SessionLocal() as db:
        before = len(_rows(db, "addon.runtime.token.introspect"))
        for _ in range(5):
            audit.record(db, "addon.runtime.token.introspect", username="addon:agg-test", resource_type="addon",
                         resource_id="agg-test", metadata={"result_code": "active"})
        rows = [r for r in _rows(db, "addon.runtime.token.introspect") if r.username == "addon:agg-test"]
        assert len(rows) == 1 and len(_rows(db, "addon.runtime.token.introspect")) == before + 1
        data = json.loads(rows[0].metadata_json)
        assert data["count"] == 5 and data["aggregated"] is True and rows[0].resource_id.startswith("hour:")


def test_failures_and_terminal_updates_stay_individual(client):
    with SessionLocal() as db:
        for _ in range(3):
            audit.record(db, "addon.runtime.token.introspect", username="addon:agg-fail", resource_type="addon",
                         result="failure", metadata={"result_code": "invalid_token"})
        assert len([r for r in _rows(db, "addon.runtime.token.introspect") if r.username == "addon:agg-fail"]) == 3
        audit.record(db, "addon.runtime.job.update", username="addon:agg-job", resource_type="job", resource_id="j1",
                     metadata={"phase": "x", "terminal_status": "succeeded"})
        audit.record(db, "addon.runtime.job.update", username="addon:agg-job", resource_type="job", resource_id="j1",
                     metadata={"phase": "x", "terminal_status": None})
        audit.record(db, "addon.runtime.job.update", username="addon:agg-job", resource_type="job", resource_id="j1",
                     metadata={"phase": "x", "terminal_status": None})
        mine = [r for r in _rows(db, "addon.runtime.job.update") if r.username == "addon:agg-job"]
        assert len(mine) == 2      # 終了の 1 件 + 途中経過の集計 1 件
        assert sorted(json.loads(r.metadata_json).get("count", 0) for r in mine) == [0, 2]


def test_other_actions_are_not_aggregated(client):
    with SessionLocal() as db:
        for _ in range(2):
            audit.record(db, "settings.update.agg-test", username="x", resource_type="settings")
        assert len(_rows(db, "settings.update.agg-test")) == 2
