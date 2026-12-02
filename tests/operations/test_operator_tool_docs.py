"""管家端工具输入输出契约透传与防漂移双向回归锁（ZT-13266 / ADR-0401）。"""

from __future__ import annotations

import json
from typing import Any

import pytest

from aiops_diagnostics.onboarding.managed_apps import available_operator_tools
from aiops_diagnostics.operator import operator_agent, operator_tools


def _leaf_paths(shape: Any, prefix: str = "") -> list[str]:
    if isinstance(shape, dict):
        paths: list[str] = []
        for key, value in shape.items():
            current = f"{prefix}.{key}" if prefix else key
            if isinstance(value, (dict, list)):
                paths.extend(_leaf_paths(value, current))
            else:
                paths.append(current)
        return paths
    if isinstance(shape, list) and shape:
        array_prefix = f"{prefix}[]" if prefix else "[]"
        item = shape[0]
        if isinstance(item, (dict, list)):
            return _leaf_paths(item, array_prefix)
        return [array_prefix]
    return [prefix] if prefix else []


def test_describe_operator_tools_covers_all_declared_tools_without_drift() -> None:
    """operator_tool_docs 必须与 operator_tools.json 保持一一对应，零漏配零脏键。"""
    from aiops_diagnostics.operator import operator_tool_docs

    declared = operator_tools.tools()
    described = operator_tool_docs.describe_operator_tools()
    assert [item["name"] for item in described] == [tool.name for tool in declared]

    declared_names = {tool.name for tool in declared}
    for item in described:
        assert {"name", "title", "description", "category"} <= set(item)
        assert isinstance(item["summary"], str) and item["summary"].strip()
        assert isinstance(item["applies_to"], list) and item["applies_to"]
        assert isinstance(item["requires_tools"], list)
        assert set(item["requires_tools"]) <= declared_names
        assert item["name"] not in item["requires_tools"]
        assert isinstance(item["limitations"], list) and item["limitations"]
        assert isinstance(item["sop_guidance"], str) and item["sop_guidance"].strip()
        assert isinstance(item["output_shape"], dict) and item["output_shape"]

    by_name = {item["name"]: item for item in described}
    assert by_name["cpms_order_billing"]["requires_tools"] == [
        "cpms_order_detail",
        "cpms_order_tariff",
    ]
    assert "充电过程样本" in "".join(by_name["cpms_order_process_stats"]["limitations"])
    assert "充电枪时序遥测" in "".join(by_name["cpms_order_process_stats"]["limitations"])
    assert by_name["cpms_order_settlement"]["requires_tools"] == ["cpms_order_detail"]
    assert by_name["cpms_order_settlement_check"]["requires_tools"] == [
        "cpms_order_detail",
        "cpms_order_settlement",
    ]
    assert by_name["cpms_order_amount_check"]["requires_tools"] == [
        "cpms_order_detail",
        "cpms_order_tariff",
        "cpms_order_billing",
    ]


def test_inputs_and_outputs_match_operator_tools_json_single_source_of_truth() -> None:
    """入参来源、出参结构与结算工具全部叶子字段必须有中文释义，且禁止文档中存在未声明字段。"""
    from aiops_diagnostics.operator import operator_tool_docs

    described = {item["name"]: item for item in operator_tool_docs.describe_operator_tools()}
    for tool in operator_tools.tools():
        doc = described[tool.name]
        schema = json.loads(tool.input_schema())
        inputs = doc["inputs"]
        assert [entry["name"] for entry in inputs] == list(tool.inputs)
        for entry in inputs:
            expected_source = "model" if entry["name"] in tool.model_inputs else "system"
            assert entry["source"] == expected_source
            assert isinstance(entry["description"], str) and entry["description"].strip()
            name = entry["name"]
            assert entry["type"] == schema["properties"].get(name, {}).get("type", "string")
            required = name in schema["required"] or (name == "order_no" and expected_source == "system")
            assert entry["required"] is required

        output_map = {entry["path"]: entry for entry in doc["outputs"]}
        for field in tool.evidence_fields:
            assert field in output_map, f"{tool.name} 缺少顶层输出字段声明：{field}"
            assert output_map[field]["description"].strip(), f"{tool.name}.{field} 缺少中文释义"

        if tool.name in {"cpms_order_settlement", "cpms_order_settlement_check"}:
            for leaf in _leaf_paths(tool.evidence_shape):
                assert leaf in output_map, f"{tool.name} 缺少结算叶子字段说明：{leaf}"
                assert output_map[leaf]["description"].strip(), f"{tool.name}.{leaf} 缺少中文释义"

    # 反向漂移锁：operator_tool_docs 中登记的每个自定义字段释义都必须存在于 operator_tools.json
    operator_tool_docs.validate_docs_against_declaration()


