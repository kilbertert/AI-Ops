"""从原发布入口控制WF01内容、能力与真实会话放行。"""

import copy
import json

import pytest
import yaml
from execution.test_app_runtime_dify_entry import dify_chat
from execution.test_node_publication import publication as publication
from execution.test_node_publication import publish as publish_node

from aiops_diagnostics.dify.dify_app_registry import DifyAppBinding
from aiops_diagnostics.execution.chat_execution import SCENARIO_CONSUMER_SERVICE
from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore
from aiops_diagnostics.publication.agent_lifecycle import AgentConfig
from aiops_diagnostics.publication.agent_manifest import admin_context
from consumer.test_consumer_agent_flow import candidate as _v6_candidate
from consumer.test_consumer_chat_service import done
from consumer.test_consumer_knowledge_flow import ask, setup, wire

APP = "11111111-2222-3333-4444-555555555555"
PUBLISH = {"Authorization": "Bearer publication-key"}


def _default_v6_workflow():
    flow = _v6_candidate()
    return json.loads(json.dumps(flow).replace("__MODEL__", "aiops-api"))


class Console:
    versions = {}
    draft = None
    publishes = 0

    def __init__(self, source):
        pass

    def _current_workflow(self):
        if isinstance(self.draft, dict) and "graph" in self.draft:
            return self.draft
        if isinstance(self.draft, dict) and "nodes" in self.draft:
            wf = _default_v6_workflow()
            wf["graph"] = self.draft
            return wf
        return _default_v6_workflow()

    def export_dsl(self, app_id=None, *, workflow_id=None):
        workflow = self.versions[workflow_id] if workflow_id else self._current_workflow()
        return yaml.safe_dump({"app": {"mode": "advanced-chat"}, "workflow": workflow})

    def publish_workflow(self, app_id=None):
        Console.publishes += 1
        self.versions[self.published_workflow_id()] = copy.deepcopy(self._current_workflow())
        return True

    def published_workflow_id(self, app_id=None):
        return f"00000000-0000-0000-0000-{self.publishes:012d}"


def prepare(env, monkeypatch, tmp_path):
    runtime, kb, content = setup(env, monkeypatch, tmp_path)
    wire(env, monkeypatch)
    context = env["app"].state.gateway
    env["settings"].chat_execution_bindings_file = ""
    env["settings"].chat_route_bindings_file = str(env["db"])
    env["settings"].chat_dify_key_dir = str(tmp_path / "keys")
    key = tmp_path / "keys" / (APP + ".key")
    key.parent.mkdir()
    key.write_text("test-key")
    key.chmod(0o600)
    env["settings"].dify_publish_api_key = "publication-key"
    env["settings"].dify_console_base_url = "https://dify.invalid"
    env["settings"].dify_console_api_key = "console-key"
    target = tmp_path / "consumer-targets.json"
    target.write_text(
        json.dumps(
            {
                "schema": "aiops-consumer-targets/1",
                "targets": [
                    {
                        "tenant_id": "TENANT-A",
                        "environment": "env-a",
                        "app_id": APP,
                        "content_file": str(content),
                        "knowledge_base_ids": ["kb-own"],
                        "live_order_status": True,
                        "live_billing_record": True,
                    }
                ],
            }
        )
    )
    target.chmod(0o600)
    env["settings"].consumer_publication_targets_file = str(target)
    monkeypatch.setattr(context.dify_workspaces, "resolve", lambda *args: "workspace-a")
    agent = context.agent_manager.create(
        admin_context("TENANT-A"),
        name="WF01",
        description="test",
        config=AgentConfig(
            agent_type="customer",
            prompt="original",
            knowledge_base_ids=(),
            model="aiops-api",
            output_contract="blocks-v1",
        ),
    )
    context.agent_manager.publish(admin_context("TENANT-A"), agent.agent_id, expected_revision=agent.revision)
    runtime.dify_app_registry.put(DifyAppBinding("TENANT-A", "consumer", APP, "WF01"))
    Console.versions, Console.publishes, Console.draft = {}, 0, _default_v6_workflow()
    monkeypatch.setattr("aiops_diagnostics.consumer.consumer_trial.DifyDslClient", Console)
    monkeypatch.setattr("aiops_diagnostics.gateway.dify_publish_ops.DifyDslClient", Console)
    monkeypatch.setattr("aiops_diagnostics.publication.dify_dsl_sync.DifyDslClient", Console)
    return runtime, kb, content, ChatRouteBindingStore(env["db"])


