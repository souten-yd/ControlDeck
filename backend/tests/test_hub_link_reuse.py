"""目的: ハブ（Noesis）への呼び出しが、宛先ごとに HTTP クライアント（接続）を使い回し、しかも出口の検査を毎回の接続で保つことを確かめる。

根拠: 2026-11-30 利用者「ControlDeck が Noesis を呼ぶたびにクライアントを作り直している（1 回約 22 ms。ハブの処理は 5〜6 ms）。N7 の前に直す」。
守ること: 同じ宛先は同じクライアント・接続（keep-alive）／宛先が変われば別／閉じたら作り直し／許可の外の宛先（メタデータ）へは再利用でも出ない／例外のあとも使える／並行の呼び出しで壊れない。
外へは通信しない（127.0.0.1 の一時のサーバーだけ）。
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.news import hub_link


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):  # noqa: N802
        body = json.dumps({"ok": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # noqa: D401
        pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.connections = 0

    def get_request(self):
        conn = super().get_request()
        self.connections += 1
        return conn


@pytest.fixture()
def hub():
    hub_link.close_clients()
    server = _Server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server, f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    hub_link.close_clients()


def test_same_destination_reuses_the_client_and_the_connection(hub):
    server, url = hub
    for _ in range(5):
        assert hub_link.call("GET", "/x", url=url, token="t") == {"ok": True}
    assert server.connections == 1
    assert hub_link._client(url) is hub_link._client(url)


def test_different_destination_gets_another_client(hub):
    _, url = hub
    other = url.replace("127.0.0.1", "localhost")
    assert hub_link._client(url) is not hub_link._client(other)
    assert hub_link._client(url) is not hub_link._client("https://127.0.0.1:%d" % hub_link._origin(url)[2])


def test_closed_client_is_rebuilt_and_close_clients_empties(hub):
    server, url = hub
    first = hub_link._client(url)
    first.close()
    second = hub_link._client(url)
    assert second is not first and not second.is_closed
    assert hub_link.call("GET", "/x", url=url, token="t") == {"ok": True}
    hub_link.close_clients()
    assert not hub_link._clients


def test_clients_are_bounded(hub):
    for port in range(20000, 20000 + hub_link.MAX_CLIENTS + 3):
        hub_link._client(f"http://127.0.0.1:{port}")
    assert len(hub_link._clients) == hub_link.MAX_CLIENTS


def test_egress_check_still_applies_on_a_reused_client(hub):
    """メタデータの宛先は、使い回しのクライアントでも毎回断る（接続のたびの検査）。"""
    _, url = hub
    hub_link.call("GET", "/x", url=url, token="t")
    for _ in range(2):
        with pytest.raises(hub_link.HubError, match="接続しません"):
            hub_link.call("GET", "/x", url="http://169.254.169.254:80", token="t")


def test_client_survives_errors_and_timeout_is_per_request(hub):
    server, url = hub
    with pytest.raises(hub_link.HubError):
        hub_link.call("GET", "/x", url="http://127.0.0.1:9", token="t", timeout=0.2)
    assert hub_link.call("GET", "/x", url=url, token="t", timeout=0.5) == {"ok": True}
    assert hub_link.call("GET", "/x", url=url, token="t") == {"ok": True}
    assert hub_link._client(url).timeout.read == hub_link.READ_TIMEOUT


def test_concurrent_calls_share_the_client(hub):
    _, url = hub
    results, errors = [], []

    def work():
        try:
            for _ in range(10):
                results.append(hub_link.call("GET", "/x", url=url, token="t"))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors and len(results) == 60
    assert len(hub_link._clients) == 1
