"""中心受控原生智能体运行器 ``ScopedAgentRunner`` 与跨主机签名只读边界（ADR-0385）。

设计原则：
1. **严格单向无环（ADR-0339 / ADR-0384）**：本模块位于 ``execution/``，零导入
   ``onboarding``、``admin``、``gateway.{routers,gateway_api}``、``consumer`` 与 ``operator``；
   具体业务工具执行与响应渲染通过 ``ScopedToolExecutor`` / ``AnswerRenderer`` 协议由
   ``gateway/native_agent_runtime.py`` 装配注入。
2. **``TurnGuard`` 三点全程护航（防 TOCTOU）**：轮次启动前、每次模型请求前、每次工具调用
   前后、终局交付前均执行 ``cancel_check``、``guard.verify_active`` 与对象权限核验
   （``authorize_order`` / ``authorize_knowledge`` / ``authorize_evidence``），保留 ADR-0176
   原提问子串与候选单号守卫。
3. **严格有界预算**：C 端最多 8 次工具调用、管家端最多 12 轮模型迭代；超预算诚实拒绝，
   绝不幻觉或静默吞错。
4. **跨主机安全边界**：模型 API Key 永不离开中心控制面；本地环境进程内直调受控工具与
   确定性核算器，远端客户环境通过单一受控签名只读接口抽象（``RemoteToolClient`` /
   ``SignedRemoteToolExecutor``）取证，确保客户机数据库与 CPMS 凭据永不上交中心面。
5. **零 DDL 复用**：实时写入既有 ``agent_runs``（``issue_native``）与 ``assistant_qa_events``
   （``run_started`` / ``step_started`` / ``step_finished`` / ``message_delta`` / ``citations`` /
   ``message_done`` / ``run_failed`` / ``run_cancelled``）。
"""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from aiops_diagnostics.common.caller_location import CallerLocation
from aiops_diagnostics.common.config import ProviderConfig
from aiops_diagnostics.common.i18n import localized_pack
from aiops_diagnostics.common.model_request import (
    ModelRequestError,
    ModelTurnResult,
    ToolCall,
    chat_tool_step,
)
from aiops_diagnostics.common.redaction import contains_secret
from aiops_diagnostics.common.scalar_rules import format_stored_time, now_utc
from aiops_diagnostics.execution import remote_tool_protocol, runner_tool_guards
from aiops_diagnostics.execution.agent_runs import NATIVE_NODE_BUILD, NATIVE_NODE_ID, AgentRun, AgentRunStore
from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
from aiops_diagnostics.execution.remote_tool_protocol import (
    MAX_REMOTE_TOOL_RESPONSE_BYTES,
    HttpRemoteToolClient,
    RemoteToolClient,
    RemoteToolExecutor,
    SignedRemoteToolExecutor,
)
from aiops_diagnostics.execution.runner_tool_guards import (
    _SOFT_REFUSAL_CODES,
    MAX_TOOL_RESULT_CHARS,
    ScopedToolExecutor,
    ToolExecutionContext,
    ToolExecutionResult,
    _emit_event,
    _record_trace,
    _RunCancelled,
    _TurnState,
    _validate_and_authorize_tool_call,
    _verify_run_alive,
)
from aiops_diagnostics.execution.tool_catalog import ScopedToolDefinition, resolve_tools_for_spec
from aiops_diagnostics.execution.turn_guard import TurnGuard
from aiops_diagnostics.identity.scope_context import ScopeContext
from aiops_diagnostics.publication.agent_spec import (
    ENTRY_CONSUMER,
    ENTRY_OPERATOR,
    MAX_CONSUMER_STEPS,
    MAX_OPERATOR_STEPS,
    AgentSpec,
)

