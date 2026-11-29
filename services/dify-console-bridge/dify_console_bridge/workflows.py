"""Dify 控制台原生管家预览工作流编排（旧发布/旧试运行流程已按 ADR-0375 退役）。"""

from __future__ import annotations

import contextlib
import re
import time as _time_module
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from aiops_diagnostics.common import order_reference
from aiops_diagnostics.common.http_auth import ConsoleSession
from aiops_diagnostics.identity.order_identity import is_order_identifier

from .client import RequestFn, _request
from .config import (
    MAX_TRIAL_RESULT_TEXT,
    NATIVE_POLL_SECONDS,
    NATIVE_TASK_PREFIX,
    NATIVE_TIMEOUT_SECONDS,
    TRIAL_PATH,
    TRIAL_TERMINAL_STATUSES,
    ConsolePublishError,
    _Rejected,
    app_id_from_referer,
)


def _trial_report_text(answer: Mapping[str, Any], status_text: str) -> str:
    """把网关的结果压成一段**运营能读**的文字。"""
    if status_text not in TRIAL_TERMINAL_STATUSES:
        return f"试运行进行中（{status_text}）"
    if status_text != "completed":
        reason = str(answer.get("error_message") or "").strip()
        code = str(answer.get("error_code") or "").strip()
        text = f"试运行结束，状态：{status_text}"
        if reason:
            text += f"：{reason}"
        if code:
            text += f"（{code}）"
        return text[:MAX_TRIAL_RESULT_TEXT]
    result = answer.get("result")
    report = result.get("report") if isinstance(result, Mapping) else None
    if not isinstance(report, Mapping):
        return "试运行完成，但结果里没有可读的报告"
    summary = str(report.get("summary") or "").strip()
    if report.get("callback_version") == 6 and summary:
        return summary
    root_cause = str(report.get("root_cause") or "").strip()
    parts = [part for part in (summary, root_cause) if part]
    text = " ／ ".join(parts) or "试运行完成，报告为空"
    evidence = report.get("evidence_ids")
    if isinstance(evidence, list) and evidence:
        text += f"（证据 {len(evidence)} 条：{', '.join(str(item) for item in evidence[:5])}）"
    failed = report.get("failed_sources")
    if isinstance(failed, list) and failed:
        text += f"（未取到的数据源：{', '.join(str(item) for item in failed[:5])}）"
    return text[:MAX_TRIAL_RESULT_TEXT]


def _native_session(handler: Any, *, request_fn: RequestFn = _request):
    if not handler.settings.trial_key or not handler.settings.login_proxy_url:
        raise _Rejected(404, "管家预览尚未启用")
    session, referer = handler._check_browser_request()
    app_id = app_id_from_referer(referer, console_origin=handler.settings.console_origin)
    code, app = request_fn(
        handler.settings.dify_base_url + "/console/api/apps/" + app_id,
        headers=session.dify_headers(),
        timeout=handler.settings.timeout,
    )
    if code != 200 or not isinstance(app, dict) or app.get("id") != app_id:
        raise _Rejected(403, "当前会话无权预览此应用")
    return session, app_id


def _native_gateway(
    handler: Any, session: ConsoleSession, path: str, *, body=None, request_fn: RequestFn = _request
):
    return request_fn(
        handler.settings.gateway_base_url + TRIAL_PATH + path,
        method="POST" if body is not None else "GET",
        headers={
            "Authorization": "Bearer " + handler.settings.trial_key,
            "X-AIOps-Console-Session": session.access_token,
            "Content-Type": "application/json",
        },
        body=body,
        timeout=handler.settings.timeout,
    )


def _native_refusal(answer: Any) -> dict[str, Any]:
    error = answer.get("error", {}) if isinstance(answer, dict) else {}
    code = str(error.get("code") or "OPERATOR_PREVIEW_UNAVAILABLE")
    if code.startswith("OPERATOR_TRIAL_LOGIN") or code == "OPERATOR_TRIAL_IDENTITY_MISMATCH":
        message = "公司登录已失效或无法核验，请重新登录后重试"
    elif code in {"ORDER_NOT_FOUND", "CPMS_SCOPE_MISMATCH", "OPERATOR_TRIAL_SCOPE_MISMATCH"}:
        message = "订单不存在或不在当前账号可见范围内"
    elif code == "OPERATOR_SITE_SCOPE_REQUIRED":
        message = "当前账号未分配可诊断场站，请联系公司管理员分配或切换账号"
    elif code == "CHAT_ROUTE_RETRACTED":
        message = "管家节点路线已撤回，请联系管理员恢复"
    else:
        message = "管家预览未完成，请联系管理员核对节点与授权"
    return {"event": "error", "code": code, "message": message}


