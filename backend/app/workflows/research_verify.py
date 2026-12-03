"""DeepResearch の検証の段: 取得した情報が正しいこと・比較条件が揃っていること・結論が成り立つことを確かめる。

外部評価（2026-12-03）の「推奨の処理の段」②〜⑧のうち P0 を作る。検索・収集・体系化は作り直さず、その後ろに足す。
  ② 事実の構造化（主張の原子＋数値＋単位＋測定条件＋出典〔ref・位置・原文の引用〕。引用は本文に在るものだけ残す）
  ③ 複合主張の原子化 → 主張ごとの根拠の判定（7 値）と、別々に持つ 4 つの値（支持度・出典の信頼性・技術的正確性・適用可能性）
  ④ 数値の検証（決定論。research_numbers）
  ⑤ 矛盾と不足の検出 → 予約した検索の予算での追加検索
  ⑥ 確認済みの事実と推論を分けて書く（contradicted は直すか削る）
  ⑧ 最終の品質の関門（重大な誤りがあれば確定せず「要確認」で返す）
判定の形（7 値・4 つの別の値）は feat/research-evidence の調査の保存と同じにする。LLM は注入された complete（手元のモデル）だけ。
"""
from __future__ import annotations

import asyncio
import json
import math
import re
from collections.abc import Awaitable, Callable
from typing import Any

from app.workflows import research_numbers as rn
from app.workflows.claim_check import _terms

Complete = Callable[..., Awaitable[str]]
Embed = Callable[[list[str]], Awaitable[list[list[float]]]]

VERDICTS = ("supported", "partially_supported", "contradicted", "derived", "inferred", "not_found", "unverifiable")
CONFIRMED = ("supported", "derived")
FACETS = ("support", "source_reliability", "technical_accuracy", "applicability")  # 一つの一致率にまとめない
_SUPPORT_SCORE = {"supported": 1.0, "derived": 1.0, "partially_supported": 0.5, "inferred": 0.4}

# ---- 検索の予算（評価の勧め: 全体 5・定量 7・原著と規格 4・不足の補完 5・矛盾と反証 3 = 24）----------------------
BUDGET_WEIGHTS = {"overview": 5, "quantitative": 7, "origin": 4, "gap_fill": 5, "contradiction": 3}
COLLECT_STAGES = ("overview", "quantitative", "origin")
VERIFY_STAGES = ("gap_fill", "contradiction")


def allocate_budget(total: int) -> dict[str, int]:
    """合計 total を重みの比で分ける（最大剰余法。合計は必ず total）。total が小さいときは検証の段へ予約しない。"""
    if total < 10:
        pool = {k: 0 for k in BUDGET_WEIGHTS}
        pool["overview"] = max(0, total)
        return pool
    weight = sum(BUDGET_WEIGHTS.values())
    raw = {k: total * v / weight for k, v in BUDGET_WEIGHTS.items()}
    out = {k: int(v) for k, v in raw.items()}
    for k in sorted(raw, key=lambda k: raw[k] - out[k], reverse=True)[: total - sum(out.values())]:
        out[k] += 1
    return out


class BudgetLedger:
    """検索の回数の台帳。収集の段は互いに貸し借りできるが、検証の段（不足の補完・矛盾と反証）の予約には手を付けない。"""

    def __init__(self, total: int) -> None:
        self.total = total
        self.alloc = allocate_budget(total)
        self.used = {k: 0 for k in BUDGET_WEIGHTS}

    def left(self, stage: str) -> int:
        if stage in VERIFY_STAGES:
            return self.alloc[stage] - self.used[stage]
        pool = sum(self.alloc[s] for s in COLLECT_STAGES)
        return pool - sum(self.used[s] for s in COLLECT_STAGES)

    def take(self, stage: str) -> bool:
        if self.left(stage) <= 0:
            return False
        self.used[stage] += 1
        return True

    @property
    def total_used(self) -> int:
        return sum(self.used.values())

    def snapshot(self) -> dict:
        return {"total": self.total, "allocated": dict(self.alloc), "used": dict(self.used)}


# ---- 出典の信頼性の階層 ------------------------------------------------------------------------------------
_TIER_RULES = (
    ("standard", re.compile(r"\b(iso|iec|ieee|astm|jis|ansi|mil-std|en)\b[\s-]*\d|standards?\.|/std/", re.I)),
    ("paper", re.compile(r"doi\.org|arxiv|sciencedirect|springer|mdpi|nature\.com|wiley|acs\.org|pubmed|ieeexplore|iopscience|semantic ?scholar|openalex|journal", re.I)),
    ("vendor", re.compile(r"datasheet|data sheet|application note|\.co\.jp|\.com/products|technical (?:note|paper)|white ?paper", re.I)),
    ("blog", re.compile(r"blog|medium\.com|qiita|note\.com|reddit|wikipedia|stackexchange|forum|zenn", re.I)),
)
TIER_SCORE = {"standard": 1.0, "paper": 0.9, "vendor": 0.5, "blog": 0.3, "unknown": 0.4}


