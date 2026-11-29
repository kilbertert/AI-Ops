"""消费者候选模板：正式版本与单库绑定，不能产生运行授权。"""

import copy
import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlencode

from aiops_diagnostics.consumer import agent_contract as flow
from aiops_diagnostics.consumer.consumer_publication import answer_model, answer_prompt, flags_of, workflow_of
from aiops_diagnostics.dify import DifyWorkspaces, SelfServiceStore, workflow_content
from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore
from aiops_diagnostics.onboarding import candidate_knowledge, self_service_config, self_service_prepare
from aiops_diagnostics.onboarding import self_service_identity as auth
from aiops_diagnostics.onboarding.knowledge_connection import binding as connection_binding

DEFAULT_NATIVE_CONSUMER_ITERATIONS = 6


def native_consumer_app_id(environment: str, tenant_id: str) -> str:
    """生成零 Dify 原生客服确定性标识 ``native-consumer-<env>-<tenant>``（ADR-0378）。"""
    raw = f"{environment}-{tenant_id}".lower()
    slug = re.sub(r"[^a-z0-9_-]+", "-", raw).strip("-_") or "default"
    if len(slug) > 64:
        digest = hashlib.sha256(f"{environment}:{tenant_id}".encode()).hexdigest()[:12]
        slug = f"{slug[:51].rstrip('-_')}-{digest}"
    return f"native-consumer-{slug}"


def prepare_native_consumer(
    database_file: Path,
    *,
    environment: str,
    tenant_id: str,
    actor: str,
    workspace_id: str = "",
    knowledge_base_ids: list[str] | None = None,
    live_order_status: bool = True,
    live_billing_record: bool = True,
) -> dict[str, Any]:
    """零 Dify 依赖初始化新租户客户端客服受管登记（幂等，不覆盖既有 UUID/原生绑定）。"""
    store = SelfServiceStore(database_file)
    existing = next(
        (
            r
            for r in store.apps(entry="consumer")
            if r["tenant_id"] == tenant_id and str(r.get("environment") or "") == environment
        ),
        None,
    )
    if existing is not None:
        targets = json.loads(existing.get("targets_json") or "{}")
        return {
            "app_id": existing["app_id"],
            "agent_name": existing["agent_name"],
            "workspace_id": existing.get("workspace_id") or "",
            "instruction": flow.INSTRUCTION,
            "opening_statement": "",
            "suggested_questions": [],
            "maximum_iterations": DEFAULT_NATIVE_CONSUMER_ITERATIONS,
            "knowledge_base_ids": list(targets.get("knowledge_base_ids") or []),
            "live_order_status": bool(targets.get("live_order_status", True)),
            "live_billing_record": bool(targets.get("live_billing_record", True)),
            "native_managed": str(existing["app_id"]).startswith("native-"),
            "created": False,
        }
    app_id = native_consumer_app_id(environment, tenant_id)
    agent_name = "consumer-" + app_id
    targets_payload = {
        "knowledge_base_ids": list(knowledge_base_ids or []),
        "live_order_status": bool(live_order_status),
        "live_billing_record": bool(live_billing_record),
        "photo_enabled": False,
    }
    store.register(
        app_id=app_id,
        tenant_id=tenant_id,
        workspace_id=workspace_id,
        agent_name=agent_name,
        profile_id="",
        actor=actor,
        entry="consumer",
        environment=environment,
        targets=targets_payload,
    )
    return {
        "app_id": app_id,
        "agent_name": agent_name,
        "workspace_id": workspace_id,
        "instruction": flow.INSTRUCTION,
        "opening_statement": "",
        "suggested_questions": [],
        "maximum_iterations": DEFAULT_NATIVE_CONSUMER_ITERATIONS,
        "knowledge_base_ids": targets_payload["knowledge_base_ids"],
        "live_order_status": targets_payload["live_order_status"],
        "live_billing_record": targets_payload["live_billing_record"],
        "native_managed": True,
        "created": True,
    }


