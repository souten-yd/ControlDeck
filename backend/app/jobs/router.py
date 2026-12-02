"""バックグラウンドジョブの参照・キャンセル API（メモリ + DB 永続化）。"""
from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect

from app.audit import service as audit
from app.database import SessionLocal, get_db
from app.jobs import service as jobs
from app.integrations.opencode import recovery as opencode_recovery
from app.models import User
from app.security.deps import authenticate_websocket, require_permission
from app.websocket_tasks import run_websocket_tasks

router = APIRouter(prefix="/jobs", tags=["jobs"])

# 変化が無くても心拍を送る間隔（画面側の無音の見張り 16 秒より十分短く）
STREAM_HEARTBEAT_SECONDS = 5.0


@router.get("")
async def list_jobs(
    kind: str = "", limit: int = 30,
    user: User = Depends(require_permission("workflows.run")),
):
    return await listing(kind, limit, user.id)


async def listing(kind: str, limit: int, user_id: int) -> list[dict]:
    """`GET /jobs` の中身（ホームの要約の `jobs` 区画と共有する）。"""
    # メモリ（実行中）+ DB（履歴・再起動後も残る）を統合。events は一覧では省く
    items = await jobs.list_any(kind, max(1, min(limit, 100)), user_id)
    await opencode_recovery.reconcile(items)
    resumable_ids = await asyncio.to_thread(jobs.resume_record_ids)
    for it in items:
        it["event_count"] = int(it.get("event_count") or len(it.get("events", [])))
        it["events"] = []
        # 「再開」の判定: 記録が残っていて中断中の Job だけ（実行中は停止が先）。
        it["can_resume"] = it["id"] in resumable_ids and it.get("status") == "interrupted"
    return items


@router.get("/{job_id}")
async def get_job(
    job_id: str, events_from: int = 0,
    user: User = Depends(require_permission("workflows.run")),
):
    job = jobs.get(job_id)
    if job is not None:
        if not jobs.visible_to(job, user.id):
            raise HTTPException(status_code=404, detail="ジョブが見つかりません")
        resumable_ids = await asyncio.to_thread(jobs.resume_record_ids)
        body = job.to_dict(with_events_from=max(0, events_from))
        body["can_resume"] = job.id in resumable_ids and job.status == "interrupted"
        return body
    # メモリに無ければ DB から（再起動後の履歴。interrupted 等も見える）
    persisted = await jobs.get_any(job_id)
    if persisted is None or not jobs.visible_to(persisted, user.id):
        raise HTTPException(status_code=404, detail="ジョブが見つかりません")
    await opencode_recovery.reconcile([persisted])
    resumable_ids = await asyncio.to_thread(jobs.resume_record_ids)
    persisted["can_resume"] = persisted["id"] in resumable_ids and persisted.get("status") == "interrupted"
    return persisted


async def cancel_visible_job(job_id: str, user_id: int) -> bool:
    """user_id に見える Job を取り消す（画面の取り消しと、本番の道具 ops_job_cancel が同じ関所を通る）。
    見えない・無い Job は LookupError、取り消せなければ False、取り消せたら True。"""
    job = jobs.get(job_id)
    record = job if job is not None else await jobs.get_any(job_id)
    if record is None or not jobs.visible_to(record, user_id):
        raise LookupError(job_id)
    if job is None:
        canceled = await opencode_recovery.cancel_surviving(record)      # RecoveryError は呼び出し側で扱う
    else:
        canceled = None
    if job is not None and job.kind == "chat.completion":
        from app.models_mgmt.runtime_provider import cancel_request

        await cancel_request(job_id)
    if canceled is None:
        canceled = await jobs.cancel_and_wait(job_id)
    if not canceled and job is None:
        # 再起動でメモリへ戻っていない停止中の Job: DB の行と再開の記録（paused の印つき）
        # を取り消す。停止した Job を取り消す道が無いと、記録と途中のファイルが
        # 30 日の期限まで残り続けるだけになる。
        canceled = await asyncio.to_thread(jobs.cancel_interrupted_row, job_id)
    return bool(canceled)


@router.post("/{job_id}/cancel")
async def cancel_job(
    job_id: str, request: Request,
    user: User = Depends(require_permission("workflows.edit")), db=Depends(get_db),
):
    try:
        canceled = await cancel_visible_job(job_id, user.id)
    except LookupError:
        raise HTTPException(status_code=404, detail="ジョブが見つかりません") from None
    except opencode_recovery.RecoveryError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not canceled:
        raise HTTPException(status_code=409, detail="実行中のジョブではありません")
    await asyncio.to_thread(audit.record, db, "job.cancel", user=user, resource_type="job", resource_id=job_id, request=request)
    return {"ok": True}


