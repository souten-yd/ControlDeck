"""RunPod の Strata・Maya のエンジンの行（試作）の試験。

目的: (1) 目録にエンジンの行があり、行ごとに Pod／Serverless の可否と理由（shapes）を持つ。既定（設定を切ったまま）は Pod も作れない
(2) 設定「エンジンを使う」を入れると Strata の行だけ Pod が作れ、Maya は公式イメージが無いので理由つきで断る。Serverless は理由つきで断る
(3) Strata の Pod は公式イメージ・環境変数の台本・Pod ごとの鍵（環境変数 API_KEY）・8080 の口で作られ、ControlDeck の鍵は渡さず、ノードは 8080 の中継へ登録される
(4) ボリュームがあれば Secure Cloud で付ける（無ければ付けない）。見積りに月額と「消さない限り課金が続く」を出す。使っていないボリュームだけを消せる
(5) 「試しに動かす」は Strata の行でも 起こす→1 回推論→必ず消す。上限は 1 回 1 ドルまで
根拠: 2026-12-05 利用者「Strata とか Maya を使って大きなモデルを動かせるように」「Inkling を安い GPU で Strata で起動できるか確認」。RunPod の API は全部模擬。
対象: feature:ai-gateway, api:POST /api/v1/runpod/catalog/eval, file:backend/app/models_mgmt/runpod_engines.py
"""
from __future__ import annotations

import json

import httpx
import pytest

from app.models_mgmt import nodes, runpod, runpod_catalog as cat, runpod_eval as ev, runpod_lifecycle as life
from tests.test_runpod_eval import EvalFake, lf as _lf, pods_left  # noqa: F401
from tests.test_runpod_lifecycle import run

INK = "inkling-2-mini-strata-sq20"


class EngineFake(EvalFake):
    def __init__(self):
        super().__init__()
        self.volumes: list[dict] = []
        self.engine_bodies: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if request.url.host.endswith(".proxy.runpod.net") and path == "/v1/models" and self.pod_key_of(request.url.host.split(".")[0].rsplit("-", 1)[0]):
            return httpx.Response(200, json={"data": [{"id": "inkling-2-mini"}]}) if request.headers.get("authorization", "").endswith(
                self.pod_key_of(request.url.host.split(".")[0].rsplit("-", 1)[0])) else httpx.Response(401, json={})
        if request.url.host.endswith(".proxy.runpod.net") and path == "/v1/chat/completions":
            body = json.loads(request.content)
            assert body["model"] == "inkling-2-mini"      # Strata が名乗る名前（台帳の名前ではない）
            assert set(body) <= {"model", "messages", "max_tokens", "temperature"}      # Qwen 用の引数を渡さない
        if path == "/v2/network-volumes" and method == "GET":
            return httpx.Response(200, json={"networkVolumes": self.volumes})
        if path == "/v2/pods" and method == "POST":
            body = json.loads(request.content)
            if "API_KEY" in (body.get("env") or {}):
                self.engine_bodies.append(body)
                resp = super().handler(request)
                self.pod_keys[resp.json()["id"]] = body["env"]["API_KEY"]
                return resp
        return super().handler(request)


@pytest.fixture()
def lf(_lf):  # noqa: F811
    return _lf


def _install(fake):
    runpod._transport = httpx.MockTransport(fake.handler)  # noqa: SLF001
    return fake


@pytest.fixture()
def ef(lf):
    return _install(_copy_state(lf))


def _copy_state(old):
    new = EngineFake()
    return new


def rows():
    return {r["id"]: r for r in run(cat.build())["rows"]}


def test_engine_rows_have_shapes_and_are_off_by_default(ef):
    r = rows()
    ink = r[INK]
    assert ink["engine"] == "strata" and ink["vram_need_gb"] == 24 and ink["weights_gb"] == 19.4 and ink["volume_usd_month"] == 2.8
    assert ink["shapes"]["pod"]["ok"] is False and "エンジンを使う" in ink["shapes"]["pod"]["reason"]      # 既定は使わない
    assert ink["shapes"]["serverless"]["ok"] is False and ink["shapes"]["serverless"]["reason"]
    assert r["glm-5.3-flash-maya-xs"]["shapes"]["pod"]["ok"] is False and "公式のイメージが無く" in r["glm-5.3-flash-maya-xs"]["shapes"]["pod"]["reason"]
    assert r["qwen3-4b-instruct"]["shapes"]["pod"]["ok"] and r["qwen3-4b-instruct"]["shapes"]["serverless"]["ok"]       # vLLM の行は今のまま
    with pytest.raises(runpod.RunpodError, match="エンジンを使う"):
        run(cat.prepare(entry_id=INK, shape="pod", hours=1, gpu_id=None, data_class="public", confirm=True))


