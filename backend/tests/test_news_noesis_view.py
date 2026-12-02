"""目的: News の画面を「Noesis の窓」にする読み取り（news/noesis_view と /api/v1/news/noesis/*）の試験。外へ通信しない（hub_route.read を偽物に差し替える）。
  ①読むだけ・公開の区分だけ（どの要求も confidential=false・POST は読むだけの 2 つだけ・非公開の行は落とす）②見張り（変化と食い違い）は管理の権限・古い Noesis（食い違いの API が無い）でも変化は返す
  ③つながっていない・届かないときは例外を投げず ok=false と理由（画面は手元の記事で動き続ける）④地図は点・線を間引かずそのまま・gzip と ETag（同じなら 304）・Noesis へは If-None-Match で聞き、届かないときは手元の写し
  ⑤状態の札（未接続・届かない・写しが遅れている・遅い）⑥記事の一覧の行に hub_id が付く ⑦LLM・クラウドの部品を読み込まない
評価: 偽物のハブに届いた要求（メソッド・道・引数）と、返した形を見る。
対象: file:backend/app/news/noesis_view.py, api:GET /news/noesis/status, api:GET /news/noesis/today, api:GET /news/noesis/watch, api:GET /news/noesis/map, api:GET /news/noesis/items/{article_id}, api:GET /news/noesis/things/{entity_id}, api:GET /news/noesis/search
根拠: 2026-12-02 利用者「NEWS 画面も Noesis と協調できるように大改修して。地図とかも見たい」・AGENTS.md「守るデータ」（読む道具は公開の区分だけ）・test_noesis_watch（見張りの一覧は管理の権限）。"""
from __future__ import annotations

import gzip
from datetime import datetime
import json
from types import SimpleNamespace

import pytest

from app.news import hub_link, hub_route
from app.news import noesis_view as nv

OVERVIEW = {"nodes": [{"id": i, "name": f"物{i}", "type": "tech", "article_count": 3, "degree": 2, "recent": 1, "community": 1 + i % 3, "x": float(i), "y": float(-i), "importance": 0.1} for i in range(1, 301)],
            "edges": [{"id": i, "source": i, "target": i + 1, "type": "uses", "directed": True, "confidence": 0.8, "status": "extracted", "evidence_count": 2, "last_at": "2026-12-01T00:00:00Z"} for i in range(1, 300)],
            "isolated": [], "communities": [], "truncated": False, "limit": 10000}
STATION = {"week": "2026-11-30", "running": False, "fields": [
    {"id": "llm", "name": "ローカル LLM", "color": "#6ea8ff", "flow": "量子化の新しい方式が続いた。", "generated_at": "2026-12-02T06:00:00Z",
     "cards": [{"key": "k1", "headline": "llama.cpp が新しい量子化に対応", "summary": "要約", "date": "2026-12-01", "n_sources": 3, "n_articles": 5, "event_id": 9, "article_ids": [101, 102],
                "things": [{"id": 72, "name": "llama.cpp", "type": "software"}]}]},
    {"id": "empty", "name": "空", "color": "#888", "flow": "", "cards": []}]}
CHANGES = {"generated_at": "2026-12-02T07:00:00Z", "items": [
    {"thing": {"id": 72, "name": "llama.cpp", "type": "software"}, "since": "2026-11-25T00:00:00Z", "quiet": False, "claims": [{"id": 1, "text": "ROCm で 20% 速い", "at": "2026-12-01", "doc": 5}],
     "metrics": [{"metric": "tok/s", "value": 74.0, "unit": "", "previous": 60.0, "pct": 23.3, "at": "2026-12-01"}], "relations": [], "versions": [], "events": [], "change_points": [{"kind": "mentions", "line": "言及が増えた", "direction": "up"}]},
    {"thing": {"id": 8, "name": "非公開の物", "type": "tech", "sensitivity": "confidential"}, "quiet": False, "claims": [{"id": 9, "text": "x"}]}]}
CONFLICTS = {"items": [{"thing": {"id": 72, "name": "llama.cpp", "type": "software"}, "n_groups": 1,
                        "groups": [{"kind": "benchmark", "metric": "tok/s", "n": 2, "last_at": "2026-12-01", "entries": [{"value": "74", "at": "2026-12-01", "title": "A"}, {"value": "61", "at": "2026-11-30", "title": "B"}]}]}]}
WATCH = {"items": [{"id": 1, "entity": {"id": 72, "name": "llama.cpp", "type": "software"}, "created_at": "2026-11-20T00:00:00Z", "seen_at": "2026-11-25T00:00:00Z"},
                   {"id": 2, "entity": {"id": 90, "name": "静かな物", "type": "tech"}, "created_at": "2026-11-20T00:00:00Z", "seen_at": ""}]}


