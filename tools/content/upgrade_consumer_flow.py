#!/usr/bin/env python3
"""离线生成WF01独立CPMS节点草稿；保留源模型、提示词和应用特性，不发布。"""

import argparse
import copy
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]

#: 历史 v2–v5 14 节点分支图 ID 集合（仅用于离线迁移旧 DSL 升级至现役 v6 Agent）。
_LEGACY_WF01_NODES = frozenset(
    {
        "start",
        "data_route",
        "status_enabled",
        "billing_enabled",
        "cpms_status",
        "cpms_billing",
        "photo_gate",
        "photo",
        "photo_context",
        "knowledge",
        "data_context",
        "answer",
        "end",
        "disabled",
    }
)


def select_knowledge(source, libraries, plugin_identifier):
    from aiops_diagnostics.consumer.knowledge_access import PROVIDER, TOOL, selected_libraries

    if not plugin_identifier.startswith("trendpower/consumer_knowledge:"):
        raise ValueError("必须提供已验签知识检索插件的完整标识")
    candidate = copy.deepcopy(source)
    graph = candidate["workflow"]["graph"]
    nodes = {n["id"]: n for n in graph["nodes"]}
    if set(nodes) != _LEGACY_WF01_NODES:
        raise ValueError("请先升级为WF01独立取数节点")
    node = nodes["knowledge"]["data"]
    nodes["knowledge"]["data"] = {
        "type": "tool",
        "title": node.get("title", "检索当前用户适用知识"),
        "provider_type": "builtin",
        "provider_id": PROVIDER,
        "provider_name": PROVIDER,
        "tool_name": TOOL,
        "tool_label": "检索当前用户适用知识",
        "tool_node_version": "2",
        "plugin_unique_identifier": plugin_identifier,
        "tool_configurations": {"knowledge_base_ids": {"type": "constant", "value": libraries}},
        "tool_parameters": {
            "data_grant": {"type": "mixed", "value": "{{#start.data_grant#}}"},
            "image_text": {"type": "mixed", "value": "{{#photo_context.output#}}"},
        },
    }
    selected_libraries(nodes["knowledge"]["data"])
    nodes["data_context"]["data"]["variables"][0] = ["knowledge", "text"]
    for edge in graph["edges"]:
        if edge["source"] == "knowledge":
            edge["data"]["sourceType"] = "tool"
        if edge["target"] == "knowledge":
            edge["data"]["targetType"] = "tool"
    dependencies = candidate.setdefault("dependencies", [])
    dependencies[:] = [
        d
        for d in dependencies
        if not str(d.get("value", {}).get("plugin_unique_identifier", "")).startswith(
            "trendpower/consumer_knowledge:"
        )
    ]
    dependencies.append({"type": "package", "value": {"plugin_unique_identifier": plugin_identifier}})
    return candidate


