"""試験が起こして、試験の後も残ったプロセスの検出と片付け。

2026-12-03: 試験（pytest・duo）が起こした `noesis.cli run` が終わらずに残り、約 2.6GB の RAM を持ち続けていた。
診断（selftest）に数と RAM を出し、サーバーモードの画面から片付けられる。

対象は次の 3 つを全部満たすものだけ（片付けでも同じ関数を通る）:
 1. 自分の利用者のプロセス
 2. 実行ファイルが作業場（ControlDeck の置き場の隣の `wt-*`）の中にある（本番の Noesis-linux・本番の置き場は対象外）
 3. 起動から 1 時間より古い（動いている試験を巻き込まない）
表（PATTERNS）に載せた argv だけを数える。足すときはここに 1 行。
"""
from __future__ import annotations

import os
import signal
import time
from pathlib import Path

AGE_SECONDS = 3600
# (名前, argv に連続して含まれる語)。python -m <module> の形だけを拾う。
PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("noesis.cli run", ("-m", "noesis.cli", "run")),
    ("pytest", ("-m", "pytest")),
)
_PROC = Path("/proc")
_CLK = os.sysconf("SC_CLK_TCK")


def work_roots() -> list[Path]:
    """作業場の置き場（ControlDeck の置き場の隣の wt-*）。本番の置き場は含めない。"""
    repo = Path(__file__).resolve().parents[3]
    try:
        return sorted(p.resolve() for p in repo.parent.glob("wt-*") if p.is_dir())
    except OSError:
        return []


def _boot_time() -> float:
    try:
        for line in (_PROC / "stat").read_text().splitlines():
            if line.startswith("btime "):
                return float(line.split()[1])
    except (OSError, ValueError):
        pass
    return time.time()


def _read(pid: int) -> dict | None:
    base = _PROC / str(pid)
    try:
        argv = [a for a in (base / "cmdline").read_bytes().decode("utf-8", "replace").split("\0") if a]
        stat = (base / "stat").read_text()
        started = float(stat.rsplit(")", 1)[1].split()[19]) / _CLK + _boot_time()
        if base.stat().st_uid != os.getuid():
            return None
        rss = 0
        for line in (base / "status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                rss = int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return {"pid": pid, "argv": argv, "started": started, "rss": rss}


def _match(argv: list[str]) -> str | None:
    for name, words in PATTERNS:
        for i in range(len(argv) - len(words) + 1):
            if tuple(argv[i:i + len(words)]) == words:
                return name
    return None


def _in_roots(argv: list[str], roots: list[Path]) -> str | None:
    """argv[0]（python の実行ファイル）が作業場の中にあるときの、その作業場の名前。"""
    if not argv:
        return None
    exe = Path(argv[0])
    if not exe.is_absolute():
        return None
    try:
        path = Path(os.path.abspath(exe))      # symlink を辿らない（.venv は共有の venv への symlink のため）
    except OSError:
        return None
    for root in roots:
        if root == path or root in path.parents:
            return root.name
    return None


def scan(now: float | None = None, roots: list[Path] | None = None, age: float = AGE_SECONDS) -> list[dict]:
    now = time.time() if now is None else now
    roots = work_roots() if roots is None else roots
    found = []
    try:
        pids = [int(p.name) for p in _PROC.iterdir() if p.name.isdigit()]
    except OSError:
        return []
    for pid in pids:
        if pid == os.getpid():
            continue
        row = _read(pid)
        if row is None:
            continue
        kind = _match(row["argv"])
        place = _in_roots(row["argv"], roots) if kind else None
        if not kind or not place or now - row["started"] < age:
            continue
        found.append({"pid": pid, "kind": kind, "workspace": place, "age_seconds": int(now - row["started"]),
                      "rss_mb": round(row["rss"] / 2**20), "started": row["started"]})
    return sorted(found, key=lambda r: -r["rss_mb"])


def summary() -> dict:
    rows = scan()
    return {"count": len(rows), "rss_mb": sum(r["rss_mb"] for r in rows), "items": rows[:50],
            "age_minutes": AGE_SECONDS // 60}


def cleanup(grace: float = 3.0) -> dict:
    """検出したものだけを終わらせる。pid の使い回しを避けるため、送る直前に同じ条件で読み直す。"""
    targets = {r["pid"]: r for r in scan()}
    killed, remaining = [], []
    for pid, row in targets.items():
        again = _read(pid)
        if again is None or again["started"] != row["started"] or _match(again["argv"]) is None:
            continue
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            continue
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline and any(_alive(p, targets[p]) for p in targets):
        time.sleep(0.2)
    for pid, row in targets.items():
        if _alive(pid, row):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    time.sleep(0.3)
    for pid, row in targets.items():
        (remaining if _alive(pid, row) else killed).append(pid)
    return {"killed": len(killed), "remaining": len(remaining), "rss_mb": sum(targets[p]["rss_mb"] for p in killed)}


def _alive(pid: int, row: dict) -> bool:
    now = _read(pid)
    return now is not None and now["started"] == row["started"] and not _zombie(pid)


def _zombie(pid: int) -> bool:
    try:
        return (_PROC / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except (OSError, IndexError):
        return True
