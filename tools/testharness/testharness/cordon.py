"""試験の実行の囲い（設計 2.1）。

試験を systemd の scope（`cdtest-<run_id>.scope`）の中で動かし、終わり方（成功・失敗・時間切れ・Ctrl-C・ハーネスの kill）に
関わらず最後に scope の中を全部止める（SIGTERM → 猶予 → SIGKILL）。止める合図を無視する子・孫・setsid した子も cgroup なら捕まえられる。
`systemd-run --user` が使えない環境では、プロセスグループ（setsid）＋終わりの killpg にする（setsid で抜けたものは捕まえられない）。

根拠: 2026-12-01 pytest が 22.7 時間止まったまま・egress_proxy 12 本・MediaForge の試験の子 10 本が 2 日残った（docs/design-test-harness.md 0 章）。
"""
from __future__ import annotations

import collections
import json
import os
import resource
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from testharness import procs
from testharness.procs import cmdline_of, is_zombie, new_run_id, pid_alive, proc_starttime  # noqa: F401  (他の部品がここから使う)
from testharness.store import Store

STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
GRACE = 10.0            # SIGTERM から SIGKILL までの猶予（秒）
TAIL_LINES = 200


# ------------------------------------------------------------------ 実行中の印（掃除が「まだ動いている実行」を止めないため）

def register_live(store: Store, run_id: str, *, scope: str | None, tmp_root: str | None, pgid: int | None = None) -> Path:
    record = {"run_id": run_id, "pid": os.getpid(), "starttime": proc_starttime(os.getpid()), "scope": scope,
              "tmp_root": tmp_root, "pgid": pgid, "started": time.time()}
    path = store.live / f"{run_id}.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


def update_live(store: Store, run_id: str, **fields) -> None:
    path = store.live / f"{run_id}.json"
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    record.update(fields)
    path.write_text(json.dumps(record), encoding="utf-8")


def unregister_live(store: Store, run_id: str) -> None:
    (store.live / f"{run_id}.json").unlink(missing_ok=True)


