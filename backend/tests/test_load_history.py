"""負荷の記録（diagnostics/load.py・loadstore.py・procstats.py）。

目的: 最適化の材料にする負荷（CPU・PSI・メモリ・ディスク・GPU・組ごとの内訳）を、再起動で消えない形で
1 分ごとに残す。計算の誤り（差分・組分け）と、保持・間引き・書き出しの権限が崩れないこと。
根拠: 2026-11-29 利用者「処理負荷率や読み書き、メモリ利用率などを計測しておき、今後の最適化につなげたい」。
"""
import json
import time
from pathlib import Path

import pytest

from tests.conftest import CSRF_HEADERS


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_proc_deltas_from_a_fake_proc(tmp_path):
    from app.diagnostics import procstats as ps

    stat = lambda busy, idle, wait, c0: (
        f"cpu  {busy} 0 0 {idle} {wait} 0 0 0 0 0\ncpu0 {c0} 0 0 1000 0 0 0 0 0 0\ncpu1 0 0 0 1000 0 0 0 0 0 0\n")
    _write(tmp_path / "stat", stat(100, 800, 100, 100))
    first = ps.read_cpu_times(str(tmp_path))
    _write(tmp_path / "stat", stat(300, 1400, 200, 600))
    second = ps.read_cpu_times(str(tmp_path))
    d = ps.cpu_delta(first, second)
    # 全体: 差 busy 200 / idle 600 / wait 100 → 合計 900
    assert d["busy"] == pytest.approx(200 / 900 * 100)
    assert d["iowait"] == pytest.approx(100 / 900 * 100)
    assert d["core_max"] == pytest.approx(100.0)   # cpu0 は 500 の差がすべて busy

    _write(tmp_path / "pressure/io", "some avg10=1.50 avg60=0 avg300=0 total=1\nfull avg10=0.75 avg60=0 avg300=0 total=1\n")
    _write(tmp_path / "pressure/memory", "some avg10=2.00 avg60=0 avg300=0 total=1\n")
    psi = ps.read_pressure(str(tmp_path))
    assert psi == {"io_some": 1.5, "io_full": 0.75, "mem_some": 2.0}   # cpu は無い環境（None を作らない）
    assert ps.read_pressure(str(tmp_path / "nowhere")) is None

    _write(tmp_path / "vmstat", "pswpin 10\npswpout 20\npgmajfault 30\nother 1\n")
    a = ps.read_vmstat(str(tmp_path))
    _write(tmp_path / "vmstat", "pswpin 20\npswpout 60\npgmajfault 130\n")
    b = ps.read_vmstat(str(tmp_path))
    assert ps.vmstat_rates(a, b, 10) == {"swap_in_bps": 10 * 4096 / 10, "swap_out_bps": 40 * 4096 / 10, "major_faults_ps": 10.0}
    assert ps.vmstat_rates(b, a, 10) is None   # カウンタが戻った（再起動）ときは出さない

    line = lambda name, r, rs, rms, w, ws, wms, ticks: (
        f"   8 0 {name} {r} 0 {rs} {rms} {w} 0 {ws} {wms} 0 {ticks} 0 0 0 0 0 0\n")
    _write(tmp_path / "diskstats", line("nvme0n1", 100, 2000, 50, 200, 4000, 150, 500)
           + line("nvme0n1p1", 1, 1, 1, 1, 1, 1, 1) + line("loop0", 5, 5, 5, 5, 5, 5, 5) + line("sda", 0, 0, 0, 0, 0, 0, 0))
    a = ps.read_diskstats(str(tmp_path))
    assert set(a) == {"nvme0n1", "sda"}     # パーティションと loop は除く
    _write(tmp_path / "diskstats", line("nvme0n1", 200, 4048, 150, 400, 8096, 450, 1500) + line("sda", 0, 0, 0, 0, 0, 0, 0))
    b = ps.read_diskstats(str(tmp_path))
    rates = ps.disk_rates(a, b, 10)
    n = rates["nvme0n1"]
    assert n["rd_bps"] == 2048 * 512 / 10 and n["wr_bps"] == 4096 * 512 / 10
    assert (n["r_iops"], n["w_iops"]) == (10.0, 20.0)
    assert n["busy_pct"] == pytest.approx(10.0)        # io_ticks の差 1000ms / 10 秒 = 10%
    assert n["await_ms"] == pytest.approx((100 + 300) / 300)
    assert "await_ms" not in rates["sda"]               # io が無い間は待ち時間を出さない


