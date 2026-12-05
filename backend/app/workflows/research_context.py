"""Deep Research 段 1: 資料の渡し方（docs/PLAN-deepresearch-product-level.md）。

- 本文は先頭で切らず、問い・章に関連する塊を既存の candidate_passages（research_verify）で選んで渡す。
- 学びのメモ: 出典番号と数値・固有名を持つ短い事実の列。メモの中の番号の集合が本文（メモの出典の印）と一致するか、
  数値が引用先の本文にあるかを機械で検査し、通らないメモは捨てる。章ごとに必要なメモと塊だけを渡す。
- 文脈の長さを超えたら、段階的に切り詰めてやり直す。
LLM の呼び出しは「ラウンドごとにメモの抽出 1 回」だけ増える（context_mode のとき）。
"""
from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from typing import Any

from app.workflows.claim_check import _terms

FETCH_CHARS = 30_000          # 本文の取得上限（以前は 6,000）
FULLTEXT_KEEP = 30_000
NOTE_PASSAGE_CHARS = 3_600    # メモ抽出で 1 資料に見せる塊の長さ（以前は 1,800。要約で数値の前後関係を落とさない）
NOTE_BATCH = 5                # 1 回の抽出で読む資料の数（以前は 8。1 回の入力を 16k トークン以下に保つ）
NOTE_CALLS_PER_ROUND = 2      # 1 ラウンドに抽出を回す最大の回数（5 件ずつ。合計 10 件）
NOTES_PER_BATCH = 24          # 以前は 14
EXCERPT_CHARS = 500           # メモに添える元の塊（抜粋）の長さ
NOTES_RENDER_CHARS = 24_000   # 章へ渡すメモ（条件・抜粋を含む）の上限。以前は 14,000
SHRINK_SCALES = (1.0, 0.6, 0.35)

NOTES_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["notes"],
    "properties": {"notes": {"type": "array", "maxItems": NOTES_PER_BATCH, "items": {
        "type": "object", "additionalProperties": False, "required": ["text", "refs", "conditions"],
        "properties": {"text": {"type": "string", "maxLength": 400},
                       "conditions": {"type": "string", "maxLength": 240},
                       "refs": {"type": "array", "minItems": 1, "maxItems": 4, "items": {"type": "integer"}}}}}},
}

_MARK = re.compile(r"\[(\d{1,3})\]")
_NUM = re.compile(r"\d[\d,]*\.?\d*")
_OVERFLOW = re.compile(r"context|n_ctx|too long|too many tokens|maximum|exceed|トークン.{0,6}(超|上限)|文脈", re.I)


def is_context_overflow(exc: BaseException) -> bool:
    return bool(_OVERFLOW.search(f"{type(exc).__name__} {exc}"))


async def complete_shrinking(complete: Callable[..., Awaitable[str]], make_messages: Callable[[float], list[dict]],
                             **kwargs: Any) -> str:
    """文脈の超過らしい失敗のとき、資料の量を 0.6 → 0.35 倍に減らしてやり直す。他の失敗はそのまま投げる。"""
    last: BaseException | None = None
    for scale in SHRINK_SCALES:
        try:
            return await complete(make_messages(scale), **kwargs)
        except Exception as exc:  # noqa: BLE001
            if not is_context_overflow(exc):
                raise
            last = exc
    assert last is not None
    raise last


