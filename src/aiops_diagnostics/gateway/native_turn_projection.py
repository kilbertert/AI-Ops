"""已授权边缘回合的中心可见投影。业务凭据、位置、附件和完整主体只留边缘。"""

from __future__ import annotations

import json
import re
from dataclasses import asdict

from aiops_diagnostics.common.order_reference import explicit_orders, order_candidates
from aiops_diagnostics.common.redaction import (
    BEARER_TOKEN,
    CREDENTIAL_ASSIGNMENT,
    LABELED_PII,
    LONG_ACCOUNT,
    OPENAI_STYLE_KEY,
    PHONE_NUMBER,
    URL_CREDENTIALS,
    redact_text,
)
from aiops_diagnostics.data.sources import SourceError, _placeholders, scoped_mysql_source
from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
from aiops_diagnostics.identity.order_identity import is_order_identifier
from aiops_diagnostics.identity.scope_context import DataScope, ScopeContext, ScopeError, SubjectRecord
from aiops_diagnostics.operator import offline_tool
from aiops_diagnostics.operator.cpms_evidence import operator_scope
from aiops_diagnostics.operator.operator_conversation import OperatorRefused

_EMAIL = re.compile(r"[\w.+%-]+@[\w.-]+\.[A-Za-z]{2,}", re.ASCII)
_ID_RUN = re.compile(r"[A-Za-z0-9_.:-]+")
_RELAY_TOKEN = re.compile(r"[A-Za-z0-9_.:-]{1,80}")
_ASSET_CANDIDATE = re.compile(
    r"(?<![A-Za-z0-9_.:-])[A-Za-z0-9_.:-]*\d{12,20}[A-Za-z0-9_.:-]*(?![A-Za-z0-9_.:-])"
)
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


def _visible_assets(source, candidates):
    if not candidates or source._scope_blocked():
        return set()
    values = sorted(candidates)
    slots = _placeholders(len(values))
    sites = source.scope.site_ids
    params = [source.scope.tenant_id, *(sites or ())]
    site_filter = f" IN ({_placeholders(len(sites))})" if sites else ""
    with source._cursor() as cur:
        cur.execute(
            "SELECT id, device_code FROM iot_charging_device WHERE tenant_id=%s"
            + (" AND site_id" + site_filter if sites else "")
            + f" AND (id IN ({slots}) OR device_code IN ({slots}))",
            [*params, *values, *values],
        )
        assets = {str(row[k]) for row in cur.fetchall() for k in ("id", "device_code") if row[k]}
        cur.execute(
            "SELECT id FROM ch_site WHERE tenant_id=%s"
            + (" AND id" + site_filter if sites else "")
            + f" AND id IN ({slots})",
            [*params, *values],
        )
        assets.update(str(row["id"]) for row in cur.fetchall())
    return assets


def _scoped_prior_selectors(prior, site_ids):
    devices, sites, visible_orders, revoked_orders = set(), set(), set(), set()
    allowed = None if site_ids is None else set(site_ids)
    for result in prior:
        for group in ("top_devices", "open_incident_list"):
            for row in result.get(group, {}).get("items", []):
                site_id = row.get("site_id")
                if allowed is None or (site_id and site_id in allowed):
                    devices.update(str(row[k]) for k in ("device_id", "device_code") if row.get(k))
                    if site_id:
                        sites.add(site_id)
        for row in result.get("order_overlap", {}).get("items", []):
            oid, site_id = row.get("order_no"), row.get("site_id")
            if not oid:
                continue
            if allowed is None or (site_id and site_id in allowed):
                visible_orders.add(oid)
            elif site_id:
                revoked_orders.add(oid)
    return devices, sites, visible_orders, revoked_orders - visible_orders


