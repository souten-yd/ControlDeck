"""図表 1 つ単位の読み直し（崩れた図表を個別に再変換。2026-12-02 利用者「図が崩れていた場合個別に再変換できるように」）。

- 版（block["versions"]）: 読み直すたびに結果を版として積む（方法・点数・各方法の点数・理由）。採る（adopt）まで表示・検索は変わらない。
  採る・戻す（revert）は、その図表の block.vlm / block.vlm_graph と、その図表の検索の断片だけを入れ替える（他の図表・本文の断片は触らない）。
- 印（flag）: 「崩れている」と付けた方法はその図表で選ばない。方法の成績（題材の種類ごと）に反映する（core.note_stats）。
- 自動（method=auto）: 印の付いていない方法のうち、まだ試していない中で成績の良い次の方法。
- VLM へ渡すかは pdf_tables.vlm_permitted_doc（入口の方針 meta.policy を読むだけ）。渡せない文書では VLM を使わない方法だけが走る。
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path

from app.knowledge import docview, documents, pdf_tables, store
from app.knowledge.reader import core, graph as reader_graph, tables as reader_tables, vlm_full as reader_vlm_full

SLOT = {"table": "vlm", "graph": "vlm_graph", "page": "vlm_full"}
FULL = "vlm_full"          # 👁️（VLM の全部読み）の結果を置く欄（どの図表・ページでも同じ）


class BlockError(ValueError):
    pass


def _find(layout: dict, block_id: str) -> tuple[dict, dict]:
    for p in layout["pages"]:
        for b in p["blocks"]:
            if b.get("id") == block_id and b["t"] in ("table", "graph", "page"):
                return p, b
    m = re.fullmatch(r"pg(\d+)", block_id)          # ページ全体（👁️）。最初に読み直すまでレイアウトには無いので、その場で作る（書くのは読み直しのとき）
    if m:
        for p in layout["pages"]:
            if p["n"] == int(m.group(1)):
                b = {"t": "page", "id": block_id, "bbox": [0, 0, p["w"], p["h"]], "size": 0}
                p["blocks"].append(b)
                return p, b
    raise BlockError("図表が見つかりません")


def _kind(block: dict) -> str:
    return {"graph": "graph", "page": "page"}.get(block["t"], "table")


def _snapshot(block: dict) -> None:
    """最初に版を積むとき、今の読み（取り込みの結果）を v0 にして残す（戻せるように）。"""
    if "versions" in block:
        return
    cur = block.get(SLOT[_kind(block)]) if block["t"] != "page" else None
    g = block.get("giveup")
    if g and cur is None:
        # 抽出を断念して画像で保存していた図表: 画像は版 v0 として残す（読み直しで抽出できたら表示と断片は抽出結果へ切り替わる）
        block["versions"] = [{"id": "v0", "method": "image_only", "at": int(time.time()), "score": None, "result": None, "image": g.get("image"),
                              "reason": f"抽出を断念・画像で保存（{g.get('label') or g.get('reason')}）"}]
        block["current"] = "v0"
        return
    block["versions"] = [{"id": "v0", "method": (cur or {}).get("method") or (cur or {}).get("source") or "ingest", "at": int(time.time()),
                          "score": (cur or {}).get("score"), "result": cur, "reason": "取り込みのときの読み"}]
    block["current"] = "v0" if cur else None


def summary(block: dict) -> dict:
    return {"block_id": block["id"], "kind": _kind(block), "current": block.get("current"), "flagged": list(block.get("flagged_methods") or []),
            "methods": (block.get("methods") or {}),
            "versions": [{k: v.get(k) for k in ("id", "method", "at", "score", "reason", "scores")} for v in block.get("versions", [])]}


def list_versions(ref: str, block_id: str) -> dict:
    got = docview.load_layout(ref)
    if got is None:
        raise BlockError("構造の取り出しがありません")
    _, block = _find(got[0], block_id)
    return summary(block)


def _write(ref: str, layout: dict) -> None:
    docview.write_layout(ref, layout)


def _replace_chunks(ref: str, block: dict, page: dict) -> int:
    """その図表（locator.id が同じ）の断片だけを、今採っている読みの断片に入れ替える。他の断片は触らない。
    表でないと分かった罫線（👁️ の分類）の元の表の断片は外し、v0 へ戻したときは元の表の断片が戻る。"""
    from app.knowledge import docextract, textproc

    shard, doc_id = documents.parse_ref(ref)
    if block.get(FULL):
        new = reader_vlm_full.passages(block["id"], block[FULL], page["n"])
    elif block["t"] == "graph":
        new = reader_graph.passages(block) if block.get("vlm_graph") else []
    elif block["t"] == "page":
        new = []
    else:
        texts = [b for b in page["blocks"] if b["t"] in ("text", "heading")]
        new = docextract.search_passages({"pages": [{**page, "blocks": texts + [block]}]})
    conn = store.connect(shard)
    try:
        rows = conn.execute("SELECT id, locator FROM chunks WHERE doc_id=?", (doc_id,)).fetchall()
        old = [r["id"] for r in rows if _loc(r["locator"]).get("id") == block["id"]]
        doc = conn.execute("SELECT collection_id FROM documents WHERE id=?", (doc_id,)).fetchone()
        top = conn.execute("SELECT COALESCE(MAX(idx), -1) FROM chunks WHERE doc_id=?", (doc_id,)).fetchone()[0]
        conn.execute("BEGIN IMMEDIATE")
        store._delete_chunk_rows(conn, old)
        for i, x in enumerate(new, 1):
            cid = conn.execute("INSERT INTO chunks(doc_id, collection_id, idx, text, parent, locator) VALUES(?,?,?,?,?,?)",
                               (doc_id, doc["collection_id"], top + i, x["text"], None, json.dumps(x["locator"], ensure_ascii=False))).lastrowid
            conn.execute("INSERT INTO chunks_fts(rowid, tok) VALUES(?,?)", (cid, textproc.index_text(x["text"])))
        conn.execute("UPDATE documents SET chunk_count=(SELECT COUNT(*) FROM chunks WHERE doc_id=?) WHERE id=?", (doc_id, doc_id))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    return len(new)


def _loc(raw) -> dict:
    try:
        return json.loads(raw or "{}")
    except ValueError:
        return {}


def _apply(block: dict, version: dict) -> None:
    """版を表示に使う。👁️ の全部読み（method=vlm_full）は vlm_full の欄、それ以外は表・グラフの欄。切り替えるとき他方の欄は外す。"""
    slot = FULL if version.get("method") == FULL else SLOT[_kind(block)]
    block.pop(FULL, None)
    if slot != FULL and version.get("result") is None:
        block.pop(slot, None)
    elif slot == FULL:
        block[FULL] = version["result"]
        if block["t"] != "page":
            block.pop(SLOT[_kind(block)], None)       # 表・グラフの欄は版の履歴（v0）に残っているので、戻すときに戻る
    else:
        block[slot] = version["result"]
    block["current"] = version["id"]


def adopt(ref: str, block_id: str, version_id: str) -> dict:
    layout, _ = _need(ref)
    page, block = _find(layout, block_id)
    _snapshot(block)
    v = next((v for v in block["versions"] if v["id"] == version_id), None)
    if v is None:
        raise BlockError("その版はありません")
    _apply(block, v)
    _write(ref, layout)
    n = _replace_chunks(ref, block, page)
    return {**summary(block), "chunks": n}


def revert(ref: str, block_id: str) -> dict:
    """一つ前の版へ戻す（採った版が無ければ取り込みのときの読み＝v0）。"""
    layout, _ = _need(ref)
    page, block = _find(layout, block_id)
    _snapshot(block)
    ids = [v["id"] for v in block["versions"]]
    cur = block.get("current")
    target = block["versions"][max(ids.index(cur) - 1, 0)] if cur in ids else block["versions"][0]
    _apply(block, target)
    _write(ref, layout)
    n = _replace_chunks(ref, block, page)
    return {**summary(block), "chunks": n}


def flag(ref: str, block_id: str, method: str) -> dict:
    layout, _ = _need(ref)
    page, block = _find(layout, block_id)
    if _kind(block) == "page" or method not in {m.name for m in core.methods(_kind(block))}:
        raise BlockError("不明な方法です")
    flagged = block.setdefault("flagged_methods", [])
    if method not in flagged:
        flagged.append(method)
        core.note_stats(_kind(block), _subject(block, page), method, 0.0, 0.0, False, flagged=True)
    _write(ref, layout)
    return summary(block)


def _subject(block: dict, page: dict) -> str:
    if block["t"] == "graph":
        cal = (block.get("vlm_graph") or {}).get("calibration") or {}
        scale = "log" if any((cal.get(k) or {}).get("scale") == "log" for k in ("x", "y")) else "linear"
        return f"graph:text:{scale}"
    return reader_tables.subject_of(block, page)


def _need(ref: str) -> tuple[dict, dict]:
    got = docview.load_layout(ref)
    if got is None:
        raise BlockError("構造の取り出しがありません")
    return got


def next_method(block: dict, page: dict, tried: set[str], vlm_ok: bool = True) -> str | None:
    flagged = set(block.get("flagged_methods") or [])
    for m in core.order(_kind(block), _subject(block, page)):
        if m.name not in flagged and m.name not in tried and (vlm_ok or not m.needs_vlm):
            return m.name
    return None


async def reextract(ref: str, block_id: str, method: str = "auto", job=None) -> dict:
    """この図表だけを別の方法で読み直し、版として積む（採るまで表示は変わらない）。"""
    doc = await asyncio.to_thread(documents.get_document, ref)
    vlm_ok = pdf_tables.vlm_permitted_doc(doc)           # 渡せるかは入口の方針を読むだけ
    layout, _ = await asyncio.to_thread(_need, ref)
    page, block = _find(layout, block_id)
    _snapshot(block)
    kind = _kind(block)
    if method == FULL or kind == "page":
        # 👁️: VLM で範囲（図表・ページ全体）を読む。まず分類してから種類ごとに読む（reader/vlm_full.py）。守る資料は VLM に渡さない
        if method not in ("auto", FULL):
            raise BlockError("ページ全体は 👁️（VLM）の読み取りだけです")
        if not vlm_ok:
            raise BlockError("この資料は VLM に渡せません（扱いの方針）")
        pdf = docview.original_pdf(ref)
        text = await asyncio.to_thread(_page_text, pdf, page["n"])
        old_graph = block.get("vlm_graph") or {}
        result = await reader_vlm_full.read(pdf, page["n"], None if block["t"] == "page" else block["bbox"], text, w=page["w"], h=page["h"],
                                            label=old_graph.get("label", ""), job=job)
        vid = f"v{len(block['versions'])}"
        cls = result["classification"]
        block["versions"].append({"id": vid, "method": FULL, "at": int(time.time()), "score": None,
                                  "reason": f"VLM の全部読み（分類: {cls['kind']}・{cls['reason'][:80]}）", "result": result})
        await asyncio.to_thread(_write, ref, layout)
        return {**summary(block), "new_version": vid, "method": FULL}
    tried = {v["method"] for v in block["versions"]}
    name = next_method(block, page, tried, vlm_ok) if method == "auto" else method
    if name is None:
        raise BlockError("試していない方法がありません")
    if name not in {m.name for m in core.methods(kind)}:
        raise BlockError("不明な方法です")
    if name in (block.get("flagged_methods") or []):
        raise BlockError("その方法には「崩れている」の印があります")
    pdf = docview.original_pdf(ref)
    text = await asyncio.to_thread(_page_text, pdf, page["n"])
    flagged = tuple(block.get("flagged_methods") or [])
    if kind == "graph":
        old = block.get("vlm_graph") or {}
        item = {"page": page["n"], "label": old.get("label") or block.get("item_label", ""), "caption": old.get("title", ""),
                "bbox": old.get("bbox") or (block.get("bbox") if block.get("giveup") else None)}
        got = await reader_graph.read_page(pdf, item, text, vlm_ok=vlm_ok, job=job, only=name, flagged=flagged)
        if got is None:
            raise BlockError("その方法では取れませんでした")
        result, score, scores = got, got["score"], {k: v.get("score") for k, v in got["methods"].items()}
    else:
        async def read_vlm():
            return await pdf_tables.read_table(pdf, page["n"], block["bbox"], text, job, orig_rows=block["rows"])

        sel = await reader_tables.select(pdf, page["n"], block["bbox"], block, page, text, vlm_ok=vlm_ok, job=job, read_vlm=read_vlm, only=name,
                                         flagged=flagged)
        if sel["result"] is None:
            raise BlockError("その方法では取れませんでした")
        rows = sel["result"] if name != "vlm" else sel["result"][0]["rows"]
        if name == "vlm":
            result = sel["result"][0]
        else:
            result = {"title": "", "header_rows": 1, "rows": rows, "source": name, "model": "", "page": page["n"], "bbox": block["bbox"], "dpi": 0,
                      "cells": sum(1 for r in rows for c in r if c.strip()), "unconfirmed": pdf_tables.verify_cells(rows, text),
                      "warnings": pdf_tables.table_warnings(block["rows"], rows)}
        score, scores = sel["score"], {k: v.get("score") for k, v in sel["methods"].items()}
    vid = f"v{len(block['versions'])}"
    block["versions"].append({"id": vid, "method": name, "at": int(time.time()), "score": round(score, 3), "scores": scores,
                              "reason": f"{name} で読み直し（点数 {score:.2f}）", "result": result})
    await asyncio.to_thread(_write, ref, layout)
    return {**summary(block), "new_version": vid, "method": name}


def _page_text(pdf: Path, page: int) -> str:
    import subprocess

    return subprocess.run(["pdftotext", "-layout", "-f", str(page), "-l", str(page), str(pdf), "-"], capture_output=True, timeout=60).stdout.decode("utf-8", "replace")


def preview(ref: str, block_id: str, version_id: str | None = None) -> dict:
    """今の読み（shown）と指定した版（candidate）を並べるための中身（表は rows・グラフは曲線ごとの点を間引いた表）。"""
    layout, figs = _need(ref)
    _, block = _find(layout, block_id)
    ver = next((v for v in block.get("versions", []) if v["id"] == version_id), None) if version_id else None

    def shape(res):
        if res is None:
            return None
        if res.get("full"):
            return reader_vlm_full.shape(res)
        if block["t"] == "graph":
            return {"title": res.get("title"), "curves": [{"name": c["name"], "markdown": reader_graph.markdown(c, res["x_axis"], res["y_axis"])} for c in res["curves"]],
                    "method": res.get("method"), "score": res.get("score"), "unconfirmed": res.get("unconfirmed")}
        return {"rows": res["rows"], "method": res.get("source"), "unconfirmed": len(res.get("unconfirmed") or [])}

    current = block.get(FULL) or (block.get(SLOT[_kind(block)]) if block["t"] != "page" else None)
    if current is None and block["t"] == "table" and not block.get("not_table"):
        current = {"rows": block["rows"], "source": "layout", "unconfirmed": []}
    return {"block_id": block_id, "kind": _kind(block), "page": _find(layout, block_id)[0]["n"], "shown": shape(current),
            "classification": block.get("classification"), "not_table": bool(block.get("not_table")),
            "original_rows": block.get("rows") if block["t"] == "table" else None, "candidate": shape(ver["result"]) if ver else None,
            "giveup": docview._giveup(block, figs),
            "compare": {k: block["compare"].get(k) for k in ("status", "agreement", "mismatch_count")} if block.get("compare") else None,
            **summary(block)}


# ---------------------------------------------------------------- 読み直し（取り込み直し）をまたぐ手の直しの引き継ぎ

def _iou(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b:
        return 0.0
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def collect_edits(ref: str) -> list[dict]:
    """読み直しの前に、手の直し（版の履歴・採った版・崩れているの印）が付いた図表を退避する。無ければ空。"""
    got = docview.load_layout(ref)
    if got is None:
        return []
    out = []
    for p in got[0]["pages"]:
        for b in p["blocks"]:
            if b["t"] in ("table", "graph", "page") and (any(not v.get("auto") for v in (b.get("versions") or [])[1:]) or b.get("flagged_methods")):
                out.append({"page": p["n"], "kind": _kind(b), "label": b.get("item_label") or "", "bbox": b.get("bbox"), "id": b["id"],
                            "versions": b.get("versions") or [], "current": b.get("current"), "flagged": list(b.get("flagged_methods") or [])})
    return out


def _match(layout: dict, e: dict, taken: set[str]) -> tuple[dict, dict] | None:
    """同じ図表: 図の番号（FIGURE N）が同じ → 無ければ同じページで配置の重なりが最も大きい（0.3 以上）。"""
    if e["kind"] == "page":
        try:
            return _find(layout, e["id"])       # ページ全体はページ番号で対応する（無ければその場で作る）
        except BlockError:
            return None
    cands = [(p, b) for p in layout["pages"] if p["n"] == e["page"] for b in p["blocks"] if _kind(b) == e["kind"] and b["t"] in ("table", "graph") and b["id"] not in taken]
    if e["label"]:
        for p, b in cands:
            if b.get("item_label") == e["label"]:
                return p, b
    best = max(cands, key=lambda pb: _iou(pb[1].get("bbox"), e["bbox"]), default=None)
    return best if best and _iou(best[1].get("bbox"), e["bbox"]) >= 0.3 else None


async def restore_edits(ref: str, saved: list[dict]) -> dict:
    """読み直した文書（ref）へ手の直しを引き継ぐ。採った版は新しい読みより優先。新しい読みは版として履歴に足す。
    印の付いた方法で読まれていたら、別の方法で読み直して置き換える。対応が取れない図表は meta.reader.orphan_edits に残して知らせる。"""
    if not saved:
        return {"restored": 0, "unmatched": []}
    layout, _ = await asyncio.to_thread(_need, ref)
    taken: set[str] = set()
    unmatched, plan = [], []
    for e in saved:
        hit = _match(layout, e, taken)
        if hit is None:
            unmatched.append({k: e[k] for k in ("page", "kind", "label", "id", "current", "flagged")} | {"versions": len(e["versions"])})
            continue
        page, block = hit
        taken.add(block["id"])
        fresh = block.get(SLOT[_kind(block)]) if block["t"] != "page" else None
        versions = list(e["versions"])
        fresh_id = f"v{len(versions)}"
        if block["t"] != "page":
          versions.append({"id": fresh_id, "method": (fresh or {}).get("method") or (fresh or {}).get("source") or "reread", "at": int(time.time()),
                           "score": (fresh or {}).get("score"), "result": fresh, "reason": "読み直しの新しい読み"})
        adopted = e["current"] if e["current"] not in (None, "v0") else None
        block["versions"] = versions
        block["flagged_methods"] = e["flagged"]
        block["current"] = block.get("current")
        if block["t"] == "page":
            plan.append((block["id"], adopted or "v0", "v0", False))
        else:
            plan.append((block["id"], adopted or fresh_id, fresh_id, adopted is None))
    await asyncio.to_thread(_write, ref, layout)
    redo = []
    for bid, target, fresh_id, is_fresh in plan:
        await asyncio.to_thread(adopt, ref, bid, target)
        got = await asyncio.to_thread(list_versions, ref, bid)
        live = next((v for v in got["versions"] if v["id"] == got["current"]), {})
        if is_fresh and live.get("method") in got["flagged"]:
            redo.append(bid)
    for bid in redo:                           # 印の付いた方法の読みが生きている図表は、別の方法で読み直して採る
        try:
            out = await reextract(ref, bid, "auto")
            await asyncio.to_thread(adopt, ref, bid, out["new_version"])
        except BlockError:
            unmatched.append({"page": 0, "kind": "", "label": "", "id": bid, "current": None, "flagged": [], "note": "印の付いた方法しか使えない"})
    if unmatched:
        from app.knowledge import documents, store

        shard, doc_id = documents.parse_ref(ref)
        await asyncio.to_thread(store.update_meta, shard, doc_id, lambda m: m.setdefault("reader", {"stages": {}}).__setitem__("orphan_edits", unmatched) or m)
    return {"restored": len(plan), "unmatched": unmatched}
