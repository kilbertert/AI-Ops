"""双端统一声明式智能体契约 ``AgentSpec``（ADR-0385）。

在保留 Dify 受控管理面与 SQLite Schema v4 零改动的前提下，为 C 端客服（``consumer``）
与管家端排查（``operator``）提供单一、冻结、可校验、可算确定性 SHA-256 指纹的声明式规格：

- 持久化载体：既有 ``agent_versions.snapshot_json["agent_spec"]``（零 DDL 改动）；
- 工具白名单唯一真源：
  - C 端严格限定在 5 项受控只读资源（``knowledge`` / ``orders`` / ``status`` / ``billing`` / ``support``）；
  - 管家端直接复用 ``operator/operator_tools.py``（``operator_tools.json``）唯一声明，零重复声明；
  - 按 ``entry`` 强制隔离双端工具边界，C 端绝不可声明或触达任何管家工具。
- 严格有界预算：C 端 ``1 <= max_steps <= 8``，管家端 ``1 <= max_steps <= 12``。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from aiops_diagnostics.operator import operator_tools

AGENT_SPEC_SCHEMA = "aiops-agent-spec/1"

ENTRY_CONSUMER = "consumer"
ENTRY_OPERATOR = "operator"
ENTRIES: tuple[str, ...] = (ENTRY_CONSUMER, ENTRY_OPERATOR)

#: C 端 5 项受控只读工具，与 ``consumer/consumer_agent.py:RESOURCES`` 对齐。
CONSUMER_TOOL_NAMES: tuple[str, ...] = ("knowledge", "orders", "status", "billing", "support")

MAX_CONSUMER_STEPS = 8
MAX_OPERATOR_STEPS = 12
MAX_SYSTEM_PROMPT_CHARS = 24_000
MAX_OPENING_STATEMENT_CHARS = 2_000
MAX_SUGGESTED_QUESTIONS = 10
MAX_SUGGESTED_QUESTION_CHARS = 200
MAX_MODEL_NAME_CHARS = 128

ALLOWED_MODEL_OPTION_KEYS: frozenset[str] = frozenset(
    {
        "temperature",
        "max_tokens",
        "top_p",
        "frequency_penalty",
        "presence_penalty",
        "seed",
        "stop_sequences",
        "reasoning_effort",
        "provider",
    }
)


class AgentSpecError(ValueError):
    """``AgentSpec`` 声明、编译或反序列化校验失败。"""


def _is_valid_kb_id(value: object) -> bool:
    if not isinstance(value, str) or not (1 <= len(value) <= 128):
        return False
    return all(ch.isascii() and (ch.isalnum() or ch in "_.:-") for ch in value)


def _allowed_universe(entry: str) -> frozenset[str]:
    if entry == ENTRY_CONSUMER:
        return frozenset(CONSUMER_TOOL_NAMES)
    if entry == ENTRY_OPERATOR:
        return frozenset(operator_tools.names())
    raise AgentSpecError(f"unsupported AgentSpec entry: {entry!r}")


def _validate_model_options(options: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(options, Mapping):
        raise AgentSpecError("agent_spec.model_options must be an object")
    unknown = sorted(set(options) - ALLOWED_MODEL_OPTION_KEYS)
    if unknown:
        raise AgentSpecError(f"unsupported model_options keys: {', '.join(unknown)}")
    clean: dict[str, Any] = {}
    for key, value in options.items():
        if value is None:
            continue
        if key == "stop_sequences":
            if not isinstance(value, (list, tuple)) or any(not isinstance(item, str) for item in value):
                raise AgentSpecError("model_options.stop_sequences must be a string list")
            clean[key] = list(value)
        elif key in {"reasoning_effort", "provider"}:
            if not isinstance(value, str) or not value.strip() or len(value) > 64:
                raise AgentSpecError(f"model_options.{key} must be a short string")
            clean[key] = value.strip()
        elif key in {"max_tokens", "seed"}:
            if type(value) is not int or value < 0:
                raise AgentSpecError(f"model_options.{key} must be a non-negative integer")
            clean[key] = value
        else:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise AgentSpecError(f"model_options.{key} must be a number")
            clean[key] = value
    return clean


def default_consumer_tools(*, live_order_status: bool, live_billing_record: bool) -> tuple[str, ...]:
    """按 C 端已启用实时能力推导默认受控只读工具集（保持规范顺序）。"""
    enabled = {"knowledge", "support"}
    if live_order_status or live_billing_record:
        enabled.add("orders")
    if live_order_status:
        enabled.add("status")
    if live_billing_record:
        enabled.add("billing")
    return tuple(name for name in CONSUMER_TOOL_NAMES if name in enabled)


@dataclass(frozen=True, slots=True)
class AgentSpec:
    """双端统一声明式运行规格，冻结存入 ``agent_versions.snapshot_json["agent_spec"]``。"""

    entry: str
    system_prompt: str
    model: str
    allowed_tools: tuple[str, ...] = ()
    knowledge_base_ids: tuple[str, ...] = ()
    opening_statement: str = ""
    suggested_questions: tuple[str, ...] = ()
    max_steps: int = MAX_CONSUMER_STEPS
    live_order_status: bool = False
    live_billing_record: bool = False
    schema: str = AGENT_SPEC_SCHEMA
    model_options: dict[str, Any] = field(default_factory=dict)
    output_contract: str = ""
    content_snapshot: dict[str, Any] | None = None
    source_digest: str = ""

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        """强制校验全部字段、跨端工具隔离与预算上限；任何不合格立即抛 ``AgentSpecError``。"""
        if self.schema != AGENT_SPEC_SCHEMA:
            raise AgentSpecError(f"unsupported AgentSpec schema: {self.schema!r}")
        if self.entry not in ENTRIES:
            raise AgentSpecError(f"AgentSpec entry must be one of {ENTRIES}, got {self.entry!r}")
        if (
            not isinstance(self.system_prompt, str)
            or not self.system_prompt.strip()
            or len(self.system_prompt) > MAX_SYSTEM_PROMPT_CHARS
        ):
            raise AgentSpecError("AgentSpec system_prompt must be a non-empty bounded string")
        if (
            not isinstance(self.model, str)
            or not self.model.strip()
            or len(self.model.strip()) > MAX_MODEL_NAME_CHARS
        ):
            raise AgentSpecError("AgentSpec model must be a non-empty bounded string")

        if not isinstance(self.allowed_tools, tuple):
            raise AgentSpecError("AgentSpec allowed_tools must be a tuple of strings")
        if len(set(self.allowed_tools)) != len(self.allowed_tools):
            raise AgentSpecError("AgentSpec allowed_tools must not contain duplicates")
        universe = _allowed_universe(self.entry)
        for name in self.allowed_tools:
            if not isinstance(name, str) or name not in universe:
                raise AgentSpecError(f"tool {name!r} is not permitted for AgentSpec entry {self.entry!r}")

        if not isinstance(self.knowledge_base_ids, tuple):
            raise AgentSpecError("AgentSpec knowledge_base_ids must be a tuple of strings")
        if len(set(self.knowledge_base_ids)) != len(self.knowledge_base_ids):
            raise AgentSpecError("AgentSpec knowledge_base_ids must not contain duplicates")
        for kb_id in self.knowledge_base_ids:
            if not _is_valid_kb_id(kb_id):
                raise AgentSpecError(f"invalid knowledge_base_id: {kb_id!r}")
        if self.entry == ENTRY_OPERATOR and self.knowledge_base_ids:
            raise AgentSpecError("operator AgentSpec does not support knowledge_base_ids")

        if (
            not isinstance(self.opening_statement, str)
            or len(self.opening_statement) > MAX_OPENING_STATEMENT_CHARS
        ):
            raise AgentSpecError("AgentSpec opening_statement exceeds limit")

        if (
            not isinstance(self.suggested_questions, tuple)
            or len(self.suggested_questions) > MAX_SUGGESTED_QUESTIONS
        ):
            raise AgentSpecError("AgentSpec suggested_questions must be a bounded tuple")
        for item in self.suggested_questions:
            if not isinstance(item, str) or not item.strip() or len(item) > MAX_SUGGESTED_QUESTION_CHARS:
                raise AgentSpecError("invalid item in AgentSpec suggested_questions")

        max_allowed = MAX_CONSUMER_STEPS if self.entry == ENTRY_CONSUMER else MAX_OPERATOR_STEPS
        if type(self.max_steps) is not int or not (1 <= self.max_steps <= max_allowed):
            raise AgentSpecError(f"AgentSpec max_steps for {self.entry} must be an int in 1..{max_allowed}")
        if type(self.live_order_status) is not bool:
            raise AgentSpecError("AgentSpec live_order_status must be a boolean")
        if type(self.live_billing_record) is not bool:
            raise AgentSpecError("AgentSpec live_billing_record must be a boolean")
        if self.entry == ENTRY_OPERATOR and (self.live_order_status or self.live_billing_record):
            raise AgentSpecError("operator AgentSpec cannot enable consumer live order/billing flags")

        _validate_model_options(self.model_options)

        if not isinstance(self.output_contract, str) or len(self.output_contract) > 64:
            raise AgentSpecError("AgentSpec output_contract must be a short string")
        if self.content_snapshot is not None and not isinstance(self.content_snapshot, dict):
            raise AgentSpecError("AgentSpec content_snapshot must be an object or null")
        if not isinstance(self.source_digest, str) or len(self.source_digest) > 128:
            raise AgentSpecError("AgentSpec source_digest must be a short string")

    def to_dict(self) -> dict[str, Any]:
        """序列化为可写入 ``agent_versions.snapshot_json["agent_spec"]`` 的规范字典。"""
        payload: dict[str, Any] = {
            "schema": self.schema,
            "entry": self.entry,
            "system_prompt": self.system_prompt,
            "model": self.model.strip(),
            "allowed_tools": list(self.allowed_tools),
            "knowledge_base_ids": list(self.knowledge_base_ids),
            "opening_statement": self.opening_statement,
            "suggested_questions": list(self.suggested_questions),
            "max_steps": self.max_steps,
            "live_order_status": self.live_order_status,
            "live_billing_record": self.live_billing_record,
        }
        if self.model_options:
            payload["model_options"] = _validate_model_options(self.model_options)
        if self.output_contract:
            payload["output_contract"] = self.output_contract
        if self.content_snapshot is not None:
            payload["content_snapshot"] = dict(self.content_snapshot)
        if self.source_digest:
            payload["source_digest"] = self.source_digest
        return payload

    def canonical_json(self) -> str:
        """用于计算确定性指纹与运行清单落库的规范 JSON 文本。"""
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def fingerprint(self) -> str:
        """确定性 SHA-256 十六进制指纹（64 位小写 hex）。"""
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()

    @classmethod
    def from_dict(cls, raw: object) -> AgentSpec:
        """从反序列化 JSON 字典构造并强校验 ``AgentSpec``。"""
        if not isinstance(raw, Mapping):
            raise AgentSpecError("agent_spec must be a JSON object")
        known_keys = {
            "schema",
            "entry",
            "system_prompt",
            "model",
            "allowed_tools",
            "knowledge_base_ids",
            "opening_statement",
            "suggested_questions",
            "max_steps",
            "live_order_status",
            "live_billing_record",
            "model_options",
            "output_contract",
            "content_snapshot",
            "source_digest",
        }
        unknown = sorted(set(raw) - known_keys)
        if unknown:
            raise AgentSpecError(f"unexpected keys in agent_spec: {', '.join(unknown)}")

        raw_tools = raw.get("allowed_tools", ())
        if not isinstance(raw_tools, (list, tuple)):
            raise AgentSpecError("agent_spec.allowed_tools must be a list")
        raw_kbs = raw.get("knowledge_base_ids", ())
        if not isinstance(raw_kbs, (list, tuple)):
            raise AgentSpecError("agent_spec.knowledge_base_ids must be a list")
        raw_questions = raw.get("suggested_questions", ())
        if not isinstance(raw_questions, (list, tuple)):
            raise AgentSpecError("agent_spec.suggested_questions must be a list")

        entry = raw.get("entry")
        default_steps = MAX_OPERATOR_STEPS if entry == ENTRY_OPERATOR else MAX_CONSUMER_STEPS
        raw_options = raw.get("model_options") or {}
        clean_options = _validate_model_options(raw_options)
        content_snapshot = raw.get("content_snapshot")
        if content_snapshot is not None and not isinstance(content_snapshot, dict):
            raise AgentSpecError("agent_spec.content_snapshot must be an object or null")

        return cls(
            schema=str(raw.get("schema", "")),
            entry=entry if isinstance(entry, str) else "",
            system_prompt=raw.get("system_prompt") if isinstance(raw.get("system_prompt"), str) else "",
            model=raw.get("model") if isinstance(raw.get("model"), str) else "",
            allowed_tools=tuple(raw_tools),
            knowledge_base_ids=tuple(raw_kbs),
            opening_statement=raw.get("opening_statement", "")
            if isinstance(raw.get("opening_statement", ""), str)
            else "",
            suggested_questions=tuple(raw_questions),
            max_steps=raw.get("max_steps", default_steps),
            live_order_status=raw.get("live_order_status", False),
            live_billing_record=raw.get("live_billing_record", False),
            model_options=clean_options,
            output_contract=raw.get("output_contract", "")
            if isinstance(raw.get("output_contract", ""), str)
            else "",
            content_snapshot=dict(content_snapshot) if isinstance(content_snapshot, dict) else None,
            source_digest=raw.get("source_digest", "")
            if isinstance(raw.get("source_digest", ""), str)
            else "",
        )


def embed_in_snapshot(snapshot: Mapping[str, Any], spec: AgentSpec) -> dict[str, Any]:
    """把校验通过的 ``AgentSpec`` 嵌入既有版本快照字典的 ``agent_spec`` 键。"""
    spec.validate()
    return {**snapshot, "agent_spec": spec.to_dict()}


def extract_from_snapshot(snapshot: Mapping[str, Any] | None) -> AgentSpec | None:
    """从 ``agent_versions.snapshot_json`` 取出并校验 ``AgentSpec``；缺键返回 ``None``。"""
    if not isinstance(snapshot, Mapping) or "agent_spec" not in snapshot:
        return None
    raw = snapshot.get("agent_spec")
    if raw is None:
        return None
    return AgentSpec.from_dict(raw)


def _extract_workflow_features(workflow: Mapping[str, Any]) -> tuple[str, tuple[str, ...]]:
    features = workflow.get("features")
    if not isinstance(features, Mapping):
        return "", ()
    raw_opening = features.get("opening_statement")
    opening = raw_opening.strip() if isinstance(raw_opening, str) else ""
    raw_questions = features.get("suggested_questions")
    questions: list[str] = []
    if isinstance(raw_questions, list):
        for item in raw_questions:
            if isinstance(item, str) and item.strip():
                questions.append(item.strip())
    return opening, tuple(questions[:MAX_SUGGESTED_QUESTIONS])


def compile_consumer_workflow_to_spec(
    workflow: Mapping[str, Any],
    *,
    consumer_settings: Mapping[str, Any] | None = None,
    opening_statement: str = "",
    suggested_questions: Sequence[str] = (),
    model_override: str = "",
    allowed_tools: Sequence[str] | None = None,
    max_steps: int | None = None,
    source_digest: str = "",
) -> AgentSpec:
    """从现役 v6 客服 Agent Dify Workflow 图编译统一声明式 ``AgentSpec``。"""
    if not isinstance(workflow, Mapping):
        raise AgentSpecError("consumer workflow must be a mapping")
    graph = workflow.get("graph")
    nodes = graph.get("nodes") if isinstance(graph, Mapping) else None
    if not isinstance(nodes, list):
        raise AgentSpecError("consumer workflow has no graph.nodes")

    answer_data: Mapping[str, Any] | None = None
    for node in nodes:
        if not isinstance(node, Mapping):
            continue
        data = node.get("data")
        if not isinstance(data, Mapping):
            continue
        if node.get("id") == "answer" or data.get("type") == "agent":
            answer_data = data
            break
    if answer_data is None:
        raise AgentSpecError("consumer workflow has no answer agent node")

    params = answer_data.get("agent_parameters")
    if not isinstance(params, Mapping):
        raise AgentSpecError("consumer agent node has no agent_parameters")

    instruction_param = params.get("instruction")
    prompt = instruction_param.get("value") if isinstance(instruction_param, Mapping) else None
    if not isinstance(prompt, str) or not prompt.strip():
        raise AgentSpecError("consumer agent node is missing instruction")

    model_param = params.get("model")
    model_value = model_param.get("value") if isinstance(model_param, Mapping) else None
    extracted_model = str(model_value.get("model") or "").strip() if isinstance(model_value, Mapping) else ""
    resolved_model = (model_override or extracted_model).strip()
    if not resolved_model:
        raise AgentSpecError("consumer agent node is missing model")

    model_options: dict[str, Any] = {}
    if isinstance(model_value, Mapping):
        completion_params = model_value.get("completion_params")
        if isinstance(completion_params, Mapping):
            model_options = _validate_model_options(
                {k: v for k, v in completion_params.items() if k in ALLOWED_MODEL_OPTION_KEYS}
            )

    iter_param = params.get("maximum_iterations")
    extracted_steps = (
        iter_param.get("value")
        if isinstance(iter_param, Mapping) and type(iter_param.get("value")) is int
        else MAX_CONSUMER_STEPS
    )
    resolved_steps = max_steps if max_steps is not None else extracted_steps

    env_vars = {
        item.get("name"): item.get("value")
        for item in (workflow.get("environment_variables") or [])
        if isinstance(item, Mapping) and isinstance(item.get("name"), str)
    }

    if consumer_settings is not None:
        live_status = bool(consumer_settings.get("live_order_status", False))
        live_billing = bool(consumer_settings.get("live_billing_record", False))
        kb_ids = tuple(str(k) for k in (consumer_settings.get("knowledge_base_ids") or ()))
        content_snapshot = (
            dict(consumer_settings["content"]) if isinstance(consumer_settings.get("content"), dict) else None
        )
    else:
        live_status = env_vars.get("cpms_status_enabled") == "true"
        live_billing = env_vars.get("cpms_billing_enabled") == "true"
        kb_ids = ()
        tools_param = params.get("tools")
        tool_entries = tools_param.get("value") if isinstance(tools_param, Mapping) else None
        if isinstance(tool_entries, list) and tool_entries:
            first_tool = tool_entries[0] if isinstance(tool_entries[0], Mapping) else {}
            settings_map = first_tool.get("settings") if isinstance(first_tool, Mapping) else None
            raw_kbs = settings_map.get("knowledge_base_ids") if isinstance(settings_map, Mapping) else None
            if isinstance(raw_kbs, str) and raw_kbs.strip():
                kb_ids = tuple(part.strip() for part in raw_kbs.split(",") if part.strip())
            elif isinstance(raw_kbs, list):
                kb_ids = tuple(str(part).strip() for part in raw_kbs if str(part).strip())
        content_snapshot = None

    wf_opening, wf_questions = _extract_workflow_features(workflow)
    resolved_opening = opening_statement or wf_opening
    resolved_questions = tuple(suggested_questions) if suggested_questions else wf_questions
    resolved_tools = (
        tuple(allowed_tools)
        if allowed_tools is not None
        else default_consumer_tools(live_order_status=live_status, live_billing_record=live_billing)
    )

    return AgentSpec(
        entry=ENTRY_CONSUMER,
        system_prompt=prompt,
        model=resolved_model,
        allowed_tools=resolved_tools,
        knowledge_base_ids=kb_ids,
        opening_statement=resolved_opening,
        suggested_questions=resolved_questions,
        max_steps=resolved_steps,
        live_order_status=live_status,
        live_billing_record=live_billing,
        model_options=model_options,
        output_contract="blocks-v1",
        content_snapshot=content_snapshot,
        source_digest=source_digest,
    )


def compile_operator_to_spec(
    prompt: str,
    allowed_tools: Sequence[str],
    *,
    model: str,
    system_instructions: str = "",
    model_options: Mapping[str, Any] | None = None,
    opening_statement: str = "",
    suggested_questions: Sequence[str] = (),
    max_steps: int = MAX_OPERATOR_STEPS,
    source_digest: str = "",
) -> AgentSpec:
    """将管家端 SOP 提示词与受控工具白名单编译为统一声明式 ``AgentSpec``。"""
    if not isinstance(prompt, str) or not prompt.strip():
        raise AgentSpecError("operator prompt must be a non-empty string")
    full_prompt = prompt
    if system_instructions and not prompt.endswith("\n" + system_instructions):
        full_prompt = prompt + "\n" + system_instructions
    return AgentSpec(
        entry=ENTRY_OPERATOR,
        system_prompt=full_prompt,
        model=model,
        allowed_tools=tuple(allowed_tools),
        knowledge_base_ids=(),
        opening_statement=opening_statement,
        suggested_questions=tuple(suggested_questions),
        max_steps=max_steps,
        live_order_status=False,
        live_billing_record=False,
        model_options=_validate_model_options(model_options or {}),
        output_contract="diagnosis-v1",
        source_digest=source_digest,
    )


def compile_operator_manifest_to_spec(
    manifest_text: str,
    *,
    opening_statement: str = "",
    suggested_questions: Sequence[str] = (),
    max_steps: int = MAX_OPERATOR_STEPS,
) -> AgentSpec:
    """从已冻结管家 ``node_manifest``（``operator-agent/1``）编译等价 ``AgentSpec``。"""
    try:
        raw = json.loads(manifest_text)
    except (TypeError, ValueError) as exc:
        raise AgentSpecError("operator manifest is not valid JSON") from exc
    if not isinstance(raw, Mapping) or raw.get("schema") != "operator-agent/1":
        raise AgentSpecError("operator manifest schema must be operator-agent/1")
    system_messages = raw.get("system_messages")
    if not isinstance(system_messages, list) or not system_messages:
        raise AgentSpecError("operator manifest has no system_messages")
    prompt = "\n".join(str(msg) for msg in system_messages if isinstance(msg, str) and msg.strip())
    model_section = raw.get("model")
    model_key = (
        str(model_section.get("model_key") or "").strip() if isinstance(model_section, Mapping) else ""
    )
    raw_tools = raw.get("tools")
    if not isinstance(raw_tools, list):
        raise AgentSpecError("operator manifest tools must be a list")
    tool_names = tuple(
        str(item["name"])
        for item in raw_tools
        if isinstance(item, Mapping) and isinstance(item.get("name"), str)
    )
    raw_options = raw.get("model_options") if isinstance(raw.get("model_options"), Mapping) else {}
    digest = hashlib.sha256(manifest_text.encode("utf-8")).hexdigest()
    return AgentSpec(
        entry=ENTRY_OPERATOR,
        system_prompt=prompt,
        model=model_key,
        allowed_tools=tool_names,
        knowledge_base_ids=(),
        opening_statement=opening_statement,
        suggested_questions=tuple(suggested_questions),
        max_steps=max_steps,
        live_order_status=False,
        live_billing_record=False,
        model_options=_validate_model_options(
            {k: v for k, v in raw_options.items() if k in ALLOWED_MODEL_OPTION_KEYS}
        ),
        output_contract="diagnosis-v1",
        source_digest=digest,
    )


__all__ = [
    "AGENT_SPEC_SCHEMA",
    "ALLOWED_MODEL_OPTION_KEYS",
    "CONSUMER_TOOL_NAMES",
    "ENTRIES",
    "ENTRY_CONSUMER",
    "ENTRY_OPERATOR",
    "MAX_CONSUMER_STEPS",
    "MAX_OPERATOR_STEPS",
    "AgentSpec",
    "AgentSpecError",
    "compile_consumer_workflow_to_spec",
    "compile_operator_manifest_to_spec",
    "compile_operator_to_spec",
    "default_consumer_tools",
    "embed_in_snapshot",
    "extract_from_snapshot",
]
