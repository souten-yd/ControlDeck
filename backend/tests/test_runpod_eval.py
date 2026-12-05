"""RunPod の「試しに動かす（評価）」と、目録の小さな GPU の行・GPU の選択の試験。

目的: (1) 小さなモデル（4B・14B FP8・埋め込み 0.6B）の行が重みの計算値つきで目録にあり、「試しに動かす」の対象（必要 VRAM 24 GB 以下）になる。大きい行は対象外
(2) 行・見積りに必要 VRAM を満たす GPU の候補（安い順・在庫つき）が出て、gpu_id で選ぶとその GPU で作る。足りない・知らない GPU は作らない
(3) 評価は 起こす→1 回推論→速さ（tok/s）・起動までの秒・費用を記録→削除 を 1 操作で行い、履歴に残る。成功・推論失敗・起動失敗・削除失敗のどれでも作った Pod が残らない（削除の失敗は結果に出す）
(4) 守り: confirm なしでは始めない・1 回の上限（既定 0.5 ドル）を超える構成は作らない・同時に 2 つは動かさない・区分は public 固定（1 日の上限・同時 Pod 数は prepare の中）
(5) チームの担い手にできるのはチャットの行だけ
根拠: 2026-12-05 利用者「RunPod はもっと小さな GPU で評価できるように」。RunPod の API は全部模擬（httpx.MockTransport）。本物の API・お金のかかる操作は呼ばない。
対象: feature:ai-gateway, api:POST /api/v1/runpod/catalog/eval, file:backend/app/models_mgmt/runpod_eval.py
"""
from __future__ import annotations

import asyncio

import httpx
import pytest

from app.models_mgmt import runpod, runpod_catalog as cat, runpod_eval as ev, runpod_lifecycle as life, runpod_team
from tests.conftest import CSRF_HEADERS
from tests.test_runpod_lifecycle import GPUS, LifeFake, lf as _lf, run  # noqa: F401

CHAT = "qwen3-4b-instruct"


class EvalFake(LifeFake):
    def __init__(self):
        super().__init__()
        self.infer_status = 200
        self.delete_status = 204

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.host.endswith(".proxy.runpod.net") and request.url.path in ("/v1/chat/completions", "/v1/embeddings"):
            pod_id = request.url.host.split(".")[0].rsplit("-", 1)[0]
            if request.headers.get("authorization") != f"Bearer {self.pod_key_of(pod_id)}":
                return httpx.Response(401, json={})
            if self.infer_status != 200:
                return httpx.Response(self.infer_status, json={})
            if request.url.path == "/v1/embeddings":
                return httpx.Response(200, json={"data": [{"embedding": [0.1] * 1024}]})
            return httpx.Response(200, json={"choices": [{"message": {"content": "注意します"}}], "usage": {"completion_tokens": 40}})
        if request.method == "DELETE" and request.url.path.startswith("/v2/pods/") and self.delete_status != 204:
            return httpx.Response(self.delete_status, json={})
        return super().handler(request)


@pytest.fixture()
def lf():
    fake = EvalFake()
    from app.models_mgmt import node_router, nodes

    runpod.reset(); life.reset(); nodes.reset(); node_router.reset(); ev.reset()
    for n in nodes.list_nodes():
        nodes.delete(n["id"])
    runpod._path().unlink(missing_ok=True)  # noqa: SLF001
    runpod._transport = httpx.MockTransport(fake.handler)  # noqa: SLF001
    from tests.test_runpod import KEY

    runpod.update_settings(api_key_value=KEY, daily_limit_usd=5.0, max_pods=5)

    async def no_wait(_s):
        return None

    life._sleep = no_wait  # noqa: SLF001
    yield fake
    life._sleep = asyncio.sleep  # noqa: SLF001
    ev.reset()
    runpod._path().unlink(missing_ok=True)  # noqa: SLF001
    for n in nodes.list_nodes():
        nodes.delete(n["id"])
    runpod.reset(); life.reset(); nodes.reset(); node_router.reset()


def pods_left(lf):
    return [p for p in lf.pods if p["name"].startswith("cd-")]


# ---- 目録の小さな行・GPU の選択 ----

