"""板へ書く前の関所（ControlDeck 側）。守る区分の判定は判定シート（knowledge/policy_sheet）を**読むだけ**で、自前の判定を持たない。

- 資料の種類（material = policy_sheet の kind と shard）から Decision を引き、**公開で・守る資料でなく・Noesis へ送ってよい**（noesis_sync == "public"）ときだけ書く。
  種類が分からない・不明な種類・判定が機密や守る資料のものは書かない（区分の分からないものは書かない）。
- 本文は守る資料の指紋（models_mgmt/content_guard。skills/deep_check.guard_outgoing）に通す。照合できないときも断る（fail-closed）。
- 秘密らしい値は Noesis も断るが、ここでも先に落とす（送り箱に秘密を溜めない）。
"""
from __future__ import annotations

import re

from app.knowledge import policy_sheet

_SECRET = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(sk|rk|pk)-(or-|ant-|proj-|live-|test-)?[A-Za-z0-9_-]{20,}|\bgh[pousr]_[A-Za-z0-9_]{20,}|\bxox[abprs]-[A-Za-z0-9-]{10,}|\b(AKIA|ASIA)[A-Z0-9]{16}\b|(?i:\bbearer\s+[A-Za-z0-9._~+/=-]{24,})")


class Refused(Exception):
    """書けない理由（利用者・担い手に見せてよい文）。"""


def decide(material: object) -> policy_sheet.Decision:
    if not isinstance(material, dict) or not material.get("kind"):
        raise Refused("資料の区分が分かりません。material に {kind, shard} を渡してください（区分の分からないものは板に書きません）")
    kind = str(material["kind"])
    if kind not in policy_sheet.KINDS:
        raise Refused(f"資料の種類が正しくありません: {kind[:30]}（policy_sheet の kind のどれか）")
    shard = str(material.get("shard") or "general")
    if shard not in policy_sheet.SHARDS:
        raise Refused(f"分野が正しくありません: {shard[:30]}")
    return policy_sheet.decide(policy_sheet.Facts(kind=kind, shard=shard))


def check_class(material: object) -> dict:
    """板へ書いてよい区分か。書けるときは保存してよい形（kind・shard）を返す。"""
    d = decide(material)
    if d.protected or d.noesis_sync != "public":      # Noesis の公開の分野へ送ってよい＝公開で守る資料でないものだけ（判定シートの結果を読むだけ）
        raise Refused(f"この区分（{d.kind}・{'守る資料' if d.protected else '公開でない'}）は板に書けません（秘密・守る資料の区分のデータは板に書かない）")
    return {"kind": d.kind, "shard": d.shard}


def strings(value, out: list[str] | None = None, depth: int = 0) -> list[str]:
    out = [] if out is None else out
    if depth > 8 or len(out) > 400:
        return out
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for k, v in value.items():
            out.append(str(k))
            strings(v, out, depth + 1)
    elif isinstance(value, (list, tuple)):
        for v in value:
            strings(v, out, depth + 1)
    return out


def check_secret(texts: list[str]) -> None:
    if any(_SECRET.search(t) for t in texts):
        raise Refused("秘密らしい値（鍵・トークン）が含まれているので板には書けません")


async def check_content(texts: list[str]) -> None:
    """守る資料の指紋との照合（索引が作れないときも断る）。"""
    from app.skills import deep_check

    try:
        await deep_check.guard_outgoing(texts)
    except deep_check.Refused as exc:
        raise Refused(str(exc)) from None


def check_content_sync(texts: list[str]) -> None:
    """同期の呼び出し側（Nexarch の実行スレッド・配りの見回り）から、守る資料の指紋との照合を通す。
    すでにイベントループが動いている場合は別のスレッドで走らせる。照合できないときは断る（fail-closed）。"""
    import asyncio
    import threading

    texts = [t for t in texts if t]
    if not texts:
        return
    box: list[BaseException] = []

    def run() -> None:
        try:
            asyncio.run(check_content(texts))
        except BaseException as exc:  # noqa: BLE001
            box.append(exc)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(60)
    if worker.is_alive():
        raise Refused("守る資料との照合が終わらなかったので書けません")
    if box:
        if isinstance(box[0], Refused):
            raise box[0]
        raise Refused("守る資料との照合ができなかったので書けません") from box[0]
