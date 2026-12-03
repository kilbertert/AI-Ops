"""单控制面跨环境 Dify 工作区、远端受管发布与退役旧开通顶栏测试（ADR-0372 / ADR-0380）。"""

from __future__ import annotations

import ast
import importlib.util
import json
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from aiops_diagnostics.common.private_files import write_private_text
from aiops_diagnostics.dify import load_workflow_key
from aiops_diagnostics.dify.dify_workspaces import DifyWorkspaces
from aiops_diagnostics.dify.self_service_store import SelfServiceStore, SetupConflict
from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore
from aiops_diagnostics.gateway import gateway_schema
from aiops_diagnostics.onboarding import app_bundle, remote_app_management, self_service_identity
from aiops_diagnostics.onboarding import registry as env_registry
from aiops_diagnostics.onboarding.managed_apps import SelfService, draft_fingerprint
from aiops_diagnostics.publication.agent_lifecycle import AgentConfig, AgentStore

ROOT = Path(__file__).resolve().parents[2]
AGENT_PATH = ROOT / "src/aiops_diagnostics/onboarding/host_release_agent.py"


def _load_host_agent():
    spec = importlib.util.spec_from_file_location("host_release_agent_test_mod", AGENT_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _exec_bundle(seeded: dict, subcmd: str, payload: dict) -> dict:
    return app_bundle.execute_app_bundle(
        {"schema": app_bundle.APP_BUNDLE_SCHEMA, "subcmd": subcmd, "payload": payload},
        etc_root=seeded["etc_root"],
        var_root=seeded["var_root"],
    )


def _seed_remote_host_dirs(tmp_path: Path, env: str = "jiejia", *, agent_manifest=False):
    etc_root = tmp_path / "etc"
    var_root = tmp_path / "var"
    runtime_dir = etc_root / f"aiops-access-{env}" / "runtime"
    gw_dir = var_root / f"aiops-access-{env}" / "gateway"
    runtime_dir.mkdir(parents=True)
    gw_dir.mkdir(parents=True)
    db_path = gw_dir / "gateway.db"
    gateway_schema.ensure(db_path)

    op_app_id = "71a466cc-7298-58ef-bad2-7f6031239e8e"
    con_app_id = "47e64e25-1588-5f4f-b350-97e37963fcc1"
    ws_id = "c8c0a12f-7e0c-4564-8f40-cb1bc212bca0"
    tenant_id = "1990990768688599040"
    kb_id = "fe180a36e97b11f1a026f1f706dc4043"

    manifest_template = {
        "schema": "operator-exec-config/1",
        "history_policy": "none",
        "name": "operator",
        "model": {
            "provider_key": "deepseek",
            "adapter_key": "openai",
            "model_key": "deepseek-v4-1-flash-261017",
            "endpoint": "https://api.example/v1",
        },
        "model_options": {"temperature": 0.1, "max_tokens": 4096},
        "system_messages": ["旧管家提示词"],
        "tools": [],
    }
    deployed_template = manifest_template.copy()
    if agent_manifest:
        from aiops_diagnostics.operator import operator_tools

        tool = operator_tools.tools()[0]
        declared = dict(name=tool.name, description=tool.description, input_schema=tool.input_schema())
        manifest_template["tools"] = [declared]
        deployed_template["tools"] = [{**declared, "editor_label": "仅模板展示"}]
    write_private_text(
        runtime_dir / "operator-manifest.json", json.dumps(deployed_template, ensure_ascii=False)
    )
    key_path = write_private_text(tmp_path / "legacy-dify-keys" / "consumer.key", "fixture-existing-key")

    store = SelfServiceStore(db_path)
    store.register(
        app_id=op_app_id,
        tenant_id=tenant_id,
        workspace_id=ws_id,
        agent_name=f"operator-{env}",
        profile_id=f"operator-{env}",
        actor="wizard-worker",
        entry="operator",
        environment=env,
    )
    store.register(
        app_id=con_app_id,
        tenant_id=tenant_id,
        workspace_id=ws_id,
        agent_name=f"consumer-{con_app_id}",
        profile_id="",
        actor="wizard-worker",
        entry="consumer",
        environment=env,
        targets={"knowledge_base_ids": [kb_id], "live_order_status": True, "live_billing_record": True},
    )

    agents = AgentStore(db_path)
    op_agt = agents.create(
        tenant_id,
        f"operator-{env}",
        "",
        AgentConfig(
            agent_type="operations",
            prompt="旧管家提示词",
            knowledge_base_ids=(),
            model="deepseek-v4-1-flash-261017",
            output_contract="diagnosis-v1",
        ),
        "wizard-worker",
    )
    op_v1 = agents.publish(
        op_agt.agent_id,
        tenant_id,
        1,
        {
            "app_id": op_app_id,
            "workspace_id": ws_id,
            "workflow_id": "",
            "node_manifest": json.dumps(
                manifest_template
                | (
                    {"schema": "operator-agent/1", "history_policy": "gateway-conversation/1"}
                    if agent_manifest
                    else {}
                )
            ),
        },
        "wizard-worker",
    )
    routes = ChatRouteBindingStore(db_path)
    routes.publish(
        environment=env,
        tenant_id=tenant_id,
        entry="operator",
        scenario="operator_order_diagnosis",
        engine="node",
        agent_id=op_agt.agent_id,
        agent_version_no=op_v1.version_no,
        app_id=op_app_id,
        node_config_file=f"/etc/aiops-access-{env}/runtime/agent-runs.json",
        expected_revision=0,
        updated_by="wizard-worker",
    )

    con_agt = agents.create(
        tenant_id,
        f"consumer-{con_app_id}",
        "",
        AgentConfig(
            agent_type="customer",
            prompt="",
            knowledge_base_ids=(kb_id,),
            model="deepseek-v4-1-flash-261017",
            output_contract="blocks-v1",
        ),
        "wizard-worker",
    )
    con_v1 = agents.publish(
        con_agt.agent_id,
        tenant_id,
        1,
        {"app_id": con_app_id, "workspace_id": ws_id, "workflow_id": "wf-v1", "consumer_service": {}},
        "wizard-worker",
    )
    routes.publish(
        environment=env,
        tenant_id=tenant_id,
        entry="consumer",
        scenario="consumer_service",
        engine="dify",
        agent_id=con_agt.agent_id,
        agent_version_no=con_v1.version_no,
        app_id=con_app_id,
        workflow_id="wf-v1",
        workflow_key_ref=str(key_path),
        expected_revision=0,
        updated_by="wizard-worker",
    )

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO consumer_knowledge_grants "
            "(tenant_id, environment, knowledge_base_id, granted_by, granted_at, revoked_at) "
            "VALUES (?, ?, ?, 'wizard-worker', 1.0, NULL)",
            (tenant_id, env, kb_id),
        )

    return {
        "etc_root": etc_root,
        "var_root": var_root,
        "db_path": db_path,
        "env": env,
        "tenant_id": tenant_id,
        "workspace_id": ws_id,
        "op_app_id": op_app_id,
        "con_app_id": con_app_id,
        "kb_id": kb_id,
    }