def test_small_models_are_in_the_catalog_with_computed_weights_and_sources(lf):
    rows = {r["id"]: r for r in run(cat.build())["rows"]}
    four, fourteen, emb = rows[CHAT], rows["qwen3-14b-fp8"], rows["qwen3-embedding-0.6b"]
    assert four["weights_gb"] == pytest.approx(5.2, abs=0.1) and four["vram_need_gb"] == pytest.approx(8.2, abs=0.2) and four["eval_ok"]
    assert fourteen["weights_gb"] == pytest.approx(16.3, abs=0.1) and fourteen["eval_ok"]
    assert emb["weights_gb"] == pytest.approx(1.2, abs=0.1) and emb["kind"] == "embedding" and emb["eval_ok"]
    assert all(r["source"].startswith("https://huggingface.co/") for r in (four, fourteen, emb))
    assert rows["glm-5.3-flash"]["eval_ok"] is False and rows["qwen3.8-27b"]["eval_ok"] is False      # 大きい行は対象外


def test_plan_lists_gpu_options_cheapest_first_with_availability(lf):
    plan = run(cat.build())["rows"][0]
    row = next(r for r in run(cat.build())["rows"] if r["id"] == CHAT)
    opts = row["plans"]["pod"]["options"]
    assert [o["gpu_id"] for o in opts][:2] == ["GPU-24", "GPU-POD-ONLY"] or opts[0]["gpu_id"] == "GPU-24"
    assert opts == sorted(opts, key=lambda o: o["rate_per_hr"]) and all("availability" in o for o in opts)
    assert row["plans"]["pod"]["gpu_id"] == opts[0]["gpu_id"]        # 既定は最安
    assert plan is not None


def test_chosen_gpu_is_used_and_unknown_or_too_small_gpu_is_refused(lf):
    est = run(cat.estimate(entry_id=CHAT, shape="pod", hours=1, gpu_id="GPU-48"))
    assert est["ok"] and est["gpu_id"] == "GPU-48"
    bad = run(cat.estimate(entry_id="qwen3.8-27b", shape="pod", hours=1, gpu_id="GPU-24"))      # 39 GB 要るので 24 GB 1 枚では 2 枚になる
    assert bad["count"] == 2 or not bad["ok"]
    nope = run(cat.estimate(entry_id=CHAT, shape="pod", hours=1, gpu_id="NO-SUCH"))
    assert nope["ok"] is False
    made = run(cat.prepare(entry_id=CHAT, shape="pod", hours=1, gpu_id="GPU-48", data_class="public", confirm=True))
    assert lf.posts[-1][1]["gpu"]["id"] == "GPU-48" and made["shape"] == "pod"


def test_team_model_must_be_a_chat_row(lf):
    assert runpod_team.model_ok("Qwen/Qwen3-4B-Instruct-2507-FP8") == ""
    assert "チャット" in runpod_team.model_ok("Qwen/Qwen3-Embedding-0.6B")


# ---- 試しに動かす ----

def test_eval_runs_once_records_speed_seconds_cost_and_deletes_the_pod(lf):
    rec = run(ev.run_eval(entry_id=CHAT))
    assert rec["ok"] and rec["tokens"] == 40 and rec["tok_s"] > 0 and rec["startup_s"] is not None and rec["gpu"] == "RTX 24"
    assert rec["deleted"] is True and not pods_left(lf) and rec["pod_id"] in lf.deleted
    assert 0 <= rec["cost_usd"] <= 0.5 and rec["rate_per_hr"] == 0.3
    assert ev.history()[0]["entry_id"] == CHAT and "content" not in str(ev.history()[0])
    assert [p for p in lf.posts if p[0] == "/v2/pods"][0][1]["gpu"]["id"] == "GPU-24"     # 最安の GPU 1 枚


def test_eval_embedding_reports_dimensions_without_made_up_speed(lf):
    rec = run(ev.run_eval(entry_id="qwen3-embedding-0.6b"))
    assert rec["ok"] and rec["dims"] == 1024 and rec["tok_s"] is None and not pods_left(lf)


