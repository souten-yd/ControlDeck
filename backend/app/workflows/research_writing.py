"""Deep Research 段 3: 書き方（docs/PLAN-deepresearch-product-level.md）。

問いの種類（比較・一覧・概説・数値・論争）でレポートの型を変える。冒頭に「結論 3〜5 行＋確信度＋最大の不確かさ」、
比較の軸が 2 つ以上なら表、「限界・不確かな点・反対の見方」を必須、洞察の節（比較・因果）を設ける。
種類の判定は語の規則だけ（LLM を呼ばない）。構造の検査も決定論で、足りない物は診断に残す（推測で本文を足さない）。
"""
from __future__ import annotations

import re

KINDS = ("compare", "list", "numeric", "controversy", "overview")
_RULES = (
    ("controversy", r"賛否|論争|議論|是非|べきか|問題[はか]|安全か|リスク|懸念|批判|反対|controvers|debate|pros and cons|harmful|safe\b|risks?\b"),
    ("compare", r"比較|違い|どちら|比べ|優劣|対.{0,6}で|\bvs\.?\b|versus|compare|difference|alternatives?"),
    ("numeric", r"何%|何％|何倍|いくつ|どのくらい|どれくらい|性能|スループット|dB|GHz|ベンチ|数値|寸法|価格|how (much|many|fast)|benchmark|spec"),
    ("list", r"一覧|リスト|列挙|主な|種類|例を|まとめて挙|catalog|list of|examples? of|which .* exist"),
)
TYPE_LABEL = {"compare": "比較", "list": "一覧", "numeric": "数値", "controversy": "論争", "overview": "概説"}

SUMMARY_FORM = (
    "冒頭に「結論」を3〜5行（箇条書き可）で書き、続けて「確信度: 高・中・低のどれか（理由を1文）」と「最大の不確かさ: 1文」を必ず書く。"
    "結論の各文には[番号]を付け、数値は最重要の3つまで"
)
KIND_ANALYSIS = {
    "compare": "対象どうしの比較が中心。比較の軸（性能・費用・条件など）が2つ以上あるときは、行を対象・列を軸にしたMarkdownの表にし、各セルに数値と条件と[番号]を書く（根拠の無いセルは「資料なし」）",
    "list": "候補を漏れなく列挙する。各項目は名前・特徴・出典[番号]を1行ずつ、観点が2つ以上あるときは表にする。重複する別名は統合する",
    "numeric": "数値を条件（材料・厚み・周波数・測定法・単位・年）と同じ文に書き、出典[番号]を付ける。複数の出典で値が違うときは幅として並べる。軸が2つ以上なら表にする",
    "controversy": "立場ごとに主張と根拠を分けて並べ、賛成側・反対側の両方の出典[番号]を付ける。どちらかに肩入れして断定しない。争点を表にしてよい",
    "overview": "全体像→仕組み→現状→課題の順で説明する。対象や観点が2つ以上並ぶ箇所は表にする",
}
LIMITS_TITLE = "限界・不確かな点・反対の見方"
INSIGHT_TITLE = "洞察（比較・因果）"
LIMITS_SCOPE = "資料の限界・食い違い・未確認事項・推論と、結論に反対する見方（反対側の出典[番号]つき）。確認済みの事実を再掲しない。"
INSIGHT_SCOPE = "個々の事実の羅列でなく、対象どうしの比較から言えること・原因と結果の関係・条件が変わると結論がどう変わるか。推論には「推論:」を付ける。"


def classify_question(query: str) -> str:
    text = str(query or "")
    for kind, pattern in _RULES:
        if re.search(pattern, text, re.I):
            return kind
    return "overview"


def section_specs(kind: str) -> list[tuple[str, str]]:
    """段 3 の章立て。章の題名は research_quality.SECTION_SCOPE と合わせる（重複の統合・編集がその題で動く）。"""
    limits_extra = "反対の見方は必ず1つ以上書き、反対側の出典[番号]を付ける。" + ("賛成側・反対側の両方の出典を示す。" if kind == "controversy" else "")
    return [
        ("エグゼクティブサマリー", SUMMARY_FORM),
        ("調査範囲と方法", "検索範囲、資料種別（一次資料と二次資料の別）、評価方法、取得限界を監査可能に示す"),
        ("主要分析", f"サブ質問を漏れなく横断し、複数資料を比較・反証する。{KIND_ANALYSIS[kind]}"),
        (INSIGHT_TITLE, "主要分析の事実から、比較・因果・条件による結論の変化を述べる。事実の再掲はしない"),
        ("構造・機能・統合評価", "コード、関数、変数、データフロー、依存、テスト、統合可能性を詳述する（該当しない調査では、仕組み・構造・実現上の制約を簡潔に述べる）"),
        (LIMITS_TITLE, f"資料間の食い違い、source freshness、未確認事項、推論を区別し、結論への反対の見方を示す。{limits_extra}"),
        ("結論と次の行動", "優先順位付きの結論、実施案、検証方法を具体化する"),
    ]


def structure_report(report: str, kind: str, sources: list[dict] | None = None) -> dict:
    """型どおりに書けたかの診断（落とさない）。"""
    sections = {m.group(1).strip(): m.end() for m in re.finditer(r"^##\s+(.+)$", report, re.M)}
    heads = list(re.finditer(r"^##\s+(.+)$", report, re.M))

    def body(title: str) -> str:
        for i, m in enumerate(heads):
            if m.group(1).strip() == title:
                return report[m.end(): heads[i + 1].start() if i + 1 < len(heads) else len(report)]
        return ""

    summary, limits = body("エグゼクティブサマリー"), body(LIMITS_TITLE)
    has_table = bool(re.search(r"^\s*\|.*\|\s*\n\s*\|[\s:|-]+\|", report, re.M))
    limits_cites = {int(n) for n in re.findall(r"\[(\d{1,3})\]", limits)}
    return {
        "kind": kind, "has_confidence": bool(re.search(r"確信度", summary)), "has_biggest_uncertainty": bool(re.search(r"最大の不確かさ", summary)),
        "has_limits_section": len(limits.strip()) >= 80, "limits_cited_sources": len(limits_cites),
        "has_insight_section": len(body(INSIGHT_TITLE).strip()) >= 80, "has_table": has_table,
        "table_expected": kind in ("compare", "list", "numeric"),
        "sections": len(sections),
    }