def test_app_bundle_lifecycle_commands(tmp_path: Path) -> None:
    """容器内 app_bundle 5 条标准 Store 子命令：读态、乐观锁发布、历史版本、撤回/恢复与知识授权。"""
    seeded = _seed_remote_host_dirs(tmp_path)

    st = _exec_bundle(
        seeded,
        "app-state",
        {
            "environment": seeded["env"],
            "tenant_id": seeded["tenant_id"],
            "app_id": seeded["op_app_id"],
            "entry": "operator",
        },
    )
    assert st["ok"] is True
    assert st["route"]["agent_version_no"] == 1
    assert st["route"]["revision"] == 1
    assert st["granted_knowledge_base_ids"] == [seeded["kb_id"]]

    # 乐观锁冲突拒绝
    conflict = _exec_bundle(
        seeded,
        "app-publish",
        {
            "environment": seeded["env"],
            "tenant_id": seeded["tenant_id"],
            "app_id": seeded["op_app_id"],
            "workspace_id": seeded["workspace_id"],
            "entry": "operator",
            "agent_name": "operator-jiejia",
            "expected_revision": 99,
            "actor": "admin-1",
            "snapshot": {"node_manifest": json.dumps({"system_messages": ["新提示词"], "tools": []})},
        },
    )
    assert conflict["ok"] is False
    assert conflict["conflict"] == "SETUP_ROUTE_CHANGED"

    # 正常发布 V2
    pub = _exec_bundle(
        seeded,
        "app-publish",
        {
            "environment": seeded["env"],
            "tenant_id": seeded["tenant_id"],
            "app_id": seeded["op_app_id"],
            "workspace_id": seeded["workspace_id"],
            "entry": "operator",
            "agent_name": "operator-jiejia",
            "expected_revision": 1,
            "actor": "admin-1",
            "snapshot": {
                "node_manifest": json.dumps({"system_messages": ["定制后的捷佳管家提示词"], "tools": []})
            },
        },
    )
    assert pub["ok"] is True
    assert pub["version_no"] == 2
    assert pub["revision"] == 2

    vers = _exec_bundle(
        seeded,
        "app-versions",
        {
            "environment": seeded["env"],
            "tenant_id": seeded["tenant_id"],
            "app_id": seeded["op_app_id"],
            "entry": "operator",
        },
    )
    assert vers["versions"] == [2, 1]

    # 撤回 + 恢复 V1
    retracted = _exec_bundle(
        seeded,
        "app-change-version",
        {
            "environment": seeded["env"],
            "tenant_id": seeded["tenant_id"],
            "app_id": seeded["op_app_id"],
            "workspace_id": seeded["workspace_id"],
            "entry": "operator",
            "expected_revision": 2,
            "version_no": None,
            "actor": "admin-1",
        },
    )
    assert retracted["ok"] is True
    assert retracted["state"] == "retracted"
    assert retracted["revision"] == 3

    restored = _exec_bundle(
        seeded,
        "app-change-version",
        {
            "environment": seeded["env"],
            "tenant_id": seeded["tenant_id"],
            "app_id": seeded["op_app_id"],
            "workspace_id": seeded["workspace_id"],
            "entry": "operator",
            "expected_revision": 3,
            "version_no": 1,
            "actor": "admin-1",
        },
    )
    assert restored["ok"] is True
    assert restored["state"] == "active"
    assert restored["version_no"] == 1
    assert restored["revision"] == 4

    # 知识库授权撤销与恢复
    revoked = _exec_bundle(
        seeded,
        "app-knowledge-grant",
        {
            "environment": seeded["env"],
            "tenant_id": seeded["tenant_id"],
            "knowledge_base_id": seeded["kb_id"],
            "allowed": False,
            "actor": "admin-1",
        },
    )
    assert revoked == {"ok": True, "id": seeded["kb_id"], "allowed": False}
    st_after = _exec_bundle(
        seeded,
        "app-state",
        {
            "environment": seeded["env"],
            "tenant_id": seeded["tenant_id"],
            "app_id": seeded["con_app_id"],
            "entry": "consumer",
        },
    )
    assert st_after["granted_knowledge_base_ids"] == []


def test_host_release_agent_has_no_sqlite_writes_or_app_commands() -> None:
    """host_release_agent.py 严禁 cmd_app_* 与 SQLite 写操作，仅允许只读 ?mode=ro 排空查询。"""
    source = AGENT_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)

    assert "cmd_app_" not in source
    assert "_open_gateway_db" not in source
    assert "_drop_to_owner" not in source
    assert ".commit(" not in source
    for forbidden_fn in ("setuid", "setgid", "seteuid", "setegid"):
        assert forbidden_fn not in source

    write_sql_re = re.compile(
        r"\b(INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|BEGIN\s+IMMEDIATE|"
        r"REPLACE\s+INTO|CREATE\s+TABLE|DROP\s+TABLE|ALTER\s+TABLE)\b",
        re.IGNORECASE,
    )
    assert not write_sql_re.search(source)

    # 校验全部 sqlite3.connect 调用仅位于 _count_in_flight_jobs，且强制 uri=True + ?mode=ro
    connect_call_funcs: list[str] = []
    for func in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        for node in ast.walk(func):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "sqlite3"
                and node.func.attr == "connect"
            ):
                connect_call_funcs.append(func.name)
                uri_kw = next((kw for kw in node.keywords if kw.arg == "uri"), None)
                assert uri_kw is not None
                assert isinstance(uri_kw.value, ast.Constant) and uri_kw.value.value is True
    assert connect_call_funcs == ["_count_in_flight_jobs"]

    count_fn = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_count_in_flight_jobs"
    )
    count_src = ast.get_source_segment(source, count_fn) or ""
    assert "?mode=ro" in count_src

    agent = _load_host_agent()
    assert set(agent._COMMANDS) == {
        "probe",
        "pull-verify",
        "sync-nginx",
        "switch",
        "rollback",
        "cold-install",
        "sync-node-toolpack",
    }


