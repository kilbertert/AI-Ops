"""原生管家工作台、双端目录、零 Dify 直连发版/回滚与远端原生发版回归测试（ADR-0377）。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from operations.test_operator_cpms import APP
from operations.test_operator_cpms import operator as operator  # noqa: F401

from aiops_diagnostics.dify import DifyAppBinding, SelfServiceStore, SetupConflict
from aiops_diagnostics.execution import chat_execution, node_publication
from aiops_diagnostics.onboarding import (
    app_bundle,
    operator_prep,
    remote_app_management,
    wizard_provision,
)
from aiops_diagnostics.onboarding import self_service_identity as auth
from aiops_diagnostics.onboarding.managed_apps import SelfService
from aiops_diagnostics.operator import operator_agent, operator_tools
from dify.test_remote_app_management import _seed_remote_host_dirs
from dify.test_self_service import managed as managed  # noqa: F401


def _forbid_dify(monkeypatch, service: SelfService) -> None:
    """将 Dify 控制台/DSL 客户端全部设为断言爆炸，证明原生工作台链路零 Dify 依赖。"""
    service.console = SimpleNamespace(
        _call=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("unexpected Dify console call"))
    )
    monkeypatch.setattr(
        node_publication,
        "DifyDslClient",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("unexpected Dify export_dsl call")),
    )


def test_studio_apps_lists_dual_entries_and_enforces_env_tenant_isolation(managed, monkeypatch):  # noqa: F811
    f, service, caller, _mc, _calls = managed
    _forbid_dify(monkeypatch, service)
    ctx = f["app"].state.gateway
    # 额外注册一个客户端客服应用（同租户）以及一个外环境应用（应隔离不可见）。
    consumer_app = "11111111-2222-4333-8444-555555555555"
    remote_app = "native-operator-jiejia-tenant-a"
    service.store.register(
        app_id=APP,
        tenant_id="TENANT-A",
        workspace_id="workspace-a",
        agent_name="operator-a",
        profile_id="default",
        actor="admin",
        entry="operator",
        environment=f["settings"].execution_environment,
    )
    service.store.register(
        app_id=consumer_app,
        tenant_id="TENANT-A",
        workspace_id="workspace-a",
        agent_name="consumer-a",
        profile_id="",
        actor="admin",
        entry="consumer",
        environment=f["settings"].execution_environment,
    )
    service.store.register(
        app_id=remote_app,
        tenant_id="TENANT-A",
        workspace_id="",
        agent_name="operator-jiejia",
        profile_id="operator-jiejia",
        actor="admin",
        entry="operator",
        environment="jiejia",
    )
    ctx.settings.dify_publish_api_key = "pub-key"
    headers = {"Authorization": "Bearer pub-key", "X-AIOps-Console-Session": "sess"}
    res = f["client"].post("/v1/dify/management/studio/apps", headers=headers, json={})
    assert res.status_code == 200, res.text
    apps = res.json()["apps"]
    assert {a["app_id"] for a in apps} == {APP, consumer_app}
    assert {a["entry"] for a in apps} == {"operator", "consumer"}
    assert all(a["environment"] == f["settings"].environment for a in apps)
    assert all(a["remote_managed"] is False for a in apps)

    # 跨环境查询立即拒绝
    cross_env = f["client"].post(
        "/v1/dify/management/studio/apps", headers=headers, json={"environment": "jiejia"}
    )
    assert cross_env.status_code == 403
    assert cross_env.json()["error"]["code"] == "SETUP_ENVIRONMENT_MISMATCH"

    # 普通租户账号不可查看其他租户
    tenant_caller = auth.ManagerIdentity("u-a", "TENANT-A", False, "tok", f["settings"].environment)
    monkeypatch.setattr(auth, "identity", lambda *_: tenant_caller)
    cross_tenant = f["client"].post(
        "/v1/dify/management/studio/apps", headers=headers, json={"tenant_id": "TENANT-B"}
    )
    assert cross_tenant.status_code == 403
    assert cross_tenant.json()["error"]["code"] == "SETUP_PLATFORM_PERMISSION_REQUIRED"


def test_operator_studio_reads_legacy_uuid_and_initializes_zero_dify_native_app(managed, monkeypatch):  # noqa: F811
    f, service, caller, _mc, _calls = managed
    _forbid_dify(monkeypatch, service)
    f["settings"].dify_publish_api_key = "pub-key"
    monkeypatch.setattr(
        f["app"].state.gateway,
        "self_service_operator_identity",
        lambda _s: (f["resolver"].current, "tok"),
    )
    headers = {"Authorization": "Bearer pub-key", "X-AIOps-Console-Session": "sess"}

    # 1. 存量 UUID 管家应用零迁移回读
    legacy = f["client"].post("/v1/dify/management/operator/studio", headers=headers, json={"app_id": APP})
    assert legacy.status_code == 200, legacy.text
    body = legacy.json()
    assert body["managed"] is True
    assert body["app_id"] == APP
    assert body["native_managed"] is False
    assert body["published"] is True
    assert body["version_no"] == f["route"].agent_version_no
    assert len(body["available_tools"]) == len(operator_tools.tools())
    assert body["default_sop"] == operator_agent.sop()
    fields = {
        "name",
        "title",
        "description",
        "category",
        "summary",
        "applies_to",
        "requires_tools",
        "inputs",
        "outputs",
        "output_shape",
        "limitations",
        "sop_guidance",
    }
    assert all(fields <= t.keys() for t in body["available_tools"])

    # 2. 新租户 TENANT-B 按 (environment, tenant_id) 零 Dify 初始化 native-operator-*
    init = f["client"].post(
        "/v1/dify/management/operator/studio",
        headers=headers,
        json={"environment": f["settings"].environment, "tenant_id": "TENANT-B"},
    )
    assert init.status_code == 200, init.text
    native = init.json()
    expected_id = operator_prep.native_operator_app_id(f["settings"].execution_environment, "TENANT-B")
    assert native["app_id"] == expected_id
    assert native["native_managed"] is True
    assert native["published"] is False
    assert native["version_no"] is None
    assert native["published_prompt"] == operator_agent.sop()
    assert native["published_tools"] == [t.name for t in operator_tools.tools()]


def test_native_operator_studio_publish_rollback_and_audit_zero_dify(managed, monkeypatch):  # noqa: F811
    f, service, caller, _mc, _calls = managed
    _forbid_dify(monkeypatch, service)
    f["settings"].dify_publish_api_key = "pub-key"
    headers = {"Authorization": "Bearer pub-key", "X-AIOps-Console-Session": "sess"}

    # 初始化 TENANT-B 零 Dify 原生管家
    init = f["client"].post(
        "/v1/dify/management/operator/studio",
        headers=headers,
        json={"environment": f["settings"].environment, "tenant_id": "TENANT-B"},
    )
    assert init.status_code == 200, init.text
    app_id = init.json()["app_id"]
    rev0 = init.json()["route_revision"]

    # 发布第一版（支持 >8000 且 <=16000 字符的长提示词，零 Dify export_dsl）
    long_prompt = "第一版原生管家提示词：" + ("电费与时序核验规范。" * 1000)
    assert 8000 < len(long_prompt) <= 16000
    pub1 = f["client"].post(
        "/v1/dify/management/operator/publish",
        headers=headers,
        json={
            "app_id": app_id,
            "revision": rev0,
            "prompt": long_prompt,
            "tools": ["cpms_order_detail", "cpms_order_billing"],
        },
    )
    assert pub1.status_code == 200, pub1.text
    b1 = pub1.json()
    assert b1["app_id"] == app_id
    assert b1["published"] is True
    assert b1["version_no"] == 1
    assert b1["route_revision"] == rev0 + 1
    assert b1["published_prompt"] == long_prompt
    assert b1["published_tools"] == ["cpms_order_detail", "cpms_order_billing"]

    # 审计账本允许 dify_account_id 为空并记录公司用户
    with sqlite3.connect(f["db"]) as db:
        audit = db.execute(
            "SELECT action, company_user_id, dify_account_id, version_no "
            "FROM publish_audit_ledger WHERE app_id=? ORDER BY id DESC LIMIT 1",
            (app_id,),
        ).fetchone()
    assert audit == ("published", caller.user_id, "", 1)

    # 乐观锁冲突：旧 revision 必须返回 409
    stale = f["client"].post(
        "/v1/dify/management/operator/publish",
        headers=headers,
        json={
            "app_id": app_id,
            "revision": rev0,
            "prompt": "stale",
            "tools": ["cpms_order_detail"],
        },
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "SETUP_ROUTE_CHANGED"

    # 校验超长提示词 (>16000) 与未声明工具名必须拒绝 (422)
    assert (
        f["client"]
        .post(
            "/v1/dify/management/operator/publish",
            headers=headers,
            json={"app_id": app_id, "revision": b1["route_revision"], "prompt": "x" * 16001, "tools": []},
        )
        .status_code
        == 422
    )
    assert (
        f["client"]
        .post(
            "/v1/dify/management/operator/publish",
            headers=headers,
            json={
                "app_id": app_id,
                "revision": b1["route_revision"],
                "prompt": "ok",
                "tools": ["refund_order"],
            },
        )
        .status_code
        == 422
    )

    # 发布第二版，验证 versions / 撤回 / 恢复 v1 全闭环
    pub2 = f["client"].post(
        "/v1/dify/management/operator/publish",
        headers=headers,
        json={
            "app_id": app_id,
            "revision": b1["route_revision"],
            "prompt": "第二版提示词",
            "tools": ["cpms_order_detail"],
        },
    )
    assert pub2.status_code == 200, pub2.text
    b2 = pub2.json()
    assert b2["version_no"] == 2

    vers = f["client"].post("/v1/dify/management/versions", headers=headers, json={"app_id": app_id})
    assert vers.status_code == 200 and vers.json()["versions"] == [2, 1]

    retract = f["client"].post(
        "/v1/dify/management/version",
        headers=headers,
        json={"app_id": app_id, "revision": b2["route_revision"]},
    )
    assert retract.status_code == 200 and retract.json()["state"] == "retracted"

    restore = f["client"].post(
        "/v1/dify/management/version",
        headers=headers,
        json={"app_id": app_id, "revision": retract.json()["revision"], "version_no": 1},
    )
    assert restore.status_code == 200 and restore.json()["version_no"] == 1
    assert restore.json()["state"] == "active"

    # 运行日志端点也接受 native-operator-* app_id
    tenant_b_caller = auth.ManagerIdentity("u-b", "TENANT-B", False, "tok", f["settings"].environment)
    monkeypatch.setattr(auth, "identity", lambda *_: tenant_b_caller)
    from operations.test_operator_cpms import scope

    monkeypatch.setattr(
        f["app"].state.gateway,
        "self_service_operator_identity",
        lambda _s: (scope(user="u-b", tenant="TENANT-B"), "tok"),
    )
    logs = f["client"].post(
        "/v1/dify/management/run-logs",
        headers=headers,
        json={"app_id": app_id, "page": 1, "limit": 20},
    )
    assert logs.status_code == 200 and logs.json()["items"] == []


def test_remote_native_operator_studio_publish_and_rollback_zero_dify(tmp_path: Path, monkeypatch):
    """远端独立客户节点经容器 app_bundle 支持零 Dify 原生管家发版、查版本与回滚（ADR-0377/0380）。"""
    seeded = _seed_remote_host_dirs(tmp_path, env="jiejia")

    # 补充权威工具声明到远端 operator-manifest.json 模板
    from aiops_diagnostics.execution import execution_manifest

    tpl_path = seeded["etc_root"] / "aiops-access-jiejia" / "runtime" / "operator-manifest.json"
    tpl = json.loads(tpl_path.read_text(encoding="utf-8"))
    tpl["schema"] = execution_manifest.AGENT_SCHEMA
    tpl["history_policy"] = execution_manifest.AGENT_HISTORY
    tpl["name"] = "operator-jiejia"
    tpl["tools"] = [
        {
            "name": name,
            "description": "d",
            "input_schema": operator_tools.tool(name).input_schema(),
        }
        for name in chat_execution.OPERATOR_TOOL_NAMES
    ]
    tpl_path.write_text(json.dumps(tpl, ensure_ascii=False), encoding="utf-8")

    # 在控制面本地库登记远端 native-operator-* 应用
    ctrl_db = tmp_path / "control" / "gateway.db"
    ctrl_db.parent.mkdir(parents=True)
    store = SelfServiceStore(ctrl_db)
    native_id = operator_prep.native_operator_app_id("jiejia", seeded["tenant_id"])
    store.register(
        app_id=native_id,
        tenant_id=seeded["tenant_id"],
        workspace_id="",
        agent_name="operator-" + native_id,
        profile_id="operator-jiejia",
        actor="system",
        entry="operator",
        environment="jiejia",
    )

    audits: list[dict] = []

    def _runner(_env: str, subcmd: str, payload: dict) -> dict:
        return app_bundle.execute_app_bundle(
            {"schema": app_bundle.APP_BUNDLE_SCHEMA, "subcmd": subcmd, "payload": payload},
            etc_root=seeded["etc_root"],
            var_root=seeded["var_root"],
        )

    settings = SimpleNamespace(
        database_file=ctrl_db,
        environment="41",
        execution_environment="41",
        dify_console_base_url="",
        dify_console_api_key="",
        environment_management_registry_file="",
        environment_registry_file="",
    )
    context = SimpleNamespace(
        settings=settings,
        remote_app_runner=_runner,
        store=SimpleNamespace(record_publish_audit=lambda **kw: audits.append(kw)),
    )
    service = SelfService(context)
    _forbid_dify(monkeypatch, service)
    caller = auth.ManagerIdentity("sys-1", "-1", True, "tok", environment="jiejia", username="system")
    monkeypatch.setattr(auth, "tenants", lambda *_: [{"id": seeded["tenant_id"], "name": "捷佳"}])

    # 读取远端当前路由 revision=1（存量 UUID 路由在位），直接以 native-operator-* 发版切入
    pub = service.publish_operator_studio(
        caller,
        native_id,
        revision=1,
        prompt="远端零 Dify 原生管家 SOP",
        tools=["cpms_order_detail", "cpms_order_settlement"],
    )
    assert pub["app_id"] == native_id
    assert pub["published"] is True
    assert pub["route_revision"] == 2
    assert pub["published_tools"] == ["cpms_order_detail", "cpms_order_settlement"]
    assert audits and audits[-1]["dify_account_id"] == ""

    # 乐观锁冲突检测
    with pytest.raises(SetupConflict, match="SETUP_ROUTE_CHANGED"):
        service.publish_operator_studio(
            caller, native_id, revision=1, prompt="stale", tools=["cpms_order_detail"]
        )

    view = service.operator_studio(caller, app_id=native_id)
    assert view["default_sop"] == operator_agent.sop()
    assert view["published_prompt"] == "远端零 Dify 原生管家 SOP"

    # 远端版本查询与回读
    versions = service.versions(caller, native_id)
    assert versions == [pub["version_no"]]
    summary = remote_app_management.remote_app_summary(service, service.store.app(native_id))
    assert (
        summary["app_id"] == native_id and summary["published"] is True and summary["native_managed"] is True
    )


def test_operator_prep_and_wizard_prepare_native_operator_zero_dify(tmp_path: Path):
    """operator_prep 与 wizard_provision 均支持零 Dify 幂等初始化新租户管家默认配置。"""
    db_path = tmp_path / "gateway.db"
    first = wizard_provision.prepare_native_operator_defaults(
        db_path,
        environment="41",
        tenant_id="T-NEW-1",
        profile_id="operator-41",
        actor="wizard-worker",
    )
    assert first["created"] is True
    assert first["native_managed"] is True
    assert first["app_id"] == "native-operator-41-t-new-1"
    assert first["prompt"] == operator_agent.sop()
    assert first["tools"] == [t.name for t in operator_tools.tools()]

    second = operator_prep.prepare_native_operator(
        db_path,
        environment="41",
        tenant_id="T-NEW-1",
        profile_id="operator-41",
        actor="wizard-worker",
    )
    assert second["created"] is False
    assert second["app_id"] == first["app_id"]
    assert SelfServiceStore(db_path).app(first["app_id"]) is not None
    # 确保 DifyAppBinding 兼容 native-operator-*
    binding = DifyAppBinding("T-NEW-1", "operator", first["app_id"], first["agent_name"])
    assert binding.app_id == first["app_id"]


def test_operator_studio_seeds_only_environment_tools(managed, monkeypatch):  # noqa: F811
    _f, service, caller, *_ = managed
    names = list(operator_tools.names())
    state = service.status(caller, APP) | {
        "published_prompt": "",
        "version_no": None,
        "template_tools": names[:11],
        "node_capabilities": {"tools_sha256": "stale"},
    }
    monkeypatch.setattr(service, "status", lambda *_: state)
    view = service.operator_studio(caller, app_id=APP)
    assert view["environment_supported_tools"] == view["published_tools"] == names[:11]
    assert view["environment_tool_sync_required"]
    for item in view["available_tools"]:
        assert item["supported_by_environment"] == (item["name"] in names[:11])
        assert bool(item["unavailable_reason"]) != item["supported_by_environment"]
    state["template_tools"] = names
    assert service.operator_studio(caller, app_id=APP)["environment_tool_sync_required"]
    state["node_capabilities"] = None
    assert not service.operator_studio(caller, app_id=APP)["environment_tool_sync_required"]
    state["template_tools"] = []
    empty_view = service.operator_studio(caller, app_id=APP)
    assert empty_view["environment_supported_tools"] == []
    assert empty_view["published_tools"] == []
    assert empty_view["environment_tool_sync_required"]
    assert all(not item["supported_by_environment"] for item in empty_view["available_tools"])
