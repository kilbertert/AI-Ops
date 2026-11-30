"""双端统一声明式 ``AgentSpec``、Dify DSL 编译与标准库模型工具循环原语测试（ADR-0385）。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiops_diagnostics.common.config import ProviderConfig
from aiops_diagnostics.common.model_request import (
    ModelRequestError,
    ModelTurnResult,
    ToolCall,
    chat_tool_step,
    structured_request,
)
from aiops_diagnostics.consumer import agent_contract, knowledge_access
from aiops_diagnostics.dify import DifyAppBinding, DifyDslClient, DifyDslMalformed, DifyDslSource
from aiops_diagnostics.gateway import gateway_schema
from aiops_diagnostics.identity.scope_context import DataScope, ScopeContext, SubjectRecord
from aiops_diagnostics.operator import operator_tools
from aiops_diagnostics.publication import dify_dsl_sync
from aiops_diagnostics.publication.agent_lifecycle import AgentConfig, AgentManager, AgentStore
from aiops_diagnostics.publication.agent_spec import (
    AGENT_SPEC_SCHEMA,
    CONSUMER_TOOL_NAMES,
    ENTRY_CONSUMER,
    ENTRY_OPERATOR,
    MAX_CONSUMER_STEPS,
    MAX_OPERATOR_STEPS,
    AgentSpec,
    AgentSpecError,
    compile_consumer_workflow_to_spec,
    compile_operator_manifest_to_spec,
    default_consumer_tools,
    embed_in_snapshot,
    extract_from_snapshot,
)
from aiops_diagnostics.publication.dify_dsl_sync import (
    compile_dsl_to_agent_spec,
    sync_workflow_from_dify,
)


def _admin_scope(tenant_id: str = "T1") -> ScopeContext:
    subject = SubjectRecord(b_user_id="admin-1", tenant_id=tenant_id)
    return ScopeContext.build(
        caller=subject,
        subject=subject,
        delegated=False,
        effective_tenant_id=tenant_id,
        data_scope=DataScope(type="all"),
        roles=frozenset({"ROLE_AGENT_ADMIN"}),
        permissions=frozenset({"aiops:agents:manage"}),
    )


def _consumer_v6_dsl(
    *,
    prompt: str = "你是官方充电客服助手，仅基于工具返回的事实回答。",
    model_name: str = "qwen3-32b",
    knowledge_base_ids: tuple[str, ...] = ("kb-charge-1",),
    live_status: bool = True,
    live_billing: bool = False,
    opening_statement: str = "您好，请问有什么可以帮您？",
    suggested_questions: tuple[str, ...] = ("如何开发票", "查一下我的订单状态"),
) -> str:
    doc = {
        "version": "0.7.0",
        "kind": "app",
        "app": {"mode": "advanced-chat", "name": "C端客服助手"},
        "model_config": {
            "opening_statement": opening_statement,
            "suggested_questions": list(suggested_questions),
        },
        "workflow": {
            "environment_variables": [
                {"name": agent_contract.MODE, "value_type": "string", "value": "agent"},
                {
                    "name": "cpms_status_enabled",
                    "value_type": "string",
                    "value": "true" if live_status else "false",
                },
                {
                    "name": "cpms_billing_enabled",
                    "value_type": "string",
                    "value": "true" if live_billing else "false",
                },
            ],
            "graph": {
                "nodes": [
                    {
                        "id": "start",
                        "data": {
                            "type": "start",
                            "title": "开始",
                            "variables": [
                                {"variable": "data_grant", "type": "text-input"},
                                {"variable": "language", "type": "text-input"},
                                {"variable": "conversation_context", "type": "paragraph"},
                            ],
                        },
                    },
                    {
                        "id": "answer",
                        "data": {
                            "type": "agent",
                            "title": "客服Agent",
                            "version": "1",
                            "agent_strategy_provider_name": "langgenius/agent/agent",
                            "agent_strategy_name": "function_calling",
                            "agent_parameters": {
                                "model": {
                                    "type": "constant",
                                    "value": {
                                        "provider": "openai_api_compatible",
                                        "model": model_name,
                                        "completion_params": {"temperature": 0.1},
                                    },
                                },
                                "instruction": {"type": "constant", "value": prompt},
                                "query": {"type": "mixed", "value": agent_contract.QUERY},
                                "maximum_iterations": {"type": "constant", "value": 8},
                                "tools": {
                                    "type": "constant",
                                    "value": [
                                        {
                                            "enabled": True,
                                            "type": "builtin",
                                            "provider_name": knowledge_access.PROVIDER,
                                            "tool_name": knowledge_access.TOOL,
                                            "plugin_unique_identifier": (
                                                "trendpower/consumer_knowledge:0.0.2@test"
                                            ),
                                            "parameters": {
                                                "image_text": {
                                                    "auto": 0,
                                                    "value": {"type": "constant", "value": ""},
                                                },
                                                "data_grant": {
                                                    "auto": 0,
                                                    "value": {
                                                        "type": "variable",
                                                        "value": ["start", "data_grant"],
                                                    },
                                                },
                                                "resource": {
                                                    "auto": 1,
                                                    "value": {"type": "constant", "value": ""},
                                                },
                                                "query": {
                                                    "auto": 1,
                                                    "value": {"type": "constant", "value": ""},
                                                },
                                                "order_no": {
                                                    "auto": 1,
                                                    "value": {"type": "constant", "value": ""},
                                                },
                                            },
                                            "settings": {
                                                "knowledge_base_ids": {
                                                    "type": "constant",
                                                    "value": list(knowledge_base_ids),
                                                },
                                            },
                                        }
                                    ],
                                },
                            },
                        },
                    },
                    {"id": "end", "data": {"type": "answer", "title": "回复", "answer": "{{#answer.text#}}"}},
                ],
                "edges": [
                    {"source": "start", "target": "answer", "sourceHandle": "source"},
                    {"source": "answer", "target": "end", "sourceHandle": "source"},
                ],
            },
            "features": {
                "opening_statement": opening_statement,
                "suggested_questions": list(suggested_questions),
            },
        },
    }
    return yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)


def _operator_dsl(
    *,
    prompt: str = "你是管家端智能诊断助手，按事实工具逐项排查订单问题。",
    model_name: str = "qwen3-32b",
    tools: list[str] | None = None,
    datasets: list[dict[str, Any]] | None = None,
) -> str:
    selected = (
        tools if tools is not None else ["cpms_order_detail", "cpms_order_billing", "cpms_order_amount_check"]
    )
    doc = {
        "version": "0.7.0",
        "kind": "app",
        "app": {"mode": "agent-chat", "name": "管家诊断助手"},
        "model_config": {
            "pre_prompt": prompt,
            "opening_statement": "请输入要排查的订单号或站点名称。",
            "suggested_questions": ["帮我排查订单金额异常"],
            "model": {
                "provider": "openai_api_compatible",
                "name": model_name,
                "completion_params": {"temperature": 0.0, "max_tokens": 1024},
            },
            "agent_mode": {
                "enabled": True,
                "max_iteration": 10,
                "tools": [
                    {
                        "provider_name": "cpms-node",
                        "tool_name": name,
                        "enabled": True,
                    }
                    for name in selected
                ],
            },
            "dataset_configs": {"datasets": {"datasets": datasets or []}},
        },
    }
    return yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)


class _ModelHttpDouble:
    """基于标准库 ThreadingHTTPServer 的真实本地模型服务替身（支持 chat/responses 与 SSE）。"""

    def __init__(self, handler_fn):
        self._handler_fn = handler_fn
        self.received_requests: list[dict[str, Any]] = []
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                raw_body = self.rfile.read(length) if length > 0 else b""
                parsed = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                req_record = {
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": parsed,
                }
                outer.received_requests.append(req_record)
                status_code, content_type, chunks = outer._handler_fn(req_record)
                self.send_response(status_code)
                self.send_header("Content-Type", content_type)
                if not isinstance(chunks, list):
                    payload = chunks if isinstance(chunks, bytes) else chunks.encode("utf-8")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                else:
                    self.end_headers()
                    for chunk in chunks:
                        raw = chunk if isinstance(chunk, bytes) else chunk.encode("utf-8")
                        self.wfile.write(raw)
                        self.wfile.flush()

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return None

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.base_url = f"http://127.0.0.1:{self._server.server_port}/v1"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> _ModelHttpDouble:
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)


# ---------------------------------------------------------------------------
# 1. AgentSpec 纯数据契约、校验、指纹与快照持久化（零 DDL）
# ---------------------------------------------------------------------------


def test_agent_spec_roundtrip_fingerprint_and_snapshot_persistence(tmp_path: Path) -> None:
    db = tmp_path / "gateway.db"
    gateway_schema.ensure(db)
    store = AgentStore(db)
    manager = AgentManager(store, allowed_models=("qwen3-32b",))
    ctx = _admin_scope("T1")

    spec_a = AgentSpec(
        entry=ENTRY_CONSUMER,
        system_prompt="你是官方客服助手。",
        model="qwen3-32b",
        allowed_tools=default_consumer_tools(live_order_status=True, live_billing_record=True),
        knowledge_base_ids=("kb-faq", "kb-policy"),
        opening_statement="您好",
        suggested_questions=("怎么充电",),
        max_steps=8,
        live_order_status=True,
        live_billing_record=True,
        model_options={"temperature": 0.1},
    )
    spec_b = AgentSpec.from_dict(spec_a.to_dict())
    assert spec_b == spec_a
    assert spec_b.schema == AGENT_SPEC_SCHEMA
    assert spec_b.fingerprint() == spec_a.fingerprint()
    assert len(spec_a.fingerprint()) == 64

    # 写入既有 agent_versions.snapshot_json（零 DDL），再无损回读
    agent = manager.create(
        ctx,
        name="consumer-native",
        description="P3 test",
        config=AgentConfig(
            agent_type="customer",
            prompt=spec_a.system_prompt,
            knowledge_base_ids=spec_a.knowledge_base_ids,
            model=spec_a.model,
            output_contract="blocks-v1",
        ),
    )
    snapshot = embed_in_snapshot({"app_id": "app-1", "workflow_id": "wf-1"}, spec_a)
    version = store.publish(
        agent.agent_id,
        "T1",
        expected_revision=agent.revision,
        published_by="admin-1",
        snapshot=snapshot,
    )
    stored = store.version(agent.agent_id, "T1", version.version_no)
    restored = extract_from_snapshot(stored.snapshot)
    assert restored == spec_a
    assert stored.snapshot["workflow_id"] == "wf-1"


def test_agent_spec_enforces_strict_dual_entry_isolation_and_budgets() -> None:
    # C 端严禁触达任何管家工具
    with pytest.raises(AgentSpecError, match="not permitted for AgentSpec entry 'consumer'"):
        AgentSpec(
            entry=ENTRY_CONSUMER,
            system_prompt="客服提示词",
            model="qwen3-32b",
            allowed_tools=("knowledge", "cpms_order_detail"),
        )

    # 管家端严禁触达 C 端工具
    with pytest.raises(AgentSpecError, match="not permitted for AgentSpec entry 'operator'"):
        AgentSpec(
            entry=ENTRY_OPERATOR,
            system_prompt="管家提示词",
            model="qwen3-32b",
            allowed_tools=("cpms_order_detail", "knowledge"),
        )

    # 管家端严禁绑定 C 端知识库
    with pytest.raises(AgentSpecError, match="knowledge_base_ids"):
        AgentSpec(
            entry=ENTRY_OPERATOR,
            system_prompt="管家提示词",
            model="qwen3-32b",
            allowed_tools=("cpms_order_detail",),
            knowledge_base_ids=("kb-1",),
        )

    # C 端预算上限 8，管家上限 12
    with pytest.raises(AgentSpecError, match="max_steps"):
        AgentSpec(
            entry=ENTRY_CONSUMER,
            system_prompt="客服提示词",
            model="qwen3-32b",
            allowed_tools=("knowledge",),
            max_steps=MAX_CONSUMER_STEPS + 1,
        )
    with pytest.raises(AgentSpecError, match="max_steps"):
        AgentSpec(
            entry=ENTRY_OPERATOR,
            system_prompt="管家提示词",
            model="qwen3-32b",
            allowed_tools=("cpms_order_detail",),
            max_steps=MAX_OPERATOR_STEPS + 1,
        )

    # 禁止重复工具、非法 schema 与未知键
    with pytest.raises(AgentSpecError, match="duplicate"):
        AgentSpec(
            entry=ENTRY_CONSUMER,
            system_prompt="客服提示词",
            model="qwen3-32b",
            allowed_tools=("knowledge", "knowledge"),
        )
    with pytest.raises(AgentSpecError, match="unexpected keys"):
        AgentSpec.from_dict(
            {
                "schema": AGENT_SPEC_SCHEMA,
                "entry": ENTRY_CONSUMER,
                "system_prompt": "客服",
                "model": "qwen3-32b",
                "allowed_tools": ["knowledge"],
                "unexpected_field": 123,
            }
        )
    with pytest.raises(AgentSpecError, match="schema"):
        AgentSpec.from_dict(
            {
                "schema": "aiops-agent-spec/99",
                "entry": ENTRY_CONSUMER,
                "system_prompt": "客服",
                "model": "qwen3-32b",
                "allowed_tools": ["knowledge"],
            }
        )


def test_frozen_five_tool_consumer_spec_keeps_its_fingerprint() -> None:
    spec = AgentSpec.from_dict(
        {
            "schema": AGENT_SPEC_SCHEMA,
            "entry": ENTRY_CONSUMER,
            "model": "m",
            "system_prompt": "客服",
            "allowed_tools": ["knowledge", "orders", "status", "billing", "support"],
        }
    )
    assert spec.fingerprint() == "aa081497b9dceac534fd5f96700ff8e2dc09bf2711669b29f3c75f212c96661c"


def test_default_consumer_tools_tracks_live_switches() -> None:
    assert set(default_consumer_tools(live_order_status=True, live_billing_record=True)) == set(
        CONSUMER_TOOL_NAMES
    )
    assert default_consumer_tools(live_order_status=False, live_billing_record=False) == (
        "knowledge",
        "support",
        "nearby_sites",
    )
    status_only = default_consumer_tools(live_order_status=True, live_billing_record=False)
    assert "orders" in status_only and "status" in status_only and "billing" not in status_only


# ---------------------------------------------------------------------------
# 2. Dify DSL 编译为双端 AgentSpec（保留 Dify 管理面）
# ---------------------------------------------------------------------------


def test_compile_dsl_to_agent_spec_for_consumer_v6_and_operator() -> None:
    c_dsl = _consumer_v6_dsl()
    c_spec = compile_dsl_to_agent_spec(
        c_dsl,
        entry=ENTRY_CONSUMER,
        consumer_settings={
            "knowledge_base_ids": ["kb-charge-1"],
            "live_order_status": True,
            "live_billing_record": False,
            "content": {"support": {"phone": "400-800-9999"}},
        },
    )
    assert c_spec.entry == ENTRY_CONSUMER
    assert c_spec.model == "qwen3-32b"
    assert "官方充电客服助手" in c_spec.system_prompt
    assert c_spec.knowledge_base_ids == ("kb-charge-1",)
    assert "status" in c_spec.allowed_tools
    assert "billing" not in c_spec.allowed_tools
    assert c_spec.live_order_status is True
    assert c_spec.live_billing_record is False
    assert c_spec.opening_statement == "您好，请问有什么可以帮您？"
    assert c_spec.suggested_questions == ("如何开发票", "查一下我的订单状态")
    assert len(c_spec.source_digest) == 64

    op_dsl = _operator_dsl(
        tools=["cpms_order_detail", "cpms_order_amount_check", "cpms_order_settlement_check"]
    )
    op_spec = compile_dsl_to_agent_spec(op_dsl, entry=ENTRY_OPERATOR)
    assert op_spec.entry == ENTRY_OPERATOR
    assert op_spec.model == "qwen3-32b"
    assert op_spec.allowed_tools == (
        "cpms_order_detail",
        "cpms_order_amount_check",
        "cpms_order_settlement_check",
    )
    assert op_spec.knowledge_base_ids == ()
    assert op_spec.max_steps == 10
    assert op_spec.model_options.get("max_tokens") == 1024

    # 管家 DSL 含未知工具或知识库绑定时立即 fail-closed
    bad_op_dsl = _operator_dsl(tools=["cpms_order_detail", "evil_shell_exec"])
    with pytest.raises((AgentSpecError, DifyDslMalformed)):
        compile_dsl_to_agent_spec(bad_op_dsl, entry=ENTRY_OPERATOR)

    kb_op_dsl = _operator_dsl(datasets=[{"enabled": True, "id": "kb-leak"}])
    with pytest.raises((AgentSpecError, DifyDslMalformed), match="dataset"):
        compile_dsl_to_agent_spec(kb_op_dsl, entry=ENTRY_OPERATOR)


def test_compile_operator_manifest_and_consumer_workflow_helpers() -> None:
    all_op_tools = operator_tools.names()
    assert len(all_op_tools) == 13
    manifest = {
        "schema": "operator-agent/1",
        "model": {"model_key": "qwen3-32b"},
        "model_options": {"temperature": 0.0},
        "system_messages": ["你是管家端诊断助手。"],
        "tools": [{"name": name} for name in all_op_tools],
        "max_steps": 12,
    }
    spec = compile_operator_manifest_to_spec(json.dumps(manifest, ensure_ascii=False))
    assert spec.entry == ENTRY_OPERATOR
    assert spec.allowed_tools == all_op_tools
    assert spec.max_steps == 12

    v6_doc = yaml.safe_load(_consumer_v6_dsl(prompt="备用系统提示词", model_name="qwen3-32b"))
    c_spec = compile_consumer_workflow_to_spec(
        workflow=v6_doc["workflow"],
        consumer_settings={"knowledge_base_ids": ["kb-charge-1"], "live_order_status": True},
    )
    assert c_spec.entry == ENTRY_CONSUMER
    assert c_spec.model == "qwen3-32b"
    assert c_spec.system_prompt == "备用系统提示词"


def test_sync_workflow_from_dify_co_embeds_agent_spec_without_breaking_dify(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "gateway.db"
    gateway_schema.ensure(db)
    store = AgentStore(db)
    manager = AgentManager(store, allowed_models=("qwen3-32b",))
    ctx = _admin_scope("T1")

    dsl_text = _consumer_v6_dsl(knowledge_base_ids=("kb-1",), live_status=True, live_billing=False)

    class _FakeDifyClient(DifyDslClient):
        def __init__(self, source: DifyDslSource) -> None:
            self.source = source

        def export_dsl(self, *, workflow_id: str | None = None) -> str:
            del workflow_id
            return dsl_text

        def publish_workflow(self, app_id: str) -> bool:
            del app_id
            return True

        def published_workflow_id(self, app_id: str = "") -> str:
            del app_id
            return "wf-v6-001"

    def _bootstrap(_doc: dict[str, Any]) -> dict[str, Any]:
        return {
            "agent_type": "customer",
            "prompt": "你是官方充电客服助手，仅基于工具返回的事实回答。",
            "knowledge_base_ids": ("kb-1",),
            "model": "qwen3-32b",
            "output_contract": "blocks-v1",
        }

    monkeypatch.setattr(dify_dsl_sync, "DifyDslClient", _FakeDifyClient)
    source = DifyDslSource("http://dify.local", "app-c-1", "console-key", "ws-1")
    binding = DifyAppBinding("T1", "consumer", "app-c-1", "C端客服")
    outcome = sync_workflow_from_dify(
        manager,
        ctx,
        binding,
        source,
        consumer_settings={
            "callback_version": 6,
            "knowledge_base_ids": ["kb-1"],
            "live_order_status": True,
            "live_billing_record": False,
        },
        consumer_libraries=lambda: [{"knowledge_base_id": "kb-1", "audience": "customer"}],
        bootstrap=_bootstrap,
    )
    assert outcome.action == "synced"
    assert outcome.workflow_id == "wf-v6-001"
    ver = store.version(outcome.agent_id, "T1", outcome.version_no)
    assert ver.snapshot["workflow_id"] == "wf-v6-001"
    spec = extract_from_snapshot(ver.snapshot)
    assert spec is not None
    assert spec.entry == ENTRY_CONSUMER
    assert spec.model == "qwen3-32b"
    assert spec.knowledge_base_ids == ("kb-1",)

    # 同一草稿再次同步保持幂等（unchanged）
    second = sync_workflow_from_dify(
        manager,
        ctx,
        binding,
        source,
        consumer_settings={
            "callback_version": 6,
            "knowledge_base_ids": ["kb-1"],
            "live_order_status": True,
            "live_billing_record": False,
        },
        consumer_libraries=lambda: [{"knowledge_base_id": "kb-1", "audience": "customer"}],
        bootstrap=_bootstrap,
    )
    assert second.action == "unchanged"


# ---------------------------------------------------------------------------
# 3. 标准库模型工具循环原语（chat / responses / SSE / cancel / error mapping）
# ---------------------------------------------------------------------------


def test_chat_tool_step_chat_wire_api_tool_call_and_streaming() -> None:
    calls = {"count": 0}

    def handler(req: dict[str, Any]):
        calls["count"] += 1
        assert req["path"] == "/v1/chat/completions"
        assert req["headers"]["authorization"] == "Bearer sk-center-only-secret"
        if calls["count"] == 1:
            assert req["body"]["tools"][0]["function"]["name"] == "cpms_order_detail"
            body = {
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "cpms_order_detail",
                                        "arguments": '{"order_no":"ORD202611290001"}',
                                    },
                                }
                            ],
                        },
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 18, "total_tokens": 138},
            }
            return 200, "application/json", json.dumps(body)

        # 第二次走 SSE 流式增量（含 on_delta 回调）
        assert req["body"]["stream"] is True
        sse_frames = [
            'data: {"choices":[{"delta":{"content":"订单已核验，"},"finish_reason":null}]}\n\n',
            'data: {"choices":[{"delta":{"content":"金额一致。"},"finish_reason":null}]}\n\n',
            (
                'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
                '"usage":{"prompt_tokens":160,"completion_tokens":12,"total_tokens":172}}\n\n'
            ),
            "data: [DONE]\n\n",
        ]
        return 200, "text/event-stream; charset=utf-8", sse_frames

    with _ModelHttpDouble(handler) as double:
        provider = ProviderConfig(
            name="model-proxy",
            base_url=double.base_url,
            model="qwen3-32b",
            wire_api="chat",
        )
        tools_payload = [
            {
                "type": "function",
                "function": {
                    "name": "cpms_order_detail",
                    "description": "查询订单详情",
                    "parameters": {"type": "object", "properties": {"order_no": {"type": "string"}}},
                },
            }
        ]
        turn1 = chat_tool_step(
            provider=provider,
            api_key="sk-center-only-secret",
            messages=[{"role": "user", "content": "查一下 ORD202611290001"}],
            tools=tools_payload,
            timeout=5,
        )
        assert isinstance(turn1, ModelTurnResult)
        assert turn1.finish_reason == "tool_calls"
        assert turn1.tool_calls == (
            ToolCall(id="call_1", name="cpms_order_detail", arguments_json='{"order_no":"ORD202611290001"}'),
        )
        assert turn1.usage["total_tokens"] == 138

        deltas: list[str] = []
        turn2 = chat_tool_step(
            provider=provider,
            api_key="sk-center-only-secret",
            messages=[{"role": "user", "content": "总结结果"}],
            tools=tools_payload,
            on_delta=deltas.append,
            timeout=5,
        )
        assert deltas == ["订单已核验，", "金额一致。"]
        assert turn2.content == "订单已核验，金额一致。"
        assert turn2.finish_reason == "stop"
        assert turn2.usage["total_tokens"] == 172


def test_chat_tool_step_responses_wire_api_and_midstream_cancel() -> None:
    def responses_handler(req: dict[str, Any]):
        assert req["path"] == "/v1/responses"
        body = {
            "status": "completed",
            "output": [
                {
                    "type": "function_call",
                    "call_id": "fc_9",
                    "name": "status",
                    "arguments": '{"order_no":"ORD999"}',
                }
            ],
            "usage": {"input_tokens": 50, "output_tokens": 10, "total_tokens": 60},
        }
        return 200, "application/json", json.dumps(body)

    with _ModelHttpDouble(responses_handler) as double:
        provider = ProviderConfig(
            name="openai-resp",
            base_url=double.base_url,
            model="gpt-5-mini",
            wire_api="responses",
        )
        turn = chat_tool_step(
            provider=provider,
            api_key="sk-resp-secret",
            messages=[
                {"role": "system", "content": "你是助手"},
                {"role": "user", "content": "查单 ORD999"},
            ],
            tools=[
                {
                    "type": "function",
                    "function": {"name": "status", "description": "状态", "parameters": {"type": "object"}},
                }
            ],
            timeout=5,
        )
        assert turn.tool_calls == (
            ToolCall(id="fc_9", name="status", arguments_json='{"order_no":"ORD999"}'),
        )
        assert turn.usage["total_tokens"] == 60

    # 流式中断 cancel_check
    def stream_handler(_req: dict[str, Any]):
        return (
            200,
            "text/event-stream",
            [
                'data: {"choices":[{"delta":{"content":"第一段"}}]}\n\n',
                'data: {"choices":[{"delta":{"content":"第二段"}}]}\n\n',
                "data: [DONE]\n\n",
            ],
        )

    seen: list[str] = []
    cancelled = {"flag": False}

    def on_delta(chunk: str) -> None:
        seen.append(chunk)
        cancelled["flag"] = True

    with _ModelHttpDouble(stream_handler) as double:
        provider = ProviderConfig(name="chat", base_url=double.base_url, model="qwen3-32b", wire_api="chat")
        with pytest.raises(ModelRequestError) as exc_info:
            chat_tool_step(
                provider=provider,
                api_key="sk-secret",
                messages=[{"role": "user", "content": "hello"}],
                on_delta=on_delta,
                cancel_check=lambda: cancelled["flag"],
                timeout=5,
            )
        assert exc_info.value.reason == "cancelled"
        assert exc_info.value.retryable is False
        assert seen == ["第一段"]


def test_chat_tool_step_error_mapping_and_structured_request_zero_regression() -> None:
    secret = "sk-top-secret-never-leak-999"

    def err_handler(req: dict[str, Any]):
        mode = req["body"]["messages"][0]["content"]
        if mode == "quota":
            return (
                403,
                "application/json",
                json.dumps({"error": {"code": "insufficient_quota", "message": secret}}),
            )
        if mode == "auth":
            return 401, "application/json", json.dumps({"error": {"message": "bad key " + secret}})
        if mode == "rate":
            return 429, "application/json", json.dumps({"error": {"message": "slow down"}})
        if mode == "structured":
            return (
                200,
                "application/json",
                json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": '{"ok": true}'}}]}),
            )
        return 200, "application/json", "not-json"

    with _ModelHttpDouble(err_handler) as double:
        provider = ProviderConfig(name="p", base_url=double.base_url, model="qwen3-32b", wire_api="chat")

        with pytest.raises(ModelRequestError) as q_exc:
            chat_tool_step(
                provider=provider, api_key=secret, messages=[{"role": "user", "content": "quota"}], timeout=5
            )
        assert q_exc.value.reason == "quota_exhausted"
        assert q_exc.value.retryable is False
        assert secret not in str(q_exc.value)

        with pytest.raises(ModelRequestError) as a_exc:
            chat_tool_step(
                provider=provider, api_key=secret, messages=[{"role": "user", "content": "auth"}], timeout=5
            )
        assert a_exc.value.reason == "auth_rejected"
        assert a_exc.value.retryable is False
        assert secret not in str(a_exc.value)

        with pytest.raises(ModelRequestError) as r_exc:
            chat_tool_step(
                provider=provider, api_key=secret, messages=[{"role": "user", "content": "rate"}], timeout=5
            )
        assert r_exc.value.reason == "rate_limited"
        assert r_exc.value.retryable is True

        # 既有 structured_request 零回归
        result = structured_request(
            provider=provider,
            api_key=secret,
            messages=[
                {"role": "user", "content": "structured"},
            ],
            name="ping",
            schema={
                "type": "object",
                "properties": {"ok": {"type": "boolean"}},
                "required": ["ok"],
                "additionalProperties": False,
            },
        )
        assert result == {"ok": True}
