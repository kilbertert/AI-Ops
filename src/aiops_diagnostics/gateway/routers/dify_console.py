"""Dify 外部知识检索、工作区解析与受管客户端草稿试运行路由（ADR-0375 / ADR-0377）。

旧 ``/v1/dify/trial``、``/v1/dify/trial/{trial_id}``、``/v1/dify/trial/{trial_id}/cancel``
已按 ADR-0377 退役；管家预览迁入 ``/v1/dify/management/operator/preview*``，
客户端客服预览继续使用 ``/v1/dify/management/trial*``。
"""

from __future__ import annotations

import contextlib
import secrets
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, Request, status

from aiops_diagnostics.consumer import consumer_intent, consumer_trial
from aiops_diagnostics.dify import (
    DIFY_KNOWLEDGE_LIST_PATH,
    DIFY_RETRIEVAL_PATH,
    DIFY_WORKSPACE_UNRESOLVED,
    DifyIdentity,
    DifyRequestError,
    DifyWorkspaceError,
    dify_records,
    parse_dify_retrieval_request,
)
from aiops_diagnostics.gateway.dependencies import GatewayDeps, request_language
from aiops_diagnostics.gateway.errors import StandardAPIError
from aiops_diagnostics.gateway.schemas import (
    ManagedTrialRequest,
    ManagedTrialResultRequest,
)
from aiops_diagnostics.identity.scope_context import ScopeContext
from aiops_diagnostics.knowledge import knowledge_delegation
from aiops_diagnostics.knowledge.knowledge_retrieval import (
    KnowledgeSearchUnavailable,
    normalize_search_response,
)
from aiops_diagnostics.onboarding import candidate_knowledge, self_service_identity


