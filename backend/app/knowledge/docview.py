"""文書の構造（レイアウト・表・図）の保存と読み出し・軽量な原本の再構成。取り出しは docextract。

- 保存: レイアウトの JSON（asset role=layout）と図の WebP（role=layout_figure、meta.fig_id）を blob に置く。
  原本（role=original）はそのまま残す。ページの画像は保存せず、見比べるとき原本から都度描く（必要な大きさだけ）。
- 読み出し: 1 ページ分の再構成の HTML・元のページの WebP・表（JSON/CSV）。
"""
from __future__ import annotations

import functools
import json
import logging
from pathlib import Path

from app.knowledge import docextract, documents, store

logger = logging.getLogger("control_deck.knowledge.docview")
LAYOUT_ROLE = "layout"
FIGURE_ROLE = "layout_figure"


def compact(layout: dict) -> dict:
    """保存用に重複を省く（行の文字を持つ段落は、段落の文字を持たない。読むとき expand で戻す）。"""
    out = json.loads(json.dumps(layout))
    for page in out["pages"]:
        for b in page["blocks"]:
            if b.get("lines"):
                b.pop("text", None)
    return out


def expand(layout: dict) -> dict:
    for page in layout["pages"]:
        for b in page["blocks"]:
            if b.get("lines") and "text" not in b:
                b["text"] = " ".join(line[4] for line in b["lines"])
    return layout


def save_layout(shard: str, doc_id: int, result: docextract.Result, figure_shas: dict[str, str] | None = None) -> dict:
    """レイアウトと図を保存する。前の版があれば置き換える（blob は共有されうるので消さない）。
    figure_shas: 塊ごとに先に blob へ置いた図（id -> sha256。メモリに図を溜めない大きな文書用）。"""
    figs = {fid: store.put_blob(shard, data, "image/webp", role="figure") for fid, data in result.figures.items()}
    figs.update(figure_shas or {})
    body = json.dumps(compact(result.layout), ensure_ascii=False, separators=(",", ":")).encode()
    sha = store.put_blob(shard, body, "application/json", role="extraction")
    conn = store.connect(shard)
    try:
        conn.execute("DELETE FROM document_assets WHERE doc_id=? AND role IN (?,?)", (doc_id, LAYOUT_ROLE, FIGURE_ROLE))
        conn.execute("INSERT INTO document_assets(doc_id, sha256, role, ord, meta) VALUES(?,?,?,?,?)",
                     (doc_id, sha, LAYOUT_ROLE, 0, json.dumps({"engine": result.layout.get("engine"),
                                                              "version": result.layout.get("version")})))
        conn.executemany("INSERT INTO document_assets(doc_id, sha256, role, ord, meta) VALUES(?,?,?,?,?)",
                         [(doc_id, s, FIGURE_ROLE, i, json.dumps({"fig_id": fid})) for i, (fid, s) in enumerate(figs.items())])
        conn.commit()
    finally:
        conn.close()
    return {"layout_sha": sha, "figures": len(figs), "layout_bytes": len(body),
            "figure_bytes": result.stats.get("figure_bytes", sum(len(v) for v in result.figures.values()))}


def _assets(ref: str) -> list[dict]:
    return documents.get_document(ref)["assets"]


def load_layout(ref: str) -> tuple[dict, dict[str, str]] | None:
    """(レイアウト, 図の id -> blob の sha256)。まだ取り出していない文書は None。"""
    assets = _assets(ref)
    lay = next((a for a in assets if a["role"] == LAYOUT_ROLE), None)
    if lay is None:
        return None
    layout = expand(json.loads(store.blob_path(lay["sha256"]).read_text("utf-8")))
    figs = {a["meta"].get("fig_id"): a["sha256"] for a in assets if a["role"] == FIGURE_ROLE}
    return layout, figs


def summary(ref: str) -> dict | None:
    got = load_layout(ref)
    if got is None:
        return None
    layout, figs = got
    pages = [{"n": p["n"], "w": p["w"], "h": p["h"], "method": p["method"],
              "tables": sum(1 for b in p["blocks"] if b["t"] == "table"),
              "figures": sum(1 for b in p["blocks"] if b["t"] == "figure")} for p in layout["pages"]]
    return {"engine": layout.get("engine"), "page_count": layout.get("page_count"), "pages": pages}


def page_html(ref: str, page: int, mode: str = "layout") -> str:
    got = load_layout(ref)
    if got is None:
        raise store.KnowledgeError("構造の取り出しがありません")
    layout, figs = got
    return docextract.rebuild_html(
        layout, page, mode=mode, fig_url=lambda fid: f"/api/v1/knowledge/assets/{figs[fid]}" if fid in figs else None)


def tables(ref: str) -> list[dict]:
    got = load_layout(ref)
    if got is None:
        return []
    out = []
    for p in got[0]["pages"]:
        for b in p["blocks"]:
            if b["t"] == "table":
                out.append({"id": b["id"], "page": p["n"], "bbox": b["bbox"], "rows": b["rows"]})
    return out


def figures(ref: str) -> list[dict]:
    got = load_layout(ref)
    if got is None:
        return []
    layout, figs = got
    return [{"id": b["id"], "page": p["n"], "kind": b["kind"], "caption": b.get("caption", ""),
             "axis_text": b.get("axis_text", ""), "bbox": b["bbox"],
             "url": f"/api/v1/knowledge/assets/{figs[b['id']]}" if b["id"] in figs else None}
            for p in layout["pages"] for b in p["blocks"] if b["t"] == "figure"]


def original_pdf(ref: str) -> Path:
    asset = next((a for a in _assets(ref) if a["role"] == "original" and a.get("mime") == "application/pdf"), None)
    if asset is None:
        raise store.KnowledgeError("原本がありません")
    return store.blob_path(asset["sha256"])


@functools.lru_cache(maxsize=48)
def _page_webp(path: str, page: int) -> bytes:
    return docextract.render_page_image(Path(path), page)


def original_page_webp(ref: str, page: int) -> bytes:
    """元の PDF の 1 ページ（見比べ用の大きさの WebP）。保存せず都度描く。"""
    return _page_webp(str(original_pdf(ref)), page)


def build(ref: str, *, max_pages: int | None = None) -> dict:
    """保存済みの原本から構造を取り出して保存する（既存の文書への後付け・作り直し）。"""
    shard, doc_id = documents.parse_ref(ref)
    result = docextract.extract(original_pdf(ref), max_pages=max_pages)
    info = save_layout(shard, doc_id, result)
    return {**info, **result.stats}