def source_tier(source: dict) -> str:
    if str(source.get("source") or "").startswith("academic"):
        return "paper"
    hay = f"{source.get('url', '')} {source.get('title', '')}"
    for tier, rule in _TIER_RULES:
        if rule.search(hay):
            return tier
    return "unknown"


# ---- LLM の呼び出し --------------------------------------------------------------------------------------
def _json(text: str) -> dict:
    decoder = json.JSONDecoder()
    for m in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text[m.start():])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise ValueError("JSON なし")


ATOM_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["claims"], "properties": {"claims": {
    "type": "array", "maxItems": 12, "items": {"type": "object", "additionalProperties": False, "required": ["text", "cited"],
    "properties": {"text": {"type": "string", "maxLength": 400}, "cited": {"type": "array", "items": {"type": "integer"}}}}}}}
FACT_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["facts"], "properties": {"facts": {
    "type": "array", "maxItems": 12, "items": {"type": "object", "additionalProperties": False,
    "required": ["claim", "value", "unit", "conditions", "quote"],
    "properties": {"claim": {"type": "string", "maxLength": 300}, "value": {"type": "string", "maxLength": 40},
                   "unit": {"type": "string", "maxLength": 20},
                   "conditions": {"type": "object", "additionalProperties": {"type": "string"}},
                   "quote": {"type": "string", "maxLength": 400}}}}}}
JUDGE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["verdict", "quote", "missing_conditions", "reason"],
                "properties": {"verdict": {"type": "string", "enum": ["supported", "partially_supported", "contradicted", "inferred", "not_found"]},
                               "quote": {"type": "string", "maxLength": 500},
                               "missing_conditions": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
                               "reason": {"type": "string", "maxLength": 300}}}


