"""ベンチマーク（benchmarks/*.yaml）→ Noesis の文書（分野 engineering・種類 benchmark・ident ``simbench:<id>``）。

1 問 = 1 文書。本文は人と LLM が読める文章（問題の定義・比べる量と基準値・許容とその根拠・出典・使い方）、meta は構造化した中身（YAML をそのまま辞書にしたもの）と
状態（verified／reference）と概念の札（日英）。基準値は事実として持ち、出典を必ず付ける。利用条件の書かれていない資料はファイルを送らず、数値・URL・取り方だけ（YAML がそうなっている）。
"""
from __future__ import annotations

from typing import Any

from app.simbench import catalog
from app.simbench.noesis_push import Doc, chunk_lines, concept_pairs, public_policy

SHARD = "engineering"
KIND = "benchmark"
DOMAIN_JA = {"fluid": "流体", "em": "電磁気", "motor": "モータ制御"}
STATUS_JA = {"verified": "verified（一次の出典か解析解の導出で基準値を確かめ、許容に根拠がある。合否に使う）",
             "reference": "reference（参考。二次情報だけ、または許容の根拠が無い。合否に使わない）"}
COST_JA = {"trivial": "ごく軽い", "light": "軽い", "medium": "中", "heavy": "重い"}
LIST_SHOW = 12      # 数表の基準値は先頭から何点まで本文に書くか（全点は meta にある）
BASIS = "ベンチマークの基準値は公開の事実と出典（利用条件の無い資料はファイルを持たず数値・URL・取り方だけ）。判定シートの種類 public_source（公開・AI 利用可）"


def ident_of(bench_id: str) -> str:
    return f"simbench:{bench_id}"


def _num(v: Any) -> str:
    return f"{v:.12g}" if isinstance(v, float) else str(v)


def _tol(t: catalog.Tolerance | None) -> str:
    if t is None:
        return "許容なし"
    kind = "相対" if t.type == "rel" else "絶対"
    val = f"{t.value * 100:g}%" if t.type == "rel" else _num(t.value)
    return f"許容 {kind} {val}（根拠: {t.basis}）" if t.basis else f"許容 {kind} {val}（根拠なし）"


def _quantity_text(q: catalog.Quantity) -> str:
    unit = f" [{q.unit}]" if q.unit else ""
    if q.kind == "scalar":
        head = f"- {q.name}{unit}（スカラー）: 基準値 {_num(q.reference)}／{_tol(q.tolerance)}" if q.reference is not None else f"- {q.name}{unit}（スカラー）: 基準値なし／{_tol(q.tolerance)}"
    elif q.kind == "table":
        ref = q.reference if isinstance(q.reference, list) else []
        shown = ", ".join(_num(v) for v in ref[:LIST_SHOW]) + (f", …（全 {len(ref)} 点は meta）" if len(ref) > LIST_SHOW else "")
        xs = f"、{q.x_name or 'x'} = " + ", ".join(_num(v) for v in (q.x or [])[:LIST_SHOW]) if q.x else ""
        head = f"- {q.name}{unit}（数表・{q.compare}）: 基準値 {shown}{xs}／{_tol(q.tolerance)}"
    else:
        ms = "、".join(f"{k}: {_tol(t)}" for k, t in (q.metrics or {}).items())
        head = f"- {q.name}{unit}（真の値 − 推定値の時系列の誤差指標）: {ms}"
    return head + (f"\n  注: {q.note}" if q.note else "")


def body_text(b: catalog.Benchmark) -> str:
    """人と LLM が読める文章。数値は事実としてそのまま、出典を必ず付ける。"""
    lines = [
        f"ベンチマーク: {b.title}（{b.id}）",
        f"分野: {DOMAIN_JA[b.domain]} ／ 状態: {STATUS_JA[b.status]} ／ 計算の重さ: {COST_JA.get(b.cost, b.cost)}",
        f"概念の札（日）: {'、'.join(b.concepts.ja)}",
        f"概念の札（英）: {', '.join(b.concepts.en)}",
        "",
        "## 問題の定義",
        b.definition.strip(),
    ]
    if b.parameters:
        lines += ["", "## パラメータ"] + [f"- {k}: {v}" for k, v in b.parameters.items()]
    lines += ["", "## 比べる量と基準値と許容"] + [_quantity_text(q) for q in b.quantities]
    if b.derivation:
        lines += ["", "## 解析解の導出", b.derivation.strip()]
    if b.missing:
        lines += ["", "## 足りないもの（reference の理由）", b.missing.strip()]
    lines += ["", "## 出典"] + [f"- [{'一次' if s.kind == 'primary' else '二次'}] {s.url}（確認日 {s.checked}）{': ' + s.what if s.what else ''}" for s in b.sources]
    lines += ["", "## 利用条件", b.license_note.strip(), "",
              "## 使い方", f"シミュレーションの出力を ./deck.sh simbench judge {b.id} <出力の JSON> へ渡すと、量ごとの差・許容・合否を機械が決める。verified だけが合否に入り、reference は参考。"]
    return "\n".join(lines)


def abstract_text(b: catalog.Benchmark) -> str:
    first = " ".join(b.definition.split())[:300]
    return f"[{b.status}] {DOMAIN_JA[b.domain]}の検証用ベンチマーク。{first}"


def document(b: catalog.Benchmark) -> Doc:
    body = body_text(b)
    parts = chunk_lines(body)
    chunks = [{"text": t, "locator": {"kind": "benchmark", "benchmark": b.id, "line_start": a, "line_end": e}} for t, a, e in parts]
    primary = next((s.url for s in b.sources if s.kind == "primary"), b.sources[0].url if b.sources else "")
    payload = {
        "shard": SHARD, "ident": ident_of(b.id), "kind": KIND, "title": f"{b.title}（{b.id}）"[:400], "url": primary[:1000],
        "source": "ControlDeck simbench", "version": f"s2-{b.status}", "abstract": abstract_text(b),
        "meta": {"simbench": b.model_dump(mode="json", exclude_none=True), "status": b.status, "domain": b.domain,
                 "concepts": {"ja": list(b.concepts.ja), "en": list(b.concepts.en)}, "cost": b.cost},
        "body": body, "chunks": chunks,
        "policy": public_policy(BASIS, {"material": "simbench", "target_shard": SHARD}),
    }
    return Doc(payload, concept_pairs((b.concepts.ja, b.concepts.en)))


def documents(domain: str | None = None, bench_id: str | None = None) -> list[Doc]:
    out = []
    for b in catalog.load_all():
        if (domain and b.domain != domain) or (bench_id and b.id != bench_id):
            continue
        out.append(document(b))
    return out