class Hub:
    def __init__(self, **over):
        self.calls, self.over = [], over

    def __call__(self, method, path, **kw):
        self.calls.append((method, path, kw))
        if path in self.over:
            value = self.over[path]
            if isinstance(value, Exception):
                raise value
            return value
        if path == "/things/map/overview":
            if kw.get("headers", {}).get("If-None-Match") == '"v1"':
                raise hub_link.HubError("ハブがリダイレクトを返しました", 304)
            return SimpleNamespace(content=json.dumps(OVERVIEW).encode(), headers={"etag": '"v1"'})
        return {"/station": STATION, "/watch": WATCH, "/watch/changes": CHANGES, "/watch/conflicts": CONFLICTS,
                "/items/101": {"id": 101, "title": "Title", "title_ja": "題", "url": "https://example.com/a", "source": "S", "summary": "s", "summary_ja": "訳", "body": "本文", "sensitivity": "public",
                               "entities": [{"id": 72, "name": "llama.cpp", "type": "software"}], "events": [{"id": 9, "title": "出来事"}], "claims": []},
                "/items/102": {"id": 102, "title": "秘", "url": "javascript:alert(1)", "sensitivity": "confidential"},
                "/things/context": {"items": [{"id": 72, "name": "llama.cpp", "type": "software", "definition": "推論の実装", "relations": {"uses": [{"id": 5, "name": "GGUF", "type": "tech"}]}, "facts": [{"text": "事実"}], "metrics": []}]},
                "/entities/72": {"timeline": [{"id": 101, "title": "Title", "source": "S", "published_at": "2026-12-01T00:00:00Z"}]},
                "/retrieve/seeds": {"items": [{"kind": "document", "id": 5, "article_id": 101, "title": "Title", "source": "S", "published_at": "2026-12-01T00:00:00Z", "score": 0.9, "sensitivity": "public"},
                                              {"kind": "entity", "id": 72, "name": "llama.cpp", "type": "software", "article_count": 40, "score": 0.8, "sensitivity": "public"},
                                              {"kind": "document", "id": 6, "article_id": 102, "title": "秘", "score": 0.99, "sensitivity": "confidential"}]}}[path]


@pytest.fixture
def hub(monkeypatch):
    nv.reset()
    monkeypatch.setattr(hub_route, "read_other_groups", lambda *a, **k: [])
    monkeypatch.setattr(hub_route, "snapshot", lambda: {"links": [], "read_first": "", "write_to": "", "read_reason": ""})

    def install(**over):
        h = Hub(**over)
        monkeypatch.setattr(hub_route, "read", h)
        return h
    return install


def test_reads_only_and_public_scope_only(hub):
    h = hub()
    assert nv.today()["fields"][0]["cards"][0]["article_id"] == 101 and len(nv.today()["fields"]) == 1      # 中身の無い分野は出さない
    w = nv.watch()
    assert [t["id"] for t in w["things"]] == [72, 90] and w["n_conflicts"] == 1 and w["n_changed"] == 1 and w["conflicts_supported"]      # 非公開の物（#8）は落とす・食い違いのある物が先
    kinds = [line["kind"] for line in w["things"][0]["lines"]]
    assert kinds == ["point", "metric", "claim"] and "前 60" in w["things"][0]["lines"][1]["text"]
    assert nv.item(101)["item"]["entities"][0]["id"] == 72 and nv.thing(72)["thing"]["timeline"][0]["id"] == 101
    rows = nv.search("llama")["rows"]
    assert [(r["kind"], r["id"]) for r in rows] == [("article", 101), ("thing", 72)] and all(r["origin"] for r in rows)      # 非公開の行は落とす・出どころの札
    posts = {p for m, p, _ in h.calls if m == "POST"}
    assert posts == {"/things/context", "/retrieve/seeds"} and all(m in ("GET", "POST") for m, _, _ in h.calls)      # 書く API は呼ばない（POST は Noesis が読むだけと決めた 2 つ）
    for _m, path, kw in h.calls:
        conf = (kw.get("params") or {}).get("confidential", (kw.get("json_body") or {}).get("confidential"))
        assert conf in ("false", False) or path in ("/station", "/watch", "/entities/72"), (path, kw)


def test_private_article_is_not_shown_and_bad_url_is_dropped(hub):
    hub()
    out = nv.guard(nv.item, 102)
    assert out["ok"] is False and "秘" not in json.dumps(out, ensure_ascii=False)


