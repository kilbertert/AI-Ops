"""受控模型请求原语：一次性结构化请求与双协议 Function Calling 工具循环单步（ADR-0385）。

全部出站请求统一复用 ``common/bounded_http.py``（纯标准库 ``urllib.request``，零重依赖），
不启动子进程或后台线程；所有传输/鉴权/额度/解码故障统一映射为受限 ``ModelRequestError``，
绝不把上游原始正文或模型 API Key 带入日志与页面。
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aiops_diagnostics.common.bounded_http import (
    INVALID_BODY,
    TRANSPORT_EXCEPTIONS,
    ErrorMapping,
    HttpFailure,
    RequestSpec,
    bearer_auth_header,
    join_url,
    json_body,
    open_response,
    raise_transport_failure,
    read_body,
    request_json,
)
from aiops_diagnostics.common.config import AgentSettings, ProviderConfig
from aiops_diagnostics.common.private_files import (
    PrivatePathError,
    validate_private_directory,
    validate_private_file,
)

#: 工具循环单步非流式响应字节上限（512 KiB）。
MAX_TOOL_RESPONSE_BYTES = 524_288
#: 工具循环单步流式 SSE 累计读取字节上限（2 MiB）。
MAX_TOOL_STREAM_BYTES = 2 * 1024 * 1024
_VALID_REASONING_EFFORTS = frozenset({"none", "minimal", "low", "medium", "high"})


def resolve_provider_api_key(
    settings: AgentSettings,
    *,
    provider: ProviderConfig | None = None,
    key_slot: str | None = None,
) -> str:
    selected = provider or settings.select_provider(None)
    settings.validate()
    if selected.api_key_env:
        value = os.getenv(selected.api_key_env, "").strip()
        if value:
            return value
    if settings.api_key_file:
        configured_path = Path(settings.api_key_file).expanduser()
        if configured_path.is_symlink():
            raise RuntimeError(f"模型 API key 文件不得是符号链接: {configured_path}")
        key_path = configured_path.resolve()
    else:
        effective_slot = key_slot or selected.resolved_key_slot()
        configured_dir = Path(settings.key_dir).expanduser()
        if configured_dir.is_symlink():
            raise RuntimeError(f"模型 key slot 目录不得是符号链接: {configured_dir}")
        key_dir = configured_dir.resolve()
        try:
            validate_private_directory(key_dir)
        except PrivatePathError as exc:
            raise RuntimeError(str(exc)) from exc
        key_path = key_dir / f"{effective_slot}.key"
    if key_path.is_symlink() or not key_path.is_file():
        raise RuntimeError(
            f"模型 API key 不存在: slot={settings.key_slot}; 请设置 {settings.api_key_env} 或受限 key 文件"
        )
    try:
        validate_private_directory(key_path.parent)
        validate_private_file(key_path)
    except PrivatePathError as exc:
        raise RuntimeError(str(exc)) from exc
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(key_path, flags)
    except OSError as exc:
        raise RuntimeError(f"模型 API key 文件无法安全打开: {key_path}") from exc
    try:
        with os.fdopen(descriptor, encoding="utf-8") as key_file:
            descriptor = -1
            value = key_file.read().strip()
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if not value:
        raise RuntimeError(f"模型 API key 文件为空: {key_path}")
    return value


class ModelRequestError(RuntimeError):
    """仅携带受限原因与状态，不能把上游正文或凭据带到日志/页面。"""

    def __init__(self, reason, http_status=None):
        self.reason = reason
        self.http_status = http_status
        self.retryable = reason not in {"quota_exhausted", "auth_rejected", "cancelled"}
        super().__init__(f"model request failed: reason={reason} http_status={http_status}")


@dataclass(frozen=True, slots=True)
class ToolCall:
    """模型在单轮对话中提议的一次受控工具调用。"""

    id: str
    name: str
    arguments_json: str

    def parsed_arguments(self) -> dict[str, Any]:
        raw = self.arguments_json.strip() or "{}"
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("tool call arguments must be valid JSON") from exc
        if not isinstance(parsed, dict):
            raise ValueError("tool call arguments must be a JSON object")
        return parsed


@dataclass(frozen=True, slots=True)
class ModelTurnResult:
    """单轮模型推理结果（自然语言增量文本与/或工具调用列表）。"""

    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    finish_reason: str = "stop"
    usage: dict[str, int] = field(default_factory=dict)


def _unavailable(failure):
    # 兼容已实测的供应商403文案；403/429状态本身都不等于欠费。
    quota = {"insufficient_quota", "insufficient_user_quota"}
    if (
        failure.code in quota
        or failure.error_type in quota
        or (failure.status == 403 and "用户额度不足" in failure.detail)
    ):
        reason = "quota_exhausted"
    elif failure.kind == "auth_rejected":
        reason = "auth_rejected"
    elif failure.status == 429:
        reason = "rate_limited"
    elif failure.kind == "unavailable":
        reason = "transport_unavailable"
    elif failure.kind in {"invalid_body", "invalid_envelope"}:
        reason = "invalid_response"
    else:
        reason = "upstream_error"
    return ModelRequestError(reason, failure.status)


_ERROR_MAPPING = ErrorMapping(_unavailable, _unavailable, _unavailable, _unavailable, _unavailable)


def structured_request(
    *, provider, api_key, messages, name, schema, max_output_tokens=1024, reasoning_effort=None
):
    schema = {"name": name, "schema": schema, "strict": True}
    if provider.wire_api == "responses":
        path = "/responses"
        payload = {
            "model": provider.model,
            "input": messages,
            "max_output_tokens": max_output_tokens,
            "text": {"format": {"type": "json_schema", **schema}},
            "stream": False,
            "store": False,
        }
    elif provider.wire_api == "chat":
        path = "/chat/completions"
        payload = {
            "model": provider.model,
            "messages": messages,
            "max_tokens": max_output_tokens,
            "response_format": {"type": "json_schema", "json_schema": schema},
            "stream": False,
        }
    else:
        raise ValueError("unsupported model transport")
    if reasoning_effort is not None:
        if reasoning_effort not in _VALID_REASONING_EFFORTS:
            raise ValueError("unsupported reasoning effort")
        if provider.wire_api == "responses":
            payload["reasoning"] = {"effort": reasoning_effort}
        else:
            payload["reasoning_effort"] = reasoning_effort
    body = request_json(
        RequestSpec(
            url=join_url(provider.base_url, path),
            method="POST",
            headers={"Authorization": bearer_auth_header(api_key), "Content-Type": "application/json"},
            body=json_body(payload),
            timeout=20,
            max_read_bytes=65536,
            follow_redirects=False,
        ),
        mapping=_ERROR_MAPPING,
    )
    try:
        if path == "/responses":
            if body.get("status") != "completed":
                raise ValueError("incomplete model response")
            if any(item["type"] not in {"reasoning", "message"} for item in body["output"]):
                raise ValueError("unexpected model output")
            parts = [part for item in body["output"] if item["type"] == "message" for part in item["content"]]
            if len(parts) != 1 or parts[0]["type"] != "output_text":
                raise ValueError("invalid model response text")
            raw = parts[0]["text"]
        else:
            (choice,) = body["choices"]
            if (
                choice["finish_reason"] != "stop"
                or choice["message"].get("tool_calls")
                or choice["message"].get("refusal")
            ):
                raise ValueError("incomplete model response")
            raw = choice["message"]["content"]
        return json.loads(raw)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("invalid model response") from exc


def _extract_usage(raw: object) -> dict[str, int]:
    if not isinstance(raw, Mapping):
        return {}
    usage: dict[str, int] = {}
    prompt = raw.get("prompt_tokens", raw.get("input_tokens"))
    completion = raw.get("completion_tokens", raw.get("output_tokens"))
    total = raw.get("total_tokens")
    if isinstance(prompt, int) and not isinstance(prompt, bool) and prompt >= 0:
        usage["prompt_tokens"] = prompt
    if isinstance(completion, int) and not isinstance(completion, bool) and completion >= 0:
        usage["completion_tokens"] = completion
    if isinstance(total, int) and not isinstance(total, bool) and total >= 0:
        usage["total_tokens"] = total
    elif "prompt_tokens" in usage and "completion_tokens" in usage:
        usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
    return usage


def _to_responses_tools(tools: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    for item in tools:
        if item.get("type") == "function" and isinstance(item.get("function"), Mapping):
            fn = item["function"]
            converted.append(
                {
                    "type": "function",
                    "name": str(fn["name"]),
                    "description": str(fn.get("description") or ""),
                    "parameters": dict(fn.get("parameters") or {"type": "object", "properties": {}}),
                }
            )
        else:
            converted.append(dict(item))
    return converted


def _to_responses_input(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for msg in messages:
        role = str(msg.get("role") or "")
        if role == "tool":
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": str(msg.get("tool_call_id") or ""),
                    "output": str(msg.get("content") or ""),
                }
            )
            continue
        if role == "assistant" and msg.get("tool_calls"):
            text = str(msg.get("content") or "")
            if text:
                items.append({"role": "assistant", "content": text})
            for tc in msg["tool_calls"]:
                fn = tc.get("function") if isinstance(tc, Mapping) else None
                if isinstance(fn, Mapping):
                    items.append(
                        {
                            "type": "function_call",
                            "call_id": str(tc.get("id") or ""),
                            "name": str(fn.get("name") or ""),
                            "arguments": str(fn.get("arguments") or "{}"),
                        }
                    )
            continue
        items.append({"role": role, "content": str(msg.get("content") or "")})
    return items


def _parse_chat_completion_body(body: Mapping[str, Any]) -> ModelTurnResult:
    try:
        choices = body["choices"]
        if not isinstance(choices, list) or not choices:
            raise KeyError("choices")
        choice = choices[0]
        message = choice["message"]
        if message.get("refusal"):
            raise ModelRequestError("invalid_response")
        content = message.get("content")
        if content is None:
            content = ""
        elif not isinstance(content, str):
            raise TypeError("content must be str")
        tool_calls: list[ToolCall] = []
        raw_calls = message.get("tool_calls") or []
        if not isinstance(raw_calls, list):
            raise TypeError("tool_calls must be list")
        for idx, raw_call in enumerate(raw_calls):
            fn = raw_call["function"]
            call_id = str(raw_call.get("id") or f"call_{idx}")
            name = str(fn["name"])
            args = fn.get("arguments")
            arguments_json = (
                args
                if isinstance(args, str)
                else json.dumps(args, ensure_ascii=False)
                if isinstance(args, Mapping)
                else "{}"
            )
            tool_calls.append(ToolCall(id=call_id, name=name, arguments_json=arguments_json))
        finish_reason = str(choice.get("finish_reason") or ("tool_calls" if tool_calls else "stop"))
        return ModelTurnResult(
            content=content,
            tool_calls=tuple(tool_calls),
            finish_reason=finish_reason,
            usage=_extract_usage(body.get("usage")),
        )
    except ModelRequestError:
        raise
    except (KeyError, TypeError, AttributeError) as exc:
        raise ModelRequestError("invalid_response") from exc


def _parse_responses_body(body: Mapping[str, Any]) -> ModelTurnResult:
    try:
        status = body.get("status")
        if status not in {"completed", "incomplete"}:
            raise ModelRequestError("invalid_response")
        output = body["output"]
        if not isinstance(output, list):
            raise TypeError("output must be list")
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for idx, item in enumerate(output):
            item_type = item.get("type")
            if item_type == "message":
                for part in item.get("content") or ():
                    if isinstance(part, Mapping) and part.get("type") == "output_text":
                        text_parts.append(str(part.get("text") or ""))
            elif item_type == "function_call":
                call_id = str(item.get("call_id") or item.get("id") or f"call_{idx}")
                name = str(item["name"])
                raw_args = item.get("arguments")
                args_json = (
                    raw_args
                    if isinstance(raw_args, str)
                    else json.dumps(raw_args, ensure_ascii=False)
                    if isinstance(raw_args, Mapping)
                    else "{}"
                )
                tool_calls.append(ToolCall(id=call_id, name=name, arguments_json=args_json))
        finish_reason = "length" if status == "incomplete" else ("tool_calls" if tool_calls else "stop")
        return ModelTurnResult(
            content="".join(text_parts),
            tool_calls=tuple(tool_calls),
            finish_reason=finish_reason,
            usage=_extract_usage(body.get("usage")),
        )
    except ModelRequestError:
        raise
    except (KeyError, TypeError, AttributeError) as exc:
        raise ModelRequestError("invalid_response") from exc


def _stream_chat_completion(
    response: Any,
    *,
    on_delta: Callable[[str], None] | None,
    cancel_check: Callable[[], bool] | None,
) -> ModelTurnResult:
    content_parts: list[str] = []
    tool_acc: dict[int, dict[str, str]] = {}
    finish_reason = "stop"
    usage: dict[str, int] = {}
    total_bytes = 0

    for raw_line in response:
        if cancel_check is not None and cancel_check():
            raise ModelRequestError("cancelled")
        total_bytes += len(raw_line)
        if total_bytes > MAX_TOOL_STREAM_BYTES:
            raise ModelRequestError("invalid_response")
        try:
            line = raw_line.decode("utf-8").strip()
        except UnicodeDecodeError as exc:
            raise _unavailable(HttpFailure(INVALID_BODY, detail="UnicodeDecodeError", cause=exc)) from exc
        if not line or line.startswith(":") or not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            if data == "[DONE]":
                break
            continue
        try:
            chunk = json.loads(data)
        except json.JSONDecodeError as exc:
            raise _unavailable(HttpFailure(INVALID_BODY, detail="JSONDecodeError", cause=exc)) from exc
        if not isinstance(chunk, Mapping):
            raise ModelRequestError("invalid_response")
        if chunk.get("usage"):
            usage = _extract_usage(chunk.get("usage"))
        choices = chunk.get("choices")
        if not isinstance(choices, list) or not choices:
            continue
        choice = choices[0]
        if not isinstance(choice, Mapping):
            continue
        if choice.get("finish_reason"):
            finish_reason = str(choice["finish_reason"])
        delta = choice.get("delta")
        if not isinstance(delta, Mapping):
            continue
        piece = delta.get("content")
        if isinstance(piece, str) and piece:
            content_parts.append(piece)
            if on_delta is not None:
                on_delta(piece)
        raw_tcs = delta.get("tool_calls")
        if isinstance(raw_tcs, list):
            for fallback_idx, tc_delta in enumerate(raw_tcs):
                if not isinstance(tc_delta, Mapping):
                    continue
                idx = tc_delta.get("index", fallback_idx)
                if not isinstance(idx, int):
                    idx = fallback_idx
                slot = tool_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if tc_delta.get("id"):
                    slot["id"] = str(tc_delta["id"])
                fn = tc_delta.get("function")
                if isinstance(fn, Mapping):
                    if fn.get("name"):
                        slot["name"] += str(fn["name"])
                    if fn.get("arguments"):
                        slot["arguments"] += str(fn["arguments"])

    tool_calls = tuple(
        ToolCall(
            id=slot["id"] or f"call_{idx}",
            name=slot["name"],
            arguments_json=slot["arguments"] or "{}",
        )
        for idx, slot in sorted(tool_acc.items())
        if slot["name"]
    )
    if tool_calls and finish_reason == "stop":
        finish_reason = "tool_calls"
    return ModelTurnResult(
        content="".join(content_parts),
        tool_calls=tool_calls,
        finish_reason=finish_reason,
        usage=usage,
    )


def _stream_responses(
    response: Any,
    *,
    on_delta: Callable[[str], None] | None,
    cancel_check: Callable[[], bool] | None,
) -> ModelTurnResult:
    content_parts: list[str] = []
    tool_acc: dict[str, dict[str, str]] = {}
    tool_order: list[str] = []
    finish_reason = "stop"
    usage: dict[str, int] = {}
    total_bytes = 0

    for raw_line in response:
        if cancel_check is not None and cancel_check():
            raise ModelRequestError("cancelled")
        total_bytes += len(raw_line)
        if total_bytes > MAX_TOOL_STREAM_BYTES:
            raise ModelRequestError("invalid_response")
        try:
            line = raw_line.decode("utf-8").strip()
        except UnicodeDecodeError as exc:
            raise _unavailable(HttpFailure(INVALID_BODY, detail="UnicodeDecodeError", cause=exc)) from exc
        if not line or line.startswith(":") or not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            if data == "[DONE]":
                break
            continue
        try:
            event = json.loads(data)
        except json.JSONDecodeError as exc:
            raise _unavailable(HttpFailure(INVALID_BODY, detail="JSONDecodeError", cause=exc)) from exc
        if not isinstance(event, Mapping):
            raise ModelRequestError("invalid_response")
        event_type = str(event.get("type") or "")
        if event_type == "response.output_text.delta":
            piece = event.get("delta")
            if isinstance(piece, str) and piece:
                content_parts.append(piece)
                if on_delta is not None:
                    on_delta(piece)
        elif event_type == "response.output_item.added":
            item = event.get("item")
            if isinstance(item, Mapping) and item.get("type") == "function_call":
                key = str(item.get("id") or item.get("call_id") or f"call_{len(tool_order)}")
                if key not in tool_acc:
                    tool_order.append(key)
                    tool_acc[key] = {
                        "id": str(item.get("call_id") or key),
                        "name": str(item.get("name") or ""),
                        "arguments": str(item.get("arguments") or ""),
                    }
        elif event_type == "response.function_call_arguments.delta":
            key = str(event.get("item_id") or event.get("call_id") or "")
            if key in tool_acc and isinstance(event.get("delta"), str):
                tool_acc[key]["arguments"] += event["delta"]
        elif event_type == "response.function_call_arguments.done":
            key = str(event.get("item_id") or event.get("call_id") or "")
            if key in tool_acc and isinstance(event.get("arguments"), str):
                tool_acc[key]["arguments"] = event["arguments"]
        elif event_type == "response.completed":
            resp_obj = event.get("response")
            if isinstance(resp_obj, Mapping):
                usage = _extract_usage(resp_obj.get("usage"))
                if resp_obj.get("status") == "incomplete":
                    finish_reason = "length"
                if not content_parts and not tool_acc and isinstance(resp_obj.get("output"), list):
                    parsed = _parse_responses_body(resp_obj)
                    if parsed.content and on_delta is not None:
                        on_delta(parsed.content)
                    return parsed
        elif event_type == "response.incomplete":
            resp_obj = event.get("response")
            if isinstance(resp_obj, Mapping):
                usage = _extract_usage(resp_obj.get("usage"))
            finish_reason = "length"
        elif event_type in {"response.failed", "error"}:
            raise ModelRequestError("upstream_error")

    tool_calls = tuple(
        ToolCall(
            id=tool_acc[key]["id"] or f"call_{idx}",
            name=tool_acc[key]["name"],
            arguments_json=tool_acc[key]["arguments"] or "{}",
        )
        for idx, key in enumerate(tool_order)
        if tool_acc[key]["name"]
    )
    if tool_calls and finish_reason == "stop":
        finish_reason = "tool_calls"
    return ModelTurnResult(
        content="".join(content_parts),
        tool_calls=tool_calls,
        finish_reason=finish_reason,
        usage=usage,
    )


def chat_tool_step(
    *,
    provider: ProviderConfig,
    api_key: str,
    messages: Sequence[Mapping[str, Any]],
    tools: Sequence[Mapping[str, Any]] = (),
    model: str | None = None,
    max_output_tokens: int = 2048,
    temperature: float | None = None,
    top_p: float | None = None,
    seed: int | None = None,
    stop_sequences: Sequence[str] | None = None,
    reasoning_effort: str | None = None,
    timeout: float = 60.0,
    on_delta: Callable[[str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> ModelTurnResult:
    """执行一次受控 Function Calling 模型请求（支持 ``chat``/``responses``、流式与取消）。"""
    if cancel_check is not None and cancel_check():
        raise ModelRequestError("cancelled")

    effective_model = (model or provider.model or "").strip()
    if not effective_model:
        raise ValueError("model name is required")
    if reasoning_effort is not None and reasoning_effort not in _VALID_REASONING_EFFORTS:
        raise ValueError("unsupported reasoning effort")

    streaming = on_delta is not None
    if provider.wire_api == "chat":
        path = "/chat/completions"
        payload: dict[str, Any] = {
            "model": effective_model,
            "messages": [dict(m) for m in messages],
            "max_tokens": max_output_tokens,
            "stream": streaming,
        }
        if tools:
            payload["tools"] = [dict(t) for t in tools]
            payload["tool_choice"] = "auto"
        if temperature is not None:
            payload["temperature"] = temperature
        if top_p is not None:
            payload["top_p"] = top_p
        if seed is not None:
            payload["seed"] = seed
        if stop_sequences:
            payload["stop"] = list(stop_sequences)
        if reasoning_effort is not None:
            payload["reasoning_effort"] = reasoning_effort
    elif provider.wire_api == "responses":
        path = "/responses"
        payload = {
            "model": effective_model,
            "input": _to_responses_input(messages),
            "max_output_tokens": max_output_tokens,
            "stream": streaming,
            "store": False,
        }
        if tools:
            payload["tools"] = _to_responses_tools(tools)
            payload["tool_choice"] = "auto"
        if temperature is not None:
            payload["temperature"] = temperature
        if top_p is not None:
            payload["top_p"] = top_p
        if reasoning_effort is not None:
            payload["reasoning"] = {"effort": reasoning_effort}
    else:
        raise ValueError("unsupported model transport")

    spec = RequestSpec(
        url=join_url(provider.base_url, path),
        method="POST",
        headers={
            "Authorization": bearer_auth_header(api_key),
            "Content-Type": "application/json",
            **({"Accept": "text/event-stream"} if streaming else {}),
        },
        body=json_body(payload),
        timeout=timeout,
        max_read_bytes=MAX_TOOL_RESPONSE_BYTES,
        follow_redirects=False,
    )

    if not streaming:
        body = request_json(spec, mapping=_ERROR_MAPPING)
        if not isinstance(body, Mapping):
            raise ModelRequestError("invalid_response")
        return (
            _parse_responses_body(body)
            if provider.wire_api == "responses"
            else _parse_chat_completion_body(body)
        )

    try:
        with open_response(spec) as response:
            headers = getattr(response, "headers", None)
            content_type = (
                str(headers.get("Content-Type") or "").lower()
                if headers is not None and hasattr(headers, "get")
                else ""
            )
            if "application/json" in content_type:
                raw_bytes = read_body(response, max_read_bytes=MAX_TOOL_RESPONSE_BYTES)
                if len(raw_bytes) > MAX_TOOL_RESPONSE_BYTES:
                    raise ModelRequestError("invalid_response")
                try:
                    parsed_body = json.loads(raw_bytes.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise _unavailable(
                        HttpFailure(INVALID_BODY, detail=exc.__class__.__name__, cause=exc)
                    ) from exc
                if not isinstance(parsed_body, Mapping):
                    raise ModelRequestError("invalid_response")
                result = (
                    _parse_responses_body(parsed_body)
                    if provider.wire_api == "responses"
                    else _parse_chat_completion_body(parsed_body)
                )
                if result.content and on_delta is not None:
                    on_delta(result.content)
                return result
            if provider.wire_api == "responses":
                return _stream_responses(response, on_delta=on_delta, cancel_check=cancel_check)
            return _stream_chat_completion(response, on_delta=on_delta, cancel_check=cancel_check)
    except ModelRequestError:
        raise
    except TRANSPORT_EXCEPTIONS as exc:
        raise_transport_failure(exc, mapping=_ERROR_MAPPING)
        raise  # unreachable


#: 兼容命名别名（与 P3 架构映射文档保持一致）。
tool_turn_request = chat_tool_step


__all__ = [
    "MAX_TOOL_RESPONSE_BYTES",
    "MAX_TOOL_STREAM_BYTES",
    "ModelRequestError",
    "ModelTurnResult",
    "ToolCall",
    "chat_tool_step",
    "resolve_provider_api_key",
    "structured_request",
    "tool_turn_request",
]
