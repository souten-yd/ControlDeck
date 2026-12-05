"""置き場所（コレクション）を、利用者に分かるカテゴリのまとまりへ振り分ける（2026-12-05 利用者の依頼）。

内部の名前（books・chat-<会話ID>・patent-sources …）のまま並べず、カテゴリの見出しと表示名で出す。**表示のためだけの分類で、データは動かさず・消さない**。
判定は名前の規則 → meta（kind・分野）の順。どれにも当てはまらないものは「その他」。新しい種類の置き場は ``_BY_NAME`` か ``_by_meta`` に 1 行足す。
"""
from __future__ import annotations

from datetime import datetime

# 見出しの順番と表示名。key は API の ``category``。
CATEGORIES: tuple[tuple[str, str], ...] = (
    ("book", "本"),
    ("patent", "特許"),
    ("standard", "規格"),
    ("research", "調査（Web 収集など）"),
    ("deep_research", "Deep Research"),
    ("own", "自分で作った置き場"),
    ("conversation", "会話"),
    ("other", "その他"),
)
CATEGORY_LABELS = dict(CATEGORIES)

# 名前が決まっている置き場（コードが自動で作るもの）→ (カテゴリ, 表示名)
_BY_NAME: dict[str, tuple[str, str]] = {
    "books": ("book", "本"),
    "standards": ("standard", "規格"),
    "patent-sources": ("patent", "特許（公開データ）"),
    "patent-literature": ("patent", "特許（文献）"),
    "research": ("research", "調査の結果（AI の答え）"),
    "research-sources": ("research", "調査の根拠（Web ページ）"),
    "news": ("research", "ニュース"),
    "papers": ("research", "論文（公開データ）"),
}
# コードが自動で作る置き場。消しても勝手に空で作り直される・取り込み口が前提にしている。画面の操作は「中身を全部ごみ箱へ」（置き場は残す）。
FIXED = frozenset(_BY_NAME)


def is_fixed(name: str) -> bool:
    return name in FIXED


_PATENT_KINDS = ("patent", "generic", "law", "classification")
_KIND_LABELS = {"law": "審査基準・法令", "classification": "分類辞書"}


def conversation_id_of(name: str, kind: str = "") -> str | None:
    """``chat-<会話ID>`` の会話 ID。会話の置き場でなければ None。"""
    if name.startswith("chat-") and len(name) > 5:
        return name[5:]
    return None


def _by_meta(name: str, kind: str, shard: str) -> tuple[str, str]:
    if name.startswith(("deep-research", "deepresearch")):
        return "deep_research", name
    if name.startswith("rdh-"):
        return "patent", f"特許（{name[4:]}）"
    if kind in _PATENT_KINDS or shard == "patents":
        return "patent", name if kind not in _KIND_LABELS else f"{_KIND_LABELS[kind]}（{name}）"
    if kind == "standard" or shard == "standards":
        return "standard", name
    if kind == "book":
        return "book", name
    if kind in ("news", "paper") or shard == "news":
        return "research", name
    if kind in ("general", "legacy") and shard in ("general", ""):
        return "own", name          # 利用者が ＋ で作った置き場（旧 RAG の取り込み前のものを含む）
    return "other", name


def classify(name: str, kind: str = "", shard: str = "") -> tuple[str, str]:
    """(カテゴリ key, 表示名)。会話の置き場の題名は :func:`annotate` が会話の DB から引いて付ける。"""
    if conversation_id_of(name) or kind == "conversation":
        return "conversation", name
    if name in _BY_NAME:
        return _BY_NAME[name]
    return _by_meta(name, kind or "", shard or "")


def _day(ts: float | None) -> str:
    if not ts:
        return ""
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d")
    except (OSError, OverflowError, ValueError):
        return ""


def annotate(items: list[dict], conversations: dict[str, str | None] | None = None) -> list[dict]:
    """一覧の各項目へ ``category``・``category_label``・``label`` を足す（既存の項目は消さない）。

    ``conversations``: 会話 ID → 題名（会話の DB に無い ID は入れない／None は見せない会話）。会話の置き場には
    ``conversation_id`` と ``conversation_gone``（会話が消えている）も付く。
    """
    convs = conversations or {}
    for item in items:
        cat, label = classify(str(item.get("collection", "")), str(item.get("kind", "")), str(item.get("shard", "")))
        cid = conversation_id_of(str(item.get("collection", "")))
        if cat == "conversation":
            item["conversation_id"] = cid
            gone = cid is None or cid not in convs
            item["conversation_gone"] = gone
            if gone:
                day = _day(item.get("updated"))
                label = f"消えた会話（{day}）" if day else "消えた会話"
            else:
                label = convs[cid] or "（題名なしの会話）"
        item["fixed"] = is_fixed(str(item.get("collection", "")))
        item["category"] = cat
        item["category_label"] = CATEGORY_LABELS[cat]
        item["label"] = label
    return items
