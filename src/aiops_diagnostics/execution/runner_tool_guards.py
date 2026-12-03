"""一次原生问答内的工具执行、参数约束与对象权限复核。"""

from __future__ import annotations

import contextlib
import json
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from aiops_diagnostics.common.caller_location import (
    STATUS_GRANTED,
    STATUS_PERMISSION_NOT_GRANTED,
    CallerLocation,
)
from aiops_diagnostics.common.model_request import ToolCall
from aiops_diagnostics.common.redaction import redact_text
from aiops_diagnostics.common.scalar_rules import format_stored_time, now_utc
from aiops_diagnostics.execution.agent_runs import RUNNING, AgentRun, AgentRunStore
from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
from aiops_diagnostics.execution.run_deliverability import expired
from aiops_diagnostics.execution.tool_catalog import ScopedToolDefinition
from aiops_diagnostics.execution.turn_guard import TurnGuard
from aiops_diagnostics.identity.order_identity import is_order_identifier
from aiops_diagnostics.identity.scope_context import ScopeContext
from aiops_diagnostics.publication.agent_spec import ENTRY_CONSUMER, AgentSpec

#: 单次工具返回回喂给模型的最大文本字符数，防止上下文爆炸。
MAX_TOOL_RESULT_CHARS = 32_000
#: ADR-0176 禁止出现在非订单自由参数中的危险字符。
_ARGUMENT_FORBIDDEN_CHARS = ("%", "_", "\\", "\r", "\n")


def _token_present_in_text(token: str, text: str) -> bool:
    """检查 ``token`` 是否以完整标识符边界出现在 ``text`` 中（无正则量词字面量）。"""
    if not token or not text:
        return False
    start = 0
    token_len = len(token)
    text_len = len(text)
    while True:
        idx = text.find(token, start)
        if idx < 0:
            return False
        left_ok = idx == 0 or not (
            text[idx - 1].isascii() and (text[idx - 1].isalnum() or text[idx - 1] in "_-")
        )
        right_pos = idx + token_len
        right_ok = right_pos >= text_len or not (
            text[right_pos].isascii() and (text[right_pos].isalnum() or text[right_pos] in "_-")
        )
        if left_ok and right_ok:
            return True
        start = idx + 1


def _validate_operator_order_reference(
    order_no: str,
    *,
    reference_text: str,
    selected_order: str,
    active_order: str,
    bound_order: str,
    observed_orders: Sequence[str] = (),
) -> str:
    """ADR-0176 管家候选订单号守卫：只能使用用户原话、附件、页面选中、会话已确认或前轮离线唯一观测订单号。"""
    unique_observed = tuple(dict.fromkeys(str(v).strip() for v in observed_orders if str(v).strip()))
    single_observed = unique_observed[0] if len(unique_observed) == 1 else ""
    candidate = (order_no or selected_order or bound_order or active_order or single_observed).strip()
    if not candidate or not is_order_identifier(candidate):
        raise ChatRunUnavailable(
            "OPERATOR_ORDER_REQUIRED", "缺少订单号；请向用户确认要查询的订单后再调用", http_status=400
        )
    allowed_known = {val for val in (selected_order, active_order, bound_order, single_observed) if val}
    if candidate not in allowed_known and not _token_present_in_text(candidate, reference_text):
        raise ChatRunUnavailable(
            "OPERATOR_ORDER_NOT_REFERENCED",
            "只能查询用户本句提到或已选定的订单；请向用户确认订单号",
            http_status=400,
        )
    if selected_order and candidate != selected_order:
        raise ChatRunUnavailable(
            "OPERATOR_ORDER_CONFLICT",
            "每轮只能查询一笔订单；与当前选定订单不一致",
            http_status=400,
        )
    if bound_order and candidate != bound_order:
        raise ChatRunUnavailable(
            "OPERATOR_ORDER_CONFLICT",
            "每轮只能查询一笔订单；不能切换至其他订单",
            http_status=400,
        )
    return candidate


