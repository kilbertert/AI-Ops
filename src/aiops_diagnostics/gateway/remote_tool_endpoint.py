"""客户边缘单跳签名只读工具服务端点实现（ADR-0387）。

安全边界不变量（四道串联门禁 + 出口防泄密守卫）：
1. **门禁 1（未配即不可达）**：`internal_token_secret` 缺失或空白时 fail-closed 返回 `404`。
2. **门禁 2（双重 HMAC 鉴权与防篡改）**：先验 `X-Internal-Token` + `X-Request-Timestamp`
   （`expire_seconds=120`），再读有界请求体（`<= 64 KiB`）并强制核对 5 个 `X-AI-Ops-*`
   头与请求体逐字段一致，最后验完整载荷 HMAC-SHA256（`X-AI-Ops-Payload-Signature`），
   任意缺失、过期、漂移或篡改一律返回 `401 REMOTE_TOOL_AUTH_REJECTED`。
3. **门禁 3（环境、运行态、范围与租户准入）**：强校验 `payload.environment == 本机执行环境`；
   优先复核本机已存在的 `agent_runs`（若非活动或过期直接 `403`），跨主机运行则从已签名
   `X-AI-Ops-Scope-Envelope` 还原不可变 `ScopeContext`，核对 `scope_fingerprint`/`tenant_id`
   一致、C 端强制非代查本人范围，并执行 `verify_registered_tenant`。
4. **门禁 4（双端互斥白名单）**：仅放行 `entry in {"consumer", "operator"}` 且
   `tool_name in catalog_for_entry(entry)` 的声明只读工具；越端或未声明工具统一 `403 TOOL_NOT_ALLOWED`。
5. **出口守卫**：仅调用客户机本机只读数据源（不外联模型、不转发用户 Bearer、不执行任何业务写操作），
   响应经凭据脱敏、明文密值阻断检测、`<= 512 KiB` 上限封顶，并强制 `Cache-Control: no-store`。
"""

from __future__ import annotations

import hmac
import json
import re
import time
from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from aiops_diagnostics.common.caller_location import (
    CALLER_LOCATION_HEADER,
    CallerLocation,
    decode_caller_location_envelope,
)
from aiops_diagnostics.common.http_auth import (
    INTERNAL_TOKEN_HEADER,
    TIMESTAMP_HEADER,
    validate_internal_token,
)
from aiops_diagnostics.common.redaction import (
    contains_secret,
    redact_url_credentials,
)
from aiops_diagnostics.common.scalar_rules import format_stored_time, now_utc
from aiops_diagnostics.consumer import consumer_agent, consumer_sites
from aiops_diagnostics.data import offline_source
from aiops_diagnostics.data.sources import SourceError, scoped_mysql_source
from aiops_diagnostics.execution import chat_execution
from aiops_diagnostics.execution.agent_runs import scope_from_json
from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
from aiops_diagnostics.execution.remote_tool_protocol import (
    CANDIDATE_CLAIM,
    CANDIDATE_HEADER,
    CANDIDATE_TOKEN_PATTERN,
    candidate_tool_key,
)
from aiops_diagnostics.execution.run_deliverability import expired
from aiops_diagnostics.execution.scoped_agent_runner import (
    MAX_REMOTE_TOOL_RESPONSE_BYTES,
    PAYLOAD_SIGNATURE_HEADER,
    REMOTE_TOOL_TOKEN_EXPIRE_SECONDS,
    SCOPE_ENVELOPE_HEADER,
    ToolExecutionContext,
    ToolExecutionResult,
    decode_scope_envelope,
    verify_remote_tool_payload_signature,
)
from aiops_diagnostics.execution.tool_catalog import catalog_for_entry
from aiops_diagnostics.execution.turn_guard import verify_registered_tenant
from aiops_diagnostics.gateway.errors import StandardAPIError
from aiops_diagnostics.gateway.gateway_config_groups import (
    CONTROL_PLANE_ANCHOR_FIELDS,
    GATEWAY_ROLE_CONTROL_PLANE,
)
from aiops_diagnostics.gateway.native_agent_runtime import ConsumerNativeToolExecutor
from aiops_diagnostics.gateway.native_turn_projection import redact_relay_text
from aiops_diagnostics.gateway.schemas import RemoteToolExecuteRequest
from aiops_diagnostics.identity.order_identity import is_order_identifier
from aiops_diagnostics.identity.query_scope import resolve_query_scope
from aiops_diagnostics.identity.scope_context import ScopeContext
from aiops_diagnostics.operator import (
    cpms_evidence,
    cpms_task_store,
    offline_tool,
    operator_cpms,
    order_pricing,
)
from aiops_diagnostics.operator.cpms_evidence import _declared, operator_scope, tool_inputs
from aiops_diagnostics.operator.operator_conversation import OperatorRefused
from aiops_diagnostics.publication.agent_spec import ENTRY_CONSUMER, ENTRY_OPERATOR, AgentSpec

#: 单跳签名只读工具请求体上限（64 KiB，与 Nginx ``client_max_body_size 64k`` 对齐）。
MAX_REMOTE_TOOL_REQUEST_BYTES = 65_536

_REMOTE_SECRET_KEY_RE = re.compile(
    r"(?:password|passwd|secret|token|api[_-]?key|signature[_-]?key|authorization|cookie)$",
    re.IGNORECASE,
)


def _is_valid_offline_id(text: str) -> bool:
    return 1 <= len(text) <= 80 and all(ch.isascii() and (ch.isalnum() or ch in "_.:-") for ch in text)


def _is_valid_offline_time(text: str) -> bool:
    return 1 <= len(text) <= 64 and all(ch.isascii() and (ch.isdigit() or ch in "T:+.Z-") for ch in text)


