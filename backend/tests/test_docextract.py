"""文書の構造の取り出し・軽量化・再構成（knowledge/docextract.py・docview.py）。

目的（利用者 2026-12-02「特許・規格の公開文書から画像・文章・表・グラフを抽出して軽量化し、軽量な原本として
再構成できることを目視で確認したい。取り込んだ情報が関連して取得・再利用できることを確認したい」）:
- 見出し・段落・表（行列）・図（グラフは軸の文字つき）を座標つきで取り出し、図は WebP で軽くすること。
- 軽い部品だけから、ページごとに元の位置へ並べた HTML を組み直せること（文字は必ずエスケープ）。
- 表・図の説明が検索の断片になり、locator（ページ・表の id・座標）つきで引けること。
- 保存した文書から API で、再構成のページ・元のページ・表（JSON/CSV）を取れること。
根拠: docs/HANDOFF-knowledge-platform.md（R2-5 の bbox・WebP・レイアウト解析）。実際の特許・規格での測定は
~/ControlDeck-評価/2026-12-02-特許・規格の文書の抽出と再構成.md。
"""
from __future__ import annotations

import asyncio
import json
import shutil
import zlib

import pytest

pytest.importorskip("pdfplumber")
pytest.importorskip("pypdfium2")
pytest.importorskip("PIL")

from app.config import data_dir  # noqa: E402
from app.knowledge import docextract, docview, ingest, store  # noqa: E402
from tests.conftest import CSRF_HEADERS  # noqa: E402


@pytest.fixture(autouse=True)
def fresh():
    from app.knowledge import storage

    shutil.rmtree(data_dir() / "knowledge", ignore_errors=True)
    storage.config_path().unlink(missing_ok=True)
    storage._cache = None
    store._schema_ready.clear()
    docview._page_webp.cache_clear()
    yield
    store._schema_ready.clear()


def _text(x, y, size, s, font="F1"):
    return f"BT /{font} {size} Tf {x} {y} Td ({s}) Tj ET\n"


def _page_ops() -> str:
    ops = _text(60, 780, 18, "2 Voltage Levels", "F2")
    ops += _text(60, 750, 11, "The inverter test uses the voltage levels listed in Table 1 and shown in Figure 1.")
    ops += _text(60, 735, 11, "Each level is applied for ten seconds before the next level starts.")
    ops += _text(60, 690, 11, "Table 1: Voltage levels")
    # 罫線の表（3 列 × 3 行）
    x0, y0, cw, rh = 60, 600, 100, 22
    for r in range(4):
        ops += f"{x0} {y0 + r * rh} m {x0 + 3 * cw} {y0 + r * rh} l S\n"
    for c in range(4):
        ops += f"{x0 + c * cw} {y0} m {x0 + c * cw} {y0 + 3 * rh} l S\n"
    cells = [["Level", "Voltage", "Time"], ["L1", "3.3 V", "10 s"], ["L2", "5.0 V", "20 s"]]
    for r, row in enumerate(cells):
        for c, cell in enumerate(row):
            ops += _text(x0 + c * cw + 6, y0 + (2 - r) * rh + 7, 10, cell)
    # 棒グラフ（線と矩形の固まり）+ 軸の数字
    gx, gy = 80, 330
    ops += f"{gx} {gy} m {gx + 300} {gy} l S\n{gx} {gy} m {gx} {gy + 150} l S\n"
    for i in range(6):
        ops += f"{gx + 20 + i * 45} {gy} 30 {40 + i * 15} re S\n"
        ops += _text(gx + 22 + i * 45, gy - 14, 8, str(i * 10))
    for i in range(4):
        ops += _text(gx - 24, gy + i * 40, 8, str(i * 5))
    ops += _text(60, 300, 10, "Figure 1: Voltage curve of the inverter")
    return ops


def _pdf(ops_pages: list[str]) -> bytes:
    objs: list = ["<< /Type /Catalog /Pages 2 0 R >>", ""]
    kids = []
    font1, font2 = len(ops_pages) * 2 + 3, len(ops_pages) * 2 + 4
    for i, ops in enumerate(ops_pages):
        page_no, content_no = 3 + i * 2, 4 + i * 2
        kids.append(f"{page_no} 0 R")
        stream = zlib.compress(ops.encode())
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 {font1} 0 R /F2 {font2} 0 R >> >> "
                    f"/Contents {content_no} 0 R >>")
        objs.append((f"<< /Length {len(stream)} /Filter /FlateDecode >>\nstream\n", stream))
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(ops_pages)} >>"
    objs.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    objs.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, obj in enumerate(objs, 1):
        offsets.append(len(out))
        if isinstance(obj, tuple):
            out += f"{n} 0 obj\n{obj[0]}".encode() + obj[1] + b"\nendstream\nendobj\n"
        else:
            out += f"{n} 0 obj\n{obj}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


