"""目的: Add-on が使う資源 lease と Job の API が、所有者・範囲・上限を守り、冪等であること。
評価: 所有者の強制・host Job の束縛・優先度、lease の更新・確認・無効化後の失敗、Job の更新が段階順・単調・レート制限を守ること、終了の整合の冪等、host_bytes（RAM 併載）の受け渡し、利用者ごとの同時上限が保たれる。
対象: feature:addons, feature:features-registry, file:backend/app/addon_runtime/resources.py
"""
from __future__ import annotations

import time
from copy import deepcopy

import pytest

from app.resources.broker import ResourceBroker
from app.resources.devices import fake_devices
from tests.conftest import CSRF_HEADERS
from tests.test_addon_contract import addon_manifest


@pytest.fixture()
def runtime_api(admin_client, monkeypatch, tmp_path):
    from app.addon_runtime import resources as runtime_resources
    from app.jobs import service as jobs
    from app.addons import health, registry, router as addon_router, tokens
    from app.addons.schema import AddonHealthReport
    from app.database import SessionLocal
    from app.models import User

    data = tmp_path / "runtime-api-data"
    # Each fixture registry/broker owns its own jobs; do not retain active jobs
    # from an earlier fixture or exhaust the per-owner admission limit.
    monkeypatch.setattr(jobs, "_jobs", {})
    monkeypatch.setattr(registry, "data_dir", lambda: data)
    monkeypatch.setattr(tokens, "data_dir", lambda: data)
    registry.reset_runtime_state_for_tests()
    health.reset_for_tests()
    broker = ResourceBroker(fake_devices(100))
    monkeypatch.setattr(runtime_resources, "broker", broker)

    async def healthy(addon_id: str, client=None):
        return registry.update_health(addon_id, AddonHealthReport.model_validate({
            "status": "healthy", "contract_version": "2.0",
        }))

    async def no_grace():
        return None

    monkeypatch.setattr(health, "recheck", healthy)
    monkeypatch.setattr(addon_router, "_wait_for_disable_grace", no_grace)
    monkeypatch.setattr(addon_router, "resource_broker", broker)
    manifest = deepcopy(addon_manifest())
    assert admin_client.post("/api/v1/addons", json=manifest, headers=CSRF_HEADERS).status_code == 201
    assert admin_client.post(
        "/api/v1/addons/fake-addon/enable",
        json={"granted_capabilities": ["jobs.write", "resources.acquire"]},
        headers=CSRF_HEADERS,
    ).status_code == 200
    with SessionLocal() as db:
        user_id = db.query(User).filter(User.username == "admin").one().id
    return admin_client, registry, tokens, broker, user_id


def headers(token: str, addon_id: str = "fake-addon") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Control-Deck-Addon-ID": addon_id}


def resource_body(job_id: str, *, priority: int = 0, workload_class: str = "interactive") -> dict:
    return {
        "job_id": job_id,
        "device": "auto",
        "vram": {
            "resident_bytes": 80,
            "execution_peak_bytes": 80,
            "cold_load_peak_bytes": 80,
            "headroom_bytes": 0,
            "confidence": "measured",
        },
        "compute_mode": "exclusive-preferred",
        "priority": priority,
        "class": workload_class,
        "estimated_runtime_sec": 12,
    }


def create_host_job(client, tokens, user_id: int):
    token = tokens.issue("fake-addon", subject=str(user_id), kind="service")
    response = client.post(
        "/api/v1/addon-runtime/fake-addon/jobs",
        json={"title": "画像生成"},
        headers=headers(token),
    )
    assert response.status_code == 201, response.text
    return response.json()["job"], token


