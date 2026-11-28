"""目的: モデルの取得が、再起動の後も続き（Maya）、進み具合（今の量・全体・何個目のファイルか）を画面に渡せること。
Strata の量子化の選択肢が系列ごとであること。

根拠: 2026-11-28 利用者「インクリングの SQ20 って Q2 なの？」「ダウンロードが進んでいるのか分からない。今の量・最大・
速度・何分の何かを分かるように」「自動再開機能は有効なのに効いていない」（本体の自動更新の再起動で Maya の取得の
hf download が止められ、続きが取られなかった）。
"""
from __future__ import annotations

import pytest

from app.jobs import service as jobs


def test_maya_download_is_resumable_after_a_restart():
    """Maya の「ダウンロードして登録」は再開の種類に登録されている（再起動の後、同じ引数で作り直す）。"""
    from app.models_mgmt import resume  # noqa: F401 - 読み込みで登録する

    assert "model.maya-s.download" in jobs._resumable_kinds  # noqa: SLF001
    runner = resume.maya_download_runner({"setup_id": "hy4-flash-maya-l", "folder": "/data2tb/LLM/x"})
    assert callable(runner)
    assert resume.maya_download_title({"setup_id": "glm-maya-s"}) == "Mayaダウンロード glm-maya-s"


@pytest.mark.planned_restart_real
def test_planned_update_restart_reads_the_update_backup_stamp(tmp_path, monkeypatch):
    """本体の更新は適用の前に data/updates/backup-<時刻> を作る。直前 15 分なら計画どおりの再起動と見る。"""
    import time

    from app.maintenance import restarts

    monkeypatch.setattr("app.config.data_dir", lambda: tmp_path)
    assert restarts.planned_update_restart() is False
    (tmp_path / "updates" / f"backup-{int(time.time()) - 60}").mkdir(parents=True)
    assert restarts.planned_update_restart() is True
    assert restarts.planned_update_restart(time.time() + 3600) is False


def test_strata_quantization_choices_follow_the_family():
    """量子化の選択肢は系列ごと（Inkling の SQ-20 を選ぶと、画面が qwen の一覧の先頭「q2_0」を出していた）。"""
    from app.models_mgmt import runtime_settings

    cap = runtime_settings._strata()  # noqa: SLF001
    fields = {f["id"]: f for section in cap["sections"] for f in section["fields"]}
    model = fields["model"]
    assert model["choices_by"]["field"] == "family"
    assert "sq-20" in model["choices_by"]["map"]["inkling-2-mini"]
    assert "q2_0" not in model["choices_by"]["map"]["inkling-2-mini"]
    assert model["choice_labels"]["sq-20"] == "SQ-20"
    assert fields["family"]["choice_labels"]["inkling-2-mini"] == "Inkling-2-Mini"
    for field in fields.values():
        assert "/api/v1" not in str(field.get("note") or "") and "strata_catalog" not in str(field.get("note") or "")
