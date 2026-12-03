"""容器内跨环境受管应用标准 Store 批处理执行器（ADR-0380）。

设计目标：
1. 彻底取代原宿主机 `host_release_agent.py` 跨进程降权裸写客户机 SQLite 的双轨实现；
2. 由控制面经钉扎 SSH 触发客户机运行中容器内的 `aiops-admin environment-app-bundle`，
   通过有界 stdin JSON 传递冻结快照并复用标准 Store 契约：
   - `AgentStore` / `AgentConfig`（`agents`、`agent_versions`）
   - `ChatRouteBindingStore`（`chat_route_bindings` 乐观锁发布/撤回/恢复）
   - `SelfServiceStore`（经 `aiops_diagnostics.dify` 公开门面导入，`operator_apps`）
   - `KnowledgeGrants`（`consumer_knowledge_grants`）
   - `AgentRunStore` / `DifyRunStore`（渠道观测证据）
3. 写入前强制校验目标 `gateway.db` 已存在并执行 `gateway_schema.ensure(db_path)`，
   消除跨 Schema 版本盲写风险，且保持返回字段与原 `cmd_app_*` 100% 兼容。
"""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
from dataclasses import asdict
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from aiops_diagnostics.common.endpoint_policy import canonical_gateway_url
from aiops_diagnostics.common.i18n import SUPPORTED_LANGUAGES
from aiops_diagnostics.common.private_files import PrivatePathError, validate_private_file, write_private_text
from aiops_diagnostics.common.scalar_rules import REFERENCE_PATTERN
from aiops_diagnostics.consumer import consumer_publication
from aiops_diagnostics.consumer.knowledge_access import KnowledgeGrants
from aiops_diagnostics.dify import (
    SCENARIO_CONSUMER,
    SCENARIO_OPERATOR,
    WORKFLOW_ID_PATTERN,
    DifyRunStore,
    SelfServiceStore,
    SetupConflict,
    load_workflow_key,
)
from aiops_diagnostics.execution import (
    chat_execution,
    execution_manifest,
    node_capabilities,
    node_publication,
)
from aiops_diagnostics.execution.agent_runs import AgentRunConfig, AgentRunStore
from aiops_diagnostics.execution.chat_route_bindings import (
    ENGINE_DIFY,
    ENGINE_NATIVE,
    ENGINE_NODE,
    ChatRouteBindingStore,
    RouteBindingError,
)
from aiops_diagnostics.execution.operator_run_logs import read_tenant_runs
from aiops_diagnostics.gateway import gateway_db, gateway_schema
from aiops_diagnostics.identity.scope_context import DataScope, ScopeContext, SubjectRecord
from aiops_diagnostics.publication.agent_lifecycle import (
    SAFE_ID,
    Agent,
    AgentConfig,
    AgentConflict,
    AgentNotFound,
    AgentStore,
)
from aiops_diagnostics.publication.agent_spec import AgentSpec, AgentSpecError, default_consumer_tools
from aiops_diagnostics.publication.shortcut_lifecycle import (
    ShortcutConflict,
    ShortcutError,
    ShortcutForbidden,
    ShortcutManager,
    ShortcutStore,
    ShortcutValidationError,
)

APP_BUNDLE_SCHEMA = "aiops-app-bundle/1"
MAX_BUNDLE_BYTES = 512 * 1024

SUPPORTED_SUBCMDS = frozenset(
    {
        "app-shortcuts",
        "app-state",
        "app-publish",
        "app-publish-native",
        "app-rollback-engine",
        "app-restore-native",
        "app-promote-native",
        "app-versions",
        "app-change-version",
        "app-knowledge-grant",
        "app-run-logs",
    }
)

_ENV_RE = re.compile(r"^[a-z0-9](?:[a-z0-9_-]{0,30}[a-z0-9])?$")
_APP_ID_RE = re.compile(r"^(?:[a-f0-9-]{36}|native-(?:operator|consumer)-[a-z0-9_-]{1,64})$")
_SCENARIO_BY_ENTRY: dict[str, str] = {
    "operator": SCENARIO_OPERATOR,
    "consumer": SCENARIO_CONSUMER,
}


