"""Ollama の宛先（base_url）の検証。

目的: Ollama は「ローカル」とみなされ、守るデータの LLM 呼び出しがここへ向かう。宛先を外部の URL に
書き換えられると守るデータが外へ出るので、loopback か管理者が許した LAN の宛先だけを受け、
変更は settings.manage で監査に残す。根拠: 2026-11-29 全体の監査 §2.5。
"""
import pytest

from app.models_mgmt import ollama
from tests.conftest import CSRF_HEADERS


@pytest.fixture()
def lan_hosts(monkeypatch):
    import app.config as config

    real = config.get_config

    def patched():
        cfg = real()
        cfg.egress.lan_allowed_hosts = ["192.168.68.0/24", "gpu-box.lan"]
        return cfg

    monkeypatch.setattr(config, "get_config", patched)


@pytest.mark.parametrize("url", ["http://127.0.0.1:11434", "http://localhost:11434/", "http://[::1]:11434"])
def test_loopback_is_accepted(url):
    assert ollama.validate_base_url(url)


@pytest.mark.parametrize("url", [
    "https://api.example.com", "http://8.8.8.8:11434", "http://192.168.68.5:11434",   # 許可していない LAN
    "http://user:pw@127.0.0.1:11434", "http://127.0.0.1:11434/v1", "ftp://127.0.0.1", "127.0.0.1:11434",
    "http://127.0.0.1.evil.com:11434", "http://169.254.169.254", "http://0.0.0.0:11434", "",
])
def test_external_and_odd_urls_are_rejected(url):
    with pytest.raises(ValueError):
        ollama.validate_base_url(url)


def test_lan_only_when_admin_allowed(lan_hosts):
    assert ollama.validate_base_url("http://192.168.68.5:11434")
    assert ollama.validate_base_url("http://gpu-box.lan:11434")
    for bad in ("http://192.168.1.5:11434", "http://other.lan:11434", "http://8.8.8.8:11434"):
        with pytest.raises(ValueError):
            ollama.validate_base_url(bad)


def test_stored_bad_url_falls_back_to_default(monkeypatch):
    monkeypatch.setattr(ollama, "get_settings", lambda: {"base_url": "https://evil.example.com"})
    assert ollama.base_url() == ollama.DEFAULT_BASE_URL


def test_put_settings_requires_manage_validates_and_audits(admin_client):
    from app.models import AuditLog
    from app.database import SessionLocal

    bad = admin_client.put("/api/v1/models/settings", json={"base_url": "https://evil.example.com"}, headers=CSRF_HEADERS)
    assert bad.status_code == 422
    ok = admin_client.put("/api/v1/models/settings", json={"base_url": "http://127.0.0.1:11434"}, headers=CSRF_HEADERS)
    assert ok.status_code == 200
    db = SessionLocal()
    try:
        rows = db.query(AuditLog).filter(AuditLog.action == "ollama.settings").all()
    finally:
        db.close()
    assert {row.result for row in rows} >= {"denied", "success"}


def test_settings_endpoint_permission_is_settings_manage():
    import inspect

    from app.models_mgmt import router

    source = inspect.getsource(router.put_settings)
    assert 'require_permission("settings.manage")' in source
