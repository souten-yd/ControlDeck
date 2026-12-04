"""表の段の方法（2026-12-02 利用者「図表の取り方は複数手法を用意し、ものごとに精度確認の後に選ぶ」）。

方法（core.register。足すのはここ）: layout（配置の取り出し＝docextract の罫線の表。元の抽出）・text_grid（PDF の文字の座標から
行・列の格子を組む。罫線がなくても文字の並びで）・vlm（画像→VLM。pdf_tables.read_table）。VLM は他の方法が基準に届かないときだけ走る。
点数（正解が無くても測れる）: ページの文字層との一致率・列数の揃い・空のセルの割合・pdf_tables.quality_issues（崩れの規則）。
"""
from __future__ import annotations

import asyncio
import re
from collections import Counter
from pathlib import Path

from app.knowledge import pdf_tables
from app.knowledge.reader import core, digitize as dg

MIN_COL_GAP = 7.0         # 列の間とみなす文字の間の幅（点）


def score_table(rows: list[list[str]], page_text: str, *, cap_issues: bool = True, cell_lines: int = 0) -> tuple[float, dict]:
    if not rows or max(len(r) for r in rows) < 2:
        return 0.0, {"reason": "表になっていない"}
    cells = [c for r in rows for c in r]
    filled = [c for c in cells if c.strip()]
    bad = pdf_tables.verify_cells(rows, page_text)
    match = 1 - len(bad) / max(len(filled), 1)
    counts = [sum(1 for c in r if c.strip()) for r in rows]
    modal = Counter(counts).most_common(1)[0][0]
    consistency = sum(1 for n in counts if abs(n - modal) <= 1) / len(counts)
    fill = len(filled) / max(len(cells), 1)
    issues = pdf_tables.structure_issues(rows, page_text, cell_lines, bad)      # 構造の崩れの印（標準の段が VLM へ回す表の選別）。 元の抽出は 1 セルに詰まった行数（cell_lines）も見る
    score = 0.35 * match + 0.3 * consistency + 0.2 * min(1.0, fill / 0.6) + 0.15 * (1 - min(1.0, 0.5 * len(issues)))
    if issues and cap_issues:
        score = min(score, 0.6)          # 崩れの規則に当たる表は基準（ACCEPT）に届かせない
    return score, {"text_match": round(match, 3), "column_consistency": round(consistency, 3), "filled": round(fill, 3), "issues": issues}


def agreement(a: list[list[str]], b: list[list[str]]) -> float:
    """方法どうしのセルの一致（互いに含まれる割合の小さい方）。"""
    ca = Counter(pdf_tables._norm(c) for r in a for c in r if c.strip())
    cb = Counter(pdf_tables._norm(c) for r in b for c in r if c.strip())
    if not ca or not cb:
        return 0.0
    shared = sum((ca & cb).values())
    return min(shared / sum(ca.values()), shared / sum(cb.values()))