class _ReadonlyRunStore:
    """面向 `app-run-logs` 的物理只读 SQLite 句柄（`?mode=ro`，绝不触发 schema 写检查）。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _connection(self):
        return gateway_db.connection(self.path, readonly=True)


class AppBundleError(ValueError):
    """容器内受管应用 bundle 契约校验或前置条件拒绝异常（消息为稳定错误码）。"""


class _BundleRollback(Exception):
    """内部控制流异常：用于触发单事务 LEASE 回滚并返回结构化冲突/拒绝响应。"""

    def __init__(self, response: dict[str, Any]) -> None:
        super().__init__(str(response.get("conflict") or response.get("refused") or "ROLLBACK"))
        self.response = response


def validate_environment(environment: Any) -> str:
    if not isinstance(environment, str) or not _ENV_RE.fullmatch(environment):
        raise AppBundleError("INVALID_ENVIRONMENT")
    return environment


def validate_app_id(app_id: Any, *, error_code: str = "INVALID_APP_ID") -> str:
    if not isinstance(app_id, str) or not _APP_ID_RE.fullmatch(app_id):
        raise AppBundleError(error_code)
    return app_id


def _require_entry(entry: Any, *, error_code: str) -> tuple[str, str]:
    if not isinstance(entry, str) or entry not in _SCENARIO_BY_ENTRY:
        raise AppBundleError(error_code)
    return entry, _SCENARIO_BY_ENTRY[entry]


def _require_str(payload: dict[str, Any], key: str, *, error_code: str, allow_empty: bool = False) -> str:
    raw = payload.get(key)
    if raw is None:
        if allow_empty:
            return ""
        raise AppBundleError(error_code)
    if not isinstance(raw, str):
        raise AppBundleError(error_code)
    if not allow_empty and not raw:
        raise AppBundleError(error_code)
    return raw


def _require_int(value: Any, *, error_code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise AppBundleError(error_code)
    return value


def _read_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    loaded = json.loads(path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}


def _resolve_gateway_db(var_root: Path, env: str) -> Path:
    db_path = var_root / f"aiops-access-{env}" / "gateway" / "gateway.db"
    if not db_path.is_file():
        raise AppBundleError("GATEWAY_DB_MISSING")
    gateway_schema.ensure(db_path)
    return db_path


def _str_tuple(raw: Any, fallback: tuple[str, ...]) -> tuple[str, ...]:
    if isinstance(raw, (list, tuple)):
        return tuple(str(item) for item in raw)
    return fallback


def _build_agent_config(
    entry: str,
    raw: Any,
    *,
    existing: AgentConfig | None = None,
) -> AgentConfig:
    data = raw if isinstance(raw, dict) else {}
    default_type = "operations" if entry == "operator" else "customer"
    default_contract = "diagnosis-v1" if entry == "operator" else "blocks-v1"
    default_model = (existing.model if existing and existing.model else "") or "deepseek-v4-1-flash-261017"
    raw_prompt = data.get("prompt", existing.prompt if existing else "")
    raw_opening = data.get("opening_statement", existing.opening_statement if existing else "")
    return AgentConfig(
        agent_type=str(data.get("agent_type") or (existing.agent_type if existing else "") or default_type),
        prompt="" if raw_prompt is None else str(raw_prompt),
        knowledge_base_ids=_str_tuple(
            data.get("knowledge_base_ids"),
            existing.knowledge_base_ids if existing else (),
        ),
        model=str(data.get("model") or default_model),
        output_contract=str(
            data.get("output_contract") or (existing.output_contract if existing else "") or default_contract
        ),
        opening_questions=_str_tuple(
            data.get("opening_questions"),
            existing.opening_questions if existing else (),
        ),
        quick_commands=_str_tuple(
            data.get("quick_commands"),
            existing.quick_commands if existing else (),
        ),
        opening_statement="" if raw_opening is None else str(raw_opening),
        suggested_questions=_str_tuple(
            data.get("suggested_questions"),
            existing.suggested_questions if existing else (),
        ),
        allowed_tools=_str_tuple(
            data.get("allowed_tools"),
            existing.allowed_tools if existing else (),
        ),
    )


def _parse_targets(raw: Any, *, error_code: str) -> dict[str, Any]:
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            raise AppBundleError(error_code) from exc
        if isinstance(parsed, dict):
            return parsed
    raise AppBundleError(error_code)


def _handle_app_state(payload: dict[str, Any], *, etc_root: Path, var_root: Path) -> dict[str, Any]:
    env = validate_environment(payload.get("environment"))
    tenant_id = _require_str(payload, "tenant_id", error_code="INVALID_APP_QUERY")
    app_id = validate_app_id(payload.get("app_id"), error_code="INVALID_APP_QUERY")
    entry, scenario = _require_entry(payload.get("entry"), error_code="INVALID_APP_QUERY")

    runtime_dir = etc_root / f"aiops-access-{env}" / "runtime"
    op_manifest = _read_json_dict(runtime_dir / "operator-manifest.json") if entry == "operator" else {}
    consumer_targets = _read_json_dict(runtime_dir / "consumer-targets.json") if entry == "consumer" else {}

    db_path = _resolve_gateway_db(var_root, env)
    self_service = SelfServiceStore(db_path)
    routes = ChatRouteBindingStore(db_path)
    agents = AgentStore(db_path)
    grants = KnowledgeGrants(db_path)

    app_row = self_service.app(app_id)
    route_binding = routes.get(env, tenant_id, entry, scenario)
    snapshot: dict[str, Any] | None = None
    if route_binding is not None:
        with contextlib.suppress(AgentNotFound):
            snapshot = agents.version(
                route_binding.agent_id, tenant_id, route_binding.agent_version_no
            ).snapshot

    granted_ids = sorted(grants.granted(tenant_id, env))
    observed = False
    try:
        if entry == "operator":
            observed = AgentRunStore(db_path).has_succeeded_for_tenant(tenant_id)
        else:
            observed = DifyRunStore(db_path).has_succeeded_for_tenant(tenant_id)
    except Exception:  # noqa: BLE001 - fail-closed：观测表不可读按未接入处理
        observed = False

    extra = {}
    if entry == "operator":
        caps = None
        expected_node_id = ""
        with contextlib.suppress(OSError, ValueError, TypeError):
            agent_runs_cfg = _read_json_dict(runtime_dir / "agent-runs.json")
            expected_node_id = str(agent_runs_cfg.get("expected_node_id") or "").strip()
        with gateway_db.connection(db_path, readonly=True) as conn:
            try:
                if expected_node_id:
                    row = conn.execute(
                        "SELECT node_id, body, observed_at FROM execution_node_capabilities "
                        "WHERE environment=? AND node_id=? LIMIT 1",
                        (env, expected_node_id),
                    ).fetchone()
                else:
                    row = conn.execute(
                        "SELECT node_id, body, observed_at FROM execution_node_capabilities "
                        "WHERE environment=? ORDER BY observed_at DESC, node_id LIMIT 1",
                        (env,),
                    ).fetchone()
            except sqlite3.OperationalError as exc:
                if "no such table" not in str(exc):
                    raise
                row = None
        if row:
            try:
                body = json.loads(row[1])
            except (ValueError, TypeError):
                body = None
            if isinstance(body, dict):
                caps = {key: body.get(key) for key in ("tools_sha256", "tool_contract", "schemas")}
                caps.update(node_id=row[0], observed_at=row[2])
        extra["node_capabilities"] = caps
        extra["native_operator_publish_contract"] = 1

    if entry == "consumer":
        extra["checks_native_consumer_publish"] = True
        extra["native_consumer_publish_contract"] = 2
        extra["preserves_dify_workflow_key_ref"] = True
    return {
        **extra,
        "native_route_maintenance_contract": 2,
        "native_route_promotion_contract": 1,
        "ok": True,
        "environment": env,
        "app": app_row,
        "route": asdict(route_binding) if route_binding is not None else None,
        "snapshot": snapshot,
        "granted_knowledge_base_ids": granted_ids,
        "operator_manifest_template": op_manifest,
        "consumer_targets": consumer_targets,
        "channel_observed": observed,
    }


def _check_consumer_spec(existing_app, snapshot, targets, env, tenant_id, workspace_id):
    """app-state 后可撤权或改上限；在版本/路由写事务里以客户机现行登记为准。"""
    if not existing_app or (existing_app["environment"], existing_app["workspace_id"]) != (env, workspace_id):
        raise _BundleRollback({"ok": False, "refused": "SETUP_APP_CONFLICT"})
    try:
        spec = AgentSpec.from_dict(snapshot["agent_spec"])
    except AgentSpecError as exc:
        raise AppBundleError("AGENT_SPEC_INVALID") from exc
    settings = snapshot.get("consumer_service")
    content = spec.content_snapshot
    if (
        spec.entry != "consumer"
        or not isinstance(settings, dict)
        or not isinstance(content, dict)
        or settings.get("content") != content
        or (content.get("tenant_id"), content.get("environment")) != (tenant_id, env)
        or list(spec.knowledge_base_ids) != settings.get("knowledge_base_ids")
        or list(spec.knowledge_base_ids) != targets.get("knowledge_base_ids")
        or spec.allowed_tools
        != default_consumer_tools(
            live_order_status=spec.live_order_status, live_billing_record=spec.live_billing_record
        )
    ):
        raise AppBundleError("AGENT_SPEC_INVALID")
    for flag in ("live_order_status", "live_billing_record"):
        if settings.get(flag) is not getattr(spec, flag) or (
            settings[flag] and targets.get(flag) is not True
        ):
            raise AppBundleError("AGENT_SPEC_INVALID")


def _check_consumer_access(conn, existing_app, snapshot, targets, env, tenant_id, *, require_app_kb):
    current = _parse_targets(existing_app["targets_json"], error_code="INVALID_APP_PUBLISH")
    settings = snapshot.get("consumer_service") or {}
    if not isinstance(settings, dict):
        raise AppBundleError("INVALID_APP_PUBLISH")
    if any(
        (targets.get(flag) is True or settings.get(flag) is True) and current.get(flag) is not True
        for flag in ("live_order_status", "live_billing_record")
    ):
        raise _BundleRollback({"ok": False, "conflict": "SETUP_ROUTE_CHANGED"})

    selected_ids = settings.get("knowledge_base_ids", [])
    if not isinstance(selected_ids, list) or not all(isinstance(k, str) for k in selected_ids):
        raise AppBundleError("INVALID_APP_PUBLISH")
    if require_app_kb:
        app_ids = current.get("knowledge_base_ids")
        if (
            not isinstance(app_ids, list)
            or any(not isinstance(k, str) or not SAFE_ID.fullmatch(k) for k in app_ids)
            or len(set(app_ids)) != len(app_ids)
            or not set(selected_ids).issubset(app_ids)
        ):
            raise _BundleRollback({"ok": False, "refused": "CONSUMER_FLOW_INVALID"})
    if selected_ids:
        granted = {
            r[0]
            for r in conn.execute(
                "SELECT knowledge_base_id FROM consumer_knowledge_grants "
                "WHERE tenant_id=? AND environment=? AND revoked_at IS NULL",
                (tenant_id, env),
            )
        }
        if not set(selected_ids) <= granted:
            raise _BundleRollback({"ok": False, "refused": "CONSUMER_FLOW_INVALID"})


def _check_history_ceiling(etc_root, settings, app, frozen):
    """恢复的是当时的内容，不是当时的权限；目标登记与部署的静态清单同时生效。"""
    limits = [_parse_targets(app["targets_json"], error_code="INVALID_APP_VERSION_CHANGE")]
    fixed = etc_root / f"aiops-access-{app['environment']}" / "runtime" / "consumer-targets.json"
    paths = {fixed} if fixed.exists() or fixed.is_symlink() else set()
    if settings.consumer_publication_targets_file:
        paths.add(Path(settings.consumer_publication_targets_file))
    for path in paths:
        try:
            validate_private_file(path)
            doc = _read_json_dict(path)
            if "targets" in doc or "schema" in doc:
                rows = consumer_publication.declared_rows(
                    SimpleNamespace(consumer_publication_targets_file=path)
                )
                limits.extend(
                    row
                    for row in rows
                    if (row["app_id"], row["tenant_id"], row["environment"])
                    == (app["app_id"], app["tenant_id"], app["environment"])
                )
            elif doc and set(doc) <= {
                "live_order_status",
                "live_billing_record",
                "photo_enabled",
                "knowledge_base_ids",
            }:
                limits.append(doc)
            else:
                raise ValueError("invalid consumer target")
        except (OSError, ValueError, TypeError, PrivatePathError) as exc:
            raise _BundleRollback({"ok": False, "refused": "SETUP_VERSION_MISMATCH"}) from exc
    for limit in limits:
        if any(
            frozen.get(k) is True and limit.get(k) is not True
            for k in ("live_order_status", "live_billing_record", "photo_enabled")
        ):
            raise _BundleRollback({"ok": False, "conflict": "SETUP_ROUTE_CHANGED"})
        if "knowledge_base_ids" in limit and (
            not isinstance(limit["knowledge_base_ids"], list)
            or not set(frozen["knowledge_base_ids"]) <= set(limit["knowledge_base_ids"])
        ):
            raise _BundleRollback({"ok": False, "refused": "CONSUMER_FLOW_INVALID"})


def _handle_app_publish(
    payload: dict[str, Any], *, etc_root: Path, var_root: Path, keep_native=False
) -> dict[str, Any]:
    env = validate_environment(payload.get("environment"))
    tenant_id = _require_str(payload, "tenant_id", error_code="INVALID_APP_PUBLISH")
    app_id = validate_app_id(payload.get("app_id"), error_code="INVALID_APP_PUBLISH")
    workspace_id = _require_str(payload, "workspace_id", error_code="INVALID_APP_PUBLISH", allow_empty=True)
    entry, scenario = _require_entry(payload.get("entry"), error_code="INVALID_APP_PUBLISH")
    agent_name = _require_str(payload, "agent_name", error_code="INVALID_APP_PUBLISH")
    expected_revision = _require_int(payload.get("expected_revision"), error_code="INVALID_APP_PUBLISH")
    actor = _require_str(payload, "actor", error_code="INVALID_APP_PUBLISH", allow_empty=True) or (
        "control-plane"
    )
    snapshot = payload.get("snapshot")
    if not isinstance(snapshot, dict) or expected_revision < 0:
        raise AppBundleError("INVALID_APP_PUBLISH")
    workflow_id = _require_str(payload, "workflow_id", error_code="INVALID_APP_PUBLISH", allow_empty=True)
    key_content = _require_str(payload, "key_content", error_code="INVALID_APP_PUBLISH", allow_empty=True)
    targets = _parse_targets(payload.get("targets_json"), error_code="INVALID_APP_PUBLISH")

    engine = ENGINE_NODE if entry == "operator" else ENGINE_DIFY
    node_config_file = f"/etc/aiops-access-{env}/runtime/agent-runs.json" if entry == "operator" else ""
    key_path = var_root / f"aiops-access-{env}" / "keys" / f"{app_id}.key"
    workflow_key_ref = str(key_path) if entry == "consumer" else ""

    db_path = _resolve_gateway_db(var_root, env)
    self_service = SelfServiceStore(db_path)
    routes = ChatRouteBindingStore(db_path)
    agents = AgentStore(db_path)

    # 检查、agents、routes CAS、operator_apps 与消费端密钥落盘同处单一 BEGIN IMMEDIATE 事务；
    # 任一步冲突或密钥写盘失败均整事务回滚，不留孤儿版本也不暴露缺密钥路由。
    should_write_key = bool(key_content and entry == "consumer")
    prev_key_bytes = key_path.read_bytes() if (should_write_key and key_path.is_file()) else None
    key_written = False
    try:
        with self_service.connection(write=True) as conn:
            existing_app = self_service.app(app_id, connection=conn)
            if existing_app is not None and (
                existing_app["tenant_id"] != tenant_id or existing_app["entry"] != entry
            ):
                raise _BundleRollback({"ok": False, "conflict": "SETUP_APP_CONFLICT"})

            route_row = routes.get(env, tenant_id, entry, scenario, connection=conn)
            current_rev = route_row.revision if route_row is not None else 0
            if current_rev != expected_revision:
                raise _BundleRollback(
                    {"ok": False, "conflict": "SETUP_ROUTE_CHANGED", "current_revision": current_rev}
                )

            if keep_native:
                if (
                    not route_row
                    or not route_row.active
                    or route_row.engine != ENGINE_NATIVE
                    or route_row.app_id != app_id
                    or not existing_app
                    or existing_app["agent_name"] != agent_name
                    or "agent_spec" not in snapshot
                ):
                    raise _BundleRollback({"ok": False, "conflict": "SETUP_ROUTE_CHANGED"})
                engine, node_config_file, workflow_key_ref = ENGINE_NATIVE, "", ""
            elif route_row and (not route_row.active or route_row.engine == "native"):
                # 恢复与切换执行引擎都有独立契约，普通重发不得接管正式指针。
                raise _BundleRollback({"ok": False, "conflict": "SETUP_ROUTE_CHANGED"})

            if existing_app is not None and entry == "consumer":
                _check_consumer_access(
                    conn,
                    existing_app,
                    snapshot,
                    targets,
                    env,
                    tenant_id,
                    require_app_kb="agent_spec" in snapshot,
                )

            if entry == "consumer" and "agent_spec" in snapshot:
                _check_consumer_spec(existing_app, snapshot, targets, env, tenant_id, workspace_id)

            if entry == "consumer" and not keep_native and not should_write_key:
                if route_row and route_row.app_id == app_id:
                    if not route_row.workflow_key_ref:
                        raise _BundleRollback({"ok": False, "refused": "SETUP_EXECUTOR_UNAVAILABLE"})
                    workflow_key_ref = route_row.workflow_key_ref
                try:
                    load_workflow_key(workflow_key_ref)
                except ValueError as exc:
                    raise _BundleRollback({"ok": False, "refused": "SETUP_EXECUTOR_UNAVAILABLE"}) from exc

            agent: Agent | None = None
            if route_row is not None and route_row.app_id == app_id:
                with contextlib.suppress(AgentNotFound):
                    agent = agents.get(route_row.agent_id, tenant_id, connection=conn)
            if keep_native and agent is None:
                raise _BundleRollback({"ok": False, "refused": "SETUP_VERSION_MISMATCH"})
            if agent is None:
                agent = next(
                    (item for item in agents.list(tenant_id, connection=conn) if item.name == agent_name),
                    None,
                )

            try:
                if agent is None:
                    agent_cfg = _build_agent_config(entry, payload.get("agent_config"))
                    agent = agents.create(
                        tenant_id,
                        agent_name,
                        f"Remote published {entry} agent",
                        agent_cfg,
                        actor,
                        connection=conn,
                    )
                else:
                    agent_cfg = _build_agent_config(entry, payload.get("agent_config"), existing=agent.config)
                    if agent.status == "published":
                        agent = agents.fork_draft(agent.agent_id, tenant_id, agent.revision, connection=conn)
                    elif agent.status != "draft":
                        raise _BundleRollback({"ok": False, "refused": "SETUP_AGENT_DISABLED"})
                    agent = agents.update(
                        agent.agent_id,
                        tenant_id,
                        agent.revision,
                        name=agent.name,
                        description=agent.description,
                        config=agent_cfg,
                        connection=conn,
                    )

                snap_payload = {
                    **snapshot,
                    "app_id": app_id,
                    "workspace_id": workspace_id,
                    "workflow_id": workflow_id,
                }
                version = agents.publish(
                    agent.agent_id,
                    tenant_id,
                    agent.revision,
                    snap_payload,
                    actor,
                    connection=conn,
                )
            except AgentConflict:
                latest = routes.get(env, tenant_id, entry, scenario, connection=conn)
                raise _BundleRollback(
                    {
                        "ok": False,
                        "conflict": "SETUP_ROUTE_CHANGED",
                        "current_revision": latest.revision if latest is not None else 0,
                    }
                ) from None

            try:
                updated_route = routes.publish(
                    environment=env,
                    tenant_id=tenant_id,
                    entry=entry,
                    scenario=scenario,
                    engine=engine,
                    agent_id=agent.agent_id,
                    agent_version_no=version.version_no,
                    app_id=app_id,
                    workflow_id=workflow_id,
                    workflow_key_ref=workflow_key_ref,
                    node_config_file=node_config_file,
                    expected_revision=expected_revision,
                    updated_by=actor,
                    connection=conn,
                )
            except RouteBindingError as exc:
                if exc.code == "ROUTE_BINDING_CONFLICT":
                    latest = routes.get(env, tenant_id, entry, scenario, connection=conn)
                    raise _BundleRollback(
                        {
                            "ok": False,
                            "conflict": "SETUP_ROUTE_CHANGED",
                            "current_revision": latest.revision if latest is not None else 0,
                        }
                    ) from None
                raise AppBundleError(exc.code) from exc

            if not keep_native:
                try:
                    self_service.register(
                        app_id=app_id,
                        tenant_id=tenant_id,
                        workspace_id=workspace_id,
                        agent_name=agent_name,
                        profile_id=f"operator-{env}" if entry == "operator" else "",
                        actor=actor,
                        entry=entry,
                        scenario=scenario,
                        environment=env,
                        # 首次登记沿用开通协议；后续发布不改能力登记，包括旧控制面请求。
                        targets=targets if existing_app is None else None,
                        connection=conn,
                    )
                except SetupConflict as exc:
                    raise _BundleRollback({"ok": False, "conflict": str(exc)}) from None
            if entry == "operator" and "agent_spec" in snapshot:
                if not existing_app or (existing_app["environment"], existing_app["workspace_id"]) != (
                    env,
                    workspace_id,
                ):
                    raise _BundleRollback({"ok": False, "refused": "SETUP_APP_CONFLICT"})
                _check_operator_current(etc_root, env, snapshot)
            if should_write_key:
                write_private_text(key_path, key_content.strip() + "\n")
                key_written = True
    except _BundleRollback as exc:
        return exc.response
    except Exception:
        if key_written:
            if prev_key_bytes is not None:
                with contextlib.suppress(OSError):
                    write_private_text(key_path, prev_key_bytes.decode("utf-8"))
            else:
                with contextlib.suppress(OSError):
                    key_path.unlink()
        raise

    return {
        "ok": True,
        "version_no": version.version_no,
        "revision": updated_route.revision,
        "action": "published",
        **({"engine": updated_route.engine, "state": updated_route.state} if keep_native else {}),
        "app_id": app_id,
        "agent_id": agent.agent_id,
    }


def _handle_app_versions(payload: dict[str, Any], *, etc_root: Path, var_root: Path) -> dict[str, Any]:
    _ = etc_root
    env = validate_environment(payload.get("environment"))
    tenant_id = _require_str(payload, "tenant_id", error_code="INVALID_APP_VERSIONS")
    app_id = validate_app_id(payload.get("app_id"), error_code="INVALID_APP_VERSIONS")
    entry, scenario = _require_entry(payload.get("entry"), error_code="INVALID_APP_VERSIONS")
    agent_name = _require_str(payload, "agent_name", error_code="INVALID_APP_VERSIONS", allow_empty=True)

    db_path = _resolve_gateway_db(var_root, env)
    routes = ChatRouteBindingStore(db_path)
    agents = AgentStore(db_path)
    self_service = SelfServiceStore(db_path)

    route_row = routes.get(env, tenant_id, entry, scenario)
    agent_id = route_row.agent_id if (route_row is not None and route_row.app_id == app_id) else ""
    if not agent_id and agent_name:
        found = next((item for item in agents.list(tenant_id) if item.name == agent_name), None)
        if found is not None:
            agent_id = found.agent_id
    if not agent_id:
        return {"ok": True, "versions": []}

    with self_service.connection(write=False) as conn:
        rows = conn.execute(
            "SELECT version_no, snapshot_json FROM agent_versions "
            "WHERE agent_id = ? AND tenant_id = ? ORDER BY version_no DESC",
            (agent_id, tenant_id),
        ).fetchall()
    versions = [
        int(row["version_no"])
        for row in rows
        if row["snapshot_json"] and json.loads(row["snapshot_json"]).get("app_id") == app_id
    ]
    return {"ok": True, "versions": versions}


def _check_operator_current(etc_root, env, snapshot):
    try:
        node_publication.check_operator_snapshot(
            etc_root / f"aiops-access-{env}" / "runtime" / "operator-manifest.json",
            snapshot.get("node_manifest"),
            snapshot["agent_spec"],
        )
    except (ValueError, TypeError, KeyError, OSError, PrivatePathError) as exc:
        raise _BundleRollback({"ok": False, "refused": "SETUP_EXECUTOR_INCOMPATIBLE"}) from exc


def _rollback_settings(env, db_path):
    from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings

    try:
        settings = GatewayServerSettings.from_env()
        if (
            settings.execution_environment != env
            or settings.database_file != db_path.resolve()
            or Path(settings.chat_route_bindings_file).resolve() != db_path.resolve()
        ):
            raise ValueError("rollback target differs from running gateway")
        return settings
    except (ValueError, OSError, PrivatePathError) as exc:
        raise _BundleRollback({"ok": False, "refused": "SETUP_APP_CONFLICT"}) from exc


def _pilot_settings(env, tenant_id, db_path):
    from aiops_diagnostics.gateway import native_turn_relay

    try:
        settings = _rollback_settings(env, db_path)
        if settings.role != "customer-edge" or not settings.native_relay_file:
            raise ValueError("pilot edge required")
        cfg = native_turn_relay.read_config(
            settings.native_relay_file, {"issuer", "kid", "private_key_file", "control_url"}
        )
        if (cfg["environment"], cfg["tenant_id"]) != (env, tenant_id):
            raise ValueError("pilot scope mismatch")
        native_turn_relay.EdgeRelay(cfg, settings)
    except Exception as exc:  # noqa: BLE001 - 配置、私钥或运行身份无法核实，一律不切路由。
        raise _BundleRollback({"ok": False, "refused": "NATIVE_RELAY_NOT_IN_PILOT"}) from exc
    return settings


def _rollback_node_file(settings, db_path: Path, env: str, app: dict, snap: dict) -> str:
    try:
        target = node_publication.managed_target(settings, app["profile_id"], app["app_id"], app["tenant_id"])
        config_path = Path(target.config_file)

        validate_private_file(config_path)
        config = AgentRunConfig.load(config_path)
        if config.environment != env or not any(
            node.node_id == config.expected_node_id and node.active and node.environment == env
            for node in config.node_token_hashes.values()
        ):
            raise ValueError("node not active in target environment")
        text = snap["node_manifest"]
        manifest = json.loads(text)
        execution_manifest.from_text(text)
        if manifest["schema"] not in {
            execution_manifest.AGENT_SCHEMA,
            execution_manifest.OPERATOR_SCHEMA,
            "operator-conversation/1",
        }:
            raise ValueError("not an operator manifest")
        template_path = Path(target.manifest_file)
        validate_private_file(template_path)
        template = _read_json_dict(template_path)
        execution_manifest.from_text(json.dumps(template))
        supported = {t["name"]: json.loads(t["input_schema"]) for t in template["tools"]}
        if (
            manifest["model"] != template["model"]
            or manifest["model_options"] != template["model_options"]
            or any(
                t["name"] not in supported or json.loads(t["input_schema"]) != supported[t["name"]]
                for t in manifest["tools"]
            )
        ):
            raise ValueError("operator manifest no longer matches target")
        node_capabilities.require_compatible(db_path, target, manifest)
    except (OSError, ValueError, TypeError, KeyError, PrivatePathError) as exc:
        raise _BundleRollback({"ok": False, "refused": "SETUP_EXECUTOR_UNAVAILABLE"}) from exc
    return str(config_path)


def _handle_app_change_version(
    payload: dict[str, Any],
    *,
    etc_root: Path,
    var_root: Path,
    rollback=False,
    restore_native=False,
    promote_native=False,
) -> dict[str, Any]:
    env = validate_environment(payload.get("environment"))
    tenant_id = _require_str(payload, "tenant_id", error_code="INVALID_APP_VERSION_CHANGE")
    app_id = validate_app_id(payload.get("app_id"), error_code="INVALID_APP_VERSION_CHANGE")
    workspace_id = _require_str(
        payload, "workspace_id", error_code="INVALID_APP_VERSION_CHANGE", allow_empty=True
    )
    entry, scenario = _require_entry(payload.get("entry"), error_code="INVALID_APP_VERSION_CHANGE")
    expected_revision = _require_int(
        payload.get("expected_revision"), error_code="INVALID_APP_VERSION_CHANGE"
    )
    version_no = payload.get("version_no")
    actor = _require_str(payload, "actor", error_code="INVALID_APP_VERSION_CHANGE", allow_empty=True) or (
        "control-plane"
    )

    db_path = _resolve_gateway_db(var_root, env)
    self_service = SelfServiceStore(db_path)
    routes = ChatRouteBindingStore(db_path)
    agents = AgentStore(db_path)

    try:
        with self_service.connection(write=True) as conn:
            current = routes.get(env, tenant_id, entry, scenario, connection=conn)
            if current is None or current.app_id != app_id or current.revision != expected_revision:
                raise _BundleRollback({"ok": False, "conflict": "SETUP_ROUTE_CHANGED"})

            next_engine, node_file, key_ref = (
                current.engine,
                current.node_config_file,
                current.workflow_key_ref,
            )
            if rollback:
                next_engine = ENGINE_DIFY if entry == "consumer" else ENGINE_NODE
                if (
                    not current.active
                    or current.engine != ENGINE_NATIVE
                    or payload.get("engine") != next_engine
                    or version_no is None
                ):
                    raise _BundleRollback({"ok": False, "conflict": "INVALID_ROUTE_ENGINE"})
                app = self_service.app(app_id, connection=conn)
                if not app or (app["environment"], app["tenant_id"], app["entry"], app["workspace_id"]) != (
                    env,
                    tenant_id,
                    entry,
                    workspace_id,
                ):
                    raise _BundleRollback({"ok": False, "refused": "SETUP_APP_CONFLICT"})
            elif promote_native:
                if (
                    not current.active
                    or current.engine != (ENGINE_DIFY if entry == "consumer" else ENGINE_NODE)
                    or payload.get("engine") != ENGINE_NATIVE
                    or version_no is None
                ):
                    raise _BundleRollback({"ok": False, "conflict": "INVALID_ROUTE_ENGINE"})
                settings = _pilot_settings(env, tenant_id, db_path)
                next_engine, node_file, key_ref = ENGINE_NATIVE, "", ""
            elif restore_native:
                if current.engine != ENGINE_NATIVE or not current.active or version_no is None:
                    raise _BundleRollback({"ok": False, "conflict": "NATIVE_REMOTE_UNSUPPORTED"})
            elif current.engine == ENGINE_NATIVE and version_no is not None:
                # 老动作不能恢复 native；它不携带中心的模型许可。
                raise _BundleRollback({"ok": False, "conflict": "NATIVE_REMOTE_UNSUPPORTED"})

            if version_no is None:
                try:
                    retracted = routes.retract(
                        environment=env,
                        tenant_id=tenant_id,
                        entry=entry,
                        scenario=scenario,
                        expected_revision=expected_revision,
                        updated_by=actor,
                        connection=conn,
                    )
                except RouteBindingError as exc:
                    if exc.code in {"ROUTE_BINDING_CONFLICT", "ROUTE_BINDING_MISSING"}:
                        raise _BundleRollback({"ok": False, "conflict": "SETUP_ROUTE_CHANGED"}) from None
                    raise AppBundleError(exc.code) from exc
                return {
                    "ok": True,
                    "app_id": app_id,
                    "entry": entry,
                    "revision": retracted.revision,
                    "state": retracted.state,
                    "action": "retracted",
                    "version_no": retracted.agent_version_no,
                }

            target_ver = _require_int(version_no, error_code="INVALID_APP_VERSION_CHANGE")
            try:
                snap = agents.version(current.agent_id, tenant_id, target_ver, connection=conn).snapshot
            except AgentNotFound:
                raise _BundleRollback({"ok": False, "refused": "SETUP_VERSION_MISMATCH"}) from None
            if not isinstance(snap, dict):
                raise _BundleRollback({"ok": False, "refused": "SETUP_VERSION_MISMATCH"})
            if snap.get("app_id") != app_id or (
                snap.get("workspace_id") and snap.get("workspace_id") != workspace_id
            ):
                raise _BundleRollback({"ok": False, "refused": "SETUP_VERSION_MISMATCH"})

            if entry == "consumer":
                from aiops_diagnostics.common.platform_constants import MIN_SERVICEABLE_CALLBACK_VERSION

                frozen = snap.get("consumer_service")
                cb_ver = frozen.get("callback_version", 1) if isinstance(frozen, dict) else 1
                if type(cb_ver) is not int or cb_ver < MIN_SERVICEABLE_CALLBACK_VERSION:
                    raise _BundleRollback({"ok": False, "conflict": "CONSUMER_VERSION_UPGRADE_REQUIRED"})
                if cb_ver != MIN_SERVICEABLE_CALLBACK_VERSION:
                    raise _BundleRollback({"ok": False, "conflict": "CONSUMER_VERSION_UNSUPPORTED"})

            if restore_native or promote_native:
                app = self_service.app(app_id, connection=conn)
                if not app or (app["environment"], app["tenant_id"], app["entry"], app["workspace_id"]) != (
                    env,
                    tenant_id,
                    entry,
                    workspace_id,
                ):
                    raise _BundleRollback({"ok": False, "refused": "SETUP_APP_CONFLICT"})
                try:
                    spec = AgentSpec.from_dict(snap.get("agent_spec"))
                except AgentSpecError as exc:
                    raise _BundleRollback({"ok": False, "refused": "AGENT_SPEC_INVALID"}) from exc
                if promote_native and spec.fingerprint() != payload.get("approved_spec_fingerprint"):
                    # 精确匹配本地生成的 64 位小写 hex 同时拒绝缺失或格式错误的值。
                    raise _BundleRollback({"ok": False, "refused": "AGENT_SPEC_INVALID"})
                allowed = payload.get("allowed_models")
                if (
                    spec.entry != entry
                    or not isinstance(allowed, list)
                    or not all(isinstance(m, str) and m for m in allowed)
                    or spec.model not in allowed
                ):
                    raise _BundleRollback({"ok": False, "refused": "AGENT_SPEC_INVALID"})
                if entry == "consumer":
                    frozen = snap["consumer_service"]
                    _check_consumer_access(conn, app, snap, frozen, env, tenant_id, require_app_kb=True)
                    _check_consumer_spec(app, snap, frozen, env, tenant_id, workspace_id)
                    if not promote_native:
                        settings = _rollback_settings(env, db_path)
                    else:
                        try:
                            key_dir = Path(settings.chat_dify_key_dir)
                            if (
                                not key_dir.is_absolute()
                                or key_dir.resolve() != key_dir
                                or not key_dir.is_dir()
                            ):
                                raise ValueError("invalid application key directory")
                            load_workflow_key(key_dir / f"{app_id}.key")
                        except (ValueError, OSError, PrivatePathError) as exc:
                            raise _BundleRollback(
                                {"ok": False, "refused": "SETUP_EXECUTOR_UNAVAILABLE"}
                            ) from exc
                    _check_history_ceiling(etc_root, settings, app, frozen)
                else:
                    _check_operator_current(etc_root, env, snap)

            workflow_id = str(snap.get("workflow_id") or current.workflow_id or "")
            if rollback:
                settings = _rollback_settings(env, db_path)
                workflow_id = str(snap.get("workflow_id") or "")
                if entry == "consumer":
                    try:
                        canonical_gateway_url(settings.dify_chat_base_url)
                        key_dir = Path(settings.chat_dify_key_dir)
                        if not key_dir.is_absolute() or key_dir.resolve() != key_dir or not key_dir.is_dir():
                            raise ValueError("invalid application key directory")
                        key_path = key_dir / f"{app_id}.key"
                        if not WORKFLOW_ID_PATTERN.fullmatch(workflow_id):
                            raise ValueError("historical workflow missing")
                        frozen = chat_execution.validate_consumer_snapshot(
                            snap, app_id=app_id, workflow_id=workflow_id, tenant_id=tenant_id, environment=env
                        )
                        _check_consumer_access(conn, app, snap, frozen, env, tenant_id, require_app_kb=True)
                        _check_history_ceiling(etc_root, settings, app, frozen)
                        load_workflow_key(key_path)
                    except (ValueError, OSError, PrivatePathError) as exc:
                        raise _BundleRollback({"ok": False, "refused": "SETUP_VERSION_MISMATCH"}) from exc
                    key_ref, node_file = str(key_path), ""
                else:
                    node_file = _rollback_node_file(settings, db_path, env, app, snap)
                    workflow_id, key_ref = "", ""

            try:
                restored = routes.publish(
                    environment=env,
                    tenant_id=tenant_id,
                    entry=entry,
                    scenario=scenario,
                    engine=next_engine,
                    agent_id=current.agent_id,
                    agent_version_no=target_ver,
                    app_id=current.app_id,
                    workflow_id=workflow_id,
                    workflow_key_ref=key_ref,
                    node_config_file=node_file,
                    expected_revision=expected_revision,
                    updated_by=actor,
                    connection=conn,
                )
            except RouteBindingError as exc:
                if exc.code == "ROUTE_BINDING_CONFLICT":
                    raise _BundleRollback({"ok": False, "conflict": "SETUP_ROUTE_CHANGED"}) from None
                raise AppBundleError(exc.code) from exc

            if rollback:
                previous = agents.version(
                    current.agent_id, tenant_id, current.agent_version_no, connection=conn
                ).snapshot
                # 失效的原生规范本身可能正是回退原因；这种版本不能签发有效的同规范运行。
                with contextlib.suppress(AgentSpecError):
                    identity = AgentSpec.from_dict(previous.get("agent_spec")).fingerprint()
                    AgentRunStore.revoke_active_native_binding(conn, current, identity)
            return {
                "ok": True,
                "app_id": app_id,
                "entry": entry,
                "revision": restored.revision,
                "state": restored.state,
                "action": "promoted" if promote_native else "restored",
                **({"engine": restored.engine} if rollback or restore_native or promote_native else {}),
                "version_no": target_ver,
            }
    except _BundleRollback as exc:
        return exc.response


ShortcutId = Annotated[str, Field(max_length=128, pattern=SAFE_ID.pattern)]
ShortcutCode = Annotated[str, Field(max_length=64, pattern=SAFE_ID.pattern)]
Revision = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]


class ShortcutSave(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    shortcut_id: ShortcutId | None = None
    expected_revision: Revision | None = None
    code: ShortcutCode | None = None
    kind: Literal["button", "banner"] = "button"
    intent: str = Field(min_length=1, max_length=32)
    requires_order: bool = False
    requires_period: bool = False
    jump_path: str | None = Field(None, max_length=512, pattern=r"^/(?:[^/\\\s][^\\\s]*)?$")
    image_url: str | None = Field(None, max_length=512)
    sort_order: int = Field(default=100, ge=0, le=9999)
    labels: dict[str, str]
    descriptions: dict[str, str] = Field(default_factory=dict)
    question_templates: dict[str, str] = Field(default_factory=dict)


class ShortcutAction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["publish", "fork_draft", "disable", "delete", "rollback", "suppress", "restore"]
    shortcut_id: ShortcutId | None = None
    expected_revision: Revision | None = None
    code: ShortcutCode | None = None
    version_no: Revision | None = None


def manage_shortcuts(manager, tenant_id, entry, actor, operation, fields):
    """本机和客户机共用同一租户、入口与版本检查。"""
    if entry not in ("consumer", "operator"):
        raise ShortcutValidationError("invalid business_entry")
    subject = SubjectRecord(b_user_id=actor, tenant_id=tenant_id)
    ctx = ScopeContext.build(
        caller=subject,
        subject=subject,
        delegated=False,
        effective_tenant_id=tenant_id,
        data_scope=DataScope(type="self"),
        roles=frozenset({"ROLE_AGENT_ADMIN"}),
        permissions=frozenset(),
    )
    if operation == "list" and not fields:
        return {"shortcuts": [item.to_dict() for item in manager.list(ctx, business_entry=entry)]}
    try:
        if operation == "save":
            req = ShortcutSave.model_validate(fields)
        elif operation == "action":
            req = ShortcutAction.model_validate(fields)
        else:
            raise ShortcutValidationError("invalid operation")
    except ValidationError as exc:
        raise ShortcutValidationError("invalid shortcut fields") from exc

    if isinstance(req, ShortcutAction) and req.action in ("suppress", "restore"):
        if set(fields) != {"action", "code"} or not req.code:
            raise ShortcutValidationError("code required")
        result = getattr(manager, req.action)(ctx, business_entry=entry, code=req.code)
        return {"shortcut": result.to_dict()}
    if isinstance(req, ShortcutSave) and req.shortcut_id is None:
        if not req.code or req.expected_revision is not None:
            raise ShortcutValidationError("new shortcut requires code without revision")
        return {"shortcut": manager.create(ctx, {**fields, "business_entry": entry}).to_dict()}
    if not req.shortcut_id or req.expected_revision is None:
        raise ShortcutValidationError("shortcut_id and expected_revision required")
    current = manager.get(ctx, req.shortcut_id)
    if current.business_entry != entry:
        raise ShortcutForbidden("shortcut belongs to a different entry")
    if isinstance(req, ShortcutSave):
        if (req.code and req.code != current.code) or ("kind" in fields and req.kind != current.kind):
            raise ShortcutValidationError("code and kind cannot change")
        changes = {**current.to_dict(), **fields}
        # 生命周期管理器以空白字符串清除可选地址，以缺省值保留；HTTP 用显式 null 表达清除。
        for key in ("jump_path", "image_url"):
            if key in fields and fields[key] is None:
                changes[key] = " "
        result = manager.update(ctx, req.shortcut_id, changes)
        return {"shortcut": result.to_dict()}
    required = {"action", "shortcut_id", "expected_revision"}
    if set(fields) != (required | {"version_no"} if req.action == "rollback" else required):
        raise ShortcutValidationError("invalid action fields")
    args = {"expected_revision": req.expected_revision}
    if req.action == "rollback":
        if req.version_no is None:
            raise ShortcutValidationError("version_no required")
        args["version_no"] = req.version_no
    result = getattr(manager, req.action)(ctx, req.shortcut_id, **args)
    if req.action == "delete":
        return {"shortcut": None}
    key = "version" if req.action in ("publish", "rollback") else "shortcut"
    return {key: result.to_dict()}


def _handle_app_shortcuts(payload: dict[str, Any], *, etc_root: Path, var_root: Path) -> dict[str, Any]:
    env = validate_environment(payload.get("environment"))
    db = _resolve_gateway_db(var_root, env)
    row = SelfServiceStore(db).app(validate_app_id(payload.get("app_id")))
    if (
        not row
        or row["tenant_id"] != payload.get("tenant_id")
        or row["entry"] != payload.get("business_entry")
        or row.get("environment") not in ("", env)
    ):
        return {"ok": False, "refused": ShortcutForbidden.code}
    actor = _require_str(payload, "actor", error_code="INVALID_SHORTCUT_ACTOR")
    envelope = {"environment", "app_id", "tenant_id", "business_entry", "actor", "operation"}
    fields = {k: v for k, v in payload.items() if k not in envelope}
    try:
        body = manage_shortcuts(
            ShortcutManager(ShortcutStore(db)),
            row["tenant_id"],
            row["entry"],
            actor,
            payload.get("operation"),
            fields,
        )
    except ShortcutError as exc:
        return {"ok": False, ("conflict" if isinstance(exc, ShortcutConflict) else "refused"): exc.code}
    return {"ok": True, "supported_languages": list(SUPPORTED_LANGUAGES), **body}


def _handle_app_knowledge_grant(payload: dict[str, Any], *, etc_root: Path, var_root: Path) -> dict[str, Any]:
    _ = etc_root
    env = validate_environment(payload.get("environment"))
    tenant_id = _require_str(payload, "tenant_id", error_code="INVALID_KNOWLEDGE_GRANT")
    kb_id = _require_str(payload, "knowledge_base_id", error_code="INVALID_KNOWLEDGE_GRANT")
    allowed_raw = payload.get("allowed")
    if not isinstance(allowed_raw, bool):
        raise AppBundleError("INVALID_KNOWLEDGE_GRANT")
    actor = _require_str(payload, "actor", error_code="INVALID_KNOWLEDGE_GRANT", allow_empty=True) or (
        "control-plane"
    )

    db_path = _resolve_gateway_db(var_root, env)
    grants = KnowledgeGrants(db_path)
    if allowed_raw:
        grants.grant(tenant_id, env, kb_id, actor)
    else:
        grants.revoke(tenant_id, env, kb_id)
    return {"ok": True, "id": kb_id, "allowed": allowed_raw}


def _is_valid_run_id(value: Any) -> bool:
    return (
        isinstance(value, str)
        and value.startswith("run_")
        and len(value) == 47
        and bool(REFERENCE_PATTERN.fullmatch(value[4:]))
    )


def _handle_app_run_logs(payload: dict[str, Any], *, etc_root: Path, var_root: Path) -> dict[str, Any]:
    _ = etc_root
    env = validate_environment(payload.get("environment"))
    tenant_id = _require_str(payload, "tenant_id", error_code="INVALID_APP_RUN_LOGS")
    if tenant_id == "-1" or not REFERENCE_PATTERN.fullmatch(tenant_id):
        raise AppBundleError("INVALID_APP_RUN_LOGS")
    app_id = validate_app_id(payload.get("app_id"), error_code="INVALID_APP_RUN_LOGS")
    run_id = payload.get("run_id")
    if run_id is not None and not _is_valid_run_id(run_id):
        raise AppBundleError("INVALID_APP_RUN_LOGS")
    page = _require_int(payload.get("page", 1), error_code="INVALID_APP_RUN_LOGS")
    limit = _require_int(payload.get("limit", 20), error_code="INVALID_APP_RUN_LOGS")
    if not (1 <= page <= 1000 and 1 <= limit <= 50):
        raise AppBundleError("INVALID_APP_RUN_LOGS")

    db_path = var_root / f"aiops-access-{env}" / "gateway" / "gateway.db"
    if not db_path.is_file():
        raise AppBundleError("GATEWAY_DB_MISSING")

    # 物理只读连接（?mode=ro）：严禁调用 _resolve_gateway_db / gateway_schema.ensure。
    with gateway_db.connection(db_path, readonly=True) as conn:
        app_rows = conn.execute(
            "SELECT tenant_id, entry FROM operator_apps WHERE app_id = ?",
            (app_id,),
        ).fetchall()
        for row in app_rows:
            if row["tenant_id"] != tenant_id or row["entry"] != "operator":
                return {"ok": False, "refused": "SETUP_APP_FORBIDDEN"}
        route_rows = conn.execute(
            "SELECT tenant_id, entry FROM chat_route_bindings WHERE app_id = ?",
            (app_id,),
        ).fetchall()
        for row in route_rows:
            if row["tenant_id"] != tenant_id or row["entry"] != "operator":
                return {"ok": False, "refused": "SETUP_APP_FORBIDDEN"}

    items, has_more = read_tenant_runs(
        _ReadonlyRunStore(db_path),
        tenant_id,
        app_id,
        page=page,
        limit=limit,
        run_id=run_id,
    )
    if run_id is not None:
        if not items:
            return {"ok": False, "refused": "OPERATOR_RUN_NOT_FOUND"}
        return {"ok": True, "item": items[0]}
    return {"ok": True, "items": items, "page": page, "has_more": has_more}


_HANDLERS = {
    "app-shortcuts": _handle_app_shortcuts,
    "app-state": _handle_app_state,
    "app-publish": _handle_app_publish,
    "app-publish-native": partial(_handle_app_publish, keep_native=True),
    "app-rollback-engine": partial(_handle_app_change_version, rollback=True),
    "app-restore-native": partial(_handle_app_change_version, restore_native=True),
    "app-promote-native": partial(_handle_app_change_version, promote_native=True),
    "app-versions": _handle_app_versions,
    "app-change-version": _handle_app_change_version,
    "app-knowledge-grant": _handle_app_knowledge_grant,
    "app-run-logs": _handle_app_run_logs,
}


def execute_app_bundle(
    bundle: dict[str, Any],
    *,
    etc_root: Path = Path("/etc"),
    var_root: Path = Path("/var/lib"),
) -> dict[str, Any]:
    """统一执行容器内跨环境受管应用 bundle 命令，返回 100% 兼容的结构化结果字典。"""
    if not isinstance(bundle, dict):
        raise AppBundleError("INVALID_APP_BUNDLE")
    if bundle.get("schema") != APP_BUNDLE_SCHEMA:
        raise AppBundleError("UNSUPPORTED_BUNDLE_SCHEMA")
    subcmd = bundle.get("subcmd")
    if not isinstance(subcmd, str) or subcmd not in SUPPORTED_SUBCMDS:
        raise AppBundleError("UNSUPPORTED_BUNDLE_SUBCMD")
    payload = bundle.get("payload")
    if not isinstance(payload, dict):
        raise AppBundleError("INVALID_BUNDLE_PAYLOAD")
    return _HANDLERS[subcmd](payload, etc_root=Path(etc_root), var_root=Path(var_root))
