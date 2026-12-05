"""診断の API。管理者（settings.manage）だけ。"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field

from app.audit import service as audit
from app.database import get_db
from app.diagnostics import loadstore, report, selftest, store, testcatalog, testledger
from app.jobs import service as jobs
from app.models import User
from app.security.deps import require_permission

router = APIRouter(prefix="/diagnostics", tags=["diagnostics"])
ADMIN = require_permission("settings.manage")


@router.get("/summary")
async def summary(hours: float = Query(24.0, ge=1, le=168), user: User = Depends(ADMIN)):
    """画面の「概要」: 自己診断・再起動・OOM・詰まり・遅い API を一度に返す。"""
    del user
    return await asyncio.to_thread(report.build, hours)


@router.get("/malware-scan")
async def malware_scan_status(days: float = Query(30.0, ge=1, le=365), user: User = Depends(ADMIN)):
    """診断の「マルウェア検査」: 最後の検査・見つかった物（隔離の場所つき）・検査の履歴。読むだけ。"""
    del user
    from app.security import malware_scan

    return await asyncio.to_thread(lambda: {**malware_scan.summary(days), "history": malware_scan.history(30)})


@router.get("/test-ledger")
async def test_ledger(user: User = Depends(ADMIN)):
    """診断の「試験」欄: テスト管理ハーネスの台帳（最新の実行・新しい失敗・揺れ・隔離・放置）。読むだけ。"""
    del user
    return await asyncio.to_thread(testledger.summary)


@router.get("/test-catalog")
async def test_catalog(user: User = Depends(ADMIN)):
    """試験の目録の数（目的の未記入・対象の消えた試験）。診断の欄だけ（要対応には出さない）。"""
    del user
    return await asyncio.to_thread(testcatalog.summary)


@router.get("/skills")
async def skills_watch(user: User = Depends(ADMIN)):
    """診断の「スキル」欄: 動いている間の守り（検知・全部止めるスイッチ・再検査）。読むだけ。"""
    del user
    from app.skills import watch

    return await asyncio.to_thread(watch.summary)


@router.get("/test-ledger/artifacts/{artifact_id}")
async def test_ledger_artifact(artifact_id: int, user: User = Depends(ADMIN)):
    """失敗の成果物 1 件（ログは末尾の本文つき・trace と画面写真はパスだけ）。台帳に載った置き場の中のファイルだけ。"""
    del user
    try:
        return await asyncio.to_thread(testledger.read_artifact, artifact_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 台帳が壊れていても診断の画面を壊さない
        raise HTTPException(status_code=503, detail="台帳を読めません") from exc


@router.post("/selftest")
async def run_selftest(request: Request, user: User = Depends(ADMIN), db=Depends(get_db)):
    result = await asyncio.to_thread(selftest.run)
    audit.record(db, "diagnostics.selftest", user=user, resource_type="system", resource_id="diagnostics",
                 request=request, metadata={"overall": result["overall"]})
    return result


class TestsBody(BaseModel):
    # 空なら全部。ファイルやテスト名（tests/test_x.py::test_y）を空白区切りで
    selection: str = Field(default="", max_length=500)


@router.post("/tests", status_code=201)
async def run_tests(body: TestsBody, request: Request, user: User = Depends(ADMIN), db=Depends(get_db)):
    """backend のテストをジョブで流す（本番のデータには触らない）。数分かかる。"""
    try:
        selftest.check_selection(body.selection)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if selftest.tests_running():
        raise HTTPException(status_code=409, detail="テストはもう実行中です")

    async def run(job: jobs.Job) -> dict:
        job.set_progress("テストを実行中", 0, 1)
        result = await asyncio.to_thread(selftest.run_tests, body.selection)
        job.set_progress("完了", 1, 1)
        return result

    job = jobs.create("diagnostics.tests", "診断: テストの実行", run, owner_user_id=user.id)
    audit.record(db, "diagnostics.tests", user=user, resource_type="system", resource_id="diagnostics",
                 request=request, metadata={"job_id": job.id, "selection": body.selection[:200]})
    return {"job_id": job.id}


@router.get("/report")
async def download_report(hours: float = Query(24.0, ge=1, le=168), format: str = Query("md", pattern="^(md|json)$"),
                          request: Request = None, user: User = Depends(ADMIN), db=Depends(get_db)):
    """AI に渡すためのレポート（秘密は伏せてある）。"""
    data = await asyncio.to_thread(report.build, hours)
    audit.record(db, "diagnostics.report", user=user, resource_type="system", resource_id="diagnostics",
                 request=request, metadata={"hours": hours, "format": format})
    if format == "json":
        return data
    return PlainTextResponse(report.to_markdown(data), media_type="text/markdown; charset=utf-8")


class ClientTiming(BaseModel):
    """画面側で測った時間（ミリ秒）。携帯の「遅い」を、通信・API・描画に分けて残す。"""
    page: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_-]+$")
    marks: dict[str, float] = Field(default_factory=dict, max_length=20)
    api: list[dict] = Field(default_factory=list, max_length=12)
    standalone: bool = False
    connection: str = Field(default="", max_length=20)


@router.post("/client", status_code=204)
def client_timing(body: ClientTiming, user: User = Depends(require_permission("workflows.run"))):
    del user
    marks = {k[:40]: round(float(v), 1) for k, v in body.marks.items() if 0 <= float(v) < 600_000}
    api = []
    for row in body.api[:12]:
        try:
            api.append({"path": str(row.get("path", ""))[:120], "ms": round(float(row.get("ms", 0)), 1),
                        "wait_ms": round(float(row.get("wait_ms", 0)), 1), "kb": round(float(row.get("kb", 0)), 1)})
        except (TypeError, ValueError):
            continue
    store.record("client_timing", page=body.page, marks=marks, api=api, standalone=body.standalone,
                 connection=body.connection, rate_key=f"client|{body.page}")



# ---- 負荷の記録（長く残す集計。diagnostics/load.py） -------------------------
_LOAD_PREFIXES = ("cpu.", "psi.", "mem.", "disk.", "net.", "gpu.", "grp.", "svc.", "app.", "self.", "llm.")
_LOAD_DEFAULT_SKIP = ("svc.", "llm.")    # 数が多い内訳は prefix を指定したときだけ


@router.get("/load")
def load_series(hours: float = Query(1.0, ge=0.25, le=24 * 180), prefix: str = Query("", max_length=200),
                user: User = Depends(ADMIN)):
    """折れ線用の時系列。点は最大およそ 300 に畳む（1 時間→1 分、24 時間→5 分、7 日→30 分、30 日→3 時間）。
    prefix はカンマ区切り（例: cpu.,psi.）。空なら svc. 以外すべて。"""
    del user
    now = time.time()
    prefixes = tuple(p for p in prefix.split(",") if p in _LOAD_PREFIXES) or tuple(p for p in _LOAD_PREFIXES if p not in _LOAD_DEFAULT_SKIP)
    bucket = loadstore.pick_bucket(hours * 3600)
    return {"bucket": bucket, "since": now - hours * 3600, "until": now,
            "points": loadstore.series(now - hours * 3600, now, bucket, prefixes),
            "events": loadstore.events(now - hours * 3600, now)}


@router.get("/llm-usage")
async def llm_usage(hours: float = Query(24.0, ge=0.25, le=24 * 14), user: User = Depends(ADMIN)):
    """LLM の使われ方（呼び出し元ごと・モデルごと）・ゲートウェイの鎖の段ごとの時間・アイドル解放の影（負荷の記録から）。"""
    del user
    from app.models_mgmt import llm_trace

    return await asyncio.to_thread(llm_trace.usage_summary, hours)


@router.get("/load/summary")
async def load_summary(hours: float = Query(24.0, ge=1, le=24 * 180), user: User = Depends(ADMIN)):
    del user
    return await asyncio.to_thread(loadstore.summary, hours)


@router.get("/load/export")
async def load_export(hours: float = Query(24.0, ge=0.25, le=24 * 180), format: str = Query("csv", pattern="^(csv|json)$"),
                      step: str = Query("minute", pattern="^(minute|hour)$"), request: Request = None,
                      user: User = Depends(ADMIN), db=Depends(get_db)):
    """期間を選んで書き出す（管理者だけ。監査に残す）。1 分の行は保持（既定 14 日）の範囲まで。"""
    now = time.time()
    header, table = await asyncio.to_thread(loadstore.export_rows, now - hours * 3600, now, step)
    audit.record(db, "diagnostics.load_export", user=user, resource_type="system", resource_id="diagnostics",
                 request=request, metadata={"hours": hours, "format": format, "step": step, "rows": len(table)})
    stamp = time.strftime("%Y%m%d-%H%M")
    if format == "json":
        body = json.dumps({"columns": header, "rows": table}, ensure_ascii=False)
        return Response(body, media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="controldeck-load-{stamp}.json"'})
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    writer.writerows(table)
    return Response(out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="controldeck-load-{stamp}.csv"'})