def live_documents(source, *, replace_system=False):
    """保留业务提示词，只替换系统协议块并幂等升级契约标记。"""
    from aiops_diagnostics.consumer.consumer_documents import MODE_VARIABLE, PROMPT

    candidate = copy.deepcopy(source)
    nodes = {n["id"]: n["data"] for n in candidate["workflow"]["graph"]["nodes"]}
    if set(nodes) != _LEGACY_WF01_NODES or nodes["knowledge"].get("type") != "tool":
        raise ValueError("动态知识需要现有WF01选库节点")
    variables = candidate["workflow"].setdefault("environment_variables", [])
    variables[:] = [v for v in variables if v.get("name") != MODE_VARIABLE]
    variables.append(
        {"id": MODE_VARIABLE, "name": MODE_VARIABLE, "value_type": "string", "value": "documents"}
    )
    from aiops_diagnostics.common.i18n import SUPPORTED_LANGUAGES

    language = next(v for v in nodes["start"]["variables"] if v["variable"] == "language")
    language["options"] = list(SUPPORTED_LANGUAGES)
    prompts = nodes["answer"]["prompt_template"]
    from aiops_diagnostics.consumer.consumer_documents import _protocol_block

    # **协议与表达分开存**：运营的文字在前，系统维护的协议块在后（带标记）。
    # 迁移只替换带标记的那一块，运营写的内容一个字都不动 —— 不需要 `--replace-system`
    # 丢弃内容，也不需要运营"手补协议"。
    systems = [p for p in prompts if p.get("role") == "system"]
    # 任何一代协议块都认（`<!-- aiops-protocol:` 前缀），否则旧块会被当成运营文字留下。
    operator_text = "\n".join(
        p.get("text", "")
        for p in systems
        if not p.get("text", "").lstrip().startswith("<!-- aiops-protocol:")
    )
    if replace_system or not operator_text.strip():
        operator_text = PROMPT
    prompts[:] = [p for p in prompts if p.get("role") != "system"]
    if operator_text:
        # **不 strip**：运营文字逐字保留（首尾空白也算他们写的）。
        prompts.insert(0, {"role": "system", "text": operator_text})
    prompts.insert(1 if operator_text else 0, {"role": "system", "text": _protocol_block()})

    # 按名字去重：第二次迁移不能再追加一个同名环境变量（发布门会判"环境变量重复"）。
    variables[:] = [v for v in variables if v.get("name") != "answer_fact_contract"]
    variables.append(
        {
            "id": "answer_fact_contract",
            "name": "answer_fact_contract",
            "value_type": "string",
            "value": "slots",
        }
    )
    nodes["answer"].setdefault("memory", {})["query_prompt_template"] = (
        "{{#sys.query#}}\n回答语言必须使用 {{#start.language#}}；按系统说明的语言名称翻译资料后回答。"
    )
    nodes["disabled"]["answer"] = '{"kind":"unavailable","answer":"","reference_ids":[]}'
    return candidate


def upgrade(source, public_base):
    candidate = copy.deepcopy(source)
    original = {n["id"]: n["data"] for n in source["workflow"]["graph"]["nodes"]}
    known = {"start", "knowledge", "answer", "end"}
    if set(original) not in (
        known,
        known | {"photo_gate", "photo", "photo_context"},
        set(_LEGACY_WF01_NODES),
    ):
        raise ValueError("源应用不是已支持的WF01，拒绝覆盖")
    template = yaml.safe_load((ROOT / "deploy/dify-chat/consumer-service.dsl.yml").read_text())["workflow"]
    candidate["workflow"]["graph"] = template["graph"]
    nodes = {n["id"]: n["data"] for n in template["graph"]["nodes"]}
    for field in ("model", "prompt_template", "context", "memory", "vision"):
        if field in original["answer"]:
            nodes["answer"][field] = copy.deepcopy(original["answer"][field])
    for item in nodes["answer"]["prompt_template"]:
        item["text"] = item["text"].replace("{{#knowledge.body#}}", "{{#data_context.output#}}")
    nodes["photo"]["model"] = copy.deepcopy(original.get("photo", original["answer"])["model"])
    if "photo" in original:
        for field in ("prompt_template", "context", "memory", "vision"):
            if field in original["photo"]:
                nodes["photo"][field] = copy.deepcopy(original["photo"][field])
    for node in nodes.values():
        if node["type"] == "http-request":
            node["url"] = node["url"].replace("http://gateway.invalid", public_base.rstrip("/"))
    current = {e["name"]: e for e in candidate["workflow"].get("environment_variables", [])}
    for flag in template["environment_variables"]:
        current.setdefault(flag["name"], flag)
    candidate["workflow"]["environment_variables"] = list(current.values())
    return candidate


