"""客户端原生客服工作台、3 新管理端点、远端发布/回滚、同源桥与全栈零 Dify 集成测试（ADR-0378）。"""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from operations.test_operator_cpms import APP
from operations.test_operator_cpms import operator as operator  # noqa: F401

from aiops_diagnostics.common.model_request import ToolChatResponse
from aiops_diagnostics.consumer import agent_contract, consumer_documents
from aiops_diagnostics.consumer.knowledge_access import KnowledgeGrants
from aiops_diagnostics.execution import chat_execution
from aiops_diagnostics.execution.chat_route_bindings import (
    ENGINE_DIFY,
    ENGINE_NATIVE,
    ChatRouteBindingStore,
)
from aiops_diagnostics.gateway import gateway_schema
from aiops_diagnostics.gateway.gateway_api import create_gateway_app
from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings
from aiops_diagnostics.gateway.gateway_runtime import GatewayRuntime
from aiops_diagnostics.gateway.gateway_store import GatewayStore
from aiops_diagnostics.identity.capability import CAPABILITY_ASSERTED
from aiops_diagnostics.identity.scope_context import (
    SCOPE_TYPE_ALL,
    DataScope,
    ScopeContext,
    SubjectRecord,
)
from aiops_diagnostics.onboarding import consumer_prep, remote_app_management
from aiops_diagnostics.onboarding import self_service_identity as auth
from aiops_diagnostics.publication.agent_lifecycle import AgentConfig, AgentStore
from dify.test_remote_app_management import _load_host_agent
from dify.test_self_service import managed as managed  # noqa: F401


def _forbid_dify(service) -> None:
    service.console = SimpleNamespace(
        _call=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("unexpected Dify console call"))
    )


def _wire_kb_stub(runtime, libraries=None):
    rows = list(
        libraries
        if libraries is not None
        else [
            {"knowledge_base_id": "kb-pub", "name": "对客FAQ"},
            {"knowledge_base_id": "kb-internal", "name": "内部SOP"},
        ]
    )

    class _Kb:
        def for_tenant(self, _tenant):
            return self

        def list_knowledge_bases(self):
            return list(rows)

        def search(self, _kbs, _q, _top_k):
            return {"chunks": []}

    runtime.kb_search_client = _Kb()
    return runtime.kb_search_client


