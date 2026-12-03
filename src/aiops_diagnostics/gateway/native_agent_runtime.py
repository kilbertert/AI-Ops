"""Gateway 层原生 ``ScopedAgentRunner`` 装配器：双端进程内工具执行、渲染与试运行（ADR-0385）。

本模块承担控制面装配职责，保持 ``execution/scoped_agent_runner.py`` 零反向依赖：
- C 端：装配 ``LiveTurnGuard`` / ``StudioTrialTurnGuard`` + ``ConsumerNativeToolExecutor``
  （进程内直调 ``consumer_agent._query`` 与 ``consumer_agent.final_answer``，消除 5 跳回旋镖）；
- 管家端：装配 ``OperatorNativeTurnGuard`` + ``OperatorNativeToolExecutor``
  （进程内直调 ``operator_cpms.execute_operator_tool`` 与 ``operator_agent.render``，复用全部 13 项
  CPMS/时序/计费/清分确定性核算器，免去 Java 节点 HTTP 往返与多余二次模型审查）；
- 远端客户环境：若运行时注入 ``RemoteToolClient`` / 签名密钥，自动切为 ``SignedRemoteToolExecutor``，
  保证模型 API Key 留中心、客户机数据库与 CPMS 凭据留客户机；
- 草稿试运行：``NativeAgentTrial`` 支持基于 ``AgentSpec`` 草稿经 ``StudioTrialTurnGuard`` 试运行。
"""

from __future__ import annotations

import contextlib
import json
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from aiops_diagnostics.common.caller_location import CallerLocation
from aiops_diagnostics.common.config import ProviderConfig, Settings
from aiops_diagnostics.common.i18n import localized_pack
from aiops_diagnostics.common.model_request import (
    ModelTurnResult,
    chat_tool_step,
    resolve_provider_api_key,
)
from aiops_diagnostics.common.redaction import contains_secret
from aiops_diagnostics.consumer import billing as consumer_billing
from aiops_diagnostics.consumer import consumer_agent, consumer_knowledge
from aiops_diagnostics.consumer.knowledge_access import consumer_endpoint
from aiops_diagnostics.data.charging_status import ChargingStatusError, read_charging_status
from aiops_diagnostics.data.sources import SourceError, scoped_mysql_source
from aiops_diagnostics.dify import TrialResult
from aiops_diagnostics.execution import chat_execution
from aiops_diagnostics.execution.agent_runs import (
    NATIVE_NODE_ID,
    OPERATION_CONSUMER_NATIVE,
    AgentRun,
)
from aiops_diagnostics.execution.chat_execution import ChatBinding, ChatRunUnavailable
from aiops_diagnostics.execution.scoped_agent_runner import (
    RunnerResult,
    ScopedAgentRunner,
    ScopedToolExecutor,
    ToolExecutionContext,
    ToolExecutionResult,
)
from aiops_diagnostics.execution.turn_guard import (
    StudioTrialTurnGuard,
    TurnGuard,
    verify_registered_tenant,
)
from aiops_diagnostics.gateway.metrics_store import ROUTE_TRIAL
from aiops_diagnostics.identity.query_scope import resolve_query_scope
from aiops_diagnostics.identity.scope_context import ScopeContext
from aiops_diagnostics.operator import (
    cpms_evidence,
    cpms_task_store,
    operator_agent,
    operator_cpms,
)
from aiops_diagnostics.operator.cpms_task_store import ActiveTask
from aiops_diagnostics.operator.operator_conversation import OperatorRefused
from aiops_diagnostics.publication.agent_spec import (
    ENTRY_CONSUMER,
    AgentSpec,
)


def resolve_native_model_transport(
    runtime: Any,
    spec: AgentSpec,
) -> tuple[ProviderConfig, str]:
    """从中心控制面配置解析模型 provider 与私有 API Key（凭据绝不离开中心控制面）。"""
    override = getattr(runtime, "_native_model_transport", None)
    if callable(override):
        return override(spec)
    gw_settings = getattr(runtime, "gateway_settings", None)
    if getattr(gw_settings, "role", "") == "customer-edge":
        raise ChatRunUnavailable(
            "CUSTOMER_EDGE_MODEL_FORBIDDEN",
            "客户边缘角色禁止直接外联模型推理",
            http_status=403,
            retryable=False,
        )
    agent_settings = runtime.diagnostic_settings.agent
    provider_name = str(spec.model_options.get("provider") or "").strip() or None
    try:
        provider = agent_settings.select_provider(provider_name)
        api_key = resolve_provider_api_key(agent_settings, provider=provider)
    except (ValueError, RuntimeError) as exc:
        raise ChatRunUnavailable(
            "MODEL_CONFIG_UNAVAILABLE", "模型服务或凭据未就绪", http_status=503, retryable=False
        ) from exc
    return provider, api_key