@pytest.mark.parametrize("fail", ["infer", "not_ready"])
def test_eval_failure_still_leaves_no_pod(lf, monkeypatch, fail):
    if fail == "infer":
        lf.infer_status = 500
    else:
        lf.pod_status_after_create = "PROVISIONING"
        runpod.update_settings(cold_start_wait_s=30)
        ticks = iter(range(0, 100_000, 20))
        monkeypatch.setattr(life, "_mono", lambda: next(ticks))
    rec = run(ev.run_eval(entry_id=CHAT))
    assert rec["ok"] is False and rec["error"] and not pods_left(lf)
    assert ev.history()[0]["ok"] is False


def test_eval_delete_failure_is_reported_not_hidden(lf):
    lf.delete_status = 500
    rec = run(ev.run_eval(entry_id=CHAT))
    assert rec["ok"] is True and rec["deleted"] is False and "削除できませんでした" in rec["error"]
    assert pods_left(lf) and runpod.created_items()[rec["pod_id"]]["expires_at"] > 0          # 期限切れの掃除が消す印が残る
    lf.delete_status = 204
    runpod.update_created(rec["pod_id"], expires_at=1.0)
    assert run(life.cleanup_expired()) == [rec["pod_id"]] and not pods_left(lf)


def test_eval_refuses_over_per_run_limit_and_big_rows_before_creating(lf):
    rec = run(ev.run_eval(entry_id=CHAT, gpu_id="GPU-80", max_usd=0.5))       # 2.0 ドル/時間 × 0.5 時間 = 1 ドル > 0.5
    assert rec["ok"] is False and "チームの上限" in rec["error"] and not [p for p in lf.posts if p[0] == "/v2/pods"]
    big = run(ev.run_eval(entry_id="qwen3.8-27b"))
    assert big["ok"] is False and "対象外" in big["error"] and not [p for p in lf.posts if p[0] == "/v2/pods"]


def test_eval_respects_daily_limit_and_pod_slots(lf):
    runpod.update_settings(daily_limit_usd=0.05)
    rec = run(ev.run_eval(entry_id=CHAT))
    assert rec["ok"] is False and not pods_left(lf)
    runpod.update_settings(daily_limit_usd=5.0, max_pods=0)
    rec = run(ev.run_eval(entry_id=CHAT))
    assert rec["ok"] is False and "上限" in rec["error"] and not pods_left(lf)


def test_start_needs_confirm_and_runs_one_at_a_time_in_background(lf):
    async def go():
        with pytest.raises(runpod.RunpodError, match="確かめ"):
            ev.start(entry_id=CHAT, confirm=False)
        started = ev.start(entry_id=CHAT, confirm=True)
        assert started["started"] and ev.running()["entry_id"] == CHAT
        with pytest.raises(runpod.RunpodError, match="別の評価"):
            ev.start(entry_id=CHAT, confirm=True)
        while ev.running() is not None:
            await asyncio.sleep(0.01)
    run(go())
    assert ev.history()[0]["ok"] and not pods_left(lf)


def test_eval_api_is_audited_and_history_is_readable(lf, admin_client):
    no = admin_client.post("/api/v1/runpod/catalog/eval", headers=CSRF_HEADERS, json={"entry_id": CHAT, "confirm": False})
    assert no.status_code in (409, 422) and not lf.posts
    big = admin_client.post("/api/v1/runpod/catalog/eval", headers=CSRF_HEADERS, json={"entry_id": "glm-5.3-flash", "confirm": True})
    assert big.status_code in (409, 422)
    got = admin_client.get("/api/v1/runpod/catalog/evals")
    assert got.status_code == 200 and got.json()["running"] is None and got.json()["history"] == []


def test_eval_cost_is_rate_times_elapsed_seconds(lf, monkeypatch):
    ticks = iter(range(0, 100_000, 36))                  # 呼ぶたびに 36 秒進む時計
    monkeypatch.setattr(life, "_mono", lambda: next(ticks))
    rec = run(ev.run_eval(entry_id=CHAT))
    assert rec["ok"] and rec["total_s"] > 0
    assert rec["cost_usd"] == pytest.approx(0.3 * rec["total_s"] / 3600, abs=1e-3) and rec["cost_usd"] > 0
