"""残り物の掃除（設計 2.1）。前の実行が残した scope・親を失った試験のプロセス・消えた置き場を見つけて止める。

**本番・常駐は絶対に止めない**。判定は `classify()` の 1 か所にまとめ、止める側（`sweep()`）は classify が「止めてよい」と
言ったものしか止めない。止めてよいのは次のすべてを満たすものだけ。

1. 守りに当たらない（`protected_reason` が None）:
   - cgroup が `.service`（control-deck-web・noesis・cdapp-*・cd-cli-egress-*・Add-on・モデルの常駐はどれも systemd の service）
   - cwd・実行ファイル・引数が本番の置き場（toml の `protect` のフォルダ名。例 `app-strata`・`Noesis-linux`）の下
   - 動いている実行（`live`）の scope・プロセスグループの中、またはこのハーネス自身と親
2. 試験の形（pytest・Playwright・node --test は既定。ほかは toml の `[[sweep.shape]]`・suite の `sweep.match` で足す）
3. 親が systemd（init）に替わっている（＝起こした親は居ない）
4. 孤児の証拠がある: 作業場所（cwd）が消えた／環境変数・引数の `/tmp/<tmp_prefix>*` の置き場が消えた／shape の tmp_arg が /tmp の下

止める順序は SIGTERM → 猶予 → SIGKILL。止めたものは台帳（sweeps）へ記録する。
"""
from __future__ import annotations

import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from testharness import cordon, procs
from testharness.config import Policy
from testharness.store import Store

STALE_TMP_AGE = 6 * 3600       # 参照するプロセスが無く、これより古い一時の置き場は捨てる（秒）


@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    starttime: int
    cmdline: tuple[str, ...]
    cwd: str | None
    unit: str                      # cgroup の末尾の unit 名（例 control-deck-web.service・session-3.scope）
    cgroup: str
    ppid_comm: str
    env: tuple[tuple[str, str], ...] = ()

    @property
    def text(self) -> str:
        return " ".join(self.cmdline)


@dataclass(frozen=True)
class Verdict:
    kill: bool
    reason: str
    kind: str = ""


@dataclass
class Live:
    """動いている実行（止めてはいけない範囲）。"""
    scopes: frozenset[str] = frozenset()
    pgids: frozenset[int] = frozenset()
    pids: frozenset[int] = frozenset()


def read_proc(pid: int, env_keys: tuple[str, ...] = ("TMPDIR",)) -> Proc | None:
    base = Path("/proc") / str(pid)
    try:
        stat = (base / "stat").read_text(encoding="utf-8", errors="replace")
        fields = stat.rsplit(")", 1)[1].split()
        ppid, starttime = int(fields[1]), int(fields[19])
        if fields[0] == "Z":
            return None
        cmdline = tuple(part.decode("utf-8", "replace") for part in (base / "cmdline").read_bytes().split(b"\0") if part)
    except (OSError, IndexError, ValueError):
        return None
    try:
        cwd: str | None = os.readlink(base / "cwd")
    except OSError:
        cwd = None
    try:
        cgroup = (base / "cgroup").read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1].split(":", 2)[-1]
    except (OSError, IndexError):
        cgroup = ""
    env: list[tuple[str, str]] = []
    try:
        for item in (base / "environ").read_bytes().split(b"\0"):
            key, _, value = item.decode("utf-8", "replace").partition("=")
            if key in env_keys and value:
                env.append((key, value))
    except OSError:
        pass
    return Proc(pid, ppid, starttime, cmdline, cwd, cgroup.rsplit("/", 1)[-1], cgroup, procs.comm_of(ppid), tuple(env))


def scan(env_keys: tuple[str, ...] = ("TMPDIR",), uid: int | None = None) -> list[Proc]:
    uid = os.getuid() if uid is None else uid
    out: list[Proc] = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            if os.stat(f"/proc/{entry}").st_uid != uid:
                continue
        except OSError:
            continue
        proc = read_proc(int(entry), env_keys)
        if proc is not None:
            out.append(proc)
    return out


def _paths_of(proc: Proc) -> list[str]:
    paths = [a for a in proc.cmdline if a.startswith("/")]
    if proc.cwd:
        paths.append(proc.cwd)
    for _key, value in proc.env:
        paths.append(value.removeprefix("sqlite:///") if value.startswith("sqlite:///") else value)
    return paths