def _default_consumer_read_snapshot(
    settings: Any, caller: ScopeContext, order_no: str, resource: str
) -> dict[str, Any]:
    try:
        endpoint = consumer_endpoint(settings, caller.effective_tenant_id)
    except ValueError as exc:
        raise ChatRunUnavailable(
            "TENANT_ENDPOINT_UNRESOLVED", "business endpoint is not registered", http_status=404
        ) from exc
    if resource == "status":
        return read_charging_status(
            endpoint,
            order_no,
            tenant_id=caller.effective_tenant_id,
            user_id=caller.subject.c_user_id or "",
        )
    if resource != "billing":
        raise ValueError("unsupported consumer data kind")
    snapshot = consumer_billing.read_billing_record(
        endpoint,
        order_no,
        tenant_id=caller.effective_tenant_id,
        user_id=caller.subject.c_user_id or "",
        include_composition=True,
    )
    try:
        with scoped_mysql_source(
            Settings.from_config(settings.server_config_file), resolve_query_scope(caller)
        ) as source:
            snapshot["mall_payment"] = consumer_billing.mall_payment_evidence(
                source.mall_billing_records(order_no), snapshot
            )
    except Exception:  # noqa: BLE001 - 商城辅助证据降级契约
        snapshot["mall_payment"] = consumer_billing.mall_payment_evidence(None, snapshot)
    return snapshot


def _default_consumer_list_orders(settings: Any, caller: ScopeContext) -> list[dict[str, Any]]:
    scope = resolve_query_scope(caller)
    with scoped_mysql_source(Settings.from_config(settings.server_config_file), scope) as source:
        return list(source.list_orders(page=1, page_size=5))


class ConsumerNativeToolExecutor:
    """C 端 6 项受控只读工具进程内直调执行器（复用 ``consumer_agent._query``）。"""

    def __init__(
        self,
        *,
        binding: ChatBinding,
        read_snapshot: Callable[[ScopeContext, str, str], dict[str, Any]] | None = None,
        list_orders: Callable[[ScopeContext], list[dict[str, Any]]] | None = None,
    ) -> None:
        self._binding = binding
        self._read_snapshot = read_snapshot
        self._list_orders = list_orders

    def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        context: ToolExecutionContext,
    ) -> ToolExecutionResult:
        runtime = context.runtime
        read_fn = self._read_snapshot or (
            lambda scope, order_no, kind: _default_consumer_read_snapshot(
                runtime.gateway_settings, scope, order_no, kind
            )
        )
        list_fn = self._list_orders or (
            lambda scope: _default_consumer_list_orders(runtime.gateway_settings, scope)
        )
        query = str(arguments.get("query") or "")
        order_no = str(arguments.get("order_no") or "")
        run_view = _NativeConsumerRunView(
            qa_id=context.qa_id,
            language=context.language,
            order_no=context.selected_order,
        )
        try:
            payload = consumer_agent._query(
                runtime,
                context.caller,
                self._binding,
                run_view,
                tool_name,
                query,
                order_no,
                list(self._binding.knowledge_base_ids),
                read_fn,
                list_fn,
                guard=context.guard,
                caller_location=context.caller_location,
                nearby_args=arguments,
            )
        except ChargingStatusError:
            payload = {
                "status": "unavailable",
                "code": "CONSUMER_DATA_UNAVAILABLE",
                "message": "暂时无法读取业务记录，不能推断订单状态或支付结果",
            }
        except ChatRunUnavailable as exc:
            if exc.code not in {
                "LOCATION_PERMISSION_REQUIRED",
                "INVALID_LOCATION",
                "SITES_INVALID_QUERY",
                "SITES_LIMIT_REJECTED",
                "SITES_SCOPE_MISMATCH",
                "ORDER_NOT_VISIBLE",
                "CHATFLOW_LIVE_DISABLED",
                "CONSUMER_ORDER_REQUIRED",
                "KNOWLEDGE_SELECTION_UNAVAILABLE",
            }:
                raise
            payload = {"status": "refused", "code": exc.code, "message": str(exc)}

        status = str(payload.get("status") or "unavailable")
        station_ids = [str(item) for item in (payload.get("site_ids") or ()) if item]
        station_ids.extend(
            str(site["site_id"])
            for site in (payload.get("nearby_station_support") or ())
            if site.get("site_id")
        )
        order_ids = tuple(str(item) for item in (payload.get("order_ids") or ()) if item)
        sources = tuple(dict(item) for item in (payload.get("sources") or ()) if isinstance(item, Mapping))
        summary: dict[str, Any] = {"状态": status}
        if order_no:
            summary["订单"] = order_no
        elif payload.get("latest_order_no"):
            summary["最新单"] = str(payload["latest_order_no"])
        if sources:
            summary["来源数"] = len(sources)
        return ToolExecutionResult(
            tool_name=tool_name,
            status=status,
            payload=payload,
            order_ids=order_ids,
            station_ids=tuple(dict.fromkeys(station_ids)),
            summary_fields=summary,
            sources=sources,
            refusal_code=str(payload.get("code") or ""),
        )