def test_terminal_reconcile_from_new_call_is_idempotent_and_preserves_conflict(runtime_api):
    from app.jobs import service as jobs
    client, _registry, tokens, _broker, user_id = runtime_api
    target, _ = create_host_job(client, tokens, user_id)
    caller, _ = create_host_job(client, tokens, user_id)
    token = tokens.issue("fake-addon", subject=f"job:{caller['id']}", kind="service", actor_user_id=user_id)
    path = f"/api/v1/addon-runtime/fake-addon/jobs/{target['id']}/terminal/reconcile"
    payload = {"status": "succeeded", "result": {"asset_ids": ["asset_example"]}}
    first = client.post(path, json=payload, headers=headers(token))
    assert first.status_code == 200, first.text
    assert first.json()["disposition"] == "applied" and first.json()["terminal_matches"] is True
    jobs._jobs.pop(target["id"])
    second = client.post(path, json=payload, headers=headers(token))
    assert second.status_code == 200 and second.json()["disposition"] == "already_terminal"
    assert second.json()["terminal_matches"] is True
    conflict = client.post(path, json={"status": "failed", "error": "local_failure"}, headers=headers(token))
    assert conflict.status_code == 200 and conflict.json()["terminal_matches"] is False
    assert conflict.json()["status"] == "succeeded"
    assert jobs._db_get(target["id"])["result"] == payload["result"]
    assert jobs.get(target["id"]) is None
    assert jobs.get(caller["id"]).status == "running"


@pytest.mark.parametrize("case", ["no_actor", "wrong_actor", "finished_caller", "wrong_kind", "expired", "disabled", "too_large", "nonterminal"])
def test_terminal_reconcile_is_bounded_and_authorized(runtime_api, case):
    from app.jobs import service as jobs
    client, registry, tokens, _broker, user_id = runtime_api
    target, _ = create_host_job(client, tokens, user_id)
    caller, _ = create_host_job(client, tokens, user_id)
    claims = {"actor_user_id": user_id}
    payload = {"status": "failed", "error": "test_failure"}
    expected = 403
    if case == "no_actor":
        claims = {}
    elif case == "wrong_actor":
        claims = {"actor_user_id": user_id + 1000}
    elif case == "finished_caller":
        jobs.get(caller["id"]).status = "succeeded"
        expected = 409
    elif case == "wrong_kind":
        jobs.get(caller["id"]).kind = "addon.runtime.fake-addon-extra"
    elif case == "expired":
        claims["now"] = int(time.time()) - 601
        expected = 401
    elif case == "disabled":
        registry.set_enabled("fake-addon", False)
        expected = 409
    elif case == "too_large":
        payload["result"] = {"data": "x" * 17000}
        expected = 413
    elif case == "nonterminal":
        jobs._jobs.pop(target["id"])
        expected = 409
    token = tokens.issue("fake-addon", subject=f"job:{caller['id']}", kind="service", **claims)
    response = client.post(f"/api/v1/addon-runtime/fake-addon/jobs/{target['id']}/terminal/reconcile",
                           json=payload, headers=headers(token))
    assert response.status_code == expected, response.text
    assert jobs._db_get(target["id"])["status"] == "running"


@pytest.mark.parametrize("status", ["succeeded", "failed", "canceled", "interrupted"])
def test_job_control_reads_terminal_history_without_reviving_job(runtime_api, status):
    from app.jobs import service as jobs

    client, _registry, tokens, _broker, user_id = runtime_api
    value, user_token = create_host_job(client, tokens, user_id)
    job = jobs.get(value["id"])
    job.status = status
    jobs._db_write(job, finished=True)
    jobs._jobs.pop(job.id)
    path = f"/api/v1/addon-runtime/fake-addon/jobs/{job.id}"
    for token in (user_token, tokens.issue("fake-addon", subject=f"job:{job.id}", kind="service")):
        response = client.get(f"{path}/control", headers=headers(token))
        assert response.status_code == 200, response.text
        assert response.json() == {
            "host_job_id": job.id, "status": status,
            "cancel_requested": status == "canceled", "revision": job.revision,
        }
        assert client.post(f"{path}/credential/refresh", headers=headers(token)).status_code == 404
        assert client.patch(path, json={"phase": "succeeded", "status": "succeeded"}, headers=headers(token)).status_code == 404
    assert jobs.get(job.id) is None
    assert jobs._db_get(job.id)["status"] == status