async def pick_passages(focus: str, text: str, max_chars: int, k: int = 4) -> str:
    """focus（問い・章）に関連する塊を本文全体から選ぶ。冒頭 300 字は常に付ける。"""
    from app.workflows.research_verify import candidate_passages

    text = str(text or "")
    if len(text) <= max_chars:
        return text
    parts = await candidate_passages(focus, text, k=k, max_chars=max_chars, window=1, head=min(300, max_chars // 4))
    return parts[0] if parts else text[:max_chars]


async def build_corpus(sources: list[dict], fulltext: dict[str, str], focus: str, *, max_chars: int,
                       key_of: Callable[[dict], str]) -> str:
    """関連する塊で資料を並べる。番号は sources の並び（1 始まり）で、レポートの出典番号と同じ。"""
    if not sources:
        return ""
    per_source = max(600, min(6_000, max_chars // len(sources)))
    chunks: list[str] = []
    used = 0
    for index, source in enumerate(sources, 1):
        text = fulltext.get(key_of(source)) or str(source.get("snippet") or "")
        body = await pick_passages(focus, text, per_source)
        from app.workflows.research_source_quality import label

        chunk = (f"[{index}] ({source.get('source', '')}; {source.get('kind', '')}{label(source)}) {source.get('title', '')}\n"
                 f"URL: {source.get('url', '')}\n取得クエリ: {source.get('query', '')}\n{body}")
        remaining = max_chars - used
        if remaining <= 200:
            break
        chunks.append(chunk[:remaining])
        used += min(len(chunk), remaining)
    return "\n\n---\n\n".join(chunks)


def _numbers(text: str) -> set[str]:
    out = set()
    for m in _NUM.finditer(text):
        token = m.group(0).replace(",", "").rstrip(".")
        if len(token) >= 2 or "." in token:   # 1 桁の整数（箇条書きの番号など）は見ない
            out.add(token)
    return out


def validate_note(raw: dict, passages: dict[int, str]) -> dict | None:
    """メモ 1 件の機械検査。通れば {text, refs}（refs は 1 始まりの番号）、通らなければ None。
    1) refs は渡した資料の番号の範囲内  2) 本文中の [n] の集合が refs と一致（片方だけなら補う。食い違いは捨てる）
    3) メモの数値が引用先のどれかの塊に現れる（根拠の無い数値を持つメモは捨てる）"""
    text = str(raw.get("text") or "").strip()
    try:
        refs = {int(r) for r in raw.get("refs") or []}
    except (TypeError, ValueError):
        return None
    marks = {int(m) for m in _MARK.findall(text)}
    if not text or not refs or not refs <= set(passages):
        return None
    if marks and marks != refs:
        return None
    clean = _MARK.sub("", text).strip()
    conditions = _MARK.sub("", str(raw.get("conditions") or "")).strip()[:240]
    haystack = " ".join(passages[r] for r in refs).replace(",", "")
    if any(n not in haystack for n in _numbers(clean) | _numbers(conditions)):
        return None
    return {"text": clean, "refs": sorted(refs), "conditions": conditions}


async def _excerpt_for(note_text: str, passage: str) -> str:
    """メモの元になった塊（抜粋）。メモの語に近い文とその前後だけ（LLM なし）。メモは目次・抜粋が根拠。"""
    from app.workflows.research_verify import candidate_passages

    parts = await candidate_passages(note_text, passage, k=2, max_chars=EXCERPT_CHARS, window=1)
    return (parts[0] if parts else passage[:EXCERPT_CHARS])[:EXCERPT_CHARS]


async def extract_notes(complete: Callable[..., Awaitable[str]], focus: str, batch: list[tuple[str, dict, str]],
                        depth: float = 1.0) -> tuple[list[dict], dict]:
    """batch=[(source_key, source, 全文)]。1 回の LLM 呼び出しで学びのメモを作る。
    返り値は ([{text, keys, conditions, excerpt}], 統計)。depth は読む深さの倍率（段 5: 数値の多い問いは 2）。"""
    from app.workflows.deep_research import _json_object

    passages: dict[int, str] = {}
    blocks = []
    for i, (_, source, text) in enumerate(batch, 1):
        passages[i] = await pick_passages(focus, text, int(NOTE_PASSAGE_CHARS * max(0.5, depth)), k=3)
        blocks.append(f"[{i}] {source.get('title', '')}\n{passages[i]}")
    prompt = (
        f"調査の問い: {focus}\n\n次の資料から、問いに役立つ事実を短いメモにしてください。"
        "各メモは 1 文で、固有名・数値を資料のとおりに残し、資料に無い数値を書かない。"
        "conditions には、その事実が成り立つ前提（対象・単位・測定方法・範囲・年・比較の相手）を資料のとおり短く書く。数値だけのメモを作らない（条件が資料に無ければ空にする）。"
        "refs には根拠にした資料の番号を入れ、メモの文末にも同じ[番号]を付ける。指定 JSON だけを返す。\n\n" + "\n\n".join(blocks)
    )
    stats = {"sources": len(batch), "raw": 0, "kept": 0}
    try:
        raw = await complete(
            [{"role": "system", "content": "あなたは調査の学びを整理する記録係です。"}, {"role": "user", "content": prompt}],
            max_tokens=1800,
            response_format={"type": "json_schema", "name": "deep_research_notes", "schema": NOTES_SCHEMA, "strict": True},
        )
        items = _json_object(raw).get("notes") or []
    except Exception:  # noqa: BLE001  メモの失敗で調査を止めない（塊だけで書ける）
        return [], {**stats, "error": True}
    notes = []
    for item in items:
        stats["raw"] += 1
        ok = validate_note(item, passages) if isinstance(item, dict) else None
        if ok:
            excerpt = await _excerpt_for(ok["text"], passages[ok["refs"][0]])
            notes.append({"text": ok["text"], "keys": [batch[r - 1][0] for r in ok["refs"]], "conditions": ok["conditions"], "excerpt": excerpt})
    stats["kept"] = len(notes)
    return notes, stats


def render_notes(notes: list[dict], number_of: dict[str, int], focus: str = "", max_chars: int = NOTES_RENDER_CHARS) -> tuple[str, set[int]]:
    """最終の出典番号でメモを書き出す。focus との語の重なりが多い順に max_chars まで。"""
    own = _terms(focus) if focus else set()
    rows = []
    for note in notes:
        nums = sorted({number_of[k] for k in note["keys"] if k in number_of})
        if not nums:
            continue
        score = len(own & _terms(note["text"])) if own else 0
        line = note["text"] + "".join(f"[{n}]" for n in nums)
        if note.get("conditions"):
            line += f"\n  条件: {note['conditions']}"
        if note.get("excerpt"):
            line += f"\n  元の塊: {' '.join(str(note['excerpt']).split())}"
        rows.append((score, line, nums))
    rows.sort(key=lambda r: -r[0])
    lines, used, refs = [], 0, set()
    for _, line, nums in rows:
        if used + len(line) > max_chars:
            break
        lines.append("- " + line)
        used += len(line)
        refs.update(nums)
    return "\n".join(lines), refs


def notes_report_consistency(notes_refs: set[int], report: str, source_count: int) -> dict:
    """レポートの出典の集合とメモの出典の集合の突き合わせ（診断。落とさない）。"""
    cited = {int(v) for v in _MARK.findall(report) if 1 <= int(v) <= source_count}
    return {"report_refs": len(cited), "notes_refs": len(notes_refs),
            "report_refs_without_notes": sorted(cited - notes_refs)[:30], "notes_refs_unused": len(notes_refs - cited)}