@dataclass(frozen=True, slots=True)
class _NativeConsumerRunView:
    qa_id: str
    language: str
    order_no: str


@dataclass
class OperatorNativeTurnGuard:
    """管家端原生运行 ``TurnGuard`` 实现：三点复核租户准入、路由活性、公司身份与订单/站点归属。"""

    caller: ScopeContext
    binding: ChatBinding
    authorize: Callable[[], ScopeContext]
    service: Any
    task: ActiveTask
    run: AgentRun
    is_trial: bool = False

    def verify_tenant_admission(self, runtime: Any) -> None:
        verify_registered_tenant(runtime, self.caller)

    def verify_binding_current(self, runtime: Any) -> None:
        current_binding = chat_execution.binding_for_key(runtime.gateway_settings, self.binding.key)
        if not cpms_evidence.still_authorized(current_binding, self.run, trial=self.is_trial):
            raise ChatRunUnavailable("OPERATOR_RESULT_RETRACTED", "管家发布路由已变更或撤回", http_status=410)

    def verify_active(self, runtime: Any) -> None:
        self.verify_tenant_admission(runtime)
        self.verify_binding_current(runtime)
        try:
            current = self.authorize()
        except OperatorRefused as exc:
            raise ChatRunUnavailable(str(exc), "管家账号权限核验失败", http_status=403) from exc
        if current.scope_fingerprint != self.caller.scope_fingerprint:
            raise ChatRunUnavailable("OPERATOR_SCOPE_CHANGED", "管家登录或场站范围已变化", http_status=403)

    def verify_current(self, settings: Any) -> None:
        current_binding = chat_execution.binding_for_key(settings, self.binding.key)
        if not cpms_evidence.still_authorized(current_binding, self.run, trial=self.is_trial):
            raise ValueError("operator route changed")

    def verify_callback_active(
        self,
        runtime: Any,
        *,
        run: Any,
        grant: Any,
        grants: Any,
        binding_identity: Callable[[Any], str],
    ) -> None:
        del run, grant, grants, binding_identity
        self.verify_active(runtime)

    def authorize_order(self, runtime: Any, order_no: str) -> None:
        del runtime
        try:
            detail = self.service._authorized_order(
                self.task, order_no, expected_site=self.task.order_site_id
            )
        except OperatorRefused as exc:
            code = str(exc)
            http_status = 404 if code == "CPMS_SCOPE_MISMATCH" else 403
            raise ChatRunUnavailable(code, "订单不在当前管家账号可见范围", http_status=http_status) from exc
        if not self.task.order_site_id and isinstance(detail, dict):
            site_id = str((detail.get("data") or {}).get("siteId") or "")
            if site_id:
                self.task.order_site_id = site_id

    def authorize_knowledge(self, runtime: Any) -> None:
        del runtime
        raise ChatRunUnavailable(
            "OPERATOR_KNOWLEDGE_DISABLED", "管家原生运行不开放 C 端知识检索", http_status=403
        )

    def authorize_evidence(
        self,
        runtime: Any,
        context: dict[str, Any] | None,
        *,
        referenced_orders: Iterable[str],
        used_knowledge: bool,
    ) -> None:
        if used_knowledge:
            self.authorize_knowledge(runtime)
        self.verify_active(runtime)
        for order_no in referenced_orders:
            self.authorize_order(runtime, order_no)
        evidence = (context or {}).get("evidence") or {}
        if evidence:
            from aiops_diagnostics.operator import offline_tool

            if offline_tool.NAME in evidence:
                refs = evidence[offline_tool.NAME].get("offline_references")
                if refs is not None:
                    try:
                        offline_tool.require_current(self.service, self.task, refs)
                    except SourceError as exc:
                        raise ChatRunUnavailable(
                            "OPERATOR_SCOPE_CHANGED", "离线记录引用范围已变化", http_status=403
                        ) from exc

    def validate_tool_request(self, run: Any, resource: str, order_no: str) -> dict[str, Any] | None:
        del run, resource, order_no
        return None

    def read_job(self, runtime: Any, job_id: str) -> dict[str, Any] | None:
        return runtime.store.get_assistant_question(job_id, self.caller.scope_fingerprint)

    def read_knowledge(self, runtime: Any, query: str, qa_id: str, language: str) -> dict[str, Any]:
        del runtime, query, qa_id, language
        raise ChatRunUnavailable(
            "OPERATOR_KNOWLEDGE_DISABLED", "管家原生运行不开放 C 端知识检索", http_status=403
        )

    def read_order_data(
        self,
        runtime: Any,
        resource: str,
        order_no: str,
        *,
        read_snapshot: Callable[..., dict[str, Any]],
    ) -> dict[str, Any]:
        del runtime, resource, order_no, read_snapshot
        raise ChatRunUnavailable(
            "OPERATOR_CONSUMER_DATA_DISABLED", "管家运行请使用 CPMS 受控工具", http_status=403
        )

    def prepare_temp_app(
        self,
        admin: Any,
        workspace_id: str,
        trial_id: str,
        dsl: str,
        *,
        on_app_id: Callable[[str], None] | None = None,
    ) -> str:
        del admin, workspace_id, trial_id, dsl, on_app_id
        raise ChatRunUnavailable("TRIAL_NOT_SUPPORTED", "原生运行无需创建临时 Dify 应用", http_status=400)

    def close(self) -> None:
        return None