def _operator_references(turn, scope, orders, observed, inferred, messages):
    assets, prior_orders, revoked_orders = set(), set(), set()
    service, task = getattr(turn.guard, "service", None), getattr(turn.guard, "task", None)
    if service is not None and task is not None:
        devices, sites, prior_orders, revoked_orders = _scoped_prior_selectors(
            offline_tool.prior_data(service, task), scope.site_ids
        )
        assets.update(devices | sites)
    candidates = set(inferred)
    for text in (turn.inputs["question"], *(m["content"] for m in messages)):
        candidates.update(
            trimmed
            for item in _ASSET_CANDIDATE.findall(text)
            if (trimmed := item.strip(":.")) and len(trimmed) <= 80
        )
        candidates.update(LONG_ACCOUNT.findall(text))
    candidates -= orders | observed | assets
    if len(candidates | observed | orders) > 64:
        raise ChatRunUnavailable("NATIVE_RELAY_INPUT_LIMIT", "原生回合上下文超出试点限制", http_status=413)

    diag = getattr(turn.runtime, "diagnostic_settings", None)
    mysql = getattr(diag, "mysql", None)
    has_mysql = bool(
        getattr(mysql, "host", "") and getattr(mysql, "user", "") and getattr(mysql, "password", "")
    )
    if not has_mysql:
        if observed & revoked_orders:
            raise ChatRunUnavailable(
                "OPERATOR_SCOPE_CHANGED", "历史观测订单不在当前可见范围", http_status=403
            )
        for oid in observed - orders - prior_orders:
            try:
                turn.guard.authorize_order(turn.runtime, oid)
            except ChatRunUnavailable as exc:
                if exc.code in {"CPMS_SCOPE_MISMATCH", "ORDER_NOT_VISIBLE", "ORDER_NOT_FOUND"}:
                    raise ChatRunUnavailable(
                        "OPERATOR_SCOPE_CHANGED", "历史观测订单不在当前可见范围", http_status=403
                    ) from exc
                raise
        assets.update(observed)
        order_checks = inferred - assets
    else:
        order_checks = set()
        if candidates or inferred or observed:
            try:
                with scoped_mysql_source(diag, scope) as source:
                    # 历史重叠单可能来自多个站点，不得修改当前回合的单单站点绑定。
                    if any(not source.get_orders(oid) for oid in observed):
                        raise ChatRunUnavailable(
                            "OPERATOR_SCOPE_CHANGED", "历史观测订单不在当前可见范围", http_status=403
                        )
                    assets.update(observed)
                    assets.update(_visible_assets(source, candidates))
                    order_checks = {oid for oid in inferred if source.get_orders(oid)}
            except (SourceError, ScopeError, OSError, ValueError) as exc:
                raise ChatRunUnavailable(
                    "OPERATOR_SCOPE_UNAVAILABLE", "管家范围核验暂不可用", http_status=503
                ) from exc
    return assets, order_checks, candidates - assets - order_checks


def _identifier_spans(text: str, tokens: set[str]) -> tuple[tuple[int, int], ...]:
    # 扫描完整 token：连字符、点、冒号和下划线都是标识符的一部分；首尾句读冒号/句点不吞掉合法标识符。
    if not tokens:
        return ()
    spans = []
    for m in _ID_RUN.finditer(text):
        raw = m[0]
        if raw in tokens:
            spans.append(m.span())
            continue
        trimmed = raw.strip(":.")
        if trimmed and trimmed in tokens:
            lead = len(raw) - len(raw.lstrip(":."))
            spans.append((m.start() + lead, m.start() + lead + len(trimmed)))
    return tuple(spans)


