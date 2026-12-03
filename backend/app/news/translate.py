"""英語の短い文（見出し・まとめの英語の見出し・抜粋）の「訳す」。新しい訳の道は作らず、既存の道を順に使う。

順番（上が先）:
  1. 覚え（news_translations。文の指紋で引く。一度訳した文は次から即）
  2. Noesis に訳があればそれ（ハブの GET /items/{id}?lang=ja の title_ja・summary_ja。noesis_read の lang=ja と同じ道。記事に hub_id があるときだけ）
  3. 無ければ手元の LLM（news/reader.py の translate_short＝リーダーの訳と同じ依頼文・同じ設定のモデル）で訳して覚える
lookup_only=True のときは 1・2 だけ（LLM を呼ばない）。画面が「訳があれば日本語で出す」ために先に引く。
送るのは公開のニュースの文だけ（チャット・案件・資料の文は来ない道）。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re

from app.news import db as news_db
from app.news.db import NewsItem, NewsTranslation

logger = logging.getLogger("control_deck.news.translate")

MAX_TEXTS = 30
MAX_CHARS = 1200
_JA = re.compile(r"[぀-ヿ一-鿿]")
_LATIN = re.compile(r"[A-Za-z]")


def is_english(text: str) -> bool:
    """日本語の文字が無く、英字が 3 つ以上ある文。"""
    return not _JA.search(text or "") and len(_LATIN.findall(text or "")) >= 3


def key_of(text: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", " ", text).strip().encode("utf-8")).hexdigest()[:32]


def _cached(texts: list[str]) -> dict[str, tuple[str, str]]:
    with news_db.session() as db:
        rows = db.query(NewsTranslation).filter(NewsTranslation.key.in_([key_of(t) for t in texts])).all()
        return {r.key: (r.ja, r.origin) for r in rows}


def _remember(pairs: list[tuple[str, str]], origin: str) -> None:
    with news_db.session() as db:
        for text, ja in pairs:
            db.merge(NewsTranslation(key=key_of(text), ja=ja, origin=origin))
        db.commit()


def _hub_id(item_id: int | None) -> int | None:
    if not item_id:
        return None
    with news_db.session() as db:
        row = db.get(NewsItem, item_id)
        return row.hub_id if row is not None else None


def _from_noesis(hub_id: int, field: str, text: str) -> str:
    """ハブの訳（title_ja・summary_ja）。無い・読めない・原文と同じなら空。"""
    from app.news import hub_route

    try:
        item = hub_route.read("GET", f"/items/{hub_id}", params={"body": "false", "max_chars": 1, "lang": "ja", "offset": 0, "confidential": "false"})
    except Exception:  # noqa: BLE001 - ハブが無い・遅いときは手元の LLM へ進む
        return ""
    got = str((item or {}).get("title_ja" if field == "title" else "summary_ja") or "").strip()
    return got if _JA.search(got) and got != text else ""


async def translate(rows: list[dict], *, lookup_only: bool = False) -> list[dict]:
    """rows=[{text, item_id?, field?("title"|"summary")}] → [{text, ja, origin}]。ja が空なら訳が無い（lookup_only）か訳せなかった。"""
    texts = [str(r.get("text") or "").strip()[:MAX_CHARS] for r in rows]
    have = await asyncio.to_thread(_cached, texts)
    out: list[dict] = [{"text": t, "ja": "", "origin": ""} for t in texts]
    todo: list[int] = []
    for i, text in enumerate(texts):
        if not text or not is_english(text):
            continue
        if key_of(text) in have:
            out[i]["ja"], out[i]["origin"] = have[key_of(text)]
            continue
        hub_id = await asyncio.to_thread(_hub_id, rows[i].get("item_id"))
        if hub_id:
            got = await asyncio.to_thread(_from_noesis, hub_id, "title" if rows[i].get("field") == "title" else "summary", text)
            if got:
                out[i]["ja"], out[i]["origin"] = got, "Noesis"
                await asyncio.to_thread(_remember, [(text, got)], "Noesis")
                continue
        todo.append(i)
    if lookup_only or not todo:
        return out
    from app.news import reader

    unique = list(dict.fromkeys(texts[i] for i in todo))
    got, model = await reader.translate_short(unique)
    by_text = {unique[n - 1]: ja for n, ja in got.items()}
    fresh = [(t, ja) for t, ja in by_text.items()]
    if fresh:
        await asyncio.to_thread(_remember, fresh, model)
    for i in todo:
        if texts[i] in by_text:
            out[i]["ja"], out[i]["origin"] = by_text[texts[i]], model
    return out
