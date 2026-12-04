"""取り込み品質の段（2026-12-04 利用者「取り込み品質を選択できるようにして」。調査: ~/ControlDeck-評価/2026-12-04-図表の取り込み方式の調査.md §7）。

段で変えるのは 3 つだけ: VLM を使う範囲（vlm_scope）・VLM の回数（graph_votes・compare）・検証の厳しさ（突き合わせ・ページ全体の欠落率）。
新しい系統は作らない: 図表の方法は reader/core.py の登録表、版は reader/blocks.py の block.versions、ページ全体 VLM は reader/vlm_full.py を使う。

| 段 | VLM の範囲 | 動き |
|---|---|---|
| fast（速い） | なし | 機械だけ。崩れた表は警告だけ（VLM に渡さない）。断念した枠は画像で残す |
| standard（標準・既定） | 崩れ・低点数・走査頁の枠 | 今の方式（機械→基準に届かないときだけ VLM。届いたら止める） |
| high（高品質） | 表・グラフの枠の全件 | 全部試して突き合わせる（core.choose の compare）。セルを文字層・機械の結果と照らし、一致は確定・食い違いは両案を版で残して印。グラフは意味づけを 3 回出して多数決（点は機械） |
| max（最高） | 上に加え全ページ | ページ全体を VLM でも読み（vlm_full）、機械の抽出から落ちた表・グラフを拾い、文字層との欠落率を出す |

VLM へ渡してよいかの判定はここに書かない（pdf_tables.vlm_permitted / vlm_permitted_doc の結果の bool を呼ぶ側が渡す）。
"""
from __future__ import annotations

import json
import logging
import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("control_deck.knowledge.reader.tiers")


@dataclass(frozen=True)
class Tier:
    name: str
    label: str
    rank: int
    vlm_scope: str            # none / issues / frames / pages
    compare: bool             # 機械と VLM の両方で読んで突き合わせる（止めない）
    graph_votes: int          # グラフの意味づけを VLM に出させる回数（多数決）
    full_page: bool           # ページ全体を VLM でも読む
    budget: int               # 文書あたりの VLM への問い合わせの上限
    summary: str
    eta: str                  # 時間の目安（画面に出す）


TIERS: dict[str, Tier] = {t.name: t for t in (
    Tier("fast", "速い", 0, "none", False, 1, False, 0,
         "機械だけで読みます（画像モデルは使いません）。崩れた表は警告を付けるだけで、読み直しません。", "1 ページあたり 1 秒前後"),
    Tier("standard", "標準", 1, "issues", False, 1, False, 400,
         "機械で読み、崩れた表・点数の低い図・文字のないページだけ画像モデルで読み直します。", "1 ページあたり数秒（崩れた表が多いと増えます）"),
    Tier("high", "高品質", 2, "frames", True, 3, False, 1600,
         "表とグラフの枠をすべて機械と画像モデルの両方で読み、セルを突き合わせます。食い違いは両方を残して印を付けます。グラフの意味づけは 3 回読んで多数決します。",
         "表・グラフ 1 つあたり数十秒。表の多い文書は数十分〜数時間"),
    Tier("max", "最高", 3, "pages", True, 3, True, 3200,
         "高品質に加え、ページ全体も画像モデルで読み、機械が取りこぼした表・グラフを拾い、文字層との欠落率を出します。",
         "1 ページあたり数十秒。数百ページの文書は数時間〜1 日"),
)}
DEFAULT_NAME = "standard"


def _settings_path() -> Path:
    from app.config import data_dir

    return data_dir() / "knowledge" / "ingest-quality.json"


def default_name() -> str:
    """設定の既定の段（無い・壊れていれば standard）。"""
    try:
        name = json.loads(_settings_path().read_text("utf-8")).get("default")
    except (OSError, ValueError, AttributeError):
        return DEFAULT_NAME
    return name if name in TIERS else DEFAULT_NAME


def set_default(name: str) -> str:
    from app.jsonfile import write_json

    if name not in TIERS:
        raise ValueError(f"不明な品質の段: {name}")
    write_json(_settings_path(), {**_read_settings(), "default": name}, make_parents=True)       # 他の設定（同時数など）を消さない
    return name


# ---------------------------------------------------------------- 表の読みの並列・送り先の設定（2026-12-04 文書専用 VLM の実測）

