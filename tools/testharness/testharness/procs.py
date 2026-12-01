"""プロセスの基本の読み取り（/proc。Linux）。"""
from __future__ import annotations

import ctypes
import os
import secrets
import signal
import sys
import time
from pathlib import Path


def proc_starttime(pid: int) -> int | None:
    """/proc/<pid>/stat の starttime（pid の使い回しの見分けに使う）。居なければ None。"""
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        return int(raw.rsplit(")", 1)[1].split()[19])
    except (OSError, IndexError, ValueError):
        return None


def is_zombie(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace").rsplit(")", 1)[1].split()[0] == "Z"
    except (OSError, IndexError):
        return False


def pid_alive(pid: int, starttime: int | None = None) -> bool:
    """動いているか（終わって回収待ちの zombie は「居ない」とみなす。pid の使い回しは starttime で見分ける）。"""
    now = proc_starttime(pid)
    if now is None or is_zombie(pid):
        return False
    return starttime is None or now == starttime


def cmdline_of(pid: int, limit: int = 160) -> str:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\0", b" ").decode("utf-8", "replace").strip()[:limit]


def comm_of(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def new_run_id() -> str:
    return time.strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(2)


def set_pdeathsig(sig: int = signal.SIGTERM) -> bool:
    """親（を起こした thread）が死んだら sig を受ける（prctl PR_SET_PDEATHSIG）。ハーネスが SIGKILL されても主のプロセスを道連れにする。"""
    if not sys.platform.startswith("linux"):
        return False
    parent = os.getppid()
    try:
        if ctypes.CDLL(None, use_errno=True).prctl(1, int(sig), 0, 0, 0) != 0:
            return False
    except (OSError, AttributeError):
        return False
    if os.getppid() != parent:
        os.kill(os.getpid(), sig)
    return True