def test_cross_env_workspace_and_remote_publish_isolation(tmp_path: Path, monkeypatch) -> None:
    """仅控制面显式 managers 可跨环境进入 jiejia 工作区并发布；普通租户账号严格拒绝。"""
    seeded = _seed_remote_host_dirs(tmp_path)

    ctrl_db = tmp_path / "ctrl" / "gateway.db"
    ctrl_db.parent.mkdir(parents=True)
    gateway_schema.ensure(ctrl_db)

    reg_file = tmp_path / "ctrl" / "registry.json"
    env_registry.apply(
        reg_file,
        [
            {
                "id": "41",
                "name": "41生产环境",
                "enabled": True,
                "gateway_url": "https://api.mall.qushiyun.com",
                "cpms_base_url": "https://api.mall.qushiyun.com/charging-pile",
                "company_gateway_url": "https://api.mall.qushiyun.com",
                "config_ref": "/etc/aiops-41/production.env",
                "tenants": [{"id": "t-41", "name": "Ulink", "enabled": True}],
            },
            {
                "id": "jiejia",
                "name": "捷佳四轮国内充电",
                "enabled": True,
                "gateway_url": "https://api.juxichongdian.cn",
                "cpms_base_url": "https://api.juxichongdian.cn/charging-pile",
                "company_gateway_url": "https://api.juxichongdian.cn",
                "config_ref": "/var/lib/aiops-41/onboarding-assets/jiejia.env",
                "tenants": [{"id": seeded["tenant_id"], "name": "捷佳", "enabled": True}],
            },
        ],
        expected_revision=0,
        actor="test-init",
        managers=[{"environment": "41", "tenant_id": "-1", "user_id": "mgr-1", "environments": ["*"]}],
    )

    spaces = DifyWorkspaces(ctrl_db)
    spaces.claim(seeded["tenant_id"], "jiejia", owner="test", lease_seconds=60)
    spaces.mark_created(seeded["tenant_id"], "jiejia", seeded["workspace_id"])

    ctrl_store = SelfServiceStore(ctrl_db)
    ctrl_store.register(
        app_id=seeded["op_app_id"],
        tenant_id=seeded["tenant_id"],
        workspace_id=seeded["workspace_id"],
        agent_name="operator-jiejia",
        profile_id="operator-jiejia",
        actor="wizard-worker",
        entry="operator",
        environment="jiejia",
    )

    audit_calls: list[dict] = []
    settings = SimpleNamespace(
        database_file=ctrl_db,
        environment="41",
        execution_environment="41",
        environment_registry_file="",
        environment_management_registry_file=str(reg_file),
        dify_console_base_url="http://dify.local",
        dify_console_api_key="test-key",
        chat_dify_key_dir=str(tmp_path / "ctrl-keys"),
        operator_profiles_file="",
        environment_manifest_file="",
    )

    def fake_runner(env: str, subcmd: str, payload: dict):
        assert env == "jiejia"
        return _exec_bundle(seeded, subcmd, payload)

    context = SimpleNamespace(
        agent_manager=SimpleNamespace(allowed_models={"deepseek-v4-1-flash-261017"}),
        settings=settings,
        remote_app_runner=fake_runner,
        store=SimpleNamespace(record_publish_audit=lambda **kw: audit_calls.append(kw)),
    )
    svc = SelfService(context)

    # 跨环境严格隔离：41 账号（即使为全局 manager）严禁跨环境操作 jiejia 工作区或应用（ADR-0373）
    normal_caller = self_service_identity.ManagerIdentity("user-2", "t-41", False, "tok", environment="41")
    mgr_41 = self_service_identity.ManagerIdentity(
        "mgr-1", "-1", True, "tok", environment="41", username="system"
    )
    for cross_caller in (normal_caller, mgr_41):
        with pytest.raises(self_service_identity.SetupRefused, match="SETUP_ENVIRONMENT_MISMATCH"):
            svc.workspace(cross_caller, seeded["workspace_id"])
        with pytest.raises(self_service_identity.SetupRefused, match="SETUP_ENVIRONMENT_MISMATCH"):
            svc.authorize_app(cross_caller, seeded["op_app_id"])

    # 同环境 jiejia 其他租户严禁操作捷佳应用
    other_jiejia_tenant = self_service_identity.ManagerIdentity(
        "user-other", "other-tenant", False, "tok", environment="jiejia"
    )
    with pytest.raises(self_service_identity.SetupRefused, match="SETUP_PLATFORM_PERMISSION_REQUIRED"):
        svc.authorize_app(other_jiejia_tenant, seeded["op_app_id"])

    # 同环境 jiejia system（查看全部本环境租户）与 jiejia 租户账号均可进入本工作区并读写/发布
    monkeypatch.setattr(
        self_service_identity,
        "tenants",
        lambda _ctx, _caller: [{"id": seeded["tenant_id"], "name": "捷佳"}],
    )
    jiejia_system = self_service_identity.ManagerIdentity(
        "1454348737375174658", "-1", True, "tok", environment="jiejia", username="system"
    )
    jiejia_tenant = self_service_identity.ManagerIdentity(
        "1990990769149558786", seeded["tenant_id"], False, "tok", environment="jiejia", username="jiejia"
    )
    assert svc.workspace_scope(jiejia_system, seeded["workspace_id"]) == (seeded["tenant_id"], "jiejia")
    assert svc.workspace(jiejia_system, seeded["workspace_id"]) == seeded["tenant_id"]
    assert svc.workspace_scope(jiejia_tenant, seeded["workspace_id"]) == (seeded["tenant_id"], "jiejia")

    st = svc.status(jiejia_system, seeded["op_app_id"])
    assert st["managed"] is True
    assert st["remote_managed"] is True
    assert st["environment"] == "jiejia"
    assert st["environment_name"] == "捷佳四轮国内充电"
    assert st["tenant_name"] == "捷佳"
    assert st["version_no"] == 1
    assert st["route_revision"] == 1
    assert st["published_prompt"] == "旧管家提示词"

    # 租户账号同样可查看自身应用实时状态
    st_tenant = svc.status(jiejia_tenant, seeded["op_app_id"])
    assert st_tenant["version_no"] == 1
    assert st_tenant["published_prompt"] == "旧管家提示词"

    # 模拟 Dify 草稿更新后由 jiejia system 发布到 jiejia 客户机
    new_mc = {"pre_prompt": "捷佳定制管家 SOP v2", "agent_mode": {"tools": []}}
    svc.console = SimpleNamespace(
        _call=lambda ws, path, **_kw: {"model_config": new_mc} if path.endswith(seeded["op_app_id"]) else {}
    )
    monkeypatch.setattr(
        remote_app_management.node_publication,
        "DifyDslClient",
        lambda _: SimpleNamespace(
            export_dsl=lambda: json.dumps({"app": {"mode": "agent-chat"}}),
            tool_provider_ids=lambda: {"cpms-node": "cpms"},
        ),
    )

    pub = svc.publish(
        jiejia_system, seeded["op_app_id"], revision=1, expected_draft=draft_fingerprint(new_mc)
    )
    assert pub["version_no"] == 2
    assert pub["revision"] == 2
    assert len(audit_calls) == 1
    assert audit_calls[0]["action"] == "published"

    # 发布后立即回读，确认客户机 gateway.db 已热更新至 V2
    st2 = svc.status(jiejia_tenant, seeded["op_app_id"])
    assert st2["version_no"] == 2
    assert st2["route_revision"] == 2
    state = _exec_bundle(
        seeded,
        "app-state",
        {
            "environment": "jiejia",
            "tenant_id": seeded["tenant_id"],
            "app_id": seeded["op_app_id"],
            "entry": "operator",
        },
    )
    spec = state["snapshot"]["agent_spec"]
    assert spec["system_prompt"].startswith(new_mc["pre_prompt"]) and spec["allowed_tools"] == []
    assert state["route"]["engine"] == "node"
    assert st2["published_prompt"] == "捷佳定制管家 SOP v2"
    assert svc.versions(jiejia_system, seeded["op_app_id"]) == [2, 1]

    current = _activate_native_fixture(seeded, seeded["op_app_id"], "operator")
    native = svc.publish(
        jiejia_system,
        seeded["op_app_id"],
        revision=current.revision,
        expected_draft=draft_fingerprint(new_mc),
    )
    assert (native["engine"], native["revision"], native["version_no"]) == ("native", current.revision + 1, 3)

    # 乐观锁过期 revision 拒绝
    with pytest.raises(SetupConflict, match="SETUP_ROUTE_CHANGED"):
        svc.publish(jiejia_system, seeded["op_app_id"], revision=1, expected_draft=draft_fingerprint(new_mc))