def read_live(store: Store) -> tuple[list[dict], list[dict]]:
    """（動いている実行, 持ち主のハーネスが死んだ実行）。"""
    alive: list[dict] = []
    stale: list[dict] = []
    for path in sorted(store.live.glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        (alive if pid_alive(int(record.get("pid", 0)), record.get("starttime")) else stale).append(record)
    return alive, stale


# ------------------------------------------------------------------ ポートの割り当て

def _bindable(port: int, host: str) -> bool:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def allocate_port(store: Store, run_id: str, *, host: str = "127.0.0.1", attempts: int = 50) -> int:
    """空いたポートを 1 つ取る。同時に別の実行が取ったものは、予約の印（O_EXCL）で重ならない。"""
    for _ in range(attempts):
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind((host, 0))
            port = probe.getsockname()[1]
        finally:
            probe.close()
        marker = store.ports / f"{port}.json"
        record = json.dumps({"run_id": run_id, "pid": os.getpid(), "starttime": proc_starttime(os.getpid())})
        for _retry in range(2):
            try:
                fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                try:
                    owner = json.loads(marker.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    owner = {}
                if pid_alive(int(owner.get("pid", 0)), owner.get("starttime")):
                    break                       # 別の実行が持っている → 別の番号を取り直す
                marker.unlink(missing_ok=True)  # 持ち主が死んだ予約は捨てて取り直す
                continue
            with os.fdopen(fd, "w") as handle:
                handle.write(record)
            if _bindable(port, host):
                return port
            marker.unlink(missing_ok=True)
            break
    raise RuntimeError("空いているポートを取れませんでした")


def release_port(store: Store, port: int) -> None:
    (store.ports / f"{port}.json").unlink(missing_ok=True)


# ------------------------------------------------------------------ scope の操作

def systemd_scope_available(prefix: str = "thtest-") -> bool:
    """`systemd-run --user --scope` が使えるか（実際に 1 回起こして確かめる）。"""
    if os.environ.get("TESTHARNESS_CORDON") == "pgroup":
        return False
    exe = shutil.which("systemd-run")
    if not exe:
        return False
    try:
        done = subprocess.run([exe, "--user", "--scope", "--collect", "--quiet", f"--unit={prefix}probe-{secrets.token_hex(3)}", "true"],
                              capture_output=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def _systemctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([shutil.which("systemctl") or "systemctl", "--user", *args], capture_output=True, text=True, timeout=30, check=False)


def scope_active(unit: str) -> bool:
    return _systemctl("is-active", "--quiet", f"{unit}.scope").returncode == 0


def scope_pids(unit: str) -> list[int]:
    group = _systemctl("show", "-p", "ControlGroup", "--value", f"{unit}.scope").stdout.strip()
    if not group:
        return []
    try:
        raw = (Path("/sys/fs/cgroup") / group.lstrip("/") / "cgroup.procs").read_text(encoding="utf-8")
    except OSError:
        return []
    return [int(item) for item in raw.split() if item.isdigit() and not is_zombie(int(item))]


def list_test_scopes(prefix: str) -> list[str]:
    """動いている cdtest-*.scope の unit 名（.scope なし）。"""
    out = _systemctl("list-units", "--all", "--plain", "--no-legend", "--type=scope", f"{prefix}*").stdout
    names = []
    for line in out.splitlines():
        parts = line.split()
        if parts and parts[0].startswith(prefix) and parts[0].endswith(".scope") and len(parts) > 3 and parts[2] == "active":
            names.append(parts[0][: -len(".scope")])
    return names


@dataclass
class Stopped:
    pid: int
    cmd: str
    signal: str      # "TERM"（合図で終わった）か "KILL"（合図では終わらなかった）


def _wait_gone(pids: list[int], grace: float, poll: float = 0.1) -> list[int]:
    deadline = time.monotonic() + grace
    pending = [p for p in pids if pid_alive(p)]
    while pending and time.monotonic() < deadline:
        time.sleep(poll)
        pending = [p for p in pending if pid_alive(p)]
    return pending


def stop_scope(unit: str, *, grace: float = GRACE) -> list[Stopped]:
    """scope の中を全部止める（SIGTERM → grace 秒 → SIGKILL）。止めたプロセスの一覧を返す。"""
    pids = scope_pids(unit)
    if not pids and not scope_active(unit):
        return []
    cmds = {pid: cmdline_of(pid) for pid in pids}
    _systemctl("kill", "--kill-whom=all", "--signal=SIGTERM", f"{unit}.scope")
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline and scope_pids(unit):
        time.sleep(0.1)
    remaining = scope_pids(unit)
    for pid in remaining:
        cmds.setdefault(pid, cmdline_of(pid))
    if remaining:
        _systemctl("kill", "--kill-whom=all", "--signal=SIGKILL", f"{unit}.scope")
        _wait_gone(remaining, 5.0)
    _systemctl("stop", f"{unit}.scope")
    _systemctl("reset-failed", f"{unit}.scope")
    return [Stopped(pid, cmds.get(pid, ""), "KILL" if pid in remaining else "TERM") for pid in cmds]


def group_pids(pgid: int) -> list[int]:
    out = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            raw = Path(f"/proc/{entry}/stat").read_text(encoding="utf-8", errors="replace")
            fields = raw.rsplit(")", 1)[1].split()
            if int(fields[2]) == pgid and fields[0] != "Z":
                out.append(int(entry))
        except (OSError, IndexError, ValueError):
            continue
    return out


def stop_group(pgid: int, *, grace: float = GRACE) -> list[Stopped]:
    """プロセスグループの全員を止める（scope が使えない環境）。"""
    pids = group_pids(pgid)
    if not pids:
        return []
    cmds = {pid: cmdline_of(pid) for pid in pids}
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline and group_pids(pgid):
        time.sleep(0.1)
    remaining = group_pids(pgid)
    if remaining:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        _wait_gone(remaining, 5.0)
    return [Stopped(pid, cmds.get(pid, ""), "KILL" if pid in remaining else "TERM") for pid in cmds]


def stop_pid(pid: int, starttime: int | None, *, grace: float = GRACE) -> str | None:
    """1 つのプロセスを止める（掃除用。pid の使い回しは starttime で避ける）。"TERM"・"KILL"・None（既に居ない）。"""
    if not pid_alive(pid, starttime):
        return None
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return None
    except PermissionError:
        return None
    if not _wait_gone([pid], grace):
        return "TERM"
    if not pid_alive(pid, starttime):
        return "TERM"
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return "TERM"
    _wait_gone([pid], 5.0)
    return "KILL"


# ------------------------------------------------------------------ 実行

@dataclass
class CordonResult:
    exit_code: int | None
    outcome: str                      # passed | failed | timeout | interrupted | error
    duration: float
    tail: list[str]
    cordon: str                       # scope | pgroup
    leftovers: list[Stopped] = field(default_factory=list)   # 終わった後に残っていて、囲いが止めたもの
    note: str = ""


def _limit_core() -> None:
    """子の起動直後の整え。core ファイルを作らない（時間切れで SIGABRT を送るため。pytest の巨大な core を残さない）。
    止める合図（SIGTERM・SIGINT・SIGHUP）のブロックと無視を解く（実測 2026-12-01: 呼び出し元の環境が SIGTERM をブロックしていて、
    それが exec をまたいで子へ引き継がれ、子が SIGTERM を受けられず残っていた）。"""
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    for sig in STOP_SIGNALS:
        signal.signal(sig, signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, set(STOP_SIGNALS))
    procs.set_pdeathsig(signal.SIGTERM)       # ハーネスが SIGKILL されても、主のプロセスは道連れで止まる


def run_cordoned(argv: list[str], *, run_id: str, scope_prefix: str = "thtest-", cwd: Path, env: dict[str, str], timeout: float,
                 dump_on_timeout: bool = False, grace: float = GRACE, tail_lines: int = TAIL_LINES,
                 echo: Callable[[str], None] | None = None, force_pgroup: bool = False,
                 on_start: Callable[[int], None] | None = None, log_path: Path | None = None) -> CordonResult:
    """argv を囲いの中で流す。timeout（秒）で止める。どんな終わり方でも、最後に囲いの中を全部止める。"""
    use_scope = (not force_pgroup) and systemd_scope_available(scope_prefix)
    unit = f"{scope_prefix}{run_id}"
    launch = (["systemd-run", "--user", "--scope", "--collect", "--quiet", f"--unit={unit}", "--", *argv] if use_scope else list(argv))
    tail: collections.deque[str] = collections.deque(maxlen=tail_lines)
    started = time.monotonic()
    stop_signal: list[int] = []
    previous: dict[int, object] = {}

    def on_signal(signum, _frame) -> None:
        stop_signal.append(signum)

    old_mask = None
    if threading.current_thread() is threading.main_thread():
        for sig in STOP_SIGNALS:
            previous[sig] = signal.signal(sig, on_signal)
        old_mask = signal.pthread_sigmask(signal.SIG_UNBLOCK, set(STOP_SIGNALS))      # ブロックされていると Ctrl-C・kill が届かない
    emit = echo or (lambda line: (sys.stdout.write(line + "\n"), sys.stdout.flush()))
    proc = subprocess.Popen(launch, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            start_new_session=True, preexec_fn=_limit_core, text=True, errors="replace", bufsize=1)
    pgid = proc.pid          # start_new_session で自分がグループの先頭
    if on_start is not None:
        on_start(pgid)

    log_file = open(log_path, "w", encoding="utf-8", errors="replace") if log_path else None      # noqa: SIM115（pump が閉じる）

    def pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip("\n")
            tail.append(line)
            if log_file is not None:
                log_file.write(line + "\n")
            try:
                emit(line)
            except (OSError, ValueError):
                pass
        if log_file is not None:
            log_file.close()

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    outcome, note = "error", ""
    code: int | None = None
    leftovers: list[Stopped] = []
    try:
        deadline = started + timeout
        while True:
            try:
                code = proc.wait(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                pass
            if stop_signal:
                outcome, note = "interrupted", f"signal {stop_signal[0]}"
                break
            if time.monotonic() >= deadline:
                outcome, note = "timeout", f"全体の上限 {timeout:.0f} 秒を超えた"
                if dump_on_timeout:
                    try:
                        os.kill(proc.pid, signal.SIGABRT)      # faulthandler が全 thread のスタックを出す（core は作らない設定）
                        proc.wait(timeout=5)
                    except (ProcessLookupError, subprocess.TimeoutExpired):
                        pass
                break
        if outcome == "error" and code is not None:
            outcome = "passed" if code == 0 else "failed"
    finally:
        # どの終わり方でも、囲いの中を全部止める
        try:
            leftovers = stop_scope(unit, grace=grace) if use_scope else stop_group(pgid, grace=grace)
        finally:
            if proc.poll() is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            try:
                code = proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            reader.join(timeout=5)
            for sig, handler in previous.items():
                signal.signal(sig, handler)    # type: ignore[arg-type]
            if old_mask is not None:
                signal.pthread_sigmask(signal.SIG_SETMASK, old_mask)
    return CordonResult(code, outcome, time.monotonic() - started, list(tail), "scope" if use_scope else "pgroup", leftovers, note)


def make_tmp_root(run_id: str, prefix: str) -> Path:
    """この実行の一時の置き場（TMPDIR に渡す。掃除が「置き場が消えた」ことで残り物を見分けるための目印）。"""
    import tempfile
    # mkdtemp で一意にする（run_id の一部だけを名前にすると、同じ時刻に流した別の実行や前の日の残りとぶつかって FileExistsError になった。台帳の揺れ #41）
    base = Path(os.environ.get("TESTHARNESS_TMP_BASE") or "/tmp")
    base.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix=f"{prefix}{run_id.replace('-', '').replace('T', '')[-8:]}-", dir=str(base)))
    root.chmod(0o700)
    return root
