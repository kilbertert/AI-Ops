"""Gateway Dify 受管试用草稿、工作区解析与发布审计辅助（ADR-0375）。

旧 ``/v1/dify/{publish,retract,restore,versions}`` 与 ``/v1/operator/publish`` 编排已退役，
正式发布与版本切换统一经 ``dify/self_service.py``（``/v1/dify/management/*``）执行。
本模块保留单向依赖（不反向导入 ``gateway_api``）。
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

from aiops_diagnostics.consumer import consumer_knowledge
from aiops_diagnostics.dify import (
    DifyAppBinding,
    DifyDslClient,
    DifyDslSource,
    DifyWorkspaceError,
    SelfServiceStore,
    TrialInitiator,
    workflow_content,
)
from aiops_diagnostics.execution import chat_execution
from aiops_diagnostics.gateway.errors import StandardAPIError
from aiops_diagnostics.identity.order_identity import order_identifier_candidates
from aiops_diagnostics.identity.scope_context import ScopeContext
from aiops_diagnostics.publication.route_advancement import (
    _key_ref_for as _key_ref_for,
)
from aiops_diagnostics.publication.route_advancement import (
    advance_route_binding as _advance_route_binding,  # noqa: F401 - 供 gateway_api 兼容重导出
)


def _trial_run_context(context: Any, initiator: TrialInitiator | None) -> Any:
    """试运行的范围：**提交与读取都走这里**，因为两者必须算出同一个指纹。"""
    if initiator is None:
        return context.runtime.trial_run_context()
    return context.runtime.trial_context_for(initiator)


def _record_publish_audit(
    context: Any,
    *,
    app_id: str,
    action: str,
    reason_code: str,
    initiator: tuple[str, str, str],
    binding: Any = None,
    version_no: int | None = None,
) -> None:
    """Write one ledger row, best-effort. **Never raises into the publish path.**"""
    company_user_id, company_username, dify_account_id = initiator
    store = getattr(context, "store", None)
    if store is None or not hasattr(store, "record_publish_audit"):  # pragma: no cover
        return
    with contextlib.suppress(Exception):
        store.record_publish_audit(
            app_id=app_id[:128],
            action=action,
            reason_code=reason_code[:64],
            tenant_id=str(getattr(binding, "tenant_id", "") or "")[:128],
            business_entry=str(getattr(binding, "business_entry", "") or "")[:64],
            agent_name=str(getattr(binding, "agent_name", "") or "")[:128],
            company_user_id=company_user_id,
            company_username=company_username,
            dify_account_id=dify_account_id,
            version_no=version_no,
        )


class _TenantOnly:
    """只带租户的审计条目：解析失败时绑定还没查到，但"哪个租户"已经知道。"""

    tenant_id: str
    business_entry = ""
    agent_name = ""

    def __init__(self, tenant_id: str) -> None:
        self.tenant_id = tenant_id


def _workspace_for_tenant(
    context: Any, tenant_id: str, *, initiator: tuple[str, str, str] = ("", "", "")
) -> str:
    """拿到**这个租户**的 workspace，或拒绝（#884 发布 / #885 试运行）。"""
    try:
        return context.dify_workspaces.resolve(tenant_id, context.settings.environment)
    except DifyWorkspaceError as exc:
        _record_publish_audit(
            context,
            app_id="",
            action="refused",
            reason_code=exc.code,
            initiator=initiator,
            binding=_TenantOnly(tenant_id),
        )
        raise StandardAPIError(exc.http_status, exc.code, exc.message, retryable=exc.retryable) from exc


def _managed_app_route(context: Any, app_id: str):
    from aiops_diagnostics.consumer.consumer_publication import route_scenario
    from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore

    binding = next((item for item in context.runtime.dify_app_registry.all() if item.app_id == app_id), None)
    if binding is None:
        raise StandardAPIError(404, "DIFY_APP_NOT_BOUND", "app not bound")
    if not context.settings.chat_route_bindings_file or not context.settings.execution_environment:
        raise StandardAPIError(404, "CHAT_ROUTE_BINDINGS_DISABLED", "managed routes disabled")
    store = ChatRouteBindingStore(Path(context.settings.chat_route_bindings_file))
    row = store.get(
        context.settings.execution_environment,
        binding.tenant_id,
        binding.business_entry,
        route_scenario(context.settings, binding),
    )
    if row is None or row.app_id != app_id:
        raise StandardAPIError(409, "CHAT_ROUTE_BINDING_MISMATCH", "app route not found")
    workspace = _workspace_for_tenant(context, binding.tenant_id)
    return binding, row, workspace


def _managed_app_draft(context: Any, app_id: str):
    """受管但还没成为正式版的副本：给试用一条**合成**路由，不写任何指针。"""
    # DifyAppBinding / SelfServiceStore 已从 aiops_diagnostics.dify 门面导入
    from aiops_diagnostics.execution.chat_route_bindings import RouteBinding

    row = SelfServiceStore(context.settings.database_file).app(app_id)
    if row is None:
        raise StandardAPIError(404, "DIFY_APP_NOT_BOUND", "app not bound")
    if row["entry"] != "consumer":
        raise StandardAPIError(409, "DIFY_APP_NOT_CONSUMER", "draft preview is for consumer apps")
    if not context.settings.chat_route_bindings_file or not context.settings.execution_environment:
        raise StandardAPIError(404, "CHAT_ROUTE_BINDINGS_DISABLED", "managed routes disabled")
    workspace = _workspace_for_tenant(context, row["tenant_id"])
    binding = DifyAppBinding(row["tenant_id"], "consumer", app_id, row["agent_name"])
    route = RouteBinding(
        environment=context.settings.execution_environment,
        tenant_id=row["tenant_id"],
        entry="consumer",
        scenario="consumer_service",
        engine="dify",
        agent_id="",
        agent_version_no=0,
        app_id=app_id,
        state="draft",
        revision=0,
    )
    return binding, route, workspace


