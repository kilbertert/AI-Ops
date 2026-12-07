"""签名媒体资源代理与活性复核服务（`/v1/media`）。

从 `gateway_runtime.GatewayRuntime.serve_media` 拆出，将多层嵌套闭包拆分为独立的
活性校验与按租户拉取函数，明确区分四类签名来源：
- `knowledge_delegation` 委派检索媒体
- `consumer:` C 端正式服务运行产物媒体
- 经 ``MediaGrantHandler`` 协议按前缀注册的扩展媒体
  （如 ``onboarding`` 注册的 ``dify-candidate:`` 候选草稿媒体，ADR-0384）
- 已发布 Agent 版本 / `dify:` 知识检索媒体
"""

from __future__ import annotations

import threading
from typing import Any, Protocol

from aiops_diagnostics.execution.agent_runs import scope_from_json
from aiops_diagnostics.identity.order_visibility import tenant_matches
from aiops_diagnostics.knowledge.knowledge_retrieval import (
    KbServiceClient,
    KnowledgeSearchUnavailable,
    MediaAccessDenied,
    MediaGrant,
    MediaProxy,
    MediaResponse,
)
from aiops_diagnostics.publication.agent_serviceability import live_version


class MediaGrantHandler(Protocol):
    """按 ``grant.agent_version`` 前缀注册的扩展媒体活性复核与拉取协议（ADR-0384）。"""

    def is_active(self, runtime: Any, grant: MediaGrant) -> bool: ...

    def fetch(
        self,
        runtime: Any,
        grant: MediaGrant,
        *,
        range_header: str | None = None,
    ) -> bytes | MediaResponse: ...


_MEDIA_HANDLER_LOCK = threading.RLock()
_MEDIA_GRANT_HANDLERS: dict[str, MediaGrantHandler] = {}


def _runtime_handler_map(runtime: Any) -> dict[str, MediaGrantHandler] | None:
    """仅读取实例自有 ``__dict__`` 中的注册表，避免触发测试替身 ``__getattr__``。"""
    if runtime is None:
        return None
    try:
        inst_dict = object.__getattribute__(runtime, "__dict__")
    except AttributeError:
        return None
    handlers = inst_dict.get("media_grant_handlers") if isinstance(inst_dict, dict) else None
    return handlers if isinstance(handlers, dict) else None


def register_media_grant_handler(
    prefix: str,
    handler: MediaGrantHandler,
    *,
    runtime: Any | None = None,
) -> None:
    """按前缀注册签名媒体处理器；传 ``runtime`` 时优先绑定在该运行时实例。"""
    if not isinstance(prefix, str) or not prefix:
        raise ValueError("media grant handler prefix must be a non-empty string")
    if runtime is not None:
        handlers = _runtime_handler_map(runtime)
        if handlers is None:
            handlers = {}
            runtime.media_grant_handlers = handlers
        handlers[prefix] = handler
        return
    with _MEDIA_HANDLER_LOCK:
        _MEDIA_GRANT_HANDLERS[prefix] = handler


def unregister_media_grant_handler(prefix: str, *, runtime: Any | None = None) -> None:
    """注销已注册的媒体前缀处理器（用于装配清理与单测隔离）。"""
    if runtime is not None:
        handlers = _runtime_handler_map(runtime)
        if handlers is not None:
            handlers.pop(prefix, None)
        return
    with _MEDIA_HANDLER_LOCK:
        _MEDIA_GRANT_HANDLERS.pop(prefix, None)


def _find_media_grant_handler(runtime: Any, agent_version: str) -> MediaGrantHandler | None:
    """优先匹配运行时级注册表，其次匹配进程级注册表（最长前缀优先）。"""
    runtime_handlers = _runtime_handler_map(runtime)
    if runtime_handlers is not None:
        for prefix in sorted(runtime_handlers, key=len, reverse=True):
            if agent_version.startswith(prefix):
                return runtime_handlers[prefix]
    with _MEDIA_HANDLER_LOCK:
        snapshot = list(_MEDIA_GRANT_HANDLERS.items())
    for prefix, handler in sorted(snapshot, key=lambda item: len(item[0]), reverse=True):
        if agent_version.startswith(prefix):
            return handler
    return None


def _is_delegation_media_active(runtime: Any, grant: MediaGrant) -> bool:
    from aiops_diagnostics.knowledge import knowledge_delegation

    try:
        knowledge_delegation.media_active(runtime.gateway_settings, grant)
        return True
    except (ValueError, OSError, RuntimeError):
        return False


def _consumer_media_app(runtime: Any, grant: MediaGrant) -> str | None:
    """只有本轮已授权、可交付的客户端答复能为素材背书。"""
    from aiops_diagnostics.common.scalar_rules import now_utc
    from aiops_diagnostics.consumer.native_readback import native_run_readback_allowed
    from aiops_diagnostics.execution.agent_runs import OPERATION_CONSUMER_NATIVE

    try:
        if grant.expires_at <= now_utc() or runtime.agent_run_store is None:
            return None
        run = runtime.agent_run_store.by_qa(grant.session_id or "")
        if run is None or run.operation != OPERATION_CONSUMER_NATIVE or run.order_no:
            return None
        caller = scope_from_json(run.scope_json)
        if not tenant_matches(caller.effective_tenant_id, grant.tenant_id):
            return None
        qa = runtime.store.get_assistant_question(run.qa_id, run.scope_fingerprint)
        if not qa or qa["status"] != "completed":
            return None
        latest = native_run_readback_allowed(runtime, caller, qa)
        if latest.run_id != run.run_id:
            return None
        blocks = latest.snapshot["rendered_result"]["blocks"]
        if any(block.get("media", {}).get("resource_id") == grant.resource_id for block in blocks):
            return latest.publication_app_id
    except Exception:
        # Missing or unreadable authorization evidence never releases media bytes.
        return None
    return None