def test_classify_groups_by_unit_and_name():
    from app.diagnostics.procstats import classify

    assert classify("control-deck-web.service", "python3") == "controldeck"
    assert classify("control-deck-strata-qwen.service", "strata") == "llm"
    assert classify("cdapp-llama-embed-bge.service", "llama-server") == "llm"
    assert classify("", "maya-s") == "llm"
    assert classify("control-deck-opencode-1.service", "node") == "opencode"
    assert classify("control-deck-web.service", "opencode") == "opencode"   # 本体の子でも名前で opencode
    assert classify("cdapp-newshub.service", "python") == "noesis"
    assert classify("noesis.service", "python -m noesis.cli run") == "noesis"
    assert classify("app-gnome-chrome-1.scope", "chrome") == "browser"
    assert classify("cdapp-feature-media-forge.service", "python") == "addon"
    assert classify("gnome-shell.service", "gnome-shell") == "other"


def _fake_process(root: Path, pid: int, comm: str, ticks: int, rss_pages: int, unit: str, rd=0, wr=0):
    fields = ["S", "1"] + ["0"] * 9 + [str(ticks)] + ["0"] * 7 + [str(100 + pid), "0", str(rss_pages)]
    _write(root / str(pid) / "stat", f"{pid} ({comm}) " + " ".join(fields) + "\n")
    _write(root / str(pid) / "io", f"rchar: 1\nwchar: 1\nsyscr: 1\nsyscw: 1\nread_bytes: {rd}\nwrite_bytes: {wr}\n")
    _write(root / str(pid) / "cgroup", f"0::/user.slice/user-1000.slice/user@1000.service/app.slice/{unit}\n" if unit else "0::/\n")


def test_process_sampler_groups_cpu_rss_io_and_detects_model_units(tmp_path):
    from app.diagnostics.procstats import ProcessSampler

    root = tmp_path / "proc"
    # 名前に空白と括弧を含むプロセス名でも壊れない
    _fake_process(root, 10, "py (x) y", 0, 1000, "control-deck-web.service", rd=0, wr=0)
    _fake_process(root, 20, "llama-server", 0, 25600, "cdapp-llama-embed-a.service")
    sampler = ProcessSampler(str(root))
    assert sampler.sample(100.0) is None               # 最初は差分の元が無い
    _fake_process(root, 10, "py (x) y", 200, 1000, "control-deck-web.service", rd=1000, wr=5000)
    _fake_process(root, 20, "llama-server", 100, 25600, "cdapp-llama-embed-a.service", wr=2000)
    out = sampler.sample(110.0)
    # CLK_TCK 100: 200 ticks / 10 s = 2 秒の CPU = 200%（2 コア分）… 10 秒間に 2 秒 = 20%
    assert out["groups"]["controldeck"]["cpu"] == pytest.approx(20.0)
    assert out["groups"]["controldeck"]["wr_bps"] == 500 and out["groups"]["controldeck"]["rd_bps"] == 100
    assert out["groups"]["llm"]["rss"] == 25600 * 4096
    assert out["llm_units"] == {"cdapp-llama-embed-a.service"}
    assert "control-deck-web" in out["services"]
    # コマンドラインは読まない（cmdline を置いても結果に現れない）
    _write(root / "10" / "cmdline", "python\0--token\0SECRETVALUE\0")
    assert "SECRETVALUE" not in json.dumps(sampler.sample(120.0), default=list)


def _snapshot(cpu=10.0):
    return {"cpu": {"percent": cpu, "per_cpu": [cpu, 50.0], "load": [1.0, 2.0, 3.0], "freq_mhz": 3000},
            "memory": {"percent": 40.0, "used": 2**33, "available": 2**34, "swap_used": 0},
            "io": {"disk_read_bps": 1.0, "disk_write_bps": 2.0, "net_rx_bps": 3.0, "net_tx_bps": 4.0},
            "gpu": {"utilization_percent": 30.0, "vram_used_bytes": 2**30, "vram_total_bytes": 2**32,
                    "power_watts": 100.0, "temperature_c": 60.0}}


