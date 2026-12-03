"""已授权边缘回合的中心可见投影。业务凭据、位置、附件和完整主体只留边缘。"""

from __future__ import annotations

import json
import re
from dataclasses import asdict

from aiops_diagnostics.common.order_reference import explicit_orders, order_candidates
from aiops_diagnostics.common.redaction import PHONE_NUMBER, redact_text
from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
from aiops_diagnostics.identity.order_identity import is_order_identifier
from aiops_diagnostics.identity.scope_context import DataScope, ScopeContext, SubjectRecord

_EMAIL = re.compile(r"[\w.+%-]+@[\w.-]+\.[A-Za-z]{2,}", re.ASCII)
_MAX_INPUT_BYTES = 128 * 1024


def scope_packet(caller: ScopeContext) -> dict:
    return {
        "actor": caller.caller.b_user_id,
        "subject": {
            "b_user_id": caller.subject.b_user_id,
            "c_user_id": caller.subject.c_user_id,
            "user_type": caller.subject.user_type,
        },
        "delegated": caller.delegated,
        "tenant": caller.effective_tenant_id,
        "data_scope": asdict(caller.data_scope),
        "roles": sorted(caller.roles),
    }


def restore_scope(packet: dict) -> ScopeContext:
    """用原主体/范围构造器重新计算指纹。中心不需要用户名、真实会话或权限副本。"""
    return ScopeContext.build(
        caller=SubjectRecord(b_user_id=packet["actor"]),
        subject=SubjectRecord(**packet["subject"]),
        delegated=packet["delegated"],
        effective_tenant_id=packet["tenant"],
        data_scope=DataScope(**{k: tuple(v) if k != "type" else v for k, v in packet["data_scope"].items()}),
        roles=frozenset(packet["roles"]),
        permissions=frozenset(),
    )


def turn_inputs(turn):
    local, caller = turn.inputs, turn.caller
    if local.get("attachments"):
        raise ChatRunUnavailable(
            "NATIVE_RELAY_ATTACHMENTS_UNSUPPORTED", "试点不跨主机传送附件", http_status=422
        )
    conv = local.get("conversation_context") or {}
    history = conv.get("history") or []
    messages = local.get("history_messages") or []
    orders = {
        s for s in (local.get("selected_order"), local.get("active_order"), conv.get("selected_order")) if s
    }
    orders.update(local.get("observed_orders") or ())
    orders.update(
        s
        for s in explicit_orders(local["question"])
        if is_order_identifier(s) and not PHONE_NUMBER.fullmatch(s)
    )
    for row in history:
        orders.update(row.get("order_ids") or ())
    inferred = {
        s
        for s in order_candidates(local["question"])
        if is_order_identifier(s) and not PHONE_NUMBER.fullmatch(s)
    } - orders
    if len(orders | inferred) > 64 or len(history) > 60 or len(messages) > 120:
        raise ChatRunUnavailable("NATIVE_RELAY_INPUT_LIMIT", "原生回合上下文超出试点限制", http_status=413)
    for oid in orders:
        if not is_order_identifier(oid):
            raise ChatRunUnavailable("NATIVE_RELAY_ORDER_INVALID", "无效的订单引用", http_status=400)
        turn.guard.authorize_order(turn.runtime, oid)
    masked = set()
    for candidate in inferred:
        try:
            turn.guard.authorize_order(turn.runtime, candidate)
        except ChatRunUnavailable as exc:
            if exc.code not in {"CPMS_SCOPE_MISMATCH", "ORDER_NOT_VISIBLE", "ORDER_NOT_FOUND"}:
                raise
            masked.add(candidate)
        else:
            orders.add(candidate)
    if any(row.get("used_knowledge") for row in history):
        turn.guard.authorize_knowledge(turn.runtime)
    preserve = orders.union(caller.data_scope.site_ids)
    names = {s.username for s in (caller.caller, caller.subject) if s.username}

    def clean(value):
        for item in masked:
            value = re.sub(r"(?<![A-Za-z0-9])" + re.escape(item) + r"(?![A-Za-z0-9])", "REDACTED", value)
        for name in names:
            value = value.replace(name, "REDACTED")
        return _EMAIL.sub("REDACTED", redact_text(value, preserve=preserve))

    public = {
        k: local[k]
        for k in (
            "qa_id",
            "language",
            "conversation_id",
            "turn_no",
            "attempt_no",
            "selected_order",
            "active_order",
            "observed_orders",
        )
        if k in local
    }
    public["question"] = clean(local["question"])
    if messages:
        public["history_messages"] = [
            {"role": m["role"], "content": clean(m["content"])}
            for m in messages
            if m.get("role") in {"user", "assistant"}
        ]
    if conv:
        public["conversation_context"] = {
            "historical_results_are_not_current": True,
            "selected_order": conv.get("selected_order", ""),
            "history": [
                {
                    "question": clean(h.get("question", "")),
                    "answer": clean(h.get("answer", "")),
                    "order_ids": h.get("order_ids", []),
                    "used_knowledge": bool(h.get("used_knowledge")),
                    "answered_at": h.get("answered_at", ""),
                }
                for h in history
            ],
        }
    if len(json.dumps(public, ensure_ascii=False).encode()) > _MAX_INPUT_BYTES:
        raise ChatRunUnavailable("NATIVE_RELAY_INPUT_LIMIT", "原生回合上下文超出试点限制", http_status=413)
    return public
