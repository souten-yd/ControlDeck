"""DeepResearch 段 4「引用」: 書いた後の引用の専任の段（設定 dr_citation・既定 切。docs/PLAN-deepresearch-product-level.md）。

目的: 基準値で最も弱かった「引用先と事実が一致した割合（C.Acc）」を上げる。照合の結果（claims）だけを根拠にし、推測で引用を付けない・数値を直さない。
- 支持されない（not_found・contradicted。LLM の判定だけ）主張: 集めた資料のうち、まだ照合していない別の出典（語の重なりの上位 MAX_CANDIDATES 件）を LLM で照合し、
  supported になれば引用を付け直す。見つからなければ、支えていない引用を外し「（根拠は確認できていません）」を添えて主張を弱める。
- 一部だけ支持（partially_supported）: 根拠の抜粋が支える範囲だけに文言を合わせる（LLM 1 回）。新しい数値・引用の印の増減が出たら採らず、元の文のまま印だけ付ける。
- 各主張に根拠の箇所（出典の番号・抜粋・出典の本文の中の位置）を持たせる（画面で主張の印を押すと抜粋が出る）。LLM は使わず照合の結果を読むだけ。
LLM の呼び出しは「別の出典の照合」と「文言の合わせ」だけ増える。件数は record["llm_calls"]、時間は progress の段 verify_citation で測る。
"""
from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from typing import Any

from app.workflows import research_citations as rc
from app.workflows import research_numbers as rn

MAX_CANDIDATES = 3      # 付け直しの候補にする別の出典の数（1 主張あたり）
MAX_REJUDGE = 12        # 付け直しを試す主張の上限（1 回の調査あたり）
MAX_REWRITE = 12        # 文言を合わせる文の上限
TIME_BUDGET_S = 300.0   # この段が LLM を使う時間の予算（超えたら残りは弱める・外すだけ）
HEDGE = "（根拠は確認できていません）"
HEDGE_CONTRA = "（資料と食い違う可能性があります）"
_CITE = re.compile(r"\[(\d{1,3})\]")
_NOT_SUPPORTED = ("not_found", "contradicted")


def _locate(text: str, quote: str) -> int:
    """出典の本文の中の抜粋の位置（空白と大文字小文字を無視して探した先頭の文字位置）。見つからなければ -1。"""
    if not quote:
        return -1
    i = text.find(quote)
    if i >= 0:
        return i
    chars, idx = [], []
    for k, ch in enumerate(text):
        if not ch.isspace():
            chars.append(ch.casefold())
            idx.append(k)
    flat = "".join(chars)
    j = flat.find(re.sub(r"\s+", "", quote).casefold())
    return idx[j] if j >= 0 else -1


def evidence_for(claim: dict, sources: list[dict]) -> dict | None:
    """照合の結果から、主張の根拠の箇所（出典の番号・抜粋・出典の本文の中の位置）。照合で引用が見つかった主張だけ。"""
    quote = str(claim.get("quote") or "").strip()
    ref = claim.get("ref")
    if not quote or not ref or claim.get("verdict") not in ("supported", "partially_supported", "contradicted", "inferred"):
        return None
    n = int(ref)
    text = str(sources[n - 1].get("snippet") or "") if 1 <= n <= len(sources) else ""
    return {"n": n, "quote": quote[:500], "at": _locate(text, quote), "ok": bool(claim.get("quote_ok", True))}


def _candidates(claim: dict, sources: list[dict]) -> list[int]:
    """まだこの主張で照合していない出典のうち、語の重なりが多い上位（本文が 80 字以上あるもの）。"""
    from app.workflows.claim_check import _terms

    tried = {int(k) for k in (claim.get("per_source") or {})} | {int(n) for n in claim.get("cited") or []}
    want = _terms(claim["text"])
    scored = []
    for n, s in enumerate(sources, 1):
        text = str(s.get("snippet") or "")
        if n in tried or len(text) < 80:
            continue
        overlap = len(want & _terms(text[:6000]))
        if overlap:
            scored.append((overlap, n))
    return [n for _, n in sorted(scored, key=lambda t: (-t[0], t[1]))[:MAX_CANDIDATES]]


def _valid_rewrite(old: str, new: str, quote: str) -> bool:
    """言い直しの検査: 数値は元の文か抜粋に在るものだけ・引用の印は元と同じ集合・長さが極端でない。"""
    if not new or new == old or len(new) > len(old) * 1.5 + 20 or len(new) < 8:
        return False
    if set(_CITE.findall(new)) != set(_CITE.findall(old)):
        return False
    allowed = {f"{v:g}" for v in rn.numbers_in(_CITE.sub("", old))} | {f"{v:g}" for v in rn.numbers_in(quote)}
    return all(f"{v:g}" in allowed for v in rn.numbers_in(_CITE.sub("", new)))