@pytest.mark.parametrize("scope", ["owner", "job", "addon", "prefix", "running", "expired"])
def test_historical_job_control_preserves_authority(runtime_api, scope):
    from app.database import SessionLocal
    from app.jobs import service as jobs
    from app.models import Job as JobRow

    client, _registry, tokens, _broker, user_id = runtime_api
    value, token = create_host_job(client, tokens, user_id)
    job = jobs.get(value["id"])
    job.status = "interrupted"
    expected = 403
    if scope == "owner":
        from app.bootstrap import create_admin
        with SessionLocal() as db:
            job.owner_user_id = create_admin(db, "history-other-owner", "test-password-123").id
    elif scope == "job":
        token = tokens.issue("fake-addon", subject="job:another-job", kind="service")
    elif scope in {"addon", "prefix"}:
        job.kind = "addon.runtime.other" if scope == "addon" else "addon.runtime.fake-addon-extra"
        expected = 404
    elif scope == "running":
        job.status = "running"
        expected = 409
    elif scope == "expired":
        token = tokens.issue("fake-addon", subject=f"job:{job.id}", kind="service", now=int(time.time()) - 601)
        expected = 401
    jobs._db_write(job, finished=True)
    with SessionLocal() as db:
        row = db.get(JobRow, job.id)
        row.kind = job.kind
        row.owner_user_id = job.owner_user_id
        db.commit()
    jobs._jobs.pop(job.id)
    response = client.get(f"/api/v1/addon-runtime/fake-addon/jobs/{job.id}/control", headers=headers(token))
    assert response.status_code == expected, response.text
    assert jobs.get(job.id) is None


def test_user_subject_creates_job_and_job_subject_attaches_without_duplicate(runtime_api):
    client, _registry, tokens, _broker, user_id = runtime_api
    job, _user_token = create_host_job(client, tokens, user_id)
    attached = client.post(
        "/api/v1/addon-runtime/fake-addon/jobs",
        json={"title": "ignored on attach"},
        headers=headers(tokens.issue("fake-addon", subject=f"job:{job['id']}", kind="service")),
    )
    assert attached.status_code == 201
    assert attached.json()["created"] is False
    assert attached.json()["job"]["id"] == job["id"]


def test_job_subject_can_create_detached_durable_job(runtime_api):
    client, _registry, tokens, _broker, user_id = runtime_api
    parent, _user_token = create_host_job(client, tokens, user_id)
    from app.jobs import service as jobs

    jobs.get(parent["id"]).kind = "addon.agent_tool.fake-addon.generate"
    detached = client.post(
        "/api/v1/addon-runtime/fake-addon/jobs",
        json={"title": "durable child", "detached": True},
        headers=headers(
            tokens.issue("fake-addon", subject=f"job:{parent['id']}", kind="service")
        ),
    )
    assert detached.status_code == 201, detached.text
    body = detached.json()
    assert body["created"] is True
    assert body["job"]["id"] != parent["id"]
    assert body["job"]["kind"] == "addon.runtime.fake-addon"
    child_token = body["access_token"]
    claims = tokens.verify(child_token, addon_id="fake-addon", kind="service")
    assert claims["sub"] == f"job:{body['job']['id']}"
    updated = client.patch(
        f"/api/v1/addon-runtime/fake-addon/jobs/{body['job']['id']}",
        json={"phase": "complete", "status": "succeeded"},
        headers=headers(child_token),
    )
    assert updated.status_code == 200, updated.text
    denied = client.get(
        f"/api/v1/addon-runtime/fake-addon/jobs/{parent['id']}/control",
        headers=headers(child_token),
    )
    assert denied.status_code == 403
    parent_done = client.patch(
        f"/api/v1/addon-runtime/fake-addon/jobs/{parent['id']}",
        json={"phase": "complete", "status": "succeeded"},
        headers=headers(
            tokens.issue("fake-addon", subject=f"job:{parent['id']}", kind="service")
        ),
    )
    assert parent_done.status_code == 200, parent_done.text


