"""開発の依頼に、第二の脳（Noesis・Knowledge）の関連する知識と検証の基準を足す共通の部品（S4・docs/PLAN-sim-knowledge.md §8）。

汎用の部品（2026-12-12 利用者「シュミレーションというワード固定とかはやめてね」）:
- 決まった言葉・分野で発動させない。依頼の文をそのまま既存の串刺し検索（unified_search.search。新しい検索の道は作らない）へ通し、
  **返ってきた点数の近さ**だけで選ぶ。語の表・正規表現・分野の分岐は持たない。近いものが無ければ何も足さない。
- 守りは持たない。秘密（アイデア・案件・規格）の扱いは unified_search の consumer・federated.noesis_allowed・会話の鍵に任せる
  （この部品は呼び出し側の consumer をそのまま渡し、返ってきた物だけを使う）。
- 種類の見分けは文書の ident の形（`simbench:<id>`＝ベンチマーク・`simref:…`＝参照の実装の索引）だけ。依頼の語は見ない。

出力は (a) 担い手に渡す文（「関連する知識」「完了の条件」）と (b) 構造化した結果。検索が失敗・遅いときは空で続ける（依頼を止めない）。
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from functools import lru_cache

logger = logging.getLogger("control_deck.knowledge.dev_context")

BENCH_PREFIX = "simbench:"
REF_PREFIX = "simref:"
# 概念・理論・参照の実装・ベンチマークは Noesis の一般・論文・本・調査の文書。ニュース・特許・規格は探さない（開発の依頼の知識ではなく、守る資料も避ける）
SEARCH_TYPES = ("general", "paper", "book", "research")
QUERY_CHARS = 400            # 検索へ渡す依頼の長さ（Noesis の問いの上限は 500）
SEARCH_TIMEOUT_S = 4.0       # 検索全体の上限。unified_search の中の待ち（訳 0.8・意味 0.35・Noesis 0.4・並べ直し 0.7）の合計より少し大きい
PER_PAGE = 12

# 点数の近さ（unified_search の score.final。順位の逆数の和 1/(RRF_K+順位)×リストの重み）
# - FLOOR_FINAL: Noesis の 1 つのリストで 5 位までと同じ点（1.5/(60+5)）。1 つのリストの 6 位以下・意味の近さだけの候補（点が半分）は選ばない。
#   並べ直し（reranker）が効いている回は、素の順位と並べ直しの順位の両方が上位 10 位ほどに入らないとこの点に届かない。
#   「何を問われても 1 位は出る」ので、順位だけでは足りない近さを、この下限と下の相対で切る。
# - RELATIVE: 最も近い 1 件の 7 割以上。複数のリストで強く当たった 1 件があるとき、1 リストだけの弱い当たりを出さない。
# どちらも暫定。実際の問い 30 個での引ける割合の測定（S5）で較正する（根拠のない微調整はしない）。
FLOOR_FINAL = 1.5 / (60 + 5)
RELATIVE = 0.7
MAX_REFS = 3                 # 参照の実装の索引
MAX_DOCS = 3                 # 概念・理論・ほかの文書（ベンチマークの reference を含む）
MAX_BENCH = 2                # 完了の条件にするベンチマーク（verified だけ）
MAX_CHARS = 2500             # 担い手へ渡す文の上限
EXCERPT = 90

READ_ONLY_NOTE = "読んで学ぶだけ。アプリへ写さない"
UNCHECKED_NOTE = "区分を確認できないため、読むだけとして扱う（写さない）"
KNOWLEDGE_HEAD = "## 関連する知識（第二の脳）"
CONDITION_HEAD = "## 完了の条件（検証）"


@dataclass
class Pick:
    ident: str
    title: str
    kind: str                    # benchmark / code_ref / doc
    score: float
    ref: str = ""
    copy_class: str = ""         # code_ref: copyable / read_only / ""（確認できない）
    status: str = ""             # benchmark: verified / reference / ""（目録に無い）
    excerpt: str = ""

    def as_dict(self) -> dict:
        return {"ident": self.ident, "title": self.title, "kind": self.kind, "score": round(self.score, 5), "ref": self.ref,
                "copy_class": self.copy_class, "status": self.status}


@dataclass
class DevContext:
    knowledge: list[Pick] = field(default_factory=list)       # 参照の実装・概念・理論・reference のベンチマーク
    conditions: list[Pick] = field(default_factory=list)      # verified のベンチマークだけ
    knowledge_text: str = ""
    conditions_text: str = ""
    took_ms: float = 0.0
    state: str = "empty"                                      # ok / empty / failed / timeout

    @property
    def text(self) -> str:
        """担い手へ渡す文。何も無ければ空。"""
        return "\n\n".join(t for t in (self.knowledge_text, self.conditions_text) if t)

    def as_dict(self) -> dict:
        return {"state": self.state, "took_ms": round(self.took_ms, 1), "chars": len(self.text),
                "knowledge": [p.as_dict() for p in self.knowledge], "conditions": [p.as_dict() for p in self.conditions]}


@lru_cache(maxsize=1)
def _manifest() -> dict[str, str]:
    """repo → copy_class（写しの MANIFEST.csv が正。simbench/refs.py）。写しが無い環境は空。"""
    try:
        from app.simbench import refs

        return {repo: str(row.get("copy_class") or "") for repo, row in refs.load_manifest().items()}
    except Exception:  # noqa: BLE001 - 写しが無くても動く（区分は「読むだけ」へ倒す）
        return {}


def _copy_class(ident: str, text: str) -> str:
    """`simref:<owner>/<repo>:<path>` の区分。文書の注記（先頭の「読んで学ぶだけ」）が見えれば read_only を優先。確認できなければ空。"""
    if READ_ONLY_NOTE in text:
        return "read_only"
    repo = ident[len(REF_PREFIX):].split(":", 1)[0]
    return _manifest().get(repo, "")


def _benchmark_status(ident: str):
    """`simbench:<id>` → ベンチマークの定義（目録 simbench.catalog）。無ければ None。"""
    from app.simbench import catalog

    try:
        return catalog.get(ident[len(BENCH_PREFIX):])
    except (KeyError, ValueError):
        return None
    except Exception:  # noqa: BLE001 - 目録が壊れていても依頼は止めない
        logger.warning("ベンチマークの目録を読めません", exc_info=True)
        return None


def _clip(text: str, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def select(items: list[dict]) -> tuple[list[Pick], list[Pick]]:
    """検索の結果から (知識, 完了の条件) を選ぶ。点数だけで選び、依頼の語は見ない。"""
    scored = [(float((it.get("score") or {}).get("final") or 0.0), it) for it in items]
    scored = [(s, it) for s, it in scored if it.get("ident") or it.get("title")]
    if not scored:
        return [], []
    top = max(s for s, _ in scored)
    bar = max(FLOOR_FINAL, top * RELATIVE)
    refs: list[Pick] = []
    docs: list[Pick] = []
    bench: list[Pick] = []
    for score, it in sorted(scored, key=lambda x: -x[0]):
        if score < bar:
            break
        ident = str(it.get("ident") or "")
        base = dict(ident=ident, title=_clip(it.get("title"), 80), score=score, ref=str(it.get("ref") or ""), excerpt=_clip(it.get("excerpt"), EXCERPT))
        if ident.startswith(BENCH_PREFIX):
            b = _benchmark_status(ident)
            status = b.status if b is not None else ""
            pick = Pick(kind="benchmark", status=status, **base)
            if status == "verified" and len(bench) < MAX_BENCH:
                bench.append(pick)
            elif status != "verified" and len(docs) < MAX_DOCS:
                docs.append(pick)           # reference（または目録に無い）は参考として知識の欄にだけ出す
        elif ident.startswith(REF_PREFIX):
            if len(refs) < MAX_REFS:
                refs.append(Pick(kind="code_ref", copy_class=_copy_class(ident, str(it.get("excerpt") or "") + str(it.get("title") or "")), **base))
        elif len(docs) < MAX_DOCS:
            docs.append(Pick(kind="doc", **base))
    return refs + docs, bench


def _line(p: Pick) -> str:
    tag = f" `{p.ident}`" if p.ident else ""
    tail = f" — {p.excerpt}" if p.excerpt else ""
    if p.kind == "code_ref":
        if p.copy_class == "copyable":
            kind = "参照の実装（ライセンス上、写してよい）"
        else:
            kind = "参照の実装（読んで学ぶだけ・写さない）"
            if not p.copy_class:
                tail += f"（{UNCHECKED_NOTE}）"
        return f"- {kind}{tag}: {p.title}{tail}"
    if p.kind == "benchmark":
        return f"- 参考のベンチマーク（検証の基準が未確認。合否には使わない）{tag}: {p.title}"
    return f"- 概念・文書{tag}: {p.title}{tail}"


def _condition_line(p: Pick) -> str:
    b = _benchmark_status(p.ident)
    bid = p.ident[len(BENCH_PREFIX):]
    names = "・".join(q.name for q in b.quantities[:4]) if b is not None else ""
    return (f"- `{p.ident}`: {p.title}（比べる量: {names or '定義を参照'}）。結果を JSON にして "
            f"`./deck.sh simbench judge {bid} <結果の JSON>` を通し、全体が pass になること")


def render(knowledge: list[Pick], conditions: list[Pick], limit: int = MAX_CHARS) -> tuple[str, str]:
    """(知識の文, 完了の条件の文)。合わせて limit 字まで。条件を先に確保し、知識は入る分だけ（末尾から落とす）。"""
    cond = ""
    if conditions:
        cond = CONDITION_HEAD + "\n" + "\n".join(
            ["次の検証を通ったら完了です（verified＝一次の出典または解析解で基準値を確かめたもの）。"] + [_condition_line(p) for p in conditions])
        if len(cond) > limit:
            cond = cond[:limit - 1] + "…"
    know = ""
    if knowledge:
        head = KNOWLEDGE_HEAD + "\n依頼の文に点数が近かった文書（第二の脳）。使うときは出典の ident を示してください。\n"
        room = limit - len(cond) - 2
        lines: list[str] = []
        for p in knowledge:
            line = _line(p)
            if len(head) + len("\n".join(lines + [line])) > room:
                break
            lines.append(line)
        if lines:
            know = head + "\n".join(lines)
    return know, cond


async def build(task_text: str, *, consumer: str = "cloud", bound: tuple[str, ...] = (), search_fn=None) -> DevContext:
    """依頼の文から DevContext を作る。失敗・遅い・近いものが無いときは空（依頼は止めない）。

    consumer・bound は呼び出し側の文脈（会話の鍵・モデルの行き先）。守りの判定は unified_search が行う。
    """
    started = time.monotonic()
    query = " ".join(str(task_text or "").split())[:QUERY_CHARS]
    out = DevContext()
    if not query:
        return out
    try:
        from app.knowledge import unified_search

        params = unified_search.Params(q=query, types=SEARCH_TYPES, per_page=PER_PAGE, consumer=consumer, bound=tuple(bound))
        found = await asyncio.wait_for((search_fn or unified_search.search)(params), SEARCH_TIMEOUT_S)
        knowledge, conditions = select(found.get("items") or [])
        out.knowledge, out.conditions = knowledge, conditions
        out.knowledge_text, out.conditions_text = render(knowledge, conditions)
        out.state = "ok" if out.text else "empty"
    except asyncio.TimeoutError:
        out.state = "timeout"
    except Exception as exc:  # noqa: BLE001 - 検索が失敗しても依頼は続ける
        out.state = "failed"
        logger.info("開発の文脈の検索に失敗しました（足さずに続けます）: %s", type(exc).__name__)
    out.took_ms = (time.monotonic() - started) * 1000
    logger.info("開発の文脈: state=%s took_ms=%.0f 知識=%d 条件=%d 字=%d", out.state, out.took_ms, len(out.knowledge), len(out.conditions), len(out.text))
    return out


def _append(existing: object, addition: str, limit: int = 6000) -> str:
    """利用者・AI が書いた欄は消さず、後ろに足す。足すと上限を超えるなら足さない。"""
    base = str(existing or "").strip()
    if not addition:
        return base
    merged = f"{base}\n\n{addition}" if base else addition
    return merged if len(merged) <= limit else base


def enrich_brief(fields: dict, ctx: DevContext) -> dict:
    """Nexarch の依頼書の欄へ足す（下書きなので利用者がカードで読んで直せる）。完了の条件→acceptance・関連する知識→background。
    既にある欄は消さず、後ろへ足す。足す物が無ければ同じ内容の写しを返す。"""
    out = dict(fields)
    if ctx.conditions_text:
        out["acceptance"] = _append(out.get("acceptance"), ctx.conditions_text.split("\n", 1)[1])
    if ctx.knowledge_text:
        out["background"] = _append(out.get("background"), ctx.knowledge_text)
    return out