def protected_reason(proc: Proc, live: Live, policy: Policy, *, own_pids: frozenset[int]) -> str | None:
    """止めてはいけない理由。None なら守りに当たらない。"""
    if proc.pid in own_pids or proc.pid in live.pids:
        return "ハーネス自身・動いている実行"
    if proc.unit.endswith(".service"):
        return f"常駐（systemd の service: {proc.unit}）"
    if proc.unit.removesuffix(".scope") in live.scopes:
        return "動いている実行の囲いの中"
    for pgid in live.pgids:
        if pgid and proc.pid == pgid:
            return "動いている実行のプロセスグループ"
    for path in _paths_of(proc):
        parts = set(Path(path.removesuffix(" (deleted)")).parts)
        if parts & set(policy.protect):
            return "本番の置き場の下"
    return None


def _shapes(policy: Policy, extra: tuple[str, ...]) -> list[dict]:
    return [*policy.shapes, *({"name": "suite", "match": pattern} for pattern in extra)]


def _test_shape(proc: Proc, shapes: list[dict]) -> dict | None:
    return next((shape for shape in shapes if re.search(shape["match"], proc.text)), None)


def _tmp_pattern(policy: Policy) -> re.Pattern[str]:
    return re.compile(rf"(?:^|[=:\s])(/tmp/{re.escape(policy.tmp_prefix)}[^\s:'\"]*)")


def _missing_test_paths(proc: Proc, policy: Policy, exists: Callable[[str], bool]) -> list[str]:
    """一時の置き場（/tmp/<tmp_prefix>*）を参照していて、それが消えているもの。"""
    found = []
    blobs = [proc.text, *[value for _k, value in proc.env]]
    if proc.cwd:
        blobs.append(" " + proc.cwd.removesuffix(" (deleted)"))
    pattern = _tmp_pattern(policy)
    for blob in blobs:
        for path in pattern.findall(" " + blob):
            if not exists(path):
                found.append(path)
    return found


def classify(proc: Proc, live: Live | None = None, policy: Policy | None = None, *, own_pids: frozenset[int] = frozenset(),
             extra_shapes: tuple[str, ...] = (), exists: Callable[[str], bool] = os.path.exists) -> Verdict:
    """この 1 つのプロセスを止めてよいか。**掃除が何を止めるかの判定はここだけ**。"""
    live = live or Live()
    policy = policy or Policy()
    why = protected_reason(proc, live, policy, own_pids=own_pids)
    if why:
        return Verdict(False, why)
    shape = _test_shape(proc, _shapes(policy, extra_shapes))
    if shape is None:
        return Verdict(False, "試験の形ではない")
    kind = shape["name"]
    if not (proc.ppid <= 1 or proc.ppid_comm == "systemd"):
        return Verdict(False, "親が生きている", kind)
    if proc.cwd and proc.cwd.endswith(" (deleted)"):
        return Verdict(True, "作業場所が消えた", kind)
    missing = _missing_test_paths(proc, policy, exists)
    if missing:
        return Verdict(True, f"試験の置き場が消えた（{missing[0][:60]}）", kind)
    flag = shape.get("tmp_arg")
    if flag:
        for index, arg in enumerate(proc.cmdline):
            if arg == flag and index + 1 < len(proc.cmdline) and proc.cmdline[index + 1].startswith(("/tmp/", "/var/tmp/")):
                return Verdict(True, "試験用のソケット（/tmp の下）", kind)
    return Verdict(False, "孤児の証拠が無い", kind)


@dataclass
class SweepEntry:
    kind: str          # process | scope | tmpdir
    what: str
    reason: str
    signal: str        # TERM | KILL | rm
    pid: int | None = None


@dataclass
class SweepResult:
    entries: list[SweepEntry] = field(default_factory=list)
    kept: list[tuple[int, str, str]] = field(default_factory=list)       # 試験の形だが止めなかったもの（pid, 抜粋, 理由）


def live_snapshot(store: Store, policy: Policy) -> Live:
    alive, _stale = cordon.read_live(store)
    scopes = {f"{policy.scope_prefix}{rec['run_id']}" for rec in alive}
    return Live(frozenset(scopes), frozenset(int(r["pgid"]) for r in alive if r.get("pgid")),
                frozenset(int(r["pid"]) for r in alive))


def _own_chain() -> frozenset[int]:
    chain = {os.getpid()}
    pid = os.getppid()
    while pid > 1 and pid not in chain:
        chain.add(pid)
        proc = read_proc(pid)
        if proc is None:
            break
        pid = proc.ppid
    return frozenset(chain)