@router.post("/{job_id}/stop")
async def stop_job(
    job_id: str, request: Request,
    user: User = Depends(require_permission("workflows.edit")), db=Depends(get_db),
):
    """Job を「停止」する。取り消しと違い、途中のデータと再開の記録を残す。"""
    job = jobs.get(job_id)
    if job is None or not jobs.visible_to(job, user.id):
        raise HTTPException(status_code=404, detail="ジョブが見つかりません")
    try:
        status = await jobs.stop(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await asyncio.to_thread(
        audit.record, db, "job.stop", user=user, resource_type="job", resource_id=job_id, request=request)
    # 記録が実際に残っているときだけ再開できると言う（記録の書き出しに失敗した Job を
    # 「再開できる」と出すと、押してから 409 になる）。
    records = await asyncio.to_thread(jobs.resume_record_ids)
    return {"ok": True, "status": status, "can_resume": job_id in records}


@router.post("/{job_id}/resume")
async def resume_job(
    job_id: str, request: Request,
    user: User = Depends(require_permission("workflows.edit")), db=Depends(get_db),
):
    """停止・中断した Job を保存した引数から続きで作り直す。"""
    job = jobs.get(job_id)
    record = job if job is not None else await jobs.get_any(job_id)
    if record is None or not jobs.visible_to(record, user.id):
        raise HTTPException(status_code=404, detail="ジョブが見つかりません")
    try:
        new_job = await jobs.resume_stopped(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await asyncio.to_thread(
        audit.record, db, "job.resume", user=user, resource_type="job",
        resource_id=job_id, request=request, metadata={"new_job_id": new_job.id})
    return {"ok": True, "job_id": new_job.id}


@router.websocket("/stream")
async def stream_jobs(websocket: WebSocket, kind: str = ""):
    """所有者本人/system jobのsnapshotと更新だけを通知する全体stream。"""
    db = SessionLocal()
    try:
        user = await authenticate_websocket(websocket, db, "workflows.run")
        if user is None:
            return
        user_id = user.id
    finally:
        db.close()
    await websocket.accept()
    seen: dict[str, tuple] = {}

    def signature(item: dict) -> tuple:
        return (int(item.get("revision") or 0), item.get("status"), item.get("phase"), item.get("error"))
    try:
        initial = await jobs.list_any(kind, 100, user_id)
        await opencode_recovery.reconcile(initial)
        external = any(item.get("phase") in {"external_running", "external_status_unknown"} for item in initial)
        for item in initial:
            item["events"] = []
            seen[item["id"]] = signature(item)
        await websocket.send_text(json.dumps({"type": "snapshot", "jobs": initial}, ensure_ascii=False))
        last_sent = time.monotonic()
        revision = jobs.stream_revision()
        while True:
            # sendだけのWSはクライアントcloseを検知できず、Uvicorn終了時にhandlerが
            # 残り続ける。更新通知とASGIのdisconnectを同時に待つ。
            changed_revision: int | None = None
            message: dict[str, object] | None = None

            async def changed() -> None:
                nonlocal changed_revision
                changed_revision = await jobs.wait_global(revision, 2 if external else STREAM_HEARTBEAT_SECONDS)

            async def incoming() -> None:
                nonlocal message
                message = await websocket.receive()

            await run_websocket_tasks(changed, incoming)
            if message is not None:
                if message.get("type") == "websocket.disconnect":
                    return
                # client messageは不要。受信した場合は次の更新/切断待ちへ戻る。
                if changed_revision is None:
                    continue
            assert changed_revision is not None
            if changed_revision == revision:
                # 変化なしで待ち時間が切れた。黙ったままだと、携帯の回線の途中（Tailscale や
                # iOS）が無音の接続を落としても画面側は気づけない。心拍を送り、受け取れて
                # いることを画面が確かめられるようにする（metrics/stream と同じ考え）。
                if time.monotonic() - last_sent >= STREAM_HEARTBEAT_SECONDS - 0.5:
                    await websocket.send_text('{"type":"heartbeat"}')
                    last_sent = time.monotonic()
                if not external:
                    continue        # 外部で動く Job があるときだけ、下の再取得（状態の確認）へ進む
            revision = changed_revision
            # token/event ごとの更新を100ms単位で束ね、DB参照とWSフレームを抑える。
            # 最終状態はrevision比較で欠落せず、UI上の遅延も知覚しにくい範囲に留める。
            await asyncio.sleep(0.1)
            revision = jobs.stream_revision()
            current = await jobs.list_any(kind, 100, user_id)
            await opencode_recovery.reconcile(current)
            external = any(item.get("phase") in {"external_running", "external_status_unknown"} for item in current)
            for item in current:
                item_revision = signature(item)
                if seen.get(item["id"]) == item_revision:
                    continue
                seen[item["id"]] = item_revision
                item["events"] = []
                await websocket.send_text(json.dumps({"type": "update", "job": item}, ensure_ascii=False))
                last_sent = time.monotonic()
    except WebSocketDisconnect:
        return
