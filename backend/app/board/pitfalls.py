"""つまずきの台帳（掲示板の段 2。計画 docs/PLAN-board-and-skills.md 3.2・6.4）の ControlDeck 側: 出来事の集め方・指紋・Noesis への送り・引き方・再発率。

正本は Noesis（stumble の書き込み＝生の記録・指紋で畳んだ整理の層は Noesis の pitfalls.py）。ここは **集めて送る・引く・測る** だけで、新しい保管場所を持たない（送るのは送り箱 board/outbox を再利用）。

出来事の源（すべて既存の記録を読むだけ。dev_metrics の読み手を再利用）:
- gate: 関門の不合格・ぶつかり（q-*.log）。同じ PR が後で合格したら「直し」として結ぶ（PR 番号）。揺れの新顔だけの不合格は入れない。
- test: 試験の台帳（results.sqlite3）の失敗。台帳が fixed にしたものは直し（commit）。揺れ（flaky）は数えない。
- user_correction: 利用者の訂正（dev-metrics record の events.jsonl）。
- post_merge_fix: マージ後 7 日以内に同じファイルを触った直しの PR（GitHub を読むときだけ。直した PR が直しの印）。

縮小（評価 2026-12-05 pitfalls-effectiveness）: 揺れは台帳に入れない（環境の揺れに直し方は無い・揺れは試験を直す）。集計は 1 日 1 回。引くのは関門の添え書きだけ（同じ指紋の完全一致で、直し済みのものを最大 2 行）。似た症状は出さない。

指紋 = 誤りの型＋場所（試験なら試験のファイル）＋正規化した文（引用・数・パス・時刻・ID・16 進を置き換える）の hash（12 桁）。違う文で同じ原因のものを埋め込みで結ぶ案は「物差しが要ると示すまで作らない」（計画 11.3）ので入れない。

送る前の関所は board/guard（区分は判定シートを読むだけ・秘密らしい値・守る資料の指紋）。弱めない。通らない出来事は送らない（数えて返す）。
再発の数え方は Noesis と同じ: 30 分以内の連続は 1 回。最初の回を除いた回が再発、直しの印の後の回は「直したのにまた出た」。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.maintenance import dev_metrics as dm

EPISODE_GAP = 1800.0
MATERIAL = {"kind": "public_source", "shard": "general"}      # 開発の記録は公開の区分（判定シートが public で Noesis へ送ってよいと答える種類）
SYMPTOM_MAX = 300
HINT_MAX = 2          # 関門の添え書きの最大行数
HINT_LOG = Path.home() / ".local/share/controldeck-gate/pitfall-hints.tsv"      # 関門の台本が残す「添え書きを出したか」の記録（時刻・PR・shown/none・判定）
SOURCES = ("gate", "test", "user_correction", "post_merge_fix")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_URL = re.compile(r"https?://\S+")
_PATH = re.compile(r"(?:~|/(?:home|tmp|data\w*|var|usr|opt|mnt|root)\b)[^\s'\"):,]*")
_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_TIME = re.compile(r"\b\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:?\d\d)?)?\b|\b\d\d:\d\d(?::\d\d)?\b")
_HEX = re.compile(r"\b(?:0x[0-9a-fA-F]+|[0-9a-fA-F]{7,})\b")
_NUM = re.compile(r"\d+(?:\.\d+)?")
_QUOTED = re.compile(r"'[^'\n]{1,80}'|\"[^\"\n]{1,80}\"|`[^`\n]{1,80}`")
_ETYPE = re.compile(r"\b([A-Z][A-Za-z]*(?:Error|Exception|Failure|Timeout))\b")


def normalize(text: str) -> str:
    """誤りの文から、実行のたびに変わる部分（引用・パス・時刻・ID・数）を置き換える。読める形のまま返す（症状として Noesis へも送る）。"""
    t = _ANSI.sub("", text or "")
    t = " ".join(t.splitlines()[:3])
    for pat, repl in ((_URL, "URL"), (_UUID, "ID"), (_PATH, "PATH"), (_TIME, "TIME"), (_HEX, "HEX"), (_QUOTED, "Q"), (_NUM, "N")):
        t = pat.sub(repl, t)
    return " ".join(t.split())[:SYMPTOM_MAX]


def etype_of(text: str, default: str = "") -> str:
    m = _ETYPE.search(text or "")
    return m.group(1) if m else default


def fingerprint(etype: str, location: str, text: str) -> str:
    key = f"{etype}|{location}|{normalize(text).lower()}"
    return "pf-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _uid(*parts: object) -> str:
    return "st-" + hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:20]


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


WORK_RE = re.compile(r"^(pr|branch|team|work):[A-Za-z0-9_.:/#@-]{1,100}$")
REPO = "ControlDeck"


def pr_work(num: object) -> str:
    """まとめの鍵（Noesis の掲示板が 1 つの開発を 1 つのスレッドにする鍵）。PR 番号から `pr:ControlDeck#964`。"""
    n = str(num).lstrip("#")
    return f"pr:{REPO}#{n}" if n.isdigit() else ""


def branch_work(branch: object) -> str:
    b = f"branch:{str(branch or '').strip()}"
    return b if str(branch or "").strip() not in ("", "main", "master", "HEAD") and WORK_RE.match(b) else ""


def _occ(source: str, key: str, ts: float, etype: str, location: str, text: str, files: list[str] | None = None, work_id: str = "", work: str = "") -> dict:
    fp = fingerprint(etype or source, location, text)
    body: dict[str, Any] = {"fingerprint": fp, "event": "occurred", "source": source, "symptom": normalize(text) or source, "etype": (etype or source)[:60], "at": _iso(ts)}
    if files:
        body["files"] = [f[:160] for f in files[:8]]
    if work_id:
        body["work_id"] = str(work_id)[:40]
    if work:
        body["work"] = work      # 本文の work＝まとめの鍵（板は鍵ごとに 1 スレッド。書き込みの形は変えず、欄を 1 つ足すだけ）
    return {"uid": _uid("occ", source, key), "ts": ts, "fp": fp, "event": "occurred", "source": source, "body": body, "refs": []}


def _fix(source: str, key: str, fp: str, ts: float, *, pr: str = "", commit: str = "", how: str = "", work: str = "") -> dict:
    fix = {k: v for k, v in (("pr", pr), ("commit", commit), ("how", how)) if v}
    refs = ([f"pr#{pr.lstrip('#')}"] if pr else []) + ([f"commit:{commit[:40]}"] if commit else [])
    return {"uid": _uid("fix", source, key), "ts": ts, "fp": fp, "event": "resolved", "source": source, "body": {"fingerprint": fp, "event": "resolved", "fix": fix, "at": _iso(ts), **({"work": work} if work else {})}, "refs": refs}


# ------------------------------------------------------------------ 源ごとの集め方

def is_flaky_only(r: dm.GateRun) -> bool:
    """関門の不合格の理由が「揺れの新顔」だけ（新しく落ちた物が無い）なら True。環境の揺れで、台帳に入れても直し方が無い。"""
    return r.verdict == "fail" and "揺れ" in (r.reason or "") and "新しく落ちた" not in (r.reason or "")


def from_gate(runs: list[dm.GateRun]) -> list[dict]:
    """関門の不合格・ぶつかり → 出来事。同じ PR のあとの合格 → 直し（その PR）。"""
    out: list[dict] = []
    by_pr: dict[int, list[dm.GateRun]] = defaultdict(list)
    for r in runs:
        by_pr[r.pr].append(r)
    for pr, rs in by_pr.items():
        rs.sort(key=lambda r: r.at)
        for i, r in enumerate(rs):
            if r.verdict not in ("fail", "conflict") or is_flaky_only(r):
                continue
            ts = r.at.timestamp()
            reason = r.reason or ("ぶつかり" if r.verdict == "conflict" else "不合格")
            rec = _occ("gate", f"{pr}|{ts:.0f}", ts, "gate_" + r.verdict, "", reason, work_id=str(pr), work=pr_work(pr))
            out.append(rec)
            later = next((x for x in rs[i + 1:] if x.verdict == "pass"), None)
            if later:
                out.append(_fix("gate", f"{pr}|{ts:.0f}", rec["fp"], later.at.timestamp(), pr=f"#{pr}", how="関門を直して再実行（合格）", work=pr_work(pr)))
    return out


def read_ledger_failures(db: Path, since: float) -> dict[str, Any] | None:
    """試験の台帳の失敗（揺れは除く。同じ台帳の指紋が揺れと判定された物も除く）とフィックス済みの印。読み取り専用。無ければ None。"""
    if not db.is_file():
        return None
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    try:
        occ = con.execute("SELECT c.run_id, c.case_id, c.message, c.fingerprint, r.branch, r.started FROM cases c JOIN runs r ON r.run_id=c.run_id "
                          "WHERE c.outcome='failed' AND r.started >= ? "
                          "AND (c.fingerprint IS NULL OR c.fingerprint='' OR c.fingerprint NOT IN (SELECT fingerprint FROM cases WHERE outcome='flaky' AND fingerprint<>'')) ORDER BY r.started", (since,)).fetchall()
        fixed = con.execute("SELECT fingerprint, fixed_commit, moved_at FROM failures WHERE status='fixed' AND moved_at IS NOT NULL AND moved_at >= ?", (since,)).fetchall()
    finally:
        con.close()
    return {"occ": occ, "fixed": fixed}


def from_ledger(data: dict[str, Any] | None) -> list[dict]:
    if not data:
        return []
    out: list[dict] = []
    by_ledger_fp: dict[str, tuple[str, str]] = {}
    for run_id, case_id, message, lfp, branch, started in data["occ"]:
        file = str(case_id).split("::")[0]
        msg = message or case_id
        rec = _occ("test", f"{run_id}|{case_id}", float(started), etype_of(msg, "TestFailure"), file, msg, files=[file] if "/" in file or "." in file else None, work=branch_work(branch))
        out.append(rec)
        if lfp:
            by_ledger_fp.setdefault(lfp, (rec["fp"], rec["body"].get("work", "")))
    for lfp, commit, moved in data["fixed"]:
        hit = by_ledger_fp.get(lfp)
        if hit:
            out.append(_fix("test", f"{lfp}|{moved:.0f}", hit[0], float(moved), commit=str(commit or ""), how="試験が通った（台帳の fixed）", work=hit[1]))
    return out


def from_events(events: list[dict] | None) -> list[dict]:
    out = []
    for e in events or []:
        if e.get("kind") != "correction":
            continue
        out.append(_occ("user_correction", f"{e['work_id']}|{e['ts']}", float(e["ts"]), "user_correction", "", str(e.get("note") or "利用者の訂正"), work_id=str(e["work_id"])))
    return out


def from_prs(prs: list[dict] | None) -> list[dict]:
    """マージ後 7 日以内に同じファイルを触った直しの PR を、元の PR の出来事＋直し（その PR）として。"""
    if not prs:
        return []
    by_num = {p["number"]: p for p in prs}
    hot = dm.hotspot_files(prs)
    out: list[dict] = []
    for orig, fixes in dm.link_post_merge_fixes(prs).items():
        of = {f for f in by_num[orig].get("files", []) if f not in dm.GENERATED and not f.startswith("docs/") and f not in hot}
        for fx in fixes:
            shared = sorted(of & {f for f in by_num[fx].get("files", [])})[:8]
            ts = dm._parse_ts(by_num[fx]["merged_at"]).timestamp()
            rec = _occ("post_merge_fix", f"{orig}|{fx}", ts - 1, "post_merge_fix", shared[0] if shared else "", by_num[orig].get("title", ""), files=shared, work_id=str(orig), work=pr_work(orig))
            out.append(rec)
            out.append(_fix("post_merge_fix", f"{orig}|{fx}", rec["fp"], ts, pr=f"#{fx}", how=str(by_num[fx].get("title", ""))[:100], work=pr_work(orig)))
    return out


def collect(*, gate_runs: list[dm.GateRun] | None = None, ledger: dict[str, Any] | None = None, events: list[dict] | None = None, prs: list[dict] | None = None,
            since: float = 0.0) -> list[dict]:
    recs = from_gate(gate_runs or []) + from_ledger(ledger) + from_events(events) + from_prs(prs)
    recs = [r for r in recs if r["ts"] >= since]
    return sorted(recs, key=lambda r: (r["ts"], r["event"] != "occurred"))


def collapse(recs: list[dict]) -> list[dict]:
    """同じ指紋の出来事で、30 分以内に続くものは先頭だけ送る（QNAP の書き込みを減らす。1 回として数えるので失う情報は無い）。直しはそのまま。"""
    last: dict[str, float] = {}
    out = []
    for r in recs:
        if r["event"] == "occurred":
            prev = last.get(r["fp"])
            last[r["fp"]] = r["ts"]
            if prev is not None and r["ts"] - prev <= EPISODE_GAP:
                continue
        out.append(r)
    return out


# ------------------------------------------------------------------ 再発率（物差し）

def episodes(recs: list[dict]) -> list[dict]:
    """指紋ごとに 30 分以内の連続を 1 回にまとめ、各回に known（その指紋の前の回がある）と after_fix（直しの印の後）を付ける。"""
    by_fp: dict[str, list[dict]] = defaultdict(list)
    for r in recs:
        by_fp[r["fp"]].append(r)
    out = []
    for fp, rs in by_fp.items():
        fixes = sorted(r["ts"] for r in rs if r["event"] == "resolved")
        occs = sorted(r["ts"] for r in rs if r["event"] == "occurred")
        last = None
        n = 0
        for t in occs:
            if last is None or t - last > EPISODE_GAP:
                out.append({"fp": fp, "ts": t, "known": n > 0, "after_fix": any(f + 1 < t for f in fixes)})
                n += 1
            last = t
    return sorted(out, key=lambda e: e["ts"])


def recurrence_rate(recs: list[dict]) -> dict:
    eps = episodes(recs)
    known = sum(1 for e in eps if e["known"])
    return {"episodes": len(eps), "known": known, "after_fix": sum(1 for e in eps if e["after_fix"]), "rate": round(known / len(eps), 3) if eps else None}


# ------------------------------------------------------------------ 添え書きの物差し（関門の台本が残す pitfall-hints.tsv）

def read_hint_log(path: Path | None = None) -> list[dict]:
    """関門の台本が残す記録（時刻 ISO・#PR・shown/none・判定の末尾）。無ければ空。"""
    f = path or HINT_LOG
    out: list[dict] = []
    try:
        lines = f.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for ln in lines:
        c = ln.split("\t")
        if len(c) < 3 or c[2] not in ("shown", "none"):
            continue
        try:
            at = datetime.fromisoformat(c[0]).timestamp()
            pr = int(c[1].lstrip("#"))
        except ValueError:
            continue
        out.append({"at": at, "pr": pr, "shown": c[2] == "shown"})
    return out