async def run_stage(report: str, claims: list[dict], sources: list[dict], complete: Callable | None, gate: asyncio.Semaphore,
                    embed: Any = None, *, emit: Callable[..., None] | None = None, time_budget_s: float = TIME_BUDGET_S) -> tuple[str, dict]:
    """段 4 の本体。返り値は (直した本文, 記録)。claims へ evidence を書き足す（同じ dict を直す）。"""
    from app.workflows import research_quality as rq
    from app.workflows import research_verify as rv

    note = emit or (lambda *a, **k: None)
    started = time.monotonic()
    calls = 0

    async def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return await complete(*args, **kwargs)

    for c in claims:   # 根拠の箇所（LLM なし）
        ev = evidence_for(c, sources)
        if ev:
            c["evidence"] = ev
    sents = rq.fact_sentences(report)
    grouped = rc.attribute(sents, claims)
    # 試す対象（文ごとに 1 件。重要度の高い順）
    todo: list[tuple[int, dict, str]] = []
    for i, group in grouped.items():
        for c in group:
            if c.get("by") != "llm" or c.get("dup_of") or c.get("removed"):
                continue
            if c["verdict"] in _NOT_SUPPORTED:
                todo.append((i, c, "reattach"))
                break
            if c["verdict"] == "partially_supported" and c.get("quote"):
                todo.append((i, c, "align"))
                break
    note("verify_citation", f"引用の段: 支持されない主張・一部だけ支持の主張 {len(todo)} 件の引用を確かめています")
    todo.sort(key=lambda t: -rv.claim_priority(t[1]))
    rejudged: dict[int, tuple[int, dict] | None] = {}
    rewrites: dict[int, str] = {}
    reattach = [t for t in todo if t[2] == "reattach"][:MAX_REJUDGE] if complete is not None else []
    align = [t for t in todo if t[2] == "align"][:MAX_REWRITE] if complete is not None else []

    async def retry(i: int, c: dict) -> None:
        if time.monotonic() - started > time_budget_s:
            return
        cands = _candidates(c, sources)
        if not cands:
            return
        res = await rv.judge_claim({"id": c["id"], "sid": c.get("sid", ""), "at": c.get("at", -1), "text": c["text"], "cited": cands},
                                   sources, counted, gate, embed)
        if res.get("by") == "llm" and res["verdict"] == "supported" and "fabricated_quote" not in (res.get("flags") or []) and res.get("ref"):
            rejudged[i] = (int(res["ref"]), res)

    async def rewrite(i: int, c: dict) -> None:
        if time.monotonic() - started > time_budget_s:
            return
        old = sents[i]["text"]
        async with gate:
            try:
                new = (await counted([{"role": "system", "content": "あなたは引用の校正者です。"}, {"role": "user", "content":
                    "次の文を、根拠の抜粋が支える範囲だけに言い直してください。抜粋に無い事柄・数値は書かない・新しい数値を足さない。"
                    "[番号] の印は元のまま残す。言い直した文だけを返す（説明は不要）。\n\n文: " + old + "\n\n根拠の抜粋: " + str(c["quote"])[:500]}],
                    max_tokens=600)).strip()
            except Exception:
                return
        if _valid_rewrite(old, new, str(c["quote"])):
            rewrites[i] = new

    await asyncio.gather(*(retry(i, c) for i, c, _ in reattach), *(rewrite(i, c) for i, c, _ in align))

    edits: list[tuple[int, int, str]] = []
    changes: list[dict] = []
    counts = {"reattached": 0, "dropped": 0, "weakened": 0, "aligned": 0, "partial_kept": 0}
    for i, c, kind in todo:
        s = sents[i]
        body = s["text"]
        if kind == "align":
            if i in rewrites:
                edits.append((s["at"], s["end"], rewrites[i]))
                counts["aligned"] += 1
                changes.append({"id": c["id"], "action": "aligned", "text": s["clean"][:80], "after": _CITE.sub("", rewrites[i])[:120]})
                c["citation_action"] = "aligned"
            else:
                counts["partial_kept"] += 1
                c["citation_action"] = "partial"
            continue
        if i in rejudged:
            n, res = rejudged[i]
            drop = [m for m in s["cited"] if m != n]
            for m in drop:
                body = body.replace(f"[{m}]", "")
            if n not in s["cited"]:
                body = body.rstrip() + f"[{n}]"
            edits.append((s["at"], s["end"], body))
            counts["reattached"] += 1
            c["evidence"] = evidence_for(res, sources)
            # 判定を新しい根拠へ更新する（後段の「根拠の無い数値を外す」が、支持された数値を外さないように）
            c.update(verdict="supported", quote=res.get("quote", ""), ref=n, by="llm", facets=res.get("facets", c.get("facets")),
                     per_source={**(c.get("per_source") or {}), **(res.get("per_source") or {})})
            c.setdefault("reasons", []).append(f"別の出典 [{n}] で支持を確認して引用を付け直した")
            c["citation_action"] = "reattached"
            c["reattached_to"] = n
            changes.append({"id": c["id"], "action": "reattached", "text": s["clean"][:80], "removed": drop, "added": [n]})
            continue
        # 付け直せない: 支えていない引用を外し、主張を弱める（二重に付けない）。元の文に残る他の引用は触らない
        support = rc.claim_support(c)
        drop = [m for m in s["cited"] if support.get(m) is False]
        for m in drop:
            body = body.replace(f"[{m}]", "")
        hedge = HEDGE_CONTRA if c["verdict"] == "contradicted" else HEDGE
        if hedge not in body:
            body = body.rstrip() + hedge
        edits.append((s["at"], s["end"], body))
        counts["weakened"] += 1
        counts["dropped"] += len(drop)
        c["citation_action"] = "weakened"
        changes.append({"id": c["id"], "action": "weakened", "text": s["clean"][:80], "removed": drop})
    out = report
    for start, end, new in sorted(edits, key=lambda e: e[0], reverse=True):
        out = out[:start] + new + out[end:]
    after = rc.citation_scores(rq.fact_sentences(out), claims) if edits else None
    record = {**counts, "targets": len(todo), "retried": len(reattach), "aligned_tried": len(align), "llm_calls": calls,
              "seconds": round(time.monotonic() - started, 1), "after": after, "changes": changes[:40]}
    note("verify_citation_done", f"引用の段: 付け直し {counts['reattached']}・弱めた {counts['weakened']}・文言を合わせた {counts['aligned']}"
         f"（LLM {calls} 回・{record['seconds']} 秒）")
    return out, record
