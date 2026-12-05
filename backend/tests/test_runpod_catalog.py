"""RunPod の「使えるもの目録」と、Nexarch の担い手「RunPod の API サーバー」の試験。

目的: (1) 目録: 行ごとに重み・必要 VRAM の目安・Pod／Serverless の構成と実カタログの単価が出る。重みが公開されていない行（GLM-5.4）・大きすぎる行は
「用意できない」理由つきで、推測の数字を入れない (2) 見積り→確認(confirm)→用意の順で、1 日の上限を超える・区分が守る／不明なら RunPod へ何も送らない
(3) Nexarch: 守る資料・区分不明・閉じたチームでは担い手に入れられず・走らせず、public のチームだけ。同じモデルは使い回し、チームの上限を超える準備は断る
(4) アイドルで止める時間（チームの idle_min）を見張りが使う (5) OpenCode の設定が区分のヘッダを付ける（RunPod のノードは区分を名乗る要求だけ振られる）
根拠: 2026-12-04 利用者「RunPod の利用効率・開発用の API サーバーとして Nexarch などに柔軟に組み込めるように／カタログにして Models に追加」。上限は 1 日 5 ドル。
RunPod の API は全部模擬（httpx.MockTransport）。本物の API・お金のかかる操作は呼ばない。
対象: feature:ai-gateway, api:GET /api/v1/runpod/catalog, file:backend/app/models_mgmt/runpod_catalog.py, file:backend/app/models_mgmt/runpod_team.py
"""
from __future__ import annotations

import asyncio

import pytest

from app.commander import consoles, settings as commander_settings, teams
from app.integrations.opencode import provider
from app.models_mgmt import runpod, runpod_catalog as cat, runpod_lifecycle as life, runpod_team
from tests.conftest import CSRF_HEADERS
from tests.test_runpod_lifecycle import lf, run  # noqa: F401 - 模擬の RunPod（fixture）

Q27 = "qwen3.8-27b"
Q27_MODEL = "Qwen/Qwen3.8-27B-FP8"


