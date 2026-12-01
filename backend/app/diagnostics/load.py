"""負荷の記録: 既存の MetricsCollector の 2 秒ごとの標本に、/proc の指標を足して 1 分ごとに集計して残す。

新しい集め係は作らない。collector が `sample(snapshot)` を呼び（同じ thread）、1 分ごとに `flush()` を呼ぶ。
指標は平らな名前 `cpu.percent`・`psi.io_some`・`disk.nvme0n1.busy_pct`・`grp.llm.rss_gb` など。
取れない環境の指標は出さない（None を溜めない）。項目ごとに間隔を変える（/proc/<pid> の走査は 10 秒、
マウントの空きは 30 秒）。計測自体の CPU 時間と書き込みも指標（self.*）として残す。
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque

from app.diagnostics import loadstore, procstats

logger = logging.getLogger("control_deck.diagnostics")

PROC_INTERVAL = 10.0
MOUNT_INTERVAL = 30.0
PRUNE_INTERVAL = 3600.0
MOUNTS = ["/", "/data1tb", "/data2tb", "/data"]
TOP_SERVICES = 8


class LoadRecorder:
    def __init__(self, proc_root: str = "/proc", mounts: list[str] | None = None) -> None:
        self.proc_root = proc_root
        self.mounts = MOUNTS if mounts is None else mounts
        self._lock = threading.Lock()
        self._acc: dict[str, list[float]] = {}   # 指標 -> [合計, 数, 最大]
        self._events: deque[dict] = deque(maxlen=500)
        self._samples = 0
        self._window_start = time.time()
        self._cpu_used = 0.0                      # 計測自身の thread CPU 秒（この 1 分）
        self._prev_time: float | None = None
        self._prev_cpu = self._prev_vm = self._prev_disk = None
        self._procs = procstats.ProcessSampler(proc_root)
        self._llm_units: set[str] | None = None
        self._last_proc = self._last_mount = 0.0
        self._last_prune = 0.0
        self._counters = {"loop_stall": 0, "slow_request": 0}
        self.enabled = True

    # ---- 溜める ----
    def add(self, name: str, value: float | int | None) -> None:
        if value is None:
            return
        value = float(value)
        row = self._acc.get(name)
        if row is None:
            self._acc[name] = [value, 1, value]
        else:
            row[0] += value
            row[1] += 1
            row[2] = max(row[2], value)

    def mark(self, kind: str, label: str, ts: float | None = None, **detail) -> None:
        """出来事の印（グラフの縦線）。どこからでも呼べる。次の 1 分の書き込みで残る。"""
        with self._lock:
            self._events.append({"ts": ts or time.time(), "kind": kind, "label": label, "detail": detail})

    # ---- 2 秒ごと ----
    def sample(self, snapshot: dict, now: float | None = None) -> None:
        if not self.enabled:
            return
        started = time.thread_time()
        now_wall = now if now is not None else time.time()
        mono = time.monotonic()
        try:
            with self._lock:
                self._sample(snapshot, mono, now_wall)
        except Exception:  # noqa: BLE001 - 計測の不調で収集を止めない
            logger.debug("負荷の標本に失敗", exc_info=True)
        with self._lock:
            self._cpu_used += time.thread_time() - started

    def _sample(self, snap: dict, mono: float, wall: float) -> None:
        dt = mono - self._prev_time if self._prev_time is not None else 0.0
        self._prev_time = mono
        add = self.add
        cpu = snap.get("cpu") or {}
        add("cpu.percent", cpu.get("percent"))
        per = cpu.get("per_cpu") or []
        add("cpu.core_max", max(per) if per else None)
        load = cpu.get("load") or []
        for i, key in enumerate(("load1", "load5", "load15")):
            add(f"cpu.{key}", load[i] if i < len(load) else None)
        add("cpu.freq_mhz", cpu.get("freq_mhz"))
        add("cpu.temp_c", cpu.get("temperature_c"))
        times = procstats.read_cpu_times(self.proc_root)
        delta = procstats.cpu_delta(self._prev_cpu, times)
        self._prev_cpu = times
        if delta:
            add("cpu.iowait", delta["iowait"])
        psi = procstats.read_pressure(self.proc_root)
        for key, value in (psi or {}).items():
            add(f"psi.{key}", value)
        mem = snap.get("memory") or {}
        gib = 2**30
        add("mem.used_pct", mem.get("percent"))
        add("mem.used_gb", (mem["used"] / gib) if mem.get("used") is not None else None)
        add("mem.available_gb", (mem["available"] / gib) if mem.get("available") is not None else None)
        add("mem.swap_used_gb", (mem["swap_used"] / gib) if mem.get("swap_used") is not None else None)
        vm = procstats.read_vmstat(self.proc_root)
        rates = procstats.vmstat_rates(self._prev_vm, vm, dt)
        self._prev_vm = vm
        for key, value in (rates or {}).items():
            add(f"mem.{key}", value)
        io = snap.get("io") or {}
        add("disk.total.rd_bps", io.get("disk_read_bps"))
        add("disk.total.wr_bps", io.get("disk_write_bps"))
        add("net.rx_bps", io.get("net_rx_bps"))
        add("net.tx_bps", io.get("net_tx_bps"))
        disk = procstats.read_diskstats(self.proc_root)
        for dev, row in procstats.disk_rates(self._prev_disk, disk, dt).items():
            for key, value in row.items():
                add(f"disk.{dev}.{key}", value)
        self._prev_disk = disk
        if mono - self._last_mount >= MOUNT_INTERVAL:
            self._last_mount = mono
            for name, row in procstats.mount_free(self.mounts).items():
                add(f"disk.mount.{name}.free_gb", row["free_gb"])
                add(f"disk.mount.{name}.used_pct", row["used_pct"])
        gpu = snap.get("gpu") or {}
        add("gpu.util", gpu.get("utilization_percent"))
        used, total = gpu.get("vram_used_bytes"), gpu.get("vram_total_bytes")
        add("gpu.vram_used_gb", used / gib if used is not None else None)
        add("gpu.vram_pct", used / total * 100 if used is not None and total else None)
        add("gpu.temp_c", gpu.get("temperature_c"))
        add("gpu.hotspot_c", gpu.get("hotspot_c"))
        add("gpu.power_w", gpu.get("power_watts"))
        add("gpu.clock_mhz", gpu.get("clock_mhz"))
        self._sample_app()
        if mono - self._last_proc >= PROC_INTERVAL:
            self._last_proc = mono
            self._sample_procs(wall, mono)

    def _sample_app(self) -> None:
        from app.diagnostics import recorder

        if recorder._loop_thread_id is not None:
            self.add("app.loop_lag_ms", max(0.0, time.monotonic() - recorder._loop_tick - 0.25) * 1000)
        try:
            from app.models_mgmt import live_stats

            busy, tps = live_stats.activity()
            self.add("app.llm_busy", busy)
            if busy and tps:
                self.add("app.llm_tps", tps)   # 生成中だけ（止まっている間で薄めない）
        except Exception:  # noqa: BLE001
            pass

    def _sample_procs(self, wall: float, mono: float) -> None:
        result = self._procs.sample(mono)
        if not result:
            return
        for group, row in result["groups"].items():
            self.add(f"grp.{group}.cpu", row["cpu"])
            self.add(f"grp.{group}.rss_gb", row["rss"] / 2**30)
            self.add(f"grp.{group}.rd_bps", row["rd_bps"])
            self.add(f"grp.{group}.wr_bps", row["wr_bps"])
        # サービスごとは、負荷の大きいものだけ（1 分の終わりに上位を選ぶので、ここでは全部溜める）
        for key, row in result["services"].items():
            if row["cpu"] < 0.5 and row["rss"] < 256 * 2**20 and row["wr_bps"] < 64 * 1024:
                continue
            self.add(f"svc.{key}.cpu", row["cpu"])
            self.add(f"svc.{key}.rss_gb", row["rss"] / 2**30)
            self.add(f"svc.{key}.rd_bps", row["rd_bps"])
            self.add(f"svc.{key}.wr_bps", row["wr_bps"])
        units = result["llm_units"]
        if self._llm_units is not None:
            for unit in sorted(units - self._llm_units):
                self._events.append({"ts": wall, "kind": "model_start", "label": unit, "detail": {}})
            for unit in sorted(self._llm_units - units):
                self._events.append({"ts": wall, "kind": "model_stop", "label": unit, "detail": {}})
        self._llm_units = units

    # ---- 1 分ごと ----
    def _take(self, now: float) -> tuple[int, dict, list[dict]]:
        with self._lock:
            from app.diagnostics import recorder

            elapsed = max(1.0, now - self._window_start)
            for kind, attr in (("loop_stall", "app.loop_stalls"), ("slow_request", "app.slow_requests")):
                current = recorder.counters.get(kind, 0)
                self.add(attr, current - self._counters[kind])
                self._counters[kind] = current
            # ホームの要約の区画ごとの計数（計算の回数・所要時間・使い回した回数。app/home/summary.py）
            from app.home import summary as home_summary

            counts, millis = home_summary.drain_load_metrics()
            for name, value in counts.items():
                self.add(name, value)
            for name, value in millis:
                self.add(name, value)
            from app.news import hub_route      # Noesis への経路ごとの時間・読み・書き・ヘッジの回数

            counts, millis = hub_route.drain_load_metrics()
            for name, value in counts.items():
                self.add(name, value)
            for name, value in millis:
                self.add(name, value)
            from app.models_mgmt import llm_trace   # LLM の使われ方（呼び出し元ごと）・鎖の段ごとの時間・アイドル解放の影

            for name, value in llm_trace.drain_load_metrics().items():
                self.add(name, value)
            self.add("self.cpu_pct", self._cpu_used / elapsed * 100)
            acc, self._acc = self._acc, {}
            events = list(self._events)
            self._events.clear()
            samples = max((int(row[1]) for row in acc.values()), default=0)
            self._cpu_used = 0.0
            self._window_start = now
        data = {name: [row[0] / row[1], row[2]] for name, row in acc.items() if not name.startswith("svc.")}
        data = {k: [round(v[0], 3), round(v[1], 3)] for k, v in data.items()}
        by_service: dict[str, dict[str, list[float]]] = {}
        for name, row in acc.items():
            if name.startswith("svc."):
                _, key, metric = name.split(".", 2)
                by_service.setdefault(key, {})[metric] = [round(row[0] / row[1], 3), round(row[2], 3)]
        chosen = set(sorted(by_service, key=lambda k: by_service[k].get("cpu", [0])[0], reverse=True)[:TOP_SERVICES])
        chosen |= set(sorted(by_service, key=lambda k: by_service[k].get("rss_gb", [0])[0], reverse=True)[:TOP_SERVICES])
        for key in chosen:
            for metric, pair in by_service[key].items():
                data[f"svc.{key}.{metric}"] = pair
        return samples, data, events

    def flush(self, now: float | None = None) -> int:
        """1 分の集計を書く。書いた概算バイト数。標本が無ければ（出来事だけでも）書く。"""
        if not self.enabled:
            return 0
        now = now if now is not None else time.time()
        started = time.thread_time()
        samples, data, events = self._take(now)
        if not data and not events:
            return 0
        written = 0
        try:
            written = loadstore.write_minute(int(now // 60 * 60), samples, data, events)
            if now - self._last_prune >= PRUNE_INTERVAL:
                self._last_prune = now
                from app.config import get_config

                cfg = get_config().monitoring
                loadstore.prune(cfg.load_minute_retention_days, cfg.load_hour_retention_days, cfg.load_max_mb, now)
        except Exception:  # noqa: BLE001 - 出来事は次の書き込みへ戻す
            with self._lock:
                self._events.extendleft(reversed(events))
            raise
        finally:
            with self._lock:
                self._cpu_used += time.thread_time() - started
                self.add("self.write_kb", written / 1024)
        return written


recorder = LoadRecorder()
mark = recorder.mark
