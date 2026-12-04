"""本の章の一覧（目次 meta.book.toc から。2026-12-04 利用者「本の詳細画面で章ごとに読めるように」）。

目次（題名・ページ・階層）から、章ごとの範囲を本文の文字位置（start・end）とページ（first・last）で出す。
画面はこの範囲で、軽量な原本のページ・原文と訳（GET /documents/{ref}/translation の start・end）・章ごとの「全文を訳す」
（POST /translate-queue の start・end）へ移る。範囲の訳し方・キューは translate_queue / doc_translate の 1 本のまま（ここは範囲を出すだけ）。
- PDF: 目次のページ → 本文の〔p.N〕の印。章の終わりは「次の同じ（か上の）階層の項目の前のページ」。
- EPUB: 本文は「題名\n本文」を章ごとに並べて保存している（ingest_epub）ので、題名を順に探して位置を出す。
目次の無い本（chapters が空）は章を作らない（画面は章の欄を出さない）。
"""
from __future__ import annotations

import re

from app.knowledge import documents

PAGE_MARK = re.compile(r"〔p\.(\d+)〕\n")
MAX_CHAPTERS = 600


def _pdf(toc: list[dict], text: str, page_count: int) -> list[dict]:
    marks = [(m.start(), int(m.group(1))) for m in PAGE_MARK.finditer(text)]
    if not marks:
        return []
    entries = [t for t in toc if isinstance(t.get("page"), int) and t["page"] >= 1 and str(t.get("title") or "").strip()]
    pages = [p for _, p in marks]
    last_page = max(page_count or 0, max(pages))

    def offset_of(page: int) -> int:
        """そのページ以降で最初の印の位置（そのページが空で印が無くても次のページから）。"""
        for pos, p in marks:
            if p >= page:
                return pos
        return len(text)

    out = []
    for i, t in enumerate(entries):
        level = int(t.get("level") or 1)
        nxt = next((u for u in entries[i + 1:] if int(u.get("level") or 1) <= level and u["page"] > t["page"]), None)
        first = min(t["page"], last_page)
        last = max(first, (nxt["page"] - 1) if nxt else last_page)
        # 同じページから始まる次の項目があるとき（1 ページに 2 つの章）は、次の項目の位置までではなく次のページ手前までにする
        start, end = offset_of(first), offset_of(last + 1)
        out.append({"title": str(t["title"]).strip()[:200], "level": level, "first": first, "last": last, "start": start, "end": end})
    return out


def _epub(toc: list[dict], text: str) -> list[dict]:
    out, pos = [], 0
    found: list[tuple[str, int]] = []
    for t in toc:
        title = str(t.get("title") or "").strip()
        if not title:
            continue
        at = text.find(title + "\n", pos)
        if at < 0:
            continue
        found.append((title, at))
        pos = at + len(title)
    for i, (title, at) in enumerate(found):
        end = found[i + 1][1] if i + 1 < len(found) else len(text)
        out.append({"title": title[:200], "level": 1, "first": None, "last": None, "start": at, "end": end})
    return out


def build(ref: str) -> dict:
    """{chapters: [{i, title, level, first, last, start, end, chars}], page_count, format}。目次が無ければ chapters は空。"""
    doc = documents.get_document(ref)
    meta = doc["meta"] or {}
    toc = [t for t in ((meta.get("book") or {}).get("toc") or []) if isinstance(t, dict)][:MAX_CHAPTERS]
    if not toc:
        return {"chapters": [], "page_count": 0, "format": ""}
    text = documents.document_text(ref)
    is_epub = bool(meta.get("epub")) and not (meta.get("pdf") or {}).get("page_count")
    page_count = int((meta.get("pdf") or {}).get("page_count") or 0)
    rows = _epub(toc, text) if is_epub else _pdf(toc, text, page_count)
    chapters = [{"i": i, **row, "chars": max(0, row["end"] - row["start"])} for i, row in enumerate(rows, 1)]
    return {"chapters": chapters, "page_count": page_count, "format": "epub" if is_epub else "pdf"}