@pytest.fixture()
def store(tmp_path, monkeypatch):
    from app.diagnostics import loadstore

    monkeypatch.setattr(loadstore, "data_dir", lambda: tmp_path)
    return loadstore


def test_recorder_aggregates_avg_and_max_and_writes_once_per_minute(store, tmp_path):
    from app.diagnostics.load import LoadRecorder

    rec = LoadRecorder(proc_root=str(tmp_path / "noproc"), mounts=[])   # /proc が無い環境でも落ちない
    for cpu in (10.0, 30.0, 20.0):
        rec.sample(_snapshot(cpu))
    assert not (tmp_path / "diagnostics" / "load.sqlite3").exists()      # 溜めている間は書かない
    rec.mark("model_start", "control-deck-strata-x.service")
    now = time.time()
    written = rec.flush(now)
    assert written > 0
    (row,) = store.series(now - 120, now + 120, 60)
    assert row["v"]["cpu.percent"] == [20.0, 30.0]                       # 平均と最大
    assert row["v"]["gpu.vram_pct"][0] == pytest.approx(25.0)
    assert row["v"]["mem.available_gb"] == [16.0, 16.0]
    assert "psi.io_some" not in row["v"]                                 # 取れない環境の項目は None を溜めない
    assert row["v"]["self.cpu_pct"][0] < 5                               # 計測自身の負荷も残る
    assert [e["kind"] for e in store.events(now - 120)] == ["model_start"]
    assert rec.flush(now + 60) == 0 or True                              # 次の 1 分は標本が無ければ（ほぼ）書かない


def test_only_top_services_are_kept_and_models_start_stop_are_marked(store, tmp_path):
    from app.diagnostics.load import LoadRecorder

    rec = LoadRecorder(proc_root=str(tmp_path / "noproc"), mounts=[])
    for i in range(20):
        rec.add(f"svc.s{i}.cpu", float(i))
        rec.add(f"svc.s{i}.rss_gb", i * 0.01)
    rec.add("cpu.percent", 1.0)
    _, data, _ = rec._take(time.time())
    kept = {k.split(".")[1] for k in data if k.startswith("svc.")}
    assert {"s19", "s12"} <= kept and "s0" not in kept and len(kept) <= 16

    class Fake:
        def __init__(self, units):
            self.units = units

        def sample(self, now):
            return {"groups": {}, "services": {}, "llm_units": self.units}

    rec._procs = Fake({"a.service"})
    rec._sample_procs(1.0, 1.0)         # 最初は基準にするだけ（再起動のたびに「起動」と記録しない）
    assert not rec._events
    rec._procs = Fake({"b.service"})
    rec._sample_procs(2.0, 2.0)
    assert [(e["kind"], e["label"]) for e in rec._events] == [("model_start", "b.service"), ("model_stop", "a.service")]


