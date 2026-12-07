"""原生客服回读：按签发时的规范和当前权限重新核验已保存的证据。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from aiops_diagnostics.execution import chat_execution
from aiops_diagnostics.execution.agent_runs import NATIVE_NODE_ID, AgentRun
from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
from aiops_diagnostics.identity.scope_context import ScopeContext


def native_run_readback_allowed(
    runtime: Any,
    caller: ScopeContext,
    qa: Mapping[str, Any],
) -> AgentRun:
    """原生 C 端问答回读守卫：核验 ``agent_runs`` 归属、路由活性、TTL 与 ``TurnGuard``。"""
    from aiops_diagnostics.consumer import consumer_agent
    from aiops_diagnostics.execution.run_deliverability import deliverable
    from aiops_diagnostics.publication.agent_spec import AgentSpec

    store = runtime.agent_run_store
    run = store.by_qa(qa["qa_id"]) if store is not None else None
    if run is None or run.scope_fingerprint != caller.scope_fingerprint:
        raise ChatRunUnavailable("QA_NOT_FOUND", "assistant question not found", http_status=404)
    if run.expected_node_id != NATIVE_NODE_ID:
        raise ChatRunUnavailable("AGENT_RUN_NOT_ACTIVE", "invalid native run record", http_status=403)

    binding = chat_execution.binding_for_key(runtime.gateway_settings, run.chat_binding)
    if binding is None:
        from pathlib import Path

        from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore

        db = str(getattr(runtime.gateway_settings, "chat_route_bindings_file", "") or "")
        if db and run.chat_binding:
            row = ChatRouteBindingStore(Path(db).expanduser().absolute()).by_key(run.chat_binding)
            if row is not None and not row.active:
                raise ChatRunUnavailable(
                    "CHAT_ROUTE_RETRACTED", "this version was retracted", http_status=410
                )
        raise ChatRunUnavailable(
            "CHARGING_STATUS_DISABLED", "native binding is no longer active", http_status=404
        )
    if binding.engine != chat_execution.ENGINE_NATIVE or binding.app_id != run.publication_app_id:
        raise ChatRunUnavailable("CHATFLOW_BINDING_CHANGED", "native binding changed", http_status=410)

    latest = store.get(run.run_id)
    if latest is None or not deliverable(latest) or not latest.exec_config_confirmed:
        raise ChatRunUnavailable("CHATFLOW_RESULT_EXPIRED", "native run result expired", http_status=410)
    snapshot = latest.snapshot if isinstance(latest.snapshot, dict) else None
    if snapshot is None or snapshot.get("rendered_result") != qa.get("result"):
        raise ChatRunUnavailable(
            "CHATFLOW_EVIDENCE_UNAVAILABLE", "native run evidence differs", http_status=503
        )

    from dataclasses import replace as _replace

    from aiops_diagnostics.publication.agent_spec import AgentSpecError

    try:
        frozen_raw = json.loads(latest.execution_manifest or "")
        frozen_spec = AgentSpec.from_dict(frozen_raw)
    except (ValueError, TypeError, AgentSpecError) as exc:
        raise ChatRunUnavailable(
            "CHATFLOW_BINDING_CHANGED", "native run frozen spec unavailable", http_status=410
        ) from exc
    if frozen_spec.fingerprint() != latest.expected_agent_version:
        raise ChatRunUnavailable("CHATFLOW_BINDING_CHANGED", "native run spec mismatch", http_status=410)
    try:
        current_spec = AgentSpec.from_dict(binding.agent_spec)
    except AgentSpecError as exc:
        raise ChatRunUnavailable(
            "CHATFLOW_BINDING_CHANGED", "current native spec invalid", http_status=410
        ) from exc

    pinned = _replace(
        binding,
        agent_spec=frozen_spec.to_dict(),
        knowledge_base_ids=frozen_spec.knowledge_base_ids,
        live_order_status=frozen_spec.live_order_status,
        live_billing_record=frozen_spec.live_billing_record,
        content_snapshot=frozen_spec.content_snapshot,
        route_revision=latest.route_revision,
    )
    if (
        not set(pinned.knowledge_base_ids) <= set(binding.knowledge_base_ids)
        or (pinned.live_order_status and not binding.live_order_status)
        or (pinned.live_billing_record and not binding.live_billing_record)
        or binding.route_revision < latest.route_revision
        or (
            binding.route_revision == latest.route_revision
            and current_spec.fingerprint() != frozen_spec.fingerprint()
        )
    ):
        raise ChatRunUnavailable(
            "CHATFLOW_BINDING_CHANGED", "publication authorization changed", http_status=410
        )

    guard = consumer_agent.live_turn_guard(caller, pinned)
    guard.verify_active(runtime)
    calls = snapshot.get("calls") or []
    referenced_orders: set[str] = set()
    if latest.order_no:
        referenced_orders.add(latest.order_no)
    for oid in snapshot.get("referenced_orders") or ():
        if oid:
            referenced_orders.add(str(oid))
    for call in calls:
        res = (call or {}).get("result") or {}
        for oid in res.get("order_ids") or ():
            if oid:
                referenced_orders.add(str(oid))
    used_kb = bool(snapshot.get("used_knowledge")) or any(
        (call or {}).get("tool") == "knowledge"
        and ((call or {}).get("result") or {}).get("status") != "refused"
        for call in calls
    )
    guard.authorize_evidence(
        runtime,
        snapshot,
        referenced_orders=sorted(referenced_orders),
        used_knowledge=used_kb,
    )
    return latest
