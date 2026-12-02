"""FAA・DoD（配布区分 A）の公開規格の取り込み（web_collector/public_standards・knowledge/public_standards・standards_license の faa/dod）。

目的:
- 番号（AC 20-115D・MIL-STD-810H・FAA Order 8110.4C）を規格の識別子（版つき）として読めること。
- 判定表: FAA・DoD の公開文書は保存可・AI 利用可（instrument=us_gov_public）。DoD は配布区分 A 以外だと断る（メタデータのみ）。購入品（ISO など）は変わらない。
- 入口（intake）は us_gov_public を公開（守る資料にしない）とし、ISO などの規格は従来どおり守る側。
- FAA の一覧・詳細、ASSIST の検索結果・詳細（改訂履歴の配布区分とダウンロードの token）の HTML を読めること。最新の版が A でない文書は取らない。
- 輸出管理・CUI・配布区分 B〜F の印を最初のページで見つけること。要約の JSON を読めること。
評価: 固定の見本の HTML・文字列だけ（外へは通信しない）。
根拠: ~/ControlDeck-評価/2026-12-02-FAA・MILの公開規格の取り込み.md（robots・規約の確認と 10 件の取り込み）。
対象: file:backend/app/web_collector/public_standards.py, file:backend/app/knowledge/public_standards.py, file:backend/app/knowledge/standards_license.py, file:backend/app/knowledge/biblio.py
"""
from __future__ import annotations

import asyncio

import pytest

from app.knowledge import biblio, intake, public_standards as kps
from app.knowledge import standards_license as sl
from app.web_collector import public_standards as ps


@pytest.mark.parametrize("text,value,edition", [
    ("AC 20-115D", "ac 20-115", "D"), ("AC 25.1309-1B", "ac 25.1309-1", "B"), ("AC 150/5320-12C", "ac 150/5320-12", "C"),
    ("FAA Order 8110.4C", "faa order 8110.4", "C"), ("MIL-STD-810H", "mil-std-810", "H"),
    ("MIL-STD-1553B(1)", "mil-std-1553", "B"), ("MIL-PRF-38534K", "mil-prf-38534", "K"), ("MIL-C-5541", "mil-c-5541", "")])
def test_gov_designations(text, value, edition):
    found = [i for i in biblio.extract(text) if i.scheme == "standard"]
    assert [(i.value, i.edition) for i in found] == [(value, edition)]


def test_license_faa_and_dod():
    faa = sl.evaluate(sl.LicenseRecord("AC 20-115D", instrument="us_gov_public"))
    assert (faa.publisher, faa.storage, faa.ai_use) == ("faa", "shared_server", "allowed") and not faa.needs_review
    dod_a = sl.evaluate(sl.LicenseRecord("MIL-STD-810H", instrument="us_gov_public", distribution="A"))
    assert (dod_a.publisher, dod_a.storage, dod_a.ai_use) == ("dod", "shared_server", "allowed")
    for dist in ("", "B", "C", "F"):
        closed = sl.evaluate(sl.LicenseRecord("MIL-STD-810H", instrument="us_gov_public", distribution=dist))
        assert closed.storage == "metadata_only" and closed.ai_use == "prohibited", dist
    # 公開の印は FAA・DoD だけ。購入品の ISO には効かない
    iso = sl.evaluate(sl.LicenseRecord("ISO 9001:2015", instrument="us_gov_public"))
    assert iso.storage == "metadata_only" and iso.ai_use == "prohibited"
    assert sl.evaluate(sl.LicenseRecord("ISO 9001:2015", instrument="purchase")).ai_use == "prohibited"


