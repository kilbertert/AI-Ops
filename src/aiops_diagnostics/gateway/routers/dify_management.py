"""Dify同源桥后的受控业务管理端点。"""

import hmac
import json
from types import SimpleNamespace
from typing import Annotated

from fastapi import Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from aiops_diagnostics.consumer.agent_contract import ConsumerFlowError
from aiops_diagnostics.dify import (
    DifyInnerApi,
    DifyWorkspacePort,
    InnerApiSettings,
    SetupConflict,
    entry_scenario,
)
from aiops_diagnostics.execution import chat_execution, node_publication
from aiops_diagnostics.execution.node_publication import NodeRouteConflict
from aiops_diagnostics.gateway.dependencies import request_language
from aiops_diagnostics.gateway.errors import StandardAPIError
from aiops_diagnostics.gateway.schemas import (
    MANAGED_APP_ID_PATTERN,
    ConsumerStudioPreviewRequest,
    ConsumerStudioPublishRequest,
    ConsumerStudioRequest,
    OperatorPreviewRequest,
    OperatorPreviewResultRequest,
    OperatorStudioPublishRequest,
    OperatorStudioRequest,
    StudioAppsRequest,
)
from aiops_diagnostics.onboarding import self_service_identity as auth
from aiops_diagnostics.onboarding.managed_apps import SelfService
from aiops_diagnostics.operator import operator_cpms


class AppRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    app_id: str = Field(pattern=MANAGED_APP_ID_PATTERN)


class WorkspaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace_id: str = Field(pattern=r"^[a-f0-9-]{36}$")


class MemberRequest(WorkspaceRequest):
    account_id: str = Field(pattern=r"^[a-f0-9-]{36}$")
    email: str = Field(min_length=3, max_length=254)


class PublishRequest(AppRequest):
    revision: int = Field(ge=0)
    draft: str = Field(pattern=r"^[a-f0-9]{64}$")


class VersionRequest(AppRequest):
    revision: int = Field(ge=0)
    version_no: int | None = Field(default=None, ge=1)


class KnowledgeAccessRequest(AppRequest):
    knowledge_base_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    allowed: bool = Field(strict=True)