def _validate_question_substring_args(
    tool_name: str,
    arguments: Mapping[str, Any],
    reference_text: str,
) -> dict[str, Any]:
    """ADR-0176 非订单参数的原提问子串防注入守卫。"""
    cleaned: dict[str, Any] = {}
    for key, value in arguments.items():
        if key == "order_no":
            if value not in (None, ""):
                cleaned[key] = str(value).strip()
            continue
        if isinstance(value, list):
            if len(value) > 4:
                raise ChatRunUnavailable(
                    "OPERATOR_TOOL_ARGUMENTS_INVALID", "工具列表参数超过上限", http_status=400
                )
            terms: list[str] = []
            for item in value:
                if (
                    not isinstance(item, str)
                    or not item.strip()
                    or len(item) > 80
                    or any(ch in item for ch in _ARGUMENT_FORBIDDEN_CHARS)
                    or item.strip() not in reference_text
                ):
                    raise ChatRunUnavailable(
                        "OPERATOR_TOOL_ARGUMENTS_INVALID",
                        "工具参数值必须来自用户原话，不能猜测或包含非法字符",
                        http_status=400,
                    )
                if item.strip() not in terms:
                    terms.append(item.strip())
            cleaned[key] = terms
            continue
        if isinstance(value, str):
            text = value.strip()
            if not text:
                continue
            allow_underscore = (tool_name == "cpms_station_plan" and key == "timezone") or (
                tool_name == "cpms_device_offline" and key in {"device", "site_id"}
            )
            forbidden = tuple(ch for ch in _ARGUMENT_FORBIDDEN_CHARS if not (allow_underscore and ch == "_"))
            if len(text) > 80 or any(ch in text for ch in forbidden):
                raise ChatRunUnavailable(
                    "OPERATOR_TOOL_ARGUMENTS_INVALID", "工具参数包含禁止字符或超长", http_status=400
                )
            if tool_name == "cpms_site_search" and text not in reference_text:
                raise ChatRunUnavailable(
                    "OPERATOR_TOOL_ARGUMENTS_INVALID",
                    "站点搜索关键词必须来自用户原话",
                    http_status=400,
                )
            cleaned[key] = text
            continue
        raise ChatRunUnavailable("OPERATOR_TOOL_ARGUMENTS_INVALID", "不支持的工具参数类型", http_status=400)
    return cleaned


def _sanitize_summary_text(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = redact_text(str(value)).replace("{", "").replace("}", "").replace("\r", " ").replace("\n", " ")
    cleaned = " ".join(cleaned.split()).strip()
    return cleaned[:120] if cleaned else None


@dataclass(frozen=True, slots=True)
class ToolExecutionContext:
    """传给 ``ScopedToolExecutor.execute`` 的单次受控工具调用上下文。"""

    caller: ScopeContext
    spec: AgentSpec
    run_id: str
    qa_id: str
    environment: str
    question: str
    language: str
    selected_order: str
    active_order: str
    bound_order: str
    runtime: Any
    guard: TurnGuard
    attachments: tuple[dict[str, Any], ...] = ()
    run: AgentRun | None = None
    caller_location: CallerLocation | None = None


@dataclass(frozen=True, slots=True)
class ToolExecutionResult:
    """受控只读工具的一次结构化执行结果。"""

    tool_name: str
    status: str  # "found" | "not_found" | "refused" | "unavailable" | "limited"
    payload: dict[str, Any]
    order_ids: tuple[str, ...] = ()
    station_ids: tuple[str, ...] = ()
    summary_fields: dict[str, Any] = field(default_factory=dict)
    evidence_entry: dict[str, Any] | None = None
    sources: tuple[dict[str, Any], ...] = ()
    refusal_code: str = ""
    bound_order_no: str = ""


@runtime_checkable
class ScopedToolExecutor(Protocol):
    """受控只读工具执行器协议（本地进程内直调与远端单跳签名只读代理统一接缝）。"""

    def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        context: ToolExecutionContext,
    ) -> ToolExecutionResult: ...


class GuardHeldLocation(ABC):
    """守卫持有本轮定位时可只回答授权状态，不将坐标交给运行器。"""

    @abstractmethod
    def nearby_location_status(self) -> str: ...


