"""`python -m testharness run|sweep|report`（設計 2.1・2.2・2.5）。ControlDeck では `./deck.sh tests …` がこれを呼ぶ。

  run [--suite 名前|all] [--timeout 分] [--case-timeout 秒] [--] [試験の引数…]   囲いの中で流して台帳へ記録
  sweep [--dry-run]                                                          前の実行の残り物を止める
  report [--run <id>]                                                        最新の実行の報告
  suites                                                                     toml の suite の一覧

共通: `--config <testharness.toml>`（省略はカレントから上へ探す）。終了コード: 全部合格 0・失敗 1・時間切れ 124・中断 130・設定の誤り 2。
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from testharness import config as cfgmod, cordon, ledger, procs, readers, sweep as sweeper
from testharness.config import Config, Suite
from testharness.store import Store


def _git(root: Path, *args: str) -> str:
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def expand(text: str, tokens: dict[str, str]) -> str:
    for key, value in tokens.items():
        text = text.replace("{" + key + "}", value)
    return text


def build_command(suite: Suite, passthrough: list[str], tokens: dict[str, str]) -> list[str]:
    args = []
    for item in passthrough:
        if not item.startswith("-"):
            for prefix in suite.strip_prefix:
                if item.startswith("./" + prefix):
                    item = item[2 + len(prefix):]
                elif item.startswith(prefix):
                    item = item[len(prefix):]
        args.append(item)
    return [expand(part, tokens) for part in suite.command] + args


def rerun_command(suite: Suite, base: list[str], failed_ids: list[str]) -> list[str]:
    """失敗の流し直しの command（T2 で使う）。mode = ids（失敗の id を引数へ）・grep（arg の後ろへ「|」でつなぐ）・whole（丸ごと）。"""
    mode = suite.rerun.get("mode", "whole")
    if mode == "ids":
        return [*base, *failed_ids]
    if mode == "grep":
        import re
        return [*base, suite.rerun.get("arg", "--grep"), "|".join(re.escape(i.rsplit("::", 1)[-1]) for i in failed_ids)]
    return list(base)


def run_suite(cfg: Config, suite: Suite, passthrough: list[str], *, timeout_s: float, case_timeout: int, actor: str, echo=None,
              force_pgroup: bool = False) -> tuple[str, str]:
    """1 つの suite を囲いの中で流して台帳へ入れる。（run_id, outcome）を返す。"""
    store, policy = Store(cfg.store), cfg.policy
    run_id = procs.new_run_id()
    tmp_root = cordon.make_tmp_root(run_id, policy.tmp_prefix)
    out_dir = tmp_root / "out"
    out_dir.mkdir()
    tokens = {"python": sys.executable, "root": str(cfg.root), "out": str(out_dir), "tmp": str(tmp_root), "run_id": run_id,
              "case_timeout": str(case_timeout)}
    ports = {name: cordon.allocate_port(store, run_id) for name in suite.ports}
    argv = build_command(suite, passthrough, tokens)
    cwd = (cfg.root / suite.cwd).resolve()
    env = {k: v for k, v in os.environ.items() if k not in suite.env_unset}
    env.update({k: expand(v, tokens) for k, v in suite.env_set.items()})
    env.update({name: str(port) for name, port in ports.items()})
    env.update({"TMPDIR": str(tmp_root), "TESTHARNESS_RUN_ID": run_id, "TESTHARNESS_ACTOR": actor, "CD_TEST_ACTOR": actor})
    log = echo or print
    conn = ledger.connect(store)
    scope = f"{policy.scope_prefix}{run_id}"
    ledger.start_run(conn, run_id, suite.name, repo=cfg.repo, commit=_git(cfg.root, "rev-parse", "HEAD"),
                     branch=_git(cfg.root, "rev-parse", "--abbrev-ref", "HEAD"), actor=actor, command=" ".join(argv))
    cordon.register_live(store, run_id, scope=scope, tmp_root=str(tmp_root))
    result = None
    started = time.time()
    output = out_dir / "output.log"
    try:
        swept = sweeper.sweep(store, policy, extra_shapes=suite.sweep_match, log=log)     # 前の実行の残り物（自分の実行は印があるので止めない）
        ledger.record_sweeps(conn, run_id, swept.entries)
        use_scope = (not force_pgroup) and cordon.systemd_scope_available(policy.scope_prefix)
        log(f"[試験] 実行 {run_id}  suite={suite.name}  囲い={'scope' if use_scope else 'pgroup'}  上限 {timeout_s / 60:.0f} 分  置き場 {tmp_root}"
            + "".join(f"  {name}={port}" for name, port in ports.items()))
        result = cordon.run_cordoned(argv, run_id=run_id, scope_prefix=policy.scope_prefix, cwd=cwd, env=env, timeout=timeout_s,
                                     dump_on_timeout=suite.dump_on_timeout, echo=echo, force_pgroup=force_pgroup, log_path=output,
                                     on_start=lambda pgid: cordon.update_live(store, run_id, pgid=pgid))
        note = result.note
        cases: list[readers.CaseResult] = []
        try:
            cases = readers.read_results(expand(suite.result, tokens), readers.ReadContext(suite.name, result.exit_code, result.duration, cwd, out_dir, output))
        except Exception as exc:     # 壊れた結果でも実行の記録は残す（握り潰さず note へ）
            note = (note + f" 結果を読めない: {exc}").strip()
        outcome = result.outcome
        if outcome == "failed" and not any(c.outcome == "failed" for c in cases):
            outcome = "error"        # 終了コードは非 0 だが失敗した試験が無い（起動・収集・環境の失敗）
        if result.leftovers:
            ledger.record_sweeps(conn, run_id, [sweeper.SweepEntry("scope", s.cmd or str(s.pid), "実行の後に残っていた（囲いが止めた）", s.signal, s.pid)
                                                 for s in result.leftovers])
            log(f"[囲い] 実行の後に残っていた {len(result.leftovers)} 本を止めました")
        ledger.finish_run(conn, run_id, outcome=outcome, exit_code=result.exit_code, duration=result.duration, cases=cases,
                          cordon=result.cordon, note=note)
        ledger.keep_failure_artifacts(conn, store, run_id, tail=result.tail, results=sorted(out_dir.glob("*.xml")), cases=cases,
                                      roots=[cwd, cwd.parent, cfg.root], globs=list(suite.artifacts), cwd=cwd, since=started, force=outcome != "passed")
        removed = ledger.prune_artifacts(conn, store)
        if removed:
            log(f"[台帳] 古い成果物 {len(removed)} 件を消しました")
        return run_id, outcome
    finally:
        cordon.unregister_live(store, run_id)
        for port in ports.values():
            cordon.release_port(store, port)
        if result is not None and result.outcome == "passed":
            shutil.rmtree(tmp_root, ignore_errors=True)
        conn.close()


def cmd_run(cfg: Config, args: argparse.Namespace, passthrough: list[str]) -> int:
    names = list(cfg.suites) if args.suite == "all" else [args.suite]
    for name in names:
        if name not in cfg.suites:
            print(f"suite {name!r} はありません（{', '.join(cfg.suites)}）", file=sys.stderr)
            return 2
    if args.suite == "all" and passthrough:
        print("--suite all では試験の引数を渡せません（suite ごとに引数が違うため。別々に流してください）", file=sys.stderr)
        return 2
    actor = os.environ.get("TESTHARNESS_ACTOR") or os.environ.get("CD_TEST_ACTOR") or "unknown"
    total_min = args.timeout if args.timeout is not None else cfg.timeout
    deadline = time.monotonic() + total_min * 60
    worst, ids = 0, []
    for name in names:
        suite = cfg.suites[name]
        remaining = deadline - time.monotonic()
        if suite.timeout:
            remaining = min(remaining, suite.timeout * 60)
        if remaining <= 5:
            print(f"[試験] 全体の上限に達したので {name} は流しません", file=sys.stderr)
            worst = max(worst, 124)
            break
        run_id, outcome = run_suite(cfg, suite, passthrough, timeout_s=remaining, case_timeout=args.case_timeout or cfg.case_timeout, actor=actor)
        ids.append(run_id)
        worst = max(worst, {"passed": 0, "failed": 1, "error": 1, "timeout": 124, "interrupted": 130}.get(outcome, 1))
        if outcome == "interrupted":
            break
    conn = ledger.connect(Store(cfg.store))
    try:
        for run_id in ids:
            print()
            print(ledger.report(conn, run_id))
    finally:
        conn.close()
    return worst


def cmd_sweep(cfg: Config, args: argparse.Namespace) -> int:
    store = Store(cfg.store)
    conn = ledger.connect(store)
    try:
        extra = tuple(m for suite in cfg.suites.values() for m in suite.sweep_match)
        result = sweeper.sweep(store, cfg.policy, extra_shapes=extra, dry_run=args.dry_run)
        if not args.dry_run:
            ledger.record_sweeps(conn, None, result.entries)
        print(f"残り物を{'止める予定' if args.dry_run else '止めた'}: {len(result.entries)} 件")
        for pid, text, reason in result.kept:
            print(f"  （止めない）{pid}: {text}（{reason}）")
    finally:
        conn.close()
    return 0


def cmd_report(cfg: Config, args: argparse.Namespace) -> int:
    conn = ledger.connect(Store(cfg.store))
    try:
        print(ledger.report(conn, args.run))
    finally:
        conn.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=argparse.SUPPRESS, help="testharness.toml（省略はカレントから上へ探す）")
    parser = argparse.ArgumentParser(prog="testharness", description="試験の囲い・掃除・台帳（汎用）", parents=[common])
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", parents=[common], help="囲いの中で流して台帳へ記録する")
    run.add_argument("--suite", default="all", help="toml の suite 名（既定 all＝全部を順に）")
    run.add_argument("--timeout", type=float, default=None, help="全体の上限（分。既定は toml の timeout）")
    run.add_argument("--case-timeout", type=int, default=None, help="1 件が止まったときのスタック出力までの秒（{case_timeout}）")
    sw = sub.add_parser("sweep", parents=[common], help="前の実行の残り物を止める")
    sw.add_argument("--dry-run", action="store_true", help="止めずに一覧だけ")
    rep = sub.add_parser("report", parents=[common], help="最新の実行の報告")
    rep.add_argument("--run", default=None, help="run_id（既定は最新）")
    sub.add_parser("suites", parents=[common], help="suite の一覧")
    passthrough: list[str] = []
    if "--" in argv:
        index = argv.index("--")
        argv, passthrough = argv[:index], argv[index + 1:]
    args, unknown = parser.parse_known_args(argv)
    passthrough = unknown + passthrough
    try:
        cfg = cfgmod.load(Path(args.config) if getattr(args, "config", None) else None)
    except cfgmod.ConfigError as exc:
        print(f"設定の誤り: {exc}", file=sys.stderr)
        return 2
    if args.command == "run":
        return cmd_run(cfg, args, passthrough)
    if passthrough:
        parser.error(f"知らない引数: {passthrough}")
    if args.command == "suites":
        for suite in cfg.suites.values():
            print(f"{suite.name}: {' '.join(suite.command)}  (cwd={suite.cwd}, result={suite.result})")
        return 0
    return cmd_sweep(cfg, args) if args.command == "sweep" else cmd_report(cfg, args)
