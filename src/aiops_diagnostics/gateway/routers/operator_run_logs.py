"""受管管家原日志入口；公司身份、当前权限与现有账本共用原接缝。"""

from fastapi import Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from aiops_diagnostics.execution.operator_run_logs import read_runs, read_tenant_runs
from aiops_diagnostics.gateway.schemas import MANAGED_APP_ID_PATTERN
from aiops_diagnostics.onboarding import remote_app_management
from aiops_diagnostics.onboarding import self_service_identity as auth


class LogPage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    app_id: str = Field(pattern=MANAGED_APP_ID_PATTERN)
    page: int = Field(default=1, ge=1, le=1000)
    limit: int = Field(default=20, ge=1, le=50)


class LogDetail(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    app_id: str = Field(pattern=MANAGED_APP_ID_PATTERN)
    run_id: str = Field(pattern=r"^(?:run_[A-Za-z0-9_-]{43}|par_[0-9a-f]{32})$")


def register(app, context, service, session):
    prefix = "/v1/dify/management/run-logs"

    @app.middleware("http")
    async def private_logs(request, call_next):
        if request.url.path.startswith(prefix):
            if request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/json":
                return JSONResponse(
                    status_code=415,
                    content={"error": {"code": "JSON_REQUIRED"}},
                    headers={"Cache-Control": "no-store"},
                )
            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            return response
        return await call_next(request)

    def resolve_access(app_id, session):
        manager = auth.identity(context, session)
        # 日志不走惰性纳管：只读已登记应用，避免读取创建 store 或写 schema。
        row = service.store.app(app_id)
        if not row or row["entry"] != "operator" or not row["tenant_id"] or row["tenant_id"] == "-1":
            raise auth.SetupRefused("SETUP_APP_FORBIDDEN")
        if not service._caller_matches_row_env(manager, row):
            raise auth.SetupRefused("SETUP_ENVIRONMENT_MISMATCH")
        if manager.platform:
            if row["tenant_id"] != manager.tenant_id:
                auth.require_target(context, manager, row["tenant_id"])
            return ("tenant_admin", manager, row)
        if row["tenant_id"] != manager.tenant_id:
            raise auth.SetupRefused("SETUP_APP_FORBIDDEN")
        if service.is_remote_app(row):
            raise auth.SetupRefused("SETUP_PLATFORM_PERMISSION_REQUIRED")
        # 该接缝现场解析公司凭据并 refresh_scope，绝不从请求体接受 caller/tenant。
        caller, _ = context.self_service_operator_identity(session)
        if (
            caller.delegated
            or caller.caller.b_user_id != manager.user_id
            or caller.effective_tenant_id != manager.tenant_id
        ):
            raise auth.SetupRefused("SETUP_IDENTITY_MISMATCH")
        return ("self", caller, row)

    @app.post(prefix)
    def listing(payload: LogPage, session=Depends(session)):  # noqa: B008
        mode, actor, row = resolve_access(payload.app_id, session)
        if mode == "tenant_admin":
            if service.is_remote_app(row):
                res = remote_app_management.remote_operator_run_logs(
                    service, actor, row, page=payload.page, limit=payload.limit
                )
                return {**res, "scope_mode": "tenant_admin"}
            items, more = read_tenant_runs(
                context.agent_run_store,
                row["tenant_id"],
                payload.app_id,
                page=payload.page,
                limit=payload.limit,
            )
            return {"items": items, "page": payload.page, "has_more": more, "scope_mode": "tenant_admin"}
        items, more = read_runs(
            context.agent_run_store, actor, payload.app_id, page=payload.page, limit=payload.limit
        )
        return {"items": items, "page": payload.page, "has_more": more, "scope_mode": "self"}

    @app.post(prefix + "/detail")
    def detail(payload: LogDetail, session=Depends(session)):  # noqa: B008
        mode, actor, row = resolve_access(payload.app_id, session)
        if mode == "tenant_admin":
            if service.is_remote_app(row):
                return remote_app_management.remote_operator_run_logs(
                    service, actor, row, run_id=payload.run_id
                )
            items, _ = read_tenant_runs(
                context.agent_run_store, row["tenant_id"], payload.app_id, run_id=payload.run_id
            )
            if not items:
                raise auth.SetupRefused("OPERATOR_RUN_NOT_FOUND")
            return items[0]
        items, _ = read_runs(context.agent_run_store, actor, payload.app_id, run_id=payload.run_id)
        if not items:
            raise auth.SetupRefused("OPERATOR_RUN_NOT_FOUND")
        return items[0]
