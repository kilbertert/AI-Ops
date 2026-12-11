"""原生聊天作业执行器与历史运行撤回处理。

从 `gateway_runtime.py` 拆出，使 `GatewayRuntime` 只保留线程池、取消登记与共享
Store 容器，而聊天执行、取数凭据核对与撤回收敛集中于本模块。
"""

from __future__ import annotations

import contextlib
import json
import logging
import sqlite3
import threading
from typing import Any

from aiops_diagnostics.common.caller_location import CallerLocation
from aiops_diagnostics.common.turn_metadata import TurnCompletionMetadata
from aiops_diagnostics.dify import DifyRunStore
from aiops_diagnostics.execution import chat_execution
from aiops_diagnostics.identity.scope_context import ScopeContext

_LOGGER = logging.getLogger("aiops.gateway_runtime")


def settle_dify_failed(
    runtime: Any,
    dify_store: Any,
    grant_store: Any,
    run_id: str | None,
    qa_id: str,
    code: str,
    detail: str | None = None,
) -> None:
    if run_id is not None:
        with contextlib.suppress(Exception):
            dify_store.fail(run_id, code.lower(), detail=detail[:200] if detail else None)
    with contextlib.suppress(Exception):
        grant_store.revoke_for_qa(qa_id)
    registration = runtime._qa_registrations.get(qa_id)
    if registration is not None:
        runtime._release_conversation_turn(registration.conversation_turn)
    runtime.store.update_assistant_question(qa_id, status="failed", error_code=code)


def settle_dify_cancelled(
    runtime: Any,
    dify_store: Any,
    grant_store: Any,
    run_id: str,
    qa_id: str,
) -> None:
    with contextlib.suppress(Exception):
        dify_store.cancel(run_id, "cancelled_by_caller")
    with contextlib.suppress(Exception):
        grant_store.revoke_for_qa(qa_id)
    registration = runtime._qa_registrations.get(qa_id)
    if registration is not None:
        runtime._release_conversation_turn(registration.conversation_turn)


def settle_retracted_runs(runtime: Any, *, route: Any) -> dict[str, Any]:
    """收敛撤回时冻结的路由代次；之后发布或恢复的任务不属于本次操作。"""
    from aiops_diagnostics.execution import chat_data_grant

    store = DifyRunStore(runtime.store.path)
    grants = chat_data_grant.DataGrantStore(runtime.store.path)
    settled: list[str] = []
    for run in store.running_for(
        tenant_id=route.tenant_id, environment=route.environment, binding_key=route.key
    ):
        if run.route_revision > route.revision:
            continue
        if not store.cancel(run.run_id, "retracted_by_operator"):
            continue
        grants.revoke_for_qa(run.qa_id)
        registration = runtime._qa_registrations.get(run.qa_id)
        if registration is not None:
            registration.cancelled = True
        if run.kind in {"trial", "service_trial"}:
            runtime.store.update_standard_diagnosis(run.qa_id, status="cancelled")
        else:
            if registration is not None:
                runtime._release_conversation_turn(registration.conversation_turn)
            runtime.store.update_assistant_question(run.qa_id, status="cancelled")
        if registration is not None and registration.interrupt is not None:
            runtime._interrupt_registered_turn(registration)
        settled.append(run.run_id)
    if runtime.agent_run_store is not None and getattr(route, "engine", None) == chat_execution.ENGINE_NATIVE:
        with runtime.agent_run_store._connection() as connection:
            rows = connection.execute(
                "SELECT run_id, qa_id FROM agent_runs WHERE chat_binding=? "
                "AND route_revision<=? AND state IN ('issued','running')",
                (route.key, route.revision),
            ).fetchall()
        qa_events_store = None
        if rows:
            with contextlib.suppress(Exception):
                from aiops_diagnostics.operator.qa_events import QAEventStore

                qa_events_store = QAEventStore(runtime.store.path)
        for row in rows:
            runtime.agent_run_store.revoke(row["run_id"], "retracted_by_operator")
            qa_id = row["qa_id"]
            if qa_id:
                registration = runtime._qa_registrations.get(qa_id)
                if registration is not None:
                    registration.cancelled = True
                    runtime._interrupt_registered_turn(registration)
                    if not qa_id.startswith("tr_"):
                        runtime._release_conversation_turn(
                            registration.conversation_turn,
                            preserve_completed=registration.preserve_completed,
                            claim_id=registration.claim_id,
                        )
                if qa_id.startswith("tr_"):
                    runtime.store.update_standard_diagnosis(qa_id, status="cancelled")
                else:
                    runtime.store.update_assistant_question(qa_id, status="cancelled")
                    if qa_events_store is not None:
                        with contextlib.suppress(Exception):
                            if not qa_events_store.has_terminal_event(qa_id):
                                qa_events_store.append(
                                    qa_id,
                                    "run_cancelled",
                                    {"status": "cancelled", "elapsed_ms": 0},
                                )
            settled.append(row["run_id"])
    return {"settled_runs": settled}


