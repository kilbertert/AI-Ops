"""Dify同源桥后的受控业务管理端点。"""

import hmac
import json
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
from aiops_diagnostics.execution.node_publication import NodeRouteConflict
from aiops_diagnostics.onboarding import self_service_identity as auth
from aiops_diagnostics.onboarding.managed_apps import SelfService


class AppRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    app_id: str = Field(pattern=r"^[a-f0-9-]{36}$")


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


def register(app, context):
    service = SelfService(context)
    context.self_service = service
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

    from aiops_diagnostics.gateway.routers.operator_run_logs import register as register_run_logs

    register_run_logs(app, context, service, session)


def _backfill_knowledge_grants(context, service):
    """首次纳管沿用现役选库；已登记（含已撤销）的库不被重新授权。"""
    from aiops_diagnostics.consumer.knowledge_access import KnowledgeGrants

    settings = context.settings
    grants = KnowledgeGrants(settings.database_file)
    for route in service.routes.all():
        if route.entry != "consumer" or not route.active or route.engine != "dify":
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