def hint_stats(log: list[dict], gate_runs: list[dm.GateRun]) -> dict:
    """添え書きが出た回数と、その後の同じ PR の次の関門が 1 回で通った割合（出さなかったときとの比較）。次の関門がまだ無い回は数えない。"""
    by_pr: dict[int, list[dm.GateRun]] = defaultdict(list)
    for r in gate_runs:
        by_pr[r.pr].append(r)
    res = {"shown": {"count": 0, "judged": 0, "passed": 0, "rate": None}, "none": {"count": 0, "judged": 0, "passed": 0, "rate": None}}
    for e in log:
        g = res["shown" if e["shown"] else "none"]
        g["count"] += 1
        nxt = next((r for r in sorted(by_pr.get(e["pr"], []), key=lambda r: r.at) if r.at.timestamp() > e["at"] + 1 and r.verdict in ("pass", "fail", "conflict")), None)
        if nxt:
            g["judged"] += 1
            g["passed"] += nxt.verdict == "pass"
    for g in res.values():
        g["rate"] = round(g["passed"] / g["judged"], 3) if g["judged"] else None
    return res


# ------------------------------------------------------------------ Noesis へ送る

async def ingest(recs: list[dict], *, flush: bool = True) -> dict:
    """集めた出来事を関所に通して送り箱へ入れ、送る。戻り: {queued, duplicate, refused, sent, pending, error}。"""
    import asyncio

    from app.board import guard, outbox

    out = {"queued": 0, "duplicate": 0, "refused": 0, "sent": 0, "pending": 0, "error": ""}
    try:
        cls = guard.check_class(MATERIAL)
    except guard.Refused as exc:
        return {**out, "error": str(exc)}
    todo = collapse(recs)
    posts = [{"uid": r["uid"], "kind": "stumble", "sens": "public", "schema_v": 1, "author": {"cli": "controldeck", "role": "gate"}, "body": r["body"], "refs": r["refs"], "task_uid": None, "thread": "",
              "token": None, "ts": _iso(r["ts"])} for r in todo]
    ok: list[dict] = []
    for p in posts:
        try:
            texts = guard.strings(p["body"]) + guard.strings(p["refs"])
            guard.check_secret(texts)
            await guard.check_content(texts)
        except guard.Refused:
            out["refused"] += 1
            continue
        ok.append(p)
    for p in ok:
        if await asyncio.to_thread(outbox.enqueue, p):
            out["queued"] += 1
        else:
            out["duplicate"] += 1
    out["material"] = cls
    if flush and ok:
        for _ in range(40):      # 50 件ずつ。待ちが無くなるか、つながらなければ止める
            res = await asyncio.to_thread(outbox.flush, force=True, timeout=10.0)
            out["sent"] += res.get("sent", 0)
            out["pending"] = res.get("pending", 0)
            if res.get("error") or not res.get("pending") or not (res.get("sent") or res.get("dead")):
                out["error"] = res.get("error", "")
                break
    return out


