"""SteamOS ゲーム用 PC の「ノードの代理」（node-agent/）の試験。この機械で模擬（/proc・/sys の木・模擬の上流）。

目的: ゲーム中を取り違えない（Steam の画面・ダウンロード・Steam の道具は「ゲーム中」ではない）こと、ゲーム中は
  busy（gaming）にして新しい依頼を 503 で断り、走っている依頼を中断して llama-swap を止めること、終わって resume_delay の後に復帰すること、
  鍵の無い要求を断ること、/status・/health の形（ゲートウェイの班と合わせた契約）、モデルの切り替えの保つ時間と待ち、
  ゲーム中は切り替えないこと。
根拠: 利用者 2026-12-03「steamOS を積んだ推論 PC を API 化。ゲーム中を判断して利用をやめたり、中断してほしい」「モデルの切り替え機能は必要」。
  同じ観点の試験は無い（./deck.sh test-catalog で確認済み・node-agent は新規）。実機（ゲーム用 PC）には触れない。
"""
import http.client
import http.server
import json
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "node-agent"))
import gamedetect  # noqa: E402
import nodeagent  # noqa: E402

KEY = "cdn-test-key"


def _proc(root: Path, pid: int, argv: list[str], comm: str = "x", state: str = "S") -> None:
    d = root / str(pid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
    (d / "comm").write_text(comm + "\n")
    (d / "stat").write_text(f"{pid} ({comm}) {state} 1 1 1\n")


def _reaper(root: Path, pid: int, app: str) -> None:
    _proc(root, pid, ["/home/deck/.local/share/Steam/ubuntu12_32/reaper", "SteamLaunch", f"AppId={app}", "--", "x"], "reaper")


class FakeProc:
    def __init__(self):
        self.pid, self.dead, self.returncode = 424242, False, None

    def poll(self):
        return 0 if self.dead else None

    def wait(self, timeout=None):
        return 0

    def terminate(self):
        self.dead = True

    kill = terminate


@pytest.fixture
def env(tmp_path, monkeypatch):
    proc_root, sys_root = tmp_path / "proc", tmp_path / "sys"
    proc_root.mkdir()
    sys_root.mkdir()
    models = tmp_path / "models"
    models.mkdir()
    (models / "a.gguf").write_text("x")
    (models / "b.gguf").write_text("x")
    cfg = nodeagent.deep_merge(nodeagent.DEFAULTS, {
        "listen_host": "127.0.0.1", "listen_port": 0, "tls": "off", "state_dir": str(tmp_path / "state"),
        "models_dir": str(models), "api_key_sha256": nodeagent.hashlib.sha256(KEY.encode()).hexdigest(),
        "resume_delay": 120, "enter_polls": 2, "poll_interval": 0.1,
    })
    clock = [1000.0]
    started: list[FakeProc] = []
    killed: list[int] = []

    def popen(cmd, **kw):
        p = FakeProc()
        started.append(p)
        return p

    monkeypatch.setattr(nodeagent.os, "killpg", lambda pid, sig: [killed.append(pid), [setattr(q, "dead", True) for q in started]])
    sup = nodeagent.Supervisor(cfg, proc_root=str(proc_root), sys_root=str(sys_root), clock=lambda: clock[0], popen=popen,
                               http_get=lambda path, timeout=2.0: (200, b"{}"))
    sup.http_get_post = lambda path: None
    return type("E", (), {"cfg": cfg, "sup": sup, "proc": proc_root, "sys": sys_root, "clock": clock, "started": started, "killed": killed})


def _running(e, loaded=("a",)):
    """llama-swap が起動済み・モデルが読み込み済みの状態にする。"""
    e.sup.tick()
    e.sup.http_get = lambda path, timeout=2.0: (200, json.dumps({"running": [{"model": m, "state": "ready"} for m in loaded]}).encode())
    e.sup.tick()
    assert e.sup.server_state == "running"


# ---------------------------------------------------------------- ゲーム中の判断
def test_reaper_means_gaming_and_steam_ui_does_not(tmp_path):
    root = tmp_path
    _proc(root, 10, ["/usr/lib/steam/steam", "-steamdeck"], "steam")
    _proc(root, 11, ["steamwebhelper", "--type=renderer"], "steamwebhelper")  # ライブラリ画面・ダウンロード
    assert gamedetect.detect_game({}, root) is None
    _reaper(root, 20, "1245620")
    g = gamedetect.detect_game({}, root)
    assert g and g.app_id == "1245620" and g.source == "reaper" and g.pids == (20,)


def test_steam_tools_zombies_and_names(tmp_path):
    _reaper(tmp_path, 1, "1493710")   # Proton Experimental（道具）
    _reaper(tmp_path, 2, "228980")    # 再頒布物
    _proc(tmp_path, 3, ["reaper", "SteamLaunch", "AppId=555"], "reaper", state="Z")
    assert gamedetect.detect_game({}, tmp_path) is None
    assert gamedetect.detect_game({"ignore_app_ids": []}, tmp_path) is None
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "appmanifest_777.acf").write_text('"AppState"\n{\n\t"appid"\t"777"\n\t"name"\t\t"Test Game"\n}\n')
    _reaper(tmp_path, 4, "777")
    g = gamedetect.detect_game({"steam_library_dirs": [str(lib)]}, tmp_path)
    assert g and g.app_id == "777" and g.name == "Test Game"
    assert gamedetect.detect_game({"ignore_app_ids": ["777"]}, tmp_path) is None