def test_tool_contract_projection_never_leaks_internal_paths_sql_or_credentials() -> None:
    """透传给工作台前端的工具契约不得泄露内部路径模板、SQL 语句或凭据字段。"""
    items = available_operator_tools()
    assert len(items) == len(operator_tools.tools())
    serialized = json.dumps(items, ensure_ascii=False)
    for tool in operator_tools.tools():
        assert tool.path_template not in serialized, f"泄露了内部路径模板：{tool.path_template}"
    for forbidden in ("SELECT ", "FROM `", "Bearer ", "/chOrderInfo/", "/mall-settlement/", "/tsdata/"):
        assert forbidden not in serialized, f"泄露了内部实现片段：{forbidden}"
    settlement = next(item for item in items if item["name"] == "cpms_order_settlement")
    assert "outputs" in settlement and "inputs" in settlement and "output_shape" in settlement


def test_operator_sop_covers_detailed_six_settlement_rules_and_workflow_branch() -> None:
    """官方内置 operator_sop.md 应在排查主流程与分场景速查中完整阐述 6 类结算核验规则与边界。"""
    sop = operator_agent.sop()
    assert len(sop) <= 6000
    for required in (
        "规则1",
        "规则2",
        "规则3",
        "规则4",
        "规则5",
        "规则6",
        "电损",
        "通道费溢出",
        "cpms_order_settlement",
        "cpms_order_settlement_check",
    ):
        assert required in sop, f"operator_sop.md 缺少结算模块关键指导：{required}"


def test_rejects_a_documented_output_from_another_tool(monkeypatch) -> None:
    from aiops_diagnostics.operator import operator_tool_docs

    monkeypatch.setitem(
        operator_tool_docs._OUTPUT_OVERRIDES["cpms_order_settlement"], "checks[].label", "核验项"
    )
    with pytest.raises(ValueError, match="cpms_order_settlement: 未声明的输出路径"):
        operator_tool_docs.validate_docs_against_declaration()


def test_homonymous_outputs_have_distinct_semantics_and_no_duplicate_array_object_rows() -> None:
    """锁死同名异义字段中文释义、杜绝对象数组重复 [] 容器行，并核对运行态结算投影键覆盖。"""
    from aiops_diagnostics.operator import operator_tool_docs, order_settlement
    from operations.test_order_settlement import _sample_records

    described = {item["name"]: item for item in operator_tool_docs.describe_operator_tools()}
    for name, doc in described.items():
        for entry in doc["outputs"]:
            assert not (entry["type"] == "object" and entry["path"].endswith("[]")), (
                f"{name} 存在重复数组元素容器行：{entry}"
            )

    settlement_out = {e["path"]: e["description"] for e in described["cpms_order_settlement"]["outputs"]}
    assert "费率" in settlement_out["settlement.rateOfPayment"]
    assert "不是主单的支付费率" in settlement_out["items[].rateOfPayment"]
    assert "抽成比例" in settlement_out["fee_config.serviceFee"]
    assert "平台服务费金额" in settlement_out["items[].serviceFee"]

    comm_out = {e["path"]: e["description"] for e in described["cpms_order_communications"]["outputs"]}
    assert "遥测" not in comm_out["sources[].records"]
    assert "sources[].records[]" not in comm_out

    plan_out = {e["path"]: e["description"] for e in described["cpms_station_plan"]["outputs"]}
    assert "套餐" in plan_out["rules.template.feeTemplatePackages[].energy"]

    # 运行态 order_settlement 投影与核验输出键必须被契约文档完整覆盖
    detail, records = _sample_records()
    projected = order_settlement.project_settlement(records)
    verified = order_settlement.verify(detail, projected)
    for key in projected:
        assert key in settlement_out, f"cpms_order_settlement 缺少运行态顶层键：{key}"
    for key in projected["settlement"]:
        assert f"settlement.{key}" in settlement_out, f"缺少 settlement.{key}"
    for key in projected["items"][0]:
        assert f"items[].{key}" in settlement_out, f"缺少 items[].{key}"

    check_out = {e["path"]: e["description"] for e in described["cpms_order_settlement_check"]["outputs"]}
    for key in verified:
        assert key in check_out, f"cpms_order_settlement_check 缺少运行态顶层键：{key}"
    for key in verified["checks"][0]:
        assert f"checks[].{key}" in check_out, f"缺少 checks[].{key}"
