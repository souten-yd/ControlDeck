"""Google Patents の公報ページの専用の取り出し（web_collector/patent_pages）と、番号・語で取る取得先（knowledge/sources の gpatents）。

目的:
- 公報ページ（schema.org の itemprop）から、書誌・要約・請求項（従属の印つき）・明細書（段落）・CPC・引用／被引用・ファミリー・法的事象・図を取り出せること。
  機械翻訳の公報（JP など）は原文を本体、翻訳を translation に置くこと。古い公報（請求項なし）や公報ではないページを壊さないこと。
- 整形した本文が、引用・被引用の表で埋まらず（上位だけ・全件は構造化に残す）、請求項と明細書を全文で含むこと。
- URL の形（patents.google.com/patent/<番号>/<言語>）だけを対象にし、検索画面（robots.txt が禁じる）は対象にしないこと。
- data_api の前段として動く（fetch_method=data_api・metadata.patent）。404 は同じ URL を HTML で取り直さない。ロボット確認のページは止める。
- gpatents: 全部が公開番号なら番号で、語が混じれば検索エンジン（site:）で番号を探してから取る。取れない物は理由つきの記録にする。
評価: 固定の見本の HTML だけ（外へは通信しない）。
根拠: ~/ControlDeck-評価/2026-12-02-Webページから取れる特許情報の評価.md（汎用の抽出は US6285999B1 で本文 39.7 万字の大半が引用の表になり、請求項・ファミリー・法的状態を落とした）。
対象: file:backend/app/web_collector/patent_pages.py, file:backend/app/web_collector/data_api.py, file:backend/app/knowledge/sources.py
"""
from __future__ import annotations

import asyncio

import pytest

from app.knowledge import sources
from app.web_collector import data_api as da
from app.web_collector import fetch, patent_pages as pp

PAGE = """<html><head><title>US9999999B2 - Widget - Google Patents</title></head><body><article itemscope itemtype="http://schema.org/ScholarlyArticle">
<h1 itemprop="pageTitle">US9999999B2 - Widget for testing
        - Google Patents</h1>
<meta itemprop="kindCode" content="B2"><span itemprop="countryCode">US</span><span itemprop="primaryLanguage">en</span>
<dd itemprop="applicationNumber">US12/345,678</dd>
<dd itemprop="inventor" repeat>Alice Smith</dd><dd itemprop="inventor" repeat>Bob Lee</dd>
<dd itemprop="assigneeCurrent" repeat>Acme Corp</dd><dd itemprop="assigneeOriginal" repeat>Widget Inc</dd>
<dd><time itemprop="priorityDate" datetime="2010-01-02">2010-01-02</time></dd><dd><time itemprop="filingDate" datetime="2010-01-03">2010-01-03</time></dd>
<dd><time itemprop="publicationDate" datetime="2013-05-06">2013-05-06</time></dd>
<span itemprop="status">Active</span>
<meta name="citation_pdf_url" content="https://patentimages.storage.googleapis.com/x/US9999999.pdf">
<meta itemprop="full" content="https://patentimages.storage.googleapis.com/x/fig1.png">
<ul><li itemprop="classifications"><span itemprop="Code">G06F</span>&mdash;<span itemprop="Description">DIGITAL DATA</span><meta itemprop="IsCPC" content="true"></li>
<li itemprop="classifications"><span itemprop="Code">G06F16/951</span>&mdash;<span itemprop="Description">Web crawling</span><meta itemprop="Leaf" content="true"><meta itemprop="IsCPC" content="true"></li></ul>
<section itemprop="abstract" itemscope><h2>Abstract</h2><div itemprop="content" html><abstract><div class="abstract">A widget that tests things.</div></abstract></div></section>
<section itemprop="description" itemscope><h2>Description</h2><div itemprop="content" html><div class="description">
<heading>BACKGROUND</heading><div class="description-paragraph">Widgets are known.</div>
<heading>SUMMARY</heading><div class="description-paragraph">The widget has a frame.</div></div></div></section>
<section itemprop="claims" itemscope><h2>Claims (<span itemprop="count">2</span>)</h2><div itemprop="content" html><div class="claims"><div class="claim">
<div num="1" class="claim"><div class="claim-text">1. A widget comprising:</div><div class="claim-text">a frame; and a lid.</div></div>
<div num="2" class="claim"><div class="claim-text">2. The widget of claim 1, wherein the lid is red.</div></div></div></div></div></section>
<table><tr itemprop="backwardReferences" itemscope repeat><td><a href="/patent/US111A/en"><span itemprop="publicationNumber">US111A</span></a><span itemprop="examinerCited">*</span></td>
<td itemprop="priorityDate">1990-01-01</td><td itemprop="publicationDate">1991-01-01</td><td><span itemprop="assigneeOriginal">Old Co</span></td><td itemprop="title">Old frame </td></tr></table>
<table>%(cited_by)s</table>
<table><tr itemprop="docdbFamily" itemscope repeat><td><a href="/patent/US8888888B1/en"><span itemprop="publicationNumber">US8888888B1</span></a></td><td itemprop="publicationDate">2012-02-28</td></tr></table>
<table><tr itemprop="legalEvents" itemscope repeat><td><time itemprop="date" datetime="2010-05-08">2010-05-08</time></td><td itemprop="code">AS</td><td itemprop="title">Assignment</td>
<td><p itemprop="attributes" itemscope repeat><strong itemprop="label">Owner name</strong>: <span itemprop="value">ACME</span></p></td></tr></table>
</article></body></html>"""
CITED = "".join(f'<tr itemprop="forwardReferences" itemscope repeat><td><a href="/patent/US{i}B1/en"><span itemprop="publicationNumber">US{i}B1</span></a></td>'
                f'<td itemprop="priorityDate">2015-01-01</td><td itemprop="publicationDate">2016-01-01</td><td><span itemprop="assigneeOriginal">C{i}</span></td><td itemprop="title">T{i} </td></tr>'
                for i in range(1000, 1100))