def _activate_native_fixture(d, app, entry):
    routes = ChatRouteBindingStore(d["db_path"])
    scenario = "consumer_service" if entry == "consumer" else "operator_order_diagnosis"
    r = routes.get(d["env"], d["tenant_id"], entry, scenario)
    assert r.app_id == app
    return routes.publish(
        **{
            k: getattr(r, k)
            for k in (
                "environment",
                "tenant_id",
                "entry",
                "scenario",
                "app_id",
                "agent_id",
                "agent_version_no",
            )
        },
        workflow_id=r.workflow_id,
        engine="native",
        expected_revision=r.revision,
    )


def test_explicit_remote_rollback_rejects_unchanged_native_engine_before_write():
    from aiops_diagnostics.onboarding import remote_app_management

    seen = []

    def run(env, cmd, payload):
        seen.append(cmd)
        assert cmd == "app-state"
        return {"ok": True, "route": {"app_id": "op", "revision": 2, "engine": "native"}}

    service = SimpleNamespace(context=SimpleNamespace(remote_app_runner=run))
    row = dict(environment="customer", tenant_id="t", entry="operator", app_id="op", workspace_id="ws")
    with pytest.raises(SetupConflict, match="NATIVE_REMOTE_UNSUPPORTED"):
        remote_app_management.remote_change_version(
            service, SimpleNamespace(user_id="actor"), row, 2, 1, engine="node"
        )
    assert seen == ["app-state"]


@pytest.mark.parametrize("capabilities", [{}, {"checks_native_consumer_publish": True}])
def test_remote_consumer_publish_old_wire_refuses_before_any_side_effect(capabilities):
    # 已发布的原版与 #1945 协议；均不能证明应用级知识授权的提交期检查。
    calls = []

    def state(_env, cmd, _payload):
        calls.append(cmd)
        assert cmd == "app-state"
        return {"ok": True, "route": {"revision": 1}, **capabilities}

    service = SimpleNamespace(context=SimpleNamespace(remote_app_runner=state))
    row = {
        "environment": "edge",
        "tenant_id": "tenant",
        "workspace_id": "ws",
        "entry": "consumer",
        "app_id": "app",
    }
    with pytest.raises(
        self_service_identity.SetupRefused, match="ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE"
    ):
        remote_app_management.remote_publish(service, SimpleNamespace(user_id="user"), row, 1)
    assert calls == ["app-state"]


def test_consumer_freeze_requires_edge_that_preserves_existing_key():
    row = dict(environment="edge", tenant_id="tenant", workspace_id="ws", entry="consumer", app_id="app")

    def old_edge(env, cmd, payload):
        assert cmd == "app-state"
        return {
            "ok": True,
            "route": dict(app_id="app", state="active", engine="dify", revision=1, workflow_id="published"),
            "native_consumer_publish_contract": 2,
        }

    service = SimpleNamespace(context=SimpleNamespace(remote_app_runner=old_edge))
    with pytest.raises(
        self_service_identity.SetupRefused, match="ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE"
    ):
        remote_app_management.remote_publish(service, None, row, 1, from_published=True)