def _is_control_plane_instance(settings: Any) -> bool:
    """中心控制面永不充当客户边缘只读服务端点（阻断共享 internal_token_secret 跨用途滥用）。"""
    if getattr(settings, "role", "") == GATEWAY_ROLE_CONTROL_PLANE:
        return True
    return any(bool(str(getattr(settings, field, "") or "").strip()) for field in CONTROL_PLANE_ANCHOR_FIELDS)


_CONSUMER_BUSINESS_REFUSALS = frozenset(
    {
        "ORDER_NOT_VISIBLE",
        "CHATFLOW_LIVE_DISABLED",
        "CONSUMER_ORDER_REQUIRED",
        "KNOWLEDGE_SELECTION_UNAVAILABLE",
        "INVALID_QUERY",
        "LOCATION_PERMISSION_REQUIRED",
        "INVALID_LOCATION",
        "SITES_INVALID_QUERY",
        "SITES_LIMIT_REJECTED",
        "SITES_SCOPE_MISMATCH",
    }
)


def _configured_secret_values(context: Any) -> tuple[str, ...]:
    """收集本机不应出现在只读响应中的已知配置密值，用于出口明文阻断核验。"""
    settings = context.settings
    candidates: list[str] = []
    for attr in (
        "internal_token_secret",
        "environment_task_key",
        "company_source_key",
        "company_jwt_key",
        "company_token_client_secret",
        "third_session_service_token",
        "media_signing_secret",
        "introspection_client_secret",
        "dify_publish_api_key",
        "dify_console_api_key",
        "dify_inner_api_key",
        "dify_workspace_model_api_key",
        "ragflow_credential_key",
        "ragflow_embedding_api_key",
    ):
        value = getattr(settings, attr, "")
        if isinstance(value, str) and len(value.strip()) >= 8:
            candidates.append(value.strip())
    diag = getattr(getattr(context, "runtime", None), "diagnostic_settings", None)
    mysql = getattr(diag, "mysql", None)
    redis_cfg = getattr(diag, "redis", None)
    for secret_val in (
        getattr(mysql, "password", ""),
        getattr(redis_cfg, "password", ""),
    ):
        if isinstance(secret_val, str) and len(secret_val.strip()) >= 8:
            candidates.append(secret_val.strip())
    return tuple(dict.fromkeys(candidates))


def _sanitize_remote_payload(
    value: Any,
    *,
    preserve: tuple[str, ...],
    preserve_phones: tuple[str, ...] = (),
    preserved_urls: frozenset[str] = frozenset(),
) -> Any:
    """对只读返回体脱敏凭据字段与自由文本 PII，同时保留授权单号/站号与已核验客服 URL。"""
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            text_key = str(key)
            if _REMOTE_SECRET_KEY_RE.search(text_key):
                cleaned[text_key] = "REDACTED"
                continue
            if text_key == "url" and isinstance(item, str) and item in preserved_urls:
                cleaned[text_key] = redact_url_credentials(item)
                continue
            child_preserve = preserve
            if (
                text_key
                in {
                    "order_no",
                    "orderNo",
                    "latest_order_no",
                    "tenant_id",
                    "tenantId",
                    "site_id",
                    "siteId",
                    "device",
                    "device_id",
                    "deviceId",
                    "device_code",
                    "deviceCode",
                    "child_device_id",
                    "childDeviceId",
                    "child_device_code",
                    "childDeviceCode",
                    "txSerialNo",
                    "skuCode",
                    "parkFeeTemplateId",
                    "occupyBillingTemplateId",
                    "appointmentTemplateId",
                    "insuranceTemplateId",
                    "retrieved_reference_id",
                }
                and isinstance(item, str)
                and item
            ):
                child_preserve = (*preserve, item)
            cleaned[text_key] = _sanitize_remote_payload(
                item,
                preserve=child_preserve,
                preserve_phones=preserve_phones,
                preserved_urls=preserved_urls,
            )
        return cleaned
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [
            _sanitize_remote_payload(
                item,
                preserve=preserve,
                preserve_phones=preserve_phones,
                preserved_urls=preserved_urls,
            )
            for item in value
        ]
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8", errors="replace")
    if isinstance(value, str):
        return redact_relay_text(value, preserve, preserve_phones=preserve_phones)
    return value


def _is_external_media_url(url: Any) -> bool:
    return isinstance(url, str) and url.startswith(("http://", "https://"))


def _filter_cross_host_source_media(source: Mapping[str, Any]) -> dict[str, Any]:
    """跨主机检索省略无法打开的本机 `/v1/media/...` 附件，仅保留允许列表内的外链视频。"""
    cleaned: dict[str, Any] = {}
    for key, val in source.items():
        if key == "media" and isinstance(val, Sequence) and not isinstance(val, (str, bytes, bytearray)):
            cleaned[key] = [
                item for item in val if isinstance(item, Mapping) and _is_external_media_url(item.get("url"))
            ]
        elif (
            key == "media_urls" and isinstance(val, Sequence) and not isinstance(val, (str, bytes, bytearray))
        ):
            cleaned[key] = [item for item in val if _is_external_media_url(item)]
        else:
            cleaned[key] = val
    return cleaned


def _approved_tool_urls(result: ToolExecutionResult) -> frozenset[str]:
    urls: list[str] = []
    if result.tool_name == "support":
        support_map = result.payload.get("support")
        if isinstance(support_map, Mapping):
            for route in support_map.values():
                if isinstance(route, Mapping):
                    url = route.get("url")
                    if isinstance(url, str) and url:
                        urls.append(url)
    if result.tool_name == "knowledge":
        for source in result.sources:
            media = source.get("media") if isinstance(source, Mapping) else None
            if isinstance(media, Sequence) and not isinstance(media, (str, bytes, bytearray)):
                for item in media:
                    if isinstance(item, Mapping):
                        url = item.get("url")
                        if isinstance(url, str) and url:
                            urls.append(url)
    return frozenset(urls)


