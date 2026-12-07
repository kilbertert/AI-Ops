"""ADR-0383 协议下限与历史回调退役契约测试。

覆盖：
1. ``MIN_SERVICEABLE_CALLBACK_VERSION == 6`` 跨模块一致；
2. ``chat_execution`` 解析与校验仅接受 ``callback_version == 6``；
3. ``managed_apps.versions()`` 保持历史 v1–5 版本只读可查，而 ``change_version()``、
   ``remote_change_version()`` / ``app_bundle.execute_app_bundle("app-change-version")`` 与
   ``route_advancement.advance_route_binding()`` 恢复 ``callback_version < 6`` 时均
   明确拒绝返回 ``409 CONSUMER_VERSION_UPGRADE_REQUIRED``，恢复 ``callback_version > 6``
   时均明确拒绝返回 ``409 CONSUMER_VERSION_UNSUPPORTED``；
4. 多语言提示文案 ``consumer_clarification_message`` / ``trial_message`` 完整迁移至
   ``consumer/presentation.py`` 且 ``GatewayRuntime`` 不再暴露 ``classify_consumer``。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from aiops_diagnostics.common.i18n import SUPPORTED_LANGUAGES
from aiops_diagnostics.common.platform_constants import (
    MIN_SERVICEABLE_CALLBACK_VERSION as PLATFORM_MIN_CALLBACK_VERSION,
)
from aiops_diagnostics.consumer.agent_contract import (
    MIN_SERVICEABLE_CALLBACK_VERSION as CONTRACT_MIN_CALLBACK_VERSION,
)
from aiops_diagnostics.consumer.presentation import (
    TRIAL_MESSAGES,
    consumer_clarification_message,
    trial_message,
)
from aiops_diagnostics.dify.dify_app_registry import DifyAppBinding
from aiops_diagnostics.execution import chat_execution
from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore
from aiops_diagnostics.gateway.errors import StandardAPIError
from aiops_diagnostics.gateway.gateway_runtime import GatewayRuntime
from aiops_diagnostics.onboarding import app_bundle, remote_app_management
from aiops_diagnostics.onboarding.managed_apps import SetupConflict
from aiops_diagnostics.publication.agent_lifecycle import AgentConfig, AgentStore
from aiops_diagnostics.publication.agent_manifest import admin_context
from aiops_diagnostics.publication.dify_dsl_sync import SyncOutcome
from aiops_diagnostics.publication.route_advancement import advance_route_binding


def test_min_serviceable_callback_version_is_six_and_classify_consumer_is_retired() -> None:
    assert PLATFORM_MIN_CALLBACK_VERSION == 6
    assert CONTRACT_MIN_CALLBACK_VERSION == 6
    assert not hasattr(GatewayRuntime, "classify_consumer")


@pytest.mark.parametrize("bad_version", [None, 0, 1, 2, 3, 4, 5, 7, True, "6"])
def test_chat_execution_rejects_non_v6_consumer_bindings_and_snapshots(tmp_path: Path, bad_version) -> None:
    key = tmp_path / "app.key"
    key.write_text("secret")
    key.chmod(0o600)
    row = {
        "engine": "dify",
        "environment": "env-a",
        "tenant_id": "TENANT-A",
        "entry": "consumer",
        "scenario": chat_execution.SCENARIO_CONSUMER_SERVICE,
        "app_id": "11111111-2222-3333-4444-555555555555",
        "workflow_id": "22222222-3333-4444-5555-666666666666",
        "workflow_key_file": str(key),
        "agent_id": "agt_12345678",
        "agent_version_no": 1,
    }
    if bad_version is not None:
        row["callback_version"] = bad_version
    with pytest.raises(chat_execution.ChatBindingError, match="ROUTE_ENGINE_RETIRED"):
        chat_execution._parse_binding(row)

    snapshot = {
        "app_id": "11111111-2222-3333-4444-555555555555",
        "workflow_id": "22222222-3333-4444-5555-666666666666",
        "consumer_service": {
            "content": {
                "schema": "aiops-consumer-live/1",
                "state": "published",
                "tenant_id": "TENANT-A",
                "environment": "env-a",
            },
            "knowledge_base_ids": ["kb-own"],
            "live_order_status": True,
            "live_billing_record": True,
            **({"callback_version": bad_version} if bad_version is not None else {}),
        },
    }
    with pytest.raises(chat_execution.ChatBindingError):
        chat_execution.validate_consumer_snapshot(
            snapshot,
            app_id="11111111-2222-3333-4444-555555555555",
            workflow_id="22222222-3333-4444-5555-666666666666",
            tenant_id="TENANT-A",
            environment="env-a",
        )


def test_chat_execution_accepts_v6_consumer_binding_and_snapshot(tmp_path: Path) -> None:
    key = tmp_path / "app.key"
    key.write_text("secret")
    key.chmod(0o600)
    row = {
        "engine": "dify",
        "environment": "env-a",
        "tenant_id": "TENANT-A",
        "entry": "consumer",
        "scenario": chat_execution.SCENARIO_CONSUMER_SERVICE,
        "app_id": "11111111-2222-3333-4444-555555555555",
        "workflow_id": "22222222-3333-4444-5555-666666666666",
        "workflow_key_file": str(key),
        "agent_id": "agt_12345678",
        "agent_version_no": 1,
        "callback_version": 6,
    }
    with pytest.raises(chat_execution.ChatBindingError, match="ROUTE_ENGINE_RETIRED"):
        chat_execution._parse_binding(row)
    snapshot = {
        "app_id": "11111111-2222-3333-4444-555555555555",
        "workflow_id": "22222222-3333-4444-5555-666666666666",
        "consumer_service": {
            "content": {
                "schema": "aiops-consumer-live/1",
                "state": "published",
                "tenant_id": "TENANT-A",
                "environment": "env-a",
            },
            "knowledge_base_ids": ["kb-own"],
            "live_order_status": True,
            "live_billing_record": True,
            "callback_version": 6,
        },
    }
    frozen = chat_execution.validate_consumer_snapshot(
        snapshot,
        app_id="11111111-2222-3333-4444-555555555555",
        workflow_id="22222222-3333-4444-5555-666666666666",
        tenant_id="TENANT-A",
        environment="env-a",
    )
    assert frozen["callback_version"] == 6


@pytest.mark.parametrize(
    ("target_version", "expected_code"),
    [
        (1, "CONSUMER_VERSION_UPGRADE_REQUIRED"),
        (2, "CONSUMER_VERSION_UPGRADE_REQUIRED"),
        (3, "CONSUMER_VERSION_UPGRADE_REQUIRED"),
        (4, "CONSUMER_VERSION_UPGRADE_REQUIRED"),
        (5, "CONSUMER_VERSION_UPGRADE_REQUIRED"),
        (7, "CONSUMER_VERSION_UNSUPPORTED"),
    ],
)
def test_managed_apps_and_route_advancement_keep_versions_readable_but_reject_restoring_non_v6(
    tmp_path: Path, monkeypatch, target_version: int, expected_code: str
) -> None:
    from execution.test_app_runtime_dify_entry import dify_chat

    from aiops_diagnostics.onboarding import self_service_identity as auth

    app_id = "11111111-2222-3333-4444-555555555555"
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        context = env["app"].state.gateway
        settings = env["settings"]
        settings.chat_execution_bindings_file = ""
        settings.chat_route_bindings_file = str(env["db"])
        settings.chat_dify_key_dir = str(tmp_path / "keys")
        key = tmp_path / "keys" / (app_id + ".key")
        key.parent.mkdir(parents=True, exist_ok=True)
        key.write_text("app-key")
        key.chmod(0o600)

        agent = context.agent_manager.create(
            admin_context("TENANT-A"),
            name="WF01",
            description="consumer",
            config=AgentConfig(
                agent_type="customer",
                prompt="base",
                knowledge_base_ids=("kb-own",),
                model="aiops-api",
                output_contract="blocks-v1",
            ),
        )
        base_content = {
            "schema": "aiops-consumer-live/1",
            "state": "published",
            "tenant_id": "TENANT-A",
            "environment": "env-a",
        }
        v_other = context.agent_manager.store.publish(
            agent.agent_id,
            "TENANT-A",
            agent.revision,
            {
                "app_id": app_id,
                "workspace_id": "workspace-a",
                "workflow_id": f"wf-v{target_version}",
                "consumer_service": {
                    "callback_version": target_version,
                    "live_order_status": True,
                    "live_billing_record": True,
                    "knowledge_base_ids": ["kb-own"],
                    "content": base_content,
                },
            },
            published_by="fixture",
        )
        current_agent = context.agent_manager.store.get(agent.agent_id, "TENANT-A")
        assert current_agent is not None
        updated = context.agent_manager.store.fork_draft(agent.agent_id, "TENANT-A", current_agent.revision)
        v_current = context.agent_manager.store.publish(
            agent.agent_id,
            "TENANT-A",
            updated.revision,
            {
                "app_id": app_id,
                "workspace_id": "workspace-a",
                "workflow_id": "wf-v6",
                "consumer_service": {
                    "callback_version": 6,
                    "live_order_status": True,
                    "live_billing_record": True,
                    "knowledge_base_ids": ["kb-own"],
                    "content": base_content,
                },
            },
            published_by="fixture",
        )
        routes = ChatRouteBindingStore(env["db"])
        route = routes.publish(
            environment="env-a",
            tenant_id="TENANT-A",
            entry="consumer",
            scenario=chat_execution.SCENARIO_CONSUMER_SERVICE,
            engine="native",
            agent_id=agent.agent_id,
            agent_version_no=v_current.version_no,
            app_id=app_id,
            workflow_id="wf-v6",
        )
        context.self_service.store.register(
            app_id=app_id,
            tenant_id="TENANT-A",
            workspace_id="workspace-a",
            agent_name="WF01",
            profile_id="",
            actor="manager",
            entry="consumer",
            environment="env-a",
        )
        caller = auth.ManagerIdentity("manager", "TENANT-A", False, "tok")
        # 历史版本目录保持只读可查（包含非 v6 快照）。
        listed = context.self_service.versions(caller, app_id)
        assert v_other.version_no in listed and v_current.version_no in listed

        # 尝试经由 managed_apps.change_version 恢复非 v6 版本必须显式冲突拒绝（409）。
        with pytest.raises(StandardAPIError) as failure:
            context.self_service.change_version(caller, app_id, route.revision, v_other.version_no)

        assert failure.value.code == expected_code

        # 经由 HTTP /v1/dify/management/version 必须返回对应 409 错误码。
        settings.operator_profiles_file = str(tmp_path / "profiles.json")
        settings.dify_publish_api_key = "pub-key"
        monkeypatch.setattr(auth, "identity", lambda *a: caller)
        resp = env["client"].post(
            "/v1/dify/management/version",
            headers={"Authorization": "Bearer pub-key", "X-AIOps-Console-Session": "sess"},
            json={"app_id": app_id, "revision": route.revision, "version_no": v_other.version_no},
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["error"]["code"] == expected_code

        # 经由 route_advancement.advance_route_binding 直接切回非 v6 版本也必须返回对应 409 错误码。
        outcome = SyncOutcome(
            "TENANT-A",
            "consumer",
            app_id,
            "WF01",
            "synced",
            v_other.version_no,
            workflow_id=f"wf-v{target_version}",
            agent_id=agent.agent_id,
            route_scenario=chat_execution.SCENARIO_CONSUMER_SERVICE,
        )
        with pytest.raises(StandardAPIError) as excinfo:
            advance_route_binding(
                context,
                outcome,
                DifyAppBinding("TENANT-A", "consumer", app_id, "WF01"),
                initiator=("fixture", "", ""),
                expected_revision=route.revision,
            )
        assert excinfo.value.status_code == 409
        assert excinfo.value.code == expected_code
        # 线上活动路由未被篡改，仍指向 v6。
        after = routes.get("env-a", "TENANT-A", "consumer", chat_execution.SCENARIO_CONSUMER_SERVICE)
        assert after is not None and after.agent_version_no == v_current.version_no


@pytest.mark.parametrize(
    ("target_version", "expected_code"),
    [
        (5, "CONSUMER_VERSION_UPGRADE_REQUIRED"),
        (7, "CONSUMER_VERSION_UNSUPPORTED"),
    ],
)
def test_remote_app_bundle_rejects_restoring_non_v6_consumer_version(
    tmp_path: Path, monkeypatch, target_version: int, expected_code: str
) -> None:
    app_id = "11111111-2222-3333-4444-555555555555"
    etc_root = tmp_path / "etc"
    var_root = tmp_path / "var"
    db_path = var_root / "aiops-access-env-a" / "gateway" / "gateway.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    agents = AgentStore(db_path)
    routes = ChatRouteBindingStore(db_path)
    agent = agents.create(
        tenant_id="TENANT-A",
        name="WF01",
        description="consumer",
        config=AgentConfig(
            agent_type="customer",
            prompt="base",
            knowledge_base_ids=("kb-own",),
            model="aiops-api",
            output_contract="blocks-v1",
        ),
        created_by="fixture",
    )
    v_bad = agents.publish(
        agent.agent_id,
        "TENANT-A",
        agent.revision,
        {
            "app_id": app_id,
            "workspace_id": "ws-a",
            "workflow_id": f"wf-v{target_version}",
            "consumer_service": {"callback_version": target_version},
        },
        published_by="fixture",
    )
    cur = agents.get(agent.agent_id, "TENANT-A")
    assert cur is not None
    draft = agents.fork_draft(agent.agent_id, "TENANT-A", cur.revision)
    v_good = agents.publish(
        agent.agent_id,
        "TENANT-A",
        draft.revision,
        {
            "app_id": app_id,
            "workspace_id": "ws-a",
            "workflow_id": "wf-v6",
            "consumer_service": {"callback_version": 6},
        },
        published_by="fixture",
    )
    route = routes.publish(
        environment="env-a",
        tenant_id="TENANT-A",
        entry="consumer",
        scenario=chat_execution.SCENARIO_CONSUMER_SERVICE,
        engine="native",
        agent_id=agent.agent_id,
        agent_version_no=v_good.version_no,
        app_id=app_id,
        workflow_id="wf-v6",
    )

    payload = {
        "environment": "env-a",
        "tenant_id": "TENANT-A",
        "entry": "consumer",
        "app_id": app_id,
        "workspace_id": "ws-a",
        "expected_revision": route.revision,
        "version_no": v_bad.version_no,
        "actor": "manager",
        "min_callback_version": 6,
    }
    rejected = app_bundle.execute_app_bundle(
        {"schema": app_bundle.APP_BUNDLE_SCHEMA, "subcmd": "app-restore-native", "payload": payload},
        etc_root=etc_root,
        var_root=var_root,
    )
    assert rejected == {"ok": False, "conflict": expected_code}

    # remote_app_management.remote_change_version 将 conflict 转为 SetupConflict（409）。
    monkeypatch.setattr(
        remote_app_management,
        "run_remote_app_command",
        lambda context, env, action, body: app_bundle.execute_app_bundle(
            {"schema": app_bundle.APP_BUNDLE_SCHEMA, "subcmd": action, "payload": body},
            etc_root=etc_root,
            var_root=var_root,
        ),
    )
    fake_service = SimpleNamespace(
        context=SimpleNamespace(agent_manager=SimpleNamespace(allowed_models={"aiops-api"}))
    )
    caller = SimpleNamespace(user_id="manager")
    row = {
        "environment": "env-a",
        "tenant_id": "TENANT-A",
        "entry": "consumer",
        "app_id": app_id,
        "workspace_id": "ws-a",
        "agent_name": "WF01",
    }
    with pytest.raises(SetupConflict, match=expected_code):
        remote_app_management.remote_change_version(
            fake_service, caller, row, route.revision, v_bad.version_no
        )

    # 防御性双保险：即使旧远端返回 callback_version 字段，控制面也会拒绝非 v6。
    monkeypatch.setattr(
        remote_app_management,
        "run_remote_app_command",
        lambda context, env, action, body: (
            {
                "ok": True,
                "route": {"app_id": app_id, "engine": "dify", "revision": route.revision, "state": "active"},
            }
            if action == "app-state"
            else {
                "ok": True,
                "revision": route.revision + 1,
                "state": "active",
                "version_no": v_bad.version_no,
                "callback_version": target_version,
            }
        ),
    )
    with pytest.raises(SetupConflict, match="ROUTE_ENGINE_RETIRED"):
        remote_app_management.remote_change_version(
            fake_service, caller, row, route.revision, v_bad.version_no
        )


def test_presentation_clarification_and_trial_messages_cover_all_languages_and_codes() -> None:
    for lang in SUPPORTED_LANGUAGES:
        msg = consumer_clarification_message("conversation", lang)
        assert isinstance(msg, str) and msg.strip()
        for code in TRIAL_MESSAGES:
            rendered = trial_message(code, lang)
            assert isinstance(rendered, str) and rendered.strip()
    assert "升级" in trial_message("CONSUMER_VERSION_UPGRADE_REQUIRED", "zh")
    assert "v6" in trial_message("CONSUMER_VERSION_UPGRADE_REQUIRED", "en")
