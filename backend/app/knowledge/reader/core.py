"""読み取りハーネスの共通部分（2026-12-02 利用者「共通部分を共通化し、一度の改善で全体に適用」）。

段（stage）の並び: 原本の受け取り → 文字層／OCR（text）→ 配置（layout・docextract）→ 表（tables）→ グラフ（graphs）→ 図の説明（figures）→
断片（chunks）→ 種類ごとの項目（profile）→ 要約（summary）→ 索引（index）。種類（kind）ごとに違うのは profile（profiles.py）だけ。

- 各段は同じ形（StageRecord: 版・使ったモデル・時間・警告）で文書の meta["reader"]["stages"][段] に残る。段の版（STAGE_VERSIONS）を上げると、
  その段が古い文書だけが読み直しの対象になる（refresh.py。table_refine の RULES_VERSION の一般化）。
- 図表の読み方（方法）は ``register`` で 1 か所に足す。``choose`` が方法を成績の良い順に試し、正解が無くても測れる点数が基準に届いたら止める。
  図表ごとの「各方法の点数・選んだ方法・理由」は block["methods"] に残す。印（flag）の付いた方法はその図表で選ばない。
- 方法の成績（題材の種類ごと）は ``data/knowledge/reader-methods.json`` に貯め、次回の試す順に使う。
- VLM・LLM へ渡してよいかの判定は書かない（pdf_tables.vlm_permitted / meta.policy を読むだけ。呼び出し側が結果の bool だけを渡す）。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

logger = logging.getLogger("control_deck.knowledge.reader")

STAGES = ("text", "layout", "tables", "graphs", "figures", "chunks", "profile", "summary", "index")
# 段の版: 結果が変わる修正をしたら 1 上げる（古い文書が読み直しの対象になる）。tables は pdf_tables.RULES_VERSION と一緒に動かす。
STAGE_VERSIONS = {"text": 2, "layout": 1, "tables": 4, "graphs": 1, "figures": 1, "chunks": 1, "profile": 1, "summary": 1, "index": 1}
ACCEPT = 0.75                # 点数がこれ以上なら、そこで止める（残りの方法は走らせない）


@dataclass
class StageRecord:
    stage: str
    version: int
    model: str = ""
    seconds: float = 0.0
    warnings: list[str] = field(default_factory=list)
    detail: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"ver": self.version, "model": self.model, "seconds": round(self.seconds, 2), "warnings": self.warnings[:10],
                "at": int(time.time()), **({"detail": self.detail} if self.detail else {})}


class Timer:
    def __enter__(self):
        self.t0 = time.monotonic()
        return self

    def __exit__(self, *a):
        self.seconds = time.monotonic() - self.t0


def record(meta: dict, rec: StageRecord, profile: str | None = None) -> dict:
    """meta["reader"] へ段の記録を足す（meta を書き換えて返す）。"""
    r = meta.setdefault("reader", {"stages": {}})
    r["stages"][rec.stage] = rec.to_dict()
    if profile:
        r["profile"] = profile
    return meta


def stale_stages(meta: dict | None, wanted: tuple[str, ...] | list[str] | None = None) -> list[str]:
    """今の版より古い（または記録の無い）段。wanted で絞る。"""
    done = ((meta or {}).get("reader") or {}).get("stages") or {}
    out = []
    for st in (wanted or STAGE_VERSIONS):
        if int((done.get(st) or {}).get("ver", 0)) < STAGE_VERSIONS[st]:
            out.append(st)
    return out


# ---------------------------------------------------------------- 方法の登録と選び方

@dataclass
class Method:
    name: str
    kind: str                       # table / graph
    run: Callable                   # run(ctx) -> dict(result=…, score=0..1, checks={…}) か None（使えない）
    cost: int = 1                   # 小さいほど安い（成績が無いときの試す順）
    needs_vlm: bool = False         # VLM を使う方法（他の方法が基準に届かないときか、照合のためだけに走る）


_REGISTRY: dict[str, list[Method]] = {"table": [], "graph": []}


def register(method: Method) -> None:
    """方法を足す（足すのはここだけ）。"""
    _REGISTRY[method.kind] = [m for m in _REGISTRY[method.kind] if m.name != method.name] + [method]


def methods(kind: str) -> list[Method]:
    return list(_REGISTRY[kind])


_lock = threading.Lock()


def _stats_path() -> Path:
    from app.config import data_dir

    return data_dir() / "knowledge" / "reader-methods.json"


def load_stats() -> dict:
    try:
        return json.loads(_stats_path().read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def note_stats(kind: str, subject: str, name: str, score: float, seconds: float, chosen: bool, flagged: bool = False) -> None:
    with _lock:
        stats = load_stats()
        row = stats.setdefault(kind, {}).setdefault(subject, {}).setdefault(name, {"n": 0, "score": 0.0, "seconds": 0.0, "chosen": 0, "flagged": 0})
        row["n"] += 1
        row["score"] += score
        row["seconds"] += seconds
        row["chosen"] += int(chosen)
        row["flagged"] += int(flagged)
        path = _stats_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(stats, ensure_ascii=False), "utf-8")
            tmp.replace(path)
        except OSError as exc:
            logger.warning("方法の成績を書けませんでした: %s", exc)


def order(kind: str, subject: str, stats: dict | None = None) -> list[Method]:
    """成績の良い順（平均点 − 印の率）。成績が無い方法は費用の小さい順。VLM を使う方法は最後。"""
    rows = ((stats if stats is not None else load_stats()).get(kind) or {}).get(subject) or {}

    def key(m: Method):
        r = rows.get(m.name)
        merit = (r["score"] / r["n"] - 0.5 * r["flagged"] / r["n"]) if r and r["n"] else 0.5
        return (m.needs_vlm, -round(merit, 1) if r else 0, m.cost)          # 点数の差が 0.1 未満なら費用の小さい方（正確なベクターが先）

    return sorted(_REGISTRY[kind], key=key)


async def choose(kind: str, subject: str, ctx: dict, *, flagged: tuple[str, ...] | list[str] = (), only: str | None = None,
                 vlm_ok: bool = True, verify: bool = False, record_stats: bool = True, compare: bool = False) -> dict:
    """方法を順に試して、基準（ACCEPT）に届いた最初で止める。VLM の方法は、他が届かないとき（verify なら照合のために）だけ。
    戻り {"chosen": 名前|None, "result", "score", "confirmed": bool, "methods": {名前: {score, seconds, reason}}, "reason"}。
    only を渡すと、その方法だけを走らせる（個別の読み直し）。
    compare=True（取り込み品質が高品質以上）: 基準に届いても止めず、使える方法を全部走らせる（VLM の方法も）。戻りの "results" に
    方法ごとの結果を残し、呼ぶ側が突き合わせる（tiers.reconcile）。選ぶ方法（chosen）は最高点のまま。"""
    import asyncio

    verify = verify or compare
    results: dict[str, object] = {}
    tried: dict[str, dict] = {}
    best: tuple[float, str, dict] | None = None
    candidates = [m for m in order(kind, subject) if m.name not in flagged and (only is None or m.name == only)]
    for m in candidates:
        if m.needs_vlm and (not vlm_ok or (not verify and only is None and best is not None and best[0] >= ACCEPT)):
            if not vlm_ok:
                tried[m.name] = {"score": None, "seconds": 0, "reason": "VLM を使えない"}
            continue
        if not m.needs_vlm and best is not None and best[0] >= ACCEPT and not verify:
            break
        t0 = time.monotonic()
        try:
            out = m.run(ctx)
            if asyncio.iscoroutine(out):
                out = await out
        except Exception as exc:  # noqa: BLE001 - 1 つの方法の失敗で止めない
            logger.warning("%s の方法 %s が失敗: %s", kind, m.name, exc)
            out = None
        sec = time.monotonic() - t0
        if out is None:
            tried[m.name] = {"score": None, "seconds": round(sec, 2), "reason": "使えない・取れなかった"}
            continue
        tried[m.name] = {"score": round(out["score"], 3), "seconds": round(sec, 2), "checks": out.get("checks", {}),
                         "reason": out.get("reason", "")}
        results[m.name] = out["result"]
        if best is None or out["score"] > best[0]:
            best = (out["score"], m.name, out)
    if best is None:
        return {"chosen": None, "result": None, "score": 0.0, "confirmed": False, "methods": tried, "results": results, "reason": "どの方法でも取れなかった"}
    score, name, out = best
    confirmed = score >= ACCEPT
    reason = (f"{name} が最高点 {score:.2f}" + ("" if confirmed else f"（基準 {ACCEPT} に届かず未確認）")
              + ("・印の付いた方法は除外: " + ",".join(flagged) if flagged else ""))
    if record_stats:
        for n, t in tried.items():
            if t.get("score") is not None:
                note_stats(kind, subject, n, t["score"], t["seconds"], n == name)
    return {"chosen": name, "result": out["result"], "score": score, "confirmed": confirmed, "methods": tried, "results": results, "reason": reason}


def vlm_allowed_env() -> bool:
    return os.environ.get("CONTROL_DECK_PDF_VLM_TABLES", "1") != "0"