def redact_relay_text(value, preserve, *, masked=(), preserve_phones=()):
    """仅保留完整标识符；授权数字前缀不能作为独立账号的脱敏例外。"""

    def clean_gap(text):
        if masked:

            def _mask_run(m):
                raw = m[0]
                if raw in masked:
                    return "REDACTED"
                trimmed = raw.strip(":.")
                if trimmed and trimmed in masked:
                    lead = len(raw) - len(raw.lstrip(":."))
                    return raw[:lead] + "REDACTED" + raw[lead + len(trimmed) :]
                return raw

            text = _ID_RUN.sub(_mask_run, text)
        return redact_text(text, preserve_phones=preserve_phones)

    allowed = {item for item in preserve if item in value and _RELAY_TOKEN.fullmatch(item)}
    spans = _identifier_spans(value, allowed)
    if not spans:
        return clean_gap(value)
    # 不能从凭据赋值、Bearer 或 URL 用户信息中切出一个恰巧同名的标识符。
    sensitive = [
        m.span()
        for pattern in (CREDENTIAL_ASSIGNMENT, BEARER_TOKEN, OPENAI_STYLE_KEY, URL_CREDENTIALS)
        for m in pattern.finditer(value)
    ]
    sensitive.extend(m.span() for m in LABELED_PII.finditer(value))
    denied = set(_identifier_spans(value, masked))
    parts, cursor = [], 0
    for start, end in spans:
        if any(a < end and start < b for a, b in sensitive):
            continue
        if (start, end) in denied:
            continue
        parts.extend((clean_gap(value[cursor:start]), value[start:end]))
        cursor = end
    parts.append(clean_gap(value[cursor:]))
    return "".join(parts)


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
    is_operator = getattr(getattr(turn, "spec", None), "entry", "") == "operator"
    raw_observed = tuple(local.get("observed_orders") or ())
    if any(not is_order_identifier(oid) for oid in raw_observed):
        raise ChatRunUnavailable("NATIVE_RELAY_ORDER_INVALID", "无效的订单引用", http_status=400)
    observed = set(raw_observed)
    if not is_operator:
        orders.update(observed)
    orders.update(
        s
        for s in explicit_orders(local["question"])
        if is_order_identifier(s) and not PHONE_NUMBER.fullmatch(s)
    )
    for row in history:
        orders.update(row.get("order_ids") or ())
    inferred = (
        {
            s
            for s in order_candidates(local["question"])
            if is_order_identifier(s) and not PHONE_NUMBER.fullmatch(s)
        }
        - orders
        - observed
    )
    if len(orders | observed | inferred) > 64 or len(history) > 60 or len(messages) > 120:
        raise ChatRunUnavailable("NATIVE_RELAY_INPUT_LIMIT", "原生回合上下文超出试点限制", http_status=413)
    op_scope = None
    if is_operator:
        try:
            op_scope = operator_scope(caller, allow_empty=True)
        except OperatorRefused as exc:
            raise ChatRunUnavailable(str(exc), "管家范围核验失败", http_status=403) from exc
        except (ScopeError, ValueError, OSError, SourceError) as exc:
            raise ChatRunUnavailable(
                "OPERATOR_SCOPE_UNAVAILABLE", "管家范围核验暂不可用", http_status=503
            ) from exc
        if op_scope.empty_site_scope and (orders or observed):
            raise ChatRunUnavailable("OPERATOR_SCOPE_CHANGED", "当前账号无可见站点", http_status=403)
    for oid in orders:
        if not is_order_identifier(oid):
            raise ChatRunUnavailable("NATIVE_RELAY_ORDER_INVALID", "无效的订单引用", http_status=400)
        turn.guard.authorize_order(turn.runtime, oid)
    verified_assets, order_checks, masked = set(), inferred, set()
    if op_scope is not None:
        if op_scope.empty_site_scope:
            order_checks = set()
            masked = set(inferred)
            for text in (local["question"], *(m["content"] for m in messages)):
                masked.update(
                    trimmed
                    for item in _ASSET_CANDIDATE.findall(text)
                    if (trimmed := item.strip(":.")) and len(trimmed) <= 80
                )
        else:
            verified_assets, order_checks, masked = _operator_references(
                turn, op_scope, orders, observed, inferred, messages
            )
    for candidate in order_checks:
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
    scoped_sites = caller.data_scope.site_ids if op_scope is None else (op_scope.site_ids or ())
    preserve = orders | set(scoped_sites) | verified_assets
    names = {s.username for s in (caller.caller, caller.subject) if s.username}

    def clean(value):
        for name in names:
            value = value.replace(name, "REDACTED")
        return _EMAIL.sub("REDACTED", redact_relay_text(value, preserve, masked=masked))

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