def _tenant_in_scope(record_tenant: object, allowed_tenant: object) -> bool:
    """这一行的租户是否落在给定范围内 —— 用共享规则判，不就地写比较。"""
    from aiops_diagnostics.identity.order_visibility import (
        TenantVisibility,
        normalize_tenant,
        visible_orders,
    )

    allowed = normalize_tenant(allowed_tenant)
    if allowed is None:
        return False
    visibility = TenantVisibility(allowed=frozenset({allowed}))
    return bool(visible_orders([{"tenant_id": record_tenant}], visibility).rows)


def _workflow_trial_draft(
    context: Any, app_id: str, run_context: ScopeContext, question="check order status", selected_order=""
):
    from aiops_diagnostics.execution.dify_workflow_trial import WorkflowTrial

    try:
        binding, row, workspace = _managed_app_route(context, app_id)
        draft = False
    except StandardAPIError:
        binding, row, workspace = _managed_app_draft(context, app_id)
        draft = True
    if (not draft and not row.active) or not _tenant_in_scope(
        binding.tenant_id, run_context.effective_tenant_id
    ):
        raise StandardAPIError(403, "TRIAL_SCOPE_MISMATCH", "trial scope does not match the bound app")
    source = DifyDslSource(
        context.settings.dify_console_base_url, app_id, context.settings.dify_console_api_key, workspace
    )
    if row.engine == "node":
        from aiops_diagnostics.execution.node_publication import NodeTrial, candidate, target_for

        target = target_for(context.settings, binding)
        if target is None:
            raise StandardAPIError(409, "NODE_TARGET_MISSING", "node target unavailable")
        if target.entry == "operator":
            raise StandardAPIError(
                409, "OPERATOR_TRIAL_IDENTITY_REQUIRED", "operator trial requires company authorization"
            )
        return NodeTrial(candidate(source, target), row)
    dsl = DifyDslClient(source).export_dsl()
    if row.scenario == chat_execution.SCENARIO_CONSUMER_SERVICE:
        from aiops_diagnostics.consumer import consumer_documents
        from aiops_diagnostics.consumer.agent_contract import publication_settings
        from aiops_diagnostics.consumer.consumer_publication import frozen_settings, target_for
        from aiops_diagnostics.consumer.consumer_trial import ConsumerTrial
        # workflow_content 已从 aiops_diagnostics.dify 门面导入

        target = target_for(context.settings, binding)
        if target is None:
            raise StandardAPIError(409, "CONSUMER_TARGET_MISSING", "consumer trial target missing")
        candidates = set(order_identifier_candidates(question))
        if candidates and candidates != {selected_order}:
            raise StandardAPIError(400, "TRIAL_ORDER_MISMATCH", "试用问题与选定订单不一致")
        try:
            frozen = publication_settings(
                workflow_content(dsl),
                frozen_settings(target, documents=consumer_documents.enabled(workflow_content(dsl))),
                context.settings.public_base_url,
                owned_libraries=lambda: consumer_knowledge.owned_libraries(
                    context.runtime, row.tenant_id, row.app_id
                ),
            )
        except ValueError as exc:
            raise StandardAPIError(409, "CONSUMER_FLOW_INVALID", str(exc)) from exc
        if row.engine == chat_execution.ENGINE_NATIVE:
            from aiops_diagnostics.gateway.native_agent_runtime import NativeAgentTrial
            from aiops_diagnostics.publication.agent_spec import AgentSpecError
            from aiops_diagnostics.publication.dify_dsl_sync import compile_dsl_to_agent_spec

            try:
                spec = compile_dsl_to_agent_spec(dsl, entry="consumer", consumer_settings=frozen)
            except (ValueError, AgentSpecError) as exc:
                raise StandardAPIError(409, "CONSUMER_FLOW_INVALID", str(exc)) from exc
            return NativeAgentTrial(
                spec=spec,
                route=row,
                question=question,
                source=source,
                content=frozen.get("content") if isinstance(frozen.get("content"), dict) else None,
                draft=draft,
            )
        return ConsumerTrial(dsl, source, row, frozen, question, draft=draft)
    return WorkflowTrial(dsl, source, row)


def _publish_allowlist(configured: tuple[str, ...], settings: Any) -> tuple[str, ...]:
    """发布门的模型白名单 = 平台注册表的模型 + 各 profile 已批准的端模型。"""
    profiles_file = getattr(settings, "operator_profiles_file", "")
    if not profiles_file:
        return configured
    from aiops_diagnostics.execution.operator_profiles import approved_model_names

    return tuple(dict.fromkeys([*configured, *approved_model_names(settings)]))
