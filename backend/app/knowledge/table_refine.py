"""既に取り込まれている PDF の「読めない表」を、今の規則で画像→VLM に読み直す Job（2026-12-02）。

- 対象: 方針（meta.policy）が VLM への画像の送信を許す PDF 文書（pdf_tables.vlm_permitted_doc。守る資料・購入した規格・local_only・
  方針の無い古い文書は対象外。判定はそこだけ）。原本の PDF があるものだけ。
- 冪等: 今の規則の版（pdf_tables.RULES_VERSION）で読み直し済みで VLM が使えた文書は飛ばす。force で全部やり直す。
  VLM が使えなかった文書は済みにしない（次回また対象）。
- 読み直しは PDF の取り込み直し（rebuild._reingest・入口 intake を通る）。書き込みの判定は入口の 1 本のまま、図の説明（手元の VLM）も付ける（2026-12-02 利用者「公開規格は VLM 有効にして」）。
- サーバーの中（Job）でだけ動かす（GPU の割り当てが通る。別プロセスからの VLM は断られる）。1 件ずつ・並列 1。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time

from app.knowledge import documents, pdf_tables, store

logger = logging.getLogger("control_deck.knowledge.table_refine")


def _rows(shard: str) -> list[dict]:
    if not store.shard_path(shard).exists():
        return []
    conn = store.connect(shard)
    try:
        rows = conn.execute("SELECT d.id, d.ai_use, d.sensitivity, d.meta, c.name AS collection FROM documents d "
                            "JOIN collections c ON c.id=d.collection_id ORDER BY d.id").fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def classify(row: dict, shard: str, force: bool = False) -> str:
    """1 文書の状態: not_pdf / blocked（VLM へ渡せない）/ done / todo。"""
    meta = json.loads(row["meta"] or "{}")
    if "pdf" not in meta or not (meta["pdf"] or {}).get("layout"):
        return "not_pdf"
    doc = {"shard": shard, "ai_use": row["ai_use"], "sensitivity": row["sensitivity"], "collection": row["collection"], "meta": meta}
    if not pdf_tables.vlm_permitted_doc(doc):
        return "blocked"
    vlm = (meta["pdf"]["layout"] or {}).get("vlm_tables") or {}
    if not force and vlm.get("rules") == pdf_tables.RULES_VERSION and not vlm.get("unavailable"):
        return "done"
    return "todo"


def targets(force: bool = False) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"todo": [], "done": [], "blocked": [], "not_pdf": []}
    for shard in store.SHARDS:
        for row in _rows(shard):
            out[classify(row, shard, force)].append(f"{shard}:{row['id']}")
    return out


def plan(force: bool = False) -> dict:
    """書かずに件数だけ（対象・済み・VLM へ渡せない・PDF でない）。"""
    return {k: len(v) for k, v in targets(force).items()} | {"rules": pdf_tables.RULES_VERSION}


def _has_original(ref: str) -> bool:
    doc = documents.get_document(ref)
    return any(a["role"] == "original" and a.get("mime") == "application/pdf" for a in doc["assets"])


async def run_job(job, refs: list[str] | None = None, force: bool = False) -> dict:
    """読み直しの Job 本体。refs 省略で対象の全部。指定された文書も vlm_permitted を必ず通す（渡せないものは blocked で数える）。"""
    from app.knowledge import rebuild

    started = time.monotonic()
    found = await asyncio.to_thread(targets, force)
    wanted = found["todo"] if not refs else [r for r in refs]
    counts = {"done": 0, "skipped": 0, "blocked": 0, "no_original": 0, "failed": 0, "vlm_unavailable": 0, "not_applied": 0}
    errors: list[dict] = []
    total = len(wanted)
    for i, ref in enumerate(wanted):
        if getattr(job, "status", "") == "canceled":
            break
        job.set_progress(f"表を読み直しています（{i + 1}/{total}・{ref}）", i, total)
        if ref in found["blocked"] or (refs and ref not in found["todo"] and ref not in found["done"]):
            counts["blocked"] += 1          # 守る資料・購入した規格・local_only・方針なし・PDF でない: 画像を VLM に渡さない
            continue
        if refs and ref in found["done"] and not force:
            counts["skipped"] += 1
            continue
        try:
            if not await asyncio.to_thread(_has_original, ref):
                counts["no_original"] += 1
                continue
            new_ref = await rebuild._reingest(ref, True, force=True)     # VLM を許す文書だけがここへ来る（blocked は上で飛ばす）。図の説明も付ける
            doc = await asyncio.to_thread(documents.get_document, new_ref)
            vlm = ((doc["meta"].get("pdf") or {}).get("layout") or {}).get("vlm_tables") or {}
            if not vlm:
                counts["not_applied"] += 1          # 取り込み直しの入口の判定が VLM を許さなかった（記録なし）
            else:
                counts["vlm_unavailable" if vlm.get("unavailable") else "done"] += 1
        except Exception as exc:  # noqa: BLE001 - 1 件の失敗で全体を止めない（次回は冪等に続きから）
            logger.warning("表の読み直しに失敗: %s: %s", ref, exc)
            counts["failed"] += 1
            errors.append({"ref": ref, "error": str(exc)[:200]})
    job.set_progress("完了", total, total)
    return {**counts, "total": total, "rules": pdf_tables.RULES_VERSION, "seconds": round(time.monotonic() - started, 1),
            "errors": errors[:20]}