def register(app, context, api=None):
    service = SelfService(context)
    context.self_service = service

    def _api():
        if api is not None:
            return api
        from aiops_diagnostics.gateway import (
            conversation_helpers,
            dify_publish_ops,
            response_views,
        )

        return SimpleNamespace(
            _tenant_in_scope=dify_publish_ops._tenant_in_scope,
            _resolve_conversation=conversation_helpers._resolve_conversation,
            _operator_conversation=conversation_helpers._operator_conversation,
            _begin_conversation_turn=conversation_helpers._begin_conversation_turn,
            _release_conversation_turn=conversation_helpers._release_conversation_turn,
            _require_visible_order=conversation_helpers._require_visible_order,
            authenticated_operator_console=lambda ctx, sess: ctx.self_service_operator_identity(sess),
            _qa_user_message=response_views._qa_user_message,
        )

    if context.settings.operator_profiles_file:
        # 仅对 `operator_apps` 尚未登记的历史绑定做幂等补齐（ADR-0375）；
        # 已登记受管行不再在启动时反向覆盖，也不再反复触发 `repair_entry`。
        for binding in context.runtime.dify_app_registry.all():
            if service.store.app(binding.app_id) is not None:
                continue
            row = service.managed(binding.app_id)
            if not row:
                continue
            entry = binding.business_entry
            service.store.register(
                app_id=row["app_id"],
                tenant_id=row["tenant_id"],
                workspace_id=row["workspace_id"],
                agent_name=row["agent_name"],
                profile_id="" if entry == "consumer" else row["profile_id"],
                actor="managed-adoption",
                entry=entry,
                scenario=entry_scenario(entry),
                environment=row["environment"] or context.settings.execution_environment,
                targets=json.loads(row.get("targets_json") or "{}") if entry == "consumer" else None,
            )

        # 现役已经发布给消费者的库，按"当时就是明确的绑定"补一条授权行（规划 §5：
        # 已有库迁移需保持现役明确绑定）。只在没有授权行时补，不会覆盖后来的撤销。
        _backfill_knowledge_grants(context, service)

    def management_session(request: Request, authorization: Annotated[str | None, Header()] = None):
        expected = context.settings.dify_publish_api_key
        supplied = (authorization or "").removeprefix("Bearer ")
        if not expected or not hmac.compare_digest(expected, supplied):
            raise auth.SetupRefused("SETUP_CREDENTIAL_REQUIRED")
        return request.headers.get("X-AIOps-Console-Session", "")

    def session(request: Request, authorization: Annotated[str | None, Header()] = None):
        if not context.settings.operator_profiles_file:
            raise auth.SetupRefused("SETUP_DISABLED")
        return management_session(request, authorization)

    from aiops_diagnostics.onboarding import management as environment_management

    environment_management.register(app, context, management_session)

    @app.exception_handler(auth.SetupRefused)
    async def refused(_request, exc):
        return JSONResponse(
            status_code=403, content={"error": {"code": str(exc)}}, headers={"Cache-Control": "no-store"}
        )

    @app.exception_handler(SetupConflict)
    async def conflict(_request, exc):
        return JSONResponse(
            status_code=409, content={"error": {"code": str(exc)}}, headers={"Cache-Control": "no-store"}
        )

    @app.exception_handler(ConsumerFlowError)
    async def invalid_consumer_flow(_request, exc):
        return JSONResponse(
            status_code=409,
            content={"error": {"code": "CONSUMER_FLOW_INVALID", "message": str(exc)}},
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(NodeRouteConflict)
    async def route_conflict(_request, exc):
        """正式指针层面的拒绝，与 `SetupConflict` 同为 409。

        不翻译它就是一个**未处理异常**：页面拿到 500 `SETUP_UNAVAILABLE`，运营看到的是
        "系统故障"而不是"这一版已撤回 / 指针被别人改过"。2026-11-01 在 41 实测过一次：
        撤回后重发被正确拒绝（指针没动），但响应是 500。
        """
        return JSONResponse(
            status_code=409, content={"error": {"code": str(exc)}}, headers={"Cache-Control": "no-store"}
        )

    @app.post("/v1/dify/management/workspace")
    def workspace(payload: WorkspaceRequest, session=Depends(session)):  # noqa: B008
        caller = auth.identity(context, session)
        tenant, env = service.workspace_scope(caller, payload.workspace_id)
        return {
            "tenant_id": tenant,
            "environment": env,
            "workspace_id": payload.workspace_id,
            "platform": caller.platform,
        }

    @app.post("/v1/dify/management/workspace/member")
    def member(payload: MemberRequest, session=Depends(session)):  # noqa: B008
        caller = auth.identity(context, session)
        if "workspace" in vars(service):
            resolved = service.workspace(caller, payload.workspace_id)
            tenant, env = (
                resolved
                if isinstance(resolved, tuple)
                else (resolved, getattr(caller, "environment", "") or context.settings.environment)
            )
        else:
            tenant, env = service.workspace_scope(caller, payload.workspace_id)
        auth.require_target(context, caller, tenant)
        from aiops_diagnostics.common.bounded_http import ErrorMapping, RequestSpec, json_body, request_json

        def _refuse(_failure):
            return auth.SetupRefused("SETUP_IDENTITY_MISMATCH")

        identity = request_json(
            RequestSpec(
                url=context.settings.operator_trial_login_url.rstrip("/") + "/__aiops/publish/check",
                method="POST",
                headers={"Content-Type": "application/json"},
                body=json_body({"session": session}),
                timeout=5,
                max_read_bytes=1024 * 1024,
                follow_redirects=False,
            ),
            mapping=ErrorMapping(
                auth_rejected=_refuse,
                http_error=_refuse,
                unavailable=_refuse,
                invalid_body=_refuse,
                invalid_envelope=_refuse,
            ),
        )
        if (
            not isinstance(identity, dict)
            or identity.get("dify_account_id") != payload.account_id
            or identity.get("company_user_id") != caller.user_id
        ):
            raise auth.SetupRefused("SETUP_IDENTITY_MISMATCH")
        DifyWorkspacePort(
            workspaces=context.dify_workspaces,
            inner=DifyInnerApi(
                InnerApiSettings(
                    context.settings.dify_inner_api_base_url, context.settings.dify_inner_api_key
                )
            ),
        ).grant_tenant_access(
            tenant_id=tenant,
            environment=env,
            account_id=payload.account_id,
            email=payload.email,
        )
        return {"workspace_id": payload.workspace_id, "environment": env}

    @app.post("/v1/dify/management/status")
    def status(payload: AppRequest, session=Depends(session)):  # noqa: B008 - FastAPI dependency
        caller = auth.identity(context, session)
        if not service.managed(payload.app_id) and not service.adopt_draft(caller, payload.app_id):
            return {"managed": False}
        return service.status(caller, payload.app_id)

    @app.post("/v1/dify/management/readiness")
    def readiness(payload: AppRequest, session=Depends(session)):  # noqa: B008 - FastAPI dependency
        caller = auth.identity(context, session)
        row = service.authorize_app(caller, payload.app_id)
        if service.is_remote_app(row):
            env_name, _tenant_name = auth.environment_display(context, row["environment"], row["tenant_id"])
            return {
                "can_diagnose": False,
                "reason": (
                    f"当前智能体运行于独立客户节点（{env_name}）：支持在此编辑提示词、配置知识库并直接发布/回滚生效；"
                    "订单诊断请前往业务系统管家抽屉使用"
                ),
            }
        if caller.tenant_id != row["tenant_id"]:
            return {"can_diagnose": False, "reason": "请使用该客户的公司账号预览订单"}
        from aiops_diagnostics.operator.operator_cpms import OperatorRefused

        try:
            context.self_service_operator_identity(session)
        except OperatorRefused as exc:
            if str(exc) == "OPERATOR_SITE_SCOPE_REQUIRED":
                return {
                    "can_diagnose": False,
                    "reason": "当前账号未分配可诊断场站，请联系公司管理员分配或切换账号",
                }
            return {"can_diagnose": False, "reason": "公司登录或场站权限暂时无法核验，请重新登录"}
        return {"can_diagnose": True, "reason": ""}

    @app.post("/v1/dify/management/knowledge")
    def knowledge(payload: AppRequest, session=Depends(session)):  # noqa: B008
        return service.knowledge(auth.identity(context, session), payload.app_id)

    @app.post("/v1/dify/management/knowledge/access")
    def knowledge_access(payload: KnowledgeAccessRequest, session=Depends(session)):  # noqa: B008
        return service.set_knowledge_access(
            auth.identity(context, session),
            payload.app_id,
            payload.knowledge_base_id,
            payload.allowed,
        )

    @app.post("/v1/dify/management/publish")
    def publish(payload: PublishRequest, session=Depends(session)):  # noqa: B008 - FastAPI dependency
        return service.publish(
            auth.identity(context, session), payload.app_id, payload.revision, payload.draft
        )

    @app.post("/v1/dify/management/versions")
    def versions(payload: AppRequest, session=Depends(session)):  # noqa: B008
        return {"versions": service.versions(auth.identity(context, session), payload.app_id)}

    @app.post("/v1/dify/management/version")
    def change_version(payload: VersionRequest, session=Depends(session)):  # noqa: B008
        return service.change_version(
            auth.identity(context, session), payload.app_id, payload.revision, payload.version_no
        )

    @app.post("/v1/dify/management/studio/apps")
    def studio_apps(payload: StudioAppsRequest, session=Depends(session)):  # noqa: B008
        caller = auth.identity(context, session)
        return service.studio_apps(caller, payload.environment, payload.tenant_id)

    @app.post("/v1/dify/management/operator/studio")
    def operator_studio(payload: OperatorStudioRequest, session=Depends(session)):  # noqa: B008
        caller = auth.identity(context, session)
        return service.operator_studio(
            caller,
            app_id=payload.app_id,
            environment=payload.environment,
            tenant_id=payload.tenant_id,
            session=session,
        )

    @app.post("/v1/dify/management/operator/publish")
    def operator_studio_publish(
        payload: OperatorStudioPublishRequest,
        session=Depends(session),  # noqa: B008
    ):
        caller = auth.identity(context, session)
        return service.publish_operator_studio(
            caller, payload.app_id, payload.revision, payload.prompt, payload.tools
        )

    @app.post("/v1/dify/management/operator/preview", status_code=202)
    def operator_preview(
        payload: OperatorPreviewRequest,
        session=Depends(session),  # noqa: B008
        language: str = Depends(request_language),  # noqa: B008
    ):
        gw_api = _api()
        manager = auth.identity(context, session)
        row = service.authorize_app(manager, payload.app_id)
        if row["entry"] != "operator":
            raise StandardAPIError(403, "OPERATOR_PREVIEW_UNBOUND", "当前应用不是管家端")
        if service.is_remote_app(row):
            raise StandardAPIError(
                409,
                "OPERATOR_PREVIEW_REMOTE_UNSUPPORTED",
                "当前智能体运行于独立客户节点，请前往业务系统管家抽屉进行订单诊断",
            )

        def console_operator_identity():
            return context.self_service_operator_identity(session)

        caller, bearer = console_operator_identity()
        if not gw_api._tenant_in_scope(row["tenant_id"], caller.effective_tenant_id):
            raise operator_cpms.OperatorRefused("OPERATOR_TRIAL_SCOPE_MISMATCH")
        target = node_publication.managed_target(
            context.settings, row["profile_id"], payload.app_id, row["tenant_id"]
        )
        binding = chat_execution.trial_binding(context.settings, payload.app_id)
        if binding is None:
            binding = chat_execution.select_binding(
                context.settings, caller, scenario=operator_cpms.SCENARIO, entry="operator"
            )
        if binding is None or binding.app_id != payload.app_id:
            raise operator_cpms.OperatorRefused("OPERATOR_TRIAL_SCOPE_MISMATCH")
        try:
            manifest = node_publication.compile_native_operator_manifest(
                target, payload.prompt, payload.tools
            )
        except ValueError as exc:
            raise StandardAPIError(400, "OPERATOR_PREVIEW_INVALID", "invalid operator draft") from exc

        def current_console_scope():
            current, token = console_operator_identity()
            if token != bearer:
                raise operator_cpms.OperatorRefused("OPERATOR_TRIAL_LOGIN_CHANGED")
            return current

        previous = (
            gw_api._resolve_conversation(
                context, caller, SimpleNamespace(platform="operator"), payload.conversation_id
            )
            if payload.conversation_id
            else None
        )
        conversation = gw_api._operator_conversation(context, caller, binding, previous, trial=True)
        turn_no = gw_api._begin_conversation_turn(context, caller, conversation, "qa", payload.question)
        try:
            qa = context.runtime.start_operator_cpms(
                context.operator_cpms,
                caller,
                binding,
                payload.order_no,
                payload.question,
                bearer=bearer,
                authorize=current_console_scope,
                base=target.cpms_base_url,
                proxy=target.proxy_base_url,
                conversation_turn=(
                    conversation["conversation_id"],
                    caller.scope_fingerprint,
                    turn_no,
                ),
                language=language,
                trial_manifest=manifest,
            )
        except Exception:
            gw_api._release_conversation_turn(context, conversation, turn_no)
            raise
        return {
            "trial_id": qa["qa_id"],
            "status": qa["status"],
            "conversation_id": conversation["conversation_id"],
        }

    def _resolve_operator_preview_run(payload: OperatorPreviewResultRequest, session: str):
        gw_api = _api()
        manager = auth.identity(context, session)
        row = service.authorize_app(manager, payload.app_id)
        if row["entry"] != "operator":
            raise StandardAPIError(404, "TRIAL_NOT_FOUND", "trial not found")
        caller, bearer = context.self_service_operator_identity(session)
        if not gw_api._tenant_in_scope(row["tenant_id"], caller.effective_tenant_id):
            raise operator_cpms.OperatorRefused("OPERATOR_TRIAL_SCOPE_MISMATCH")
        run = context.agent_run_store.by_qa(payload.trial_id)
        task = context.operator_cpms.tasks.get(run.run_id) if run else None
        binding = (
            task.binding
            if task
            else (chat_execution.binding_for_key(context.settings, run.chat_binding) if run else None)
        )
        is_trial = bool(
            (task and task.trial)
            or (run and (run.snapshot or {}).get("trial"))
            or (run and str(run.chat_binding or "").startswith("operator-trial:"))
        )
        if (
            run is None
            or run.scope_fingerprint != caller.scope_fingerprint
            or binding is None
            or binding.app_id != payload.app_id
            or not is_trial
        ):
            raise StandardAPIError(404, "TRIAL_NOT_FOUND", "trial not found")
        return gw_api, caller, bearer, run

    @app.post("/v1/dify/management/operator/preview/result")
    def operator_preview_result(
        payload: OperatorPreviewResultRequest,
        session=Depends(session),  # noqa: B008
        language: str = Depends(request_language),  # noqa: B008
    ):
        gw_api, caller, bearer, run = _resolve_operator_preview_run(payload, session)
        qa = context.store.get_assistant_question(payload.trial_id, caller.scope_fingerprint)
        if qa is None or not str(qa.get("internal_run_id", "")).startswith(operator_cpms.PREFIX):
            raise StandardAPIError(404, "TRIAL_NOT_FOUND", "trial not found")
        progress = context.operator_cpms.progress(caller, payload.trial_id, qa)
        result = None
        if qa["status"] == "completed":
            rendered = context.operator_cpms.authorize_readback(caller, payload.trial_id, bearer)
            snap = run.snapshot or {}
            evidence_tools = list(
                dict.fromkeys(
                    str(item.get("tool"))
                    for item in (snap.get("evidence_index") or [])
                    if isinstance(item, dict) and item.get("tool")
                )
            )
            report: dict[str, object] = {"summary": rendered["blocks"][0]["text"]}
            if evidence_tools:
                report["evidence_tools"] = evidence_tools
            result = {
                "report": report,
                **({"evidence_tools": evidence_tools} if evidence_tools else {}),
            }
        return {
            "trial_id": payload.trial_id,
            "status": qa["status"],
            "result": result,
            "error_code": qa.get("error_code"),
            "error_message": gw_api._qa_user_message(language, qa.get("error_code"))
            if qa.get("error_code")
            else None,
            "progress": progress,
        }

    @app.post("/v1/dify/management/operator/preview/cancel")
    def operator_preview_cancel(
        payload: OperatorPreviewResultRequest,
        session=Depends(session),  # noqa: B008
    ):
        _gw_api, caller, _bearer, _run = _resolve_operator_preview_run(payload, session)
        qa = context.runtime.cancel_assistant_qa(caller, payload.trial_id)
        context.operator_cpms.progress(caller, payload.trial_id, qa)
        return {"trial_id": payload.trial_id, "status": qa["status"]}

    @app.post("/v1/dify/management/consumer/studio")
    def consumer_studio(payload: ConsumerStudioRequest, session=Depends(session)):  # noqa: B008
        caller = auth.identity(context, session)
        return service.consumer_studio(
            caller,
            app_id=payload.app_id,
            environment=payload.environment,
            tenant_id=payload.tenant_id,
        )

    @app.post("/v1/dify/management/consumer/publish")
    def consumer_studio_publish(
        payload: ConsumerStudioPublishRequest,
        session=Depends(session),  # noqa: B008
    ):
        caller = auth.identity(context, session)
        return service.publish_consumer_studio(
            caller,
            app_id=payload.app_id,
            revision=payload.revision,
            instruction=payload.instruction,
            opening_statement=payload.opening_statement,
            suggested_questions=payload.suggested_questions,
            maximum_iterations=payload.maximum_iterations,
            knowledge_base_ids=payload.knowledge_base_ids,
            live_order_status=payload.live_order_status,
            live_billing_record=payload.live_billing_record,
        )

    @app.post("/v1/dify/management/consumer/preview", status_code=202)
    def consumer_studio_preview(
        payload: ConsumerStudioPreviewRequest,
        session=Depends(session),  # noqa: B008
        language: str = Depends(request_language),  # noqa: B008
    ):
        from aiops_diagnostics.consumer import consumer_documents, consumer_native_runtime
        from aiops_diagnostics.consumer.consumer_knowledge import owned_libraries
        from aiops_diagnostics.consumer.knowledge_access import publication_libraries, require_owned

        gw_api = _api()
        manager = auth.identity(context, session)
        row = service.authorize_app(manager, payload.app_id)
        if row["entry"] != "consumer":
            raise StandardAPIError(403, "TRIAL_SCOPE_MISMATCH", "当前应用不是客户端客服")
        if service.is_remote_app(row):
            raise StandardAPIError(
                409,
                "CONSUMER_PREVIEW_REMOTE_UNSUPPORTED",
                "当前智能体运行于独立客户节点，请前往对应客户环境预览验证",
            )
        caller, _ = gw_api.authenticated_operator_console(context, session)
        if row["environment"] != context.settings.execution_environment or not gw_api._tenant_in_scope(
            row["tenant_id"], caller.effective_tenant_id
        ):
            raise StandardAPIError(403, "TRIAL_SCOPE_MISMATCH", "请使用客户公司账号预览当前客户端")

        dedup_kbs = list(dict.fromkeys(payload.knowledge_base_ids))
        if dedup_kbs:
            try:
                owned = owned_libraries(context.runtime, row["tenant_id"], row["app_id"])
            except ValueError as exc:
                raise StandardAPIError(403, "CONSUMER_KNOWLEDGE_INVALID", "无法核验租户知识库归属") from exc
            owned_ids = {r["knowledge_base_id"] for r in owned}
            if any(kb not in owned_ids for kb in dedup_kbs):
                raise StandardAPIError(403, "CONSUMER_KNOWLEDGE_INVALID", "所选知识库不属于当前租户")
            try:
                require_owned(dedup_kbs, publication_libraries(owned))
            except ValueError as exc:
                raise StandardAPIError(
                    403, "CONSUMER_KNOWLEDGE_NOT_ALLOWED", "所选知识库未授权给客户端使用"
                ) from exc

        if payload.order_no:
            gw_api._require_visible_order(context, caller, payload.order_no)

        def authorize():
            current_caller, _ = gw_api.authenticated_operator_console(context, session)
            if current_caller.scope_fingerprint != caller.scope_fingerprint:
                raise StandardAPIError(403, "TRIAL_SCOPE_MISMATCH", "预览期间登录或授权已变化")

        current_route = service.route_for(row["tenant_id"], "consumer")
        route_ref = SimpleNamespace(
            app_id=row["app_id"],
            tenant_id=row["tenant_id"],
            environment=row["environment"],
            agent_id=current_route.agent_id
            if current_route and current_route.app_id == row["app_id"]
            else "",
            agent_version_no=(
                current_route.agent_version_no
                if current_route and current_route.app_id == row["app_id"]
                else 0
            ),
            revision=current_route.revision if current_route else 0,
            key=f"consumer_service:{row['environment']}:{row['tenant_id']}",
        )
        draft = consumer_native_runtime.NativeConsumerTrial(
            route=route_ref,
            content={
                "content": {
                    "schema": consumer_documents.SCHEMA,
                    "tenant_id": row["tenant_id"],
                    "environment": row["environment"],
                    "state": "published",
                    "mode": "documents",
                },
                "knowledge_base_ids": dedup_kbs,
                "live_order_status": bool(payload.live_order_status),
                "live_billing_record": bool(payload.live_billing_record),
                "callback_version": 6,
                "instruction": payload.instruction,
                "maximum_iterations": payload.maximum_iterations,
                "opening_statement": "",
                "suggested_questions": [],
                "model": "",
            },
            question=payload.question,
            source=SimpleNamespace(app_id=row["app_id"]),
            draft=True,
            authorize=authorize,
        )
        trial = context.runtime.start_trial(
            caller.subject.b_user_id, payload.order_no, draft, language, run_context=caller
        )
        if trial is None:
            raise StandardAPIError(429, "TRIAL_BUSY", "已有预览正在执行", retryable=True)
        return {"trial_id": trial["diagnosis_id"], "status": trial["status"]}

    from aiops_diagnostics.gateway.routers.operator_run_logs import register as register_run_logs

    register_run_logs(app, context, service, session)


def _backfill_knowledge_grants(context, service):
    """首次纳管沿用现役选库；已登记（含已撤销）的库不被重新授权。"""
    from aiops_diagnostics.consumer.knowledge_access import KnowledgeGrants

    settings = context.settings
    grants = KnowledgeGrants(settings.database_file)
    for route in service.routes.all():
        if route.entry != "consumer" or not route.active or route.engine not in {"dify", "native"}:
            continue
        try:
            snapshot = context.agent_manager.store.version(
                route.agent_id, route.tenant_id, route.agent_version_no
            ).snapshot
        except Exception:  # noqa: BLE001 - 读不到版本只是少补一次授权，不影响启动
            continue
        frozen = snapshot.get("consumer_service") or {}
        for knowledge_base_id in frozen.get("knowledge_base_ids") or []:
            if not isinstance(knowledge_base_id, str) or not knowledge_base_id:
                continue
            grants.grant(
                route.tenant_id,
                settings.execution_environment,
                knowledge_base_id,
                "published-backfill",
                backfill=True,
            )
