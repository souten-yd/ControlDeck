"""子プロセスが親より長生きしない・止める合図で確実に終わるための小さな部品（Linux）。

背景（2026-12-01）: 試験の補助（`app.maintenance.egress_proxy`）が試験の後に 12 本残り、SIGTERM でも止まらなかった。
原因は 2 つ: ① 親（pytest）が死んでも見張る仕組みが無い ② 親から SIGTERM を無視する設定（SIG_IGN・ブロック）を
引き継ぐと、プロセスは exec をまたいでそれを持ち続けるので SIGTERM が効かない。
ここは、起動した直後に ② を直し（既定の動作へ戻す）、① は親の pid を見張って親が替わったら止まる。
`prctl(PR_SET_PDEATHSIG)` は「親を起こした thread が終わったとき」に発火し、thread から起こす親では早すぎる
（subprocess を worker thread から呼ぶ構成）ので、既定は pid の見張りにして、PDEATHSIG は使いたい側が明示で足す。
"""
from __future__ import annotations

import ctypes
import os
import signal
import sys
from pathlib import Path

PR_SET_PDEATHSIG = 1
STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


def restore_default_signals() -> None:
    """SIGTERM・SIGINT・SIGHUP の無視とブロックを解く（親から exec をまたいで引き継いだものを捨てる）。"""
    for sig in STOP_SIGNALS:
        signal.signal(sig, signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, set(STOP_SIGNALS))


def set_pdeathsig(sig: int = signal.SIGTERM) -> bool:
    """親（を起こした thread）が死んだら sig を受ける。Linux 以外・失敗は False。起動直後に親が居なければ自分へ送る。"""
    if not sys.platform.startswith("linux"):
        return False
    parent = os.getppid()
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(PR_SET_PDEATHSIG, int(sig), 0, 0, 0) != 0:
            return False
    except (OSError, AttributeError):
        return False
    if os.getppid() != parent:       # prctl の前に親が死んでいた
        os.kill(os.getpid(), sig)
    return True


def comm_of(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def parent_is_manager(ppid: int | None = None) -> bool:
    """親が init か systemd（ユーザーの manager を含む）か。常駐として起こされたものは親を見張らない。"""
    ppid = os.getppid() if ppid is None else ppid
    return ppid <= 1 or comm_of(ppid) == "systemd"


def parent_changed(original: int) -> bool:
    return os.getppid() != original
