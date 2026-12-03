"""环境目录只读运行总览：汇总授权环境、租户资源/能力验证与节点状态，绝不触碰远端或泄密。"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from importlib.resources import files
from pathlib import Path
from typing import Any

from aiops_diagnostics.common.private_files import PrivatePathError
from aiops_diagnostics.dify import DIFY_PLATFORM_WORKSPACE_ID
from aiops_diagnostics.execution import node_capabilities
from aiops_diagnostics.gateway import gateway_db
from aiops_diagnostics.onboarding import drafts, registry, release_governance
from aiops_diagnostics.onboarding import tasks as environment_tasks
from aiops_diagnostics.operator.operator_cpms import OBJECT_CONTRACT, TOOL_CONTRACT

OVERVIEW_SCHEMA = "aiops-environment-overview/1"
_CAPABILITY_KEYS = ("consumer", "order", "offline")
_VALID_TOOL_CONTRACTS = frozenset({TOOL_CONTRACT, OBJECT_CONTRACT})
_OPERATOR_SCENARIO = "operator_order_diagnosis"
_CONSUMER_SCENARIO = "consumer_service"
# 同源管理桥响应上限 1 MiB；总览与附带目录均严守安全预算，绝不因大目录锁死草稿编辑。
_MAX_EMBEDDED_CATALOGUE_BYTES = 768 * 1024
_MAX_OVERVIEW_BYTES = 768 * 1024


def _control_version() -> str:
    try:
        return package_version("aiops-diagnostics")
    except PackageNotFoundError:
        return ""


def _operator_tools_metadata() -> tuple[str, list[str]]:
    raw = files("aiops_diagnostics.operator").joinpath("operator_tools.json").read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    parsed = json.loads(raw.decode("utf-8"))
    names = [
        str(item["name"])
        for item in parsed.get("tools", [])
        if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"]
    ]
    return digest, names


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        ).fetchone()
    )


def _safe_query(
    conn: sqlite3.Connection, table: str, sql: str, params: tuple[Any, ...] = ()
) -> list[sqlite3.Row]:
    if not _table_exists(conn, table):
        return []
    return list(conn.execute(sql, params).fetchall())


def _is_sqlite_file(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        with path.open("rb") as handle:
            header = handle.read(16)
    except OSError:
        return False
    return header == b"SQLite format 3\x00"


def _drift_key(raw_req: dict[str, Any]) -> tuple[Any, ...] | None:
    identity = raw_req.get("identity")
    plan = raw_req.get("plan")
    if not isinstance(identity, (list, tuple)) or not isinstance(plan, dict):
        return None
    return (
        tuple(identity),
        str(plan.get("environment") or ""),
        plan.get("draft_revision"),
        plan.get("registry_revision"),
        str(plan.get("digest") or ""),
    )


def _normalize_tasks(
    raw_task_rows: list[dict[str, Any]], registry_path: str, reference: str
) -> dict[str, list[dict[str, Any]]]:
    """在目录锁外按请求内记忆化复核任务漂移，避免重算同一冻结计划并阻断保存/回调锁。"""
    drift_cache: dict[tuple[Any, ...], bool] = {}
    task_map: dict[str, list[dict[str, Any]]] = {}
    for row in raw_task_rows:
        env_id = str(row["environment"])
        try:
            public = environment_tasks._public(row)
            raw_req = json.loads(row["request"])
        except (KeyError, ValueError, TypeError):
            continue
        if not isinstance(raw_req, dict):
            continue
        if public["state"] in {"observed", "blocked"} and public["action"] != "environment-publish":
            cache_key = _drift_key(raw_req)
            if cache_key is not None and cache_key in drift_cache:
                is_current = drift_cache[cache_key]
            else:
                try:
                    environment_tasks._current(registry_path, raw_req, reference, reconciling=True)
                    is_current = True
                except (ValueError, OSError, RuntimeError, KeyError, TypeError):
                    is_current = False
                if cache_key is not None:
                    drift_cache[cache_key] = is_current
            if not is_current:
                public["state"] = "expired"
        task_map.setdefault(env_id, []).append(public)
    return task_map


def _read_locked_snapshot(
    registry_path: str,
    allowed: set[str],
) -> tuple[list[dict[str, Any]], list[str], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """在目录锁内仅做轻量 SQLite 只读快照，不执行重哈希校验。"""
    raw_draft_rows: list[dict[str, Any]] = []
    draft_only_ids: list[str] = []
    draft_map: dict[str, dict[str, Any]] = {}
    raw_task_rows: list[dict[str, Any]] = []
    db_path = drafts._database(registry_path)
    if not db_path.is_file():
        return raw_draft_rows, draft_only_ids, draft_map, raw_task_rows
    with gateway_db.connection(db_path, readonly=True) as conn:
        for row in _safe_query(
            conn,
            "environment_drafts",
            "SELECT environment, revision, registry_revision, body, digest, updated_at "
            "FROM environment_drafts ORDER BY environment",
        ):
            env_id = str(row["environment"])
            if "*" not in allowed and env_id not in allowed:
                continue
            item = dict(row)
            raw_draft_rows.append(item)
            draft_only_ids.append(env_id)
            try:
                parsed = json.loads(item["body"])
            except (ValueError, TypeError):
                continue
            if not isinstance(parsed, dict):
                continue
            draft_map[env_id] = {
                "revision": int(item["revision"]),
                "registry_revision": int(item["registry_revision"]),
                "draft": parsed,
            }
        for row in _safe_query(
            conn,
            "environment_tasks",
            "SELECT * FROM environment_tasks ORDER BY updated_at DESC",
        ):
            env_id = str(row["environment"])
            if "*" not in allowed and env_id not in allowed:
                continue
            raw_task_rows.append(dict(row))
    return raw_draft_rows, draft_only_ids, draft_map, raw_task_rows


def _load_routes_from_db(
    routes_db: Path,
    control_exec_env: str,
) -> tuple[dict[tuple[str, str], dict[str, Any]], int]:
    routes: dict[tuple[str, str], dict[str, Any]] = {}
    active_route_count = 0
    if not _is_sqlite_file(routes_db):
        return routes, active_route_count
    with gateway_db.connection(routes_db, readonly=True) as conn:
        for row in _safe_query(
            conn,
            "chat_route_bindings",
            """
            SELECT tenant_id, entry, scenario, app_id, agent_version_no
              FROM chat_route_bindings
             WHERE environment = ? AND state = 'active'
             ORDER BY updated_at ASC, revision ASC
            """,
            (control_exec_env,),
        ):
            active_route_count += 1
            tenant_id = str(row["tenant_id"])
            entry = str(row["entry"])
            scenario = str(row["scenario"])
            if entry == "operator" and scenario == _OPERATOR_SCENARIO:
                routes[(tenant_id, "operator")] = {
                    "app_id": str(row["app_id"] or ""),
                    "version_no": int(row["agent_version_no"]),
                    "state": "active",
                    "source": "runtime",
                }
            elif entry == "consumer" and scenario == _CONSUMER_SCENARIO:
                routes[(tenant_id, "consumer")] = {
                    "app_id": str(row["app_id"] or ""),
                    "version_no": int(row["agent_version_no"]),
                    "state": "active",
                    "source": "runtime",
                }
    return routes, active_route_count


def _load_runtime_tables(
    database_file: str | Path,
    route_bindings_file: str | Path,
    allowed_env_ids: set[str],
    control_env: str,
    control_exec_env: str,
) -> tuple[
    dict[tuple[str, str], dict[str, str]],
    dict[tuple[str, str], dict[str, Any]],
    dict[tuple[str, str, str], dict[str, Any]],
    dict[tuple[str, str], tuple[int, str]],
    list[dict[str, Any]],
    int,
]:
    workspaces: dict[tuple[str, str], dict[str, str]] = {}
    routes: dict[tuple[str, str], dict[str, Any]] = {}
    apps: dict[tuple[str, str, str], dict[str, Any]] = {}
    grants: dict[tuple[str, str], tuple[int, str]] = {}
    node_rows: list[dict[str, Any]] = []
    active_route_count = 0

    grant_env_map = {
        (control_exec_env if env_id == control_env else env_id): env_id for env_id in allowed_env_ids
    }

    if database_file:
        db_path = Path(database_file)
        if _is_sqlite_file(db_path):
            with gateway_db.connection(db_path, readonly=True) as conn:
                for row in _safe_query(
                    conn,
                    "dify_workspaces",
                    "SELECT environment, tenant_id, workspace_id, setup_state "
                    "FROM dify_workspaces WHERE tenant_id != ?",
                    (DIFY_PLATFORM_WORKSPACE_ID,),
                ):
                    env_id = str(row["environment"])
                    if env_id not in allowed_env_ids:
                        continue
                    workspaces[(env_id, str(row["tenant_id"]))] = {
                        "id": str(row["workspace_id"] or ""),
                        "state": str(row["setup_state"] or "pending"),
                        "source": "runtime",
                    }
                has_agents = _table_exists(conn, "agents")
                version = "a.published_version" if has_agents else "NULL"
                join = (
                    "LEFT JOIN agents a ON a.tenant_id=o.tenant_id AND a.name=o.agent_name"
                    if has_agents
                    else ""
                )
                for row in _safe_query(
                    conn,
                    "operator_apps",
                    "SELECT o.environment, o.tenant_id, o.entry, o.app_id, "
                    "CASE WHEN json_valid(o.targets_json) THEN "
                    "json_extract(o.targets_json, '$.knowledge_base_ids[0]') END AS kb_id, "
                    f"{version} AS version_no FROM operator_apps o {join} "
                    "ORDER BY version_no DESC, o.app_id",
                ):
                    if row["environment"] not in allowed_env_ids or row["environment"] == control_env:
                        continue
                    apps.setdefault(
                        (row["environment"], row["tenant_id"], row["entry"]),
                        {
                            "app_id": row["app_id"],
                            "version_no": row["version_no"],
                            "kb_id": row["kb_id"] if isinstance(row["kb_id"], str) else "",
                        },
                    )
                # 正式对客知识授权在控制面 gateway.db 中同时覆盖控制环境与远端正式发布环境。
                for row in _safe_query(
                    conn,
                    "consumer_knowledge_grants",
                    """
                    SELECT environment, tenant_id, COUNT(*) AS cnt, MIN(knowledge_base_id) AS kb_id
                      FROM consumer_knowledge_grants
                     WHERE revoked_at IS NULL
                     GROUP BY environment, tenant_id
                    """,
                ):
                    stored_env = str(row["environment"])
                    mapped_env = grant_env_map.get(stored_env)
                    if mapped_env is None:
                        continue
                    grants[(mapped_env, str(row["tenant_id"]))] = (int(row["cnt"]), str(row["kb_id"]))
                if control_env in allowed_env_ids:
                    for row in _safe_query(
                        conn,
                        "execution_node_capabilities",
                        """
                        SELECT node_id, body, observed_at
                          FROM execution_node_capabilities
                         WHERE environment = ?
                         ORDER BY node_id
                        """,
                        (control_exec_env,),
                    ):
                        try:
                            observed_at = float(row["observed_at"])
                            if not math.isfinite(observed_at):
                                continue
                            parsed = json.loads(row["body"])
                        except (ValueError, TypeError):
                            parsed = {}
                        node_rows.append(
                            {
                                "node_id": str(row["node_id"]),
                                "observed_at": observed_at,
                                "body": parsed if isinstance(parsed, dict) else {},
                            }
                        )

    if control_env in allowed_env_ids:
        routes_target = Path(route_bindings_file) if route_bindings_file else Path(database_file or "")
        if str(routes_target):
            routes, active_route_count = _load_routes_from_db(routes_target, control_exec_env)

    return workspaces, routes, apps, grants, node_rows, active_route_count


def _task_summary(task: dict[str, Any] | None) -> dict[str, Any] | None:
    if task is None:
        return None
    result = task.get("result") if isinstance(task.get("result"), dict) else {}
    updated_at = task.get("updated_at")
    ts = float(updated_at) if isinstance(updated_at, (int, float)) and math.isfinite(updated_at) else 0.0
    return {
        "id": str(task["id"]),
        "action": str(task.get("action") or "site-preflight"),
        "tenant_id": str(task.get("tenant_id") or ""),
        "state": str(task["state"]),
        "phase": str(result.get("phase") or ""),
        "error_code": str(task.get("error_code") or ""),
        "updated_at": ts,
    }


def _find_latest(
    tasks: list[dict[str, Any]],
    actions: set[str],
    *,
    tenant_id: str | None = None,
    states: set[str] | None = None,
    result_field: str | None = None,
    confirmed_only: bool = False,
) -> dict[str, Any] | None:
    for item in tasks:
        if item.get("action") not in actions:
            continue
        if tenant_id is not None and item.get("tenant_id") != tenant_id:
            continue
        if states is not None and item.get("state") not in states:
            continue
        res = item.get("result")
        if confirmed_only:
            if item.get("state") not in {"observed", "expired"}:
                continue
            if not isinstance(res, dict) or res.get("state") not in {None, "observed"}:
                continue
        if result_field is not None and (not isinstance(res, dict) or not res.get(result_field)):
            continue
        return item
    return None


def _build_control_nodes(
    node_rows: list[dict[str, Any]],
    now: float,
    tools_digest: str,
    tool_names: list[str],
    gateway_version: str,
) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for row in node_rows:
        observed_at = row["observed_at"]
        age = max(0, int(now - observed_at))
        online = (now - observed_at) <= node_capabilities.MAX_AGE
        body = row["body"]
        raw_schemas = body.get("schemas")
        schemas = [str(s) for s in raw_schemas if isinstance(s, str)] if isinstance(raw_schemas, list) else []
        tool_contract = str(body.get("tool_contract") or "")
        compatible = bool(
            body.get("tools_sha256")
            and body.get("tools_sha256") == tools_digest
            and tool_contract in _VALID_TOOL_CONTRACTS
        )
        nodes.append(
            {
                "source": "heartbeat",
                "node_id": row["node_id"],
                "status": "online" if online else "stale",
                "observed_at": observed_at,
                "age_seconds": age,
                "version": gateway_version,
                "tool_contract": tool_contract,
                "schemas": schemas,
                "tools_compatible": compatible,
                "available_tools": list(tool_names) if compatible else [],
            }
        )
    return nodes


def _finite_timestamp(raw: Any) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return 0.0
    try:
        value = float(raw)
    except OverflowError:
        return 0.0
    return value if math.isfinite(value) and value > 0.0 else 0.0


def _load_release_states(registry_path: str, allowed: set[str]) -> dict[str, dict[str, Any]]:
    """只读加载 Day-2 发版与探活台账，仅保留当前身份授权环境，绝不触碰远端或泄密。"""
    if not registry_path:
        return {}
    try:
        assets_dir = release_governance.assets_dir_for_registry(registry_path)
        doc = release_governance.load_environment_release_states(assets_dir)
    except (PrivatePathError, OSError, ValueError, TypeError):
        return {}
    return {
        env: state
        for env, state in doc["environments"].items()
        if isinstance(state, dict) and ("*" in allowed or env in allowed)
    }


def _build_release_node_receipt(
    env_id: str,
    release_state: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """将 Day-2 release_governance 台账映射为兼容旧版总览视图的远端节点回执。"""
    if not isinstance(release_state, dict):
        return None
    raw_version = release_state.get("current_version")
    version = raw_version.strip() if isinstance(raw_version, str) else ""
    # 台账来自远端，只展示版本标识，不把路径、URL 或自由文本带到管理页。
    match = re.fullmatch(r"[vV]?([0-9][a-zA-Z0-9.+_-]{0,127})", version)
    version = match[1] if match else ""
    health_ok = release_state.get("health_ok")
    observed_at = _finite_timestamp(release_state.get("last_probed_at")) or _finite_timestamp(
        release_state.get("updated_at")
    )
    if not version and not isinstance(health_ok, bool):
        return None

    if health_ok is True:
        status = "observed"
    elif health_ok is False:
        status = "blocked"
    else:
        status = "unobserved"

    return {
        "source": "task_receipt",
        "node_id": env_id,
        "status": status,
        "observed_at": observed_at,
        "version": version,
        "remote_hostname": "",
        "service_user_present": None,
        "installation": "installed" if version else "",
        "task_id": "",
        "task_action": "release_probe",
    }


def _build_remote_node_receipts(
    env_id: str,
    tasks: list[dict[str, Any]],
    release_state: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """汇总远端受管任务与 Day-2 发版台账点时回执；按最新有效观察选取，不与旧版本错配时间戳。"""
    release_receipt = _build_release_node_receipt(env_id, release_state)
    if release_receipt is not None:
        # 排队、领取和空结果到期只更新任务时间，不能盖过已观察到的版本。
        tasks = [t for t in tasks if t.get("state") in {"observed", "blocked", "expired"} and t.get("result")]
    host_task = _find_latest(tasks, {"host-verify"})
    install_task = _find_latest(tasks, {"candidate-install", "site-install"})
    preflight_task = _find_latest(tasks, {"site-preflight"})
    observing = [t for t in (host_task, install_task, preflight_task) if t is not None]
    if not observing:
        return [release_receipt] if release_receipt is not None else []

    evidence: dict[str, Any] = {}
    if host_task is not None and isinstance(host_task.get("result"), dict):
        raw_ev = host_task["result"].get("evidence")
        if isinstance(raw_ev, dict):
            evidence = raw_ev

    remote_hostname = str(evidence.get("remote_hostname") or "")
    service_user_present = (
        bool(evidence["service_user_present"]) if "service_user_present" in evidence else None
    )

    # 一个节点只有一个版本观测时间；较新的主机验收不能给旧版本续期。
    version_candidates = tasks if release_receipt else observing
    version_task = max(
        (
            t
            for t in version_candidates
            if t.get("action") in {"candidate-install", "site-install", "site-preflight"}
            and isinstance(t.get("result"), dict)
            and isinstance(t["result"].get("version"), str)
            and t["result"]["version"]
        ),
        key=lambda t: _finite_timestamp(t.get("updated_at")),
        default=None,
    )
    version = version_task["result"]["version"] if version_task else ""

    installation = ""
    confirmed_install = _find_latest(
        tasks,
        {"candidate-install", "site-install"},
        confirmed_only=True,
        result_field="installation",
    )
    if confirmed_install is not None:
        raw_inst = confirmed_install["result"].get("installation")
        if isinstance(raw_inst, str) and raw_inst != "not_executed":
            installation = raw_inst
    elif install_task is not None and isinstance(install_task.get("result"), dict):
        raw_inst = install_task["result"].get("installation")
        if isinstance(raw_inst, str):
            installation = raw_inst

    primary = max(observing, key=lambda t: float(t.get("updated_at") or 0.0))
    compare_versions = release_receipt is not None and bool(release_receipt["version"])
    if compare_versions and version_task is not None:
        primary = version_task
    states = {str(t["state"]) for t in observing}
    if "blocked" in states:
        status = "blocked"
    elif "reconcile" in states:
        status = "reconcile"
    elif "observed" in states and "expired" not in states:
        status = "observed"
    elif "expired" in states:
        status = "expired"
    else:
        status = "unobserved"

    observed_at = _finite_timestamp(primary.get("updated_at"))
    if release_receipt is not None and (
        (compare_versions and version_task is None) or release_receipt["observed_at"] > observed_at
    ):
        release_receipt.update(
            node_id=remote_hostname or env_id,
            remote_hostname=remote_hostname,
            service_user_present=service_user_present,
        )
        return [release_receipt]
    return [
        {
            "source": "task_receipt",
            "node_id": remote_hostname or env_id,
            "status": status,
            "observed_at": observed_at,
            "version": version,
            "remote_hostname": remote_hostname,
            "service_user_present": service_user_present,
            "installation": installation,
            "task_id": str(primary["id"]),
            "task_action": str(primary.get("action") or ""),
        }
    ]


def _build_tenant_capabilities(
    env_tasks: list[dict[str, Any]], tenant_id: str, now: float
) -> dict[str, dict[str, Any]]:
    """逐项独立选取最新业务验证回执，单能力复测不会掩盖同计划其余仍有效的能力结果。"""
    base = {
        cap: {"state": "unverified", "error_code": "", "observed_at": None, "task_id": ""}
        for cap in _CAPABILITY_KEYS
    }
    remaining = set(_CAPABILITY_KEYS)
    for task in env_tasks:
        if not remaining:
            break
        if task.get("action") != "candidate-validate" or task.get("tenant_id") != tenant_id:
            continue
        task_state = str(task["state"])
        task_id = str(task["id"])
        raw_updated = task.get("updated_at")
        updated_at = (
            float(raw_updated)
            if isinstance(raw_updated, (int, float)) and math.isfinite(raw_updated)
            else 0.0
        )
        result = task.get("result") if isinstance(task.get("result"), dict) else {}
        raw_expires = result.get("expires_at")
        result_expired = not (
            isinstance(raw_expires, (int, float)) and math.isfinite(raw_expires) and raw_expires > now
        )
        checks = result.get("checks") if isinstance(result.get("checks"), list) else []
        for entry in checks:
            if not isinstance(entry, dict):
                continue
            cap = str(entry.get("capability") or "")
            if cap not in remaining:
                continue
            if task_state == "expired" or result_expired:
                mapped = "expired"
            elif task_state == "cancelled":
                mapped = "unverified"
            else:
                raw = str(entry.get("state") or "pending")
                mapped = raw if raw in {"passed", "blocked", "pending"} else "pending"
            base[cap] = {
                "state": mapped,
                "error_code": str(entry.get("error_code") or ""),
                "observed_at": updated_at,
                "task_id": task_id,
            }
            remaining.remove(cap)
    return base


def _build_tenant_overview(
    env_id: str,
    tenant_id: str,
    tenant_name: str,
    effective_tenant: dict[str, Any] | None,
    draft_tenant: dict[str, Any] | None,
    *,
    is_control: bool,
    env_enabled: bool,
    now: float,
    workspaces: dict[tuple[str, str], dict[str, str]],
    control_routes: dict[tuple[str, str], dict[str, Any]],
    runtime_apps: dict[tuple[str, str, str], dict[str, Any]],
    all_grants: dict[tuple[str, str], tuple[int, str]],
    env_tasks: list[dict[str, Any]],
) -> dict[str, Any]:
    if effective_tenant is not None:
        tenant_flag = bool(effective_tenant.get("enabled"))
        effective_enabled = bool(env_enabled and tenant_flag)
        admission = "enabled" if effective_enabled else "disabled"
    else:
        admission = "draft_only"
        effective_enabled = False
    draft_enabled = (
        bool(draft_tenant.get("enabled"))
        if isinstance(draft_tenant, dict) and "enabled" in draft_tenant
        else None
    )

    ws = workspaces.get((env_id, tenant_id))
    if ws is None:
        ws_task = _find_latest(
            env_tasks,
            {"workspace-prepare"},
            tenant_id=tenant_id,
            result_field="workspace_id",
            confirmed_only=True,
        )
        ws_id = str(ws_task["result"]["workspace_id"]) if ws_task else ""
        ws = (
            {"id": ws_id, "state": "created", "source": "task_receipt"}
            if ws_id
            else {"id": "", "state": "unprepared", "source": "none"}
        )

    kb_task = _find_latest(
        env_tasks,
        {"knowledge-prepare"},
        tenant_id=tenant_id,
        result_field="knowledge_base_id",
        confirmed_only=True,
    )
    conn_task = _find_latest(
        env_tasks,
        {"knowledge-connect"},
        tenant_id=tenant_id,
        result_field="connection_id",
        confirmed_only=True,
    )
    kb_id = str(kb_task["result"]["knowledge_base_id"]) if kb_task else ""
    conn_id = str(conn_task["result"]["connection_id"]) if conn_task else ""
    active_grants, grant_kb = all_grants.get((env_id, tenant_id), (0, ""))
    if not is_control and not kb_id:
        kb_id = (
            runtime_apps.get((env_id, tenant_id, "consumer"), {}).get("kb_id")
            or runtime_apps.get((env_id, tenant_id, "operator"), {}).get("kb_id")
            or grant_kb
        )
    kb_state = (
        "ready" if (active_grants > 0 or (kb_id and conn_id)) else "prepared" if kb_id else "unprepared"
    )

    def _app_entry(entry_key: str, task_action: str) -> dict[str, Any]:
        if is_control:
            # 控制环境以实时运行路由表为准，同时受目录准入开关约束：停用租户/环境绝不标运行中。
            if (tenant_id, entry_key) in control_routes:
                entry = dict(control_routes[(tenant_id, entry_key)])
                if not effective_enabled:
                    entry["state"] = "disabled"
                return entry
        else:
            pub_task = _find_latest(env_tasks, {"environment-publish"}, tenant_id=tenant_id)
            managed = runtime_apps.get((env_id, tenant_id, entry_key))
            if managed and not pub_task:
                return {
                    "app_id": managed["app_id"],
                    "version_no": managed["version_no"],
                    "state": "active" if effective_enabled else "disabled",
                    "source": "runtime",
                }
            if (
                env_enabled
                and effective_enabled
                and pub_task
                and pub_task["state"] == "observed"
                and isinstance(pub_task.get("result"), dict)
            ):
                pub_res = pub_task["result"]
                if (
                    pub_res.get("activated") is True
                    and pub_res.get("phase") == "activated"
                    and pub_res.get("directory") == "synchronized"
                ):
                    pub_versions = (
                        pub_res.get("versions") if isinstance(pub_res.get("versions"), dict) else {}
                    )
                    item = pub_versions.get(entry_key)
                    if isinstance(item, dict) and item.get("app_id"):
                        ver = item.get("version_no")
                        return {
                            "app_id": str(item["app_id"]),
                            "version_no": int(ver) if type(ver) is int else None,
                            "state": "active",
                            "source": "task_receipt",
                        }
        prep_task = _find_latest(
            env_tasks,
            {task_action},
            tenant_id=tenant_id,
            result_field="app_id",
            confirmed_only=True,
        )
        if prep_task:
            return {
                "app_id": str(prep_task["result"]["app_id"]),
                "version_no": None,
                "state": "candidate",
                "source": "task_receipt",
            }
        return {"app_id": "", "version_no": None, "state": "unprepared", "source": "none"}

    tenant_tasks = [t for t in env_tasks if t.get("tenant_id") == tenant_id]
    return {
        "id": tenant_id,
        "name": tenant_name,
        "admission": admission,
        "effective_enabled": effective_enabled,
        "draft_enabled": draft_enabled,
        "workspace": ws,
        "knowledge": {
            "knowledge_base_id": kb_id,
            "connection_id": conn_id,
            "active_grants": active_grants,
            "state": kb_state,
        },
        "apps": {
            "operator": _app_entry("operator", "operator-prepare"),
            "consumer": _app_entry("consumer", "consumer-prepare"),
        },
        "capabilities": _build_tenant_capabilities(env_tasks, tenant_id, now),
        "accuracy_confirmed": False,
        "latest_task": _task_summary(tenant_tasks[0] if tenant_tasks else None),
    }


def _encoded_size(payload: Any) -> int:
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _bound_overview_size(overview: dict[str, Any], max_bytes: int) -> dict[str, Any]:
    """当超大租户目录接近桥 1 MiB 限额时按预算裁剪明细并显式标记 tenants_truncated。"""
    if _encoded_size(overview) <= max_bytes:
        return overview
    envs = overview["environments"]
    # 优先保留启用/已准备租户，其余按顺序收敛至安全上限。
    for limit in (200, 50, 10, 0):
        for env in envs:
            tenants = env["tenants"]
            if len(tenants) > limit:
                env["tenants"] = tenants[:limit]
                env["tenants_truncated"] = True
        if _encoded_size(overview) <= max_bytes:
            return overview
    return overview


def _assemble_overview(
    context: Any,
    body: dict[str, Any],
    allowed: set[str],
    draft_only_ids: list[str],
    draft_map: dict[str, dict[str, Any]],
    task_map: dict[str, list[dict[str, Any]]],
    *,
    release_states: dict[str, dict[str, Any]] | None = None,
    tolerate_runtime_errors: bool = False,
    session_environment: str = "",
) -> dict[str, Any]:
    settings = context.settings
    control_env = str(getattr(settings, "environment", "") or "")
    control_exec_env = str(getattr(settings, "execution_environment", "") or control_env)
    database_file = getattr(settings, "database_file", "")
    route_bindings_file = getattr(settings, "chat_route_bindings_file", "")

    effective_by_id: dict[str, dict[str, Any]] = {}
    ordered_ids: list[str] = []
    for row in body["environments"]:
        env_id = str(row["id"])
        if "*" in allowed or env_id in allowed:
            effective_by_id[env_id] = row
            ordered_ids.append(env_id)

    candidate_ids = set(ordered_ids)
    for env_id in draft_only_ids:
        if env_id not in candidate_ids:
            candidate_ids.add(env_id)
            ordered_ids.append(env_id)

    try:
        workspaces, control_routes, apps, grants, node_rows, active_route_count = _load_runtime_tables(
            database_file, route_bindings_file, candidate_ids, control_env, control_exec_env
        )
    except (OSError, sqlite3.Error, ValueError, TypeError):
        if not tolerate_runtime_errors:
            raise
        workspaces, control_routes, apps, grants, node_rows, active_route_count = (
            {},
            {},
            {},
            {},
            [],
            0,
        )

    tools_digest, tool_names = _operator_tools_metadata()
    gateway_version = _control_version()
    now = time.time()
    control_visible = bool(control_env and ("*" in allowed or control_env in candidate_ids))

    environments: list[dict[str, Any]] = []
    for env_id in ordered_ids:
        eff = effective_by_id.get(env_id)
        saved = draft_map.get(env_id)
        draft_body = saved["draft"] if saved and isinstance(saved.get("draft"), dict) else None
        is_control = bool(control_env and env_id == control_env)
        registry_changed = bool(saved and saved["registry_revision"] != body["revision"])
        if eff is not None:
            status = "active" if eff.get("enabled") else "disabled"
            enabled = bool(eff.get("enabled"))
            display_name = str(eff.get("name") or env_id)
        else:
            status = "draft_only"
            enabled = False
            display_name = str((draft_body or {}).get("name") or env_id)

        raw_eff_tenants = eff.get("tenants") if isinstance(eff, dict) else []
        raw_draft_tenants = (draft_body or {}).get("tenants")
        eff_list = (
            [t for t in raw_eff_tenants if isinstance(t, dict) and t.get("id")]
            if isinstance(raw_eff_tenants, list)
            else []
        )
        draft_list = (
            [t for t in raw_draft_tenants if isinstance(t, dict) and t.get("id")]
            if isinstance(raw_draft_tenants, list)
            else []
        )
        eff_tenants = {str(t["id"]): t for t in eff_list}
        draft_tenants = {str(t["id"]): t for t in draft_list}
        tenant_ids: list[str] = []
        for source_list in (eff_list, draft_list):
            for item in source_list:
                tid = str(item["id"])
                if tid not in tenant_ids:
                    tenant_ids.append(tid)

        env_tasks = task_map.get(env_id, [])
        tenants = [
            _build_tenant_overview(
                env_id,
                tid,
                str((eff_tenants.get(tid) or draft_tenants.get(tid) or {}).get("name") or tid),
                eff_tenants.get(tid),
                draft_tenants.get(tid),
                is_control=is_control,
                env_enabled=enabled,
                now=now,
                workspaces=workspaces,
                control_routes=control_routes,
                runtime_apps=apps,
                all_grants=grants,
                env_tasks=env_tasks,
            )
            for tid in tenant_ids
        ]

        env_release_state = (release_states or {}).get(env_id.lower())
        nodes = (
            _build_control_nodes(node_rows, now, tools_digest, tool_names, gateway_version)
            if is_control
            else _build_remote_node_receipts(env_id, env_tasks, env_release_state)
        )
        environments.append(
            {
                "id": env_id,
                "name": display_name,
                "is_control": is_control,
                "status": status,
                "enabled": enabled,
                "draft_revision": saved["revision"] if saved else None,
                "registry_changed": registry_changed,
                "tenant_count": len(tenants),
                "enabled_tenant_count": sum(1 for t in tenants if t["effective_enabled"]),
                "tenants_truncated": False,
                "active_route_count": active_route_count if is_control else 0,
                "nodes": nodes,
                "tenants": tenants,
                "latest_task": _task_summary(env_tasks[0] if env_tasks else None),
            }
        )

    return _bound_overview_size(
        {
            "schema": OVERVIEW_SCHEMA,
            "session_environment": session_environment or control_env,
            "control_environment": control_env if control_visible else "",
            "control_execution_environment": control_exec_env if control_visible else "",
            "control_version": gateway_version if control_visible else "",
            "generated_at": now,
            "registry_revision": int(body["revision"]),
            "environments": environments,
        },
        _MAX_OVERVIEW_BYTES,
    )


def build_overview_locked(
    context: Any,
    registry_path: str,
    identity: tuple[str, str, str],
    *,
    allowed_override: set[str] | None = None,
) -> dict[str, Any]:
    """短时持锁读取目录/草稿/任务快照，锁外记忆化校验漂移并输出受预算保护的只读总览。"""
    reference = getattr(context.settings, "environment_onboarding_file", "")
    with drafts._locked(registry_path):
        body = registry.load(registry_path)
        if body["schema"] != registry.MANAGED_SCHEMA:
            raise registry.RegistryError("ENVIRONMENT_REGISTRY_MIGRATION_REQUIRED")
        allowed = allowed_override if allowed_override is not None else drafts.access(body, identity)
        _, draft_only_ids, draft_map, raw_task_rows = _read_locked_snapshot(registry_path, allowed)
    task_map = _normalize_tasks(raw_task_rows, registry_path, reference)
    release_states = _load_release_states(registry_path, allowed)
    return _assemble_overview(
        context,
        body,
        allowed,
        draft_only_ids,
        draft_map,
        task_map,
        release_states=release_states,
        session_environment=identity[0],
    )


def catalogue_with_overview(
    context: Any,
    registry_path: str,
    identity: tuple[str, str, str],
    *,
    allowed_override: set[str] | None = None,
) -> dict[str, Any]:
    """在同一目录锁快照内产出 drafts 与受体积保护的总览，超限时自动省略内嵌总览以免锁死编辑。"""
    reference = getattr(context.settings, "environment_onboarding_file", "")
    with drafts._locked(registry_path):
        body = registry.load(registry_path)
        if body["schema"] != registry.MANAGED_SCHEMA:
            raise registry.RegistryError("ENVIRONMENT_REGISTRY_MIGRATION_REQUIRED")
        allowed = allowed_override if allowed_override is not None else drafts.access(body, identity)
        raw_draft_rows, draft_only_ids, draft_map, raw_task_rows = _read_locked_snapshot(
            registry_path, allowed
        )
    catalogue_result: dict[str, Any] = {
        "registry_revision": body["revision"],
        "session_environment": identity[0],
        "can_create": "*" in allowed,
        "effective": [
            {k: v for k, v in r.items() if k != "config_ref"}
            for r in body["environments"]
            if "*" in allowed or r["id"] in allowed
        ],
        "drafts": [
            {
                **{k: v for k, v in r.items() if k != "body"},
                "draft": json.loads(r["body"]),
                "state": "draft",
                "acceptance": "unverified",
                "registry_changed": r["registry_revision"] != body["revision"],
            }
            for r in raw_draft_rows
            if "*" in allowed or r["environment"] in allowed
        ],
    }
    try:
        base_size = _encoded_size(catalogue_result)
        remaining_budget = _MAX_EMBEDDED_CATALOGUE_BYTES - base_size
        if remaining_budget < 8192:
            catalogue_result["overview"] = None
        else:
            task_map = _normalize_tasks(raw_task_rows, registry_path, reference)
            release_states = _load_release_states(registry_path, allowed)
            overview = _assemble_overview(
                context,
                body,
                allowed,
                draft_only_ids,
                draft_map,
                task_map,
                release_states=release_states,
                tolerate_runtime_errors=True,
                session_environment=identity[0],
            )
            overview = _bound_overview_size(overview, remaining_budget)
            catalogue_result["overview"] = overview if _encoded_size(overview) <= remaining_budget else None
    except (OSError, ValueError, RuntimeError, sqlite3.Error, TypeError, KeyError, AttributeError):
        catalogue_result["overview"] = None
    return catalogue_result
