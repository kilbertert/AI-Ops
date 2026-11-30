"""双端统一受控只读工具目录与 OpenAI Function Calling Schema 生成器（ADR-0385）。

严格遵守「唯一声明」原则：
- C 端工具按冻结 AgentSpec 的授权列表解析，声明顺序与 CONSUMER_TOOL_NAMES 对齐；
- 管家端 13 项只读工具直接从 ``operator/operator_tools.py``（``operator_tools.json``）动态构建，
  零重复声明；
- 按 ``entry`` 与 ``applies_to`` 严格隔离双端边界：C 端绝不可触达任何管家工具，
  管家工具继续复用既有确定性核算（``order_billing.verify`` / ``order_settlement.verify`` /
  ``order_analysis``）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from aiops_diagnostics.operator import operator_tools
from aiops_diagnostics.publication.agent_spec import (
    CONSUMER_TOOL_NAMES,
    ENTRY_CONSUMER,
    ENTRY_OPERATOR,
    AgentSpec,
)


class ToolCatalogError(ValueError):
    """请求了未声明或跨端越界的工具。"""


@dataclass(frozen=True, slots=True)
class ScopedToolDefinition:
    """单条受控只读工具的统一声明，用于生成 OpenAI / Responses Function Calling 定义。"""

    name: str
    entry: str
    description: str
    parameters_schema: dict[str, Any]
    applies_to: tuple[str, ...]
    source: str
    requires_order: bool = False

    def to_openai_tool(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": dict(self.parameters_schema),
            },
        }


#: C 端 6 项受控只读工具定义。
CONSUMER_TOOL_DEFINITIONS: tuple[ScopedToolDefinition, ...] = (
    ScopedToolDefinition(
        name="knowledge",
        entry=ENTRY_CONSUMER,
        description=(
            "Search authorized customer knowledge bases for charging instructions, troubleshooting "
            "guides, and usage policies. Provide a concise query describing the user's question."
        ),
        parameters_schema={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 2000,
                    "description": "Search query for the authorized customer knowledge base.",
                }
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        applies_to=("consumer", "conversation"),
        source="consumer.knowledge",
        requires_order=False,
    ),
    ScopedToolDefinition(
        name="orders",
        entry=ENTRY_CONSUMER,
        description=(
            "List up to 5 of the current caller's own recent charging orders ordered newest_first. "
            "Use latest_order_no when the user refers to their latest order."
        ),
        parameters_schema={
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
        applies_to=("consumer", "conversation"),
        source="cpms.own_orders",
        requires_order=False,
    ),
    ScopedToolDefinition(
        name="status",
        entry=ENTRY_CONSUMER,
        description=(
            "Read the live charging status snapshot for one of the caller's own charging orders. "
            "Requires a confirmed order_no."
        ),
        parameters_schema={
            "type": "object",
            "properties": {
                "order_no": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                    "description": "Caller's own charging order number.",
                }
            },
            "required": ["order_no"],
            "additionalProperties": False,
        },
        applies_to=("consumer", "order"),
        source="cpms.chargingInfo",
        requires_order=True,
    ),
    ScopedToolDefinition(
        name="billing",
        entry=ENTRY_CONSUMER,
        description=(
            "Read the live billing record and fee composition for one of the caller's own charging "
            "orders. Read-only; never proves bank settlement."
        ),
        parameters_schema={
            "type": "object",
            "properties": {
                "order_no": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                    "description": "Caller's own charging order number.",
                }
            },
            "required": ["order_no"],
            "additionalProperties": False,
        },
        applies_to=("consumer", "order"),
        source="cpms.billing",
        requires_order=True,
    ),
    ScopedToolDefinition(
        name="support",
        entry=ENTRY_CONSUMER,
        description=(
            "Return the official reviewed human customer support contact routes. "
            "Includes nearby site support contacts when the caller has granted location access. "
            "Provides guidance only and does not claim live handoff."
        ),
        parameters_schema={
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
        applies_to=("consumer", "conversation"),
        source="consumer.support",
        requires_order=False,
    ),
    ScopedToolDefinition(
        name="nearby_sites",
        entry=ENTRY_CONSUMER,
        description="Find charging sites near the caller’s authorized location.",
        parameters_schema={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 10},
                "radius_km": {"type": "number", "exclusiveMinimum": 0, "maximum": 200},
                "name": {"type": "string", "maxLength": 80},
                "address": {"type": "string", "maxLength": 80},
            },
            "required": [],
            "additionalProperties": False,
        },
        applies_to=("consumer", "conversation"),
        source="mysql.ch_site",
        requires_order=False,
    ),
)

assert tuple(item.name for item in CONSUMER_TOOL_DEFINITIONS) == CONSUMER_TOOL_NAMES


def operator_tool_definitions() -> tuple[ScopedToolDefinition, ...]:
    """从 ``operator/operator_tools.json`` 动态构建全部管家端受控只读工具定义（零重复声明）。"""
    definitions: list[ScopedToolDefinition] = []
    for item in operator_tools.tools():
        schema = json.loads(item.input_schema())
        definitions.append(
            ScopedToolDefinition(
                name=item.name,
                entry=ENTRY_OPERATOR,
                description=item.description,
                parameters_schema=schema,
                applies_to=item.applies_to,
                source=item.source,
                requires_order="order_no" in item.inputs,
            )
        )
    return tuple(definitions)


def catalog_for_entry(entry: str) -> dict[str, ScopedToolDefinition]:
    """按入口返回严格隔离的工具目录映射（C 端与管家端互斥）。"""
    if entry == ENTRY_CONSUMER:
        return {item.name: item for item in CONSUMER_TOOL_DEFINITIONS}
    if entry == ENTRY_OPERATOR:
        return {item.name: item for item in operator_tool_definitions()}
    raise ToolCatalogError(f"unsupported tool catalog entry: {entry!r}")


def resolve_tools_for_spec(
    spec: AgentSpec,
    *,
    context_filter: str | None = None,
    enforce_live_flags: bool = True,
) -> tuple[ScopedToolDefinition, ...]:
    """按 ``AgentSpec`` 解析本轮允许暴露给模型的工具列表，强制执行双端边界与能力开关。"""
    catalog = catalog_for_entry(spec.entry)
    resolved: list[ScopedToolDefinition] = []
    for name in spec.allowed_tools:
        definition = catalog.get(name)
        if definition is None:
            raise ToolCatalogError(f"tool {name!r} is not allowed in entry {spec.entry!r}")
        if spec.entry == ENTRY_CONSUMER and enforce_live_flags:
            if name == "status" and not spec.live_order_status:
                continue
            if name == "billing" and not spec.live_billing_record:
                continue
            if name == "orders" and not (spec.live_order_status or spec.live_billing_record):
                continue
        if context_filter is not None and context_filter not in definition.applies_to:
            continue
        resolved.append(definition)
    return tuple(resolved)


def openai_tools_for_spec(
    spec: AgentSpec,
    *,
    context_filter: str | None = None,
    enforce_live_flags: bool = True,
) -> list[dict[str, Any]]:
    """生成可直接传给 ``model_request.chat_tool_step(..., tools=...)`` 的 OpenAI 工具清单。"""
    return [
        item.to_openai_tool()
        for item in resolve_tools_for_spec(
            spec,
            context_filter=context_filter,
            enforce_live_flags=enforce_live_flags,
        )
    ]


__all__ = [
    "CONSUMER_TOOL_DEFINITIONS",
    "ScopedToolDefinition",
    "ToolCatalogError",
    "catalog_for_entry",
    "openai_tools_for_spec",
    "operator_tool_definitions",
    "resolve_tools_for_spec",
]