def _is_published_agent_media_active(runtime: Any, grant: MediaGrant) -> bool:
    if runtime.agent_store is None:
        return False
    agent_id, _, version_part = str(grant.agent_version).partition("#v")
    if not agent_id or not version_part.isdigit():
        return str(grant.agent_version).startswith("dify:")
    try:
        published = runtime.agent_store.get(agent_id, grant.tenant_id)
        version = runtime.agent_store.version(agent_id, grant.tenant_id, int(version_part))
        current = runtime.agent_store.version(agent_id, grant.tenant_id, published.published_version)
    except Exception:
        return False
    if live_version(published) is None:
        return False
    signed_kbs = tuple(version.snapshot.get("knowledge_base_ids") or ())
    current_kbs = tuple(current.snapshot.get("knowledge_base_ids") or ())
    return grant.knowledge_base_id in signed_kbs and grant.knowledge_base_id in current_kbs


def is_media_grant_active(runtime: Any, grant: MediaGrant) -> bool:
    """复核签发媒体链接的代理/委派/试运行在读取时刻是否仍然有效。"""
    from aiops_diagnostics.knowledge import knowledge_delegation

    if grant.agent_version.startswith(knowledge_delegation.MEDIA_PREFIX):
        return _is_delegation_media_active(runtime, grant)
    if grant.agent_version.startswith("consumer:"):
        return bool(_consumer_media_app(runtime, grant))
    handler = _find_media_grant_handler(runtime, grant.agent_version)
    if handler is not None:
        return handler.is_active(runtime, grant)
    return _is_published_agent_media_active(runtime, grant)


def fetch_media_for_tenant(
    runtime: Any,
    grant: MediaGrant,
    *,
    range_header: str | None = None,
) -> bytes | MediaResponse:
    """按 grant 所属租户与来源路径拉取媒体字节，并在拉取后复核活性。"""
    from aiops_diagnostics.knowledge import knowledge_delegation

    if getattr(runtime.gateway_settings, "knowledge_delegation_file", ""):
        from aiops_diagnostics.knowledge.delegated_knowledge_client import for_application

        app_id = _consumer_media_app(runtime, grant) if grant.agent_version.startswith("consumer:") else None
        if not app_id:
            raise MediaAccessDenied("delegated media requires current consumer run")
        bound = for_application(runtime, grant.tenant_id, app_id)
        body = bound.fetch_media(grant, range_header=range_header)
        if not is_media_grant_active(runtime, grant):
            raise MediaAccessDenied("consumer media is no longer active")
        return body

    if grant.agent_version.startswith(knowledge_delegation.MEDIA_PREFIX):
        try:
            scope = knowledge_delegation.media_active(runtime.gateway_settings, grant)
            body = knowledge_delegation._client(runtime.gateway_settings, scope).fetch_media(
                grant,
                range_header=range_header,
                include_response=True,
                max_bytes=32 * 1024 * 1024,
            )
            knowledge_delegation.media_active(runtime.gateway_settings, grant)
            return body
        except knowledge_delegation.DelegationRefused as exc:
            raise MediaAccessDenied("knowledge delegation revoked") from exc

    if not grant.agent_version.startswith("consumer:"):
        handler = _find_media_grant_handler(runtime, grant.agent_version)
        if handler is not None:
            return handler.fetch(runtime, grant, range_header=range_header)

    client = runtime.kb_search_client
    bound: Any = client.for_tenant(grant.tenant_id) if hasattr(client, "for_tenant") else client

    body = (
        bound.fetch_media(grant, range_header=range_header, include_response=True)
        if isinstance(bound, KbServiceClient)
        else bound.fetch_media(grant)
        if range_header is None
        else bound.fetch_media(grant, range_header=range_header)
    )
    # WF01 素材取回期间可能撤回或过期，读取前的检查不能覆盖这段等待。
    if grant.agent_version.startswith("consumer:") and not is_media_grant_active(runtime, grant):
        raise MediaAccessDenied("consumer media is no longer active")
    return body


def serve_media(
    runtime: Any,
    signed_id: str,
    *,
    range_header: str | None = None,
) -> MediaResponse | None:
    """服务签名媒体请求；未配置媒体面时返回 ``None``（由 API 层转统一 404）。"""
    if runtime.media_signer is None or (
        runtime.kb_search_client is None
        and not getattr(runtime.gateway_settings, "knowledge_delegation_file", "")
    ):
        return None

    if runtime._media_proxy is None:
        runtime._media_proxy = MediaProxy(
            runtime.media_signer,
            lambda grant, *, range_header=None: fetch_media_for_tenant(
                runtime, grant, range_header=range_header
            ),
        )

    try:
        return runtime._media_proxy.serve_signed(
            signed_id,
            range_header=range_header,
            is_active=lambda grant: is_media_grant_active(runtime, grant),
        )
    except KnowledgeSearchUnavailable:
        return MediaResponse(503, {"Cache-Control": "no-store"}, b"")