# 旧的具名导入入口也包括未列入 __all__ 的工具守卫与协议函数。
MAX_SCOPE_ENVELOPE_BYTES = remote_tool_protocol.MAX_SCOPE_ENVELOPE_BYTES
PAYLOAD_SIGNATURE_HEADER = remote_tool_protocol.PAYLOAD_SIGNATURE_HEADER
REMOTE_TOOL_TOKEN_EXPIRE_SECONDS = remote_tool_protocol.REMOTE_TOOL_TOKEN_EXPIRE_SECONDS
SCOPE_ENVELOPE_HEADER = remote_tool_protocol.SCOPE_ENVELOPE_HEADER
_coerce_hmac_secrets = remote_tool_protocol._coerce_hmac_secrets
build_remote_tool_payload_signature = remote_tool_protocol.build_remote_tool_payload_signature
decode_scope_envelope = remote_tool_protocol.decode_scope_envelope
encode_scope_envelope = remote_tool_protocol.encode_scope_envelope
verify_remote_tool_payload_signature = remote_tool_protocol.verify_remote_tool_payload_signature
_ARGUMENT_FORBIDDEN_CHARS = runner_tool_guards._ARGUMENT_FORBIDDEN_CHARS
_token_present_in_text = runner_tool_guards._token_present_in_text
_validate_operator_order_reference = runner_tool_guards._validate_operator_order_reference
_validate_question_substring_args = runner_tool_guards._validate_question_substring_args
_sanitize_summary_text = runner_tool_guards._sanitize_summary_text

#: 原生运行器缺省单步最大输出 token 上限（覆盖推理链与结构化回复合并预算）。
DEFAULT_MAX_OUTPUT_TOKENS = 8192
#: OpenAI Responses API（`/v1/responses`）将推理 token 与可见输出合并计入 `max_output_tokens`，
#: 为避免历史 Dify Chat Completions 遗留的小 `max_tokens`（如 1000）饿死推理模型，设置最小下限。
MIN_RESPONSES_MAX_OUTPUT_TOKENS = 8192

_BUDGET_REFUSAL_MESSAGES: dict[str, dict[str, str]] = {
    "zh": {
        "consumer": (
            "本轮查询已达到工具调用上限，未能继续核实更多信息。"
            "请告知具体订单号或聚焦单个问题后重试；未核实的记录不做猜测。"
        ),
        "operator": (
            "本轮排查已达到最大迭代上限，未能继续读取更多业务证据。"
            "请缩小问题范围、明确单笔订单号或分步提问；未核实的结论不做猜测。"
        ),
    },
    "zh-Hant": {
        "consumer": (
            "本輪查詢已達到工具呼叫上限，未能繼續核實更多資訊。"
            "請告知具體訂單號或聚焦單個問題後重試；未核實的記錄不做猜測。"
        ),
        "operator": (
            "本輪排查已達到最大疊代上限，未能繼續讀取更多業務證據。"
            "請縮小問題範圍、明確單筆訂單號或分步提問；未核實的結論不做猜測。"
        ),
    },
    "en": {
        "consumer": (
            "This turn reached the maximum tool-call budget before all details could be verified. "
            "Please share a specific order number or narrow the question and try again."
        ),
        "operator": (
            "This investigation reached the maximum reasoning iteration budget before gathering "
            "additional evidence. Please narrow the scope or specify a single order number."
        ),
    },
}

_CONSUMER_TOOL_TITLES: dict[str, dict[str, str]] = {
    "zh": {
        "knowledge": "检索已授权客服知识库",
        "orders": "读取本人最近订单列表",
        "status": "查询本人订单实时充电状态",
        "billing": "查询本人订单实时账务明细",
        "support": "读取官方人工客服指引",
        "nearby_sites": "查询附近充电站",
    },
    "zh-Hant": {
        "knowledge": "檢索已授權客服知識庫",
        "orders": "讀取本人最近訂單列表",
        "status": "查詢本人訂單即時充電狀態",
        "billing": "查詢本人訂單即時帳務明細",
        "support": "讀取官方人工客服指引",
        "nearby_sites": "查詢附近充電站",
    },
    "en": {
        "knowledge": "Search authorized knowledge base",
        "orders": "List recent own orders",
        "status": "Read live order charging status",
        "billing": "Read live order billing record",
        "support": "Read official support guidance",
        "nearby_sites": "Find nearby charging sites",
    },
}


@dataclass(frozen=True, slots=True)
class RunnerResult:
    """``ScopedAgentRunner.run`` 的结构化终局结果。"""

    status: str  # "completed" | "cancelled" | "failed"
    answer: dict[str, Any] | None
    raw_answer: str
    tool_calls_made: int
    iterations: int
    budget_exhausted: bool = False
    delivery_mode: str = "diagnosis"
    error_code: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    tool_records: tuple[dict[str, Any], ...] = ()
    usage: dict[str, int] = field(default_factory=dict)
    elapsed_ms: int = 0
    bound_order_no: str = ""


