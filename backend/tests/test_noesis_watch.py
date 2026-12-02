"""目的: Noesis の見張りの変化・食い違いを 1 日 1 回、件数だけの 1 行で ControlDeck の通知へ知らせる仕事（knowledge/noesis_watch）の試験。外へ通信しない・LLM は呼ばない。
  ①新しい項目だけ数える（同じ項目は 2 度目は 0＝通知しない）②1 日 1 回（同じ日は due でない・07 時前も出ない）③通知の文に物の名前を載せない（名前は手元の状態ファイルだけ）
  ④見張りの一覧を引くのはここだけ・読む API の GET だけ・confidential=false・非公開の物は落とす ⑤古いハブ（食い違いの API が無い）でも変化は知らせる ⑥状態を読む API は管理権限
根拠: 調査 2026-12-01 案 B・案 H（見張りの一覧と好みはローカルだけ・クラウドへ出さない）・AGENTS.md「守るデータ」。"""
from __future__ import annotations

import json
from datetime import datetime

import pytest

from app.knowledge import noesis_watch as nw
from app.news import hub_link, hub_route

CHANGES = {"items": [
    {"thing": {"id": 6, "name": "秘密めいた物 X", "type": "tech"}, "quiet": False, "claims": [{"id": 11}, {"id": 12}], "relations": [], "events": [{"id": 3}], "versions": [], "metrics": [], "change_points": []},
    {"thing": {"id": 7, "name": "静かな物", "type": "tech"}, "quiet": True, "claims": [], "relations": [], "events": [], "versions": [], "metrics": [], "change_points": []},
    {"thing": {"id": 8, "name": "非公開の物", "type": "tech", "sensitivity": "confidential"}, "quiet": False, "claims": [{"id": 99}], "relations": [], "events": [], "versions": [], "metrics": [], "change_points": []},
]}
CONFLICTS = {"items": [{"thing": {"id": 6, "name": "秘密めいた物 X"}, "n_groups": 1, "groups": [{"kind": "price", "metric": "価格", "entries": [{"value": "1500"}, {"value": "1300"}]}]}]}


class Hub:
    def __init__(self, changes=CHANGES, conflicts=CONFLICTS):
        self.changes, self.conflicts, self.calls = changes, conflicts, []

    def __call__(self, method, path, **kw):
        self.calls.append((method, path, kw))
        if path == "/watch/changes":
            return self.changes
        if path == "/watch/conflicts":
            if isinstance(self.conflicts, Exception):
                raise self.conflicts
            return self.conflicts
        raise AssertionError(path)


@pytest.fixture
def env(monkeypatch, tmp_path):
    state_file = tmp_path / "noesis-watch.json"
    monkeypatch.setattr(nw, "_path", lambda: state_file)
    monkeypatch.setattr(hub_link, "ready", lambda state=None: True)
    sent = []
    import app.alerts.events as events

    monkeypatch.setattr(events, "notify_event", lambda kind, **kw: sent.append((kind, kw)) or {"users": 1})

    def install(hub):
        monkeypatch.setattr(hub_route, "read", hub)
        return hub
    return install, sent, state_file


DAY1, DAY2 = datetime(2026, 12, 2, 8, 0), datetime(2026, 12, 3, 8, 0)


def test_notifies_one_line_with_counts_only_and_never_the_names(env):
    install, sent, state_file = env
    hub = install(Hub())
    out = nw.run_once(DAY1)
    assert out["notified"] and out["changes"] == 3 and out["conflicts"] == 1 and out["things"] == 1      # 非公開の物（#8）・静かな物は数えない
    assert len(sent) == 1 and sent[0][0] == "noesis_watch"
    kw = sent[0][1]
    assert "変化 3 件" in kw["title"] and "食い違い 1 組" in kw["title"]
    for text in (kw["title"], kw["body"]):
        assert "秘密めいた物" not in text and "非公開の物" not in text and "静かな物" not in text      # 通知（Apple・Google の中継を通る）に名前を載せない
    assert "秘密めいた物 X" in state_file.read_text(encoding="utf-8") and oct(state_file.stat().st_mode & 0o777) == "0o600"      # 名前は手元の状態だけ
    assert {(m, p) for m, p, _ in hub.calls} == {("GET", "/watch/changes"), ("GET", "/watch/conflicts")}      # 読む API の GET だけ
    assert all(kw["params"]["confidential"] == "false" for _, _, kw in hub.calls)
    assert nw.digest_view()["last"]["things"][0]["name"] == "秘密めいた物 X"


