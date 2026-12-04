"""pdfium を複数スレッドから同時に呼ばない（knowledge/pdfium_guard.py）。

目的: プロセス内で pdfium を呼ぶ所（render_region・render_page_image・vector_paths・pdf_toc・pdf_info・digitize.render）を
スレッドから同時に呼んでも、pdfium の中は常に 1 本しか入らず、落ちないこと。
根拠: pypdfium2 の公式の説明は「PDFium はスレッド安全でない。別の文書でも複数のスレッドから同時に呼べない」。
試験を並行に流すとまれに Segfault した（本番ではサーバーごと落ちる恐れ。2026-12-04）。
並列の速さ（#925 の表の VLM 同時 4 本）は描画の別プロセス（render_region_async）が担うので、プロセス内のロックでは落ちない。
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

pytest.importorskip("pypdfium2")
pytest.importorskip("pdfplumber")
pytest.importorskip("PIL")

from app.knowledge import docextract, pdf_tables  # noqa: E402
from app.knowledge.reader import book, digitize  # noqa: E402
from tests.test_docextract import _pdf, _text  # noqa: E402


@pytest.fixture
def pdf_path(tmp_path):
    p = tmp_path / "t.pdf"
    p.write_bytes(_pdf([_text(60, 700, 12, "Hello pdfium"), _text(60, 700, 12, "Second page")]))
    return p


def _calls(pdf_path):
    return [
        lambda: pdf_tables.render_region(pdf_path, 1, [50, 50, 300, 200]),
        lambda: docextract.render_page_image(pdf_path, 2),
        lambda: digitize.vector_paths(pdf_path, 1),
        lambda: digitize.render(pdf_path, 1),
        lambda: book.pdf_toc(pdf_path),
        lambda: book.pdf_info(pdf_path),
    ]


def test_never_two_threads_inside_pdfium_at_once(pdf_path, monkeypatch):
    """PdfDocument を開いてから閉じるまでに別のスレッドが入らない（入った数の最大が 1）。"""
    import pypdfium2

    real = pypdfium2.PdfDocument
    state = {"now": 0, "max": 0}
    guard = threading.Lock()

    class Spy(real):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            with guard:
                state["now"] += 1
                state["max"] = max(state["max"], state["now"])
            time.sleep(0.01)  # 重なりやすくする

        def close(self):
            with guard:
                state["now"] -= 1
            super().close()

    monkeypatch.setattr(pypdfium2, "PdfDocument", Spy)
    calls = _calls(pdf_path) * 4
    with ThreadPoolExecutor(8) as ex:
        for f in [ex.submit(c) for c in calls]:
            f.result()
    assert state["max"] == 1


def test_many_threads_do_not_crash_and_give_results(pdf_path):
    """実物の pdfium を 16 本から同時に叩いても落ちず、結果が返る（落ちたら試験の process ごと死ぬ）。"""
    with ThreadPoolExecutor(16) as ex:
        results = [f.result() for f in [ex.submit(c) for c in _calls(pdf_path) * 8]]
    assert results[0][:4] == b"\x89PNG"
    assert results[1][:4] == b"RIFF"