def release_dify_answer(
    runtime: Any,
    *,
    run_id: str,
    grant_id: str,
    binding: Any,
    context: ScopeContext,
    order_no: str,
    language: str,
    outputs: dict[str, Any],
) -> dict[str, Any]:
    """把 Dify 的输出适配成原 blocks 形状，并对本轮快照做完整性校验。"""
    from aiops_diagnostics.consumer.presentation import status_answer

    # DifyRunStore 已从 aiops_diagnostics.dify 门面导入
    from aiops_diagnostics.execution import chat_data_grant
    from aiops_diagnostics.execution import chat_execution as _chat

    del binding, context
    grant = chat_data_grant.usable(chat_data_grant.DataGrantStore(runtime.store.path).by_id(grant_id))
    if grant.order_no != order_no:
        raise _chat.ChatRunUnavailable("DIFY_ORDER_MISMATCH", "dify read a different order")
    stored = DifyRunStore(runtime.store.path).snapshot(run_id)
    if stored is None:
        raise _chat.ChatRunUnavailable("DIFY_NO_DATA", "dify produced no data")
    snapshot = outputs.get("snapshot")
    if isinstance(snapshot, str):
        try:
            snapshot = json.loads(snapshot)
        except ValueError:
            snapshot = None
    if not isinstance(snapshot, dict):
        _LOGGER.warning(
            "chat dify outputs shape: keys=%s snapshot_type=%s",
            sorted(outputs),
            type(outputs.get("snapshot")).__name__,
        )
        raise _chat.ChatRunUnavailable("DIFY_NO_DATA", "dify produced no data")
    if snapshot.get("order_no") != order_no:
        raise _chat.ChatRunUnavailable("DIFY_ORDER_MISMATCH", "dify read a different order")
    if set(snapshot) != _chat.SNAPSHOT_FIELDS:
        raise _chat.ChatRunUnavailable("DIFY_NO_DATA", "dify data is not a status snapshot")
    if {key: str(value) for key, value in snapshot.items()} != {
        key: str(value) for key, value in stored.items()
    }:
        raise _chat.ChatRunUnavailable("DIFY_SNAPSHOT_MISMATCH", "dify answered from a different read")
    return status_answer(snapshot, language)


def require_dify_binding_current(runtime: Any, binding: Any) -> None:
    """校验冻结的 Dify 绑定此刻仍然有效且与签发代次一致。"""
    from aiops_diagnostics.execution import chat_execution

    try:
        current = chat_execution.binding_for_key(runtime.gateway_settings, getattr(binding, "key", None))
    except chat_execution.ChatRunUnavailable as exc:
        raise chat_execution.ChatRunUnavailable(exc.code, str(exc)) from exc
    if (
        current is None
        or current.engine != chat_execution.ENGINE_DIFY
        or current.workflow_id != getattr(binding, "workflow_id", None)
        or (getattr(binding, "route_revision", 0) and current.route_revision != binding.route_revision)
        or (
            int(getattr(binding, "agent_version_no", 0) or 0)
            and int(getattr(binding, "agent_version_no", 0) or 0)
            != int(getattr(current, "agent_version_no", 0) or 0)
        )
    ):
        raise chat_execution.ChatRunUnavailable(
            "CHARGING_STATUS_DISABLED", "dify binding is no longer active"
        )


