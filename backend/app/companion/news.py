"""機器へ出す Noesis のニュース（見出しのカード）と要約の読み上げ。

2026-12-05 利用者「Noisis のニュースとか、見られない？」。読む道は News の画面と同じ news/noesis_view（今週の流れ /station・記事 /items/{id}。
hub_route.read。読むだけ・公開の区分だけ）。新しい通信の道は作らない。読み上げは機器の会話と同じ合成の部品（talk.synthesize_pcm・split_sentences）。
カードは分野をまたいで 1 枚目ずつ → 2 枚目ずつ…の順に並べる（1 つの分野に偏らない）。
"""
from __future__ import annotations

import threading
import time
from datetime import datetime

from app.companion import talk
from app.news import noesis_view

DEFAULT_LIMIT, MAX_LIMIT = 8, 12
SPEECH_CHARS = 180               # 読み上げは見出し＋要約を 180 字まで（機器の合成は 1 区切り約 60 字）
KEEP_SECONDS = 600.0
KEEP_MAX = 64

_lock = threading.Lock()
_kept: dict[int, tuple[float, str]] = {}      # 記事 id → (時刻, 読み上げる文)。一覧を作ったときに覚える（読み上げのたびに Noesis へ聞き直さない）


def _when(iso: str) -> str:
    try:
        t = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
        return t.strftime("%m/%d %H:%M")
    except ValueError:
        return iso[:10]


def speech_text(headline: str, summary: str) -> str:
    text = " ".join(f"{headline}。{summary}".split()) if summary else headline
    return text[:SPEECH_CHARS]


def _keep(article_id: int, text: str) -> None:
    with _lock:
        _kept[article_id] = (time.monotonic(), text)
        while len(_kept) > KEEP_MAX:
            _kept.pop(min(_kept, key=lambda k: _kept[k][0]))


def latest(limit: int = DEFAULT_LIMIT) -> dict:
    """主なニュース。{"items": [{id, headline, source, when, summary, field, things[{id,name}]}], "week"}。Noesis から読めなければ noesis_view.Unavailable。"""
    limit = max(1, min(int(limit), MAX_LIMIT))
    fields = noesis_view.today()["fields"]
    deepest = max((len(f["cards"]) for f in fields), default=0)
    items: list[dict] = []
    seen: set[int] = set()
    for rank in range(deepest):
        for f in fields:
            if rank >= len(f["cards"]):
                continue
            c = f["cards"][rank]
            aid = c.get("article_id")
            if not aid or aid in seen or not c["headline"]:
                continue
            seen.add(aid)
            items.append({"id": aid, "headline": c["headline"][:120], "source": c["source"], "when": _when(c["last_at"] or c["date"]), "summary": c["summary"][:300],
                          "field": f["name"], "things": c["things"][:3]})
            _keep(aid, speech_text(c["headline"], c["summary"]))
            if len(items) >= limit:
                break
        if len(items) >= limit:
            break
    return {"items": items}


def text_for(article_id: int) -> str:
    """読み上げる文。一覧で覚えていなければ記事 1 件を Noesis から読む（公開だけ。要約が無ければ見出しだけ）。"""
    with _lock:
        hit = _kept.get(article_id)
    if hit and time.monotonic() - hit[0] < KEEP_SECONDS:
        return hit[1]
    it = noesis_view.item(article_id)["item"]
    summary = it["summary_ja"] or it["gist"] or it["summary"]
    text = speech_text(it["title_ja"] or it["title"], summary)
    _keep(article_id, text)
    return text


def chunks_of(text: str) -> list[str]:
    return talk.split_sentences(text) or ([text] if text else [])


def reset() -> None:
    with _lock:
        _kept.clear()
