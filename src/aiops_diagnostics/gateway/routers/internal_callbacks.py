"""原生工具中继、回合控制及 Dify 工具和知识回调路由。"""

from __future__ import annotations

import json
from typing import Annotated, Any, Protocol

from fastapi import FastAPI, Header, Request, Response
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from aiops_diagnostics.common.config import Settings
from aiops_diagnostics.consumer import (
    consumer_agent,
    consumer_knowledge,
)
from aiops_diagnostics.consumer.knowledge_access import catalogue_workspace
from aiops_diagnostics.data.charging_status import ChargingStatusError
from aiops_diagnostics.dify import (
    DIFY_RUN_RUNNING,
    DIFY_RUN_SUCCEEDED,
    DifyWorkspaceError,
)
from aiops_diagnostics.execution import (
    chat_data_grant,
    chat_execution,
)
from aiops_diagnostics.execution.agent_runs import (
    scope_from_json,
)
from aiops_diagnostics.gateway.dependencies import GatewayDeps
from aiops_diagnostics.gateway.errors import StandardAPIError
from aiops_diagnostics.gateway.remote_tool_endpoint import handle_remote_tool_execute
from aiops_diagnostics.identity.query_scope import resolve_query_scope
from aiops_diagnostics.knowledge import knowledge_delegation
from aiops_diagnostics.knowledge.knowledge_retrieval import KnowledgeSearchUnavailable


class CatalogueTokenDispatcher(Protocol):
    """按凭据前缀注册的内部知识目录分发协议（ADR-0384）。"""

    def __call__(self, context: Any, token: str) -> dict[str, Any]: ...


class ConsumerCallbackDispatcher(Protocol):
    """按凭据前缀注册的 C 端内部取数回调分发协议（ADR-0384）。"""

    async def __call__(self, context: Any, request: Request, capability: str | None, token: str) -> Any: ...


def _context_dispatcher_map(context: Any, attr: str) -> dict[str, Any] | None:
    try:
        inst_dict = object.__getattribute__(context, "__dict__")
    except AttributeError:
        return None
    mapping = inst_dict.get(attr) if isinstance(inst_dict, dict) else None
    return mapping if isinstance(mapping, dict) else None


def register_catalogue_token_dispatcher(
    context: Any,
    prefix: str,
    handler: CatalogueTokenDispatcher,
) -> None:
    """向 Gateway 上下文注册知识目录凭据前缀处理器（如 ``onboarding`` 注册 ``ckx_``）。"""
    if not isinstance(prefix, str) or not prefix:
        raise ValueError("catalogue token prefix must be a non-empty string")
    dispatchers = _context_dispatcher_map(context, "catalogue_token_dispatchers")
    if dispatchers is None:
        dispatchers = {}
        context.catalogue_token_dispatchers = dispatchers
    dispatchers[prefix] = handler


def register_consumer_callback_dispatcher(
    context: Any,
    prefix: str,
    handler: ConsumerCallbackDispatcher,
) -> None:
    """向 Gateway 上下文注册 C 端内部回调凭据前缀处理器（如 ``onboarding`` 注册 ``ect_``）。"""
    if not isinstance(prefix, str) or not prefix:
        raise ValueError("consumer callback token prefix must be a non-empty string")
    dispatchers = _context_dispatcher_map(context, "consumer_callback_dispatchers")
    if dispatchers is None:
        dispatchers = {}
        context.consumer_callback_dispatchers = dispatchers
    dispatchers[prefix] = handler


def _match_prefix_dispatcher(dispatchers: Any, token: str) -> Any | None:
    if not isinstance(dispatchers, dict):
        return None
    for prefix in sorted(dispatchers, key=len, reverse=True):
        if token.startswith(prefix):
            return dispatchers[prefix]
    return None