class OperatorNativeToolExecutor:
    """管家 13 项受控只读工具进程内直调执行器（复用 ``operator_cpms.execute_operator_tool``）。"""

    def __init__(self, *, service: Any, task: ActiveTask) -> None:
        self._service = service
        self._task = task

    def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        context: ToolExecutionContext,
    ) -> ToolExecutionResult:
        run = context.run
        if run is None:
            raise ChatRunUnavailable("OPERATOR_RUN_INACTIVE", "管家运行记录缺失", http_status=500)
        try:
            evidence_entry, response, latest_run = operator_cpms.execute_operator_tool(
                self._service, self._task, run, tool_name, arguments
            )
        except OperatorRefused as exc:
            code = str(exc)
            self._service._note_refusal(self._task, tool_name, exc)
            if code in cpms_evidence.FEEDBACK_REFUSALS:
                return ToolExecutionResult(
                    tool_name=tool_name,
                    status="refused",
                    payload={
                        "status": "refused",
                        "code": code,
                        "message": cpms_evidence.FEEDBACK_REFUSALS[code],
                    },
                    refusal_code=code,
                    summary_fields={"拒绝": code},
                )
            http_status = 404 if code == "CPMS_SCOPE_MISMATCH" else 403
            raise ChatRunUnavailable(code, f"管家工具被拒绝: {code}", http_status=http_status) from exc

        data = evidence_entry.get("data")
        summary_fields: dict[str, Any] = {}
        if isinstance(data, dict):
            for source_key, label in cpms_evidence.TOOL_SUMMARY_FIELDS.get(tool_name, ()):
                if source_key in data:
                    summary_fields[label] = data[source_key]
        station_ids: list[str] = []
        if isinstance(data, dict):
            for key in ("siteId", "site_id"):
                if data.get(key):
                    station_ids.append(str(data[key]))
            if tool_name == cpms_evidence.SITE_TOOL:
                for row in data.get("records") or ():
                    if isinstance(row, dict) and row.get("id"):
                        station_ids.append(str(row["id"]))
        order_ids = (latest_run.order_no,) if latest_run.order_no else ()
        return ToolExecutionResult(
            tool_name=tool_name,
            status="found",
            payload={"status": "found", "tool": tool_name, "data": data, "response": response},
            order_ids=order_ids,
            station_ids=tuple(dict.fromkeys(station_ids)),
            summary_fields=summary_fields or {"状态": "found"},
            evidence_entry=evidence_entry,
            bound_order_no=latest_run.order_no or "",
        )


def render_consumer_native_answer(
    raw_answer: str,
    evidence_context: dict[str, Any],
    *,
    language: str = "zh",
    question: str = "",
) -> dict[str, Any]:
    """复用 ``consumer_agent.final_answer`` 输出与既有 C 端完全同构的 ``blocks`` 与签名媒体。"""
    return consumer_agent.final_answer(raw_answer, evidence_context, language=language, question=question)


def render_operator_native_answer(
    raw_answer: str,
    evidence_context: dict[str, Any],
    *,
    language: str = "zh",
    question: str = "",
) -> dict[str, Any]:
    """复用 ``operator_agent.render`` 输出与既有管家抽屉完全同构的 ``blocks`` 与 ``citations``。"""
    del question
    evidence = evidence_context.get("evidence") or {}
    attachments = evidence_context.get("attachments") or []
    return operator_agent.render(raw_answer, evidence, language, attachments=attachments)


def operator_step_title(tool_name: str, language: str) -> str:
    pack = localized_pack(operator_agent._SOURCE_LABELS, language)
    return str(pack.get(tool_name) or tool_name)


def operator_deterministic_verifier(
    service: Any,
    task: ActiveTask,
) -> Callable[[str, dict[str, Any], ToolExecutionContext], None]:
    """确定性订单/站名归属与凭据防泄漏校验（不引入多余的二次大模型审查）。"""

    def _verify(raw_answer: str, evidence_context: dict[str, Any], ctx: ToolExecutionContext) -> None:
        if contains_secret(raw_answer, (task.bearer, task.grant)):
            raise ChatRunUnavailable("OPERATOR_SECRET_IN_ANSWER", "回答含受保护凭据", http_status=403)
        scope = cpms_evidence.operator_scope(ctx.caller, allow_empty=True)
        evidence = evidence_context.get("evidence") or {}
        if ctx.bound_order:
            service._authorized_order(task, ctx.bound_order, expected_site=task.order_site_id)
        for item in evidence.values():
            if not isinstance(item, dict):
                continue
            data = item.get("data")
            if not isinstance(data, dict):
                continue
            sites = [data.get("siteId"), data.get("site_id")]
            if item.get("tool") == cpms_evidence.SITE_TOOL:
                sites.extend(
                    row["id"] for row in data.get("records", []) if isinstance(row, dict) and row.get("id")
                )
            if scope.site_ids is not None and any(site and str(site) not in scope.site_ids for site in sites):
                raise ChatRunUnavailable(
                    "OPERATOR_SCOPE_CHANGED", "证据站点超出当前账号范围", http_status=403
                )

    return _verify


