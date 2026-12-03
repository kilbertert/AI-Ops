"""将已登记节点的 SOP 发布为不可变执行清单，复用既有版本和正式路由。"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from aiops_diagnostics.common.private_files import validate_private_file
from aiops_diagnostics.dify import DifyDslClient
from aiops_diagnostics.execution import execution_manifest
from aiops_diagnostics.execution.agent_runs import AgentRunConfig
from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore, RouteBindingError
from aiops_diagnostics.gateway import gateway_db
from aiops_diagnostics.identity.order_visibility import (
    TenantVisibility,
    normalize_tenant,
    visible_orders,
)
from aiops_diagnostics.publication.agent_lifecycle import config_from_snapshot
from aiops_diagnostics.publication.dify_dsl_sync import SyncOutcome


class NodeRouteConflict(ValueError):
    """正式指针已变化，必须保留当前已发布状态。"""


@dataclass(frozen=True)
class NodeTarget:
    app_id: str
    tenant_id: str
    environment: str
    config_file: str
    manifest_file: str
    entry: str = "consumer"
    cpms_base_url: str = ""
    proxy_base_url: str = ""

    @property
    def scenario(self):
        return "operator_order_diagnosis" if self.entry == "operator" else "consumer_own_order_status"


def targets(path: str) -> tuple[NodeTarget, ...]:
    if not path:
        return ()
    declared = Path(path).expanduser().absolute()
    validate_private_file(declared)
    if declared.stat().st_size > 262144:
        raise ValueError("node targets too large")
    body = json.loads(declared.read_text())
    if (
        not isinstance(body, dict)
        or body.get("schema") != "aiops-node-targets/1"
        or not isinstance(body.get("targets"), list)
    ):
        raise ValueError("unsupported node target schema")
    result = tuple(NodeTarget(**row) for row in body["targets"])
    if len({(r.environment, r.tenant_id, r.app_id) for r in result}) != len(result):
        raise ValueError("duplicate node target")
    if any(
        not all(
            isinstance(value, str) and value.strip()
            for value in (row.app_id, row.tenant_id, row.environment, row.config_file, row.manifest_file)
        )
        for row in result
    ):
        raise ValueError("node target fields must be nonempty strings")
    for row in result:
        validate_target(row)
    return result


def validate_target(row):
    if row.entry not in {"consumer", "operator"}:
        raise ValueError("invalid node entry")
    if row.entry == "operator":
        from aiops_diagnostics.common.endpoint_policy import canonical_gateway_url

        canonical_gateway_url(row.cpms_base_url)
        canonical_gateway_url(row.proxy_base_url)
    if AgentRunConfig.load(Path(row.config_file)).environment != row.environment:
        raise ValueError("node target environment mismatch")
    if execution_manifest.load(row.manifest_file) is None:
        raise ValueError("node target manifest missing")


def managed_target(settings, profile_id, app_id, tenant_id):
    from aiops_diagnostics.execution.operator_profiles import profiles

    row = NodeTarget(app_id=app_id, tenant_id=tenant_id, **profiles(settings)[profile_id]["target"])
    validate_target(row)
    return row


def all_targets(settings):
    legacy = targets(settings.chat_node_targets_file)
    if not getattr(settings, "operator_profiles_file", ""):
        return legacy
    from aiops_diagnostics.dify import SelfServiceStore
    from aiops_diagnostics.execution.operator_profiles import profiles

    configured = profiles(settings)
    for profile in configured.values():
        validate_target(NodeTarget(app_id="profile", tenant_id="profile", **profile["target"]))
    by_id = {t.app_id: t for t in legacy}
    # 受管目录里现在也有**客户端**行（`entry='consumer'`，没有 node profile）与
    # **远端独立客户环境**行（ADR-0372，`environment != settings.execution_environment`）。
    # 它们不是本机节点目标：拿空或远端 profile_id 去查本机 profile 会 KeyError，而那会让
    # **整个**目标列表加载失败 —— 一个远端/客户端应用顺手把本机管家端全部停掉。
    local_env = str(getattr(settings, "execution_environment", "") or "").strip()
    for row in SelfServiceStore(settings.database_file).apps(entry="operator"):
        row_env = str(row.get("environment") or "").strip()
        if row_env and local_env and row_env != local_env:
            continue
        if not row["profile_id"]:
            continue
        t = NodeTarget(
            app_id=row["app_id"], tenant_id=row["tenant_id"], **configured[row["profile_id"]]["target"]
        )
        if t.app_id in by_id and by_id[t.app_id] != t:
            raise ValueError("managed target conflicts with file")
        by_id[t.app_id] = t
    return tuple(by_id.values())


def target_for(settings: Any, binding: Any) -> NodeTarget | None:
    target = next(
        (
            r
            for r in all_targets(settings)
            if r.app_id == binding.app_id
            and visible_orders(
                [{"tenant_id": r.tenant_id}],
                TenantVisibility(allowed=frozenset({normalize_tenant(binding.tenant_id)})),
            ).rows
            and r.environment == settings.execution_environment
            and r.entry == binding.business_entry
        ),
        None,
    )

    if target is not None and getattr(settings, "environment_registry_file", ""):
        from aiops_diagnostics.common.environment_registry import for_settings

        row = for_settings(settings).require(target.tenant_id)
        if target.environment != settings.environment or (
            target.entry == "operator" and target.cpms_base_url.rstrip("/") != row["cpms_base_url"]
        ):
            raise ValueError("node target conflicts with registered environment")
    return target


OPERATOR_STUDIO_PROMPT_MAX_CHARS = 16000


def _load_manifest_template(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    validate_private_file(path)
    raw_text = path.read_text()
    execution_manifest.from_text(raw_text)
    raw = json.loads(raw_text)
    body = {key: raw[key] for key in ("schema", "name", "history_policy")}
    body["model_options"] = {
        key: value
        for key, value in raw["model_options"].items()
        if key
        in {
            "temperature",
            "max_tokens",
            "top_p",
            "frequency_penalty",
            "presence_penalty",
            "seed",
            "stop_sequences",
        }
    }
    body["tools"] = [
        {key: tool[key] for key in ("name", "description", "input_schema")} for tool in raw["tools"]
    ]
    body["model"] = {
        key: raw["model"][key] for key in ("provider_key", "adapter_key", "model_key", "endpoint")
    }
    return raw, body


def _apply_operator_tools(body: dict[str, Any], allowed: Sequence[str]) -> None:
    from aiops_diagnostics.execution.chat_execution import OPERATOR_TOOL_NAMES
    from aiops_diagnostics.operator import operator_tools

    if len(set(allowed)) != len(allowed):
        raise ValueError("duplicate CPMS tool")
    if any(not isinstance(name, str) or name not in OPERATOR_TOOL_NAMES for name in allowed):
        raise ValueError("operator publication contains an unimplemented tool")
    body["schema"] = execution_manifest.AGENT_SCHEMA
    body["history_policy"] = execution_manifest.AGENT_HISTORY
    template = {item["name"]: item for item in body["tools"]}
    if len(template) != len(body["tools"]) or not set(template).issubset(OPERATOR_TOOL_NAMES):
        raise ValueError("invalid CPMS node template")
    if not set(allowed).issubset(template):
        raise ValueError("CPMS tool missing from node template")
    body["tools"] = [template[name] for name in allowed]
    for tool in body["tools"]:
        # 参数集合必须**恰好等于**声明登记的那几个。校验对象从「必须为空」换成了
        # 「必须是声明的那一份」—— 强度不降，判据从常量变成了数据。
        if json.loads(tool["input_schema"]) != json.loads(operator_tools.tool(tool["name"]).input_schema()):
            raise ValueError("CPMS tool parameters must match the declaration")


def check_operator_snapshot(template_path: Path, text: str, spec: dict, *, legacy_import=False) -> bool:
    """用目标的现行模型/工具模板复验清单；请求只能决定正文与工具子集。"""
    from aiops_diagnostics.publication.agent_spec import AgentSpec, compile_operator_manifest_to_spec

    declared = AgentSpec.from_dict(spec)
    if compile_operator_manifest_to_spec(text) != declared:
        raise ValueError("operator spec does not match published manifest")
    actual = json.loads(text)
    _, expected = _load_manifest_template(template_path)
    _apply_operator_tools(expected, declared.allowed_tools)
    expected["system_messages"] = actual["system_messages"]
    if expected == actual:
        return True
    if legacy_import:
        # 旧发布只约束授权工具与参数，允许说明文字不同；它仍可用 node，不生成原生规范。
        for selected, received in zip(expected["tools"], actual["tools"], strict=True):
            selected["description"] = received["description"]
        if expected == actual:
            return False
    raise ValueError("operator publication conflicts with target manifest")


def compile_native_operator_manifest(target: NodeTarget, prompt: str, tools: Sequence[str]) -> str:
    """零 Dify 直接从原生提示词与受控工具白名单编译冻结 ``node_manifest``（ADR-0377）。"""
    if target.entry != "operator":
        raise ValueError("native operator manifest requires an operator target")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > OPERATOR_STUDIO_PROMPT_MAX_CHARS:
        raise ValueError("node SOP prompt missing or too large")
    if not isinstance(tools, (list, tuple)) or len(tools) > 64:
        raise ValueError("invalid CPMS tool selection")
    _raw, body = _load_manifest_template(Path(target.manifest_file))
    _apply_operator_tools(body, tools)
    from aiops_diagnostics.operator.operator_agent import INSTRUCTIONS

    body["system_messages"] = [prompt + "\n" + INSTRUCTIONS]
    text = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    execution_manifest.from_text(text)
    return text


def candidate(source: Any, target: NodeTarget, *, operator_preview: dict | None = None) -> str:
    """首片节点 SOP 只取 chat 应用的 pre_prompt；执行工具/模型由可信模板限定。"""
    document = yaml.safe_load(DifyDslClient(source).export_dsl())
    if operator_preview is not None:
        if target.entry != "operator":
            raise ValueError("preview draft requires an operator target")
        document["model_config"] = {
            "pre_prompt": operator_preview["pre_prompt"],
            "agent_mode": {"tools": operator_preview["tools"]},
        }
    if document.get("app", {}).get("mode") not in {"chat", "agent-chat", "completion"}:
        raise ValueError("node SOP requires a chat/completion editor, not a workflow graph")
    prompt = document.get("model_config", {}).get("pre_prompt")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 8000:
        raise ValueError("node SOP prompt missing or too large")
    _raw, body = _load_manifest_template(Path(target.manifest_file))
    if target.entry == "operator":
        from aiops_diagnostics.execution.chat_execution import OPERATOR_TOOL_NAMES

        entries = document.get("model_config", {}).get("agent_mode", {}).get("tools", [])
        if not isinstance(entries, list) or len(entries) > 32:
            raise ValueError("invalid CPMS tool selection")
        provider = DifyDslClient(source).tool_provider_ids().get("cpms-node")
        allowed = []
        for item in entries:
            if not isinstance(item, dict) or type(item.get("enabled", True)) is not bool:
                raise ValueError("invalid CPMS tool selection")
            if item.get("enabled", True):
                if (
                    item.get("provider_id") != provider
                    or not provider
                    or item.get("provider_type") != "api"
                    or item.get("tool_name") not in OPERATOR_TOOL_NAMES
                ):
                    raise ValueError("operator publication contains an unimplemented tool")
                allowed.append(item["tool_name"])
        _apply_operator_tools(body, allowed)
    body["system_messages"] = [prompt]
    if target.entry == "operator":
        from aiops_diagnostics.operator.operator_agent import INSTRUCTIONS

        body["system_messages"] = [prompt + "\n" + INSTRUCTIONS]
    text = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    execution_manifest.from_text(text)
    return text


OPERATOR_OUTPUT_PREFIX = "仅诊断本次授权订单。先调用 cpms_order_detail，再按需读取 cpms_charging_samples。"


def business_prompt(text):
    """去除可识别的旧/新系统协议后缀，编辑器只展示业务SOP。"""
    from aiops_diagnostics.operator.operator_agent import INSTRUCTIONS, INSTRUCTIONS_WITH_CURRENCY_GUARD

    for suffix in (INSTRUCTIONS, INSTRUCTIONS_WITH_CURRENCY_GUARD):
        if text.endswith("\n" + suffix):
            return text[: -(len(suffix) + 1)]
    prefix, separator, _ = text.rpartition("\n" + OPERATOR_OUTPUT_PREFIX)
    return prefix if separator else text


def publish(
    manager: Any, admin: Any, binding: Any, source: Any, target: NodeTarget, *, operator_preview=None
) -> SyncOutcome:
    from aiops_diagnostics.publication.agent_lifecycle import AgentConfig

    text = candidate(source, target, operator_preview=operator_preview)
    config = None
    if not any(a.name == binding.agent_name for a in manager.list(admin)):
        document = yaml.safe_load(DifyDslClient(source).export_dsl())
        config = AgentConfig(
            agent_type="operations" if target.entry == "operator" else "customer",
            prompt=(operator_preview or document["model_config"])["pre_prompt"],
            knowledge_base_ids=(),
            model=document["model_config"]["model"]["name"],
            output_contract="diagnosis-v1" if target.entry == "operator" else "blocks-v1",
        )
    return publish_frozen(manager, admin, binding, source.workspace_id, text, config)


def publish_native_operator(
    manager: Any,
    admin: Any,
    binding: Any,
    workspace_id: str,
    target: NodeTarget,
    prompt: str,
    tools: Sequence[str],
    *,
    default_model: str = "",
) -> SyncOutcome:
    """零 Dify 原生管家直连发版：直接编译冻结 ``node_manifest`` 并写入不可变版本（ADR-0377）。"""
    from aiops_diagnostics.publication.agent_lifecycle import AgentConfig

    text = compile_native_operator_manifest(target, prompt, tools)
    config = None
    if not any(a.name == binding.agent_name for a in manager.list(admin)):
        manifest_doc = json.loads(text)
        model_name = default_model or str((manifest_doc.get("model") or {}).get("model_key") or "")
        config = AgentConfig(
            agent_type="operations",
            prompt=prompt.strip()[:8000],
            knowledge_base_ids=(),
            model=model_name,
            output_contract="diagnosis-v1",
        )
    return publish_frozen(manager, admin, binding, workspace_id, text, config)


def operator_snapshot(text: str, allowed_models) -> dict[str, Any]:
    """只从本次冻结的 manifest 派生原生规范；旧节点专用格式保留原快照。"""
    from aiops_diagnostics.publication.agent_spec import AgentSpecError, compile_operator_manifest_to_spec

    snapshot: dict[str, Any] = {"node_manifest": text}
    with contextlib.suppress(AgentSpecError):
        spec = compile_operator_manifest_to_spec(text)
        if allowed_models is None or spec.model in allowed_models:
            snapshot["agent_spec"] = spec.to_dict()
    return snapshot


def publish_frozen(manager, admin, binding, workspace_id, text, config, *, remote_template=None):
    """已核冻结manifest沿原不可变版本提交；不访问Console、不提前切route。"""
    execution_manifest.from_text(text)
    lease = (
        gateway_db.connection(manager.store.path, write=True) if remote_template else contextlib.nullcontext()
    )
    with lease as conn:
        frozen = operator_snapshot(text, (manager.allowed_models or ()) if remote_template else None)
        if (
            remote_template
            and "agent_spec" in frozen
            and not check_operator_snapshot(
                Path(remote_template), text, frozen["agent_spec"], legacy_import=True
            )
        ):
            del frozen["agent_spec"]
        agent = next((a for a in manager.list(admin, connection=conn) if a.name == binding.agent_name), None)
        if agent is None:
            manager._validate_config(config, enforce_model=True)
            agent = manager.create(
                admin, name=binding.agent_name, description="", config=config, connection=conn
            )
        if agent.status not in {"published", "draft"}:
            raise ValueError("node agent is not publishable")
        previous = (
            manager.store.version(
                agent.agent_id, binding.tenant_id, agent.published_version, connection=conn
            ).snapshot
            if agent.published_version
            else {"name": agent.name, "description": agent.description, **agent.config.to_dict()}
        )
        if (
            previous.get("agent_spec") == frozen.get("agent_spec")
            and previous.get("node_manifest") == text
            and previous.get("app_id") == binding.app_id
            and previous.get("workspace_id") == workspace_id
        ):
            return SyncOutcome(
                binding.tenant_id,
                binding.business_entry,
                binding.app_id,
                binding.agent_name,
                "unchanged",
                agent.published_version,
                agent_id=agent.agent_id,
            )
        snapshot = {
            **{k: v for k, v in previous.items() if k != "agent_spec"},
            **frozen,
            "kind": "node-sop",
            "app_id": binding.app_id,
            "workspace_id": workspace_id,
        }
        # 既有 AgentConfig 继续服务其他入口；节点 SOP 与统一 AgentSpec 独立保存在同一不可变版本中。
        config_from_snapshot(snapshot)
        draft = (
            manager.fork_draft(admin, agent.agent_id, expected_revision=agent.revision, connection=conn)
            if agent.status == "published"
            else agent
        )
        version = manager.store.publish(
            agent.agent_id,
            binding.tenant_id,
            draft.revision,
            snapshot,
            published_by="node-sop-publisher",
            connection=conn,
        )
    return SyncOutcome(
        binding.tenant_id,
        binding.business_entry,
        binding.app_id,
        binding.agent_name,
        "synced",
        version.version_no,
        agent_id=agent.agent_id,
    )


def advance(
    context: Any, outcome: Any, binding: Any, target: NodeTarget, revision: int, *, register_source=False
) -> None:
    if type(revision) is not int or revision < 0:
        raise NodeRouteConflict("node route revision missing")
    if AgentRunConfig.load(Path(target.config_file)).environment != target.environment:
        raise NodeRouteConflict("node target environment changed")
    store = ChatRouteBindingStore(Path(context.settings.chat_route_bindings_file))
    previous = store.get(target.environment, binding.tenant_id, target.entry, target.scenario)
    if previous and previous.revision != revision:
        raise NodeRouteConflict("node route revision changed")
    from aiops_diagnostics.publication.agent_lifecycle import AgentError, AgentStore

    agent_store = (
        context.agent_manager.store if getattr(context, "agent_manager", None) else AgentStore(store.path)
    )
    new_snap: dict[str, Any] | None = None
    if outcome.agent_id and outcome.version_no:
        try:
            loaded = agent_store.version(outcome.agent_id, binding.tenant_id, outcome.version_no).snapshot
            if isinstance(loaded, dict):
                new_snap = loaded
        except AgentError:
            new_snap = None
    effective_engine = "node"
    if (
        outcome.action != "restored"
        and previous is not None
        and previous.active
        and previous.engine == "native"
        and previous.agent_id == outcome.agent_id
        and previous.app_id == binding.app_id
        and isinstance(new_snap, dict)
        and isinstance(new_snap.get("agent_spec"), dict)
    ):
        # 活动原生路由在普通发布时保留 native 引擎，不因未改稿重发或日常改稿悄悄切回 Java node。
        effective_engine = "native"
    if (
        outcome.action == "unchanged"
        and previous
        and previous.agent_id == outcome.agent_id
        and previous.agent_version_no == outcome.version_no
        and previous.app_id == binding.app_id
        and (
            previous.engine == "native"
            or (previous.engine == "node" and previous.node_config_file == target.config_file)
        )
    ):
        # **已撤回的版本不能被"再发一次"复活。**
        #
        # 撤回是客户/运营的一次显式决定，恢复也是（`change_version(version=…)`）。
        # 2026-11-01 在 41 实测过这个缺口：撤回后对**同一份内容**再点发布，冻结结果是
        # `unchanged`，而这里只在 `previous.active` 为真时才提前返回 —— 于是它走到底下的
        # `store.publish()`，把刚撤回的版本重新推成 active。页面上的"撤回"因此可以被一次
        # 无关的重复发布悄悄撤销，而操作者根本没打算恢复。
        #
        # 判据落在"这一版是否被撤回"上，而不是"内容有没有变"：内容没变只说明不必冻结新
        # 版本，不说明操作者想要它重新上线。
        if previous.active:
            return
        raise NodeRouteConflict("node route retracted")
    if (
        outcome.action != "restored"
        and previous is not None
        and not previous.active
        and previous.agent_id == outcome.agent_id
        and previous.app_id == binding.app_id
        and isinstance(new_snap, dict)
    ):
        try:
            retracted_snap = agent_store.version(
                previous.agent_id, binding.tenant_id, previous.agent_version_no
            ).snapshot
        except AgentError:
            retracted_snap = None
        if isinstance(retracted_snap, dict) and new_snap.get("node_manifest") == retracted_snap.get(
            "node_manifest"
        ):
            raise NodeRouteConflict("node route retracted")
    try:
        store.publish(
            environment=target.environment,
            tenant_id=binding.tenant_id,
            entry=target.entry,
            scenario=target.scenario,
            engine=effective_engine,
            agent_id=outcome.agent_id,
            agent_version_no=outcome.version_no,
            app_id=binding.app_id,
            node_config_file=target.config_file if effective_engine == "node" else "",
            expected_revision=revision,
            source_agent_name=binding.agent_name if register_source else "",
        )
    except RouteBindingError as exc:
        #: 透出的是 ``code``（ROUTE_BINDING_*）而不是 ``str(exc)``：信封只有 code 一个
        #: 槽位，把给人看的 message 当 code 会让客户端只能按英文短句匹配。
        raise NodeRouteConflict(exc.code) from exc


@dataclass(frozen=True)
class NodeTrial:
    manifest_text: str
    route: Any
    engine: str = "node"

    def fingerprint(self) -> str:
        return execution_manifest.from_text(self.manifest_text).identity

    def execute(self, runtime: Any, trial_id: str, scope: Any, order: str, language: str):
        from dataclasses import replace

        from aiops_diagnostics.dify import TrialResult
        from aiops_diagnostics.execution import chat_execution

        binding = chat_execution.binding_for_key(runtime.gateway_settings, self.route.key)
        if binding is None or binding.route_revision != self.route.revision:
            raise ValueError("node trial route changed")
        runtime._require_chat_order_visible(scope, order)
        run, config = chat_execution.issue_for_store(
            store=runtime.agent_run_store,
            settings=runtime.gateway_settings,
            binding=replace(binding, manifest_text=self.manifest_text),
            caller=scope,
            order_no=order,
            gateway_version="node-trial",
            language=language,
        )
        runtime.agent_run_store.bind_qa(run.run_id, trial_id)
        try:
            chat_execution.dispatch_run(store=runtime.agent_run_store, config=config, run=run)
            chat_execution.settled_run(store=runtime.agent_run_store, run_id=run.run_id)
            runtime._require_chat_order_visible(scope, order)
            released = chat_execution.final_release(
                store=runtime.agent_run_store,
                settings=runtime.gateway_settings,
                caller=scope,
                run_id=run.run_id,
            )
            answer = chat_execution.answer_from_run(released, language=language)
            return TrialResult(
                "completed",
                {
                    "summary": answer["blocks"][0]["text"],
                    "node_run_id": run.run_id,
                    "manifest_sha256": self.fingerprint(),
                },
                (),
                (),
                (),
                language,
            )
        except Exception:
            runtime.agent_run_store.fail(run.run_id, "node_trial_failed")
            raise
