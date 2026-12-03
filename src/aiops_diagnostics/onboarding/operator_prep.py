"""候选应用准备：共用资源/导入恢复，端内合同分别核验，不登记或发布。"""

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4, uuid5

from aiops_diagnostics.dify import (
    ConsoleApiError,
    ConsoleApiSettings,
    DifyConsoleAdmin,
    SelfServiceStore,
    SetupRefused,
)
from aiops_diagnostics.dify import (
    declared_dataset_ids as _declared_dataset_ids,
)
from aiops_diagnostics.onboarding import (
    artifacts,
    candidate_knowledge,
    plans,
    self_service_config,
    self_service_prepare,
    tasks,
)
from aiops_diagnostics.onboarding import consumer_prep as environment_consumer
from aiops_diagnostics.onboarding.knowledge_connection import binding as connection_binding
from aiops_diagnostics.operator import operator_agent, operator_tools
from aiops_diagnostics.operator.ops_provider import ensure_node_provider


def native_operator_app_id(environment: str, tenant_id: str) -> str:
    """生成零 Dify 原生管家确定性标识 ``native-operator-<env>-<tenant>``（ADR-0377）。"""
    raw = f"{environment}-{tenant_id}".lower()
    slug = re.sub(r"[^a-z0-9_-]+", "-", raw).strip("-_") or "default"
    if len(slug) > 64:
        digest = hashlib.sha256(f"{environment}:{tenant_id}".encode()).hexdigest()[:12]
        slug = f"{slug[:51].rstrip('-_')}-{digest}"
    return f"native-operator-{slug}"


def prepare_native_operator(
    database_file: Path,
    *,
    environment: str,
    tenant_id: str,
    profile_id: str,
    actor: str,
    workspace_id: str = "",
) -> dict[str, Any]:
    """零 Dify 依赖初始化新租户管家默认受管登记（幂等，不覆盖已有 UUID/原生绑定）。"""
    store = SelfServiceStore(database_file)
    existing = next(
        (
            r
            for r in store.apps(entry="operator")
            if r["tenant_id"] == tenant_id and str(r.get("environment") or "") == environment
        ),
        None,
    )
    if existing is not None:
        return {
            "app_id": existing["app_id"],
            "agent_name": existing["agent_name"],
            "profile_id": existing["profile_id"],
            "workspace_id": existing.get("workspace_id") or "",
            "prompt": operator_agent.sop(),
            "tools": [t.name for t in operator_tools.tools()],
            "native_managed": str(existing["app_id"]).startswith("native-"),
            "created": False,
        }
    app_id = native_operator_app_id(environment, tenant_id)
    agent_name = "operator-" + app_id
    store.register(
        app_id=app_id,
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        agent_name=agent_name,
        profile_id=profile_id,
        actor=actor,
        entry="operator",
        environment=environment,
    )
    return {
        "app_id": app_id,
        "agent_name": agent_name,
        "profile_id": profile_id,
        "workspace_id": workspace_id,
        "prompt": operator_agent.sop(),
        "tools": [t.name for t in operator_tools.tools()],
        "native_managed": True,
        "created": True,
    }


def model(settings):
    profiles = self_service_config.profiles(settings)
    choices = {json.dumps(p["model"], sort_keys=True): p["model"] for p in profiles.values()}
    if len(choices) != 1:
        raise SetupRefused("SETUP_MODEL_CONFLICT")
    return next(iter(choices.values()))


def target_protocol(reference: str | Path | None = None, target_id: str | None = None) -> dict[str, Any]:
    if not reference or not target_id:
        return artifacts.local_operator_protocol()
    for target in plans._references(reference):
        if target["id"] == target_id:
            app = target["application"]
            return artifacts.operator_protocol_from_archive(
                Path(app["path"]), app["sha256"], target["python"]
            )
    raise ValueError("unknown deployment target")


def binding(settings, *, reference=None, target_id=None):
    return _binding(settings, target_protocol(reference, target_id))