async def _ask(complete: Complete, system: str, user: str, name: str, schema: dict, max_tokens: int = 1500) -> dict:
    raw = await complete([{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=max_tokens,
                         response_format={"type": "json_schema", "name": name, "schema": schema, "strict": True})
    return _json(raw)


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text).casefold()


def quote_in(quote: str, text: str) -> bool:
    """引用が本文に在るか（空白と大文字小文字を無視した部分一致）。架空の引用の検知。"""
    q = _norm(quote)
    return len(q) >= 8 and q in _norm(text)


# ---- ③ 複合主張の原子化 ------------------------------------------------------------------------------------
_CITE = re.compile(r"\[(\d{1,3})\]")


def _fallback_atoms(paragraph: str) -> list[dict]:
    atoms = []
    for sentence in rn.split_sentences(paragraph):
        cited = [int(n) for n in _CITE.findall(sentence)]
        text = _CITE.sub("", sentence).strip(" 　-*#>")
        if len(text) >= 12:
            atoms.append({"text": text, "cited": cited})
    return atoms


async def atomize(report: str, complete: Complete | None, gate: asyncio.Semaphore, limit: int = 120) -> list[dict]:
    """レポートの文を、1 つの事実ずつの主張へ分ける。LLM が使えない・壊れたときは文の分割。"""
    paragraphs = [p for p in re.split(r"\n\s*\n", report) if len(p.strip()) >= 20 and not p.lstrip().startswith("#")]

    async def one(par: str) -> list[dict]:
        base = _fallback_atoms(par)
        if complete is None or not base:
            return base
        compound = any(len(rn.extract_quantities(a["text"])) >= 2 or len(a["text"]) > 90 for a in base)
        if not compound:
            return base
        try:
            async with gate:
                data = await _ask(complete, "あなたは主張を原子化する器です。",
                                  "次の段落を、1 つの事実（1 つの数値とその条件を含めて 1 つ）ずつの主張に分けてください。"
                                  "意味を足さず、数値・単位・条件（厚み・周波数・測定法・試料）は主張の中に残し、元の[番号]は cited に整数で入れます。"
                                  "指定 JSON だけを返す。\n\n" + par, "claim_atoms", ATOM_SCHEMA)
            atoms = [{"text": str(a["text"]).strip(), "cited": [int(x) for x in a.get("cited", [])]}
                     for a in data.get("claims", []) if len(str(a.get("text", "")).strip()) >= 8]
            # 数値が落ちた原子化は信用しない（元の数値が全部残っていること）
            before = {x for x in rn.numbers_in(_CITE.sub("", par))}
            after = {x for a in atoms for x in rn.numbers_in(a["text"])}
            return atoms if atoms and before <= after | {float(n) for n in range(0, 4)} else base
        except Exception:
            return base

    results = await asyncio.gather(*(one(p) for p in paragraphs))
    claims = [a for group in results for a in group]
    # 数値か引用のあるものを優先して上限まで
    claims.sort(key=lambda a: (not a["cited"], not rn.extract_quantities(a["text"])))
    claims = claims[:limit]
    for i, a in enumerate(claims, 1):
        a["id"] = f"c{i}"
    return claims


# ---- ② 事実の構造化 --------------------------------------------------------------------------------------
_COND_KEYS = ("thickness", "frequency", "method", "sample")


def facts_deterministic(source_no: int, text: str) -> list[dict]:
    """LLM なしの事実の取り出し: 数値＋単位を含む文を、同じ文の厚み・周波数とともに保存（引用はその文そのもの）。"""
    out = []
    for sent in rn.split_sentences(text):
        qs = rn.extract_quantities(sent)
        targets = [q for q in qs if q.dimension in ("decibel", "sheet_resistance", "conductivity", "pressure", "thermal_conductivity", "percent")]
        if not targets:
            continue
        cond = {}
        for q in qs:
            if q.dimension == "length" and "thickness" not in cond:
                cond["thickness"] = q.text
            if q.dimension == "frequency" and "frequency" not in cond:
                cond["frequency"] = q.text
        m = re.search(r"ASTM\s*D?\s*\d+|IEEE\s*\d+|ISO\s*\d+|waveguide|coaxial|four-?probe", sent, re.I)
        if m:
            cond["method"] = m.group(0)
        for q in targets[:3]:
            out.append({"claim": sent[:300], "value": q.text.split()[0], "unit": q.unit, "si": q.si, "conditions": cond,
                        "source": {"ref": source_no, "locator": f"offset {text.find(sent)}", "quote": sent[:400]}})
    return out[:12]


async def structure_facts(sources: list[dict], complete: Complete | None, gate: asyncio.Semaphore, per_source_chars: int = 5000) -> list[dict]:
    """取得した本文から、事実（主張の原子＋数値＋単位＋測定条件＋出典）を取り出す。本文に無い引用の事実は捨てる。"""
    async def one(no: int, source: dict) -> list[dict]:
        text = str(source.get("snippet") or "")[:per_source_chars]
        if len(text) < 80:
            return []
        facts = facts_deterministic(no, text)
        if complete is None:
            return facts
        try:
            async with gate:
                data = await _ask(complete, "あなたは資料から事実を構造化する器です。本文に書かれたことだけを取り出す。",
                                  "次の本文から、数値を伴う事実を 1 つずつ取り出してください。claim は 1 つの事実、value と unit は数値と単位、"
                                  "conditions は本文にある測定条件（thickness・frequency・method・sample）だけ、quote は本文からの一字一句の引用。"
                                  "本文に無い条件は入れない。指定 JSON だけを返す。\n\n本文:\n" + text, "fact_extract", FACT_SCHEMA, 2000)
            llm = []
            for f in data.get("facts", []):
                if not quote_in(str(f.get("quote", "")), text):
                    continue  # 架空の引用は保存しない
                q = rn.extract_quantities(f"{f.get('value', '')} {f.get('unit', '')}")
                llm.append({"claim": str(f.get("claim", ""))[:300], "value": str(f.get("value", "")), "unit": str(f.get("unit", "")),
                            "si": q[0].si if q else None, "conditions": {k: v for k, v in dict(f.get("conditions") or {}).items() if v},
                            "source": {"ref": no, "locator": f"offset {_norm(text).find(_norm(f['quote'])[:30])}", "quote": str(f["quote"])[:400]}})
            return llm or facts
        except Exception:
            return facts

    results = await asyncio.gather(*(one(i, s) for i, s in enumerate(sources, 1)))
    return [f for group in results for f in group]


# ---- ③ 根拠の判定: 候補の取り出し ---------------------------------------------------------------------------
def _cos(a: list[float], b: list[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0.0


async def candidate_passages(claim: str, source_text: str, embed: Embed | None = None, k: int = 3, max_chars: int = 2400,
                             window: int = 1, head: int = 0) -> list[str]:
    """主張の語・数値で本文を広めに切り出す（前後 1 文を含む）。日英で語が重ならないときは埋め込みの近さ、それも無ければ冒頭。"""
    sents = rn.split_sentences(source_text) or [source_text]
    own = _terms(claim)
    nums = {f"{x:g}" for x in rn.numbers_in(claim) if x >= 10 or x != int(x)}
    scores = []
    for s in sents:
        t = _terms(s)
        lex = len(own & t) / max(1, len(own)) if own else 0.0
        bonus = 0.5 * sum(1 for n in nums if n in s.replace(",", "")) / max(1, len(nums)) if nums else 0.0
        scores.append(lex + bonus)
    if embed is not None and sents:
        try:
            vecs = await embed([claim] + sents[:200])
            for i, v in enumerate(vecs[1:]):
                scores[i] += _cos(vecs[0], v)
        except Exception:
            pass
    order = sorted(range(len(sents)), key=lambda i: scores[i], reverse=True)
    picked: list[int] = []
    for i in order[:k]:
        if scores[i] <= 0:
            break
        for j in range(i - window, i + window + 1):
            if 0 <= j < len(sents) and j not in picked:
                picked.append(j)
    if not picked:
        return [source_text[:max_chars]]
    text = " ".join(sents[j] for j in sorted(picked))
    if head and sorted(picked)[0] > 0:  # 要旨・冒頭は常に付ける（結論が冒頭にある論文が多い）
        text = source_text[:head] + " … " + text
    return [text[:max_chars]]


# ---- ④ 数値・式の決定論の判定 ------------------------------------------------------------------------------
def derive_check(text: str) -> dict | None:
    """式で導ける主張なら derived の根拠を返す（銅の吸収損失・反射損失→反射率）。合わなければ None。"""
    qs = rn.extract_quantities(text)
    if rn._CU.search(text) and rn._ABSORPTION.search(text):
        lengths = [q for q in qs if q.dimension == "length"]
        freqs = [q for q in qs if q.dimension == "frequency"]
        dbs = [q for q in qs if q.dimension == "decibel"]
        if lengths and freqs and dbs:
            calc = rn.absorption_loss_db(lengths[0].si, freqs[0].si)
            if abs(dbs[0].value - calc) / calc <= 0.2:
                return {"formula": "SE_A≈8.686 t/δ, δ=sqrt(1/(π f μ σ))", "value": round(calc, 1), "unit": "dB"}
    if rn._REFLECTION_LOSS.search(text) and re.search(r"反射率|reflectance|電力反射", text):
        pcts = [q for q in qs if q.dimension == "percent"]
        dbs = [q for q in qs if q.dimension == "decibel"]
        if pcts and dbs:
            r = rn.reflectance_from_loss_db(dbs[0].value) * 100
            if abs(pcts[0].value - r) <= 3:
                return {"formula": "R = 1 - 10^(-SE_R/10)", "value": round(r, 1), "unit": "%"}
    return None


def _missing_condition(text: str) -> list[str]:
    """遮蔽効果などの dB の主張で、周波数・厚みが主張の中に無ければ条件の欠け。"""
    qs = rn.extract_quantities(text)
    if not any(q.dimension == "decibel" for q in qs) or re.search(r"反射率|比|倍", text) and not re.search(r"SE|遮蔽|shielding", text, re.I):
        return []
    miss = []
    if not any(q.dimension == "frequency" for q in qs) and not re.search(r"X-?band|Ku-?band|Ka-?band|帯", text, re.I):
        miss.append("frequency")
    if not any(q.dimension == "length" for q in qs):
        miss.append("thickness")
    return miss


# ---- ③ 主張ごとの判定 ------------------------------------------------------------------------------------
JUDGE_SYSTEM = (
    "あなたは厳格な根拠検証器（NLI）です。主張が引用先の本文から含意されるかだけを判定する。日本語と英語は意味で照合する。"
    "supported=本文に主張の内容（数値・条件）が明記。partially_supported=一部だけ・条件や数値が違う/欠ける。"
    "contradicted=本文が主張と食い違う。inferred=本文から推論はできるが明記は無い。not_found=本文に無い。"
    "quote は本文からの一字一句の引用（無ければ空）。判定の原則: 言い換え・要約・日英の言い換え・単位や桁の表記の違い（丸め・µm と μm など）は、"
    "意味と数値が本文と合えば supported。例: 「層の間で波が散乱する」と本文の \"waves are scattered between the layers\" は supported。"
    "数値や条件が本文と食い違う（本文 30 dB・主張 50 dB など）なら contradicted。主張の一部だけ本文にあり残りが無いなら partially_supported。本文のどこにも無ければ not_found。"
    "本文に無いことを推測で supported にしない。"
)


def _heuristic(claim: dict, passages: str, full: str) -> tuple[str, str]:
    qs = [q for q in rn.extract_quantities(claim["text"])]
    own = _terms(claim["text"])
    overlap = len(own & _terms(passages)) / max(1, len(own)) if own else 0.0
    matched = [rn.values_match(q, full) for q in qs]
    if qs and all(matched) and overlap >= 0.1:
        return "supported", "数値が一致（LLM なしの判定）"
    if qs and any(matched):
        return "partially_supported", "一部の数値だけ一致（LLM なしの判定）"
    if not qs and overlap >= 0.3:
        return "partially_supported", "語の重なりのみ（LLM なしの判定）"
    return "not_found", "引用先に該当が見当たらない（LLM なしの判定）"


_CJK_ANY = re.compile(r"[぀-ヿ㐀-鿿]")


async def _to_english(text: str, complete: Complete | None, gate: asyncio.Semaphore) -> str:
    """日本語の主張を英語へ（数値・単位・固有名詞はそのまま）。英語や LLM なしは空。"""
    if complete is None or not _CJK_ANY.search(text):
        return ""
    try:
        async with gate:
            out = await complete([{"role": "system", "content": "You are a precise technical translator."}, {"role": "user", "content":
                "Translate into English. Keep every number, unit, symbol and proper noun exactly. Output only the translation.\n\n" + text}],
                max_tokens=300)
        return out.strip()[:600]
    except Exception:
        return ""


async def _nli(claim: dict, english: str, passages: str, full: str, complete: Complete | None, gate: asyncio.Semaphore):
    text = claim["text"]
    if complete is None:
        v, r = _heuristic(claim, passages, full)
        return v, "", r, []
    try:
        async with gate:
            data = await _ask(complete, JUDGE_SYSTEM,
                              f"主張:\n{text}\n" + (f"（英訳: {english}）\n" if english else "") +
                              f"\n引用先の本文（抜粋）:\n{passages}\n\n指定 JSON だけを返す。", "claim_judge", JUDGE_SCHEMA, 700)
        v = data.get("verdict") if data.get("verdict") in ("supported", "partially_supported", "contradicted", "inferred", "not_found") else "not_found"
        return v, str(data.get("quote", "")), str(data.get("reason", "")), list(data.get("missing_conditions") or [])
    except Exception:
        v, r = _heuristic(claim, passages, full)
        return v, "", r, []


async def judge_claim(claim: dict, sources: list[dict], complete: Complete | None, gate: asyncio.Semaphore,
                      embed: Embed | None = None, search_all: bool = False) -> dict:
    text = claim["text"]
    res: dict[str, Any] = {"id": claim["id"], "text": text, "cited": claim["cited"], "verdict": "not_found", "quote": "", "quote_ok": True,
                           "reasons": [], "findings": [], "flags": [], "ref": None}
    valid = [n for n in claim["cited"] if 1 <= n <= len(sources)]
    bad = [n for n in claim["cited"] if not 1 <= n <= len(sources)]
    if bad:
        res["flags"].append("invalid_citation")
        res["reasons"].append(f"存在しない出典 {bad}")
    findings = rn.check_sentence(text)
    res["findings"] = [f.as_dict() for f in findings]
    derived = derive_check(text)
    tier_scores = [TIER_SCORE[source_tier(sources[n - 1])] for n in valid]
    res["facets"] = {"support": 0.0, "source_reliability": max(tier_scores) if tier_scores else 0.0,
                     "source_tier": source_tier(sources[valid[0] - 1]) if valid else "none",
                     "technical_accuracy": "unchecked", "applicability": "ok"}
    missing = _missing_condition(text)
    if missing:
        res["facets"]["applicability"] = "conditions_missing"
        res["missing_conditions"] = missing
    if any(f.severity == "major" for f in findings):
        res["verdict"] = "contradicted"
        res["facets"]["technical_accuracy"] = "error"
        res["reasons"] += [f.message for f in findings if f.severity == "major"]
        return res
    if derived:
        res["verdict"] = "derived"
        res["facets"].update(support=1.0, technical_accuracy="ok")
        res["derivation"] = derived
        return res
    if findings or rn.extract_quantities(text):
        res["facets"]["technical_accuracy"] = "ok" if not findings else "unchecked"
    pool = valid if valid else ([] if not search_all else list(range(1, len(sources) + 1)))
    if not pool:
        res["verdict"] = "not_found"
        res["reasons"].append("引用先が無い" if not claim["cited"] else "有効な引用先が無い")
        return res
    texts = {n: str(sources[n - 1].get("snippet") or "") for n in pool}
    usable = {n: t for n, t in texts.items() if len(t) >= 80}
    if not usable:
        res["verdict"] = "unverifiable"
        res["reasons"].append("引用先の本文が取得できていない（要旨だけ）")
        return res
    best_no = None
    best: dict[str, Any] = {"verdict": "not_found", "quote": "", "reason": ""}
    rank = {"supported": 5, "partially_supported": 4, "contradicted": 3, "inferred": 2, "not_found": 1}
    english = await _to_english(text, complete, gate)  # 日英の意味の照合: 主張を英語にして語の一致でも切り出す
    for n, t in usable.items():
        retrieval = f"{text} {english}"
        short = t if len(t) <= 3500 else (await candidate_passages(retrieval, t, embed))[0]
        verdict, quote, reason, miss = await _nli(claim, english, short, t, complete, gate)
        if verdict in ("not_found", "partially_supported", "inferred") and complete is not None:
            # 食い違い・弱い判定は、広い切り出し（段落単位・前後 2 文・冒頭の要旨つき）で再判定して強い方を採る
            wide = t if len(t) <= 9000 else (await candidate_passages(retrieval, t, embed, k=6, max_chars=8000, window=2, head=1500))[0]
            if wide != short:
                v2, q2, r2, m2 = await _nli(claim, english, wide, t, complete, gate)
                if rank[v2] > rank[verdict] or (v2 == "contradicted" and verdict == "not_found"):
                    verdict, quote, reason, miss = v2, q2, r2 + "（広い切り出しで再判定）", m2
        if quote and not quote_in(quote, t):
            res["flags"].append("fabricated_quote")  # 引用が本文に無い = 架空の引用
            quote = ""
            if verdict in ("supported", "contradicted"):
                verdict = "partially_supported" if verdict == "supported" else "not_found"
                reason += "（引用が本文に無いため格下げ）"
        if verdict == "supported":  # 数値は単位を揃えて値の一致を確かめる（丸め・表記の違いは許す）
            qs = [q for q in rn.extract_quantities(text) if q.dimension not in ("percent",)]
            flat = t.replace(",", "")
            if qs and not all(rn.values_match(q, t, 0.03) or f"{q.value:g}" in flat for q in qs):
                verdict, reason = "partially_supported", reason + "（主張の数値が本文の値と一致しない）"
        if rank[verdict] > rank[best["verdict"]]:
            best, best_no = {"verdict": verdict, "quote": quote, "reason": reason, "miss": miss}, n
    res.update(verdict=best["verdict"], quote=best["quote"], ref=best_no)
    res["reasons"].append(best["reason"])
    if best.get("miss"):
        res["missing_conditions"] = sorted(set(res.get("missing_conditions", []) + best["miss"]))
        res["facets"]["applicability"] = "conditions_missing"
    res["facets"]["support"] = _SUPPORT_SCORE.get(best["verdict"], 0.0)
    if best["verdict"] == "contradicted":
        res["facets"]["technical_accuracy"] = "error"
    return res


# ---- ⑧ 最終の品質の関門 ------------------------------------------------------------------------------------
def quality_gate(claims: list[dict], inconsistencies: list[dict], report_findings: list[dict]) -> dict:
    """重大な誤りがあれば確定しない。blockers は人に返す理由、warnings は直せなかった不足。"""
    blockers: list[dict] = []
    for item in inconsistencies:
        blockers.append({"kind": "numeric_conflict", "detail": f"同じ比が {item['values']} 倍と書かれている"})
    for c in claims:
        if c["verdict"] == "contradicted":
            blockers.append({"kind": "contradicted", "id": c["id"], "detail": c["text"][:120]})
        if "fabricated_quote" in c["flags"] or "invalid_citation" in c["flags"]:
            blockers.append({"kind": "fabricated_citation", "id": c["id"], "detail": c["text"][:120]})
    for f in report_findings:
        blockers.append({"kind": f["kind"], "detail": f["message"]})
    seen = set()
    uniq = []
    for b in blockers:
        key = (b["kind"], b.get("detail"))
        if key not in seen:
            seen.add(key)
            uniq.append(b)
    gaps = [c for c in claims if c["verdict"] in ("not_found", "unverifiable") or c["facets"]["applicability"] == "conditions_missing"]
    return {"status": "needs_review" if uniq else "passed", "blockers": uniq[:30],
            "warnings": [{"kind": c["verdict"] if c["verdict"] != "supported" else "conditions_missing", "id": c["id"], "detail": c["text"][:120]} for c in gaps[:30]]}


def verdict_counts(claims: list[dict]) -> dict:
    out = {v: 0 for v in VERDICTS}
    for c in claims:
        out[c["verdict"]] += 1
    return out


# ---- ⑤⑥ 追加検索・書き分け・全体 --------------------------------------------------------------------------
def _followup_query(claim: dict, kind: str) -> str:
    base = re.sub(r"\s+", " ", claim["text"])[:140]
    if kind == "contradiction":
        return f"{base} erratum OR correction OR contradicts"
    return f"{base} measurement conditions thickness frequency original paper"


async def verify_report(
    report: str, sources: list[dict], *, complete: Complete | None, ledger: BudgetLedger | None = None,
    search: Callable[[str], Awaitable[list[dict]]] | None = None, fetch: Callable[[str], Awaitable[str]] | None = None,
    embed: Embed | None = None, parallel: int = 1, emit: Callable[..., None] | None = None,
) -> dict:
    """検証の段の全体。sources は 1 始まりの番号の順（追加検索で見つけた資料は末尾へ足す）。返り値の report は書き分け済み。"""
    gate = asyncio.Semaphore(max(1, parallel))
    sources = list(sources)
    note = (lambda *a, **k: None) if emit is None else emit
    note("verify_atomize", "主張を 1 つの事実ずつに分けています")
    atoms = await atomize(report, complete, gate)
    note("verify_facts", f"{len(atoms)} 件の主張・{len(sources)} 件の資料から事実を構造化しています")
    facts_task = asyncio.create_task(structure_facts(sources, complete, gate))
    claims = list(await asyncio.gather(*(judge_claim(a, sources, complete, gate, embed) for a in atoms)))
    facts = await facts_task
    note("verify_judged", f"根拠の判定 {verdict_counts(claims)}")

    # ⑤ 不足・矛盾・条件の欠けを、予約した予算で追加検索
    new_sources: list[dict] = []
    if search is not None and ledger is not None:
        todo = [(c, "contradiction") for c in claims if c["verdict"] == "contradicted" and "numeric" not in c.get("flags", [])
                and not c["findings"]]
        todo += [(c, "gap_fill") for c in claims if c["verdict"] == "not_found" or c["facets"]["applicability"] == "conditions_missing"]
        searched: dict[str, list[dict]] = {}
        for claim, stage in todo:
            if not ledger.take(stage):
                continue
            try:
                found = await search(_followup_query(claim, stage))
            except Exception:
                found = []
            searched[claim["id"]] = found[:3]
        have = {str(s.get("url")) for s in sources}
        for cid, found in searched.items():
            for item in found:
                if item.get("url") and str(item["url"]) not in have:
                    have.add(str(item["url"]))
                    if fetch is not None and len(str(item.get("snippet") or "")) < 400:
                        try:
                            text = await fetch(str(item["url"]))
                            if text:
                                item = {**item, "snippet": text[:12_000]}
                        except Exception:
                            pass
                    new_sources.append(item)
        if new_sources:
            sources += new_sources
            first_new = len(sources) - len(new_sources) + 1
            note("verify_research", f"追加検索で {len(new_sources)} 件の資料を足し、不足の主張を判定し直しています")
            redo = [c for c in claims if c["id"] in searched and searched[c["id"]]]
            for old in redo:
                again = await judge_claim({"id": old["id"], "text": old["text"], "cited": list(range(first_new, len(sources) + 1))},
                                          sources, complete, gate, embed)
                if again["verdict"] not in ("not_found", "unverifiable"):
                    again["via_followup"] = True
                    claims[claims.index(old)] = again
    return await _finalize(report, claims, facts, sources, new_sources, complete, ledger)


async def _finalize(report: str, claims: list[dict], facts: list[dict], sources: list[dict], new_sources: list[dict],
                    complete: Complete | None, ledger: BudgetLedger | None) -> dict:
    bad = [c for c in claims if c["verdict"] == "contradicted"]
    revised = False
    out = report
    if bad:
        listing = "\n".join(f"- {c['text']}（問題: {'; '.join(c['reasons'])[:240]}）" for c in bad[:20])
        if complete is not None:
            try:
                out2 = await complete([{"role": "system", "content": "あなたは技術レポートの校正者です。"}, {"role": "user", "content":
                    "次のレポートに、検証で誤りと判定した主張があります。下の主張だけを、問題の欄の計算結果・根拠に合わせて直すか、"
                    "直せないなら削ってください。他の文・引用番号は変えず、レポート全体を返す。\n\n誤りの主張:\n" + listing + "\n\nレポート:\n" + report}],
                    max_tokens=16384)
                if len(out2) >= int(len(report) * 0.8):
                    out, revised = out2, True
            except Exception:
                pass
        # 直しきれなかった誤りの文は削る（誤りを確定した形で残さない）
        for c in bad:
            for sent in rn.split_sentences(out):
                if c["text"][:20] in _CITE.sub("", sent):
                    out = out.replace(sent, "")
    # 直し後のレポートの再検査（決定論）
    report_findings = [f.as_dict() for s in rn.split_sentences(out) for f in rn.check_sentence(s) if f.severity == "major"]
    inconsistencies = rn.find_inconsistencies(rn.split_sentences(out))
    plain = _CITE.sub("", out)
    remaining = [c for c in claims if c["verdict"] == "contradicted" and c["text"][:20] in plain]
    # 書き分け: 推論は推論と明示し、計算で導いたものは根拠を添える
    for c in claims:
        if c["verdict"] == "inferred" and c["text"] in out:
            out = out.replace(c["text"], c["text"] + "（推論）", 1)
        if c["verdict"] == "derived" and c["text"] in out and c.get("derivation"):
            d = c["derivation"]
            out = out.replace(c["text"], c["text"] + f"（計算: {d['formula']} = {d['value']} {d['unit']}）", 1)
    gate = quality_gate(remaining, inconsistencies, report_findings)
    counts = verdict_counts(claims)
    block = ["", "## 検証の結果", "",
             f"主張 {len(claims)} 件を引用先の本文と照合した結果です。確認済みの事実（supported・derived）{counts['supported'] + counts['derived']} 件・"
             f"一部だけ支持 {counts['partially_supported']} 件・推論 {counts['inferred']} 件・根拠が見当たらない {counts['not_found']} 件・"
             f"本文未取得 {counts['unverifiable']} 件・誤りと判定 {counts['contradicted']} 件。", ""]
    inferred = [c for c in claims if c["verdict"] == "inferred"][:8]
    if inferred:
        block += ["推論として書いたもの（資料に明記が無い）:"] + [f"- {c['text']}" for c in inferred] + [""]
    if gate["status"] == "needs_review":
        block += ["### 要確認（このレポートは確定していません）", ""] + [f"- [{b['kind']}] {b['detail']}" for b in gate["blockers"][:10]] + [""]
        out = "> 要確認: 検証で重大な誤りの疑いが残っています。末尾の「要確認」を確かめるまで結論として使わないでください。\n\n" + out
    if gate["warnings"]:
        block += ["足りない根拠・条件:"] + [f"- {w['detail']}（{w['kind']}）" for w in gate["warnings"][:8]] + [""]
    out += "\n".join(block)
    return {"report": out, "claims": claims, "facts": facts, "gate": gate, "counts": counts, "sources": sources,
            "new_sources": new_sources, "revised": revised, "budget": ledger.snapshot() if ledger else None,
            "internal_conflicts": inconsistencies}


# ---- 調査の保存（knowledge/research.py・#891）への書き出し ---------------------------------------------------
# #891 の claims[].verdict は {label（7 値の小文字）, scores（4 軸の 0〜1）, note, by, at}。set_verdicts(ref, [{claim, label, scores, note, by}])。
_WORST_FIRST = ("contradicted", "not_found", "unverifiable", "partially_supported", "inferred", "derived", "supported")
VERDICT_BY = "deep_research_verify"


def evidence_verdict(claims: list[dict]) -> dict:
    """検証した主張（原子）を 1 つの保存用の判定へ。複数の原子なら一番悪い判定を採り、scores は最小値（甘く見ない）。"""
    label = min((c["verdict"] for c in claims), key=_WORST_FIRST.index)
    axes: dict[str, list[float]] = {"support": [], "source_reliability": [], "technical_accuracy": [], "applicability": []}
    for c in claims:
        f = c["facets"]
        axes["support"].append(float(f.get("support", 0.0)))
        axes["source_reliability"].append(float(f.get("source_reliability", 0.0)))
        if f.get("technical_accuracy") in ("ok", "error"):
            axes["technical_accuracy"].append(1.0 if f["technical_accuracy"] == "ok" else 0.0)
        axes["applicability"].append({"ok": 1.0, "conditions_missing": 0.5}.get(f.get("applicability"), 1.0))
    notes = [r for c in claims for r in c.get("reasons", []) if r][:3]
    return {"label": label, "scores": {k: min(v) for k, v in axes.items() if v}, "note": "；".join(notes)[:900], "by": VERDICT_BY}


def verdicts_for_saved(saved_claims: list[dict], claims: list[dict]) -> list[dict]:
    """保存された主張（research.claims・文ごと）へ、検証の原子を文の語で結び付けて判定を作る。結び付かない主張は書かない。"""
    out = []
    for i, saved in enumerate(saved_claims):
        whole = _norm(_CITE.sub("", str(saved.get("text", ""))))
        terms = _terms(str(saved.get("text", "")))
        hit = []
        for c in claims:
            own = _norm(c["text"])
            if own and own in whole:
                hit.append(c)
            elif terms and len(_terms(c["text"]) & terms) / max(1, len(_terms(c["text"]))) >= 0.7:
                hit.append(c)
        if hit:
            out.append({"claim": i, **evidence_verdict(hit)})
    return out


def write_verdicts(ref: str, claims: list[dict]) -> dict:
    """検証の結果を、保存した調査（ref）の主張へ書く。research.set_verdicts を呼ぶだけ（保存の形・検査は research.py が持つ）。"""
    from app.knowledge import research

    saved = (research.get(ref).get("claims")) or []
    verdicts = verdicts_for_saved(saved, claims)
    if not verdicts:
        return {"ref": ref, "written": 0}
    result = research.set_verdicts(ref, verdicts)
    return {**result, "written": len(verdicts)}
