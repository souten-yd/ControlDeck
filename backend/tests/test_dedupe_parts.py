"""統合した部品の試験（2026-11-29 docs/route-consolidation.md）。

目的: (1) Web 検索の実体が research_tools.engine_search 1 つで、web.search ノードの出力の形が変わらない。
(2) プロセスのグループの終了が team_runner.kill_group 1 つ。 (3) git の変更の要約が team_git.changes_summary 1 つ。
根拠: 同じことを別々に書いた部品を統合したので、統合前の振る舞い（出力の形・戻り値）が変わっていないことを固定する（docs/route-consolidation.md 第 7 節）。
"""
from __future__ import annotations

import asyncio
import subprocess
import sys
import time

import httpx
import pytest

DDG_HTML = """<html><body>
<div class="result"><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fa&rut=x">題 A</a>
<a class="result__snippet">要約 A</a></div>
<div class="result"><a class="result__a" href="https://example.org/b">題 B</a></div>
<div class="result"><span>リンク無し</span></div></body></html>"""


def test_duckduckgo_results_keep_the_node_output_shape(monkeypatch):
    from app.workflows import nodes, research_tools

    seen = {}

    async def fake_get(url, *, params=None, accept="", headers=None):
        seen.update(url=url, params=params, ua=(headers or {}).get("User-Agent"))
        return httpx.Response(200, text=DDG_HTML, request=httpx.Request("GET", url))

    monkeypatch.setattr(research_tools, "_get", fake_get)
    out = asyncio.run(nodes.node_web_search({"query": "q", "engine": "duckduckgo", "max_results": 8}, {}))
    assert seen["url"] == "https://html.duckduckgo.com/html/" and seen["params"] == {"q": "q"} and "Mozilla" in seen["ua"]
    assert out["results"] == [{"title": "題 A", "url": "https://example.org/a", "snippet": "要約 A"},
                              {"title": "題 B", "url": "https://example.org/b", "snippet": ""}]
    assert out["urls"] == ["https://example.org/a", "https://example.org/b"] and out["count"] == 2
    assert out["first_url"] == "https://example.org/a" and out["text"].startswith("# 題 A\n要約 A\nhttps://example.org/a")


def test_search_engine_failure_is_a_node_error(monkeypatch):
    from app.workflows import nodes, research_tools

    async def boom(url, **kwargs):
        raise httpx.ConnectError("x")

    monkeypatch.setattr(research_tools, "_get", boom)
    with pytest.raises(nodes.NodeError, match="検索取得失敗"):
        asyncio.run(nodes.node_web_search({"query": "q"}, {}))
    with pytest.raises(nodes.NodeError, match="空"):
        asyncio.run(nodes.node_web_search({"query": " "}, {}))


def test_searx_for_uses_the_same_engine_search(monkeypatch):
    from app.workflows import research_tools

    calls = []

    async def fake(engine, query, limit, **kw):
        calls.append((engine, query, limit, kw))
        return [{"title": "t", "url": "u", "snippet": "s"}]

    monkeypatch.setattr(research_tools, "engine_search", fake)
    out = asyncio.run(research_tools.searx_for({"searxng_url": "http://x"}, "", "")("site:a.org q", 99, "week", 2))
    assert out and calls[0][0] == "searxng" and calls[0][2] == 30
    assert calls[0][3] == {"searxng_url": "http://x", "categories": "general", "time_range": "week", "pageno": 2}


def test_kill_group_stops_a_process_group_immediately_and_gracefully():
    from app.commander import team_runner

    for grace in (0, 2):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
        started = time.monotonic()
        team_runner.kill_group(proc, grace)
        assert proc.poll() is not None and time.monotonic() - started < 5
    team_runner.kill_group(proc, 0)           # 終わったものに撃っても落ちない


def test_changes_summary_in_repo_and_outside(tmp_path):
    from app.commander import team_git, team_runner

    assert team_git.changes_summary(tmp_path) == ""            # リポジトリでなければ空
    code, _ = team_git.run(tmp_path, "init", "-q")
    assert code == 0
    (tmp_path / "a.txt").write_text("x")
    out = team_runner.git_changes(tmp_path)                      # 互換の入口も同じ結果
    assert out == team_git.changes_summary(tmp_path)
    assert "git status --short:" in out and "?? a.txt" in out and "git diff --stat:\n（変更なし）" in out
