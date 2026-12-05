"""関門とマージの出来事を、サーバー側から板（outcome）へ自動で書く（段 1 の残り・利用者の決定「日々の承認は 0」）。

- 源は既にある関門の記録（`maintenance/dev_metrics.read_gate_runs` が読む `~/.local/share/controldeck-gate/q-*.log`）。**関門の台本（queue.sh・gate.sh）には触らない**。
  ここは記録を読むだけで、1 分ごとの news_loop から呼ばれる（記録のファイルが変わっていなければ読まない・何も無ければ通信しない）。
- 書くのは送り箱（outbox.enqueue）。uid は PR 番号と開始時刻から決まる（`gate-<PR>-<時刻>`・`merged-<PR>`・`pmf-<元>-<直し>`）ので、何度読んでも 1 件（Noesis も同じ uid を 2 回入れない）。
  事象: gate_attempt（合否と理由）・merged（関門の記録に MERGED が出た）・post_merge_fix（マージ後 7 日以内に同じファイルを直した PR。gh の読み取りを 6 時間に 1 回だけ）。
- 本文は PR 番号・合否・短い理由だけ（ログの本体は書かない）。理由は秘密らしい値を落とす。ControlDeck は公開リポジトリなので区分は public。
- Noesis で outcome の gate_attempt・merged・post_merge_fix を書けるのは gate の権限のある機械だけ。権限が無い間は「死んだ手紙」になるので、6 時間に 1 回、権限が理由の死んだ手紙を送り直す（権限を与えたあとに自然に届く）。
- 初めて動くときの遡りは直近 14 日まで（古い記録で板を埋めない）。
"""
from __future__ import annotations

import logging
import re
import shutil
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from app.board import guard, outbox
from app.board.pitfalls import pr_work
from app.maintenance import dev_metrics

logger = logging.getLogger("control_deck.board.events")

BACKFILL_DAYS = 14
SLOW_SECONDS = 6 * 3600
REASON_CHARS = 160
_FLAKY = re.compile(r"揺れ\s*(\d+)")
_state: dict = {"mtime": 0.0, "slow_at": 0.0}


def gate_dir() -> Path:
    return dev_metrics.DEFAULT_GATE_DIR


def _author() -> dict:
    return {"cli": "controldeck", "role": "gate"}


def _post(uid: str, body: dict, pr: int, ts: str) -> dict:
    body = {**body, "work": pr_work(pr)}      # まとめの鍵（Noesis の板が 1 つの PR を 1 スレッドにする）
    return {"uid": uid, "kind": "outcome", "sens": "public", "schema_v": 1, "author": _author(), "body": body, "refs": [f"pr#{pr}"], "task_uid": None, "thread": "", "ts": ts}


def _reason(text: str) -> str:
    text = " ".join((text or "").split())[:REASON_CHARS]
    try:
        guard.check_secret([text])
    except guard.Refused:
        return "（秘密らしい値を含むため省略）"
    return text


def gate_posts(runs: list[dev_metrics.GateRun], since: datetime) -> list[dict]:
    """関門の記録から書く投稿を作る（純粋な関数）。since より前は捨てる。"""
    out: list[dict] = []
    for r in runs:
        if r.at < since:
            continue
        ts = r.at.strftime("%Y-%m-%dT%H:%M:%SZ")
        stamp = r.at.strftime("%Y%m%d%H%M")
        body = {"event": "gate_attempt", "pr": r.pr, "passed": r.verdict == "pass", "verdict": r.verdict, "reason": _reason(r.reason)}
        m = _FLAKY.search(r.reason or "")
        if m:
            body["flaky"] = int(m.group(1))      # 揺れの件数（Noesis は「関門: 不合格（揺れ N 件）」と読む）
        out.append(_post(f"gate-{r.pr}-{stamp}", body, r.pr, ts))
        if r.state == "MERGED":
            out.append(_post(f"merged-{r.pr}", {"event": "merged", "pr": r.pr}, r.pr, ts))
    return out


def post_merge_fix_posts(prs: list[dict]) -> list[dict]:
    """マージ後の直し（元の PR → 直しの PR）を、dev_metrics と同じ決まりで結ぶ。"""
    now = datetime.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    titles = {p["number"]: _reason(str(p.get("title") or ""))[:90] for p in prs or []}
    return [_post(f"pmf-{orig}-{fix}", {"event": "post_merge_fix", "pr": orig, "fix_pr": fix, **({"title": titles[orig]} if titles.get(orig) else {})}, orig, now)
            for orig, fixes in dev_metrics.link_post_merge_fixes(prs).items() for fix in fixes]


def emit_gate() -> int:
    """関門の記録が変わっていれば読んで送り箱へ。新しく入れた件数を返す。"""
    d = gate_dir()
    try:
        mtime = max((p.stat().st_mtime for p in d.glob("q-*.log")), default=0.0)
    except OSError:
        return 0
    if mtime <= _state["mtime"]:
        return 0
    runs = dev_metrics.read_gate_runs(d)
    n = sum(1 for p in gate_posts(runs, datetime.now() - timedelta(days=BACKFILL_DAYS)) if outbox.enqueue(p))
    _state["mtime"] = mtime
    return n


def emit_post_merge_fixes(fetch=None) -> int:
    """直近のマージ済み PR から、マージ後の直しを送り箱へ（gh の読み取り・6 時間に 1 回）。gh が無い・失敗のときは何もしない。"""
    if fetch is None:
        if not shutil.which("gh"):
            return 0
        fetch = dev_metrics.fetch_merged_prs
    try:
        prs = fetch(dev_metrics.DEFAULT_REPO, date.today() - timedelta(days=BACKFILL_DAYS + dev_metrics.POST_MERGE_DAYS))
    except Exception as exc:  # noqa: BLE001
        logger.warning("マージ済み PR を読めませんでした（次の回に再試行）: %s", str(exc)[:120])
        return 0
    return sum(1 for p in post_merge_fix_posts(prs) if outbox.enqueue(p))


async def tick() -> None:
    import asyncio

    if not gate_dir().is_dir():      # 関門を持たない機械（本番など）では何もしない
        return
    await asyncio.to_thread(emit_gate)
    now = time.monotonic()
    if now - _state["slow_at"] >= SLOW_SECONDS or not _state["slow_at"]:
        _state["slow_at"] = now
        await asyncio.to_thread(emit_post_merge_fixes)
        await asyncio.to_thread(outbox.requeue_dead, "権限")
