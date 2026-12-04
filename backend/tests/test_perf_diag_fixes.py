"""目的: 本番の診断（2026-12-02 v0.257）で見つかった遅さ・詰まりの直しが効いていること。
評価: ① 診断の概要が journalctl（直列 20 秒）を待たない ② Home の cloud の節が外への問い合わせを待たない
  ③ Add-on の読みが SSL の文脈を作り直さない ④ optimize_db が書き込みと重なっても失敗にしない
  ⑤ 「載せ替え」に順番待ちを混ぜない。
対象: feature:diagnostics, feature:llm-gateway, file:backend/app/resources/addon_provider.py
"""
from __future__ import annotations

import asyncio
import inspect
import threading
import time

import httpx
import pytest


def test_journal_summary_does_not_block_and_serves_stale(monkeypatch):
    from app.diagnostics import journal

    gate = threading.Event()
    calls = []

    def slow(hours):
        calls.append(hours)
        gate.wait(5)
        return {"hours": hours, "restarts": [{"ts": 1}], "unit_failures": [], "oom_kills": []}

    monkeypatch.setattr(journal, "_parallel_summary", slow)
    journal._cache.clear()
    journal._refreshing.clear()
    started = time.time()
    first = journal.cached_summary(hours=5.0, wait=0.2)
    assert time.time() - started < 2
    assert first["pending"] is True and first["restarts"] == []
    gate.set()
    assert journal._start_refresh(5.0).wait(5)
    assert journal.cached_summary(hours=5.0, wait=0.2)["restarts"] == [{"ts": 1}]
    # 古い値は ttl を過ぎてもすぐ返し、裏で読み直す
    gate.clear()
    stale = journal.cached_summary(hours=5.0, ttl=0.0, wait=0.2)
    assert stale["restarts"] == [{"ts": 1}]
    gate.set()
    journal._start_refresh(5.0).wait(5)
    journal._cache.clear()


def test_home_cloud_does_not_wait_for_model_list(monkeypatch):
    from app.models_mgmt import cloud

    release = asyncio.Event() if False else None
    started = []

    async def never_returns(provider, refresh=False):
        started.append(provider)
        await asyncio.sleep(30)
        return []

    monkeypatch.setattr(cloud, "summary", lambda: {"last": {"provider": "p", "model": "m", "context_length": None}})
    monkeypatch.setattr(cloud, "needs_context_lengths", lambda p, m: True)
    monkeypatch.setattr(cloud, "list_remote_models", never_returns)

    async def run():
        t0 = time.time()
        data = await cloud.summary_for_home()
        elapsed = time.time() - t0
        await asyncio.sleep(0.05)
        for task in list(cloud._context_tasks):
            task.cancel()
        return data, elapsed

    data, elapsed = asyncio.run(run())
    assert elapsed < 1.0 and started == ["p"] and data["last"]["provider"] == "p"


def test_addon_provider_reuses_ssl_context(monkeypatch):
    from app.http_tls import shared_ssl_context
    from app.resources import addon_provider

    seen = []
    real = httpx.AsyncClient

    class Spy(real):
        def __init__(self, *a, **kw):
            seen.append(kw.get("verify"))
            super().__init__(*a, **kw)

    monkeypatch.setattr(addon_provider.httpx, "AsyncClient", Spy)
    p = addon_provider.AddonResidencyProvider()
    monkeypatch.setattr(p, "_url", lambda addon_id, path: "http://127.0.0.1:9/x")
    monkeypatch.setattr(p, "_headers", lambda addon_id: {})
    asyncio.run(p._read("a"))
    assert seen and seen[0] is shared_ssl_context()


def test_no_unshared_ssl_client_left_in_backend():
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "app"
    bad = []
    for path in root.rglob("*.py"):
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"httpx\.(Async)?Client\(", line) and "transport" not in line and "verify" not in line \
                    and line.count("(") == line.count(")") and not line.lstrip().startswith(("#", '"', "`")):
                bad.append(f"{path.relative_to(root)}:{no}")
    assert not bad, bad


def test_optimize_db_retries_then_skips_instead_of_failing(monkeypatch):
    from sqlalchemy.exc import OperationalError

    from app.maintenance import service

    monkeypatch.setattr(service, "OPTIMIZE_RETRY_SLEEP_SEC", 0.0)
    state = {"n": 0}
    statements = []

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, stmt):
            sql = str(stmt)
            statements.append(sql)
            if "optimize" in sql and state["n"] < state["fail"]:
                state["n"] += 1
                raise OperationalError(sql, {}, Exception("database is locked"))

    from app import database

    class Eng:
        url = database.engine.url

        def connect(self):
            return Conn()

    monkeypatch.setattr(database, "engine", Eng())
    state["fail"] = 2
    out = service._optimize_db()
    assert out["ok"] is True and out["attempts"] == 3
    assert any("busy_timeout" in s for s in statements)
    state.update(n=0, fail=99)
    out = service._optimize_db()
    assert out == {"skipped": True, "reason": "database_locked"}


def test_swapped_does_not_count_queue_wait():
    from app.models_mgmt import llm_admission      # 受け入れは gateway から llm_admission へ移した（P4。中身は同じ）

    source = inspect.getsource(llm_admission)
    line = next(l for l in source.splitlines() if l.strip().startswith("swapped = "))
    assert "waited" not in line and "loaded" in line