def test_intake_makes_us_public_not_protected(tmp_path):
    from app.knowledge import standards, store

    standards.ensure_collection()
    adm = intake.admit("standards", sl.LicenseRecord("AC 20-115D", instrument="us_gov_public"))
    assert adm.sensitivity == "public" and adm.policy["protected"] is False and adm.store_fulltext and adm.ai_use == "allowed"
    iso = intake.admit("standards", sl.LicenseRecord("ISO 9001:2015", instrument="purchase"))
    assert iso.policy["protected"] is True and not iso.store_fulltext
    closed = intake.admit("standards", sl.LicenseRecord("MIL-STD-810H", instrument="us_gov_public", distribution="C"))
    assert closed.policy["protected"] is True and not closed.store_fulltext
    assert store.find_collection("standards") is not None


FAA_LIST = """<table><tbody><tr><td> 20-115D </td><td><a href="/regulations_policies/advisory_circulars/index.cfm/go/document.information/documentID/1032046" data-x="1"> Airborne Software </a>
<div class="small lineClamp"><p>Describes means of compliance.</p></div></td><td><span> Active </span></td><td> AIR-134 </td><td> 2017-07-21 </td></tr>
<tr><td> 20-115C </td><td><a href="/regulations_policies/advisory_circulars/index.cfm/go/document.information/documentID/22000"> Old </a></td><td><span class="alert"> Cancelled </span></td><td> AIR-1 </td><td> 2013-07-19 </td></tr></tbody></table>"""
FAA_ORDER = """<tbody><tr><td> Order </td><td> 8110.4C </td><td><a href="/regulations_policies/orders_notices/index.cfm/go/document.information/documentID/15172"> Type Certification </a></td><td><span> Active </span></td><td> AIR-600 </td><td> 2005-10-12 </td></tr></tbody>"""
FAA_DETAIL = """<article><dl class="documentInfoList"><dt>Number</dt><dd>20-115D</dd><dt>Title</dt><dd>Airborne Software<wbr>( )</dd><dt>Status</dt><dd>Active</dd>
<dt>Date issued</dt><dd>2017-07-21</dd><dt>Description</dt><dd><p>Means of compliance.</p></dd><dt>Content</dt><dd><ul><li><a href="https://www.faa.gov/documentLibrary/media/Advisory_Circular/AC_20-115D.pdf">AC 20-115D</a></li></ul></dd></dl></article>"""


def test_parse_faa():
    rows = ps.parse_faa_list(FAA_LIST)
    assert [(r["number"], r["doc_id"], r["status"], r["date"]) for r in rows] == [
        ("20-115D", "1032046", "Active", "2017-07-21"), ("20-115C", "22000", "Cancelled", "2013-07-19")]
    assert rows[0]["description"] == "Describes means of compliance."
    order = ps.parse_faa_list(FAA_ORDER)[0]
    assert (order["kind"], order["number"], ps.faa_designation(order["kind"], order["number"])) == ("Order", "8110.4C", "FAA Order 8110.4C")
    info = ps.parse_faa_detail(FAA_DETAIL, "https://www.faa.gov/x")
    assert info["Number"] == "20-115D" and info["pdfs"] == ["https://www.faa.gov/documentLibrary/media/Advisory_Circular/AC_20-115D.pdf"]
    assert ps.faa_query_kind("AC 20-115D") == ("ac", "20-115D") and ps.faa_query_kind("FAA Order 8110.4C") == ("order", "8110.4C")


ASSIST_RESULT = """<table><tr><td><a href='./qsDocDetails.aspx?ident_number=35978' title='x'>Y</a></td><td><a href='./qsDocDetails.aspx?ident_number=35978' title='x'><font>MIL-STD-810</font>H(1)</a></td>
<td>A</td><td>ENVR</td><td>18-May-2022</td><td>Environmental Engineering</td></tr></table>"""
ASSIST_DETAIL = """<body> Document ID: MIL-STD-810 Scroll Title: Environmental Tests Scope: This Standard contains guidance. Status: Active Document Date: 18-MAY-2022
<table><tr><td><a href="javascript:spawnPDFWindow('./ImageRedirector.aspx?token=5777493.35978',5777493);">x</a></td><td>Revision H Change 1 (change incorporated)</td><td>A</td><td>18-MAY-2022</td><td>1107</td><td>33738.2 KB</td></tr>
<tr><td><a href="javascript:spawnPDFWindow('./ImageRedirector.aspx?token=2980430.35978',2980430);">x</a></td><td>Revision G</td><td>A</td><td>31-OCT-2008</td><td>804</td><td>24482.4 KB</td></tr></table></body>"""


