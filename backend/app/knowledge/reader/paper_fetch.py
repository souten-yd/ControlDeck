"""論文の取得（open access の PDF）。OpenAlex の書誌（sources.openalex が pdf_url・oa_license を付ける）の PDF を、Web 収集の関所
（robots・egress の検査。web_collector/fetch.fetch_pdf）で取り、知識の入口（register.ingest_file）へ渡す。別の取得の道は作らない。
ライセンスの手がかり（oa_license が CC 系）は入口へ渡すだけで、扱いの判定は intake（register.admit_for）。"""
from __future__ import annotations

import tempfile
from pathlib import Path

from app.config import data_dir


async def fetch_and_ingest(collection: str, pdf_url: str, *, oa_license: str = "", title: str = "", job=None) -> dict:
    from app.knowledge.reader import register
    from app.web_collector import fetch

    data = await fetch.fetch_pdf(pdf_url)
    tmp_root = data_dir() / "tmp" / "papers"
    tmp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
        path = Path(tmp) / "paper.pdf"
        path.write_bytes(data)
        hint = oa_license if oa_license.lower().startswith("cc") else ""
        return await register.ingest_file(collection, path, title=title, license_hint=hint or None, job=job)
