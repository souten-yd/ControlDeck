"""目的: クラウド（OpenRouter など）への流し込み（stream）の応答が終わったとき、後片付けが例外を出さないこと。
根拠: 2026-11-29 本番のログで、クラウドの流し込みの応答が終わるたびに `NameError: name 'release_all' is not defined`
が出ていた（ローカルのモデルの処理の中にだけある関数を、クラウドの後片付けから呼んでいた）。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx

from app.models_mgmt import cloud, gateway


def test_cloud_stream_finish_does_not_raise(monkeypatch):
    target = SimpleNamespace(model="m", api_key="k", provider="other", base_url="https://cloud.invalid/v1",
                             routing=lambda: {})
    monkeypatch.setattr(gateway, "refuse_confidential_cloud", lambda request, model: None)
    monkeypatch.setattr(cloud, "resolve", lambda model, caller: target)
    monkeypatch.setattr(cloud, "begin_call", lambda t, caller: object())
    monkeypatch.setattr(cloud, "note_stream", lambda timer, chunk: None)
    recorded = []
    monkeypatch.setattr(cloud, "record_usage", lambda *a, **k: recorded.append(k.get("status_code")))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              content=b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n')

    real_client = httpx.AsyncClient
    monkeypatch.setattr(gateway.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    request = SimpleNamespace(headers={})

    async def scenario():
        response = await gateway._cloud_chat(request, {"model": "cloud:x/m", "stream": True,  # noqa: SLF001
                                                       "messages": [{"role": "user", "content": "x"}]})
        body = b"".join([chunk async for chunk in response.body_iterator])
        await response.background()          # 応答の終わりの後片付け（ここで NameError が出ていた）
        return body

    body = asyncio.run(scenario())
    assert b"hi" in body and recorded == [200]