def _validate_and_authorize_tool_call(
    *,
    spec: AgentSpec,
    guard: TurnGuard,
    question_argument_validator: Callable[[str, dict[str, Any], ToolExecutionContext], dict[str, Any]] | None,
    definition: ScopedToolDefinition,
    arguments: dict[str, Any],
    exec_ctx: ToolExecutionContext,
    reference_text: str,
    observed_orders: Sequence[str] = (),
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """工具调用前守卫：``TurnGuard`` + ADR-0176 原提问/候选单号校验 + 对象级鉴权。"""
    tool_name = definition.name
    if spec.entry == ENTRY_CONSUMER:
        order_no = str(arguments.get("order_no") or "").strip()
        if tool_name in {"orders", "status", "billing"}:
            refusal = guard.validate_tool_request(exec_ctx.run, tool_name, order_no)
            if refusal is not None:
                return arguments, refusal
        if tool_name == "knowledge":
            guard.authorize_knowledge(exec_ctx.runtime)
            query = str(arguments.get("query") or "").strip()
            if not query or len(query) > 2000:
                return arguments, {
                    "status": "refused",
                    "code": "INVALID_QUERY",
                    "message": "请提供具体检索问题",
                }
            return {"query": query}, None
        if tool_name in {"status", "billing"}:
            if not order_no:
                return arguments, {
                    "status": "refused",
                    "code": "CONSUMER_ORDER_REQUIRED",
                    "message": "请先确认订单或查询本人最近订单",
                }
            if not is_order_identifier(order_no):
                return arguments, {
                    "status": "refused",
                    "code": "CONSUMER_ORDER_REQUIRED",
                    "message": "订单号格式不正确",
                }
            guard.authorize_order(exec_ctx.runtime, order_no)
            return {"order_no": order_no}, None
        if tool_name == "nearby_sites":
            if arguments.keys() - {"limit", "radius_km", "name", "address"}:
                raise ChatRunUnavailable("SITES_INVALID_QUERY", "含不支持的站场查询条件", http_status=400)
            if "limit" in arguments:
                limit = arguments["limit"]
                if type(limit) is not int or not 1 <= limit <= 10:
                    raise ChatRunUnavailable("SITES_LIMIT_REJECTED", "站场数量须为 1 至 10", http_status=400)
            if "radius_km" in arguments:
                radius = arguments["radius_km"]
                if type(radius) not in (int, float) or not 0 < radius <= 200:
                    raise ChatRunUnavailable("SITES_INVALID_QUERY", "查询半径无效", http_status=400)
            for key in ("name", "address"):
                if key in arguments:
                    value = arguments[key]
                    if (
                        not isinstance(value, str)
                        or len(value) > 80
                        or any(ch in value for ch in _ARGUMENT_FORBIDDEN_CHARS)
                    ):
                        raise ChatRunUnavailable("SITES_INVALID_QUERY", "站场筛选条件无效", http_status=400)
            location = exec_ctx.caller_location
            if location is None and isinstance(guard, GuardHeldLocation):
                status = guard.nearby_location_status()
            else:
                status = location.status if location is not None else STATUS_PERMISSION_NOT_GRANTED
            if status == STATUS_PERMISSION_NOT_GRANTED:
                raise ChatRunUnavailable("LOCATION_PERMISSION_REQUIRED", "请先授权定位", http_status=400)
            if status != STATUS_GRANTED:
                raise ChatRunUnavailable("INVALID_LOCATION", "当前位置无效", http_status=400)
            return arguments, None
        if tool_name in {"orders", "support"}:
            return {}, None
        return arguments, None

    # entry == ENTRY_OPERATOR
    if question_argument_validator is not None:
        cleaned = question_argument_validator(tool_name, arguments, exec_ctx)
    else:
        cleaned = _validate_question_substring_args(tool_name, arguments, reference_text)
        if definition.requires_order and tool_name not in {
            "cpms_order_amount_check",
            "cpms_order_process_stats",
            "cpms_order_settlement_check",
        }:
            candidate = _validate_operator_order_reference(
                str(cleaned.get("order_no") or ""),
                reference_text=reference_text,
                selected_order=exec_ctx.selected_order,
                active_order=exec_ctx.active_order,
                bound_order=exec_ctx.bound_order,
                observed_orders=observed_orders,
            )
            cleaned = {**cleaned, "order_no": candidate}
    if cleaned.get("order_no"):
        guard.authorize_order(exec_ctx.runtime, str(cleaned["order_no"]))
    return cleaned, None


def _verify_run_alive(
    agent_run_store: AgentRunStore | None,
    run: AgentRun | None,
) -> AgentRun | None:
    if agent_run_store is None or run is None:
        return run
    latest = agent_run_store.get(run.run_id)
    if latest is None or latest.state != RUNNING or expired(latest):
        raise ChatRunUnavailable("AGENT_RUN_NOT_ACTIVE", "运行已结束、被撤回或已过期", http_status=403)
    return latest


def _record_trace(
    agent_run_store: AgentRunStore | None,
    run: AgentRun | None,
    *,
    started_monotonic: float,
    phase: str,
    status: str,
    tool: str | None = None,
    duration_ms: float | None = None,
    detail: str | None = None,
) -> int:
    elapsed_ms = max(0, int((time.monotonic() - started_monotonic) * 1000))
    if agent_run_store is None or run is None:
        return elapsed_ms
    event: dict[str, Any] = {
        "phase": phase,
        "status": status,
        "at": format_stored_time(now_utc()),
        "elapsed_ms": elapsed_ms,
    }
    if tool:
        event["tool"] = tool
    if duration_ms is not None:
        event["duration_ms"] = max(0, int(duration_ms))
    if detail:
        event["detail"] = str(detail)[:64]
    with contextlib.suppress(Exception):
        agent_run_store.record_trace(run.run_id, event)
    return elapsed_ms


def _emit_event(qa_events: Any, qa_id: str, event_type: str, payload: dict[str, Any]) -> None:
    if qa_events is None or not qa_id:
        return
    with contextlib.suppress(Exception):
        qa_events.append(qa_id, event_type, payload)


class _RunCancelled(Exception):
    """调用方已撤销本轮；仅运行器负责写入终态。"""


@dataclass(kw_only=True, slots=True)
class _TurnState:
    """每次 run 独占的上下文与取证记录；运行器实例不持有跨轮可变状态。"""

    spec: AgentSpec
    guard: TurnGuard
    caller: ScopeContext
    runtime: Any
    run: AgentRun | None
    store: AgentRunStore | None
    qa_id: str
    qa_events: Any
    cancel_check: Callable[[], bool] | None
    question: str
    language: str
    selected_order: str
    active_order: str
    attachments: Sequence[Mapping[str, Any]]
    caller_location: CallerLocation | None
    started: float = field(default_factory=time.monotonic)
    reference_text: str = ""
    referenced_orders: set[str] = field(default_factory=set)
    used_knowledge: bool = False
    bound_order: str = ""
    tool_calls_made: int = 0
    step_counter: int = 0
    iterations: int = 0
    budget_exhausted: bool = False
    usage: dict[str, int] = field(default_factory=dict)
    tool_records: list[dict[str, Any]] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)

    def load_references(self, conversation: Mapping[str, Any] | None) -> None:
        if self.selected_order:
            self.referenced_orders.add(self.selected_order)
        if conversation:
            if conversation.get("selected_order"):
                self.referenced_orders.add(str(conversation["selected_order"]))
            for turn in conversation.get("history") or ():
                if isinstance(turn, Mapping):
                    self.referenced_orders.update(
                        order for order in (turn.get("order_ids") or ()) if isinstance(order, str) and order
                    )
            self.used_knowledge = any(
                isinstance(turn, Mapping) and turn.get("used_knowledge")
                for turn in (conversation.get("history") or ())
            )
        self.bound_order = self.selected_order if self.spec.entry == ENTRY_CONSUMER else ""
        parts = [self.question]
        for attachment in self.attachments:
            if extracted := str(attachment.get("extracted_text") or "").strip():
                parts.append(extracted)
        self.reference_text = "\n".join(parts)

    def check_cancelled(self) -> None:
        if self.cancel_check is not None and self.cancel_check():
            raise _RunCancelled

    def verify_active(self) -> None:
        self.guard.verify_active(self.runtime)
        self.run = _verify_run_alive(self.store, self.run)

    def tool_context(self) -> ToolExecutionContext:
        return ToolExecutionContext(
            caller=self.caller,
            spec=self.spec,
            run_id=self.run.run_id if self.run is not None else "",
            qa_id=self.qa_id,
            environment=self.run.environment if self.run is not None else "",
            question=self.question,
            language=self.language,
            selected_order=self.selected_order,
            active_order=self.active_order,
            bound_order=self.bound_order,
            runtime=self.runtime,
            guard=self.guard,
            attachments=tuple(dict(item) for item in self.attachments),
            run=self.run,
            caller_location=self.caller_location,
        )

    def trace(
        self,
        phase: str,
        status: str,
        *,
        tool: str | None = None,
        duration_ms: float | None = None,
        detail: str | None = None,
    ) -> int:
        return _record_trace(
            self.store,
            self.run,
            started_monotonic=self.started,
            phase=phase,
            status=status,
            tool=tool,
            duration_ms=duration_ms,
            detail=detail,
        )

    def emit(self, event_type: str, payload: dict[str, Any]) -> None:
        _emit_event(self.qa_events, self.qa_id, event_type, payload)

    def finish_step(
        self, step: dict[str, Any], status: str, duration_ms: int, detail: str | None, output: str | None
    ) -> None:
        elapsed = self.trace("tool", status, tool=step["node_code"], duration_ms=duration_ms, detail=detail)
        self.emit(
            "step_finished",
            {
                **step,
                "status": "succeeded" if status == "succeeded" else "failed",
                "duration_ms": duration_ms,
                "elapsed_ms": elapsed,
                "output_summary": _sanitize_summary_text(output),
            },
        )

    def record_summary(self, tool: str, summary: dict[str, Any]) -> None:
        if self.store is not None and self.run is not None:
            with contextlib.suppress(Exception):
                self.store.record_tool_summary(self.run.run_id, tool, summary)

    def accept_result(self, tool: str, result: ToolExecutionResult) -> None:
        # 工具调用后复核：先核验取消、活性与对象权限，再允许返回内容进入证据和模型上下文。
        self.check_cancelled()
        self.verify_active()
        for order in result.order_ids:
            self.guard.authorize_order(self.runtime, order)
            self.referenced_orders.add(order)
        if result.bound_order_no:
            self.bound_order = result.bound_order_no
            self.referenced_orders.add(self.bound_order)
        if tool == "knowledge" and result.status != "refused":
            self.guard.authorize_knowledge(self.runtime)
            self.used_knowledge = True

    def execute_step(
        self,
        call: ToolCall,
        args: dict[str, Any],
        refusal: dict[str, Any] | None,
        context: ToolExecutionContext,
        title: Callable[[str, str], str],
        executor: ScopedToolExecutor,
    ) -> str:
        if refusal is not None:
            self.tool_calls_made += 1
        self.step_counter += 1
        step = {
            "step_id": f"st_{self.step_counter}",
            "node_type": "tool",
            "node_code": call.name,
            "title": title(call.name, self.language),
        }
        if refusal is not None:
            code = str(refusal.get("code") or "refused")
            self.finish_step(step, "refused", 0, code, refusal.get("message"))
            self.record_summary(call.name, {"拒绝": code})
            self.tool_records.append({"tool": call.name, "arguments": args, "result": refusal})
            return json.dumps(refusal, ensure_ascii=False)

        started = time.monotonic()
        elapsed = self.trace("tool", "running", tool=call.name)
        self.emit(
            "step_started",
            {
                **step,
                "input_summary": _sanitize_summary_text(
                    ", ".join(f"{k}={v}" for k, v in list(args.items())[:3]) if args else None
                ),
                "elapsed_ms": elapsed,
            },
        )
        self.tool_calls_made += 1
        result = executor.execute(call.name, args, context=context)
        duration_ms = max(0, int((time.monotonic() - started) * 1000))
        self.accept_result(call.name, result)
        status = "succeeded" if result.status in {"found", "not_found", "limited"} else "refused"
        self.finish_step(
            step, status, duration_ms, result.refusal_code or None, result.refusal_code or result.status
        )
        if self.store is not None and self.run is not None:
            self.record_summary(call.name, dict(result.summary_fields) or {"状态": result.status})
        if result.evidence_entry is not None:
            self.evidence[call.name] = dict(result.evidence_entry)
        self.tool_records.append({"tool": call.name, "arguments": args, "result": dict(result.payload)})
        return json.dumps(result.payload, ensure_ascii=False)[:MAX_TOOL_RESULT_CHARS]


_SOFT_REFUSAL_CODES = {
    "LOCATION_PERMISSION_REQUIRED",
    "INVALID_LOCATION",
    "SITES_INVALID_QUERY",
    "SITES_LIMIT_REJECTED",
    "ORDER_NOT_VISIBLE",
    "CHATFLOW_LIVE_DISABLED",
    "CONSUMER_ORDER_REQUIRED",
    "KNOWLEDGE_SELECTION_UNAVAILABLE",
    "OPERATOR_ORDER_REQUIRED",
    "OPERATOR_ORDER_NOT_REFERENCED",
    "OPERATOR_ORDER_CONFLICT",
    "OPERATOR_TOOL_ARGUMENTS_INVALID",
    "OPERATOR_TOOL_ARGUMENTS_CHANGED",
    "OPERATOR_DETAIL_REQUIRED",
    "OPERATOR_TARIFF_REQUIRED",
    "OPERATOR_EVIDENCE_MISSING",
    "CPMS_SCOPE_MISMATCH",
}