def require_chat_order_visible(runtime: Any, context: ScopeContext, order_no: str) -> None:
    """写结果之前再判一次本人订单归属（与 API 层共用同一授权器与判据，fail closed）。"""
    from aiops_diagnostics.execution import chat_execution

    authorizer = runtime._order_authorizer
    if authorizer is None:
        raise chat_execution.ChatRunUnavailable(
            "ORDER_AUTHORIZATION_UNAVAILABLE", "order authorization unavailable", retryable=True
        )
    try:
        allowed = authorizer.can_access(context, order_no)
    except Exception as exc:  # noqa: BLE001 — 授权源故障与"不可见"同样是拒绝
        raise chat_execution.ChatRunUnavailable(
            "ORDER_AUTHORIZATION_UNAVAILABLE", "order authorization unavailable", retryable=True
        ) from exc
    if not allowed:
        raise chat_execution.ChatRunUnavailable(
            "ORDER_NOT_VISIBLE", "order not visible to this caller", http_status=404
        )


def execute_native_agent_qa(
    runtime: Any,
    qa_id: str,
    context: ScopeContext,
    language: str,
    registration: Any,
    question: str,
    binding: Any,
    *,
    gateway_version: str,
    order_no: str = "",
    caller_location: CallerLocation | None = None,
    conversation_context: dict[str, Any] | None = None,
    operator_service: Any = None,
    bearer: str = "",
    authorize: Any = None,
    cpms_base_url: str = "",
    attachments: list[dict[str, Any]] | None = None,
    agent_id: str = "operator_main",
    attempt_no: int = 1,
    parent_qa_id: str | None = None,
    is_trial: bool = False,
    trial_spec: Any = None,
    qa_events: Any = None,
    preissued_run: Any = None,
) -> None:
    """后台执行双端统一的中心原生 ``ScopedAgentRunner``（ADR-0385，零 5 跳回旋镖）。"""
    from aiops_diagnostics.execution import chat_execution
    from aiops_diagnostics.execution.agent_runs import OPERATION_CONSUMER_NATIVE
    from aiops_diagnostics.gateway import native_agent_runtime
    from aiops_diagnostics.operator.qa_events import QAEventStore
    from aiops_diagnostics.publication.agent_spec import ENTRY_OPERATOR, AgentSpec

    store = runtime.agent_run_store
    if store is None:
        runtime._release_conversation_turn(
            registration.conversation_turn,
            preserve_completed=registration.preserve_completed,
            claim_id=registration.claim_id,
        )
        runtime.store.update_assistant_question(qa_id, status="failed", error_code="AGENT_RUN_DISABLED")
        return
    if registration.cancelled:
        runtime._release_conversation_turn(
            registration.conversation_turn,
            preserve_completed=registration.preserve_completed,
            claim_id=registration.claim_id,
        )
        return
    if not runtime.store.update_assistant_question(qa_id, status="running"):
        return

    resolved_qa_events = qa_events
    if resolved_qa_events is None:
        with contextlib.suppress(Exception):
            resolved_qa_events = QAEventStore(runtime.store.path)

    run_id: str | None = None
    cancel_event = threading.Event()

    def interrupt():
        cancel_event.set()
        # 边缘正在等待中心响应时，取消也要立即关闭本地重放，不能等上游模型返回。
        if (
            getattr(runtime, "native_edge_relay", None) is not None
            and resolved_qa_events is not None
            and not resolved_qa_events.has_terminal_event(qa_id)
        ):
            resolved_qa_events.append(qa_id, "run_cancelled", {"status": "cancelled", "elapsed_ms": 0})

    registration.interrupt = interrupt
    try:
        spec = trial_spec if trial_spec is not None else AgentSpec.from_dict(binding.agent_spec)
        is_operator = spec.entry == ENTRY_OPERATOR
        if preissued_run is not None:
            run = preissued_run
            run_id = run.run_id
        else:
            run = store.issue_native(
                scope=context,
                order_no="" if is_operator else order_no,
                environment=binding.environment or str(runtime.gateway_settings.execution_environment or ""),
                app_id=binding.app_id,
                agent_id=binding.agent_id or agent_id,
                gateway_version=gateway_version,
                expected_agent_version=spec.fingerprint(),
                chat_binding=binding.key,
                execution_manifest=spec.canonical_json(),
                route_revision=int(getattr(binding, "route_revision", 0) or 0),
                publication_app_id=binding.app_id,
                operation="operator_agent" if is_operator else OPERATION_CONSUMER_NATIVE,
                language=language,
            )
            run_id = run.run_id
            store.bind_qa(run.run_id, qa_id)

        def _cancelled() -> bool:
            return bool(registration.cancelled or cancel_event.is_set())

        if _cancelled():
            store.revoke(run.run_id, "cancelled_by_caller")
            runtime._release_conversation_turn(
                registration.conversation_turn,
                preserve_completed=registration.preserve_completed,
                claim_id=registration.claim_id,
            )
            runtime.store.update_assistant_question(qa_id, status="cancelled")
            if resolved_qa_events is not None:
                with contextlib.suppress(Exception):
                    if not resolved_qa_events.has_terminal_event(qa_id):
                        resolved_qa_events.append(
                            qa_id, "run_cancelled", {"status": "cancelled", "elapsed_ms": 0}
                        )
            return

        if is_operator:
            if operator_service is None or authorize is None:
                raise chat_execution.ChatRunUnavailable(
                    "OPERATOR_RUNTIME_UNAVAILABLE", "管家运行依赖缺失", http_status=503
                )
            runner_result = native_agent_runtime.run_operator_native_turn(
                runtime,
                service=operator_service,
                caller=context,
                binding=binding,
                run=run,
                qa_id=qa_id,
                question=question,
                language=language,
                bearer=bearer,
                authorize=authorize,
                cpms_base_url=cpms_base_url,
                selected_order=order_no,
                attachments=attachments,
                conversation_turn=registration.conversation_turn,
                agent_id=agent_id,
                attempt_no=attempt_no,
                parent_qa_id=parent_qa_id,
                claim_id=registration.claim_id,
                is_trial=is_trial,
                trial_spec=trial_spec,
                qa_events=resolved_qa_events,
                cancel_check=_cancelled,
            )
        else:
            conv_turn = registration.conversation_turn
            runner_result = native_agent_runtime.run_consumer_native_turn(
                runtime,
                caller=context,
                binding=binding,
                run=run,
                qa_id=qa_id,
                question=question,
                language=language,
                selected_order=order_no,
                caller_location=caller_location,
                conversation_context=conversation_context,
                qa_events=resolved_qa_events,
                cancel_check=_cancelled,
                conversation_id=conv_turn[0] if conv_turn else None,
                turn_no=conv_turn[2] if conv_turn else None,
            )
    except chat_execution.ChatRunUnavailable as exc:
        if run_id is not None:
            with contextlib.suppress(Exception):
                store.fail(run_id, exc.code.lower())
        _LOGGER.warning("native agent route rejected: %s: %s", exc.code, exc)
        runtime._release_conversation_turn(
            registration.conversation_turn,
            preserve_completed=registration.preserve_completed,
            claim_id=registration.claim_id,
        )
        code = exc.code
        payload = {"status": "failed", "elapsed_ms": 0, "error_code": code}
        if exc.http_status == 429:
            payload["error"] = {"code": code, "retryable": exc.retryable}
            if retry_after := getattr(exc, "retry_after_seconds", None):
                payload["error"]["retry_after_seconds"] = retry_after
            if isinstance(resolved_qa_events, QAEventStore) and resolved_qa_events.path == runtime.store.path:
                # 已接收的边缘问答必须在同一提交中公布失败状态与重试提示，
                # 避免 SSE 用相同游标提前合成一个不含重试间隔的终态。
                try:
                    resolved_qa_events.append_many(
                        qa_id,
                        [("run_failed", payload)],
                        write_guard=lambda conn: runtime.store.update_assistant_question(
                            qa_id, status="failed", error_code=code, connection=conn
                        ),
                    )
                except (OSError, sqlite3.DatabaseError) as event_error:
                    _LOGGER.warning("native quota event unavailable: %s", type(event_error).__name__)
                    runtime.store.update_assistant_question(qa_id, status="failed", error_code=code)
                return
        runtime.store.update_assistant_question(qa_id, status="failed", error_code=code)
        if resolved_qa_events is not None:
            with contextlib.suppress(Exception):
                if not resolved_qa_events.has_terminal_event(qa_id):
                    resolved_qa_events.append(qa_id, "run_failed", payload)

        return
    except Exception as exc:  # noqa: BLE001 - 未预期异常收敛为 failed，不静默回退旧引擎
        if run_id is not None:
            with contextlib.suppress(Exception):
                store.fail(run_id, "unexpected_error")
        _LOGGER.warning("native agent route failed: %s: %s", type(exc).__name__, exc)
        runtime._release_conversation_turn(
            registration.conversation_turn,
            preserve_completed=registration.preserve_completed,
            claim_id=registration.claim_id,
        )
        runtime.store.update_assistant_question(qa_id, status="failed", error_code="QA_FAILED")
        if resolved_qa_events is not None:
            with contextlib.suppress(Exception):
                if not resolved_qa_events.has_terminal_event(qa_id):
                    resolved_qa_events.append(
                        qa_id,
                        "run_failed",
                        {"status": "failed", "elapsed_ms": 0, "error_code": "QA_FAILED"},
                    )
        return

    if runner_result.status == "cancelled":
        runtime._release_conversation_turn(
            registration.conversation_turn,
            preserve_completed=registration.preserve_completed,
            claim_id=registration.claim_id,
        )
        runtime.store.update_assistant_question(qa_id, status="cancelled")
        return

    if runner_result.status != "completed" or runner_result.answer is None:
        code = runner_result.error_code or "NATIVE_AGENT_FAILED"
        if code == "MODEL_QUOTA_EXHAUSTED":
            code = "OPERATOR_MODEL_QUOTA_EXHAUSTED" if is_operator else "CONSUMER_MODEL_QUOTA_EXHAUSTED"
        runtime._release_conversation_turn(
            registration.conversation_turn,
            preserve_completed=registration.preserve_completed,
            claim_id=registration.claim_id,
        )
        runtime.store.update_assistant_question(qa_id, status="failed", error_code=code)
        return

    if not runtime.store.update_assistant_question(qa_id, status="completed", result=runner_result.answer):
        return
    citations = list((runner_result.answer or {}).get("citations") or [])
    with contextlib.suppress(Exception):
        runtime._complete_conversation_turn(
            registration.conversation_turn,
            question,
            runner_result.answer,
            metadata=TurnCompletionMetadata(
                status_qa_id=qa_id,
                active_order_no=runner_result.bound_order_no or order_no or None,
                attempt_no=attempt_no,
                parent_qa_id=parent_qa_id,
                attachment_ids=[
                    str(a["file_id"]) for a in (attachments or []) if isinstance(a, dict) and a.get("file_id")
                ]
                or None,
                citations=citations or None,
                elapsed_ms=runner_result.elapsed_ms,
                delivery_mode=runner_result.delivery_mode,
                preserve_completed=registration.preserve_completed,
                claim_id=registration.claim_id,
            ),
        )