def test_extra_patterns_and_fdinfo(tmp_path):
    _proc(tmp_path, 5, ["/usr/bin/heroic-game", "--x"], "heroic-game")
    assert gamedetect.detect_game({"extra_game_patterns": ["heroic-game"]}, tmp_path).source == "extra_pattern"
    p = tmp_path / "9"
    _proc(tmp_path, 9, ["/opt/game"], "game")
    (p / "fdinfo").mkdir()
    (p / "fdinfo" / "7").write_text("drm-driver:\tamdgpu\ndrm-client-id:\t5\ndrm-memory-vram:\t4194304 KiB\n")
    (p / "fdinfo" / "8").write_text("drm-driver:\tamdgpu\ndrm-client-id:\t5\ndrm-memory-vram:\t4194304 KiB\n")  # 複製は 1 回
    _proc(tmp_path, 12, ["/usr/bin/gamescope"], "gamescope")
    (tmp_path / "12" / "fdinfo").mkdir()
    (tmp_path / "12" / "fdinfo" / "1").write_text("drm-driver:\tamdgpu\ndrm-client-id:\t6\ndrm-memory-vram:\t9999999 KiB\n")
    off = gamedetect.detect_game({"fdinfo": {"enabled": False}}, tmp_path)
    on = gamedetect.detect_game({"fdinfo": {"enabled": True, "min_vram_mb": 1024}}, tmp_path)
    assert off is None and on and on.app_id == "gpu:game"   # gamescope（合成）は除く


def test_read_gpu_amd(tmp_path):
    dev = tmp_path / "class" / "drm" / "card0" / "device"
    dev.mkdir(parents=True)
    (dev / "vendor").write_text("0x1002\n")
    (dev / "gpu_busy_percent").write_text("37\n")
    (dev / "mem_info_vram_used").write_text(str(2048 * 1024 * 1024))
    (dev / "mem_info_vram_total").write_text(str(16384 * 1024 * 1024))
    assert gamedetect.read_gpu(tmp_path).as_dict() == {"vendor": "amd", "busy_percent": 37, "vram_used_mb": 2048, "vram_total_mb": 16384}