def run_consumer_native_turn(
    runtime: Any,
    *,
    caller: ScopeContext,
    binding: ChatBinding,
    run: AgentRun,
    qa_id: str,
    question: str,
    language: str,
    selected_order: str = "",
    caller_location: CallerLocation | None = None,
    conversation_context: Mapping[str, Any] | None = None,
    guard: TurnGuard | None = None,
    tool_executor: ScopedToolExecutor | None = None,
    model_step: Callable[..., ModelTurnResult] | None = None,
    qa_events: Any = None,
    cancel_check: Callable[[], bool] | None = None,
    conversation_id: str | None = None,
    turn_no: int | None = None,
) -> RunnerResult:
    """装配并执行一轮 C 端中心原生 ``ScopedAgentRunner``。"""
    spec = AgentSpec.from_dict(binding.agent_spec)
    resolved_guard = guard or consumer_agent.live_turn_guard(caller, binding)
    inputs = dict(
        qa_id=qa_id,
        question=question,
        language=language,
        selected_order=selected_order,
        caller_location=caller_location,
        conversation_context=conversation_context,
        conversation_id=conversation_id,
        turn_no=turn_no,
    )
    relay = getattr(runtime, "native_edge_relay", None)
    if relay is not None:
        return relay.dispatch(
            runtime, run, spec, caller, resolved_guard, inputs, events=qa_events, cancelled=cancel_check
        )
    provider, api_key = resolve_native_model_transport(runtime, spec)
    executor = (
        tool_executor
        or getattr(runtime, "_native_consumer_tool_executor", None)
        or ConsumerNativeToolExecutor(binding=binding)
    )
    step_fn = model_step or getattr(runtime, "_native_model_step", None) or chat_tool_step
    runner = ScopedAgentRunner(
        spec=spec,
        provider=provider,
        api_key=api_key,
        guard=resolved_guard,
        tool_executor=executor,
        model_step=step_fn,
        answer_renderer=render_consumer_native_answer,
    )
    return runner.run(
        runtime=runtime,
        caller=caller,
        run=run,
        agent_run_store=runtime.agent_run_store,
        qa_events=qa_events,
        cancel_check=cancel_check,
        **inputs,
    )


