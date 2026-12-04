"""既存の文書の読み直し Job（table_refine の一般化。2026-12-02）。段（core.STAGE_VERSIONS）の版が古い文書だけを、原本から読み直す。
- 段を指定できる（既定は表とグラフ）。版が今と同じで VLM も使えた文書は飛ばす（冪等）。force で全部やり直す。
- 読み直しは PDF の取り込み直し（rebuild._reingest・入口 intake を通る）。扱い（VLM に渡すか）は入口の方針と pdf_tables.vlm_permitted が決める。
  渡せない文書（守る資料・購入した規格・local_only）も、include_local=True なら VLM を使わない方法（較正つきの数値化・文字の座標の表）で読み直す。
- サーバーの中（Job）でだけ動かす（GPU の割り当てが通る）。1 件ずつ・並列 1。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time

from app.knowledge import documents, pdf_tables, store
from app.knowledge.reader import blocks, core, tiers

logger = logging.getLogger("control_deck.knowledge.reader.refresh")
DEFAULT_STAGES = ("tables", "graphs")


def _rows(shard: str) -> list[dict]:
    if not store.shard_path(shard).exists():
        return []
    conn = store.connect(shard)
    try:
        rows = conn.execute("SELECT d.id, d.ai_use, d.sensitivity, d.meta, c.name AS collection FROM documents d "
                            "JOIN collections c ON c.id=d.collection_id WHERE c.kind<>'trash' ORDER BY d.id").fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def stale_for(meta: dict, stages: tuple[str, ...], permitted: bool, quality: str | None = None) -> list[str]:
    """読み直しが要る段。quality: 取り込み品質の段を上げて読み直すとき（文書の meta.reader.quality が今より低ければ表・グラフが古い扱い。
    下げる指定は読み直さない）。記録（meta.reader）が無い古い文書は、表は vlm_tables.rules から・他は未記録として古い扱い。"""
    layout = (meta.get("pdf") or {}).get("layout") or {}
    vt = layout.get("vlm_tables") or {}
    out = core.stale_stages(meta, stages)
    if "reader" not in meta and "tables" in stages and vt.get("rules") == pdf_tables.RULES_VERSION and not vt.get("unavailable") and "tables" in out:
        out.remove("tables")
    doc_tier = tiers.resolve(((meta.get("reader") or {}).get("quality")) or tiers.DEFAULT_NAME)       # 速い（画像モデルを使わない段）で読んだ文書は VLM が無いことを古いとしない
    if "tables" in stages and "tables" not in out:
        if (vt and vt.get("rules") != pdf_tables.RULES_VERSION) or vt.get("unavailable") or (permitted and vt.get("vlm") is False and doc_tier.vlm_scope != "none"):
            out.append("tables")          # VLM が使えなかった・読み取りのときは渡せなかった文書は済みにしない
    if quality and tiers.rank_of(((meta.get("reader") or {}).get("quality"))) < tiers.rank_of(quality):
        for st in ("tables", "graphs"):
            if st in stages and st not in out:
                out.append(st)            # 段を上げて読み直す
    return out


def classify(row: dict, shard: str, *, stages: tuple[str, ...] = DEFAULT_STAGES, force: bool = False, include_local: bool = True,
             quality: str | None = None) -> str:
    """not_pdf / blocked（VLM へ渡せず include_local でもない）/ done / todo。"""
    meta = json.loads(row["meta"] or "{}")
    if "pdf" not in meta or not (meta["pdf"] or {}).get("layout"):
        return "not_pdf"
    doc = {"shard": shard, "ai_use": row["ai_use"], "sensitivity": row["sensitivity"], "collection": row["collection"], "meta": meta}
    permitted = pdf_tables.vlm_permitted_doc(doc)
    if not permitted and not include_local:
        return "blocked"
    if not force and not stale_for(meta, stages, permitted, quality):
        return "done"
    return "todo"


def targets(stages: tuple[str, ...] = DEFAULT_STAGES, force: bool = False, include_local: bool = True,
            quality: str | None = None) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"todo": [], "done": [], "blocked": [], "not_pdf": []}
    for shard in store.SHARDS:
        for row in _rows(shard):
            out[classify(row, shard, stages=stages, force=force, include_local=include_local, quality=quality)].append(f"{shard}:{row['id']}")
    return out


def plan(stages: tuple[str, ...] = DEFAULT_STAGES, force: bool = False, include_local: bool = True, quality: str | None = None) -> dict:
    """書かずに件数だけ。"""
    return {k: len(v) for k, v in targets(stages, force, include_local, quality).items()} | {"stages": list(stages), "versions": {s: core.STAGE_VERSIONS[s] for s in stages}}


def _has_original(ref: str) -> bool:
    doc = documents.get_document(ref)
    return any(a["role"] == "original" and a.get("mime") == "application/pdf" for a in doc["assets"])


async def run_job(job, refs: list[str] | None = None, force: bool = False, stages: tuple[str, ...] | list[str] | None = None,
                  include_local: bool = True, quality: str | None = None) -> dict:
    """読み直しの Job 本体。refs 省略で対象の全部。指定された文書も入口の方針を必ず通る。"""
    from app.knowledge import rebuild

    stages = tuple(stages or DEFAULT_STAGES)
    bad = [s for s in stages if s not in core.STAGE_VERSIONS]
    if bad:
        raise ValueError(f"不明な段: {bad}")
    started = time.monotonic()
    found = await asyncio.to_thread(targets, stages, force, include_local, quality)
    wanted = found["todo"] if not refs else list(refs)
    counts = {"done": 0, "skipped": 0, "blocked": 0, "no_original": 0, "failed": 0, "vlm_unavailable": 0, "not_applied": 0, "edits_restored": 0, "edits_unmatched": 0}
    errors: list[dict] = []
    total = len(wanted)
    for i, ref in enumerate(wanted):
        if getattr(job, "status", "") == "canceled":
            break
        job.set_progress(f"読み直しています（{i + 1}/{total}・{ref}）", i, total)
        if ref in found["blocked"] or (refs and ref not in found["todo"] and ref not in found["done"]):
            counts["blocked"] += 1          # 渡せない（include_local でない）・PDF でない
            continue
        if refs and ref in found["done"] and not force:
            counts["skipped"] += 1
            continue
        try:
            if not await asyncio.to_thread(_has_original, ref):
                counts["no_original"] += 1
                continue
            saved = await asyncio.to_thread(blocks.collect_edits, ref)     # 手の直し（採った版・印・履歴）を退避して、読み直し後へ引き継ぐ
            new_ref = await rebuild._reingest(ref, True, force=True, quality=quality)     # VLM を渡せるかは入口の方針が決める
            kept = await blocks.restore_edits(new_ref, saved)
            counts["edits_restored"] += kept["restored"]
            counts["edits_unmatched"] += len(kept["unmatched"])
            doc = await asyncio.to_thread(documents.get_document, new_ref)
            vlm = ((doc["meta"].get("pdf") or {}).get("layout") or {}).get("vlm_tables") or {}
            if not vlm:
                counts["not_applied"] += 1
            else:
                counts["vlm_unavailable" if vlm.get("unavailable") else "done"] += 1
        except Exception as exc:  # noqa: BLE001 - 1 件の失敗で全体を止めない（次回は冪等に続きから）
            logger.warning("読み直しに失敗: %s: %s", ref, exc)
            counts["failed"] += 1
            errors.append({"ref": ref, "error": str(exc)[:200]})
    job.set_progress("完了", total, total)
    return {**counts, "total": total, "stages": list(stages), "versions": {s: core.STAGE_VERSIONS[s] for s in stages},
            "quality": tiers.resolve(quality).name, "seconds": round(time.monotonic() - started, 1), "errors": errors[:20]}