class ScopedAgentRunner:
    """双端统一、全程由 ``TurnGuard`` 护航的中心原生工具循环执行器（ADR-0385）。"""

    def __init__(
        self,
        *,
        spec: AgentSpec,
        provider: ProviderConfig,
        api_key: str,
        guard: TurnGuard,
        tool_executor: ScopedToolExecutor,
        model_step: Callable[..., ModelTurnResult] = chat_tool_step,
        answer_renderer: Callable[..., dict[str, Any]] | None = None,
        secret_values: Sequence[str] = (),
        question_argument_validator: Callable[[str, dict[str, Any], ToolExecutionContext], dict[str, Any]]
        | None = None,
        deterministic_verifier: Callable[[str, dict[str, Any], ToolExecutionContext], None] | None = None,
        step_title_resolver: Callable[[str, str], str] | None = None,
    ) -> None:
        spec.validate()
        self.spec = spec
        self.provider = provider
        self.api_key = api_key
        self.guard = guard
        self.tool_executor = tool_executor
        self.model_step = model_step
        self.answer_renderer = answer_renderer
        self._secrets: tuple[str, ...] = tuple(
            value for value in (api_key, *secret_values) if isinstance(value, str) and value
        )
        self._question_argument_validator = question_argument_validator
        self._deterministic_verifier = deterministic_verifier
        self._step_title_resolver = step_title_resolver

    def _tool_title(self, tool_name: str, language: str) -> str:
        if self._step_title_resolver is not None:
            resolved = self._step_title_resolver(tool_name, language)
            if resolved:
                return resolved
        if self.spec.entry == ENTRY_CONSUMER:
            pack = localized_pack(_CONSUMER_TOOL_TITLES, language)
            return pack.get(tool_name, tool_name)
        return tool_name

    def _budget_refusal(self, language: str) -> str:
        pack = localized_pack(_BUDGET_REFUSAL_MESSAGES, language)
        return pack[self.spec.entry]

    @staticmethod
    def _is_cancelled(cancel_check: Callable[[], bool] | None) -> bool:
        return bool(cancel_check is not None and cancel_check())

    _verify_run_alive = staticmethod(_verify_run_alive)
    _record_trace = staticmethod(_record_trace)
    _emit_event = staticmethod(_emit_event)

    def _build_initial_messages(
        self,
        *,
        question: str,
        language: str,
        selected_order: str,
        active_order: str,
        history_messages: Sequence[Mapping[str, Any]],
        conversation_context: Mapping[str, Any] | None,
        attachments: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = [{"role": "system", "content": self.spec.system_prompt}]
        for item in history_messages:
            role = str(item.get("role") or "")
            if role in {"user", "assistant"}:
                messages.append({"role": role, "content": str(item.get("content") or "")})
        if self.spec.entry == ENTRY_OPERATOR:
            user_payload: dict[str, Any] = {
                "question": question,
                "page_selected_order": selected_order,
                "conversation_order": active_order,
                "language": language,
                "current_time": format_stored_time(now_utc()),
                "history_is_previous_observation": True,
            }
            if attachments:
                user_payload["attachments"] = [
                    {
                        "file_id": str(att.get("file_id") or ""),
                        "file_name": str(att.get("file_name") or ""),
                        "extracted_text": str(att.get("extracted_text") or "")[:4000],
                    }
                    for att in attachments
                ]
            messages.append({"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)})
        else:
            context_json = json.dumps(conversation_context or {}, ensure_ascii=False)
            user_content = (
                f"当前问题：{question}\n"
                f"回答语言：{language}\n"
                f"已授权历史（仅作上下文，不是当前事实）：{context_json}"
            )
            messages.append({"role": "user", "content": user_content})
        return messages

    def _validate_and_authorize_tool_call(
        self,
        *,
        definition: ScopedToolDefinition,
        arguments: dict[str, Any],
        exec_ctx: ToolExecutionContext,
        reference_text: str,
        observed_orders: Sequence[str] = (),
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """工具调用前守卫：``TurnGuard`` + ADR-0176 原提问/候选单号校验 + 对象级鉴权。"""
        return _validate_and_authorize_tool_call(
            spec=self.spec,
            guard=self.guard,
            question_argument_validator=self._question_argument_validator,
            definition=definition,
            arguments=arguments,
            exec_ctx=exec_ctx,
            reference_text=reference_text,
            observed_orders=observed_orders,
        )

    def run(
        self,
        *,
        runtime: Any,
        caller: ScopeContext,
        run: AgentRun | None,
        qa_id: str,
        question: str,
        language: str = "zh",
        selected_order: str = "",
        active_order: str = "",
        history_messages: Sequence[Mapping[str, Any]] = (),
        conversation_context: Mapping[str, Any] | None = None,
        attachments: Sequence[Mapping[str, Any]] = (),
        qa_events: Any = None,
        agent_run_store: AgentRunStore | None = None,
        cancel_check: Callable[[], bool] | None = None,
        emit_run_started: bool = True,
        agent_brief: Mapping[str, Any] | None = None,
        conversation_id: str | None = None,
        turn_no: int | None = None,
        attempt_no: int = 1,
        started_at_iso: str = "",
        history_runs: Sequence[str] = (),
        observed_orders: Sequence[str] = (),
        caller_location: CallerLocation | None = None,
    ) -> RunnerResult:
        """执行完整受控工具循环，实时落轨迹与 SSE 事件，并在交付前做全量权限复核。"""
        state = _TurnState(
            spec=self.spec,
            guard=self.guard,
            caller=caller,
            runtime=runtime,
            run=run,
            store=agent_run_store,
            qa_id=qa_id,
            qa_events=qa_events,
            cancel_check=cancel_check,
            question=question,
            language=language,
            selected_order=selected_order,
            active_order=active_order,
            attachments=attachments,
            caller_location=caller_location,
        )
        state.load_references(conversation_context)
        try:
            state.check_cancelled()
            state.verify_active()
            resolved_tools = resolve_tools_for_spec(self.spec)
            allowed_by_name = {item.name: item for item in resolved_tools}
            openai_tools = [item.to_openai_tool() for item in resolved_tools]

            if emit_run_started and qa_events is not None and qa_id:
                self._emit_event(
                    qa_events,
                    qa_id,
                    "run_started",
                    {
                        "qa_id": qa_id,
                        "conversation_id": conversation_id,
                        "turn_no": turn_no,
                        "attempt_no": max(1, int(attempt_no)),
                        "agent": dict(agent_brief) if agent_brief else {"agent_id": self.spec.entry},
                        "started_at": started_at_iso or format_stored_time(now_utc()),
                    },
                )

            messages = self._build_initial_messages(
                question=question,
                language=language,
                selected_order=selected_order,
                active_order=active_order,
                history_messages=history_messages,
                conversation_context=conversation_context,
                attachments=attachments,
            )
            raw_answer = self._model_loop(state, messages, allowed_by_name, openai_tools, observed_orders)
            rendered = self._render_answer(state, raw_answer, conversation_context)
            return self._complete(state, raw_answer, rendered, history_runs)
        except _RunCancelled:
            return self._finish_interrupted(state, "cancelled", "RUN_CANCELLED")
        except ModelRequestError as exc:
            if exc.reason == "cancelled":
                return self._finish_interrupted(state, "cancelled", "RUN_CANCELLED")
            code = (
                "MODEL_QUOTA_EXHAUSTED"
                if exc.reason == "quota_exhausted"
                else "MODEL_AUTH_REJECTED"
                if exc.reason == "auth_rejected"
                else "MODEL_UNAVAILABLE"
            )
            return self._finish_interrupted(state, "failed", code, retryable=exc.retryable)
        except ChatRunUnavailable as exc:
            return self._finish_interrupted(state, "failed", exc.code, retryable=exc.retryable)
        except Exception:  # noqa: BLE001 - 任何未预期异常必须收敛为终态，绝不静默逃逸
            return self._finish_interrupted(state, "failed", "NATIVE_AGENT_FAILED", retryable=False)

    def _model_options(self) -> dict[str, Any]:
        raw_max_tokens = self.spec.model_options.get("max_tokens")
        configured_max = (
            int(raw_max_tokens)
            if isinstance(raw_max_tokens, int) and not isinstance(raw_max_tokens, bool) and raw_max_tokens > 0
            else DEFAULT_MAX_OUTPUT_TOKENS
        )
        max_tokens = (
            max(configured_max, MIN_RESPONSES_MAX_OUTPUT_TOKENS)
            if getattr(self.provider, "wire_api", "") == "responses"
            else configured_max
        )
        options = {
            "max_output_tokens": max_tokens,
            "temperature": self.spec.model_options.get("temperature"),
            "reasoning_effort": self.spec.model_options.get("reasoning_effort"),
        }
        for key in ("top_p", "seed"):
            if self.spec.model_options.get(key) is not None:
                options[key] = self.spec.model_options[key]
        if self.spec.model_options.get("stop_sequences"):
            options["stop_sequences"] = self.spec.model_options["stop_sequences"]
        return options

    def _model_loop(
        self,
        state: _TurnState,
        messages: list[dict[str, Any]],
        allowed_by_name: Mapping[str, ScopedToolDefinition],
        openai_tools: list[dict[str, Any]],
        observed_orders: Sequence[str],
    ) -> str:
        max_tool_calls = (
            min(self.spec.max_steps, MAX_CONSUMER_STEPS)
            if self.spec.entry == ENTRY_CONSUMER
            else MAX_OPERATOR_STEPS * 4
        )
        max_iterations = (
            min(self.spec.max_steps, MAX_CONSUMER_STEPS) + 2
            if self.spec.entry == ENTRY_CONSUMER
            else min(self.spec.max_steps, MAX_OPERATOR_STEPS)
        )
        options = self._model_options()
        chunk_counter = 0

        def on_delta(piece: str) -> None:
            nonlocal chunk_counter
            if not piece:
                return
            if contains_secret(piece, self._secrets):
                raise ChatRunUnavailable("SECRET_IN_STREAM", "模型输出包含受保护凭据", http_status=403)
            chunk_counter += 1
            elapsed_ms = max(0, int((time.monotonic() - state.started) * 1000))
            state.emit(
                "message_delta", {"delta": piece, "elapsed_ms": elapsed_ms, "chunk_index": chunk_counter}
            )

        while state.iterations < max_iterations:
            state.check_cancelled()
            state.verify_active()
            state.iterations += 1
            step_tools = (
                openai_tools
                if self.spec.entry != ENTRY_CONSUMER or state.tool_calls_made < max_tool_calls
                else []
            )
            turn = self.model_step(
                provider=self.provider,
                api_key=self.api_key,
                messages=messages,
                tools=step_tools,
                model=self.spec.model,
                on_delta=on_delta if state.qa_events is not None and state.qa_id else None,
                cancel_check=state.cancel_check,
                **options,
            )
            for key, value in turn.usage.items():
                state.usage[key] = state.usage.get(key, 0) + value
            if turn.finish_reason in {"length", "max_output_tokens", "incomplete"}:
                raise ChatRunUnavailable(
                    "MODEL_OUTPUT_TRUNCATED",
                    "模型输出达到长度上限被截断，已拒绝交付不完整答复",
                    http_status=502,
                    retryable=True,
                )
            if not turn.tool_calls:
                if answer := turn.content.strip():
                    return answer
                break
            messages.append(
                {
                    "role": "assistant",
                    "content": turn.content or "",
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {"name": tc.name, "arguments": tc.arguments_json},
                        }
                        for tc in turn.tool_calls
                    ],
                }
            )
            for call in turn.tool_calls:
                state.check_cancelled()
                if self.spec.entry == ENTRY_CONSUMER and state.tool_calls_made >= max_tool_calls:
                    state.budget_exhausted = True
                    content = json.dumps(
                        {
                            "status": "refused",
                            "code": "TOOL_BUDGET_EXHAUSTED",
                            "message": "本轮工具调用次数已达上限，请仅基于已核实证据作答或诚实拒绝",
                        },
                        ensure_ascii=False,
                    )
                else:
                    state.verify_active()
                    content = self._execute_tool_call(
                        state, call, allowed_by_name.get(call.name), observed_orders
                    )
                messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
            if state.budget_exhausted:
                break
        state.budget_exhausted = True
        return self._budget_refusal(state.language)

    def _execute_tool_call(
        self,
        state: _TurnState,
        call: ToolCall,
        definition: ScopedToolDefinition | None,
        observed_orders: Sequence[str],
    ) -> str:
        def refuse(code: str, message: str) -> str:
            refusal = {"status": "refused", "code": code, "message": message}
            state.tool_calls_made += 1
            state.tool_records.append({"tool": call.name, "arguments": {}, "result": refusal})
            return json.dumps(refusal, ensure_ascii=False)

        if definition is None:
            return refuse("TOOL_NOT_ALLOWED", f"工具 {call.name} 未在当前入口授权白名单内")
        try:
            args = call.parsed_arguments()
        except ValueError as exc:
            return refuse("INVALID_TOOL_ARGUMENTS", str(exc))

        context = state.tool_context()
        try:
            args, refusal = self._validate_and_authorize_tool_call(
                definition=definition,
                arguments=args,
                exec_ctx=context,
                reference_text=state.reference_text,
                observed_orders=observed_orders,
            )
        except ChatRunUnavailable as exc:
            if exc.code not in _SOFT_REFUSAL_CODES:
                raise
            refusal = {"status": "refused", "code": exc.code, "message": str(exc)}

        return state.execute_step(call, args, refusal, context, self._tool_title, self.tool_executor)

    def _render_answer(
        self, state: _TurnState, raw_answer: str, conversation_context: Mapping[str, Any] | None
    ) -> dict[str, Any]:
        state.check_cancelled()
        if contains_secret(raw_answer, self._secrets):
            raise ChatRunUnavailable("SECRET_IN_ANSWER", "最终回答包含受保护凭据", http_status=403)
        state.verify_active()
        conv_ctx = dict(conversation_context or {})
        if state.selected_order and not conv_ctx.get("selected_order"):
            conv_ctx["selected_order"] = state.selected_order
        evidence_context = {
            "mode": "native",
            "entry": self.spec.entry,
            "conversation": conv_ctx,
            "calls": list(state.tool_records),
            "evidence": state.evidence,
            "attachments": [dict(item) for item in state.attachments],
            "bound_order": state.bound_order,
            "budget_exhausted": state.budget_exhausted,
        }
        self.guard.authorize_evidence(
            state.runtime,
            evidence_context,
            referenced_orders=sorted(state.referenced_orders),
            used_knowledge=state.used_knowledge,
        )
        final_ctx = state.tool_context()
        if self._deterministic_verifier is not None:
            self._deterministic_verifier(raw_answer, evidence_context, final_ctx)
        if self.answer_renderer is not None:
            return self.answer_renderer(
                raw_answer, evidence_context, language=state.language, question=state.question
            )
        return {
            "blocks": [{"kind": "text", "text": raw_answer}],
            "citations": [],
            "retrieval_status": "found" if state.used_knowledge else "not_found",
        }

    def _complete(
        self, state: _TurnState, raw_answer: str, rendered: dict[str, Any], history_runs: Sequence[str]
    ) -> RunnerResult:
        state.check_cancelled()
        state.verify_active()
        delivery_mode = "budget_refused" if state.budget_exhausted else "diagnosis"
        if state.store is not None and state.run is not None:
            snapshot_payload: dict[str, Any] = {
                "answer": raw_answer,
                "entry": self.spec.entry,
                "trial": bool(self.guard.is_trial),
                "evidence": state.evidence,
                "evidence_index": [{"tool": name} for name in state.evidence],
                "attachments": [dict(item) for item in state.attachments],
                "calls": list(state.tool_records),
                "referenced_orders": sorted(state.referenced_orders),
                "used_knowledge": bool(state.used_knowledge),
                "language": state.language,
                "delivery_mode": delivery_mode,
                "budget_exhausted": state.budget_exhausted,
                "rendered_result": rendered,
                "agent_spec_fingerprint": self.spec.fingerprint(),
                "history_runs": list(history_runs),
            }
            if not state.store.complete(
                state.run.run_id,
                snapshot=snapshot_payload,
                actual_node_id=NATIVE_NODE_ID,
                node_build=NATIVE_NODE_BUILD,
            ):
                raise ChatRunUnavailable("AGENT_RUN_NOT_ACTIVE", "运行结果无法落库", http_status=403)
            verdict, _ = state.store.complete_loop(
                state.run.run_id,
                observed_agent_version=state.run.expected_agent_version,
                actual_node_id=NATIVE_NODE_ID,
            )
            if verdict not in {"completed", "already_completed"}:
                raise ChatRunUnavailable("AGENT_RUN_NOT_ACTIVE", "运行终局被拒绝", http_status=403)
        elapsed_ms = state.trace(
            "completed", "succeeded", detail="budget_exhausted" if state.budget_exhausted else None
        )
        self._emit_completion(state, elapsed_ms, rendered, delivery_mode)
        return self._result(
            state,
            "completed",
            elapsed_ms,
            answer=rendered,
            raw_answer=raw_answer,
            delivery_mode=delivery_mode,
        )

    @staticmethod
    def _emit_completion(
        state: _TurnState, elapsed_ms: int, rendered: dict[str, Any], delivery_mode: str
    ) -> None:
        qa_id, qa_events = state.qa_id, state.qa_events
        citations = list((rendered or {}).get("citations") or [])
        if qa_events is not None and qa_id:
            closing_events: list[tuple[str, dict[str, Any]]] = []
            final_text = "\n\n".join(
                str(b.get("text") or "")
                for b in (rendered or {}).get("blocks", [])
                if isinstance(b, Mapping) and b.get("kind") == "text"
            )
            with contextlib.suppress(Exception):
                if (
                    qa_events.has_delta_events(qa_id)
                    and qa_events.streamed_text(qa_id).strip() != final_text.strip()
                ):
                    closing_events.append(
                        (
                            "message_replace",
                            {
                                "delivery_mode": delivery_mode,
                                "blocks": list((rendered or {}).get("blocks") or []),
                                "notice": "已按终局核验结果更新最终回答内容。",
                            },
                        )
                    )
            if citations:
                closing_events.append(("citations", {"citations": citations}))
            closing_events.append(
                (
                    "message_done",
                    {
                        "status": "completed",
                        "elapsed_ms": elapsed_ms,
                        "delivery_mode": delivery_mode,
                        "reasoning_duration_ms": elapsed_ms,
                        "step_count": state.step_counter,
                        "citation_count": len(citations),
                        "result": rendered,
                    },
                )
            )
            with contextlib.suppress(Exception):
                qa_events.append_many(qa_id, closing_events)

    def _finish_interrupted(
        self, state: _TurnState, status: str, code: str, *, retryable: bool = False
    ) -> RunnerResult:
        cancelled = status == "cancelled"
        elapsed_ms = state.trace(status, status, detail=None if cancelled else code)
        if state.store is not None and state.run is not None:
            with contextlib.suppress(Exception):
                if cancelled:
                    state.store.revoke(state.run.run_id, "cancelled_by_caller")
                elif not state.store.fail(state.run.run_id, code):
                    state.store.refuse(state.run.run_id, code)
        events, qa_id = state.qa_events, state.qa_id
        if events is not None and qa_id:
            with contextlib.suppress(Exception):
                if not events.has_terminal_event(qa_id):
                    payload = {"status": status, "elapsed_ms": elapsed_ms}
                    if not cancelled:
                        payload["error"] = {"code": code, "message": code, "retryable": retryable}
                    events.append(qa_id, f"run_{status}", payload)
                # 终态先于清理，确保续传游标始终能读到终态。
                if hasattr(events, "purge_streamed_deltas"):
                    events.purge_streamed_deltas(qa_id)
        return self._result(state, status, elapsed_ms, error_code=code)

    @staticmethod
    def _result(
        state: _TurnState,
        status: str,
        elapsed_ms: int,
        *,
        answer: dict[str, Any] | None = None,
        raw_answer: str = "",
        error_code: str | None = None,
        delivery_mode: str = "diagnosis",
    ) -> RunnerResult:
        return RunnerResult(
            status=status,
            answer=answer,
            raw_answer=raw_answer,
            tool_calls_made=state.tool_calls_made,
            iterations=state.iterations,
            budget_exhausted=state.budget_exhausted,
            delivery_mode=delivery_mode,
            error_code=error_code,
            evidence=state.evidence,
            tool_records=tuple(state.tool_records),
            usage=state.usage,
            elapsed_ms=elapsed_ms,
            bound_order_no=state.bound_order,
        )


__all__ = [
    "MAX_REMOTE_TOOL_RESPONSE_BYTES",
    "MAX_TOOL_RESULT_CHARS",
    "HttpRemoteToolClient",
    "RemoteToolClient",
    "RemoteToolExecutor",
    "RunnerResult",
    "ScopedAgentRunner",
    "ScopedToolExecutor",
    "SignedRemoteToolExecutor",
    "ToolExecutionContext",
    "ToolExecutionResult",
]
