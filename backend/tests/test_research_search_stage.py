"""Deep Research 段 2（検索）の回帰試験。

目的: 下見の検索・検索語の目的・資料の質の印・単独の出典の印・リンクの生死・論文の open access 本文が働くこと、
search_mode=False では従来の挙動のままであること（物差しで入・切を比べるため）。
根拠: docs/PLAN-deepresearch-product-level.md 段 2（OSS 4・5、コミュニティ 3・8・9、製品 5）。模擬だけを使い、外へは出ない。
"""
import asyncio
import json

from app.workflows import research_links, research_source_quality as q
from app.workflows.deep_research import run_deep_research


def run(coro):
    return asyncio.run(coro)


def test_classify_primary_secondary_low():
    assert q.classify({"url": "https://arxiv.org/abs/1", "title": "x"}) == "primary"
    assert q.classify({"url": "https://docs.vendor.com/a", "title": "x"}) == "primary"
    assert q.classify({"url": "https://www.nist.gov/a", "title": "x"}) == "primary"
    assert q.classify({"url": "https://medium.com/x", "title": "x"}) == "low"
    assert q.classify({"url": "https://blog.example.com/p", "title": "Top 10 best widgets 2026"}) == "low"
    assert q.classify({"url": "https://news.example.com/p", "title": "Widget launched"}) == "secondary"
    assert q.classify({"url": "https://news.example.com/x?utm_source=a", "title": "x"}) == "low"


def test_mark_single_source_only_in_key_sections_and_only_when_one_organisation():
    sources = [{"url": "https://a.example.com/1"}, {"url": "https://b.example.com/2"}, {"url": "https://other.org/3"}]
    report = ("## エグゼクティブサマリー\n\n同じ組織だけが支持する。[1][2]独立した 2 組織が支持する。[1][3]引用の無い文。\n\n"
              "## 主要分析\n\n本文の単独の主張。[1]\n")
    out, flagged = q.mark_single_source(report, sources)
    assert out.count(q.SINGLE_MARK) == 1 and len(flagged) == 1 and flagged[0]["cited"] == [1, 2]
    assert "本文の単独の主張。[1]\n" in out                  # 要約・結論以外は触らない


def test_check_links_states(monkeypatch):
    import httpx

    def handler(request):
        path = request.url.path
        if path == "/ok":
            return httpx.Response(200)
        if path == "/nohead":
            return httpx.Response(405) if request.method == "HEAD" else httpx.Response(200)
        if path == "/block":
            return httpx.Response(403)
        return httpx.Response(404)

    import app.workflows.external_search as ext

    monkeypatch.setattr(ext, "_client", lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler), **kw))
    urls = [f"https://x.test/{p}" for p in ("ok", "nohead", "block", "gone")] + ["ftp://x/y"]
    states = run(research_links.check_links(urls))
    assert [states[u] for u in urls[:4]] == ["alive", "alive", "blocked", "dead"] and len(states) == 4


def _harness(plan_inputs):
    async def complete(messages, *, max_tokens, response_format=None):
        name = (response_format or {}).get("name")
        if name == "deep_research_plan":
            plan_inputs.append((messages[-1]["content"], response_format["schema"]))
            body = {"objective": "o", "sub_questions": ["a", "b"], "search_queries": ["alpha query", "beta query"],
                    "evaluation_criteria": [], "source_types": ["web", "academic"]}
            if "query_purposes" in response_format["schema"]["properties"]:
                body["query_purposes"] = ["概観を知る", "数値を知る"]
            return json.dumps(body)
        if name == "deep_research_assessment":
            body = {"sufficient": True, "coverage_score": 90, "gaps": [], "contradictions": [], "next_queries": []}
            if "next_purposes" in response_format["schema"]["properties"]:
                body["next_purposes"] = []
            return json.dumps(body)
        if name == "deep_research_notes":
            return json.dumps({"notes": []})
        return "## エグゼクティブサマリー\n\n結論。[1]\n\n## 主要分析\n\n分析。[1][2]\n<!-- CONTROLDECK_SECTION_COMPLETE -->"

    async def web(query, limit):
        return [{"title": "Top 10 best tools 2026" if i == 0 else f"T{i}", "url": f"https://site{i}.test/a", "snippet": "本文 " * 80} for i in range(5)]

    async def academic(query, limit):
        return [{"title": "Paper", "url": "https://doi.org/10.1234/abc", "snippet": "abstract " * 40, "source": "openalex"}]

    async def fetch(url, limit):
        return ("論文の本文 " * 400)[:limit] if "pdf" in url else ("page " * 200)[:limit]

    return complete, web, academic, fetch


def test_search_mode_preview_purposes_quality_oa_and_links():
    plan_inputs = []
    complete, web, academic, fetch = _harness(plan_inputs)
    resolved, checked = [], []

    async def resolve_oa(url):
        resolved.append(url)
        return "https://oa.test/paper.pdf"

    async def links(urls):
        checked.extend(urls)
        return {u: ("dead" if "site1" in u else "alive") for u in urls}

    result = run(run_deep_research("topic", complete=complete, web_search=web, academic_search=academic, page_fetch=fetch,
                                   verify=False, search_mode=True, resolve_oa=resolve_oa, check_links=links, max_rounds=2))
    r = result["research"]
    assert "下見の検索結果" in plan_inputs[0][0] and "query_purposes" in plan_inputs[0][1]["properties"]   # 計画の前に下見
    assert r["query_purposes"]["alpha query"] == "概観を知る"
    assert r["source_quality"]["low"] >= 1 and r["source_quality"]["primary"] >= 1
    assert resolved == ["https://doi.org/10.1234/abc"]                                                    # DOI から本文の URL を引く
    assert any(s.get("fulltext_from") == "open_access" for s in result["sources"])
    assert r["links"]["checked"] == len(checked) and r["links"]["checked"] >= 1
    assert r["search_calls"] >= 5                                                                         # 下見の 1 回を数える


def test_legacy_search_mode_off_changes_nothing():
    plan_inputs = []
    complete, web, academic, fetch = _harness(plan_inputs)
    result = run(run_deep_research("topic", complete=complete, web_search=web, academic_search=academic, page_fetch=fetch,
                                   verify=False, search_mode=False, max_rounds=2))
    assert "下見" not in plan_inputs[0][0] and "query_purposes" not in plan_inputs[0][1]["properties"]
    assert "source_quality" not in result["research"] and all("quality" not in s for s in result["sources"])