def register(app: FastAPI, context: Any, deps: GatewayDeps, api: Any) -> None:

    def managed_trial_caller(request: Request, app_id: str) -> ScopeContext:
        session = request.headers.get("X-AIOps-Console-Session", "")
        row = context.self_service.authorize_app(self_service_identity.identity(context, session), app_id)
        caller, _ = api.authenticated_operator_console(context, session)
        if (
            row["entry"] != "consumer"
            or row["environment"] != context.settings.execution_environment
            or not api._tenant_in_scope(row["tenant_id"], caller.effective_tenant_id)
        ):
            raise StandardAPIError(403, "TRIAL_SCOPE_MISMATCH", "请使用客户公司账号预览当前客户端")
        return caller

    def managed_trial_result(
        payload: ManagedTrialResultRequest, request: Request
    ) -> tuple[Any, dict[str, Any]]:
        caller = managed_trial_caller(request, payload.app_id)
        trial = context.runtime.get_trial(caller, payload.trial_id)
        if not trial or trial.get("trial_source_app_id") != payload.app_id:
            raise StandardAPIError(404, "TRIAL_NOT_FOUND", "trial not found")
        return caller, trial

    @app.post(DIFY_RETRIEVAL_PATH)
    def dify_retrieval(
        payload: dict[str, Any],
        identity: DifyIdentity = Depends(deps.dify_shared_credential),  # noqa: B008
    ) -> dict[str, Any]:
        """Dify External Knowledge API 检索适配入口。"""
        try:
            request = parse_dify_retrieval_request(payload, max_top_k=context.settings.kb_search_max_results)
        except DifyRequestError as exc:
            raise StandardAPIError(status.HTTP_400_BAD_REQUEST, exc.code, exc.message) from exc
        if identity.delegated_scope:
            try:
                return knowledge_delegation.retrieve(context, identity.delegated_scope, request)
            except ValueError as exc:
                raise StandardAPIError(403, "DIFY_CREDENTIAL_REJECTED", "credential rejected") from exc
            except KnowledgeSearchUnavailable as exc:
                raise StandardAPIError(
                    502, "DIFY_KNOWLEDGE_UNAVAILABLE", "knowledge unavailable", retryable=True
                ) from exc
        if identity.candidate_scope:
            try:
                return candidate_knowledge.retrieve(context, identity.candidate_scope, request)
            except candidate_knowledge.CandidateKnowledgeError as exc:
                raise StandardAPIError(exc.status, exc.code, str(exc)) from exc

        sources = deps.knowledge_sources(context.settings, context.store)
        binding = sources.resolve(
            request.knowledge_id, fetch_libraries=deps.libraries_for_tenant(context.settings, context.runtime)
        )
        if binding is None or not identity.allows(request.knowledge_id, binding.tenant_id):
            raise StandardAPIError(
                status.HTTP_404_NOT_FOUND, "DIFY_KNOWLEDGE_NOT_FOUND", "knowledge source not found"
            )

        client = context.runtime.kb_search_client
        signer = context.runtime.media_signer
        if client is None or signer is None:
            raise StandardAPIError(
                status.HTTP_502_BAD_GATEWAY,
                "DIFY_KNOWLEDGE_UNAVAILABLE",
                "knowledge retrieval is temporarily unavailable",
                retryable=True,
            )
        top_k = request.top_k or context.settings.kb_search_max_results
        search_client = client.for_tenant(binding.tenant_id) if hasattr(client, "for_tenant") else client
        try:
            raw = search_client.search(binding.knowledge_base_ids, request.query, top_k)
            chunks = normalize_search_response(
                raw,
                tenant_id=binding.tenant_id,
                agent_version=f"dify:{binding.knowledge_id}",
                session_id=None,
                knowledge_base_ids=binding.knowledge_base_ids,
                media_signer=signer,
                max_results=top_k,
            )
        except KnowledgeSearchUnavailable as exc:
            raise StandardAPIError(
                status.HTTP_502_BAD_GATEWAY,
                "DIFY_KNOWLEDGE_UNAVAILABLE",
                "knowledge retrieval is temporarily unavailable",
                retryable=True,
            ) from exc
        return {
            "records": dify_records(
                chunks,
                score_threshold=request.score_threshold,
                public_base_url=context.settings.public_base_url,
            )
        }

    @app.get(DIFY_KNOWLEDGE_LIST_PATH)
    def dify_knowledge_list(
        identity: DifyIdentity = Depends(deps.dify_shared_credential),  # noqa: B008
    ) -> dict[str, Any]:
        """列出当前凭据可访问的已登记外部知识源。"""
        if identity.delegated_scope:
            try:
                return knowledge_delegation.catalogue(context, identity.delegated_scope)
            except ValueError as exc:
                raise StandardAPIError(403, "DIFY_CREDENTIAL_REJECTED", "credential rejected") from exc
            except KnowledgeSearchUnavailable as exc:
                raise StandardAPIError(
                    502, "DIFY_KNOWLEDGE_UNAVAILABLE", "knowledge unavailable", retryable=True
                ) from exc
        if identity.candidate_scope:
            try:
                return candidate_knowledge.catalogue(context, identity.candidate_scope)
            except candidate_knowledge.CandidateKnowledgeError as exc:
                raise StandardAPIError(exc.status, exc.code, str(exc)) from exc
        sources = deps.knowledge_sources(context.settings, context.store)
        bindings = sources.visible(
            identity, fetch_libraries=deps.libraries_for_tenant(context.settings, context.runtime)
        )
        items = [
            {
                "knowledge_id": binding.knowledge_id,
                "name": binding.display_name or binding.knowledge_id,
                "knowledge_base_ids": list(binding.knowledge_base_ids),
            }
            for binding in bindings
        ]
        return {"knowledge_items": items, "total": len(items)}

    @app.get("/v1/dify/workspace")
    def dify_workspace(
        request: Request,
        tenant_id: str,
        _: None = Depends(deps.dify_workspace_credential),  # noqa: B008
    ) -> dict[str, Any]:
        """按受控部署/目录环境与租户反查已登记的 Dify workspace id（只查不建）。"""
        if "environment" in request.query_params:
            raise StandardAPIError(
                status.HTTP_400_BAD_REQUEST,
                "DIFY_WORKSPACE_ENVIRONMENT_NOT_ACCEPTED",
                "environment comes from this deployment's identity, not from the request",
            )
        header_env = (request.headers.get("X-AIOps-Workspace-Environment") or "").strip()
        reg_path = self_service_identity.management_registry_path(context)
        if header_env == "*" and tenant_id == "__catalogue__":
            if not reg_path:
                raise StandardAPIError(
                    status.HTTP_404_NOT_FOUND,
                    "ENVIRONMENT_REGISTRY_UNAVAILABLE",
                    "environment registry is not configured",
                )
            from aiops_diagnostics.onboarding import registry as env_registry

            try:
                doc = env_registry.load(reg_path)
            except env_registry.RegistryError as exc:
                raise StandardAPIError(
                    status.HTTP_404_NOT_FOUND, "ENVIRONMENT_REGISTRY_UNAVAILABLE", str(exc)
                ) from exc
            return {"registry": doc}

        target_env = header_env or context.settings.environment
        if target_env != context.settings.environment:
            from aiops_diagnostics.gateway.deployment_environment import canonical_environment
            from aiops_diagnostics.onboarding import registry as env_registry

            try:
                target_env = canonical_environment(target_env)
                if not reg_path:
                    raise env_registry.RegistryError("ENVIRONMENT_NOT_REGISTERED")
                env_registry.EnvironmentRegistry(reg_path, target_env).entry()
            except (ValueError, env_registry.RegistryError) as exc:
                raise StandardAPIError(
                    status.HTTP_404_NOT_FOUND,
                    "DIFY_WORKSPACE_UNRESOLVED",
                    f"环境 {target_env} 未登记或不可解析",
                ) from exc

        from aiops_diagnostics.common.platform_constants import DIFY_PLATFORM_WORKSPACE_ID
        # DIFY_WORKSPACE_UNRESOLVED 已从 aiops_diagnostics.dify 门面导入

        if tenant_id == DIFY_PLATFORM_WORKSPACE_ID:
            platform_ws = ""
            try:
                platform_ws = context.dify_workspaces.resolve(DIFY_PLATFORM_WORKSPACE_ID, target_env)
            except DifyWorkspaceError as exc:
                if exc.code != DIFY_WORKSPACE_UNRESOLVED:
                    raise StandardAPIError(
                        exc.http_status, exc.code, exc.message, retryable=exc.retryable
                    ) from exc
            tenant_ws: list[str] = []
            if reg_path:
                from aiops_diagnostics.onboarding import registry as env_registry

                with contextlib.suppress(env_registry.RegistryError):
                    enabled_ids = sorted(
                        env_registry.EnvironmentRegistry(reg_path, target_env).enabled_tenant_ids()
                    )
                    for tid in enabled_ids:
                        with contextlib.suppress(DifyWorkspaceError, ValueError):
                            ws = context.dify_workspaces.resolve(tid, target_env)
                            if ws and ws not in tenant_ws:
                                tenant_ws.append(ws)
            workspace_ids = [
                *([platform_ws] if platform_ws else []),
                *[ws for ws in tenant_ws if ws != platform_ws],
            ]
            if not workspace_ids:
                raise StandardAPIError(
                    status.HTTP_404_NOT_FOUND,
                    DIFY_WORKSPACE_UNRESOLVED,
                    f"环境 {target_env} 还没有可用 workspace",
                )
            return {
                "workspace_id": workspace_ids[0],
                "workspace_ids": workspace_ids,
                "environment": target_env,
            }

        try:
            workspace_id = context.dify_workspaces.resolve(tenant_id, target_env)
        except DifyWorkspaceError as exc:
            raise StandardAPIError(exc.http_status, exc.code, exc.message, retryable=exc.retryable) from exc
        except ValueError as exc:
            raise StandardAPIError(
                status.HTTP_400_BAD_REQUEST, "DIFY_WORKSPACE_TENANT_INVALID", str(exc)
            ) from exc
        return {"workspace_id": workspace_id, "workspace_ids": [workspace_id], "environment": target_env}

    @app.post("/v1/dify/management/trial", status_code=202)
    def managed_consumer_trial(
        payload: ManagedTrialRequest,
        request: Request,
        _: None = Depends(deps.dify_trial_credential),  # noqa: B008
        language: str = Depends(request_language),  # noqa: B008
    ) -> dict[str, Any]:
        caller = managed_trial_caller(request, payload.app_id)
        if payload.order_no:
            api._require_visible_order(context, caller, payload.order_no)
        draft = api._workflow_trial_draft(context, payload.app_id, caller, payload.question, payload.order_no)
        if not isinstance(draft, consumer_trial.ConsumerTrial):
            raise StandardAPIError(409, "TRIAL_TARGET_INVALID", "当前应用不是客户端客服编排")

        def authorize():
            current = managed_trial_caller(request, payload.app_id)
            if current.scope_fingerprint != caller.scope_fingerprint:
                raise StandardAPIError(403, "TRIAL_SCOPE_MISMATCH", "预览期间登录或授权已变化")

        draft.authorize = authorize
        trial = context.runtime.start_trial(
            caller.subject.b_user_id, payload.order_no, draft, language, run_context=caller
        )
        if trial is None:
            raise StandardAPIError(429, "TRIAL_BUSY", "已有预览正在执行", retryable=True)
        return {"trial_id": trial["diagnosis_id"], "status": trial["status"]}

    def managed_trial_read_credential(
        authorization: Annotated[str | None, Header()] = None,
    ) -> None:
        """兼容 Dify 试用凭据与零 Dify 原生工作台发布凭据，服务 ``trial/result`` 与 ``trial/cancel``。"""
        trial_key = context.settings.dify_trial_api_key
        publish_key = context.settings.dify_publish_api_key if context.settings.operator_profiles_file else ""
        if not trial_key and not publish_key:
            raise StandardAPIError(status.HTTP_404_NOT_FOUND, "DIFY_TRIAL_UNAVAILABLE", "route not found")
        if not authorization or not authorization.startswith("Bearer "):
            raise StandardAPIError(
                status.HTTP_401_UNAUTHORIZED, "DIFY_CREDENTIAL_REQUIRED", "bearer credential required"
            )
        presented = authorization.removeprefix("Bearer ").strip().encode("utf-8")
        if (trial_key and secrets.compare_digest(trial_key.encode("utf-8"), presented)) or (
            publish_key and secrets.compare_digest(publish_key.encode("utf-8"), presented)
        ):
            return
        raise StandardAPIError(status.HTTP_403_FORBIDDEN, "DIFY_CREDENTIAL_REJECTED", "credential rejected")

    @app.post("/v1/dify/management/trial/result")
    def read_managed_consumer_trial(
        payload: ManagedTrialResultRequest,
        request: Request,
        _: None = Depends(managed_trial_read_credential),  # noqa: B008
        language: str = Depends(request_language),  # noqa: B008
    ) -> dict[str, Any]:
        caller, trial = managed_trial_result(payload, request)
        if trial.get("result"):
            api._require_workflow_trial_result(context, caller, trial)
        return {
            "trial_id": payload.trial_id,
            "status": trial["status"],
            "result": trial.get("result"),
            "error_code": trial.get("error_code"),
            "error_message": consumer_intent.trial_message(trial["error_code"], language)
            if trial.get("error_code")
            else None,
        }

    @app.post("/v1/dify/management/trial/cancel")
    def cancel_managed_consumer_trial(
        payload: ManagedTrialResultRequest,
        request: Request,
        _: None = Depends(managed_trial_read_credential),  # noqa: B008
    ) -> dict[str, Any]:
        caller, _trial = managed_trial_result(payload, request)
        result = context.runtime.cancel_trial(caller, payload.trial_id)
        return {"trial_id": payload.trial_id, "status": result["status"]}
