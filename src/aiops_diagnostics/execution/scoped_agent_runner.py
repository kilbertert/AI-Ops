"""中心受控原生智能体运行器 ``ScopedAgentRunner`` 与跨主机签名只读边界（ADR-0385）。

设计原则：
1. **严格单向无环（ADR-0339 / ADR-0384）**：本模块位于 ``execution/``，零导入
   ``onboarding``、``admin``、``gateway.{routers,gateway_api}``、``consumer`` 与 ``operator``；
   具体业务工具执行与响应渲染通过 ``ScopedToolExecutor`` / ``AnswerRenderer`` 协议由
   ``gateway/native_agent_runtime.py`` 装配注入。
2. **``TurnGuard`` 三点全程护航（防 TOCTOU）**：轮次启动前、每次模型请求前、每次工具调用
   前后、终局交付前均执行 ``cancel_check``、``guard.verify_active`` 与对象权限核验
   （``authorize_order`` / ``authorize_knowledge`` / ``authorize_evidence``），保留 ADR-0176
   原提问子串与候选单号守卫。
3. **严格有界预算**：C 端最多 8 次工具调用、管家端最多 12 轮模型迭代；超预算诚实拒绝，
   绝不幻觉或静默吞错。
4. **跨主机安全边界**：模型 API Key 永不离开中心控制面；本地环境进程内直调受控工具与
   确定性核算器，远端客户环境通过单一受控签名只读接口抽象（``RemoteToolClient`` /
   ``SignedRemoteToolExecutor``）取证，确保客户机数据库与 CPMS 凭据永不上交中心面。
5. **零 DDL 复用**：实时写入既有 ``agent_runs``（``issue_native``）与 ``assistant_qa_events``
   （``run_started`` / ``step_started`` / ``step_finished`` / ``message_delta`` / ``citations`` /
   ``message_done`` / ``run_failed`` / ``run_cancelled``）。
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import hmac
import json
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from aiops_diagnostics.common.bounded_http import (
    ErrorMapping,
    HttpFailure,
    RequestSpec,
    json_body,
    request_json,
)
from aiops_diagnostics.common.caller_location import (
    CALLER_LOCATION_HEADER,
    STATUS_PERMISSION_NOT_GRANTED,
    CallerLocation,
    encode_caller_location_envelope,
)
from aiops_diagnostics.common.config import ProviderConfig
from aiops_diagnostics.common.endpoint_policy import canonical_gateway_url
from aiops_diagnostics.common.http_auth import build_internal_token_headers
from aiops_diagnostics.common.i18n import localized_pack
from aiops_diagnostics.common.model_request import (
    ModelRequestError,
    ModelTurnResult,
    chat_tool_step,
)
from aiops_diagnostics.common.redaction import contains_secret, redact_text
from aiops_diagnostics.common.scalar_rules import format_stored_time, now_utc
from aiops_diagnostics.execution.agent_runs import (
    NATIVE_NODE_BUILD,
    NATIVE_NODE_ID,
    RUNNING,
    AgentRun,
    AgentRunStore,
    scope_from_json,
    scope_to_json,
)
from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
from aiops_diagnostics.execution.run_deliverability import expired
from aiops_diagnostics.execution.tool_catalog import (
    ScopedToolDefinition,
    catalog_for_entry,
    resolve_tools_for_spec,
)
from aiops_diagnostics.execution.turn_guard import TurnGuard
from aiops_diagnostics.identity.order_identity import is_order_identifier
from aiops_diagnostics.identity.scope_context import ScopeContext
from aiops_diagnostics.publication.agent_spec import (
    ENTRY_CONSUMER,
    ENTRY_OPERATOR,
    MAX_CONSUMER_STEPS,
    MAX_OPERATOR_STEPS,
    AgentSpec,
)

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
#: 单次工具返回回喂给模型的最大文本字符数，防止上下文爆炸。
MAX_TOOL_RESULT_CHARS = 32_000
#: 原生运行器缺省单步最大输出 token 上限（覆盖推理链与结构化回复合并预算）。
DEFAULT_MAX_OUTPUT_TOKENS = 8192
#: OpenAI Responses API（`/v1/responses`）将推理 token 与可见输出合并计入 `max_output_tokens`，
#: 为避免历史 Dify Chat Completions 遗留的小 `max_tokens`（如 1000）饿死推理模型，设置最小下限。
MIN_RESPONSES_MAX_OUTPUT_TOKENS = 8192
#: ADR-0176 禁止出现在非订单自由参数中的危险字符。
_ARGUMENT_FORBIDDEN_CHARS = ("%", "_", "\\", "\r", "\n")

_BUDGET_REFUSAL_MESSAGES: dict[str, dict[str, str]] = {
    "zh": {
        "consumer": (
            "本轮查询已达到工具调用上限，未能继续核实更多信息。"
            "请告知具体订单号或聚焦单个问题后重试；未核实的记录不做猜测。"
        ),
        "operator": (
            "本轮排查已达到最大迭代上限，未能继续读取更多业务证据。"
            "请缩小问题范围、明确单笔订单号或分步提问；未核实的结论不做猜测。"
        ),
    },
    "zh-Hant": {
        "consumer": (
            "本輪查詢已達到工具呼叫上限，未能繼續核實更多資訊。"
            "請告知具體訂單號或聚焦單個問題後重試；未核實的記錄不做猜測。"
        ),
        "operator": (
            "本輪排查已達到最大疊代上限，未能繼續讀取更多業務證據。"
            "請縮小問題範圍、明確單筆訂單號或分步提問；未核實的結論不做猜測。"
        ),
    },
    "en": {
        "consumer": (
            "This turn reached the maximum tool-call budget before all details could be verified. "
            "Please share a specific order number or narrow the question and try again."
        ),
        "operator": (
            "This investigation reached the maximum reasoning iteration budget before gathering "
            "additional evidence. Please narrow the scope or specify a single order number."
        ),
    },
}

_CONSUMER_TOOL_TITLES: dict[str, dict[str, str]] = {
    "zh": {
        "knowledge": "检索已授权客服知识库",
        "orders": "读取本人最近订单列表",
        "status": "查询本人订单实时充电状态",
        "billing": "查询本人订单实时账务明细",
        "support": "读取官方人工客服指引",
        "nearby_sites": "查询附近充电站",
    },
    "zh-Hant": {
        "knowledge": "檢索已授權客服知識庫",
        "orders": "讀取本人最近訂單列表",
        "status": "查詢本人訂單即時充電狀態",
        "billing": "查詢本人訂單即時帳務明細",
        "support": "讀取官方人工客服指引",
        "nearby_sites": "查詢附近充電站",
    },
    "en": {
        "knowledge": "Search authorized knowledge base",
        "orders": "List recent own orders",
        "status": "Read live order charging status",
        "billing": "Read live order billing record",
        "support": "Read official support guidance",
        "nearby_sites": "Find nearby charging sites",
    },
}


def _token_present_in_text(token: str, text: str) -> bool:
    """检查 ``token`` 是否以完整标识符边界出现在 ``text`` 中（无正则量词字面量）。"""
    if not token or not text:
        return False
    start = 0
    token_len = len(token)
    text_len = len(text)
    while True:
        idx = text.find(token, start)
        if idx < 0:
            return False
        left_ok = idx == 0 or not (
            text[idx - 1].isascii() and (text[idx - 1].isalnum() or text[idx - 1] in "_-")
        )
        right_pos = idx + token_len
        right_ok = right_pos >= text_len or not (
            text[right_pos].isascii() and (text[right_pos].isalnum() or text[right_pos] in "_-")
        )
        if left_ok and right_ok:
            return True
        start = idx + 1


def _validate_operator_order_reference(
    order_no: str,
    *,
    reference_text: str,
    selected_order: str,
    active_order: str,
    bound_order: str,
    observed_orders: Sequence[str] = (),
) -> str:
    """ADR-0176 管家候选订单号守卫：只能使用用户原话、附件、页面选中、会话已确认或前轮离线唯一观测订单号。"""
    unique_observed = tuple(dict.fromkeys(str(v).strip() for v in observed_orders if str(v).strip()))
    single_observed = unique_observed[0] if len(unique_observed) == 1 else ""
    candidate = (order_no or selected_order or bound_order or active_order or single_observed).strip()
    if not candidate or not is_order_identifier(candidate):
        raise ChatRunUnavailable(
            "OPERATOR_ORDER_REQUIRED", "缺少订单号；请向用户确认要查询的订单后再调用", http_status=400
        )
    allowed_known = {val for val in (selected_order, active_order, bound_order, single_observed) if val}
    if candidate not in allowed_known and not _token_present_in_text(candidate, reference_text):
        raise ChatRunUnavailable(
            "OPERATOR_ORDER_NOT_REFERENCED",
            "只能查询用户本句提到或已选定的订单；请向用户确认订单号",
            http_status=400,
        )
    if selected_order and candidate != selected_order:
        raise ChatRunUnavailable(
            "OPERATOR_ORDER_CONFLICT",
            "每轮只能查询一笔订单；与当前选定订单不一致",
            http_status=400,
        )
    if bound_order and candidate != bound_order:
        raise ChatRunUnavailable(
            "OPERATOR_ORDER_CONFLICT",
            "每轮只能查询一笔订单；不能切换至其他订单",
            http_status=400,
        )
    return candidate


def _validate_question_substring_args(
    tool_name: str,
    arguments: Mapping[str, Any],
    reference_text: str,
) -> dict[str, Any]:
    """ADR-0176 非订单参数的原提问子串防注入守卫。"""
    cleaned: dict[str, Any] = {}
    for key, value in arguments.items():
        if key == "order_no":
            if value not in (None, ""):
                cleaned[key] = str(value).strip()
            continue
        if isinstance(value, list):
            if len(value) > 4:
                raise ChatRunUnavailable(
                    "OPERATOR_TOOL_ARGUMENTS_INVALID", "工具列表参数超过上限", http_status=400
                )
            terms: list[str] = []
            for item in value:
                if (
                    not isinstance(item, str)
                    or not item.strip()
                    or len(item) > 80
                    or any(ch in item for ch in _ARGUMENT_FORBIDDEN_CHARS)
                    or item.strip() not in reference_text
                ):
                    raise ChatRunUnavailable(
                        "OPERATOR_TOOL_ARGUMENTS_INVALID",
                        "工具参数值必须来自用户原话，不能猜测或包含非法字符",
                        http_status=400,
                    )
                if item.strip() not in terms:
                    terms.append(item.strip())
            cleaned[key] = terms
            continue
        if isinstance(value, str):
            text = value.strip()
            if not text:
                continue
            allow_underscore = (tool_name == "cpms_station_plan" and key == "timezone") or (
                tool_name == "cpms_device_offline" and key in {"device", "site_id"}
            )
            forbidden = tuple(ch for ch in _ARGUMENT_FORBIDDEN_CHARS if not (allow_underscore and ch == "_"))
            if len(text) > 80 or any(ch in text for ch in forbidden):
                raise ChatRunUnavailable(
                    "OPERATOR_TOOL_ARGUMENTS_INVALID", "工具参数包含禁止字符或超长", http_status=400
                )
            if tool_name == "cpms_site_search" and text not in reference_text:
                raise ChatRunUnavailable(
                    "OPERATOR_TOOL_ARGUMENTS_INVALID",
                    "站点搜索关键词必须来自用户原话",
                    http_status=400,
                )
            cleaned[key] = text
            continue
        raise ChatRunUnavailable("OPERATOR_TOOL_ARGUMENTS_INVALID", "不支持的工具参数类型", http_status=400)
    return cleaned


def _sanitize_summary_text(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = redact_text(str(value)).replace("{", "").replace("}", "").replace("\r", " ").replace("\n", " ")
    cleaned = " ".join(cleaned.split()).strip()
    return cleaned[:120] if cleaned else None


@dataclass(frozen=True, slots=True)
class ToolExecutionContext:
    """传给 ``ScopedToolExecutor.execute`` 的单次受控工具调用上下文。"""

    caller: ScopeContext
    spec: AgentSpec
    run_id: str
    qa_id: str
    environment: str
    question: str
    language: str
    selected_order: str
    active_order: str
    bound_order: str
    runtime: Any
    guard: TurnGuard
    attachments: tuple[dict[str, Any], ...] = ()
    run: AgentRun | None = None
    caller_location: CallerLocation | None = None


@dataclass(frozen=True, slots=True)
class ToolExecutionResult:
    """受控只读工具的一次结构化执行结果。"""

    tool_name: str
    status: str  # "found" | "not_found" | "refused" | "unavailable" | "limited"
    payload: dict[str, Any]
    order_ids: tuple[str, ...] = ()
    station_ids: tuple[str, ...] = ()
    summary_fields: dict[str, Any] = field(default_factory=dict)
    evidence_entry: dict[str, Any] | None = None
    sources: tuple[dict[str, Any], ...] = ()
    refusal_code: str = ""
    bound_order_no: str = ""


@runtime_checkable
class ScopedToolExecutor(Protocol):
    """受控只读工具执行器协议（本地进程内直调与远端单跳签名只读代理统一接缝）。"""

    def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        context: ToolExecutionContext,
    ) -> ToolExecutionResult: ...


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
    except (UnicodeEncodeError, UnicodeDecodeError, binascii.Error, ValueError, TypeError) as exc:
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
        timestamp = int(time.time())
        clean_args = dict(arguments)
        scope_envelope = encode_scope_envelope(context.caller)
        caller_location_envelope = (
            encode_caller_location_envelope(context.caller_location)
            if tool_name in {"nearby_sites", "support"} and context.caller_location is not None
            else ""
        )
        payload_signature = build_remote_tool_payload_signature(
            self._signing_secret,
            timestamp=timestamp,
            expire_seconds=self._expire_seconds,
            environment=context.environment,
            tenant_id=context.caller.effective_tenant_id,
            scope_fingerprint=context.caller.scope_fingerprint,
            run_id=context.run_id,
            entry=context.spec.entry,
            tool_name=tool_name,
            arguments=clean_args,
            scope_envelope=scope_envelope,
            caller_location_envelope=caller_location_envelope,
        )
        headers = {
            **build_internal_token_headers(
                self._signing_secret,
                expire_seconds=self._expire_seconds,
                timestamp=timestamp,
            ),
            PAYLOAD_SIGNATURE_HEADER: payload_signature,
            SCOPE_ENVELOPE_HEADER: scope_envelope,
            "X-AI-Ops-Scope-Fingerprint": context.caller.scope_fingerprint,
            "X-AI-Ops-Tenant-Id": context.caller.effective_tenant_id,
            "X-AI-Ops-Environment": context.environment,
            "X-AI-Ops-Run-Id": context.run_id,
            "X-AI-Ops-Entry": context.spec.entry,
        }
        if caller_location_envelope:
            headers[CALLER_LOCATION_HEADER] = caller_location_envelope
        response = self._client.invoke_signed(
            tool_name=tool_name,
            arguments=clean_args,
            scope_fingerprint=context.caller.scope_fingerprint,
            tenant_id=context.caller.effective_tenant_id,
            environment=context.environment,
            run_id=context.run_id,
            entry=context.spec.entry,
            headers=headers,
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


@dataclass(frozen=True, slots=True)
class RunnerResult:
    """``ScopedAgentRunner.run`` 的结构化终局结果。"""

    status: str  # "completed" | "cancelled" | "failed"
    answer: dict[str, Any] | None
    raw_answer: str
    tool_calls_made: int
    iterations: int
    budget_exhausted: bool = False
    delivery_mode: str = "diagnosis"
    error_code: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    tool_records: tuple[dict[str, Any], ...] = ()
    usage: dict[str, int] = field(default_factory=dict)
    elapsed_ms: int = 0
    bound_order_no: str = ""


class ScopedAgentRunner:
    """双端统一、全程由 ``TurnGuard`` 护航的中心原生工具循环执行器（ADR-0385）。"""

    def __init__(
        self,
        *,
        spec: AgentSpec,
        provider: ProviderConfig,
        api_key: str,
        guard: TurnGuard,
        tool_executor: ScopedToolExecutor,
        model_step: Callable[..., ModelTurnResult] = chat_tool_step,
        answer_renderer: Callable[..., dict[str, Any]] | None = None,
        secret_values: Sequence[str] = (),
        question_argument_validator: Callable[[str, dict[str, Any], ToolExecutionContext], dict[str, Any]]
        | None = None,
        deterministic_verifier: Callable[[str, dict[str, Any], ToolExecutionContext], None] | None = None,
        step_title_resolver: Callable[[str, str], str] | None = None,
    ) -> None:
        spec.validate()
        self.spec = spec
        self.provider = provider
        self.api_key = api_key
        self.guard = guard
        self.tool_executor = tool_executor
        self.model_step = model_step
        self.answer_renderer = answer_renderer
        self._secrets: tuple[str, ...] = tuple(
            value for value in (api_key, *secret_values) if isinstance(value, str) and value
        )
        self._question_argument_validator = question_argument_validator
        self._deterministic_verifier = deterministic_verifier
        self._step_title_resolver = step_title_resolver

    def _tool_title(self, tool_name: str, language: str) -> str:
        if self._step_title_resolver is not None:
            resolved = self._step_title_resolver(tool_name, language)
            if resolved:
                return resolved
        if self.spec.entry == ENTRY_CONSUMER:
            pack = localized_pack(_CONSUMER_TOOL_TITLES, language)
            return pack.get(tool_name, tool_name)
        return tool_name

    def _budget_refusal(self, language: str) -> str:
        pack = localized_pack(_BUDGET_REFUSAL_MESSAGES, language)
        return pack[self.spec.entry]

    @staticmethod
    def _is_cancelled(cancel_check: Callable[[], bool] | None) -> bool:
        return bool(cancel_check is not None and cancel_check())

    def _verify_run_alive(
        self,
        agent_run_store: AgentRunStore | None,
        run: AgentRun | None,
    ) -> AgentRun | None:
        if agent_run_store is None or run is None:
            return run
        latest = agent_run_store.get(run.run_id)
        if latest is None or latest.state != RUNNING or expired(latest):
            raise ChatRunUnavailable("AGENT_RUN_NOT_ACTIVE", "运行已结束、被撤回或已过期", http_status=403)
        return latest

    @staticmethod
    def _record_trace(
        agent_run_store: AgentRunStore | None,
        run: AgentRun | None,
        *,
        started_monotonic: float,
        phase: str,
        status: str,
        tool: str | None = None,
        duration_ms: float | None = None,
        detail: str | None = None,
    ) -> int:
        elapsed_ms = max(0, int((time.monotonic() - started_monotonic) * 1000))
        if agent_run_store is None or run is None:
            return elapsed_ms
        event: dict[str, Any] = {
            "phase": phase,
            "status": status,
            "at": format_stored_time(now_utc()),
            "elapsed_ms": elapsed_ms,
        }
        if tool:
            event["tool"] = tool
        if duration_ms is not None:
            event["duration_ms"] = max(0, int(duration_ms))
        if detail:
            event["detail"] = str(detail)[:64]
        with contextlib.suppress(Exception):
            agent_run_store.record_trace(run.run_id, event)
        return elapsed_ms

    @staticmethod
    def _emit_event(qa_events: Any, qa_id: str, event_type: str, payload: dict[str, Any]) -> None:
        if qa_events is None or not qa_id:
            return
        with contextlib.suppress(Exception):
            qa_events.append(qa_id, event_type, payload)

    def _build_initial_messages(
        self,
        *,
        question: str,
        language: str,
        selected_order: str,
        active_order: str,
        history_messages: Sequence[Mapping[str, Any]],
        conversation_context: Mapping[str, Any] | None,
        attachments: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = [{"role": "system", "content": self.spec.system_prompt}]
        for item in history_messages:
            role = str(item.get("role") or "")
            if role in {"user", "assistant"}:
                messages.append({"role": role, "content": str(item.get("content") or "")})
        if self.spec.entry == ENTRY_OPERATOR:
            user_payload: dict[str, Any] = {
                "question": question,
                "page_selected_order": selected_order,
                "conversation_order": active_order,
                "language": language,
                "current_time": format_stored_time(now_utc()),
                "history_is_previous_observation": True,
            }
            if attachments:
                user_payload["attachments"] = [
                    {
                        "file_id": str(att.get("file_id") or ""),
                        "file_name": str(att.get("file_name") or ""),
                        "extracted_text": str(att.get("extracted_text") or "")[:4000],
                    }
                    for att in attachments
                ]
            messages.append({"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)})
        else:
            context_json = json.dumps(conversation_context or {}, ensure_ascii=False)
            user_content = (
                f"当前问题：{question}\n"
                f"回答语言：{language}\n"
                f"已授权历史（仅作上下文，不是当前事实）：{context_json}"
            )
            messages.append({"role": "user", "content": user_content})
        return messages

    def _validate_and_authorize_tool_call(
        self,
        *,
        definition: ScopedToolDefinition,
        arguments: dict[str, Any],
        exec_ctx: ToolExecutionContext,
        reference_text: str,
        observed_orders: Sequence[str] = (),
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """工具调用前守卫：``TurnGuard`` + ADR-0176 原提问/候选单号校验 + 对象级鉴权。"""
        tool_name = definition.name
        if self.spec.entry == ENTRY_CONSUMER:
            order_no = str(arguments.get("order_no") or "").strip()
            if tool_name in {"orders", "status", "billing"}:
                refusal = self.guard.validate_tool_request(exec_ctx.run, tool_name, order_no)
                if refusal is not None:
                    return arguments, refusal
            if tool_name == "knowledge":
                self.guard.authorize_knowledge(exec_ctx.runtime)
                query = str(arguments.get("query") or "").strip()
                if not query or len(query) > 2000:
                    return arguments, {
                        "status": "refused",
                        "code": "INVALID_QUERY",
                        "message": "请提供具体检索问题",
                    }
                return {"query": query}, None
            if tool_name in {"status", "billing"}:
                if not order_no:
                    return arguments, {
                        "status": "refused",
                        "code": "CONSUMER_ORDER_REQUIRED",
                        "message": "请先确认订单或查询本人最近订单",
                    }
                if not is_order_identifier(order_no):
                    return arguments, {
                        "status": "refused",
                        "code": "CONSUMER_ORDER_REQUIRED",
                        "message": "订单号格式不正确",
                    }
                self.guard.authorize_order(exec_ctx.runtime, order_no)
                return {"order_no": order_no}, None
            if tool_name == "nearby_sites":
                if arguments.keys() - {"limit", "radius_km", "name", "address"}:
                    raise ChatRunUnavailable("SITES_INVALID_QUERY", "含不支持的站场查询条件", http_status=400)
                if "limit" in arguments:
                    limit = arguments["limit"]
                    if type(limit) is not int or not 1 <= limit <= 10:
                        raise ChatRunUnavailable(
                            "SITES_LIMIT_REJECTED", "站场数量须为 1 至 10", http_status=400
                        )
                if "radius_km" in arguments:
                    radius = arguments["radius_km"]
                    if type(radius) not in (int, float) or not 0 < radius <= 200:
                        raise ChatRunUnavailable("SITES_INVALID_QUERY", "查询半径无效", http_status=400)
                for key in ("name", "address"):
                    if key in arguments:
                        value = arguments[key]
                        if (
                            not isinstance(value, str)
                            or len(value) > 80
                            or any(ch in value for ch in _ARGUMENT_FORBIDDEN_CHARS)
                        ):
                            raise ChatRunUnavailable(
                                "SITES_INVALID_QUERY", "站场筛选条件无效", http_status=400
                            )
                location = exec_ctx.caller_location
                if location is None or location.status == STATUS_PERMISSION_NOT_GRANTED:
                    raise ChatRunUnavailable("LOCATION_PERMISSION_REQUIRED", "请先授权定位", http_status=400)
                if not location.granted:
                    raise ChatRunUnavailable("INVALID_LOCATION", "当前位置无效", http_status=400)
                return arguments, None
            if tool_name in {"orders", "support"}:
                return {}, None
            return arguments, None

        # entry == ENTRY_OPERATOR
        if self._question_argument_validator is not None:
            cleaned = self._question_argument_validator(tool_name, arguments, exec_ctx)
        else:
            cleaned = _validate_question_substring_args(tool_name, arguments, reference_text)
            if definition.requires_order and tool_name not in {
                "cpms_order_amount_check",
                "cpms_order_process_stats",
                "cpms_order_settlement_check",
            }:
                candidate = _validate_operator_order_reference(
                    str(cleaned.get("order_no") or ""),
                    reference_text=reference_text,
                    selected_order=exec_ctx.selected_order,
                    active_order=exec_ctx.active_order,
                    bound_order=exec_ctx.bound_order,
                    observed_orders=observed_orders,
                )
                cleaned = {**cleaned, "order_no": candidate}
        if cleaned.get("order_no"):
            self.guard.authorize_order(exec_ctx.runtime, str(cleaned["order_no"]))
        return cleaned, None

    def run(
        self,
        *,
        runtime: Any,
        caller: ScopeContext,
        run: AgentRun | None,
        qa_id: str,
        question: str,
        language: str = "zh",
        selected_order: str = "",
        active_order: str = "",
        history_messages: Sequence[Mapping[str, Any]] = (),
        conversation_context: Mapping[str, Any] | None = None,
        attachments: Sequence[Mapping[str, Any]] = (),
        qa_events: Any = None,
        agent_run_store: AgentRunStore | None = None,
        cancel_check: Callable[[], bool] | None = None,
        emit_run_started: bool = True,
        agent_brief: Mapping[str, Any] | None = None,
        conversation_id: str | None = None,
        turn_no: int | None = None,
        attempt_no: int = 1,
        started_at_iso: str = "",
        history_runs: Sequence[str] = (),
        observed_orders: Sequence[str] = (),
        caller_location: CallerLocation | None = None,
    ) -> RunnerResult:
        """执行完整受控工具循环，实时落轨迹与 SSE 事件，并在交付前做全量权限复核。"""
        started_monotonic = time.monotonic()
        total_usage: dict[str, int] = {}
        tool_records: list[dict[str, Any]] = []
        evidence: dict[str, Any] = {}
        referenced_orders: set[str] = set()
        if selected_order:
            referenced_orders.add(selected_order)
        if conversation_context:
            if conversation_context.get("selected_order"):
                referenced_orders.add(str(conversation_context["selected_order"]))
            for hist_turn in conversation_context.get("history") or ():
                if isinstance(hist_turn, Mapping):
                    for hist_order in hist_turn.get("order_ids") or ():
                        if isinstance(hist_order, str) and hist_order:
                            referenced_orders.add(hist_order)
        used_knowledge = bool(
            conversation_context
            and any(
                isinstance(t, Mapping) and t.get("used_knowledge")
                for t in (conversation_context.get("history") or ())
            )
        )
        bound_order = selected_order if self.spec.entry == ENTRY_CONSUMER else ""
        step_counter = 0
        chunk_counter = 0
        tool_calls_made = 0
        iterations = 0
        budget_exhausted = False
        current_run = run

        # 构造附件 + 提问参考文本，供 ADR-0176 候选单号/子串守卫复用。
        reference_parts = [question]
        for att in attachments:
            extracted = str(att.get("extracted_text") or "").strip()
            if extracted:
                reference_parts.append(extracted)
        reference_text = "\n".join(reference_parts)

        def _finish_cancelled() -> RunnerResult:
            elapsed_ms = self._record_trace(
                agent_run_store,
                current_run,
                started_monotonic=started_monotonic,
                phase="cancelled",
                status="cancelled",
            )
            if agent_run_store is not None and current_run is not None:
                with contextlib.suppress(Exception):
                    agent_run_store.revoke(current_run.run_id, "cancelled_by_caller")
            if qa_events is not None and qa_id:
                with contextlib.suppress(Exception):
                    if not qa_events.has_terminal_event(qa_id):
                        qa_events.append(
                            qa_id, "run_cancelled", {"status": "cancelled", "elapsed_ms": elapsed_ms}
                        )
                    # 先落终态帧再清除 delta，保证终态 seq 严格大于所有已发出的流式序号，不破坏续传游标。
                    if hasattr(qa_events, "purge_streamed_deltas"):
                        qa_events.purge_streamed_deltas(qa_id)
            return RunnerResult(
                status="cancelled",
                answer=None,
                raw_answer="",
                tool_calls_made=tool_calls_made,
                iterations=iterations,
                budget_exhausted=budget_exhausted,
                error_code="RUN_CANCELLED",
                evidence=evidence,
                tool_records=tuple(tool_records),
                usage=total_usage,
                elapsed_ms=elapsed_ms,
                bound_order_no=bound_order,
            )

        def _finish_failed(code: str, *, retryable: bool = False) -> RunnerResult:
            elapsed_ms = self._record_trace(
                agent_run_store,
                current_run,
                started_monotonic=started_monotonic,
                phase="failed",
                status="failed",
                detail=code,
            )
            if agent_run_store is not None and current_run is not None:
                with contextlib.suppress(Exception):
                    if not agent_run_store.fail(current_run.run_id, code):
                        agent_run_store.refuse(current_run.run_id, code)
            if qa_events is not None and qa_id:
                with contextlib.suppress(Exception):
                    if not qa_events.has_terminal_event(qa_id):
                        qa_events.append(
                            qa_id,
                            "run_failed",
                            {
                                "status": "failed",
                                "elapsed_ms": elapsed_ms,
                                "error": {"code": code, "message": code, "retryable": retryable},
                            },
                        )
                    # 先落终态帧再清除 delta，保证终态 seq 严格大于所有已发出的流式序号，不破坏续传游标。
                    if hasattr(qa_events, "purge_streamed_deltas"):
                        qa_events.purge_streamed_deltas(qa_id)
            return RunnerResult(
                status="failed",
                answer=None,
                raw_answer="",
                tool_calls_made=tool_calls_made,
                iterations=iterations,
                budget_exhausted=budget_exhausted,
                error_code=code,
                evidence=evidence,
                tool_records=tuple(tool_records),
                usage=total_usage,
                elapsed_ms=elapsed_ms,
                bound_order_no=bound_order,
            )

        try:
            # 1. 轮次启动前检查取消与 TurnGuard 活性
            if self._is_cancelled(cancel_check):
                return _finish_cancelled()
            self.guard.verify_active(runtime)
            current_run = self._verify_run_alive(agent_run_store, current_run)

            resolved_tools = resolve_tools_for_spec(self.spec)
            allowed_by_name = {item.name: item for item in resolved_tools}
            openai_tools = [item.to_openai_tool() for item in resolved_tools]

            if emit_run_started and qa_events is not None and qa_id:
                self._emit_event(
                    qa_events,
                    qa_id,
                    "run_started",
                    {
                        "qa_id": qa_id,
                        "conversation_id": conversation_id,
                        "turn_no": turn_no,
                        "attempt_no": max(1, int(attempt_no)),
                        "agent": dict(agent_brief) if agent_brief else {"agent_id": self.spec.entry},
                        "started_at": started_at_iso or format_stored_time(now_utc()),
                    },
                )

            messages = self._build_initial_messages(
                question=question,
                language=language,
                selected_order=selected_order,
                active_order=active_order,
                history_messages=history_messages,
                conversation_context=conversation_context,
                attachments=attachments,
            )

            max_tool_calls = (
                min(self.spec.max_steps, MAX_CONSUMER_STEPS)
                if self.spec.entry == ENTRY_CONSUMER
                else MAX_OPERATOR_STEPS * 4
            )
            max_iterations = (
                min(self.spec.max_steps, MAX_CONSUMER_STEPS) + 2
                if self.spec.entry == ENTRY_CONSUMER
                else min(self.spec.max_steps, MAX_OPERATOR_STEPS)
            )
            raw_max_tokens = self.spec.model_options.get("max_tokens")
            configured_max = (
                int(raw_max_tokens)
                if isinstance(raw_max_tokens, int)
                and not isinstance(raw_max_tokens, bool)
                and raw_max_tokens > 0
                else DEFAULT_MAX_OUTPUT_TOKENS
            )
            max_tokens = (
                max(configured_max, MIN_RESPONSES_MAX_OUTPUT_TOKENS)
                if getattr(self.provider, "wire_api", "") == "responses"
                else configured_max
            )
            temperature = self.spec.model_options.get("temperature")
            top_p = self.spec.model_options.get("top_p")
            seed = self.spec.model_options.get("seed")
            stop_sequences = self.spec.model_options.get("stop_sequences")
            reasoning_effort = self.spec.model_options.get("reasoning_effort")

            raw_answer = ""

            def _on_delta(piece: str) -> None:
                nonlocal chunk_counter
                if not piece:
                    return
                if contains_secret(piece, self._secrets):
                    raise ChatRunUnavailable("SECRET_IN_STREAM", "模型输出包含受保护凭据", http_status=403)
                chunk_counter += 1
                elapsed_ms = max(0, int((time.monotonic() - started_monotonic) * 1000))
                self._emit_event(
                    qa_events,
                    qa_id,
                    "message_delta",
                    {"delta": piece, "elapsed_ms": elapsed_ms, "chunk_index": chunk_counter},
                )

            # 2. 有界模型工具循环
            while iterations < max_iterations:
                if self._is_cancelled(cancel_check):
                    return _finish_cancelled()
                self.guard.verify_active(runtime)
                current_run = self._verify_run_alive(agent_run_store, current_run)

                iterations += 1
                step_tools = (
                    openai_tools
                    if (self.spec.entry != ENTRY_CONSUMER or tool_calls_made < max_tool_calls)
                    else []
                )
                step_extra: dict[str, Any] = {}
                if top_p is not None:
                    step_extra["top_p"] = top_p
                if seed is not None:
                    step_extra["seed"] = seed
                if stop_sequences:
                    step_extra["stop_sequences"] = stop_sequences
                turn = self.model_step(
                    provider=self.provider,
                    api_key=self.api_key,
                    messages=messages,
                    tools=step_tools,
                    model=self.spec.model,
                    max_output_tokens=max_tokens,
                    temperature=temperature,
                    reasoning_effort=reasoning_effort,
                    on_delta=_on_delta if (qa_events is not None and qa_id) else None,
                    cancel_check=cancel_check,
                    **step_extra,
                )
                for key, val in turn.usage.items():
                    total_usage[key] = total_usage.get(key, 0) + val

                if turn.finish_reason in {"length", "max_output_tokens", "incomplete"}:
                    raise ChatRunUnavailable(
                        "MODEL_OUTPUT_TRUNCATED",
                        "模型输出达到长度上限被截断，已拒绝交付不完整答复",
                        http_status=502,
                        retryable=True,
                    )

                if not turn.tool_calls:
                    raw_answer = turn.content.strip()
                    break

                # 记录 assistant 工具调用消息
                messages.append(
                    {
                        "role": "assistant",
                        "content": turn.content or "",
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {"name": tc.name, "arguments": tc.arguments_json},
                            }
                            for tc in turn.tool_calls
                        ],
                    }
                )

                budget_blocked_this_turn = False
                for tc in turn.tool_calls:
                    if self._is_cancelled(cancel_check):
                        return _finish_cancelled()

                    # C 端工具调用次数严格封顶 <= 8
                    if self.spec.entry == ENTRY_CONSUMER and tool_calls_made >= max_tool_calls:
                        budget_exhausted = True
                        budget_blocked_this_turn = True
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "content": json.dumps(
                                    {
                                        "status": "refused",
                                        "code": "TOOL_BUDGET_EXHAUSTED",
                                        "message": (
                                            "本轮工具调用次数已达上限，请仅基于已核实证据作答或诚实拒绝"
                                        ),
                                    },
                                    ensure_ascii=False,
                                ),
                            }
                        )
                        continue

                    self.guard.verify_active(runtime)
                    current_run = self._verify_run_alive(agent_run_store, current_run)

                    definition = allowed_by_name.get(tc.name)
                    if definition is None:
                        refusal_payload = {
                            "status": "refused",
                            "code": "TOOL_NOT_ALLOWED",
                            "message": f"工具 {tc.name} 未在当前入口授权白名单内",
                        }
                        tool_calls_made += 1
                        tool_records.append({"tool": tc.name, "arguments": {}, "result": refusal_payload})
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "content": json.dumps(refusal_payload, ensure_ascii=False),
                            }
                        )
                        continue

                    try:
                        parsed_args = tc.parsed_arguments()
                    except ValueError as exc:
                        refusal_payload = {
                            "status": "refused",
                            "code": "INVALID_TOOL_ARGUMENTS",
                            "message": str(exc),
                        }
                        tool_calls_made += 1
                        tool_records.append({"tool": tc.name, "arguments": {}, "result": refusal_payload})
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "content": json.dumps(refusal_payload, ensure_ascii=False),
                            }
                        )
                        continue

                    exec_ctx = ToolExecutionContext(
                        caller=caller,
                        spec=self.spec,
                        run_id=current_run.run_id if current_run is not None else "",
                        qa_id=qa_id,
                        environment=current_run.environment if current_run is not None else "",
                        question=question,
                        language=language,
                        selected_order=selected_order,
                        active_order=active_order,
                        bound_order=bound_order,
                        runtime=runtime,
                        guard=self.guard,
                        attachments=tuple(dict(item) for item in attachments),
                        run=current_run,
                        caller_location=caller_location,
                    )

                    # 工具调用前守卫（含 TurnGuard + ADR-0176 校验）
                    try:
                        validated_args, soft_refusal = self._validate_and_authorize_tool_call(
                            definition=definition,
                            arguments=parsed_args,
                            exec_ctx=exec_ctx,
                            reference_text=reference_text,
                            observed_orders=observed_orders,
                        )
                    except ChatRunUnavailable as exc:
                        if exc.code in {
                            "LOCATION_PERMISSION_REQUIRED",
                            "INVALID_LOCATION",
                            "SITES_INVALID_QUERY",
                            "SITES_LIMIT_REJECTED",
                            "ORDER_NOT_VISIBLE",
                            "CHATFLOW_LIVE_DISABLED",
                            "CONSUMER_ORDER_REQUIRED",
                            "KNOWLEDGE_SELECTION_UNAVAILABLE",
                            "OPERATOR_ORDER_REQUIRED",
                            "OPERATOR_ORDER_NOT_REFERENCED",
                            "OPERATOR_ORDER_CONFLICT",
                            "OPERATOR_TOOL_ARGUMENTS_INVALID",
                            "OPERATOR_TOOL_ARGUMENTS_CHANGED",
                            "OPERATOR_DETAIL_REQUIRED",
                            "OPERATOR_TARIFF_REQUIRED",
                            "OPERATOR_EVIDENCE_MISSING",
                            "CPMS_SCOPE_MISMATCH",
                        }:
                            soft_refusal = {"status": "refused", "code": exc.code, "message": str(exc)}
                            validated_args = parsed_args
                        else:
                            raise

                    if soft_refusal is not None:
                        tool_calls_made += 1
                        step_counter += 1
                        step_id = f"st_{step_counter}"
                        title = self._tool_title(tc.name, language)
                        elapsed_ms = self._record_trace(
                            agent_run_store,
                            current_run,
                            started_monotonic=started_monotonic,
                            phase="tool",
                            status="refused",
                            tool=tc.name,
                            duration_ms=0,
                            detail=str(soft_refusal.get("code") or "refused"),
                        )
                        self._emit_event(
                            qa_events,
                            qa_id,
                            "step_finished",
                            {
                                "step_id": step_id,
                                "node_type": "tool",
                                "node_code": tc.name,
                                "title": title,
                                "status": "failed",
                                "duration_ms": 0,
                                "elapsed_ms": elapsed_ms,
                                "output_summary": _sanitize_summary_text(soft_refusal.get("message")),
                            },
                        )
                        if agent_run_store is not None and current_run is not None:
                            with contextlib.suppress(Exception):
                                agent_run_store.record_tool_summary(
                                    current_run.run_id,
                                    tc.name,
                                    {"拒绝": str(soft_refusal.get("code") or "refused")},
                                )
                        tool_records.append(
                            {"tool": tc.name, "arguments": validated_args, "result": soft_refusal}
                        )
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "content": json.dumps(soft_refusal, ensure_ascii=False),
                            }
                        )
                        continue

                    step_counter += 1
                    step_id = f"st_{step_counter}"
                    title = self._tool_title(tc.name, language)
                    tool_started = time.monotonic()
                    start_elapsed = self._record_trace(
                        agent_run_store,
                        current_run,
                        started_monotonic=started_monotonic,
                        phase="tool",
                        status="running",
                        tool=tc.name,
                    )
                    self._emit_event(
                        qa_events,
                        qa_id,
                        "step_started",
                        {
                            "step_id": step_id,
                            "node_type": "tool",
                            "node_code": tc.name,
                            "title": title,
                            "input_summary": _sanitize_summary_text(
                                ", ".join(f"{k}={v}" for k, v in list(validated_args.items())[:3])
                                if validated_args
                                else None
                            ),
                            "elapsed_ms": start_elapsed,
                        },
                    )

                    tool_calls_made += 1
                    tool_result = self.tool_executor.execute(tc.name, validated_args, context=exec_ctx)
                    duration_ms = max(0, int((time.monotonic() - tool_started) * 1000))

                    # 工具调用后双向守卫（防 TOCTOU 撤权窗口！）
                    if self._is_cancelled(cancel_check):
                        return _finish_cancelled()
                    self.guard.verify_active(runtime)
                    current_run = self._verify_run_alive(agent_run_store, current_run)

                    for oid in tool_result.order_ids:
                        self.guard.authorize_order(runtime, oid)
                        referenced_orders.add(oid)
                    if tool_result.bound_order_no:
                        bound_order = tool_result.bound_order_no
                        referenced_orders.add(bound_order)
                    if tc.name == "knowledge" and tool_result.status != "refused":
                        self.guard.authorize_knowledge(runtime)
                        used_knowledge = True

                    tool_status = (
                        "succeeded" if tool_result.status in {"found", "not_found", "limited"} else "refused"
                    )
                    finish_elapsed = self._record_trace(
                        agent_run_store,
                        current_run,
                        started_monotonic=started_monotonic,
                        phase="tool",
                        status=tool_status,
                        tool=tc.name,
                        duration_ms=duration_ms,
                        detail=tool_result.refusal_code or None,
                    )
                    self._emit_event(
                        qa_events,
                        qa_id,
                        "step_finished",
                        {
                            "step_id": step_id,
                            "node_type": "tool",
                            "node_code": tc.name,
                            "title": title,
                            "status": "succeeded" if tool_status == "succeeded" else "failed",
                            "duration_ms": duration_ms,
                            "elapsed_ms": finish_elapsed,
                            "output_summary": _sanitize_summary_text(
                                tool_result.refusal_code or tool_result.status
                            ),
                        },
                    )
                    if agent_run_store is not None and current_run is not None:
                        summary = dict(tool_result.summary_fields)
                        if not summary:
                            summary = {"状态": tool_result.status}
                        with contextlib.suppress(Exception):
                            agent_run_store.record_tool_summary(current_run.run_id, tc.name, summary)

                    if tool_result.evidence_entry is not None:
                        evidence[tc.name] = dict(tool_result.evidence_entry)
                    tool_records.append(
                        {
                            "tool": tc.name,
                            "arguments": validated_args,
                            "result": dict(tool_result.payload),
                        }
                    )

                    serialized_payload = json.dumps(tool_result.payload, ensure_ascii=False)
                    if len(serialized_payload) > MAX_TOOL_RESULT_CHARS:
                        serialized_payload = serialized_payload[:MAX_TOOL_RESULT_CHARS]
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": serialized_payload,
                        }
                    )

                if budget_blocked_this_turn:
                    # 工具预算已经触顶且模型仍尝试越界调工具：不再继续盲循环，诚实拒绝。
                    break

            if not raw_answer:
                budget_exhausted = True
                raw_answer = self._budget_refusal(language)

            # 3. 交付前终局守卫、确定性校验与渲染（无多余二次模型审查）
            if self._is_cancelled(cancel_check):
                return _finish_cancelled()
            if contains_secret(raw_answer, self._secrets):
                raise ChatRunUnavailable("SECRET_IN_ANSWER", "最终回答包含受保护凭据", http_status=403)
            self.guard.verify_active(runtime)
            current_run = self._verify_run_alive(agent_run_store, current_run)

            conv_ctx = dict(conversation_context or {})
            if selected_order and not conv_ctx.get("selected_order"):
                conv_ctx["selected_order"] = selected_order
            evidence_context: dict[str, Any] = {
                "mode": "native",
                "entry": self.spec.entry,
                "conversation": conv_ctx,
                "calls": list(tool_records),
                "evidence": evidence,
                "attachments": [dict(item) for item in attachments],
                "bound_order": bound_order,
                "budget_exhausted": budget_exhausted,
            }
            self.guard.authorize_evidence(
                runtime,
                evidence_context,
                referenced_orders=sorted(referenced_orders),
                used_knowledge=used_knowledge,
            )

            final_ctx = ToolExecutionContext(
                caller=caller,
                spec=self.spec,
                run_id=current_run.run_id if current_run is not None else "",
                qa_id=qa_id,
                environment=current_run.environment if current_run is not None else "",
                question=question,
                language=language,
                selected_order=selected_order,
                active_order=active_order,
                bound_order=bound_order,
                runtime=runtime,
                guard=self.guard,
                attachments=tuple(dict(item) for item in attachments),
                run=current_run,
                caller_location=caller_location,
            )
            if self._deterministic_verifier is not None:
                self._deterministic_verifier(raw_answer, evidence_context, final_ctx)

            if self.answer_renderer is not None:
                rendered = self.answer_renderer(
                    raw_answer,
                    evidence_context,
                    language=language,
                    question=question,
                )
            else:
                rendered = {
                    "blocks": [{"kind": "text", "text": raw_answer}],
                    "citations": [],
                    "retrieval_status": "found" if used_knowledge else "not_found",
                }

            # 交付落库前最后一次活性核验
            if self._is_cancelled(cancel_check):
                return _finish_cancelled()
            self.guard.verify_active(runtime)
            current_run = self._verify_run_alive(agent_run_store, current_run)

            delivery_mode = "budget_refused" if budget_exhausted else "diagnosis"
            if agent_run_store is not None and current_run is not None:
                snapshot_payload: dict[str, Any] = {
                    "answer": raw_answer,
                    "entry": self.spec.entry,
                    "trial": bool(self.guard.is_trial),
                    "evidence": evidence,
                    "evidence_index": [{"tool": name} for name in evidence],
                    "attachments": [dict(item) for item in attachments],
                    "calls": list(tool_records),
                    "language": language,
                    "delivery_mode": delivery_mode,
                    "budget_exhausted": budget_exhausted,
                    "rendered_result": rendered,
                    "agent_spec_fingerprint": self.spec.fingerprint(),
                    "history_runs": list(history_runs),
                }
                if not agent_run_store.complete(
                    current_run.run_id,
                    snapshot=snapshot_payload,
                    actual_node_id=NATIVE_NODE_ID,
                    node_build=NATIVE_NODE_BUILD,
                ):
                    raise ChatRunUnavailable("AGENT_RUN_NOT_ACTIVE", "运行结果无法落库", http_status=403)
                verdict, _ = agent_run_store.complete_loop(
                    current_run.run_id,
                    observed_agent_version=current_run.expected_agent_version,
                    actual_node_id=NATIVE_NODE_ID,
                )
                if verdict not in {"completed", "already_completed"}:
                    raise ChatRunUnavailable("AGENT_RUN_NOT_ACTIVE", "运行终局被拒绝", http_status=403)

            elapsed_ms = self._record_trace(
                agent_run_store,
                current_run,
                started_monotonic=started_monotonic,
                phase="completed",
                status="succeeded",
                detail="budget_exhausted" if budget_exhausted else None,
            )

            citations = list((rendered or {}).get("citations") or [])
            if qa_events is not None and qa_id:
                closing_events: list[tuple[str, dict[str, Any]]] = []
                final_text = "\n\n".join(
                    str(b.get("text") or "")
                    for b in (rendered or {}).get("blocks", [])
                    if isinstance(b, Mapping) and b.get("kind") == "text"
                )
                with contextlib.suppress(Exception):
                    if (
                        qa_events.has_delta_events(qa_id)
                        and qa_events.streamed_text(qa_id).strip() != final_text.strip()
                    ):
                        closing_events.append(
                            (
                                "message_replace",
                                {
                                    "delivery_mode": delivery_mode,
                                    "blocks": list((rendered or {}).get("blocks") or []),
                                    "notice": "已按终局核验结果更新最终回答内容。",
                                },
                            )
                        )
                if citations:
                    closing_events.append(("citations", {"citations": citations}))
                closing_events.append(
                    (
                        "message_done",
                        {
                            "status": "completed",
                            "elapsed_ms": elapsed_ms,
                            "delivery_mode": delivery_mode,
                            "reasoning_duration_ms": elapsed_ms,
                            "step_count": step_counter,
                            "citation_count": len(citations),
                            "result": rendered,
                        },
                    )
                )
                with contextlib.suppress(Exception):
                    qa_events.append_many(qa_id, closing_events)

            return RunnerResult(
                status="completed",
                answer=rendered,
                raw_answer=raw_answer,
                tool_calls_made=tool_calls_made,
                iterations=iterations,
                budget_exhausted=budget_exhausted,
                delivery_mode=delivery_mode,
                error_code=None,
                evidence=evidence,
                tool_records=tuple(tool_records),
                usage=total_usage,
                elapsed_ms=elapsed_ms,
                bound_order_no=bound_order,
            )
        except ModelRequestError as exc:
            if exc.reason == "cancelled":
                return _finish_cancelled()
            code = (
                "MODEL_QUOTA_EXHAUSTED"
                if exc.reason == "quota_exhausted"
                else "MODEL_AUTH_REJECTED"
                if exc.reason == "auth_rejected"
                else "MODEL_UNAVAILABLE"
            )
            return _finish_failed(code, retryable=exc.retryable)
        except ChatRunUnavailable as exc:
            return _finish_failed(exc.code, retryable=exc.retryable)
        except Exception:  # noqa: BLE001 - 任何未预期异常必须收敛为终态，绝不静默逃逸
            return _finish_failed("NATIVE_AGENT_FAILED", retryable=False)


__all__ = [
    "MAX_REMOTE_TOOL_RESPONSE_BYTES",
    "MAX_TOOL_RESULT_CHARS",
    "HttpRemoteToolClient",
    "RemoteToolClient",
    "RemoteToolExecutor",
    "RunnerResult",
    "ScopedAgentRunner",
    "ScopedToolExecutor",
    "SignedRemoteToolExecutor",
    "ToolExecutionContext",
    "ToolExecutionResult",
]
