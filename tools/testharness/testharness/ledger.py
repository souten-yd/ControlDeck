"""結果の台帳（設計 2.2）。SQLite（`<store>/results.sqlite3`（store は testharness.toml の `[harness] store`））。

- runs: 実行ごと（repo・commit・branch・誰が・始まり・時間・件数・終わり方）
- cases: 試験ごとの結果（id・結果・時間・誤りの要約・誤りの指紋）。JUnit XML から取り込む（pytest も Playwright も同じ形）
- artifacts: 失敗の成果物（最後の 200 行・trace・画面写真）。失敗のものだけ写し、30 日・合計 2GB で古い順に消す
- sweeps: 残り物の掃除で止めたもの

指紋 = 誤りの文から数字・番地・16 進・一時のパスを除いて hash したもの。同じ原因で落ちた試験をまとめるための印。
"""
from __future__ import annotations

import glob
import re
import shutil
import sqlite3
import time
from pathlib import Path

from testharness.readers import CaseResult
from testharness.store import Store

ARTIFACT_MAX_AGE_DAYS = 30
ARTIFACT_MAX_BYTES = 2 * 1024 ** 3
SINGLE_FILE_MAX = 200 * 1024 ** 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY, suite TEXT NOT NULL, repo TEXT, commit_sha TEXT, branch TEXT, actor TEXT,
  started REAL NOT NULL, duration REAL, total INTEGER DEFAULT 0, passed INTEGER DEFAULT 0, failed INTEGER DEFAULT 0,
  skipped INTEGER DEFAULT 0, flaky INTEGER DEFAULT 0, exit_code INTEGER, outcome TEXT, cordon TEXT, command TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS cases (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, case_id TEXT NOT NULL, outcome TEXT NOT NULL,
  duration REAL, message TEXT, fingerprint TEXT);
CREATE INDEX IF NOT EXISTS cases_run ON cases(run_id);
CREATE INDEX IF NOT EXISTS cases_case ON cases(case_id);
CREATE TABLE IF NOT EXISTS artifacts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, case_id TEXT, kind TEXT NOT NULL, path TEXT NOT NULL, size INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS artifacts_run ON artifacts(run_id);
CREATE TABLE IF NOT EXISTS failures (
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL UNIQUE, suite TEXT NOT NULL, fingerprint TEXT, message TEXT,
  case_ids TEXT, case_count INTEGER DEFAULT 0, classification TEXT, status TEXT NOT NULL DEFAULT 'new',
  owner TEXT, note TEXT, quarantine_until REAL, quarantine_reason TEXT, fixed_commit TEXT,
  first_seen REAL, last_seen REAL, moved_at REAL, last_run_id TEXT, branch TEXT, seen_count INTEGER DEFAULT 0,
  flaky_count INTEGER DEFAULT 0, reopen_count INTEGER DEFAULT 0, last_pass REAL);
CREATE INDEX IF NOT EXISTS failures_status ON failures(status);
CREATE TABLE IF NOT EXISTS pending (
  id INTEGER PRIMARY KEY AUTOINCREMENT, suite TEXT NOT NULL, reason TEXT, requested REAL NOT NULL, done REAL);
CREATE TABLE IF NOT EXISTS block_passes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, block TEXT NOT NULL, fingerprint TEXT NOT NULL, passed_at REAL NOT NULL, run_id TEXT,
  kind TEXT, commit_sha TEXT, branch TEXT, scope TEXT);