@pytest.mark.parametrize("case", ["published", "native", "changed", "unapproved-model", "revoked"])
def test_remote_consumer_freezes_only_verified_published_workflow(tmp_path, monkeypatch, case):
    from consumer.test_consumer_agent_flow import candidate

    d = _seed_remote_host_dirs(tmp_path)
    row = SelfServiceStore(d["db_path"]).app(d["con_app_id"])
    edge = SelfServiceStore(d["db_path"])
    registered = {**json.loads(row["targets_json"]), "live_billing_record": False}
    edge.set_targets(d["con_app_id"], registered)
    target = {
        "environment": d["env"],
        "tenant_id": d["tenant_id"],
        "app_id": d["con_app_id"],
        "live_order_status": False,
        "live_billing_record": True,
        "knowledge_base_ids": [d["kb_id"]],
    }
    runtime_dir = d["etc_root"] / f"aiops-access-{d['env']}" / "runtime"
    (runtime_dir / "consumer-targets.json").write_text(
        json.dumps({"schema": "aiops-consumer-targets/1", "targets": [target]})
    )
    flow = json.loads(
        json.dumps(candidate()).replace("kb-own", d["kb_id"]).replace("__MODEL__", "fixture-model")
    )
    flow["environment_variables"].append({"name": "knowledge_answer_mode", "value": "documents"})
    for flag in flow["environment_variables"]:
        if flag["name"] in {"cpms_status_enabled", "cpms_billing_enabled"}:
            flag["value"] = "true"
    dsl = json.dumps({"workflow": flow})
    published = dsl.replace(d["kb_id"], "different-kb") if case == "changed" else dsl
    ids = []

    def export(*, workflow_id=None):
        ids.append(workflow_id)
        return published if workflow_id else dsl

    monkeypatch.setattr(remote_app_management, "DifyDslClient", lambda _: SimpleNamespace(export_dsl=export))

    def send(_env, cmd, payload):
        if case == "revoked" and cmd == "app-publish":
            from aiops_diagnostics.consumer.knowledge_access import KnowledgeGrants

            assert KnowledgeGrants(d["db_path"]).revoke(d["tenant_id"], d["env"], d["kb_id"])
        return _exec_bundle(d, cmd, payload)

    service = SimpleNamespace(
        context=SimpleNamespace(
            agent_manager=SimpleNamespace(
                allowed_models=set() if case == "unapproved-model" else {"fixture-model"}
            ),
            runtime=SimpleNamespace(
                kb_search_client=SimpleNamespace(
                    for_tenant=lambda _: SimpleNamespace(
                        list_knowledge_bases=lambda: [{"knowledge_base_id": d["kb_id"]}]
                    )
                )
            ),
            remote_app_runner=send,
            store=SimpleNamespace(record_publish_audit=lambda **_: None),
        ),
        settings=SimpleNamespace(
            dify_console_base_url="http://dify.local", dify_console_api_key="test", chat_dify_key_dir=""
        ),
        console=SimpleNamespace(_call=lambda *a, **kw: {"workflow": {"id": "wf-published"}}),
    )
    args = service, SimpleNamespace(user_id="operator"), row, 1
    if case == "changed":
        with pytest.raises(SetupConflict, match="SETUP_DRAFT_CHANGED"):
            remote_app_management.remote_publish(*args)
    elif case == "revoked":
        with pytest.raises(self_service_identity.SetupRefused, match="CONSUMER_FLOW_INVALID"):
            remote_app_management.remote_publish(*args)
    else:
        for revision in (1, 2):
            if case == "native" and revision == 2:
                revision = _activate_native_fixture(d, row["app_id"], "consumer").revision
            outcome = remote_app_management.remote_publish(*args[:3], revision)
            if case == "native" and revision == 3:
                assert (outcome["engine"], outcome["revision"], outcome["version_no"]) == (
                    "native",
                    4,
                    3,
                )
            flags = json.loads(edge.app(d["con_app_id"])["targets_json"])
            assert flags == registered
    assert ids == [None, "wf-published"] * (1 if case in {"changed", "revoked"} else 2)
    state = _exec_bundle(
        d,
        "app-state",
        dict(environment=d["env"], tenant_id=d["tenant_id"], app_id=d["con_app_id"], entry="consumer"),
    )
    if case in {"changed", "revoked"}:
        assert state["route"]["revision"] == 1
        assert "agent_spec" not in state["snapshot"]
    else:
        assert state["route"]["engine"] == ("native" if case == "native" else "dify")
        assert (
            state["route"]["revision"] == (4 if case == "native" else 3)
            and state["route"]["workflow_id"] == "wf-published"
        )
        if case == "unapproved-model":
            assert "agent_spec" not in state["snapshot"]
            return
        spec = state["snapshot"]["agent_spec"]
        assert spec["entry"] == "consumer" and spec["knowledge_base_ids"] == [d["kb_id"]]
        assert spec["live_billing_record"] is False and "billing" not in spec["allowed_tools"]
        assert spec["live_order_status"] is False and "status" not in spec["allowed_tools"]
        assert (
            spec["system_prompt"]
            == flow["graph"]["nodes"][1]["data"]["agent_parameters"]["instruction"]["value"]
        )


@pytest.mark.parametrize(
    ("fields", "valid"),
    [
        ({"draft": "a" * 64}, True),
        ({"from_published": True}, True),
        ({}, False),
        ({"draft": None}, False),
        ({"draft": "bad"}, False),
        ({"from_published": True, "draft": "a" * 64}, False),
        ({"from_published": "true"}, False),
        ({"from_published": 1}, False),
    ],
)
def test_publish_request_requires_exactly_one_source(fields, valid):
    from pydantic import ValidationError

    from aiops_diagnostics.gateway.routers.dify_management import PublishRequest

    data = dict(app_id="47e64e25-1588-5f4f-b350-97e37963fcc1", revision=1, **fields)
    if valid:
        assert PublishRequest(**data).from_published == fields.get("from_published", False)
    else:
        with pytest.raises(ValidationError):
            PublishRequest(**data)


@pytest.mark.parametrize(
    ("entry", "native", "key_error"),
    [
        ("consumer", False, None),
        ("consumer", True, None),
        ("operator", False, None),
        ("operator", True, None),
        ("consumer", False, "missing"),
        ("consumer", False, "malformed"),
        ("consumer", False, "empty"),
    ],
)
def test_freeze_from_published_never_uses_workspace_draft(tmp_path, monkeypatch, entry, native, key_error):
    from contextlib import nullcontext

    from consumer.test_consumer_agent_flow import candidate

    from aiops_diagnostics.publication.agent_spec import AgentSpec

    d = _seed_remote_host_dirs(tmp_path, agent_manifest=True)
    app_id = d["op_app_id" if entry == "operator" else "con_app_id"]
    row = SelfServiceStore(d["db_path"]).app(app_id)
    if native:
        _activate_native_fixture(d, app_id, entry)
    before = _exec_bundle(d, "app-state", row)
    reads, commands, audits = [], [], []

    def export(*, workflow_id):
        assert entry == "consumer" and workflow_id == before["route"]["workflow_id"] == "wf-v1"
        reads.append(workflow_id)
        flow = json.loads(json.dumps(candidate()).replace("kb-own", d["kb_id"]).replace("__MODEL__", "test"))
        flow["environment_variables"].append({"name": "knowledge_answer_mode", "value": "documents"})
        return json.dumps({"workflow": flow})

    def no_workspace(*a, **kw):
        pytest.fail("冻结正式内容不允许读取或发布工作区草稿")

    def send(env, cmd, payload):
        commands.append(cmd)
        return _exec_bundle(d, cmd, payload)

    monkeypatch.setattr(remote_app_management, "DifyDslClient", lambda _: SimpleNamespace(export_dsl=export))
    monkeypatch.setattr(remote_app_management.node_publication, "DifyDslClient", no_workspace)
    monkeypatch.setattr(
        remote_app_management, "_list_remote_kb_rows", lambda *args: [{"knowledge_base_id": d["kb_id"]}]
    )
    service = SimpleNamespace(
        lock=nullcontext(),
        authorize_app=lambda *a: row,
        is_remote_app=lambda _: True,
        settings=SimpleNamespace(
            dify_console_base_url="https://localhost:9443",
            dify_console_api_key="test",
            chat_dify_key_dir="unneeded",
        ),
        console=SimpleNamespace(_call=no_workspace),
        context=SimpleNamespace(
            remote_app_runner=send,
            store=SimpleNamespace(record_publish_audit=lambda **kw: audits.append(kw)),
            agent_manager=SimpleNamespace(allowed_models=set()),
        ),
    )
    manager = SimpleNamespace(user_id="admin")
    # 显式冻结缺少规范时不能像常规草稿发布那样退化为仅旧格式。
    with pytest.raises(SetupConflict, match="AGENT_SPEC_INVALID"):
        SelfService.publish(service, manager, app_id, before["route"]["revision"], from_published=True)
    assert _exec_bundle(d, "app-state", row) == before and commands == ["app-state"] and not audits
    assert reads == (["wf-v1"] if entry == "consumer" else [])
    commands.clear()
    reads.clear()
    service.context.agent_manager.allowed_models = {"test", "deepseek-v4-1-flash-261017"}
    if key_error:
        key_path = Path(before["route"]["workflow_key_ref"])
        if key_error == "missing":
            key_path.unlink()
        elif key_error == "empty":
            default_key = d["var_root"] / f"aiops-access-{d['env']}" / "keys" / f"{app_id}.key"
            default_key.parent.mkdir(parents=True, exist_ok=True)
            default_key.write_text("default-fallback-key\n", encoding="utf-8")
            default_key.chmod(0o600)
            with SelfServiceStore(d["db_path"]).connection(write=True) as conn:
                conn.execute("UPDATE chat_route_bindings SET workflow_key_ref='' WHERE app_id=?", (app_id,))
            before = _exec_bundle(d, "app-state", row)
        else:
            key_path.write_text("bad key")
        with pytest.raises(self_service_identity.SetupRefused, match="SETUP_EXECUTOR_UNAVAILABLE"):
            SelfService.publish(service, manager, app_id, before["route"]["revision"], from_published=True)
        assert commands == ["app-state", "app-publish"] and not audits
        assert _exec_bundle(d, "app-state", row) == before
        assert _exec_bundle(d, "app-versions", row)["versions"] == [1]
        return
    result = SelfService.publish(service, manager, app_id, before["route"]["revision"], from_published=True)
    after = _exec_bundle(d, "app-state", row)
    spec = AgentSpec.from_dict(after["snapshot"]["agent_spec"])
    assert reads == (["wf-v1"] if entry == "consumer" else [])
    assert commands == (
        ["app-state", "app-publish-native", "app-state"] if native else ["app-state", "app-publish"]
    )
    assert after["route"]["engine"] == before["route"]["engine"]
    if entry == "operator":
        assert after["snapshot"]["node_manifest"] == before["snapshot"]["node_manifest"]
        assert spec.system_prompt == "旧管家提示词"
    else:
        assert after["snapshot"]["workflow_id"] == "wf-v1" and spec.knowledge_base_ids == (d["kb_id"],)
        if not native:
            assert after["route"]["workflow_key_ref"] == before["route"]["workflow_key_ref"]
            assert load_workflow_key(after["route"]["workflow_key_ref"]) == "fixture-existing-key"
    assert re.fullmatch("[a-f0-9]{64}", result["spec_fingerprint"])
    assert result["spec_fingerprint"] == spec.fingerprint()
    assert result["version_no"] == after["route"]["agent_version_no"] == audits[0]["version_no"] == 2


