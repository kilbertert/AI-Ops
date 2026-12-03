"""向导目标库初始化、环境目录启用与客服插件连接。"""

from __future__ import annotations

import hashlib
import json
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

from aiops_diagnostics.common.private_files import ensure_private_directory, write_private_text
from aiops_diagnostics.common.scalar_rules import format_stored_time, now_utc
from aiops_diagnostics.consumer import agent_contract as flow
from aiops_diagnostics.consumer import consumer_documents
from aiops_diagnostics.consumer.knowledge_access import KnowledgeGrants, catalogue_token
from aiops_diagnostics.dify import (
    ConsoleApiSettings,
    DifyConsoleAdmin,
    DifyWorkspaceError,
    DifyWorkspaces,
    SelfServiceStore,
)
from aiops_diagnostics.execution import node_publication
from aiops_diagnostics.execution.chat_route_bindings import ENGINE_DIFY, ENGINE_NODE, ChatRouteBindingStore
from aiops_diagnostics.gateway import gateway_schema
from aiops_diagnostics.onboarding import (
    consumer_prep,
    infra_orchestrator,
    registry,
    self_service_prepare,
)
from aiops_diagnostics.onboarding.release import register_seed_consumer
from aiops_diagnostics.operator import operator_agent
from aiops_diagnostics.publication.agent_lifecycle import AgentConfig, AgentStore
from aiops_diagnostics.publication.agent_spec import AgentSpec, default_consumer_tools

NATIVE_SEED_CONTRACT = 1


class WizardProvisionError(RuntimeError):
    """控制面一键装配或正式目录启用失败的稳定错误码异常。"""


def _ensure_workspace_record(db_path: Path, tenant_id: str, env: str, workspace_id: str, owner: str) -> None:
    """在指定 gateway.db 内幂等写入已创建的 Dify workspace 归属记录。"""
    ws_store = DifyWorkspaces(db_path)
    existing_ws = ""
    with suppress(DifyWorkspaceError):
        existing_ws = ws_store.resolve(tenant_id, env)
    if existing_ws == workspace_id:
        return
    if existing_ws or not ws_store.claim(tenant_id, env, owner=owner, lease_seconds=60):
        raise WizardProvisionError("ENVIRONMENT_SEED_WORKSPACE_CHANGED")
    ws_store.mark_created(tenant_id, env, workspace_id, exclusive=True)


def _wizard_dir(registry_path: str | Path, environment: str) -> Path:
    assets_root = Path(registry_path).resolve().parent.parent / "onboarding-assets"
    ensure_private_directory(assets_root)
    target = assets_root / f"wizard-{environment}"
    ensure_private_directory(target)
    return target


def _select_consumer_source(settings: Any, context: Any) -> dict[str, Any]:
    """从控制面现役正式航道自动选择最新可用客户端 Chatflow 模板。"""
    route_file = getattr(settings, "chat_route_bindings_file", "")
    exec_env = str(getattr(settings, "execution_environment", "") or "41")
    db_file = str(getattr(settings, "database_file", "") or "")
    candidates: list[dict[str, Any]] = []
    if route_file and Path(route_file).is_file():
        for route in ChatRouteBindingStore(route_file).all():
            if (
                route.environment == exec_env
                and route.entry == "consumer"
                and route.scenario == "consumer_service"
                and route.active
                and route.workflow_id
            ):
                candidates.append(
                    {
                        "app_id": route.app_id,
                        "tenant_id": route.tenant_id,
                        "agent_id": route.agent_id,
                        "version_no": route.agent_version_no,
                    }
                )
    if not candidates and db_file and Path(db_file).is_file():
        for route in ChatRouteBindingStore(db_file).all():
            if (
                route.entry == "consumer"
                and route.scenario == "consumer_service"
                and route.active
                and route.workflow_id
            ):
                candidates.append(
                    {
                        "app_id": route.app_id,
                        "tenant_id": route.tenant_id,
                        "agent_id": route.agent_id,
                        "version_no": route.agent_version_no,
                    }
                )
    if not candidates or getattr(context, "agent_manager", None) is None:
        raise WizardProvisionError("ENVIRONMENT_CONSUMER_SOURCE_UNAVAILABLE")
    for item in candidates:
        try:
            snap = context.agent_manager.store.version(
                item["agent_id"], item["tenant_id"], item["version_no"]
            ).snapshot
            workflow = snap.get("workflow") or {}
            if flow.agent_enabled(workflow):
                return {
                    "app_id": item["app_id"],
                    "name": snap.get("name", item["app_id"]),
                    "tenant_id": item["tenant_id"],
                    "agent_id": item["agent_id"],
                    "version_no": item["version_no"],
                    "workflow": workflow,
                }
        except Exception:
            continue
    raise WizardProvisionError("ENVIRONMENT_CONSUMER_SOURCE_UNAVAILABLE")


