"""Deep Research 段 2: 出典の URL の生死（HEAD。拒否されたら GET の先頭だけ）。

物差し（~/ControlDeck-評価/DeepResearch-物差し/score.py）と同じ判定: 2xx/3xx は alive、403/429 は blocked（存在するが取れない）、
404/410・接続できない・5xx は dead。通信は外部検索と同じ出口（external_search._client＝egress の検査・オフライン調査では止まる）。
URL 数と時間は上限つき（既定 40 件・同時 8・1 件 8 秒）。
"""
from __future__ import annotations

import asyncio

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; ControlDeck-linkcheck/1.0)"}


async def _one(client, url: str) -> str:
    try:
        r = await client.head(url)
        if r.status_code in (403, 405, 429, 501) or r.status_code >= 400:
            r2 = await client.get(url, headers={**HEADERS, "Range": "bytes=0-512"})
            r = r2 if r2.status_code != 405 else r
    except Exception:  # noqa: BLE001
        return "dead"
    code = r.status_code
    if code in (403, 429):
        return "blocked"
    if code < 400:
        return "alive"
    return "dead"


async def check_links(urls: list[str], *, limit: int = 40, parallel: int = 8, timeout: float = 8.0) -> dict[str, str]:
    """{url: alive|blocked|dead}。http(s) 以外・上限を超えた分は含めない。通信を許されない状況では空を返す（失敗扱いにしない）。"""
    from app.workflows.external_search import _client

    targets = list(dict.fromkeys(u for u in urls if str(u).startswith(("http://", "https://"))))[:limit]
    if not targets:
        return {}
    try:
        client_cm = _client(timeout=timeout, follow_redirects=True, headers=HEADERS)
    except Exception:  # noqa: BLE001  オフライン調査・秘密の会話
        return {}
    gate = asyncio.Semaphore(parallel)
    result: dict[str, str] = {}
    async with client_cm as client:
        async def run(url: str) -> None:
            async with gate:
                result[url] = await _one(client, url)

        await asyncio.gather(*(run(u) for u in targets))
    return result
