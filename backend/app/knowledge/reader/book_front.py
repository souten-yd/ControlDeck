"""本の著者・出版社・年を、本の中（前付け: 表紙・扉・奥付・Copyright のページ）から補う（利用者 2026-12-04）。

- 取り込みで書名と ISBN は取れても、著者・出版社・年が空になることがある。まず規則（book.front_rules。「Copyright © 2007, Elsevier Inc.」→
  出版社と年・DOI・版）で取り、足りない項目だけ、**手元の LLM** に前付けの数ページだけを渡して取り出す。
- 行き先の保証は patent_meta.local_completer（resolve_local_target → require_local_target を通り、要求に local_only・confidential を付ける）の 1 本。
  クラウドの道・ISBN などの外部への問い合わせはこのモジュールに無い（買った本の情報を外へ出さない）。判定シートが手元の LLM を許さない文書（購入した規格など）へは LLM を使わない。
- 既に入っている値は上書きしない（利用者が直した値・取り込みで取れた値を守る）。出どころは meta.book._from の項目ごと（rule / llm）。
- 取り込み済みの本へも後から当てられる: POST /knowledge/books/front（Job knowledge.book_front・冪等・refs 省略で全部・force でやり直し）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Awaitable, Callable

from app.knowledge import documents, policy_sheet, store
from app.knowledge.reader import book

logger = logging.getLogger("control_deck.knowledge.reader.book_front")

VERSION = 1
WANT = ("authors", "publisher", "year")
FRONT_PAGES = 8              # 読ませる前付けのページ数の上限
FRONT_PAGE_CHARS = 1200      # 1 ページあたりの上限（目次・序文の長文を読ませない）
FRONT_TOTAL_CHARS = 6000
PAGE_MARK = re.compile(r"〔p\.(\d+)〕\n")
Complete = Callable[[list[dict]], Awaitable[str]]


def front_text(body: str) -> str:
    """本文（〔p.N〕の印つき）の先頭の数ページだけ。印が無い（EPUB など）ときは先頭の文字。"""
    segs = PAGE_MARK.split(body or "")
    if len(segs) < 3:
        return (body or "")[:FRONT_TOTAL_CHARS]
    parts = []
    for i in range(1, min(len(segs), FRONT_PAGES * 2 + 1), 2):
        parts.append(f"[p.{segs[i]}]\n{segs[i + 1].strip()[:FRONT_PAGE_CHARS]}")
    return "\n\n".join(parts)[:FRONT_TOTAL_CHARS]


def missing(book_meta: dict) -> list[str]:
    out = []
    if not [a for a in book_meta.get("authors") or [] if isinstance(a, str) and a.strip()]:
        out.append("authors")
    if not str(book_meta.get("publisher") or "").strip():
        out.append("publisher")
    if not isinstance(book_meta.get("year"), int):
        out.append("year")
    return out


def build_prompt(front: str, need: list[str]) -> list[dict]:
    names = {"authors": "authors: 著者・編者の名前の配列（本の表紙・扉に書かれたもの。無ければ空配列）",
             "publisher": "publisher: 出版社名（Copyright・奥付に書かれたもの。無ければ空文字）",
             "year": "year: 出版年・著作権の年（西暦の整数。複数あれば最新。無ければ null）"}
    user = ("次は本の前付け（表紙・扉・奥付・Copyright のページ）の文字です。ここに書かれている事実だけから、下の項目を JSON だけで出力してください。"
            "書かれていないものは推測せず、空にしてください。\n出力の形: {" + ", ".join(f'"{k}": ...' for k in need) + "}\n項目:\n- "
            + "\n- ".join(names[k] for k in need) + f"\n\n# 前付け\n{front}")
    return [{"role": "system", "content": "あなたは書誌の取り出しの補助です。与えられた文字に書かれている事実だけを答えます。"},
            {"role": "user", "content": user}]


def parse_llm(raw: str, need: list[str]) -> dict:
    text = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.S)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {}
    try:
        obj = json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}
    out: dict = {}
    if "authors" in need and isinstance(obj.get("authors"), list):
        names = [re.sub(r"\s+", " ", a).strip()[:80] for a in obj["authors"] if isinstance(a, str) and a.strip()]
        if names:
            out["authors"] = names[:10]
    if "publisher" in need and isinstance(obj.get("publisher"), str) and obj["publisher"].strip():
        out["publisher"] = re.sub(r"\s+", " ", obj["publisher"]).strip()[:100]
    year = obj.get("year")
    if "year" in need and isinstance(year, str) and re.fullmatch(r"(?:19|20)\d{2}", year.strip()):
        year = int(year)
    if "year" in need and isinstance(year, int) and 1800 <= year <= time.localtime().tm_year + 1:
        out["year"] = year
    return out


def needs_work(book_meta: dict, force: bool = False) -> bool:
    if not missing(book_meta) and not force:
        return False
    front = book_meta.get("front") or {}
    return force or front.get("ver") != VERSION or front.get("llm") == "unavailable"


def merge(meta: dict, patch: dict, source: dict[str, str], note: dict) -> dict:
    """patch の項目のうち、まだ空のものだけを meta.book へ入れる（入っている値は上書きしない）。"""
    meta = dict(meta)
    bk = dict(meta.get("book") or {})
    src = dict(bk.get("_from") or {})
    for key, val in patch.items():
        if key in WANT and key not in missing(bk):
            continue
        if key not in WANT and bk.get(key):
            continue
        bk[key] = val
        src[key] = source.get(key, "rule")
    bk["_from"] = src
    bk["front"] = {**(bk.get("front") or {}), **note}
    meta["book"] = bk
    return meta


async def process(ref: str, *, complete: Complete | None, model: str = "", force: bool = False) -> str:
    """1 冊へ補う。戻りは 'filled'（足りない項目が無くなった）/ 'partial'（まだ足りない）/ 'skipped'（済み・本でない）。"""
    shard, doc_id = documents.parse_ref(ref)
    doc = await asyncio.to_thread(documents.get_document, ref)
    meta0 = doc["meta"]
    bk = meta0.get("book")
    if doc.get("collection_kind") != "book" and not isinstance(bk, dict):
        return "skipped"
    bk = dict(bk or {})
    if not needs_work(bk, force):
        return "skipped"
    body = await asyncio.to_thread(documents.document_text, ref)
    patch: dict = {}
    source: dict[str, str] = {}
    rules = book.front_rules(body)
    for key, val in rules.items():
        patch[key] = val
        source[key] = "rule"
    have = {**bk, **{k: v for k, v in patch.items() if k in missing(bk)}}
    need = missing(have)
    note = {"ver": VERSION, "at": time.time(), "llm": "skipped"}
    prohibited = not policy_sheet.read(doc).get("local_llm")          # 手元の LLM を使ってよいかは判定シートの決定を読むだけ
    if need and not prohibited and complete is not None:
        try:
            answer = await complete(build_prompt(front_text(body), need))
            got = parse_llm(answer, need)
            for key, val in got.items():
                patch[key] = val
                source[key] = "llm"
            note.update(llm="done", model=model)
        except Exception as exc:  # noqa: BLE001 - 1 冊の失敗で止めない（次回やり直せる）
            logger.warning("本の前付けの LLM の取り出しに失敗: %s: %s", ref, str(exc)[:150])
            note["llm"] = "unavailable"
    elif need and not prohibited and complete is None:
        note["llm"] = "unavailable"          # 手元のモデルが無かった。使えるようになったらやり直せる
    after = await asyncio.to_thread(store.update_meta, shard, doc_id, lambda m: merge(m, patch, source, note))
    return "partial" if missing(after.get("book") or {}) else "filled"


async def run_job(job, refs: list[str] | None = None, force: bool = False) -> dict:
    from app.knowledge import analysis
    from app.knowledge.patent_meta import local_completer

    started = time.monotonic()
    refs = refs or await asyncio.to_thread(targets)
    complete, model, llm_error = None, "", ""
    try:
        complete, model = await local_completer(job)
    except analysis.AnalysisUnavailable as exc:
        llm_error = str(exc)
    counts = {"filled": 0, "partial": 0, "skipped": 0, "failed": 0}
    errors: list[dict] = []
    total = len(refs)
    for i, ref in enumerate(refs):
        if getattr(job, "status", "") == "canceled":
            break
        job.set_progress(f"本の著者・出版社・年を補っています（{i + 1}/{total}）", i, total)
        try:
            counts[await process(ref, complete=complete, model=model, force=force)] += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("本の前付けの取り出しに失敗: %s: %s", ref, exc)
            counts["failed"] += 1
            errors.append({"ref": ref, "error": str(exc)[:200]})
    job.set_progress("完了", total, total)
    return {**counts, "total": total, "llm_available": complete is not None, "llm_error": llm_error,
            "seconds": round(time.monotonic() - started, 1), "errors": errors[:20]}


def targets() -> list[str]:
    """本の資料集の文書の参照。"""
    out: list[str] = []
    for shard in store.SHARDS:
        if not store.shard_path(shard).exists():
            continue
        conn = store.connect(shard)
        try:
            out += [f"{shard}:{int(r[0])}" for r in conn.execute(
                "SELECT d.id FROM documents d JOIN collections c ON c.id=d.collection_id WHERE c.kind='book' ORDER BY d.id")]
        finally:
            conn.close()
    return out


def plan(force: bool = False) -> dict:
    """書かずに件数だけ: 対象・補う余地のある冊数・済み。"""
    out = {"total": 0, "todo": 0, "done": 0}
    for ref in targets():
        bk = documents.get_document(ref)["meta"].get("book") or {}
        out["total"] += 1
        out["todo" if needs_work(bk, force) else "done"] += 1
    return out


async def after_ingest(shard: str, doc_id: int, job=None) -> str:
    """取り込みの直後（本）。規則で取れなかった分だけ手元の LLM で。モデルが使えなければ後から（Job）。失敗しても取り込みは成功のまま。"""
    from app.knowledge import analysis
    from app.knowledge.patent_meta import local_completer

    ref = f"{shard}:{doc_id}"
    try:
        doc = await asyncio.to_thread(documents.get_document, ref)
        if not needs_work(doc["meta"].get("book") or {}):
            return "skipped"
        complete, model = None, ""
        try:
            complete, model = await local_completer(job)
        except analysis.AnalysisUnavailable:
            pass
        return await process(ref, complete=complete, model=model)
    except Exception as exc:  # noqa: BLE001
        logger.warning("本の前付けの補いに失敗（後から補えます）: %s: %s", ref, str(exc)[:150])
        return "failed"