@pytest.mark.parametrize(
    ("entry", "bad", "code"),
    [
        ("operator", "draft", "SETUP_DRAFT_CHANGED"),
        ("operator", "wrong-app", "SETUP_ROUTE_CHANGED"),
        ("consumer", "retracted", "SETUP_ROUTE_CHANGED"),
        ("consumer", "workflow", "SETUP_VERSION_MISMATCH"),
        ("operator", "manifest", "SETUP_VERSION_MISMATCH"),
        ("operator", "template", "SETUP_EXECUTOR_INCOMPATIBLE"),
        ("operator", "model", "AGENT_SPEC_INVALID"),
    ],
)
def test_freeze_invalid_source_does_not_publish(tmp_path, entry, bad, code):
    d = _seed_remote_host_dirs(tmp_path, agent_manifest=True)
    row = SelfServiceStore(d["db_path"]).app(d["op_app_id" if entry == "operator" else "con_app_id"])
    state = _exec_bundle(d, "app-state", row)
    if bad == "wrong-app":
        state["route"]["app_id"] = "other"
    elif bad == "retracted":
        state["route"]["state"] = "retracted"
    elif bad == "workflow":
        state["route"]["workflow_id"] = "  "
    elif bad == "manifest":
        state["snapshot"] = None
    elif bad == "template":
        state["operator_manifest_template"]["model_options"]["max_tokens"] = 7

    def send(env, cmd, payload):
        assert cmd == "app-state"
        return state

    svc = SimpleNamespace(
        context=SimpleNamespace(
            remote_app_runner=send,
            agent_manager=SimpleNamespace(
                allowed_models=[] if bad == "model" else ["deepseek-v4-1-flash-261017"]
            ),
        )
    )
    with pytest.raises(
        self_service_identity.SetupRefused if bad == "template" else SetupConflict, match=code
    ):
        remote_app_management.remote_publish(
            svc, None, row, 1, "a" * 64 if bad == "draft" else None, from_published=True
        )


def test_freeze_is_remote_only():
    from contextlib import nullcontext

    svc = SimpleNamespace(lock=nullcontext(), authorize_app=lambda *a: {}, is_remote_app=lambda _: False)
    with pytest.raises(SetupConflict, match="NATIVE_REMOTE_UNSUPPORTED"):
        SelfService.publish(svc, None, "local", 1, from_published=True)


def test_legacy_tenant_setup_retired_and_multi_env_login_selector_restored() -> None:
    """确认旧「复制并开通客户 AI 服务」已彻底退役，且登录页恢复多环境选择与 ?environment= 预选。"""
    p04 = (ROOT / "deploy/dify-36/web-patches/1.17.1/04-self-service.patch").read_text(encoding="utf-8")
    p06 = (ROOT / "deploy/dify-36/web-patches/1.17.1/06-workflow-and-home-entry.patch").read_text(
        encoding="utf-8"
    )
    mgmt = (ROOT / "deploy/dify-36/web-patches/1.17.1/aiops-management.tsx").read_text(encoding="utf-8")
    bridge = (ROOT / "services/dify-console-bridge/dify_console_bridge/self_service_bridge.py").read_text(
        encoding="utf-8"
    )
    login_html = (ROOT / "ops/dify-login-proxy/dify-login-page.html").read_text(encoding="utf-8")

    assert "TenantSetup" not in p04
    assert "TenantSetup" not in p06
    assert "复制并开通客户 AI 服务" not in mgmt
    assert "TenantSetup" not in mgmt
    assert '"catalogue"' not in bridge
    assert '"/operations"' not in bridge
    assert "data.environments.length <= 1" not in login_html
    assert 'get("environment")' in login_html
    assert 'searchParams.get("redirect")' in login_html