# ---------------------------------------------------------------- 見張りの状態遷移
def test_gaming_flow_stop_wait_and_resume(env):
    _running(env)
    assert env.sup.busy() == (False, None)
    _reaper(env.proc, 20, "1245620")
    env.sup.tick()
    assert env.sup.busy() == (False, None)          # enter_polls=2: 1 回では判断しない（誤判定の防止）
    env.sup.tick()
    assert env.sup.busy() == (True, "gaming") and env.killed and env.sup.server_state == "stopped"
    st = env.sup.status()
    assert st["busy"] and st["reason"] == "gaming" and st["game"]["app_id"] == "1245620" and st["server"]["loaded"] == []
    # ゲーム終了 → 120 秒は待つ（その間は起こさない）
    for pid in list(env.proc.iterdir()):
        import shutil
        shutil.rmtree(pid)
    n = len(env.started)
    env.clock[0] += 60
    env.sup.tick()
    assert env.sup.busy() == (True, "gaming") and len(env.started) == n
    env.clock[0] += 61
    env.sup.tick()
    assert len(env.started) == n + 1 and env.sup.busy() == (True, "loading")   # 起こし直し。読み込みが済むまで busy
    env.sup.http_get = lambda path, timeout=2.0: (200, b'{"running": []}')
    env.sup.tick()
    assert env.sup.busy() == (False, None)


def test_manual_disable_file_and_api(env):
    _running(env)
    env.sup.set_manual(True)
    assert env.sup.busy() == (True, "manual") and env.sup.server_state == "stopped"
    env.sup.set_manual(False)
    assert env.sup.busy()[1] == "loading"
    (Path(env.cfg["state_dir"]) / "disabled").write_text("1")   # ファイル 1 つでも切り替わる
    env.sup.tick()
    assert env.sup.busy() == (True, "manual")


def test_no_switch_during_gaming(env):
    _running(env, loaded=("a",))
    _reaper(env.proc, 20, "1")
    env.sup.tick(); env.sup.tick()
    assert env.sup.busy()[1] == "gaming" and env.sup.loaded == ()
    env.clock[0] += 500   # 保つ時間を過ぎても、ゲーム中は別のモデルへ替える判断自体が起きない（busy で全部断る）
    assert env.sup.busy()[1] == "gaming"


def test_switch_hold_time(env):
    _running(env, loaded=("a",))
    assert env.sup.loaded == ("a",)
    now = env.clock[0]
    assert env.sup.block_switch("a") is None                       # 読み込み済みはそのまま
    assert env.sup.block_switch(None) is None
    held = env.sup.block_switch("b")
    assert held and held["loaded"] == ["a"] and held["hold_until"] == pytest.approx(env.sup.switched_at + 300)
    assert env.sup.block_switch("b", now + 301) is None            # 保つ時間（既定 5 分）を過ぎれば替えられる
    st = env.sup.status()
    assert st["switch_cost"]["hold_seconds"] == 300 and st["switch_cost"]["hold_until"] is not None
    assert st["server"]["available"] == ["a", "b"] and st["server"]["loaded"] == ["a"]


def test_swap_yaml_lists_all_models(env):
    y = nodeagent.swap_yaml(env.cfg)
    assert '"a":' in y and '"b":' in y and "${PORT}" in y and "ttl: 0" in y


# ---------------------------------------------------------------- HTTP（鍵・形・中継・中断）
class Upstream(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    release = threading.Event()

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"ok":1}')

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            self.wfile.write(b'data: {"t":"first"}\n\n')
            self.wfile.flush()
            Upstream.release.wait(10)   # 生成の途中（ゲームが来るまで続く）
            self.wfile.write(b'data: {"t":"late"}\n\n')
        except OSError:
            pass


@pytest.fixture
def served(env):
    up = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    up.daemon_threads = True
    threading.Thread(target=up.serve_forever, daemon=True).start()
    env.cfg["swap"]["port"] = up.server_address[1]
    env.sup.cfg = env.cfg
    Upstream.release.clear()
    httpd = nodeagent.build_server(env.cfg, env.sup)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    env.port = httpd.server_address[1]
    yield env
    Upstream.release.set()
    httpd.shutdown()
    up.shutdown()


def _req(e, method, path, body=None, key=KEY):
    c = http.client.HTTPConnection("127.0.0.1", e.port, timeout=10)
    h = {"Authorization": f"Bearer {key}"} if key else {}
    c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
    r = c.getresponse()
    return r.status, dict(r.getheaders()), r.read()


def test_requests_without_key_are_refused(served):
    _running(served)
    for key in (None, "wrong"):
        for path in ("/status", "/health", "/v1/models"):
            assert _req(served, "GET", path, key=key)[0] == 401
    assert _req(served, "POST", "/control/disable", key=None)[0] == 401
    assert not served.sup.manual_disabled()


