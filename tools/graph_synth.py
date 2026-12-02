"""グラフの数値化の評価用に、既知の関数の合成グラフ（PDF）と正解（JSON）を作る。matplotlib が要る（本体の依存ではない。
評価のときだけ別の venv の Python で実行する: <別 venv>/bin/python tools/graph_synth.py OUTDIR [N]）。
種類: 線形/片対数(x)/片対数(y)/両対数 × 曲線 1〜4 本 × グリッドあり/なし × ベクター/曲線だけ画像（rasterized）。200dpi。"""
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

COLORS = [("black", "#000000"), ("red", "#d62020"), ("blue", "#1f3fd8"), ("green", "#1e9e32")]


def funcs(rng, xlog: bool, ylog: bool):
    x0, x1 = (1.0, 1000.0) if xlog else (0.0, 10.0)
    y0, y1 = (1.0, 1000.0) if ylog else (0.0, 100.0)
    def make(kind, k):
        if kind == "step":
            edges = [x0 + (x1 - x0) * f for f in (0.2, 0.5, 0.75)] if not xlog else [10 ** (3 * f) for f in (0.25, 0.5, 0.75)]
            levels = [0.2, 0.6, 0.35, 0.8]
            def f(x):
                i = np.searchsorted(edges, x)
                v = np.array(levels)[i] * (1 + 0.05 * k)
                return (10 ** (3 * v)) if ylog else y0 + (y1 - y0) * v
            return f, True
        if kind == "line":
            return (lambda x: (10 ** (3 * (0.15 + 0.1 * k + 0.5 * (np.log10(x) / 3)))) if (ylog and xlog) else
                    ((10 ** (3 * (0.2 + 0.1 * k + 0.5 * (x - x0) / (x1 - x0)))) if ylog else
                     (y0 + (y1 - y0) * (0.15 + 0.1 * k + 0.5 * (np.log10(x) / 3)) if xlog else y0 + (y1 - y0) * (0.15 + 0.1 * k + 0.5 * (x - x0) / (x1 - x0))))), False
        if kind == "sine":
            def f(x):
                t = (np.log10(x) / 3) if xlog else (x - x0) / (x1 - x0)
                v = 0.5 + 0.3 * np.sin(2 * np.pi * (t * (1 + 0.5 * k)) + k)
                return (10 ** (3 * v)) if ylog else y0 + (y1 - y0) * v
            return f, False
        def f(x):
            t = (np.log10(x) / 3) if xlog else (x - x0) / (x1 - x0)
            v = 0.9 * np.exp(-3 * t * (1 + 0.3 * k)) + 0.05
            return (10 ** (3 * v)) if ylog else y0 + (y1 - y0) * v
        return f, False
    return (x0, x1, y0, y1), make


