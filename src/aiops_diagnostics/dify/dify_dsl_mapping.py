"""Dify DSL 文档纯协议解析与结构提取层（ADR-0376）。

仅保留不依赖平台领域模型（``AgentConfig`` / ``AgentManager``）的纯 YAML/DSL 解析、
版本校验、数据集声明提取与工作流图规范化；领域编译与版本收敛已上移至
``aiops_diagnostics.publication.dify_dsl_sync``。

``yaml`` 延迟在解析函数内导入，保证 ``aiops_diagnostics.dify`` 门面在仅打包标准库的
边缘侧边车容器（``aiops-dify-edge``）中可零外部依赖导入。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from aiops_diagnostics.dify.dify_dsl_client import (
    DifyDslClient,
    DifyDslMalformed,
    DifyDslVersionUnsupported,
)
from aiops_diagnostics.dify.dify_tools_catalog import DeclaredTool

#: version bump fails loudly here and the mapping gets read again.
SUPPORTED_DSL_MAJOR = 0
SUPPORTED_DSL_MINOR = 7
_DSL_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def parse_dsl_document(dsl_text: str) -> dict[str, Any]:
    """将导出的 Dify DSL YAML 文本解析为顶层字典，格式错误一律抛出 ``DifyDslMalformed``。"""
    import yaml

    try:
        document = yaml.safe_load(dsl_text)
    except yaml.YAMLError as exc:
        raise DifyDslMalformed(f"DSL is not valid YAML: {exc.__class__.__name__}") from exc
    if not isinstance(document, dict):
        raise DifyDslMalformed("DSL root must be an object")
    return document


def _resolve_declared_datasets(
    dataset_ids: tuple[str, ...],
    registry: Mapping[str, Any],
    client: DifyDslClient,
    *,
    tenant_id: str = "",
) -> tuple[str, ...]:
    """Translate Dify dataset ids into **our** knowledge-base ids, or refuse.

    Two hops, and every failure is a refusal rather than a fallback:

    * dataset id → the operator's handle (``external_knowledge_id``), read from
      the console. A **native** Dify dataset has no handle, so it is a refusal:
      there is nothing of ours behind it.
    * handle → our knowledge-base ids, through the same registry the inbound
      retrieval route uses. An unregistered handle is a refusal: we never guess
      which tenant a dataset belongs to.
    """
    resolved: list[str] = []
    for dataset_id in dataset_ids:
        handle = client.dataset_knowledge_id(dataset_id)
        binding = registry.get(handle)
        if binding is None:
            raise DifyDslMalformed(
                f"Dify dataset {dataset_id} 的外接知识库句柄是 {handle!r}，但 "
                "AIOPS_GATEWAY_DIFY_KNOWLEDGE_BINDINGS 里没有它 —— 我们不知道它对应哪个"
                "租户、哪些知识库。请先在 41 上登记这个句柄，或在 Dify 里改挂已登记的那一个。"
            )
        if tenant_id and str(getattr(binding, "tenant_id", "")) != tenant_id:
            raise DifyDslMalformed(
                f"Dify dataset {dataset_id} 的句柄 {handle!r} 登记在另一个租户名下"
                f"（{getattr(binding, 'tenant_id', '')}），而这个 agent 属于 {tenant_id} —— "
                "拒绝把别的租户的知识库挂上来。"
            )
        for knowledge_base_id in binding.knowledge_base_ids:
            if knowledge_base_id not in resolved:
                resolved.append(knowledge_base_id)
    return tuple(resolved)


def _require_supported_version(value: Any) -> None:
    if not isinstance(value, str):
        raise DifyDslMalformed(f"DSL has no version string, got {value!r}")
    match = _DSL_VERSION.match(value.strip())
    if not match:
        raise DifyDslMalformed(f"DSL version is not a semantic version: {value!r}")
    major, minor = int(match.group(1)), int(match.group(2))
    if (major, minor) != (SUPPORTED_DSL_MAJOR, SUPPORTED_DSL_MINOR):
        raise DifyDslVersionUnsupported(
            f"DSL version {value!r} is outside the supported "
            f"{SUPPORTED_DSL_MAJOR}.{SUPPORTED_DSL_MINOR}.x shape; "
            "re-read the mapping before pulling from this Dify version"
        )


def _required_prompt(model_config: dict[str, Any]) -> str:
    prompt = model_config.get("pre_prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise DifyDslMalformed("DSL model_config.pre_prompt is empty; the prompt is the reason to pull")
    return prompt


def _required_model(model_config: dict[str, Any]) -> str:
    model = model_config.get("model")
    if not isinstance(model, dict):
        raise DifyDslMalformed(f"DSL model_config.model must be an object, got {type(model).__name__}")
    name = model.get("name")
    if not isinstance(name, str) or not name.strip():
        raise DifyDslMalformed("DSL model_config.model.name is empty")
    return name


def _declared_dataset_ids(model_config: dict[str, Any]) -> tuple[str, ...]:
    """Read the enabled **Dify** dataset ids out of ``dataset_configs``."""
    dataset_configs = model_config.get("dataset_configs")
    if dataset_configs is None:
        return ()
    if not isinstance(dataset_configs, dict):
        raise DifyDslMalformed("DSL model_config.dataset_configs must be an object")
    datasets = dataset_configs.get("datasets")
    if datasets is None:
        return ()
    if not isinstance(datasets, dict):
        raise DifyDslMalformed("DSL model_config.dataset_configs.datasets must be an object")
    entries = datasets.get("datasets")
    if entries is None:
        return ()
    if not isinstance(entries, list):
        raise DifyDslMalformed("DSL dataset_configs.datasets.datasets must be a list")

    ids: list[str] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise DifyDslMalformed(f"dataset entry {index} must be an object, got {type(entry).__name__}")
        if not entry.get("enabled", False):
            continue
        dataset_id = entry.get("id")
        if not isinstance(dataset_id, str) or not dataset_id.strip():
            raise DifyDslMalformed(f"enabled dataset entry {index} has no id")
        ids.append(dataset_id)
    return tuple(ids)


def _optional_suggested_questions(model_config: dict[str, Any]) -> tuple[str, ...]:
    """Dify 的 ``suggested_questions``，缺失/None 时是空元组（= 不覆盖）。"""
    value = model_config.get("suggested_questions")
    if value is None:
        return ()
    if not isinstance(value, list):
        raise DifyDslMalformed(
            f"DSL model_config.suggested_questions must be a list, got {type(value).__name__}"
        )
    out: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str):
            raise DifyDslMalformed(
                f"DSL model_config.suggested_questions[{index}] must be a string, got {type(item).__name__}"
            )
        if item.strip():
            out.append(item.strip())
    return tuple(out)


def _optional_opening_statement(model_config: dict[str, Any]) -> str:
    """Dify 的 ``opening_statement``，缺失/空交付时是空串（= 不覆盖）。"""
    value = model_config.get("opening_statement")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise DifyDslMalformed(
            f"DSL model_config.opening_statement must be a string, got {type(value).__name__}"
        )
    return value.strip()


def _declared_tools(model_config: dict[str, Any]) -> tuple[DeclaredTool, ...]:
    """The declared ``agent_mode.tools`` as :class:`DeclaredTool`, or refuse."""
    agent_mode = model_config.get("agent_mode")
    if agent_mode is None:
        return ()
    if not isinstance(agent_mode, dict):
        raise DifyDslMalformed("DSL model_config.agent_mode must be an object")
    tools = agent_mode.get("tools")
    if tools is None:
        return ()
    if not isinstance(tools, list):
        raise DifyDslMalformed("DSL model_config.agent_mode.tools must be a list")

    entries: list[DeclaredTool] = []
    for index, entry in enumerate(tools):
        if not isinstance(entry, dict):
            raise DifyDslMalformed(f"tool entry {index} must be an object, got {type(entry).__name__}")
        tool_name = entry.get("tool_name")
        if not isinstance(tool_name, str) or not tool_name.strip():
            raise DifyDslMalformed(f"tool entry {index} has no tool_name")
        provider_id = entry.get("provider_id")
        entries.append(
            DeclaredTool(
                provider_type=str(entry.get("provider_type") or ""),
                provider_id=provider_id.strip() if isinstance(provider_id, str) else "",
                tool_name=tool_name.strip(),
                enabled=entry.get("enabled", True) is not False,
            )
        )
    return tuple(entries)


def _dsl_kind(dsl_text: str) -> str:
    """这份 DSL 是哪种应用：``workflow`` / ``chat`` / ``completion``。"""
    import yaml

    try:
        document = yaml.safe_load(dsl_text)
    except Exception as exc:  # noqa: BLE001 - YAML 解析失败就是坏 DSL
        raise DifyDslMalformed(f"DSL is not valid YAML: {type(exc).__name__}") from exc
    if not isinstance(document, dict):
        raise DifyDslMalformed("DSL root must be an object")
    app = document.get("app")
    mode = app.get("mode") if isinstance(app, dict) else None
    if isinstance(mode, str) and mode.strip():
        return mode.strip()
    return "workflow" if isinstance(document.get("workflow"), dict) else "chat"


def workflow_content(dsl_text: str) -> dict[str, Any]:
    """保留工作流行为及变量，剔除画布布局与选择状态。"""
    import yaml

    document = yaml.safe_load(dsl_text)
    workflow = document.get("workflow") if isinstance(document, dict) else None
    if not isinstance(workflow, dict) or not isinstance(workflow.get("graph"), dict):
        raise DifyDslMalformed("workflow DSL has no graph")
    graph = workflow["graph"]
    return {
        **{k: v for k, v in workflow.items() if k != "graph"},
        "graph": {
            "nodes": [
                {
                    "id": node.get("id"),
                    "data": {k: v for k, v in node.get("data", {}).items() if k != "selected"},
                }
                for node in graph.get("nodes", [])
            ],
            "edges": [
                {
                    k: v
                    for k, v in edge.items()
                    if k in {"source", "target", "sourceHandle", "targetHandle", "data"}
                }
                for edge in graph.get("edges", [])
            ],
        },
    }


#: 公开别名，供 ``aiops_diagnostics.dify`` 门面与 ``publication.dify_dsl_sync`` 使用。
declared_dataset_ids = _declared_dataset_ids
declared_tools = _declared_tools
dsl_kind = _dsl_kind
optional_dsl_opening_statement = _optional_opening_statement
optional_dsl_suggested_questions = _optional_suggested_questions
require_supported_dsl_version = _require_supported_version
required_dsl_model = _required_model
required_dsl_prompt = _required_prompt
resolve_declared_datasets = _resolve_declared_datasets