def _serialize_tool_result(
    result: ToolExecutionResult,
    *,
    caller: ScopeContext,
    secret_values: tuple[str, ...],
) -> dict[str, Any]:
    raw_body: dict[str, Any] = {
        "status": result.status,
        "payload": dict(result.payload),
        "order_ids": list(result.order_ids),
        "station_ids": list(result.station_ids),
        "summary_fields": dict(result.summary_fields),
        "evidence_entry": dict(result.evidence_entry) if result.evidence_entry is not None else None,
        "sources": [dict(item) for item in result.sources],
        "refusal_code": result.refusal_code,
        "bound_order_no": result.bound_order_no,
    }
    preserve = {
        item
        for item in (
            caller.effective_tenant_id,
            *result.order_ids,
            *result.station_ids,
            result.bound_order_no,
        )
        if isinstance(item, str) and item
    }
    refs = (result.evidence_entry or {}).get("offline_references")
    if isinstance(refs, Mapping):
        for kind in ("devices", "orders"):
            for row in refs.get(kind, ()):
                if isinstance(row, (list, tuple)):
                    preserve.update(item for item in row if isinstance(item, str) and item)
    preserve_phones: tuple[str, ...] = ()
    if result.tool_name in {"nearby_sites", "support"} and result.status == "found":
        approved_ids: list[str] = []
        approved_phones: list[str] = []
        for key in ("sites", "nearby_station_support"):
            for site in result.payload.get(key) or ():
                if not isinstance(site, Mapping):
                    continue
                contact = site.get("customer_service")
                contact = contact if isinstance(contact, Mapping) else {}
                for value in (site.get("site_id"), site.get("id"), site.get("shop_id")):
                    if isinstance(value, str) and value.strip():
                        approved_ids.append(value.strip())
                for value in (contact.get("service_phone"), contact.get("contact_phone")):
                    if isinstance(value, str) and value.strip():
                        approved_phones.append(value.strip())
        preserve.update(approved_ids)
        preserve_phones = tuple(dict.fromkeys(approved_phones))
    raw_encoded = json.dumps(raw_body, ensure_ascii=False).encode("utf-8")
    if len(raw_encoded) > MAX_REMOTE_TOOL_RESPONSE_BYTES:
        raise StandardAPIError(
            502,
            "REMOTE_TOOL_RESPONSE_TOO_LARGE",
            "remote tool response exceeds limit",
        )
    sanitized = _sanitize_remote_payload(
        raw_body,
        preserve=tuple(preserve),
        preserve_phones=preserve_phones,
        preserved_urls=_approved_tool_urls(result),
    )
    encoded = json.dumps(sanitized, ensure_ascii=False).encode("utf-8")
    if contains_secret(encoded.decode("utf-8"), secret_values):
        raise StandardAPIError(
            500,
            "REMOTE_TOOL_RESPONSE_REDACTED",
            "remote tool response blocked by redaction guard",
        )
    if len(encoded) > MAX_REMOTE_TOOL_RESPONSE_BYTES:
        raise StandardAPIError(
            502,
            "REMOTE_TOOL_RESPONSE_TOO_LARGE",
            "remote tool response exceeds limit",
        )
    return sanitized


def _refusal_result(tool_name: str, code: str, message: str) -> ToolExecutionResult:
    return ToolExecutionResult(
        tool_name=tool_name,
        status="refused",
        payload={"status": "refused", "code": code, "message": message},
        summary_fields={"拒绝": code},
        refusal_code=code,
    )


