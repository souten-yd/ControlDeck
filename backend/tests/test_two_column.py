"""2 段組みの PDF で、左右の段が 1 行につながらず、左の段 → 右の段の読み順になること。

目的（利用者 2026-12-04「軽量な原本で、2 段組みの PDF の左右の段が 1 行につながる・小さな大文字が割れる・(cid:N) が出る・
単語の間の空白が消える」）:
- 配置の抽出（docextract）: 左の段の行と右の段の同じ高さの行が 1 つの塊・1 行にならず、左の段の塊がすべて先・右の段が後。
  再構成の HTML（layout・flow の両方）も同じ順で、1 つの要素に左右の文が混ざらない。
- 文字の読み取り（pdf_ingest。検索の断片の元）: `pdftotext -layout` は左右の段を 1 行に並べるので、2 段組みのページだけ
  読み順の抽出へ替える。1 段組み・表のページは今までどおり（-layout）。
- clean_words: `(cid:N)` を出さない・頭文字だけ大きい小さな大文字（D EFINITION）を 1 語へ戻す・同じ大きさの単語は結合しない。
溝は実物の本に近い狭さ（約 10pt。旧実装は 26pt 未満の空きを同じ行とみなした）にしてある。
根拠: 公開文書に 2 段組みの PDF が手元に無いため、試験の中で 2 段組みの PDF を組み立てる（権利の問題が無い）。
"""
from __future__ import annotations

import asyncio
import shutil

import pytest

pytest.importorskip("pdfplumber")
pytest.importorskip("pypdfium2")
pytest.importorskip("PIL")

from app.knowledge import docextract, pdf_ingest  # noqa: E402
from tests.test_docextract import _pdf, _text  # noqa: E402

LEFT = ["Power electronics involves the study of", "electronic circuits intended to control",
        "the flow of electrical energy in many", "kinds of equipment found in homes",
        "and industry. These circuits handle", "power levels from a few watts up",
        "to many megawatts in large plants.", "Converters change voltage and current",
        "from one form into another with low", "loss and good control of the output."]
RIGHT = ["The second column describes thermal", "design of heat sinks used with the",
         "switching devices in a converter. A", "good design keeps junction heat low", 
         "so that the device lasts a long time", "under the rated load conditions in",
         "the field. Fans and liquid cooling are", "chosen from the loss that must go",
         "away, and from the room around the", "equipment where it will be installed."]


def _two_col_page(heading: bool = True) -> str:
    ops = ""
    if heading:
        ops += _text(60, 790, 16, "Chapter Title Across Both Columns", "F2")
    for i, (a, b) in enumerate(zip(LEFT, RIGHT)):
        y = 740 - i * 14
        ops += _text(60, y, 10, a)
        ops += _text(248, y, 10, b)
    return ops


@pytest.fixture
def two_col(tmp_path):
    path = tmp_path / "two.pdf"
    path.write_bytes(_pdf([_two_col_page()]))
    return path


def test_layout_blocks_do_not_join_left_and_right_columns(two_col):
    layout = docextract.extract(two_col, ocr=False).layout
    blocks = [b for b in layout["pages"][0]["blocks"] if b["t"] in ("text", "heading")]
    texts = [b["text"] for b in blocks]
    assert not any("electronic circuits" in t and "design of heat sinks" in t for t in texts)      # 同じ高さの左右が 1 つにつながらない
    for b in blocks:
        for ln in b.get("lines", []):
            assert "Chapter" in ln[4] or not (ln[0] < 200 and ln[2] > 248)                                              # 1 行が溝をまたがない
    joined = "\n".join(texts)
    assert joined.index("Converters change") < joined.index("The second column")                    # 左の段が先・右の段が後
    assert joined.index("Chapter Title") < joined.index("Power electronics")                         # 通しの題名は先頭


def test_rebuild_html_in_both_modes_keeps_columns_apart(two_col):
    layout = docextract.extract(two_col, ocr=False).layout
    flow = docextract.rebuild_html(layout, 1, fig_url=lambda _i: None, mode="flow")
    assert "electronic circuits" in flow and "design of heat sinks" in flow
    assert flow.index("loss and good control") < flow.index("The second column")
    for chunk in flow.split("<p>")[1:]:
        assert not ("electronic circuits" in chunk and "design of heat sinks" in chunk)
    lay = docextract.rebuild_html(layout, 1, fig_url=lambda _i: None, mode="layout")
    for el in lay.split("</p>"):
        assert not ("electronic circuits" in el and "design of heat sinks" in el)
    xs = [float(x) for x in __import__("re").findall(r"left:([\d.]+)%", lay)]
    assert max(xs) < 100 and all(x >= 0 for x in xs)                                                 # 枠の中に収まる


@pytest.mark.skipif(shutil.which("pdftotext") is None, reason="pdftotext が無い")
def test_text_stage_reads_two_column_page_in_reading_order(two_col):
    ex = asyncio.run(pdf_ingest.extract(two_col, ocr=False, images=False))
    text = ex.text
    assert pdf_ingest.is_two_column(__import__("subprocess").run(["pdftotext", "-layout", str(two_col), "-"], capture_output=True).stdout.decode())
    for a, b in zip(LEFT, RIGHT):
        assert a not in text or b not in text.split(a, 1)[1].split("\n", 1)[0]                        # 左の行の続きに右の行が来ない
    assert text.index("loss and good control") < text.index("The second column")


@pytest.mark.skipif(shutil.which("pdftotext") is None, reason="pdftotext が無い")
def test_single_column_page_is_not_treated_as_two_columns(tmp_path):
    ops = "".join(_text(60, 780 - i * 14, 10, f"This is line {i} of a plain single column paragraph that runs wide across the page body")
                  for i in range(20))
    path = tmp_path / "one.pdf"
    path.write_bytes(_pdf([ops]))
    layout_txt = __import__("subprocess").run(["pdftotext", "-layout", str(path), "-"], capture_output=True).stdout.decode()
    assert not pdf_ingest.is_two_column(layout_txt)
    blocks = [b for b in docextract.extract(path, ocr=False).layout["pages"][0]["blocks"] if b["t"] == "text"]
    assert any("line 0" in b["text"] and "line 3" in b["text"] for b in blocks)                       # 1 段組みは 1 つの段落のまま


def _w(text, x0, x1, size, top=100.0):
    return {"text": text, "x0": x0, "x1": x1, "top": top, "bottom": top + size, "size": size}


def test_clean_words_drops_cid_and_merges_small_caps_only():
    words = [_w("(cid:2)", 10, 16, 8, 50), _w("c", 20, 25, 8, 50),
             _w("D", 10, 18, 10), _w("EFINITION", 19, 80, 8),          # 頭文字だけ大きい小さな大文字
             _w("A", 100, 108, 10), _w("DOG", 112, 140, 10)]           # 同じ大きさ: 本物の空白
    out = [w["text"] for w in docextract.clean_words(words)]
    assert "(cid:2)" not in "".join(out) and "c" in out
    assert "DEFINITION" in out
    assert "A" in out and "DOG" in out