def main(out: Path, n: int = 24):
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(7)
    index = []
    kinds = ["sine", "exp", "step", "line"]
    for i in range(n):
        xlog, ylog = [(False, False), (True, False), (False, True), (True, True)][i % 4]
        ncurve = 1 + (i // 4) % 4
        grid = (i // 2) % 2 == 0
        raster_curves = i % 3 == 2
        (x0, x1, y0, y1), make = funcs(rng, xlog, ylog)
        fig, ax = plt.subplots(figsize=(6.5, 4.2), dpi=200)
        truth = []
        for c in range(ncurve):
            kind = kinds[(i + c) % 4]
            f, step = make(kind, c)
            xs = np.logspace(0, 3, 4000) if xlog else np.linspace(x0, x1, 4000)
            ys = f(xs)
            ax.plot(xs, ys, color=COLORS[c][1], linewidth=1.6, rasterized=raster_curves, drawstyle="default",
                    linestyle="-")
            truth.append({"name": f"曲線{c + 1}", "color": COLORS[c][0], "x": xs.tolist(), "y": ys.tolist(), "kind": kind})
        ax.set_xscale("log" if xlog else "linear")
        ax.set_yscale("log" if ylog else "linear")
        from matplotlib.ticker import ScalarFormatter
        for axis in (ax.xaxis, ax.yaxis):
            axis.set_major_formatter(ScalarFormatter())      # 対数軸も 1・10・100 の文字にする（10^n の数式にしない）
        ax.set_xlim(x0, x1)
        ax.set_ylim(y0, y1)
        if grid:
            ax.grid(True, which="major", color="#c8c8c8", linewidth=0.7)
        ax.set_xlabel("Time (s)")
        ax.set_ylabel("Level (V)")
        ax.set_title(f"Synthetic {i + 1}")
        name = f"syn{i + 1:02d}"
        fig.savefig(out / f"{name}.pdf", dpi=200)
        plt.close(fig)
        index.append({"name": name, "xlog": xlog, "ylog": ylog, "ncurve": ncurve, "grid": grid, "raster_curves": raster_curves,
                      "x_range": [x0, x1], "y_range": [y0, y1], "curves": truth})
    # 軸の枠に重なって走る線・グリッドに重なる線（704F 図 14 の不足電圧の 0 V の区間型）。黒い曲線＋黒いグリッド。
    for j in range(8):
        i = n + j
        xlog, ylog = [(False, False), (True, False), (False, True), (True, True)][j % 4]
        raster_curves = j >= 4
        (x0, x1, y0, y1), _ = funcs(rng, xlog, ylog)
        fig, ax = plt.subplots(figsize=(6.5, 4.2), dpi=200)
        xs = np.logspace(0, 3, 4000) if xlog else np.linspace(x0, x1, 4000)
        cut = 10 ** 1.5 if xlog else 0.35 * (x1 - x0)
        high = 10 ** 2.2 if ylog else 0.85 * (y1 - y0)
        mid = 10 ** 1.0 if ylog else 0.6 * (y1 - y0)       # グリッド線の上
        lo = np.where(xs < cut, y0, high)                         # 枠の下辺（軸）の上を走り、cut で立ち上がる
        flat = np.where(xs > cut * 1.3, mid, np.nan)          # 立ち上がりと交差しない（同色の交差は分けられない）。グリッドの上を走る
        for ys, name in ((lo, "軸の上の段差"), (flat, "グリッドの上の線")):
            ax.plot(xs, ys, color="#000000", linewidth=1.8, rasterized=raster_curves)
        ax.set_xscale("log" if xlog else "linear")
        ax.set_yscale("log" if ylog else "linear")
        from matplotlib.ticker import ScalarFormatter
        for axis in (ax.xaxis, ax.yaxis):
            axis.set_major_formatter(ScalarFormatter())        # 軸の種類を決めた後に付ける（先だと対数軸で上書きされ 10^3 の数式になる）
        ax.set_xlim(x0, x1)
        ax.set_ylim(y0, y1)
        ax.grid(True, which="major", color="#000000", linewidth=0.6)
        ax.set_xlabel("Time (s)")
        ax.set_ylabel("Level (V)")
        name = f"ax{j + 1:02d}"
        fig.savefig(out / f"{name}.pdf", dpi=200)
        plt.close(fig)
        index.append({"name": name, "xlog": xlog, "ylog": ylog, "ncurve": 2, "grid": True, "raster_curves": raster_curves, "overlap": True,
                      "x_range": [x0, x1], "y_range": [y0, y1],
                      "curves": [{"name": "軸の上の段差", "color": "black", "x": xs.tolist(), "y": lo.tolist(), "kind": "step"},
                                 {"name": "グリッドの上の線", "color": "black", "x": xs[xs > cut * 1.3].tolist(), "y": flat[xs > cut * 1.3].tolist(), "kind": "line"}]})
    (out / "index.json").write_text(json.dumps(index))
    print(len(index), "graphs ->", out)


if __name__ == "__main__":
    main(Path(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 24)