def _execute_consumer_remote_tool(
    context: Any,
    caller: ScopeContext,
    payload: RemoteToolExecuteRequest,
    *,
    local_run: Any,
    caller_location: CallerLocation | None = None,
    pilot_callback: bool = False,
) -> ToolExecutionResult:
    runtime = context.runtime
    try:
        binding = chat_execution.select_binding(
            context.settings,
            caller,
            scenario=chat_execution.SCENARIO_CONSUMER_SERVICE,
            entry=ENTRY_CONSUMER,
        )
    except ChatRunUnavailable as exc:
        raise StandardAPIError(exc.http_status, exc.code, str(exc)) from exc
    if binding is None:
        return _refusal_result(
            payload.tool_name,
            "CONSUMER_ROUTE_NOT_ACTIVE",
            "当前环境未激活该租户客服路由",
        )

    guard = consumer_agent.live_turn_guard(caller, binding)
    try:
        guard.verify_active(runtime)
    except ChatRunUnavailable as exc:
        raise StandardAPIError(exc.http_status, exc.code, str(exc)) from exc

    arguments = dict(payload.arguments)
    tool_name = payload.tool_name
    selected_order = ""
    try:
        if tool_name == "knowledge":
            if set(arguments) - {"query"}:
                return _refusal_result(tool_name, "INVALID_QUERY", "知识检索仅接受 query 参数")
            raw_query = arguments.get("query")
            query = raw_query.strip() if isinstance(raw_query, str) else ""
            if not query or len(query) > 2000:
                return _refusal_result(tool_name, "INVALID_QUERY", "请提供具体检索问题")
            guard.authorize_knowledge(runtime)
            cleaned_args: dict[str, Any] = {"query": query}
        elif tool_name in {"status", "billing"}:
            if set(arguments) - {"order_no"}:
                return _refusal_result(tool_name, "CONSUMER_ORDER_REQUIRED", "仅接受 order_no 参数")
            raw_order = arguments.get("order_no")
            order_no = raw_order.strip() if isinstance(raw_order, str) else ""
            if not order_no or not is_order_identifier(order_no):
                return _refusal_result(tool_name, "CONSUMER_ORDER_REQUIRED", "订单号格式不正确")
            guard.authorize_order(runtime, order_no)
            selected_order = order_no
            cleaned_args = {"order_no": order_no}
        elif tool_name == "nearby_sites":
            if arguments.keys() - {"limit", "radius_km", "name", "address"}:
                return _refusal_result(tool_name, "SITES_INVALID_QUERY", "含不支持的站点查询条件")
            if "limit" in arguments:
                limit = arguments["limit"]
                if type(limit) is not int or not 1 <= limit <= consumer_sites.MAX_SHOWN:
                    return _refusal_result(tool_name, "SITES_LIMIT_REJECTED", "站点数量须为 1 至 10")
            if "radius_km" in arguments:
                radius = arguments["radius_km"]
                if type(radius) not in (int, float) or not 0 < radius <= 200:
                    return _refusal_result(tool_name, "SITES_INVALID_QUERY", "查询半径无效")
            try:
                consumer_sites.parse_keywords(arguments.get("name", ""), arguments.get("address", ""))
            except consumer_sites.ConsumerSitesRefused as exc:
                return _refusal_result(tool_name, exc.code, str(exc))
            cleaned_args = arguments
        elif tool_name in {"orders", "support"}:
            if arguments:
                return _refusal_result(tool_name, "TOOL_ARGUMENTS_INVALID", "该工具不接受额外参数")
            cleaned_args = {}
        else:
            raise StandardAPIError(403, "TOOL_NOT_ALLOWED", "tool not allowed")
    except ChatRunUnavailable as exc:
        if exc.code in _CONSUMER_BUSINESS_REFUSALS:
            return _refusal_result(tool_name, exc.code, str(exc))
        raise StandardAPIError(exc.http_status, exc.code, str(exc)) from exc

    spec = (
        AgentSpec.from_dict(binding.agent_spec)
        if isinstance(binding.agent_spec, dict)
        else AgentSpec(
            entry=ENTRY_CONSUMER,
            system_prompt="remote-tool-consumer",
            allowed_tools=tuple(catalog_for_entry(ENTRY_CONSUMER)),
            model="remote-edge",
            live_order_status=binding.live_order_status,
            live_billing_record=binding.live_billing_record,
            knowledge_base_ids=binding.knowledge_base_ids,
        )
    )
    exec_ctx = ToolExecutionContext(
        caller=caller,
        caller_location=caller_location,
        spec=spec,
        run_id=payload.run_id,
        qa_id=getattr(local_run, "qa_id", "") or payload.run_id,
        environment=payload.environment,
        question="",
        language=getattr(local_run, "language", "") or "zh",
        selected_order=selected_order,
        active_order=selected_order,
        bound_order=selected_order,
        runtime=runtime,
        guard=guard,
        run=local_run,
    )
    try:
        result = ConsumerNativeToolExecutor(binding=binding).execute(
            tool_name,
            cleaned_args,
            context=exec_ctx,
        )
        guard.verify_active(runtime)
        for oid in result.order_ids:
            guard.authorize_order(runtime, oid)
        if tool_name == "knowledge" and result.status != "refused":
            guard.authorize_knowledge(runtime)
            if local_run is None or pilot_callback:
                # 跨主机检索无本机 Dify 媒体会话记录，省略 `/v1/media/...` 附件并保留外链视频。
                stripped_sources = tuple(_filter_cross_host_source_media(item) for item in result.sources)
                clean_payload = dict(result.payload)
                if isinstance(clean_payload.get("sources"), list):
                    clean_payload["sources"] = [
                        _filter_cross_host_source_media(item) if isinstance(item, Mapping) else item
                        for item in clean_payload["sources"]
                    ]
                result = ToolExecutionResult(
                    tool_name=result.tool_name,
                    status=result.status,
                    payload=clean_payload,
                    order_ids=result.order_ids,
                    station_ids=result.station_ids,
                    summary_fields=result.summary_fields,
                    evidence_entry=result.evidence_entry,
                    sources=stripped_sources,
                    refusal_code=result.refusal_code,
                    bound_order_no=result.bound_order_no,
                )
    except ChatRunUnavailable as exc:
        if exc.code in _CONSUMER_BUSINESS_REFUSALS:
            return _refusal_result(tool_name, exc.code, str(exc))
        raise StandardAPIError(exc.http_status, exc.code, str(exc)) from exc
    return result


def _offline_station_ids(data):
    station_ids: list[str] = []
    for group in ("top_devices", "open_incident_list"):
        for item in (data.get(group) or {}).get("items") or ():
            if isinstance(item, Mapping) and item.get("site_id"):
                station_ids.append(str(item["site_id"]))
    return station_ids


