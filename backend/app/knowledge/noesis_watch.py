"""Noesis の見張り（ウォッチリスト）の「変化・食い違い」を 1 日 1 回まとめて ControlDeck の通知へ 1 行で知らせる（調査 2026-12-01 の段 2・案 B）。**LLM は呼ばない**（規則と差分だけ）。

守る資料（AGENTS.md「守るデータ」・案 H）: 見張りの一覧・好み・調査の記録は「何を追っているか」自体が利用者のアイデアを映す。だから
- 見張りの一覧を引くのはこのモジュール（ローカルの定期の仕事）だけ。MCP の道具（noesis_changes）は物を指定して引くだけで、見張りを引かない（cloud の相手へ出さない）。
- クラウドの LLM・外のサービスへは何も渡さない。通知の文は **件数だけ**（物の名前を載せない。Web Push は Apple・Google の中継を通る）。名前を含む中身は、手元の状態ファイル
  `data_dir/news/noesis-watch.json`（0600）に置き、管理権限の API（GET /api/news/hub/watch）でだけ読める。
- ハブへ読む API だけ・confidential=false（公開の区分）。区分が public でない物は落とす。

うるさくならないまとめ方:
- **1 日 1 回**（既定 07:00 以降の最初の見張りの周回）。1 回の通知は 1 行（「変化 N 件・食い違い M 件」）。
- **同じものは 1 度だけ**: 通知した項目（主張・関係・出来事・版・変化点・食い違いの組）を物ごとに覚え、次の日は新しい項目だけ数える。新しい項目が 0 なら通知しない。
- 起点は読むだけ（ハブの「前回見た」は進めない＝利用者の画面の操作を奪わない）。覚えた項目は 60 日で捨てる。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta

from app.news import hub_link, hub_route

logger = logging.getLogger("control_deck.knowledge.noesis_watch")

HEADERS = {"X-Requested-With": "Noesis"}
DIGEST_HOUR = 7          # この時刻以降の最初の周回で 1 日 1 回
CHECK_SECONDS = 1800.0   # 周回の確認の間隔（状態ファイルを毎分読まない）
KEEP_DAYS = 60
TIMEOUT = 15.0
LINES_MAX = 20           # 状態ファイルに残す 1 日の行の上限
NOTIFY_KIND = "noesis_watch"
_lock = threading.Lock()
_last_check = [0.0]


def _path():
    from app.config import data_dir

    p = data_dir() / "news"
    p.mkdir(parents=True, exist_ok=True)
    return p / "noesis-watch.json"


def load_state() -> dict:
    try:
        raw = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    return {"last_day": str(raw.get("last_day") or ""), "seen": raw.get("seen") if isinstance(raw.get("seen"), dict) else {}, "last": raw.get("last") if isinstance(raw.get("last"), dict) else {}}


def save_state(state: dict) -> None:
    from app.jsonfile import write_json

    write_json(_path(), state, indent=None)


def _keys_of_changes(item: dict) -> list[str]:
    """物の変化の項目の安定した識別子（同じ項目は日が変わっても同じ）。"""
    keys = [f"c{c['id']}" for c in item.get("claims") or [] if c.get("id")]
    keys += [f"r{r['id']}" for r in item.get("relations") or [] if r.get("id")]
    keys += [f"e{e['id']}" for e in item.get("events") or [] if e.get("id")]
    keys += [f"v{v.get('doc')}" for v in item.get("versions") or [] if v.get("doc")]
    keys += [f"m{m.get('metric')}|{m.get('cond', '')}|{m.get('at')}|{m.get('value')}" for m in item.get("metrics") or []]
    keys += [f"p{p.get('line')}" for p in item.get("change_points") or [] if p.get("line")]
    return keys


def _keys_of_conflicts(item: dict) -> list[str]:
    out = []
    for g in item.get("groups") or []:
        values = sorted({str(e.get("value")) for e in g.get("entries") or []})
        out.append(f"x{g.get('kind')}|{g.get('metric')}|{'|'.join(values)}")
    return out


def _read(path: str) -> dict:
    reply = hub_route.read("GET", path, headers=HEADERS, timeout=TIMEOUT, params={"format": "json", "confidential": "false"})
    return reply if isinstance(reply, dict) else {}


def collect(state: dict, today: str) -> dict:
    """見張りの物の新しい変化・食い違いを数える（まだ通知していない項目だけ）。state["seen"] を更新して返す。
    戻り値: {"changes": 件, "conflicts": 組, "things": [{"id","name","changes","conflicts"}]}（物の名前は手元の状態ファイルだけに置く）。"""
    seen: dict = state["seen"]
    per: dict[int, dict] = {}

    def add(thing: dict, kind: str, keys: list[str]) -> None:
        tid = int(thing.get("id") or 0)
        if not tid or str(thing.get("sensitivity") or "public") != "public":
            return
        known = seen.setdefault(str(tid), {})
        new = [k for k in keys if k not in known]
        for k in new:
            known[k] = today
        if new:
            row = per.setdefault(tid, {"id": tid, "name": str(thing.get("name") or ""), "changes": 0, "conflicts": 0})
            row[kind] += len(new)

    for item in _read("/watch/changes").get("items") or []:
        if not item.get("quiet"):
            add(item.get("thing") or {}, "changes", _keys_of_changes(item))
    try:
        conflicts = _read("/watch/conflicts")
    except hub_link.HubError as exc:
        if exc.status not in (404, 405):      # 古いハブは食い違いの API が無い。変化だけ知らせる
            raise
        conflicts = {}
    for item in conflicts.get("items") or []:
        add(item.get("thing") or {}, "conflicts", _keys_of_conflicts(item))
    cutoff = (datetime.fromisoformat(today) - timedelta(days=KEEP_DAYS)).date().isoformat()
    for tid in list(seen):
        seen[tid] = {k: d for k, d in seen[tid].items() if d >= cutoff}
        if not seen[tid]:
            del seen[tid]
    things = sorted(per.values(), key=lambda r: -(r["changes"] + r["conflicts"]))
    return {"changes": sum(r["changes"] for r in things), "conflicts": sum(r["conflicts"] for r in things), "things": things}


def title_of(found: dict) -> str:
    parts = [f"変化 {found['changes']} 件" if found["changes"] else "", f"食い違い {found['conflicts']} 組" if found["conflicts"] else ""]
    return "Noesis の見張り: " + "・".join(p for p in parts if p)


def run_once(now: datetime | None = None, *, notify: bool = True) -> dict:
    """1 日分のまとめ。ハブがつながっていなければ何もしない。通知は新しい項目があるときだけ・件数だけの 1 行。"""
    now = now or datetime.now()
    today = now.date().isoformat()
    if not hub_link.ready():
        return {"skipped": "not_linked"}
    with _lock:
        state = load_state()
        found = collect(state, today)
        state["last_day"] = today
        if found["things"]:
            state["last"] = {"day": today, "changes": found["changes"], "conflicts": found["conflicts"], "things": found["things"][:LINES_MAX]}
        save_state(state)
    sent = False
    if notify and (found["changes"] or found["conflicts"]):
        from app.alerts.events import notify_event

        notify_event(NOTIFY_KIND, title=title_of(found), body=f"見張りの {len(found['things'])} 件に新しい動きがありました（中身は News の「変化」で）", url="/news?tab=changes",
                     permission="settings.manage", tag=f"noesis-watch-{today}")      # 物の名前は載せない
        sent = True
    return {"skipped": "", "day": today, "notified": sent, "changes": found["changes"], "conflicts": found["conflicts"], "things": len(found["things"])}


def digest_view() -> dict:
    """手元の最新のまとめ（物の名前を含む。管理権限の API だけが返す）。"""
    state = load_state()
    return {"last_day": state["last_day"], "last": state["last"]}


def due(now: datetime, state: dict) -> bool:
    return now.hour >= DIGEST_HOUR and state["last_day"] != now.date().isoformat()


async def tick() -> None:
    """見張り（news/hub_sync.tick が 1 分ごとに呼ぶ）。30 分に 1 回だけ状態を見て、その日の分が未なら 1 回まとめる。失敗は握る。"""
    now_m = time.monotonic()
    if now_m - _last_check[0] < CHECK_SECONDS:
        return
    _last_check[0] = now_m
    try:
        if not due(datetime.now(), load_state()):
            return
        result = await asyncio.to_thread(run_once)
        if result.get("notified"):
            logger.info("Noesis の見張りを知らせました: %s", {k: result[k] for k in ("changes", "conflicts", "things")})
    except Exception:  # noqa: BLE001 - 1 回の失敗で見張りを止めない（次の周回でやり直す）
        logger.exception("Noesis の見張りのまとめに失敗しました")
