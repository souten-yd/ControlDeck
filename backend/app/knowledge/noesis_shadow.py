"""影の読み（計画 N7 の土台）: ControlDeck の検索（RAG の取り出し）と同じ問いを Noesis にも引き、結果を比べて記録するだけ。答えには使わない。

利用者の依頼（2026-11-30）: 「Noesis からも引いて結果を比べる（影の読み・既定は切）。上位の一致率・遅さ・欠けを記録するだけ。守る資料の検索では呼ばない。
通信は既存の Noesis との連携の口（N3 と同じ鍵・宛先）を使い、新しい外への道を作らない」。
- 設定: ``news.hub.features.shadow_read``（既定 false）。切のときは何もしない（Noesis へ問い合わせない）。つないで指紋の確認が済んでいなければ何もしない。
- **守る資料の検索では呼ばない**: 調べる範囲が公開範囲（exclude_protected）か、範囲を名指しで限り守るコレクションが無いときだけ。結果に守る文書が 1 つでもあれば呼ばない。
  Noesis へは公開の分野（general）だけを問う（金庫のスコープは付けない）。問いの文は記録に残さない（長さと先頭の語を含まない。件数・順位・時間だけ）。
- 通信は news/hub_link.call の 1 本（ルートマップ ext-news-hub-link）。**本流を待たせない**: 検索の後に別の仕事（asyncio のタスク）で走らせ、失敗は記録して握る。
- 比べ方: ControlDeck の上位の文書（general の文書のうち、移行の識別子 noesis_migrate.ident_of で Noesis と対応が付くもの）と Noesis の上位の識別子で、上位 5・10 の一致率・1 位が同じか・
  ControlDeck の上位 10 のうち Noesis の返した一覧に無い数（欠け）・両方の時間。
"""
from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import threading
import time
from pathlib import Path

from app.config import data_dir
from app.knowledge import noesis_migrate, protection, store
from app.news import hub_link, hub_route

logger = logging.getLogger("control_deck.knowledge.noesis_shadow")

SHARD = noesis_migrate.TARGET_SHARD
NOESIS_LIMIT = 30
TIMEOUT = 8.0
KEEP = 2000
_lock = threading.Lock()
_appended = [0]


def _log_path() -> Path:
    return data_dir() / "noesis-shadow" / "log.jsonl"


def enabled() -> bool:
    from app.news import settings as news_settings

    return bool(news_settings.load()["hub"]["features"].get("shadow_read")) and hub_link.ready()


def eligible(names, ranked: list[dict], exclude_protected: bool) -> bool:
    """守る資料の検索では呼ばない。範囲が公開範囲か、名指しの範囲に守るコレクションが無く、結果にも守る文書が無いときだけ。"""
    if any(protection.is_protected_doc(d) for d in ranked):
        return False
    if exclude_protected:
        return True
    return names is not None and not protection.protected_collections(names)


def idents_of(refs: list[str]) -> list[str]:
    """ControlDeck の文書の参照（general:ID）を Noesis の識別子へ。general 以外・引けないものは除く（順位は保つ）。読み取り専用で引く。"""
    ids = []
    for ref in refs:
        shard, _, num = ref.partition(":")
        if shard == noesis_migrate.SOURCE_SHARD and num.isdigit():
            ids.append(int(num))
    if not ids:
        return []
    path = store.shard_path(noesis_migrate.SOURCE_SHARD)
    if not path.exists():
        return []
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    try:
        rows = {r[0]: (r[1], r[2]) for r in conn.execute(
            f"SELECT d.id, c.name, d.ext_id FROM documents d JOIN collections c ON c.id = d.collection_id WHERE d.id IN ({','.join('?' * len(ids))})", ids)}
    finally:
        conn.close()
    return [noesis_migrate.ident_of(rows[i][0], rows[i][1], i) for i in ids if i in rows]


def compare(cd: list[str], nz: list[str]) -> dict:
    """上位の一致率・1 位・欠け。cd は ControlDeck の順位、nz は Noesis の順位（どちらも識別子）。"""
    def overlap(k: int) -> float | None:
        top = cd[:k]
        return round(len(set(top) & set(nz[:k])) / len(top), 3) if top else None
    return {"n_cd": len(cd), "n_noesis": len(nz), "overlap5": overlap(5), "overlap10": overlap(10), "top1_same": bool(cd and nz and cd[0] == nz[0]),
            "missing": len([i for i in cd[:10] if i not in set(nz)])}