class _OpResult:
    """兼容既有测试断言的轻量发布/撤回/恢复结果包装。"""

    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload, ensure_ascii=False)

    def json(self) -> dict:
        return self._payload


def publish(env, app_id: str = APP):
    from pathlib import Path

    from aiops_diagnostics.consumer import consumer_documents, consumer_knowledge, consumer_publication
    from aiops_diagnostics.consumer.agent_contract import ConsumerFlowError
    from aiops_diagnostics.publication import dify_dsl_sync as pull
    from aiops_diagnostics.publication.route_advancement import advance_route_binding

    context = env["app"].state.gateway
    binding = next(
        (item for item in context.runtime.dify_app_registry.all() if item.app_id == app_id),
        None,
    )
    if binding is None:
        return _OpResult(404, {"error": {"code": "DIFY_APP_NOT_BOUND"}})
    workspace_id = context.dify_workspaces.resolve(binding.tenant_id, context.settings.environment)
    source = pull.DifyDslSource(
        base_url=context.settings.dify_console_base_url,
        app_id=binding.app_id,
        api_key=context.settings.dify_console_api_key,
        workspace_id=workspace_id,
    )
    target = consumer_publication.target_for(context.settings, binding)
    routes = ChatRouteBindingStore(Path(context.settings.chat_route_bindings_file))
    current = routes.get(
        context.settings.execution_environment,
        binding.tenant_id,
        binding.business_entry,
        consumer_publication.route_scenario(context.settings, binding),
    )
    expected_revision = current.revision if current is not None else 0
    try:
        dsl = pull.DifyDslClient(source).export_dsl()
        outcome = pull.sync_workflow_from_dify(
            context.agent_manager,
            admin_context(binding.tenant_id),
            binding,
            source,
            consumer_settings=consumer_publication.frozen_settings(
                target,
                documents=consumer_documents.enabled(pull.workflow_content(dsl)),
            ),
            consumer_callback_base=context.settings.public_base_url,
            consumer_libraries=lambda: consumer_knowledge.owned_libraries(
                context.runtime, binding.tenant_id, binding.app_id
            ),
        )
    except ConsumerFlowError as exc:
        return _OpResult(409, {"error": {"code": "CONSUMER_FLOW_INVALID", "message": str(exc)}})
    except Exception as exc:  # noqa: BLE001
        return _OpResult(409, {"error": {"code": "DIFY_PUBLISH_REJECTED", "message": str(exc)}})
    advance_route_binding(
        context, outcome, binding, initiator=("fixture", "", ""), expected_revision=expected_revision
    )
    return _OpResult(
        200,
        {
            "app_id": outcome.app_id,
            "tenant_id": outcome.tenant_id,
            "business_entry": outcome.business_entry,
            "agent_name": outcome.agent_name,
            "action": outcome.action,
            "version_no": outcome.version_no,
            "note": outcome.note,
        },
    )


