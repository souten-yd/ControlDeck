"""会話の始まりの段（起動・順番待ち・プリフィル）を実態どおり出す（models_mgmt/model_wait.py）。

目的: 最初の 1 トークンが出るまでの間、モデルを起動している間や他のモデルの起動を待っている間に
「プリフィル中」と出さない。載っていてプロンプトを読んでいる間だけプリフィルと出す。
根拠: 2026-11-29 利用者「AI アシスタントでモデルをロードしていなくて会話を始めると『プリフィル中』と表示されるが、
実際はモデルのロード中だったり、状態がおかしい」。会話の最初に一律で phase=prefill を送っていた。
"""
from __future__ import annotations

import asyncio

from app.models_mgmt import model_wait
from app.models_mgmt.swap_scheduler import ModelInfo, Settings, Snapshot, SwapScheduler


def test_loaded_model_is_prefill_and_unloaded_is_loading():
    assert model_wait.classify(None, local=True, loaded=True)["phase"] == "prefill"
    assert model_wait.classify(None, local=True, loaded=False)["phase"] == "loading"
    started = model_wait.classify(None, local=True, loaded=False, starting=True)
    assert started["phase"] == "loading" and "起動" in started["detail"]


def test_waiting_for_another_start_names_the_model_being_waited_for():
    state = model_wait.classify({"kind": "queued_start", "waiting_for": ["maya-glm"]}, local=True, loaded=False)
    assert state["phase"] == "queued" and "maya-glm" in state["detail"] and "起動の終わり" in state["detail"]
    swap = model_wait.classify({"kind": "queued_swap", "waiting_for": ["strata-x"]}, local=True, loaded=False)
    assert swap["phase"] == "queued" and "strata-x" in swap["detail"]
    assert model_wait.classify({"kind": "loading"}, local=True, loaded=False)["phase"] == "loading"


def test_external_model_is_not_called_prefill():
    """クラウドなどこちらで段が見えないモデルは、プリフィルと言わず応答待ち。"""
    assert model_wait.classify(None, local=False, loaded=None)["phase"] == "waiting"


def test_scheduler_reports_why_a_request_is_waiting():
    infos = {"A": ModelInfo("A", "strata", loaded=False, starting=True), "B": ModelInfo("B", "maya-s")}
    sched = SwapScheduler(snapshot=lambda: Snapshot(infos, False), loader=lambda alias: asyncio.sleep(0.3),
                          settings=lambda: Settings(aging_seconds=30.0, prefetch=False), poll_seconds=0.02)

    async def scenario():
        waiter = asyncio.create_task(sched.acquire("B"))
        await asyncio.sleep(0.15)
        state = sched.wait_state("B")
        waiter.cancel()
        return state

    state = asyncio.run(asyncio.wait_for(scenario(), timeout=10))
    assert state is not None and state["kind"] == "queued_start" and state["waiting_for"] == ["A"]
    assert sched.wait_state("Z") is None, "待っていないモデルは None（プリフィル側へ）"