def _environment_tenants(registry_path, environment):
    return next(
        (row["tenants"] for row in registry.load(registry_path)["environments"] if row["id"] == environment),
        [],
    )


def _build_environment_registry_doc(
    *,
    environment: str,
    api_domain: str,
    tenant_id: str,
    enabled: bool,
    tenants: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """生成符合 `EnvironmentRegistry` 非托管（`aiops-environment-registry/1`）契约的环境清单。"""
    gw = f"https://{api_domain}"
    return {
        "schema": "aiops-environment-registry/1",
        "revision": 1,
        "environments": [
            {
                "id": environment,
                "enabled": enabled,
                "gateway_url": gw,
                "cpms_base_url": f"{gw}/charging-pile",
                "config_ref": f"/etc/aiops-access-{environment}/production.env",
                "tenants": [{"id": str(t["id"]), "enabled": bool(t.get("enabled"))} for t in tenants]
                if tenants
                else [{"id": tenant_id, "enabled": enabled}],
            }
        ],
        "audit": [{"revision": 1, "actor": "wizard-worker", "at": format_stored_time(now_utc())}],
    }


def _upsert_control_registry(
    registry_path: str | Path,
    *,
    environment: str,
    customer_name: str,
    api_domain: str,
    tenant_id: str,
    tenant_name: str,
    config_ref: str,
    enabled: bool,
    actor: str,
) -> int:
    current = registry.load(registry_path)
    rev = int(current.get("revision") or 0)
    managers = list(current.get("managers") or [])
    envs = [dict(row) for row in (current.get("environments") or [])]
    gw = f"https://{api_domain}"
    new_tenant = {"id": tenant_id, "name": tenant_name or tenant_id, "enabled": enabled}
    matched = False
    for row in envs:
        if row.get("id") == environment:
            row["name"] = customer_name or row.get("name") or environment
            row["enabled"] = enabled or (
                row["enabled"] and any(t["enabled"] for t in row["tenants"] if t["id"] != tenant_id)
            )
            row["gateway_url"] = gw
            row["cpms_base_url"] = f"{gw}/charging-pile"
            row["company_gateway_url"] = gw
            row["config_ref"] = str(row.get("config_ref") or config_ref)
            tenants = [dict(t) for t in (row.get("tenants") or []) if t.get("id") != tenant_id]
            tenants.append(new_tenant)
            row["tenants"] = tenants
            matched = True
            break
    if not matched:
        envs.append(
            {
                "id": environment,
                "name": customer_name or environment,
                "enabled": enabled,
                "gateway_url": gw,
                "cpms_base_url": f"{gw}/charging-pile",
                "company_gateway_url": gw,
                "config_ref": config_ref,
                "tenants": [new_tenant],
            }
        )
    safe_actor = actor if registry.ACTOR_PATTERN.fullmatch(actor or "") else "wizard-worker"
    return registry.apply(
        Path(registry_path),
        envs,
        expected_revision=rev,
        actor=safe_actor,
        managers=managers,
    )


def consumer_seed_settings(seed_doc):
    flags = seed_doc.get("consumer_flags") or {}
    if not isinstance(flags, dict) or any(
        type(flags[k]) is not bool
        for k in ("live_order_status", "live_billing_record", "photo_enabled")
        if k in flags
    ):
        raise WizardProvisionError("ENVIRONMENT_CONSUMER_SPEC_MISMATCH")
    return {
        "callback_version": 6,
        "photo_enabled": bool(flags.get("photo_enabled", False)),
        "content": {
            "schema": consumer_documents.SCHEMA,
            "tenant_id": str(seed_doc["tenant_id"]),
            "environment": str(seed_doc["environment"]),
            "state": "published",
            "mode": "documents",
        },
        "knowledge_base_ids": [str(seed_doc["consumer_kb_id"])],
        "live_order_status": bool(flags.get("live_order_status", True)),
        "live_billing_record": bool(flags.get("live_billing_record", True)),
    }


def checked_consumer_seed(seed_doc):
    """在安装写盘前和种库事务前使用同一套规范/作用域检查。"""
    for key in (
        "environment",
        "tenant_id",
        "workspace_id",
        "operator_app_id",
        "consumer_app_id",
        "operator_manifest_text",
        "consumer_kb_id",
        "agent_runs_path",
        "key_dir",
    ):
        if not isinstance(seed_doc.get(key), str) or not seed_doc[key].strip():
            raise WizardProvisionError("ENVIRONMENT_INCOMPLETE_NATIVE_SEED")
    con_app_id = seed_doc["consumer_app_id"]
    con_workflow_id = str(seed_doc.get("consumer_workflow_id") or "")
    if seed_doc.get("native_seed_contract") == NATIVE_SEED_CONTRACT and not con_workflow_id:
        raise WizardProvisionError("ENVIRONMENT_INCOMPLETE_NATIVE_SEED")
    consumer_kb_id = seed_doc["consumer_kb_id"]
    settings = consumer_seed_settings(seed_doc)
    consumer_snapshot = {"app_id": con_app_id, "workflow_id": con_workflow_id, "consumer_service": settings}
    if (
        seed_doc.get("native_seed_contract") == NATIVE_SEED_CONTRACT
        and not {"consumer_agent_spec", "native_operator_model"} <= seed_doc.keys()
    ):
        raise WizardProvisionError("ENVIRONMENT_INCOMPLETE_NATIVE_SEED")
    if seed_doc.get("consumer_agent_spec") is not None:
        spec = AgentSpec.from_dict(seed_doc["consumer_agent_spec"])
        if (
            spec.entry != "consumer"
            or spec.knowledge_base_ids != (consumer_kb_id,)
            or spec.content_snapshot != settings["content"]
            or (spec.live_order_status and not settings["live_order_status"])
            or (spec.live_billing_record and not settings["live_billing_record"])
            or spec.allowed_tools
            != default_consumer_tools(
                live_order_status=spec.live_order_status, live_billing_record=spec.live_billing_record
            )
        ):
            raise WizardProvisionError("ENVIRONMENT_CONSUMER_SPEC_MISMATCH")
        consumer_snapshot["agent_spec"] = spec.to_dict()

    model = seed_doc.get("native_operator_model")
    if model is not None:
        spec = node_publication.operator_snapshot(seed_doc["operator_manifest_text"], (model,))
        if "agent_spec" not in spec:
            raise WizardProvisionError("ENVIRONMENT_OPERATOR_SPEC_MISMATCH")
    return consumer_snapshot


def seed_target_gateway_db(db_path: str | Path, seed_doc: dict[str, Any]) -> dict[str, Any]:
    """在目标客户机使用安装好的当前版 schema 初始化并写入双端正式路由绑定。"""
    db = Path(db_path).expanduser().resolve()
    ensure_private_directory(db.parent)
    gateway_schema.ensure(db)

    env = str(seed_doc["environment"])
    tenant_id = str(seed_doc["tenant_id"])
    workspace_id = str(seed_doc["workspace_id"])
    op_app_id = str(seed_doc["operator_app_id"])
    con_app_id = str(seed_doc["consumer_app_id"])
    con_workflow_id = str(seed_doc.get("consumer_workflow_id") or "")
    consumer_kb_id = str(seed_doc["consumer_kb_id"])
    agent_runs_path = str(seed_doc["agent_runs_path"])
    key_dir = str(seed_doc["key_dir"])

    consumer_snapshot = checked_consumer_seed(seed_doc)
    settings = consumer_snapshot["consumer_service"]

    _ensure_workspace_record(db, tenant_id, env, workspace_id, "wizard-worker")
    grants = KnowledgeGrants(db)
    store = SelfServiceStore(db)
    agents = AgentStore(db)
    bindings = ChatRouteBindingStore(db)

    with store.connection(write=True) as conn:
        register_seed_consumer(
            store,
            grants,
            conn,
            env=env,
            tenant=tenant_id,
            workspace=workspace_id,
            app_id=con_app_id,
            actor="wizard-worker",
            settings={
                k: settings[k]
                for k in ("knowledge_base_ids", "live_order_status", "live_billing_record", "photo_enabled")
            },
        )
        op_row = store.app(op_app_id, connection=conn)
        if op_row and (
            op_row["environment"],
            op_row["tenant_id"],
            op_row["workspace_id"],
            op_row["entry"],
        ) != (env, tenant_id, workspace_id, "operator"):
            raise WizardProvisionError("ENVIRONMENT_SEED_APP_MISMATCH")
        if op_row is None:
            store.register(
                app_id=op_app_id,
                tenant_id=tenant_id,
                workspace_id=workspace_id,
                agent_name=f"operator-{env}",
                profile_id=f"operator-{env}",
                actor="wizard-worker",
                entry="operator",
                environment=env,
                connection=conn,
            )
        for entry in ("operator", "consumer"):
            operator = entry == "operator"
            scenario = "operator_order_diagnosis" if operator else "consumer_service"
            engine = ENGINE_NODE if operator else ENGINE_DIFY
            app_id = op_app_id if operator else con_app_id
            old = bindings.get(env, tenant_id, entry, scenario, connection=conn)
            if old and (not old.active or old.app_id != app_id):
                raise WizardProvisionError("ENVIRONMENT_SEED_ROUTE_CHANGED")
            if old and old.engine != engine:
                # 向导只修复自己的旧引擎版本，不接管已经迁移的原生路由。
                continue
            snapshot = (
                {
                    "app_id": op_app_id,
                    "workflow_id": "",
                    **node_publication.operator_snapshot(
                        str(seed_doc["operator_manifest_text"]), (seed_doc.get("native_operator_model"),)
                    ),
                }
                if operator
                else consumer_snapshot
            )
            if old:
                previous = agents.version(
                    old.agent_id, tenant_id, old.agent_version_no, connection=conn
                ).snapshot
                if old.updated_by not in ("wizard-worker", "") or previous == snapshot:
                    continue
                if (
                    previous.get("agent_spec") is not None
                    and seed_doc.get("native_seed_contract") != NATIVE_SEED_CONTRACT
                ):
                    if {k: v for k, v in previous.items() if k != "agent_spec"} == snapshot:
                        continue
                    raise WizardProvisionError("ENVIRONMENT_WIZARD_WORKER_UPGRADE_REQUIRED")
                agent = agents.get(old.agent_id, tenant_id, connection=conn)
                if agent.status == "published":
                    agent = agents.fork_draft(agent.agent_id, tenant_id, agent.revision, connection=conn)
            else:
                agent = agents.create(
                    tenant_id,
                    f"{entry}-{env}",
                    f"V2.1 self-service onboarded {entry} agent",
                    AgentConfig(
                        agent_type="operations" if operator else "customer",
                        prompt=operator_agent.sop() if operator else "",
                        knowledge_base_ids=() if operator else (consumer_kb_id,),
                        model="deepseek-v4-1-flash-261017",
                        output_contract="diagnosis-v1" if operator else "blocks-v1",
                    ),
                    "wizard-worker",
                    connection=conn,
                )
            version = agents.publish(
                agent.agent_id, tenant_id, agent.revision, snapshot, "wizard-worker", connection=conn
            )
            bindings.publish(
                environment=env,
                tenant_id=tenant_id,
                entry=entry,
                scenario=scenario,
                engine=engine,
                agent_id=agent.agent_id,
                agent_version_no=version.version_no,
                app_id=app_id,
                node_config_file=agent_runs_path if operator else "",
                workflow_id="" if operator else con_workflow_id,
                workflow_key_ref="" if operator else f"{key_dir}/{con_app_id}.key",
                expected_revision=old.revision if old else 0,
                updated_by="wizard-worker",
                connection=conn,
            )

    return {"ok": True, "environment": env, "tenant_id": tenant_id}


def activate_environment_registry(
    context: Any,
    registry_path: str | Path,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """正式发布 Step 5：启用 41 主目录及客户机 `environment.json`。"""
    env = infra_orchestrator._validate_environment(str(payload.get("environment") or ""))
    tenant_id = str(payload.get("tenant_id") or "").strip()
    if not tenant_id:
        raise WizardProvisionError("ENVIRONMENT_WIZARD_TENANT_REQUIRED")
    customer_name = str(payload.get("customer_name") or env).strip() or env
    tenant_name = str(payload.get("tenant_name") or tenant_id).strip() or tenant_id
    gateway_url = str(payload.get("gateway_url") or "").strip()
    api_domain = urlsplit(gateway_url).hostname or infra_orchestrator._validate_domain(
        str(payload.get("api_domain") or "")
    )
    actor = str(payload.get("actor") or "wizard-worker").strip() or "wizard-worker"
    wdir = _wizard_dir(registry_path, env)

    updated = _upsert_control_registry(
        registry_path,
        environment=env,
        customer_name=customer_name,
        api_domain=api_domain,
        tenant_id=tenant_id,
        tenant_name=tenant_name,
        config_ref=str(wdir / "template.env"),
        enabled=True,
        actor=actor,
    )
    active_env_doc = _build_environment_registry_doc(
        environment=env,
        api_domain=api_domain,
        tenant_id=tenant_id,
        enabled=True,
        tenants=_environment_tenants(registry_path, env),
    )
    active_env_file = wdir / "active-environment.json"
    write_private_text(active_env_file, json.dumps(active_env_doc, ensure_ascii=False, sort_keys=True) + "\n")
    return {
        "ok": True,
        "environment": env,
        "tenant_id": tenant_id,
        "registry_revision": int(updated),
        "environment_json_path": str(active_env_file),
        "environment_json_sha256": hashlib.sha256(active_env_file.read_bytes()).hexdigest(),
    }


def connect_consumer_plugin(
    context: Any,
    registry_path: str | Path,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """客户机 Nginx 入口就绪后，将 Dify consumer_knowledge 插件切回客户机公网域名 + ckc_ 凭据。"""
    _ = registry_path
    settings = context.settings
    env = infra_orchestrator._validate_environment(str(payload.get("environment") or ""))
    api_domain = infra_orchestrator._validate_domain(str(payload.get("api_domain") or ""))
    tenant_id = str(payload.get("tenant_id") or "").strip()
    workspace_id = str(payload.get("workspace_id") or "").strip()
    consumer_kb_id = str(payload.get("consumer_kb_id") or "").strip()
    if not tenant_id or not workspace_id or not consumer_kb_id:
        raise WizardProvisionError("ENVIRONMENT_WIZARD_INVALID")
    internal_secret = str(getattr(settings, "internal_token_secret", "") or "").strip()
    if not internal_secret:
        raise WizardProvisionError("ENVIRONMENT_WIZARD_SECRET_REQUIRED")

    console = DifyConsoleAdmin(
        ConsoleApiSettings(settings.dify_console_base_url, settings.dify_console_api_key)
    )
    consumer_source = _select_consumer_source(settings, context)
    con_doc = consumer_prep.document(consumer_source, consumer_kb_id)
    target_gateway = f"https://{api_domain}"
    token = catalogue_token(internal_secret, env, workspace_id)
    self_service_prepare.consumer_plugin(
        console,
        workspace_id,
        SimpleNamespace(public_base_url=target_gateway),
        token,
        con_doc,
    )
    return {"ok": True, "connected": True, "gateway_url": target_gateway}
