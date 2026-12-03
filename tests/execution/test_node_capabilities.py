"""启用/恢复之前核对实际执行节点协议，不以在线或构建标签代替兼容性。"""

import hashlib
import json
import sqlite3
from importlib.resources import files
from pathlib import Path

import pytest
from dify.test_self_service import managed  # noqa: F401
from operations.test_operator_cpms import operator  # noqa: F401

from aiops_diagnostics.dify import SetupConflict
from aiops_diagnostics.execution.agent_runs import AgentRunConfig
from aiops_diagnostics.execution.node_capabilities import record
from aiops_diagnostics.onboarding.self_service_identity import SetupRefused


def record_ready(database, config_path):
    config = AgentRunConfig.load(Path(config_path))
    node = next(n for n in config.node_token_hashes.values() if n.node_id == config.expected_node_id)
    payload = {
        "schemas": [
            "m3-exec-config/1",
            "operator-exec-config/1",
            "operator-conversation/1",
            "operator-agent/1",
        ],
        "tool_contract": "request-target/2",
        "tools_sha256": hashlib.sha256(
            files("aiops_diagnostics.operator").joinpath("operator_tools.json").read_bytes()
        ).hexdigest(),
    }
    record(database, config, node, payload)
    return payload


@pytest.mark.parametrize("bad", ["schema", "tools", "expired", "object-contract"])
def test_incompatible_executor_cannot_publish_or_restore(managed, bad):  # noqa: F811
    f, service, caller, _, _ = managed
    before = service.route("TENANT-A")
    service.publish(caller, before.app_id, before.revision)
    before = service.route("TENANT-A")
    payload = record_ready(f["settings"].database_file, f["target"].config_file)
    if bad == "schema":
        payload["schemas"] = ["legacy/1"]
    if bad == "object-contract":
        payload["tool_contract"] = "request-target/1"
    if bad == "tools":
        payload["tools_sha256"] = "0" * 64
    with sqlite3.connect(f["settings"].database_file) as db:
        db.execute("UPDATE execution_node_capabilities SET body=?", (json.dumps(payload),))
        if bad == "expired":
            db.execute("UPDATE execution_node_capabilities SET observed_at=0")
    for action in [
        lambda: service.publish(caller, before.app_id, before.revision),
        lambda: service.change_version(caller, before.app_id, before.revision, before.agent_version_no),
    ]:
        with pytest.raises(SetupRefused, match="SETUP_EXECUTOR_"):
            action()
        assert service.route("TENANT-A") == before
    record_ready(f["settings"].database_file, f["target"].config_file)
    assert service.publish(caller, before.app_id, before.revision)["version_no"] >= 1


@pytest.mark.parametrize("studio", [False, True], ids=["dify-editor", "operator-studio"])
def test_active_native_publish_without_java_heartbeat(managed, studio):  # noqa: F811
    f, service, caller, draft, _ = managed
    route = service.route("TENANT-A")
    service.publish(caller, route.app_id, route.revision)
    route = service.route("TENANT-A")
    service.change_version(caller, route.app_id, route.revision, route.agent_version_no, engine="native")
    route = service.route("TENANT-A")
    assert route.engine == "native"
    with sqlite3.connect(f["settings"].database_file) as db:
        db.execute("DELETE FROM execution_node_capabilities")
    if studio:
        outcome = service.publish_operator_studio(
            caller, route.app_id, route.revision, "updated native SOP", []
        )
    else:
        draft["pre_prompt"] = "updated native SOP"
        outcome = service.publish(caller, route.app_id, route.revision)
    updated = service.route("TENANT-A")
    assert (updated.engine, updated.agent_id, updated.revision) == (
        "native",
        route.agent_id,
        route.revision + 1,
    )
    assert updated.agent_version_no == outcome["version_no"]
    with pytest.raises(SetupRefused, match="SETUP_EXECUTOR_UNAVAILABLE"):
        service.change_version(caller, route.app_id, updated.revision, route.agent_version_no, engine="node")
    assert service.route("TENANT-A") == updated

    # 合法的旧节点模板仍然不能被当成原生规范。拒绝必须早于新版本落库。
    path = Path(f["target"].manifest_file)
    template = json.loads(path.read_text())
    template["model"]["model_key"] = "x" * 129  # 旧清单只要求非空；AgentSpec 最多 128 字符。
    path.write_text(json.dumps(template))
    versions = service.versions(caller, route.app_id)
    with pytest.raises(SetupConflict, match="AGENT_SPEC_INVALID"):
        if studio:
            service.publish_operator_studio(caller, route.app_id, updated.revision, "legacy only", [])
        else:
            service.publish(caller, route.app_id, updated.revision)
    assert service.route("TENANT-A") == updated
    assert service.versions(caller, route.app_id) == versions


def test_wrong_node_token_cannot_announce_capabilities(operator):  # noqa: F811
    f = operator
    f["settings"].agent_run_config_file = ""
    response = f["client"].post(
        "/v1/internal/execution-node/capabilities",
        headers={"Authorization": "Bearer forged"},
        json=record_ready(f["settings"].database_file, f["target"].config_file),
    )
    assert response.status_code == 403


def test_authenticated_node_reports_to_its_own_environment(operator):  # noqa: F811
    from execution.test_m2_close_contract import NODE_A_TOKEN

    f = operator
    f["settings"].agent_run_config_file = ""
    payload = record_ready(f["settings"].database_file, f["target"].config_file)
    with sqlite3.connect(f["settings"].database_file) as db:
        db.execute("DELETE FROM execution_node_capabilities")
    response = f["client"].post(
        "/v1/internal/execution-node/capabilities",
        headers={"Authorization": "Bearer " + NODE_A_TOKEN},
        json=payload,
    )
    assert response.status_code == 200, response.text
    config = AgentRunConfig.load(Path(f["target"].config_file))
    with sqlite3.connect(f["settings"].database_file) as db:
        rows = db.execute("SELECT environment,node_id FROM execution_node_capabilities").fetchall()
    assert rows == [(config.environment, config.expected_node_id)]
