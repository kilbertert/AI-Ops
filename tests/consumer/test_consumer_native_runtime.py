"""C 端客服网关进程内原生执行器（engine="native"）安全不变量与双引擎共存测试（ADR-0378）。"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from execution.test_app_runtime_dify_entry import HEADERS, dify_chat
from execution.test_app_runtime_node_entry import ORDER_A

from aiops_diagnostics.common.config import ProviderConfig
from aiops_diagnostics.common.model_request import (
    ToolCall,
    ToolChatResponse,
    tool_chat_request,
)
from aiops_diagnostics.consumer import consumer_documents, consumer_native_runtime
from aiops_diagnostics.consumer.knowledge_access import KnowledgeGrants
from aiops_diagnostics.dify.dify_chatflow import ChatflowReply
from aiops_diagnostics.execution import chat_execution
from aiops_diagnostics.execution.chat_route_bindings import (
    ENGINE_DIFY,
    ENGINE_NATIVE,
    ChatRouteBindingStore,
)
from aiops_diagnostics.identity.capability import CAPABILITY_ASSERTED
from aiops_diagnostics.identity.scope_context import (
    SCOPE_TYPE_ALL,
    DataScope,
    ScopeContext,
    SubjectRecord,
)
from aiops_diagnostics.knowledge.knowledge_retrieval import MediaResourceSigner
from aiops_diagnostics.publication.agent_lifecycle import AgentConfig, AgentStore
from consumer.test_consumer_chat_service import Client as FakeDifyClient
from consumer.test_consumer_chat_service import done


def _make_kb_stub(monkeypatch, runtime, *, libraries=None, chunks=None):
    libs = list(libraries if libraries is not None else [{"knowledge_base_id": "kb-own", "name": "操作手册"}])
    chunk_rows = list(
        chunks
        if chunks is not None
        else [
            {
                "kb_id": "kb-own",
                "doc_id": "doc-1",
                "chunk_id": "chk-1",
                "docnm_kwd": "充电操作指南.md",
                "content_with_weight": "请先确认充电枪插紧并查看屏幕提示。详情见 https://docs.example.com/guide",
                "score": 0.91,
            }
        ]
    )

    class _KbStub:
        def __init__(self):
            self.calls = []
            self.libraries = libs

        def for_tenant(self, _tenant):
            return self

        def list_knowledge_bases(self):
            return list(self.libraries)

        def search(self, knowledge_base_ids, query, top_k):
            self.calls.append((tuple(knowledge_base_ids), query, top_k))
            return list(chunk_rows)

    stub = _KbStub()
    runtime.kb_search_client = stub
    if runtime.media_signer is None:
        runtime.media_signer = MediaResourceSigner("native-test-media-secret-1234567890")
    return stub


def _publish_native_route(
    env,
    *,
    app_id: str = "native-consumer-41-tenant-a",
    instruction: str = "你是充电客服，请通过只读工具查证后再自然回答。",
    maximum_iterations: int = 6,
    knowledge_base_ids: list[str] | None = None,
    live_order_status: bool = True,
    live_billing_record: bool = True,
    agent_id: str | None = None,
    expected_revision: int = 0,
):
    settings = env["settings"]
    settings.consumer_chatflow_enabled = True
    settings.chat_execution_bindings_file = ""
    settings.chat_route_bindings_file = str(settings.database_file)
    settings.dify_chat_base_url = ""
    kbs = list(knowledge_base_ids if knowledge_base_ids is not None else ["kb-own"])
    for kb in kbs:
        KnowledgeGrants(settings.database_file).grant("TENANT-A", settings.execution_environment, kb, "admin")

    agent_store = AgentStore(settings.database_file)
    cfg = AgentConfig(
        agent_type="customer",
        prompt=instruction[:8000],
        knowledge_base_ids=tuple(kbs),
        model="deepseek-v4-1-flash-261017",
        output_contract="blocks-v1",
    )
    if agent_id:
        agent = agent_store.get(agent_id, "TENANT-A")
        if agent.status == "published":
            agent = agent_store.fork_draft(agent.agent_id, "TENANT-A", agent.revision)
        agent = agent_store.update(
            agent.agent_id,
            "TENANT-A",
            agent.revision,
            name=agent.name,
            description=agent.description,
            config=cfg,
        )
    else:
        agent = agent_store.create("TENANT-A", f"consumer-{app_id}", "native test", cfg, "admin")

    snapshot = {
        "app_id": app_id,
        "workspace_id": "",
        "workflow_id": "",
        "engine": ENGINE_NATIVE,
        "model": "deepseek-v4-1-flash-261017",
        "consumer_service": {
            "engine": ENGINE_NATIVE,
            "callback_version": 6,
            "photo_enabled": False,
            "content": {
                "schema": consumer_documents.SCHEMA,
                "tenant_id": "TENANT-A",
                "environment": settings.execution_environment,
                "state": "published",
                "mode": "documents",
            },
            "knowledge_base_ids": kbs,
            "live_order_status": live_order_status,
            "live_billing_record": live_billing_record,
            "instruction": instruction,
            "opening_statement": "您好，有什么充电问题可以帮您？",
            "suggested_questions": ["如何开始充电"],
            "maximum_iterations": maximum_iterations,
            "model": "deepseek-v4-1-flash-261017",
        },
    }
    version = agent_store.publish(agent.agent_id, "TENANT-A", agent.revision, snapshot, "admin")
    route = ChatRouteBindingStore(settings.database_file).publish(
        environment=settings.execution_environment,
        tenant_id="TENANT-A",
        entry="consumer",
        scenario=chat_execution.SCENARIO_CONSUMER_SERVICE,
        engine=ENGINE_NATIVE,
        agent_id=agent.agent_id,
        agent_version_no=version.version_no,
        app_id=app_id,
        workflow_id="",
        workflow_key_ref="",
        expected_revision=expected_revision,
        updated_by="admin",
    )
    return agent, version, route


def test_tool_chat_request_supports_chat_and_responses_wire_apis(monkeypatch) -> None:
    captured: list[dict] = []

    def fake_request_json(spec, *, mapping):
        captured.append({"url": spec.url, "body": json.loads(spec.body.decode("utf-8"))})
        if spec.url.endswith("/chat/completions"):
            return {
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "status",
                                        "arguments": json.dumps({"order_no": ORDER_A}),
                                    },
                                }
                            ],
                        },
                    }
                ]
            }
        return {
            "status": "completed",
            "output": [
                {
                    "type": "function_call",
                    "call_id": "fc_1",
                    "name": "knowledge",
                    "arguments": json.dumps({"query": "插枪流程"}),
                }
            ],
        }

    monkeypatch.setattr("aiops_diagnostics.common.model_request.request_json", fake_request_json)
    chat_provider = ProviderConfig(
        name="deepseek", base_url="https://api.example.com/v1/", wire_api="chat", model="ds-chat"
    )
    resp_chat = tool_chat_request(
        provider=chat_provider,
        api_key="sk-test",
        messages=[{"role": "user", "content": "查状态"}],
        tools=[{"type": "function", "function": {"name": "status", "parameters": {"type": "object"}}}],
    )
    assert len(resp_chat.tool_calls) == 1
    assert resp_chat.tool_calls[0].name == "status"
    assert resp_chat.tool_calls[0].arguments == {"order_no": ORDER_A}
    assert captured[0]["body"]["tool_choice"] == "auto"

    resp_provider = ProviderConfig(
        name="openai", base_url="https://api.example.com/v1/", wire_api="responses", model="gpt-5"
    )
    resp_out = tool_chat_request(
        provider=resp_provider,
        api_key="sk-test",
        messages=[
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "怎么插枪"},
        ],
        tools=[{"type": "function", "function": {"name": "knowledge", "parameters": {"type": "object"}}}],
    )
    assert len(resp_out.tool_calls) == 1
    assert resp_out.tool_calls[0].name == "knowledge"
    assert resp_out.tool_calls[0].arguments == {"query": "插枪流程"}


def test_native_runtime_executes_all_5_tools_zero_dify_and_preserves_multi_turn_history(
    tmp_path: Path, monkeypatch
) -> None:
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime = env["app"].state.gateway.runtime
        kb = _make_kb_stub(monkeypatch, runtime)
        _publish_native_route(env)

        # 严禁任何 Dify 客户端调用
        monkeypatch.setattr(
            "aiops_diagnostics.consumer.consumer_chat_service.DifyChatflowClient",
            lambda *a, **kw: (_ for _ in ()).throw(AssertionError("native runtime must not call Dify")),
        )

        # 注入进程内只读业务数据源
        runtime.native_consumer_list_orders = lambda _caller: [
            {"order_no": ORDER_A, "station_name": "测试场站A", "created_time": "2026-11-28T10:00:00Z"}
        ]

        def fake_read_snapshot(_caller, order_no, kind):
            if kind == "status":
                return {"order_no": order_no, "state": "ended", "source": "cpms.status"}
            return {
                "order_no": order_no,
                "order_amount": "8.50",
                "recorded_payment_amount": "8.50",
                "currency": "CNY",
            }

        runtime.native_consumer_read_snapshot = fake_read_snapshot

        seen_prompts: list[list[dict]] = []
        turn_idx = {"n": 0}

        def fake_model(messages, tools, _timeout):
            seen_prompts.append(list(messages))
            turn_idx["n"] += 1
            if turn_idx["n"] == 1:
                assert {t["function"]["name"] for t in tools} == {
                    "knowledge",
                    "orders",
                    "status",
                    "billing",
                    "support",
                }
                return ToolChatResponse(
                    text="",
                    tool_calls=(
                        ToolCall("c1", "orders", {}, "{}"),
                        ToolCall("c2", "status", {"order_no": ORDER_A}, json.dumps({"order_no": ORDER_A})),
                        ToolCall("c3", "billing", {"order_no": ORDER_A}, json.dumps({"order_no": ORDER_A})),
                        ToolCall("c4", "knowledge", {"query": "插枪指南"}, json.dumps({"query": "插枪指南"})),
                        ToolCall("c5", "support", {}, "{}"),
                    ),
                )
            if turn_idx["n"] == 2:
                return ToolChatResponse(
                    text=f"您的订单 {ORDER_A} 已结束，费用记录为 8.50 CNY，请按插枪指南检查屏幕提示。",
                    tool_calls=(),
                )
            # 第二轮多轮追问：确认历史作为上下文传入且标记 historical_results_are_not_current=True
            return ToolChatResponse(text="结合刚才的记录，建议先核对枪头指示灯。", tool_calls=())

        runtime.native_consumer_model_caller = fake_model

        first = env["client"].post(
            "/v1/assistant/questions",
            headers=HEADERS,
            json={"question": "我最近一笔订单状态和费用怎么回事，怎么重新插枪？"},
        )
        assert first.status_code == 202, first.text
        first_body = first.json()
        res1 = done(env, first_body["qa_id"])
        assert res1.status_code == 200 and res1.json()["status"] == "completed", res1.text
        blocks = res1.json()["result"]["blocks"]
        assert ORDER_A in blocks[0]["text"]
        assert any(b.get("kind") == "reference" for b in blocks)
        assert len(kb.calls) == 1

        # 确认零 chat_data_grants 签发（完全进程内执行，无公网回调面）
        with sqlite3.connect(env["settings"].database_file) as db:
            grant_count = db.execute("SELECT COUNT(*) FROM chat_data_grants").fetchone()[0]
            assert grant_count == 0

        # 第二轮追问复用同一会话，确认历史上下文完整传递
        second = env["client"].post(
            "/v1/assistant/questions",
            headers=HEADERS,
            json={"question": "那接下来怎么操作？", "conversation_id": first_body["conversation_id"]},
        )
        assert second.status_code == 202, second.text
        res2 = done(env, second.json()["qa_id"])
        assert res2.status_code == 200 and res2.json()["status"] == "completed", res2.text
        second_user_msg = seen_prompts[-1][1]["content"]
        assert '"historical_results_are_not_current": true' in second_user_msg
        assert ORDER_A in second_user_msg


def test_native_runtime_enforces_max_iterations_and_8_tool_budget_including_failures(
    tmp_path: Path, monkeypatch
) -> None:
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime = env["app"].state.gateway.runtime
        _make_kb_stub(monkeypatch, runtime)
        _publish_native_route(env, maximum_iterations=2)

        model_calls: list[dict] = []

        def greedy_model(messages, tools, _timeout):
            model_calls.append({"has_tools": bool(tools), "messages": list(messages)})
            if tools is None:
                # 到达 maximum_iterations 后进入无 tools 收口调用
                return ToolChatResponse(text="已汇总已获取的信息：无法继续调用更多工具。", tool_calls=())
            # 每轮发出 5 次工具调用（含非法工具名），验证跨轮累计不超过 8 次上限
            return ToolChatResponse(
                text="",
                tool_calls=tuple(
                    ToolCall(f"c_{len(model_calls)}_{i}", "unknown_tool" if i == 0 else "support", {}, "{}")
                    for i in range(5)
                ),
            )

        runtime.native_consumer_model_caller = greedy_model
        resp = env["client"].post(
            "/v1/assistant/questions",
            headers=HEADERS,
            json={"question": "请帮我查一下人工联系方式"},
        )
        assert resp.status_code == 202, resp.text
        final = done(env, resp.json()["qa_id"])
        assert final.status_code == 200 and final.json()["status"] == "completed", final.text
        # 2 轮带工具 + 1 轮无工具收口 = 共 3 次模型调用
        assert len(model_calls) == 3
        assert model_calls[0]["has_tools"] is True
        assert model_calls[1]["has_tools"] is True
        assert model_calls[2]["has_tools"] is False
        # 第 2 轮的第 4、5 个调用应收到 CONSUMER_TOOL_BUDGET 拒绝（累计硬上限 8 次，失败/未知工具也计入）
        tool_msgs = [m["content"] for m in model_calls[2]["messages"] if m.get("role") == "tool"]
        assert any("CONSUMER_TOOL_BUDGET" in m for m in tool_msgs)
        run = runtime.dify_run_store.by_qa(resp.json()["qa_id"])
        assert run is not None
        assert len(runtime.dify_run_store.context(run.run_id)["calls"]) == 8


def test_native_runtime_cancels_in_flight_and_handles_timeout_and_kb_revocation(
    tmp_path: Path, monkeypatch
) -> None:
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime = env["app"].state.gateway.runtime
        _make_kb_stub(monkeypatch, runtime)
        _publish_native_route(env)

        # 1. 实时取消中断
        started = threading.Event()
        release = threading.Event()

        def slow_model(_messages, _tools, _timeout):
            started.set()
            release.wait(timeout=3.0)
            return ToolChatResponse(text="迟到的回答", tool_calls=())

        runtime.native_consumer_model_caller = slow_model
        q = env["client"].post(
            "/v1/assistant/questions",
            headers=HEADERS,
            json={"question": "请帮我查操作说明"},
        )
        assert q.status_code == 202
        qa_id = q.json()["qa_id"]
        assert started.wait(timeout=3.0)
        cancelled = env["client"].post(f"/v1/assistant/questions/{qa_id}/cancel", headers=HEADERS)
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
        release.set()
        final = done(env, qa_id)
        assert final.json()["status"] == "cancelled"

        # 2. 知识库授权中途撤销后，回读历史含知识引用的答案立即被拒绝
        runtime.native_consumer_model_caller = lambda msgs, tools, _t: (
            ToolChatResponse(
                text="", tool_calls=(ToolCall("k1", "knowledge", {"query": "指南"}, '{"query":"指南"}'),)
            )
            if tools and not any(m.get("role") == "tool" for m in msgs)
            else ToolChatResponse(text="请参照充电操作指南操作。", tool_calls=())
        )
        q2 = env["client"].post(
            "/v1/assistant/questions",
            headers=HEADERS,
            json={"question": "充电操作指南是什么"},
        )
        assert q2.status_code == 202
        qa2_id = q2.json()["qa_id"]
        ok2 = done(env, qa2_id)
        assert ok2.status_code == 200 and ok2.json()["status"] == "completed", ok2.text

        KnowledgeGrants(env["settings"].database_file).revoke(
            "TENANT-A", env["settings"].execution_environment, "kb-own"
        )
        revoked_read = env["client"].get(f"/v1/assistant/questions/{qa2_id}", headers=HEADERS)
        assert revoked_read.status_code == 503
        assert revoked_read.json()["error"]["code"] == "KNOWLEDGE_SELECTION_UNAVAILABLE"

        # 3. 180s 超时硬中断守卫（通过注入短 timeout_seconds 验证边界）
        binding = chat_execution.select_binding(
            env["settings"],
            ScopeContext.build(
                caller=SubjectRecord(b_user_id=None, c_user_id="c1", tenant_id="TENANT-A"),
                subject=SubjectRecord(b_user_id=None, c_user_id="c1", tenant_id="TENANT-A"),
                delegated=False,
                effective_tenant_id="TENANT-A",
                data_scope=DataScope(type="self"),
                roles=frozenset(),
                permissions=frozenset(),
                capability_source=CAPABILITY_ASSERTED,
            ),
            scenario=chat_execution.SCENARIO_CONSUMER_SERVICE,
        )
        assert binding is not None
        with pytest.raises(chat_execution.ChatRunUnavailable) as timeout_exc:
            consumer_native_runtime._check_deadline_and_cancel(
                cancel_event=threading.Event(),
                registration=SimpleNamespace(cancelled=False),
                deadline=time.monotonic() - 1.0,
            )
        assert timeout_exc.value.code == "CHATFLOW_TIMEOUT"


def test_native_runtime_rejects_non_self_scope_on_formal_chat(tmp_path: Path, monkeypatch) -> None:
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime = env["app"].state.gateway.runtime
        _make_kb_stub(monkeypatch, runtime)
        _agent, _ver, _route = _publish_native_route(env)
        binding = chat_execution.select_binding(
            env["settings"],
            ScopeContext.build(
                caller=SubjectRecord(b_user_id=None, c_user_id="c1", tenant_id="TENANT-A"),
                subject=SubjectRecord(b_user_id=None, c_user_id="c1", tenant_id="TENANT-A"),
                delegated=False,
                effective_tenant_id="TENANT-A",
                data_scope=DataScope(type="self"),
                roles=frozenset(),
                permissions=frozenset(),
                capability_source=CAPABILITY_ASSERTED,
            ),
            scenario=chat_execution.SCENARIO_CONSUMER_SERVICE,
        )
        assert binding is not None and binding.engine == ENGINE_NATIVE

        delegated_caller = ScopeContext.build(
            caller=SubjectRecord(b_user_id="b1", c_user_id=None, tenant_id="TENANT-A"),
            subject=SubjectRecord(b_user_id=None, c_user_id="c1", tenant_id="TENANT-A"),
            delegated=True,
            effective_tenant_id="TENANT-A",
            data_scope=DataScope(type=SCOPE_TYPE_ALL),
            roles=frozenset(),
            permissions=frozenset(),
            capability_source=CAPABILITY_ASSERTED,
        )
        with pytest.raises(chat_execution.ChatRunUnavailable) as exc_info:
            consumer_native_runtime._run_tool_loop(
                runtime=runtime,
                caller=delegated_caller,
                binding=binding,
                run_id="missing",
                qa_id="qa_missing",
                question="查订单",
                language="zh",
                registration=SimpleNamespace(cancelled=False, interrupt=None),
                trial=None,
            )
        assert exc_info.value.code == "CONSUMER_SCOPE_REQUIRED"


def test_dual_engine_lossless_coexistence_and_dify_rollback(tmp_path: Path, monkeypatch) -> None:
    """同一租户应用从 Dify v1 切至 Native v2 再秒级回滚至 Dify v1，两条引擎无缝共存。"""
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime = env["app"].state.gateway.runtime
        _make_kb_stub(monkeypatch, runtime)
        settings = env["settings"]
        settings.consumer_chatflow_enabled = True
        settings.chat_execution_bindings_file = ""
        settings.chat_route_bindings_file = str(settings.database_file)
        settings.dify_chat_base_url = "http://127.0.0.1:1"
        app_id = "22222222-3333-4444-8555-666666666666"
        wf_id = str(uuid.uuid4())
        key_dir = tmp_path / "dify-keys"
        key_dir.mkdir(mode=0o700)
        key_file = key_dir / f"{app_id}.key"
        key_file.write_text("app-secret-key\n", encoding="utf-8")
        key_file.chmod(0o600)
        settings.chat_dify_key_dir = str(key_dir)

        KnowledgeGrants(settings.database_file).grant(
            "TENANT-A", settings.execution_environment, "kb-own", "admin"
        )
        agent_store = AgentStore(settings.database_file)
        agt = agent_store.create(
            "TENANT-A",
            f"consumer-{app_id}",
            "dual engine test",
            AgentConfig(
                agent_type="customer",
                prompt="你是历史 Dify 客服",
                knowledge_base_ids=("kb-own",),
                model="deepseek-v4-1-flash-261017",
                output_contract="blocks-v1",
            ),
            "admin",
        )
        dify_snap = {
            "app_id": app_id,
            "workspace_id": "",
            "workflow_id": wf_id,
            "consumer_service": {
                "callback_version": 6,
                "photo_enabled": False,
                "content": {
                    "schema": consumer_documents.SCHEMA,
                    "tenant_id": "TENANT-A",
                    "environment": settings.execution_environment,
                    "state": "published",
                    "mode": "documents",
                },
                "knowledge_base_ids": ["kb-own"],
                "live_order_status": True,
                "live_billing_record": True,
            },
        }
        v1 = agent_store.publish(agt.agent_id, "TENANT-A", agt.revision, dify_snap, "admin")
        routes = ChatRouteBindingStore(settings.database_file)
        r1 = routes.publish(
            environment=settings.execution_environment,
            tenant_id="TENANT-A",
            entry="consumer",
            scenario=chat_execution.SCENARIO_CONSUMER_SERVICE,
            engine=ENGINE_DIFY,
            agent_id=agt.agent_id,
            agent_version_no=v1.version_no,
            app_id=app_id,
            workflow_id=wf_id,
            workflow_key_ref=str(key_file),
            expected_revision=0,
            updated_by="admin",
        )

        # 1. Dify v1 正常运行
        dify_hits = {"n": 0}

        class _DifyStub(FakeDifyClient):
            def run(self, **kwargs):
                dify_hits["n"] += 1
                ids = [str(uuid.uuid4()) for _ in range(4)]
                kwargs["on_started"](*ids)
                return ChatflowReply(*ids, "来自 Dify 兼容引擎的答复", {})

        monkeypatch.setattr("aiops_diagnostics.consumer.consumer_chat_service.DifyChatflowClient", _DifyStub)
        q_dify = env["client"].post("/v1/assistant/questions", headers=HEADERS, json={"question": "你好"})
        assert q_dify.status_code == 202, q_dify.text
        res_dify = done(env, q_dify.json()["qa_id"])
        assert res_dify.json()["status"] == "completed"
        assert res_dify.json()["result"]["blocks"][0]["text"] == "来自 Dify 兼容引擎的答复"
        assert dify_hits["n"] == 1

        # 2. 发布 Native v2，切换 engine="native"（即使清空 dify_chat_base_url 仍正常运行）
        _agt2, v2, r2 = _publish_native_route(
            env, app_id=app_id, agent_id=agt.agent_id, expected_revision=r1.revision
        )
        assert r2.engine == ENGINE_NATIVE and v2.version_no == 2
        runtime.native_consumer_model_caller = lambda _m, _t, _to: ToolChatResponse(
            text="来自原生引擎的答复", tool_calls=()
        )
        q_native = env["client"].post("/v1/assistant/questions", headers=HEADERS, json={"question": "你好"})
        assert q_native.status_code == 202, q_native.text
        res_native = done(env, q_native.json()["qa_id"])
        assert res_native.json()["status"] == "completed"
        assert res_native.json()["result"]["blocks"][0]["text"] == "来自原生引擎的答复"
        assert dify_hits["n"] == 1  # 未调用 Dify

        # 3. 秒级回滚至 Dify v1
        settings.dify_chat_base_url = "http://127.0.0.1:1"
        r3 = routes.publish(
            environment=settings.execution_environment,
            tenant_id="TENANT-A",
            entry="consumer",
            scenario=chat_execution.SCENARIO_CONSUMER_SERVICE,
            engine=ENGINE_DIFY,
            agent_id=agt.agent_id,
            agent_version_no=v1.version_no,
            app_id=app_id,
            workflow_id=wf_id,
            workflow_key_ref=str(key_file),
            expected_revision=r2.revision,
            updated_by="admin",
        )
        assert r3.engine == ENGINE_DIFY
        q_back = env["client"].post("/v1/assistant/questions", headers=HEADERS, json={"question": "再试一次"})
        assert q_back.status_code == 202, q_back.text
        res_back = done(env, q_back.json()["qa_id"])
        assert res_back.json()["status"] == "completed"
        assert res_back.json()["result"]["blocks"][0]["text"] == "来自 Dify 兼容引擎的答复"
        assert dify_hits["n"] == 2
