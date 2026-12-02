"""失敗の振り分け・失敗の台帳・関門の判定（設計 2.3。段 T2）。台帳（SQLite）の読み書きだけで、プロセスは起こさない（流し直しは cli が行い、結果をここへ渡す）。

流れ（`tests run` の終わり）:
  1. 流し直し 1 回: 失敗した試験だけをもう一度流して通ったら「揺れ」（flaky）。
  2. main と比べる: 同じ試験の main（`[harness] base_branch`）の最新の結果を台帳から見る。
     main でも落ちる → pre_existing（前から） / main で通る・main に無い → new_here（この変更で新しく落ちた）
     / main の結果が無い・古い（既定 3 日）→ unknown（判定できない。main を流す仕事を pending へ積む。自動では流さない）。
  3. 指紋ごとに「失敗の台帳」（表 failures）の 1 行へまとめる。状態 new → triaged → quarantined（期限つき）→ fixed。
     同じ指紋がまた落ちたら、fixed は new へ開き直す。
  4. 関門: 「新しく落ちた 0・揺れの新顔 0・期限切れの隔離 0」なら合格（前からの失敗で隔離中・期限内のものは通す）。

試験の道具の名前（pytest など）には依存しない。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from dataclasses import dataclass, field

DAY = 86400.0
BASE_STALE_DAYS = 3.0          # main の結果がこれより古ければ「古い」
QUARANTINE_DAYS = 7.0          # 隔離の既定の期限
STALL_DAYS = 3.0               # この日数、状態が動かない失敗を「放置」とする
EXPIRING_DAYS = 2.0            # 隔離の期限がこれより近ければ「近い」
STATES = ("new", "triaged", "quarantined", "fixed")
FAILING = ("failed", "flaky")


class TriageError(ValueError):
    pass


def failure_key(suite: str, fingerprint: str, case_id: str) -> str:
    """指紋ごとに 1 行。誤りの文が無い失敗は試験の id から作る（別の試験を 1 行にまとめない）。"""
    fp = fingerprint or "case-" + hashlib.sha1(case_id.encode("utf-8")).hexdigest()[:10]
    return f"{suite}:{fp}"


# ------------------------------------------------------------------ 流し直し

def apply_rerun(conn: sqlite3.Connection, run_id: str, rerun_outcomes: dict[str, str]) -> list[str]:
    """流し直しで通った（passed・flaky）試験を「揺れ」にする。揺れにした id を返す。"""
    flaky = []
    for row in conn.execute("SELECT case_id FROM cases WHERE run_id=? AND outcome='failed'", (run_id,)).fetchall():
        if rerun_outcomes.get(row["case_id"]) in ("passed", "flaky"):
            flaky.append(row["case_id"])
    conn.executemany("UPDATE cases SET outcome='flaky', triage='flaky' WHERE run_id=? AND case_id=?", [(run_id, c) for c in flaky])
    _recount(conn, run_id)
    return flaky


def _recount(conn: sqlite3.Connection, run_id: str) -> None:
    n = {o: conn.execute("SELECT COUNT(*) FROM cases WHERE run_id=? AND outcome=?", (run_id, o)).fetchone()[0]
         for o in ("passed", "failed", "skipped", "flaky")}
    conn.execute("UPDATE runs SET passed=?, failed=?, skipped=?, flaky=? WHERE run_id=?", (n["passed"], n["failed"], n["skipped"], n["flaky"], run_id))
    # 失敗が全部「揺れ」になったなら、実行の終わり方は失敗ではない（終了コードだけで失敗と決めない）
    conn.execute("UPDATE runs SET outcome='passed' WHERE run_id=? AND outcome='failed' AND failed=0", (run_id,))
    conn.commit()


# ------------------------------------------------------------------ main と比べる

def base_result(conn: sqlite3.Connection, suite: str, case_id: str, base_branch: str, *, exclude_run: str, now: float,
                stale_days: float = BASE_STALE_DAYS) -> tuple[str, str]:
    """main の最新の結果。(状態, 理由)。状態: passed | failed | absent（新しい全部の実行に無い）| none（無い）| stale（古い）。"""
    row = conn.execute(
        "SELECT c.outcome, r.started FROM cases c JOIN runs r ON r.run_id=c.run_id WHERE r.suite=? AND r.branch=? "
        "AND COALESCE(r.kind,'run') IN ('run','base') AND r.outcome!='running' AND c.case_id=? AND c.outcome!='skipped' AND r.run_id!=? "
        "ORDER BY r.started DESC LIMIT 1", (suite, base_branch, case_id, exclude_run)).fetchone()
    if row is not None:
        if now - row["started"] > stale_days * DAY:
            return "stale", f"main の結果が {(now - row['started']) / DAY:.1f} 日前で古い"
        return ("failed" if row["outcome"] == "failed" else "passed"), ""
    latest = conn.execute(
        "SELECT started, full, total FROM runs WHERE suite=? AND branch=? AND COALESCE(kind,'run') IN ('run','base') AND outcome NOT IN ('running','timeout','interrupted') "
        "AND run_id!=? ORDER BY started DESC LIMIT 1", (suite, base_branch, exclude_run)).fetchone()
    if latest is None:
        return "none", "main の結果が無い"
    if now - latest["started"] > stale_days * DAY:
        return "stale", "main の結果が古い"
    if latest["full"] and latest["total"] > 0:
        return "absent", "main の全部の実行にこの試験が無い（この変更で足された試験）"
    return "none", "main の最新の実行にこの試験が含まれない（絞り込みの実行）"


def classify(conn: sqlite3.Connection, run_id: str, *, base_branch: str, now: float | None = None,
             stale_days: float = BASE_STALE_DAYS) -> dict[str, int]:
    """揺れでない失敗を main と比べて cases.triage へ入れる。main の結果が足りない suite は pending へ積む。件数を返す。"""
    now = time.time() if now is None else now
    run = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
    result = {"pre_existing": 0, "new_here": 0, "unknown": 0}
    need_base: list[str] = []
    on_base = run["branch"] == base_branch
    for row in conn.execute("SELECT case_id FROM cases WHERE run_id=? AND outcome='failed'", (run_id,)).fetchall():
        if on_base:                      # main 自身の失敗は「前から」
            state, why = "failed", ""
        else:
            state, why = base_result(conn, run["suite"], row["case_id"], base_branch, exclude_run=run_id, now=now, stale_days=stale_days)
        cls = {"failed": "pre_existing", "passed": "new_here", "absent": "new_here"}.get(state, "unknown")
        if cls == "unknown":
            need_base.append(why)
        conn.execute("UPDATE cases SET triage=? WHERE run_id=? AND case_id=?", (cls, run_id, row["case_id"]))
        result[cls] += 1
    if need_base:
        enqueue_base(conn, run["suite"], need_base[0], now=now)
    conn.commit()
    return result


def reclassify_unknown(conn: sqlite3.Connection, run_ids: list[str], *, base_branch: str, stale_days: float = BASE_STALE_DAYS,
                       now: float | None = None) -> int:
    """振り分けが unknown のまま残る失敗を、今ある main の結果で振り分け直す。解けた件数を返す。
    振り分けは実行の直後に 1 度だけ行うので、`tests run --base` で main を流した後（新しい main の結果ができた後）は
    既存の実行の unknown が古いまま残る。`tests gate` と `tests run --base` の終わりがこれを呼んで台帳へ反映する。"""
    now = time.time() if now is None else now
    solved = 0
    for run_id in run_ids:
        run = conn.execute("SELECT suite, kind FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None or (run["kind"] or "run") != "run":
            continue
        if not conn.execute("SELECT 1 FROM cases WHERE run_id=? AND outcome='failed' AND triage='unknown'", (run_id,)).fetchone():
            continue
        before = conn.execute("SELECT COUNT(*) FROM cases WHERE run_id=? AND triage='unknown'", (run_id,)).fetchone()[0]
        classify(conn, run_id, base_branch=base_branch, now=now, stale_days=stale_days)
        solved += before - conn.execute("SELECT COUNT(*) FROM cases WHERE run_id=? AND triage='unknown'", (run_id,)).fetchone()[0]
        # 失敗の台帳の分類も合わせる（件数・最終確認は動かさない）
        groups: dict[str, str] = {}
        for c in conn.execute("SELECT case_id, outcome, fingerprint, triage FROM cases WHERE run_id=? AND outcome IN ('failed','flaky')", (run_id,)):
            key = failure_key(run["suite"], c["fingerprint"] or "", c["case_id"])
            cls = c["triage"] or ("flaky" if c["outcome"] == "flaky" else "unknown")
            if _RANK.get(cls, 0) > _RANK.get(groups.get(key, "flaky"), 0) or key not in groups:
                groups[key] = cls
        for key, cls in groups.items():
            conn.execute("UPDATE failures SET classification=? WHERE key=? AND last_run_id=?", (cls, key, run_id))
    conn.commit()
    return solved


def enqueue_base(conn: sqlite3.Connection, suite: str, reason: str, *, now: float | None = None) -> None:
    """main で流す仕事を「待ち」に積む（同じ suite の未了があれば積まない）。流すのは利用者・Claude（`tests run --base`）。"""
    if conn.execute("SELECT 1 FROM pending WHERE suite=? AND done IS NULL", (suite,)).fetchone():
        return
    conn.execute("INSERT INTO pending(suite,reason,requested) VALUES(?,?,?)", (suite, reason, time.time() if now is None else now))
    conn.commit()


def finish_pending(conn: sqlite3.Connection, suite: str, now: float | None = None) -> None:
    conn.execute("UPDATE pending SET done=? WHERE suite=? AND done IS NULL", (time.time() if now is None else now, suite))
    conn.commit()


def pending(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT suite, reason, requested FROM pending WHERE done IS NULL ORDER BY requested").fetchall()]


# ------------------------------------------------------------------ 失敗の台帳

_RANK = {"new_here": 4, "unknown": 3, "pre_existing": 2, "flaky": 1}


def record_failures(conn: sqlite3.Connection, run_id: str, *, now: float | None = None) -> list[int]:
    """この実行の失敗・揺れを指紋ごとに失敗の台帳へ。新しい指紋は new・同じ指紋は更新・fixed は new へ開き直す。触った行の id を返す。
    あわせて、台帳の行のうち全部の試験が今回通ったもの（last_pass）を記録する。"""
    now = time.time() if now is None else now
    run = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
    if run is None or (run["kind"] or "run") != "run":
        return []
    groups: dict[str, dict] = {}
    for c in conn.execute("SELECT case_id, outcome, message, fingerprint, triage FROM cases WHERE run_id=? AND outcome IN ('failed','flaky')", (run_id,)):
        key = failure_key(run["suite"], c["fingerprint"] or "", c["case_id"])
        g = groups.setdefault(key, {"fp": c["fingerprint"] or "", "message": c["message"] or "", "ids": [], "cls": "flaky", "failed": 0, "flaky": 0})
        g["ids"].append(c["case_id"])
        cls = c["triage"] or ("flaky" if c["outcome"] == "flaky" else "unknown")
        if _RANK.get(cls, 0) > _RANK[g["cls"]]:
            g["cls"] = cls
        g["failed" if c["outcome"] == "failed" else "flaky"] += 1
    touched = []
    for key, g in groups.items():
        row = conn.execute("SELECT * FROM failures WHERE key=?", (key,)).fetchone()
        ids = json.dumps(sorted(g["ids"])[:200], ensure_ascii=False)
        flaky_only = g["failed"] == 0
        if row is None:
            cur = conn.execute(
                "INSERT INTO failures(key,suite,fingerprint,message,case_ids,case_count,classification,status,first_seen,last_seen,moved_at,last_run_id,branch,seen_count,flaky_count) "
                "VALUES(?,?,?,?,?,?,?,'new',?,?,?,?,?,1,?)",
                (key, run["suite"], g["fp"], g["message"][:500], ids, len(g["ids"]), g["cls"], now, now, now, run_id, run["branch"], int(flaky_only)))
            touched.append(cur.lastrowid)
            continue
        status, moved, reopen = row["status"], row["moved_at"], row["reopen_count"]
        if status == "fixed":                       # 直したはずの失敗がまた落ちた → 開き直す
            status, moved, reopen = "new", now, reopen + 1
            conn.execute("UPDATE failures SET quarantine_until=NULL, quarantine_reason=NULL WHERE id=?", (row["id"],))
        conn.execute(
            "UPDATE failures SET message=?, case_ids=?, case_count=?, classification=?, status=?, moved_at=?, reopen_count=?, last_seen=?, "
            "last_run_id=?, branch=?, seen_count=seen_count+1, flaky_count=flaky_count+? WHERE id=?",
            (g["message"][:500], ids, len(g["ids"]), g["cls"], status, moved, reopen, now, run_id, run["branch"], int(flaky_only), row["id"]))
        touched.append(row["id"])
    # 全部の試験が通った行（絞り込みの実行で出なかった試験は「通った」と数えない）
    passed_ids = {c["case_id"] for c in conn.execute("SELECT case_id FROM cases WHERE run_id=? AND outcome='passed'", (run_id,))}
    failing_now = {c for g in groups.values() for c in g["ids"]}
    for row in conn.execute("SELECT id, case_ids FROM failures WHERE suite=? AND status!='fixed'", (run["suite"],)).fetchall():
        ids = set(json.loads(row["case_ids"] or "[]"))
        if ids and ids <= passed_ids and not (ids & failing_now):
            conn.execute("UPDATE failures SET last_pass=? WHERE id=?", (now, row["id"]))
    conn.commit()
    return touched


def _row(conn: sqlite3.Connection, failure_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM failures WHERE id=?", (failure_id,)).fetchone()
    if row is None:
        raise TriageError(f"失敗 {failure_id} は台帳にありません（`tests failures` で id を見る）")
    return row


def triage(conn: sqlite3.Connection, failure_id: int, *, owner: str | None, note: str | None, now: float | None = None) -> None:
    """原因が分かった・担当あり（triaged）にする。隔離中の行は隔離のまま担当・メモだけ更新。"""
    row = _row(conn, failure_id)
    if row["status"] == "fixed":
        raise TriageError("fixed の失敗は triage できません（同じ指紋がまた落ちると new へ開き直します）")
    owner, note = (owner or row["owner"] or "").strip(), (note or row["note"] or "").strip()
    if not owner or not note:
        raise TriageError("--owner（担当）と --note（原因のメモ）が要ります")
    status = "triaged" if row["status"] == "new" else row["status"]
    conn.execute("UPDATE failures SET owner=?, note=?, status=?, moved_at=? WHERE id=?", (owner, note, status, time.time() if now is None else now, failure_id))
    conn.commit()


def quarantine(conn: sqlite3.Connection, failure_id: int, *, days: float = QUARANTINE_DAYS, reason: str, now: float | None = None) -> float:
    """期限つきで隔離する。期限（epoch 秒）を返す。理由は必須・期限は 0 日より後。"""
    row = _row(conn, failure_id)
    if row["status"] == "fixed":
        raise TriageError("fixed の失敗は隔離できません")
    if days <= 0:
        raise TriageError("--days は 0 より大きくしてください（期限なしの隔離は作りません）")
    if not (reason or "").strip():
        raise TriageError("--reason（隔離する理由）が要ります")
    now = time.time() if now is None else now
    until = now + days * DAY
    conn.execute("UPDATE failures SET status='quarantined', quarantine_until=?, quarantine_reason=?, moved_at=? WHERE id=?", (until, reason.strip(), now, failure_id))
    conn.commit()
    return until


def fixed(conn: sqlite3.Connection, failure_id: int, *, commit: str, now: float | None = None) -> None:
    row = _row(conn, failure_id)
    if not (commit or "").strip():
        raise TriageError("--commit（直した commit）が要ります")
    conn.execute("UPDATE failures SET status='fixed', fixed_commit=?, quarantine_until=NULL, moved_at=? WHERE id=?",
                 (commit.strip(), time.time() if now is None else now, row["id"]))
    conn.commit()


# ------------------------------------------------------------------ 関門

@dataclass
class Gate:
    passed: bool
    new_failures: list[dict] = field(default_factory=list)      # この変更で新しく落ちた
    unknown: list[dict] = field(default_factory=list)           # main の結果が足りず新旧を判定できない
    flaky_new: list[dict] = field(default_factory=list)         # 揺れの新顔（未 triage）
    expired: list[dict] = field(default_factory=list)           # 期限切れの隔離
    allowed: int = 0                                             # 通した失敗（前から・隔離中・triage 済みの揺れ）
    notices: list[str] = field(default_factory=list)            # 合否に影響しない注意（選んだ実行だけで main の全部の実行が古い、など）

    def reasons(self) -> list[str]:
        out = []
        if self.new_failures:
            out.append(f"この変更で新しく落ちた {len(self.new_failures)} 件")
        if self.unknown:
            out.append(f"main の結果が無く新旧を判定できない {len(self.unknown)} 件（`tests run --base` で main を流して `tests gate`）")
        if self.flaky_new:
            out.append(f"揺れの新顔 {len(self.flaky_new)} 件（`tests triage` で担当とメモを付ける）")
        if self.expired:
            out.append(f"期限切れの隔離 {len(self.expired)} 件（直して `tests fixed`・隔離を延ばすなら `tests quarantine`）")
        return out

    def line(self) -> str:
        if self.passed:
            return (f"判定: 合格（新しく落ちた 0・揺れの新顔 0・期限切れの隔離 0"
                    + (f"・通した既知の失敗 {self.allowed} 件" if self.allowed else "") + "）")
        return "判定: 不合格（" + "・".join(self.reasons()) + "）"


def _brief(row: sqlite3.Row) -> dict:
    ids = json.loads(row["case_ids"] or "[]")
    return {"id": row["id"], "suite": row["suite"], "status": row["status"], "classification": row["classification"],
            "message": row["message"], "case_ids": ids[:5], "case_count": row["case_count"]}


def last_full_on_base(conn: sqlite3.Connection, base_branch: str) -> sqlite3.Row | None:
    """main（基準のブランチ）の直近の全部の実行（絞り込みでも流し直しでもなく、最後まで終わったもの）。"""
    return conn.execute("SELECT * FROM runs WHERE branch=? AND COALESCE(kind,'run') IN ('run','base') AND full=1 AND total>0 "
                        "AND outcome IN ('passed','failed') ORDER BY started DESC LIMIT 1", (base_branch,)).fetchone()


def affected_notice(conn: sqlite3.Connection, run_ids: list[str], *, base_branch: str, max_age_hours: float, now: float) -> str:
    """選んで流した実行（kind=affected）が含まれ、main の全部の実行が max_age_hours 以内に無ければ注意の文。"""
    if not any((conn.execute("SELECT kind FROM runs WHERE run_id=?", (r,)).fetchone() or {"kind": ""})["kind"] == "affected" for r in run_ids):
        return ""
    last = last_full_on_base(conn, base_branch)
    if last is None:
        return f"注意: 選んだ試験だけの実行です。{base_branch} の全部の実行が台帳に無い（`tests run --full --nightly` を毎晩流してください）"
    age = (now - last["started"]) / 3600
    if age > max_age_hours:
        return f"注意: 選んだ試験だけの実行です。{base_branch} の直近の全部の実行は {age:.0f} 時間前（{max_age_hours:.0f} 時間以内に無い）"
    return ""


def evaluate(conn: sqlite3.Connection, run_ids: list[str], *, now: float | None = None, base_branch: str | None = None,
             max_age_hours: float = 24.0) -> Gate:
    """関門。run_ids の失敗・揺れを台帳と突き合わせ、期限切れの隔離（台帳全体）を数える。"""
    now = time.time() if now is None else now
    gate = Gate(True)
    if base_branch:
        note = affected_notice(conn, run_ids, base_branch=base_branch, max_age_hours=max_age_hours, now=now)
        if note:
            gate.notices.append(note)
    for run_id in run_ids:
        run = conn.execute("SELECT suite FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None:
            continue
        for c in conn.execute("SELECT case_id, outcome, fingerprint, triage FROM cases WHERE run_id=? AND outcome IN ('failed','flaky')", (run_id,)):
            row = conn.execute("SELECT * FROM failures WHERE key=?", (failure_key(run["suite"], c["fingerprint"] or "", c["case_id"]),)).fetchone()
            if row is None:
                continue
            quarantined = row["status"] == "quarantined" and (row["quarantine_until"] or 0) >= now
            cls = c["triage"] or ("flaky" if c["outcome"] == "flaky" else "unknown")
            if quarantined:
                gate.allowed += 1
                continue
            if row["status"] == "quarantined":      # 期限切れは下で数える（同じ失敗を二重に数えない）
                continue
            if cls == "new_here":
                bucket = gate.new_failures
            elif cls == "unknown":
                bucket = gate.unknown
            elif cls == "flaky" and row["status"] == "new":
                bucket = gate.flaky_new
            else:
                gate.allowed += 1
                continue
            if row["id"] not in {b["id"] for b in bucket}:
                bucket.append(_brief(row))
    for row in conn.execute("SELECT * FROM failures WHERE status='quarantined' AND quarantine_until<? ORDER BY quarantine_until", (now,)):
        gate.expired.append({**_brief(row), "quarantine_until": row["quarantine_until"]})
    gate.passed = not (gate.new_failures or gate.unknown or gate.flaky_new or gate.expired)
    return gate


# ------------------------------------------------------------------ 見せる

def list_failures(conn: sqlite3.Connection, *, only_open: bool = False) -> list[sqlite3.Row]:
    where = "WHERE status!='fixed'" if only_open else ""
    return conn.execute(f"SELECT * FROM failures {where} ORDER BY (status='fixed'), last_seen DESC").fetchall()


def _fmt(ts: float | None, now: float) -> str:
    if not ts:
        return "-"
    delta = ts - now
    days = abs(delta) / DAY
    return time.strftime("%m/%d %H:%M", time.localtime(ts)) + (f"（あと {days:.1f} 日）" if delta >= 0 else f"（{days:.1f} 日前）")


CLASS_LABEL = {"new_here": "この変更で新しく落ちた", "pre_existing": "前から（main でも落ちる）", "flaky": "揺れ", "unknown": "判定できない（main の結果なし）"}


def format_failures(rows: list[sqlite3.Row], now: float | None = None) -> str:
    now = time.time() if now is None else now
    if not rows:
        return "失敗の台帳: 該当なし"
    lines = [f"失敗の台帳: {len(rows)} 件"]
    for r in rows:
        extra = ""
        if r["status"] == "quarantined":
            extra = f"  隔離期限 {_fmt(r['quarantine_until'], now)}  理由: {r['quarantine_reason']}"
        elif r["status"] == "fixed":
            extra = f"  直した commit {r['fixed_commit']}"
        lines.append(f"  #{r['id']} [{r['status']}] {CLASS_LABEL.get(r['classification'], r['classification'])}  {r['suite']}  {r['case_count']} 件"
                     f"  担当={r['owner'] or '-'}  最後 {_fmt(r['last_seen'], now)}{extra}")
        lines.append(f"      {r['message'] or '(誤りの文なし)'}")
        for case_id in json.loads(r["case_ids"] or "[]")[:3]:
            lines.append(f"      例: {case_id}")
        if r["note"]:
            lines.append(f"      メモ: {r['note']}")
    return "\n".join(lines)


def _artifacts(conn: sqlite3.Connection, run_id: str | None, case_ids: list[str]) -> list[dict]:
    if not run_id:
        return []
    marks = ",".join("?" * len(case_ids))
    rows = conn.execute(f"SELECT id, kind, path, case_id FROM artifacts WHERE run_id=? AND (case_id IS NULL{' OR case_id IN (' + marks + ')' if case_ids else ''}) ORDER BY id LIMIT 12",
                        (run_id, *case_ids)).fetchall()
    return [{"id": r["id"], "kind": r["kind"], "path": r["path"], "case_id": r["case_id"]} for r in rows]


def status(conn: sqlite3.Connection, *, repo: str = "", store: str = "", now: float | None = None) -> dict:
    """`tests status --json`。最新の実行・新しい失敗・揺れの上位・期限の近い／切れた隔離・3 日動かない失敗。ControlDeck の診断・ホームが読む。"""
    now = time.time() if now is None else now

    def item(row: sqlite3.Row) -> dict:
        ids = json.loads(row["case_ids"] or "[]")
        return {"id": row["id"], "suite": row["suite"], "status": row["status"], "classification": row["classification"],
                "message": row["message"], "case_ids": ids[:5], "case_count": row["case_count"], "owner": row["owner"], "note": row["note"],
                "quarantine_until": row["quarantine_until"], "quarantine_reason": row["quarantine_reason"], "first_seen": row["first_seen"],
                "last_seen": row["last_seen"], "moved_at": row["moved_at"], "last_run_id": row["last_run_id"], "branch": row["branch"],
                "flaky_count": row["flaky_count"], "seen_count": row["seen_count"], "reopen_count": row["reopen_count"],
                "artifacts": _artifacts(conn, row["last_run_id"], ids[:5])}

    runs = []
    for suite in [r[0] for r in conn.execute("SELECT DISTINCT suite FROM runs WHERE COALESCE(kind,'run')='run'")]:
        r = conn.execute("SELECT * FROM runs WHERE suite=? AND COALESCE(kind,'run')='run' ORDER BY started DESC LIMIT 1", (suite,)).fetchone()
        runs.append({"run_id": r["run_id"], "suite": suite, "branch": r["branch"], "commit": (r["commit_sha"] or "")[:10], "actor": r["actor"],
                     "started": r["started"], "duration": r["duration"], "outcome": r["outcome"], "total": r["total"], "passed": r["passed"],
                     "failed": r["failed"], "skipped": r["skipped"], "flaky": r["flaky"]})
    runs.sort(key=lambda x: x["started"] or 0, reverse=True)
    opened = [r for r in conn.execute("SELECT * FROM failures WHERE status!='fixed'")]
    new_failures = [item(r) for r in opened if r["classification"] in ("new_here", "unknown") and r["status"] in ("new", "triaged")]
    flaky = [item(r) for r in sorted((r for r in conn.execute("SELECT * FROM failures WHERE flaky_count>0 AND status!='fixed'")),
                                      key=lambda r: -r["flaky_count"])[:10]]
    quarantined = [r for r in opened if r["status"] == "quarantined"]
    expired = [item(r) for r in quarantined if (r["quarantine_until"] or 0) < now]
    expiring = [item(r) for r in quarantined if 0 <= (r["quarantine_until"] or 0) - now <= EXPIRING_DAYS * DAY]
    stalled = [item(r) for r in opened if r["status"] in ("new", "triaged") and now - (r["moved_at"] or now) > STALL_DAYS * DAY
               and not ((r["last_pass"] or 0) >= (r["last_seen"] or 0) and r["last_pass"])]
    return {"generated_at": now, "repo": repo, "store": store, "runs": runs, "latest_run": runs[0] if runs else None,
            "open_failures": len(opened), "new_failures": new_failures, "flaky_top": flaky, "quarantine_expired": expired,
            "quarantine_expiring": expiring, "stalled": stalled, "pending_base": pending(conn),
            "gate_clean": not (new_failures or expired)}
