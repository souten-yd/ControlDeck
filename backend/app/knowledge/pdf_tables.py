"""読めない表の判定と、画像→VLM での読み直し（2026-12-02。PDF の表の抽出は docextract が罫線から行う）。

- 判定（quality_issues）: 罫線の表の抽出が崩れる典型だけを規則で見る。
  merged_cells（1 セルに複数行・数値が複数まとまる）・ragged（行ごとに中身のある列数がばらつく）・sparse（セルの大半が空）・
  numeric_split（数値の列に文字が混じる・数が割れる）・caption_no_table（「Table N」の見出しがあるのに表が見つからない）。
- 読み直し（refine_page）: 表の範囲（無ければページ全体）を 200dpi の画像にし、ローカルの VLM に行・列・見出しを JSON で返させる。
  元の抽出（rows）は残し、VLM の結果は block["vlm"]（モデル名・ページ・範囲・行・未確認のセル）に別に持つ。
- 値の検証（verify_cells）: VLM の各セルの語・数値が、そのページの文字（PDF のテキスト層。画像のページは OCR）に出るかを照らす。
  出ないセルは「未確認」の印（作り話の疑い）を付けて数える。
- 守り: 呼ぶ側（ingest）が文書の AI 利用が allowed（守る資料でない）ときだけ呼ぶ（allowed_for）。ここは文書の方針を判定しない。
  画像の送り先は pdf_ingest.vlm_ask（ゲートウェイの vision.analyze・ローカルだけ）。
"""
from __future__ import annotations

import io
import json
import logging
import re
from pathlib import Path

from app.knowledge import pdf_ingest

logger = logging.getLogger("control_deck.knowledge.pdf_tables")

VLM_DPI = 200
MAX_SIDE_PX = 2400
_NUMTOK = re.compile(r"^[-+±]?\d[\d.,]*%?$")
_CAPTION = re.compile(r"^\s*(Table|TABLE|表)\s*[0-9０-９A-Z][\w.\-]*", re.M)
_FUSED_NUMS = re.compile(r"\d[\d.,]*(?:\s+[-+]?\d[\d.,]*){3,}")
UNCONFIRMED = "（未確認）"

TABLE_PROMPT = (
    "これは技術文書（規格・技術資料）の画像です。画像にある表を、行・列・見出しのとおりに JSON だけで返してください。"
    "説明や前置きは書かないこと。形式: {\"title\": \"表の題名（無ければ空）\", \"header_rows\": 見出しの行数, "
    "\"rows\": [[\"セル\", ...], ...]}。結合セルは同じ値を繰り返さず、左上のセルにだけ書き他は空文字にする。"
    "読めない値は空文字にし、画像に無い数値や語を作らないこと。表が複数あれば {\"tables\": [上の形式, ...]} とする。表が無ければ {\"rows\": []}。")


# ---------------------------------------------------------------- 「読めない表」の判定