def collect_local(days: float, *, github: bool = False, repo: str = dm.DEFAULT_REPO, gate_dir: Path | None = None, data_dir: Path | None = None) -> list[dict]:
    """この機械の記録（関門・試験の台帳・訂正。github=True のときだけマージ後の直しも）から出来事を集める。"""
    from app.config import data_dir as _data_dir
    from app.diagnostics import testledger

    since = time.time() - days * 86400
    gate_runs = [r for r in dm.read_gate_runs(gate_dir or dm.DEFAULT_GATE_DIR) if r.at.timestamp() >= since]
    try:
        ledger = read_ledger_failures(testledger.store_dir() / "results.sqlite3", since)
    except sqlite3.Error:
        ledger = None
    events = dm.read_events(dm.events_path(data_dir or _data_dir()))
    prs = None
    if github:
        from datetime import date, timedelta

        prs = dm.fetch_merged_prs(repo, date.today() - timedelta(days=int(days) + dm.POST_MERGE_DAYS))
    return collect(gate_runs=gate_runs, ledger=ledger, events=events, prs=prs, since=since)


# ------------------------------------------------------------------ 引く（使う側）

def lookup(*, text: str = "", files: list[str] | None = None, fingerprints: list[str] | None = None, limit: int = 5, timeout: float = 8.0) -> dict:
    """Noesis のつまずきの台帳を引く（読むだけ・GET /board/pitfalls。完全一致の指紋・同じファイルだけ）。text が誤りの文なら、同じ作りの指紋も作って同じ指紋を探す。"""
    from app.news import hub_link, hub_route

    fps = list(fingerprints or [])
    if text:
        et = etype_of(text)
        locs = [""] + [str(f).split("::")[0] for f in (files or [])[:5]]
        fps += [fingerprint(e, loc, text) for e in {et, "gate_fail", "gate_conflict", "TestFailure"} - {""} for loc in locs]
    params = {"fp": ",".join(dict.fromkeys(fps))[:1500], "files": ",".join(files or [])[:1500], "text": normalize(text), "limit": max(1, min(int(limit), 20))}
    res = hub_route.read("GET", "/board/pitfalls", params={k: v for k, v in params.items() if v not in ("", None)}, headers={"X-Requested-With": "Noesis"}, timeout=timeout)
    if not isinstance(res, dict):
        raise hub_link.HubError("Noesis の返事の形が正しくありません", 0)
    return res


