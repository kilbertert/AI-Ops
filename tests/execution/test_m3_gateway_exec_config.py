"""保留清单身份、历史回执与配置兼容性的回归检查。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from aiops_diagnostics.execution import execution_manifest
from aiops_diagnostics.execution.agent_runs import AgentRun, AgentRunStore

NODE_TOKEN = "node-token-alpha-0123456789"
DELEGATED = "/v1/orders/{order}/charging-status/delegated"


def _manifest_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema": "m3-exec-config/1",
        "name": "gw-test",
        "history_policy": "none",
        "model": {
            "provider_key": "openai-compatible",
            "adapter_key": "openai-compatible",
            "model_key": "synthetic-model",
            "endpoint": "http://127.0.0.1:1/v1",
        },
        "model_options": {"temperature": 0.2, "top_p": 0.9, "max_tokens": 64},
        "system_messages": ["SYSTEM-PROMPT"],
        "tools": [{"name": "charging_status_snapshot", "description": "d", "input_schema": "{}"}],
    }
    payload.update(overrides)
    return payload


def _write_manifest(tmp_path: Path, payload: dict[str, object] | None = None) -> Path:
    path = tmp_path / "exec-manifest.json"
    path.write_text(json.dumps(payload if payload is not None else _manifest_payload()))
    path.chmod(0o600)
    return path


def _identity(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------
# 纯函数面：清单读取与身份
# --------------------------------------------------------------------------


def test_identity_is_the_raw_bytes_digest_not_a_reserialization(tmp_path):
    """身份＝原始字节 sha256。同一份语义、不同空白 ⇒ 不同身份（不引入 JSON 归一化）。"""
    a = _write_manifest(tmp_path)
    b = tmp_path / "exec-manifest-b.json"
    b.write_text(json.dumps(_manifest_payload(), indent=2))
    b.chmod(0o600)

    first = execution_manifest.load(a)
    second = execution_manifest.load(b)

    assert first is not None and second is not None
    assert first.identity == _identity(a)
    assert second.identity == _identity(b)
    assert first.identity != second.identity
    # 语义相同：身份不同但解析结果一致，说明差异只在字节层。
    assert first.model_key == second.model_key
    assert first.system_messages == second.system_messages


def test_unset_path_means_not_enabled(tmp_path):
    assert execution_manifest.load(None) is None
    assert execution_manifest.load("") is None


@pytest.mark.parametrize(
    "mutation",
    [
        lambda p: p.update({"schema": "m3-exec-config/999"}),
        lambda p: p.update({"history_policy": "full"}),
        lambda p: p.update({"system_messages": []}),
        lambda p: p.update({"tools": []}),
        lambda p: p["tools"][0].update({"name": " \t "}),
        lambda p: p.update({"model": {"provider_key": "x", "adapter_key": "y", "endpoint": "http://e"}}),
    ],
)
def test_invalid_manifest_is_refused(tmp_path, mutation):
    payload = _manifest_payload()
    mutation(payload)
    path = _write_manifest(tmp_path, payload)
    with pytest.raises(execution_manifest.ExecutionManifestError):
        execution_manifest.load(path)


def test_manifest_permissions_must_be_private(tmp_path):
    path = _write_manifest(tmp_path)
    path.chmod(0o644)
    with pytest.raises(execution_manifest.ExecutionManifestError):
        execution_manifest.load(path)


def test_symlink_is_refused_before_reading_the_target(tmp_path):
    real = _write_manifest(tmp_path)
    link = tmp_path / "link.json"
    link.symlink_to(real)
    with pytest.raises(execution_manifest.ExecutionManifestError):
        execution_manifest.load(link)


# --------------------------------------------------------------------------
# 迁移面
# --------------------------------------------------------------------------


def _legacy_db(path: Path) -> None:
    """造一个**迁移前**的库：只有旧列。"""
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE agent_runs (
            run_id TEXT PRIMARY KEY, scope_fingerprint TEXT NOT NULL, scope_json TEXT NOT NULL,
            order_no TEXT NOT NULL, operation TEXT NOT NULL, environment TEXT NOT NULL,
            app_id TEXT NOT NULL, agent_id TEXT NOT NULL, expected_node_id TEXT NOT NULL,
            state TEXT NOT NULL, reason TEXT, snapshot_json TEXT, actual_node_id TEXT,
            node_build TEXT, gateway_version TEXT NOT NULL, created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL, claimed_at TEXT, completed_at TEXT
        );
        """
    )
    connection.execute(
        """
        INSERT INTO agent_runs (run_id, scope_fingerprint, scope_json, order_no, operation,
            environment, app_id, agent_id, expected_node_id, state, gateway_version,
            created_at, expires_at)
        VALUES ('run_legacy', 'fp', '{}', 'ORDER-A', 'charging_status', 'env-a', 'app',
                '7', 'node-a1', 'succeeded', '1.0', '2026-01-01T00:00:00+00:00',
                '2026-01-01T00:05:00+00:00')
        """
    )
    connection.commit()
    connection.close()


