"""跨主机只读取证：绑定 ScopeContext 的载荷签名、HTTP 传输与工具执行器。"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import time
from collections.abc import Iterable, Mapping
from typing import Any, Protocol, runtime_checkable

from aiops_diagnostics.common.bounded_http import (
    ErrorMapping,
    HttpFailure,
    RequestSpec,
    json_body,
    request_json,
)
from aiops_diagnostics.common.caller_location import CALLER_LOCATION_HEADER, encode_caller_location_envelope
from aiops_diagnostics.common.endpoint_policy import canonical_gateway_url
from aiops_diagnostics.common.http_auth import build_internal_token_headers
from aiops_diagnostics.execution.agent_runs import scope_from_json, scope_to_json
from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
from aiops_diagnostics.execution.runner_tool_guards import ToolExecutionContext, ToolExecutionResult
from aiops_diagnostics.execution.tool_catalog import catalog_for_entry
from aiops_diagnostics.identity.scope_context import ScopeContext

#: 远端单跳签名只读工具端点最大响应体（512 KiB）。
MAX_REMOTE_TOOL_RESPONSE_BYTES = 524_288
#: 远端单跳签名只读工具请求 HMAC 时间窗（秒，ADR-0385 / ADR-0387）。
REMOTE_TOOL_TOKEN_EXPIRE_SECONDS = 120
#: 远端单跳签名只读工具载荷 HMAC-SHA256 请求头。
PAYLOAD_SIGNATURE_HEADER = "X-AI-Ops-Payload-Signature"
#: 远端单跳签名只读工具调用方 ``ScopeContext`` 序列化信封头（base64url，上限 4 KiB）。
SCOPE_ENVELOPE_HEADER = "X-AI-Ops-Scope-Envelope"
#: ``X-AI-Ops-Scope-Envelope`` 最大编码字节数（4 KiB）。
MAX_SCOPE_ENVELOPE_BYTES = 4096


@runtime_checkable
class RemoteToolClient(Protocol):
    """远端客户环境单一受控签名只读取证客户端协议（ADR-0385）。

    安全边界不变量：
    - 模型 API Key 永不离开中心控制面，绝不传入本接口；
    - 客户机数据库/CPMS 凭据永不上交中心控制面，仅留在远端客户宿主机；
    - 本接口仅传递签名鉴权头、调用者 ``scope_fingerprint``/``tenant_id``/``run_id`` 与白名单只读参数。
    """

    def invoke_signed(
        self,
        *,
        tool_name: str,
        arguments: Mapping[str, Any],
        scope_fingerprint: str,
        tenant_id: str,
        environment: str,
        run_id: str,
        entry: str,
        headers: Mapping[str, str],
    ) -> Mapping[str, Any]: ...


#: 兼容命名别名（与任务契约中的 ``RemoteToolExecutor`` 命名一致）。
RemoteToolExecutor = RemoteToolClient


class HttpRemoteToolClient:
    """基于标准库 ``common/bounded_http.py`` 的远端单跳签名只读客户端实现。"""

    def __init__(self, base_url: str, *, timeout: float = 30.0) -> None:
        self.base_url = canonical_gateway_url(base_url)
        self.timeout = float(timeout)

    def invoke_signed(
        self,
        *,
        tool_name: str,
        arguments: Mapping[str, Any],
        scope_fingerprint: str,
        tenant_id: str,
        environment: str,
        run_id: str,
        entry: str,
        headers: Mapping[str, str],
    ) -> Mapping[str, Any]:
        def _remote_error(failure: HttpFailure) -> ChatRunUnavailable:
            if failure.kind == "auth_rejected":
                return ChatRunUnavailable(
                    "REMOTE_TOOL_AUTH_REJECTED", "远端只读取证签名被拒", http_status=403
                )
            return ChatRunUnavailable(
                "REMOTE_TOOL_UNAVAILABLE", "远端只读取证服务暂不可用", http_status=503, retryable=True
            )

        body = request_json(
            RequestSpec(
                url=f"{self.base_url}/v1/internal/remote-tools/execute",
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    **dict(headers),
                },
                body=json_body(
                    {
                        "tool_name": tool_name,
                        "arguments": dict(arguments),
                        "scope_fingerprint": scope_fingerprint,
                        "tenant_id": tenant_id,
                        "environment": environment,
                        "run_id": run_id,
                        "entry": entry,
                    }
                ),
                timeout=self.timeout,
                max_read_bytes=MAX_REMOTE_TOOL_RESPONSE_BYTES,
                follow_redirects=False,
            ),
            mapping=ErrorMapping(_remote_error, _remote_error, _remote_error, _remote_error, _remote_error),
        )
        if not isinstance(body, Mapping):
            raise ChatRunUnavailable(
                "REMOTE_TOOL_INVALID_RESPONSE", "远端只读取证返回非法形状", http_status=502
            )
        return body


def _coerce_hmac_secrets(secrets: str | Iterable[str] | None) -> tuple[str, ...]:
    if secrets is None:
        return ()
    if isinstance(secrets, str):
        candidates = (secrets,)
    else:
        try:
            candidates = tuple(secrets)
        except TypeError:
            return ()
    if not candidates or any(not isinstance(item, str) or not item.strip() for item in candidates):
        return ()
    return candidates


def encode_scope_envelope(caller: ScopeContext) -> str:
    """将 ``ScopeContext`` 序列化为受控 base64url 信封（上限 4 KiB，供跨主机只读端点验签后还原）。"""
    raw = scope_to_json(caller).encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("ascii")
    if len(encoded) > MAX_SCOPE_ENVELOPE_BYTES:
        raise ValueError("remote tool scope envelope exceeds limit")
    return encoded


def decode_scope_envelope(encoded: str | None) -> ScopeContext:
    """解析并还原 ``X-AI-Ops-Scope-Envelope``；任何畸形或超长信封均 fail-closed 抛 ``ValueError``。"""
    if not isinstance(encoded, str):
        raise ValueError("missing scope envelope")
    text = encoded.strip()
    if not text or len(text) > MAX_SCOPE_ENVELOPE_BYTES:
        raise ValueError("invalid scope envelope size")
    try:
        raw_bytes = base64.urlsafe_b64decode(text.encode("ascii"))
        return scope_from_json(raw_bytes.decode("utf-8"))
    except (UnicodeEncodeError, UnicodeDecodeError, binascii.Error, ValueError, TypeError, KeyError) as exc:
        raise ValueError("invalid scope envelope") from exc


def build_remote_tool_payload_signature(
    secret: str,
    *,
    timestamp: str | int,
    expire_seconds: int = REMOTE_TOOL_TOKEN_EXPIRE_SECONDS,
    environment: str,
    tenant_id: str,
    scope_fingerprint: str,
    run_id: str,
    entry: str,
    tool_name: str,
    arguments: Mapping[str, Any],
    scope_envelope: str = "",
    caller_location_envelope: str = "",
) -> str:
    """对跨主机单跳只读工具请求完整载荷（含时间窗、身份绑定与工具参数）计算 HMAC-SHA256。"""
    payload = {
        "v": 1,
        "timestamp": str(int(timestamp)),
        "expire_seconds": int(expire_seconds),
        "environment": str(environment),
        "tenant_id": str(tenant_id),
        "scope_fingerprint": str(scope_fingerprint),
        "run_id": str(run_id),
        "entry": str(entry),
        "tool_name": str(tool_name),
        "arguments": dict(arguments),
        "scope_envelope": str(scope_envelope),
    }
    if caller_location_envelope:
        payload["caller_location_envelope"] = str(caller_location_envelope)
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def verify_remote_tool_payload_signature(
    signature: str | None,
    secrets: str | Iterable[str] | None,
    *,
    timestamp: str | int | None,
    expire_seconds: int = REMOTE_TOOL_TOKEN_EXPIRE_SECONDS,
    environment: str,
    tenant_id: str,
    scope_fingerprint: str,
    run_id: str,
    entry: str,
    tool_name: str,
    arguments: Mapping[str, Any],
    scope_envelope: str = "",
    caller_location_envelope: str = "",
) -> bool:
    """常量时间验签跨主机单跳只读工具载荷 HMAC-SHA256，支持轮换多密钥列表。"""
    candidates = _coerce_hmac_secrets(secrets)
    if not isinstance(signature, str) or len(signature) != 64 or not candidates:
        return False
    try:
        ts_int = int(timestamp) if timestamp is not None else None
        expire_int = int(expire_seconds)
    except (TypeError, ValueError):
        return False
    if ts_int is None or expire_int <= 0:
        return False
    for secret in candidates:
        expected = build_remote_tool_payload_signature(
            secret,
            timestamp=ts_int,
            expire_seconds=expire_int,
            environment=environment,
            tenant_id=tenant_id,
            scope_fingerprint=scope_fingerprint,
            run_id=run_id,
            entry=entry,
            tool_name=tool_name,
            arguments=arguments,
            scope_envelope=scope_envelope,
            caller_location_envelope=caller_location_envelope,
        )
        if hmac.compare_digest(signature, expected):
            return True
    return False


CANDIDATE_HEADER = "X-AIOps-Candidate-Token"
CANDIDATE_TOKEN_PATTERN = re.compile(r"oct_[A-Za-z0-9_-]{43}")


def candidate_tool_key(secret: str, token: str) -> str:
    if not secret or not token:
        raise ValueError("missing candidate tool credentials")
    return hmac.digest(secret.encode(), b"aiops-candidate-tool/v1:" + token.encode("ascii"), "sha256").hex()


CANDIDATE_CLAIM = "cpms_candidate_claim"


def signed_tool_call(
    client,
    secret,
    *,
    caller,
    environment,
    run_id,
    entry,
    tool_name,
    arguments,
    caller_location_envelope="",
    expire_seconds=REMOTE_TOOL_TOKEN_EXPIRE_SECONDS,
):
    timestamp = int(time.time())
    clean_args = dict(arguments)
    scope_envelope = encode_scope_envelope(caller)
    payload_signature = build_remote_tool_payload_signature(
        secret,
        timestamp=timestamp,
        expire_seconds=expire_seconds,
        environment=environment,
        tenant_id=caller.effective_tenant_id,
        scope_fingerprint=caller.scope_fingerprint,
        run_id=run_id,
        entry=entry,
        tool_name=tool_name,
        arguments=clean_args,
        scope_envelope=scope_envelope,
        caller_location_envelope=caller_location_envelope,
    )
    headers = {
        **build_internal_token_headers(
            secret,
            expire_seconds=expire_seconds,
            timestamp=timestamp,
        ),
        PAYLOAD_SIGNATURE_HEADER: payload_signature,
        SCOPE_ENVELOPE_HEADER: scope_envelope,
        "X-AI-Ops-Scope-Fingerprint": caller.scope_fingerprint,
        "X-AI-Ops-Tenant-Id": caller.effective_tenant_id,
        "X-AI-Ops-Environment": environment,
        "X-AI-Ops-Run-Id": run_id,
        "X-AI-Ops-Entry": entry,
    }
    if caller_location_envelope:
        headers[CALLER_LOCATION_HEADER] = caller_location_envelope
    return client.invoke_signed(
        tool_name=tool_name,
        arguments=clean_args,
        scope_fingerprint=caller.scope_fingerprint,
        tenant_id=caller.effective_tenant_id,
        environment=environment,
        run_id=run_id,
        entry=entry,
        headers=headers,
    )


class SignedRemoteToolExecutor:
    """将 ``RemoteToolClient`` 适配为 ``ScopedToolExecutor``，负责单跳 HMAC 签名与入口白名单隔离。"""

    def __init__(
        self,
        client: RemoteToolClient,
        *,
        signing_secret: str,
        expire_seconds: int = REMOTE_TOOL_TOKEN_EXPIRE_SECONDS,
    ) -> None:
        if not signing_secret or not signing_secret.strip():
            raise ValueError("remote tool signing_secret must be non-empty")
        self._client = client
        self._signing_secret = signing_secret
        self._expire_seconds = expire_seconds

    def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        context: ToolExecutionContext,
    ) -> ToolExecutionResult:
        allowed_catalog = catalog_for_entry(context.spec.entry)
        if tool_name not in allowed_catalog or tool_name not in context.spec.allowed_tools:
            return ToolExecutionResult(
                tool_name=tool_name,
                status="refused",
                payload={"status": "refused", "code": "TOOL_NOT_ALLOWED", "message": "工具未在授权范围内"},
                refusal_code="TOOL_NOT_ALLOWED",
            )
        caller_location_envelope = (
            encode_caller_location_envelope(context.caller_location)
            if tool_name in {"nearby_sites", "support"} and context.caller_location is not None
            else ""
        )
        response = signed_tool_call(
            self._client,
            self._signing_secret,
            caller=context.caller,
            environment=context.environment,
            run_id=context.run_id,
            entry=context.spec.entry,
            tool_name=tool_name,
            arguments=arguments,
            caller_location_envelope=caller_location_envelope,
            expire_seconds=self._expire_seconds,
        )
        if not isinstance(response, Mapping):
            raise ChatRunUnavailable("REMOTE_TOOL_INVALID_RESPONSE", "远端取证返回非对象", http_status=502)
        status = str(response.get("status") or "unavailable")
        if status not in {"found", "not_found", "refused", "unavailable", "limited"}:
            status = "unavailable"
        payload = response.get("payload")
        if not isinstance(payload, dict):
            payload = {"status": status}
        raw_orders = response.get("order_ids") or payload.get("order_ids") or ()
        order_ids = tuple(str(item) for item in raw_orders if isinstance(item, str) and item)
        raw_stations = response.get("station_ids") or ()
        station_ids = tuple(str(item) for item in raw_stations if isinstance(item, str) and item)
        raw_summary = response.get("summary_fields")
        summary_fields = dict(raw_summary) if isinstance(raw_summary, Mapping) else {}
        raw_evidence = response.get("evidence_entry")
        evidence_entry = dict(raw_evidence) if isinstance(raw_evidence, Mapping) else None
        raw_sources = response.get("sources") or payload.get("sources") or ()
        sources = tuple(dict(item) for item in raw_sources if isinstance(item, Mapping))
        return ToolExecutionResult(
            tool_name=tool_name,
            status=status,
            payload=payload,
            order_ids=order_ids,
            station_ids=station_ids,
            summary_fields=summary_fields,
            evidence_entry=evidence_entry,
            sources=sources,
            refusal_code=str(response.get("refusal_code") or payload.get("code") or ""),
            bound_order_no=str(response.get("bound_order_no") or ""),
        )