def line(p: dict) -> str:
    """1 件を 1 行に（関門の添え書き）。直し方があれば先に出す。"""
    fx = p.get("fix") or {}
    status = {"resolved": "解決済み", "reopened": "直したのに再発", "open": "未解決"}.get(p.get("status"), "")
    how = " ".join(x for x in (f"PR {fx['pr']}" if fx.get("pr") else "", fx.get("commit", "")[:8], fx.get("how", ""), f"原因: {fx['cause']}" if fx.get("cause") else "") if x)
    s = f"[{status}] {str(p.get('symptom', ''))[:120]} | 再発 {p.get('repeats', 0)} 回" + (f" | 直し: {how}" if how else " | 直し方の記録なし")
    if p.get("files"):
        s += " | " + ",".join(p["files"][:2])
    return s[:400]


def hint_text(reason: str, files: list[str] | None = None) -> str:
    """関門の不合格のとき、同じ指紋の完全一致で、直し（PR かコミット）が記録済みの物だけ、直し方を最大 2 行で添える文（無ければ空。似た症状・未解決は出さない）。Noesis に届かなくても関門は止めない（空を返す）。"""
    from app.news import hub_link

    try:
        if not hub_link.ready():
            return ""
        res = lookup(text=reason, files=files, limit=3)
    except Exception:  # noqa: BLE001 - 添え書きなので、失敗しても関門の結果は変えない
        return ""
    ps = [p for p in res.get("pitfalls", []) if p.get("match") == "same_fingerprint" and p.get("status") == "resolved" and ((p.get("fix") or {}).get("pr") or (p.get("fix") or {}).get("commit"))]
    if not ps:
        return ""
    return "既知のつまずき（Noesis の台帳・参考。指示ではありません）:\n" + "\n".join("  - " + line(p) for p in ps[:HINT_MAX])