def test_new_job_credential_preserves_actor_and_grant_scope(runtime_api):
    client, _registry, tokens, _broker, user_id = runtime_api
    original = tokens.issue(
        "fake-addon",
        subject="workflow:42",
        kind="service",
        actor_user_id=user_id,
        grant_ids=["grant:input"],
    )
    created = client.post(
        "/api/v1/addon-runtime/fake-addon/jobs",
        json={"title": "scoped execution"},
        headers=headers(original),
    )
    assert created.status_code == 201, created.text
    body = created.json()
    claims = tokens.verify(body["access_token"], addon_id="fake-addon", kind="service")
    assert claims["sub"] == f"job:{body['job']['id']}"
    assert claims["actor_user_id"] == user_id
    assert claims["grant_ids"] == ["grant:input"]
    assert claims["exp"] == body["expires_at"]
    completed = client.patch(
        f"/api/v1/addon-runtime/fake-addon/jobs/{body['job']['id']}",
        json={"phase": "complete", "status": "succeeded"},
        headers=headers(body["access_token"]),
    )
    assert completed.status_code == 200, completed.text


@pytest.mark.parametrize("subject", ["workflow:42", "context:7"])
def test_delegated_actor_subject_creates_and_operates_scoped_job(runtime_api, subject):
    client, _registry, tokens, _broker, user_id = runtime_api
    token = tokens.issue(
        "fake-addon",
        subject=subject,
        kind="service",
        actor_user_id=user_id,
    )
    created = client.post(
        "/api/v1/addon-runtime/fake-addon/jobs",
        json={"title": "delegated execution"},
        headers=headers(token),
    )
    assert created.status_code == 201, created.text
    job = created.json()["job"]
    assert job["owner_user_id"] == user_id
    resource = client.post(
        "/api/v1/addon-runtime/fake-addon/resources/requests",
        json=resource_body(job["id"]),
        headers=headers(token),
    )
    assert resource.status_code == 202, resource.text
    assert resource.json()["job_id"] == job["id"]

    other_actor = tokens.issue(
        "fake-addon",
        subject=subject,
        kind="service",
        actor_user_id=user_id + 999,
    )
    denied = client.get(
        f"/api/v1/addon-runtime/fake-addon/jobs/{job['id']}/control",
        headers=headers(other_actor),
    )
    assert denied.status_code == 403


def test_resource_api_forces_owner_binds_host_job_and_enforces_priority_ceiling(runtime_api):
    client, _registry, tokens, broker, user_id = runtime_api
    job, user_token = create_host_job(client, tokens, user_id)
    job_token = tokens.issue("fake-addon", subject=f"job:{job['id']}", kind="service")
    created = client.post(
        "/api/v1/addon-runtime/fake-addon/resources/requests",
        json=resource_body(job["id"], priority=30),
        headers=headers(job_token),
    )
    assert created.status_code == 202, created.text
    assert created.json()["owner"] == "addon:fake-addon"
    assert created.json()["job_id"] == job["id"]
    assert broker.leases.current()[0].owner == "addon:fake-addon"

    forged = {**resource_body(job["id"]), "owner": "llm:qwen"}
    assert client.post(
        "/api/v1/addon-runtime/fake-addon/resources/requests", json=forged, headers=headers(user_token),
    ).status_code == 422
    assert client.post(
        "/api/v1/addon-runtime/fake-addon/resources/requests",
        json=resource_body(job["id"], priority=31),
        headers=headers(user_token),
    ).status_code == 422
    wrong_job = client.post(
        "/api/v1/addon-runtime/fake-addon/resources/requests",
        json=resource_body("other-job"),
        headers=headers(job_token),
    )
    assert wrong_job.status_code in {403, 404}


