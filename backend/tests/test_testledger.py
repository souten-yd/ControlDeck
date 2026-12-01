"""診断の「試験」欄（GET /diagnostics/test-ledger）とホームの要対応の「試験」の行（tests:）。テスト管理ハーネスの台帳を読むだけの口を守る。

目的: ① 台帳が無い・古い形でも診断が壊れず「台帳なし」と出る ② 台帳の新しい失敗（この変更で新しく落ちた）・期限切れの隔離・3 日動かない失敗が
診断とホームの要対応（/home-notices）に出る ③ 失敗の成果物の本文は、台帳に載った置き場の中のログだけ（外のパスは 403・無い id は 404）
④ 試験の行は設定 `settings.manage` の持ち主だけに出る。
評価: 見本の台帳（devdata.seed_test_ledger）で新 1・期限切れ 1・放置 1・揺れ 1 が出て、ホームに 3 行（error・warning・attention）。置き場の外のファイルは読めない。
対象: feature:diagnostics, api:GET /api/v1/diagnostics/test-ledger
根拠: 2026-12-01 利用者「テスト管理ハーネス」T2。失敗を放置させないため、診断とホームの要対応へ出す（docs/design-test-harness.md 2.3）。
"""
from __future__ import annotations

import sqlite3

import pytest

from app.diagnostics import testledger
from app.devdata import seed

URL = "/api/v1/diagnostics/test-ledger"


@pytest.fixture(autouse=True)
def _fresh(tmp_path, monkeypatch):
    store = tmp_path / "ledger"
    monkeypatch.setattr(testledger, "store_dir", lambda: store)
    testledger._cache.clear()
    from app.alerts import home_notice as hn
    from app.maintenance import approvals, self_update

    monkeypatch.setattr(hn, "_path", lambda: tmp_path / "dismissed.json")
    monkeypatch.setattr(approvals, "list_all", lambda **kw: [])
    monkeypatch.setattr(self_update, "_saved_state", lambda: {})
    return store


def _seed(store, monkeypatch):
    from app.config import get_config

    monkeypatch.setattr(get_config(), "testharness_store", str(store))
    assert seed.seed_test_ledger()["seeded"]
    testledger._cache.clear()


def test_missing_ledger_is_reported_not_raised(admin_client):
    data = admin_client.get(URL).json()
    assert data["available"] is False and "台帳" in data["reason"]
    assert [i for i in admin_client.get("/api/v1/home-notices").json()["items"] if i["key"].startswith("tests:")] == []


def test_seeded_ledger_shows_in_diagnostics_and_home(admin_client, _fresh, monkeypatch):
    _seed(_fresh, monkeypatch)
    data = admin_client.get(URL).json()
    assert data["available"] and data["latest_run"]["suite"] == "backend"
    assert [f["classification"] for f in data["new_failures"]] == ["new_here"]
    assert len(data["quarantine_expired"]) == 1 and len(data["stalled"]) == 1 and len(data["flaky_top"]) == 1
    rows = {i["key"].split(":")[1]: i for i in admin_client.get("/api/v1/home-notices").json()["items"] if i["key"].startswith("tests:")}
    assert {k: v["level"] for k, v in rows.items()} == {"new": "error", "expired": "warning", "stalled": "attention"}
    assert rows["new"]["to"] == "/diagnostics#tests"
    summary = admin_client.get("/api/v1/home/summary").json()["sections"]["attention"]["items"]
    assert {i["key"].split(":")[1] for i in summary if i["key"].startswith("tests:")} == {"new", "expired", "stalled"}


def test_artifact_text_is_limited_to_the_ledger_store(admin_client, _fresh, monkeypatch, tmp_path):
    _seed(_fresh, monkeypatch)
    failure = admin_client.get(URL).json()["new_failures"][0]
    tail = next(a for a in failure["artifacts"] if a["kind"] == "tail")
    body = admin_client.get(f"{URL}/artifacts/{tail['id']}").json()
    assert "見本のログ" in body["text"]
    outside = tmp_path / "secret.txt"
    outside.write_text("秘密")
    conn = sqlite3.connect(_fresh / "results.sqlite3")
    conn.execute("INSERT INTO artifacts(run_id,kind,path) VALUES('x','tail',?)", (str(outside),))
    conn.commit()
    bad = conn.execute("SELECT MAX(id) FROM artifacts").fetchone()[0]
    conn.close()
    assert admin_client.get(f"{URL}/artifacts/{bad}").status_code == 403
    assert admin_client.get(f"{URL}/artifacts/999999").status_code == 404


def test_old_ledger_without_t2_tables_does_not_break(admin_client, _fresh):
    _fresh.mkdir(parents=True)
    sqlite3.connect(_fresh / "results.sqlite3").executescript("CREATE TABLE runs(run_id TEXT);")
    assert admin_client.get(URL).json()["available"] is False
