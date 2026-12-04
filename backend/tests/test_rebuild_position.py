"""軽量な原本（位置どおり）の行の位置合わせ（行ごとに元の bbox の幅・高さを持つ）。

目的（利用者 2026-12-04「2 段組みは直ったが、文字の位置が少しずれる。行が元より横に長く、右の段へはみ出す」）:
- layout の各行に、元の bbox の幅（ページ幅に対する %・data-lw）と、bbox の高さに合わせた line-height を付ける。
  ブラウザのフォントの実幅は PDF と違うので、描いたあとの横の縮尺（scaleX）は frontend（fitRebuildLines）が測って付ける。
- 行の左端 + 幅がページの右端を越えず、2 段組みの左の段の行の右端が右の段の行の左端を越えない（溝を保つ）。
- flow（読む順）には位置の属性を付けない。
根拠: pdf.js のテキスト層と同じ考え方。2 段組みの PDF は test_two_column と同じく試験の中で作る（権利の問題が無い）。
実ブラウザでの幅・重なりの検査は frontend/e2e/knowledge-rebuild.spec.ts の評価用の試験。
"""
from __future__ import annotations

import re

import pytest

pytest.importorskip("pdfplumber")
pytest.importorskip("pypdfium2")
pytest.importorskip("PIL")

from app.knowledge import docextract  # noqa: E402
from tests.test_docextract import _pdf  # noqa: E402
from tests.test_two_column import _two_col_page  # noqa: E402


@pytest.fixture
def layout(tmp_path):
    path = tmp_path / "two.pdf"
    path.write_bytes(_pdf([_two_col_page()]))
    return docextract.extract(path, ocr=False).layout


def test_each_line_carries_original_width_and_stays_in_page(layout):
    html = docextract.rebuild_html(layout, 1, fig_url=lambda _i: None)
    items = re.findall(r'data-lw="([\d.]+)" style="left:([\d.]+)%;[^"]*line-height:([\d.]+)cqw', html)
    assert len(items) >= 20
    for lw, left, lh in items:
        assert float(left) + float(lw) <= 100.05                  # 枠の右端を越えない
        assert float(lh) > 0


def test_left_column_lines_end_before_right_column_starts(layout):
    html = docextract.rebuild_html(layout, 1, fig_url=lambda _i: None)
    rows = re.findall(r'data-lw="([\d.]+)" style="left:([\d.]+)%;top:([\d.]+)%', html)
    by_top: dict[str, list[tuple[float, float]]] = {}
    for lw, left, top in rows:
        by_top.setdefault(top, []).append((float(left), float(left) + float(lw)))
    two = [sorted(v) for v in by_top.values() if len(v) == 2]
    assert len(two) >= 8                                           # 左右が同じ高さの行
    for (l0, l1), (r0, _r1) in two:
        assert l1 <= r0 + 0.01                                     # 左の段の行は右の段の頭を越えない


def test_flow_mode_has_no_position_attributes(layout):
    flow = docextract.rebuild_html(layout, 1, fig_url=lambda _i: None, mode="flow")
    assert "data-lw" not in flow and "left:" not in flow


def test_original_line_rects_do_not_overlap(layout):
    """利用者の合格基準（行どうし・段どうしが重ならない）。元の bbox が重ならないので、bbox に収めれば重ならない。"""
    rects = [ln[:4] for p in layout["pages"] for b in p["blocks"] if b["t"] in ("text", "heading") for ln in b.get("lines", [])]
    assert len(rects) >= 20
    for i, a in enumerate(rects):
        for b in rects[i + 1:]:
            ho = min(a[2], b[2]) - max(a[0], b[0])
            vo = min(a[3], b[3]) - max(a[1], b[1])
            assert not (ho > 0.5 and vo > 0.5)
