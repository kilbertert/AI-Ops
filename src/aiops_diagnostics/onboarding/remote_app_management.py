"""单控制面（41）跨环境受管应用代理引擎（ADR-0372 / ADR-0380）。

设计原则：
1. 客户机 `/var/lib/aiops-access-<env>/gateway/gateway.db` 是远端环境运行路由与历史版本的唯一真相源；
   控制面不在本地再存一份会漂移的镜像路由。
2. Dify 管理员私钥、DSL 导出校验、模型/工具白名单编译、工作流发布均留在 41 控制面完成，
   绝不向客户机扩散 Dify 私钥；客户机仅经已钉扎 SSH 在运行中容器内调用
   `aiops-admin environment-app-bundle`（stdin 传入有界 JSON bundle）写入已冻结快照。
3. 容器内以服务自身 UID/GID 复用标准 Store 契约（`AgentStore`/`ChatRouteBindingStore`/
   `SelfServiceStore`/`KnowledgeGrants`）并按 `chat_route_bindings.revision` 做乐观锁校验，
   写入后客户机 Gateway 每次请求热读 SQLite，无需重启容器。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import shlex
import tempfile
from importlib.resources import files
from pathlib import Path
from typing import Any

from aiops_diagnostics.common.private_files import PrivatePathError, write_private_text
from aiops_diagnostics.consumer import consumer_documents, consumer_publication
from aiops_diagnostics.consumer.knowledge_access import KnowledgeGrants, audience, require_owned
from aiops_diagnostics.dify import (
    DifyDslClient,
    DifyDslSource,
    SetupConflict,
    ensure_service_key,
    entry_readiness,
    workflow_content,
)
from aiops_diagnostics.dify import (
    declared_dataset_ids as _declared_dataset_ids,
)
from aiops_diagnostics.execution import execution_manifest, node_publication
from aiops_diagnostics.knowledge.knowledge_retrieval import KbServiceClient, KnowledgeSearchUnavailable
from aiops_diagnostics.onboarding import app_bundle, host_enrollment
from aiops_diagnostics.onboarding import self_service_identity as auth
from aiops_diagnostics.onboarding.release import consumer_spec_fields
from aiops_diagnostics.operator import operator_tools
from aiops_diagnostics.publication.agent_spec import AgentSpec, AgentSpecError
from aiops_diagnostics.publication.shortcut_models import (
    ShortcutForbidden,
    ShortcutNotFound,
    ShortcutValidationError,
)


def _is_upgrade_required_error(stderr: str, stdout: str = "") -> bool:
    combined = f"{stderr}\n{stdout}"
    if "UNSUPPORTED_BUNDLE_SCHEMA" in combined or "UNSUPPORTED_BUNDLE_SUBCMD" in combined:
        return True
    lower = stderr.lower()
    if "no such command" in lower:
        return True
    return "environment-app-bundle" in lower and any(
        marker in lower for marker in ("not found", "unknown command", "unrecognized", "invalid choice")
    )


def run_remote_app_command(
    context: Any,
    environment: str,
    subcmd: str,
    payload: dict[str, Any],
    *,
    timeout: float = 45.0,
) -> dict[str, Any]:
    """经已钉扎客户机 SSH 执行容器内 `aiops-admin environment-app-bundle` 并返回解析后的结果。"""
    runner = getattr(context, "remote_app_runner", None)
    if callable(runner):
        result = runner(environment, subcmd, payload)
        if not isinstance(result, dict):
            raise auth.SetupRefused("SETUP_UNAVAILABLE")
        return result

    try:
        env = app_bundle.validate_environment(environment)
    except app_bundle.AppBundleError as exc:
        raise auth.SetupRefused(str(exc)) from exc
    if subcmd not in app_bundle.SUPPORTED_SUBCMDS:
        raise auth.SetupRefused("UNSUPPORTED_BUNDLE_SUBCMD")

    reg_path = auth.management_registry_path(context)
    if not reg_path:
        raise auth.SetupRefused("ENVIRONMENT_MANAGEMENT_UNAVAILABLE")
    container_name = f"aiops-access-{env}"
    bundle_stdin = json.dumps(
        {
            "schema": app_bundle.APP_BUNDLE_SCHEMA,
            "subcmd": subcmd,
            "payload": payload,
        },
        ensure_ascii=False,
    )
    try:
        conn_info = host_enrollment.load_enrolled_host_connection(reg_path, env)
        remote_cmd = (
            f"docker exec -i {shlex.quote(container_name)} "
            "/opt/aiops/venv/bin/aiops-admin environment-app-bundle"
        )
        proc = host_enrollment.run_pinned_ssh(
            conn_info,
            [remote_cmd],
            stdin_text=bundle_stdin,
            timeout=timeout,
        )
    except host_enrollment.EnrollmentRefused as exc:
        raise auth.SetupRefused(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise auth.SetupRefused("ENVIRONMENT_HOST_UNREACHABLE") from exc

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    if proc.returncode != 0:
        if _is_upgrade_required_error(stderr, stdout):
            raise auth.SetupRefused("ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE")
        raise auth.SetupRefused("SETUP_UNAVAILABLE")
    if not stdout:
        raise auth.SetupRefused("SETUP_UNAVAILABLE")
    try:
        # 严禁使用 str.splitlines()：用户提问若含 Unicode 行分隔符（U+2028/U+2029），
        # ensure_ascii=False 的单行 JSON 会被 splitlines() 截断导致解析失败。
        last_line = stdout.split("\n")[-1].rstrip("\r")
        parsed = json.loads(last_line)
    except ValueError as exc:
        raise auth.SetupRefused("SETUP_UNAVAILABLE") from exc
    if not isinstance(parsed, dict):
        raise auth.SetupRefused("SETUP_UNAVAILABLE")
    return parsed


def _check_remote_outcome(result: dict[str, Any]) -> dict[str, Any]:
    if result.get("conflict"):
        raise SetupConflict(str(result["conflict"]))
    if result.get("refused"):
        raise auth.SetupRefused(str(result["refused"]))
    if not result.get("ok"):
        raise auth.SetupRefused("SETUP_UNAVAILABLE")
    return result


def _list_remote_kb_rows(context: Any, tenant_id: str, environment: str) -> list[dict[str, Any]]:
    client = getattr(getattr(context, "runtime", None), "kb_search_client", None)
    if client is None:
        base_url = str(getattr(context.settings, "kb_service_base_url", "") or "").strip()
        token = str(getattr(context.settings, "kb_service_api_key", "") or "").strip()
        if not base_url:
            raise auth.SetupRefused("SETUP_KNOWLEDGE_FAILED")
        scoped = KbServiceClient(base_url, tenant_id=tenant_id, environment=environment, service_token=token)
    elif hasattr(client, "base_url"):
        scoped = KbServiceClient(
            client.base_url,
            tenant_id=tenant_id,
            environment=environment,
            service_token=getattr(client, "service_token", ""),
            timeout=getattr(client, "timeout", 15.0),
        )
    else:
        scoped = client.for_tenant(tenant_id)
    try:
        return scoped.list_knowledge_bases()
    except KnowledgeSearchUnavailable as exc:
        raise auth.SetupRefused("SETUP_KNOWLEDGE_FAILED") from exc


def _remote_owned_libraries(
    context: Any,
    tenant_id: str,
    environment: str,
    granted_ids: set[str],
) -> list[dict[str, Any]]:
    rows = _list_remote_kb_rows(context, tenant_id, environment)
    return audience(rows, granted_ids)


def remote_app_summary(service: Any, row: dict[str, Any]) -> dict[str, Any]:
    """为双端工作台目录读取远端节点受管应用摘要；远端暂不可达时平稳降级而非阻断全表。"""
    env = str(row["environment"])
    tenant_id = str(row["tenant_id"])
    app_id = str(row["app_id"])
    entry = str(row["entry"])
    env_name, tenant_name = auth.environment_display(service.context, env, tenant_id)
    published = False
    version_no: int | None = None
    route_revision = 0
    model = ""
    channel = "pending"
    channel_note = ""
    try:
        state = _check_remote_outcome(
            run_remote_app_command(
                service.context,
                env,
                "app-state",
                {"environment": env, "tenant_id": tenant_id, "app_id": app_id, "entry": entry},
            )
        )
        route = state.get("route") or {}
        published = bool(route and route.get("state") == "active" and route.get("app_id") == app_id)
        version_no = int(route["agent_version_no"]) if route and route.get("app_id") == app_id else None
        route_revision = int(route["revision"]) if route else 0
        channel = "connected" if state.get("channel_observed") else "pending"
        if entry == "operator":
            template = state.get("operator_manifest_template") or {}
            if isinstance(template, dict):
                model = str((template.get("model") or {}).get("model_key") or "")
        elif not state.get("channel_observed") and published:
            channel_note = "已发布 · 尚未观察到线上流量（可随时对话验证）"
    except (auth.SetupRefused, SetupConflict):
        channel = "pending"
        channel_note = "远端节点状态暂时不可达"
    return {
        "app_id": app_id,
        "environment": env,
        "environment_name": env_name,
        "tenant_id": tenant_id,
        "tenant_name": tenant_name,
        "entry": entry,
        "agent_name": str(row.get("agent_name") or ""),
        "published": published,
        "version_no": version_no,
        "route_revision": route_revision,
        "remote_managed": True,
        "model": model,
        "workspace_id": str(row.get("workspace_id") or ""),
        "native_managed": app_id.startswith("native-"),
        "channel": channel,
        "channel_note": channel_note,
    }


def _native_models(context):
    return getattr(getattr(context, "agent_manager", None), "allowed_models", ()) or ()


def _maintenance_contract(state):
    return (
        type(state.get("native_route_maintenance_contract")) is int
        and state["native_route_maintenance_contract"] == 2
    )


def _readback_transition(context, env, payload, result, engine, version, agent_id):
    """确认的是本次 CAS；网络故障时不重发已经提交的变更。"""
    expected = dict(
        app_id=payload["app_id"],
        entry=payload["entry"],
        engine=engine,
        state="active",
        revision=payload["expected_revision"] + 1,
        agent_version_no=version,
        agent_id=agent_id,
    )
    if (
        not agent_id
        or type(version) is not int
        or version < 1
        or any(
            result.get(k) != v
            for k, v in {
                "app_id": expected["app_id"],
                "state": "active",
                "engine": engine,
                "revision": expected["revision"],
                "version_no": version,
            }.items()
        )
    ):
        raise SetupConflict("REMOTE_CHANGE_UNCONFIRMED")
    try:
        observed = (
            _check_remote_outcome(
                run_remote_app_command(
                    context,
                    env,
                    "app-state",
                    {k: payload[k] for k in ("app_id", "tenant_id", "environment", "entry")},
                )
            ).get("route")
            or {}
        )
    except (auth.SetupRefused, SetupConflict, OSError) as exc:
        raise SetupConflict("REMOTE_CHANGE_UNCONFIRMED") from exc
    if any(
        observed.get(k) != v
        for k, v in {**expected, "tenant_id": payload["tenant_id"], "environment": env}.items()
    ):
        raise SetupConflict("REMOTE_CHANGE_UNCONFIRMED")


def _write_transition(context, env, command, payload):
    try:
        result = run_remote_app_command(context, env, command, payload)
    except (auth.SetupRefused, OSError) as exc:
        raise SetupConflict("REMOTE_CHANGE_UNCONFIRMED") from exc
    return _check_remote_outcome(result)


def _submit_publication(context, env, state, payload):
    native = (state.get("route") or {}).get("engine") == "native"
    if native and (not _maintenance_contract(state) or not (payload.get("snapshot") or {}).get("agent_spec")):
        raise SetupConflict("AGENT_SPEC_INVALID")
    if not native:
        return _check_remote_outcome(run_remote_app_command(context, env, "app-publish", payload))
    result = _write_transition(context, env, "app-publish-native", payload)
    _readback_transition(
        context, env, payload, result, "native", result.get("version_no"), state["route"].get("agent_id")
    )
    return result


def _remote_operator_snapshot(text, state, context):
    if state.get("native_operator_publish_contract") == 1 and state.get("app"):
        return node_publication.operator_snapshot(text, _native_models(context))
    return {"node_manifest": text}


def template_tool_names(template: dict) -> list[str]:
    return [str(t["name"]) for t in (template.get("tools") or []) if isinstance(t, dict) and t.get("name")]


def executor_sync_required(declared: set[str], supported: set[str], caps: Any) -> bool:
    reported = caps.get("tools_sha256") if isinstance(caps, dict) else None
    if not (declared <= supported and isinstance(reported, str) and reported):
        return False
    raw = files("aiops_diagnostics.operator").joinpath("operator_tools.json").read_bytes()
    return reported != hashlib.sha256(raw).hexdigest()


def remote_publish_operator_studio(
    service: Any,
    caller: Any,
    row: dict[str, Any],
    revision: int,
    prompt: str,
    tools: list[str],
) -> dict[str, Any]:
    """零 Dify 远端原生管家直连发版：在控制面编译冻结 ``node_manifest`` 后原子写入客户机（ADR-0377）。"""
    env = str(row["environment"])
    tenant_id = str(row["tenant_id"])
    app_id = str(row["app_id"])
    workspace_id = str(row.get("workspace_id") or "")

    state = _check_remote_outcome(
        run_remote_app_command(
            service.context,
            env,
            "app-state",
            {"environment": env, "tenant_id": tenant_id, "app_id": app_id, "entry": "operator"},
        )
    )
    route = state.get("route") or {}
    current_rev = int(route["revision"]) if route else 0
    if (
        current_rev != revision
        or route.get("state") == "retracted"
        or (
            route.get("engine") == "native"
            and (not _maintenance_contract(state) or route.get("app_id") != app_id)
        )
    ):
        raise SetupConflict("SETUP_ROUTE_CHANGED")

    template = state.get("operator_manifest_template")
    if not isinstance(template, dict) or not template:
        raise auth.SetupRefused("SETUP_EXECUTOR_UNAVAILABLE")

    supported = set(template_tool_names(template))
    if any(name not in supported for name in tools):
        raise auth.SetupRefused("OPERATOR_TOOL_NOT_SUPPORTED_BY_ENVIRONMENT")
    if route.get("engine") != "native" and executor_sync_required(
        set(operator_tools.names()), supported, state.get("node_capabilities")
    ):
        raise auth.SetupRefused("SETUP_EXECUTOR_INCOMPATIBLE")

    with tempfile.TemporaryDirectory(prefix="aiops-remote-manifest-") as tmp:
        tpl_file = write_private_text(
            Path(tmp) / "operator-manifest.json",
            json.dumps(template, ensure_ascii=False),
        )
        target = node_publication.NodeTarget(
            app_id=app_id,
            tenant_id=tenant_id,
            environment=env,
            entry="operator",
            config_file=f"/etc/aiops-access-{env}/runtime/agent-runs.json",
            manifest_file=str(tpl_file),
        )
        try:
            manifest_text = node_publication.compile_native_operator_manifest(target, prompt, tools)
        except ValueError as exc:
            raise auth.SetupRefused(str(exc)) from exc

    model_key = str((template.get("model") or {}).get("model_key") or "deepseek-v4-1-flash-261017")
    agent_config = {
        "agent_type": "operations",
        "prompt": prompt.strip()[:8000],
        "knowledge_base_ids": [],
        "model": model_key,
        "output_contract": "diagnosis-v1",
        "opening_questions": [],
        "quick_commands": [],
        "opening_statement": "",
        "suggested_questions": [],
        "allowed_tools": [],
    }
    outcome = _submit_publication(
        service.context,
        env,
        state,
        {
            "environment": env,
            "tenant_id": tenant_id,
            "app_id": app_id,
            "workspace_id": workspace_id,
            "entry": "operator",
            "agent_name": row.get("agent_name") or f"operator-{env}",
            "expected_revision": revision,
            "actor": caller.user_id,
            "snapshot": _remote_operator_snapshot(manifest_text, state, service.context),
            "workflow_id": "",
            "agent_config": agent_config,
            "targets_json": "{}",
        },
    )
    service.context.store.record_publish_audit(
        app_id=app_id,
        action="published",
        reason_code="",
        tenant_id=tenant_id,
        business_entry="operator",
        agent_name=row.get("agent_name") or f"operator-{env}",
        company_user_id=caller.user_id,
        company_username="",
        dify_account_id="",
        version_no=int(outcome["version_no"]),
    )
    return {
        "app_id": app_id,
        "version_no": int(outcome["version_no"]),
        **({"engine": outcome["engine"]} if "engine" in outcome else {}),
        "route_revision": int(outcome["revision"]),
        "published": True,
        "published_prompt": prompt,
        "published_tools": list(tools),
    }


def remote_status(service: Any, caller: Any, row: dict[str, Any]) -> dict[str, Any]:
    env = str(row["environment"])
    tenant_id = str(row["tenant_id"])
    app_id = str(row["app_id"])
    entry = str(row["entry"])
    env_name, tenant_name = auth.environment_display(service.context, env, tenant_id)
    state = _check_remote_outcome(
        run_remote_app_command(
            service.context,
            env,
            "app-state",
            {"environment": env, "tenant_id": tenant_id, "app_id": app_id, "entry": entry},
        )
    )
    route = state.get("route") or {}
    snapshot = state.get("snapshot") or {}
    published = bool(route and route.get("state") == "active" and route.get("app_id") == app_id)
    version_no = int(route["agent_version_no"]) if route and route.get("app_id") == app_id else None
    route_revision = int(route["revision"]) if route else 0
    channel_state = "connected" if state.get("channel_observed") else "pending"
    common = {
        "managed": True,
        "entry": entry,
        "app_id": app_id,
        "platform": caller.platform,
        "published": published,
        "version_no": version_no,
        "route_revision": route_revision,
        "environment": env,
        "environment_name": env_name,
        "tenant_name": tenant_name,
        "remote_managed": True,
    }

    if entry == "operator":
        template = state.get("operator_manifest_template") or {}
        published_prompt = ""
        published_tools: list[str] = []
        manifest_text = snapshot.get("node_manifest") if isinstance(snapshot, dict) else None
        manifest_doc: dict[str, Any] = {}
        if isinstance(manifest_text, str) and manifest_text:
            try:
                manifest_doc = json.loads(manifest_text)
                sys_msgs = manifest_doc.get("system_messages") or []
                if sys_msgs:
                    published_prompt = node_publication.business_prompt(str(sys_msgs[0]))
                published_tools = [str(t["name"]) for t in (manifest_doc.get("tools") or []) if "name" in t]
            except (ValueError, TypeError):
                manifest_doc = {}
        model_info = (
            (template.get("model") or manifest_doc.get("model") or {}) if isinstance(template, dict) else {}
        )
        model_options = (
            template.get("model_options") or manifest_doc.get("model_options") or {}
            if isinstance(template, dict)
            else {}
        )
        return {
            **common,
            "published_prompt": published_prompt,
            "published_tools": published_tools,
            "model": str(model_info.get("model_key") or ""),
            "model_options": model_options,
            "profile": f"operator-{env}",
            "template_tools": template_tool_names(template) if isinstance(template, dict) else [],
            "node_capabilities": state.get("node_capabilities"),
            "channel": channel_state,
        }

    # consumer
    targets = json.loads(row.get("targets_json") or "{}")
    if isinstance(state.get("app"), dict) and state["app"].get("targets_json"):
        with contextlib.suppress(ValueError):
            targets = json.loads(state["app"]["targets_json"])
    model = ""
    draft_sha256 = ""
    knowledge_base_ids: list[str] = []
    try:
        doc = service.console._call(row["workspace_id"], "/console/api/apps/" + app_id)
        if isinstance(doc, dict):
            model = str((doc.get("model_config") or {}).get("model", {}).get("name") or "")
    except Exception:  # noqa: BLE001
        model = ""
    try:
        from aiops_diagnostics.onboarding import self_service_prepare as prepare

        source = DifyDslSource(
            service.settings.dify_console_base_url,
            app_id,
            service.settings.dify_console_api_key,
            row["workspace_id"],
        )
        workflow = workflow_content(DifyDslClient(source).export_dsl())
        draft_sha256 = consumer_publication.workflow_of(workflow)
        knowledge_base_ids = list(prepare.consumer_source_ids({"workflow": workflow}))
    except Exception:  # noqa: BLE001
        draft_sha256 = ""
    channel_obj = {
        "state": channel_state,
        "note": "" if channel_state == "connected" else "已发布 · 尚未观察到线上流量（可随时对话验证）",
    }
    return {
        **common,
        "published_prompt": "",
        "published_tools": [],
        "model": model,
        "model_options": {},
        "profile": "",
        "knowledge_base_ids": knowledge_base_ids,
        "live_app_id": route.get("app_id") if route and route.get("state") == "active" else None,
        "live_version_no": (
            int(route["agent_version_no"]) if route and route.get("state") == "active" else None
        ),
        "live_order_status": bool(targets.get("live_order_status", True)),
        "live_billing_record": bool(targets.get("live_billing_record", True)),
        "channel": channel_obj["state"],
        "channel_note": channel_obj["note"],
        "draft_sha256": draft_sha256,
        "readiness": entry_readiness({"app_id": app_id, "published": published, "state": ""}, channel_obj),
    }


def draft_fingerprint(mc: dict[str, Any]) -> str:
    body = {
        "pre_prompt": mc.get("pre_prompt"),
        "tools": [
            {k: t.get(k) for k in ("provider_id", "provider_type", "tool_name")}
            | {"enabled": t.get("enabled", True)}
            for t in mc.get("agent_mode", {}).get("tools", [])
        ],
    }
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def _require_remote_spec(snapshot):
    try:
        return AgentSpec.from_dict(snapshot.get("agent_spec"))
    except AgentSpecError as exc:
        raise SetupConflict("AGENT_SPEC_INVALID") from exc


def _published_operator_snapshot(state, context):
    current = state.get("snapshot")
    text = current.get("node_manifest") if isinstance(current, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise SetupConflict("SETUP_VERSION_MISMATCH")
    try:
        execution_manifest.from_text(text)
    except ValueError as exc:
        raise auth.SetupRefused("SETUP_EXECUTOR_INCOMPATIBLE") from exc
    snapshot = _remote_operator_snapshot(text, state, context)
    spec = _require_remote_spec(snapshot)
    try:
        with tempfile.TemporaryDirectory(prefix="aiops-remote-manifest-") as tmp:
            template = write_private_text(
                Path(tmp) / "operator-manifest.json", json.dumps(state.get("operator_manifest_template"))
            )
            node_publication.check_operator_snapshot(template, text, snapshot["agent_spec"])
    except (ValueError, KeyError, TypeError, OSError, PrivatePathError) as exc:
        raise auth.SetupRefused("SETUP_EXECUTOR_INCOMPATIBLE") from exc
    return snapshot, spec


def remote_publish(
    service: Any,
    caller: Any,
    row: dict[str, Any],
    revision: int,
    expected_draft: str | None = None,
    *,
    from_published: bool = False,
) -> dict[str, Any]:
    env = str(row["environment"])
    tenant_id = str(row["tenant_id"])
    app_id = str(row["app_id"])
    workspace_id = str(row["workspace_id"])
    entry = str(row["entry"])

    if from_published and expected_draft is not None:
        raise SetupConflict("SETUP_DRAFT_CHANGED")

    state = _check_remote_outcome(
        run_remote_app_command(
            service.context,
            env,
            "app-state",
            {"environment": env, "tenant_id": tenant_id, "app_id": app_id, "entry": entry},
        )
    )
    route = state.get("route") or {}
    current_rev = int(route["revision"]) if route else 0
    if (
        current_rev != revision
        or route.get("state") == "retracted"
        or (
            from_published
            and (
                route.get("state") != "active"
                or route.get("app_id") != app_id
                or route.get("engine") not in ("native", "node" if entry == "operator" else "dify")
            )
        )
        or (
            route.get("engine") == "native"
            and (not _maintenance_contract(state) or route.get("app_id") != app_id)
        )
    ):
        raise SetupConflict("SETUP_ROUTE_CHANGED")

    if entry == "consumer" and (
        state.get("native_consumer_publish_contract") != 2
        or (
            from_published
            and route.get("engine") == "dify"
            and state.get("preserves_dify_workflow_key_ref") is not True
        )
    ):
        raise auth.SetupRefused("ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE")

    def dify_source():
        return DifyDslSource(
            service.settings.dify_console_base_url,
            app_id,
            service.settings.dify_console_api_key,
            workspace_id,
        )

    fingerprint = None
    if entry == "operator":
        template = state.get("operator_manifest_template")
        if from_published:
            snapshot, spec = _published_operator_snapshot(state, service.context)
            fingerprint, prompt = spec.fingerprint(), node_publication.business_prompt(spec.system_prompt)
        else:
            doc = service.console._call(workspace_id, "/console/api/apps/" + app_id)
            mc = doc["model_config"]
            if _declared_dataset_ids(mc):
                raise auth.SetupRefused("SETUP_KNOWLEDGE_NOT_SUPPORTED")
            if expected_draft is not None and expected_draft != draft_fingerprint(mc):
                raise SetupConflict("SETUP_DRAFT_CHANGED")
            if not isinstance(template, dict) or not template:
                raise auth.SetupRefused("SETUP_EXECUTOR_UNAVAILABLE")
            with tempfile.TemporaryDirectory(prefix="aiops-remote-manifest-") as tmp:
                tpl_file = write_private_text(
                    Path(tmp) / "operator-manifest.json", json.dumps(template, ensure_ascii=False)
                )
                target = node_publication.NodeTarget(
                    app_id=app_id,
                    tenant_id=tenant_id,
                    environment=env,
                    entry="operator",
                    config_file=f"/etc/aiops-access-{env}/runtime/agent-runs.json",
                    manifest_file=str(tpl_file),
                )
                try:
                    manifest_text = node_publication.candidate(
                        dify_source(),
                        target,
                        operator_preview={"pre_prompt": mc["pre_prompt"], "tools": mc["agent_mode"]["tools"]},
                    )
                except ValueError as exc:
                    raise auth.SetupRefused(str(exc)) from exc
            snapshot = _remote_operator_snapshot(manifest_text, state, service.context)
            prompt = str(mc.get("pre_prompt") or "")

        model_key = str((template.get("model") or {}).get("model_key") or "deepseek-v4-1-flash-261017")
        agent_config = {
            "agent_type": "operations",
            "prompt": prompt,
            "knowledge_base_ids": [],
            "model": model_key,
            "output_contract": "diagnosis-v1",
            "opening_questions": [],
            "quick_commands": [],
            "opening_statement": "",
            "suggested_questions": [],
            "allowed_tools": [],
        }
        outcome = _submit_publication(
            service.context,
            env,
            state,
            {
                "environment": env,
                "tenant_id": tenant_id,
                "app_id": app_id,
                "workspace_id": workspace_id,
                "entry": "operator",
                "agent_name": row.get("agent_name") or f"operator-{env}",
                "expected_revision": revision,
                "actor": caller.user_id,
                "snapshot": snapshot,
                "workflow_id": "",
                "agent_config": agent_config,
                "targets_json": "{}",
            },
        )
        service.context.store.record_publish_audit(
            app_id=app_id,
            action="published",
            reason_code="",
            tenant_id=tenant_id,
            business_entry="operator",
            agent_name=row.get("agent_name") or f"operator-{env}",
            company_user_id=caller.user_id,
            company_username="",
            dify_account_id="",
            version_no=int(outcome["version_no"]),
        )
        return {
            **({"engine": outcome["engine"]} if "engine" in outcome else {}),
            **({"spec_fingerprint": fingerprint} if from_published else {}),
            "version_no": int(outcome["version_no"]),
            "action": str(outcome.get("action") or "published"),
            "app_id": app_id,
            "revision": int(outcome["revision"]),
        }

    # consumer publish
    from aiops_diagnostics.consumer.agent_contract import ConsumerFlowError
    from aiops_diagnostics.onboarding import self_service_prepare as prepare

    workflow_id = str(route.get("workflow_id") or "").strip()
    if from_published and not workflow_id:
        raise SetupConflict("SETUP_VERSION_MISMATCH")
    client = DifyDslClient(dify_source())
    workflow = workflow_content(
        client.export_dsl(workflow_id=workflow_id) if from_published else client.export_dsl()
    )
    if not consumer_documents.enabled(workflow):
        raise auth.SetupRefused("SETUP_CONSUMER_CONTENT_REQUIRED")
    if expected_draft is not None and expected_draft != consumer_publication.workflow_of(workflow):
        raise SetupConflict("SETUP_DRAFT_CHANGED")

    selected_kb_ids = list(prepare.consumer_source_ids({"workflow": workflow}))
    granted_ids = set(state.get("granted_knowledge_base_ids") or [])
    ceiling_rows = [json.loads(row.get("targets_json") or "{}")]
    if remote_app := state.get("app"):
        ceiling_rows.append(json.loads(remote_app.get("targets_json") or "{}"))
    static = state.get("consumer_targets") or {}
    matching = [
        target
        for target in static.get("targets", [])
        if (target.get("environment"), target.get("tenant_id"), target.get("app_id"))
        == (env, tenant_id, app_id)
    ]
    if any(
        not set(selected_kb_ids) <= set(item.get("knowledge_base_ids") or ())
        for item in ceiling_rows + matching
    ):
        raise ConsumerFlowError("当前应用未获授权使用所选知识库")
    ceiling_rows.extend(matching)
    if "targets" not in static and any(k in static for k in ("live_order_status", "live_billing_record")):
        ceiling_rows.append(static)
    owned = _remote_owned_libraries(service.context, tenant_id, env, granted_ids)
    try:
        require_owned(selected_kb_ids, owned)
    except ValueError as exc:
        service.context.store.record_publish_audit(
            app_id=app_id,
            action="refused",
            reason_code="CONSUMER_FLOW_INVALID",
            tenant_id=tenant_id,
            business_entry="consumer",
            agent_name=row["agent_name"],
            company_user_id=caller.user_id,
        )
        hint = (
            "请核对正式工作流的选库，本次未冻结版本"
            if from_published
            else "请核对当前应用草稿的选库，本次提示词与选库未发布"
        )
        raise ConsumerFlowError(f"{exc}；{hint}") from exc

    flags = consumer_publication.flags_of(workflow)
    # 版本继承登记的能力上限；图只能收窄本版读取，不能把开关写回登记成为下一版的授权。
    targets = {
        "knowledge_base_ids": selected_kb_ids,
        **{key: all(limit.get(key) is True for limit in ceiling_rows) for key in flags},
        "photo_enabled": False,
    }
    consumer_snapshot = {
        "consumer_service": {
            "callback_version": 6,
            "photo_enabled": targets["photo_enabled"],
            "content": {
                "schema": consumer_documents.SCHEMA,
                "tenant_id": tenant_id,
                "environment": env,
                "state": "published",
                "mode": "documents",
            },
            "knowledge_base_ids": selected_kb_ids,
            **{key: enabled and targets[key] for key, enabled in flags.items()},
        }
    }
    if remote_app:
        consumer_snapshot.update(
            consumer_spec_fields(
                workflow, consumer_snapshot["consumer_service"], owned, _native_models(service.context)
            )
        )
    if route.get("engine") == "native" and not consumer_snapshot.get("agent_spec"):
        raise SetupConflict("AGENT_SPEC_INVALID")

    key_content = ""
    if from_published:
        spec = _require_remote_spec(consumer_snapshot)
        fingerprint, con_model_name = spec.fingerprint(), spec.model
    else:
        # 先在 36 Dify 发布工作流，再写客户机运行路由
        service.console._call(
            workspace_id, f"/console/api/apps/{app_id}/workflows/publish", method="POST", body={}
        )
        app_detail = service.console._call(workspace_id, f"/console/api/apps/{app_id}")
        workflow_id = str((app_detail.get("workflow") or {}).get("id") or "")
        if not workflow_id:
            raise auth.SetupRefused("DIFY_ROUTE_NOT_ADVANCED")
        frozen = workflow_content(client.export_dsl(workflow_id=workflow_id))
        if frozen != workflow:
            raise SetupConflict("SETUP_DRAFT_CHANGED")

        if service.settings.chat_dify_key_dir:
            key_ref = ensure_service_key(
                service.console,
                service.settings.chat_dify_key_dir,
                workspace_id,
                app_id,
                database=service.settings.database_file,
            )
            key_path = Path(key_ref)
            if key_path.is_file():
                key_content = key_path.read_text(encoding="utf-8").strip()

        con_model_name = (
            str((app_detail.get("model_config") or {}).get("model", {}).get("name") or "")
            or "deepseek-v4-1-flash-261017"
        )
    agent_config = {
        "agent_type": "customer",
        "prompt": "",
        "knowledge_base_ids": selected_kb_ids,
        "model": con_model_name,
        "output_contract": "blocks-v1",
        "opening_questions": [],
        "quick_commands": [],
        "opening_statement": "",
        "suggested_questions": [],
        "allowed_tools": [],
    }
    outcome = _submit_publication(
        service.context,
        env,
        state,
        {
            "environment": env,
            "tenant_id": tenant_id,
            "app_id": app_id,
            "workspace_id": workspace_id,
            "entry": "consumer",
            "agent_name": row.get("agent_name") or f"consumer-{app_id}",
            "expected_revision": revision,
            "actor": caller.user_id,
            "snapshot": consumer_snapshot,
            "workflow_id": workflow_id,
            "agent_config": agent_config,
            "key_content": key_content,
            "targets_json": json.dumps(targets, ensure_ascii=False, sort_keys=True),
        },
    )
    service.context.store.record_publish_audit(
        app_id=app_id,
        action="published",
        reason_code="",
        tenant_id=tenant_id,
        business_entry="consumer",
        agent_name=row["agent_name"],
        company_user_id=caller.user_id,
        company_username="",
        dify_account_id="",
        version_no=int(outcome["version_no"]),
    )
    return {
        **({"engine": outcome["engine"]} if "engine" in outcome else {}),
        **({"spec_fingerprint": fingerprint} if from_published else {}),
        "version_no": int(outcome["version_no"]),
        "action": str(outcome.get("action") or "published"),
        "app_id": app_id,
        "revision": int(outcome["revision"]),
    }


def remote_versions(service: Any, caller: Any, row: dict[str, Any]) -> list[int]:
    _ = caller
    env = str(row["environment"])
    outcome = _check_remote_outcome(
        run_remote_app_command(
            service.context,
            env,
            "app-versions",
            {
                "environment": env,
                "tenant_id": str(row["tenant_id"]),
                "app_id": str(row["app_id"]),
                "entry": str(row["entry"]),
                "agent_name": str(row.get("agent_name") or ""),
            },
        )
    )
    return [int(v) for v in (outcome.get("versions") or [])]


def _approved_promotion_fingerprint(settings, env, tenant_id, entry):
    from aiops_diagnostics.gateway import native_turn_relay

    try:
        if settings.role != "control-plane" or not settings.native_relay_file:
            raise ValueError("pilot control plane required")
        cfg = native_turn_relay.read_config(
            settings.native_relay_file, {"trust_file", "operator_spec", "consumer_spec"}
        )
        if (cfg["environment"], cfg["tenant_id"]) != (env, tenant_id):
            raise ValueError("pilot scope mismatch")
        return cfg[f"{entry}_spec"]
    except (ValueError, OSError, PrivatePathError) as exc:
        raise auth.SetupRefused("NATIVE_RELAY_NOT_IN_PILOT") from exc


def remote_change_version(
    service: Any,
    caller: Any,
    row: dict[str, Any],
    revision: int,
    version: int | None = None,
    *,
    engine: str | None = None,
) -> dict[str, Any]:
    from aiops_diagnostics.common.platform_constants import MIN_SERVICEABLE_CALLBACK_VERSION

    env = str(row["environment"])
    tenant_id = str(row["tenant_id"])
    app_id = str(row["app_id"])
    entry = str(row["entry"])
    command = None
    if version is not None or engine is not None:
        state = _check_remote_outcome(
            run_remote_app_command(
                service.context,
                env,
                "app-state",
                {
                    "environment": env,
                    "tenant_id": tenant_id,
                    "app_id": app_id,
                    "entry": entry,
                },
            )
        )
        route = state.get("route") or {}
        if route.get("revision") != revision or route.get("app_id") != app_id:
            raise SetupConflict("SETUP_ROUTE_CHANGED")
        legacy = "dify" if entry == "consumer" else "node"
        current_engine = route.get("engine")
        if current_engine == "native" and engine in (None, "native"):
            command = "app-restore-native"
        elif current_engine == legacy and engine == "native":
            command = "app-promote-native"
        elif current_engine == "native" and engine == legacy:
            command = "app-rollback-engine"
        elif engine is not None and current_engine != engine:
            raise SetupConflict("NATIVE_REMOTE_UNSUPPORTED")
        if command and (
            route.get("state") != "active" or version is None or not _maintenance_contract(state)
        ):
            raise SetupConflict("NATIVE_REMOTE_UNSUPPORTED")
    payload = {
        "environment": env,
        "tenant_id": tenant_id,
        "app_id": app_id,
        "workspace_id": str(row["workspace_id"]),
        "entry": entry,
        "expected_revision": revision,
        "version_no": version,
        "actor": caller.user_id,
        "min_callback_version": MIN_SERVICEABLE_CALLBACK_VERSION,
    }
    if command:
        effective = engine or "native"
        if command == "app-promote-native":
            contract = state.get("native_route_promotion_contract")
            if type(contract) is not int or contract != 1:
                raise auth.SetupRefused("ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE")
            payload["approved_spec_fingerprint"] = _approved_promotion_fingerprint(
                service.settings, env, tenant_id, entry
            )
        if effective == "native":
            payload["allowed_models"] = sorted(_native_models(service.context))
            if not payload["allowed_models"]:
                raise SetupConflict("AGENT_SPEC_INVALID")
        if command != "app-restore-native":
            payload["engine"] = effective
        outcome = _write_transition(service.context, env, command, payload)
        _readback_transition(
            service.context, env, payload, outcome, effective, version, route.get("agent_id")
        )
    else:
        outcome = _check_remote_outcome(
            run_remote_app_command(service.context, env, "app-change-version", payload)
        )
    if entry == "consumer" and version is not None and "callback_version" in outcome:
        cb_ver = outcome.get("callback_version")
        if type(cb_ver) is not int or cb_ver < MIN_SERVICEABLE_CALLBACK_VERSION:
            raise SetupConflict("CONSUMER_VERSION_UPGRADE_REQUIRED")
        if cb_ver != MIN_SERVICEABLE_CALLBACK_VERSION:
            raise SetupConflict("CONSUMER_VERSION_UNSUPPORTED")
    service.context.store.record_publish_audit(
        app_id=app_id,
        action=str(outcome.get("action") or ("retracted" if version is None else "restored")),
        tenant_id=tenant_id,
        business_entry=entry,
        agent_name=str(row["agent_name"]),
        company_user_id=caller.user_id,
        version_no=int(outcome["version_no"]),
    )
    return {
        **({"engine": effective} if command else {}),
        "app_id": app_id,
        "entry": entry,
        "revision": int(outcome["revision"]),
        "state": str(outcome["state"]),
        "version_no": int(outcome["version_no"]),
    }


def remote_knowledge(service: Any, caller: Any, row: dict[str, Any]) -> dict[str, Any]:
    _ = caller
    env = str(row["environment"])
    tenant_id = str(row["tenant_id"])
    app_id = str(row["app_id"])
    state = _check_remote_outcome(
        run_remote_app_command(
            service.context,
            env,
            "app-state",
            {"environment": env, "tenant_id": tenant_id, "app_id": app_id, "entry": "consumer"},
        )
    )
    granted_ids = set(state.get("granted_knowledge_base_ids") or [])
    libraries = _remote_owned_libraries(service.context, tenant_id, env, granted_ids)
    return {
        "libraries": [
            {
                "id": r["knowledge_base_id"],
                "name": r.get("name") or r["knowledge_base_id"],
                "allowed": r["audience"] == "customer",
            }
            for r in libraries
        ]
    }


def remote_set_knowledge_access(
    service: Any,
    caller: Any,
    row: dict[str, Any],
    knowledge_base_id: str,
    allowed: bool,
) -> dict[str, Any]:
    env = str(row["environment"])
    tenant_id = str(row["tenant_id"])
    libraries = remote_knowledge(service, caller, row)
    if knowledge_base_id not in {r["id"] for r in libraries["libraries"]}:
        raise auth.SetupRefused("SETUP_KNOWLEDGE_CROSS_TENANT")
    # 1. 先更新客户机 gateway.db（运行真相源）
    outcome = _check_remote_outcome(
        run_remote_app_command(
            service.context,
            env,
            "app-knowledge-grant",
            {
                "environment": env,
                "tenant_id": tenant_id,
                "knowledge_base_id": knowledge_base_id,
                "allowed": allowed,
                "actor": caller.user_id,
            },
        )
    )
    # 2. 同步镜像到 41 控制面（供总览与知识委派读取）
    grants = KnowledgeGrants(service.settings.database_file)
    if allowed:
        grants.grant(tenant_id, env, knowledge_base_id, caller.user_id)
    else:
        grants.revoke(tenant_id, env, knowledge_base_id)
    return {"id": knowledge_base_id, "allowed": bool(outcome["allowed"])}


def remote_operator_run_logs(
    service: Any,
    caller: Any,
    row: dict[str, Any],
    *,
    page: int = 1,
    limit: int = 20,
    run_id: str | None = None,
) -> dict[str, Any]:
    """经已钉扎容器只读 bundle 通道代理读取远端客户节点管家运行日志元数据（ADR-0390）。"""
    if not getattr(caller, "platform", False):
        raise auth.SetupRefused("SETUP_PLATFORM_PERMISSION_REQUIRED")
    env = str(row["environment"])
    tenant_id = str(row["tenant_id"])
    app_id = str(row["app_id"])
    req_payload: dict[str, Any] = {
        "environment": env,
        "tenant_id": tenant_id,
        "app_id": app_id,
    }
    if run_id is not None:
        req_payload["run_id"] = run_id
    else:
        req_payload["page"] = page
        req_payload["limit"] = limit
    outcome = _check_remote_outcome(run_remote_app_command(service.context, env, "app-run-logs", req_payload))
    if run_id is not None:
        item = outcome.get("item")
        if not isinstance(item, dict):
            raise auth.SetupRefused("SETUP_UNAVAILABLE")
        return item
    raw_items = outcome.get("items")
    if not isinstance(raw_items, list):
        raise auth.SetupRefused("SETUP_UNAVAILABLE")
    return {
        "items": raw_items,
        "page": int(outcome.get("page", page)),
        "has_more": bool(outcome.get("has_more", False)),
    }


def _remote_shortcuts(service, caller, row, operation, payload):
    env = row["environment"]
    request = {
        **payload,
        "operation": operation,
        "app_id": row["app_id"],
        "environment": env,
        "tenant_id": row["tenant_id"],
        "business_entry": row["entry"],
        "actor": caller.user_id,
    }
    outcome = run_remote_app_command(service.context, env, "app-shortcuts", request)
    for error in (ShortcutValidationError, ShortcutNotFound, ShortcutForbidden):
        if outcome.get("refused") == error.code:
            raise error(error.code)
    result = _check_remote_outcome(outcome)
    return {
        k: v for k, v in result.items() if k in {"shortcuts", "shortcut", "version", "supported_languages"}
    }


def remote_shortcuts_list(service, caller, row):
    return _remote_shortcuts(service, caller, row, "list", {})


def remote_shortcuts_save(service, caller, row, payload):
    return _remote_shortcuts(service, caller, row, "save", payload)


def remote_shortcuts_action(service, caller, row, payload):
    return _remote_shortcuts(service, caller, row, "action", payload)