def test_consumer_studio_init_publish_rollback_and_studio_apps_engine(managed, monkeypatch) -> None:  # noqa: F811
    f, service, _caller, _mc, _calls = managed
    _forbid_dify(service)
    ctx = f["app"].state.gateway
    ctx.settings.dify_publish_api_key = "pub-key"
    ctx.settings.dify_console_base_url = ""
    ctx.settings.dify_console_api_key = ""
    ctx.settings.dify_chat_base_url = ""
    _wire_kb_stub(ctx.runtime)
    KnowledgeGrants(ctx.settings.database_file).grant(
        "TENANT-A", ctx.settings.execution_environment, "kb-pub", "admin"
    )
    headers = {"Authorization": "Bearer pub-key", "X-AIOps-Console-Session": "sess"}

    # 1. 零 Dify 初始化 native-consumer-<env>-<tenant>
    res = f["client"].post(
        "/v1/dify/management/consumer/studio",
        headers=headers,
        json={"environment": ctx.settings.environment, "tenant_id": "TENANT-A"},
    )
    assert res.status_code == 200, res.text
    studio = res.json()
    expected_app_id = consumer_prep.native_consumer_app_id(ctx.settings.execution_environment, "TENANT-A")
    assert studio["managed"] is True
    assert studio["app_id"] == expected_app_id
    assert studio["native_managed"] is True
    assert studio["engine"] == "native"
    assert studio["published"] is False
    assert studio["route_revision"] == 0
    assert studio["instruction"] == agent_contract.INSTRUCTION
    assert studio["maximum_iterations"] == 6
    assert {kb["id"]: kb["allowed"] for kb in studio["available_knowledge_bases"]} == {
        "kb-pub": True,
        "kb-internal": False,
    }

    # 2. 选用未授权给对客的知识库 -> 403 CONSUMER_KNOWLEDGE_NOT_ALLOWED
    bad_kb = f["client"].post(
        "/v1/dify/management/consumer/publish",
        headers=headers,
        json={
            "app_id": expected_app_id,
            "revision": 0,
            "instruction": "你是测试充电客服",
            "opening_statement": "您好",
            "suggested_questions": ["如何充电"],
            "maximum_iterations": 5,
            "knowledge_base_ids": ["kb-internal"],
            "live_order_status": True,
            "live_billing_record": False,
        },
    )
    assert bad_kb.status_code == 403
    assert bad_kb.json()["error"]["code"] == "CONSUMER_KNOWLEDGE_NOT_ALLOWED"

    # 3. 跨租户不存在知识库 -> 403 CONSUMER_KNOWLEDGE_INVALID
    cross_kb = f["client"].post(
        "/v1/dify/management/consumer/publish",
        headers=headers,
        json={
            "app_id": expected_app_id,
            "revision": 0,
            "instruction": "你是测试充电客服",
            "maximum_iterations": 5,
            "knowledge_base_ids": ["kb-other-tenant"],
            "live_order_status": True,
            "live_billing_record": True,
        },
    )
    assert cross_kb.status_code == 403
    assert cross_kb.json()["error"]["code"] == "CONSUMER_KNOWLEDGE_INVALID"

    # 4. 正常零 Dify 直连发版 -> engine="native"
    pub = f["client"].post(
        "/v1/dify/management/consumer/publish",
        headers=headers,
        json={
            "app_id": expected_app_id,
            "revision": 0,
            "instruction": "你是正式原生充电客服 V1",
            "opening_statement": "欢迎咨询充电问题",
            "suggested_questions": ["如何开发票", "充电中断怎么办"],
            "maximum_iterations": 4,
            "knowledge_base_ids": ["kb-pub"],
            "live_order_status": True,
            "live_billing_record": True,
        },
    )
    assert pub.status_code == 200, pub.text
    pbody = pub.json()
    assert pbody["app_id"] == expected_app_id
    assert pbody["engine"] == "native"
    assert pbody["published"] is True
    assert pbody["version_no"] == 1
    assert pbody["route_revision"] == 1
    assert pbody["maximum_iterations"] == 4
    assert pbody["knowledge_base_ids"] == ["kb-pub"]

    # 乐观锁冲突检测
    stale = f["client"].post(
        "/v1/dify/management/consumer/publish",
        headers=headers,
        json={
            "app_id": expected_app_id,
            "revision": 0,
            "instruction": "过期的发布",
            "maximum_iterations": 4,
            "knowledge_base_ids": ["kb-pub"],
            "live_order_status": True,
            "live_billing_record": True,
        },
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "SETUP_ROUTE_CHANGED"

    # 5. studio-apps 目录必须包含 engine 字段（operator="node", consumer="native"）
    apps_resp = f["client"].post("/v1/dify/management/studio/apps", headers=headers, json={})
    assert apps_resp.status_code == 200, apps_resp.text
    by_id = {item["app_id"]: item for item in apps_resp.json()["apps"]}
    assert by_id[APP]["engine"] == "node"
    assert by_id[expected_app_id]["engine"] == "native"
    assert by_id[expected_app_id]["published"] is True

    # 6. 版本撤回与恢复均保持零 Dify 且返回 engine="native"
    retract = f["client"].post(
        "/v1/dify/management/version",
        headers=headers,
        json={"app_id": expected_app_id, "revision": 1, "version_no": None},
    )
    assert retract.status_code == 200 and retract.json()["state"] == "retracted"
    restore = f["client"].post(
        "/v1/dify/management/version",
        headers=headers,
        json={"app_id": expected_app_id, "revision": 2, "version_no": 1},
    )
    assert restore.status_code == 200
    assert restore.json()["state"] == "active"
    assert restore.json()["engine"] == "native"


def test_consumer_studio_uuid_upgrade_and_atomic_rollback_to_dify(
    managed, tmp_path: Path, monkeypatch
) -> None:  # noqa: F811
    """存量 UUID 客服应用：先由 Dify v1 升级至 Native v2，再经 /version 一键回滚切回 engine="dify"。"""
    f, service, _caller, _mc, _calls = managed
    _forbid_dify(service)
    ctx = f["app"].state.gateway
    ctx.settings.dify_publish_api_key = "pub-key"
    ctx.settings.dify_chat_base_url = "http://127.0.0.1:1"
    key_dir = tmp_path / "keys"
    key_dir.mkdir(mode=0o700)
    legacy_app = "33333333-4444-4555-8666-777777777777"
    wf_id = str(uuid.uuid4())
    key_file = key_dir / f"{legacy_app}.key"
    key_file.write_text("legacy-dify-key\n", encoding="utf-8")
    key_file.chmod(0o600)
    ctx.settings.chat_dify_key_dir = str(key_dir)
    _wire_kb_stub(ctx.runtime)
    KnowledgeGrants(ctx.settings.database_file).grant(
        "TENANT-A", ctx.settings.execution_environment, "kb-pub", "admin"
    )
    service.store.register(
        app_id=legacy_app,
        tenant_id="TENANT-A",
        workspace_id="workspace-a",
        agent_name=f"consumer-{legacy_app}",
        profile_id="",
        actor="admin",
        entry="consumer",
        environment=ctx.settings.execution_environment,
        targets={"knowledge_base_ids": ["kb-pub"], "live_order_status": True, "live_billing_record": False},
    )
    agent_store = ctx.agent_manager.store
    agt = agent_store.create(
        "TENANT-A",
        f"consumer-{legacy_app}",
        "legacy dify",
        AgentConfig(
            agent_type="customer",
            prompt="旧 Dify 指令",
            knowledge_base_ids=("kb-pub",),
            model="deepseek-v4-1-flash-261017",
            output_contract="blocks-v1",
        ),
        "admin",
    )
    v1_snap = {
        "app_id": legacy_app,
        "workspace_id": "workspace-a",
        "workflow_id": wf_id,
        "workflow": {
            "graph": {
                "nodes": [
                    {
                        "id": "answer",
                        "data": {
                            "type": "agent",
                            "agent_parameters": {
                                "instruction": {"type": "constant", "value": "旧 Dify 3节点指令"},
                                "maximum_iterations": {"type": "constant", "value": 7},
                            },
                        },
                    }
                ]
            },
            "features": {"opening_statement": "旧开场白", "suggested_questions": ["旧问题1"]},
        },
        "consumer_service": {
            "callback_version": 6,
            "photo_enabled": False,
            "content": {
                "schema": consumer_documents.SCHEMA,
                "tenant_id": "TENANT-A",
                "environment": ctx.settings.execution_environment,
                "state": "published",
                "mode": "documents",
            },
            "knowledge_base_ids": ["kb-pub"],
            "live_order_status": True,
            "live_billing_record": False,
        },
    }
    v1 = agent_store.publish(agt.agent_id, "TENANT-A", agt.revision, v1_snap, "admin")
    ChatRouteBindingStore(ctx.settings.database_file).publish(
        environment=ctx.settings.execution_environment,
        tenant_id="TENANT-A",
        entry="consumer",
        scenario=chat_execution.SCENARIO_CONSUMER_SERVICE,
        engine=ENGINE_DIFY,
        agent_id=agt.agent_id,
        agent_version_no=v1.version_no,
        app_id=legacy_app,
        workflow_id=wf_id,
        workflow_key_ref=str(key_file),
        expected_revision=0,
        updated_by="admin",
    )
    headers = {"Authorization": "Bearer pub-key", "X-AIOps-Console-Session": "sess"}

    # 回读存量 UUID 应用：正确识别 engine="dify" 与历史指令/迭代上限/开场白
    read = f["client"].post(
        "/v1/dify/management/consumer/studio", headers=headers, json={"app_id": legacy_app}
    )
    assert read.status_code == 200, read.text
    assert read.json()["engine"] == "dify"
    assert read.json()["instruction"] == "旧 Dify 3节点指令"
    assert read.json()["maximum_iterations"] == 7
    assert read.json()["opening_statement"] == "旧开场白"
    assert read.json()["suggested_questions"] == ["旧问题1"]

    # 发布为 Native v2
    pub = f["client"].post(
        "/v1/dify/management/consumer/publish",
        headers=headers,
        json={
            "app_id": legacy_app,
            "revision": 1,
            "instruction": "升级后的原生指令",
            "opening_statement": "新开场白",
            "suggested_questions": ["新问题1"],
            "maximum_iterations": 5,
            "knowledge_base_ids": ["kb-pub"],
            "live_order_status": True,
            "live_billing_record": True,
        },
    )
    assert pub.status_code == 200, pub.text
    assert pub.json()["engine"] == "native"
    assert pub.json()["version_no"] == 2
    assert service.route_for("TENANT-A", "consumer").engine == ENGINE_NATIVE

    # 历史版本列表中同时可见 [2, 1]
    vers = f["client"].post("/v1/dify/management/versions", headers=headers, json={"app_id": legacy_app})
    assert vers.status_code == 200 and vers.json()["versions"] == [2, 1]

    # 回滚到 v1 -> 路由原子切回 engine="dify" 并恢复 workflow_id
    rb = f["client"].post(
        "/v1/dify/management/version",
        headers=headers,
        json={"app_id": legacy_app, "revision": 2, "version_no": 1},
    )
    assert rb.status_code == 200, rb.text
    assert rb.json()["engine"] == "dify"
    route_after = service.route_for("TENANT-A", "consumer")
    assert route_after.engine == ENGINE_DIFY
    assert route_after.workflow_id == wf_id


def test_consumer_studio_preview_result_and_cancel_zero_dify(managed, monkeypatch) -> None:  # noqa: F811
    """原生客服草稿预览在零 dify_trial_api_key 模式下仅凭 publish_key 跑通 preview/result/cancel。"""
    f, service, _caller, _mc, _calls = managed
    _forbid_dify(service)
    ctx = f["app"].state.gateway
    ctx.settings.dify_publish_api_key = "pub-key"
    ctx.settings.dify_trial_api_key = ""
    ctx.settings.dify_console_base_url = ""
    ctx.settings.dify_console_api_key = ""
    ctx.settings.dify_chat_base_url = ""
    _wire_kb_stub(ctx.runtime)
    KnowledgeGrants(ctx.settings.database_file).grant(
        "TENANT-A", ctx.settings.execution_environment, "kb-pub", "admin"
    )
    monkeypatch.setattr(
        "aiops_diagnostics.gateway.gateway_api.authenticated_operator_console",
        lambda _ctx, _sess: (f["resolver"].current, "tok"),
    )
    headers = {"Authorization": "Bearer pub-key", "X-AIOps-Console-Session": "sess"}

    init = f["client"].post(
        "/v1/dify/management/consumer/studio",
        headers=headers,
        json={"environment": ctx.settings.environment, "tenant_id": "TENANT-A"},
    )
    app_id = init.json()["app_id"]

    # 1. 启动草稿预览并轮询结果（零 Dify、零 dify_trial_api_key）
    ctx.runtime.native_consumer_model_caller = lambda _msgs, _tools, _t: ToolChatResponse(
        text="这是未保存草稿的原生预览回复。", tool_calls=()
    )
    started = f["client"].post(
        "/v1/dify/management/consumer/preview",
        headers=headers,
        json={
            "app_id": app_id,
            "instruction": "草稿提示词：简短回复",
            "maximum_iterations": 4,
            "knowledge_base_ids": ["kb-pub"],
            "live_order_status": True,
            "live_billing_record": False,
            "question": "充电启动失败怎么办",
        },
    )
    assert started.status_code == 202, started.text
    trial_id = started.json()["trial_id"]
    assert trial_id.startswith("tr_")

    deadline = time.monotonic() + 5.0
    polled = None
    while time.monotonic() < deadline:
        r = f["client"].post(
            "/v1/dify/management/trial/result",
            headers=headers,
            json={"app_id": app_id, "trial_id": trial_id},
        )
        assert r.status_code == 200, r.text
        polled = r.json()
        if polled["status"] not in {"queued", "running"}:
            break
        time.sleep(0.02)
    assert polled is not None and polled["status"] == "completed", polled
    assert polled["result"]["report"]["summary"] == "这是未保存草稿的原生预览回复。"
    assert polled["result"]["report"]["engine"] == "native"

    # 2. 取消在飞草稿预览
    entered = threading.Event()
    release = threading.Event()

    def slow_preview(_msgs, _tools, _t):
        entered.set()
        release.wait(timeout=3.0)
        return ToolChatResponse(text="不会落盘", tool_calls=())

    ctx.runtime.native_consumer_model_caller = slow_preview
    s2 = f["client"].post(
        "/v1/dify/management/consumer/preview",
        headers=headers,
        json={
            "app_id": app_id,
            "instruction": "草稿提示词",
            "maximum_iterations": 4,
            "knowledge_base_ids": ["kb-pub"],
            "live_order_status": True,
            "live_billing_record": False,
            "question": "取消测试",
        },
    )
    assert s2.status_code == 202, s2.text
    t2 = s2.json()["trial_id"]
    assert entered.wait(timeout=3.0)
    canceled = f["client"].post(
        "/v1/dify/management/trial/cancel",
        headers=headers,
        json={"app_id": app_id, "trial_id": t2},
    )
    assert canceled.status_code == 200 and canceled.json()["status"] == "cancelled"
    release.set()


def test_remote_consumer_studio_publish_and_rollback_to_dify_via_host_release_agent(
    managed, tmp_path: Path, monkeypatch
) -> None:  # noqa: F811
    """远端独立客户机（经 host_release_agent.py）：原生发布不写 key 文件，回滚历史 Dify 版本原子切回 dify。"""
    f, service, caller, _mc, _calls = managed
    _forbid_dify(service)
    ctx = f["app"].state.gateway
    env = "jiejia"
    app_id = "44444444-5555-4666-8777-888888888888"
    wf_id = str(uuid.uuid4())
    agent_mod = _load_host_agent()
    etc_root = tmp_path / "etc" / f"aiops-access-{env}"
    var_root = tmp_path / "var" / f"aiops-access-{env}"
    (etc_root / "runtime").mkdir(parents=True)
    (var_root / "gateway").mkdir(parents=True)
    gateway_schema.ensure(var_root / "gateway" / "gateway.db")
    monkeypatch.setattr(agent_mod, "_etc_root", lambda e: etc_root)
    monkeypatch.setattr(agent_mod, "_var_root", lambda e: var_root)
    ctx.remote_app_runner = lambda _env, subcmd, payload: agent_mod._COMMANDS[subcmd](payload)

    # 预置远端 Dify v1 历史版本与路由
    pub_dify = agent_mod.cmd_app_publish(
        {
            "environment": env,
            "tenant_id": "TENANT-A",
            "app_id": app_id,
            "workspace_id": "ws-jiejia",
            "entry": "consumer",
            "engine": "dify",
            "agent_name": f"consumer-{app_id}",
            "expected_revision": 0,
            "actor": "admin",
            "snapshot": {
                "consumer_service": {
                    "callback_version": 6,
                    "photo_enabled": False,
                    "content": {
                        "schema": consumer_documents.SCHEMA,
                        "tenant_id": "TENANT-A",
                        "environment": env,
                        "state": "published",
                        "mode": "documents",
                    },
                    "knowledge_base_ids": ["kb-pub"],
                    "live_order_status": True,
                    "live_billing_record": False,
                }
            },
            "workflow_id": wf_id,
            "key_content": "remote-dify-key",
        }
    )
    assert pub_dify["ok"] is True and pub_dify["engine"] == "dify"
    agent_mod.cmd_app_knowledge_grant(
        {"environment": env, "tenant_id": "TENANT-A", "knowledge_base_id": "kb-pub", "allowed": True}
    )

    row = {
        "app_id": app_id,
        "tenant_id": "TENANT-A",
        "workspace_id": "ws-jiejia",
        "agent_name": f"consumer-{app_id}",
        "entry": "consumer",
        "environment": env,
        "targets_json": "{}",
    }
    monkeypatch.setattr(
        remote_app_management,
        "_list_remote_kb_rows",
        lambda *_a, **_kw: [{"knowledge_base_id": "kb-pub", "name": "远端对客库"}],
    )
    monkeypatch.setattr(auth, "environment_display", lambda *_a: ("捷嘉客户机", "租户A"))

    # 1. 远端原生发布 v2 -> engine="native", workflow_id="", workflow_key_ref=""
    res = remote_app_management.remote_publish_consumer_studio(
        service,
        caller,
        row,
        revision=1,
        instruction="远端原生客服指令",
        opening_statement="您好",
        suggested_questions=["查订单"],
        maximum_iterations=5,
        knowledge_base_ids=["kb-pub"],
        live_order_status=True,
        live_billing_record=True,
    )
    assert res["engine"] == "native" and res["version_no"] == 2 and res["route_revision"] == 2
    state_native = agent_mod.cmd_app_state(
        {"environment": env, "tenant_id": "TENANT-A", "app_id": app_id, "entry": "consumer"}
    )
    assert state_native["route"]["engine"] == "native"
    assert state_native["route"]["workflow_id"] == ""
    assert state_native["route"]["workflow_key_ref"] == ""

    # 2. 远端一键回滚至 Dify v1 -> engine="dify", workflow_id=wf_id, workflow_key_ref 恢复
    rb = remote_app_management.remote_change_version(service, caller, row, revision=2, version=1)
    assert rb["engine"] == "dify" and rb["version_no"] == 1
    state_dify = agent_mod.cmd_app_state(
        {"environment": env, "tenant_id": "TENANT-A", "app_id": app_id, "entry": "consumer"}
    )
    assert state_dify["route"]["engine"] == "dify"
    assert state_dify["route"]["workflow_id"] == wf_id
    assert state_dify["route"]["workflow_key_ref"].endswith(f"{app_id}.key")


def test_self_service_bridge_consumer_studio_validation_and_zero_dify_trial_fallback(monkeypatch) -> None:
    from dify_console_bridge import bridge, self_service_bridge

    forwarded: list[dict] = []

    def fake_request(url, method="GET", headers=None, body=None, timeout=15):
        forwarded.append({"url": url, "method": method, "headers": headers, "body": body})
        return 200, {"ok": True}

    monkeypatch.setattr(bridge, "_request", fake_request)
    monkeypatch.setattr(
        self_service_bridge,
        "_verify_browser_session",
        lambda _h: SimpleNamespace(access_token="sess-tok", dify_headers=lambda: {}),
    )

    def _invoke(payload: dict, *, trial_key: str = ""):
        responses: list[tuple[int, dict]] = []
        handler = SimpleNamespace(
            settings=SimpleNamespace(
                gateway_base_url="http://127.0.0.1:8787",
                dify_base_url="",
                login_proxy_url="http://127.0.0.1:18080",
                publish_key="pub-only-key",
                trial_key=trial_key,
            ),
            _read_bounded_json=lambda _limit, allowed: (
                (_ for _ in ()).throw(bridge._Rejected(400, "disallowed"))
                if set(payload) - allowed
                else dict(payload)
            ),
            _json=lambda code, body: responses.append((code, body)),
        )
        self_service_bridge.handle(handler)
        return responses[-1]

    # 1. consumer-studio / publish / preview 全部合法转发并走 publish_key
    assert _invoke({"action": "consumer-studio", "environment": "41", "tenant_id": "T1"})[0] == 200
    assert forwarded[-1]["url"].endswith("/v1/dify/management/consumer/studio")

    assert (
        _invoke(
            {
                "action": "consumer-studio-publish",
                "app_id": "native-consumer-41-t1",
                "revision": 0,
                "instruction": "你是原生客服",
                "opening_statement": "您好",
                "suggested_questions": ["如何充电"],
                "maximum_iterations": 6,
                "knowledge_base_ids": ["kb1"],
                "live_order_status": True,
                "live_billing_record": False,
            }
        )[0]
        == 200
    )
    assert forwarded[-1]["url"].endswith("/v1/dify/management/consumer/publish")

    assert (
        _invoke(
            {
                "action": "consumer-studio-preview",
                "app_id": "native-consumer-41-t1",
                "instruction": "你是原生客服",
                "maximum_iterations": 6,
                "knowledge_base_ids": ["kb1"],
                "live_order_status": True,
                "live_billing_record": False,
                "question": "测试提问",
            }
        )[0]
        == 200
    )
    assert forwarded[-1]["url"].endswith("/v1/dify/management/consumer/preview")

    # 2. 零 Dify 模式（trial_key=""）下 trial-result / trial-cancel 回落使用 publish_key，而旧 trial 仍被拒
    tid = "tr_" + "a" * 32
    assert _invoke({"action": "trial-result", "app_id": "native-consumer-41-t1", "trial_id": tid})[0] == 200
    assert forwarded[-1]["headers"]["Authorization"] == "Bearer pub-only-key"
    assert _invoke({"action": "trial-cancel", "app_id": "native-consumer-41-t1", "trial_id": tid})[0] == 200
    with pytest.raises(bridge._Rejected):
        _invoke({"action": "trial", "app_id": "native-consumer-41-t1", "question": "hi"})

    # 3. 跨动作字段注入被拒绝
    with pytest.raises(bridge._Rejected):
        _invoke({"action": "studio-apps", "instruction": "injected"})
    with pytest.raises(bridge._Rejected):
        _invoke(
            {
                "action": "consumer-studio-publish",
                "app_id": "native-consumer-41-t1",
                "revision": 0,
                "instruction": "ok",
                "maximum_iterations": 9,
                "knowledge_base_ids": [],
                "live_order_status": True,
                "live_billing_record": True,
            }
        )


def test_zero_dify_full_lifecycle_gateway_startup_studio_preview_publish_and_qa(
    tmp_path: Path, monkeypatch
) -> None:
    """全栈零 Dify 集成测试：不配置任何 Dify URL/Key，完成网关启动、初始化、预览、发版与 C 端正式问答。"""
    server_env = tmp_path / "production.env"
    server_env.write_text("# zero dify test\n", encoding="utf-8")
    server_env.chmod(0o600)
    db_file = tmp_path / "gateway.db"

    # 准备一份真实本地 operator profile（零 Dify，用于同时验证 node + native 双路由零 Dify 共存）
    agent_runs_file = tmp_path / "agent-runs.json"
    agent_runs_file.write_text(
        json.dumps(
            {
                "schema": "aiops-agent-runs/1",
                "environment": "41",
                "snail_api_base_url": "http://127.0.0.1:1",
                "snail_app_id": "app-zero",
                "snail_agent_id": 1,
                "snail_api_key": "snail-zero-secret",
                "expected_node_id": "node-zero",
                "node_tokens": [{"node_id": "node-zero", "token_sha256": "a" * 64, "active": True}],
            }
        ),
        encoding="utf-8",
    )
    agent_runs_file.chmod(0o600)
    from aiops_diagnostics.execution import execution_manifest

    manifest_file = tmp_path / "operator-manifest.json"
    manifest_file.write_text(
        json.dumps(
            {
                "schema": execution_manifest.OPERATOR_SCHEMA,
                "name": "operator-cpms-readonly",
                "history_policy": execution_manifest.FIXED_HISTORY_POLICY,
                "model": {
                    "provider_key": "deepseek",
                    "adapter_key": "openai",
                    "model_key": "deepseek-v4-1-flash-261017",
                    "endpoint": "https://api.example.com/v1",
                },
                "model_options": {"temperature": 0.1, "max_tokens": 2048},
                "system_messages": ["你是零 Dify 管家助手"],
                "tools": [],
            }
        ),
        encoding="utf-8",
    )
    manifest_file.chmod(0o600)
    cred_file = tmp_path / "operator-model.json"
    cred_file.write_text(
        json.dumps(
            {"api_key": "sk-zero", "function_calling_type": "tool_call", "max_tokens_to_sample": 4096}
        ),
        encoding="utf-8",
    )
    cred_file.chmod(0o600)
    profiles_file = tmp_path / "operator-profiles.json"
    profiles_file.write_text(
        json.dumps(
            {
                "schema": "operator-profiles/1",
                "profiles": [
                    {
                        "id": "operator-41",
                        "name": "默认管家模板",
                        "model": {
                            "plugin": "openai",
                            "provider": "openai_compatible",
                            "name": "deepseek-v4-1-flash-261017",
                            "credential_file": str(cred_file),
                            "completion_params": {"max_tokens": 2048},
                        },
                        "target": {
                            "environment": "41",
                            "entry": "operator",
                            "config_file": str(agent_runs_file),
                            "manifest_file": str(manifest_file),
                            "cpms_base_url": "https://cpms.example.com",
                            "proxy_base_url": "https://proxy.example.com",
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    profiles_file.chmod(0o600)

    settings = GatewayServerSettings(
        data_home=tmp_path,
        database_file=db_file,
        server_config_file=server_env,
        environment="41",
        execution_environment="41",
        consumer_chatflow_enabled=True,
        chat_route_bindings_file=str(db_file),
        operator_profiles_file=str(profiles_file),
        dify_publish_api_key="zero-dify-studio-key-1234567890123456",
        # 所有 Dify 集成配置严格留空！
        dify_console_base_url="",
        dify_console_api_key="",
        dify_chat_base_url="",
        dify_knowledge_api_key="",
        dify_trial_api_key="",
        dify_inner_api_base_url="",
        dify_inner_api_key="",
        chat_dify_key_dir="",
    )
    settings.validate()

    c_subject = SubjectRecord(b_user_id=None, c_user_id="c-zero-1", tenant_id="TENANT-ZERO")
    c_scope = ScopeContext.build(
        caller=c_subject,
        subject=c_subject,
        delegated=False,
        effective_tenant_id="TENANT-ZERO",
        data_scope=DataScope(type="self"),
        roles=frozenset(),
        permissions=frozenset({"aiops:diagnoses:write", "aiops:orders:read"}),
        capability_source=CAPABILITY_ASSERTED,
    )
    b_subject = SubjectRecord(b_user_id="b-zero-1", c_user_id=None, tenant_id="TENANT-ZERO")
    b_scope = ScopeContext.build(
        caller=b_subject,
        subject=b_subject,
        delegated=False,
        effective_tenant_id="TENANT-ZERO",
        data_scope=DataScope(type=SCOPE_TYPE_ALL),
        roles=frozenset({"ROLE_AGENT_ADMIN"}),
        permissions=frozenset({"aiops:diagnoses:write", "aiops:orders:read"}),
        capability_source=CAPABILITY_ASSERTED,
    )

    class _Resolver:
        def resolve(self, *_a, **_kw):
            return c_scope

    class _Platform:
        def resolve(self, _caller, _entry=None):
            return SimpleNamespace(platform="consumer")

    store = GatewayStore(db_file)
    runtime = GatewayRuntime(
        store,
        settings,
        settings.load_data_sources(),
        agent_store=AgentStore(db_file),
    )
    runtime.native_consumer_model_caller = lambda _msgs, _tools, _t: ToolChatResponse(
        text="零 Dify 原生客服运行正常，请核对充电枪连接。", tool_calls=()
    )
    app = create_gateway_app(
        settings=settings,
        store=store,
        runtime=runtime,
        caller_resolver=_Resolver(),
        platform_resolver=_Platform(),
    )
    monkeypatch.setattr(
        auth,
        "identity",
        lambda *_a: auth.ManagerIdentity("b-zero-1", "TENANT-ZERO", False, "tok", "41"),
    )
    monkeypatch.setattr(
        "aiops_diagnostics.gateway.gateway_api.authenticated_operator_console",
        lambda _ctx, _sess: (b_scope, "tok"),
    )
    monkeypatch.setattr(
        "aiops_diagnostics.consumer.consumer_chat_service.DifyChatflowClient",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("zero-Dify mode must never call Dify")),
    )

    studio_headers = {
        "Authorization": "Bearer zero-dify-studio-key-1234567890123456",
        "X-AIOps-Console-Session": "zero-sess",
    }
    with TestClient(app) as client:
        assert client.get("/health").json()["ok"] is True

        # 1. 初始化原生客服
        init = client.post(
            "/v1/dify/management/consumer/studio",
            headers=studio_headers,
            json={"environment": "41", "tenant_id": "TENANT-ZERO"},
        )
        assert init.status_code == 200, init.text
        app_id = init.json()["app_id"]
        assert app_id.startswith("native-consumer-")

        # 2. 零 Dify 草稿预览 -> trial/result
        prev = client.post(
            "/v1/dify/management/consumer/preview",
            headers=studio_headers,
            json={
                "app_id": app_id,
                "instruction": "零 Dify 草稿客服",
                "maximum_iterations": 4,
                "knowledge_base_ids": [],
                "live_order_status": False,
                "live_billing_record": False,
                "question": "插枪后没反应",
            },
        )
        assert prev.status_code == 202, prev.text
        trial_id = prev.json()["trial_id"]
        deadline = time.monotonic() + 5.0
        prev_res = None
        while time.monotonic() < deadline:
            r = client.post(
                "/v1/dify/management/trial/result",
                headers=studio_headers,
                json={"app_id": app_id, "trial_id": trial_id},
            )
            assert r.status_code == 200, r.text
            prev_res = r.json()
            if prev_res["status"] not in {"queued", "running"}:
                break
            time.sleep(0.02)
        assert prev_res and prev_res["status"] == "completed", prev_res
        assert "零 Dify 原生客服运行正常" in prev_res["result"]["report"]["summary"]

        # 3. 零 Dify 正式发布
        pub = client.post(
            "/v1/dify/management/consumer/publish",
            headers=studio_headers,
            json={
                "app_id": app_id,
                "revision": 0,
                "instruction": "零 Dify 正式客服",
                "opening_statement": "您好",
                "suggested_questions": ["如何开始充电"],
                "maximum_iterations": 5,
                "knowledge_base_ids": [],
                "live_order_status": False,
                "live_billing_record": False,
            },
        )
        assert pub.status_code == 200 and pub.json()["engine"] == ENGINE_NATIVE, pub.text

        # 4. C 端正式聊天入口问答（完全零 Dify）
        qa_req = client.post(
            "/v1/assistant/questions",
            headers={"Authorization": "Bearer c-tok", "X-Business-Entry": "consumer"},
            json={"question": "充电枪没反应怎么办"},
        )
        assert qa_req.status_code == 202, qa_req.text
        qa_id = qa_req.json()["qa_id"]
        deadline = time.monotonic() + 5.0
        qa_res = None
        while time.monotonic() < deadline:
            r = client.get(
                f"/v1/assistant/questions/{qa_id}",
                headers={"Authorization": "Bearer c-tok", "X-Business-Entry": "consumer"},
            )
            assert r.status_code == 200, r.text
            qa_res = r.json()
            if qa_res["status"] not in {"queued", "running"}:
                break
            time.sleep(0.02)
        assert qa_res and qa_res["status"] == "completed", qa_res
        assert qa_res["result"]["blocks"][0]["text"] == "零 Dify 原生客服运行正常，请核对充电枪连接。"