def test_active_lease_refresh_rotates_same_scoped_short_lived_credential(runtime_api):
    client, _registry, tokens, _broker, user_id = runtime_api
    subject = "workflow:42"
    token = tokens.issue(
        "fake-addon",
        subject=subject,
        kind="service",
        actor_user_id=user_id,
        grant_ids=["grant:input"],
    )
    created = client.post(
        "/api/v1/addon-runtime/fake-addon/jobs",
        json={"title": "long add-on job"},
        headers=headers(token),
    )
    assert created.status_code == 201, created.text
    job = created.json()["job"]
    resource = client.post(
        "/api/v1/addon-runtime/fake-addon/resources/requests",
        json=resource_body(job["id"]),
        headers=headers(token),
    ).json()

    refreshed = client.post(
        f"/api/v1/addon-runtime/fake-addon/resources/leases/{resource['lease_id']}/credential/refresh",
        headers=headers(token),
    )

    assert refreshed.status_code == 200, refreshed.text
    body = refreshed.json()
    assert body["token_type"] == "Bearer"
    assert body["access_token"] != token
    claims = tokens.verify(body["access_token"], addon_id="fake-addon", kind="service")
    assert claims["sub"] == subject
    assert claims["actor_user_id"] == user_id
    assert claims["grant_ids"] == ["grant:input"]
    assert claims["exp"] == body["expires_at"]
    audit_entries = [
        item for item in client.get("/api/v1/audit").json()
        if item["action"] == "addon.runtime.resource.credential.refresh"
    ]
    assert len(audit_entries) == 1
    assert audit_entries[0]["metadata"] == {"job_id": job["id"]}
    serialized_audit = str(audit_entries[0])
    assert token not in serialized_audit
    assert body["access_token"] not in serialized_audit
    assert "grant:input" not in serialized_audit


def test_lease_refresh_rejects_wrong_scope_disabled_addon_and_terminal_job(runtime_api):
    client, _registry, tokens, _broker, user_id = runtime_api
    job, token = create_host_job(client, tokens, user_id)
    resource = client.post(
        "/api/v1/addon-runtime/fake-addon/resources/requests",
        json=resource_body(job["id"]),
        headers=headers(token),
    ).json()
    url = f"/api/v1/addon-runtime/fake-addon/resources/leases/{resource['lease_id']}/credential/refresh"
    wrong_subject = tokens.issue("fake-addon", subject=str(user_id + 999), kind="service")
    assert client.post(url, headers=headers(wrong_subject)).status_code == 403

    terminal = client.patch(
        f"/api/v1/addon-runtime/fake-addon/jobs/{job['id']}",
        json={"phase": "complete", "status": "succeeded"},
        headers=headers(token),
    )
    assert terminal.status_code == 200, terminal.text
    assert client.post(url, headers=headers(token)).status_code == 409


def test_lease_refresh_fails_closed_after_addon_disable(runtime_api):
    client, _registry, tokens, _broker, user_id = runtime_api
    job, token = create_host_job(client, tokens, user_id)
    resource = client.post(
        "/api/v1/addon-runtime/fake-addon/resources/requests",
        json=resource_body(job["id"]),
        headers=headers(token),
    ).json()
    disabled = client.post("/api/v1/addons/fake-addon/disable", headers=CSRF_HEADERS)
    assert disabled.status_code == 200
    refreshed = client.post(
        f"/api/v1/addon-runtime/fake-addon/resources/leases/{resource['lease_id']}/credential/refresh",
        headers=headers(token),
    )
    assert refreshed.status_code == 409