def _native_order(query: str) -> str:
    if not order_reference.names_order(query):
        return ""
    candidates = order_reference.order_candidates(query)
    unsafe = (item for item in candidates if any(c.isdigit() for c in item))
    if any(not is_order_identifier(item) for item in unsafe):
        raise _Rejected(400, "订单号包含不支持的字符，请只提供一个完整有效的订单号")
    if not candidates:
        return ""
    if len(candidates) != 1:
        raise _Rejected(400, "请在本条消息中填写一个明确订单号；暂不支持“上一个订单”")
    return candidates[0]


def _native_preview(
    handler: Any,
    *,
    request_fn: RequestFn = _request,
    native_gateway_fn: Callable[..., tuple[int, Any]] | None = None,
    poll_seconds: float = NATIVE_POLL_SECONDS,
    timeout_seconds: float = NATIVE_TIMEOUT_SECONDS,
) -> None:
    gateway_fn = native_gateway_fn or (
        lambda h, s, p, **kw: _native_gateway(h, s, p, request_fn=request_fn, **kw)
    )
    session, app_id = _native_session(handler, request_fn=request_fn)
    payload = handler._read_bounded_json(
        65536,
        frozenset(
            {"app_id", "query", "pre_prompt", "tools", "response_mode", "conversation_id", "files", "inputs"}
        ),
    )
    if (
        payload.pop("response_mode", "streaming") != "streaming"
        or payload.pop("files", []) != []
        or payload.pop("inputs", {}) != {}
    ):
        raise _Rejected(400, "管家预览暂不接受文件和变量，请移除后重试")
    conversation_id = payload.pop("conversation_id", "") or ""
    if not isinstance(conversation_id, str) or (
        conversation_id and not re.fullmatch(r"conv_[a-f0-9]{32}", conversation_id)
    ):
        raise _Rejected(400, "预览会话无效，请新建会话")
    if payload.get("app_id") != app_id:
        raise _Rejected(403, "应用与当前页面不一致")
    query = payload.get("query")
    prompt, tools = payload.get("pre_prompt"), payload.get("tools")
    if (
        not isinstance(query, str)
        or not 0 < len(query) <= 4000
        or not isinstance(prompt, str)
        or not 0 < len(prompt) <= 8000
        or not isinstance(tools, list)
        or len(tools) > 32
    ):
        raise _Rejected(400, "预览问题、提示词或工具配置无效")
    order = ""
    http_status, answer = gateway_fn(
        handler,
        session,
        "",
        body={
            "app_id": app_id,
            "order_no": order,
            "question": query,
            "operator_preview": {"pre_prompt": prompt, "tools": tools},
            **({"conversation_id": conversation_id} if conversation_id else {}),
        },
    )
    trial_id = answer.get("trial_id") if isinstance(answer, dict) else None
    if http_status != 200 or not isinstance(trial_id, str) or not re.fullmatch(r"qa_[a-zA-Z0-9]+", trial_id):
        error = _native_refusal(answer)
        handler._json(http_status if 400 <= http_status < 500 else 502, error)
        return
    returned_conversation = answer.get("conversation_id")
    if not isinstance(returned_conversation, str) or not re.fullmatch(
        r"conv_[a-f0-9]{32}", returned_conversation
    ):
        with contextlib.suppress(ConsolePublishError):
            gateway_fn(handler, session, "/" + trial_id + "/cancel", body={"app_id": app_id})
        handler._json(
            502, {"code": "OPERATOR_PREVIEW_VERSION_MISMATCH", "message": "预览服务版本不匹配，请联系管理员"}
        )
        return
    message_id = str(uuid.uuid4())
    common = {
        "id": message_id,
        "message_id": message_id,
        "conversation_id": returned_conversation,
        "task_id": NATIVE_TASK_PREFIX + trial_id,
        "created_at": int(_time_module.time()),
    }
    finished = False
    try:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("X-Accel-Buffering", "no")
        handler.end_headers()
        handler._sse({**common, "event": "message", "answer": ""})
        handler._sse(
            {
                **common,
                "event": "agent_thought",
                "position": 1,
                "thought": "",
                "tool": "",
                "tool_input": "",
                "observation": "",
                "message_files": [],
            }
        )
        deadline = _time_module.monotonic() + timeout_seconds
        last_progress = None
        while _time_module.monotonic() < deadline:
            http_status, result = gateway_fn(handler, session, "/" + trial_id)
            if http_status != 200 or not isinstance(result, dict):
                handler._sse(_native_refusal(result))
                return
            if result.get("status") in TRIAL_TERMINAL_STATUSES:
                if result["status"] == "completed":
                    if last_progress is not None:
                        handler._sse(
                            {
                                **common,
                                "id": message_id + "-answer",
                                "event": "agent_thought",
                                "position": 2,
                                "thought": "",
                                "tool": "",
                                "tool_input": "",
                                "observation": "",
                                "message_files": [],
                            }
                        )
                    handler._sse(
                        {
                            **common,
                            "event": "message",
                            "answer": "Java 节点试用（模型由节点平台配置）\n\n"
                            + _trial_report_text(result, "completed"),
                        }
                    )
                    handler._sse({**common, "event": "message_end", "metadata": {}})
                else:
                    handler._sse(
                        {
                            "event": "error",
                            "code": result.get("error_code") or "OPERATOR_PREVIEW_FAILED",
                            "message": _trial_report_text(result, result["status"]),
                        }
                    )
                finished = True
                return
            progress = result.get("progress") or {}
            phase = progress.get("phase")
            label = {
                "queued": "等待执行",
                "dispatch": "正在生成并按需取证",
                "tool": "正在查询业务记录",
                "generating": "正在整理回答",
                "review": "正在核对回答与证据",
                "resample": "正在重新生成回答",
            }.get(phase)
            elapsed = progress.get("elapsed_ms")
            if label and isinstance(elapsed, int) and elapsed >= 0:
                current = (phase, elapsed // 5000)
                if current != last_progress:
                    handler._sse(
                        {
                            **common,
                            "event": "agent_thought",
                            "position": 1,
                            "thought": f"执行进度：{label}（已用时 {elapsed // 1000} 秒）",
                            "tool": "",
                            "tool_input": "",
                            "observation": "",
                            "message_files": [],
                        }
                    )
                    last_progress = current
            handler.wfile.write(b": waiting\n\n")
            handler.wfile.flush()
            _time_module.sleep(poll_seconds)
        handler._sse(
            {"event": "error", "code": "OPERATOR_PREVIEW_TIMEOUT", "message": "预览超时，任务已请求取消"}
        )
    except ConsolePublishError:
        with contextlib.suppress(OSError):
            handler._sse(
                {
                    "event": "error",
                    "code": "OPERATOR_PREVIEW_UNAVAILABLE",
                    "message": "预览结果读取失败，任务已请求取消",
                }
            )
    except OSError:
        pass
    finally:
        handler.close_connection = True
        if not finished:
            try:
                cancelled, _ = gateway_fn(
                    handler, session, "/" + trial_id + "/cancel", body={"app_id": app_id}
                )
                if cancelled != 200:
                    handler.log_message("operator preview cancellation refused: %s", cancelled)
            except ConsolePublishError:
                handler.log_message("operator preview cancellation could not be confirmed")


def _native_cancel(
    handler: Any,
    *,
    request_fn: RequestFn = _request,
    native_gateway_fn: Callable[..., tuple[int, Any]] | None = None,
) -> None:
    gateway_fn = native_gateway_fn or (
        lambda h, s, p, **kw: _native_gateway(h, s, p, request_fn=request_fn, **kw)
    )
    session, app_id = _native_session(handler, request_fn=request_fn)
    payload = handler._read_bounded_json(4096, frozenset({"task_id"}))
    task_id = payload.get("task_id")
    if not isinstance(task_id, str) or not re.fullmatch(r"aiops_qa_[a-zA-Z0-9]+", task_id):
        raise _Rejected(400, "预览任务无效")
    http_status, answer = gateway_fn(
        handler, session, "/" + task_id.removeprefix(NATIVE_TASK_PREFIX) + "/cancel", body={"app_id": app_id}
    )
    handler._json(http_status, {"result": "success"} if http_status == 200 else _native_refusal(answer))