DEFAULT_VLM_CONCURRENCY = 4        # 実測: VLM は同時 4〜8 本で頭打ち（Paddle 68 件/分・MinerU 26 件/分・qwen 35 件/分）
MAX_VLM_CONCURRENCY = 16
DEFAULT_EXCLUSIVE_CONCURRENCY = 8
DEFAULT_EXCLUSIVE_MAX_SECONDS = 4 * 3600
DEFAULT_RENDER_WORKERS = 2         # 実測: 描画＋機械の抽出は 2 プロセスで VLM より 2 桁速い


def _read_settings() -> dict:
    try:
        data = json.loads(_settings_path().read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _int_setting(key: str, default: int, low: int, high: int) -> int:
    try:
        value = int(_read_settings().get(key, default))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


def vlm_concurrency(exclusive: bool = False) -> int:
    """1 冊の中で表・図の VLM を同時に投げる本数。環境変数 CONTROL_DECK_PDF_VLM_CONCURRENCY が設定より先。"""
    env = os.environ.get("CONTROL_DECK_PDF_VLM_CONCURRENCY")
    if env and env.isdigit():
        return max(1, min(MAX_VLM_CONCURRENCY, int(env)))
    if exclusive:
        return _int_setting("exclusive_concurrency", DEFAULT_EXCLUSIVE_CONCURRENCY, 1, MAX_VLM_CONCURRENCY)
    return _int_setting("vlm_concurrency", DEFAULT_VLM_CONCURRENCY, 1, MAX_VLM_CONCURRENCY)


def render_workers() -> int:
    env = os.environ.get("CONTROL_DECK_RENDER_WORKERS")
    if env and env.isdigit():
        return max(0, min(8, int(env)))
    return _int_setting("render_workers", DEFAULT_RENDER_WORKERS, 0, 8)


def table_vlm_enabled() -> bool:
    """表専用の VLM（登録があるときだけ使う）を使うか。切ると今の vision（qwen 等）だけ。"""
    return _read_settings().get("table_vlm", True) is not False


def exclusive_max_seconds() -> int:
    return _int_setting("exclusive_max_seconds", DEFAULT_EXCLUSIVE_MAX_SECONDS, 60, 24 * 3600)


def settings_view() -> dict:
    return {"default": default_name(), "vlm_concurrency": vlm_concurrency(), "exclusive_concurrency": vlm_concurrency(True),
            "render_workers": render_workers(), "table_vlm": table_vlm_enabled(), "exclusive_max_seconds": exclusive_max_seconds()}


def update_settings(values: dict) -> dict:
    """同時数・表専用 VLM の入切・占有の最長時間を保存する（範囲外は丸める）。"""
    from app.jsonfile import write_json

    cur = _read_settings()
    for key, low, high in (("vlm_concurrency", 1, MAX_VLM_CONCURRENCY), ("exclusive_concurrency", 1, MAX_VLM_CONCURRENCY),
                           ("render_workers", 0, 8), ("exclusive_max_seconds", 60, 24 * 3600)):
        if values.get(key) is not None:
            cur[key] = max(low, min(high, int(values[key])))
    if values.get("table_vlm") is not None:
        cur["table_vlm"] = bool(values["table_vlm"])
    write_json(_settings_path(), cur, make_parents=True)
    return settings_view()


def resolve(name: str | None) -> Tier:
    """指定（取り込み・読み直しのとき）→ 設定の既定 → standard の順。不明な名前は standard。"""
    if name in TIERS:
        return TIERS[name]
    return TIERS[default_name()] if name is None else TIERS[DEFAULT_NAME]


def rank_of(name: str | None) -> int:
    return TIERS[name].rank if name in TIERS else TIERS[DEFAULT_NAME].rank


def describe() -> list[dict]:
    return [{"name": t.name, "label": t.label, "summary": t.summary, "eta": t.eta, "vlm_scope": t.vlm_scope, "rank": t.rank} for t in TIERS.values()]


# ---------------------------------------------------------------- 表の突き合わせ（高品質以上）

AGREE = 0.9           # セルの一致率がこれ以上なら「一致」（確定）


def reconcile(machine: list[list[str]], vlm: list[list[str]], page_text: str) -> dict:
    """機械の表と VLM の表をセルごとに突き合わせる。形が同じなら位置ごと・違えば語の集合で。
    戻り {"status": confirmed|disagree, "agreement", "same_shape", "cells", "mismatch": [{r, c, machine, vlm, machine_in_text, vlm_in_text}]}。
    どちらが文字層に出るか（in_text）を付け、食い違いのセルを人が判断できるようにする（捨てない）。"""
    from app.knowledge import pdf_tables
    from app.knowledge.reader import tables as reader_tables

    norm = pdf_tables._norm
    agreement = reader_tables.agreement(machine, vlm)
    same_shape = len(machine) == len(vlm) and all(len(a) == len(b) for a, b in zip(machine, vlm))
    mismatch: list[dict] = []
    cells = 0
    if same_shape:
        hay = norm(page_text)
        for r, (ra, rb) in enumerate(zip(machine, vlm)):
            for c, (a, b) in enumerate(zip(ra, rb)):
                if not (a.strip() or b.strip()):
                    continue
                cells += 1
                if norm(a) != norm(b):
                    mismatch.append({"r": r, "c": c, "machine": a, "vlm": b,
                                     "machine_in_text": bool(norm(a)) and norm(a) in hay, "vlm_in_text": bool(norm(b)) and norm(b) in hay})
    else:
        cells = max(sum(1 for r in machine for c in r if c.strip()), sum(1 for r in vlm for c in r if c.strip()))
    ok = agreement >= AGREE and (not same_shape or len(mismatch) <= max(1, int(cells * 0.05)))
    return {"status": "confirmed" if ok else "disagree", "agreement": round(agreement, 3), "same_shape": same_shape,
            "cells": cells, "mismatch_count": len(mismatch) if same_shape else None, "mismatch": mismatch[:60]}


# ---------------------------------------------------------------- ページ全体の読み（最高）

_TOKEN = re.compile(r"[A-Za-z]{3,}|[-+]?\d[\d.,]*")


def _tokens(text: str) -> list[str]:
    from app.knowledge import pdf_tables

    return [pdf_tables._norm(t) for t in _TOKEN.findall(text or "")]


def _page_content_text(entry: dict) -> str:
    """機械の抽出に入っている文字（本文・表のセル・VLM の表・グラフの名前と単位）。"""
    parts: list[str] = []
    for b in entry["blocks"]:
        if b.get("text"):
            parts.append(b["text"])
        for line in b.get("lines") or []:
            parts.append(line[4])
        for r in b.get("rows") or []:
            parts.extend(r)
        for r in (b.get("vlm") or {}).get("rows") or []:
            parts.extend(r)
        g = b.get("vlm_graph")
        if g:
            parts += [g.get("title", ""), g["x_axis"].get("name", ""), g["y_axis"].get("name", ""), *[c["name"] for c in g["curves"]]]
        if b.get("axis_text") or b.get("caption"):
            parts += [b.get("axis_text", ""), b.get("caption", "")]
    return " ".join(parts)


def _vlm_text(res: dict) -> str:
    parts = [res.get("description") or ""]
    for t in res.get("tables") or []:
        parts += [c for r in t["rows"] for c in r]
    g = res.get("graph")
    if g:
        parts += [g.get("title", ""), g["x_axis"].get("name", ""), g["y_axis"].get("name", ""), *[c["name"] for c in g["curves"]]]
    return " ".join(parts)


def page_gap(entry: dict, page_text: str, res: dict) -> dict:
    """ページの文字層の語（3 字以上の英単語・数値）のうち、機械の抽出にも VLM の読みにも出ない割合（missing_rate）と、
    VLM の読みにだけある語（文字層に無い＝作り話か OCR 違いの疑い）の割合（vlm_extra_rate）。"""
    layer = _tokens(page_text)
    have = set(_tokens(_page_content_text(entry))) | set(_tokens(_vlm_text(res)))
    missing = [t for t in layer if t not in have]
    vlm = _tokens(_vlm_text(res))
    layer_set = set(layer)
    extra = [t for t in vlm if t not in layer_set]
    return {"tokens": len(layer), "missing": len(missing), "missing_rate": round(len(missing) / len(layer), 3) if layer else 0.0,
            "vlm_tokens": len(vlm), "vlm_extra": len(extra), "vlm_extra_rate": round(len(extra) / len(vlm), 3) if vlm else 0.0}


async def full_page_pass(pdf_path: Path, pages: list[dict], texts: dict[int, str], *, budget: int, job=None) -> dict:
    """最高の段: ページ全体を VLM でも読む（vlm_full.read）。機械の抽出から落ちた表・グラフを拾って block に足し、文字層との欠落率を entry["full_read"] に残す。
    budget は VLM への問い合わせの上限（1 ページで分類＋種類ごとの読みの数回）。使い切ったら残りのページは読まない。"""
    from app.knowledge import pdf_ingest
    from app.knowledge.reader import tables as reader_tables, vlm_full

    stat = {"pages": 0, "recovered_tables": 0, "recovered_graphs": 0, "tokens": 0, "missing": 0, "vlm_tokens": 0, "vlm_extra": 0, "asked": 0, "skipped_pages": 0}
    counter = pdf_ingest._VLM_COUNTER.get()
    for entry in pages:
        if stat["asked"] >= budget:
            stat["skipped_pages"] += 1
            continue
        n = entry["n"]
        text = texts.get(n, "")
        before = counter["n"] if counter is not None else 0
        try:
            res = await vlm_full.read(pdf_path, n, None, text, w=entry["w"], h=entry["h"], job=job)
        except Exception as exc:  # noqa: BLE001 - ページ全体の読みが落ちても取り込みは続ける
            logger.warning("ページ全体の VLM の読みに失敗（p.%s）: %s", n, exc)
            stat["asked"] += 1
            continue
        stat["asked"] += max((counter["n"] - before) if counter is not None else 1, 1)      # 少なくとも分類の 1 回
        stat["pages"] += 1
        machine_tables = [b.get("vlm", {}).get("rows") or b["rows"] for b in entry["blocks"] if b["t"] == "table" and not b.get("not_table") and (b.get("rows") or b.get("vlm"))]
        recovered = 0
        for i, t in enumerate(res.get("tables") or []):
            best = max((reader_tables.agreement(t["rows"], m) for m in machine_tables), default=0.0)
            if best >= 0.5:
                continue
            entry["blocks"].append({"t": "table", "bbox": [0, 0, entry["w"], entry["h"]], "id": f"fv{n}_{i + 1}", "rows": t["rows"], "size": 0,
                                    "vlm": {**t, "warnings": [*t.get("warnings", []), "recovered_by_page_vlm"]}, "vlm_only": True})
            recovered += 1
            stat["recovered_tables"] += 1
        g = res.get("graph")
        if g and not any(b["t"] == "graph" and b.get("vlm_graph") for b in entry["blocks"]):
            fr = g["frame"]
            entry["blocks"].append({"t": "graph", "id": f"fg{n}", "item_label": g.get("label", ""), "bbox": [fr["x0"], fr["y0"], fr["x1"], fr["y1"]],
                                    "vlm_graph": {**g, "warnings": [*g.get("warnings", []), "recovered_by_page_vlm"]}, "size": 0})
            recovered += 1
            stat["recovered_graphs"] += 1
        gap = page_gap(entry, text, res)
        entry["full_read"] = {"kind": res["classification"]["kind"], "model": res.get("model", ""), "recovered": recovered, **gap}
        for k_src, k_dst in (("tokens", "tokens"), ("missing", "missing"), ("vlm_tokens", "vlm_tokens"), ("vlm_extra", "vlm_extra")):
            stat[k_dst] += gap[k_src]
    stat["missing_rate"] = round(stat["missing"] / stat["tokens"], 3) if stat["tokens"] else 0.0
    stat["vlm_extra_rate"] = round(stat["vlm_extra"] / stat["vlm_tokens"], 3) if stat["vlm_tokens"] else 0.0
    return stat


def merge_counts(total: dict, part: dict) -> None:
    for k, v in part.items():
        if isinstance(v, (int, float)) and k not in ("missing_rate", "vlm_extra_rate"):
            total[k] = total.get(k, 0) + v
    total["missing_rate"] = round(total.get("missing", 0) / total["tokens"], 3) if total.get("tokens") else 0.0
    total["vlm_extra_rate"] = round(total.get("vlm_extra", 0) / total["vlm_tokens"], 3) if total.get("vlm_tokens") else 0.0


def vote(items: list[tuple]) -> tuple[int, int]:
    """(最頻の票数, 総数)。"""
    if not items:
        return 0, 0
    return Counter(items).most_common(1)[0][1], len(items)