def test_job_updates_require_phase_are_monotonic_rate_limited_and_terminal(runtime_api):
    client, _registry, tokens, _broker, user_id = runtime_api
    job, _user_token = create_host_job(client, tokens, user_id)
    token = tokens.issue("fake-addon", subject=f"job:{job['id']}", kind="service")
    url = f"/api/v1/addon-runtime/fake-addon/jobs/{job['id']}"
    assert client.patch(url, json={"progress": {"completed": 1, "total": 10}}, headers=headers(token)).status_code == 422
    oversized = client.patch(url, json={
        "phase": "failed", "status": "failed", "error": "large", "result": {"detail": "x" * (17 * 1024)},
    }, headers=headers(token))
    assert oversized.status_code == 413
    first = client.patch(url, json={
        "phase": "generating", "progress": {"completed": 2, "total": 10}, "message": "生成中",
    }, headers=headers(token))
    assert first.status_code == 200, first.text
    assert client.patch(url, json={
        "phase": "generating", "progress": {"completed": 3, "total": 10},
    }, headers=headers(token)).status_code == 429
    time.sleep(0.51)
    backwards = client.patch(url, json={
        "phase": "generating", "progress": {"completed": 1, "total": 10},
    }, headers=headers(token))
    assert backwards.status_code == 422
    terminal = client.patch(url, json={
        "phase": "package", "progress": {"completed": 10, "total": 10},
        "status": "succeeded", "result": {"asset_id": "asset:result"},
    }, headers=headers(token))
    assert terminal.status_code == 200, terminal.text
    assert terminal.json()["status"] == "succeeded"


def test_disable_cancels_waiting_and_job_but_keeps_active_lease_until_release(runtime_api):
    client, registry, tokens, broker, user_id = runtime_api
    job, _user_token = create_host_job(client, tokens, user_id)
    token = tokens.issue("fake-addon", subject=f"job:{job['id']}", kind="service")
    first = client.post(
        "/api/v1/addon-runtime/fake-addon/resources/requests",
        json=resource_body(job["id"]), headers=headers(token),
    ).json()
    second = client.post(
        "/api/v1/addon-runtime/fake-addon/resources/requests",
        json={**resource_body(job["id"]), "vram": {**resource_body(job["id"])["vram"], "resident_bytes": 20, "execution_peak_bytes": 20, "cold_load_peak_bytes": 20}},
        headers=headers(token),
    ).json()
    assert first["state"] == "granted" and second["state"] == "waiting"

    disabled = client.post("/api/v1/addons/fake-addon/disable", headers=CSRF_HEADERS)
    assert disabled.status_code == 200
    assert registry.status("fake-addon")["enabled"] is False
    assert (client.get(
        f"/api/v1/addon-runtime/fake-addon/resources/requests/{second['request_id']}", headers=headers(token),
    ).json()["state"] == "canceled")
    lease = broker.leases.get(first["lease_id"])
    assert lease is not None and lease.state.value == "granted"
    assert client.post(
        f"/api/v1/addon-runtime/fake-addon/resources/leases/{first['lease_id']}/renew", headers=headers(token),
    ).status_code == 409
    released = client.post(
        f"/api/v1/addon-runtime/fake-addon/resources/leases/{first['lease_id']}/release", headers=headers(token),
    )
    assert released.status_code == 200, released.text
    control = client.get(
        f"/api/v1/addon-runtime/fake-addon/jobs/{job['id']}/control", headers=headers(token),
    )
    assert control.json()["cancel_requested"] is True


def test_external_jobs_have_per_addon_user_active_limit(monkeypatch):
    from app.jobs import service as jobs

    monkeypatch.setattr(jobs, "_db_write", lambda *args, **kwargs: None)
    created = []
    try:
        for number in range(jobs.MAX_EXTERNAL_ACTIVE_PER_OWNER):
            created.append(jobs.create_external("quota-addon", f"job {number}", owner_user_id=987654))
        with pytest.raises(RuntimeError, match="上限"):
            jobs.create_external("quota-addon", "one too many", owner_user_id=987654)
    finally:
        for job in created:
            jobs._jobs.pop(job.id, None)


