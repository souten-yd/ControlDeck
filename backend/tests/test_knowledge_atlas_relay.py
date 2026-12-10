"""目的: 技術の体系の中継（knowledge/atlas_relay・/api/v1/knowledge/atlas/*）の試験。外へ通信しない（hub_link.call を偽物に差し替える）。
  ①include_vault を Noesis へ渡さない（鍵の範囲は公開だけ）②つながっていない・届かないは 503、断られた・口が無いは 502・404 ③書くのは priority と include の 3 口だけ
  ④ページの画像は 200・202・204 をそのまま返す ⑤本の詳細は一覧を中継して覚えた id から引く ⑥ログインが要る
評価: 偽物のハブに届いた要求（メソッド・道・引数）と、返した形を見る。
対象: file:backend/app/knowledge/atlas_relay.py, api:GET /knowledge/atlas/taxonomy, api:GET /knowledge/atlas/status, api:POST /knowledge/atlas/books/{pid}/priority
根拠: 2026-12-11 docs/design-knowledge-atlas.md §7（ブラウザは Noesis の連携の鍵を持たない）・route_map ext-news-hub-link。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.knowledge import atlas_relay
from app.news import hub_link

CSRF = {"X-Requested-With": "ControlDeck"}


class Hub:
    def __init__(self, over=None):
        self.calls, self.over = [], over or {}

    def __call__(self, method, path, **kw):
        self.calls.append((method, path, kw))
        v = self.over.get(path)
        if isinstance(v, Exception):
            raise v
        if v is not None:
            return v
        return {"nodes": []}


@pytest.fixture
def hub(monkeypatch):
    atlas_relay._ids.clear()
    monkeypatch.setattr(hub_link, "ready", lambda state=None: True)

    def install(**over):
        h = Hub(over)
        monkeypatch.setattr(hub_link, "call", h)
        return h
    return install


def test_never_passes_include_vault(admin_client, hub):
    h = hub()
    assert admin_client.get("/api/v1/knowledge/atlas/taxonomy?include_vault=true").status_code == 200
    assert admin_client.get("/api/v1/knowledge/atlas/concepts/5?include_hidden=1&include_vault=true").status_code == 200
    for _m, _p, kw in h.calls:
        assert "include_vault" not in (kw.get("params") or {})
    assert h.calls[1][2]["params"] == {"include_hidden": 1}


def test_not_linked_is_503_and_status_is_200(admin_client, monkeypatch):
    monkeypatch.setattr(hub_link, "ready", lambda state=None: False)
    assert admin_client.get("/api/v1/knowledge/atlas/taxonomy").status_code == 503
    body = admin_client.get("/api/v1/knowledge/atlas/status").json()
    assert body["linked"] is False and body["reason"] == "not_linked"


@pytest.mark.parametrize(("status", "code"), [(0, 503), (401, 502), (404, 404), (500, 502), (422, 422)])
def test_hub_errors_are_mapped(admin_client, hub, status, code):
    hub(**{"/atlas/taxonomy": hub_link.HubError("だめ", status)})
    assert admin_client.get("/api/v1/knowledge/atlas/taxonomy").status_code == code


def test_writes_are_only_three_and_audited(admin_client, hub):
    h = hub(**{"/atlas/books/123/priority": {"position": 2, "of": 9}})
    assert admin_client.post("/api/v1/knowledge/atlas/books/123/priority", headers=CSRF).json()["position"] == 2
    assert admin_client.delete("/api/v1/knowledge/atlas/books/123/priority", headers=CSRF).status_code == 200
    assert admin_client.post("/api/v1/knowledge/atlas/books/123/include", headers=CSRF).status_code == 200
    assert admin_client.post("/api/v1/knowledge/atlas/books/abc/include", headers=CSRF).status_code == 422
    assert [(m, p) for m, p, _ in h.calls] == [("POST", "/atlas/books/123/priority"), ("DELETE", "/atlas/books/123/priority"), ("POST", "/atlas/books/123/include")]
    assert h.calls[0][2]["json_body"] == {"target": "P5"}


def test_page_image_passthrough(admin_client, hub):
    hub(**{"/knowledge/books/1/page/3": SimpleNamespace(status_code=200, content=b"\xff\xd8jpg", headers={})})
    r = admin_client.get("/api/v1/knowledge/atlas/books/1/page/3?w=800")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content.startswith(b"\xff\xd8")
    hub(**{"/knowledge/books/1/page/3": SimpleNamespace(status_code=202, content=b"", headers={"retry-after": "2"})})
    r = admin_client.get("/api/v1/knowledge/atlas/books/1/page/3")
    assert r.status_code == 202 and r.headers["retry-after"] == "2"
    hub(**{"/knowledge/books/1/page/3": SimpleNamespace(status_code=204, content=b"", headers={})})
    assert admin_client.get("/api/v1/knowledge/atlas/books/1/page/3?cached_only=1").status_code == 204


def test_book_detail_uses_remembered_id(admin_client, hub):
    h = hub(**{"/atlas/books": {"items": [{"id": 77, "pid": "1025358", "title": "変圧器"}], "next_cursor": ""},
               "/knowledge/documents/books/77": {"id": 77, "title": "変圧器", "meta": {"pid": "1025358", "toc": [{"title": "第一章", "koma": 9, "level": 1}], "secret": "x", "stage": "P1"}}})
    admin_client.get("/api/v1/knowledge/atlas/books?q=変圧器")
    out = admin_client.get("/api/v1/knowledge/atlas/books/1025358").json()
    assert out["toc"][0]["koma"] == 9 and out["stage"] == "P1" and "secret" not in out and out["id"] == 77
    assert h.calls[-1][1] == "/knowledge/documents/books/77"


def test_needs_login(client):
    client.cookies.clear()
    assert client.get("/api/v1/knowledge/atlas/taxonomy").status_code == 401
