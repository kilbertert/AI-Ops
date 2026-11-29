"""ADR-0378 协议下限与历史回调退役契约测试。

覆盖：
1. ``MIN_SERVICEABLE_CALLBACK_VERSION == 6`` 跨模块一致；
2. ``chat_execution`` 解析与校验仅接受 ``callback_version == 6``；
3. ``managed_apps.versions()`` 保持历史 v1–5 版本只读可查，而 ``change_version()``、
   ``remote_change_version()`` / ``host_release_agent.cmd_app_change_version()`` 与
   ``route_advancement.advance_route_binding()`` 恢复 ``callback_version < 6`` 时均
   明确拒绝返回 ``409 CONSUMER_VERSION_UPGRADE_REQUIRED``；
4. 多语言提示文案 ``consumer_clarification_message`` / ``trial_message`` 完整迁移至
   ``consumer/presentation.py`` 且 ``GatewayRuntime`` 不再暴露 ``classify_consumer``。
"""

from __future__ import annotations

import json
import sqlite3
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
from aiops_diagnostics.onboarding import host_release_agent, remote_app_management
from aiops_diagnostics.onboarding.managed_apps import SetupConflict
from aiops_diagnostics.publication.agent_lifecycle import AgentConfig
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
    with pytest.raises(chat_execution.ChatBindingError, match="callback"):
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
    binding = chat_execution._parse_binding(row)
    assert binding.callback_version == 6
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