def test_status_and_health_shape(served):
    _running(served, loaded=("a",))
    code, _, body = _req(served, "GET", "/status")
    st = json.loads(body)
    assert code == 200 and st["schema"] == "controldeck-node/1"
    assert set(st) >= {"node", "busy", "reason", "since", "resume_at", "game", "manual_disabled", "gpu", "server", "inflight",
                       "switching", "switch_cost"}
    assert set(st["gpu"]) == {"vendor", "busy_percent", "vram_used_mb", "vram_total_mb"}
    assert set(st["server"]) >= {"state", "loaded", "available", "slots"} and st["busy"] is False
    code, _, body = _req(served, "GET", "/health")
    assert code == 200 and json.loads(body)["busy"] is False
    code, _, body = _req(served, "GET", "/v1/models")
    data = {m["id"]: m for m in json.loads(body)["data"]}
    assert code == 200 and data["a"]["loaded"] is True and data["b"]["loaded"] is False


def test_busy_gaming_refuses_new_requests(served):
    _running(served)
    _reaper(served.proc, 20, "1245620")
    served.sup.tick(); served.sup.tick()
    for path in ("/health", "/v1/models"):
        code, hdr, body = _req(served, "GET", path)
        assert code == 503 and hdr.get("X-Node-Busy") == "gaming"
    code, hdr, body = _req(served, "POST", "/v1/chat/completions", {"model": "a", "messages": []})
    j = json.loads(body)
    assert code == 503 and j["error"]["code"] == "gaming" and j["status"]["game"]["app_id"] == "1245620"
    st = json.loads(_req(served, "GET", "/status")[2])
    assert st["busy"] and st["reason"] == "gaming" and st["resume_at"] is not None


def test_switch_blocked_within_hold_returns_busy_switching(served):
    _running(served, loaded=("a",))
    code, hdr, body = _req(served, "POST", "/v1/chat/completions", {"model": "b", "messages": []})
    assert code == 503 and hdr.get("X-Node-Busy") == "switching" and json.loads(body)["error"]["code"] == "busy_switching"
    served.clock[0] += 301
    Upstream.release.set()
    code, _, body = _req(served, "POST", "/v1/chat/completions", {"model": "b", "messages": []})
    assert code == 200   # 保つ時間の後は切り替えを通す（llama-swap が読み込み直す）


def test_running_stream_is_aborted_when_game_starts(served):
    _running(served)
    c = http.client.HTTPConnection("127.0.0.1", served.port, timeout=10)
    c.request("POST", "/v1/chat/completions", body=json.dumps({"model": "a", "stream": True}), headers={"Authorization": f"Bearer {KEY}"})
    r = c.getresponse()
    assert r.status == 200 and b"first" in r.read1(100)
    assert served.sup.inflight.count() == 1
    _reaper(served.proc, 20, "1245620")
    t0 = time.time()
    served.sup.tick(); served.sup.tick()                    # ゲーム検出 → 中断 → 止める
    rest = r.read()                                         # 閉じられる（10 秒の上流の待ちを待たない）
    assert time.time() - t0 < 5
    assert b"node_busy" in rest and b"gaming" in rest and b"late" not in rest
    assert served.sup.server_state == "stopped" and served.killed
    for _ in range(50):
        if served.sup.inflight.count() == 0:
            break
        time.sleep(0.05)
    assert served.sup.inflight.count() == 0


# ---------------------------------------------------------------- 設定
def test_plain_http_only_on_loopback_or_tunnel():
    base = nodeagent.deep_merge(nodeagent.DEFAULTS, {"api_key_sha256": "x", "tls": "off", "listen_host": "0.0.0.0"})
    assert any("TLS" in p for p in nodeagent.validate_config(base))
    assert not any("TLS" in p for p in nodeagent.validate_config({**base, "trusted_tunnel": True}))
    assert not any("TLS" in p for p in nodeagent.validate_config({**base, "listen_host": "127.0.0.1"}))
    assert any("鍵" in p for p in nodeagent.validate_config({**base, "api_key_sha256": ""}))
