"""``TurnGuard`` 统一轮次能力守卫与 ``MediaGrantHandler`` 前缀注册单测（ADR-0384）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from aiops_diagnostics.common.environment_registry import EnvironmentRegistryError
from aiops_diagnostics.consumer import consumer_agent
from aiops_diagnostics.consumer.consumer_trial import ConsumerTrial
from aiops_diagnostics.dify import DifyRunSpec, DifyRunStore, SelfServiceStore
from aiops_diagnostics.execution.chat_data_grant import DataGrantError, DataGrantStore
from aiops_diagnostics.execution.chat_execution import ChatBinding, ChatRunUnavailable
from aiops_diagnostics.execution.chat_route_bindings import RouteBinding
from aiops_diagnostics.execution.turn_guard import (
    LiveTurnGuard,
    StudioTrialTurnGuard,
    TurnGuard,
)
from aiops_diagnostics.gateway import gateway_schema
from aiops_diagnostics.gateway.gateway_store import GatewayStore
from aiops_diagnostics.identity.scope_context import DataScope, ScopeContext, SubjectRecord
from aiops_diagnostics.knowledge import media_service
from aiops_diagnostics.knowledge.knowledge_retrieval import (
    MediaAccessDenied,
    MediaGrant,
    MediaResourceSigner,
)
from aiops_diagnostics.onboarding.consumer_trial import CandidateTurnGuard


def _scope(tenant: str = "T1", user: str = "u-1") -> ScopeContext:
    subject = SubjectRecord(b_user_id="c:" + user, c_user_id=user, tenant_id=tenant)
    return ScopeContext.build(
        caller=subject,
        subject=subject,
        delegated=False,
        effective_tenant_id=tenant,
        data_scope=DataScope(type="self"),
        roles=frozenset(),
        permissions=frozenset(),
    )


def _binding(*, live_status: bool = True, live_billing: bool = True) -> ChatBinding:
    return ChatBinding(
        environment="test",
        tenant_id="T1",
        entry="consumer",
        scenario="consumer_service",
        engine="dify",
        app_id="app-1",
        workflow_id="wf-1",
        agent_id="agt-1",
        agent_version_no=1,
        route_revision=1,
        content_snapshot={"support": {}},
        knowledge_base_ids=("kb-1",),
        callback_version=6,
        live_order_status=live_status,
        live_billing_record=live_billing,
    )


def test_all_three_turn_guard_implementations_satisfy_protocol() -> None:
    caller = _scope()
    binding = _binding()
    route = RouteBinding("test", "T1", "consumer", "consumer_service", "dify", "agt-1", 1, app_id="app-1")
    live = LiveTurnGuard(caller=caller, binding=binding)
    studio = StudioTrialTurnGuard(route=route, caller=caller, binding=binding, draft=True)
    candidate = CandidateTurnGuard(SimpleNamespace(caller=caller), binding=binding)

    assert isinstance(live, TurnGuard)
    assert isinstance(studio, TurnGuard)
    assert isinstance(candidate, TurnGuard)
    assert live.is_trial is False
    assert studio.is_trial is True
    assert candidate.is_trial is True


def test_live_turn_guard_enforces_three_point_security_invariants(tmp_path: Path) -> None:
    db = tmp_path / "gateway.db"
    gateway_schema.ensure(db)
    store = GatewayStore(db)
    runs = DifyRunStore(db)
    grants = DataGrantStore(db)
    caller = _scope()
    binding = _binding()

    qa = store.create_assistant_question(caller.scope_fingerprint, "q", tenant_id="T1")
    store.update_assistant_question(qa["qa_id"], status="running")
    token, grant = grants.issue(
        scope_fingerprint=caller.scope_fingerprint,
        order_no="ORD-1",
        environment="test",
        tenant_id="T1",
        qa_id=qa["qa_id"],
        workflow_id="wf-1",
    )
    del token
    run = runs.issue_spec(
        DifyRunSpec(
            run_id="run-live-1",
            qa_id=qa["qa_id"],
            scope_fingerprint=caller.scope_fingerprint,
            scope_json="{}",
            binding_key=binding.key,
            order_no="ORD-1",
            environment="test",
            tenant_id="T1",
            app_id="app-1",
            workflow_id="wf-1",
            grant_id=grant.grant_id,
            kind="service",
            binding_digest="digest-1",
            data_kind="agent",
        )
    )

    visible_orders = {"ORD-1"}
    kb_active = [True]
    tenant_enabled = [True]
    pinned_ok = [True]

    class FakeRegistry:
        def require(self, tenant_id: str) -> dict:
            if not tenant_enabled[0] or tenant_id != "T1":
                raise EnvironmentRegistryError("TENANT_ENVIRONMENT_NOT_ENABLED")
            return {"id": "test"}

    def check_order(_caller: ScopeContext, order_no: str) -> None:
        if order_no not in visible_orders:
            raise ChatRunUnavailable("ORDER_NOT_VISIBLE", "order hidden", http_status=404)

    runtime = SimpleNamespace(
        store=store,
        dify_run_store=runs,
        gateway_settings=SimpleNamespace(
            consumer_chatflow_enabled=True,
            environment_registry_file="/etc/fake/registry.json",
        ),
        environment_registry=FakeRegistry(),
        _require_chat_order_visible=check_order,
    )

    guard = LiveTurnGuard(
        caller=caller,
        binding=binding,
        binding_verifier=lambda *_: (
            None
            if pinned_ok[0]
            else (_ for _ in ()).throw(
                ChatRunUnavailable("CHATFLOW_BINDING_CHANGED", "changed", http_status=410)
            )
        ),
        knowledge_verifier=lambda *_: (
            None
            if kb_active[0]
            else (_ for _ in ()).throw(ChatRunUnavailable("KNOWLEDGE_SELECTION_UNAVAILABLE", "revoked"))
        ),
    )

    # 1. 正常状态三点全通过
    guard.verify_active(runtime)
    guard.verify_callback_active(
        runtime, run=run, grant=grant, grants=grants, binding_identity=lambda _: "digest-1"
    )
    guard.authorize_evidence(runtime, {"calls": []}, referenced_orders={"ORD-1"}, used_knowledge=True)

    # 2. 绑定摘要漂移（TOCTOU）必须拒绝 403
    with pytest.raises(ChatRunUnavailable) as exc_digest:
        guard.verify_callback_active(
            runtime, run=run, grant=grant, grants=grants, binding_identity=lambda _: "digest-2"
        )
    assert exc_digest.value.code == "CHATFLOW_BINDING_CHANGED"
    assert exc_digest.value.http_status == 403

    # 3. 租户中途停用必须拒绝 403 TENANT_ENVIRONMENT_NOT_ENABLED
    tenant_enabled[0] = False
    with pytest.raises(ChatRunUnavailable) as exc_tenant:
        guard.verify_callback_active(
            runtime, run=run, grant=grant, grants=grants, binding_identity=lambda _: "digest-1"
        )
    assert exc_tenant.value.code == "TENANT_ENVIRONMENT_NOT_ENABLED"
    tenant_enabled[0] = True

    # 4. 订单归属变更与知识撤权在证据交付阶段必须拒绝
    visible_orders.clear()
    with pytest.raises(ChatRunUnavailable) as exc_order:
        guard.authorize_evidence(runtime, {"calls": []}, referenced_orders={"ORD-1"}, used_knowledge=False)
    assert exc_order.value.code == "ORDER_NOT_VISIBLE"
    visible_orders.add("ORD-1")

    kb_active[0] = False
    with pytest.raises(ChatRunUnavailable) as exc_kb:
        guard.authorize_evidence(runtime, {"calls": []}, referenced_orders={"ORD-1"}, used_knowledge=True)
    assert exc_kb.value.code == "KNOWLEDGE_SELECTION_UNAVAILABLE"
    kb_active[0] = True

    # 5. 凭据撤销在回调核验阶段优先抛出 DataGrantError（不放宽撤权顺序）
    grants.revoke_for_qa(qa["qa_id"])
    with pytest.raises(DataGrantError):
        guard.verify_callback_active(
            runtime, run=run, grant=grant, grants=grants, binding_identity=lambda _: "digest-1"
        )


def test_studio_trial_turn_guard_locks_selected_order_and_uses_trial_store_method(tmp_path: Path) -> None:
    db = tmp_path / "gateway.db"
    gateway_schema.ensure(db)
    store = GatewayStore(db)
    SelfServiceStore(db).register(
        app_id="app-draft",
        tenant_id="T1",
        workspace_id="ws-1",
        agent_name="con-draft",
        profile_id="",
        actor="tester",
        entry="consumer",
        environment="test",
    )
    caller = _scope()
    route = RouteBinding(
        "test", "T1", "consumer", "consumer_service", "dify", "", 0, app_id="app-draft", state="draft"
    )
    trial_job = store.create_trial_job(
        caller.scope_fingerprint,
        order_no="ORD-SELECTED",
        draft_fingerprint="fp-1",
        initiator="tester",
        language="zh",
        tenant_id="T1",
    )
    auth_calls = [0]
    guard = StudioTrialTurnGuard(
        route=route,
        caller=caller,
        binding=_binding(),
        draft=True,
        authorize_callback=lambda: auth_calls.__setitem__(0, auth_calls[0] + 1),
    )

    settings = SimpleNamespace(database_file=db, chat_route_bindings_file=db)
    guard.verify_current(settings)
    assert auth_calls[0] == 1

    # orders 列表在预览中一律拒绝；非选中订单一律拒绝
    run = SimpleNamespace(order_no="ORD-SELECTED")
    assert guard.validate_tool_request(run, "orders", "")["status"] == "refused"
    assert guard.validate_tool_request(run, "status", "ORD-SELECTED") is None
    with pytest.raises(ChatRunUnavailable) as exc_other:
        guard.validate_tool_request(run, "status", "ORD-OTHER")
    assert exc_other.value.code == "CONSUMER_ORDER_REQUIRED"

    # read_job 精确命中 get_studio_trial_job，仅接收 tr_ 前缀
    runtime = SimpleNamespace(store=store)
    found = guard.read_job(runtime, trial_job["diagnosis_id"])
    assert found is not None and found["diagnosis_id"] == trial_job["diagnosis_id"]
    assert guard.read_job(runtime, "an_not_a_trial") is None


def test_candidate_turn_guard_skips_local_registry_requires_calls_and_closes() -> None:
    caller = _scope()
    binding = _binding(live_status=False, live_billing=True)
    events: list[tuple[str, object]] = []
    adapter = SimpleNamespace(
        caller=caller,
        authorize=lambda: events.append(("authorize", None)),
        require_order=lambda order: events.append(("order", order)),
        require_knowledge=lambda: events.append(("knowledge", None)),
        knowledge=lambda q, qa: {"status": "found", "query": q, "qa": qa},
        read=lambda res, order: {"status": "found", "resource": res, "order_ids": [order]},
        close=lambda: events.append(("close", None)),
    )
    guard = CandidateTurnGuard(adapter, binding=binding)
    runtime = SimpleNamespace(
        gateway_settings=SimpleNamespace(
            consumer_chatflow_enabled=False,
            environment_registry_file="/etc/disabled/registry.json",
        ),
        environment_registry=None,  # 本机未启用登记时 CandidateTurnGuard 仍跳过本机 require_registered
    )

    guard.verify_active(runtime)
    # 候选试运行缺少工具调用证据必须拒绝
    with pytest.raises(ChatRunUnavailable) as exc_empty:
        consumer_agent.require_evidence(runtime, caller, binding, {"calls": []}, guard=guard)
    assert exc_empty.value.code == "CHATFLOW_EVIDENCE_UNAVAILABLE"

    # 带证据时通过，即便本机 consumer_chatflow_enabled=False
    evidence = {
        "calls": [
            {"tool": "knowledge", "result": {"status": "found"}},
            {"tool": "billing", "result": {"status": "found", "order_ids": ["ORD-9"]}},
        ]
    }
    consumer_agent.require_evidence(runtime, caller, binding, evidence, guard=guard)
    assert ("order", "ORD-9") in events
    assert ("knowledge", None) in events

    # live_order_status=False 时拒绝 status 读取，允许 billing 读取
    with pytest.raises(ChatRunUnavailable) as exc_disabled:
        guard.read_order_data(runtime, "status", "ORD-9", read_snapshot=lambda *_: {})
    assert exc_disabled.value.code == "CHATFLOW_LIVE_DISABLED"
    assert (
        guard.read_order_data(runtime, "billing", "ORD-9", read_snapshot=lambda *_: {})["status"] == "found"
    )

    # ConsumerTrial.turn_guard 透传外部注入的 CandidateTurnGuard 并同步 binding
    route = RouteBinding(
        "test", "T1", "consumer", "candidate_consumer_service", "dify", "", 0, app_id="a1", state="draft"
    )
    trial = ConsumerTrial(
        "", None, route, {"content": {}, "knowledge_base_ids": ["kb-1"]}, "q", draft=True, guard=guard
    )
    assert trial.turn_guard(caller) is guard

    guard.close()
    assert ("close", None) in events


def test_media_grant_handler_registry_runtime_override_and_fail_closed() -> None:
    signer = MediaResourceSigner("unit-test-media-secret")
    grant = MediaGrant(
        resource_id="res-1",
        tenant_id="T1",
        agent_version="custom-ext:scope-1",
        session_id="s-1",
        knowledge_base_id="kb-1",
        document_id="doc-1",
        chunk_id="chunk-1",
        backend_id="img-1",
        kind="image",
        mime_type="image/png",
        title="示例图片",
        reference_id="ref-1",
        expires_at=datetime.now(UTC) + timedelta(seconds=300),
    )
    runtime = SimpleNamespace(
        gateway_settings=SimpleNamespace(),
        agent_store=None,
        kb_search_client=None,
        media_signer=signer,
        _media_proxy=None,
    )

    # 未注册前缀默认 fail-closed
    assert media_service.is_media_grant_active(runtime, grant) is False

    active_flag = [True]

    class _CustomHandler:
        def is_active(self, rt, g) -> bool:
            del rt, g
            return active_flag[0]

        def fetch(self, rt, g, *, range_header=None) -> bytes:
            del rt, g, range_header
            if not active_flag[0]:
                raise MediaAccessDenied("revoked during fetch")
            return b"CUSTOM-BYTES"

    media_service.register_media_grant_handler("custom-ext:", _CustomHandler(), runtime=runtime)
    try:
        assert media_service.is_media_grant_active(runtime, grant) is True
        assert media_service.fetch_media_for_tenant(runtime, grant) == b"CUSTOM-BYTES"
        active_flag[0] = False
        assert media_service.is_media_grant_active(runtime, grant) is False
        with pytest.raises(MediaAccessDenied):
            media_service.fetch_media_for_tenant(runtime, grant)
    finally:
        media_service.unregister_media_grant_handler("custom-ext:", runtime=runtime)

    assert media_service.is_media_grant_active(runtime, grant) is False
