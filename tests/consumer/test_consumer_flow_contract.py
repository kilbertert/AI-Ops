"""发布契约仅接受 v6 Agent 编排并拒绝 v1–5 旧图（ADR-0383）。"""

import copy
from pathlib import Path

import pytest
import yaml

from aiops_diagnostics.consumer.agent_contract import (
    MIN_SERVICEABLE_CALLBACK_VERSION,
    ConsumerFlowError,
    publication_settings,
)
from aiops_diagnostics.dify import workflow_content

BASE = "https://gateway.example.test"
CEILING = {"live_order_status": True, "live_billing_record": True}


def graph():
    """返回仓库内的旧模板工作流（供离线迁移工具测试与拒发断言复用）。"""
    text = (
        (Path(__file__).parents[2] / "deploy/dify-chat/consumer-service.dsl.yml")
        .read_text()
        .replace("http://gateway.invalid", BASE)
    )
    return workflow_content(text)


def test_v6_agent_freezes_both_flags_and_server_ceiling():
    from consumer.test_consumer_agent_flow import candidate

    flow = candidate()
    libs = [{"knowledge_base_id": "kb-own", "audience": "customer"}]
    assert publication_settings(flow, CEILING, BASE, owned_libraries=libs)["callback_version"] == (
        MIN_SERVICEABLE_CALLBACK_VERSION
    )
    for var in flow["environment_variables"]:
        if var["name"] == "cpms_status_enabled":
            var["value"] = "false"
    result = publication_settings(flow, CEILING, BASE, owned_libraries=libs)
    assert result["live_order_status"] is False and result["live_billing_record"] is True
    assert (
        publication_settings(
            candidate(), {**CEILING, "live_order_status": False}, BASE, owned_libraries=libs
        )["live_order_status"]
        is False
    )


def test_legacy_v1_to_v5_graphs_are_rejected_at_publication():
    from consumer.test_consumer_agent_flow import upgrade
    from consumer.test_consumer_knowledge_picker import picker_graph

    libs = [{"knowledge_base_id": "kb-own", "audience": "customer"}]
    v1_empty = {"graph": {"nodes": [], "edges": []}}
    v2_split = graph()
    v3_picker = picker_graph(["kb-own"])
    v5_docs = upgrade.live_documents({"workflow": picker_graph(["kb-own"])}, replace_system=True)["workflow"]
    for legacy_flow in (v1_empty, v2_split, v3_picker, v5_docs):
        with pytest.raises(ConsumerFlowError, match="已退役"):
            publication_settings(legacy_flow, CEILING, BASE, owned_libraries=libs)


def test_publish_checks_before_native_publish_and_freezes_v6_flags(tmp_path, monkeypatch):
    from execution.test_app_runtime_dify_entry import dify_chat
    from execution.test_app_runtime_node_entry import _Resolver

    from aiops_diagnostics.execution.chat_execution import select_binding
    from consumer.test_consumer_publication import Console, prepare, publish

    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime, kb, content, routes = prepare(env, monkeypatch, tmp_path)
        env["settings"].public_base_url = BASE
        assert publish(env).status_code == 200
        caller = _Resolver().resolve("token-a", required_scope="aiops:orders:read")
        before = select_binding(env["settings"], caller, scenario="consumer_service")
        assert before.callback_version == 6 and before.live_order_status
        for var in Console.draft["environment_variables"]:
            if var["name"] == "cpms_status_enabled":
                var["value"] = "false"
        assert select_binding(env["settings"], caller, scenario="consumer_service").live_order_status
        assert publish(env).status_code == 200
        after = select_binding(env["settings"], caller, scenario="consumer_service")
        assert not after.live_order_status and after.live_billing_record
        count = Console.publishes
        Console.draft["graph"]["nodes"].pop()
        refused = publish(env)
        assert refused.status_code == 409 and refused.json()["error"]["code"] == "CONSUMER_FLOW_INVALID"
        assert (
            Console.publishes == count
            and select_binding(env["settings"], caller, scenario="consumer_service") == after
        )


def test_upgrade_chain_reaches_publishable_v6_and_preserves_model_and_features():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "upgrade_flow", Path(__file__).parents[2] / "tools/content/upgrade_consumer_flow.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = yaml.safe_load(
        (Path(__file__).parents[2] / "deploy/dify-chat/consumer-service.dsl.yml").read_text()
    )
    nodes = {n["id"]: n["data"] for n in source["workflow"]["graph"]["nodes"]}
    nodes["answer"]["model"]["name"] = "existing-model"
    nodes["answer"]["prompt_template"][1]["text"] = "existing {{#knowledge.body#}}"
    source["workflow"]["features"]["file_upload"]["enabled"] = False
    original = copy.deepcopy(source)
    step1 = module.upgrade(source, BASE)
    output = {n["id"]: n["data"] for n in step1["workflow"]["graph"]["nodes"]}
    assert source == original
    assert output["answer"]["model"]["name"] == "existing-model"
    assert output["answer"]["prompt_template"][1]["text"] == "existing {{#data_context.output#}}"
    assert step1["workflow"]["features"] == source["workflow"]["features"]
    plugin_id = "trendpower/consumer_knowledge:0.0.2@" + "a" * 64
    step2 = module.select_knowledge(step1, ["kb-own"], plugin_id)
    step3 = module.agent_conversation(step2, plugin_id)
    published = publication_settings(
        workflow_content(yaml.safe_dump(step3)),
        CEILING,
        BASE,
        owned_libraries=[{"knowledge_base_id": "kb-own", "audience": "customer"}],
    )
    assert published["callback_version"] == 6
    source["workflow"]["graph"]["nodes"].append({"id": "custom", "data": {"type": "llm"}})
    with pytest.raises(ValueError, match="拒绝覆盖"):
        module.upgrade(source, BASE)
