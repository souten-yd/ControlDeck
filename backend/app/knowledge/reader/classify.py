"""図表の「まず何が写っているか」の分類（2026-12-02 利用者「グラフの中に表があるパターンや、表と誤認しているパターンもあった。適切に VLM で読み取って」）。

種類: graph（グラフ・波形）/ table（表）/ graph_with_table（グラフの中に表・凡例の表・数値の表がある図）/ diagram（流れ図・構成図・回路図・図面）/ photo（写真）/ text（文章）。
- 規則（rules）: VLM を使わない前段。配置が「表」と見た罫線が、グラフの枠の中・図の中にあるときは、表でなくグラフ／図の一部とみなす
  （中身が数値の表なら graph_with_table＝表も残す）。自動の取り込みの方法の選定の前に呼ぶ（分類が graph なら表の方法を使わない）。
- VLM（表の読みの指示に分類を含める 1 回・全部読み＝vlm_full の最初の 1 回）: 範囲の中身を分類してから種類ごとに読む。
- 結果は block["classification"] = {kind, reason, by（rules / vlm）} に残す。表でないと分かったブロックは block["not_table"]=True（検索・再構成で表として出さない）。
判定（VLM へ渡してよいか）は呼び出し側が持ち、ここでは書かない。
"""
from __future__ import annotations

import json
import re

KINDS = ("graph", "table", "graph_with_table", "diagram", "photo", "text")
NOT_TABLE = ("graph", "diagram", "photo", "text")
JA = {"graph": "グラフ", "table": "表", "graph_with_table": "グラフの中の表", "diagram": "図（流れ図・構成図など）", "photo": "写真", "text": "文章"}

KIND_INSTRUCTION = (
    "kind は画像に主に何が写っているかで、graph（軸のあるグラフ・波形）・table（行と列の表）・graph_with_table（グラフの中に表・凡例の表・数値の表がある図）・"
    "diagram（流れ図・構成図・回路図・図面）・photo（写真）・text（文章だけ）のどれか 1 つ。罫線で囲まれた箱が並ぶだけの流れ図・グラフの枠や目盛りの罫線は table ではない。")

CLASSIFY_PROMPT = (
    "これは技術文書の画像です。まず画像に何が写っているかだけを分類し、JSON だけで返してください（説明・前置きは不要）。形式: "
    "{\"kind\": \"...\", \"reason\": \"そう判断した理由を 1 文\", \"has_table\": 表が含まれるか(true/false), \"has_graph\": グラフが含まれるか(true/false)}。"
    + KIND_INSTRUCTION)


def parse_classification(answer: str | None) -> dict | None:
    """VLM の答えから分類を取り出す。種類が読めなければ None（呼ぶ側は表として続ける＝今までの振る舞い）。"""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (answer or "").strip(), flags=re.M)
    s, e = text.find("{"), text.rfind("}")
    if s < 0 or e <= s:
        return None
    try:
        obj = json.loads(text[s:e + 1])
    except ValueError:
        return None
    kind = str(obj.get("kind") or "").strip().lower() if isinstance(obj, dict) else ""
    kind = {"chart": "graph", "plot": "graph", "flowchart": "diagram", "figure": "diagram", "image": "photo"}.get(kind, kind)
    if kind not in KINDS:
        return None
    return {"kind": kind, "reason": str(obj.get("reason") or "")[:300], "by": "vlm",
            "has_table": bool(obj.get("has_table")) or kind in ("table", "graph_with_table"),
            "has_graph": bool(obj.get("has_graph")) or kind in ("graph", "graph_with_table")}


def _overlap(a: list[float], b: list[float]) -> float:
    """a のうち b と重なる面積の割合。"""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    area = max((a[2] - a[0]) * (a[3] - a[1]), 1e-9)
    return max(w, 0) * max(h, 0) / area


def numeric_table(rows: list[list[str]]) -> bool:
    """数値を載せた本当の表（列が 2 以上・中身のあるセルの半分以上が数値を含む）。"""
    filled = [c for r in rows for c in r if str(c).strip()]
    if len(filled) < 4 or max(len(r) for r in rows) < 2:
        return False
    return sum(1 for c in filled if re.search(r"\d", str(c))) / len(filled) >= 0.5


def rules(table_rows: list[list[str]], table_bbox: list[float], graph_frames: list[list[float]], figure_boxes: list[list[float]]) -> dict | None:
    """配置が表と見た罫線の分類（VLM なし）。None は規則では決められない（普通の表）。
    graph_frames: 較正して数値化できたグラフの枠。figure_boxes: 配置が図・グラフ・図面と見た範囲。"""
    from app.knowledge import pdf_tables

    inside_graph = any(_overlap(table_bbox, f) >= 0.5 for f in graph_frames)
    inside_figure = any(_overlap(table_bbox, f) >= 0.5 for f in figure_boxes)
    if inside_graph:
        if numeric_table(table_rows) and not pdf_tables.figure_like(table_rows) and not pdf_tables.quality_issues(table_rows):
            return {"kind": "graph_with_table", "reason": "グラフの枠の中にあるが、数値を載せた表として読めている（表も残す）", "by": "rules", "has_table": True, "has_graph": True}
        return {"kind": "graph", "reason": "グラフの枠の中の罫線（目盛り・グリッド・吹き出し）を表と取り違えている", "by": "rules", "has_table": False, "has_graph": True}
    if inside_figure and pdf_tables.figure_like(table_rows):
        return {"kind": "diagram", "reason": "図の範囲の中の罫線の箱（中身の乏しい箱・目盛りの断片）を表と取り違えている", "by": "rules", "has_table": False, "has_graph": False}
    return None


def mark(block: dict, cls: dict) -> None:
    """ブロックに分類を残す。表でなければ not_table（検索・再構成で表として出さない）。"""
    block["classification"] = cls
    if cls["kind"] in NOT_TABLE:
        block["not_table"] = True
    else:
        block.pop("not_table", None)


def classify_tables(pages: list[dict]) -> dict:
    """ページごとに、数値化できたグラフの枠・配置の図の範囲と重なる罫線の表を規則で分類して block.classification に残す（VLM なし）。
    戻り {"graph": n, "graph_with_table": n, "diagram": n}（表でないと分かった数など）。"""
    stat = {"graph": 0, "graph_with_table": 0, "diagram": 0}
    for entry in pages:
        frames = [b["bbox"] for b in entry["blocks"] if b["t"] == "graph"]
        figures = [b["bbox"] for b in entry["blocks"] if b["t"] == "figure"]
        if not frames and not figures:
            continue
        for b in entry["blocks"]:
            if b["t"] != "table" or b.get("vlm_only") or b.get("classification"):
                continue
            cls = rules(b["rows"], b["bbox"], frames, figures)
            if cls is not None:
                mark(b, cls)
                stat[cls["kind"]] += 1
    return stat