def _execute_operator_offline_remote(
    context: Any,
    caller: ScopeContext,
    arguments: Mapping[str, Any],
) -> ToolExecutionResult:
    try:
        op_scope = operator_scope(caller, allow_empty=True)
    except OperatorRefused as exc:
        raise StandardAPIError(403, str(exc), "operator scope required") from exc

    if set(arguments) - {"start", "end", "site_id", "device"}:
        return _refusal_result(offline_tool.NAME, "OPERATOR_TOOL_ARGUMENTS_INVALID", "离线工具参数非法")
    cleaned: dict[str, str] = {}
    for key, val in arguments.items():
        if not isinstance(val, str):
            return _refusal_result(offline_tool.NAME, "OPERATOR_TOOL_ARGUMENTS_INVALID", "离线工具参数非法")
        text = val.strip()
        if not text:
            continue
        validator = _is_valid_offline_time if key in {"start", "end"} else _is_valid_offline_id
        if not validator(text):
            return _refusal_result(offline_tool.NAME, "OPERATOR_TOOL_ARGUMENTS_INVALID", "离线工具参数非法")
        cleaned[key] = text

    if (
        cleaned.get("site_id")
        and op_scope.site_ids is not None
        and cleaned["site_id"] not in op_scope.site_ids
    ):
        return _refusal_result(offline_tool.NAME, "OPERATOR_SCOPE_CHANGED", "站点不在当前管家账号可见范围")

    try:
        query_scope = resolve_query_scope(caller)
        with scoped_mysql_source(context.runtime.diagnostic_settings, query_scope) as source:
            sites = (cleaned["site_id"],) if cleaned.get("site_id") else None
            device_id = ""
            if cleaned.get("device"):
                device_id = offline_source.resolve_device(source, cleaned["device"], sites)
            _, data = offline_source.read(
                source,
                sites,
                cleaned.get("start"),
                cleaned.get("end"),
                now_utc(),
                device_id=device_id,
            )
            refs = data.pop("references")
            offline_source.require_references(source, refs)
    except (SourceError, ValueError):
        return ToolExecutionResult(
            tool_name=offline_tool.NAME,
            status="unavailable",
            payload={
                "status": "unavailable",
                "code": "OPERATOR_OFFLINE_UNAVAILABLE",
                "message": "离线记录暂不可用",
            },
            summary_fields={"状态": "unavailable"},
            refusal_code="OPERATOR_OFFLINE_UNAVAILABLE",
        )

    # 交付前二次复核租户准入（防查询期间租户停用导致 TOCTOU 泄数）。
    try:
        verify_registered_tenant(context.runtime, caller)
    except ChatRunUnavailable as exc:
        raise StandardAPIError(exc.http_status, exc.code, str(exc)) from exc

    projected = order_pricing.project(data, _declared(offline_tool.NAME).evidence_shape)
    order_ids = tuple(
        dict.fromkeys(
            str(item["order_no"])
            for item in (projected.get("order_overlap") or {}).get("items") or ()
            if isinstance(item, Mapping) and item.get("order_no")
        )
    )
    evidence_entry = {
        "tool": offline_tool.NAME,
        "inputs": tool_inputs(offline_tool.NAME, cleaned),
        "source": _declared(offline_tool.NAME).source,
        "observed_at": format_stored_time(now_utc()),
        "data": projected,
        "offline_references": refs,
    }
    return ToolExecutionResult(
        tool_name=offline_tool.NAME,
        status="found",
        payload={"status": "found", "tool": offline_tool.NAME, "data": projected},
        order_ids=order_ids,
        station_ids=tuple(dict.fromkeys(_offline_station_ids(projected))),
        summary_fields={"状态": "found"},
        evidence_entry=evidence_entry,
    )


def _execute_operator_remote_tool(
    context: Any,
    caller: ScopeContext,
    payload: RemoteToolExecuteRequest,
    *,
    local_run: Any,
    candidate_token: str = "",
) -> ToolExecutionResult:
    try:
        operator_scope(caller, allow_empty=True)
    except OperatorRefused as exc:
        raise StandardAPIError(403, str(exc), "operator scope required") from exc

    # 若同一宿主上存在该 run 的活动管家任务，直接复用既有受控执行器。
    op_service = getattr(context, "operator_cpms", None)
    if local_run is not None and op_service is not None:
        with op_service.lock:
            active_task = op_service.tasks.get(payload.run_id)
        if active_task is not None:
            try:
                evidence_entry, response_payload, latest_run = operator_cpms.execute_operator_tool(
                    op_service,
                    active_task,
                    local_run,
                    payload.tool_name,
                    dict(payload.arguments),
                )
            except OperatorRefused as exc:
                op_service._note_refusal(active_task, payload.tool_name, exc)
                code = str(exc)
                if code in cpms_evidence.FEEDBACK_REFUSALS:
                    return _refusal_result(payload.tool_name, code, cpms_evidence.FEEDBACK_REFUSALS[code])
                raise StandardAPIError(
                    404 if code == "CPMS_SCOPE_MISMATCH" else 403, code, f"管家工具被拒绝: {code}"
                ) from exc
            if not candidate_token:
                try:
                    verify_registered_tenant(context.runtime, caller)
                except ChatRunUnavailable as exc:
                    raise StandardAPIError(exc.http_status, exc.code, str(exc)) from exc
            data = evidence_entry.get("data")
            data = data if isinstance(data, Mapping) else {}
            station_ids = [str(data[key]) for key in ("siteId", "site_id") if data.get(key)]
            if payload.tool_name == cpms_evidence.SITE_TOOL:
                station_ids.extend(
                    str(row["id"])
                    for row in data.get("records") or ()
                    if isinstance(row, Mapping) and row.get("id")
                )
            if payload.tool_name == offline_tool.NAME:
                station_ids.extend(_offline_station_ids(data))
            summary = {
                label: data[key]
                for key, label in cpms_evidence.TOOL_SUMMARY_FIELDS.get(payload.tool_name, ())
                if key in data
            }
            return ToolExecutionResult(
                tool_name=payload.tool_name,
                status="found",
                payload={
                    "status": "found",
                    "tool": payload.tool_name,
                    "data": evidence_entry.get("data"),
                    "response": response_payload,
                },
                order_ids=(latest_run.order_no,) if latest_run.order_no else (),
                station_ids=tuple(dict.fromkeys(station_ids)),
                summary_fields=summary or {"状态": "found"},
                evidence_entry=evidence_entry,
                bound_order_no=latest_run.order_no or "",
            )

    if candidate_token:
        raise StandardAPIError(403, "REMOTE_TOOL_RUN_NOT_ACTIVE", "候选运行已结束")
    if payload.tool_name == offline_tool.NAME:
        return _execute_operator_offline_remote(context, caller, payload.arguments)

    return _refusal_result(
        payload.tool_name,
        "REMOTE_OPERATOR_BEARER_REQUIRED",
        "该管家工具依赖实时用户 CPMS 会话凭据或本机任务证据，单跳只读端点不转发用户 Bearer",
    )


