"""目的: Add-on が宣言した実行（コマンド・文脈アクション・agent ツール・ワークフローのノード・LLM から呼ぶ遠隔ツール）が、宣言どおり動き、自分の範囲に閉じること。LLM のスロット保存（slot save）の判断も含む。
評価: 宣言された実行が検出・呼び出しされ、権限・可用性・不正なスキーマ・リダイレクト・過大な応答は拒否される。画面遷移は自分の Add-on の経路に限る。agent ツールは不透明な grant だけを委任し、進んでいれば総時間で切らず、無言なら切る。llama の slot は空きや RAM 逼迫・対象外の条件で預けない。
対象: feature:addons, feature:models, file:backend/app/addons
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from tests.conftest import CSRF_HEADERS
from tests.test_addon_api import addon_api
from tests.test_addon_contract import addon_manifest
from tests.test_addon_registry import _health, _install, isolated_registry


def _transport(handler):
    return lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout, follow_redirects=False)


def test_remote_execution_validates_schemas_tokens_sizes_and_disable_race(isolated_registry, monkeypatch):
    from app.addons import execution

    execution.reset_for_tests()
    registry = isolated_registry
    _install(registry)
    registry.set_enabled("fake-addon", True)
    registry.update_health("fake-addon", _health())
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/schemas/workflow-input":
            return httpx.Response(200, json={
                "type": "object", "required": ["prompt"],
                "properties": {"prompt": {"type": "string"}}, "additionalProperties": False,
            })
        if request.url.path == "/schemas/workflow-output":
            return httpx.Response(200, json={
                "type": "object", "required": ["ok"],
                "properties": {"ok": {"type": "boolean"}},
            })
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(execution, "_client", _transport(handler))

    async def scenario():
        input_schema, output_schema = await execution.workflow_schemas("fake-addon", "fake.generate")
        execution.validate(input_schema, {"prompt": "hello"}, label="input")
        with pytest.raises(execution.AddonExecutionError) as invalid:
            execution.validate(input_schema, {"prompt": 3}, label="input")
        assert invalid.value.code == "schema_validation_failed"
        output = await execution.invoke(
            "workflow_executors", "fake-addon", "fake.generate", {"prompt": "hello"}, subject="workflow:7",
        )
        execution.validate(output_schema, output, label="output")

    asyncio.run(scenario())
    call = seen[-1]
    assert call.url.path == "/workflow/execute"
    assert call.headers["authorization"].startswith("Bearer ")
    assert call.headers["x-control-deck-addon-id"] == "fake-addon"
    assert "cookie" not in call.headers

    registry.set_enabled("fake-addon", False)

    async def disabled_scenario():
        with pytest.raises(execution.AddonExecutionError) as disabled:
            await execution.invoke(
                "workflow_executors", "fake-addon", "fake.generate", {"prompt": "hello"}, subject="workflow:7",
            )
        return disabled.value.code

    assert asyncio.run(disabled_scenario()) == "addon_disabled"


def test_remote_execution_rejects_redirect_invalid_schema_and_oversize(isolated_registry, monkeypatch):
    from app.addons import execution

    execution.reset_for_tests()
    registry = isolated_registry
    _install(registry)
    registry.set_enabled("fake-addon", True)
    registry.update_health("fake-addon", _health())

    def invalid_schema(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"type": "array"})

    monkeypatch.setattr(execution, "_client", _transport(invalid_schema))

    async def invalid_scenario():
        with pytest.raises(execution.AddonExecutionError) as invalid:
            await execution.schema("fake-addon", "/schemas/workflow-input")
        return invalid.value.code

    assert asyncio.run(invalid_scenario()) == "invalid_schema"

    def redirect(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://127.0.0.1:9131/elsewhere"})

    monkeypatch.setattr(execution, "_client", _transport(redirect))

    async def rejection_scenario():
        with pytest.raises(execution.AddonExecutionError) as redirected:
            await execution.invoke("workflow_executors", "fake-addon", "fake.generate", {}, subject="workflow:7")
        with pytest.raises(execution.AddonExecutionError) as oversized:
            await execution.invoke(
                "workflow_executors", "fake-addon", "fake.generate",
                {"value": "x" * execution.REQUEST_LIMIT_BYTES}, subject="workflow:7",
            )
        return redirected.value.code, oversized.value.code

    assert asyncio.run(rejection_scenario()) == ("redirect_rejected", "request_too_large")


def test_execution_discovery_filters_permission_availability_and_invalid_schema(addon_api, monkeypatch):
    client, registry = addon_api
    from app.addons import execution, health
    from app.addons.schema import AddonHealthReport

    execution.reset_for_tests()
    value = addon_manifest()
    value["contributions"]["agent_tools"][0]["permission"] = "settings.manage"
    assert client.post("/api/v1/addons", json=value, headers=CSRF_HEADERS).status_code == 201
    assert client.post("/api/v1/addons/fake-addon/enable", headers=CSRF_HEADERS).status_code == 200
    # Discovery uses the observation below. The fixture's periodic "healthy"
    # response must not overwrite it while this test checks unavailable actions.
    async def preserve_observation(addon_id: str, client=None):
        return registry.status(addon_id)

    monkeypatch.setattr(health, "recheck", preserve_observation)
    # Drain an already-entered fixture recheck on the application's event loop.
    client.portal.call(health.poll_once)
    registry.update_health("fake-addon", AddonHealthReport.model_validate({
        "status": "degraded", "contract_version": "2.0",
        "reason_code": "service_unreachable", "message": "partial", "action": {"kind": "retry"},
        "contributions": {
            "workflow_executor:fake.generate": "available",
            "agent_tool:fake.generate": "available",
            "context_action:fake.inspect": "unavailable",
        },
    }))
    # Exercise the competing periodic poll deterministically.
    client.portal.call(health.poll_once)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("workflow-input"):
            return httpx.Response(200, json={"type": "array"})
        return httpx.Response(200, json={"type": "object"})

    monkeypatch.setattr(execution, "_client", _transport(handler))
    response = client.get("/api/v1/addons/execution-contributions")
    assert response.status_code == 200
    payload = response.json()
    assert payload["contributions"]["workflow_executors"] == []
    assert payload["schema_errors"] == {"fake-addon:fake.generate": "invalid_schema"}
    assert payload["contributions"]["agent_tools"][0]["id"] == "fake.generate"
    assert payload["contributions"]["context_actions"] == []


def test_workflow_catalog_dry_run_execution_and_saved_unavailable_node(addon_api, monkeypatch):
    client, registry = addon_api
    from app.addons import execution, tokens
    from app.workflows import engine
    from app.workflows.dry_run import simulate_node

    execution.reset_for_tests()
    assert client.post("/api/v1/addons", json=addon_manifest(), headers=CSRF_HEADERS).status_code == 201
    assert client.post("/api/v1/addons/fake-addon/enable", headers=CSRF_HEADERS).status_code == 200
    calls: list[dict] = []
    service_claims: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/schemas/workflow-input":
            return httpx.Response(200, json={
                "type": "object", "required": ["prompt"],
                "properties": {"prompt": {"type": "string", "description": "Prompt"}},
                "additionalProperties": False,
            })
        if request.url.path == "/schemas/workflow-output":
            return httpx.Response(200, json={
                "type": "object", "required": ["ok"],
                "properties": {"ok": {"type": "boolean"}},
            })
        calls.append(json.loads(request.content))
        service_claims.append(tokens.verify(
            request.headers["Authorization"].removeprefix("Bearer "),
            addon_id="fake-addon",
            kind="service",
        ))
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(execution, "_client", _transport(handler))
    node_type = "addon.workflow:fake-addon:fake.generate"
    catalog = client.get("/api/v1/workflows/node-catalog")
    assert catalog.status_code == 200
    remote = next(item for item in catalog.json() if item["type"] == node_type)
    assert remote["addon"] == {"id": "fake-addon", "contribution_id": "fake.generate", "label": "Generate"}
    assert remote["config_schema"]["prompt"]["required"] is True

    definition = json.dumps({
        "nodes": [
            {"id": "start", "type": "trigger", "config": {}},
            {"id": "remote", "type": node_type, "config": {"prompt": "hello"}},
        ],
        "edges": [{"source": "start", "target": "remote"}],
    })
    engine.validate_definition(definition)
    preview = simulate_node(node_type, {"prompt": "hello"})
    assert preview["ok"] is True and preview["dry_run"] is True
    assert calls == []

    executor = execution.workflow_executor(node_type)
    assert executor is not None
    monkeypatch.setattr(execution, "execution_owner", lambda execution_id: 7 if execution_id == 17 else None)
    output = asyncio.run(executor(
        {"prompt": "{{start.message}}", "__execution_id": 17, "__node_id": "remote"},
        {"start": {"output": {"message": "rendered"}}},
    ))
    assert output == {"ok": True}
    assert calls == [{
        "input": {"prompt": "rendered"},
        "correlation": {"execution_id": "17", "node_id": "remote"},
    }]
    assert service_claims[0]["actor_user_id"] == 7
    assert service_claims[0]["sub"] == "workflow:17"

    registry.set_enabled("fake-addon", False)
    # Definition history remains structurally valid, while execution fails closed.
    engine.validate_definition(definition)
    with pytest.raises(Exception, match="無効"):
        asyncio.run(executor({"prompt": "hello"}, {}))


def test_agent_tool_runs_as_owned_job_and_returns_asset_reference(addon_api, monkeypatch):
    client, _registry = addon_api
    from app.addons import execution, tokens

    execution.reset_for_tests()
    assert client.post("/api/v1/addons", json=addon_manifest(), headers=CSRF_HEADERS).status_code == 201
    assert client.post("/api/v1/addons/fake-addon/enable", headers=CSRF_HEADERS).status_code == 200
    requests: list[dict] = []
    service_claims: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/schemas/agent-tool":
            return httpx.Response(200, json={
                "type": "object", "required": ["prompt"],
                "properties": {"prompt": {"type": "string"}}, "additionalProperties": False,
            })
        requests.append(json.loads(request.content))
        service_claims.append(tokens.verify(
            request.headers["Authorization"].removeprefix("Bearer "),
            addon_id="fake-addon", kind="service",
        ))
        return httpx.Response(200, json={"content": [{"type": "text", "text": "generated"}]})

    monkeypatch.setattr(execution, "_client", _transport(handler))
    invalid = client.post(
        "/api/v1/addons/fake-addon/agent-tools/fake.generate/invoke",
        json={"arguments": {"prompt": 3}}, headers=CSRF_HEADERS,
    )
    assert invalid.status_code == 422
    raw_path = client.post(
        "/api/v1/addons/fake-addon/agent-tools/fake.generate/invoke",
        json={"arguments": {"prompt": "/etc/passwd"}}, headers=CSRF_HEADERS,
    )
    assert raw_path.status_code == 422
    assert raw_path.json()["detail"]["code"] == "unscoped_host_path"
    assert requests == []

    response = client.post(
        "/api/v1/addons/fake-addon/agent-tools/fake.generate/invoke",
        json={"arguments": {"prompt": "hello"}}, headers=CSRF_HEADERS,
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["job_id"]
    assert result["asset_id"] == f"job-result:{result['job_id']}"
    assert result["output"]["content"][0]["text"] == "generated"
    assert requests == [{
        "input": {"prompt": "hello"},
        "correlation": {"job_id": result["job_id"]},
    }]
    assert service_claims[0]["grant_ids"] == []
    job = client.get(f"/api/v1/jobs/{result['job_id']}")
    assert job.status_code == 200
    assert job.json()["owner_user_id"] is not None and job.json()["status"] == "succeeded"


def test_agent_tool_delegates_only_opaque_grants_in_validated_input():
    from app.addons import execution

    first = "grant:11111111-1111-1111-1111-111111111111"
    second = "grant:22222222-2222-2222-2222-222222222222"
    assert execution._delegated_grant_ids({
        "output": first, "nested": [{"same": first}, {"other": second}], "asset": "asset:7",
    }) == [first, second]
    with pytest.raises(execution.AddonExecutionError) as too_many:
        execution._delegated_grant_ids({
            "grants": [f"grant:00000000-0000-0000-0000-{value:012d}" for value in range(9)],
        })
    assert too_many.value.code == "too_many_grants"


def test_context_action_uses_opaque_scoped_grant_and_rejects_paths(addon_api, monkeypatch):
    client, _registry = addon_api
    from app.addons import execution, tokens

    execution.reset_for_tests()
    assert client.post("/api/v1/addons", json=addon_manifest(), headers=CSRF_HEADERS).status_code == 201
    assert client.post("/api/v1/addons/fake-addon/enable", headers=CSRF_HEADERS).status_code == 200
    requests: list[dict] = []
    service_claims: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        authorization = request.headers["Authorization"]
        service_claims.append(tokens.verify(
            authorization.removeprefix("Bearer "),
            addon_id="fake-addon",
            kind="service",
        ))
        return httpx.Response(200, json={"summary": "safe"})

    monkeypatch.setattr(execution, "_client", _transport(handler))
    rejected = client.post(
        "/api/v1/addons/fake-addon/context-actions/fake.inspect/invoke",
        json={"context_type": "file", "resource_id": "/etc/passwd", "input": {}},
        headers=CSRF_HEADERS,
    )
    assert rejected.status_code == 404
    assert requests == []

    response = client.post(
        "/api/v1/addons/fake-addon/context-actions/fake.inspect/invoke",
        json={"context_type": "file", "resource_id": "asset:report-7", "input": {"question": "summary"}},
        headers=CSRF_HEADERS,
    )
    assert response.status_code == 200 and response.json() == {"summary": "safe"}
    payload = requests[0]
    assert payload["input"] == {"question": "summary"}
    assert payload["context"]["type"] == "file"
    assert payload["context"]["resource_id"] == "asset:report-7"
    assert payload["context"]["grant_id"] is None
    assert "/etc/passwd" not in json.dumps(payload)

    created_grants: list[tuple[str, int, str, str]] = []

    def create_grant(addon_id: str, owner_user_id: int, path: str, kind: str):
        created_grants.append((addon_id, owner_user_id, path, kind))
        return {"grant_id": "grant:context-file"}

    monkeypatch.setattr(execution.runtime_grants, "create", create_grant)
    raw_path = client.post(
        "/api/v1/addons/fake-addon/context-actions/fake.inspect/invoke",
        json={"context_type": "file", "resource_id": "/allowed/report.txt", "input": {}},
        headers=CSRF_HEADERS,
    )
    assert raw_path.status_code == 200
    assert requests[-1]["context"]["resource_id"] == "grant:context-file"
    assert requests[-1]["context"]["grant_id"] == "grant:context-file"
    assert created_grants and created_grants[0][0] == "fake-addon"
    assert "/allowed/report.txt" not in json.dumps(requests[-1])
    assert service_claims[-1]["actor_user_id"] == created_grants[0][1]
    assert service_claims[-1]["grant_ids"] == ["grant:context-file"]


@pytest.mark.parametrize(
    "route",
    [
        "/settings",
        "/x/other-addon/workspace",
        "https://example.com/x/fake-addon/workspace",
        "//example.com/x/fake-addon/workspace",
        "/x/fake-addon/workspace#outside",
        "/x/fake-addon/%2e%2e/settings",
        "/x/%6fther-addon/workspace",
        "/x/fake-addon/workspace%0aoutside",
        "/x/fake-addon/workspace\\outside",
    ],
)
def test_context_action_open_route_is_confined_to_its_own_addon(route):
    from app.addons import execution

    with pytest.raises(execution.AddonExecutionError) as invalid:
        execution.validate_context_result("fake-addon", {"action": "open_route", "route": route})
    assert invalid.value.code == "invalid_context_response"


def test_context_action_accepts_own_addon_route_and_query():
    from app.addons import execution

    value = {"action": "open_route", "route": "/x/fake-addon/workspace/edit?asset=opaque"}
    assert execution.validate_context_result("fake-addon", value) == value
    legacy = {"status": "accepted", "detail": {"id": "opaque"}}
    assert execution.validate_context_result("fake-addon", legacy) == legacy


def test_llm_agent_discovers_and_dispatches_remote_tool(monkeypatch):
    from app.addons import execution
    from app.workflows import nodes

    tool_name = "addon_fake_addon_fake_generate_deadbeef"
    posts: list[dict] = []

    async def definitions(_permissions):
        return [{
            "type": "function",
            "function": {"name": tool_name, "description": "Fake", "parameters": {"type": "object"}},
        }]

    async def invoke(name, arguments, context):
        assert name == tool_name
        assert arguments == {"prompt": "hello"}
        assert context["__execution_id"] == 9
        return {"job_id": "job-9", "asset_id": "job-result:job-9"}

    class FakeResponse:
        status_code = 200
        text = ""

        def __init__(self, payload):
            self.payload = payload

        def json(self):
            return self.payload

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, _url, *, json, headers):  # post_json（LLM の関所）経由でも同じ形で届く
            posts.append(json)
            if len(posts) == 1:
                assert any(tool["function"]["name"] == tool_name for tool in json["tools"])
                return FakeResponse({"choices": [{"message": {
                    "role": "assistant", "content": "", "tool_calls": [{
                        "id": "call-1", "function": {"name": tool_name, "arguments": '{"prompt":"hello"}'},
                    }],
                }}]})
            return FakeResponse({"choices": [{"message": {"role": "assistant", "content": "done"}}]})

    monkeypatch.setattr(execution, "agent_tool_definitions", definitions)
    monkeypatch.setattr(execution, "execution_permissions", lambda _value: {"workflows.run"})
    monkeypatch.setattr(execution, "invoke_agent_tool_name", invoke)
    monkeypatch.setattr(nodes.httpx, "AsyncClient", lambda **_kw: FakeClient())

    result = asyncio.run(nodes._agent_llm(
        "http://127.0.0.1:9999/v1", "fake", "key", "", "run", {"__execution_id": 9}, {},
    ))
    assert result["content"] == "done" and result["rounds"] == 2
    tool_message = posts[1]["messages"][-1]
    assert tool_message["role"] == "tool"
    assert "job-result:job-9" in tool_message["content"]


def test_quick_action_invokes_the_declared_endpoint_and_opens_its_route(addon_api, monkeypatch):
    """宣言だけして呼ばないと、利用者には押しても何も起きない項目に見える。"""
    client, _registry = addon_api
    from app.addons import execution

    execution.reset_for_tests()
    assert client.post("/api/v1/addons", json=addon_manifest(), headers=CSRF_HEADERS).status_code == 201
    assert client.post("/api/v1/addons/fake-addon/enable", headers=CSRF_HEADERS).status_code == 200
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"route": "/x/fake-addon/workspace/create"})

    monkeypatch.setattr(execution, "_client", _transport(handler))
    response = client.post(
        "/api/v1/addons/fake-addon/commands/quick-generate/invoke",
        json={"kind": "quick_actions", "input": {}},
        headers=CSRF_HEADERS,
    )
    assert response.status_code == 200, response.text
    assert response.json()["route"] == "/x/fake-addon/workspace/create"
    assert len(seen) == 1
    assert seen[0]["correlation"]["contribution_id"] == "quick-generate"


def test_command_invocation_rejects_unknown_kind_and_missing_contribution(addon_api):
    client, _registry = addon_api
    from app.addons import execution

    execution.reset_for_tests()
    assert client.post("/api/v1/addons", json=addon_manifest(), headers=CSRF_HEADERS).status_code == 201
    assert client.post("/api/v1/addons/fake-addon/enable", headers=CSRF_HEADERS).status_code == 200

    assert client.post(
        "/api/v1/addons/fake-addon/commands/quick-generate/invoke",
        json={"kind": "agent_tools", "input": {}},
        headers=CSRF_HEADERS,
    ).status_code == 422
    assert client.post(
        "/api/v1/addons/fake-addon/commands/missing/invoke",
        json={"kind": "commands", "input": {}},
        headers=CSRF_HEADERS,
    ).status_code == 404


@pytest.mark.parametrize("route", ["/settings", "https://example.com/x/fake-addon", "/x/other-addon/a", "/x/fake-addon/../admin"])
def test_command_open_route_is_confined_to_its_own_addon(addon_api, monkeypatch, route):
    client, _registry = addon_api
    from app.addons import execution

    execution.reset_for_tests()
    assert client.post("/api/v1/addons", json=addon_manifest(), headers=CSRF_HEADERS).status_code == 201
    assert client.post("/api/v1/addons/fake-addon/enable", headers=CSRF_HEADERS).status_code == 200
    monkeypatch.setattr(
        execution, "_client",
        _transport(lambda request: httpx.Response(200, json={"route": route})),
    )
    response = client.post(
        "/api/v1/addons/fake-addon/commands/quick-generate/invoke",
        json={"kind": "quick_actions", "input": {}},
        headers=CSRF_HEADERS,
    )
    assert response.status_code == 502


def test_command_without_a_route_reports_success_without_navigating(addon_api, monkeypatch):
    client, _registry = addon_api
    from app.addons import execution

    execution.reset_for_tests()
    assert client.post("/api/v1/addons", json=addon_manifest(), headers=CSRF_HEADERS).status_code == 201
    assert client.post("/api/v1/addons/fake-addon/enable", headers=CSRF_HEADERS).status_code == 200
    monkeypatch.setattr(
        execution, "_client",
        _transport(lambda request: httpx.Response(200, json={"job_id": "job_1", "status": "queued"})),
    )
    response = client.post(
        "/api/v1/addons/fake-addon/commands/generate/invoke",
        json={"kind": "commands", "input": {}},
        headers=CSRF_HEADERS,
    )
    assert response.status_code == 200
    assert response.json()["route"] is None
    assert response.json()["result"]["job_id"] == "job_1"


# ── Add-on agent tool の待ち方 ──────────────────────────────────────────
#
# 以前は受付からの総時間で、600 秒で必ず切っていた。1 コールで 1 件しか作らない
# tool ならそれで足りたが、Media Forge の batch のように「N 件を続けて作る」tool は
# 正常に進んでいても総時間で切られる。切られた側の job は走り続けるので、
# 呼び出し側からは「失敗したのに物はできている」状態になる。


def test_a_progressing_agent_tool_is_not_cut_by_the_total_time(monkeypatch):
    import asyncio

    from app.addons import execution

    class Job:
        id = "job-1"
        status = "running"
        task = None
        result = {"content": []}
        error = None

        def __init__(self) -> None:
            self.changed = asyncio.Event()

    async def scenario():
        job = Job()

        async def progressing():
            # 待ちの上限より短い間隔で進捗が来る。合計はその上限を大きく超える。
            for _ in range(10):
                await asyncio.sleep(0.01)
                job.changed.set()
            job.status = "succeeded"
            job.changed.set()

        driver = asyncio.create_task(progressing())
        result = await execution.wait_agent_tool_job(job, timeout=0.05)
        await driver
        return result

    assert asyncio.run(scenario()) == {"content": []}


def test_a_silent_agent_tool_is_still_cut_and_canceled(monkeypatch):
    import asyncio

    from app.addons import execution
    from app.jobs import service as jobs

    canceled: list[str] = []

    async def cancel_and_wait(job_id):
        canceled.append(job_id)

    monkeypatch.setattr(jobs, "cancel_and_wait", cancel_and_wait)

    class Job:
        id = "job-2"
        status = "running"
        task = None
        result = None
        error = None

        def __init__(self) -> None:
            self.changed = asyncio.Event()

    async def scenario():
        try:
            await execution.wait_agent_tool_job(Job(), timeout=0.05)
        except execution.AddonExecutionError as exc:
            return exc.code
        return None

    assert asyncio.run(scenario()) == "agent_tool_timeout"
    assert canceled == ["job-2"]


# ── 退避のあいだ、会話の KV を RAM に預ける ────────────────────────────
#
# add-on が GPU を要ると LLM は降りる。降りると KV が消え、戻ったとき会話全体を
# 読み直す。実測で 72,800 トークンの読み直しに 165 秒かかった。llama.cpp の
# slot save を tmpfs へ向ければ、実体は RAM のままプロセスの死を跨げる
# （実測: 2.0GB、保存 0.62 秒、復元 0.44 秒、復元後の処理は 7 トークン）。


def test_prompt_state_is_preserved_only_for_addon_driven_release(monkeypatch, tmp_path):
    import asyncio

    from app.models_mgmt import llama

    calls: list[dict] = []

    monkeypatch.setattr(llama, "list_instances", lambda: [
        {"alias": "llama", "loaded": True, "role": "llm", "model_path": str(tmp_path / "m.gguf")}
    ])
    monkeypatch.setattr(llama, "release_reason", lambda item, include_helpers=False: "")
    (tmp_path / "m.gguf").write_bytes(b"x")

    def fake_stop(alias=None, *, preserve_state=False):
        calls.append({"alias": alias, "preserve_state": preserve_state})
        return True, "stopped"

    monkeypatch.setattr(llama, "stop_instance", fake_stop)

    asyncio.run(llama.release_loaded_llms(preserve_state=True))
    asyncio.run(llama.release_loaded_llms())

    assert [item["preserve_state"] for item in calls] == [True, False]


def test_a_prompt_state_from_another_instance_is_discarded(monkeypatch, tmp_path):
    """モデルや ctx が変われば、書き出した形と受け取る形が合わない。黙って捨てる。"""
    import asyncio
    import json

    from app.models_mgmt import llama

    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    instance = {"alias": "unit-test", "model_path": str(model), "ctx_size": 4096, "port": 65000}
    monkeypatch.setattr(llama, "get_instance", lambda alias=None: instance)
    monkeypatch.setattr(llama, "KV_SNAPSHOT_ROOT", tmp_path / "kv")

    directory = llama._kv_dir("unit-test", create=True)
    (directory / "meta.json").write_text(
        json.dumps({"fingerprint": "not-this-one", "slots": [{"slot": 0, "filename": "a.bin"}]}),
        encoding="utf-8",
    )

    assert asyncio.run(llama.restore_prompt_state("unit-test")) == 0
    assert not directory.exists(), "合わない状態を残している"


@pytest.mark.parametrize("room_available", [True, False])
def test_an_idle_slot_is_saved_even_though_it_reports_no_token_count(monkeypatch, tmp_path, room_available):
    """空いている slot は抱えているトークン数を返さない（返すのは処理中の
    slot だけ）。数を見てから選ぶ実装は、保存したい状態を必ず取りこぼす。"""
    import httpx

    from app.models_mgmt import llama

    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    monkeypatch.setattr(llama, "KV_SNAPSHOT_ROOT", tmp_path / "kv")
    monkeypatch.setattr(
        llama, "get_instance",
        lambda alias=None: {"alias": "unit-test", "model_path": str(model), "port": 65001},
    )

    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        if request.url.path == "/slots":
            # 実機が返す形。アイドルの slot にトークン数の欄は無い。
            return httpx.Response(200, json=[
                {"id": 0, "n_ctx": 262144, "is_processing": False},
                {"id": 1, "n_ctx": 262144, "is_processing": False},
            ])
        slot = request.url.path.rsplit("/", 1)[-1]
        if slot == "0":
            return httpx.Response(200, json={"id_slot": 0, "n_saved": 72800, "n_written": 2_097_160_384})
        return httpx.Response(200, json={"id_slot": 1, "n_saved": 0, "n_written": 0})

    transport = httpx.MockTransport(handler)
    original = httpx.Client

    def client(*args, **kwargs):
        kwargs["transport"] = transport
        return original(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", client)
    monkeypatch.setattr(llama, "KV_SNAPSHOT_ENABLED", True)
    # This fixture simulates a multi-GB snapshot, not real PC disk/RAM capacity.
    # Keep the refusal branch covered without weakening the production guard.
    monkeypatch.setattr(llama, "_kv_room_available", lambda *_args: room_available)
    saved = llama.save_prompt_state("unit-test")

    assert saved == (2_097_160_384 if room_available else 0), saved
    assert calls == (["GET", "POST", "POST"] if room_available else ["GET"])
    if not room_available:
        assert not (llama._kv_dir("unit-test") / "meta.json").exists()
        return
    meta = json.loads((llama._kv_dir("unit-test") / "meta.json").read_text(encoding="utf-8"))
    assert [item["slot"] for item in meta["slots"]] == [0], meta


def test_a_snapshot_is_refused_when_ram_would_run_out(monkeypatch, tmp_path):
    """tmpfs は RAM を食う。逼迫すれば swap へ落ち、落ちた時点で速さの理由が
    消える。そうなる前に預けない。"""
    from app.models_mgmt import llama

    monkeypatch.setattr(llama, "KV_SNAPSHOT_MIN_AVAILABLE_BYTES", 1 << 62)
    assert llama._kv_room_available(tmp_path, 1) is False


def test_the_unit_creates_the_slot_save_path_before_starting(monkeypatch, tmp_path):
    """llama-server は --slot-save-path の置き場が無いと起動を拒否する（usage を
    出して exit 1）。実機でこれを踏み、LLM が上がらなくなった。unit 自身に
    作らせる——python 側で作ると、unit を書くだけの処理に副作用が付く。"""
    from app.models_mgmt import llama

    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    monkeypatch.setattr(llama, "KV_SNAPSHOT_ROOT", tmp_path / "kv")
    monkeypatch.setattr(
        llama, "get_instance",
        lambda alias=None: {"alias": "unit-test", "model_path": str(model), "port": 65002},
    )
    content = llama._unit_content("unit-test")

    directory = str(llama._kv_dir("unit-test"))
    assert f"--slot-save-path {directory}" in content or directory in content, content
    assert f'ExecStartPre="/bin/mkdir" "-p" "{directory}"' in content, content
    # unit を組み立てただけで置き場を作らない。
    assert not (tmp_path / "kv").exists()


def test_the_snapshot_is_off_until_the_restored_slot_can_rewind(monkeypatch, tmp_path):
    """復元した slot には文脈チェックポイントが無く、前方一致が途中で崩れると
    llama.cpp は巻き戻せずに全部を読み直す。chat の往復は必ず崩れるので（思考の
    分離、応答テキストの正規化）、既定では預けない。仕組みは残してあり、上流が
    対応したら環境変数で戻せる。"""
    from app.models_mgmt import llama

    model = tmp_path / "m.gguf"
    model.write_bytes(b"x")
    monkeypatch.setattr(llama, "KV_SNAPSHOT_ROOT", tmp_path / "kv")
    monkeypatch.setattr(
        llama, "get_instance",
        lambda alias=None: {"alias": "unit-test", "model_path": str(model), "port": 65003},
    )
    monkeypatch.setattr(llama, "KV_SNAPSHOT_ENABLED", False)

    assert llama.save_prompt_state("unit-test") == 0
    assert not (tmp_path / "kv").exists(), "預けない設定で置き場を作っている"


def test_the_addon_reason_reaches_the_caller(monkeypatch):
    """Add-on が名乗った理由を握り潰さない。

    握り潰していたとき何が起きたか（実機 2026-09-08）: OpenCode は「拡張機能の
    実行に失敗しました」しか受け取れず、元画像が消えている（取り込み直せば直る）
    のと GPU が空かない（待てば直る）のを区別できなかった。同じ呼び出しを 3 時間
    で 8 回繰り返している。
    """
    import httpx

    from app.addons import execution

    def error(body: bytes) -> execution.AddonExecutionError:
        return execution._upstream_error(
            httpx.Response(status_code=502, content=body)
        )

    assert error(b'{"detail": {"code": "asset_not_found"}}').code == "asset_not_found"
    assert error(b'{"code": "resource_unavailable"}').code == "resource_unavailable"
    # 読めない応答は従来どおり。分からないことを分かったふりにしない。
    assert error(b"not json").code == "upstream_error"
    assert error(b'{"detail": "just a string"}').code == "upstream_error"
    # 形の決まった短い符号だけを通す。Add-on の内部事情は流さない。
    assert error(b'{"code": "/data1tb/secret/path"}').code == "upstream_error"
    assert error(b'{"code": "Not A Code"}').code == "upstream_error"
    assert error(b'{"code": "%s"}' % (b"x" * 200)).code == "upstream_error"
    # 本文は通さない。符号だけを添える。
    detailed = error(b'{"detail": {"code": "asset_not_found", "message": "/home/u/x.png"}}')
    assert "/home" not in str(detailed) and "asset_not_found" in str(detailed)
