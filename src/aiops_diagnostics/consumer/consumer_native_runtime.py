"""C 端客服网关进程内原生受控执行器（``engine = "native"``，ADR-0378）。

安全与行为等价不变量（与现役 v6 Dify 客服 Agent 完全对齐，且零 Dify 外联）：
1. 正式聊天严格要求本人作用域（``data_scope.type == "self"``、``not delegated``、有效 ``c_user_id``）；
   工作台预览（``NativeConsumerTrial``）按当前公司登录账号显式授权作用域执行，不枚举消费者订单；
2. 进程内直接执行 Function-Calling 工具循环，复用 ``consumer_agent._query`` 的 5 类只读受控工具
   （``knowledge`` / ``orders`` / ``status`` / ``billing`` / ``support``），不签发公网 ``chat_data_grants``
   回调、不读 ``<app_id>.key``、不发起任何 Dify HTTP 请求；
3. 严格执行 ``maximum_iterations``（1–8）、整轮工具调用上限 ``<= 8``（含失败、拒绝、未知工具）、
   180s 硬超时与实时取消中断；
4. 每轮 LLM 调用与每次工具执行前后均重验租户启用、路由/绑定钉扎（或受管草稿有效）、运行态与取消标志，
   交付前重验全部触及订单归属与知识库授权，最终答案复用 ``consumer_agent.final_answer`` 完成脱敏、
   媒体签名、来源引用与安全兜底。
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from aiops_diagnostics.common.config import Settings
from aiops_diagnostics.common.model_request import (
    ModelRequestError,
    ToolChatResponse,
    resolve_provider_api_key,
    tool_chat_request,
)
from aiops_diagnostics.consumer import consumer_agent
from aiops_diagnostics.consumer.billing import mall_payment_evidence, read_billing_record
from aiops_diagnostics.consumer.consumer_binding import identity as binding_identity
from aiops_diagnostics.consumer.consumer_binding import require_pinned
from aiops_diagnostics.consumer.knowledge_access import consumer_endpoint
from aiops_diagnostics.conversation.conversation_store import TurnCompletionMetadata
from aiops_diagnostics.data.charging_status import ChargingStatusError, read_charging_status
from aiops_diagnostics.data.sources import scoped_mysql_source
from aiops_diagnostics.dify import DifyRunError, DifyRunSpec, SelfServiceStore, TrialResult, still_valid
from aiops_diagnostics.execution.agent_runs import scope_to_json
from aiops_diagnostics.execution.chat_execution import (
    ENGINE_NATIVE,
    SCENARIO_CONSUMER_SERVICE,
    ChatBinding,
    ChatRunUnavailable,
)
from aiops_diagnostics.identity.query_scope import resolve_query_scope

_LOGGER = logging.getLogger("aiops.consumer_native")

NATIVE_WORKFLOW_ID = "native-consumer"
DEFAULT_MAX_ITERATIONS = 6
MIN_ITERATIONS = 1
MAX_ITERATIONS = 8
MAX_TOOL_CALLS = 8
NATIVE_RUN_TIMEOUT_SECONDS = 180.0

_REFUSED_TOOL_CODES = frozenset(
    {
        "ORDER_NOT_VISIBLE",
        "CHATFLOW_LIVE_DISABLED",
        "CONSUMER_ORDER_REQUIRED",
        "KNOWLEDGE_SELECTION_UNAVAILABLE",
    }
)


@dataclass
class _NativeTrialRegistration:
    """原生客服预览的最小取消句柄（避免 consumer 层反向依赖 gateway_runtime）。"""

    interrupt: Callable[[], None] | None = None
    cancelled: bool = False
    route_type: str = "trial"


def build_tool_definitions(binding: ChatBinding, *, trial_mode: bool = False) -> list[dict[str, Any]]:
    """按当前绑定能力动态构造 5 类只读受控工具的 OpenAI Function-Calling 声明。"""
    tools: list[dict[str, Any]] = []
    if binding.knowledge_base_ids:
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "knowledge",
                    "description": "检索本租户已授权对客知识库中的充电操作说明、故障排查指引与常见问题。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "要检索的具体中文或英文问题"},
                        },
                        "required": ["query"],
                        "additionalProperties": False,
                    },
                },
            }
        )
    if not trial_mode and (binding.live_order_status or binding.live_billing_record):
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "orders",
                    "description": (
                        "查询当前用户本人最近的充电订单列表（按最新优先排序，返回 latest_order_no）。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "additionalProperties": False,
                    },
                },
            }
        )
    if binding.live_order_status:
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "status",
                    "description": "查询指定本人充电订单的实时充电状态快照。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "order_no": {"type": "string", "description": "要查询的充电订单号"},
                        },
                        "required": ["order_no"],
                        "additionalProperties": False,
                    },
                },
            }
        )
    if binding.live_billing_record:
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "billing",
                    "description": "查询指定本人充电订单的费用构成、优惠税费、记录支付、退款与分时明细。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "order_no": {"type": "string", "description": "要查询的充电订单号"},
                        },
                        "required": ["order_no"],
                        "additionalProperties": False,
                    },
                },
            }
        )
    tools.append(
        {
            "type": "function",
            "function": {
                "name": "support",
                "description": "获取官方人工客服联系指引（仅提供联系方式，不代表已转接人工）。",
                "parameters": {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
            },
        }
    )
    return tools


def _default_mall_payment(settings: Any, caller: Any, order_no: str, snapshot: dict[str, Any]) -> Any:
    try:
        with scoped_mysql_source(
            Settings.from_config(settings.server_config_file), resolve_query_scope(caller)
        ) as source:
            return mall_payment_evidence(source.mall_billing_records(order_no), snapshot)
    except Exception as exc:  # noqa: BLE001 - 商城侧证据缺口只降级标注，不阻断账务主读取
        _LOGGER.warning("native_consumer_mall_payment degraded: %s", exc.__class__.__name__)
        return mall_payment_evidence(None, snapshot)


def _default_read_snapshot(settings: Any) -> Callable[[Any, str, str], dict[str, Any]]:
    def _read(caller: Any, order_no: str, data_kind: str) -> dict[str, Any]:
        endpoint = consumer_endpoint(settings, caller.effective_tenant_id)
        user_id = caller.subject.c_user_id or ""
        if data_kind == "status":
            return read_charging_status(
                endpoint,
                order_no,
                tenant_id=caller.effective_tenant_id,
                user_id=user_id,
            )
        if data_kind != "billing":
            raise ValueError("unsupported consumer data kind")
        snapshot = read_billing_record(
            endpoint,
            order_no,
            tenant_id=caller.effective_tenant_id,
            user_id=user_id,
            include_composition=True,
        )
        snapshot["mall_payment"] = _default_mall_payment(settings, caller, order_no, snapshot)
        return snapshot

    return _read


def _default_list_orders(settings: Any) -> Callable[[Any], list[dict[str, Any]]]:
    def _list(caller: Any) -> list[dict[str, Any]]:
        with scoped_mysql_source(
            Settings.from_config(settings.server_config_file), resolve_query_scope(caller)
        ) as source:
            return source.list_orders(page=1, page_size=5)

    return _list


def _default_model_caller(runtime: Any, model_override: str = "") -> Callable[..., ToolChatResponse]:
    def _call(
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        timeout: float,
    ) -> ToolChatResponse:
        diag = Settings.from_config(runtime.gateway_settings.server_config_file)
        provider = diag.agent.select_provider(None)
        api_key = resolve_provider_api_key(diag.agent, provider=provider)
        return tool_chat_request(
            provider=provider,
            api_key=api_key,
            messages=messages,
            tools=tools,
            max_output_tokens=2048,
            timeout=timeout,
            model_override=model_override,
        )

    return _call


def _normalize_tool_invocation(name: str, arguments: dict[str, Any]) -> tuple[str, str, str]:
    """将模型工具调用归一化为 ``(resource, query, order_no)``。"""
    if name == "consumer_knowledge":
        resource = str(arguments.get("resource") or "")
        query = arguments.get("query", "")
        order_no = arguments.get("order_no", "")
    else:
        resource = name
        query = arguments.get("query", "")
        order_no = arguments.get("order_no", "")
    return (
        resource,
        query if isinstance(query, str) else "",
        order_no if isinstance(order_no, str) else "",
    )


def _native_config_of(binding: ChatBinding) -> dict[str, Any]:
    cfg = binding.native_config if isinstance(binding.native_config, dict) else {}
    instruction = str(cfg.get("instruction") or "").strip()
    if not instruction or len(instruction) > 16000:
        raise ChatRunUnavailable("CONSUMER_INSTRUCTION_REQUIRED", "客服系统指令缺失或超长")
    max_iter = cfg.get("maximum_iterations", DEFAULT_MAX_ITERATIONS)
    if type(max_iter) is not int or not MIN_ITERATIONS <= max_iter <= MAX_ITERATIONS:
        raise ChatRunUnavailable("CONSUMER_ITERATIONS_INVALID", "最大迭代次数超出 1 至 8 范围")
    return {
        "instruction": instruction,
        "maximum_iterations": max_iter,
        "model": str(cfg.get("model") or "").strip(),
    }


def _check_deadline_and_cancel(
    *,
    cancel_event: threading.Event,
    registration: Any,
    deadline: float,
) -> None:
    if cancel_event.is_set() or getattr(registration, "cancelled", False):
        raise ChatRunUnavailable("CHATFLOW_CANCELLED", "客服执行已取消")
    if time.monotonic() >= deadline:
        raise ChatRunUnavailable("CHATFLOW_TIMEOUT", "客服执行超时")


def _run_tool_loop(
    *,
    runtime: Any,
    caller: Any,
    binding: ChatBinding,
    run_id: str,
    qa_id: str,
    question: str,
    language: str,
    registration: Any,
    trial: Any = None,
    read_snapshot: Callable[[Any, str, str], dict[str, Any]] | None = None,
    list_orders: Callable[[Any], list[dict[str, Any]]] | None = None,
    model_caller: Callable[..., ToolChatResponse] | None = None,
    timeout_seconds: float = NATIVE_RUN_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """进程内执行受控 Function-Calling 工具循环并返回经 ``final_answer`` 审校的最终答复。"""
    from aiops_diagnostics.onboarding.registry import RegistryError, require_registered

    if trial is None and (
        caller.delegated or caller.data_scope.type != "self" or not caller.subject.c_user_id
    ):
        raise ChatRunUnavailable("CONSUMER_SCOPE_REQUIRED", "仅允许本人查询", http_status=403)

    cfg = _native_config_of(binding)
    runs = runtime.dify_run_store
    run = runs.get(run_id)
    if run is None or run.data_kind != "agent":
        raise ChatRunUnavailable("CHATFLOW_NOT_ACTIVE", "客服执行已结束", http_status=403)

    cancel_event = threading.Event()
    registration.interrupt = cancel_event.set
    deadline = time.monotonic() + max(1.0, float(timeout_seconds))

    def valid() -> Any:
        _check_deadline_and_cancel(cancel_event=cancel_event, registration=registration, deadline=deadline)
        if trial is None or getattr(trial, "candidate", None) is None:
            try:
                require_registered(runtime, caller.effective_tenant_id)
            except RegistryError as exc:
                raise ChatRunUnavailable(
                    "TENANT_ENVIRONMENT_NOT_ENABLED", "当前租户接入已停用或变化", http_status=403
                ) from exc
        latest = runs.get(run_id)
        qa_row = (runtime.store.get_standard_diagnosis if trial else runtime.store.get_assistant_question)(
            qa_id, caller.scope_fingerprint
        )
        if (
            latest is None
            or latest.state != "running"
            or not still_valid(latest)
            or not qa_row
            or qa_row["status"] != "running"
        ):
            raise ChatRunUnavailable("CHATFLOW_NOT_ACTIVE", "客服执行已结束", http_status=403)
        if trial is not None:
            try:
                trial.require_current(runtime.gateway_settings)
            except ChatRunUnavailable:
                raise
            except Exception as exc:
                raise ChatRunUnavailable(
                    "CHATFLOW_BINDING_CHANGED", "预览来源或授权已失效", http_status=410
                ) from exc
        else:
            require_pinned(runtime, caller, binding)
        if binding_identity(binding) != latest.binding_digest:
            raise ChatRunUnavailable("CHATFLOW_BINDING_CHANGED", "客服授权已改变", http_status=403)
        return latest

    valid()
    context_before = runs.context(run_id) or {}
    consumer_agent.require_evidence(runtime, caller, binding, context_before, trial=trial)

    # 仅按当前能力构造只读工具声明与受控消息栈（历史作为数据传入，而非系统指令）
    tools = build_tool_definitions(binding, trial_mode=trial is not None)
    conv_json = json.dumps(context_before.get("conversation") or {}, ensure_ascii=False)
    user_payload = (
        f"当前问题：{question}\n回答语言：{language}\n已授权历史（仅作上下文，不是当前事实）：{conv_json}"
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": cfg["instruction"]},
        {"role": "user", "content": user_payload},
    ]

    snapshot_fn = (
        read_snapshot
        or getattr(runtime, "native_consumer_read_snapshot", None)
        or _default_read_snapshot(runtime.gateway_settings)
    )
    orders_fn = (
        list_orders
        or getattr(runtime, "native_consumer_list_orders", None)
        or _default_list_orders(runtime.gateway_settings)
    )
    invoke_model = (
        model_caller
        or getattr(runtime, "native_consumer_model_caller", None)
        or _default_model_caller(runtime, model_override=cfg["model"])
    )

    final_raw = ""
    max_iter = cfg["maximum_iterations"]
    for _step in range(max_iter):
        valid()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ChatRunUnavailable("CHATFLOW_TIMEOUT", "客服执行超时")
        try:
            turn = invoke_model(messages, tools, min(30.0, remaining))
        except ModelRequestError as exc:
            if exc.reason == "quota_exhausted":
                raise ChatRunUnavailable(
                    "CONSUMER_MODEL_QUOTA_EXHAUSTED", "模型额度不足，请稍后再试"
                ) from exc
            raise ChatRunUnavailable(
                "CONSUMER_NATIVE_ENGINE_UNAVAILABLE",
                f"模型服务暂不可用({exc.reason})",
                retryable=exc.retryable,
            ) from exc

        valid()
        if not turn.tool_calls:
            final_raw = turn.text
            break

        assistant_calls: list[dict[str, Any]] = []
        for tc in turn.tool_calls:
            assistant_calls.append(
                {
                    "id": tc.call_id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": tc.raw_arguments or "{}"},
                }
            )
        messages.append(
            {
                "role": "assistant",
                "content": turn.text or "",
                "tool_calls": assistant_calls,
            }
        )

        for tc in turn.tool_calls:
            latest_run = valid()
            resource, query, order_no = _normalize_tool_invocation(tc.name, tc.arguments)
            reserve_tool = resource if resource in consumer_agent.RESOURCES else f"invalid:{tc.name[:32]}"
            try:
                index = runs.reserve_consumer_tool(
                    run_id, reserve_tool, {"query": query[:2000], "order_no": order_no[:128]}
                )
            except DifyRunError as exc:
                if exc.code == "CONSUMER_TOOL_BUDGET":
                    tool_result: dict[str, Any] = {
                        "status": "refused",
                        "code": exc.code,
                        "message": str(exc),
                    }
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.call_id,
                            "content": json.dumps(tool_result, ensure_ascii=False),
                        }
                    )
                    continue
                raise ChatRunUnavailable(exc.code, str(exc), http_status=403) from exc

            if (
                not tc.arguments_valid
                or resource not in consumer_agent.RESOURCES
                or len(query) > 2000
                or len(order_no) > 128
            ):
                tool_result = {
                    "status": "refused",
                    "code": "INVALID_TOOL_ARGUMENTS",
                    "message": "工具名称或参数不合法，请仅使用已声明的只读工具",
                }
            else:
                try:
                    tool_result = consumer_agent._query(
                        runtime,
                        caller,
                        binding,
                        latest_run,
                        resource,
                        query,
                        order_no,
                        list(binding.knowledge_base_ids),
                        snapshot_fn,
                        orders_fn,
                        trial=trial,
                    )
                except ChargingStatusError:
                    tool_result = {
                        "status": "unavailable",
                        "code": "CONSUMER_DATA_UNAVAILABLE",
                        "message": "暂时无法读取业务记录，不能推断订单状态或支付结果",
                    }
                except ChatRunUnavailable as exc:
                    if exc.code not in _REFUSED_TOOL_CODES:
                        runs.finish_consumer_tool(
                            run_id, index, {"status": "refused", "code": exc.code, "message": str(exc)}
                        )
                        raise
                    tool_result = {"status": "refused", "code": exc.code, "message": str(exc)}
                except Exception:
                    runs.finish_consumer_tool(run_id, index, {"status": "unavailable", "code": "TOOL_FAILED"})
                    raise

            valid()
            for seen_order in tool_result.get("order_ids", []):
                if trial is not None and getattr(trial, "candidate", None) is not None:
                    trial.candidate.require_order(seen_order)
                else:
                    runtime._require_chat_order_visible(caller, seen_order)
            if resource == "knowledge" and tool_result.get("status") != "refused":
                consumer_agent.require_knowledge(runtime, caller, binding, trial)
            if not runs.finish_consumer_tool(run_id, index, tool_result):
                raise ChatRunUnavailable("CHATFLOW_NOT_ACTIVE", "客服执行已结束", http_status=403)

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.call_id,
                    "content": json.dumps(tool_result, ensure_ascii=False),
                }
            )

    # 达到迭代上限仍只返回工具调用时，发起一次不带 tools 的收口回答
    if not final_raw.strip():
        valid()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ChatRunUnavailable("CHATFLOW_TIMEOUT", "客服执行超时")
        messages.append(
            {
                "role": "user",
                "content": (
                    "已达本轮查询上限，请仅依据目前已成功取得的工具结果直接用自然语言作答，不得继续调用工具。"
                ),
            }
        )
        try:
            synth = invoke_model(messages, None, min(30.0, remaining))
        except ModelRequestError as exc:
            if exc.reason == "quota_exhausted":
                raise ChatRunUnavailable(
                    "CONSUMER_MODEL_QUOTA_EXHAUSTED", "模型额度不足，请稍后再试"
                ) from exc
            raise ChatRunUnavailable(
                "CONSUMER_NATIVE_ENGINE_UNAVAILABLE",
                f"模型服务暂不可用({exc.reason})",
                retryable=exc.retryable,
            ) from exc
        final_raw = synth.text

    valid()
    final_context = runs.context(run_id)
    consumer_agent.require_evidence(runtime, caller, binding, final_context, trial=trial)
    return consumer_agent.final_answer(final_raw, final_context, language=language, question=question)


def execute_service(
    runtime: Any,
    caller: Any,
    qa: dict[str, Any],
    question: str,
    binding: ChatBinding,
    registration: Any,
    language: str,
    *,
    run_id: str,
    read_snapshot: Callable[[Any, str, str], dict[str, Any]] | None = None,
    list_orders: Callable[[Any], list[dict[str, Any]]] | None = None,
    model_caller: Callable[..., ToolChatResponse] | None = None,
) -> None:
    """正式 C 端聊天 ``engine == "native"`` 执行入口（由 ``consumer_chat_service.execute`` 分派）。"""
    store = runtime.dify_run_store
    try:
        require_pinned(runtime, caller, binding)
        native_wf_run_id = f"native:{run_id}"
        if not store.bind_workflow(run_id, workflow_run_id=native_wf_run_id, task_id=run_id):
            raise ValueError("workflow identity changed")
        answer = _run_tool_loop(
            runtime=runtime,
            caller=caller,
            binding=binding,
            run_id=run_id,
            qa_id=qa["qa_id"],
            question=question,
            language=language,
            registration=registration,
            trial=None,
            read_snapshot=read_snapshot,
            list_orders=list_orders,
            model_caller=model_caller,
        )
        if not store.store_snapshot(run_id, answer) or not store.succeed(run_id):
            raise ValueError("result could not be committed")
        require_pinned(runtime, caller, binding)
        stored = runtime.store.update_assistant_question(qa["qa_id"], status="completed", result=answer)
        runtime._complete_conversation_turn(
            registration.conversation_turn,
            question,
            answer,
            guarded=not stored,
            metadata=TurnCompletionMetadata(status_qa_id=qa["qa_id"]),
        )
    except Exception as exc:  # noqa: BLE001 - 收敛所有异常至稳定失败终态
        code = exc.code if isinstance(exc, ChatRunUnavailable) else "CHATFLOW_UNAVAILABLE"
        store.fail(
            run_id,
            code,
            str(exc).strip()[:200] if isinstance(exc, ChatRunUnavailable) else None,
        )
        runtime._release_conversation_turn(registration.conversation_turn)
        runtime.store.update_assistant_question(qa["qa_id"], status="failed", error_code=code)


@dataclass
class NativeConsumerTrial:
    """客户端原生客服草稿试运行载体（零 Dify，复用 ``trial-result`` / ``trial-cancel`` 通道）。"""

    route: Any
    content: dict[str, Any]
    question: str
    source: Any
    draft: bool = True
    authorize: Callable[[], None] | None = None
    candidate: Any = None
    binding: ChatBinding | None = None
    read_snapshot: Callable[[Any, str, str], dict[str, Any]] | None = None
    list_orders: Callable[[Any], list[dict[str, Any]]] | None = None
    model_caller: Callable[..., ToolChatResponse] | None = None

    def fingerprint(self) -> str:
        payload = {
            "engine": ENGINE_NATIVE,
            "app_id": self.route.app_id,
            "instruction": self.content.get("instruction", ""),
            "maximum_iterations": self.content.get("maximum_iterations", DEFAULT_MAX_ITERATIONS),
            "knowledge_base_ids": list(self.content.get("knowledge_base_ids") or []),
            "live_order_status": bool(self.content.get("live_order_status")),
            "live_billing_record": bool(self.content.get("live_billing_record")),
            "question": self.question,
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest()

    def require_current(self, settings: Any) -> None:
        if self.authorize is not None:
            self.authorize()
        row = SelfServiceStore(settings.database_file).app(self.route.app_id)
        if (
            row is None
            or row["tenant_id"] != self.route.tenant_id
            or row["entry"] != "consumer"
            or row["environment"] != self.route.environment
        ):
            raise ValueError("trial draft is no longer managed")

    def require_order(self, runtime: Any, scope: Any, order: str) -> None:
        runtime._require_chat_order_visible(scope, order)

    def execute(self, runtime: Any, trial_id: str, scope: Any, order: str, language: str) -> TrialResult:
        runs = runtime.dify_run_store
        run_id = "native_consumer_trial_" + secrets.token_hex(16)
        registration = _NativeTrialRegistration()
        runtime._qa_registrations[trial_id] = registration
        try:
            self.require_current(runtime.gateway_settings)
            self.binding = ChatBinding(
                environment=self.route.environment,
                tenant_id=self.route.tenant_id,
                entry="consumer",
                scenario=SCENARIO_CONSUMER_SERVICE,
                engine=ENGINE_NATIVE,
                app_id=self.route.app_id,
                workflow_id=NATIVE_WORKFLOW_ID,
                agent_id=getattr(self.route, "agent_id", ""),
                agent_version_no=int(getattr(self.route, "agent_version_no", 0) or 0),
                route_revision=int(getattr(self.route, "revision", 0) or 0),
                content_snapshot=self.content["content"],
                knowledge_base_ids=tuple(self.content.get("knowledge_base_ids") or ()),
                callback_version=6,
                live_order_status=bool(self.content.get("live_order_status")),
                live_billing_record=bool(self.content.get("live_billing_record")),
                native_config={
                    "instruction": str(self.content.get("instruction") or ""),
                    "opening_statement": str(self.content.get("opening_statement") or ""),
                    "suggested_questions": list(self.content.get("suggested_questions") or []),
                    "maximum_iterations": int(self.content.get("maximum_iterations", DEFAULT_MAX_ITERATIONS)),
                    "model": str(self.content.get("model") or ""),
                },
            )
            if order:
                self.require_order(runtime, scope, order)
            current_trial = runtime.store.get_standard_diagnosis(trial_id, scope.scope_fingerprint)
            if registration.cancelled or not current_trial or current_trial["status"] != "running":
                raise ChatRunUnavailable("CHATFLOW_CANCELLED", "trial cancelled")

            runs.issue_spec(
                DifyRunSpec(
                    run_id=run_id,
                    qa_id=trial_id,
                    scope_fingerprint=scope.scope_fingerprint,
                    scope_json=scope_to_json(scope),
                    binding_key=self.route.key,
                    order_no=order,
                    environment=self.route.environment,
                    tenant_id=scope.effective_tenant_id,
                    app_id=self.route.app_id,
                    workflow_id=NATIVE_WORKFLOW_ID,
                    grant_id="native",
                    kind="service_trial",
                    route_revision=int(getattr(self.route, "revision", 0) or 0),
                    binding_digest=binding_identity(self.binding),
                    language=language,
                    data_kind="agent",
                )
            )
            native_wf_run_id = f"native:{run_id}"
            if not runs.bind_workflow(run_id, workflow_run_id=native_wf_run_id, task_id=run_id):
                raise ValueError("trial run identity changed")
            consumer_agent.initialize(
                runtime,
                run_id,
                {
                    "history": [],
                    "selected_order": order,
                    "historical_results_are_not_current": True,
                },
            )
            answer = _run_tool_loop(
                runtime=runtime,
                caller=scope,
                binding=self.binding,
                run_id=run_id,
                qa_id=trial_id,
                question=self.question,
                language=language,
                registration=registration,
                trial=self,
                read_snapshot=self.read_snapshot,
                list_orders=self.list_orders,
                model_caller=self.model_caller,
            )
            if order:
                self.require_order(runtime, scope, order)
            self.require_current(runtime.gateway_settings)
            if not runs.store_snapshot(run_id, answer) or not runs.succeed(run_id):
                raise ValueError("trial result not stored")
            return TrialResult(
                "completed",
                {
                    "summary": "\n\n".join(b["text"] for b in answer["blocks"] if b.get("kind") == "text"),
                    "workflow_run_id": native_wf_run_id,
                    "task_id": run_id,
                    "workflow_id": NATIVE_WORKFLOW_ID,
                    "app_id": self.route.app_id,
                    "engine": ENGINE_NATIVE,
                    "draft_sha256": self.fingerprint(),
                    "source_app_id": self.route.app_id,
                    "managed_draft": self.draft,
                    "knowledge_base_ids": list(self.binding.knowledge_base_ids),
                    "callback_version": 6,
                },
                (),
                (),
                (),
                language,
            )
        except Exception as exc:
            code = exc.code if isinstance(exc, ChatRunUnavailable) else "trial_failed"
            runs.fail(run_id, code)
            raise
        finally:
            runtime._qa_registrations.pop(trial_id, None)
