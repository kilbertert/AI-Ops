#!/usr/bin/env python3
"""离线审计 C 端客服 Dify Workflow 编排拓扑结构（ADR-0378）。

支持两类只读数据源，输出结构化 JSON 统计报告，为 P3 原生收敛与未来 Dify 退场提供可复现证据：
1. 离线导出的 DSL YAML 目录（``--dsl-dir``）；
2. Gateway 只读 SQLite 数据库中的 ``agent_versions`` 历史发布快照（``--sqlite``，强制 ``mode=ro``）。

分类口径（对齐 ``aiops_diagnostics.consumer.agent_contract``）：
- ``v6_fixed_3node``：标准三节点固定拓扑（``start -> answer(agent/function_calling) -> end(answer)``）；
- ``legacy_multinode``：历史 WF01 v2–v5 多节点分流拓扑（含 ``data_route`` / ``cpms_status`` 等）；
- ``custom_dag``：任何偏离上述两类契约的自定义编排 DAG；
- ``native_converged``：已完成 P3 收敛的原生客服快照（``engine == "native"``，无 Dify Workflow）。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

import yaml

SCHEMA = "aiops-consumer-dify-topology-audit/1"

CATEGORY_V6_3NODE = "v6_fixed_3node"
CATEGORY_LEGACY_MULTINODE = "legacy_multinode"
CATEGORY_CUSTOM_DAG = "custom_dag"
CATEGORY_NATIVE_CONVERGED = "native_converged"
CATEGORY_ERROR = "error"

_LEGACY_WF01_NODE_IDS = frozenset(
    {
        "data_route",
        "status_enabled",
        "billing_enabled",
        "cpms_status",
        "cpms_billing",
        "photo_gate",
        "photo_context",
        "data_context",
    }
)


def _extract_workflow(document: Any) -> dict[str, Any] | None:
    if not isinstance(document, dict):
        return None
    wf = document.get("workflow")
    if isinstance(wf, dict) and isinstance(wf.get("graph"), dict):
        return wf
    if isinstance(document.get("graph"), dict):
        return document
    return None


def _env_var_map(workflow: dict[str, Any]) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in workflow.get("environment_variables") or []:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            result[item["name"]] = str(item.get("value") or "")
    return result


def classify_workflow(workflow: dict[str, Any]) -> dict[str, Any]:
    """对单份 Dify Workflow 字典进行纯静态拓扑分类，绝不输出提示词原文或凭据。"""
    graph = workflow.get("graph") if isinstance(workflow, dict) else None
    if not isinstance(graph, dict):
        return {
            "category": CATEGORY_ERROR,
            "node_count": 0,
            "edge_count": 0,
            "node_types": [],
            "reason": "missing workflow.graph",
        }
    raw_nodes = graph.get("nodes") or []
    raw_edges = graph.get("edges") or []
    if not isinstance(raw_nodes, list) or not isinstance(raw_edges, list):
        return {
            "category": CATEGORY_ERROR,
            "node_count": 0,
            "edge_count": 0,
            "node_types": [],
            "reason": "malformed graph nodes/edges",
        }

    nodes_by_id: dict[str, dict[str, Any]] = {}
    node_types: list[str] = []
    for node in raw_nodes:
        if not isinstance(node, dict):
            continue
        nid = str(node.get("id") or "")
        data = node.get("data") if isinstance(node.get("data"), dict) else {}
        ntype = str(data.get("type") or "")
        if ntype:
            node_types.append(ntype)
        if nid:
            nodes_by_id[nid] = data

    edges = [
        (str(e.get("source") or ""), str(e.get("target") or ""), e.get("sourceHandle"))
        for e in raw_edges
        if isinstance(e, dict)
    ]
    edge_pairs = {(src, dst) for src, dst, _ in edges}
    env_vars = _env_var_map(workflow)

    base_info: dict[str, Any] = {
        "node_count": len(raw_nodes),
        "edge_count": len(raw_edges),
        "node_types": sorted(set(node_types)),
    }

    # 1. 精确判定 v6 固定 3 节点拓扑：start -> answer(agent/function_calling) -> end(answer)
    if (
        len(raw_nodes) == 3
        and set(nodes_by_id) == {"start", "answer", "end"}
        and nodes_by_id["start"].get("type") == "start"
        and nodes_by_id["answer"].get("type") == "agent"
        and nodes_by_id["end"].get("type") == "answer"
        and len(edges) == 2
        and edge_pairs == {("start", "answer"), ("answer", "end")}
        and nodes_by_id["end"].get("answer") == "{{#answer.text#}}"
    ):
        ans = nodes_by_id["answer"]
        strategy = str(ans.get("agent_strategy_name") or "")
        params = ans.get("agent_parameters") if isinstance(ans.get("agent_parameters"), dict) else {}
        if strategy == "function_calling":
            inst_val = (params.get("instruction") or {}).get("value")
            max_iter = (params.get("maximum_iterations") or {}).get("value")
            model_val = (params.get("model") or {}).get("value")
            model_name = str(model_val.get("model") or "") if isinstance(model_val, dict) else ""
            kb_count = 0
            tools_val = (params.get("tools") or {}).get("value")
            if isinstance(tools_val, list) and tools_val and isinstance(tools_val[0], dict):
                raw_kbs = (tools_val[0].get("settings") or {}).get("knowledge_base_ids")
                if isinstance(raw_kbs, list):
                    kb_count = len(raw_kbs)
                elif isinstance(raw_kbs, str) and raw_kbs.strip():
                    kb_count = len([x for x in raw_kbs.split(",") if x.strip()])
            return {
                **base_info,
                "category": CATEGORY_V6_3NODE,
                "reason": "matches v6 start->answer(function_calling)->end 3-node contract",
                "instruction_length": len(inst_val) if isinstance(inst_val, str) else 0,
                "maximum_iterations": max_iter if type(max_iter) is int else None,
                "model": model_name,
                "knowledge_base_count": kb_count,
                "live_order_status": env_vars.get("cpms_status_enabled") == "true",
                "live_billing_record": env_vars.get("cpms_billing_enabled") == "true",
            }

    # 2. 判定历史 WF01 v2–v5 多节点分流拓扑
    has_legacy_nodes = bool(set(nodes_by_id) & _LEGACY_WF01_NODE_IDS)
    has_legacy_callback = any("/consumer-data/" in str(d.get("url") or "") for d in nodes_by_id.values())
    if has_legacy_nodes or has_legacy_callback:
        return {
            **base_info,
            "category": CATEGORY_LEGACY_MULTINODE,
            "reason": "matches legacy WF01 multi-node split-branch pattern",
        }

    # 3. 其余一律归入 custom_dag
    return {
        **base_info,
        "category": CATEGORY_CUSTOM_DAG,
        "reason": f"custom DAG topology (nodes={sorted(nodes_by_id)[:8]})",
    }


def audit_dsl_directory(directory: Path) -> list[dict[str, Any]]:
    """递归扫描目录下所有 ``*.yml`` / ``*.yaml`` 文件并分类。"""
    items: list[dict[str, Any]] = []
    if not directory.is_dir():
        raise FileNotFoundError(f"DSL directory does not exist: {directory}")
    files = sorted(p for p in directory.rglob("*") if p.is_file() and p.suffix.lower() in {".yml", ".yaml"})
    for path in files:
        rel = str(path.relative_to(directory))
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            items.append(
                {
                    "source_type": "dsl_yaml",
                    "source": str(path),
                    "relative_path": rel,
                    "app_id": "",
                    "tenant_id": "",
                    "category": CATEGORY_ERROR,
                    "node_count": 0,
                    "edge_count": 0,
                    "node_types": [],
                    "reason": f"yaml parse error: {type(exc).__name__}",
                }
            )
            continue
        workflow = _extract_workflow(doc)
        if workflow is None:
            # 非 workflow 类 DSL（例如 agent-chat 管家模板）跳过，不误计为 custom_dag
            continue
        app_meta = doc.get("app") if isinstance(doc, dict) and isinstance(doc.get("app"), dict) else {}
        classified = classify_workflow(workflow)
        items.append(
            {
                "source_type": "dsl_yaml",
                "source": str(path),
                "relative_path": rel,
                "app_id": str(app_meta.get("id") or ""),
                "app_name": str(app_meta.get("name") or ""),
                "tenant_id": "",
                **classified,
            }
        )
    return items


def audit_sqlite_database(db_path: Path, *, latest_only: bool = False) -> list[dict[str, Any]]:
    """严格只读模式打开 Gateway SQLite，审计 ``agent_versions`` 中的客服快照。"""
    resolved = db_path.expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"SQLite file does not exist: {resolved}")
    uri = f"file:{quote(str(resolved), safe='/')}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "agent_versions" not in tables:
            return []
        rows = conn.execute(
            "SELECT agent_id, tenant_id, version_no, snapshot_json "
            "FROM agent_versions ORDER BY tenant_id, agent_id, version_no DESC"
        ).fetchall()
    finally:
        conn.close()

    items: list[dict[str, Any]] = []
    seen_latest: set[tuple[str, str, str]] = set()
    for row in rows:
        raw_json = row["snapshot_json"]
        if not raw_json:
            continue
        try:
            snap = json.loads(raw_json)
        except ValueError:
            items.append(
                {
                    "source_type": "sqlite_agent_version",
                    "source": str(resolved),
                    "agent_id": str(row["agent_id"]),
                    "tenant_id": str(row["tenant_id"]),
                    "version_no": int(row["version_no"]),
                    "app_id": "",
                    "category": CATEGORY_ERROR,
                    "node_count": 0,
                    "edge_count": 0,
                    "node_types": [],
                    "reason": "invalid snapshot_json",
                }
            )
            continue
        if not isinstance(snap, dict):
            continue
        # 跳过纯管家端 node_manifest 快照
        if "node_manifest" in snap and "consumer_service" not in snap and "workflow" not in snap:
            continue
        app_id = str(snap.get("app_id") or "")
        dedup_key = (str(row["tenant_id"]), str(row["agent_id"]), app_id)
        if latest_only and dedup_key in seen_latest:
            continue

        frozen = snap.get("consumer_service") if isinstance(snap.get("consumer_service"), dict) else {}
        if snap.get("engine") == "native" or frozen.get("engine") == "native":
            seen_latest.add(dedup_key)
            items.append(
                {
                    "source_type": "sqlite_agent_version",
                    "source": str(resolved),
                    "agent_id": str(row["agent_id"]),
                    "tenant_id": str(row["tenant_id"]),
                    "version_no": int(row["version_no"]),
                    "app_id": app_id,
                    "category": CATEGORY_NATIVE_CONVERGED,
                    "node_count": 0,
                    "edge_count": 0,
                    "node_types": [],
                    "reason": "converged to engine=native without Dify workflow",
                }
            )
            continue

        workflow = _extract_workflow(snap)
        if workflow is None:
            continue
        seen_latest.add(dedup_key)
        classified = classify_workflow(workflow)
        items.append(
            {
                "source_type": "sqlite_agent_version",
                "source": str(resolved),
                "agent_id": str(row["agent_id"]),
                "tenant_id": str(row["tenant_id"]),
                "version_no": int(row["version_no"]),
                "app_id": app_id,
                **classified,
            }
        )
    return items


def build_report(items: list[dict[str, Any]]) -> dict[str, Any]:
    """汇总三类 Dify 拓扑计数、占比及已收敛原生计数。"""
    v6_count = sum(1 for i in items if i["category"] == CATEGORY_V6_3NODE)
    legacy_count = sum(1 for i in items if i["category"] == CATEGORY_LEGACY_MULTINODE)
    custom_count = sum(1 for i in items if i["category"] == CATEGORY_CUSTOM_DAG)
    native_count = sum(1 for i in items if i["category"] == CATEGORY_NATIVE_CONVERGED)
    error_count = sum(1 for i in items if i["category"] == CATEGORY_ERROR)
    total_dify = v6_count + legacy_count + custom_count
    ratio = round(v6_count / total_dify, 6) if total_dify else 0.0
    return {
        "schema": SCHEMA,
        "summary": {
            "total_dify_workflows": total_dify,
            "v6_fixed_3node": v6_count,
            "legacy_multinode": legacy_count,
            "custom_dag": custom_count,
            "v6_fixed_3node_ratio": ratio,
            "native_converged": native_count,
            "errors": error_count,
        },
        "items": items,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="离线审计 C 端客服 Dify Workflow 拓扑（v6 固定 3 节点 / 历史多节点 / 自定义 DAG）"
    )
    parser.add_argument(
        "--dsl-dir",
        action="append",
        default=[],
        help="包含 Dify DSL YAML 文件的目录（可多次传入）",
    )
    parser.add_argument(
        "--sqlite",
        action="append",
        default=[],
        help="Gateway SQLite 数据库路径，只读审计 agent_versions（可多次传入）",
    )
    parser.add_argument(
        "--latest-only",
        action="store_true",
        help="审计 SQLite 时仅按 (tenant_id, agent_id, app_id) 取最新版本",
    )
    parser.add_argument(
        "--output",
        default="",
        help="可选：将 JSON 报告写入指定路径（默认输出到 stdout）",
    )
    args = parser.parse_args(argv)
    if not args.dsl_dir and not args.sqlite:
        parser.error("至少需要指定一个 --dsl-dir 或 --sqlite 数据源")

    all_items: list[dict[str, Any]] = []
    for d in args.dsl_dir:
        all_items.extend(audit_dsl_directory(Path(d)))
    for db in args.sqlite:
        all_items.extend(audit_sqlite_database(Path(db), latest_only=args.latest_only))

    report = build_report(all_items)
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
