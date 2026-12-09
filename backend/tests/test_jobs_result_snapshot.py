"""ジョブの結果の保存と読み出し（大きな結果・壊れた行）。

目的: 大きな結果を文字列の途中で切って保存すると JSON として読めず、ジョブの一覧（/api/v1/jobs と stream）が毎回 500 になった
（2026-12-09 本番: sonic.voice.list の結果が 2 万字を超え、12 件が壊れて「止める」が押せなくなった）。
根拠: 保存は常に読める JSON にする・古い版が残した壊れた行があっても一覧は落とさない。
"""
import json
from types import SimpleNamespace

from app.jobs import service


def test_large_result_is_stored_as_readable_marker():
    big = {"voices": [{"name": f"voice-{i}", "caption": "説明" * 50} for i in range(400)]}
    text = service._result_snapshot(big)
    assert len(text) <= service.RESULT_JSON_MAX
    data = json.loads(text)
    assert data["truncated"] is True and data["bytes"] > service.RESULT_JSON_MAX
    small = {"ok": True}
    assert json.loads(service._result_snapshot(small)) == small


def test_broken_row_does_not_break_the_list():
    row = SimpleNamespace(id="j1", kind="k", title="t", status="succeeded", phase=None, wait_reason=None,
                          progress_json='{"a": 1', events_json="[", result_json='{"voices": [{"name": "x',
                          error=None, created_at=None, finished_at=None, owner_user_id=None)
    out = service._row_to_dict(row)
    assert out["result"] == {"truncated": True} and out["progress"] == {} and out["events"] == []