HTML = PAGE % {"cited_by": CITED}


def test_parse_extracts_every_field():
    d = pp.parse(HTML, "u")
    assert (d["number"], d["title"], d["kind"], d["country"]) == ("US9999999B2", "Widget for testing", "B2", "US")
    assert d["inventors"] == ["Alice Smith", "Bob Lee"] and d["assignees_original"] == ["Widget Inc"] and d["assignees_current"] == ["Acme Corp"]
    assert (d["priority_date"], d["filing_date"], d["publication_date"], d["legal_status"]) == ("2010-01-02", "2010-01-03", "2013-05-06", "Active")
    assert [c["code"] for c in d["cpc"]] == ["G06F", "G06F16/951"] and d["cpc"][1]["leaf"] and not d["cpc"][0]["leaf"]
    assert d["abstract"] == "A widget that tests things."
    assert [(c["no"], c["dependent"]) for c in d["claims"]] == [(1, False), (2, True)]
    assert "a frame; and a lid." in d["claims"][0]["text"]
    assert [p["heading"] for p in d["description_paragraphs"]] == ["BACKGROUND", "SUMMARY"]
    assert d["patent_citations"][0]["number"] == "US111A" and d["patent_citations"][0]["examiner_cited"]
    assert len(d["cited_by"]) == 100 and d["family"][0]["number"] == "US8888888B1"
    assert d["legal_events"][0]["attributes"] == {"Owner name": "ACME"} and d["images"] and d["pdf"].endswith(".pdf")
    assert d["missing"] == ["ipc"]       # IPC は Google Patents のページに無い。取れたと誤認させない


def test_markdown_keeps_claims_and_description_but_caps_citation_tables():
    d = pp.parse(HTML)
    md = pp.to_markdown(d)
    assert "1. A widget comprising:" in md and "Widgets are known." in md and "Widget Inc" in md and "G06F16/951" in md
    assert f"（100 件）" in md and f"…ほか {100 - pp.CITE_MD_MAX} 件" in md
    assert md.count("- US1") <= pp.CITE_MD_MAX + 1          # 被引用の表が本文を埋めない
    assert "Cited by" in md and "Also published as" in md   # 英語の問いでも当たる見出し


def test_machine_translated_page_keeps_original_as_body():
    html = HTML.replace('<div class="claim-text">1. A widget comprising:</div>', '<div class="claim-text"><span class="notranslate"><span class="google-src-text">1. 枠を備える装置</span>1. A device with a frame</span></div>')
    html = html.replace("</h1>", "</h1><aside>Translated from <span itemprop=\"translatedLanguage\">Japanese</span></aside>", 1)
    d = pp.parse(html)
    assert "枠を備える装置" in d["claims"][0]["text"] and d["translated_from"] == "Japanese"
    assert "A device with a frame" in d["translation"]["claims"][0]["text"]
    assert "英訳" in pp.to_markdown(d)


def test_old_patent_without_claims_and_non_patent_page():
    old = HTML.replace('<section itemprop="claims"', '<section itemprop="x"').replace('<section itemprop="abstract"', '<section itemprop="y"')
    d = pp.parse(old)
    assert d is not None and d["claims"] == [] and "claims" in d["missing"] and d["description"]
    assert pp.parse("<html><body><h1>Just a moment...</h1></body></html>") is None


