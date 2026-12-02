"""種類ごとの違い（profile）の登録表。**種類ごとに違うのはここだけ**（項目の取り出し・断片の分け方・要約の指示）。
patent（patent_meta・biblio）・standard（public_standards・条項で分ける）・paper・book・general。足すのはこの表 1 か所。
扱いの判定（守る資料か・VLM／LLM／クラウド／Noesis へ渡すか）は profile に持たない（intake の方針 meta.policy を後の段が読む）。"""
from __future__ import annotations

import asyncio
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

from app.config import data_dir


@dataclass(frozen=True)
class Profile:
    name: str
    chunker: str = "paragraph"                       # paragraph / clause / chapter
    fields: Callable[..., Awaitable[dict]] | None = None   # async (path, body, extracted) -> {"meta": {...}, "title_add": str}
    summary_prompt: Callable | None = None           # (doc, text, headings) -> str（要約の指示）
    label: str = ""


async def _patent_fields(path: Path, body: str, extracted=None) -> dict:
    biblio = await patent_biblio(path, body)
    return {"meta": {"biblio": biblio}, "title_add": biblio.get("title") or ""}


async def patent_biblio(path: Path, body: str) -> dict:
    """公報の書誌。1 ページ目の書誌が画像で文字が無い公報は、1 ページ目だけ OCR して読む（本文は文字のまま）。"""
    from app.knowledge import biblio, pdf_ingest

    fields = biblio.patent_fields(body)
    fields["source"] = "rule_extract"
    if biblio.has_front_page(body) or not shutil.which("tesseract"):
        return fields
    png = await pdf_ingest.render_page(path, 1, dpi=200)
    if png is None:
        return fields
    tmp_root = data_dir() / "tmp" / "pdf"
    tmp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
        image = Path(tmp) / "front.png"
        image.write_bytes(png)
        code, out, _ = await pdf_ingest._run("tesseract", str(image), "-", "-l", "jpn+eng", timeout=180)
    if code != 0:
        return fields
    ocr = biblio.patent_fields(out.decode("utf-8", "replace") + "\n" + body)
    merged = {k: (fields[k] or ocr.get(k)) for k in fields if k != "source"}
    merged["source"] = "ocr_extract" if merged != {k: fields[k] for k in merged} else "rule_extract"
    return merged


async def _paper_fields(path: Path, body: str, extracted=None) -> dict:
    from app.knowledge.reader import paper

    words = await asyncio.to_thread(paper.first_page_words, path) if path.suffix.lower() == ".pdf" else []
    f = await asyncio.to_thread(paper.fields, body, words)
    return {"meta": {"paper": f}, "title": f["title"]}


async def _book_fields(path: Path, body: str, extracted=None) -> dict:
    from app.knowledge.reader import book

    toc = await asyncio.to_thread(book.pdf_toc, path) or book.toc_from_text(body)
    f = book.fields(body, toc=toc, pdf_meta=await asyncio.to_thread(book.pdf_info, path))
    return {"meta": {"book": f}, "title": f["title"], "toc": toc}


def _standard_prompt(doc: dict, text: str, headings: list[str]) -> str:
    from app.knowledge import public_standards

    return public_standards.summary_prompt(doc, text, headings)


def _generic_prompt(doc: dict, text: str, headings: list[str]) -> str:
    head = "\n".join(f"- {h}" for h in headings[:60])
    kind = (doc["meta"].get("reader") or {}).get("profile", "")
    label = {"paper": "論文", "book": "本"}.get(kind, "文書")
    return (f"{label}: {doc.get('title', '')}\n\n見出し:\n{head or '（取れませんでした）'}\n\n冒頭の本文:\n{text}\n\n"
            "次の JSON だけを返してください（前後に文章を付けない）。\n"
            '{"summary": "日本語 3〜6 文。何の文書か・主な内容・結論",\n "scope": "日本語 1〜3 文。対象・条件。書かれていなければ空文字",\n "title_ja": "題名の日本語訳（短く）"}')


PROFILES: dict[str, Profile] = {p.name: p for p in (
    Profile("patent", "paragraph", _patent_fields, None, "特許"),
    Profile("standard", "clause", None, _standard_prompt, "規格"),
    Profile("paper", "paragraph", _paper_fields, _generic_prompt, "論文"),
    Profile("book", "chapter", _book_fields, _generic_prompt, "本"),
    Profile("general", "paragraph", None, _generic_prompt, "一般"),
)}
# 資料集の種類 → profile
BY_COLLECTION_KIND = {"patent": "patent", "generic": "patent", "paper": "paper", "book": "book"}


def profile_for(collection_kind: str, *, clauses: bool = False, explicit: str | None = None) -> Profile:
    if explicit:
        return PROFILES[explicit]
    if clauses:
        return PROFILES["standard"]
    return PROFILES[BY_COLLECTION_KIND.get(collection_kind, "general")]


def chunks(profile: Profile, body: str, *, toc: list[dict] | None = None, page_count: int = 0):
    """断片（store.NewChunk）。chapter は目次の章ごと（章の題を locator に持つ）。"""
    from app.knowledge import ingest, store

    if profile.chunker == "clause":
        return ingest.clause_chunks(body)
    if profile.chunker == "chapter":
        from app.knowledge.reader import book

        ranges = book.chapter_ranges(toc or [], page_count)
        if len(ranges) >= 2:
            segs = ingest.PAGE_MARK.split(body)
            pages = {int(segs[i]): segs[i + 1] for i in range(1, len(segs), 2)}
            out = []
            for r in ranges:
                text = "\n\n".join(pages.get(p, "") for p in range(r["first"], r["last"] + 1)).strip()
                for part in ingest._split_paragraphs(text, 1200):
                    if part.strip():
                        out.append(store.NewChunk(text=part, locator={"chapter": r["title"], "page": r["first"]}))
            if out:
                return out
    return ingest.paragraph_chunks(body)


def summary_prompt_for(doc: dict, text: str, headings: list[str]) -> str:
    """要約の指示（文書の profile で変わる）。標準は規格の指示。"""
    name = ((doc.get("meta") or {}).get("reader") or {}).get("profile") or ("standard" if doc.get("shard") == "standards" else "general")
    prof = PROFILES.get(name) or PROFILES["general"]
    return (prof.summary_prompt or _generic_prompt)(doc, text, headings)
