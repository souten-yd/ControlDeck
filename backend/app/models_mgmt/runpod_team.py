"""Nexarch（AI チーム）の担い手として使う「RunPod の API サーバー（OpenAI 互換）」。使う間だけ起こし、使い終わったら止める。

利用者の決定（2026-12-04）「RunPod の GPU の利用効率や、開発用の API サーバーとしてはどうか。Nexarch などに柔軟に組み込めるように」。
- チーム（teams.py）が持つ: data_class（public・open・dev のどれか）と runpod 設定 {gpu_id・shape・idle_min・limit_usd・hours}。
  担い手は {cli: opencode, model: <Hugging Face のモデル>, runpod: true}。担い手が走る直前に ensure_server が呼ばれる。
- **守る資料のチーム・区分が分からないチームでは使えない**: 判定は runpod_lifecycle.ensure_public_data（許可リスト）の 1 本。
  閉じたチーム（local_only）も使えない。teams.py の設定・担い手の検査・割り当て・実行の直前の 4 か所が problem() を呼ぶ。
- 準備は runpod_lifecycle.prepare を通る（1 日の上限・同時 Pod 数・チームの上限 limit_usd は準備の前に確かめて、収まらなければ作らない）。
- 同じモデルの ControlDeck の Pod が既にあれば使い回す（動いていれば触って時計を戻す・止まっていれば起動し直す）。
- 止める: 使われないまま idle_min 分で見張り（runpod.guard_once）が止める（Pod の記録に idle_min を持たせる）。release_team は即時の片付け。
- 推論は ControlDeck のゲートウェイを通り、OpenCode の設定が x-control-deck-data-class を付ける（区分を名乗る要求だけ RunPod のノードへ振られる）。
"""
from __future__ import annotations

import asyncio
import re
import threading
import time
from typing import Any

from app.models_mgmt import runpod, runpod_catalog, runpod_lifecycle as life
from app.models_mgmt.runpod import RunpodError

TEAM_DATA_CLASSES = ("public", "open", "dev")        # チームに付けられる区分（送ってよい区分と同じ。守る区分は付けられない）
IDLE_MIN_RANGE = (1, 240)
IDLE_MIN_DEFAULT = 15
HOURS_RANGE = (0.25, 12.0)
HOURS_DEFAULT = 2.0
LIMIT_MAX_USD = 1000.0
_GPU_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._()/-]{0,79}")
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def clean_config(value: object) -> dict:
    """チームの runpod 設定の検査と正規化。{gpu_id, shape, idle_min, limit_usd, hours}。"""
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise RunpodError("RunPod の設定の形が正しくありません")
    out: dict[str, Any] = {}
    shape = value.get("shape") or "pod"
    if shape not in ("pod", "serverless"):
        raise RunpodError("RunPod の形は pod か serverless にしてください")
    out["shape"] = shape
    gpu = str(value.get("gpu_id") or "")
    if gpu and not _GPU_RE.fullmatch(gpu):
        raise RunpodError("GPU の指定が正しくありません")
    out["gpu_id"] = gpu
    try:
        idle = int(IDLE_MIN_DEFAULT if value.get("idle_min") is None else value["idle_min"])
        hours = float(HOURS_DEFAULT if value.get("hours") is None else value["hours"])
        limit = value.get("limit_usd")
        limit = None if limit in (None, "") else round(float(limit), 2)
    except (TypeError, ValueError) as exc:
        raise RunpodError("RunPod の設定の数値が正しくありません") from exc
    if not IDLE_MIN_RANGE[0] <= idle <= IDLE_MIN_RANGE[1]:
        raise RunpodError(f"止めるまでの分は {IDLE_MIN_RANGE[0]}〜{IDLE_MIN_RANGE[1]} にしてください")
    if not HOURS_RANGE[0] <= hours <= HOURS_RANGE[1]:
        raise RunpodError(f"使う時間の見込みは {HOURS_RANGE[0]:g}〜{HOURS_RANGE[1]:g} 時間にしてください")
    if limit is not None and not 0.01 <= limit <= LIMIT_MAX_USD:
        raise RunpodError("チームの上限は 0.01〜1000 ドルにしてください")
    out.update(idle_min=idle, hours=hours, limit_usd=limit)
    return out


def clean_data_class(value: object) -> str:
    cls = str(value or "").strip().lower()
    if cls and cls not in TEAM_DATA_CLASSES:
        raise RunpodError("チームの資料の区分は public・open・dev のどれかにしてください（守る資料のチームは RunPod を使えません）")
    return cls