def test_url_helpers():
    assert pp.url_for("US 6,285,999 B1") == "https://patents.google.com/patent/US6285999B1/en"
    with pytest.raises(ValueError):
        pp.url_for("../etc/passwd")
    assert pp.match("https://patents.google.com/patent/JP2026116114A/ja") == {"number": "JP2026116114A", "lang": "ja"}
    assert pp.match("https://patents.google.com/?q=pagerank") is None            # 検索画面は robots.txt が禁じる
    assert pp.match("https://patents.google.com/xhr/query?url=q%3Dx") is None
    assert da.match("https://patents.google.com/patent/US1B1/en")[0] == "google_patent"


def _get(status=200, body=HTML):
    async def get(url, headers, max_bytes):
        return da.Resp(status, body.encode(), {})
    return get


def test_data_api_fetch_returns_markdown_and_structure(monkeypatch):
    monkeypatch.setattr(da, "PATENT_MIN_INTERVAL_S", 0)
    got = asyncio.run(da.fetch("https://patents.google.com/patent/US9999999B2/en", get=_get()))
    assert got["status"] == "success" and got["extractor"] == "data_api:google_patent"
    assert got["metadata"]["patent"]["number"] == "US9999999B2" and "Widgets are known." in got["markdown"]
    assert "ipc" in got["warnings"][0]


def test_data_api_404_and_robot_check_stop_without_html_retry(monkeypatch):
    monkeypatch.setattr(da, "PATENT_MIN_INTERVAL_S", 0)
    got = asyncio.run(da.fetch("https://patents.google.com/patent/US1B1/en", get=_get(404, "")))
    assert got["status"] == "http_error" and got["http_status"] == 404          # stop=True: 同じ URL を取り直さない
    got = asyncio.run(da.fetch("https://patents.google.com/patent/US1B1/en", get=_get(200, "<html><h1>Just a moment...</h1></html>")))
    assert got["status"] == "unsupported"
    got = asyncio.run(da.fetch("https://patents.google.com/patent/US1B1/en", get=_get(429, "")))
    assert got["status"] == "blocked"


def test_data_api_spaces_requests_per_site(monkeypatch):
    monkeypatch.setattr(da, "PATENT_MIN_INTERVAL_S", 0.3)
    da._patent_gate["last"] = 0.0
    import time
    t = time.monotonic()
    for _ in range(3):
        asyncio.run(da.fetch("https://patents.google.com/patent/US9999999B2/en", get=_get()))
    assert time.monotonic() - t >= 0.55


def test_gpatents_number_or_words(monkeypatch):
    assert sources._patent_numbers("US6285999B1 JP2026116114A, ep2800811b1") == ["US6285999B1", "JP2026116114A", "EP2800811B1"]
    assert sources._patent_numbers("node ranking US6285999B1") == [] and sources._patent_numbers("ranking") == []
    seen = []

    async def collect(url, **kw):
        seen.append(url)
        if "US2222222" in url:
            return {"status": "http_error", "error": "HTTP 404", "markdown": ""}
        d = pp.parse(HTML)
        return {"status": "success", "markdown": pp.to_markdown(d), "metadata": {"patent": d}}

    monkeypatch.setattr(fetch, "collect", collect)
    rec = sources.gpatents("US1111111B1 US2222222B1", 10)
    assert seen == ["https://patents.google.com/patent/US1111111B1/en", "https://patents.google.com/patent/US2222222B1/en"]
    assert rec[0]["biblio"]["applicants"] == ["Widget Inc"] and rec[0]["biblio"]["claims_count"] == 2 and "Widgets are known." in rec[0]["body"]
    assert "取得できません" in rec[1]["title"] and rec[1]["ext_id"] == "gpat:US2222222B1"

    from app.workflows import research_tools

    queries = []

    async def engine(name, q, n, **kw):
        queries.append(q)
        return [{"url": u} for u in ("https://patents.google.com/patent/US5555555B1/en", "https://patents.google.com/patent/US5555555B1/de", "https://example.com/x",
                                      "https://patents.google.com/?q=a", "https://patents.google.com/patent/US6666666A/en")]

    monkeypatch.setattr(research_tools, "engine_search", engine)
    seen.clear()
    sources.gpatents("node ranking linked database", 10)
    assert queries == ["site:patents.google.com/patent node ranking linked database"]
    assert seen == ["https://patents.google.com/patent/US5555555B1/en", "https://patents.google.com/patent/US6666666A/en"]   # 言語違い・非公報は除く


def test_gpatents_is_registered_without_keys():
    s = sources.SOURCES["gpatents"]
    assert s["keys"] == [] and s["kind"] == "patent" and "gpatents" in sources.FETCHERS