@pytest.fixture()
def team_store(monkeypatch, tmp_path):
    class _M:
        sessions: dict = {}

        def list_sessions(self):
            return []

        def __getattr__(self, name):
            return lambda *a, **k: None

    monkeypatch.setattr(teams, "_path", lambda: tmp_path / "teams.json")
    monkeypatch.setattr(commander_settings, "_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr(teams, "_make_workdir", lambda name: {"workdir": str(tmp_path), "workdir_folder": "w", "workdir_name": "w"})
    monkeypatch.setattr(teams, "_console_ids", lambda: {})
    monkeypatch.setattr(consoles, "manager", _M())


# ---- 目録 ----

def test_catalog_rows_have_weights_vram_and_cheapest_plans(lf):
    data = run(cat.build())
    rows = {r["id"]: r for r in data["rows"]}
    q = rows[Q27]
    assert q["weights_gb"] == pytest.approx(30.9, abs=0.1) and q["vram_need_gb"] == pytest.approx(30.9 * 1.2 + 2, abs=0.2)
    assert q["plans"]["pod"]["ok"] and q["plans"]["pod"]["gpu_id"] == "GPU-48"          # 39 GB を満たす中でいちばん安い（模擬の単価）
    assert q["plans"]["pod"]["rate_per_hr"] == 0.6 and q["plans"]["pod"]["est_usd"] == pytest.approx(1.35)
    assert q["plans"]["serverless"]["rate_per_hr"] == 0.9
    assert data["guide"]["one_line"] and data["guide"]["rules"] and data["version"] == cat.CATALOG_VERSION
    assert data["daily_limit_usd"] == 5.0 and data["remaining_usd"] == 5.0


def test_rows_that_cannot_be_prepared_say_why_and_have_no_made_up_numbers(lf):
    rows = {r["id"]: r for r in run(cat.build())["rows"]}
    glm54 = rows["glm-5.4"]
    assert glm54["serve"] is False and glm54["weights_gb"] is None and glm54["vram_need_gb"] is None and "公開されていません" in glm54["serve_note"]
    assert rows["glm-5.3-flash"]["serve"] is True and rows["glm-5.3-flash"]["plans"]["pod"]["ok"] is False   # 模擬の GPU では足りない→理由つき
    assert rows["glm-5.3"]["serve"] is False and rows["qwen-image-2.1"]["serve"] is False


def test_catalog_without_key_returns_the_table_without_prices(lf):
    runpod.update_settings(clear_key=True)
    data = run(cat.build())
    assert data["live"] is False and "未設定" in data["live_note"]
    assert data["rows"][0]["plans"]["pod"]["ok"] is False


def test_estimate_does_not_create_and_flags_over_limit(lf):
    est = run(cat.estimate(entry_id=Q27, shape="pod", hours=2))
    assert est["ok"] and est["est_usd"] == pytest.approx(1.35) and est["limit_usd"] == 5.0 and not lf.posts
    over = run(cat.estimate(entry_id=Q27, shape="pod", hours=20))                    # 12 ドル > 残り 5 ドル
    assert over["ok"] is False and "足りません" in over["reason"] and not lf.posts


def test_prepare_needs_confirm_and_a_public_class_and_respects_limit(lf):
    with pytest.raises(runpod.RunpodError, match="確かめ"):
        run(cat.prepare(entry_id=Q27, shape="pod", hours=1, gpu_id=None, data_class="public", confirm=False))
    for cls in ("confidential", "", None, "standards"):
        with pytest.raises(runpod.RunpodError):
            run(cat.prepare(entry_id=Q27, shape="pod", hours=1, gpu_id=None, data_class=cls, confirm=True))
    assert not lf.posts                                                              # 区分で断った間は RunPod へ何も送らない
    with pytest.raises(runpod.RunpodError):
        run(cat.prepare(entry_id=Q27, shape="pod", hours=50, gpu_id=None, data_class="public", confirm=True))   # 上限超え
    assert not lf.posts
    made = run(cat.prepare(entry_id=Q27, shape="pod", hours=1, gpu_id=None, data_class="public", confirm=True))
    assert made["shape"] == "pod" and lf.posts[-1][1]["gpu"]["id"] == "GPU-48"
    with pytest.raises(runpod.RunpodError, match="対象外|公開されていません"):
        run(cat.estimate(entry_id="glm-5.4", shape="pod"))


def test_shape_is_explicit_not_decided_by_hours(lf):
    made = run(cat.prepare(entry_id=Q27, shape="serverless", hours=5, gpu_id=None, data_class="public", confirm=True))
    assert made["shape"] == "serverless"


def test_catalog_api_reads_and_prepare_is_audited(lf, admin_client):
    got = admin_client.get("/api/v1/runpod/catalog")
    assert got.status_code == 200 and got.json()["rows"]
    est = admin_client.post("/api/v1/runpod/catalog/estimate", headers=CSRF_HEADERS, json={"entry_id": Q27, "shape": "pod", "hours": 1})
    assert est.status_code == 200 and est.json()["ok"]
    no = admin_client.post("/api/v1/runpod/catalog/prepare", headers=CSRF_HEADERS,
                           json={"entry_id": Q27, "shape": "pod", "hours": 1, "data_class": "confidential", "confirm": True})
    assert no.status_code == 409 and not lf.posts
    ok = admin_client.post("/api/v1/runpod/catalog/prepare", headers=CSRF_HEADERS,
                           json={"entry_id": Q27, "shape": "pod", "hours": 1, "data_class": "public", "confirm": True})
    assert ok.status_code == 200


# ---- Nexarch の担い手 ----

def _member(model=Q27_MODEL, ident="h1"):
    return {"id": ident, "kind": "headless", "cli": "opencode", "account": "default", "role": "developer", "model": model, "runpod": True}


def test_team_cannot_use_runpod_when_class_unknown_protected_or_closed(team_store):
    team = teams.create_team("t")
    assert "分からない" in runpod_team.problem(team)
    with pytest.raises(teams.TeamError, match="区分が分からない"):
        teams.set_members(team["id"], [_member()])
    with pytest.raises(teams.TeamError, match="守る資料のチーム"):
        teams.update_team(team["id"], {"data_class": "confidential"})
    teams.update_team(team["id"], {"data_class": "public"})
    assert runpod_team.problem(teams.find_team(team["id"]) if hasattr(teams, "find_team") else {**team, "data_class": "public"}) == ""
    saved = teams.set_members(team["id"], [_member()])
    assert saved["members"][0]["runpod"] is True and not teams.member_is_local(saved["members"][0])
    with pytest.raises(teams.TeamError, match="外してください"):
        teams.update_team(team["id"], {"data_class": ""})                            # 担い手がいる間は区分を外せない
    with pytest.raises(teams.TeamError, match="外してください"):
        teams.update_team(team["id"], {"local_only": True})                          # 閉じたチームにもできない
    assert "閉じたチーム" in runpod_team.problem({"data_class": "public", "local_only": True})


def test_member_model_must_be_a_servable_catalog_row(team_store):
    team = teams.create_team("t")
    teams.update_team(team["id"], {"data_class": "public"})
    for model in ("org/unknown-model", "Qwen/Qwen-Image-2.1", "zai-org/GLM-5.3"):
        with pytest.raises(teams.TeamError):
            teams.set_members(team["id"], [_member(model)])


def test_dispatch_blocker_and_candidates_exclude_runpod_when_not_allowed(team_store):
    from app.commander import team_dispatch

    team = {"id": "x", "data_class": "", "members": [_member()], "tasks": [], "fallback": []}
    task = {"id": 1, "status": "todo", "files": []}
    assert "分からない" in team_dispatch.blocker(team, task, team["members"][0], check_overlap=False)
    assert team_dispatch.candidates(team, "other", set(), {}) == []
    team["data_class"] = "public"
    assert team_dispatch.blocker(team, task, team["members"][0], check_overlap=False) == ""


def test_ensure_server_refuses_protected_class_without_calling_runpod(lf):
    for cls in ("confidential", "", None):
        with pytest.raises(runpod.RunpodError):
            run(runpod_team.ensure_server(model=Q27_MODEL, data_class=cls, cfg={}))
    assert not lf.posts


def test_ensure_server_creates_once_then_reuses_and_records_idle(lf):
    cfg = {"shape": "pod", "idle_min": 7, "hours": 1}
    first = run(runpod_team.ensure_server(model=Q27_MODEL, data_class="public", cfg=cfg))
    assert first["created"] and runpod.created_items()[first["id"]]["idle_min"] == 7
    again = run(runpod_team.ensure_server(model=Q27_MODEL, data_class="public", cfg=cfg))
    assert again["reused"] and again["id"] == first["id"] and len([p for p in lf.posts if p[0] == "/v2/pods"]) == 1


def test_team_limit_refuses_a_prepare_that_would_cost_more(lf):
    with pytest.raises(runpod.RunpodError, match="チームの上限"):
        run(runpod_team.ensure_server(model=Q27_MODEL, data_class="public", cfg={"shape": "pod", "hours": 2, "limit_usd": 0.5}))
    assert not [p for p in lf.posts if p[0] == "/v2/pods"]
    run(runpod_team.ensure_server(model=Q27_MODEL, data_class="public", cfg={"shape": "pod", "hours": 1, "limit_usd": 1.0}))


def test_pod_is_stopped_after_the_teams_idle_minutes_not_the_global_ones(lf):
    runpod.update_settings(idle_stop_min=60)
    made = run(runpod_team.ensure_server(model=Q27_MODEL, data_class="public", cfg={"shape": "pod", "idle_min": 5, "hours": 1}))
    import time as _t
    runpod._touch[made["id"]] = _t.time() - 3 * 60  # noqa: SLF001
    assert made["id"] not in run(runpod.guard_once())["stopped"]                      # 3 分では止めない
    runpod._touch[made["id"]] = _t.time() - 6 * 60  # noqa: SLF001
    assert made["id"] in run(runpod.guard_once())["stopped"]                          # 5 分を超えたので全体の 60 分を待たず止める


def test_opencode_config_carries_data_class_header_only_when_given():
    base = dict(base_url="http://127.0.0.1:1/api/v1/llm/v1", model="m")
    with_class = provider._config_payload("j", **base, data_class="public")
    without = provider._config_payload("j", **base)
    assert with_class["provider"]["controldeck"]["options"]["headers"]["x-control-deck-data-class"] == "public"
    assert "x-control-deck-data-class" not in without["provider"]["controldeck"]["options"]["headers"]


def test_clean_config_bounds():
    assert runpod_team.clean_config(None)["shape"] == "pod"
    for bad in ({"shape": "x"}, {"idle_min": 0}, {"idle_min": 999}, {"hours": 99}, {"limit_usd": -1}, {"gpu_id": "a;b"}):
        with pytest.raises(runpod.RunpodError):
            runpod_team.clean_config(bad)


def test_rows_carry_the_latest_successful_measured_eval(lf):
    # 目的: 一覧の「性能」に、試しに動かした実測の tok/s を出す（失敗は使わない・無ければ None）。根拠: 2026-12-05 利用者の一覧化の依頼。
    from app.models_mgmt import runpod
    runpod.eval_log_add({"entry_id": Q27, "ok": True, "tok_s": 20.5, "startup_s": 100, "infer_s": 2, "gpu": "L40S", "at": 1})
    runpod.eval_log_add({"entry_id": Q27, "ok": False, "tok_s": None, "at": 2})
    rows = {r["id"]: r for r in run(cat.build())["rows"]}
    assert rows[Q27]["measured"]["tok_s"] == 20.5
    assert all(r["measured"] is None for i, r in rows.items() if i != Q27)