def _check_candidate(context, run, token):
    service = getattr(context, "operator_cpms", None)
    if not service or not run or not (run.chat_binding or "").startswith(cpms_task_store.CANDIDATE_PREFIX):
        raise StandardAPIError(403, "REMOTE_TOOL_RUN_NOT_ACTIVE", "没有活动候选运行")
    with service.lock:
        task = service.tasks.get(run.run_id)
        if (
            not task
            or not task.candidate
            or not task.candidate_token
            or not hmac.compare_digest(task.candidate_token, token)
        ):
            raise StandardAPIError(401, "REMOTE_TOOL_AUTH_REJECTED", "候选运行身份不符")
        if run.state not in {"issued", "running"} or expired(run):
            raise StandardAPIError(403, "REMOTE_TOOL_RUN_NOT_ACTIVE", "候选运行失效")
        try:
            lease = cpms_task_store._candidate_lease(service, run)
        except OperatorRefused as exc:
            raise StandardAPIError(403, "REMOTE_TOOL_RUN_NOT_ACTIVE", "候选租约失效") from exc
        if lease[3] != task.binding or lease[0] is not task.authorize:
            raise StandardAPIError(403, "REMOTE_TOOL_SCOPE_MISMATCH", "候选授权已变化")
        return task


def _candidate_active(context, run, token):
    task = _check_candidate(context, run, token)
    try:
        current = task.authorize()
    except (ValueError, OSError, RuntimeError) as exc:
        raise StandardAPIError(403, "REMOTE_TOOL_SCOPE_MISMATCH", "候选授权已变化") from exc
    if current.scope_fingerprint != run.scope_fingerprint:
        raise StandardAPIError(403, "REMOTE_TOOL_SCOPE_MISMATCH", "候选范围已变化")
    _check_candidate(context, context.agent_run_store.get(run.run_id), token)
    return task


def _signing_secret(context, headers):
    secret = str(getattr(context.settings, "internal_token_secret", "") or "").strip()
    if not secret or _is_control_plane_instance(context.settings):
        raise StandardAPIError(404, "REMOTE_TOOL_DISABLED", "route not found")
    peer = headers.get("X-AIOps-Native-Peer", "")
    candidate = headers.get(CANDIDATE_HEADER, "")
    if candidate:
        if (
            peer
            or not CANDIDATE_TOKEN_PATTERN.fullmatch(candidate)
            or getattr(context.settings, "role", "") != "customer-edge"
        ):
            raise StandardAPIError(401, "REMOTE_TOOL_AUTH_REJECTED", "候选认证无效")
        service = getattr(context, "operator_cpms", None)
        if service is None:
            raise StandardAPIError(403, "REMOTE_TOOL_RUN_NOT_ACTIVE", "没有活动候选运行")
        with service.lock:
            task = service.tasks.get(headers.get("X-AI-Ops-Run-Id", ""))
            if not task or not task.candidate or not hmac.compare_digest(task.candidate_token, candidate):
                raise StandardAPIError(401, "REMOTE_TOOL_AUTH_REJECTED", "候选认证无效")
        return candidate_tool_key(secret, candidate)
    if peer:
        relay = getattr(context.runtime, "native_edge_relay", None)
        if relay is None:
            raise StandardAPIError(401, "NATIVE_RELAY_PEER_REJECTED", "回访身份无效")
        try:
            return relay.signing_secret(peer, secret)
        except ChatRunUnavailable as exc:
            raise StandardAPIError(exc.http_status, exc.code, str(exc)) from exc
    return secret