def _referenced(procs: list[Proc], path: str) -> bool:
    for proc in procs:
        if any(path in blob for blob in (proc.text, proc.cwd or "", *[v for _k, v in proc.env])):
            return True
    return False


def stale_tmp_dirs(procs_: list[Proc], live_records: list[dict], prefix: str, *, now: float | None = None, base: Path = Path("/tmp"),
                   min_age: float = STALE_TMP_AGE) -> list[Path]:
    """捨ててよい `/tmp/cd-test-*`: 自分の持ち物・実行中の実行の置き場でない・参照するプロセスが無い・古い。"""
    now = time.time() if now is None else now
    keep = {rec.get("tmp_root") for rec in live_records if rec.get("tmp_root")}
    out = []
    try:
        candidates = sorted(base.glob(f"{prefix}*"))
    except OSError:
        return []
    for path in candidates:
        try:
            st = path.lstat()
        except OSError:
            continue
        if path.is_symlink() or not path.is_dir() or st.st_uid != os.getuid():
            continue
        if str(path) in keep or any(str(path).startswith(str(k) + "/") for k in keep):
            continue
        if now - st.st_mtime < min_age:
            continue
        if _referenced(procs_, str(path)):
            continue
        out.append(path)
    return out


def sweep(store: Store, policy: Policy, *, extra_shapes: tuple[str, ...] = (), dry_run: bool = False, grace: float = cordon.GRACE,
          log: Callable[[str], None] = print, base_tmp: Path = Path("/tmp"), min_tmp_age: float = STALE_TMP_AGE,
          only_pids: frozenset[int] | None = None) -> SweepResult:
    """残り物を止めて、止めたものを返す（dry_run は一覧だけ。only_pids は試験用: 止める対象をこの pid に絞る）。"""
    result = SweepResult()
    alive, stale = cordon.read_live(store)
    live = live_snapshot(store, policy)
    own = _own_chain()
    # 1. 持ち主のハーネスが死んだ実行の scope（動いている実行の scope は触らない）
    if shutil.which("systemctl"):
        for unit in cordon.list_test_scopes(policy.scope_prefix):
            if unit in live.scopes:
                continue
            members = cordon.scope_pids(unit)
            if own & set(members):
                continue         # 自分（またはその親）が入っている scope は止めない（別の store の実行の中で動いている）
            names = [cordon.cmdline_of(pid, 80) for pid in members]
            if dry_run:
                result.entries.append(SweepEntry("scope", f"{unit}: {len(names)} 本", "前の実行の scope（ハーネスは居ない）", "dry"))
                continue
            for stopped in cordon.stop_scope(unit, grace=grace):
                result.entries.append(SweepEntry("scope", stopped.cmd or unit, f"前の実行の scope {unit}", stopped.signal, stopped.pid))
    if not dry_run:
        for rec in stale:
            cordon.unregister_live(store, rec["run_id"])
    # 2. 親を失った試験のプロセス
    snapshot = scan(policy.env_path_keys)
    victims = []
    for proc in snapshot:
        if only_pids is not None and proc.pid not in only_pids:
            continue
        verdict = classify(proc, live, policy, own_pids=own, extra_shapes=extra_shapes)
        if verdict.kill:
            victims.append((proc, verdict))
        elif verdict.kind:
            result.kept.append((proc.pid, proc.text[:100], verdict.reason))
    for proc, verdict in victims:
        what = f"{verdict.kind}: {proc.text[:100]}"
        if dry_run:
            result.entries.append(SweepEntry("process", what, verdict.reason, "dry", proc.pid))
            continue
        signal_name = cordon.stop_pid(proc.pid, proc.starttime, grace=grace)
        if signal_name:
            result.entries.append(SweepEntry("process", what, verdict.reason, signal_name, proc.pid))
    # 3. 消えた置き場（参照するプロセスが居なくなってから）
    after = scan(policy.env_path_keys) if victims and not dry_run else snapshot
    for path in stale_tmp_dirs(after, alive, policy.tmp_prefix, base=base_tmp, min_age=min_tmp_age):
        if dry_run:
            result.entries.append(SweepEntry("tmpdir", str(path), "古い試験の一時の置き場", "dry"))
            continue
        shutil.rmtree(path, ignore_errors=True)
        result.entries.append(SweepEntry("tmpdir", str(path), "古い試験の一時の置き場", "rm"))
    for entry in result.entries:
        log(f"[掃除] {entry.kind} {entry.signal}: {entry.what}（{entry.reason}）")
    return result
