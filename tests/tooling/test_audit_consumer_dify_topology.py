"""C 端 Dify Workflow 拓扑离线审计脚本单测（ADR-0378）。"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

import yaml

_SCRIPT = Path(__file__).resolve().parents[2] / "tools/verification/audit_consumer_dify_topology.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("audit_consumer_dify_topology", _SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _v6_workflow() -> dict:
    return {
        "environment_variables": [
            {"name": "consumer_orchestration", "value": "agent", "value_type": "string"},
            {"name": "cpms_status_enabled", "value": "true", "value_type": "string"},
            {"name": "cpms_billing_enabled", "value": "false", "value_type": "string"},
        ],
        "graph": {
            "nodes": [
                {"id": "start", "data": {"type": "start", "variables": []}},
                {
                    "id": "answer",
                    "data": {
                        "type": "agent",
                        "agent_strategy_name": "function_calling",
                        "agent_parameters": {
                            "instruction": {"type": "constant", "value": "你是充电客服"},
                            "maximum_iterations": {"type": "constant", "value": 6},
                            "model": {"type": "constant", "value": {"model": "deepseek-v4"}},
                            "tools": {
                                "type": "constant",
                                "value": [{"settings": {"knowledge_base_ids": ["kb1", "kb2"]}}],
                            },
                        },
                    },
                },
                {"id": "end", "data": {"type": "answer", "answer": "{{#answer.text#}}"}},
            ],
            "edges": [
                {"source": "start", "target": "answer", "sourceHandle": "source"},
                {"source": "answer", "target": "end", "sourceHandle": "source"},
            ],
        },
    }


def _legacy_workflow() -> dict:
    return {
        "graph": {
            "nodes": [
                {"id": "start", "data": {"type": "start"}},
                {"id": "data_route", "data": {"type": "if-else"}},
                {
                    "id": "cpms_status",
                    "data": {
                        "type": "http-request",
                        "url": "https://gw.example/v1/internal/consumer-data/status",
                    },
                },
                {"id": "answer", "data": {"type": "llm"}},
                {"id": "end", "data": {"type": "answer", "answer": "{{#answer.text#}}"}},
            ],
            "edges": [
                {"source": "start", "target": "data_route"},
                {"source": "data_route", "target": "cpms_status"},
                {"source": "cpms_status", "target": "answer"},
                {"source": "answer", "target": "end"},
            ],
        }
    }


def _custom_dag_workflow() -> dict:
    return {
        "graph": {
            "nodes": [
                {"id": "start", "data": {"type": "start"}},
                {"id": "branch", "data": {"type": "if-else"}},
                {"id": "code_step", "data": {"type": "code"}},
                {"id": "end", "data": {"type": "answer", "answer": "{{#code_step.out#}}"}},
            ],
            "edges": [
                {"source": "start", "target": "branch"},
                {"source": "branch", "target": "code_step"},
                {"source": "code_step", "target": "end"},
            ],
        }
    }


def test_audit_dsl_directory_classifies_all_three_topologies(tmp_path: Path) -> None:
    mod = _load_module()
    (tmp_path / "v6.yml").write_text(
        yaml.safe_dump(
            {"app": {"id": "app-v6", "name": "v6"}, "workflow": _v6_workflow()}, allow_unicode=True
        ),
        encoding="utf-8",
    )
    (tmp_path / "legacy.yaml").write_text(
        yaml.safe_dump({"app": {"id": "app-old"}, "workflow": _legacy_workflow()}, allow_unicode=True),
        encoding="utf-8",
    )
    (tmp_path / "custom.yml").write_text(
        yaml.safe_dump({"app": {"id": "app-custom"}, "workflow": _custom_dag_workflow()}, allow_unicode=True),
        encoding="utf-8",
    )
    # 非 workflow 的 agent-chat 模板应自动忽略，不误计为 custom_dag
    (tmp_path / "operator.yml").write_text(
        yaml.safe_dump({"app": {"mode": "agent-chat"}, "model_config": {"pre_prompt": "hi"}}),
        encoding="utf-8",
    )

    items = mod.audit_dsl_directory(tmp_path)
    report = mod.build_report(items)
    assert report["schema"] == mod.SCHEMA
    assert report["summary"]["total_dify_workflows"] == 3
    assert report["summary"]["v6_fixed_3node"] == 1
    assert report["summary"]["legacy_multinode"] == 1
    assert report["summary"]["custom_dag"] == 1
    v6_item = next(i for i in items if i["category"] == mod.CATEGORY_V6_3NODE)
    assert v6_item["instruction_length"] == len("你是充电客服")
    assert v6_item["maximum_iterations"] == 6
    assert v6_item["knowledge_base_count"] == 2
    assert v6_item["live_order_status"] is True
    assert v6_item["live_billing_record"] is False
    # 绝不向报告泄漏提示词原文
    assert "你是充电客服" not in json.dumps(report, ensure_ascii=False)


def test_audit_sqlite_readonly_and_latest_only(tmp_path: Path, capsys) -> None:
    mod = _load_module()
    db_path = tmp_path / "gateway.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE agent_versions (agent_id TEXT, tenant_id TEXT, version_no INTEGER, snapshot_json TEXT)"
    )
    # 同一应用 v1 为历史多节点，v2 为 v6 固定 3 节点
    conn.execute(
        "INSERT INTO agent_versions VALUES (?, ?, ?, ?)",
        ("agt_1", "t1", 1, json.dumps({"app_id": "app-1", "workflow": _legacy_workflow()})),
    )
    conn.execute(
        "INSERT INTO agent_versions VALUES (?, ?, ?, ?)",
        ("agt_1", "t1", 2, json.dumps({"app_id": "app-1", "workflow": _v6_workflow()})),
    )
    # 已收敛原生客服快照
    conn.execute(
        "INSERT INTO agent_versions VALUES (?, ?, ?, ?)",
        (
            "agt_2",
            "t2",
            1,
            json.dumps(
                {
                    "app_id": "native-consumer-41-t2",
                    "engine": "native",
                    "consumer_service": {"engine": "native", "callback_version": 6},
                }
            ),
        ),
    )
    # 管家 node_manifest 快照应跳过
    conn.execute(
        "INSERT INTO agent_versions VALUES (?, ?, ?, ?)",
        ("agt_op", "t1", 1, json.dumps({"app_id": "native-operator-41-t1", "node_manifest": "{}"})),
    )
    conn.commit()
    conn.close()

    all_items = mod.audit_sqlite_database(db_path, latest_only=False)
    all_report = mod.build_report(all_items)
    assert all_report["summary"]["total_dify_workflows"] == 2
    assert all_report["summary"]["v6_fixed_3node"] == 1
    assert all_report["summary"]["legacy_multinode"] == 1
    assert all_report["summary"]["native_converged"] == 1

    # CLI --latest-only 仅保留每个应用最新一版
    rc = mod.main(["--sqlite", str(db_path), "--latest-only"])
    assert rc == 0
    cli_report = json.loads(capsys.readouterr().out)
    assert cli_report["summary"]["total_dify_workflows"] == 1
    assert cli_report["summary"]["v6_fixed_3node"] == 1
    assert cli_report["summary"]["legacy_multinode"] == 0
    assert cli_report["summary"]["v6_fixed_3node_ratio"] == 1.0
    assert cli_report["summary"]["native_converged"] == 1