def test_customer_system_scoped_readonly_directory_and_write_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """客户环境 system 登录时只读可见本环境及本环境租户，严禁修改控制面目录或草稿（ADR-0373）。"""
    from aiops_diagnostics.onboarding import management

    ctrl_db = tmp_path / "ctrl" / "gateway.db"
    ctrl_db.parent.mkdir(parents=True)
    gateway_schema.ensure(ctrl_db)
    reg_file = tmp_path / "ctrl" / "registry.json"
    env_registry.apply(
        reg_file,
        [
            {
                "id": "41",
                "name": "41生产环境",
                "enabled": True,
                "gateway_url": "https://api.mall.qushiyun.com",
                "cpms_base_url": "https://api.mall.qushiyun.com/charging-pile",
                "company_gateway_url": "https://api.mall.qushiyun.com",
                "config_ref": "/etc/aiops-41/production.env",
                "tenants": [{"id": "t-41", "name": "Ulink", "enabled": True}],
            },
            {
                "id": "jiejia",
                "name": "捷佳四轮国内充电",
                "enabled": True,
                "gateway_url": "https://api.juxichongdian.cn",
                "cpms_base_url": "https://api.juxichongdian.cn/charging-pile",
                "company_gateway_url": "https://api.juxichongdian.cn",
                "config_ref": "/var/lib/aiops-41/onboarding-assets/jiejia.env",
                "tenants": [{"id": "1990990768688599040", "name": "捷佳", "enabled": True}],
            },
        ],
        expected_revision=0,
        actor="test-init",
        managers=[{"environment": "41", "tenant_id": "-1", "user_id": "mgr-41", "environments": ["*"]}],
    )
    settings = SimpleNamespace(
        database_file=ctrl_db,
        chat_route_bindings_file="",
        environment="41",
        execution_environment="41",
        environment_registry_file="",
        environment_management_registry_file=str(reg_file),
        environment_onboarding_file="",
    )
    ctx = SimpleNamespace(settings=settings)

    # jiejia system 只读查看目录与总览：仅返回 jiejia 且 can_create=False
    jiejia_sys = self_service_identity.ManagerIdentity(
        "1454348737375174658", "-1", True, "tok", environment="jiejia", username="system"
    )
    monkeypatch.setattr(management.auth, "identity", lambda *_a, **_kw: jiejia_sys)
    cat = management.drafts(ctx, "sess")
    assert cat["session_environment"] == "jiejia"
    assert cat["can_create"] is False
    assert [e["id"] for e in cat["effective"]] == ["jiejia"]
    assert cat["overview"]["session_environment"] == "jiejia"
    assert [e["id"] for e in cat["overview"]["environments"]] == ["jiejia"]

    ov = management.overview(ctx, "sess")
    assert ov["session_environment"] == "jiejia"
    assert [e["id"] for e in ov["environments"]] == ["jiejia"]

    # jiejia system 尝试写草稿或变更目录：严格拒绝
    with pytest.raises(self_service_identity.SetupRefused, match="ENVIRONMENT_MANAGEMENT_FORBIDDEN"):
        management.drafts(ctx, "sess", {"draft": {}, "revision": 0, "registry_revision": 1})
    with pytest.raises(self_service_identity.SetupRefused, match="ENVIRONMENT_MANAGEMENT_FORBIDDEN"):
        management.change(
            ctx,
            "sess",
            management.EnvironmentChange(environment="jiejia", revision=1, name="x", enabled=True),
        )

    # 非 system 平台账号或普通租户在客户环境尝试读目录：严格拒绝
    for forbidden_caller in (
        self_service_identity.ManagerIdentity(
            "999", "-1", True, "tok", environment="jiejia", username="test"
        ),
        self_service_identity.ManagerIdentity(
            "888", "1990990768688599040", False, "tok", environment="jiejia", username="jiejia"
        ),
    ):
        monkeypatch.setattr(management.auth, "identity", lambda *_a, _c=forbidden_caller, **_kw: _c)
        with pytest.raises(self_service_identity.SetupRefused, match="ENVIRONMENT_MANAGEMENT_FORBIDDEN"):
            management.drafts(ctx, "sess")


