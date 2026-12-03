"""Dify DSL 领域编译、AgentConfig 映射与发布版本同步（ADR-0376）。

从原 ``dify/dify_dsl_pull.py`` 与 ``dify/dify_dsl_mapping.py`` 剥离上移至 ``publication`` 包，
单向依赖 ``aiops_diagnostics.dify`` 公开门面与 ``publication``/``consumer`` 领域契约，
使 ``dify/`` 保持纯外部协议适配器边界。
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

import yaml

from aiops_diagnostics.dify import (
    DifyDslAuthRejected,
    DifyDslClient,
    DifyDslError,
    DifyDslMalformed,
    DifyDslSource,
    DifyDslUnreachable,
    DifyDslVersionUnsupported,
    declared_dataset_ids,
    declared_tools,
    dsl_kind,
    optional_dsl_opening_statement,
    optional_dsl_suggested_questions,
    parse_dsl_document,
    require_supported_dsl_version,
    required_dsl_model,
    required_dsl_prompt,
    resolve_declared_datasets,
    workflow_content,
)
from aiops_diagnostics.publication.agent_lifecycle import (
    Agent,
    AgentConfig,
    AgentManager,
    AgentNotFound,
    config_from_snapshot,
)
from aiops_diagnostics.publication.agent_manifest import DEFAULT_OUTPUT_CONTRACTS, admin_context
from aiops_diagnostics.publication.agent_spec import (
    ENTRY_CONSUMER,
    ENTRY_OPERATOR,
    MAX_CONSUMER_STEPS,
    MAX_OPERATOR_STEPS,
    AgentSpec,
    AgentSpecError,
    compile_consumer_workflow_to_spec,
    compile_operator_to_spec,
    default_consumer_tools,
)

_declared_dataset_ids = declared_dataset_ids
_declared_tools = declared_tools
_dsl_kind = dsl_kind
_optional_opening_statement = optional_dsl_opening_statement
_optional_suggested_questions = optional_dsl_suggested_questions
_require_supported_version = require_supported_dsl_version
_required_model = required_dsl_model
_required_prompt = required_dsl_prompt
_resolve_declared_datasets = resolve_declared_datasets


def _default_output_contract(agent_type: str) -> str:
    try:
        return DEFAULT_OUTPUT_CONTRACTS[agent_type]
    except KeyError as exc:
        raise DifyDslMalformed(f"agent_type {agent_type!r} has no default output contract") from exc


def _merge_workflow_snapshot(previous: dict, workflow_body: dict, *, name: str) -> dict:
    """把 workflow 内容**叠加**到既有已发布快照上，而不是用它替换。"""
    base = dict(previous) if isinstance(previous, dict) else {}
    return {**base, **workflow_body, "name": name}


def map_dsl_to_config(
    dsl_text: str,
    *,
    agent_type: str,
    output_contract: str | None = None,
    knowledge_base_ids: tuple[str, ...] | None = None,
    dataset_resolver: Callable[[tuple[str, ...]], tuple[str, ...]] | None = None,
) -> AgentConfig:
    """将导出的 Dify DSL 文本映射为本地运行 ``AgentConfig``。"""
    document = parse_dsl_document(dsl_text)
    require_supported_dsl_version(document.get("version"))
    kind = document.get("kind")
    if kind not in {None, "app"}:
        raise DifyDslMalformed(f"DSL kind must be 'app', got {kind!r}")

    model_config = document.get("model_config")
    if not isinstance(model_config, dict):
        raise DifyDslMalformed("DSL has no model_config object (only chat/completion apps carry one)")

    declared = declared_dataset_ids(model_config)
    if knowledge_base_ids is None:
        if declared and dataset_resolver is not None:
            knowledge_base_ids = dataset_resolver(declared)
        elif declared:
            raise DifyDslMalformed(
                "DSL 声明了知识库数据集（"
                + ", ".join(declared)
                + "），但那是 Dify 的 dataset id，不是我们的知识库 id —— 两者不是同一个 id 空间。"
                "请显式给出 knowledge_base_ids（`admin pull-dify --knowledge-base-id`），不要按字面搬运。"
            )
        else:
            knowledge_base_ids = ()

    # 旧 Python 工具不再执行；原生工作流/节点清单单独发布。
    tools = declared_tools(model_config)
    if any(entry.enabled for entry in tools):
        raise DifyDslMalformed("Python 内置工具已退役，请发布 Dify 工作流或 Java 节点清单")

    return AgentConfig(
        agent_type=agent_type,
        prompt=required_dsl_prompt(model_config),
        knowledge_base_ids=tuple(knowledge_base_ids),
        model=required_dsl_model(model_config),
        output_contract=output_contract or _default_output_contract(agent_type),
        opening_statement=optional_dsl_opening_statement(model_config),
        suggested_questions=optional_dsl_suggested_questions(model_config),
        allowed_tools=(),
    )


def compile_dsl_to_agent_spec(
    dsl_text: str,
    *,
    entry: str,
    consumer_settings: Mapping[str, Any] | None = None,
    knowledge_base_ids: Sequence[str] | None = None,
    allowed_tools: Sequence[str] | None = None,
    model_override: str = "",
    max_steps: int | None = None,
    dataset_resolver: Callable[[tuple[str, ...]], tuple[str, ...]] | None = None,
    operator_system_instructions: str | None = None,
) -> AgentSpec:
    """将 Dify 应用导出的 DSL 直接编译为双端统一的声明式 ``AgentSpec``（ADR-0385）。

    - ``entry == "consumer"``：支持现役 v6 Chatflow Agent 编排图（``workflow.graph.nodes``）
      及 Chat/Agent-Chat 形态 DSL；保留开场白、预设问题、模型、知识库与实时能力开关。
    - ``entry == "operator"``：支持 Dify Chat/Agent-Chat/Completion 编排 DSL，从 ``pre_prompt``
      与 ``agent_mode.tools``（或显式 ``allowed_tools``）编译管家只读工具白名单，零重复声明。
    """
    if entry not in {ENTRY_CONSUMER, ENTRY_OPERATOR}:
        raise DifyDslMalformed(f"unsupported AgentSpec entry: {entry!r}")

    document = parse_dsl_document(dsl_text)
    require_supported_dsl_version(document.get("version"))
    kind = document.get("kind")
    if kind not in {None, "app"}:
        raise DifyDslMalformed(f"DSL kind must be 'app', got {kind!r}")

    source_digest = hashlib.sha256(dsl_text.encode("utf-8")).hexdigest()

    if entry == ENTRY_CONSUMER:
        if isinstance(document.get("workflow"), dict):
            workflow = workflow_content(dsl_text)
            model_config = (
                document.get("model_config") if isinstance(document.get("model_config"), dict) else {}
            )
            opening = optional_dsl_opening_statement(model_config) if model_config else ""
            suggested = optional_dsl_suggested_questions(model_config) if model_config else ()
            effective_settings: dict[str, Any] | None = (
                dict(consumer_settings) if consumer_settings is not None else None
            )
            if knowledge_base_ids is not None:
                if effective_settings is None:
                    effective_settings = {
                        "knowledge_base_ids": list(knowledge_base_ids),
                        "live_order_status": False,
                        "live_billing_record": False,
                    }
                else:
                    effective_settings["knowledge_base_ids"] = list(knowledge_base_ids)
            try:
                return compile_consumer_workflow_to_spec(
                    workflow,
                    consumer_settings=effective_settings,
                    opening_statement=opening,
                    suggested_questions=suggested,
                    model_override=model_override,
                    allowed_tools=allowed_tools,
                    max_steps=max_steps,
                    source_digest=source_digest,
                )
            except AgentSpecError as exc:
                raise DifyDslMalformed(str(exc)) from exc

        model_config = document.get("model_config")
        if not isinstance(model_config, dict):
            raise DifyDslMalformed("consumer DSL must contain either workflow or model_config")
        declared = declared_dataset_ids(model_config)
        if knowledge_base_ids is not None:
            resolved_kbs = tuple(knowledge_base_ids)
        elif consumer_settings is not None and "knowledge_base_ids" in consumer_settings:
            resolved_kbs = tuple(str(k) for k in consumer_settings["knowledge_base_ids"])
        elif declared and dataset_resolver is not None:
            resolved_kbs = dataset_resolver(declared)
        elif declared:
            raise DifyDslMalformed("consumer DSL declares Dify datasets without knowledge_base_ids resolver")
        else:
            resolved_kbs = ()
        live_status = bool((consumer_settings or {}).get("live_order_status", False))
        live_billing = bool((consumer_settings or {}).get("live_billing_record", False))
        resolved_tools = (
            tuple(allowed_tools)
            if allowed_tools is not None
            else default_consumer_tools(live_order_status=live_status, live_billing_record=live_billing)
        )
        try:
            return AgentSpec(
                entry=ENTRY_CONSUMER,
                system_prompt=required_dsl_prompt(model_config),
                model=(model_override or required_dsl_model(model_config)).strip(),
                allowed_tools=resolved_tools,
                knowledge_base_ids=resolved_kbs,
                opening_statement=optional_dsl_opening_statement(model_config),
                suggested_questions=optional_dsl_suggested_questions(model_config),
                max_steps=max_steps if max_steps is not None else MAX_CONSUMER_STEPS,
                live_order_status=live_status,
                live_billing_record=live_billing,
                output_contract="blocks-v1",
                content_snapshot=(
                    dict(consumer_settings["content"])
                    if isinstance((consumer_settings or {}).get("content"), dict)
                    else None
                ),
                source_digest=source_digest,
            )
        except AgentSpecError as exc:
            raise DifyDslMalformed(str(exc)) from exc

    # entry == ENTRY_OPERATOR
    app_section = document.get("app")
    mode = app_section.get("mode") if isinstance(app_section, dict) else None
    if mode not in {None, "chat", "agent-chat", "completion"}:
        raise DifyDslMalformed("operator DSL requires a chat/agent-chat/completion app")
    model_config = document.get("model_config")
    if not isinstance(model_config, dict):
        raise DifyDslMalformed("operator DSL has no model_config object")
    if declared_dataset_ids(model_config):
        raise DifyDslMalformed("operator DSL does not support Dify dataset bindings")

    prompt = required_dsl_prompt(model_config)
    model = (model_override or required_dsl_model(model_config)).strip()
    if allowed_tools is None:
        from aiops_diagnostics.operator import operator_tools

        valid_operator_tools = frozenset(operator_tools.names())
        enabled_tools: list[str] = []
        for entry_tool in declared_tools(model_config):
            if not entry_tool.enabled:
                continue
            if entry_tool.tool_name not in valid_operator_tools:
                raise DifyDslMalformed(
                    f"operator DSL declares an unimplemented tool: {entry_tool.tool_name!r}"
                )
            if entry_tool.tool_name not in enabled_tools:
                enabled_tools.append(entry_tool.tool_name)
        resolved_operator_tools: Sequence[str] = enabled_tools
    else:
        resolved_operator_tools = allowed_tools

    if operator_system_instructions is None:
        from aiops_diagnostics.operator.operator_agent import INSTRUCTIONS

        system_instructions = INSTRUCTIONS
    else:
        system_instructions = operator_system_instructions

    completion_params = (
        (model_config.get("model") or {}).get("completion_params")
        if isinstance(model_config.get("model"), dict)
        else None
    )
    model_options = completion_params if isinstance(completion_params, dict) else {}
    agent_mode = model_config.get("agent_mode") if isinstance(model_config.get("agent_mode"), dict) else {}
    dsl_max_iter = agent_mode.get("max_iteration")
    resolved_max_steps = max_steps
    if resolved_max_steps is None:
        if type(dsl_max_iter) is int and 1 <= dsl_max_iter <= MAX_OPERATOR_STEPS:
            resolved_max_steps = dsl_max_iter
        else:
            resolved_max_steps = MAX_OPERATOR_STEPS
    try:
        return compile_operator_to_spec(
            prompt,
            resolved_operator_tools,
            model=model,
            system_instructions=system_instructions,
            model_options=model_options,
            opening_statement=optional_dsl_opening_statement(model_config),
            suggested_questions=optional_dsl_suggested_questions(model_config),
            max_steps=resolved_max_steps,
            source_digest=source_digest,
        )
    except AgentSpecError as exc:
        raise DifyDslMalformed(str(exc)) from exc


def resolve_pulled_config(
    manager: AgentManager,
    context: Any,
    source: DifyDslSource,
    *,
    name: str,
    agent_type: str,
    output_contract: str | None = None,
    knowledge_base_ids: tuple[str, ...] | None = None,
    knowledge_registry: Mapping[str, Any] | None = None,
    tenant_id: str = "",
) -> AgentConfig:
    """只读拉取并映射出一次 pull 将落地的 ``AgentConfig``。"""
    client = DifyDslClient(source)
    declared: list[tuple[str, ...]] = []

    def resolver(ids: tuple[str, ...]) -> tuple[str, ...]:
        declared.append(ids)
        return resolve_declared_datasets(ids, knowledge_registry or {}, client, tenant_id=tenant_id)

    exported = client.export_dsl()
    existing = _find_by_name(manager, context, name)

    config = map_dsl_to_config(
        exported,
        agent_type=agent_type,
        output_contract=output_contract,
        knowledge_base_ids=knowledge_base_ids,
        dataset_resolver=resolver if knowledge_registry else None,
    )
    if knowledge_base_ids is None and not declared and existing is not None:
        config = replace(config, knowledge_base_ids=existing.config.knowledge_base_ids)
    if existing is not None:
        config = replace(config, model=existing.config.model)
    return config


def pull_agent_draft(
    manager: AgentManager,
    context: Any,
    source: DifyDslSource,
    *,
    name: str,
    description: str,
    agent_type: str,
    output_contract: str | None = None,
    knowledge_base_ids: tuple[str, ...] | None = None,
    knowledge_registry: Mapping[str, Any] | None = None,
) -> Agent:
    """拉取 ``source`` 并收敛为智能体草稿，绝不直接发布。"""
    config = resolve_pulled_config(
        manager,
        context,
        source,
        name=name,
        agent_type=agent_type,
        output_contract=output_contract,
        knowledge_base_ids=knowledge_base_ids,
        knowledge_registry=knowledge_registry,
        tenant_id=str(getattr(context, "effective_tenant_id", "") or ""),
    )
    return converge_agent_draft(manager, context, config, name=name, description=description)


def converge_agent_draft(
    manager: AgentManager,
    context: Any,
    config: AgentConfig,
    *,
    name: str,
    description: str,
) -> Agent:
    """将指定名称的租户智能体收敛为目标 ``config`` 的草稿。"""
    existing = _find_by_name(manager, context, name)
    if existing is None:
        return manager.create(context, name=name, description=description, config=config)

    draft = (
        existing
        if existing.status == "draft"
        else manager.fork_draft(context, existing.agent_id, expected_revision=existing.revision)
    )
    if draft.config == config and draft.description == description:
        return draft
    return manager.update(
        context,
        draft.agent_id,
        expected_revision=draft.revision,
        name=name,
        description=description,
        config=config,
    )


def _find_by_name(manager: AgentManager, context: Any, name: str) -> Agent | None:
    return next((agent for agent in manager.list(context) if agent.name == name), None)


@dataclass(frozen=True, slots=True)
class SyncOutcome:
    """单条注册绑定的同步结果。"""

    tenant_id: str
    business_entry: str
    app_id: str
    agent_name: str
    action: str
    version_no: int | None = None
    note: str = ""
    workflow_id: str = ""
    agent_id: str = ""
    route_scenario: str = ""


def sync_workflow_from_dify(
    manager: AgentManager,
    context: Any,
    binding: Any,
    source: DifyDslSource,
    *,
    consumer_settings: dict | None = None,
    consumer_callback_base: str = "",
    consumer_libraries=None,
    bootstrap: Callable[[dict], dict] | None = None,
    expected_workflow: dict | None = None,
    bootstrap_agent_id: str | None = None,
) -> SyncOutcome:
    """将 Dify Workflow/Chatflow 应用的当前草稿冻结为新的已发布版本。"""
    client = DifyDslClient(source)
    existing = _find_by_name(manager, context, binding.agent_name)
    dsl_text = client.export_dsl()
    if expected_workflow is not None and workflow_content(dsl_text) != expected_workflow:
        raise DifyDslMalformed("workflow changed after confirmation")
    previous = (
        manager.store.version(existing.agent_id, existing.tenant_id, existing.published_version).snapshot
        if existing is not None and existing.status == "published" and existing.published_version is not None
        else {}
    )
    candidate = workflow_content(dsl_text)
    if consumer_settings is not None:
        from aiops_diagnostics.consumer.agent_contract import publication_settings

        consumer_settings = publication_settings(
            candidate,
            consumer_settings,
            consumer_callback_base,
            owned_libraries=consumer_libraries,
        )
    if not previous:
        if bootstrap is None:
            return SyncOutcome(
                binding.tenant_id,
                binding.business_entry,
                binding.app_id,
                binding.agent_name,
                "refused",
                note="agent has no published configuration",
            )
        config = AgentConfig(**bootstrap(yaml.safe_load(dsl_text)))
        if consumer_settings is not None:
            config = replace(config, knowledge_base_ids=tuple(consumer_settings["knowledge_base_ids"]))
        manager._validate_config(config, enforce_model=True)
        if existing is None:
            existing = manager.create(
                admin_context(binding.tenant_id), name=binding.agent_name, description="", config=config
            )
        elif existing.status != "draft" or existing.revision != 1 or existing.agent_id != bootstrap_agent_id:
            return SyncOutcome(
                binding.tenant_id,
                binding.business_entry,
                binding.app_id,
                binding.agent_name,
                "refused",
                note="existing draft is not the one this operation created",
            )
        previous = {"name": existing.name, "description": existing.description, **config.to_dict()}
    previous_workflow = previous.get("workflow_id")
    same_app = (
        previous.get("app_id") == binding.app_id and previous.get("workspace_id") == source.workspace_id
    )
    needs_native_spec_backfill = False
    if consumer_settings is not None and not isinstance(previous.get("agent_spec"), dict):
        try:
            model_hint = str(previous.get("model") or "")
            if not model_hint and bootstrap is not None:
                model_hint = str(bootstrap({"workflow": candidate}).get("model") or "")
            compile_consumer_workflow_to_spec(
                candidate,
                consumer_settings=consumer_settings,
                model_override=model_hint,
                source_digest=hashlib.sha256(dsl_text.encode("utf-8")).hexdigest(),
            )
            needs_native_spec_backfill = True
        except AgentSpecError:
            needs_native_spec_backfill = False
    if (
        same_app
        and not needs_native_spec_backfill
        and previous.get("consumer_service") == consumer_settings
        and previous.get("workflow") == candidate
        and previous_workflow
        and workflow_content(client.export_dsl(workflow_id=previous_workflow)) == candidate
    ):
        return SyncOutcome(
            binding.tenant_id,
            binding.business_entry,
            binding.app_id,
            binding.agent_name,
            "unchanged",
            existing.published_version,
            workflow_id=previous_workflow,
            agent_id=existing.agent_id,
            route_scenario="consumer_service" if consumer_settings is not None else "",
        )
    if not client.publish_workflow(binding.app_id):
        raise DifyDslMalformed("Dify did not confirm the workflow publish")
    workflow_id = client.published_workflow_id(binding.app_id)
    frozen = workflow_content(client.export_dsl(workflow_id=workflow_id))
    if frozen != candidate:
        raise DifyDslMalformed("workflow changed during publish")
    snapshot_body = {
        "kind": "dify-workflow",
        "app_id": binding.app_id,
        "workspace_id": source.workspace_id,
        "workflow_id": workflow_id,
        "workflow": frozen,
    }
    if consumer_settings is not None:
        snapshot_body["consumer_service"] = consumer_settings
        snapshot_body["knowledge_base_ids"] = list(consumer_settings["knowledge_base_ids"])
        if bootstrap is not None:
            current = bootstrap({"workflow": frozen})
            snapshot_body.update(prompt=current["prompt"], model=current["model"])
        try:
            compiled_spec = compile_consumer_workflow_to_spec(
                frozen,
                consumer_settings=consumer_settings,
                model_override=str(snapshot_body.get("model") or ""),
                source_digest=hashlib.sha256(dsl_text.encode("utf-8")).hexdigest(),
            )
            snapshot_body["agent_spec"] = compiled_spec.to_dict()
        except AgentSpecError:
            pass
    return commit_workflow_snapshot(
        manager,
        context,
        binding,
        existing,
        previous,
        snapshot_body,
        workflow_id,
        consumer_settings is not None,
    )


def commit_workflow_snapshot(
    manager, context, binding, existing, previous, snapshot_body, workflow_id, consumer, *, connection=None
):
    """冻结图的共同持久化步骤；来源验证留在原发布器/受管工件消费方。"""
    agent = (
        manager.fork_draft(
            context, existing.agent_id, expected_revision=existing.revision, connection=connection
        )
        if existing.status == "published"
        else existing
    )
    version = manager.store.publish(
        agent.agent_id,
        binding.tenant_id,
        agent.revision,
        _merge_workflow_snapshot(previous, snapshot_body, name=binding.agent_name),
        published_by="dify-console",
        connection=connection,
    )
    return SyncOutcome(
        binding.tenant_id,
        binding.business_entry,
        binding.app_id,
        binding.agent_name,
        "synced",
        version.version_no,
        workflow_id=workflow_id,
        agent_id=agent.agent_id,
        route_scenario="consumer_service" if consumer else "",
    )


def sync_binding_from_dify(
    manager: AgentManager,
    context: Any,
    binding: Any,
    source: DifyDslSource,
    *,
    dry_run: bool = False,
    knowledge_registry: Mapping[str, Any] | None = None,
) -> SyncOutcome:
    """将单条注册绑定对应的智能体与 Dify 当前配置对齐并冻结新版本。"""
    existing = _find_by_name(manager, context, binding.agent_name)
    if existing is None:
        return SyncOutcome(
            binding.tenant_id,
            binding.business_entry,
            binding.app_id,
            binding.agent_name,
            "refused",
            None,
            f"库里没有这个 agent（{binding.agent_name}）—— 先按清单创建它",
        )
    if existing.status != "published" or existing.published_version is None:
        return SyncOutcome(
            binding.tenant_id,
            binding.business_entry,
            binding.app_id,
            binding.agent_name,
            "refused",
            existing.published_version,
            f"agent 状态是 {existing.status}，没有可对比的已发布版本；先让它成为一个已发布版本",
        )

    workflow_id = ""
    workflow_identity_error = ""
    try:
        workflow_id = DifyDslClient(source).published_workflow_id(binding.app_id)
    except (DifyDslUnreachable, DifyDslAuthRejected, DifyDslMalformed) as exc:
        workflow_identity_error = f"读不到已发布 workflow 身份：{type(exc).__name__}"

    live = existing.config
    config = resolve_pulled_config(
        manager,
        context,
        source,
        name=binding.agent_name,
        agent_type=live.agent_type,
        output_contract=live.output_contract,
        knowledge_base_ids=None,
        knowledge_registry=knowledge_registry,
        tenant_id=binding.tenant_id,
    )

    try:
        published = manager.version(context, existing.agent_id, existing.published_version)
    except AgentNotFound:  # pragma: no cover - published_version pointed at a missing row
        return SyncOutcome(
            binding.tenant_id,
            binding.business_entry,
            binding.app_id,
            binding.agent_name,
            "refused",
            existing.published_version,
            "已发布版本的快照读不到",
        )
    snapshot = published.snapshot
    if config == config_from_snapshot(snapshot):
        return SyncOutcome(
            binding.tenant_id,
            binding.business_entry,
            binding.app_id,
            binding.agent_name,
            "unchanged",
            existing.published_version,
            workflow_identity_error,
            workflow_id=workflow_id,
        )

    if dry_run:
        return SyncOutcome(
            binding.tenant_id,
            binding.business_entry,
            binding.app_id,
            binding.agent_name,
            "synced",
            existing.published_version,
            "dry-run：Dify 与已发布版本不同，会冻结一个新版本",
            workflow_id=workflow_id,
        )

    agent = converge_agent_draft(
        manager, context, config, name=binding.agent_name, description=existing.description
    )
    if agent.status != "draft":
        agent = manager.get(context, agent.agent_id)
    version = manager.publish(context, agent.agent_id, expected_revision=agent.revision)
    return SyncOutcome(
        binding.tenant_id,
        binding.business_entry,
        binding.app_id,
        binding.agent_name,
        "synced",
        version.version_no,
        workflow_identity_error,
        workflow_id=workflow_id,
    )


__all__ = [
    "DifyDslAuthRejected",
    "DifyDslClient",
    "DifyDslError",
    "DifyDslMalformed",
    "DifyDslSource",
    "DifyDslUnreachable",
    "DifyDslVersionUnsupported",
    "SyncOutcome",
    "commit_workflow_snapshot",
    "compile_dsl_to_agent_spec",
    "converge_agent_draft",
    "map_dsl_to_config",
    "pull_agent_draft",
    "resolve_pulled_config",
    "sync_binding_from_dify",
    "sync_workflow_from_dify",
    "workflow_content",
]