def run_operator_native_turn(
    runtime: Any,
    *,
    service: Any,
    caller: ScopeContext,
    binding: ChatBinding,
    run: AgentRun,
    qa_id: str,
    question: str,
    language: str,
    bearer: str,
    authorize: Callable[[], ScopeContext],
    cpms_base_url: str,
    selected_order: str = "",
    attachments: list[dict[str, Any]] | None = None,
    conversation_turn: tuple[str, str, int] | None = None,
    agent_id: str = "operator_main",
    attempt_no: int = 1,
    parent_qa_id: str | None = None,
    claim_id: str | None = None,
    is_trial: bool = False,
    trial_spec: AgentSpec | None = None,
    tool_executor: ScopedToolExecutor | None = None,
    model_step: Callable[..., ModelTurnResult] | None = None,
    qa_events: Any = None,
    cancel_check: Callable[[], bool] | None = None,
) -> RunnerResult:
    """装配并执行一轮管家端中心原生 ``ScopedAgentRunner``（零 5 跳回旋镖 + 零二次模型审查）。"""
    spec = trial_spec if trial_spec is not None else AgentSpec.from_dict(binding.agent_spec)
    relay = getattr(runtime, "native_edge_relay", None)
    if relay is None:
        provider, api_key = resolve_native_model_transport(runtime, spec)
    task = ActiveTask(
        caller,
        binding,
        authorize,
        bearer,
        cpms_base_url.rstrip("/"),
        "",
        "",
        conversation_turn=conversation_turn,
        selected_order=selected_order,
        attachments=list(attachments or []),
        question=question,
        language=language,
        trial=is_trial,
        qa_id=qa_id,
        agent_id=agent_id,
        attempt_no=max(1, int(attempt_no)),
        parent_qa_id=parent_qa_id,
        claim_id=claim_id,
        # 原生循环由 ScopedAgentRunner 统一写入 trace 与 qa_events，避免 proxy_inner 重复发帧。
        skip_proxy_trace=True,
    )
    with service.lock:
        service.tasks[run.run_id] = task
    try:
        guard = OperatorNativeTurnGuard(
            caller=caller,
            binding=binding,
            authorize=authorize,
            service=service,
            task=task,
            run=run,
            is_trial=is_trial,
        )
        history_messages: list[dict[str, str]] = []
        with contextlib.suppress(OperatorRefused):
            built = cpms_task_store.build_messages(service, task)
            # 历史消息位于最后一条 user payload 之前
            history_messages = built[:-1]
        observed_orders: tuple[str, ...] = ()
        with contextlib.suppress(Exception):
            from aiops_diagnostics.operator import offline_tool

            _, _, prior_orders = offline_tool.selectors(offline_tool.prior_data(service, task))
            observed_orders = tuple(sorted(prior_orders))

        from aiops_diagnostics.publication.agent_content import operator_agent_brief

        inputs = dict(
            qa_id=qa_id,
            question=question,
            language=language,
            selected_order=selected_order,
            active_order=task.active_order,
            history_messages=history_messages,
            attachments=task.attachments,
            agent_brief=operator_agent_brief(language, agent_id),
            conversation_id=conversation_turn[0] if conversation_turn else None,
            turn_no=conversation_turn[2] if conversation_turn else None,
            attempt_no=attempt_no,
            history_runs=tuple(task.history_runs),
            observed_orders=observed_orders,
        )
        verifier = operator_deterministic_verifier(service, task)
        if relay is not None:
            return relay.dispatch(
                runtime,
                run,
                spec,
                caller,
                guard,
                inputs,
                events=qa_events,
                cancelled=cancel_check,
                verifier=verifier,
                secrets=(bearer, task.grant),
            )
        executor = (
            tool_executor
            or getattr(runtime, "_native_operator_tool_executor", None)
            or OperatorNativeToolExecutor(service=service, task=task)
        )
        step_fn = model_step or getattr(runtime, "_native_model_step", None) or chat_tool_step

        runner = ScopedAgentRunner(
            spec=spec,
            provider=provider,
            api_key=api_key,
            guard=guard,
            tool_executor=executor,
            model_step=step_fn,
            answer_renderer=render_operator_native_answer,
            secret_values=(bearer, task.grant),
            deterministic_verifier=verifier,
            step_title_resolver=operator_step_title,
        )
        return runner.run(
            runtime=runtime,
            caller=caller,
            run=run,
            agent_run_store=runtime.agent_run_store,
            qa_events=qa_events,
            cancel_check=cancel_check,
            **inputs,
        )
    finally:
        with service.lock:
            service.tasks.pop(run.run_id, None)


@dataclass
class _TrialRegistration:
    """轻量试运行中断登记句柄（避免 ``native_agent_runtime`` 反向依赖 ``gateway_runtime``）。"""

    conversation_turn: tuple[str, str, int] | None = None
    interrupt: Callable[[], None] | None = None
    route_type: str = ROUTE_TRIAL
    cancelled: bool = False
    preserve_completed: bool = False
    claim_id: str | None = None