def test_flag_enables_strata_pod_but_never_serverless_or_maya(ef):
    runpod.update_settings(engines_enabled=True)
    r = rows()
    assert r[INK]["shapes"]["pod"]["ok"] and r[INK]["plans"]["pod"]["ok"] and "serverless" not in r[INK]["plans"] or not r[INK]["plans"].get("serverless")
    assert "未対応" in r[INK]["shapes"]["serverless"]["reason"]
    with pytest.raises(runpod.RunpodError, match="未対応"):
        run(cat.estimate(entry_id=INK, shape="serverless"))
    with pytest.raises(runpod.RunpodError, match="公式のイメージが無く"):
        run(cat.prepare(entry_id="glm-5.3-flash-maya-xs", shape="pod", hours=1, gpu_id=None, data_class="public", confirm=True))
    assert not ef.posts


def test_strata_pod_uses_official_image_env_script_pod_key_and_8080(ef):
    runpod.update_settings(engines_enabled=True)
    info = run(cat.prepare(entry_id=INK, shape="pod", hours=1, gpu_id=None, data_class="public", confirm=True))
    body = ef.engine_bodies[0]
    assert body["image"].startswith("ghcr.io/niko1221/strata:") and body["env"]["FAMILY"] == "inkling-2-mini" and body["env"]["MODEL"] == "SQ-20"
    assert "8080/http" in body["ports"] and "cmd" not in body and body["minRAMPerGPU"] == 32 and body["disk"] == 60
    assert body["env"]["API_KEY"].startswith("pk-") and "mounts" not in body                      # ボリュームが無ければ付けない
    assert "controldeck" not in json.dumps(body).lower()
    node = nodes.get(runpod.POD_NODE_PREFIX + info["id"])
    assert node["base_url"].endswith("-8080.proxy.runpod.net/v1") and node["models"] == ["inkling-2-mini"] and not node.get("pending")
    assert runpod.created_items()[info["id"]]["port"] == 8080
    run(life.release(info["id"]))


def test_existing_volume_is_mounted_secure_only_and_estimate_shows_monthly_cost(ef):
    runpod.update_settings(engines_enabled=True)
    ef.volumes = [{"id": "vol9", "name": "cd-models-strata", "size": 40, "dataCenterId": "EU-X"}]
    runpod.remember_created("vol9", "volume", "cd-models-strata", size_gb=40)
    est = run(cat.estimate(entry_id=INK, shape="pod", hours=1))
    assert est["volume"]["existing"] and est["volume"]["usd_month"] == 2.8 and "課金が続" in est["volume"]["warning"]
    run(cat.prepare(entry_id=INK, shape="pod", hours=1, gpu_id=None, data_class="public", confirm=True))
    body = ef.engine_bodies[0]
    assert body["cloud"] == "SECURE" and body["mounts"]["network"] == [{"volumeId": "vol9", "path": "/data"}] and body["dataCenterIds"] == ["EU-X"]
    summary = run(cat.volumes_summary())
    assert summary["total_usd_month"] == 2.8 and summary["items"][0]["in_use"] is True and "課金が続" in summary["warning"]


def test_unused_volumes_can_be_deleted_but_used_and_foreign_ones_stay(ef):
    ef.volumes = [{"id": "volA", "name": "cd-a", "size": 100, "dataCenterId": "X"}, {"id": "volB", "name": "cd-b", "size": 50, "dataCenterId": "X"},
                  {"id": "volF", "name": "mine", "size": 10, "dataCenterId": "X"}]
    runpod.remember_created("volA", "volume", "cd-a", size_gb=100)
    runpod.remember_created("volB", "volume", "cd-b", size_gb=50)
    runpod.remember_created("podX", "pod", "cd-p", volume_id="volB")
    with pytest.raises(runpod.RunpodError, match="confirm"):
        run(life.delete_unused_volumes(confirm=False))
    out = run(life.delete_unused_volumes(confirm=True))
    assert out == {"deleted": ["volA"], "saved_usd_per_month": 7.0} and ef.deleted == ["volA"]


def test_eval_on_strata_row_runs_infers_and_deletes_with_one_dollar_cap(ef):
    runpod.update_settings(engines_enabled=True)
    rec = run(ev.run_eval(entry_id="inkling-2-mini-strata-sq15"))
    assert rec["ok"] and rec["engine"] == "strata" and rec["deleted"] is True and not pods_left(ef) and rec["tok_s"] > 0
    assert rec["max_usd"] == 1.0
    over = run(ev.run_eval(entry_id=INK, max_usd=1.5))
    assert over["ok"] is False and "1 ドル" in over["error"] and not pods_left(ef)
    assert ev.start.__doc__ and cat.eval_ok(cat.entry(INK)) and not cat.eval_ok(cat.entry("qwen3.8-flash-next-strata"))      # 取得の大きい行は対象外
    with pytest.raises(runpod.RunpodError, match="1 ドルまで"):
        ev.start(entry_id=INK, confirm=True, max_usd=1.5)


def test_eval_on_strata_row_refuses_when_flag_off(ef):
    with pytest.raises(runpod.RunpodError, match="エンジンを使う"):
        ev.start(entry_id=INK, confirm=True)
    ev.reset()
