"""客服 Agent 的受控工具与会话上下文；自然语言决策由 Dify 执行。

线上正式轮次、Studio 预览与停用候选试运行统一经 ``execution/turn_guard.py`` 的
``TurnGuard`` 协议完成三点守卫（入口准入、工具前后双向核验、交付与回读复核），
本模块不含任何 ``onboarding`` 依赖或 ``trial.candidate`` 特判（ADR-0384）。
"""

from __future__ import annotations

import json
from datetime import date, datetime

from aiops_diagnostics.common.platform_constants import MIN_SERVICEABLE_CALLBACK_VERSION
from aiops_diagnostics.consumer import consumer_knowledge
from aiops_diagnostics.consumer.consumer_binding import deliverable_binding, identity, require_pinned
from aiops_diagnostics.consumer.consumer_knowledge import require_available
from aiops_diagnostics.dify import DifyRunError
from aiops_diagnostics.execution.agent_runs import scope_from_json
from aiops_diagnostics.execution.chat_data_grant import DataGrantStore, usable
from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
from aiops_diagnostics.execution.run_deliverability import deliverable
from aiops_diagnostics.execution.turn_guard import LiveTurnGuard, TurnGuard

RESOURCES = {"knowledge", "orders", "status", "billing", "support"}


def live_turn_guard(caller, binding) -> LiveTurnGuard:
    """构造线上正式 C 端轮次守卫，注入本层绑定钉死与知识可用性校验原语。"""
    return LiveTurnGuard(
        caller=caller,
        binding=binding,
        binding_verifier=require_pinned,
        knowledge_verifier=require_available,
        knowledge_reader=consumer_knowledge.select_context,
    )


def _resolve_guard(caller, binding, *, trial=None, guard: TurnGuard | None = None) -> TurnGuard:
    if guard is not None:
        if binding is not None and getattr(guard, "binding", None) is None:
            guard.binding = binding
        return guard
    if trial is not None:
        return trial.turn_guard(caller)
    return live_turn_guard(caller, binding)


def order_ids(context):
    conversation = (context or {}).get("conversation", {})
    return (
        ({conversation["selected_order"]} if conversation.get("selected_order") else set())
        | {order for turn in conversation.get("history", []) for order in turn.get("order_ids", [])}
        | {
            order
            for call in (context or {}).get("calls", [])
            for order in (call.get("result") or {}).get("order_ids", [])
        }
    )


def used_knowledge(context):
    return any(
        c["tool"] == "knowledge" and (c.get("result") or {}).get("status") != "refused"
        for c in (context or {}).get("calls", [])
    ) or any(t.get("used_knowledge") for t in (context or {}).get("conversation", {}).get("history", []))


def require_evidence(runtime, caller, binding, context, *, trial=None, guard: TurnGuard | None = None):
    """历史和交付都经 ``TurnGuard`` 重新核权，读取历史不重新冒充实时取数。"""
    resolved = _resolve_guard(caller, binding, trial=trial, guard=guard)
    resolved.authorize_evidence(
        runtime,
        context,
        referenced_orders=order_ids(context),
        used_knowledge=used_knowledge(context),
    )


def require_knowledge(runtime, caller, binding, trial=None, *, guard: TurnGuard | None = None):
    resolved = _resolve_guard(caller, binding, trial=trial, guard=guard)
    resolved.authorize_knowledge(runtime)


def conversation_context(runtime, caller, conversation, before, selected_order=""):
    history = []
    for turn in runtime.conversation_store.completed_context(
        conversation["conversation_id"], caller.scope_fingerprint, before=before
    ):
        qa = runtime.store.get_assistant_question(turn.get("status_qa_id"), caller.scope_fingerprint)
        run = runtime.dify_run_store.by_qa(qa["qa_id"]) if qa else None
        if run is None or not deliverable(run) or qa["status"] != "completed":
            continue
        binding = deliverable_binding(runtime, caller, run)
        guard = live_turn_guard(caller, binding)
        guard.verify_active(runtime)
        evidence = runtime.dify_run_store.context(run.run_id) or {}
        require_evidence(runtime, caller, binding, evidence, guard=guard)
        if run.order_no:
            guard.authorize_order(runtime, run.order_no)
        if runtime.dify_run_store.snapshot(run.run_id) != qa.get("result"):
            raise ChatRunUnavailable("CHATFLOW_EVIDENCE_UNAVAILABLE", "历史答案证据不一致")
        answer = "\n".join(b["text"] for b in qa["result"].get("blocks", []) if b.get("kind") == "text")
        history.append(
            {
                "question": qa["question"][:2000],
                "answer": answer[:4000],
                "order_ids": sorted(order_ids(evidence) | ({run.order_no} if run.order_no else set())),
                "answered_at": str(turn["created_at"]),
                "used_knowledge": used_knowledge(evidence),
            }
        )
    while history and len(json.dumps(history, ensure_ascii=False)) > 32000:
        history.pop(0)
    return {"history": history, "selected_order": selected_order, "historical_results_are_not_current": True}