def retract(env, app_id: str = APP):
    from pathlib import Path

    from aiops_diagnostics.consumer import consumer_publication

    context = env["app"].state.gateway
    binding = next(
        (item for item in context.runtime.dify_app_registry.all() if item.app_id == app_id),
        None,
    )
    routes = ChatRouteBindingStore(Path(context.settings.chat_route_bindings_file))
    scenario = consumer_publication.route_scenario(context.settings, binding)
    current = routes.get(
        context.settings.execution_environment, binding.tenant_id, binding.business_entry, scenario
    )
    retired = routes.retract(
        environment=context.settings.execution_environment,
        tenant_id=binding.tenant_id,
        entry=binding.business_entry,
        scenario=scenario,
        expected_revision=current.revision,
    )
    context.runtime.settle_retracted_runs(route=current)
    return _OpResult(
        200,
        {"app_id": app_id, "state": retired.state, "revision": retired.revision},
    )


def restore(env, version_no: int, app_id: str = APP):
    from pathlib import Path

    from aiops_diagnostics.consumer import consumer_publication
    from aiops_diagnostics.publication.dify_dsl_sync import SyncOutcome
    from aiops_diagnostics.publication.route_advancement import advance_route_binding

    context = env["app"].state.gateway
    binding = next(
        (item for item in context.runtime.dify_app_registry.all() if item.app_id == app_id),
        None,
    )
    routes = ChatRouteBindingStore(Path(context.settings.chat_route_bindings_file))
    scenario = consumer_publication.route_scenario(context.settings, binding)
    row = routes.get(
        context.settings.execution_environment, binding.tenant_id, binding.business_entry, scenario
    )
    snapshot = context.agent_manager.store.version(row.agent_id, binding.tenant_id, version_no).snapshot
    outcome = SyncOutcome(
        binding.tenant_id,
        binding.business_entry,
        app_id,
        binding.agent_name,
        "synced",
        version_no,
        workflow_id=snapshot["workflow_id"],
        agent_id=row.agent_id,
        route_scenario=row.scenario,
    )
    advance_route_binding(
        context, outcome, binding, initiator=("fixture", "", ""), expected_revision=row.revision
    )
    return _OpResult(200, {"app_id": app_id, "action": "synced", "version_no": version_no})