@dataclass
class NativeAgentTrial:
    """基于 ``AgentSpec`` 草稿的受管试运行执行器（复用 ``StudioTrialTurnGuard`` + ``ScopedAgentRunner``）。"""

    spec: AgentSpec
    route: Any
    question: str
    source: Any = None
    content: dict[str, Any] | None = None
    draft: bool = False
    authorize: Callable[[], Any] | None = None
    guard: TurnGuard | None = None
    engine: str = chat_execution.ENGINE_NATIVE

    def fingerprint(self) -> str:
        return self.spec.fingerprint()

    def execute(
        self,
        runtime: Any,
        trial_id: str,
        scope: ScopeContext,
        order: str,
        language: str,
    ) -> TrialResult:
        if self.spec.entry != ENTRY_CONSUMER:
            raise ChatRunUnavailable(
                "NATIVE_TRIAL_ENTRY_UNSUPPORTED",
                "NativeAgentTrial 仅支持 consumer 入口草稿试运行；管家端预览请走 start_native_agent_qa",
                http_status=409,
            )
        from aiops_diagnostics import __version__

        binding = ChatBinding(
            environment=str(
                getattr(self.route, "environment", "") or runtime.gateway_settings.execution_environment
            ),
            tenant_id=str(getattr(self.route, "tenant_id", "") or scope.effective_tenant_id),
            entry=ENTRY_CONSUMER,
            scenario=chat_execution.SCENARIO_CONSUMER_SERVICE,
            engine=chat_execution.ENGINE_NATIVE,
            agent_id=str(getattr(self.route, "agent_id", "") or ""),
            agent_version_no=int(getattr(self.route, "agent_version_no", 0) or 0),
            app_id=str(getattr(self.route, "app_id", "") or ""),
            route_revision=int(getattr(self.route, "revision", 0) or 0),
            content_snapshot=self.content or self.spec.content_snapshot,
            knowledge_base_ids=self.spec.knowledge_base_ids,
            live_order_status=self.spec.live_order_status,
            live_billing_record=self.spec.live_billing_record,
            agent_spec=self.spec.to_dict(),
        )
        guard = self.guard or StudioTrialTurnGuard(
            route=self.route,
            caller=scope,
            binding=binding,
            draft=self.draft,
            authorize_callback=self.authorize,
            knowledge_verifier=consumer_knowledge.require_available,
            knowledge_reader=consumer_knowledge.select_context,
        )
        if guard.caller is None:
            guard.caller = scope
        guard.binding = binding

        cancel_event = threading.Event()
        registration = _TrialRegistration(route_type=ROUTE_TRIAL, interrupt=cancel_event.set)
        runtime._qa_registrations[trial_id] = registration
        run = runtime.agent_run_store.issue_native(
            scope=scope,
            order_no=order,
            environment=binding.environment,
            app_id=binding.app_id,
            agent_id=binding.agent_id or "trial",
            gateway_version=__version__,
            expected_agent_version=self.spec.fingerprint(),
            chat_binding=binding.key,
            execution_manifest=self.spec.canonical_json(),
            route_revision=binding.route_revision,
            publication_app_id=binding.app_id,
            operation=OPERATION_CONSUMER_NATIVE,
            language=language,
        )
        runtime.agent_run_store.bind_qa(run.run_id, trial_id)
        try:
            guard.verify_current(runtime.gateway_settings)
            if order:
                guard.authorize_order(runtime, order)
            result = run_consumer_native_turn(
                runtime,
                caller=scope,
                binding=binding,
                run=run,
                qa_id=trial_id,
                question=self.question,
                language=language,
                selected_order=order,
                conversation_context={
                    "history": [],
                    "selected_order": order,
                    "historical_results_are_not_current": True,
                },
                guard=guard,
                cancel_check=lambda: registration.cancelled or cancel_event.is_set(),
            )
            if result.status != "completed" or result.answer is None:
                raise ChatRunUnavailable(
                    result.error_code or "TRIAL_FAILED", "原生草稿试运行未完成", http_status=503
                )
            summary = "\n\n".join(
                str(b.get("text") or "")
                for b in (result.answer.get("blocks") or ())
                if isinstance(b, Mapping) and b.get("kind") == "text"
            )
            return TrialResult(
                "completed",
                {
                    "summary": summary,
                    "native_run_id": run.run_id,
                    "agent_spec_sha256": self.spec.fingerprint(),
                    "draft_sha256": self.fingerprint(),
                    "source_app_id": binding.app_id,
                    "managed_draft": self.draft,
                    "knowledge_base_ids": list(self.spec.knowledge_base_ids),
                    "engine": chat_execution.ENGINE_NATIVE,
                },
                (),
                (),
                (),
                language,
            )
        finally:
            runtime._qa_registrations.pop(trial_id, None)
            guard.close()