def query_noesis(question: str, *, url: str | None = None, token: str | None = None) -> tuple[list[str], float]:
    """Noesis の公開の分野を引く（読むだけ）。(識別子の順位, 時間 ms)。失敗は HubError。url・token は評価（検証用の Noesis）だけが渡す。"""
    started = time.monotonic()
    data = (hub_link.call if url else hub_route.read)("POST", "/knowledge/search", **({"url": url, "token": token} if url else {}), json_body={"q": question[:200], "shards": [SHARD], "deep": True, "limit": NOESIS_LIMIT}, timeout=TIMEOUT)
    hits = data.get("hits") if isinstance(data, dict) else None
    if not isinstance(hits, list):
        raise hub_link.HubError("Noesis の検索の応答の形が正しくありません")
    return [str(h["doc"]["ident"]) for h in hits if isinstance(h, dict) and isinstance(h.get("doc"), dict)], round((time.monotonic() - started) * 1000, 1)


def record(entry: dict) -> None:
    path = _log_path()
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        _appended[0] += 1
        if _appended[0] % 200 == 0:
            lines = path.read_text(encoding="utf-8").splitlines()
            if len(lines) > KEEP:
                path.write_text("\n".join(lines[-KEEP:]) + "\n", encoding="utf-8")


def observe(question: str, ranked_refs: list[str], cd_ms: float) -> dict:
    """1 回の比べ（同期）。記録して返す。失敗は error を入れて記録し、握る。"""
    entry = {"at": hub_link.now_iso(), "q_len": len(question), "cd_ms": cd_ms}
    try:
        cd = idents_of(ranked_refs)
        nz, ms = query_noesis(question)
        entry.update(compare(cd, nz), noesis_ms=ms, error="")
    except Exception as exc:  # noqa: BLE001 - 影の読みの失敗は本流に響かせない
        entry.update(error=(getattr(exc, "message", None) or type(exc).__name__)[:120])
    try:
        record(entry)
    except OSError:
        logger.warning("影の読みの記録を書けませんでした", exc_info=True)
    return entry


def schedule(question: str, ranked: list[dict], *, names, exclude_protected: bool, cd_ms: float) -> bool:
    """検索の後に呼ぶ。条件が揃ったときだけ、本流を待たせず別のタスクで比べる。呼んだら True。"""
    try:
        if not enabled() or not eligible(names, ranked, exclude_protected):
            return False
        refs = [d["ref"] for d in ranked if isinstance(d, dict) and d.get("ref")][:10]
        asyncio.get_running_loop().create_task(asyncio.to_thread(observe, question, refs, cd_ms))
        return True
    except Exception:  # noqa: BLE001
        logger.warning("影の読みを始められませんでした", exc_info=True)
        return False


def _read() -> list[dict]:
    try:
        return [json.loads(x) for x in _log_path().read_text(encoding="utf-8").splitlines()[-KEEP:] if x.strip()]
    except (OSError, ValueError):
        return []


def summary() -> dict:
    rows = _read()
    ok = [r for r in rows if not r.get("error")]

    def mean(key: str):
        vals = [r[key] for r in ok if r.get(key) is not None]
        return round(sum(vals) / len(vals), 3) if vals else None
    ms = sorted(r["noesis_ms"] for r in ok if r.get("noesis_ms") is not None)
    return {"enabled": enabled(), "runs": len(rows), "errors": len(rows) - len(ok), "overlap5": mean("overlap5"), "overlap10": mean("overlap10"),
            "top1_same": round(sum(1 for r in ok if r.get("top1_same")) / len(ok), 3) if ok else None, "missing_avg": mean("missing"),
            "noesis_ms_p50": ms[len(ms) // 2] if ms else None, "noesis_ms_p95": ms[int(len(ms) * 0.95)] if ms else None, "cd_ms_avg": mean("cd_ms"),
            "last_error": next((r["error"] for r in reversed(rows) if r.get("error")), "")}


def diagnose() -> tuple[object, str]:
    """(ok か "warn", 説明)。切（既定）なら何もしない。入のとき、失敗が多い・遅いを知らせる。"""
    from app.news import settings as news_settings

    if not news_settings.load()["hub"]["features"].get("shadow_read"):
        return True, "Noesis の影の読みは切（既定）。Noesis へは問い合わせていません"
    s = summary()
    if not hub_link.ready():
        return "warn", "影の読みは入ですが、Noesis とつながっていない（指紋の確認が未了）ため動いていません"
    if not s["runs"]:
        return True, "影の読みは入。まだ検索が無く、記録はありません"
    text = f"影の読み {s['runs']} 回・失敗 {s['errors']}・上位 10 の一致 {s['overlap10']}・欠け平均 {s['missing_avg']}・Noesis p95 {s['noesis_ms_p95']} ms"
    if s["errors"] * 2 > s["runs"]:
        return "warn", text + f"。失敗が半分を超えています（{s['last_error']}）"
    return True, text
