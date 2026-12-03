"""统一助手问答主路由：提问分派（C 端/管家端）、轮询、取消与列表。

扩展能力（健康检查/FAQ、图片与媒体代理、SSE 流/导出/反馈/重新生成）已拆分至
``routers/health_faq.py``、``routers/media.py`` 与 ``routers/assistant_actions.py``。
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Query, Request, Response, status
from fastapi.responses import JSONResponse

from aiops_diagnostics.common.caller_location import extract_caller_location
from aiops_diagnostics.common.platform_constants import MIN_SERVICEABLE_CALLBACK_VERSION
from aiops_diagnostics.consumer import consumer_chat_service
from aiops_diagnostics.consumer.presentation import (
    consumer_clarification_message,
    is_order_status_question,
)
from aiops_diagnostics.conversation.clarification import (
    CLARIFY_ORDER_REQUIRED,
    CLARIFY_PERIOD_REQUIRED,
    CLARIFY_WRONG_ENTRY,
)
from aiops_diagnostics.data.sources import SourceError
from aiops_diagnostics.execution import chat_execution, node_publication
from aiops_diagnostics.gateway import request_observation
from aiops_diagnostics.gateway.caller_auth_wiring import extract_bearer_token
from aiops_diagnostics.gateway.dependencies import (
    STANDARD_DIAGNOSIS_SCOPE,
    GatewayDeps,
    request_language,
)
from aiops_diagnostics.gateway.errors import StandardAPIError
from aiops_diagnostics.gateway.schemas import AssistantQuestionRequest
from aiops_diagnostics.identity.caller_auth import SOURCE_KEY_HEADER
from aiops_diagnostics.identity.order_identity import extract_order_identifier
from aiops_diagnostics.identity.scope_context import ScopeContext, ScopeError
from aiops_diagnostics.operator import attachments as attachments_module
from aiops_diagnostics.operator import operator_cpms
from aiops_diagnostics.operator.periodic_report_export import DEFAULT_EXPORT_FORMAT, EXPORT_FORMATS
from aiops_diagnostics.publication import agent_content
from aiops_diagnostics.publication.shortcut_lifecycle import (
    OPERATIONS_REVIEW_CODE,
    PERIODIC_REPORT_CODE,
    ShortcutError,
)


def _check_shortcut_guards(
    context: Any,
    api: Any,
    caller: ScopeContext,
    decision: Any,
    payload: AssistantQuestionRequest,
    language: str,
) -> tuple[Any, dict[str, Any] | None]:
    """核对已点击的快捷动作：跳转动作与缺单号的订单类快捷动作在此短路澄清。"""
    shortcut = None
    if not payload.shortcut_code:
        return None, None
    try:
        shortcut = context.shortcut_manager.store.find_effective_by_code(
            caller.effective_tenant_id, str(decision.platform), payload.shortcut_code
        )
    except ShortcutError:
        shortcut = None
    if shortcut is not None and shortcut.status == "published":
        if shortcut.requires_period or payload.shortcut_code == PERIODIC_REPORT_CODE:
            return shortcut, {
                **api._clarification(
                    context,
                    caller,
                    decision,
                    code=CLARIFY_PERIOD_REQUIRED,
                    question=payload.question,
                    language=language,
                ),
                "shortcut_code": shortcut.code,
                "export_formats": list(EXPORT_FORMATS),
                "default_export_format": DEFAULT_EXPORT_FORMAT,
                "submit_url": "/v1/site-ops/availability-reports",
            }
        if shortcut.jump_path:
            return shortcut, api._clarification(
                context,
                caller,
                decision,
                code=CLARIFY_WRONG_ENTRY,
                question=payload.question,
                language=language,
            )
        if (
            shortcut.requires_order
            and not payload.order_no
            and extract_order_identifier(payload.question) is None
        ):
            return shortcut, api._clarification(
                context,
                caller,
                decision,
                code=CLARIFY_ORDER_REQUIRED,
                question=payload.question,
                language=language,
            )
    return shortcut, None


def _try_operator_cpms_route(
    context: Any,
    api: Any,
    caller: ScopeContext,
    payload: AssistantQuestionRequest,
    conversation: dict[str, Any] | None,
    language: str,
    request: Request,
    *,
    attachments: list[dict[str, Any]] | None = None,
) -> JSONResponse | None:
    """管家端受控工具循环分派（Java 执行节点）；未命中绑定时返回 None。"""
    try:
        binding = chat_execution.select_binding(
            context.settings, caller, scenario=operator_cpms.SCENARIO, entry="operator"
        )
    except chat_execution.ChatRunUnavailable as exc:
        raise StandardAPIError(exc.http_status, exc.code, str(exc), retryable=exc.retryable) from exc
    if binding is None:
        return None

    api._require_operator_company_token(request)
    try:
        resolved_agent_id = agent_content.resolve_operator_agent_id(payload.agent_id)
    except agent_content.UnknownAssistantAgentError as exc:
        raise StandardAPIError(
            status.HTTP_404_NOT_FOUND, "AGENT_NOT_FOUND", "assistant agent not found"
        ) from exc
    conversation = api._operator_conversation(
        context, caller, binding, conversation, trial=False, agent_id=resolved_agent_id
    )
    order = payload.order_no or ""
    is_native = binding.engine == chat_execution.ENGINE_NATIVE
    target = None
    cpms_base_url = ""
    if is_native:
        from aiops_diagnostics.operator.cpms_task_store import _native_operator_cpms_base

        cpms_base_url = _native_operator_cpms_base(context.settings, binding, caller.effective_tenant_id)
    else:
        target = next(
            (
                r
                for r in node_publication.all_targets(context.settings)
                if r.entry == "operator"
                and r.app_id == binding.app_id
                and api._tenant_in_scope(r.tenant_id, caller.effective_tenant_id)
                and r.environment == binding.environment
            ),
            None,
        )
        if target is None:
            raise operator_cpms.OperatorRefused("OPERATOR_TARGET_MISSING")
    authorization = request.headers.get("Authorization")
    source = request.headers.get(SOURCE_KEY_HEADER)
    bearer = extract_bearer_token(authorization)

    def authenticated_operator_task():
        authenticated = api._authenticate_caller(
            context.caller_resolver,
            authorization,
            None,
            required_scope=STANDARD_DIAGNOSIS_SCOPE,
            platform_entry="operator",
            source_key=source,
        )
        return context.operator_cpms.refresh_scope(authenticated, allow_empty=not order, bearer=bearer)

    resolved_attachments = list(attachments or [])
    attachment_ids = [str(item["file_id"]) for item in resolved_attachments]
    claim_id = "clm_" + uuid.uuid4().hex if conversation is not None else None
    turn_no = api._begin_conversation_turn(
        context,
        caller,
        conversation,
        "qa",
        payload.question,
        attachment_ids=attachment_ids or None,
        claim_id=claim_id,
    )
    conv_turn = (
        (conversation["conversation_id"], caller.scope_fingerprint, turn_no)
        if conversation is not None and turn_no is not None
        else None
    )
    try:
        if is_native:
            qa = context.runtime.start_native_agent_qa(
                caller,
                payload.question,
                binding=binding,
                language=language,
                order_no=order,
                conversation_turn=conv_turn,
                operator_service=context.operator_cpms,
                bearer=bearer,
                authorize=authenticated_operator_task,
                cpms_base_url=cpms_base_url,
                attachments=resolved_attachments,
                agent_id=resolved_agent_id,
                claim_id=claim_id,
                qa_events=context.qa_events,
            )
        else:
            qa = context.runtime.start_operator_cpms(
                context.operator_cpms,
                caller,
                binding,
                order,
                payload.question,
                bearer=bearer,
                authorize=authenticated_operator_task,
                base=target.cpms_base_url,
                proxy=target.proxy_base_url,
                language=language,
                agent_id=resolved_agent_id,
                attachments=resolved_attachments,
                conversation_turn=conv_turn,
                claim_id=claim_id,
            )
    except Exception:
        api._release_conversation_turn(context, conversation, turn_no, claim_id=claim_id)
        raise

    return JSONResponse(
        status_code=202,
        headers={"Cache-Control": "no-store"},
        content={
            **api._assistant_question_response(qa, language),
            "attachments": [attachments_module.public_file_dict(item) for item in resolved_attachments],
            **(
                {"conversation_id": conversation["conversation_id"], "turn_no": turn_no}
                if conversation
                else {}
            ),
        },
    )


def _try_consumer_chatflow_route(
    context: Any,
    api: Any,
    caller: ScopeContext,
    payload: AssistantQuestionRequest,
    conversation: dict[str, Any] | None,
    language: str,
    request: Request,
) -> JSONResponse | None:
    """C 端 WF01（仅接受现役 callback_version == 6 官方 Agent；旧版 v1–5 已按 ADR-0383 退役）。"""
    try:
        service_binding = chat_execution.select_binding(
            context.settings, caller, scenario=chat_execution.SCENARIO_CONSUMER_SERVICE
        )
        if service_binding is None:
            return None

        caller_location = extract_caller_location(request.headers)
        is_native = service_binding.engine == chat_execution.ENGINE_NATIVE
        if payload.photo_id and is_native:
            raise StandardAPIError(
                400,
                "NATIVE_PHOTO_UNSUPPORTED",
                "photo input is not yet supported on native consumer runtime",
            )
        if payload.photo_id and (not service_binding.photo_enabled or payload.order_no):
            raise StandardAPIError(400, "PHOTO_NOT_ALLOWED", "photo input is unavailable for this request")
        api._require_consumer_self_order(caller, "consumer", "pending")
        if not is_native and service_binding.callback_version != MIN_SERVICEABLE_CALLBACK_VERSION:
            raise StandardAPIError(
                409,
                "CONSUMER_VERSION_UPGRADE_REQUIRED",
                f"consumer callback_version < {MIN_SERVICEABLE_CALLBACK_VERSION} is retired; "
                f"please upgrade to v{MIN_SERVICEABLE_CALLBACK_VERSION}",
            )
        api.authenticated_chat_order_reader(context, caller, request)
        if payload.order_no:
            api._require_visible_order(context, caller, payload.order_no)
        live_order = payload.order_no or ""

        if conversation is None:
            conversation = context.conversation_store.create(
                scope_fingerprint=caller.scope_fingerprint,
                business_entry="consumer",
                agent_version_key=consumer_chat_service.version_key(service_binding),
            )
        if conversation["agent_version_key"] != consumer_chat_service.version_key(service_binding):
            raise StandardAPIError(
                409,
                "CHATFLOW_NEW_CONVERSATION_REQUIRED",
                consumer_clarification_message("conversation", language),
            )
        turn_no = api._begin_conversation_turn(context, caller, conversation, "qa", payload.question)
        try:
            if is_native:
                from aiops_diagnostics.gateway.native_agent_runtime import (
                    native_consumer_conversation_context,
                )

                conv_ctx = native_consumer_conversation_context(
                    context.runtime, caller, conversation, turn_no, selected_order=live_order
                )
                qa = context.runtime.start_native_agent_qa(
                    caller,
                    payload.question,
                    binding=service_binding,
                    caller_location=caller_location,
                    language=language,
                    order_no=live_order,
                    conversation_turn=(
                        (conversation["conversation_id"], caller.scope_fingerprint, turn_no)
                        if turn_no is not None
                        else None
                    ),
                    conversation_context=conv_ctx,
                    qa_events=context.qa_events,
                )
            else:
                qa = context.runtime.start_consumer_chatflow(
                    caller,
                    payload.question,
                    binding=service_binding,
                    caller_location=caller_location,
                    conversation=conversation,
                    conversation_turn_no=turn_no,
                    language=language,
                    order_no=live_order,
                    data_kind="agent",
                    photo_id=payload.photo_id or "",
                )
        except Exception:
            api._release_conversation_turn(context, conversation, turn_no)
            raise
        request_observation.mark_qa(request, qa["qa_id"])
        return JSONResponse(
            status_code=202,
            headers={"Cache-Control": "no-store"},
            content={
                **api._assistant_question_response(qa, language),
                "conversation_id": conversation["conversation_id"],
                "turn_no": turn_no,
            },
        )
    except chat_execution.ChatRunUnavailable as exc:
        raise StandardAPIError(
            exc.http_status,
            exc.code,
            str(exc),
            retryable=exc.retryable,
            retry_after_seconds=getattr(exc, "retry_after_seconds", None),
        ) from exc
    except (ValueError, OSError, sqlite3.Error, SourceError, ScopeError) as exc:
        raise api._runtime_unavailable("CHATFLOW_UNAVAILABLE", "chatflow unavailable", exc) from exc


def register(app: FastAPI, context: Any, deps: GatewayDeps, api: Any) -> None:
    """挂载 ``/v1/assistant/questions`` 核心创建、轮询、取消与列表路由。"""
    selected_settings = context.settings

    @app.post("/v1/assistant/questions")
    def assistant_questions(
        payload: AssistantQuestionRequest,
        response: Response,
        request: Request,
        identity: tuple[ScopeContext, Any] = Depends(deps.assistant_identity),  # noqa: B008
        language: str = Depends(request_language),  # noqa: B008
    ) -> Any:
        """统一助手问答入口，按当前平台与已发布绑定确定性分派：

        1. 快捷动作守卫（跳转动作拒入问答、需单号快捷动作缺单号时澄清）；
        2. 管家端已绑定 CPMS 工具循环 → Java 执行节点（202 异步 QA）；
        3. C 端已启用 WF01 绑定 → callback_version == 6 官方 Agent（202 异步 QA）；
        4. C 端确定性本人订单状态直读（启用 ``consumer_order_chat_enabled`` 时）；
        5. 管家运维复盘快捷入口（``OPERATIONS_REVIEW_CODE``）；否则 409 明确拒绝。
        """
        caller, decision = identity
        if str(decision.platform) == "operator":
            try:
                agent_content.resolve_operator_agent_id(payload.agent_id)
            except agent_content.UnknownAssistantAgentError as exc:
                raise StandardAPIError(
                    status.HTTP_404_NOT_FOUND,
                    "AGENT_NOT_FOUND",
                    "assistant agent not found",
                ) from exc
        elif payload.agent_id is not None:
            raise StandardAPIError(
                status.HTTP_404_NOT_FOUND,
                "AGENT_NOT_FOUND",
                "assistant agent not found",
            )
        if selected_settings.consumer_order_chat_enabled:
            response.headers["Cache-Control"] = "no-store"

        request_observation.classify_request(
            request,
            consumer_order_chat_enabled=selected_settings.consumer_order_chat_enabled,
            platform=str(decision.platform),
            shortcut_code=payload.shortcut_code,
            language=language,
            question=payload.question,
            is_status_question=is_order_status_question,
        )
        request_observation.mark_tenant(request, caller.effective_tenant_id)

        conversation: dict[str, Any] | None = None
        if payload.conversation_id:
            conversation = api._resolve_conversation(context, caller, decision, payload.conversation_id)

        shortcut, guarded = _check_shortcut_guards(context, api, caller, decision, payload, language)
        if guarded is not None:
            response.headers["Cache-Control"] = "no-store"
            return guarded

        resolved_attachments: list[dict[str, Any]] = []
        if payload.attachment_ids:
            if str(decision.platform) != "operator":
                raise StandardAPIError(
                    status.HTTP_403_FORBIDDEN,
                    "PLATFORM_FORBIDDEN",
                    "attachments are only supported on operator entry",
                )
            try:
                resolved_attachments = attachments_module.resolve_turn_attachments(
                    context.assistant_files,
                    payload.attachment_ids,
                    caller.scope_fingerprint,
                    business_entry="operator",
                )
            except attachments_module.AttachmentError as exc:
                raise StandardAPIError(
                    exc.http_status, exc.code, exc.message, retryable=exc.retryable
                ) from exc

        if str(decision.platform) == "operator" and payload.shortcut_code != OPERATIONS_REVIEW_CODE:
            operator_response = _try_operator_cpms_route(
                context,
                api,
                caller,
                payload,
                conversation,
                language,
                request,
                attachments=resolved_attachments,
            )
            if operator_response is not None:
                return operator_response

        if selected_settings.consumer_chatflow_enabled and str(decision.platform) == "consumer":
            consumer_response = _try_consumer_chatflow_route(
                context, api, caller, payload, conversation, language, request
            )
            if consumer_response is not None:
                return consumer_response

        if (
            selected_settings.consumer_order_chat_enabled
            and str(decision.platform) == "consumer"
            and payload.shortcut_code in {None, "", "smart_diagnosis"}
            and is_order_status_question(payload.question)
        ):
            return api._consumer_order_chat(
                context, caller, decision, payload, conversation, language, request
            )

        if payload.photo_id:
            raise StandardAPIError(404, "PHOTO_UNAVAILABLE", "photo input unavailable")

        if payload.shortcut_code == OPERATIONS_REVIEW_CODE and shortcut is not None:
            return api._start_operations_review(context, caller, decision, payload, language=language)
        raise StandardAPIError(409, "CHAT_ROUTE_UNAVAILABLE", "business execution route is not configured")

    @app.get("/v1/assistant/questions/{qa_id}")
    def get_assistant_question(
        qa_id: str,
        response: Response,
        request: Request,
        identity: tuple[ScopeContext, Any] = Depends(deps.assistant_identity),  # noqa: B008
        language: str = Depends(request_language),  # noqa: B008
    ) -> dict[str, Any]:
        caller, _ = identity
        try:
            qa = context.runtime.get_assistant_qa(caller, qa_id)
        except (ValueError, RuntimeError) as exc:
            raise api._runtime_unavailable("QA_UNAVAILABLE", "general answer unavailable", exc) from exc
        if qa is None:
            raise StandardAPIError(
                status.HTTP_404_NOT_FOUND,
                "QA_NOT_FOUND",
                "assistant question not found",
            )
        api._require_current_chat_order(context, caller, qa, request)
        response.headers["Cache-Control"] = "no-store"
        progress = context.operator_cpms.progress(
            caller, qa_id, qa, bearer=extract_bearer_token(request.headers.get("Authorization"))
        )
        qa_attachment_ids = list(qa.get("attachment_ids") or [])
        qa_attachments = (
            [
                attachments_module.public_file_dict(row)
                for row in context.assistant_files.get_many(
                    qa_attachment_ids, caller.scope_fingerprint, business_entry="operator"
                )
            ]
            if qa_attachment_ids
            else []
        )
        return {
            **api._assistant_question_response(qa, language),
            "attachments": qa_attachments,
            "feedback": context.assistant_feedback.get(qa_id, caller.scope_fingerprint),
            "progress": progress,
        }

    @app.post("/v1/assistant/questions/{qa_id}/cancel")
    def cancel_assistant_question(
        qa_id: str,
        response: Response,
        request: Request,
        identity: tuple[ScopeContext, Any] = Depends(deps.assistant_identity),  # noqa: B008
        language: str = Depends(request_language),  # noqa: B008
    ) -> dict[str, Any]:
        """停止一条在飞的助手问答作业，保留终态记录用于刷新与审计。"""
        caller, _ = identity
        try:
            qa = context.runtime.cancel_assistant_qa(caller, qa_id)
        except (ValueError, RuntimeError) as exc:
            raise api._runtime_unavailable("QA_UNAVAILABLE", "general answer unavailable", exc) from exc
        if qa is None:
            raise StandardAPIError(
                status.HTTP_404_NOT_FOUND,
                "QA_NOT_FOUND",
                "assistant question not found",
            )
        api._require_current_chat_order(context, caller, qa, request)
        response.headers["Cache-Control"] = "no-store"
        progress = context.operator_cpms.progress(
            caller, qa_id, qa, bearer=extract_bearer_token(request.headers.get("Authorization"))
        )
        if str(qa.get("status")) == "cancelled" and not context.qa_events.has_terminal_event(qa_id):
            elapsed = (progress or {}).get("elapsed_ms") or 0
            context.qa_events.append(
                qa_id,
                "run_cancelled",
                {"status": "cancelled", "elapsed_ms": int(elapsed)},
            )
        return api._assistant_question_response(qa, language)

    @app.get("/v1/assistant/questions")
    def list_assistant_questions(
        response: Response,
        request: Request,
        identity: tuple[ScopeContext, Any] = Depends(deps.assistant_identity),  # noqa: B008
        language: str = Depends(request_language),  # noqa: B008
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> dict[str, Any]:
        caller, _ = identity
        try:
            questions = context.runtime.list_assistant_qa(caller, limit=limit)
        except (ValueError, RuntimeError) as exc:
            raise api._runtime_unavailable("QA_UNAVAILABLE", "general answer unavailable", exc) from exc
        for qa in questions:
            internal = str(qa.get("internal_run_id") or "")
            if internal.startswith((operator_cpms.PREFIX, chat_execution.NATIVE_RUN_PREFIX)):
                try:
                    api._require_current_chat_order(context, caller, qa, request)
                except (operator_cpms.OperatorRefused, chat_execution.ChatRunUnavailable, StandardAPIError):
                    qa["result"] = None
        response.headers["Cache-Control"] = "no-store"
        return {
            "type": "qa_list",
            "language": language,
            "count": len(questions),
            "questions": questions,
        }