def native_run_readback_allowed(
    runtime: Any,
    caller: ScopeContext,
    qa: Mapping[str, Any],
) -> AgentRun:
    """原生 C 端问答回读守卫：核验 ``agent_runs`` 归属、路由活性、TTL 与 ``TurnGuard``。"""
    from aiops_diagnostics.execution.run_deliverability import deliverable

    store = runtime.agent_run_store
    run = store.by_qa(qa["qa_id"]) if store is not None else None
    if run is None or run.scope_fingerprint != caller.scope_fingerprint:
        raise ChatRunUnavailable("QA_NOT_FOUND", "assistant question not found", http_status=404)
    if run.expected_node_id != NATIVE_NODE_ID:
        raise ChatRunUnavailable("AGENT_RUN_NOT_ACTIVE", "invalid native run record", http_status=403)

    binding = chat_execution.binding_for_key(runtime.gateway_settings, run.chat_binding)
    if binding is None:
        from pathlib import Path

        from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore

        db = str(getattr(runtime.gateway_settings, "chat_route_bindings_file", "") or "")
        if db and run.chat_binding:
            row = ChatRouteBindingStore(Path(db).expanduser().absolute()).by_key(run.chat_binding)
            if row is not None and not row.active:
                raise ChatRunUnavailable(
                    "CHAT_ROUTE_RETRACTED", "this version was retracted", http_status=410
                )
        raise ChatRunUnavailable(
            "CHARGING_STATUS_DISABLED", "native binding is no longer active", http_status=404
        )
    if binding.engine != chat_execution.ENGINE_NATIVE or binding.app_id != run.publication_app_id:
        raise ChatRunUnavailable("CHATFLOW_BINDING_CHANGED", "native binding changed", http_status=410)

    latest = store.get(run.run_id)
    if latest is None or not deliverable(latest) or not latest.exec_config_confirmed:
        raise ChatRunUnavailable("CHATFLOW_RESULT_EXPIRED", "native run result expired", http_status=410)
    snapshot = latest.snapshot if isinstance(latest.snapshot, dict) else None
    if snapshot is None or snapshot.get("rendered_result") != qa.get("result"):
        raise ChatRunUnavailable(
            "CHATFLOW_EVIDENCE_UNAVAILABLE", "native run evidence differs", http_status=503
        )

    from dataclasses import replace as _replace

    from aiops_diagnostics.publication.agent_spec import AgentSpecError

    try:
        frozen_raw = json.loads(latest.execution_manifest or "")
        frozen_spec = AgentSpec.from_dict(frozen_raw)
    except (ValueError, TypeError, AgentSpecError) as exc:
        raise ChatRunUnavailable(
            "CHATFLOW_BINDING_CHANGED", "native run frozen spec unavailable", http_status=410
        ) from exc
    if frozen_spec.fingerprint() != latest.expected_agent_version:
        raise ChatRunUnavailable("CHATFLOW_BINDING_CHANGED", "native run spec mismatch", http_status=410)
    try:
        current_spec = AgentSpec.from_dict(binding.agent_spec)
    except AgentSpecError as exc:
        raise ChatRunUnavailable(
            "CHATFLOW_BINDING_CHANGED", "current native spec invalid", http_status=410
        ) from exc

    pinned = _replace(
        binding,
        agent_spec=frozen_spec.to_dict(),
        knowledge_base_ids=frozen_spec.knowledge_base_ids,
        live_order_status=frozen_spec.live_order_status,
        live_billing_record=frozen_spec.live_billing_record,
        content_snapshot=frozen_spec.content_snapshot,
        route_revision=latest.route_revision,
    )
    if (
        not set(pinned.knowledge_base_ids) <= set(binding.knowledge_base_ids)
        or (pinned.live_order_status and not binding.live_order_status)
        or (pinned.live_billing_record and not binding.live_billing_record)
        or binding.route_revision < latest.route_revision
        or (
            binding.route_revision == latest.route_revision
            and current_spec.fingerprint() != frozen_spec.fingerprint()
        )
    ):
        raise ChatRunUnavailable(
            "CHATFLOW_BINDING_CHANGED", "publication authorization changed", http_status=410
        )

    guard = consumer_agent.live_turn_guard(caller, pinned)
    guard.verify_active(runtime)
    calls = snapshot.get("calls") or []
    referenced_orders: set[str] = set()
    if latest.order_no:
        referenced_orders.add(latest.order_no)
    for call in calls:
        res = (call or {}).get("result") or {}
        for oid in res.get("order_ids") or ():
            if oid:
                referenced_orders.add(str(oid))
    used_kb = any(
        (call or {}).get("tool") == "knowledge"
        and ((call or {}).get("result") or {}).get("status") != "refused"
        for call in calls
    )
    guard.authorize_evidence(
        runtime,
        snapshot,
        referenced_orders=sorted(referenced_orders),
        used_knowledge=used_kb,
    )
    return latest


def native_consumer_conversation_context(
    runtime: Any,
    caller: ScopeContext,
    conversation: Mapping[str, Any] | None,
    before: int | None,
    selected_order: str = "",
) -> dict[str, Any]:
    """为 C 端原生运行构建经过逐轮复核的有界多轮上下文（跳过已失效/撤权轮次）。"""
    history: list[dict[str, Any]] = []
    if conversation is not None and before is not None:
        for turn in runtime.conversation_store.completed_context(
            conversation["conversation_id"], caller.scope_fingerprint, before=before
        ):
            qa_id = turn.get("status_qa_id")
            if not qa_id:
                continue
            qa = runtime.store.get_assistant_question(qa_id, caller.scope_fingerprint)
            if qa is None or qa.get("status") != "completed":
                continue
            try:
                latest = native_run_readback_allowed(runtime, caller, qa)
            except ChatRunUnavailable:
                continue
            snapshot = latest.snapshot if isinstance(latest.snapshot, dict) else {}
            answer_text = str(snapshot.get("answer") or "")
            if not answer_text:
                rendered = qa.get("result") or {}
                answer_text = "\n".join(
                    str(b.get("text") or "")
                    for b in (rendered.get("blocks") or ())
                    if isinstance(b, Mapping) and b.get("kind") == "text"
                )
            history.append(
                {
                    "question": str(turn.get("question") or "")[:400],
                    "answer": answer_text[:800],
                    "order_no": latest.order_no or "",
                }
            )
    return {
        "history": history[-6:],
        "selected_order": selected_order,
        "historical_results_are_not_current": True,
    }


__all__ = [
    "ConsumerNativeToolExecutor",
    "NativeAgentTrial",
    "OperatorNativeToolExecutor",
    "OperatorNativeTurnGuard",
    "native_consumer_conversation_context",
    "native_run_readback_allowed",
    "operator_deterministic_verifier",
    "operator_step_title",
    "render_consumer_native_answer",
    "render_operator_native_answer",
    "resolve_native_model_transport",
    "run_consumer_native_turn",
    "run_operator_native_turn",
]