def _binding(settings, proto):
    template = model(settings)
    return hashlib.sha256(
        json.dumps(
            {
                "connection": connection_binding(settings),
                "model": template,
                "credential": hashlib.sha256(Path(template["credential_file"]).read_bytes()).hexdigest(),
                "sop": proto["sop"],
                "tools": [
                    dict(name=t.name, description=t.description, schema=t.input_schema())
                    for t in proto["tools"]
                ],
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()


def run(context, path, reference, payload):
    if set(payload) != {"id", "owner", "prepare"} or payload["prepare"] not in {"operator", "consumer"}:
        raise tasks.TaskRefused("ENVIRONMENT_TASK_WORKER_INVALID")
    identifier, owner, settings = payload["id"], payload["owner"], context.settings
    consumer = payload["prepare"] == "consumer"
    action = "consumer-prepare" if consumer else "operator-prepare"

    def current(fresh=False):
        return tasks.workspace_request(
            path, reference, identifier, owner, action=action, reconciling=not fresh
        )

    request = current()
    scope = (
        request["plan"]["environment"],
        request["tenant_id"],
        request["workspace_id"],
        request["knowledge_base_id"],
    )
    resources = request.get("resources", {})

    def current_binding():
        return (
            environment_consumer.binding(settings, request["consumer_source"])
            if consumer
            else _binding(settings, proto)
        )

    def boundary():
        latest = current(fresh=True)
        if latest["cancel_requested"]:
            raise tasks.TaskRefused("ENVIRONMENT_TASK_CANCELLED")
        if request["binding"] != current_binding():
            raise tasks.TaskRefused("ENVIRONMENT_TASK_PLAN_EXPIRED")
        candidate_knowledge.active(settings, scope)

    def save():
        tasks.save_knowledge_progress(path, reference, identifier, owner, resources, action=action)

    class Console(DifyConsoleAdmin):
        def _call(self, *args, method="GET", **kwargs):
            # 导入POST在before_create已核边界并保存意图，不在其后再发可能失败的检查。
            if method != "GET" and args[1] != "/console/api/apps/imports":
                boundary()
            return super()._call(*args, method=method, **kwargs)

    console = Console(ConsoleApiSettings(settings.dify_console_base_url, settings.dify_console_api_key))
    app_id, state, error = "", "observed", ""
    try:
        proto = target_protocol(reference, request.get("target", {}).get("id")) if not consumer else None
        candidate_knowledge.active(settings, scope)
        observed_connection = console._call(
            scope[2], "/console/api/datasets/external-knowledge-api/" + request["connection_id"]
        )
        if (
            observed_connection.get("tenant_id") != scope[2]
            or observed_connection.get("settings", {}).get("endpoint")
            != settings.public_base_url.rstrip("/") + "/v1/dify"
            or observed_connection.get("settings", {}).get("api_key")
            != candidate_knowledge.token(settings.internal_token_secret, scope)
        ):
            raise tasks.TaskRefused("ENVIRONMENT_TASK_OBSERVATION_REQUIRED")
        if request["binding"] != current_binding():
            raise tasks.TaskRefused("ENVIRONMENT_TASK_PLAN_EXPIRED")
        if resources and resources.get("binding") != request["binding"]:
            # 带旧合同的 resources 只能继承自既往任务（本任务铸成的恒等于
            # request["binding"]）：弃用并按当前合同重铸候选，否则首个过期
            # 行永远最新、后续任务被永久拒收。在飞漂移由上面的比对拒绝。
            resources.clear()

        def mint():
            boundary()
            operation = str(uuid4())
            resources.update(
                operation_id=operation,
                expected_app_id=self_service_prepare.consumer_app_id(scope[2], operation)
                if consumer
                else str(uuid5(UUID("6e5a60f0-9495-4c43-a714-d954c2609aeb"), scope[2] + ":" + operation)),
                name="aiops-candidate-" + uuid4().hex,
                binding=request["binding"],
            )
            save()

        if not resources:
            mint()
        app_id = resources["expected_app_id"]
        try:
            app = console._call(scope[2], "/console/api/apps/" + app_id)
        except ConsoleApiError as exc:
            if exc.status != 404:
                raise
            app = None
        if (
            consumer
            and app is not None
            and not (
                app.get("enable_api") is False
                and app.get("enable_site") is False
                and not app.get("workflow")
                and not console._call(scope[2], "/console/api/apps/" + app_id + "/api-keys").get("data")
            )
        ):
            # 越过中央步的发布已把继承的候选提升为正式应用，Dify 不提供降级路径；
            # 对账放弃这份资源并重铸候选，否则该租户的消费者候选永远无法再验证。
            resources.clear()
            mint()
            app_id = resources["expected_app_id"]
            app = None
        if app is None:
            if resources.get("attempted"):
                raise ConsoleApiError("DIFY_CONSOLE_UNREADABLE", "应用创建未确认，继续对账")
            capability = console._call(scope[2], "/console/api/apps/imports")
            if (
                capability.get("aiops_idempotent_import") != 1
                or capability.get("aiops_candidate_chatflow_import" if consumer else "aiops_candidate_import")
                != 1
            ):
                raise SetupRefused("SETUP_IMPORT_UPGRADE_REQUIRED")
            if consumer:
                document = environment_consumer.dependencies(console, settings, request, scope)
            else:
                template = model(settings)
                self_service_prepare.model_credentials(console, scope[2], template)
                ensure_node_provider(
                    console, scope[2], request["gateway_url"], reconcile=True, declared_tools=proto["tools"]
                )
                providers = console._call(scope[2], "/console/api/workspaces/current/tool-providers?type=api")
                matches = [p for p in providers if p.get("name") == "cpms-node"]
                if len(matches) != 1:
                    raise SetupRefused("SETUP_PROVIDER_UNAVAILABLE")
                resources["provider_id"] = matches[0]["id"]

            def before_create():
                boundary()
                resources["attempted"] = True
                save()

            if consumer:
                self_service_prepare.copy_consumer_app(
                    console,
                    request["consumer_source"],
                    scope[2],
                    resources["operation_id"],
                    {"name": resources["name"]},
                    document,
                    candidate=True,
                    before_create=before_create,
                )
            else:
                self_service_prepare.create_app(
                    console,
                    scope[2],
                    resources["operation_id"],
                    {
                        "name": resources["name"],
                        "prompt": proto["sop"],
                        "tools": [t.name for t in proto["tools"]],
                    },
                    {"model": template},
                    resources["provider_id"],
                    candidate=True,
                    before_create=before_create,
                )
            app = console._call(scope[2], "/console/api/apps/" + app_id)
        if consumer:
            environment_consumer.verify(console, settings, request, scope, app_id)
            if app.get("workflow") or console._call(
                scope[2], "/console/api/apps/" + app_id + "/api-keys"
            ).get("data"):
                raise SetupRefused("ENVIRONMENT_TASK_OBSERVATION_REQUIRED")
        else:
            ensure_node_provider(
                console, scope[2], request["gateway_url"], verify_only=True, declared_tools=proto["tools"]
            )
        mc = app.get("model_config") or {}
        expected_tools = {t.name for t in proto["tools"]} if not consumer else set()
        tools = mc.get("agent_mode", {}).get("tools", [])
        template = {} if consumer else model(settings)
        if (
            app.get("id") != app_id
            or app.get("name") != resources["name"]
            or app.get("mode") != ("advanced-chat" if consumer else "agent-chat")
            or app.get("enable_api") is not False
            or app.get("enable_site") is not False
            or not consumer
            and (
                mc.get("pre_prompt") != proto["sop"]
                or {t.get("tool_name") for t in tools} != expected_tools
                or len(tools) != len(expected_tools)
                or any(
                    t.get("provider_id") != resources["provider_id"]
                    or t.get("provider_type") != "api"
                    or t.get("enabled") is not True
                    for t in tools
                )
                or mc.get("model", {}).get("name") != template["name"]
                or mc.get("model", {}).get("provider") != template["provider"]
                or mc.get("model", {}).get("completion_params") != template["completion_params"]
                or mc.get("agent_mode", {}).get("enabled") is not True
                or mc.get("agent_mode", {}).get("strategy") != "function_call"
                or mc.get("agent_mode", {}).get("max_iteration") != 10
                or _declared_dataset_ids(mc)
            )
        ):
            raise tasks.TaskRefused("ENVIRONMENT_TASK_OBSERVATION_REQUIRED")
        candidate_knowledge.active(settings, scope)
        if request["binding"] != current_binding():
            raise tasks.TaskRefused("ENVIRONMENT_TASK_PLAN_EXPIRED")
        current()
        resources["app_id"] = app_id
        save()
    except (ValueError, RuntimeError, OSError) as exc:
        code = getattr(exc, "code", str(exc))
        if code in {"ENVIRONMENT_TASK_LEASE_LOST", "ENVIRONMENT_TASK_UNAVAILABLE"}:
            raise
        if isinstance(exc, ConsoleApiError) and (
            code in {"DIFY_CONSOLE_UNREACHABLE", "DIFY_CONSOLE_UNREADABLE"}
            or exc.status
            and 500 <= exc.status < 600
        ):
            return tasks.worker(
                path,
                reference,
                {"id": identifier, "owner": owner, "error": "ENVIRONMENT_TASK_TARGET_UNCONFIRMED"},
            )
        state, error = (
            "blocked",
            code
            if isinstance(exc, (SetupRefused, tasks.TaskRefused, ConsoleApiError))
            else "ENVIRONMENT_TASK_OBSERVATION_REQUIRED",
        )
    now = time.time()
    return tasks.finish_workspace(
        path,
        reference,
        identifier,
        owner,
        {
            "scope": "candidate-consumer-application-only"
            if consumer
            else "candidate-operator-application-only",
            "environment": scope[0],
            "tenant_id": scope[1],
            "workspace_id": scope[2],
            "knowledge_base_id": scope[3],
            "connection_id": request["connection_id"],
            "app_id": app_id,
            "state": state,
            "error_code": error,
            "executable": False,
            "created_at": now,
            "expires_at": now + 900,
            "checks": [
                *[{"id": k, "state": "passed"} for k in ("workspace", "knowledge", "connection")],
                {"id": "application", "state": "passed" if state == "observed" else "blocked"},
                {"id": "business", "state": "pending"},
            ],
        },
    )
