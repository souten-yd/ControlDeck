"""GPU を専有する一括モード（2026-12-04 文書専用 VLM の実測 §4・推奨 4）。

一括の取り込み（本 1 冊以上）で「GPU を専有して速く」を選んだとき、調停役（models_mgmt/resource_provider の begin_exclusive）の内側で
常駐の LLM を降ろし、表専用の VLM（Sly-Radiance に登録した doc_vlm=table）を同時数を上げて載せ、終わったら止めて元のモデルを戻す。
実測: LLM を外から止めるだけでは、他の要求が 2 分以内に 4 回載せ直した。専有の間は他の LLM 要求を待たせる（勝手に載せ直さない）。

守ること:
- 既定は使わない（呼ぶ側が enabled を渡したときだけ）。画面ではエキスパートの選択。
- 降ろせない（接続中・drain の時間切れ・登録なし）ときは専有せず、通常の方式で続ける（hold の戻りの active が False と理由）。
- 最長時間（tiers.exclusive_max_seconds。既定 4 時間）を過ぎると、調停役の見回りが必ず表専用 VLM を止めて LLM を戻す。
- 途中の中断（ジョブの取り消し・例外）でも finally で必ず戻す。サーバーが落ちたときは、元のモデルは次の要求の on-demand 起動が載せる。
- 画像の行き先の保証・方針の判定は変えない（読みは pdf_ingest.vlm_ask の 1 本のまま。専有はモデルの載せ方だけ）。
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
from contextlib import asynccontextmanager

from app.knowledge.reader import tiers

logger = logging.getLogger("control_deck.knowledge.reader.exclusive")

_ACTIVE_CONCURRENCY: contextvars.ContextVar[int] = contextvars.ContextVar("exclusive_concurrency", default=0)


def concurrency() -> int:
    """いまの取り込みが VLM へ同時に投げる本数。専有の中なら専有用の同時数、そうでなければ通常の設定（既定 4）。"""
    return _ACTIVE_CONCURRENCY.get() or tiers.vlm_concurrency(False)


EXCLUSIVE_UTIL = 0.85          # 実測: 単独で載せると util 0.85 で 95 件/分（Paddle）。VRAM の余白は sly_radiance.doc_vlm_utilization が確保する


def table_vlm_alias() -> str:
    """登録済みの表専用 VLM（Sly-Radiance の doc_vlm=table）の別名。無ければ空。"""
    from app.models_mgmt import sly_radiance

    if not sly_radiance.installed():
        return ""
    items = [i for i in sly_radiance.list_instances() if i.get("doc_vlm") == "table"]
    return str(items[0]["alias"]) if items else ""


@asynccontextmanager
async def hold(enabled: bool, owner: str = "knowledge-ingest"):
    """with hold(enabled) as ex: … ex["active"] が真の間、GPU は専有されている。"""
    info = {"active": False, "reason": "not_requested" if not enabled else "", "concurrency": tiers.vlm_concurrency(False), "alias": ""}
    if not enabled:
        yield info
        return
    from app.models_mgmt import local_llm, sly_radiance
    from app.models_mgmt.resource_provider import EXCLUSIVE_CALLER, provider

    alias = await asyncio.to_thread(table_vlm_alias)
    if not alias:
        info["reason"] = "no_table_vlm"
        logger.warning("GPU の専有を見送りました: 表専用の VLM が登録されていません")
        yield info
        return
    concurrency_ = tiers.vlm_concurrency(True)

    async def release() -> None:
        sly_radiance.set_overrides(alias, None)
        ok, detail = await asyncio.to_thread(sly_radiance.stop_instance, alias)
        local_llm.invalidate_instances()
        if not ok:
            logger.warning("表専用 VLM %s を止められませんでした: %s", alias, detail)

    prov = provider()
    ok, reason, token = await prov.begin_exclusive(owner, tiers.exclusive_max_seconds(), release)
    if not ok:
        info["reason"] = reason
        logger.warning("GPU の専有を見送りました（通常の方式で続けます）: %s", reason)
        yield info
        return
    sly_radiance.set_overrides(alias, {"gpu_memory_utilization": EXCLUSIVE_UTIL, "max_num_seqs": min(64, concurrency_ * 2)})
    marker = EXCLUSIVE_CALLER.set(token)
    conc_marker = _ACTIVE_CONCURRENCY.set(concurrency_)
    info.update(active=True, reason="exclusive", concurrency=concurrency_, alias=alias)
    try:
        yield info
    finally:
        EXCLUSIVE_CALLER.reset(marker)
        _ACTIVE_CONCURRENCY.reset(conc_marker)
        # 中断（取り消し）されても戻す。shield で、ここへの取り消しが後始末を途中で切らないようにする
        await asyncio.shield(prov.end_exclusive(token, restore=True))