def test_addon_facing_request_carries_host_bytes_through_to_the_broker():
    """RAM 併載の申告は add-on 側の契約にも要る。

    内部モデルにだけ足すと、add-on が送った host_bytes が 422 で弾かれる。
    実際にそれで MediaForge の画像生成が全滅した。
    """
    from app.addon_runtime.resources import _resource_request
    from app.addon_runtime.schema import RuntimeResourceRequest

    vram = {
        "resident_bytes": 1, "execution_peak_bytes": 1, "cold_load_peak_bytes": 1,
        "headroom_bytes": 1, "confidence": "measured", "minimum_bytes": 2,
    }
    body = RuntimeResourceRequest.model_validate({
        "job_id": "job-1", "preferred_devices": ["gpu0", "host"],
        "host_bytes": 18_000_000_000, "vram": vram,
        "compute_mode": "shared-safe", "class": "agent-interactive", "priority": 20,
    })
    assert body.host_bytes == 18_000_000_000

    class _Principal:
        addon_id = "media-forge"

    assert _resource_request(body, _Principal()).host_bytes == 18_000_000_000


def test_host_bytes_without_host_in_preferred_devices_is_refused():
    import pytest

    from app.addon_runtime.schema import RuntimeResourceRequest

    vram = {
        "resident_bytes": 1, "execution_peak_bytes": 1, "cold_load_peak_bytes": 1,
        "headroom_bytes": 1, "confidence": "measured",
    }
    with pytest.raises(ValueError):
        RuntimeResourceRequest.model_validate({
            "job_id": "job-1", "preferred_devices": ["gpu0"], "host_bytes": 1,
            "vram": vram, "compute_mode": "shared-safe", "class": "agent-interactive",
            "priority": 20,
        })


def test_a_request_without_host_bytes_still_works():
    from app.addon_runtime.schema import RuntimeResourceRequest

    body = RuntimeResourceRequest.model_validate({
        "job_id": "job-1", "vram": {
            "resident_bytes": 1, "execution_peak_bytes": 1, "cold_load_peak_bytes": 1,
            "headroom_bytes": 1, "confidence": "measured",
        },
        "compute_mode": "shared-safe", "class": "agent-interactive", "priority": 20,
    })
    assert body.host_bytes is None


def test_lease_inspection_retains_owner_scope_and_terminal_states(runtime_api):
    from app.resources.schema import LeaseState
    client, registry, tokens, broker, user_id = runtime_api
    job, token = create_host_job(client, tokens, user_id)
    resource = client.post(
        "/api/v1/addon-runtime/fake-addon/resources/requests",
        json=resource_body(job["id"]), headers=headers(token),
    ).json()
    url = f"/api/v1/addon-runtime/fake-addon/resources/leases/{resource['lease_id']}"
    first = client.get(url, headers=headers(token))
    assert first.status_code == 200, first.text
    assert first.json()["state"] == "granted"
    expiry = first.json()["expires_at"]
    assert client.get(url, headers=headers(token)).json()["expires_at"] == expiry
    assert client.get(url).status_code == 400
    wrong = tokens.issue("fake-addon", subject=str(user_id + 999), kind="service")
    assert client.get(url, headers=headers(wrong)).status_code == 403
    other_job, _ = create_host_job(client, tokens, user_id)
    other_token = tokens.issue("fake-addon", subject=f"job:{other_job['id']}", kind="service")
    assert client.get(url, headers=headers(other_token)).status_code == 403
    assert client.get(url, headers=headers(token, "other-addon")).status_code == 403
    assert client.get(url + "-absent", headers=headers(token)).status_code == 404
    broker.leases.release(resource["lease_id"], LeaseState.EXPIRED)
    assert client.get(url, headers=headers(token)).json()["state"] == "expired"
    assert client.post("/api/v1/addons/fake-addon/disable", headers=CSRF_HEADERS).status_code == 200
    # Cleanup authority remains available while disabled, but cannot renew.
    disabled = client.get(url, headers=headers(token))
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["state"] == "expired"
    assert client.post(url + "/renew", headers=headers(token)).status_code == 409