def execute_remote_tool_sync(
    context: Any,
    raw_body: bytes,
    headers: Mapping[str, str],
) -> dict[str, Any]:
    """同步执行四道门禁、本机只读取证与出口防泄密守卫（供 FastAPI 线程池调用）。"""
    selected_settings = context.settings

    # 门禁 1：中心控制面或未配置内部签名密钥即 fail-closed 不可达。
    secret = _signing_secret(context, headers)

    # 门禁 2a：先验时间窗 HMAC 令牌，早于请求体解析拒绝匿名或过期请求。
    token = headers.get(INTERNAL_TOKEN_HEADER)
    timestamp = headers.get(TIMESTAMP_HEADER)
    if not validate_internal_token(
        token,
        timestamp,
        secret,
        expire_seconds=REMOTE_TOOL_TOKEN_EXPIRE_SECONDS,
    ):
        raise StandardAPIError(401, "REMOTE_TOOL_AUTH_REJECTED", "remote tool authentication refused")

    # 有界 JSON 解析与 Pydantic 严格模型校验（extra="forbid"）。
    try:
        decoded = json.loads(raw_body.decode("utf-8"))
        if not isinstance(decoded, dict):
            raise ValueError("body must be JSON object")
        payload = RemoteToolExecuteRequest.model_validate(decoded)
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError, ValueError) as exc:
        raise StandardAPIError(400, "REMOTE_TOOL_PAYLOAD_INVALID", "remote tool payload invalid") from exc

    # 门禁 2b：强制 5 个上下文头与请求体一致，并验完整载荷 HMAC-SHA256。
    header_bindings = (
        ("X-AI-Ops-Environment", payload.environment),
        ("X-AI-Ops-Tenant-Id", payload.tenant_id),
        ("X-AI-Ops-Scope-Fingerprint", payload.scope_fingerprint),
        ("X-AI-Ops-Run-Id", payload.run_id),
        ("X-AI-Ops-Entry", payload.entry),
    )
    if any((headers.get(name) or "") != expected for name, expected in header_bindings):
        raise StandardAPIError(401, "REMOTE_TOOL_AUTH_REJECTED", "remote tool authentication refused")

    scope_envelope = (headers.get(SCOPE_ENVELOPE_HEADER) or "").strip()
    caller_location_envelope = (headers.get(CALLER_LOCATION_HEADER) or "").strip()
    payload_signature = (headers.get(PAYLOAD_SIGNATURE_HEADER) or "").strip()
    if not verify_remote_tool_payload_signature(
        payload_signature,
        secret,
        timestamp=timestamp,
        expire_seconds=REMOTE_TOOL_TOKEN_EXPIRE_SECONDS,
        environment=payload.environment,
        tenant_id=payload.tenant_id,
        scope_fingerprint=payload.scope_fingerprint,
        run_id=payload.run_id,
        entry=payload.entry,
        tool_name=payload.tool_name,
        arguments=payload.arguments,
        scope_envelope=scope_envelope,
        caller_location_envelope=caller_location_envelope,
    ):
        raise StandardAPIError(401, "REMOTE_TOOL_AUTH_REJECTED", "remote tool authentication refused")

    try:
        caller_location = (
            decode_caller_location_envelope(caller_location_envelope) if caller_location_envelope else None
        )
    except (ValueError, TypeError) as exc:
        raise StandardAPIError(
            400, "REMOTE_TOOL_PAYLOAD_INVALID", "invalid caller location envelope"
        ) from exc

    # 门禁 3：核对本机执行环境、还原并交叉校验不可变 ScopeContext 与已登记租户准入。
    expected_env = str(
        getattr(selected_settings, "execution_environment", "")
        or getattr(selected_settings, "environment", "")
        or ""
    ).strip()
    if not expected_env or payload.environment != expected_env:
        raise StandardAPIError(403, "REMOTE_TOOL_WRONG_ENVIRONMENT", "remote tool environment mismatch")

    run_store = getattr(context, "agent_run_store", None)
    local_run = run_store.get(payload.run_id) if run_store is not None else None
    pilot = getattr(context.runtime, "native_edge_relay", None)
    pilot_turn = None
    relay_peer = headers.get("X-AIOps-Native-Peer", "")
    candidate = headers.get(CANDIDATE_HEADER, "")
    candidate_run = local_run is not None and (getattr(local_run, "chat_binding", "") or "").startswith(
        cpms_task_store.CANDIDATE_PREFIX
    )
    if bool(candidate) != candidate_run or (
        candidate
        and (
            payload.entry != ENTRY_OPERATOR
            or local_run.operation != "operator_agent"
            or local_run.expected_node_id != "native-inproc"
        )
    ):
        raise StandardAPIError(403, "REMOTE_TOOL_RUN_NOT_ACTIVE", "候选运行不接受普通工具身份")
    if relay_peer or (
        not candidate
        and pilot is not None
        and local_run is not None
        and local_run.expected_node_id == "native-inproc"
    ):
        if pilot is None or local_run is None or local_run.expected_node_id != "native-inproc":
            raise StandardAPIError(403, "NATIVE_RELAY_SCOPE_MISMATCH", "未登记的原生回合")
        from aiops_diagnostics.identity.native_edge_admission import NativeTurnRef

        try:
            pilot_turn = pilot.lookup(
                relay_peer,
                NativeTurnRef(
                    environment=payload.environment,
                    tenant_id=payload.tenant_id,
                    entry=payload.entry,
                    run_id=payload.run_id,
                    scope_fingerprint=payload.scope_fingerprint,
                    spec_fingerprint=local_run.expected_agent_version,
                ),
            )
            if caller_location_envelope:
                raise StandardAPIError(403, "REMOTE_TOOL_LOCATION_REFUSED", "试点定位仅由本机用户提供")
            caller_location = pilot_turn.inputs.get("caller_location")
            pilot_turn.check()
            if not pilot_turn.claimed or payload.tool_name not in pilot_turn.spec.allowed_tools:
                raise StandardAPIError(403, "TOOL_NOT_ALLOWED", "未授权的原生回合取证")
        except ChatRunUnavailable as exc:
            raise StandardAPIError(exc.http_status, exc.code, str(exc)) from exc
    if local_run is not None:
        if local_run.state not in {"issued", "running"} or expired(local_run):
            raise StandardAPIError(403, "REMOTE_TOOL_RUN_NOT_ACTIVE", "remote tool run not active")
        if (
            local_run.environment != payload.environment
            or local_run.scope_fingerprint != payload.scope_fingerprint
        ):
            raise StandardAPIError(403, "REMOTE_TOOL_SCOPE_MISMATCH", "remote tool scope mismatch")
        try:
            caller = scope_from_json(local_run.scope_json)
        except (ValueError, TypeError) as exc:
            raise StandardAPIError(403, "REMOTE_TOOL_SCOPE_INVALID", "remote tool scope invalid") from exc
        if scope_envelope:
            try:
                envelope_caller = decode_scope_envelope(scope_envelope)
            except ValueError as exc:
                raise StandardAPIError(403, "REMOTE_TOOL_SCOPE_INVALID", "remote tool scope invalid") from exc
            if envelope_caller.scope_fingerprint != caller.scope_fingerprint:
                raise StandardAPIError(403, "REMOTE_TOOL_SCOPE_MISMATCH", "remote tool scope mismatch")
    else:
        try:
            caller = decode_scope_envelope(scope_envelope)
        except ValueError as exc:
            raise StandardAPIError(403, "REMOTE_TOOL_SCOPE_INVALID", "remote tool scope invalid") from exc

    if (
        caller.scope_fingerprint != payload.scope_fingerprint
        or caller.effective_tenant_id != payload.tenant_id
    ):
        raise StandardAPIError(403, "REMOTE_TOOL_SCOPE_MISMATCH", "remote tool scope mismatch")

    if payload.entry == ENTRY_CONSUMER and (
        caller.delegated or caller.data_scope.type != "self" or not caller.subject.c_user_id
    ):
        raise StandardAPIError(403, "CONSUMER_SCOPE_REQUIRED", "仅允许本人查询")

    if not candidate:
        try:
            verify_registered_tenant(context.runtime, caller)
        except ChatRunUnavailable as exc:
            raise StandardAPIError(exc.http_status, exc.code, str(exc)) from exc

    if payload.tool_name == CANDIDATE_CLAIM:
        if not candidate or caller_location_envelope or set(payload.arguments) != {"descriptor_sha256"}:
            raise StandardAPIError(403, "OPERATOR_TRIAL_CLAIM_REFUSED", "候选认领被拒")
        digest = payload.arguments["descriptor_sha256"]
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            raise StandardAPIError(403, "OPERATOR_TRIAL_CLAIM_REFUSED", "候选认领被拒")
        service = context.operator_cpms
        task = _candidate_active(context, local_run, candidate)
        with service.lock:
            current = run_store.get(payload.run_id)
            if (
                _check_candidate(context, current, candidate) is not task
                or task.claimed
                or not hmac.compare_digest(task.descriptor_sha256, digest)
            ):
                raise StandardAPIError(403, "OPERATOR_TRIAL_CLAIM_REFUSED", "候选认领被拒")
            remaining = min(
                service.candidate_authorizations[payload.run_id][2] - time.monotonic(),
                (current.expires_at - now_utc()).total_seconds(),
            )
            if remaining <= 0:
                raise StandardAPIError(403, "REMOTE_TOOL_RUN_NOT_ACTIVE", "候选运行失效")
            task.claimed = True
            return {"remaining_seconds": remaining}

    # 门禁 4：双端互斥白名单（越端或未声明工具一律 403）。
    if payload.entry not in {ENTRY_CONSUMER, ENTRY_OPERATOR}:
        raise StandardAPIError(403, "TOOL_NOT_ALLOWED", "tool not allowed")
    catalog = catalog_for_entry(payload.entry)
    if payload.tool_name not in catalog:
        raise StandardAPIError(403, "TOOL_NOT_ALLOWED", "tool not allowed")

    if payload.entry == ENTRY_CONSUMER:
        result = _execute_consumer_remote_tool(
            context,
            caller,
            payload,
            local_run=local_run,
            caller_location=caller_location,
            pilot_callback=pilot_turn is not None,
        )
    else:
        if candidate:
            task = _check_candidate(context, local_run, candidate)
            with task.completion_lock:
                if not task.claimed:
                    raise StandardAPIError(403, "OPERATOR_TRIAL_CLAIM_REQUIRED", "候选运行未认领")
                _candidate_active(context, local_run, candidate)
                result = _execute_operator_remote_tool(
                    context, caller, payload, local_run=local_run, candidate_token=candidate
                )
                _candidate_active(context, local_run, candidate)
        else:
            result = _execute_operator_remote_tool(context, caller, payload, local_run=local_run)

    if pilot_turn is not None:
        try:
            pilot_turn.check()
            pilot_turn.safe(result.payload)
            pilot_turn.safe(result.evidence_entry)
        except ChatRunUnavailable as exc:
            raise StandardAPIError(exc.http_status, exc.code, str(exc)) from exc
    serialized = _serialize_tool_result(
        result,
        caller=caller,
        secret_values=_configured_secret_values(context)
        + ((candidate, task.bearer, task.grant) if candidate else ()),
    )
    if pilot_turn is not None:
        try:
            pilot_turn.safe(serialized)
            run_store.record_tool_summary(payload.run_id, payload.tool_name, serialized["summary_fields"])
        except ChatRunUnavailable as exc:
            raise StandardAPIError(exc.http_status, exc.code, str(exc)) from exc
    return serialized


