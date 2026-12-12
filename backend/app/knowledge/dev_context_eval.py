"""開発の文脈（knowledge/dev_context.py）の物差し。`./deck.sh devctx eval [--show] [--fixture PATH]`・`./deck.sh devctx show "<依頼>"`。

本番の検索（Noesis・reranker・埋め込み）を**読むだけ**で呼び、書き込みはしない。問いの組は tests/fixtures/dev_context_cases.json:
- tech: 技術の依頼。expect の各グループのどれか 1 つが出れば、そのグループは再現。related は出てよい別の当たり。それ以外を足したら誤り。
- plain: 普通の開発の依頼。何も足さないのが正解。
結果: 再現（tech で出てほしい物が出た割合）・精度（足した物のうち正しかった割合）・普通の依頼で何も足さなかった割合・平均の時間。
しきい値（dev_context の RERANK_HIGH など）はこの物差しで決める。変えたら必ず測り直し、docs/PLAN-sim-knowledge.md §8 の数字を更新する。
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from app.knowledge import dev_context

FIXTURE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "dev_context_cases.json"


def _hit(ident: str, prefixes: list[str]) -> bool:
    return any(ident.startswith(p) for p in prefixes)


def score(results: list[tuple[dict, dev_context.DevContext]], plain: list[tuple[str, dev_context.DevContext]]) -> dict:
    """(tech の問いと結果)・(plain の問いと結果) から 4 つの数字を出す（本番を呼ばない純粋な計算。試験できる）。"""
    recalled = added = correct = 0
    for case, ctx in results:
        picks = [p.ident for p in ctx.knowledge + ctx.conditions]
        recalled += all(any(_hit(i, g) for i in picks) for g in case["expect"])
        allowed = [p for g in case["expect"] for p in g] + list(case.get("related", []))
        added += len(picks)
        correct += sum(_hit(i, allowed) for i in picks)
    times = [c.took_ms for _, c in results] + [c.took_ms for _, c in plain]
    return {"tech": len(results), "recall": recalled, "added": added, "correct": correct, "plain": len(plain),
            "plain_empty": sum(not c.text for _, c in plain), "mean_ms": round(sum(times) / len(times), 0) if times else 0.0}


def render(s: dict) -> str:
    pct = lambda a, b: f"{100 * a / b:.0f}%" if b else "-"  # noqa: E731
    return "\n".join([
        f"再現（技術の依頼で出てほしい物が出た）: {s['recall']}/{s['tech']} = {pct(s['recall'], s['tech'])}",
        f"精度（足した物のうち正しかった）: {s['correct']}/{s['added']} = {pct(s['correct'], s['added'])}",
        f"普通の依頼で何も足さなかった: {s['plain_empty']}/{s['plain']} = {pct(s['plain_empty'], s['plain'])}",
        f"平均の時間: {s['mean_ms']:.0f} ms"])


async def run(fixture: Path, show: bool, build=None) -> dict:
    build = build or dev_context.build
    cases = json.loads(fixture.read_text(encoding="utf-8"))
    results, plain = [], []
    for case in cases["tech"]:
        ctx = await build(case["q"], consumer="cloud")
        results.append((case, ctx))
        if show:
            picks = [p.ident for p in ctx.knowledge + ctx.conditions]
            print(f"[技術] {case['q']}  ({ctx.state}・{ctx.took_ms:.0f}ms・候補 {ctx.candidates})")
            for p in ctx.knowledge + ctx.conditions:
                allowed = [x for g in case["expect"] for x in g] + list(case.get("related", []))
                mark = "◎" if any(_hit(p.ident, g) for g in case["expect"]) else ("○" if _hit(p.ident, allowed) else "×")
                print(f"   {mark} {p.score:.4f} {p.ident[:70]}")
            if not picks:
                print("   （足さない）")
    for q in cases["plain"]:
        ctx = await build(q, consumer="cloud")
        plain.append((q, ctx))
        if show:
            print(f"[普通] {q}  ({ctx.state}・{ctx.took_ms:.0f}ms) → " + ("足さない" if not ctx.text else "足した: " + ", ".join(p.ident[:40] for p in ctx.knowledge + ctx.conditions)))
    s = score(results, plain)
    print(render(s))
    return s


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="devctx")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ev = sub.add_parser("eval", help="問いの組で再現・精度・普通の依頼の空・時間を測る（本番を読むだけ）")
    ev.add_argument("--show", action="store_true", help="問いごとの結果も出す")
    ev.add_argument("--fixture", default=str(FIXTURE))
    sh = sub.add_parser("show", help="1 つの依頼の出力の文を出す")
    sh.add_argument("query")
    args = ap.parse_args(argv)
    if args.cmd == "eval":
        asyncio.run(run(Path(args.fixture), args.show))
    else:
        ctx = asyncio.run(dev_context.build(args.query, consumer="cloud"))
        print(f"state={ctx.state} {ctx.took_ms:.0f}ms 候補={ctx.candidates}\n")
        print(ctx.text or "（何も足さない）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