def agent_conversation(source, plugin_identifier):
    from aiops_diagnostics.consumer import agent_contract as flow
    from aiops_diagnostics.consumer.knowledge_access import PROVIDER, selected_libraries

    candidate = copy.deepcopy(source)
    workflow = candidate["workflow"]
    nodes = {n["id"]: n for n in workflow["graph"]["nodes"]}
    if set(nodes) != _LEGACY_WF01_NODES or nodes["knowledge"]["data"].get("type") != "tool":
        raise ValueError("请从现有WF01选库版本迁移")
    libraries = list(selected_libraries(nodes["knowledge"]["data"]))
    old = nodes["answer"]["data"]
    business = "\n".join(
        p.get("text", "")
        for p in old.get("prompt_template", [])
        if p.get("role") == "system" and not p.get("text", "").lstrip().startswith("<!-- aiops-protocol:")
    )
    model = copy.deepcopy(old["model"])
    model["model"] = model.pop("name")
    model["model_type"] = "llm"
    nodes["start"]["data"]["variables"] = [
        {
            "variable": key,
            "label": label,
            "type": "text-input" if key != "conversation_context" else "paragraph",
            "required": True,
            "max_length": limit,
            "options": [],
        }
        for key, label, limit in (
            ("language", "语言", 16),
            ("data_grant", "本轮授权", 512),
            ("conversation_context", "受控会话历史", 40000),
        )
    ]
    nodes["answer"]["data"] = {
        "type": "agent",
        "title": "智能客服",
        "agent_strategy_provider_name": "langgenius/agent/agent",
        "agent_strategy_name": "function_calling",
        "agent_strategy_label": "FunctionCalling",
        "version": "1",
        "agent_parameters": {
            "model": {"type": "constant", "value": model},
            "instruction": {"type": "constant", "value": business + "\n\n" + flow.INSTRUCTION},
            "query": {"type": "mixed", "value": flow.QUERY},
            "maximum_iterations": {"type": "constant", "value": 8},
            "tools": {
                "type": "constant",
                "value": [
                    {
                        "enabled": True,
                        "type": "builtin",
                        "provider_name": PROVIDER,
                        "tool_name": flow.TOOL,
                        "plugin_unique_identifier": plugin_identifier,
                        "settings": {"knowledge_base_ids": {"type": "constant", "value": libraries}},
                        "parameters": {
                            "image_text": {"auto": 0, "value": {"type": "constant", "value": ""}},
                            "data_grant": {
                                "auto": 0,
                                "value": {"type": "variable", "value": ["start", "data_grant"]},
                            },
                            **{
                                key: {"auto": 1, "value": {"type": "constant", "value": ""}}
                                for key in ("resource", "query", "order_no")
                            },
                        },
                    }
                ],
            },
        },
    }
    nodes["end"]["data"] = {"type": "answer", "title": "回复", "answer": "{{#answer.text#}}", "variables": []}
    workflow["graph"]["nodes"] = [nodes[k] for k in ("start", "answer", "end")]
    workflow["graph"]["edges"] = [
        {
            "id": a + "-" + b,
            "source": a,
            "target": b,
            "sourceHandle": "source",
            "targetHandle": "target",
            "type": "custom",
            "data": {"sourceType": nodes[a]["data"]["type"], "targetType": nodes[b]["data"]["type"]},
        }
        for a, b in (("start", "answer"), ("answer", "end"))
    ]
    workflow["conversation_variables"] = []
    workflow["environment_variables"] = [
        v
        for v in workflow.get("environment_variables", [])
        if v.get("name") not in {"answer_fact_contract", flow.MODE}
    ]
    workflow["environment_variables"].append(
        {"id": flow.MODE, "name": flow.MODE, "value_type": "string", "value": "agent"}
    )
    dependencies = candidate.setdefault("dependencies", [])
    dependencies[:] = [
        d
        for d in dependencies
        if not str(d.get("value", {}).get("plugin_unique_identifier", "")).startswith(
            ("trendpower/consumer_knowledge:", "langgenius/agent:")
        )
    ]
    dependencies.extend(
        {"type": "package", "value": {"plugin_unique_identifier": identifier}}
        for identifier in (plugin_identifier, flow.AGENT_PLUGIN)
    )
    return candidate