@pytest.fixture
def sample(tmp_path):
    path = tmp_path / "spec.pdf"
    path.write_bytes(_pdf([_page_ops()]))
    return path


def test_extract_heading_paragraph_table_and_graph(sample):
    result = docextract.extract(sample)
    blocks = result.layout["pages"][0]["blocks"]
    kinds = [b["t"] for b in blocks]
    assert kinds.count("table") == 1 and kinds.count("figure") == 1 and "heading" in kinds
    heading = next(b for b in blocks if b["t"] == "heading")
    assert heading["text"] == "2 Voltage Levels" and heading["level"] == 1
    table = next(b for b in blocks if b["t"] == "table")
    assert table["rows"] == [["Level", "Voltage", "Time"], ["L1", "3.3 V", "10 s"], ["L2", "5.0 V", "20 s"]]
    fig = next(b for b in blocks if b["t"] == "figure")
    assert fig["kind"] == "graph" and "Figure 1" in fig["caption"] and "20" in fig["axis_text"]
    # 図は WebP（RIFF....WEBP）。表・図の中の文字は本文へ重ねて出さない
    assert result.figures[fig["id"]][8:12] == b"WEBP"
    assert not any("3.3 V" in b.get("text", "") for b in blocks if b["t"] in ("text", "heading"))
    assert any("ten seconds" in b["text"] for b in blocks if b["t"] == "text")


def test_search_passages_carry_page_table_id_and_bbox(sample):
    passages = docextract.search_passages(docextract.extract(sample).layout)
    table = next(p for p in passages if p["locator"]["kind"] == "table")
    assert "Table 1: Voltage levels" in table["text"] and "| L2 | 5.0 V | 20 s |" in table["text"]
    assert table["locator"]["page"] == 1 and table["locator"]["id"] == "t1" and len(table["locator"]["bbox"]) == 4
    fig = next(p for p in passages if p["locator"]["kind"] == "figure_caption")
    assert "グラフ" in fig["text"] and "Voltage curve" in fig["text"]


def test_rebuild_html_escapes_text_and_places_blocks(sample):
    layout = docextract.extract(sample).layout
    layout["pages"][0]["blocks"].append({"t": "text", "bbox": [10, 10, 100, 20], "size": 10, "text": "<script>alert(1)</script>",
                                         "lines": [[10, 10, 100, 20, "<script>alert(1)</script>"]]})
    for mode in ("layout", "flow"):
        html = docextract.rebuild_html(layout, 1, mode=mode, fig_url=lambda fid: f"/img/{fid}")
        assert "<script>" not in html and "&lt;script&gt;" in html
        assert "<table" in html and "3.3 V" in html and 'src="/img/p1f1"' in html
    placed = docextract.rebuild_html(layout, 1, fig_url=lambda fid: None)
    assert 'data-page="1"' in placed and "left:" in placed and "aspect-ratio:595.0/842.0" in placed
    with pytest.raises(ValueError):
        docextract.rebuild_html(layout, 9, fig_url=lambda fid: None)


def test_light_weight_webp_is_smaller_than_png():
    from PIL import Image
    import io

    img = Image.new("RGB", (1600, 1200), "white")
    for x in range(0, 1600, 40):
        for y in range(100, 1100):
            img.putpixel((x, y), (0, 0, 0))
    png = io.BytesIO()
    img.save(png, "PNG")
    webp = docextract.to_webp(img)
    assert webp[8:12] == b"WEBP" and len(webp) < len(png.getvalue())
    assert Image.open(io.BytesIO(webp)).width == docextract.FIG_MAX_WIDTH


def test_docling_output_is_converted_to_the_same_layout():
    doc = {"pages": {"1": {"size": {"width": 600, "height": 800}}},
           "texts": [{"label": "section_header", "level": 1, "text": "1 Scope",
                      "prov": [{"page_no": 1, "bbox": {"l": 50, "t": 750, "r": 200, "b": 730, "coord_origin": "BOTTOMLEFT"}}]},
                     {"label": "text", "text": "Body.", "prov": [{"page_no": 1, "bbox": {"l": 50, "t": 700, "r": 300, "b": 680, "coord_origin": "BOTTOMLEFT"}}]}],
           "tables": [{"data": {"num_rows": 1, "num_cols": 2, "table_cells": [
               {"start_row_offset_idx": 0, "end_row_offset_idx": 1, "start_col_offset_idx": 0, "end_col_offset_idx": 1, "text": "a"},
               {"start_row_offset_idx": 0, "end_row_offset_idx": 1, "start_col_offset_idx": 1, "end_col_offset_idx": 2, "text": "b"}]},
                       "prov": [{"page_no": 1, "bbox": {"l": 50, "t": 600, "r": 300, "b": 500, "coord_origin": "BOTTOMLEFT"}}]}],
           "pictures": []}
    layout = docextract.from_docling(doc)
    page = layout["pages"][0]
    assert [b["t"] for b in page["blocks"]] == ["heading", "text", "table"]
    assert page["blocks"][0]["bbox"] == [50, 50, 200, 70] and page["blocks"][2]["rows"] == [["a", "b"]]
    assert "<h2" in docextract.rebuild_html(layout, 1, mode="flow", fig_url=lambda f: None)