def test_old_hub_without_conflicts_still_returns_changes(hub):
    hub(**{"/watch/conflicts": hub_link.HubError("見つかりません", 404)})
    w = nv.watch()
    assert w["conflicts_supported"] is False and w["n_changed"] == 1 and w["n_conflicts"] == 0


@pytest.mark.parametrize(("status", "reason"), [(409, "not_linked"), (0, "unreachable"), (401, "denied"), (404, "unsupported"), (500, "error")])
def test_unavailable_returns_reason_instead_of_raising(hub, status, reason):
    hub(**{"/station": hub_link.HubError("だめ", status)})
    out = nv.guard(nv.today)
    assert out == {"ok": False, "reason": reason, "message": out["message"]} and out["message"]


def test_map_passes_every_node_and_uses_etag_and_gzip(hub, monkeypatch):
    h = hub()
    code, body, head = nv.map_overview("", True)
    data = json.loads(gzip.decompress(body))
    assert code == 200 and head["Content-Encoding"] == "gzip" and len(data["nodes"]) == 300 and len(data["edges"]) == 299 and head["X-Noesis-Nodes"] == "300"      # 間引かない
    assert data == OVERVIEW and len(body) < len(json.dumps(OVERVIEW)) / 3
    assert nv.map_overview(head["ETag"], True)[0] == 304 and len(h.calls) == 1      # 同じなら本文を送らない・すぐの 2 回目は Noesis へ聞かない
    monkeypatch.setattr(nv, "MAP_REVALIDATE_SECONDS", 0.0)
    code, _body, head2 = nv.map_overview(head["ETag"], True)
    assert code == 304 and h.calls[-1][2]["headers"]["If-None-Match"] == '"v1"' and head2["ETag"] == head["ETag"]      # Noesis へは If-None-Match（304 は手元の写し）
    assert nv.map_overview("", False)[1] == json.dumps(OVERVIEW).encode()


def test_map_serves_kept_copy_when_noesis_is_unreachable(hub, monkeypatch):
    hub()
    nv.map_overview("", True)
    monkeypatch.setattr(nv, "MAP_REVALIDATE_SECONDS", 0.0)
    monkeypatch.setattr(hub_route, "read", Hub(**{"/things/map/overview": hub_link.HubError("届きません", 0)}))
    code, body, head = nv.map_overview("", True)
    assert code == 200 and head["X-Noesis-Stale"] == "1" and len(json.loads(gzip.decompress(body))["nodes"]) == 300
    nv.reset()
    with pytest.raises(nv.Unavailable) as err:
        nv.map_overview("", True)
    assert err.value.reason == "unreachable"


def _link(**over):
    base = hub_link._empty()  # noqa: SLF001
    base.update(id="n-1", url="http://192.0.2.1:8790", name="QNAP", token_enc="x", verified=True, role="primary")
    base.update(over)
    return base


def test_status_tells_off_down_lagging_and_ok(monkeypatch):
    monkeypatch.setattr(hub_link, "load_links", lambda: [])
    assert nv.status()["state"] == "off"
    row = {"id": "n-1", "name": "QNAP", "url": "http://192.0.2.1:8790", "verified": True, "group": "main", "role_label": "正本", "machine": "QNAP", "is_primary": True, "is_local": False, "reachable": True, "lag": None,
           "stat": {"n": 3, "slow_streak": 0, "last_ms": 40.0}}
    rep = {**row, "id": "n-2", "name": "推論 PC", "role_label": "写し", "is_primary": False, "is_local": True, "lag": 12}
    monkeypatch.setattr(hub_link, "load_links", lambda: [_link()])
    monkeypatch.setattr(hub_link, "linked", lambda s=None: True)
    monkeypatch.setattr(hub_link, "ready", lambda s=None: True)
    monkeypatch.setattr(hub_link, "load", lambda link_id=None: _link())
    snap = {"links": [row, rep], "read_first": "n-2", "write_to": "n-1", "read_reason": "replica_local"}
    monkeypatch.setattr(hub_route, "snapshot", lambda: snap)
    ok = nv.status()
    assert ok["state"] == "ok" and ok["read_from"] == "推論 PC" and ok["read_role"] == "写し" and "token" not in json.dumps(ok)
    snap["links"] = [row, {**rep, "lag": hub_route.LAG_MAX + 1}]
    snap["read_first"] = "n-1"
    assert nv.status()["state"] == "lagging" and "正本" in nv.status()["detail"]
    snap["links"] = [{**row, "stat": {"n": 9, "slow_streak": hub_route.SLOW_STREAK, "last_ms": 2100.0}}]
    assert nv.status()["state"] == "slow"
    snap["links"] = [{**row, "reachable": False}, {**rep, "reachable": False}]
    assert nv.status()["state"] == "down"