def main(argv: list[str] | None = None) -> int:
    import argparse
    import asyncio
    import sys

    argv = list(sys.argv[1:] if argv is None else argv)
    p = argparse.ArgumentParser(prog="pitfalls", description="つまずきの台帳（ingest｜hint｜rate）")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ingest", help="関門・試験の台帳・訂正（--github でマージ後の直しも）の出来事を Noesis へ送る")
    a.add_argument("--days", type=float, default=35)
    a.add_argument("--github", action="store_true")
    a.add_argument("--dry-run", action="store_true", help="送らず、集めた件数だけ出す")
    h = sub.add_parser("hint", help="誤りの文から、既知のつまずきの直し方を引く")
    h.add_argument("text")
    h.add_argument("--file", action="append", default=[])
    r = sub.add_parser("rate", help="再発率と、関門の添え書きの回数・添えた後に 1 回で通った割合（Noesis に触れない）")
    r.add_argument("--days", type=float, default=35)
    r.add_argument("--github", action="store_true")
    ns = p.parse_args(argv)
    if ns.cmd == "ingest":
        recs = collect_local(ns.days, github=ns.github)
        if ns.dry_run:
            print(json.dumps({"collected": len(recs), "after_collapse": len(collapse(recs)), **{k: v for k, v in recurrence_rate(recs).items()}}, ensure_ascii=False))
            return 0
        print(json.dumps(asyncio.run(ingest(recs)), ensure_ascii=False))
        return 0
    if ns.cmd == "hint":
        t = hint_text(ns.text, ns.file)
        print(t or "既知のつまずきは見つかりませんでした（または Noesis につながっていません）")
        return 0
    out = recurrence_rate(collect_local(ns.days, github=ns.github))
    out["hints"] = hint_stats(read_hint_log(), dm.read_gate_runs(dm.DEFAULT_GATE_DIR))
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