def text_grid(words: list[dict], bbox: list[float]) -> list[list[str]]:
    """範囲の中の語を、行（上端のそろい）と列（x の射影の空き）に並べる。"""
    x0, y0, x1, y1 = bbox
    ws = [w for w in words if x0 - 2 <= (w["x0"] + w["x1"]) / 2 <= x1 + 2 and y0 - 2 <= (w["top"] + w["bottom"]) / 2 <= y1 + 2]
    if len(ws) < 4:
        return []
    ws.sort(key=lambda w: ((w["top"] + w["bottom"]) / 2, w["x0"]))
    height = sorted(w["bottom"] - w["top"] for w in ws)[len(ws) // 2]
    rows: list[list[dict]] = []
    for w in ws:
        cy = (w["top"] + w["bottom"]) / 2
        if rows and abs(cy - sum((q["top"] + q["bottom"]) / 2 for q in rows[-1]) / len(rows[-1])) <= max(height * 0.6, 1.5):
            rows[-1].append(w)
        else:
            rows.append([w])
    spans = sorted((w["x0"], w["x1"]) for w in ws)
    cols: list[list[float]] = []
    for a, b in spans:
        if cols and a - cols[-1][1] < MIN_COL_GAP:
            cols[-1][1] = max(cols[-1][1], b)
        else:
            cols.append([a, b])
    out = []
    for r in rows:
        cells = [""] * len(cols)
        for w in sorted(r, key=lambda q: q["x0"]):
            ci = next((i for i, (a, b) in enumerate(cols) if w["x0"] >= a - 1 and w["x1"] <= b + 1), 0)
            cells[ci] = (cells[ci] + " " + w["text"]).strip()
        out.append(cells)
    return out


# ---------------------------------------------------------------- 方法

def _m_layout(ctx: dict):
    rows = ctx.get("orig_rows")
    if not rows:
        return None
    score, checks = score_table(rows, ctx["text"], cell_lines=ctx.get("cell_lines", 0))
    return {"result": rows, "score": score, "checks": checks, "reason": "配置の取り出し（元の抽出）"}


def _m_text_grid(ctx: dict):
    if ctx.get("scanned") or not ctx.get("bbox"):
        return None
    words = ctx["words"]()
    rows = text_grid(words, ctx["bbox"])
    if not rows:
        return None
    score, checks = score_table(rows, ctx["text"])
    return {"result": rows, "score": score, "checks": checks, "reason": "文字の座標から格子を組んだ"}


async def _m_vlm(ctx: dict):
    got = await ctx["read_vlm"]()
    if not got:
        return None
    score, checks = score_table(got[0]["rows"], ctx["text"], cap_issues=False)      # VLM は崩れの規則（抽出の崩れ用）で落とさない
    return {"result": got, "score": score, "checks": checks, "reason": "画像→VLM"}


core.register(core.Method("layout", "table", _m_layout, cost=1))
core.register(core.Method("text_grid", "table", _m_text_grid, cost=2))
core.register(core.Method("vlm", "table", _m_vlm, cost=9, needs_vlm=True))


def subject_of(block: dict | None, entry: dict) -> str:
    if entry.get("method") == "ocr":
        return "table:scan"
    ruled = bool(block and block.get("cell_lines") is not None and not block.get("ascii"))
    return "table:ruled" if ruled else "table:unruled"


async def select(pdf_path: Path, page: int, bbox: list[float] | None, block: dict, entry: dict, text: str, *, vlm_ok: bool, job=None,
                 read_vlm, only: str | None = None, flagged: tuple[str, ...] = (), compare: bool = False) -> dict:
    """1 つの表の方法を選ぶ。戻りは core.choose の結果。read_vlm は VLM の読み（pdf_tables.read_table の呼び出し）を返す非同期関数。"""
    cache: dict = {}

    def words():
        if "w" not in cache:
            cache["w"] = dg.page_words(pdf_path, page, ocr=False)[0]
        return cache["w"]

    ctx = {"orig_rows": block.get("rows") if block else None, "cell_lines": (block or {}).get("cell_lines", 0), "bbox": bbox, "text": text, "scanned": entry.get("method") == "ocr",
           "words": words, "read_vlm": read_vlm}
    return await core.choose("table", subject_of(block, entry), ctx, flagged=flagged, only=only, vlm_ok=vlm_ok, compare=compare)


def rescue_inner_tables(pdf_path: Path, pages: list[dict], texts: dict[int, str]) -> int:
    """規則が「グラフの罫線」と分類した中に、実は数値の表（グラフの中の表・式の箱）があれば取り戻す（VLM なし）。
    中身のあるセルが 8 つ以上ある罫線を文字の座標の格子で読み直し、点数が基準に届き数値の表なら graph_with_table に直して表も残す
    （元の罫線の抽出は崩れているので、格子の読みを block.vlm〈source=text_grid〉に持つ）。戻りは取り戻した数。"""
    from app.knowledge.reader import classify

    got = 0
    for entry in pages:
        cands = [b for b in entry["blocks"] if b["t"] == "table" and b.get("not_table") and (b.get("classification") or {}).get("by") == "rules"
                 and (b.get("classification") or {}).get("kind") == "graph" and sum(1 for r in b["rows"] for c in r if c.strip()) >= 8]
        if not cands or entry.get("method") == "ocr":
            continue
        words = dg.page_words(pdf_path, entry["n"], ocr=False)[0]
        for b in cands:
            rows = text_grid(words, b["bbox"])
            if not rows or not classify.numeric_table(rows):
                continue
            score, _ = score_table(rows, texts.get(entry["n"], ""))
            if score < core.ACCEPT:
                continue
            width = max(len(r) for r in rows)
            rows = [r + [""] * (width - len(r)) for r in rows]
            bad = pdf_tables.verify_cells(rows, texts.get(entry["n"], ""))
            b["vlm"] = {"title": "", "header_rows": 1, "rows": rows, "source": "text_grid", "model": "", "page": entry["n"], "bbox": b["bbox"], "dpi": 0,
                        "cells": sum(1 for r in rows for c in r if c.strip()), "unconfirmed": bad, "warnings": []}
            b["orig_unreliable"] = True
            classify.mark(b, {"kind": "graph_with_table", "reason": "グラフの枠の中だが、文字の座標から数値の表として読めた（表も残す）", "by": "rules", "has_table": True, "has_graph": True})
            got += 1
    return got


_NUM = re.compile(r"^[-+±]?\d[\d.,]*%?$")


def missing_numeric_rows(rows: list[list[str]], words: list[dict], bbox: list[float] | None) -> list[str]:
    """行数の照合: 範囲の文字層に数値の行（2 語以上・6 割以上が数値）があるのに、表に入っていない行の文字列。
    表が途中で切れる（VLM の出力の長さ・行の検出の失敗）のを、正解が無くても検出する。"""
    if bbox is None:
        return []
    grid = text_grid(words, bbox)
    have = {pdf_tables._norm(c) for r in rows for c in r if c.strip()}
    out = []
    for r in grid:
        toks = [c.strip() for c in r if c.strip()]
        nums = [t for t in toks if _NUM.match(pdf_tables._norm(t))]
        if len(nums) < 2 or len(nums) / len(toks) < 0.6:
            continue
        absent = [t for t in nums if pdf_tables._norm(t) not in have]
        if not absent:
            continue
        try:
            vals = [float(pdf_tables._norm(t).replace(",", "").rstrip("%")) for t in nums]
        except ValueError:
            vals = []
        if len(vals) >= 4 and all(b > a for a, b in zip(vals, vals[1:])):
            continue                      # 軸の目盛りの数字の並び（表の行ではない）
        if len(absent) == 1 and len(nums) >= 3:
            continue                      # 軸の目盛りの数字が 1 つ混ざっただけ（行の残りは表に入っている）
        out.append(" ".join(toks))
    return out