def test_publish_draft_retract_restore_control_the_original_app(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, _, content, routes = prepare(env, monkeypatch, tmp_path)
        first = publish(env)
        assert first.status_code == 200, first.text
        version_one = first.json()["version_no"]
        row = routes.get("env-a", "TENANT-A", "consumer", SCENARIO_CONSUMER_SERVICE)
        assert row and row.workflow_id == Console(None).published_workflow_id()
        qa_one = ask(env).json()["qa_id"]
        assert done(env, qa_one).json()["result"]["blocks"][0]["text"] == "按设备提示启动。"
        # 修改草稿指令与支持入口后尚未发布，线上仍维持 v1 冻结版本。
        draft = json.loads(content.read_text())
        draft["support"]["zh"]["url"] = "https://support-v2.example.test/"
        content.write_text(json.dumps(draft))
        Console.draft["graph"]["nodes"][1]["data"]["agent_parameters"]["instruction"]["value"] += "\nV2"
        unchanged = done(env, ask(env).json()["qa_id"]).json()
        assert unchanged["status"] == "completed"
        assert (
            routes.get("env-a", "TENANT-A", "consumer", SCENARIO_CONSUMER_SERVICE).agent_version_no
            == version_one
        )
        second = publish(env)
        assert second.status_code == 200 and second.json()["version_no"] != version_one, second.text
        qa_two = ask(env).json()["qa_id"]
        assert done(env, qa_two).json()["status"] == "completed"
        revision = routes.get("env-a", "TENANT-A", "consumer", SCENARIO_CONSUMER_SERVICE).revision
        assert publish(env).json()["action"] == "unchanged"
        assert routes.get("env-a", "TENANT-A", "consumer", SCENARIO_CONSUMER_SERVICE).revision == revision
        retracted = retract(env)
        assert retracted.status_code == 200, retracted.text
        assert ask(env).status_code == 410
        assert done(env, qa_two).status_code == 410
        restored = restore(env, version_one)
        assert restored.status_code == 200, restored.text
        assert (
            routes.get("env-a", "TENANT-A", "consumer", SCENARIO_CONSUMER_SERVICE).agent_version_no
            == version_one
        )
        final = done(env, ask(env).json()["qa_id"]).json()
        assert final["result"]["blocks"][0]["text"] == "按设备提示启动。"
        assert routes.get("env-a", "TENANT-A", "consumer", "consumer_own_order_status") is None


def test_bad_draft_is_refused_without_replacing_published_content(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, _, content, routes = prepare(env, monkeypatch, tmp_path)
        assert publish(env).status_code == 200
        before = routes.get("env-a", "TENANT-A", "consumer", SCENARIO_CONSUMER_SERVICE)
        draft = json.loads(content.read_text())
        draft["state"] = "draft"
        content.write_text(json.dumps(draft))
        assert publish(env).status_code == 409
        assert routes.get("env-a", "TENANT-A", "consumer", SCENARIO_CONSUMER_SERVICE) == before
        assert done(env, ask(env).json()["qa_id"]).json()["status"] == "completed"


@pytest.mark.parametrize(
    "retract_during_trial,disabled",
    [(False, False), (True, False), (False, "delete-library")],
)
def test_chatflow_trial_uses_temporary_app_and_leaves_formal_state_unchanged(
    tmp_path, monkeypatch, retract_during_trial, disabled
):
    import time

    from execution.test_app_runtime_node_entry import ORDER_A, _Resolver

    from consumer.test_consumer_knowledge_flow import Workflow

    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime, kb, content, routes = prepare(env, monkeypatch, tmp_path)
        assert publish(env).status_code == 200
        before = routes.get("env-a", "TENANT-A", "consumer", SCENARIO_CONSUMER_SERVICE)
        Console.draft["graph"]["nodes"][1]["data"]["agent_parameters"]["instruction"]["value"] += "\nTRIAL"
        Workflow.reply_text = "试用草稿指引。"
        from dataclasses import replace as _replace

        from aiops_diagnostics.identity.scope_context import ScopeContext

        base_caller = _Resolver().resolve("token-a", required_scope="aiops:orders:read")
        subject = _replace(base_caller.subject, b_user_id="manager")
        caller = ScopeContext.build(
            caller=subject,
            subject=subject,
            delegated=False,
            effective_tenant_id=base_caller.effective_tenant_id,
            data_scope=base_caller.data_scope,
            roles=base_caller.roles,
            permissions=base_caller.permissions,
        )
        from aiops_diagnostics.gateway import gateway_api as api
        from aiops_diagnostics.onboarding import self_service_identity as auth

        monkeypatch.setattr(
            auth, "identity", lambda *a: auth.ManagerIdentity("manager", "TENANT-A", False, "tok")
        )
        monkeypatch.setattr(api, "authenticated_operator_console", lambda *a: (caller, "tok"))
        env["app"].state.gateway.self_service.store.register(
            app_id=APP,
            tenant_id="TENANT-A",
            workspace_id="workspace-a",
            agent_name="WF01",
            profile_id="",
            actor="manager",
            entry="consumer",
            environment="env-a",
            targets={
                "knowledge_base_ids": ["kb-own"],
                "live_order_status": True,
                "live_billing_record": True,
            },
        )
        env["settings"].dify_trial_api_key = "trial-key"
        trial_headers = {"Authorization": "Bearer trial-key", "X-AIOps-Console-Session": "company-session"}
        deleted = []

        class Admin:
            def __init__(self, *args):
                pass

            def import_app_dsl(self, *args, **kwargs):
                return "99999999-9999-9999-9999-999999999999"

            def app_service_key(self, *args):
                return "temporary-key"

            def delete_app(self, *args):
                deleted.append(args[-1])

        monkeypatch.setattr("aiops_diagnostics.consumer.consumer_trial.DifyConsoleAdmin", Admin)
        monkeypatch.setattr("aiops_diagnostics.consumer.consumer_trial.DifyDslClient", Console)
        monkeypatch.setattr("aiops_diagnostics.consumer.consumer_trial.DifyChatflowClient", Workflow)
        if disabled == "delete-library":
            libraries = [{"knowledge_base_id": "kb-own", "name": "对客知识"}]
            monkeypatch.setattr(kb, "list_knowledge_bases", lambda: libraries, raising=False)
            Workflow.after = libraries.clear
        if retract_during_trial:
            Workflow.after = lambda: retract(env)
        result = env["client"].post(
            "/v1/dify/management/trial",
            headers=trial_headers,
            json={"app_id": APP, "order_no": ORDER_A, "question": "怎么开始充电？"},
        )
        assert result.status_code == 202, result.text
        trial_id = result.json()["trial_id"]
        future = runtime._futures.get(trial_id)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            record = runtime.get_trial(caller, trial_id)
            if record["status"] not in {"queued", "running"}:
                break
            time.sleep(0.01)
        if future is not None:
            future.result(timeout=5)
        if retract_during_trial:
            assert record["status"] == "cancelled", record
            assert record.get("result") is None
            assert deleted == ["99999999-9999-9999-9999-999999999999"]
            return
        if disabled == "delete-library":
            assert record["status"] == "failed", record
            assert record.get("result") is None
            assert len(kb.calls) == 1
            return
        assert record["status"] == "completed", record
        assert record["result"]["report"]["summary"] == "试用草稿指引。"
        read = env["client"].post(
            "/v1/dify/management/trial/result",
            headers=trial_headers,
            json={"app_id": APP, "trial_id": trial_id},
        )
        assert read.status_code == 200 and read.json()["result"]["report"]["summary"] == "试用草稿指引。"
        assert deleted == ["99999999-9999-9999-9999-999999999999"]
        assert routes.get("env-a", "TENANT-A", "consumer", SCENARIO_CONSUMER_SERVICE) == before
        Workflow.reply_text = "按设备提示启动。"
        assert done(env, ask(env).json()["qa_id"]).json()["result"]["blocks"][0]["text"] == "按设备提示启动。"
        retract(env)
        assert (
            env["client"]
            .post(
                "/v1/dify/management/trial/result",
                headers=trial_headers,
                json={"app_id": APP, "trial_id": trial_id},
            )
            .status_code
            == 403
        )


def test_wf01_publishes_beside_an_existing_node_without_changing_it(publication, monkeypatch, tmp_path):
    env = publication
    old = publish_node(env, 0)
    _, _, _, routes = prepare(env, monkeypatch, tmp_path)
    row_before = routes.by_key(old.key)
    response = publish(env)
    assert response.status_code == 200, response.text
    assert routes.by_key(old.key) == row_before
    answer = done(env, ask(env).json()["qa_id"])
    assert answer.status_code == 200, answer.text
    assert answer.json()["result"]["blocks"][0]["text"] == "按设备提示启动。"
    assert routes.by_key(old.key) == row_before


def test_legacy_publish_http_endpoints_do_not_mutate_routes(publication, monkeypatch):
    """ADR-0375：旧 /v1/dify/{publish,retract,restore} 路由已退役（404），不影响现有路由。"""
    env = publication
    old = publish_node(env, 0)
    routes = ChatRouteBindingStore(env["db"])
    before = routes.by_key(old.key)
    env["settings"].dify_publish_api_key = "publication-key"
    env["settings"].dify_console_base_url = "https://dify.invalid"
    env["settings"].dify_console_api_key = "console-key"
    for path, body in (
        ("/v1/dify/publish", {"app_id": old.app_id}),
        ("/v1/dify/retract", {"app_id": old.app_id}),
        ("/v1/dify/restore", {"app_id": old.app_id, "version_no": 1}),
    ):
        response = env["client"].post(path, headers=PUBLISH, json=body)
        assert response.status_code == 404, response.text
    assert routes.by_key(old.key) == before