def quality_issues(rows: list[list[str]], cell_lines: int = 0) -> list[str]:
    """表の抽出が崩れていそうな理由（空なら読めている）。"""
    if not rows:
        return ["empty"]
    issues: list[str] = []
    cells = [c for r in rows for c in r]
    filled = [c for c in cells if c.strip()]
    if cell_lines >= 3 or any(_FUSED_NUMS.search(c) for c in filled) or any(len(c) > 160 for c in filled):
        issues.append("merged_cells")
    counts = sorted(sum(1 for c in r if c.strip()) for r in rows)
    median = counts[len(counts) // 2]
    if len(rows) >= 3 and sum(1 for n in counts if abs(n - median) >= 2) / len(rows) >= 0.4:
        issues.append("ragged")
    if cells and len(filled) / len(cells) < 0.35 and len(rows) >= 3:
        issues.append("sparse")
    for col in range(max(len(r) for r in rows)):
        column = [r[col].strip() for r in rows[1:] if col < len(r) and r[col].strip()]
        nums = [c for c in column if _NUMTOK.match(c)]
        if len(column) >= 4 and len(nums) / len(column) >= 0.5 and len(nums) < len(column):
            odd = [c for c in column if not _NUMTOK.match(c) and re.search(r"\d", c) and len(c) > 3]
            if len(odd) >= 2:
                issues.append("numeric_split")
                break
    return issues


def caption_without_table(page_text: str, blocks: list[dict]) -> bool:
    """「Table N」「表 N」の見出しがあるのに、そのページで表が 1 つも見つかっていない。"""
    return bool(_CAPTION.search(page_text)) and not any(b["t"] == "table" for b in blocks)


# ---------------------------------------------------------------- 値の検証

def _norm(s: str) -> str:
    return re.sub(r"[\s　]+", "", s).lower().replace("−", "-").replace("–", "-").replace("，", ",")


def verify_cells(rows: list[list[str]], page_text: str) -> list[list[int]]:
    """VLM の表のうち、ページの文字に出てこないセルの [行, 列]。空のセル・1 文字以下の記号は数えない。"""
    haystack = _norm(page_text)
    words = {_norm(w) for w in re.split(r"\s+", page_text) if w}
    bad: list[list[int]] = []
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            text = str(cell or "").strip()
            if len(re.sub(r"[\W_]", "", text)) < 2 and not re.search(r"\d", text):
                continue
            n = _norm(text)
            if n in haystack:
                continue
            tokens = [t for t in re.split(r"\s+", text) if re.sub(r"[\W_]", "", t)]
            if tokens and all(_norm(t) in words or _norm(t) in haystack for t in tokens):
                continue
            bad.append([r, c])
    return bad


def vlm_permitted(admission) -> bool:
    """この文書の画像を VLM へ渡してよいか。AI 利用が allowed で守る資料でないときだけ（購入した規格・案件・未公開の特許・
    local_only は、ローカルでも渡さない）。判定は documents.allowed_for と入口（intake）の方針の値だけを読む。"""
    from app.knowledge import documents

    policy = admission.policy or {}
    if not admission.store_fulltext or policy.get("protected", True) or admission.ai_use != "allowed":
        return False
    doc = {"ai_use": admission.ai_use, "sensitivity": admission.sensitivity, "collection": admission.collection,
           "shard": admission.shard, "policy": policy}
    return documents.allowed_for(doc, "cloud", bound=[admission.collection])


def passage(vlm: dict, page: int) -> str:
    """検索の断片の本文（未確認のセルには印）。"""
    unconfirmed = {tuple(x) for x in vlm.get("unconfirmed", [])}
    rows = [[(c + UNCONFIRMED if (r, i) in unconfirmed else c) for i, c in enumerate(row)]
            for r, row in enumerate(vlm["rows"])]
    from app.knowledge import docextract

    title = (vlm.get("title") or "").strip()
    return (f"{title}\n" if title else "") + f"（p.{page} の表・画像から VLM が読み取り・モデルの推論で未確認の値あり）\n" \
        + docextract.table_markdown(rows)


# ---------------------------------------------------------------- 画像と VLM

def render_region(pdf_path: Path, page: int, bbox: list[float] | None, dpi: int = VLM_DPI) -> bytes:
    """ページ（または範囲 bbox = PDF の点・左上原点）を PNG にする。長辺 MAX_SIDE_PX で打ち切る。"""
    import pypdfium2

    pdf = pypdfium2.PdfDocument(str(pdf_path))
    try:
        pg = pdf[page - 1]
        width, height = pg.get_size()
        scale = dpi / 72
        img = pg.render(scale=scale).to_pil().convert("RGB")
        if bbox:
            pad = 6
            x0, y0, x1, y1 = (max(bbox[0] - pad, 0), max(bbox[1] - pad, 0), min(bbox[2] + pad, width),
                              min(bbox[3] + pad, height))
            img = img.crop((int(x0 * scale), int(y0 * scale), int(x1 * scale), int(y1 * scale)))
    finally:
        pdf.close()
    if max(img.size) > MAX_SIDE_PX:
        ratio = MAX_SIDE_PX / max(img.size)
        img = img.resize((int(img.width * ratio), int(img.height * ratio)))
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    data = out.getvalue()
    while len(data) > pdf_ingest.MAX_IMAGE_BYTES and max(img.size) > 600:
        img = img.resize((int(img.width * 0.8), int(img.height * 0.8)))
        out = io.BytesIO()
        img.save(out, "PNG", optimize=True)
        data = out.getvalue()
    return data


def parse_tables(answer: str) -> list[dict]:
    """VLM の答えから表の JSON を取り出す（コードフェンス・前置き付きでも）。表ごとに {title, header_rows, rows}。"""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (answer or "").strip(), flags=re.M)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return []
    try:
        obj = json.loads(text[start:end + 1])
    except ValueError:
        return []
    items = obj.get("tables") if isinstance(obj.get("tables"), list) else [obj]
    out = []
    for item in items:
        rows = item.get("rows") if isinstance(item, dict) else None
        if not isinstance(rows, list):
            continue
        clean = [[("" if c is None else str(c)).strip() for c in r] for r in rows if isinstance(r, list)]
        clean = [r for r in clean if any(r)]
        if len(clean) >= 2 and max(len(r) for r in clean) >= 2:
            out.append({"title": str(item.get("title") or ""), "header_rows": int(item.get("header_rows") or 1)
                        if str(item.get("header_rows") or "1").isdigit() else 1, "rows": clean})
    return out