def problem(team: dict) -> str:
    """このチームが RunPod を使えない理由（空なら使える）。守る資料・区分が分からない・閉じたチームは使えない。"""
    if team.get("local_only"):
        return "閉じたチームでは RunPod（外部の GPU）は使えません"
    try:
        life.ensure_public_data(team.get("data_class"))
    except RunpodError as exc:
        return str(exc)
    return ""


def model_ok(model: str) -> str:
    """担い手のモデルが目録にある・自動の準備の対象か。理由（空なら可）。"""
    for row in runpod_catalog.ENTRIES:
        if row["model"] and row["model"] == model:
            if row.get("kind") != "chat":
                return "担い手にできるのはチャット・コード生成のモデルだけです（埋め込みは対象外）"
            return "" if row["serve"] else (row["serve_note"] or "このモデルは自動の準備の対象外です")
    return "目録にないモデルです（Models の RunPod の目録から選んでください）"


def _lock_for(model: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(model, threading.Lock())


def _find_pod(model: str) -> tuple[str, dict] | None:
    for pod_id, rec in runpod.created_items().items():
        if rec.get("kind") == "pod" and rec.get("serve") and rec.get("model") == model:
            return pod_id, rec
    return None


async def ensure_server(*, model: str, data_class: str | None, cfg: dict) -> dict:
    """担い手が走る前に呼ぶ。区分の検査 → 既存の Pod の使い回し／起動し直し → 無ければ作る。使えるまで待つ。"""
    life.ensure_public_data(data_class)                       # 守る区分・区分が分からない → 断る（以降の判断はこの後）
    why = model_ok(model)
    if why:
        raise RunpodError(why)
    cfg = clean_config(cfg)
    found = _find_pod(model)
    hours = float(cfg.get("hours") or HOURS_DEFAULT)
    if cfg["shape"] == "pod" and found:
        pod_id, rec = found
        pods = {p["id"]: p for p in await runpod.list_pods()}
        pod = pods.get(pod_id)
        if pod and pod["status"] == "RUNNING":
            runpod.touch_pod(pod_id)
            runpod.update_created(pod_id, idle_min=cfg["idle_min"], expires_at=round(time.time() + hours * 3600 * 1.5 + 900))
            if not await life.wait_pod_serving(pod_id, float(runpod.settings()["cold_start_wait_s"])):
                raise RunpodError("RunPod の Pod が待ち時間内に答えませんでした")
            return {"shape": "pod", "id": pod_id, "reused": True}
        if pod and pod["status"] in ("EXITED", "STOPPED"):   # アイドルで止めた Pod を起こし直す（単価 × 見込み時間は起動の守りが確かめる）
            try:
                await life.guard_start(pod_id)
                await runpod.pod_action(pod_id, "start")
                runpod.touch_pod(pod_id)
                runpod.update_created(pod_id, idle_min=cfg["idle_min"], expires_at=round(time.time() + hours * 3600 * 1.5 + 900))
                if await life.wait_pod_serving(pod_id, float(runpod.settings()["cold_start_wait_s"])):
                    return {"shape": "pod", "id": pod_id, "restarted": True}
            except RunpodError as exc:
                if any(w in str(exc) for w in ("断りました", "収まりません", "同時に動かす Pod の上限")):
                    raise                                    # 費用・数の守りの断りは作り直しても同じ
                runpod.logger.warning("止めた Pod %s を起こせませんでした（作り直します）: %s", pod_id, exc)
    row = next(r for r in runpod_catalog.ENTRIES if r["model"] == model)
    info = await life.prepare(model=model, duration_min=hours * 60, data_class=data_class, vram_gb=runpod_catalog.row_vram_need(row),
                              shape=cfg["shape"], gpu_id=cfg.get("gpu_id") or None, max_usd=cfg.get("limit_usd"), idle_min=cfg["idle_min"],
                              row=row if row.get("engine", "vllm") != "vllm" else None)
    return {"shape": info["shape"], "id": info["id"], "created": True, "est_usd": info.get("est_usd")}


def ensure_server_sync(*, model: str, data_class: str | None, cfg: dict) -> dict:
    """同期の呼び出し口（担い手の起動は別スレッド）。同じモデルの準備は 1 本にまとめる。"""
    with _lock_for(model):
        return asyncio.run(ensure_server(model=model, data_class=data_class, cfg=cfg))


async def release_team(model: str) -> dict:
    """このモデルの ControlDeck の Pod を即時に片付ける（チームの片付け・手動）。"""
    found = _find_pod(model)
    if not found:
        return {"released": False}
    await life.release(found[0])
    return {"released": True, "id": found[0]}


def touch_after_run(model: str) -> None:
    """担い手の実行が終わったとき: アイドルの時計をここから数える。"""
    found = _find_pod(model)
    if found:
        runpod.touch_pod(found[0])
