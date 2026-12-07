"""控制面 V2.1 自助开通租户工作区、双端知识与运行制品包装配器（运行于 41 进程内，ADR-0358）。

职责边界：
1. 在 41 控制面进程内部复用既有 `DifyWorkspaces`、`KbAdminClient`、`DifyConsoleAdmin`、`service_keys`
   与 `registry` 原语，为新接入环境及租户准备幂等、隔离的 Dify/KB/双端应用资源；
2. 仅从 `wizard-templates/<env>.env` 与当前受管 `settings` 组合客户机 `template.env` 与
   `nginx-user-ingress-auth.conf`（`0600` 落盘 `/var/lib/aiops-41/onboarding-assets/wizard-<env>/`），
   严禁通过 HTTP 响应回传任何明文密码、API Key 或内部密钥；
3. 提供发布步的 `activate_environment_registry`：将环境与租户在 41 主目录切换为 `enabled=True`
   并生成目标端启用版 `environment.json`。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import secrets
import shutil
import tarfile
import uuid
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

from dotenv import dotenv_values

from aiops_diagnostics.common.private_files import (
    ensure_private_directory,
    validate_private_file,
    write_private_text,
)
from aiops_diagnostics.consumer.knowledge_access import KnowledgeGrants
from aiops_diagnostics.dify import (
    KNOWLEDGE_CONNECTION_PATH,
    ConsoleApiSettings,
    DifyConsoleAdmin,
    DifyDslClient,
    DifyDslSource,
    DifyInnerApi,
    DifyWorkspaces,
    InnerApiSettings,
    SelfServiceStore,
    ensure_knowledge_connection,
    ensure_service_key,
    ensure_workspace,
    workflow_content,
)
from aiops_diagnostics.execution import execution_manifest
from aiops_diagnostics.knowledge import knowledge_delegation
from aiops_diagnostics.knowledge.kb_onboarding import (
    KbAdminClient,
    OnboardError,
    derive_email,
    generate_password,
)
from aiops_diagnostics.knowledge.tenant_scope import knowledge_tenant
from aiops_diagnostics.onboarding import (
    candidate_knowledge,
    consumer_prep,
    data_preflight,
    infra_orchestrator,
    operator_prep,
    registry,
    self_service_prepare,
    wizard_runtime,
    wizard_target_seed,
)
from aiops_diagnostics.onboarding.release import consumer_spec_fields, register_seed_consumer
from aiops_diagnostics.onboarding.wizard_target_seed import (
    WizardProvisionError,
    _build_environment_registry_doc,
    _ensure_workspace_record,
    _environment_tenants,
    _select_consumer_source,
    _upsert_control_registry,
    _wizard_dir,
)
from aiops_diagnostics.operator import operator_agent, operator_tools
from aiops_diagnostics.operator.ops_provider import ensure_node_provider

seed_target_gateway_db = wizard_target_seed.seed_target_gateway_db
activate_environment_registry = wizard_target_seed.activate_environment_registry
connect_consumer_plugin = wizard_target_seed.connect_consumer_plugin

NODE_RUNTIME_ENV_ROOT = Path("/etc/aiops-node-runtime/environments")


def _quote_env(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "")
    return f'"{escaped}"'


def _is_loopback_url(url: str) -> bool:
    host = urlsplit(url.strip()).hostname or ""
    return host in {"127.0.0.1", "localhost", "::1"}


def _read_existing_env_secret(path: Path, key: str) -> str:
    if not path.is_file():
        return ""
    vals = dotenv_values(path)
    return str(vals.get(key) or "").strip()


def _resolve_tenant(
    registry_path: str | Path,
    environment: str,
    requested_tenant_id: str,
    requested_tenant_name: str,
    upms_url: str,
) -> tuple[str, str]:
    tid = requested_tenant_id.strip()
    tname = requested_tenant_name.strip()
    if tid and tname:
        return tid, tname
    body = registry.load(registry_path)
    for row in body.get("environments", []):
        if row.get("id") == environment:
            for item in row.get("tenants") or []:
                if not tid or item.get("id") == tid:
                    return str(item.get("id") or tid), str(item.get("name") or tname or tid)
    if upms_url:
        probe = data_preflight._default_upms_tenants_probe(upms_url)
        tenants = list(probe.get("tenants") or [])
        if tid:
            for item in tenants:
                if str(item.get("id") or "") == tid:
                    return tid, str(item.get("name") or tname or tid)
            return tid, tname or tid
        if tenants:
            first = tenants[0]
            return str(first.get("id") or ""), str(first.get("name") or first.get("id") or "")
    if tid:
        return tid, tname or tid
    raise WizardProvisionError("ENVIRONMENT_WIZARD_TENANT_REQUIRED")


def _ensure_kb_pair(
    settings: Any,
    *,
    environment: str,
    tenant_id: str,
) -> tuple[str, str]:
    base_url = str(getattr(settings, "kb_service_base_url", "") or "").strip().rstrip("/")
    if not base_url:
        raise WizardProvisionError("ENVIRONMENT_KB_SERVICE_UNCONFIGURED")
    scoped = knowledge_tenant(tenant_id, environment)
    domain = str(getattr(settings, "ragflow_tenant_domain", "") or "aiops.local").strip() or "aiops.local"
    admin = KbAdminClient(base_url, environment=environment)
    headers = {"tenant-id": scoped}
    cur_code, _ = wizard_runtime._http_json("GET", f"{base_url}/kb/tenants/current", headers)
    if cur_code != 200:
        with suppress(OnboardError):
            admin.register_tenant(
                tenant_id=tenant_id,
                email=derive_email(scoped, domain=domain),
                password=generate_password(),
            )
        with suppress(OnboardError):
            admin.repair_models(tenant_id)
        recheck_code, _ = wizard_runtime._http_json("GET", f"{base_url}/kb/tenants/current", headers)
        if recheck_code != 200:
            raise WizardProvisionError("ENVIRONMENT_KB_TENANT_UNAVAILABLE")

    list_code, list_body = wizard_runtime._http_json("GET", f"{base_url}/kb/knowledge-bases", headers)
    if list_code != 200:
        raise WizardProvisionError("ENVIRONMENT_KB_LIST_FAILED")
    existing = wizard_runtime._extract_kbs_list(list_body)

    def _find_or_create(role: str) -> str:
        prefix = f"{role}-kb-"
        keyword = "对客" if role == "consumer" else "管家"
        for item in existing:
            name = str(item.get("name") or "")
            if name.startswith(prefix) or keyword in name:
                kb_id = str(item.get("id") or item.get("knowledge_base_id") or "")
                if kb_id:
                    return kb_id
        create_name = f"{prefix}{environment}"
        desc = (
            "客户对客客服知识库（自助开通自动创建）"
            if role == "consumer"
            else "管家运维诊断知识库（自助开通自动创建）"
        )
        c_code, c_body = wizard_runtime._http_json(
            "POST",
            f"{base_url}/kb/knowledge-bases",
            headers,
            {"name": create_name, "description": desc},
        )
        if c_code not in (200, 201):
            raise WizardProvisionError("ENVIRONMENT_KB_CREATE_FAILED")
        data_obj = (
            c_body.get("data")
            if isinstance(c_body, dict) and isinstance(c_body.get("data"), dict)
            else c_body
        )
        kb_id = str((data_obj or {}).get("id") or (data_obj or {}).get("knowledge_base_id") or "")
        if not kb_id:
            raise WizardProvisionError("ENVIRONMENT_KB_ID_UNRESOLVED")
        return kb_id

    return _find_or_create("consumer"), _find_or_create("operator")


def prepare_native_operator_defaults(
    database_file: Path,
    *,
    environment: str,
    tenant_id: str,
    profile_id: str,
    actor: str,
    workspace_id: str = "",
) -> dict[str, Any]:
    """零 Dify 依赖初始化新租户管家默认配置（ADR-0377）。"""
    return operator_prep.prepare_native_operator(
        database_file,
        environment=environment,
        tenant_id=tenant_id,
        profile_id=profile_id,
        actor=actor,
        workspace_id=workspace_id,
    )


def _wizard_app_name(store, apps, env, tenant_id, entry):
    name = f"aiops-{entry}-{env}"
    owners = {row["app_id"]: row["tenant_id"] for row in store.apps(entry) if row["environment"] == env}
    base_ids = {a["id"] for a in apps if a.get("name") == name}
    if (not base_ids and any(owner != tenant_id for owner in owners.values())) or any(
        owners.get(app_id, tenant_id) != tenant_id for app_id in base_ids
    ):
        return f"{name}-{tenant_id}"
    return name


def _merge_runtime_doc(wdir, name, doc, field, keep):
    directory = ensure_private_directory(wdir / "runtime")
    path = directory / name
    archive = wdir / "runtime-bundle.tar"
    previous = None
    if path.exists() or path.is_symlink():
        validate_private_file(path)
        previous = json.loads(path.read_text())
    elif archive.exists():
        # 旧向导只留下 tar，没有独立的 runtime JSON。
        validate_private_file(archive)
        with tarfile.open(archive) as bundle:
            member = bundle.getmember("runtime/" + name)
            if not member.isfile() or member.size > 1048576:
                raise WizardProvisionError("ENVIRONMENT_WIZARD_RUNTIME_INVALID")
            previous = json.load(bundle.extractfile(member))
    if previous is not None:
        if previous["schema"] != doc["schema"] or previous.get("base_url") != doc.get("base_url"):
            raise WizardProvisionError("ENVIRONMENT_WIZARD_RUNTIME_INVALID")
        doc[field] = [item for item in previous[field] if keep(item)] + doc[field]
    write_private_text(path, json.dumps(doc, sort_keys=True) + "\n")


def _merge_tenant_runtime(wdir, env, tenant_id, con_app_id, consumer_targets_doc, delegation_doc):
    _merge_runtime_doc(
        wdir,
        "consumer-targets.json",
        consumer_targets_doc,
        "targets",
        lambda row: row["environment"] == env and row["tenant_id"] != tenant_id,
    )

    def sibling_capability(row):
        scope = knowledge_delegation.parse_id(row["knowledge_id"])
        return scope[0] == env and scope[1] != tenant_id and scope[3] != con_app_id

    _merge_runtime_doc(wdir, "knowledge-delegation.json", delegation_doc, "capabilities", sibling_capability)


def prepare_control_plane_bundle(
    context: Any,
    registry_path: str | Path,
    payload: dict[str, Any],
    *,
    native_operator: bool = False,
) -> dict[str, Any]:
    """在 41 进程内幂等装配 Dify 工作区、双知识库、双应用、keys 与客户机运行制品包。"""
    settings = context.settings
    from aiops_diagnostics.onboarding.wizard_target_seed import NATIVE_SEED_CONTRACT

    seed_contract = payload.get("native_seed_contract")
    if type(seed_contract) is not int or seed_contract != NATIVE_SEED_CONTRACT:
        raise WizardProvisionError("ENVIRONMENT_WIZARD_WORKER_UPGRADE_REQUIRED")
    env = infra_orchestrator._validate_environment(str(payload.get("environment") or ""))
    api_domain = infra_orchestrator._validate_domain(str(payload.get("api_domain") or ""))
    customer_name = str(payload.get("customer_name") or env).strip() or env
    actor = str(payload.get("actor") or "wizard-worker").strip() or "wizard-worker"
    local_port = int(payload.get("local_port") or 8788)

    tpl_src = Path(registry_path).resolve().parent / "wizard-templates" / f"{env}.env"
    if not tpl_src.is_file():
        raise WizardProvisionError("ENVIRONMENT_WIZARD_TEMPLATE_MISSING")
    tpl_vals = {k: str(v) for k, v in dotenv_values(tpl_src).items() if v is not None}

    upms_url = f"https://{api_domain}"
    tenant_id, tenant_name = _resolve_tenant(
        registry_path,
        env,
        str(payload.get("tenant_id") or ""),
        str(payload.get("tenant_name") or ""),
        upms_url,
    )

    wdir = _wizard_dir(registry_path, env)
    prev_tpl = wdir / "template.env"
    company_source_key = _read_existing_env_secret(
        prev_tpl, "AIOPS_GATEWAY_COMPANY_SOURCE_KEY"
    ) or secrets.token_hex(24)
    service_token = _read_existing_env_secret(
        prev_tpl, "AIOPS_GATEWAY_THIRD_SESSION_SERVICE_TOKEN"
    ) or secrets.token_hex(24)
    env_task_key = str(getattr(settings, "environment_task_key", "") or "").strip() or secrets.token_hex(24)
    internal_secret = str(getattr(settings, "internal_token_secret", "") or "").strip() or secrets.token_hex(
        32
    )
    media_secret = _read_existing_env_secret(
        prev_tpl, "AIOPS_GATEWAY_MEDIA_SIGNING_SECRET"
    ) or secrets.token_hex(24)

    runtime_dir_target = f"/etc/aiops-access-{env}/runtime"
    key_dir_target = f"/var/lib/aiops-access-{env}/keys"
    registry_target = f"/etc/aiops-access-{env}/registry/environment.json"

    raw_dify_chat_tpl = tpl_vals.get("AIOPS_GATEWAY_DIFY_CHAT_BASE_URL", "").strip()
    raw_dify_chat_settings = str(getattr(settings, "dify_chat_base_url", "") or "").strip()
    if raw_dify_chat_tpl and not _is_loopback_url(raw_dify_chat_tpl):
        remote_dify_chat_url = raw_dify_chat_tpl
    elif raw_dify_chat_settings and not _is_loopback_url(raw_dify_chat_settings):
        remote_dify_chat_url = raw_dify_chat_settings
    else:
        remote_dify_chat_url = (
            os.environ.get("AIOPS_WIZARD_PUBLIC_DIFY_CHAT_BASE_URL", "").strip()
            or "https://dify.ranlei.work:10443"
        )
    raw_kb_url = str(getattr(settings, "kb_service_base_url", "") or "").strip()
    remote_kb_url = "" if (not raw_kb_url or _is_loopback_url(raw_kb_url)) else raw_kb_url

    env_lines: dict[str, str] = {
        **tpl_vals,
        "AIOPS_GATEWAY_EXECUTION_ENVIRONMENT": env,
        "AIOPS_GATEWAY_BIND": "127.0.0.1",
        "AIOPS_GATEWAY_PORT": str(local_port),
        "AIOPS_GATEWAY_PUBLIC_BASE_URL": f"https://{api_domain}",
        "AIOPS_GATEWAY_CHARGING_STATUS_BASE_URL": f"https://{api_domain}/charging-pile",
        "AIOPS_UPMS_BASE_URL": f"https://{api_domain}/upms",
        "AIOPS_GATEWAY_DIFY_CHAT_BASE_URL": remote_dify_chat_url,
        "AIOPS_GATEWAY_KB_SERVICE_BASE_URL": remote_kb_url,
        "AIOPS_GATEWAY_ENVIRONMENT_TASK_KEY": env_task_key,
        "AIOPS_GATEWAY_INTERNAL_TOKEN_SECRET": internal_secret,
        "AIOPS_GATEWAY_MEDIA_SIGNING_SECRET": media_secret,
        "AIOPS_GATEWAY_COMPANY_JWT_KEY": str(getattr(settings, "company_jwt_key", "") or "").strip(),
        "AIOPS_GATEWAY_COMPANY_SOURCE_KEY": company_source_key,
        "AIOPS_GATEWAY_CONSUMER_CHATFLOW_ENABLED": "true",
        "AIOPS_GATEWAY_CONSUMER_ORDER_CHAT_ENABLED": "true",
        "AIOPS_GATEWAY_THIRD_SESSION_KEY_PREFIX": (
            tpl_vals.get("AIOPS_GATEWAY_THIRD_SESSION_KEY_PREFIX")
            or str(getattr(settings, "third_session_key_prefix", "") or "")
            or "app:3rd_session:"
        ),
        "AIOPS_GATEWAY_THIRD_SESSION_SERVICE_TOKEN": service_token,
        "AIOPS_GATEWAY_ENVIRONMENT_REGISTRY_FILE": registry_target,
        "AIOPS_GATEWAY_OPERATOR_PROFILES_FILE": f"{runtime_dir_target}/operator-profiles.json",
        "AIOPS_GATEWAY_CONSUMER_PUBLICATION_TARGETS_FILE": f"{runtime_dir_target}/consumer-targets.json",
        "AIOPS_GATEWAY_KNOWLEDGE_DELEGATION_FILE": (
            "" if remote_kb_url else f"{runtime_dir_target}/knowledge-delegation.json"
        ),
        "AIOPS_MYSQL_DATABASE": tpl_vals.get("AIOPS_MYSQL_DATABASE") or "cloud_charging_pile",
        "AIOPS_MAX_ORDER_WINDOW_HOURS": tpl_vals.get("AIOPS_MAX_ORDER_WINDOW_HOURS", "168"),
        "AIOPS_QUERY_TIMEOUT_SECONDS": tpl_vals.get("AIOPS_QUERY_TIMEOUT_SECONDS", "15"),
        "AIOPS_SSH_ENABLED": "false",
    }
    for installer_owned in (
        "AIOPS_GATEWAY_ENVIRONMENT",
        "AIOPS_GATEWAY_DATABASE_FILE",
        "AIOPS_GATEWAY_SERVER_CONFIG_FILE",
        "AIOPS_GATEWAY_CHAT_ROUTE_BINDINGS_FILE",
        "AIOPS_GATEWAY_CHAT_DIFY_KEY_DIR",
    ):
        env_lines.pop(installer_owned, None)
    tpl_text = "\n".join(f"{k}={_quote_env(v)}" for k, v in sorted(env_lines.items()) if v != "") + "\n"
    write_private_text(prev_tpl, tpl_text)
    config_sha = hashlib.sha256(prev_tpl.read_bytes()).hexdigest()

    runtime_ptr_keys = {
        "AIOPS_GATEWAY_ENVIRONMENT_REGISTRY_FILE",
        "AIOPS_GATEWAY_OPERATOR_PROFILES_FILE",
        "AIOPS_GATEWAY_CONSUMER_PUBLICATION_TARGETS_FILE",
        "AIOPS_GATEWAY_KNOWLEDGE_DELEGATION_FILE",
    }
    bootstrap_lines = {k: v for k, v in env_lines.items() if k not in runtime_ptr_keys}
    bootstrap_text = (
        "\n".join(f"{k}={_quote_env(v)}" for k, v in sorted(bootstrap_lines.items()) if v != "") + "\n"
    )
    bootstrap_file = wdir / "bootstrap.env"
    write_private_text(bootstrap_file, bootstrap_text)
    bootstrap_sha = hashlib.sha256(bootstrap_file.read_bytes()).hexdigest()

    assets_root = Path(registry_path).resolve().parent.parent / "onboarding-assets"
    cfg_dir = assets_root / f"configuration-{config_sha}"
    ensure_private_directory(cfg_dir)
    cfg_file = cfg_dir / "template.env"
    write_private_text(cfg_file, tpl_text)

    auth_conf = wdir / "nginx-user-ingress-auth.conf"
    write_private_text(
        auth_conf,
        f'set $aiops_user_service_authorization "Bearer {service_token}";\n'
        f'set $aiops_user_operator_source_key "{company_source_key}";\n',
    )
    nginx_auth_sha = hashlib.sha256(auth_conf.read_bytes()).hexdigest()

    # 1. kb-service 租户 + 双知识库
    consumer_kb_id, operator_kb_id = _ensure_kb_pair(settings, environment=env, tenant_id=tenant_id)

    # 2. Dify Workspace + 知识连接 + 双端应用 + Service API Key
    dify_db = str(getattr(settings, "database_file", "") or "")
    if not dify_db:
        raise WizardProvisionError("ENVIRONMENT_WIZARD_DIFY_DB_REQUIRED")
    dify_db_path = Path(dify_db)
    ws_outcome = ensure_workspace(
        tenant_id=tenant_id,
        environment=env,
        workspaces=DifyWorkspaces(dify_db_path),
        inner=DifyInnerApi(InnerApiSettings(settings.dify_inner_api_base_url, settings.dify_inner_api_key)),
        console_base_url=settings.dify_console_base_url,
        console_api_key=settings.dify_console_api_key,
        company=tenant_name,
    )
    workspace_id = ws_outcome.workspace_id
    console = DifyConsoleAdmin(
        ConsoleApiSettings(settings.dify_console_base_url, settings.dify_console_api_key)
    )

    scope_con = (env, tenant_id, workspace_id, consumer_kb_id)
    existing_conns = console._call(workspace_id, KNOWLEDGE_CONNECTION_PATH)
    conn_name = (
        f"aiops-kb-{hashlib.sha256(candidate_knowledge.knowledge_id(scope_con).encode()).hexdigest()[:31]}"
    )
    conn_rows = existing_conns.get("data") if isinstance(existing_conns, dict) else existing_conns
    conn_id = ""
    if isinstance(conn_rows, list):
        for item in conn_rows:
            if isinstance(item, dict) and item.get("name") == conn_name:
                conn_id = str(item.get("id") or "")
                break
    pending_conn: dict[str, Any] = {"connection_id": conn_id} if conn_id else {}
    conn_settings = SimpleNamespace(
        public_base_url=settings.public_base_url,
        environment=env,
        dify_external_knowledge_api_id=conn_id,
        dify_knowledge_api_key=candidate_knowledge.token(internal_secret, scope_con),
    )
    ensure_knowledge_connection(
        console, workspace_id, conn_settings, pending=pending_conn, save=lambda: None, name=conn_name
    )

    op_model = operator_prep.model(settings)
    use_native_operator = bool(native_operator or payload.get("native_operator"))
    apps_resp = console._call(workspace_id, "/console/api/apps?page=1&limit=100")
    existing_apps = list(apps_resp.get("data") or []) if isinstance(apps_resp, dict) else []

    store_ctrl = SelfServiceStore(dify_db_path)
    if use_native_operator:
        op_app_id = operator_prep.native_operator_app_id(env, tenant_id)
    else:
        self_service_prepare.model_credentials(console, workspace_id, op_model)
        ensure_node_provider(console, workspace_id, f"https://{api_domain}", reconcile=True)
        providers = console._call(workspace_id, "/console/api/workspaces/current/tool-providers?type=api")
        provider_id = next(p["id"] for p in providers if p.get("name") == "cpms-node")

        op_app_name = _wizard_app_name(store_ctrl, existing_apps, env, tenant_id, "operator")
        op_app = next(
            (a for a in existing_apps if a.get("name") == op_app_name and a.get("mode") == "agent-chat"),
            None,
        )
        if op_app is None:
            op_req_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"wiz-op:{env}:{tenant_id}"))
            op_app_id = self_service_prepare.create_app(
                console,
                workspace_id,
                op_req_id,
                {
                    "name": op_app_name,
                    "prompt": operator_agent.sop(),
                    "tools": [t.name for t in operator_tools.tools()],
                },
                {"model": op_model},
                provider_id,
                candidate=False,
            )
        else:
            op_app_id = str(op_app["id"])

    from aiops_diagnostics.consumer.consumer_publication import flags_of

    consumer_source = _select_consumer_source(settings, context)
    con_doc = consumer_prep.document(consumer_source, consumer_kb_id)
    con_model = consumer_prep.profile(settings, consumer_source)["model"]
    con_flags = flags_of(consumer_source["workflow"])
    con_app_name = _wizard_app_name(store_ctrl, existing_apps, env, tenant_id, "consumer")
    con_app = next(
        (a for a in existing_apps if a.get("name") == con_app_name and a.get("mode") == "advanced-chat"),
        None,
    )
    con_req_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"wiz-con:{env}:{tenant_id}"))
    con_app_id = (
        str(con_app["id"])
        if con_app is not None
        else self_service_prepare.consumer_app_id(workspace_id, con_req_id)
    )
    consumer_target_entry = {
        "environment": env,
        "tenant_id": tenant_id,
        "app_id": con_app_id,
        "knowledge_base_ids": [consumer_kb_id],
        **con_flags,
    }
    _ensure_workspace_record(dify_db_path, tenant_id, env, workspace_id, actor)
    grants = KnowledgeGrants(dify_db_path)
    with store_ctrl.connection(write=True) as conn:
        register_seed_consumer(
            store_ctrl,
            grants,
            conn,
            env=env,
            tenant=tenant_id,
            workspace=workspace_id,
            app_id=con_app_id,
            actor=actor,
            settings={"knowledge_base_ids": [consumer_kb_id], **con_flags},
        )
        operator_row = store_ctrl.app(op_app_id, connection=conn)
        if operator_row and (
            operator_row["environment"],
            operator_row["tenant_id"],
            operator_row["workspace_id"],
            operator_row["entry"],
        ) != (env, tenant_id, workspace_id, "operator"):
            raise WizardProvisionError("ENVIRONMENT_SEED_APP_MISMATCH")
        if operator_row is None:
            store_ctrl.register(
                app_id=op_app_id,
                tenant_id=tenant_id,
                workspace_id=workspace_id,
                agent_name=f"operator-{env}",
                profile_id="",
                actor=actor,
                entry="operator",
                environment=env,
                connection=conn,
            )
    delegated = knowledge_delegation.issue(settings, env, tenant_id, con_app_id, consumer_kb_id)
    self_service_prepare.consumer_models(console, workspace_id, con_doc, {"model": con_model})
    console.install_plugins(workspace_id, self_service_prepare.consumer_plugins(con_doc))
    self_service_prepare.consumer_plugin(
        console,
        workspace_id,
        SimpleNamespace(public_base_url=settings.public_base_url),
        delegated["token"],
        con_doc,
    )
    if con_app is None:
        con_app_id = self_service_prepare.copy_consumer_app(
            console,
            consumer_source,
            workspace_id,
            con_req_id,
            {"name": con_app_name},
            con_doc,
            candidate=False,
        )
    prior_detail = console._call(workspace_id, f"/console/api/apps/{con_app_id}") if con_app else {}
    if not (prior_detail.get("workflow") or {}).get("id"):
        console._call(
            workspace_id, f"/console/api/apps/{con_app_id}/workflows/publish", method="POST", body={}
        )
    dify_app_ids = (con_app_id,) if use_native_operator else (op_app_id, con_app_id)
    for app_id in dify_app_ids:
        app_info = console._call(workspace_id, f"/console/api/apps/{app_id}")
        if isinstance(app_info, dict) and app_info.get("enable_api") is not True:
            console._call(
                workspace_id,
                f"/console/api/apps/{app_id}/api-enable",
                method="POST",
                body={"enable_api": True},
            )
    con_app_detail = console._call(workspace_id, f"/console/api/apps/{con_app_id}")
    con_workflow_id = str((con_app_detail.get("workflow") or {}).get("id") or "")
    if not con_workflow_id:
        raise WizardProvisionError("ENVIRONMENT_CONSUMER_PUBLISHED_WORKFLOW_MISSING")

    # 3. Dify Service API Keys 落盘（控制面密钥目录 + 本次打包 staging 目录）
    staging_keys = wdir / "dify-keys"
    ensure_private_directory(staging_keys)
    ctrl_key_dir = Path(str(getattr(settings, "chat_dify_key_dir", "") or staging_keys))
    ensure_private_directory(ctrl_key_dir)

    con_key_file = Path(
        ensure_service_key(console, ctrl_key_dir, workspace_id, con_app_id, database=dify_db_path)
    )
    keys_to_stage: list[tuple[str, Path]] = [(con_app_id, con_key_file)]
    if not use_native_operator:
        op_key_file = Path(
            ensure_service_key(console, ctrl_key_dir, workspace_id, op_app_id, database=dify_db_path)
        )
        keys_to_stage.insert(0, (op_app_id, op_key_file))
    for app_id, src_key in keys_to_stage:
        dst_key = staging_keys / f"{app_id}.key"
        if src_key.resolve() != dst_key.resolve():
            shutil.copyfile(src_key, dst_key)
        dst_key.chmod(0o600)

    # 4. 读取 41 节点 agent-runs.json 与 exec-manifest.json，并合成客户机 runtime-bundle.tar
    node_dir = NODE_RUNTIME_ENV_ROOT / env
    agent_runs_file = node_dir / "agent-runs.json"
    manifest_file = node_dir / "exec-manifest.json"
    if not agent_runs_file.is_file() or not manifest_file.is_file():
        raise WizardProvisionError("ENVIRONMENT_NODE_RUNTIME_CONFIG_MISSING")
    agent_runs_data = json.loads(agent_runs_file.read_text(encoding="utf-8"))
    manifest_data = json.loads(manifest_file.read_text(encoding="utf-8"))
    execution_manifest.from_text(json.dumps(manifest_data))

    node_model = dict(manifest_data["model"])
    node_model_options = dict(manifest_data.get("model_options") or {})
    op_tool_defs = [
        {"name": t.name, "description": t.description, "input_schema": t.input_schema()}
        for t in operator_tools.tools()
    ]
    operator_profile_manifest = {
        "schema": execution_manifest.OPERATOR_SCHEMA,
        "name": "operator-cpms-readonly",
        "history_policy": execution_manifest.FIXED_HISTORY_POLICY,
        "model": node_model,
        "model_options": node_model_options,
        "system_messages": [operator_agent.sop()],
        "tools": op_tool_defs,
    }
    operator_agent_manifest = {
        "schema": execution_manifest.AGENT_SCHEMA,
        "name": "operator-cpms-readonly",
        "history_policy": execution_manifest.AGENT_HISTORY,
        "model": node_model,
        "model_options": node_model_options,
        "system_messages": [operator_agent.sop() + "\n" + operator_agent.INSTRUCTIONS],
        "tools": op_tool_defs,
    }
    operator_manifest_text = json.dumps(
        operator_agent_manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    execution_manifest.from_text(operator_manifest_text)

    op_cred = json.loads(Path(op_model["credential_file"]).read_text(encoding="utf-8"))
    con_cred = json.loads(Path(con_model["credential_file"]).read_text(encoding="utf-8"))

    delegation_doc = {
        "schema": "aiops-knowledge-delegation/1",
        "base_url": str(settings.public_base_url).rstrip("/"),
        "capabilities": [
            {
                "knowledge_id": delegated["knowledge_id"],
                "token": delegated["token"],
            }
        ],
    }
    op_profile_doc = {
        "schema": "operator-profiles/1",
        "profiles": [
            {
                "id": f"operator-{env}",
                "model": {**op_model, "credential_file": f"{runtime_dir_target}/operator-model.json"},
                "consumer_models": (
                    [{**con_model, "credential_file": f"{runtime_dir_target}/consumer-model.json"}]
                    if con_model != op_model
                    else []
                ),
                "target": {
                    "environment": env,
                    "entry": "operator",
                    "config_file": f"{runtime_dir_target}/agent-runs.json",
                    "manifest_file": f"{runtime_dir_target}/operator-manifest.json",
                    "cpms_base_url": f"https://{api_domain}/charging-pile",
                    "proxy_base_url": "https://gateway-egress:9443",
                },
            }
        ],
    }
    consumer_targets_doc = {"schema": "aiops-consumer-targets/1", "targets": [consumer_target_entry]}
    _merge_tenant_runtime(wdir, env, tenant_id, con_app_id, consumer_targets_doc, delegation_doc)
    registrations_doc = {
        "environment": env,
        "gateway_url": f"https://{api_domain}",
        "tenant_id": tenant_id,
        "workspace_id": workspace_id,
        "operator_app_id": op_app_id,
        "consumer_app_id": con_app_id,
        "consumer_kb_id": consumer_kb_id,
        "operator_kb_id": operator_kb_id,
        "enabled": False,
    }
    env_registry_doc = _build_environment_registry_doc(
        environment=env,
        api_domain=api_domain,
        tenant_id=tenant_id,
        enabled=True,
        tenants=[t for t in _environment_tenants(registry_path, env) if t["id"] != tenant_id]
        + [{"id": tenant_id, "enabled": True}],
    )
    seed_doc = {
        "native_seed_contract": seed_contract,
        "environment": env,
        "tenant_id": tenant_id,
        "workspace_id": workspace_id,
        "operator_app_id": op_app_id,
        "consumer_app_id": con_app_id,
        "consumer_workflow_id": con_workflow_id,
        "consumer_kb_id": consumer_kb_id,
        "operator_kb_id": operator_kb_id,
        "consumer_flags": con_flags,
        "operator_manifest_text": operator_manifest_text,
        "agent_runs_path": f"{runtime_dir_target}/agent-runs.json",
        "key_dir": key_dir_target,
        "registrations": registrations_doc,
        "consumer_target": consumer_target_entry,
    }

    if seed_contract == NATIVE_SEED_CONTRACT:
        source = DifyDslSource(
            settings.dify_console_base_url, con_app_id, settings.dify_console_api_key, workspace_id
        )
        frozen_workflow = workflow_content(DifyDslClient(source).export_dsl(workflow_id=con_workflow_id))
        allowed_models = getattr(getattr(context, "agent_manager", None), "allowed_models", ())
        seed_doc["native_operator_model"] = (
            node_model["model_key"] if node_model["model_key"] in allowed_models else None
        )
        fields = consumer_spec_fields(
            frozen_workflow,
            wizard_target_seed.consumer_seed_settings(seed_doc),
            [{"knowledge_base_id": consumer_kb_id, "audience": "customer"}],
            allowed_models,
        )
        seed_doc["consumer_agent_spec"] = fields.get("agent_spec")

    runtime_tar = wdir / "runtime-bundle.tar"
    files_to_pack: dict[str, bytes] = {
        "runtime/agent-runs.json": (json.dumps(agent_runs_data, sort_keys=True).encode() + b"\n"),
        "runtime/operator-manifest.json": (
            json.dumps(operator_profile_manifest, ensure_ascii=False, sort_keys=True).encode() + b"\n"
        ),
        "runtime/operator-profiles.json": (json.dumps(op_profile_doc, sort_keys=True).encode() + b"\n"),
        "runtime/consumer-targets.json": (json.dumps(consumer_targets_doc, sort_keys=True).encode() + b"\n"),
        "runtime/registrations.json": (json.dumps(registrations_doc, sort_keys=True).encode() + b"\n"),
        "runtime/operator-model.json": (json.dumps(op_cred, sort_keys=True).encode() + b"\n"),
        "runtime/consumer-model.json": (json.dumps(con_cred, sort_keys=True).encode() + b"\n"),
        "runtime/knowledge-delegation.json": (json.dumps(delegation_doc, sort_keys=True).encode() + b"\n"),
        "runtime/gateway-seed.json": (json.dumps(seed_doc, sort_keys=True).encode() + b"\n"),
        "registry/environment.json": (json.dumps(env_registry_doc, sort_keys=True).encode() + b"\n"),
        f"dify-keys/{con_app_id}.key": (staging_keys / f"{con_app_id}.key").read_bytes(),
    }
    if not use_native_operator:
        files_to_pack[f"dify-keys/{op_app_id}.key"] = (staging_keys / f"{op_app_id}.key").read_bytes()
    with runtime_tar.open("wb") as raw_fh, tarfile.open(fileobj=raw_fh, mode="w") as tf:
        for arc_name, raw_bytes in sorted(files_to_pack.items()):
            info = tarfile.TarInfo(arc_name)
            info.mode = 0o600
            info.size = len(raw_bytes)
            tf.addfile(info, io.BytesIO(raw_bytes))
    runtime_tar.chmod(0o600)
    runtime_tar_sha = hashlib.sha256(runtime_tar.read_bytes()).hexdigest()

    # 5. 在 41 主目录同步停用态环境记录，供 Step 4 自验与 Step 5 正式发布平滑衔接
    _upsert_control_registry(
        registry_path,
        environment=env,
        customer_name=customer_name,
        api_domain=api_domain,
        tenant_id=tenant_id,
        tenant_name=tenant_name,
        config_ref=str(cfg_file),
        enabled=False,
        actor=actor,
    )

    return {
        "ok": True,
        "environment": env,
        "tenant_id": tenant_id,
        "tenant_name": tenant_name,
        "workspace_id": workspace_id,
        "consumer_kb_id": consumer_kb_id,
        "operator_kb_id": operator_kb_id,
        "consumer_app_id": con_app_id,
        "operator_app_id": op_app_id,
        "config_path": str(cfg_file),
        "config_sha256": config_sha,
        "bootstrap_config_path": str(bootstrap_file),
        "bootstrap_config_sha256": bootstrap_sha,
        "runtime_bundle_path": str(runtime_tar),
        "runtime_bundle_sha256": runtime_tar_sha,
        "nginx_auth_path": str(auth_conf),
        "nginx_auth_sha256": nginx_auth_sha,
    }