def test_legacy_database_is_migrated_without_backfilling(tmp_path):
    path = tmp_path / "gateway.db"
    _legacy_db(path)
    before = _snapshot(path)
    legacy_columns = tuple(before[0].keys())

    AgentRunStore(path)  # 打开即迁移

    after = _snapshot(path)
    columns = {row[1] for row in sqlite3.connect(path).execute("PRAGMA table_info(agent_runs)")}
    assert {"expected_agent_version", "observed_agent_version", "exec_config_state"} <= columns
    # 旧行三列为 NULL，且**历史字段逐字未变**（快照只比对迁移前就有的列）。
    assert after[0]["expected_agent_version"] is None
    assert after[0]["observed_agent_version"] is None
    assert after[0]["exec_config_state"] is None
    # 迁移**只加列**：迁移前就存在的每一列逐字未变（含时间戳与快照）。
    assert [tuple(row[column] for column in legacy_columns) for row in before] == [
        tuple(row[column] for column in legacy_columns) for row in after
    ]


def test_migration_is_idempotent(tmp_path):
    path = tmp_path / "gateway.db"
    _legacy_db(path)
    AgentRunStore(path)
    first = _snapshot(path)
    AgentRunStore(path)  # 再开一次
    assert _snapshot(path) == first


def _snapshot(path: Path) -> list[dict[str, object]]:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in connection.execute("SELECT * FROM agent_runs ORDER BY run_id")]
    finally:
        connection.close()


# --------------------------------------------------------------------------
# 回执面
# --------------------------------------------------------------------------


def _run(**overrides: object) -> AgentRun:
    from datetime import UTC, datetime

    now = datetime(2026, 1, 1, tzinfo=UTC)
    defaults: dict[str, object] = {
        "run_id": "run_x",
        "scope_fingerprint": "fp",
        "scope_json": "{}",
        "order_no": "ORDER-A",
        "operation": "charging_status",
        "environment": "env-a",
        "app_id": "app",
        "agent_id": "7",
        "expected_node_id": "node-a1",
        "state": "succeeded",
        "reason": None,
        "snapshot": {"order_no": "ORDER-A"},
        "actual_node_id": "node-a1",
        "node_build": "build",
        "expected_agent_version": None,
        "observed_agent_version": None,
        "exec_config_state": None,
        "gateway_version": "1.0",
        "created_at": now,
        "expires_at": now,
        "claimed_at": None,
        "completed_at": None,
    }
    defaults.update(overrides)
    return AgentRun(**defaults)  # type: ignore[arg-type]


def test_receipt_reports_not_wired_when_no_expectation_was_fixed():
    receipt = _run().receipt()
    assert receipt["agent_version"] is None
    assert receipt["agent_version_gap"] == "not_wired"