CREATE INDEX IF NOT EXISTS block_passes_block ON block_passes(block, passed_at);
CREATE TABLE IF NOT EXISTS sweeps (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, run_id TEXT, kind TEXT, what TEXT, reason TEXT, signal TEXT, pid INTEGER);
"""


def connect(store: Store) -> sqlite3.Connection:
    conn = sqlite3.connect(store.db, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """T1 で作った台帳へ T2 の列を足す（無いときだけ）。"""
    def add(table: str, column: str, ddl: str) -> None:
        if column not in {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    add("runs", "kind", "TEXT DEFAULT 'run'")        # run=ふつうの実行 / rerun=失敗の流し直し / base=main を流した実行
    add("runs", "full", "INTEGER DEFAULT 0")         # 絞り込みの無い全部の実行か（main に試験が無いことの判定に使う）
    add("cases", "triage", "TEXT")                    # flaky | pre_existing | new_here | unknown（失敗した試験の振り分け）
    conn.commit()


# ------------------------------------------------------------------ 記録

def counts(cases: list[CaseResult]) -> dict[str, int]:
    return {"total": len(cases), "passed": sum(c.outcome == "passed" for c in cases), "failed": sum(c.outcome == "failed" for c in cases),
            "skipped": sum(c.outcome == "skipped" for c in cases), "flaky": sum(c.outcome == "flaky" for c in cases)}


def start_run(conn: sqlite3.Connection, run_id: str, suite: str, *, repo: str, commit: str, branch: str, actor: str,
              command: str, started: float | None = None, kind: str = "run", full: bool = False) -> None:
    conn.execute("INSERT OR REPLACE INTO runs(run_id,suite,repo,commit_sha,branch,actor,started,outcome,command,kind,full) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                 (run_id, suite, repo, commit, branch, actor, started or time.time(), "running", command[:2000], kind, int(full)))
    conn.commit()


def finish_run(conn: sqlite3.Connection, run_id: str, *, outcome: str, exit_code: int | None, duration: float, cases: list[CaseResult],
               cordon: str, note: str = "") -> None:
    n = counts(cases)
    conn.execute("DELETE FROM cases WHERE run_id=?", (run_id,))
    conn.executemany("INSERT INTO cases(run_id,case_id,outcome,duration,message,fingerprint) VALUES(?,?,?,?,?,?)",
                     [(run_id, c.case_id, c.outcome, c.duration, c.message, c.fingerprint) for c in cases])
    # 試験が落ちたのに終了コードが 0 でも、台帳は「失敗」とする（JUnit を正にする）
    if outcome == "passed" and n["failed"]:
        outcome = "failed"
    conn.execute("UPDATE runs SET duration=?,total=?,passed=?,failed=?,skipped=?,flaky=?,exit_code=?,outcome=?,cordon=?,note=? WHERE run_id=?",
                 (duration, n["total"], n["passed"], n["failed"], n["skipped"], n["flaky"], exit_code, outcome, cordon, note[:500], run_id))
    conn.commit()


def record_sweeps(conn: sqlite3.Connection, run_id: str | None, entries) -> None:
    now = time.time()
    conn.executemany("INSERT INTO sweeps(ts,run_id,kind,what,reason,signal,pid) VALUES(?,?,?,?,?,?,?)",
                     [(now, run_id, e.kind, e.what[:300], e.reason[:200], e.signal, e.pid) for e in entries])
    conn.commit()


# ------------------------------------------------------------------ 成果物

def _copy(conn: sqlite3.Connection, run_id: str, case_id: str | None, kind: str, src: Path, dest_dir: Path, rel: str) -> None:
    try:
        if not src.is_file() or src.stat().st_size > SINGLE_FILE_MAX:
            return
        dest = dest_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        conn.execute("INSERT INTO artifacts(run_id,case_id,kind,path,size) VALUES(?,?,?,?,?)", (run_id, case_id, kind, str(dest), dest.stat().st_size))
    except OSError:
        return


def keep_failure_artifacts(conn: sqlite3.Connection, store: Store, run_id: str, *, tail: list[str], results: list[Path], cases: list[CaseResult],
                           roots: list[Path], globs: list[str] = (), cwd: Path | None = None, since: float = 0.0,
                           force: bool = False) -> Path | None:
    """失敗のときだけ、最後の出力・結果のファイル・試験の印が付けた添付（trace・画面写真）・toml の artifacts の glob を成果物の置き場へ写す。"""
    if not force and not any(c.outcome in ("failed", "flaky") for c in cases):
        return None
    dest = store.artifacts / run_id
    dest.mkdir(parents=True, exist_ok=True)
    tail_file = dest / "tail.txt"
    tail_file.write_text("\n".join(tail) + "\n", encoding="utf-8")
    conn.execute("INSERT INTO artifacts(run_id,case_id,kind,path,size) VALUES(?,?,?,?,?)", (run_id, None, "tail", str(tail_file), tail_file.stat().st_size))
    for index, result in enumerate(results):
        _copy(conn, run_id, None, "result", result, dest, f"result-{index}-{result.name}")
    copied: set[Path] = set()
    for case in cases:
        if case.outcome not in ("failed", "flaky"):
            continue
        for index, raw in enumerate(case.attachments):
            src = Path(raw)
            candidates = [src] if src.is_absolute() else [root / raw for root in roots]
            found = next((c for c in candidates if c.is_file()), None)
            if found is None:
                continue
            kind = "trace" if found.name.endswith(".zip") else "screenshot" if found.suffix.lower() in (".png", ".jpg", ".jpeg") else "attachment"
            safe = re.sub(r"[^A-Za-z0-9._-]+", "_", case.case_id)[-80:]
            copied.add(found.resolve())
            _copy(conn, run_id, case.case_id, kind, found, dest, f"{safe}/{index}-{found.name}")
    for pattern in globs:                     # 結果の印に結び付いていない成果物（今回の実行より新しいものだけ）
        base = cwd or Path.cwd()
        for match in sorted(glob.glob(str(base / pattern), recursive=True)):
            src = Path(match)
            try:
                fresh = src.is_file() and src.stat().st_mtime >= since - 1
            except OSError:
                continue
            if not fresh or src.resolve() in copied:
                continue
            kind = "trace" if src.name.endswith(".zip") else "screenshot" if src.suffix.lower() in (".png", ".jpg", ".jpeg") else "log" if src.suffix in (".log", ".txt") else "artifact"
            rel = "glob/" + re.sub(r"[^A-Za-z0-9._-]+", "_", str(src.relative_to(base) if src.is_relative_to(base) else src))[-120:]
            _copy(conn, run_id, None, kind, src, dest, rel)
    conn.commit()
    return dest


def _dir_size(path: Path) -> int:
    total = 0
    for item in path.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            pass
    return total


def prune_artifacts(conn: sqlite3.Connection, store: Store, *, root: Path | None = None, max_age_days: float = ARTIFACT_MAX_AGE_DAYS,
                    max_bytes: int = ARTIFACT_MAX_BYTES, now: float | None = None) -> list[str]:
    """30 日より古いものを消し、合計が上限を超えるなら古い順に消す。消した run_id を返す。"""
    root = root or store.artifacts
    now = time.time() if now is None else now
    dirs = []
    for path in root.iterdir() if root.exists() else []:
        if path.is_dir():
            try:
                dirs.append((path.stat().st_mtime, path, _dir_size(path)))
            except OSError:
                continue
    dirs.sort(key=lambda item: item[0])
    removed: list[str] = []
    total = sum(size for _m, _p, size in dirs)
    for mtime, path, size in dirs:
        too_old = now - mtime > max_age_days * 86400
        if not too_old and total <= max_bytes:
            break
        shutil.rmtree(path, ignore_errors=True)
        total -= size
        removed.append(path.name)
        conn.execute("DELETE FROM artifacts WHERE run_id=?", (path.name,))
    conn.commit()
    return removed


# ------------------------------------------------------------------ 報告

def latest_run(conn: sqlite3.Connection, run_id: str | None = None) -> sqlite3.Row | None:
    if run_id:
        return conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
    return conn.execute("SELECT * FROM runs WHERE COALESCE(kind,'run')='run' ORDER BY started DESC LIMIT 1").fetchone()


def _fmt_seconds(value: float | None) -> str:
    value = value or 0
    return f"{value / 60:.1f} 分" if value >= 120 else f"{value:.1f} 秒"


def verdict_line(run: sqlite3.Row) -> str:
    """報告の最後の行。関門が最後の行の「合格」を見られるようにする。"""
    if run["outcome"] == "passed":
        return f"判定: 合格（{run['total']} 件: 合格 {run['passed']}・飛ばし {run['skipped']}）"
    reason = {"timeout": "時間切れ", "interrupted": "中断", "error": "実行の失敗（結果なし）", "running": "実行中か途中で止まった"}.get(run["outcome"], "失敗")
    return f"判定: 不合格（{reason}・失敗 {run['failed']} 件・揺れ {run['flaky']} 件・全 {run['total']} 件）"


def report(conn: sqlite3.Connection, run_id: str | None = None, *, verdict: bool = True) -> str:
    run = latest_run(conn, run_id)
    if run is None:
        return "実行の記録がありません。`./deck.sh tests run` で流してください。\n判定: 記録なし"
    lines = [
        f"実行 {run['run_id']}  suite={run['suite']}  repo={run['repo']}  branch={run['branch']}  commit={(run['commit_sha'] or '')[:10]}  誰が={run['actor']}",
        f"  時間 {_fmt_seconds(run['duration'])}  囲い={run['cordon']}  終わり方={run['outcome']}  終了コード={run['exit_code']}"
        + (f"  ({run['note']})" if run["note"] else ""),
        f"  件数 全 {run['total']}: 合格 {run['passed']}・失敗 {run['failed']}・飛ばし {run['skipped']}・揺れ {run['flaky']}",
    ]
    groups = conn.execute(
        "SELECT fingerprint, COUNT(*) n, MIN(message) message, GROUP_CONCAT(case_id, char(10)) ids FROM cases "
        "WHERE run_id=? AND outcome IN ('failed','flaky') GROUP BY fingerprint ORDER BY n DESC", (run["run_id"],)).fetchall()
    lines.append("")
    lines.append(f"失敗（同じ誤りでまとめる）: {len(groups)} 種類" if groups else "失敗: なし")
    for group in groups:
        ids = (group["ids"] or "").split("\n")
        lines.append(f"  [{group['fingerprint'] or '-'}] {group['n']} 件  {group['message'] or '(誤りの文なし)'}")
        for case_id in ids[:3]:
            lines.append(f"      例: {case_id}")
        if len(ids) > 3:
            lines.append(f"      …ほか {len(ids) - 3} 件")
    slow = conn.execute("SELECT case_id, duration FROM cases WHERE run_id=? ORDER BY duration DESC LIMIT 10", (run["run_id"],)).fetchall()
    lines.append("")
    lines.append("遅い試験の上位 10:")
    lines.extend(f"  {row['duration']:7.2f} 秒  {row['case_id']}" for row in slow) if slow else lines.append("  （なし）")
    swept = conn.execute("SELECT * FROM sweeps WHERE run_id=? ORDER BY id", (run["run_id"],)).fetchall()
    lines.append("")
    lines.append(f"残り物の掃除で止めたもの: {len(swept)} 件" if swept else "残り物の掃除で止めたもの: なし")
    for row in swept[:15]:
        lines.append(f"  {row['kind']} {row['signal']}: {row['what']}（{row['reason']}）")
    arts = conn.execute("SELECT kind, path FROM artifacts WHERE run_id=? ORDER BY id LIMIT 8", (run["run_id"],)).fetchall()
    if arts:
        lines.append("")
        lines.append("失敗の成果物:")
        lines.extend(f"  {row['kind']}: {row['path']}" for row in arts)
    if verdict:
        lines.append("")
        lines.append(verdict_line(run))
    return "\n".join(lines)


# ------------------------------------------------------------------ ブロックの合格の記録（T5）

def record_block_passes(conn: sqlite3.Connection, rows: list[dict], *, now: float | None = None) -> None:
    """rows: {block, fingerprint, run_id, kind, commit, branch, scope(list)}。ブロックごとに「いつ・どの中身で・どの試験の範囲で合格したか」を足す。"""
    import json as _json
    now = now or time.time()
    conn.executemany("INSERT INTO block_passes(block,fingerprint,passed_at,run_id,kind,commit_sha,branch,scope) VALUES(?,?,?,?,?,?,?,?)",
                     [(r["block"], r["fingerprint"], r.get("passed_at", now), r.get("run_id"), r.get("kind"), r.get("commit"), r.get("branch"),
                       _json.dumps(r.get("scope", []), ensure_ascii=False)) for r in rows])
    conn.commit()


def latest_block_passes(conn: sqlite3.Connection) -> dict[str, list[sqlite3.Row]]:
    """ブロック → 合格の記録（新しい順）。"""
    out: dict[str, list[sqlite3.Row]] = {}
    for row in conn.execute("SELECT * FROM block_passes ORDER BY passed_at DESC"):
        out.setdefault(row["block"], []).append(row)
    return out