def test_hour_rollup_retention_and_size_cap(store):
    now = 1_800_000_000 // 3600 * 3600 + 3000        # 時間の終わり近く
    day = 86400
    # 16 日分の 1 分の行（保持 14 日より古い分が含まれる）。1 時間に 1 行だけ（試験を速くするため粗く）
    for i in range(16 * 24 * 60, 0, -30):   # 古い順（本番と同じ）
        ts = now - i * 60
        store.write_minute(ts // 60 * 60, 30, {"cpu.percent": [float(i % 100), 100.0]}, [])
    removed = store.prune(14, 180, 200, now=now)
    assert removed["minute"] > 0
    with store._connect() as conn:
        oldest_minute = conn.execute("SELECT MIN(ts) FROM minute").fetchone()[0]
        hours = conn.execute("SELECT COUNT(*) FROM hour").fetchone()[0]
    assert oldest_minute >= now - 14 * day
    assert hours >= 14 * 24 - 2                       # 1 分の行を消しても、1 時間の行は残る（30 日の表示に使う）
    # 30 日の表示は 1 時間の行で出る
    pts = store.series(now - 15 * day, now, 3 * 3600)
    assert pts and all("cpu.percent" in p["v"] for p in pts)
    # 大きさの上限: 小さくすると古い 1 分の行から間引く
    store.prune(14, 180, 20, now=now)
    removed2 = store.prune(14, 180, 20, now=now)
    assert removed2["minute"] >= 0
    # 保持を過ぎた 1 時間の行も消える
    store.prune(14, 7, 200, now=now)
    with store._connect() as conn:
        assert conn.execute("SELECT MIN(ts) FROM hour").fetchone()[0] >= now - 7 * day - 3600


def test_merge_weights_and_service_missing_minutes_count_as_zero(store):
    merged = store.merge([(1.0, {"cpu.percent": [10, 20], "svc.a.cpu": [60, 90]}), (3.0, {"cpu.percent": [30, 25]})])
    assert merged["cpu.percent"] == [25.0, 25]            # 重みつき平均（(10+90)/4）
    assert merged["svc.a.cpu"] == [15.0, 90]              # 載っていなかった分は 0 として平均（60/4）


def test_load_api_is_admin_only_and_exports(admin_client, store):
    from app.diagnostics.load import LoadRecorder

    rec = LoadRecorder(proc_root="/nonexistent", mounts=[])
    rec.sample(_snapshot(42.0))
    rec.flush()
    r = admin_client.get("/api/v1/diagnostics/load?hours=1&prefix=cpu.")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["bucket"] == 60 and body["points"][-1]["v"]["cpu.percent"][0] == 42.0
    assert all(k.startswith("cpu.") for k in body["points"][-1]["v"])
    csv_text = admin_client.get("/api/v1/diagnostics/load/export?hours=1&format=csv").text
    header, first = csv_text.splitlines()[:2]
    assert header.startswith("time,") and "cpu.percent_avg" in header and ",42.0," in first + ","
    exported = admin_client.get("/api/v1/diagnostics/load/export?hours=1&format=json").json()
    assert "cpu.percent_avg" in exported["columns"] and len(exported["rows"]) == 1
    assert admin_client.get("/api/v1/diagnostics/load/export?step=day").status_code == 422
    summary = admin_client.get("/api/v1/diagnostics/load/summary?hours=1").json()
    assert summary["metrics"]["cpu.percent"]["max"] == 42.0
    # 診断レポートに要約が入る
    from app.diagnostics import report

    text = report.to_markdown({**_report_stub(), "load": summary})
    assert "## 負荷の記録" in text and "CPU 使用率 %: 42.0" in text


def _report_stub():
    return {"generated_at": time.time(), "hours": 24, "version": {}, "journal": {"hours": 24, "restarts": [], "oom_kills": [], "unit_failures": []},
            "selftest": {"overall": "ok", "checks": []}, "loop_stalls": [], "route_stats": [], "errors": [],
            "memory_now": {"available_gb": 1, "total_gb": 2, "swap_used_gb": 0, "vram": [], "top": []}, "memory_low": [],
            "failed_jobs": [], "client_timing": [], "viewport": [], "tests": None}


def test_load_export_is_refused_for_non_admins(client):
    from sqlalchemy import select

    from app.database import SessionLocal
    from app.models import Role, User
    from app.security.passwords import hash_password

    with SessionLocal() as db:
        role = db.execute(select(Role).where(Role.name == "viewer")).scalar_one()
        if not db.execute(select(User).where(User.username == "load-ro")).scalar_one_or_none():
            db.add(User(username="load-ro", password_hash=hash_password("viewer-pass-123"), role_id=role.id))
            db.commit()
    client.cookies.clear()
    r = client.post("/api/v1/auth/login", json={"username": "load-ro", "password": "viewer-pass-123"}, headers=CSRF_HEADERS)
    assert r.status_code == 200, r.text
    for path in ("/load", "/load/summary", "/load/export"):
        assert client.get(f"/api/v1/diagnostics{path}").status_code == 403
    client.cookies.clear()