def initialize(runtime, run_id, context):
    if not runtime.dify_run_store.store_context(
        run_id, {"mode": "agent", "conversation": context, "calls": []}
    ):
        raise ChatRunUnavailable("CHATFLOW_NOT_ACTIVE", "客服执行已结束")


def callback(runtime, token, body, *, read_snapshot, list_orders):
    grants = DataGrantStore(runtime.store.path)
    grant = usable(grants.by_token(token))
    runs = runtime.dify_run_store
    run = runs.by_qa(grant.qa_id)
    if (
        run is None
        or run.data_kind != "agent"
        or run.kind not in {"service", "service_trial"}
        or (
            run.grant_id,
            run.scope_fingerprint,
            run.order_no,
            run.tenant_id,
            run.environment,
            run.workflow_id,
        )
        != (
            grant.grant_id,
            grant.scope_fingerprint,
            grant.order_no,
            grant.tenant_id,
            grant.environment,
            grant.workflow_id,
        )
    ):
        raise ChatRunUnavailable("GRANT_SCOPE_MISMATCH", "客服授权不匹配", http_status=403)
    caller = scope_from_json(run.scope_json)
    if run.kind == "service" and (
        caller.delegated or caller.data_scope.type != "self" or not caller.subject.c_user_id
    ):
        raise ChatRunUnavailable("CONSUMER_SCOPE_REQUIRED", "仅允许本人查询", http_status=403)
    trial = None
    if run.kind == "service_trial":
        entry = runtime._trial_contexts.get(run.qa_id)
        trial = entry[1] if entry else None
        binding = trial.binding if trial else None
    else:
        binding = deliverable_binding(runtime, caller, run)
    if binding is None or binding.callback_version != MIN_SERVICEABLE_CALLBACK_VERSION:
        raise ChatRunUnavailable("CHATFLOW_BINDING_CHANGED", "客服发布版本已失效", http_status=403)

    guard = _resolve_guard(caller, binding, trial=trial)
    guard.verify_callback_active(runtime, run=run, grant=grant, grants=grants, binding_identity=identity)
    if not isinstance(body, dict) or set(body) - {"resource", "query", "order_no", "knowledge_base_ids"}:
        raise ValueError("invalid consumer tool arguments")
    resource = body.get("resource")
    query, order = body.get("query", ""), body.get("order_no", "")
    if (
        not isinstance(resource, str)
        or resource not in RESOURCES
        or not isinstance(query, str)
        or len(query) > 2000
        or not isinstance(order, str)
        or len(order) > 128
    ):
        raise ValueError("invalid consumer tool arguments")
    try:
        index = runs.reserve_consumer_tool(run.run_id, resource, {"query": query, "order_no": order})
    except DifyRunError as exc:
        if exc.code == "CONSUMER_TOOL_BUDGET":
            return {"status": "refused", "code": exc.code, "message": str(exc)}
        raise ChatRunUnavailable(exc.code, str(exc), http_status=403) from exc
    from aiops_diagnostics.data.charging_status import ChargingStatusError

    try:
        result = _query(
            runtime,
            caller,
            binding,
            run,
            resource,
            query,
            order,
            body.get("knowledge_base_ids"),
            read_snapshot,
            list_orders,
            guard=guard,
        )
    except ChargingStatusError:
        result = {
            "status": "unavailable",
            "code": "CONSUMER_DATA_UNAVAILABLE",
            "message": "暂时无法读取业务记录，不能推断订单状态或支付结果",
        }
    except ChatRunUnavailable as exc:
        if exc.code not in {
            "ORDER_NOT_VISIBLE",
            "CHATFLOW_LIVE_DISABLED",
            "CONSUMER_ORDER_REQUIRED",
            "KNOWLEDGE_SELECTION_UNAVAILABLE",
        }:
            raise
        result = {"status": "refused", "code": exc.code, "message": str(exc)}
    guard.verify_callback_active(runtime, run=run, grant=grant, grants=grants, binding_identity=identity)
    for order_id in result.get("order_ids", []):
        guard.authorize_order(runtime, order_id)
    if resource == "knowledge" and result.get("status") != "refused":
        guard.authorize_knowledge(runtime)
    if not runs.finish_consumer_tool(run.run_id, index, result):
        raise ChatRunUnavailable("CHATFLOW_NOT_ACTIVE", "客服执行已结束", http_status=403)
    return result


