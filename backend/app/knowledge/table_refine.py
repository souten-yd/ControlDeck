"""既に取り込まれている PDF の「読めない表」を読み直す Job（2026-12-02）。中身は読み取りハーネスの「読み直し」Job（reader/refresh.py）の
表の段だけ・VLM へ渡せる文書だけ（include_local=False）の薄い呼び出し。古い入口（POST /knowledge/tables/refine・試験）はこのまま動く。
- 対象: 方針（meta.policy）が VLM への画像の送信を許す PDF 文書（守る資料・購入した規格・local_only・方針の無い古い文書は対象外）。
- 冪等: 表の段の版（pdf_tables.RULES_VERSION）で読み直し済みで VLM が使えた文書は飛ばす。force で全部やり直す。
"""
from __future__ import annotations

from app.knowledge import pdf_tables
from app.knowledge.reader import refresh

STAGES = ("tables",)


def classify(row: dict, shard: str, force: bool = False) -> str:
    return refresh.classify(row, shard, stages=STAGES, force=force, include_local=False)


def targets(force: bool = False) -> dict[str, list[str]]:
    return refresh.targets(STAGES, force, include_local=False)


def plan(force: bool = False) -> dict:
    """書かずに件数だけ（対象・済み・VLM へ渡せない・PDF でない）。"""
    return {k: len(v) for k, v in targets(force).items()} | {"rules": pdf_tables.RULES_VERSION}


async def run_job(job, refs: list[str] | None = None, force: bool = False) -> dict:
    out = await refresh.run_job(job, refs, force, STAGES, include_local=False)
    return {**out, "rules": pdf_tables.RULES_VERSION}
