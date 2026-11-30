"""検索の評価: ControlDeck の知識の検索（RAG の取り出し）と Noesis の公開の分野の検索を、同じ問い・同じ正解で測る（N4 の写しでの移行の後・N7 の影の読みの根拠）。

既存の物差し: ControlDeck には知識の DB 全般の汎用の評価が無い（hub_expand_eval はハブの語の拡張専用、Noesis の eval-retrieval はニュースの DB 専用）。
そこで hub_expand_eval の流儀（問いを DB から機械的に作り、正解は元の文書。Recall@10・MRR・nDCG@10・時間）を、**移行した文書の識別子で両方に当てる**形にした。
- 問い（文書ごとに 3 種類）: ① 題（題そのもの）② 文（本文の 1 行の途中の連続した 30〜60 字）③ 語（本文の語を離れた位置から 3 つ。文章の質問の代わり）。正解は元の文書 1 件。
- ControlDeck 側: 写しの DB（--source-db）に対し、実際の検索の道 documents.search_documents（全文のみ・埋め込みは使わない＝問いのベクトルを作る埋め込みの機械に依らない）。
- Noesis 側: 検証用の Noesis の POST /knowledge/search（題と要旨・本文チャンクの全文検索。deep=true）。
- 外へ通信しない（宛先は検証用の Noesis の URL だけ）・LLM は呼ばない。結果は公開しない。

使い方: env -u CONTROL_DECK_CONFIG .venv/bin/python -m app.knowledge.noesis_shadow_eval --source-db 写し.sqlite3 --target-url URL --token-file F --out result.json [--per-type 20] [--seed 1]
"""
from __future__ import annotations

import argparse
import json
import math
import random
import re
import statistics
import time
from pathlib import Path

from app.knowledge import documents, noesis_migrate as nm, noesis_shadow as ns, store
from app.news import hub_link

K = 10
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9\-]{3,}|[ァ-ヴー]{3,}|[一-龥]{2,}")


def make_questions(items: list[nm.Item], per_type: int, seed: int) -> list[dict]:
    rnd = random.Random(seed)
    out = []
    docs = [it for it in items if it.payload["chunks"]]
    rnd.shuffle(docs)
    for it in docs:
        p = it.payload
        text = max((c["text"] for c in p["chunks"]), key=len)
        if p["title"].strip() and sum(1 for q in out if q["type"] == "title") < per_type:
            out.append({"type": "title", "q": p["title"], "gold": it.ident})
        line = max(text.splitlines() or [""], key=len)       # 1 行の中から（人が打つ問いに改行は無い。Noesis の検索は問いの空白を 1 つに畳むので、改行をまたぐと当たらない）
        if len(line) >= 40 and sum(1 for q in out if q["type"] == "sentence") < per_type:
            n = rnd.randint(30, min(60, len(line)))
            start = rnd.randint(0, len(line) - n)
            out.append({"type": "sentence", "q": line[start:start + n].strip(), "gold": it.ident})
        words = list(dict.fromkeys(_WORD.findall(text)))
        if len(words) >= 8 and sum(1 for q in out if q["type"] == "words") < per_type:
            pick = sorted(rnd.sample(range(len(words)), 3))
            out.append({"type": "words", "q": " ".join(words[i] for i in pick), "gold": it.ident})
    return out


def _metrics(ranked: list[str], gold: str) -> dict:
    top = ranked[:K]
    rank = top.index(gold) + 1 if gold in top else 0
    return {"hit": 1.0 if rank else 0.0, "mrr": 1.0 / rank if rank else 0.0, "ndcg": 1.0 / math.log2(rank + 1) if rank else 0.0}


def _agg(rows: list[dict]) -> dict:
    if not rows:
        return {}
    def m(k):
        return round(statistics.fmean(r[k] for r in rows), 3)
    return {"n": len(rows), "recall@10": m("hit"), "mrr@10": m("mrr"), "ndcg@10": m("ndcg")}


def _p(values: list[float], q: float) -> float:
    values = sorted(values)
    return round(values[min(len(values) - 1, int(len(values) * q))], 1) if values else 0.0


def run(source_db, target: nm.Target, per_type: int, seed: int, embed_model: str = "") -> dict:
    conn = nm.open_ro(source_db)
    try:
        items, _skipped, _np = nm.select(conn, embed_model=embed_model)
    finally:
        conn.close()
    questions = make_questions(items, per_type, seed)
    real_path = store.shard_path
    only = Path(source_db)
    store.shard_path = lambda shard: only if shard == nm.SOURCE_SHARD else Path("/nonexistent") / f"{shard}.sqlite3"    # 写しの DB だけを検索の対象にする
    try:
        rows = []
        for q in questions:
            t = time.monotonic()
            ranked = documents.search_documents(q["q"], consumer="local", mode="fulltext", limit=K)
            cd_ms = (time.monotonic() - t) * 1000
            cd = ns.idents_of([d["ref"] for d in ranked])
            try:
                nz, nz_ms = ns.query_noesis(q["q"], url=target.url, token=target.token)
            except hub_link.HubError as exc:
                nz, nz_ms = [], 0.0
                q = {**q, "error": exc.message}
            rows.append({**q, "cd": _metrics(cd, q["gold"]), "nz": _metrics(nz, q["gold"]), "cd_ms": cd_ms, "nz_ms": nz_ms, **ns.compare(cd, nz)})
    finally:
        store.shard_path = real_path
    out = {"docs_selected": len(items), "questions": len(rows), "seed": seed, "embedding": "未使用（全文のみ）", "by_type": {}}
    for label, sel in [("all", rows)] + [(t, [r for r in rows if r["type"] == t]) for t in ("title", "sentence", "words")]:
        out["by_type"][label] = {"controldeck": _agg([r["cd"] for r in sel]), "noesis": _agg([r["nz"] for r in sel]),
                                 "overlap10": round(statistics.fmean(r["overlap10"] or 0.0 for r in sel), 3) if sel else None,
                                 "controldeck_ms": {"p50": _p([r["cd_ms"] for r in sel], 0.5), "p95": _p([r["cd_ms"] for r in sel], 0.95)},
                                 "noesis_ms": {"p50": _p([r["nz_ms"] for r in sel], 0.5), "p95": _p([r["nz_ms"] for r in sel], 0.95)}}
    out["errors"] = sum(1 for r in rows if r.get("error"))
    out["samples"] = [{k: r[k] for k in ("type", "q", "gold")} | {"cd_hit": r["cd"]["hit"], "nz_hit": r["nz"]["hit"]} for r in rows[:6]]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source-db", required=True)
    ap.add_argument("--target-url", required=True)
    ap.add_argument("--token-file", required=True)
    ap.add_argument("--target-shard", default=nm.TARGET_SHARD)
    ap.add_argument("--per-type", type=int, default=20)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--embed-model", default="")
    ap.add_argument("--out", default="")
    a = ap.parse_args(argv)
    try:
        res = run(a.source_db, nm.Target(a.target_url, nm.read_token(a.token_file), a.target_shard), a.per_type, a.seed, a.embed_model)
    except (nm.MigrateError, hub_link.HubError) as exc:
        print(f"失敗: {getattr(exc, 'message', None) or exc}")
        return 2
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
