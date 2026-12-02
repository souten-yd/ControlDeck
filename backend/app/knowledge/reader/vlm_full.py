"""👁️（VLM）ボタンの読み取り＝全部読み（method=vlm_full。2026-12-02 利用者「knowledge の画像からグラフや表を認識する機能、👁️ ボタンをつけて VLM で読み取って。
グラフの中に表があるパターンや、表と誤認しているパターンもあった」）。

流れ: 範囲（図表の範囲を少し広げたもの／ページ全体）を画像にして VLM に ① まず何が写っているかを分類させ（classify.CLASSIFY_PROMPT）、
② 種類ごとに読む — graph: 軸と曲線の仕様を VLM が返し点は較正して数値化（graph.read_page）／ table: 行列（pdf_tables.read_table）／
graph_with_table: グラフと表を別々の部品として両方／ diagram・photo・text: 説明（pdf_ingest.describe_page）。表と誤認していた図は表にしない。
結果は版（blocks の versions）に積み、今の読みと並べて採る／戻す。VLM へ渡してよいかは呼び出し側（blocks.reextract が pdf_tables.vlm_permitted_doc＝入口の方針を読む）。
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from app.knowledge import pdf_ingest, pdf_tables
from app.knowledge.reader import classify, graph as reader_graph

MARGIN = 40.0         # 範囲を広げる幅（点）。軸の目盛りの数字・題は枠の外にある


def expand(bbox: list[float] | None, w: float, h: float) -> list[float] | None:
    if not bbox:
        return None
    return [max(bbox[0] - MARGIN, 0), max(bbox[1] - MARGIN, 0), min(bbox[2] + MARGIN, w), min(bbox[3] + MARGIN, h)]


async def read(pdf_path: Path, page: int, bbox: list[float] | None, page_text: str, *, w: float, h: float, label: str = "", job=None) -> dict:
    """範囲を VLM で全部読む。戻り {"full": True, "classification", "graph": vlm_graph|None, "tables": [...], "description": str|None, "model", "page", "bbox"}。"""
    region = expand(bbox, w, h)
    png = await asyncio.to_thread(pdf_tables.render_region, pdf_path, page, region)
    answer, model = await pdf_ingest.vlm_ask(classify.CLASSIFY_PROMPT, png, job, max_tokens=400)
    cls = classify.parse_classification(answer)
    if cls is None:
        # 分類が読めないとき: 範囲に軸の数字が並んでいればグラフ、そうでなければ表として続ける（今までの読み）
        cls = {"kind": "table", "reason": "VLM の分類が読めなかったので表として読む", "by": "fallback", "has_table": True, "has_graph": False}
    out = {"full": True, "classification": cls, "graph": None, "tables": [], "description": None, "model": model, "page": page, "bbox": bbox, "method": "vlm_full"}
    kind = cls["kind"]
    if kind in ("graph", "graph_with_table"):
        item = {"page": page, "label": label, "caption": "", "bbox": region}
        g = await reader_graph.read_page(pdf_path, item, page_text, vlm_ok=True, job=job)
        out["graph"] = g
        if g is None:
            out["classification"] = {**cls, "reason": cls["reason"] + "（軸の目盛りを較正できず、グラフの数値化はできなかった。説明で残す）"}
    if kind in ("table", "graph_with_table"):
        tables = await pdf_tables.read_table(pdf_path, page, region, page_text, job)
        out["tables"] = tables or []
        if kind == "table" and not out["tables"]:
            out["classification"] = {**cls, "kind": "diagram", "reason": cls["reason"] + "（表として読めなかった。図の説明で残す）"}
            kind = "diagram"
    if kind in ("diagram", "photo", "text") or (kind == "graph" and out["graph"] is None):
        out["description"] = await pdf_ingest.describe_page(png, job)
    return out


def shape(res: dict | None) -> dict | None:
    """画面で並べる形。"""
    if res is None:
        return None
    g = res.get("graph")
    return {"classification": res["classification"],
            "curves": [{"name": c["name"], "markdown": reader_graph.markdown(c, g["x_axis"], g["y_axis"])} for c in g["curves"]] if g else None,
            "tables": [t["rows"] for t in res.get("tables") or []] or None, "description": res.get("description"), "method": "vlm_full",
            "unconfirmed": bool(g and g.get("unconfirmed"))}


def passages(block_id: str, res: dict, page: int) -> list[dict]:
    """検索の断片（分類・グラフの表・表・説明）。区分は元の資料の方針に従う（断片の保存先は同じ文書）。"""
    out: list[dict] = []
    g = res.get("graph")
    cls = res["classification"]
    if g:
        out += reader_graph.passages({"id": block_id, "bbox": res.get("bbox") or [0, 0, 1, 1], "vlm_graph": g})
    for i, t in enumerate(res.get("tables") or []):
        out.append({"text": pdf_tables.passage(t, page), "locator": {"page": page, "kind": "table", "id": block_id, "source": "vlm_full", "basis": "model_inference", "part": i}})
    if res.get("description"):
        out.append({"text": f"（p.{page} の{classify.JA.get(cls['kind'], '図')}・VLM の説明・モデルの推論で未確認）\n{res['description']}",
                    "locator": {"page": page, "kind": "figure", "id": block_id, "source": "vlm_full", "basis": "model_inference"}})
    return out
