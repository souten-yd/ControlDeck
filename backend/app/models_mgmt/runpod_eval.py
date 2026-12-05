"""RunPod の「試しに動かす（評価）」: 最小の構成で Pod を起こす → OpenAI 互換の口へ 1 回推論 → 速さ・起動までの秒・費用を記録 → 止めて消す、を 1 つの操作で行う。

利用者の依頼（2026-12-05）「RunPod はもっと小さな GPU で評価できるように」。仕組みを安く試すための入口。
- 対象: 目録の行のうち必要 VRAM の目安が 24 GB 以下（runpod_catalog.eval_ok）。形は Pod 固定。GPU は選べる（既定は必要 VRAM を満たす最安）。
- 守り（回避しない）: 区分は public 固定・1 回の上限（既定 0.5 ドル。見込みが超えるなら作らない）・1 日の上限と同時 Pod 数（runpod_lifecycle.prepare の中）・
  止めるまでは既定 15 分（Pod の記録に持つ。見張りが止める）。**成功・失敗・例外のどれでも、作った Pod は必ず削除する**（削除に失敗したら結果に出し、期限切れの掃除も消す）。
  自分が作った Pod だけを消す（同じモデルの Pod を別の用途で使っていても触らない）。
- 費用は「単価 × 経過秒」の目安（Pod は 1 秒単位の課金。実際の請求は RunPod の課金履歴）。速さは vLLM が返した usage の生成トークン数 ÷ 推論の秒。
  usage が無ければ tok/s は出さない（推測しない）。
- 1 つずつ（同時に 2 つは動かさない）。実行は裏で走り、状態は GET /runpod/catalog/evals で読む。結果は data/runpod.json の履歴に残す（本文・鍵は残さない）。
- 通信は runpod._request と、Pod の中継（runpod.node_client・Pod ごとの鍵）だけ。新しい宛先は足さない。
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

from app.models_mgmt import runpod, runpod_catalog as cat, runpod_engines as engines, runpod_lifecycle as life
from app.models_mgmt.runpod import RunpodError

EVAL_MAX_USD = 0.5
EVAL_ENGINE_MAX_USD = 1.0             # エンジン（Strata）の行は重みの取得と読み込みで時間が延びる。1 回の上限（既定・最大）は 1 ドル
EVAL_IDLE_MIN = 15
EVAL_MINUTES = 15
PROMPT = "日本語で、GPU を借りて試すときの注意を 1 文で答えてください。"
EMBED_INPUT = ["RunPod の試しの文です"]
MAX_TOKENS = 128
_state: dict[str, Any] = {"running": None, "task": None}
_now = time.time


def _max_default(row: dict) -> float:
    return EVAL_ENGINE_MAX_USD if engines.is_engine(row) else EVAL_MAX_USD


def running() -> dict | None:
    return _state["running"]


def history() -> list[dict]:
    return runpod.eval_log()


async def _infer(pod_id: str, model: str, kind: str, port: int = runpod.POD_SERVE_PORT) -> dict:
    """Pod の OpenAI 互換の口へ 1 回。宛先は記録のある Pod の中継だけ（node_base_url の検査）。"""
    base = runpod.node_base_url({"base_url": runpod.pod_proxy_url(pod_id, port), "pod_id": pod_id})
    key = runpod.pod_key(pod_id)
    if not key:
        raise RunpodError("Pod の推論の鍵がありません")
    if kind == "embedding":
        path, body = "/embeddings", {"model": model, "input": EMBED_INPUT}
    else:
        path, body = "/chat/completions", {"model": model, "messages": [{"role": "user", "content": PROMPT}], "max_tokens": MAX_TOKENS, "temperature": 0}
    t0 = life._mono()  # noqa: SLF001
    async with runpod.node_client(120) as client:
        try:
            response = await client.post(base + path, json=body, headers={"Authorization": f"Bearer {key}"})
        except httpx.HTTPError as exc:
            raise RunpodError(f"推論の呼び出しに失敗しました（{exc.__class__.__name__}）") from exc
    secs = max(1e-3, life._mono() - t0)  # noqa: SLF001
    if response.status_code != 200:
        raise RunpodError(f"推論が失敗しました（HTTP {response.status_code}）")
    try:
        data = response.json()
    except ValueError as exc:
        raise RunpodError("推論の応答が JSON ではありません") from exc
    if kind == "embedding":
        rows = data.get("data") if isinstance(data, dict) else None
        vec = rows[0].get("embedding") if rows and isinstance(rows[0], dict) else None
        if not isinstance(vec, list) or not vec:
            raise RunpodError("埋め込みの応答に値がありません")
        return {"infer_s": round(secs, 2), "tokens": None, "tok_s": None, "dims": len(vec)}
    usage = data.get("usage") if isinstance(data, dict) else None
    tokens = usage.get("completion_tokens") if isinstance(usage, dict) else None
    text = ""
    try:
        text = str(data["choices"][0]["message"]["content"] or "")
    except (KeyError, IndexError, TypeError):
        pass
    if not text and not tokens:
        raise RunpodError("推論の応答に本文がありません")
    tok_s = round(tokens / secs, 1) if isinstance(tokens, int) and tokens > 0 else None
    return {"infer_s": round(secs, 2), "tokens": tokens if isinstance(tokens, int) else None, "tok_s": tok_s}


async def run_eval(*, entry_id: str, gpu_id: str | None = None, max_usd: float | None = None) -> dict:
    """1 回の評価を最後まで行い、履歴に残して返す（例外は出さず ok=False と理由で返す）。作った Pod は必ず削除する。"""
    row = cat.entry(entry_id)
    engine = engines.is_engine(row)
    max_usd = max_usd if max_usd is not None else _max_default(row)
    rec: dict[str, Any] = {"at": _now(), "entry_id": entry_id, "model": row["model"], "title": row["title"], "kind": row.get("kind", "chat"),
                           "ok": False, "error": "", "gpu": "", "count": 0, "rate_per_hr": None, "startup_s": None, "infer_s": None,
                           "tokens": None, "tok_s": None, "cost_usd": 0.0, "deleted": None, "pod_id": "", "max_usd": max_usd, "engine": row.get("engine", "vllm")}
    pod_id = ""
    t_start = life._mono()  # noqa: SLF001
    try:
        if not cat.eval_ok(row):
            raise RunpodError("この行は「試しに動かす」の対象外です（必要 VRAM の目安が 24 GB を超える、または用意できない行）")
        if engine and not 0 < max_usd <= EVAL_ENGINE_MAX_USD:
            raise RunpodError(f"エンジンの行の 1 回の上限は {EVAL_ENGINE_MAX_USD:g} ドルまでです")
        info = await life.prepare(model=row["model"], duration_min=(row.get("eval_min") or EVAL_MINUTES) if engine else EVAL_MINUTES,
                                  data_class="public", vram_gb=cat.row_vram_need(row), shape="pod", gpu_id=gpu_id or None, max_usd=max_usd,
                                  idle_min=EVAL_IDLE_MIN, row=row if engine else None)
        pod_id = str(info["id"])
        rec.update(pod_id=pod_id, startup_s=round(life._mono() - t_start, 1))  # noqa: SLF001
        plan = info.get("plan") or {}
        cand = (plan.get("candidates") or [{}])[0]
        rec.update(gpu=info.get("gpu") or cand.get("name", ""), count=cand.get("count", 1), rate_per_hr=cand.get("rate_per_hr"))
        served = row["model"]
        if engine:       # Strata が名乗るモデル名は台帳の名前と違う。準備のとき /v1/models から入ったノードの名前を使う
            from app.models_mgmt import nodes

            node = await asyncio.to_thread(nodes.get, runpod.POD_NODE_PREFIX + pod_id)
            served = ((node or {}).get("models") or [served])[0]
        rec.update(await _infer(pod_id, served, rec["kind"], int(runpod.created_items().get(pod_id, {}).get("port") or runpod.POD_SERVE_PORT)))
        rec["ok"] = True
    except RunpodError as exc:
        rec["error"] = str(exc)[:300]
    except Exception as exc:  # noqa: BLE001 - 想定外でも後片付けは必ず行う
        runpod.logger.exception("RunPod の評価が失敗しました")
        rec["error"] = f"内部エラー（{exc.__class__.__name__}）"
    finally:
        if pod_id:
            try:
                await asyncio.shield(life.release(pod_id))
                rec["deleted"] = True
            except Exception as exc:  # noqa: BLE001 - 失敗は結果に出す（期限切れの掃除と見張りが続けて消す）
                rec["deleted"] = False
                rec["error"] = (rec["error"] + "／" if rec["error"] else "") + f"Pod を削除できませんでした（{str(exc)[:120]}）。期限切れの掃除が消します"
        elapsed_h = max(0.0, life._mono() - t_start) / 3600  # noqa: SLF001
        if rec["rate_per_hr"] is not None:
            rec["cost_usd"] = round(float(rec["rate_per_hr"]) * elapsed_h, 4)      # 単価 × 経過秒（目安）
        rec["total_s"] = round(elapsed_h * 3600, 1)
        runpod.eval_log_add(rec)
        runpod._audit_log.info("audit action=runpod.eval entry=%s ok=%s deleted=%s cost=%.4f", entry_id, rec["ok"], rec["deleted"], rec["cost_usd"])  # noqa: SLF001
    return rec


async def _guarded(entry_id: str, gpu_id: str | None, max_usd: float) -> None:
    try:
        await run_eval(entry_id=entry_id, gpu_id=gpu_id, max_usd=max_usd)
    finally:
        _state["running"] = None
        _state["task"] = None


def start(*, entry_id: str, gpu_id: str | None = None, confirm: bool = False, max_usd: float | None = None) -> dict:
    """評価を裏で始める（1 つずつ）。confirm=true（費用の見積りを見せて確かめた）のときだけ。"""
    if confirm is not True:
        raise RunpodError("費用の見込みを確かめてから始めてください（confirm が要ります）")
    if _state["running"] is not None:
        raise RunpodError("別の評価が動いています。終わるまで待ってください")
    row = cat.entry(entry_id)
    if not cat.eval_ok(row):
        raise RunpodError("この行は「試しに動かす」の対象外です")
    limit = float(max_usd) if max_usd else _max_default(row)
    if not 0.05 <= limit <= (EVAL_ENGINE_MAX_USD if engines.is_engine(row) else 2.0):
        raise RunpodError("1 回の上限は 0.05〜2 ドルです（エンジンの行は 1 ドルまで）")
    if engines.is_engine(row) and not engines.shape_support(row, serverless_weight_max=0)["pod"]["ok"]:
        raise RunpodError(engines.shape_support(row, serverless_weight_max=0)["pod"]["reason"])
    _state["running"] = {"entry_id": entry_id, "title": row["title"], "model": row["model"], "started_at": _now(), "gpu_id": gpu_id or "", "max_usd": limit}
    _state["task"] = asyncio.ensure_future(_guarded(entry_id, gpu_id, limit))
    return {"started": True, **_state["running"]}


def reset() -> None:
    """試験用。"""
    task = _state.get("task")
    if task is not None and not task.done():
        task.cancel()
    _state.update(running=None, task=None)