def test_knowledge_hop_and_sync_resolve_customer_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """/v1/internal/knowledge/hop 与 /sync 必须按 workspace 解析客户环境，不硬编码控制面环境。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from aiops_diagnostics.gateway.routers import knowledge as kb_router
    from aiops_diagnostics.knowledge import ragflow_console

    ctrl_db = tmp_path / "ctrl.db"
    gateway_schema.ensure(ctrl_db)
    spaces = DifyWorkspaces(ctrl_db)
    ws_id = "c8c0a12f-7e0c-4564-8f40-cb1bc212bca0"
    tid = "1990990768688599040"
    spaces.claim(tid, "jiejia", owner="test", lease_seconds=60)
    spaces.mark_created(tid, "jiejia", ws_id)

    recorded_envs: list[str] = []
    synced_envs: list[str] = []

    monkeypatch.setattr(
        ragflow_console,
        "open_console",
        lambda **kw: (
            recorded_envs.append(kw["environment"]),
            ("https://kb.example/datasets", SimpleNamespace(ragflow_email="a@b.c", cookies={"sid": "v"})),
        )[1],
    )
    monkeypatch.setattr(ragflow_console, "record", lambda *_a, **_kw: None)

    class _FakeKbClient:
        base_url = "http://127.0.0.1:9999"
        service_token = "tok"
        timeout = 5.0

        def for_tenant(self, _t: str):
            return self

        def list_knowledge_bases(self):
            return []

    import aiops_diagnostics.knowledge.knowledge_retrieval as kr

    class _CapturingKbClient:
        def __init__(self, _base, *, tenant_id, environment, service_token="", timeout=15.0):
            synced_envs.append(f"{environment}:{tenant_id}")

        def list_knowledge_bases(self):
            return []

    monkeypatch.setattr(kr, "KbServiceClient", _CapturingKbClient)
    monkeypatch.setattr(kb_router, "ensure_knowledge_connection", lambda *_a, **_kw: "ext-api-1")
    monkeypatch.setattr(
        kb_router,
        "sync_knowledge_datasets",
        lambda **_kw: {"applied": [], "retired": [], "orphans": []},
    )

    store = SimpleNamespace(
        consume_hop_ticket=lambda _t, environment="": {
            "tenant_id": tid,
            "workspace_id": ws_id,
            "environment": environment,
        }
    )
    settings = SimpleNamespace(
        environment="41",
        environment_management_registry_file=str(tmp_path / "reg.json"),
        ragflow_console_base_url="http://127.0.0.1:9380",
        ragflow_console_public_url="https://kb.example",
        ragflow_console_cookie_domain="",
        ragflow_credential_key="k" * 32,
        ragflow_console_public_pem=str(tmp_path / "pub.pem"),
        dify_console_base_url="http://127.0.0.1:5001",
        dify_console_api_key="console-key",
        dify_external_knowledge_api_id="ext-1",
        dify_knowledge_api_key="",
    )
    ctx = SimpleNamespace(
        settings=settings,
        store=store,
        dify_workspaces=spaces,
        runtime=SimpleNamespace(
            dify_workspaces=spaces,
            kb_search_client=_FakeKbClient(),
            knowledge_dataset_sync_guard=None,
        ),
    )
    deps = SimpleNamespace(
        authenticated_agent_caller=lambda: None,
        dify_workspace_credential=lambda: None,
    )
    app = FastAPI()
    kb_router.register(app, ctx, deps, None)
    client = TestClient(app)

    hop_resp = client.get("/v1/internal/knowledge/hop?ticket=abc", follow_redirects=False)
    assert hop_resp.status_code == 303
    assert recorded_envs == ["jiejia"]

    sync_resp = client.post(f"/v1/internal/knowledge/sync?workspace={ws_id}")
    assert sync_resp.status_code == 200
    assert synced_envs == [f"jiejia:{tid}"]


def test_node_all_targets_ignores_remote_environment_operator_apps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """控制面启动加载本机节点目标时，必须忽略远端客户环境的 operator_apps 行。"""
    from aiops_diagnostics.dify.self_service_store import SelfServiceStore
    from aiops_diagnostics.execution import node_publication, operator_profiles

    db_file = tmp_path / "control.db"
    store = SelfServiceStore(db_file)
    store.register(
        app_id="137cc417-f068-43c2-9d4a-43ebd254ea01",
        tenant_id="1942105476598861824",
        workspace_id="c3f871e1-ffd0-4a10-a84a-b8696f7acd25",
        agent_name="ops-methodology-700",
        profile_id="operator-41",
        actor="test",
        entry="operator",
        environment="41",
    )
    store.register(
        app_id="71a466cc-7298-58ef-bad2-7f6031239e8e",
        tenant_id="1990990768688599040",
        workspace_id="c8c0a12f-7e0c-4564-8f40-cb1bc212bca0",
        agent_name="operator-jiejia",
        profile_id="operator-jiejia",
        actor="test",
        entry="operator",
        environment="jiejia",
    )

    monkeypatch.setattr(
        operator_profiles,
        "profiles",
        lambda _s: {
            "operator-41": {
                "target": {
                    "environment": "41",
                    "entry": "operator",
                    "config_file": str(tmp_path / "node.json"),
                    "manifest_file": str(tmp_path / "manifest.json"),
                }
            }
        },
    )
    monkeypatch.setattr(node_publication, "validate_target", lambda _row: None)

    settings = SimpleNamespace(
        database_file=db_file,
        chat_node_targets_file="",
        operator_profiles_file=str(tmp_path / "profiles.json"),
        execution_environment="41",
    )
    loaded = node_publication.all_targets(settings)
    assert [t.app_id for t in loaded] == ["137cc417-f068-43c2-9d4a-43ebd254ea01"]


def test_run_remote_app_command_passes_bundle_over_docker_exec_stdin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SSH 远端经 docker exec -i 在容器内执行 environment-app-bundle，JSON 通过 stdin 透传（ADR-0380）。"""
    import shlex
    import subprocess

    captured: dict[str, object] = {}

    monkeypatch.setattr(
        remote_app_management.host_enrollment,
        "load_enrolled_host_connection",
        lambda reg_path, env: {"environment": env, "address": "127.0.0.1"},
    )

    def _fake_ssh(conn_info, remote_args, *, stdin_text=None, timeout=30.0):
        captured["remote_args"] = remote_args
        captured["stdin_text"] = stdin_text or ""
        return subprocess.CompletedProcess(args=["ssh"], returncode=0, stdout='{"ok": true}\n', stderr="")

    monkeypatch.setattr(remote_app_management.host_enrollment, "run_pinned_ssh", _fake_ssh)
    ctx = SimpleNamespace(
        settings=SimpleNamespace(environment_management_registry_file="/tmp/reg.json", environment="41")
    )
    payload = {"environment": "jiejia", "prompt": "含 空格 与 '引号'"}
    out = remote_app_management.run_remote_app_command(ctx, "jiejia", "app-state", payload)
    assert out == {"ok": True}
    args = captured["remote_args"]
    assert isinstance(args, list) and len(args) == 1
    parsed = shlex.split(args[0])
    assert parsed == [
        "docker",
        "exec",
        "-i",
        "aiops-access-jiejia",
        "/opt/aiops/venv/bin/aiops-admin",
        "environment-app-bundle",
    ]
    assert json.loads(str(captured["stdin_text"])) == {
        "schema": app_bundle.APP_BUNDLE_SCHEMA,
        "subcmd": "app-state",
        "payload": payload,
    }


def test_remote_publish_checks_environment_before_writing(monkeypatch):
    from aiops_diagnostics.execution import execution_manifest
    from aiops_diagnostics.operator import operator_tools

    all_defs = [
        dict(name=t.name, description=t.description, input_schema=t.input_schema())
        for t in operator_tools.tools()
    ]
    missing = {"cpms_order_settlement", "cpms_order_settlement_check"}
    old = [item for item in all_defs if item["name"] not in missing]
    assert len(old) == 11
    template = {
        "schema": execution_manifest.AGENT_SCHEMA,
        "history_policy": execution_manifest.AGENT_HISTORY,
        "name": "test",
        "model": dict(
            model_key="test", provider_key="test", adapter_key="test", endpoint="https://localhost:9101"
        ),
        "model_options": {},
        "system_messages": ["old"],
        "tools": old,
    }
    selected = [old[0]["name"]]
    state = {
        "ok": True,
        "operator_manifest_template": template,
        "node_capabilities": {"tools_sha256": "stale"},
        "snapshot": {"node_manifest": json.dumps({"tools": [old[0]], "system_messages": ["old"]})},
        "route": {"revision": 1},
    }
    writes = []

    def run(_ctx, _env, cmd, payload):
        if cmd == "app-state":
            return state
        assert cmd == "app-publish"
        writes.append(payload["snapshot"])
        return {"ok": True, "version_no": 2, "revision": 2}

    monkeypatch.setattr(remote_app_management, "run_remote_app_command", run)
    svc = SimpleNamespace(
        context=SimpleNamespace(
            agent_manager=SimpleNamespace(allowed_models={"test"}),
            store=SimpleNamespace(record_publish_audit=lambda **_: None),
        )
    )
    args = (
        svc,
        SimpleNamespace(user_id="sys"),
        dict(environment="old", tenant_id="t", app_id="a"),
        1,
        "new SOP",
    )
    with pytest.raises(
        self_service_identity.SetupRefused, match="OPERATOR_TOOL_NOT_SUPPORTED_BY_ENVIRONMENT"
    ):
        remote_app_management.remote_publish_operator_studio(*args, ["cpms_order_settlement"])
    assert (
        remote_app_management.remote_publish_operator_studio(*args, selected)["published_tools"] == selected
    )
    template["tools"] = all_defs
    with pytest.raises(self_service_identity.SetupRefused, match="SETUP_EXECUTOR_INCOMPATIBLE"):
        remote_app_management.remote_publish_operator_studio(*args, selected)
    assert len(writes) == 1
    assert "agent_spec" not in writes[0]
    assert [t["name"] for t in json.loads(writes[0]["node_manifest"])["tools"]] == selected