def test_ingest_saves_layout_and_search_finds_the_table(sample, monkeypatch):
    async def no_embed(chunks, collection):
        return "", False

    monkeypatch.setattr(ingest, "_embed", no_embed)
    store.create_collection("docs")
    result = asyncio.run(ingest.ingest_pdf("docs", sample, title="Spec", describe_figures=False))
    ref = f"general:{result['doc_id']}"
    assert result["pdf"]["layout"]["blocks"]["table"] == 1
    roles = sorted(a["role"] for a in docview._assets(ref))
    assert "layout" in roles and "layout_figure" in roles and "original" in roles
    # 表の値が検索で（表の断片として）引ける
    hits = store.search(["docs"], "5.0 V Voltage levels", mode="fulltext")
    assert any(h["locator"].get("kind") == "table" and h["locator"]["page"] == 1 for h in hits)
    summary = docview.summary(ref)
    assert summary["pages"][0]["tables"] == 1 and summary["pages"][0]["figures"] == 1
    assert docview.tables(ref)[0]["rows"][1] == ["L1", "3.3 V", "10 s"]
    assert docview.original_page_webp(ref, 1)[8:12] == b"WEBP"
    with pytest.raises(ValueError):
        docview.original_page_webp(ref, 5)
    # 作り直し（後付け）しても同じ構造・資産は 1 組だけ
    again = docview.build(ref)
    assert again["figures"] == 1 and sum(1 for a in docview._assets(ref) if a["role"] == "layout") == 1


def test_layout_api(admin_client, sample, monkeypatch):
    async def no_embed(chunks, collection):
        return "", False

    monkeypatch.setattr(ingest, "_embed", no_embed)
    store.create_collection("docs")
    result = asyncio.run(ingest.ingest_pdf("docs", sample, title="Spec", describe_figures=False))
    ref = f"general:{result['doc_id']}"
    base = f"/api/v1/knowledge/documents/{ref}"
    assert admin_client.get(f"{base}/layout").json()["layout"]["pages"][0]["tables"] == 1
    page = admin_client.get(f"{base}/pages/1/rebuilt?mode=layout").json()
    assert "3.3 V" in page["html"] and "dx-pg" in page["css"] and "/api/v1/knowledge/assets/" in page["html"]
    assert admin_client.get(f"{base}/pages/1/rebuilt?mode=bad").status_code == 422
    assert admin_client.get(f"{base}/pages/7/rebuilt").status_code == 404
    original = admin_client.get(f"{base}/pages/1/original.webp")
    assert original.status_code == 200 and original.content[8:12] == b"WEBP"
    assert admin_client.get(f"{base}/pages/9/original.webp").status_code == 404
    table = admin_client.get(f"{base}/tables/t1").json()
    assert table["rows"][2] == ["L2", "5.0 V", "20 s"]
    csv = admin_client.get(f"{base}/tables/t1?format=csv")
    assert csv.status_code == 200 and "L2,5.0 V,20 s" in csv.text
    assert admin_client.get(f"{base}/tables/t9").status_code == 404
    figs = admin_client.get(f"{base}/figures").json()["figures"]
    assert figs[0]["kind"] == "graph" and figs[0]["url"].startswith("/api/v1/knowledge/assets/")
    # 画像の本体は WebP のまま返る
    assert admin_client.get(figs[0]["url"]).headers["content-type"] == "image/webp"
    built = admin_client.post(f"{base}/layout", headers=CSRF_HEADERS)
    assert built.status_code == 201 and built.json()["figures"] == 1
    assert json.loads(json.dumps(built.json()))["tables"] if "tables" in built.json() else True


def test_rfc_references_become_standard_identifiers():
    """特許・規格の本文の「RFC nnnn」を規格の識別子にし、文書どうしを結べるようにする（2000 番台は年として捨てない）。"""
    from app.knowledge import biblio

    values = [i.value for i in biblio.extract("See RFC 9293, RFC9000 and RFC 2045; also ITU-T T.81.") if i.scheme == "standard"]
    assert values == ["rfc 9293", "rfc 9000", "rfc 2045", "itu-t t. 81"]