async def read_table(pdf_path: Path, page: int, bbox: list[float] | None, page_text: str, job=None) -> list[dict]:
    """範囲を画像にして VLM で読み、検証した表（複数のことがある）を返す。VLM が使えない・読めなければ []。"""
    import asyncio

    png = await asyncio.to_thread(render_region, pdf_path, page, bbox)
    answer, model = await pdf_ingest.vlm_ask(TABLE_PROMPT, png, job, max_tokens=4096)
    if not answer:
        return []
    out = []
    for t in parse_tables(answer):
        bad = verify_cells(t["rows"], page_text)
        cells = sum(1 for r in t["rows"] for c in r if c.strip())
        out.append({**t, "source": "vlm", "model": model, "page": page, "bbox": bbox, "dpi": VLM_DPI,
                    "cells": cells, "unconfirmed": bad})
    return out


async def refine_pages(pdf_path: Path, pages: list[dict], texts: dict[int, str], *, budget: int, job=None) -> dict:
    """塊のレイアウトのページ（docextract.extract の pages）を見て、読めない表を VLM で読み直し、block["vlm"] に足す。
    budget: 残りの VLM 表の数。戻り値は集計 {"tables", "pages", "cells", "unconfirmed", "model", "skipped"}。"""
    stat = {"tables": 0, "pages": [], "cells": 0, "unconfirmed": 0, "model": "", "skipped": 0, "unavailable": False}
    for entry in pages:
        n = entry["n"]
        text = texts.get(n, "")
        targets: list[tuple[dict | None, list[float] | None]] = []
        for b in entry["blocks"]:
            if b["t"] == "table" and quality_issues(b["rows"], b.get("cell_lines", 0)):
                b["issues"] = quality_issues(b["rows"], b.get("cell_lines", 0))
                targets.append((b, b["bbox"]))
        if not targets and caption_without_table(text, entry["blocks"]):
            targets.append((None, None))
        for block, bbox in targets:
            if stat["tables"] >= budget:
                stat["skipped"] += 1
                continue
            got = await read_table(pdf_path, n, bbox, text, job)
            if not got:
                stat["unavailable"] = True
                continue
            stat["tables"] += 1
            stat["pages"].append(n)
            for t in got:
                stat["cells"] += t["cells"]
                stat["unconfirmed"] += len(t["unconfirmed"])
                stat["model"] = t["model"]
            if block is not None:
                block["vlm"] = got[0]
                for extra in got[1:]:
                    entry["blocks"].append({"t": "table", "bbox": bbox, "id": f"{block['id']}v{len(entry['blocks'])}",
                                            "rows": extra["rows"], "size": 0, "vlm": extra, "vlm_only": True})
            else:
                for i, t in enumerate(got):
                    entry["blocks"].append({"t": "table", "bbox": [0, 0, entry["w"], entry["h"]],
                                            "id": f"v{n}_{i + 1}", "rows": t["rows"], "size": 0, "vlm": t, "vlm_only": True})
    return stat