def order_composition(source):
    """现役v6保留业务文本，只将唯一已知订单规则升级并放到全文末尾。"""
    from aiops_diagnostics.consumer import agent_contract as flow

    candidate = copy.deepcopy(source)
    workflow = candidate["workflow"]
    nodes = {n["id"]: n["data"] for n in workflow["graph"]["nodes"]}
    if (
        not flow.agent_enabled(workflow)
        or len(workflow["graph"]["nodes"]) != 3
        or set(nodes) != {"start", "answer", "end"}
        or nodes["answer"].get("type") != "agent"
    ):
        raise ValueError("订单构成更新仅接受现役v6三节点Agent图")
    instruction = nodes["answer"]["agent_parameters"]["instruction"]
    text = instruction.get("value")
    if instruction.get("type") != "constant" or not isinstance(text, str):
        raise ValueError("无法识别Agent指令")
    if text.count(flow.BASE_INSTRUCTION) != 1:
        raise ValueError("原Agent指令块不唯一或不匹配，需人工核对业务文本")
    blocks = (
        flow.ORDER_COMPOSITION_INSTRUCTION_V1,
        flow.ORDER_COMPOSITION_INSTRUCTION_V2,
        flow.ORDER_COMPOSITION_INSTRUCTION_V3,
        flow.ORDER_COMPOSITION_INSTRUCTION_V4,
        flow.ORDER_COMPOSITION_INSTRUCTION_V6,
        flow.ORDER_COMPOSITION_INSTRUCTION,
    )
    if sum(text.count(block) for block in blocks) > 1:
        raise ValueError("重复订单构成规则块，拒绝迁移")
    for block in blocks:
        text = text.replace(block, "", 1)
    # 产品已撤销这条旧计算许可；只替换完整已知短句，保留周围运营文本。
    text = text.replace(
        "只报告工具原值及可核对的算术差额",
        "只报告同名字段原值；金额不同仅并列原值，不计算差额",
    )
    # 原入口回放证实这条安抚要求会诱发无依据结论，仅替换完整已知句子。
    text = text.replace(
        "核心结论：第一句给出对费用的解释结论，能够让消费者清楚知道订单是否有问题，并且简要概括问题来源，并作出说明，说明是用于安抚用户的话，不是站在用户角度批判金额核算内容。",
        "核心结论：先说明本轮查到的事实与尚不能确认的部分；证据不足时明确无法判断订单是否异常，不能为了安抚而承诺正常或没有多扣款。",
    )
    updated = text + ("" if text.endswith("\n") else "\n") + flow.ORDER_COMPOSITION_INSTRUCTION
    if "aiops-order-composition:" in text or len(updated) > 16000:
        raise ValueError("重复标记或指令超限，拒绝迁移")
    instruction["value"] = updated
    return candidate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--gateway", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--knowledge-base", action="append")
    parser.add_argument("--knowledge-plugin")
    parser.add_argument("--live-documents", action="store_true")
    parser.add_argument("--agent-conversation", action="store_true")
    parser.add_argument(
        "--order-composition", action="store_true", help="仅更新现役v6订单构成指令，保留原业务文本"
    )
    parser.add_argument(
        "--replace-system",
        action="store_true",
        help="连运营已编辑的 SYSTEM 一起换成仓库模板（会丢弃他们的改动）",
    )
    args = parser.parse_args()
    os.umask(0o077)
    source = yaml.safe_load(args.source.read_text())
    if args.order_composition:
        if (
            args.agent_conversation
            or args.live_documents
            or args.knowledge_base
            or args.knowledge_plugin
            or args.replace_system
        ):
            parser.error("--order-composition不能与其他迁移选项组合")
        result = order_composition(source)
    elif args.agent_conversation:
        if not args.knowledge_plugin:
            parser.error("Agent迁移需要 --knowledge-plugin 新版完整标识")
        result = agent_conversation(source, args.knowledge_plugin)
    elif args.live_documents:
        result = live_documents(source, replace_system=args.replace_system)
    elif args.knowledge_base or args.knowledge_plugin:
        if not args.knowledge_base or not args.knowledge_plugin:
            parser.error("选库迁移同时需要 --knowledge-base 与 --knowledge-plugin")
        result = select_knowledge(source, args.knowledge_base, args.knowledge_plugin)
    else:
        result = upgrade(source, args.gateway)
    with args.out.open("x") as file:
        file.write(yaml.safe_dump(result, allow_unicode=True, sort_keys=False))
    print("已生成草稿；尚未导入或发布")


if __name__ == "__main__":
    main()