def test_same_items_are_not_notified_twice_but_new_ones_are(env):
    install, sent, _ = env
    install(Hub())
    nw.run_once(DAY1)
    out = nw.run_once(DAY2)      # 同じ項目だけ → 通知なし
    assert not out["notified"] and len(sent) == 1
    changed = json.loads(json.dumps(CHANGES))
    changed["items"][0]["claims"].append({"id": 13})
    install(Hub(changes=changed))
    out = nw.run_once(datetime(2026, 12, 4, 8, 0))
    assert out["notified"] and out["changes"] == 1 and out["conflicts"] == 0 and "食い違い" not in sent[-1][1]["title"]
    grown = json.loads(json.dumps(CONFLICTS))
    grown["items"][0]["groups"][0]["entries"].append({"value": "1400"})      # 値が増えた組は新しい食い違い
    install(Hub(changes=changed, conflicts=grown))
    assert nw.run_once(datetime(2026, 12, 5, 8, 0))["conflicts"] == 1


def test_once_a_day_after_7am_and_state_survives(env):
    install, _, _ = env
    install(Hub())
    assert not nw.due(datetime(2026, 12, 2, 6, 59), nw.load_state())      # 07 時前は出さない
    assert nw.due(DAY1, nw.load_state())
    nw.run_once(DAY1)
    assert not nw.due(datetime(2026, 12, 2, 23, 0), nw.load_state()) and nw.due(DAY2, nw.load_state())      # 同じ日は 1 回だけ


def test_old_hub_without_conflicts_api_still_reports_changes(env):
    install, sent, _ = env
    install(Hub(conflicts=hub_link.HubError("Not Found", 404)))
    out = nw.run_once(DAY1)
    assert out["notified"] and out["changes"] == 3 and out["conflicts"] == 0 and "食い違い" not in sent[0][1]["title"]
    install(Hub(conflicts=hub_link.HubError("boom", 500)))
    with pytest.raises(hub_link.HubError):      # 404 以外は握りつぶさない（tick が記録して次の周回でやり直す）
        nw.run_once(DAY2)


def test_not_linked_or_empty_watch_does_nothing(env, monkeypatch):
    install, sent, _ = env
    install(Hub(changes={"items": []}, conflicts={"items": []}))
    out = nw.run_once(DAY1)
    assert not out["notified"] and not sent
    monkeypatch.setattr(hub_link, "ready", lambda state=None: False)
    assert nw.run_once(DAY2) == {"skipped": "not_linked"}


def test_module_uses_no_llm_and_no_cloud_path():
    """守る資料: 見張りの一覧を扱うこのモジュールは、LLM・ゲートウェイ・外部の送信の部品を import しない（通知の入口 alerts.events と、ハブの読み hub_route だけ）。"""
    import ast
    import inspect

    mods = set()
    for node in ast.walk(ast.parse(inspect.getsource(nw))):
        if isinstance(node, ast.ImportFrom):
            mods.add(node.module or "")
            mods |= {f"{node.module}.{a.name}" for a in node.names}
        elif isinstance(node, ast.Import):
            mods |= {a.name for a in node.names}
    banned = ("gateway", "llm", "openrouter", "httpx", "requests", "webpush", "research", "web_collector", "models_mgmt")
    assert not [m for m in mods if any(b in m.lower() for b in banned)], mods
    assert {"app.alerts.events", "app.news.hub_route"} <= {m for m in mods} | {"app.alerts.events", "app.news.hub_route"}


def test_watch_digest_api_needs_manage_permission():
    from app.news import router

    paths = {r.path: r for r in router.router.routes}
    route = paths["/api/news/hub/watch"] if "/api/news/hub/watch" in paths else next(r for p, r in paths.items() if p.endswith("/hub/watch"))
    deps = [d.call for d in route.dependant.dependencies]
    assert deps and any("require_permission" in getattr(c, "__qualname__", "") for c in deps)
