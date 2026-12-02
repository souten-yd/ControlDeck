"""目的: 複数の Noesis（正本・写し・別の組）へ同時につないで使い分ける（app/news/hub_link.py の一覧・hub_route.py の規則）の試験。
根拠: 2026-12-01 利用者「複数の Noesis サーバー接続できるようにする」。評価（2026-12-01-検索の経路の選び方と評価の環境）の結論: 読むのは手元の写しを既定・遅れたら正本・遅いときだけヘッジ。
守ること: 読む→写し／書く・同期→正本／写しが遅れている・落ちた→正本／正本が落ちて写しが昇格（世代が上がる）→新しい正本へ書く／ヘッジは読むだけ／別の組は読むだけで書かない／
旧い 1 件の hub.json は一覧の 1 件に読み替え（ファイルは書き換えない・1 件のあいだは旧い形で保存）。外へは出ない（127.0.0.1 の偽物の Noesis だけ）。
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.knowledge import noesis_tools as nt
from app.news import hub_link, hub_route
from app.security.crypto import encrypt_text


class Fake:
    """偽物の Noesis（health・replication/status・読む API・書く API）。呼ばれた (method, path) を記録する。"""

    def __init__(self, role="primary", epoch=1, cluster="c1", latest=100, delay=0.0, platform="linux", marker="x"):
        self.role, self.epoch, self.cluster, self.latest, self.delay, self.platform, self.marker = role, epoch, cluster, latest, delay, platform, marker
        self.own_latest: int | None = None      # 写しの手元の記録の番号（正本とは別の数え方）。None なら latest と同じ
        self.applied = True                     # 写しが applied_seq を返すか（Noesis 0.2.13〜）
        self.calls: list[tuple[str, str]] = []
        self.down = False      # True のあいだは応答せず接続を切る（落ちた）
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _reply(self, body, code=200):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self, method):
                if outer.down:
                    self.close_connection = True
                    self.connection.close()
                    return
                n = int(self.headers.get("Content-Length") or 0)
                if n:
                    self.rfile.read(n)
                path = self.path.split("?")[0].removeprefix("/api/v1")
                outer.calls.append((method, path))
                if path == "/health":
                    return self._reply({"status": "ok", "version": "0.2.7", "platform": outer.platform})
                if path == "/replication/status":
                    return self._reply({"role": outer.role, "epoch": outer.epoch, "cluster_id": outer.cluster, "latest": outer.own_latest if outer.own_latest is not None else outer.latest, **({"applied_seq": outer.latest} if outer.role == "replica" and outer.applied else {})})
                time.sleep(outer.delay)
                if path == "/retrieve/seeds":
                    return self._reply({"items": [{"kind": "document", "id": 1, "article_id": 11, "title": f"記事 {outer.marker}", "source": "s", "published_at": "2026-12-01T00:00:00Z", "score": 1.0}]})
                self._reply({"marker": outer.marker})

            def do_GET(self):  # noqa: N802
                self._handle("GET")

            def do_POST(self):  # noqa: N802
                self._handle("POST")

            def log_message(self, *a):  # noqa: D401
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def link_state(fake: Fake, name: str) -> dict:
    s = hub_link._empty()  # noqa: SLF001
    s.update(url=fake.url, name=name, token_enc=encrypt_text("tok"), verified=True, id=hub_link.link_id_of(fake.url))
    return s


@pytest.fixture()
def world():
    hub_link.close_clients()
    hub_route.reset()
    made: list[Fake] = []

    def make(**kw):
        f = Fake(**kw)
        made.append(f)
        return f

    yield make
    for f in made:
        try:
            f.stop()
        except Exception:  # noqa: BLE001
            pass
    hub_link.close_clients()
    hub_route.reset()


def install(*pairs):
    hub_link._save_all([link_state(f, n) for f, n in pairs])  # noqa: SLF001
    hub_route.refresh(force=True)


def id_of(fake):
    return hub_link.link_id_of(fake.url)


def test_legacy_flat_hub_json_reads_as_one_link_without_rewriting(world):
    f = world()
    flat = link_state(f, "旧")
    flat.pop("id")
    hub_link._write(flat)  # noqa: SLF001
    before = hub_link._path().read_text(encoding="utf-8")  # noqa: SLF001
    links = hub_link.load_links()
    assert len(links) == 1 and links[0]["id"] == hub_link.link_id_of(f.url) and hub_link.load()["url"] == f.url and hub_link.ready()
    assert hub_link._path().read_text(encoding="utf-8") == before      # noqa: SLF001  読み替えるだけで書き換えない
    assert hub_route.read("GET", "/ping")["marker"] == "x"             # 1 台は従来どおり 1 本


def test_one_link_keeps_flat_file_and_two_links_use_list(world):
    a, b = world(), world(cluster="c9")
    install((a, "A"))
    raw = json.loads(hub_link._path().read_text(encoding="utf-8"))  # noqa: SLF001
    assert "links" not in raw and raw["url"] == a.url
    install((a, "A"), (b, "B"))
    raw = json.loads(hub_link._path().read_text(encoding="utf-8"))  # noqa: SLF001
    assert [x["url"] for x in raw["links"]] == [a.url, b.url]
    assert "tok" not in json.dumps(hub_link.links_view())


def test_read_goes_to_local_replica_write_goes_to_primary(world):
    prim, repl = world(role="primary", epoch=1, latest=100, marker="P"), world(role="replica", epoch=1, latest=98, marker="R")
    install((prim, "QNAP"), (repl, "PC"))
    snap = hub_route.snapshot()
    assert snap["write_to"] == id_of(prim) and snap["read_first"] == id_of(repl)
    assert hub_route.read("GET", "/items/1")["marker"] == "R"
    assert hub_link.call("POST", "/jobs/claim", json_body={})["marker"] == "P"        # 書く・仕事を借りる→正本
    assert hub_link.call("GET", "/changes")["marker"] == "P"                           # 差分の同期→正本
    assert not [c for c in repl.calls if c[1] in ("/jobs/claim", "/changes")]


def test_lagging_or_down_replica_falls_back_to_primary(world):
    prim, repl = world(role="primary", latest=100000, marker="P"), world(role="replica", latest=10, marker="R")
    install((prim, "QNAP"), (repl, "PC"))
    assert hub_route.snapshot()["read_reason"] == "replica_lagging" and hub_route.read("GET", "/items/1")["marker"] == "P"
    repl.latest = 99999
    hub_route.refresh(force=True)
    assert hub_route.read("GET", "/items/1")["marker"] == "R"
    repl.down = True                                                                     # 写しが落ちた → 次の候補（正本）へ
    assert hub_route.read("GET", "/items/1")["marker"] == "P"
    hub_route.refresh(force=True)
    assert hub_route.snapshot()["read_first"] == id_of(prim)


def test_promotion_moves_writes_to_new_primary(world):
    old, new = world(role="primary", epoch=1, marker="OLD"), world(role="replica", epoch=1, marker="NEW")
    install((old, "QNAP"), (new, "PC"))
    assert hub_link.call("POST", "/jobs/claim", json_body={})["marker"] == "OLD"
    old.down = True
    new.role, new.epoch = "primary", 2                                                   # 写しが昇格（世代 +1）
    hub_route.refresh(force=True)
    assert hub_route.snapshot()["write_to"] == id_of(new)
    assert hub_link.call("POST", "/jobs/claim", json_body={})["marker"] == "NEW"
    assert hub_link.load()["url"] == new.url


def test_hedge_only_when_slow_and_only_for_reads(world):
    prim, repl = world(role="primary", latest=100, marker="P"), world(role="replica", latest=100, marker="R", delay=1.2)
    install((prim, "QNAP"), (repl, "PC"))
    t = time.monotonic()
    out = hub_route.read("GET", "/items/1")                                              # 写しが遅い → 待ちを過ぎて正本へも → 先に返った正本
    assert out["marker"] == "P" and time.monotonic() - t < 1.1
    assert hub_route.snapshot()["counters"]["hedges"] == 1
    quick = world(role="replica", latest=100, marker="Q")
    install((prim, "QNAP"), (quick, "PC"))
    hub_route.read("GET", "/items/1")
    assert hub_route.snapshot()["counters"]["hedges"] == 1                               # 速いときは投げない
    before = len(prim.calls)
    hub_link.call("POST", "/jobs/claim", json_body={})                                   # 書く要求にヘッジは無い
    assert len(prim.calls) == before + 1


def test_slow_streak_makes_primary_default(world):
    prim, repl = world(role="primary", latest=100, marker="P"), world(role="replica", latest=100, marker="R", delay=0.05)
    install((prim, "QNAP"), (repl, "PC"))
    for _ in range(hub_route.SLOW_STREAK):
        hub_route._observe(id_of(repl), "GET", "/items/1", 5000.0, 200)  # noqa: SLF001
    assert hub_route.snapshot()["read_first"] == id_of(prim) and hub_route.snapshot()["read_reason"] == "replica_slow"


def test_other_cluster_is_read_only_source(world):
    main, other = world(cluster="c1", marker="MAIN"), world(cluster="c2", marker="OTHER")
    install((main, "QNAP"), (other, "別"))
    assert hub_route.snapshot()["write_to"] == id_of(main)
    assert hub_link.call("POST", "/jobs/claim", json_body={})["marker"] == "MAIN"
    assert not [c for c in other.calls if c[1] == "/jobs/claim"]
    out = nt.search("x")
    assert "MAIN" in out["text"] and "OTHER" in out["text"] and f"{id_of(other)}:d1" in out["text"]
    got = nt.read(f"{id_of(other)}:d1")
    assert "is_error" in got or got.get("ref", "").startswith(id_of(other))               # 別の組へ読みに行く（偽物は記事の形でないので誤りでもよい）
    assert [c for c in other.calls if c[0] == "GET" and c[1].startswith("/items/")] and not [c for c in main.calls if c[1].startswith("/items/")]


def test_pair_adds_second_link_and_disconnect_one(world, monkeypatch):
    a, b = world(), world(cluster="c2")
    install((a, "A"))
    keep = hub_link.load_links()[0]
    monkeypatch.setattr(hub_link, "call", lambda *x, **k: {"token": "t", "public_key": "AAAA" * 11})   # 形が違う→失敗
    with pytest.raises(hub_link.HubError):
        hub_link.pair(b.url, "123456")
    assert [s["url"] for s in hub_link.load_links()] == [keep["url"]]
    hub_link._save_all([keep, link_state(b, "B")])  # noqa: SLF001
    hub_link.disconnect(id_of(b))
    assert [s["url"] for s in hub_link.load_links()] == [keep["url"]]
    hub_link.disconnect()
    assert hub_link.load_links() == [] and not hub_link.linked()


def test_status_unreadable_keeps_legacy_behaviour(world):
    f = world(role="primary")
    f.role = ""                                                                          # 役割が読めない（鍵の区分で 403 など）相当: 役割なしの 2 台でも書く先は最初の 1 台
    g = world(marker="G", cluster="")
    install((f, "A"), (g, "B"))
    assert hub_link.load()["url"] == f.url


def test_diagnose_and_load_metrics(world):
    prim, repl = world(role="primary", latest=100), world(role="replica", latest=100)
    install((prim, "QNAP"), (repl, "PC"))
    hub_route.read("GET", "/items/1")
    counts, ms = hub_route.drain_load_metrics()
    assert counts.get("noesis.reads", 0) >= 1 and any(n.startswith("noesis.read_ms.") for n, _ in ms)
    ok, text = hub_route.diagnose()
    assert ok is True and "ヘッジ" in text


def test_replica_lag_uses_applied_seq_not_its_own_latest(world):
    """2026-12-02 本番: 写しの latest（手元の記録の番号 1,484,013）と正本の latest（3,547,869）を引き算して、
    実際には無い 2,063,856 件の遅れを出し、読みを正本へ回していた。遅れは「正本の latest − 写しの applied_seq」で測る。"""
    prim, repl = world(role="primary", latest=3547869, marker="P"), world(role="replica", latest=3547860, marker="R")
    repl.own_latest = 1484013
    install((prim, "QNAP"), (repl, "PC"))
    rows = {r["role"]: r for r in hub_route.snapshot()["links"]}
    assert rows["replica"]["lag"] == 9
    assert hub_route.snapshot()["read_reason"] != "replica_lagging"
    repl.applied = False                       # 古い Noesis（applied_seq なし）: 遅れは分からない。誤って遅れとはしない
    hub_route.refresh(force=True)
    rows = {r["role"]: r for r in hub_route.snapshot()["links"]}
    assert rows["replica"]["lag"] is None and hub_route.snapshot()["read_reason"] != "replica_lagging"
