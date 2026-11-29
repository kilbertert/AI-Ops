"""统一轮次能力守卫接缝（``TurnGuard``，ADR-0384）。

将异步长任务与受控工具回调的三点生命周期守卫收口为单一深模块协议：
1. **入口与路由活性校验**（``verify_active`` / ``verify_current``）：核验租户启用登记、
   发布绑定或草稿路由一致性；
2. **工具调用前后双向守卫**（``verify_callback_active`` / ``validate_tool_request`` /
   ``authorize_order`` / ``authorize_knowledge``）：在取数前、取数后复核一次性凭据、
   运行态存活、订单可见性与知识库归属，严防 TOCTOU 撤权窗口；
3. **证据交付与回读守卫**（``authorize_evidence`` / ``read_job`` / ``close``）：
   复核所有被引用订单与知识库仍授权，并在试运行结束时释放临时资源。

核心层仅实现 ``LiveTurnGuard``（线上正式轮次）与 ``StudioTrialTurnGuard``（管理台预览），
严禁反向依赖 ``onboarding``；停用候选环境实现 ``CandidateTurnGuard`` 留在
``onboarding/consumer_trial.py`` 并经构造注入下游，彻底消除业务主路径中的
``if trial.candidate`` 特判。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from aiops_diagnostics.common.environment_registry import (
    EnvironmentRegistryError,
    require_registered,
)
from aiops_diagnostics.dify import SelfServiceStore, still_valid
from aiops_diagnostics.execution.chat_data_grant import usable
from aiops_diagnostics.execution.chat_execution import ChatBinding, ChatRunUnavailable
from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore
from aiops_diagnostics.identity.order_identity import is_order_identifier
from aiops_diagnostics.identity.scope_context import ScopeContext


@runtime_checkable
class TurnGuard(Protocol):
    """三点生命周期守卫与受控工具能力协议（线上 / Studio 预览 / 停用候选统一契约）。"""

    caller: ScopeContext | None
    is_trial: bool
    binding: ChatBinding | None

    def verify_tenant_admission(self, runtime: Any) -> None: ...

    def verify_binding_current(self, runtime: Any) -> None: ...

    def verify_active(self, runtime: Any) -> None: ...

    def verify_current(self, settings: Any) -> None: ...

    def verify_callback_active(
        self,
        runtime: Any,
        *,
        run: Any,
        grant: Any,
        grants: Any,
        binding_identity: Callable[[Any], str],
    ) -> None: ...

    def authorize_order(self, runtime: Any, order_no: str) -> None: ...

    def authorize_knowledge(self, runtime: Any) -> None: ...

    def authorize_evidence(
        self,
        runtime: Any,
        context: dict[str, Any] | None,
        *,
        referenced_orders: Iterable[str],
        used_knowledge: bool,
    ) -> None: ...

    def validate_tool_request(self, run: Any, resource: str, order_no: str) -> dict[str, Any] | None: ...

    def read_job(self, runtime: Any, job_id: str) -> dict[str, Any] | None: ...

    def read_knowledge(self, runtime: Any, query: str, qa_id: str, language: str) -> dict[str, Any]: ...

    def read_order_data(
        self,
        runtime: Any,
        resource: str,
        order_no: str,
        *,
        read_snapshot: Callable[..., dict[str, Any]],
    ) -> dict[str, Any]: ...

    def prepare_temp_app(
        self,
        admin: Any,
        workspace_id: str,
        trial_id: str,
        dsl: str,
        *,
        on_app_id: Callable[[str], None] | None = None,
    ) -> str: ...

    def close(self) -> None: ...


def verify_registered_tenant(runtime: Any, caller: ScopeContext) -> None:
    """核验本环境登记表仍启用当前租户；未启用或漂移时抛 403 ``ChatRunUnavailable``。"""
    try:
        require_registered(runtime, caller.effective_tenant_id)
    except EnvironmentRegistryError as exc:
        raise ChatRunUnavailable(
            "TENANT_ENVIRONMENT_NOT_ENABLED", "当前租户接入已停用或变化", http_status=403
        ) from exc


def verify_callback_turn_active(
    guard: TurnGuard,
    runtime: Any,
    *,
    run: Any,
    grant: Any,
    grants: Any,
    binding_identity: Callable[[Any], str],
) -> None:
    """统一回调期双向活性核验（顺序保真：租户准入 → 凭据/运行态 → 绑定/源路由 → 摘要）。"""
    guard.verify_tenant_admission(runtime)
    usable(grants.by_id(grant.grant_id))
    latest = runtime.dify_run_store.get(run.run_id)
    qa = guard.read_job(runtime, run.qa_id)
    if (
        latest is None
        or latest.state != "running"
        or not still_valid(latest)
        or not qa
        or qa["status"] != "running"
    ):
        raise ChatRunUnavailable("CHATFLOW_NOT_ACTIVE", "客服执行已结束", http_status=403)
    guard.verify_binding_current(runtime)
    if binding_identity(guard.binding) != run.binding_digest:
        raise ChatRunUnavailable("CHATFLOW_BINDING_CHANGED", "客服授权已改变", http_status=403)


def validate_trial_tool_request(run: Any, resource: str, order_no: str) -> dict[str, Any] | None:
    """试运行与候选预览统一工具边界：拒绝枚举订单列表，且仅允许查页面明确选中的订单。"""
    if resource == "orders":
        return {"status": "refused", "message": "运营预览请在页面选择订单，不列出消费者订单"}
    if not run.order_no or order_no != run.order_no:
        raise ChatRunUnavailable("CONSUMER_ORDER_REQUIRED", "只能查询预览中明确选定的订单")
    return None


def read_trial_job(runtime: Any, job_id: str, scope_fingerprint: str) -> dict[str, Any] | None:
    """按语义正名方法读取试运行作业（``get_studio_trial_job`` 优先，回退通用 ``get_async_job``）。"""
    getter = getattr(runtime.store, "get_studio_trial_job", None)
    if getter is not None:
        return getter(job_id, scope_fingerprint)
    return runtime.store.get_async_job(job_id, scope_fingerprint)


def _read_local_order_data(
    guard: TurnGuard,
    runtime: Any,
    resource: str,
    order_no: str,
    *,
    read_snapshot: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    binding = guard.binding
    assert binding is not None and guard.caller is not None
    if not (
        binding.live_order_status
        if resource == "status"
        else binding.live_billing_record
        if resource == "billing"
        else binding.live_order_status or binding.live_billing_record
    ):
        raise ChatRunUnavailable("CHATFLOW_LIVE_DISABLED", "当前客服未启用这项查询")
    if not order_no:
        raise ChatRunUnavailable("CONSUMER_ORDER_REQUIRED", "请先确认订单或查询本人最近订单")
    if not is_order_identifier(order_no):
        raise ChatRunUnavailable("CONSUMER_ORDER_REQUIRED", "订单号格式不正确")
    guard.authorize_order(runtime, order_no)
    snapshot = read_snapshot(guard.caller, order_no, resource)
    if snapshot.get("order_no") != order_no:
        raise ChatRunUnavailable("CHATFLOW_EVIDENCE_UNAVAILABLE", "订单证据不匹配")
    return {
        "status": "found",
        "snapshot": snapshot,
        "order_ids": [order_no],
        "limitation": "账务记录不等于支付渠道扣款或到账回执；没有币种时不得猜测币种。"
        if resource == "billing"
        else "仅代表本次读取时的业务状态，不代表故障诊断。",
    }


@dataclass
class LiveTurnGuard:
    """线上正式 C 端会话轮次守卫：校验租户登记、聊天开关、已发布绑定与本机取数权限。"""

    caller: ScopeContext
    binding: ChatBinding
    binding_verifier: Callable[[Any, ScopeContext, ChatBinding], Any] | None = None
    knowledge_verifier: Callable[[Any, ScopeContext, ChatBinding], Any] | None = None
    knowledge_reader: Callable[[Any, ScopeContext, ChatBinding, str, str, str], dict[str, Any]] | None = None
    is_trial: bool = False

    def verify_tenant_admission(self, runtime: Any) -> None:
        verify_registered_tenant(runtime, self.caller)

    def verify_binding_current(self, runtime: Any) -> None:
        if self.binding_verifier is not None:
            self.binding_verifier(runtime, self.caller, self.binding)

    def verify_active(self, runtime: Any) -> None:
        self.verify_tenant_admission(runtime)
        self.verify_binding_current(runtime)

    def verify_current(self, settings: Any) -> None:
        del settings

    def verify_callback_active(
        self,
        runtime: Any,
        *,
        run: Any,
        grant: Any,
        grants: Any,
        binding_identity: Callable[[Any], str],
    ) -> None:
        verify_callback_turn_active(
            self,
            runtime,
            run=run,
            grant=grant,
            grants=grants,
            binding_identity=binding_identity,
        )

    def authorize_order(self, runtime: Any, order_no: str) -> None:
        runtime._require_chat_order_visible(self.caller, order_no)

    def authorize_knowledge(self, runtime: Any) -> None:
        if self.knowledge_verifier is None:
            raise ChatRunUnavailable("KNOWLEDGE_SELECTION_UNAVAILABLE", "知识库校验未配置")
        self.knowledge_verifier(runtime, self.caller, self.binding)

    def authorize_evidence(
        self,
        runtime: Any,
        context: dict[str, Any] | None,
        *,
        referenced_orders: Iterable[str],
        used_knowledge: bool,
    ) -> None:
        del context
        if not runtime.gateway_settings.consumer_chatflow_enabled:
            raise ChatRunUnavailable("CHATFLOW_DISABLED", "客服未启用", http_status=404)
        for order_no in referenced_orders:
            self.authorize_order(runtime, order_no)
        if used_knowledge:
            self.authorize_knowledge(runtime)

    def validate_tool_request(self, run: Any, resource: str, order_no: str) -> dict[str, Any] | None:
        del run, resource, order_no
        return None

    def read_job(self, runtime: Any, job_id: str) -> dict[str, Any] | None:
        return runtime.store.get_assistant_question(job_id, self.caller.scope_fingerprint)

    def read_knowledge(self, runtime: Any, query: str, qa_id: str, language: str) -> dict[str, Any]:
        if self.knowledge_reader is None:
            raise ChatRunUnavailable("KNOWLEDGE_SELECTION_UNAVAILABLE", "知识库检索未配置")
        return self.knowledge_reader(runtime, self.caller, self.binding, query, language, qa_id)

    def read_order_data(
        self,
        runtime: Any,
        resource: str,
        order_no: str,
        *,
        read_snapshot: Callable[..., dict[str, Any]],
    ) -> dict[str, Any]:
        return _read_local_order_data(self, runtime, resource, order_no, read_snapshot=read_snapshot)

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
        raise ChatRunUnavailable("TRIAL_NOT_SUPPORTED", "正式轮次不支持创建临时试运行应用", http_status=400)

    def close(self) -> None:
        return None


@dataclass
class StudioTrialTurnGuard:
    """管理台 / Dify Studio 草稿与发布路由试运行守卫：校验管理行/源路由不变且锁定预览订单。"""

    route: Any
    caller: ScopeContext | None = None
    binding: ChatBinding | None = None
    draft: bool = False
    authorize_callback: Callable[[], Any] | None = None
    knowledge_verifier: Callable[[Any, ScopeContext, ChatBinding], Any] | None = None
    knowledge_reader: Callable[[Any, ScopeContext, ChatBinding, str, str, str], dict[str, Any]] | None = None
    is_trial: bool = True

    def verify_tenant_admission(self, runtime: Any) -> None:
        if self.caller is not None:
            verify_registered_tenant(runtime, self.caller)

    def verify_current(self, settings: Any) -> None:
        if self.authorize_callback is not None:
            self.authorize_callback()
        if self.draft:
            row = SelfServiceStore(settings.database_file).app(self.route.app_id)
            if (
                row is None
                or row["tenant_id"] != self.route.tenant_id
                or row["entry"] != "consumer"
                or row["environment"] != self.route.environment
            ):
                raise ValueError("trial draft is no longer managed")
            return
        row = ChatRouteBindingStore(settings.chat_route_bindings_file).by_key(self.route.key)
        if (
            row is None
            or not row.active
            or row.revision != self.route.revision
            or row.app_id != self.route.app_id
        ):
            raise ValueError("trial source route changed")

    def verify_binding_current(self, runtime: Any) -> None:
        self.verify_current(runtime.gateway_settings)

    def verify_active(self, runtime: Any) -> None:
        self.verify_tenant_admission(runtime)
        self.verify_binding_current(runtime)

    def verify_callback_active(
        self,
        runtime: Any,
        *,
        run: Any,
        grant: Any,
        grants: Any,
        binding_identity: Callable[[Any], str],
    ) -> None:
        verify_callback_turn_active(
            self,
            runtime,
            run=run,
            grant=grant,
            grants=grants,
            binding_identity=binding_identity,
        )

    def authorize_order(self, runtime: Any, order_no: str) -> None:
        assert self.caller is not None
        runtime._require_chat_order_visible(self.caller, order_no)

    def authorize_knowledge(self, runtime: Any) -> None:
        assert self.caller is not None and self.binding is not None
        if self.knowledge_verifier is None:
            raise ChatRunUnavailable("KNOWLEDGE_SELECTION_UNAVAILABLE", "知识库校验未配置")
        self.knowledge_verifier(runtime, self.caller, self.binding)

    def authorize_evidence(
        self,
        runtime: Any,
        context: dict[str, Any] | None,
        *,
        referenced_orders: Iterable[str],
        used_knowledge: bool,
    ) -> None:
        del context
        if not runtime.gateway_settings.consumer_chatflow_enabled:
            raise ChatRunUnavailable("CHATFLOW_DISABLED", "客服未启用", http_status=404)
        for order_no in referenced_orders:
            self.authorize_order(runtime, order_no)
        if used_knowledge:
            self.authorize_knowledge(runtime)

    def validate_tool_request(self, run: Any, resource: str, order_no: str) -> dict[str, Any] | None:
        return validate_trial_tool_request(run, resource, order_no)

    def read_job(self, runtime: Any, job_id: str) -> dict[str, Any] | None:
        assert self.caller is not None
        return read_trial_job(runtime, job_id, self.caller.scope_fingerprint)

    def read_knowledge(self, runtime: Any, query: str, qa_id: str, language: str) -> dict[str, Any]:
        assert self.caller is not None and self.binding is not None
        if self.knowledge_reader is None:
            raise ChatRunUnavailable("KNOWLEDGE_SELECTION_UNAVAILABLE", "知识库检索未配置")
        return self.knowledge_reader(runtime, self.caller, self.binding, query, language, qa_id)

    def read_order_data(
        self,
        runtime: Any,
        resource: str,
        order_no: str,
        *,
        read_snapshot: Callable[..., dict[str, Any]],
    ) -> dict[str, Any]:
        return _read_local_order_data(self, runtime, resource, order_no, read_snapshot=read_snapshot)

    def prepare_temp_app(
        self,
        admin: Any,
        workspace_id: str,
        trial_id: str,
        dsl: str,
        *,
        on_app_id: Callable[[str], None] | None = None,
    ) -> str:
        app_id = admin.import_app_dsl(workspace_id, yaml_content=dsl, name="WF01 trial " + trial_id)
        if on_app_id is not None:
            on_app_id(app_id)
        return app_id

    def close(self) -> None:
        return None