def test_parse_assist():
    rows = ps.parse_assist_results(ASSIST_RESULT)
    assert rows[0]["ident"] == "35978" and ps.split_assist_id(rows[0]["doc_id"]) == ("MIL-STD-810", "H")
    info = ps.parse_assist_details(ASSIST_DETAIL)
    assert info["doc_id"] == "MIL-STD-810" and info["title"] == "Environmental Tests" and info["status"] == "Active"
    assert [r["token"] for r in info["revisions"]] == ["5777493.35978", "2980430.35978"] and info["revisions"][0]["pages"] == 1107
    assert ps._assist_rev_letter("Revision H Change 1 (change incorporated)") == "H"
    assert ps._assist_date_iso("18-MAY-2022") == "2022-05-18"


def test_assist_skips_notices():
    assert ps._is_full_text("Revision F Change 1 (change incorporated)") and ps._is_full_text("Revision F")
    assert not ps._is_full_text("Revision F Notice 4 - Validation") and not ps._is_full_text("Revision B Notice 7 - Cancellation")
    assert not ps._is_full_text("Revision B Change Notice 4")


def test_assist_refuses_non_a(monkeypatch):
    page = ASSIST_DETAIL.replace("<td>A</td><td>18-MAY-2022", "<td>C</td><td>18-MAY-2022")

    class Fake(ps.Session):
        def __init__(self):
            self.n = 0

        async def get(self, url, **kw):
            self.n += 1
            return 200, {}, page.encode(), url

    fake = Fake()
    with pytest.raises(ps.PublicStandardError, match="配布区分 C"):
        asyncio.run(ps.assist_document(fake, "35978"))
    assert fake.n == 1      # PDF の入口へは進まない


def test_export_mark_and_summary_json():
    assert kps.EXPORT_MARK.search("WARNING - This document contains technical data whose export is restricted (ITAR)")
    assert kps.EXPORT_MARK.search("DISTRIBUTION STATEMENT C: Distribution authorized to U.S. Government agencies")
    assert not kps.EXPORT_MARK.search("DISTRIBUTION STATEMENT A. Approved for public release")
    got = kps.parse_summary('<think>x</think>```json\n{"summary":"要約","scope":"","title_ja":"題"}\n```')
    assert got == {"summary": "要約", "scope": "", "title_ja": "題"}
    with pytest.raises(ValueError):
        kps.parse_summary("no json")


def test_register_does_not_refuse_long_documents():
    """利用者の依頼（2026-12-02）「何がきても全ページ読めるようにして」。MIL-STD-810H（1,107 ページ）が登録の段の
    古い 400 ページの確認で拒まれていた（pdf_ingest の上限は #871 で外したが、この段に別の確認が残っていた）。"""
    import inspect

    from app.knowledge import public_standards

    assert not hasattr(public_standards, "MAX_PAGES")
    assert "取り込みの上限を超えます" not in inspect.getsource(public_standards.register_doc)


def test_public_standards_describe_figures_with_local_vlm():
    """利用者（2026-12-02）「公開規格は VLM 有効にして」。登録の段と表の読み直しの Job で図の説明（手元の VLM）を切らない。
    VLM に渡すかの最後の判定は従来どおり（登録は ingest の embed_allowed、読み直しは vlm_permitted_doc で blocked を飛ばす）。"""
    import inspect

    from app.knowledge import public_standards
    from app.knowledge.reader import refresh

    assert "describe_figures=True" in inspect.getsource(public_standards.register_doc)
    assert "_reingest(ref, True" in inspect.getsource(refresh.run_job)