def test_receipt_reports_the_recorded_identity_not_model_text():
    receipt = _run(
        expected_agent_version="abc123",
        observed_agent_version="abc123",
        exec_config_state="matched",
    ).receipt()
    assert receipt["agent_version"] == "abc123"
    assert receipt["agent_version_observed"] == "abc123"
    assert receipt["agent_version_gap"] is None


def test_fixed_expectation_without_confirmation_is_a_gap_not_a_version():
    """**已固定期望 ≠ 已核对成功**。存在 expected 就把版本缺口清空，是把未核实写成已核实。

    这条对应 Codex 复现的 failed receipt：一条被 `refuse` 的记录仍有 expected，
    回执却报出该摘要且 `gap=None`，读起来像「跑在这个版本上」。
    """
    for state in (None, "expected", "mismatched"):
        receipt = _run(
            state="failed",
            reason="exec_config_drift",
            snapshot=None,
            expected_agent_version="a" * 64,
            observed_agent_version=None,
            exec_config_state=state,
        ).receipt()
        assert receipt["agent_version"] is None, state
        assert receipt["agent_version_gap"] == "not_confirmed", state


def test_mismatched_observation_never_reports_a_version_even_if_a_value_is_stored():
    receipt = _run(
        state="failed",
        reason="exec_config_drift",
        snapshot=None,
        expected_agent_version="a" * 64,
        observed_agent_version="b" * 64,
        exec_config_state="mismatched",
    ).receipt()
    assert receipt["agent_version"] is None
    assert receipt["agent_version_gap"] == "not_confirmed"
    assert receipt["agent_version_observed"] == "b" * 64


def test_disabled_receipt_keeps_exactly_the_legacy_key_set():
    """未启用清单：回执字段集合与今天**逐字相同** —— 一个键都不多。

    比的是键集合相等，不是「看起来没变」。上一版在这里多出了
    `agent_version_observed`，于是「行为与今天逐字一致」是句没有判据的话。
    """
    legacy = {
        "run_id",
        "state",
        "reason",
        "operation",
        "scope_fingerprint",
        "expected_environment",
        "expected_app_id",
        "expected_agent_id",
        "expected_node_id",
        "actual_node_id",
        "node_build",
        "gateway_version",
        "agent_version",
        "agent_version_gap",
        "result_sha256",
        "created_at",
        "expires_at",
        "claimed_at",
        "completed_at",
    }
    assert set(_run().receipt()) == legacy


def test_startup_refuses_an_invalid_manifest(tmp_path, monkeypatch):
    """GW-05：清单不合格 ⇒ **启动即拒**，不是运行期降级。"""
    from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings

    manifest = _write_manifest(tmp_path, _manifest_payload(schema="m3-exec-config/999"))
    config_file = tmp_path / "agent-runs.json"
    config_file.write_text("{}")
    config_file.chmod(0o600)
    settings = GatewayServerSettings(
        data_home=tmp_path,
        database_file=tmp_path / "gateway.db",
        server_config_file=tmp_path / "production.env",
        charging_status_base_url="http://127.0.0.1:1/charging-pile",
        execution_environment="env-a",
        agent_run_config_file=str(config_file),
        execution_manifest_file=str(manifest),
    )
    with pytest.raises(ValueError, match="execution manifest is invalid"):
        settings.validate()


def test_manifest_without_delegation_is_a_startup_error(tmp_path):
    """GW-05b：只配清单不配委派 ⇒ 启动错误（没有 run 可固定身份）。"""
    from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings

    settings = GatewayServerSettings(
        data_home=tmp_path,
        database_file=tmp_path / "gateway.db",
        server_config_file=tmp_path / "production.env",
        execution_manifest_file=str(_write_manifest(tmp_path)),
    )
    with pytest.raises(ValueError, match="execution manifest requires agent run delegation"):
        settings.validate()
