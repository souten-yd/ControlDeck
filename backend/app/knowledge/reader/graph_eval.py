"""グラフの数値化の精度評価（合成グラフ・式が分かる実物の図）。誤差 = （読んだ値 − 正解）÷ 軸の幅（対数軸は log10 の幅）。
縦の誤差（同じ x での y の差。単調な曲線向け）と、正解の曲線までの最短距離（x・y とも軸の幅で割る。段差・急な曲線向け）の 2 つを出す。
関門: 選ばれた方法で誤差の標準偏差 5% 以下（種類ごと）。使い方（評価のときだけ・本番の data を触らないよう成績の保存先を差し替える）:
  python -m app.knowledge.reader.graph_eval DIR OUT.json   （DIR に tools/graph_synth.py の出力）"""
from __future__ import annotations

import asyncio
import json
import math
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

from app.knowledge.reader import core, digitize as dg, graph as rg


def normalize(scale: str, v):
    v = np.asarray(v, float)
    return np.log10(v) if scale == "log" else v


def errors(scales: tuple[str, str], read, truth_x, truth_y, x_range, y_range) -> dict:
    sx = abs(normalize(scales[0], x_range[1]) - normalize(scales[0], x_range[0]))
    sy = abs(normalize(scales[1], y_range[1]) - normalize(scales[1], y_range[0]))
    rx, ry = normalize(scales[0], [p[0] for p in read]) / sx, normalize(scales[1], [p[1] for p in read]) / sy
    tx, ty = normalize(scales[0], truth_x) / sx, normalize(scales[1], truth_y) / sy
    order = np.argsort(tx)
    inside = (rx >= tx.min()) & (rx <= tx.max())
    vert = ry[inside] - np.interp(rx[inside], tx[order], ty[order])
    a, b = np.stack([tx[:-1], ty[:-1]], axis=1), np.stack([tx[1:], ty[1:]], axis=1)      # 正解の折れ線の線分（段差の縦の線も線分）
    ab = b - a
    denom = np.maximum((ab ** 2).sum(axis=1), 1e-18)
    dist = np.empty(len(rx))
    for k, (px, py) in enumerate(zip(rx, ry)):
        t = np.clip(((px - a[:, 0]) * ab[:, 0] + (py - a[:, 1]) * ab[:, 1]) / denom, 0, 1)
        dist[k] = np.sqrt(((a + ab * t[:, None] - np.array([px, py])) ** 2).sum(axis=1)).min()
    return {"vert": vert, "dist": dist}


async def _one(g: dict, directory: Path, only: str | None) -> list[dict]:
    pdf = directory / f"{g['name']}.pdf"
    spec = {"title": "", "x_axis": {"name": "", "unit": "", "scale": "log" if g["xlog"] else "linear"},
            "y_axis": {"name": "", "unit": "", "scale": "log" if g["ylog"] else "linear"},
            "curves": [{"name": c["name"], "color": c["color"], "style": ""} for c in g["curves"]], "notes": ""}
    t0 = time.monotonic()
    got = await rg.read_page(pdf, {"page": 1, "label": g["name"], "caption": "", "bbox": None}, "", vlm_ok=False, only=only, spec=spec)
    sec = time.monotonic() - t0
    head = {"name": g["name"], "axes": ("対数" if g["xlog"] else "線形") + "×" + ("対数" if g["ylog"] else "線形"), "curves": g["ncurve"],
            "grid": g["grid"], "raster_curves": g["raster_curves"], "only": only or "auto"}
    if got is None:
        return [{**head, "error": "取れない", "seconds": sec}]
    rows = []
    scales = (got["x_axis"]["scale"], got["y_axis"]["scale"])
    for i, c in enumerate(g["curves"]):
        mine = next((x for x in got["curves"] if x["name"] == c["name"]), None)
        if mine is None:
            rows.append({**head, "curve": i, "error": "曲線が取れない", "seconds": sec})
            continue
        e = errors(scales, mine["points"], c["x"], c["y"], g["x_range"], g["y_range"])
        rows.append({**head, "curve": i, "kind": c["kind"], "method": got["method"], "score": got["score"], "n": len(mine["points"]),
                     "vert_std": float(e["vert"].std()) if len(e["vert"]) else None, "dist_rms": float(math.sqrt((e["dist"] ** 2).mean())),
                     "dist_max": float(e["dist"].max()), "seconds": round(sec, 3)})
    return rows


def run(directory: Path) -> list[dict]:
    index = json.loads((directory / "index.json").read_text())
    rows: list[dict] = []
    for g in index:
        for only in (None, "vector", "raster"):
            if only == "vector" and g["raster_curves"]:
                continue
            rows += asyncio.run(_one(g, directory, only))
    return rows


def table(rows: list[dict]) -> list[dict]:
    """方法（only）× 題材（軸の種類）ごとの標準偏差の最大・距離の rms の最大・時間の平均。"""
    groups: dict = {}
    for r in rows:
        groups.setdefault((r["only"], r["axes"]), []).append(r)
    out = []
    for (only, axes), rs in sorted(groups.items()):
        ok = [r for r in rs if "error" not in r]
        out.append({"only": only, "axes": axes, "n": len(rs), "failed": len(rs) - len(ok),
                    "dist_rms_max": max((r["dist_rms"] for r in ok), default=None), "dist_max": max((r["dist_max"] for r in ok), default=None),
                    "vert_std_max_nonstep": max((r["vert_std"] for r in ok if r.get("kind") != "step" and r.get("vert_std") is not None), default=None),
                    "seconds": round(float(np.mean([r["seconds"] for r in rs])), 3),
                    "chosen": {m: sum(1 for r in ok if r.get("method") == m) for m in ("vector", "raster")} if only == "auto" else None})
    return out


if __name__ == "__main__":
    scratch = Path(tempfile.mkdtemp(prefix="graph-eval-"))
    core._stats_path = lambda: scratch / "reader-methods.json"          # 評価では本番の data に成績を書かない
    rows = run(Path(sys.argv[1]))
    Path(sys.argv[2]).write_text(json.dumps({"rows": rows, "table": table(rows)}, ensure_ascii=False, indent=1))
    for t in table(rows):
        print(json.dumps(t, ensure_ascii=False))