def register(app: FastAPI, context: Any, deps: GatewayDeps, api: Any) -> None:
    del deps
    selected_settings = context.settings
    from aiops_diagnostics.gateway import native_turn_control

    native_turn_control.register(app, context)

    @app.post("/v1/internal/remote-tools/execute")
    async def remote_tool_execute(request: Request) -> JSONResponse:
        """客户边缘单跳签名只读工具服务端点（ADR-0387）。"""
        return await handle_remote_tool_execute(context, request)

    @app.post("/v1/operator-tools/{tool}")
    def operator_tool_invoke(tool: str) -> JSONResponse:
        return JSONResponse(
            status_code=403,
            content={"error": {"code": "OPERATOR_GRANT_REJECTED", "message": "工具仅限原生运行调用"}},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/v1/internal/consumer-knowledge/catalogue")
    def consumer_knowledge_catalogue(
        response: Response,
        authorization: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        presented = (authorization or "").removeprefix("Bearer ")
        catalogue_dispatcher = _match_prefix_dispatcher(
            getattr(context, "catalogue_token_dispatchers", None), presented
        )
        if catalogue_dispatcher is not None:
            return catalogue_dispatcher(context, presented)
        if presented.startswith(knowledge_delegation.PREFIX):
            try:
                scope = knowledge_delegation.authorize(context.settings, presented)
                result = knowledge_delegation.catalogue(context, scope)
            except (
                ValueError,
                knowledge_delegation.DelegationRefused,
                KnowledgeSearchUnavailable,
            ) as exc:
                raise StandardAPIError(403, "KNOWLEDGE_CATALOGUE_FORBIDDEN", "知识目录凭据无效") from exc
            return {
                "libraries": [{"knowledge_base_id": scope[4], "name": result["knowledge_items"][0]["name"]}]
            }
        try:
            workspace = catalogue_workspace(
                presented,
                context.settings.internal_token_secret,
                context.settings.environment,
            )
            tenant = context.dify_workspaces.tenant_for_workspace(workspace, context.settings.environment)
        except (ValueError, DifyWorkspaceError) as exc:
            raise StandardAPIError(403, "KNOWLEDGE_CATALOGUE_FORBIDDEN", "知识目录凭据无效") from exc
        try:
            if context.settings.knowledge_delegation_file:
                libraries = consumer_knowledge.workspace_libraries(context.runtime, tenant, workspace)
            else:
                libraries = context.runtime.kb_search_client.for_tenant(tenant).list_knowledge_bases()
        except (ValueError, RuntimeError, AttributeError) as exc:
            raise api._runtime_unavailable(
                "KNOWLEDGE_CATALOGUE_UNAVAILABLE", "知识库目录暂不可用", exc
            ) from exc
        return {
            "libraries": [{"knowledge_base_id": r["knowledge_base_id"], "name": r["name"]} for r in libraries]
        }

    @app.post("/v1/internal/consumer-knowledge")
    @app.post("/v1/internal/consumer-data/{capability}")
    async def consumer_knowledge_context(
        request: Request,
        response: Response,
        authorization: Annotated[str | None, Header()] = None,
    ) -> Any:
        response.headers["Cache-Control"] = "no-store"
        capability = request.path_params.get("capability")
        if capability is not None and capability not in {"knowledge", "status", "billing", "agent"}:
            raise StandardAPIError(404, "CONSUMER_CAPABILITY_UNKNOWN", "未知取数能力")
        if not authorization or not authorization.startswith("Bearer "):
            raise StandardAPIError(401, "GRANT_REQUIRED", "knowledge grant required")
        bearer_token = authorization[7:]
        callback_dispatcher = _match_prefix_dispatcher(
            getattr(context, "consumer_callback_dispatchers", None), bearer_token
        )
        if callback_dispatcher is not None:
            return await callback_dispatcher(context, request, capability, bearer_token)
        try:
            raw = bytearray()
            async for part in request.stream():
                raw.extend(part)
                if len(raw) > 6000:
                    raise StandardAPIError(413, "PHOTO_CONTEXT_INVALID", "image context too large")
            image_text = raw.decode("utf-8")
            if capability == "agent":

                def own_orders(scope):
                    with api.scoped_mysql_source(
                        Settings.from_config(context.settings.server_config_file), resolve_query_scope(scope)
                    ) as source:
                        return source.list_orders(page=1, page_size=5)

                return await run_in_threadpool(
                    consumer_agent.callback,
                    context.runtime,
                    authorization[7:],
                    json.loads(image_text or "{}"),
                    read_snapshot=lambda scope, order, kind: api._authorized_consumer_snapshot(
                        context.settings, scope, order, kind, include_composition=True
                    ),
                    list_orders=own_orders,
                )
            # 历史 callback_version 1–5 回调（/v1/internal/consumer-knowledge 与
            # /v1/internal/consumer-data/{knowledge,status,billing}）已按 ADR-0383 退役：
            # 先核验一次性凭据（无效或目录凭据返回 401），再显式拒返 403 提示改用 v6 agent 回调。
            chat_data_grant.usable(
                chat_data_grant.DataGrantStore(context.store.path).by_token(authorization[7:])
            )
            raise StandardAPIError(
                403,
                "GRANT_CAPABILITY_MISMATCH",
                "legacy consumer callbacks (< v6) are retired; use /v1/internal/consumer-data/agent",
            )
        except chat_data_grant.DataGrantError as exc:
            raise StandardAPIError(401, exc.code, "knowledge grant refused") from exc
        except chat_execution.ChatRunUnavailable as exc:
            raise StandardAPIError(exc.http_status, exc.code, str(exc)) from exc
        except (ValueError, OSError, ChargingStatusError) as exc:
            raise api._runtime_unavailable("KNOWLEDGE_UNAVAILABLE", "knowledge unavailable", exc) from exc

    @app.post("/v1/internal/charging-status/dify-read")
    def dify_chat_read(
        response: Response,
        authorization: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any]:
        """Dify Workflow 一次性取数授权回调端点。"""
        response.headers["Cache-Control"] = "no-store"
        token = (authorization or "").removeprefix("Bearer ").strip()
        grants = chat_data_grant.DataGrantStore(context.store.path)
        try:
            grant = chat_data_grant.usable(grants.by_token(token))
        except chat_data_grant.DataGrantError as exc:
            raise StandardAPIError(401, exc.code, "data grant refused") from exc
        runs = context.dify_run_store
        run = runs.by_qa(grant.qa_id)
        if run is None:
            raise StandardAPIError(401, "GRANT_UNKNOWN", "data grant refused")
        if (run.order_no, run.environment, run.workflow_id) != (
            grant.order_no,
            grant.environment,
            grant.workflow_id,
        ) or not api._same_tenant_as_grant(run.tenant_id, grant.tenant_id):
            raise StandardAPIError(401, "GRANT_SCOPE_MISMATCH", "data grant refused")
        api._require_dify_grant_visible(context, run)
        latest = runs.get(run.run_id)
        if latest is None or latest.state not in {DIFY_RUN_RUNNING, DIFY_RUN_SUCCEEDED}:
            raise StandardAPIError(403, "DIFY_RUN_NOT_ACTIVE", "dify run is not active")
        try:
            current = chat_data_grant.usable(grants.by_id(grant.grant_id))
        except chat_data_grant.DataGrantError as exc:
            raise StandardAPIError(401, exc.code, "data grant refused") from exc
        api._require_dify_binding_current(context, run)

        existing = runs.snapshot(run.run_id)
        if existing is not None:
            return existing
        if not grants.consume(current.grant_id):
            raise StandardAPIError(409, "GRANT_ALREADY_CONSUMED", "data grant already used")
        try:
            snapshot = api._authorized_charging_snapshot(
                selected_settings, scope_from_json(run.scope_json), grant.order_no
            )
        except (ChargingStatusError, StandardAPIError) as exc:
            raise StandardAPIError(502, "CHARGING_STATUS_UNAVAILABLE", "charging status unavailable") from exc
        api._require_dify_grant_visible(context, run)
        try:
            chat_data_grant.usable(grants.by_id(grant.grant_id))
        except chat_data_grant.DataGrantError as exc:
            raise StandardAPIError(401, exc.code, "data grant refused") from exc
        latest_now = runs.get(run.run_id)
        if latest_now is None or latest_now.state != DIFY_RUN_RUNNING:
            raise StandardAPIError(403, "DIFY_RUN_NOT_ACTIVE", "dify run is not active")
        api._require_dify_binding_current(context, run)
        runs.store_snapshot(run.run_id, snapshot)
        return snapshot