def extract_consumer_studio_defaults(
    *,
    snapshot: dict[str, Any] | None = None,
    workflow: dict[str, Any] | None = None,
    targets: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """从原生快照、历史 Dify Workflow 或默认模板提取客户端客服工作台表单字段。"""
    snap = snapshot if isinstance(snapshot, dict) else {}
    frozen = snap.get("consumer_service") if isinstance(snap.get("consumer_service"), dict) else {}
    wf = (
        workflow
        if isinstance(workflow, dict) and workflow
        else (snap.get("workflow") if isinstance(snap.get("workflow"), dict) else {})
    )
    tgt = targets if isinstance(targets, dict) else {}

    # 1. 已发布原生快照优先
    if snap.get("engine") == "native" or frozen.get("engine") == "native":
        raw_iter = frozen.get("maximum_iterations", DEFAULT_NATIVE_CONSUMER_ITERATIONS)
        max_iter = (
            raw_iter if type(raw_iter) is int and 1 <= raw_iter <= 8 else DEFAULT_NATIVE_CONSUMER_ITERATIONS
        )
        raw_qs = frozen.get("suggested_questions")
        suggested = (
            [str(q) for q in raw_qs if isinstance(q, str) and q.strip()][:10]
            if isinstance(raw_qs, list)
            else []
        )
        return {
            "instruction": str(frozen.get("instruction") or flow.INSTRUCTION),
            "opening_statement": str(frozen.get("opening_statement") or ""),
            "suggested_questions": suggested,
            "maximum_iterations": max_iter,
            "knowledge_base_ids": [
                str(k) for k in (frozen.get("knowledge_base_ids") or []) if isinstance(k, str)
            ],
            "live_order_status": bool(frozen.get("live_order_status", True)),
            "live_billing_record": bool(frozen.get("live_billing_record", True)),
            "model": str(frozen.get("model") or snap.get("model") or ""),
        }

    # 2. 兼容历史 Dify Workflow 快照 / 草稿提取
    instruction = ""
    max_iter = DEFAULT_NATIVE_CONSUMER_ITERATIONS
    opening_statement = ""
    suggested_questions: list[str] = []
    model = str(snap.get("model") or "")
    kb_ids: list[str] = [str(k) for k in (frozen.get("knowledge_base_ids") or []) if isinstance(k, str)]
    live_status = (
        bool(frozen["live_order_status"])
        if "live_order_status" in frozen
        else bool(tgt.get("live_order_status", True))
    )
    live_billing = (
        bool(frozen["live_billing_record"])
        if "live_billing_record" in frozen
        else bool(tgt.get("live_billing_record", True))
    )

    if wf:
        nodes = (wf.get("graph") or {}).get("nodes") or []
        for node in nodes:
            data = node.get("data") or {}
            if data.get("type") == "agent":
                params = data.get("agent_parameters") or {}
                inst = (params.get("instruction") or {}).get("value")
                if isinstance(inst, str) and inst.strip():
                    instruction = inst[:16000]
                it = (params.get("maximum_iterations") or {}).get("value")
                if type(it) is int and 1 <= it <= 8:
                    max_iter = it
                break
        if not instruction:
            instruction = answer_prompt({"workflow": wf})
        if not model:
            model = answer_model({"workflow": wf})
        features = wf.get("features") if isinstance(wf.get("features"), dict) else {}
        if isinstance(features.get("opening_statement"), str):
            opening_statement = features["opening_statement"][:2000]
        if isinstance(features.get("suggested_questions"), list):
            suggested_questions = [
                str(q)[:200] for q in features["suggested_questions"] if isinstance(q, str) and q.strip()
            ][:10]
        if not kb_ids:
            kb_ids = list(self_service_prepare.consumer_source_ids({"workflow": wf}))
        if "live_order_status" not in frozen and "live_billing_record" not in frozen:
            wf_flags = flags_of(wf)
            if wf.get("environment_variables"):
                live_status = bool(wf_flags.get("live_order_status"))
                live_billing = bool(wf_flags.get("live_billing_record"))

    if not kb_ids and isinstance(tgt.get("knowledge_base_ids"), list):
        kb_ids = [str(k) for k in tgt["knowledge_base_ids"] if isinstance(k, str)]

    return {
        "instruction": instruction.strip() or flow.INSTRUCTION,
        "opening_statement": opening_statement,
        "suggested_questions": suggested_questions,
        "maximum_iterations": max_iter,
        "knowledge_base_ids": kb_ids,
        "live_order_status": live_status,
        "live_billing_record": live_billing,
        "model": model,
    }


def sources(context, caller, app_id=None):
    if not caller.platform:
        raise auth.SetupRefused("SETUP_PLATFORM_PERMISSION_REQUIRED")
    if app_id is not None and (not isinstance(app_id, str) or not app_id):
        raise auth.SetupRefused("SETUP_SOURCE_NOT_AVAILABLE")
    allowed = {r["id"] for r in auth.tenants(context, caller)}
    result = []
    route_file = getattr(context.settings, "chat_route_bindings_file", "")
    for route in ChatRouteBindingStore(route_file).all() if route_file else ():
        if (
            route.environment != context.settings.execution_environment
            or route.entry != "consumer"
            or route.scenario != "consumer_service"
            or not route.active
            or route.tenant_id not in allowed
            or not route.workflow_id
            or app_id is not None
            and route.app_id != app_id
        ):
            continue
        snapshot = context.agent_manager.store.version(
            route.agent_id, route.tenant_id, route.agent_version_no
        ).snapshot
        if snapshot.get("app_id") != route.app_id or snapshot.get("workflow_id") != route.workflow_id:
            continue
        if DifyWorkspaces(context.settings.database_file).resolve(
            route.tenant_id, context.settings.environment
        ) != snapshot.get("workspace_id"):
            continue
        workflow = snapshot.get("workflow") or {}
        if not flow.agent_enabled(workflow):
            continue
        source = {
            "app_id": route.app_id,
            "name": snapshot.get("name", route.app_id),
            "tenant_id": route.tenant_id,
            "agent_id": route.agent_id,
            "version_no": route.agent_version_no,
            "workflow": workflow,
        }
        if app_id is not None:
            return source
        result.append({k: v for k, v in source.items() if k != "workflow"})
    if app_id is not None:
        raise auth.SetupRefused("SETUP_SOURCE_NOT_AVAILABLE")
    return {"sources": result}


def document(source, library):
    from aiops_diagnostics.onboarding.self_service_prepare import consumer_source_ids, rebind_knowledge

    doc = {"workflow": copy.deepcopy(source["workflow"])}
    doc["workflow"]["graph"].pop("viewport", None)
    for index, node in enumerate(doc["workflow"]["graph"]["nodes"]):
        node.update(type="custom", position={"x": index * 360, "y": 0})
    for edge in doc["workflow"]["graph"]["edges"]:
        edge.update(id=edge["source"] + "-" + edge["target"], type="custom")
    variables = doc["workflow"].get("environment_variables", [])
    for variable in variables:
        variable.pop("selector", None)  # Dify导出携带selector，草稿详情省略；它不是变量值。
    if any(
        v.get("value_type") != "string"
        or v.get("name")
        not in {"cpms_status_enabled", "cpms_billing_enabled", "knowledge_answer_mode", flow.MODE}
        for v in variables
    ):
        raise auth.SetupRefused("SETUP_SOURCE_NOT_CONSUMER")
    rebind_knowledge(doc, [library], forbidden_ids=consumer_source_ids(doc))
    for node in doc["workflow"]["graph"]["nodes"]:
        if node["data"]["type"] == "agent":
            node["data"]["agent_parameters"]["model"]["value"].pop("credential_id", None)
    flow.agent_publication_settings(
        doc["workflow"],
        {"live_order_status": True, "live_billing_record": True},
        [{"knowledge_base_id": library, "audience": "customer"}],
    )
    doc.update(kind="app", version="0.7.0", app={"mode": "advanced-chat", "name": "候选客服"})
    return doc


def profile(settings, source):
    selected = next(
        n["data"]["agent_parameters"]["model"]["value"]
        for n in source["workflow"]["graph"]["nodes"]
        if n["data"]["type"] == "agent"
    )
    choices = {
        json.dumps(m, sort_keys=True): m
        for p in self_service_config.profiles(settings).values()
        for m in [p["model"], *p.get("consumer_models", [])]
        if (m["provider"], m["name"]) == (selected["provider"], selected["model"])
    }
    if len(choices) != 1:
        raise auth.SetupRefused("SETUP_MODEL_CONFLICT")
    return {"model": next(iter(choices.values()))}


def binding(settings, source):
    model = profile(settings, source)["model"]
    return workflow_of(
        {
            "connection": connection_binding(settings),
            "source": source,
            "model": model,
            "credential": hashlib.sha256(Path(model["credential_file"]).read_bytes()).hexdigest(),
        }
    )


def dependencies(console, settings, request, scope):
    from aiops_diagnostics.onboarding.self_service_prepare import consumer_models, consumer_plugin

    doc = document(request["consumer_source"], scope[3])
    consumer_models(console, scope[2], doc, profile(settings, request["consumer_source"]))
    console.install_plugins(scope[2], self_service_prepare.consumer_plugins(doc))
    # 凭据恒按候选形状收敛而非只读校验：被取消的发布若在 connect 后死，
    # 受管凭据已被回指到目标网关——不先回指候选就永远无法重建。
    consumer_plugin(
        console,
        scope[2],
        SimpleNamespace(public_base_url=settings.public_base_url),
        candidate_knowledge.token(settings.internal_token_secret, scope),
        doc,
    )
    verify_credential(console, settings, scope)
    return doc


def verify(console, settings, request, scope, app_id):
    import yaml

    # workflow_content 已从 aiops_diagnostics.dify 门面导入

    expected = workflow_content(yaml.safe_dump(document(request["consumer_source"], scope[3])))
    observed = console._call(scope[2], "/console/api/apps/" + app_id + "/workflows/draft")
    observed = workflow_content(yaml.safe_dump({"workflow": observed}))
    if any(
        observed.get(k) != expected.get(k)
        for k in ("graph", "features", "environment_variables", "conversation_variables")
    ):
        raise auth.SetupRefused("ENVIRONMENT_TASK_OBSERVATION_REQUIRED")
    verify_credential(console, settings, scope)


def verify_credential(console, settings, scope):
    from aiops_diagnostics.consumer.knowledge_access import PROVIDER

    credentials = console._call(
        scope[2], "/console/api/workspaces/current/tool-provider/builtin/" + PROVIDER + "/credentials"
    )
    managed = [r for r in credentials if r.get("name") == "aiops-managed" and r.get("is_default")]
    if (
        len(credentials) != 1
        or len(managed) != 1
        or managed[0].get("credentials", {}).get("gateway_url") != settings.public_base_url.rstrip("/")
    ):
        raise auth.SetupRefused("SETUP_CONSUMER_PLUGIN_FAILED")
    options = console._call(
        scope[2],
        "/console/api/workspaces/current/plugin/parameters/dynamic-options?"
        + urlencode(
            {
                "plugin_id": "trendpower/consumer_knowledge",
                "provider": PROVIDER,
                "action": "consumer_knowledge",
                "parameter": "knowledge_base_ids",
                "provider_type": "tool",
            }
        ),
    )
    if [r.get("value") for r in options.get("options", [])] != [scope[3]]:
        raise auth.SetupRefused("SETUP_CONSUMER_PLUGIN_FAILED")