def _query(
    runtime,
    caller,
    binding,
    run,
    resource,
    query,
    order,
    libraries,
    read_snapshot,
    list_orders,
    trial=None,
    *,
    guard: TurnGuard | None = None,
):
    resolved_guard = _resolve_guard(caller, binding, trial=trial, guard=guard)
    if resource == "knowledge":
        if libraries != list(binding.knowledge_base_ids):
            raise ChatRunUnavailable("KNOWLEDGE_SELECTION_UNAVAILABLE", "知识库选择与发布版不一致")
        resolved_guard.authorize_knowledge(runtime)
        if not query.strip():
            return {"status": "refused", "message": "请提供需要检索的具体问题"}
        return resolved_guard.read_knowledge(runtime, query, run.qa_id, run.language)
    if resource == "support":
        content = consumer_knowledge.binding_content(binding, caller)
        return {
            "status": "found",
            "support": content.get("support", {}),
            "limitation": "仅提供联系指引，不代表已转接人工",
        }
    refusal = resolved_guard.validate_tool_request(run, resource, order)
    if refusal is not None:
        return refusal
    if resource == "orders":
        if not (binding.live_order_status or binding.live_billing_record):
            raise ChatRunUnavailable("CHATFLOW_LIVE_DISABLED", "当前客服未启用这项查询")
        rows = list_orders(caller)
        orders = []
        for row in rows[:5]:
            number = str(row["order_no"])
            resolved_guard.authorize_order(runtime, number)
            orders.append(
                {
                    k: row[k].isoformat() if isinstance(row[k], (date, datetime)) else row[k]
                    for k in ("order_no", "created_time", "start_time", "end_time", "station_name")
                    if k in row
                }
            )
        return {
            "status": "found" if orders else "not_found",
            "orders": orders,
            "latest_order_no": str(orders[0]["order_no"]) if orders else None,
            "order_ids": [str(r["order_no"]) for r in orders],
            "source": "cpms.own_orders",
            "ordering": "newest_first",
        }
    return resolved_guard.read_order_data(runtime, resource, order, read_snapshot=read_snapshot)


def final_answer(raw, context, *, language="zh", question=""):
    """正文由 Agent 表达，来源与媒体由本轮工具记录附加。"""
    from aiops_diagnostics.consumer.consumer_documents import render_sources_answer

    calls = (context or {}).get("calls", [])
    if any(c.get("result") is None for c in calls):
        raise ChatRunUnavailable("CHATFLOW_EVIDENCE_UNAVAILABLE", "工具记录尚未完成")
    if consumer_knowledge.SAFETY.search(question):
        return consumer_knowledge.fallback("safety", language)
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 8000:
        raise ChatRunUnavailable("CHATFLOW_ANSWER_INVALID", "客服未返回有效正文")
    sources = []
    support = []
    support_urls = []
    seen = set()
    for call in calls:
        result = call.get("result") or {}
        if result.get("status") != "found":
            continue
        for source in result.get("sources", []):
            source_id = source["retrieved_reference_id"]
            if source_id not in seen:
                seen.add(source_id)
                sources.append(source)
        if call["tool"] == "support":
            line = consumer_knowledge._support_line(language, result)
            if line:
                support.append(line)
            for route in result.get("support", {}).values():
                support_urls.append(route["url"])
    answer = render_sources_answer(raw, sources, preserve=order_ids(context), support_urls=support_urls)
    answer["retrieval_status"] = (
        "found"
        if sources
        else "unavailable"
        if any(
            call["tool"] == "knowledge"
            and (call.get("result") or {}).get("status") in {"unavailable", "limited", "refused"}
            for call in calls
        )
        else "not_found"
    )
    if support:
        answer["blocks"].append({"kind": "text", "text": "\n".join(support)})
    return answer