def test_api_guards_watch_with_manage_permission_and_serves_map(admin_client, hub):
    from app.news import router

    paths = {r.path: r for r in router.router.routes}
    deps = [d.call for d in paths["/news/noesis/watch"].dependant.dependencies]
    assert any("require_permission" in getattr(c, "__qualname__", "") for c in deps)      # 見張りの一覧を引くので管理の権限（/news/hub/watch と同じ）
    hub()
    r = admin_client.get("/api/v1/news/noesis/map", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and len(r.json()["nodes"]) == 300 and r.headers["content-encoding"] == "gzip" and r.headers["etag"]
    assert admin_client.get("/api/v1/news/noesis/map", headers={"If-None-Match": r.headers["etag"]}).status_code == 304
    assert admin_client.get("/api/v1/news/noesis/today").json()["ok"] is True
    assert admin_client.get("/api/v1/news/noesis/items/101").json()["item"]["title_ja"] == "題"
    hub(**{"/station": hub_link.HubError("つながっていません", 409)})
    assert admin_client.get("/api/v1/news/noesis/today").json() == {"ok": False, "reason": "not_linked", "message": "Noesis とつながっていません"}


def test_needs_login(client):
    client.cookies.clear()
    for path in ("status", "today", "watch", "map", "items/1", "things/1", "search?q=a"):
        assert client.get(f"/api/v1/news/noesis/{path}").status_code == 401, path


def test_does_not_import_llm_or_cloud_parts():
    import ast
    import inspect

    mods = [n.module or "" for n in ast.walk(ast.parse(inspect.getsource(nv))) if isinstance(n, ast.ImportFrom)] + [a.name for n in ast.walk(ast.parse(inspect.getsource(nv))) if isinstance(n, ast.Import) for a in n.names]
    banned = ("gateway", "llm", "openrouter", "httpx", "requests", "cloud", "models_mgmt", "web_collector")
    assert not [m for m in mods if any(b in m.lower() for b in banned)], mods


def test_list_rows_carry_hub_id():
    from app.news import store

    item = SimpleNamespace(id=1, kind="news", source="s", source_key="k", title="t", url="https://example.com/x", summary="s", summary_ja="", image_url=None, published_at=datetime(2026, 12, 1), topics="[]", hub_id=77, gist="", image_ai=False)
    assert store.present(item, {})["hub_id"] == 77
    item.hub_id = None
    assert "hub_id" not in store.present(item, {})


def test_today_keeps_each_card_together_in_any_order(hub):
    """目的: 今週の流れの 1 枚（見出し・件数・札・開く記事）が、並べ替え・壊れた札・欠け・同じ記事 id の重なりがあっても、同じ話題のものだけで 1 組のまま出ること。
    根拠: 利用者 2026-12-02「見出しと内容が異なるバグ」（原因は Noesis が鎖でつながった巨大なイベントを 1 話題にしていたこと。こちらの変換は組をずらさないことを固定する）。"""
    def card(key, head, aid, n, thing):
        return {"key": key, "headline": head, "summary": "", "n_sources": n, "n_articles": n + 1, "event_id": aid, "article_ids": aid if isinstance(aid, list) else [aid],
                "things": [{"id": thing, "name": f"物{thing}", "type": "tech"}] if thing else []}
    cards = [card("k3", "三番目", 303, 3, 33), "壊れた札", card("k1", "一番目", [301, 399], 1, 0), {"key": "k9", "headline": "", "title": "題だけ", "article_ids": [], "n_sources": 2},
             card("k2", "二番目", [301, 302], 2, 22)]
    hub(**{"/station": {"week": "w", "fields": [{"id": "f", "name": "分野", "flow": "流れ", "cards": cards}]}})
    got = {c["key"]: c for c in nv.today()["fields"][0]["cards"]}
    assert list(got) == ["k3", "k1", "k9", "k2"]      # 順序は Noesis のまま・壊れた札だけ落とす
    assert (got["k3"]["headline"], got["k3"]["n_sources"], got["k3"]["article_id"], [t["id"] for t in got["k3"]["things"]]) == ("三番目", 3, 303, [33])
    assert (got["k1"]["headline"], got["k1"]["n_sources"], got["k1"]["article_id"], got["k1"]["things"]) == ("一番目", 1, 301, [])
    assert (got["k9"]["headline"], got["k9"]["article_id"]) == ("題だけ", None)      # 開く記事が無い札は、別の札の記事を借りない
    assert (got["k2"]["headline"], got["k2"]["article_id"], [t["id"] for t in got["k2"]["things"]]) == ("二番目", 301, [22])      # 同じ記事 id が 2 札に入っても、各札は自分の組のまま