@pytest.mark.parametrize("legacy_version", [1, 2, 3, 4, 5])
def test_managed_apps_and_route_advancement_keep_versions_readable_but_reject_restoring_legacy(
    tmp_path: Path, monkeypatch, legacy_version: int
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
        v_legacy = context.agent_manager.store.publish(
            agent.agent_id,
            "TENANT-A",
            agent.revision,
            {
                "app_id": app_id,
                "workspace_id": "workspace-a",
                "workflow_id": "wf-legacy",
                "consumer_service": {
                    "callback_version": legacy_version,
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
            engine="dify",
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
        # 历史版本目录保持只读可查（包含旧版 v1–5 快照）。
        listed = context.self_service.versions(caller, app_id)
        assert v_legacy.version_no in listed and v_current.version_no in listed

        # 尝试经由 managed_apps.change_version 恢复历史旧版必须显式冲突拒绝（409）。
        with pytest.raises(SetupConflict, match="CONSUMER_VERSION_UPGRADE_REQUIRED"):
            context.self_service.change_version(caller, app_id, route.revision, v_legacy.version_no)

        # 经由 HTTP /v1/dify/management/version 必须返回 409 CONSUMER_VERSION_UPGRADE_REQUIRED。
        settings.operator_profiles_file = str(tmp_path / "profiles.json")
        settings.dify_publish_api_key = "pub-key"
        monkeypatch.setattr(auth, "identity", lambda *a: caller)
        resp = env["client"].post(
            "/v1/dify/management/version",
            headers={"Authorization": "Bearer pub-key", "X-AIOps-Console-Session": "sess"},
            json={"app_id": app_id, "revision": route.revision, "version_no": v_legacy.version_no},
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["error"]["code"] == "CONSUMER_VERSION_UPGRADE_REQUIRED"

        # 经由 route_advancement.advance_route_binding 直接切回旧版也必须返回 409。
        outcome = SyncOutcome(
            "TENANT-A",
            "consumer",
            app_id,
            "WF01",
            "synced",
            v_legacy.version_no,
            workflow_id="wf-legacy",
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
        assert excinfo.value.code == "CONSUMER_VERSION_UPGRADE_REQUIRED"
        # 线上活动路由未被篡改，仍指向 v6。
        after = routes.get("env-a", "TENANT-A", "consumer", chat_execution.SCENARIO_CONSUMER_SERVICE)
        assert after is not None and after.agent_version_no == v_current.version_no


def test_remote_host_release_agent_rejects_restoring_legacy_consumer_version(
    tmp_path: Path, monkeypatch
) -> None:
    app_id = "11111111-2222-3333-4444-555555555555"
    db_path = tmp_path / "gateway.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE chat_route_bindings ("
            "environment TEXT, tenant_id TEXT, entry TEXT, scenario TEXT, engine TEXT, "
            "agent_id TEXT, agent_version_no INTEGER, app_id TEXT, workflow_id TEXT, "
            "state TEXT, revision INTEGER, updated_by TEXT, updated_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE agent_versions ("
            "agent_id TEXT, tenant_id TEXT, version_no INTEGER, snapshot_json TEXT)"
        )
        conn.execute(
            "INSERT INTO chat_route_bindings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "env-a",
                "TENANT-A",
                "consumer",
                "consumer_service",
                "dify",
                "agt_12345678",
                2,
                app_id,
                "wf-v6",
                "active",
                3,
                "op",
                "2026-11-01",
            ),
        )
        conn.execute(
            "INSERT INTO agent_versions VALUES (?, ?, ?, ?)",
            (
                "agt_12345678",
                "TENANT-A",
                1,
                json.dumps(
                    {
                        "app_id": app_id,
                        "workspace_id": "ws-a",
                        "workflow_id": "wf-v5",
                        "consumer_service": {"callback_version": 5},
                    }
                ),
            ),
        )
        conn.execute(
            "INSERT INTO agent_versions VALUES (?, ?, ?, ?)",
            (
                "agt_12345678",
                "TENANT-A",
                2,
                json.dumps(
                    {
                        "app_id": app_id,
                        "workspace_id": "ws-a",
                        "workflow_id": "wf-v6",
                        "consumer_service": {"callback_version": 6},
                    }
                ),
            ),
        )

    def _open_test_db(env: str) -> sqlite3.Connection:
        del env
        c = sqlite3.connect(db_path)
        c.row_factory = sqlite3.Row
        return c

    monkeypatch.setattr(host_release_agent, "_open_gateway_db", _open_test_db)
    rejected = host_release_agent.cmd_app_change_version(
        {
            "environment": "env-a",
            "tenant_id": "TENANT-A",
            "entry": "consumer",
            "app_id": app_id,
            "workspace_id": "ws-a",
            "expected_revision": 3,
            "version_no": 1,
            "actor": "manager",
            "min_callback_version": 6,
        }
    )
    assert rejected == {"ok": False, "conflict": "CONSUMER_VERSION_UPGRADE_REQUIRED"}

    # remote_app_management.remote_change_version 将 conflict 转为 SetupConflict（409）。
    monkeypatch.setattr(
        remote_app_management,
        "run_remote_app_command",
        lambda context, env, action, payload: host_release_agent.cmd_app_change_version(payload),
    )
    fake_service = SimpleNamespace(context=SimpleNamespace())
    caller = SimpleNamespace(user_id="manager")
    row = {
        "environment": "env-a",
        "tenant_id": "TENANT-A",
        "entry": "consumer",
        "app_id": app_id,
        "workspace_id": "ws-a",
        "agent_name": "WF01",
    }
    with pytest.raises(SetupConflict, match="CONSUMER_VERSION_UPGRADE_REQUIRED"):
        remote_app_management.remote_change_version(fake_service, caller, row, 3, 1)


def test_presentation_clarification_and_trial_messages_cover_all_languages_and_codes() -> None:
    for lang in SUPPORTED_LANGUAGES:
        msg = consumer_clarification_message("conversation", lang)
        assert isinstance(msg, str) and msg.strip()
        for code in TRIAL_MESSAGES:
            rendered = trial_message(code, lang)
            assert isinstance(rendered, str) and rendered.strip()
    assert "升级" in trial_message("CONSUMER_VERSION_UPGRADE_REQUIRED", "zh")
    assert "v6" in trial_message("CONSUMER_VERSION_UPGRADE_REQUIRED", "en")
