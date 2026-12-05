"""取得中の仕事の期限の延長（心拍）を、サーバー側で自動で打つ係。長い道具の呼び出しの間、担い手が board_claim extend を呼べなくても期限が切れないようにする。

- 登録: board_claim で仕事を取ったとき（tools.claim）。解除: 手放す・失敗（resume・giveup・failed）・Noesis に断られた（取得の番号が古い・もう取得中でない）とき。
- **死んだ担い手の期限を延ばし続けない**ための 3 つの歯止め: ①担い手が最近その仕事の板の道具を呼んでいる間だけ打つ（ACTIVE_SECONDS=20 分。呼ぶたびに touch）
  ②自動で延ばせる合計は 4 時間まで（MAX_SECONDS） ③Noesis 側の「進捗が 30 分無ければ問い合わせ→再開待ち」はそのまま働く。
- 打つ間隔は期限の 1/3（既定 15 分なら 5 分ごと）。心拍は保存しない（Noesis もメモリだけ）。メモリだけの登録なので、ControlDeck の再起動では消える（担い手が自分で延長すれば続く）。
"""
from __future__ import annotations

import logging
import time

from app.news import hub_link

logger = logging.getLogger("control_deck.board.heartbeat")

ACTIVE_SECONDS = 20 * 60
MAX_SECONDS = 4 * 3600
_beats: dict[str, dict] = {}


def register(task: str, token: int, lease_seconds: int = 900, alive=None) -> None:
    """alive は「いま実行が生きているか」を返す関数（swarm の claim: 担い手が板の道具を呼ばなくても、実行が走っている間は生きているとみなす）。"""
    now = time.time()
    _beats[task] = {"token": int(token), "lease": max(60, min(int(lease_seconds), 3600)), "since": now, "touched": now, "sent": now, "alive": alive}


def touch(task: object, token: object = None) -> None:
    """担い手がこの仕事の道具を呼んだ（生きている印）。token が違えば（取り直し）無視する。"""
    b = _beats.get(str(task or ""))
    if b is None:
        return
    try:
        if token is not None and int(token) != b["token"]:
            return
    except (TypeError, ValueError):
        return
    b["touched"] = time.time()


def drop(task: object) -> None:
    if _beats.pop(str(task or ""), None) is not None:
        from app.board import scope_guard

        scope_guard.drop(task)      # 取得が終わった仕事の担当範囲も手放す


def active() -> dict[str, dict]:
    return {k: {a: c for a, c in v.items() if a != "alive"} for k, v in _beats.items()}


def tick_once(now: float | None = None) -> int:
    """期限の近い分へ延長を送る（同期）。送った件数を返す。"""
    now = time.time() if now is None else now
    sent = 0
    for task, b in list(_beats.items()):
        if b.get("alive") is not None:
            try:
                if b["alive"]():
                    b["touched"] = now
            except Exception:  # noqa: BLE001
                pass
        if now - b["touched"] > ACTIVE_SECONDS or now - b["since"] > MAX_SECONDS:
            drop(task)
            continue
        if now - b["sent"] < b["lease"] / 3:
            continue
        try:
            hub_link.call("POST", f"/board/tasks/{task}/extend", json_body={"token": b["token"], "lease_seconds": b["lease"]}, timeout=8.0)
            b["sent"] = now
            sent += 1
        except hub_link.HubError as exc:
            if exc.status in (404, 409, 403):      # 取得の番号が古い・取得中でない・権限が無い: もう延ばせない
                drop(task)
            else:      # 通信の失敗は次の回に
                logger.info("自動の延長が届きませんでした（次の回に再試行）: %s", exc.message[:100])
    return sent


async def tick() -> None:
    import asyncio

    if _beats and hub_link.ready():
        await asyncio.to_thread(tick_once)