async def handle_remote_tool_execute(context: Any, request: Request) -> JSONResponse:
    """FastAPI 异步入口：先验未配/匿名鉴权，再按 64 KiB 上限流式读取请求体并交付线程池执行。"""
    if CANDIDATE_HEADER in request.headers and (
        "X-AIOps-Native-Peer" in request.headers
        or not request.headers[CANDIDATE_HEADER]
        or len(request.headers.getlist(CANDIDATE_HEADER)) != 1
    ):
        raise StandardAPIError(401, "REMOTE_TOOL_AUTH_REJECTED", "重复候选身份")
    secret = _signing_secret(context, request.headers)
    if not validate_internal_token(
        request.headers.get(INTERNAL_TOKEN_HEADER),
        request.headers.get(TIMESTAMP_HEADER),
        secret,
        expire_seconds=REMOTE_TOOL_TOKEN_EXPIRE_SECONDS,
    ):
        raise StandardAPIError(401, "REMOTE_TOOL_AUTH_REJECTED", "remote tool authentication refused")

    if len(request.headers.getlist("X-AIOps-Native-Peer")) > 1:
        raise StandardAPIError(401, "NATIVE_RELAY_PEER_REJECTED", "回访身份重复")
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > MAX_REMOTE_TOOL_REQUEST_BYTES:
            raise StandardAPIError(413, "REMOTE_TOOL_PAYLOAD_TOO_LARGE", "remote tool payload too large")

    # 统一头名查找大小写无关（保留原始 dict 以便同步函数直接 .get）。
    headers = {
        INTERNAL_TOKEN_HEADER: request.headers.get(INTERNAL_TOKEN_HEADER, ""),
        TIMESTAMP_HEADER: request.headers.get(TIMESTAMP_HEADER, ""),
        PAYLOAD_SIGNATURE_HEADER: request.headers.get(PAYLOAD_SIGNATURE_HEADER, ""),
        CALLER_LOCATION_HEADER: request.headers.get(CALLER_LOCATION_HEADER, ""),
        SCOPE_ENVELOPE_HEADER: request.headers.get(SCOPE_ENVELOPE_HEADER, ""),
        "X-AI-Ops-Environment": request.headers.get("X-AI-Ops-Environment", ""),
        "X-AI-Ops-Tenant-Id": request.headers.get("X-AI-Ops-Tenant-Id", ""),
        "X-AI-Ops-Scope-Fingerprint": request.headers.get("X-AI-Ops-Scope-Fingerprint", ""),
        "X-AI-Ops-Run-Id": request.headers.get("X-AI-Ops-Run-Id", ""),
        "X-AI-Ops-Entry": request.headers.get("X-AI-Ops-Entry", ""),
        CANDIDATE_HEADER: request.headers.get(CANDIDATE_HEADER, ""),
        "X-AIOps-Native-Peer": request.headers.get("X-AIOps-Native-Peer", ""),
    }
    body = await run_in_threadpool(execute_remote_tool_sync, context, bytes(raw), headers)
    return JSONResponse(content=body, headers={"Cache-Control": "no-store"})
