"""旧运行时不可达，当前业务与试用不回退 Python。"""

import ast
import importlib.util
import sqlite3
import tomllib
from pathlib import Path

import pytest
from common.source_ast_cache import iter_python_files, parse_source_ast
from consumer.consumer_test_helpers import Client, configure, done
from consumer.test_consumer_live_context import wire
from dify.test_dify_trial import ORDER, TRIAL_KEY, _client
from execution.test_app_runtime_dify_entry import HEADERS, ORDER_A, dify_chat

RETIRED_MODULES = frozenset(
    [
        "__main__",
        "agent_contracts",
        "agent_engine",
        "agent_runner",
        "agent_validator",
        "agent_workspace",
        "cli",
        "codex_launcher",
        "codex_runtime",
        "conversation_context",
        "diagnostic_tools",
        "engine",
        "gateway_cli",
        "gateway_client",
        "gateway_tokens",
        "jev_decisions",
        "journal",
        "models",
        "ops_agents",
        "ops_bindings",
        "ops_tools",
        "parsing",
        "promo_agents",
        "render",
        "responses_adapter",
        "routing",
        "turn_recovery",
    ]
)

#: ADR-0383 退役的 C 端 v1–5 历史回调与外置意图分类器子模块。
RETIRED_SUBMODULES = frozenset(
    [
        "consumer.consumer_chat_service",
        "consumer.consumer_trial",
        "execution.dify_workflow_trial",
        "dify.dify_chat_workflow",
        "dify.dify_chatflow",
        "consumer.legacy_callbacks",
        "consumer.consumer_intent",
    ]
)


@pytest.mark.parametrize("module", sorted(RETIRED_MODULES | RETIRED_SUBMODULES))
def test_retired_modules_are_not_installed(module):
    assert importlib.util.find_spec("aiops_diagnostics." + module) is None


def test_chatflow_verifier_is_retired():
    root = Path(__file__).resolve().parents[1]
    assert not (root / "tools/verification/verify_consumer_chatflow.py").exists()


def test_current_code_does_not_import_retired_modules():
    root = Path(__file__).resolve().parents[1]
    offenders = []
    for folder in ("src", "tools", "tests"):
        for path in iter_python_files(root / folder):
            for node in ast.walk(parse_source_ast(path)):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    base = node.module or ""
                    names = [base]
                    if base:
                        names.extend(f"{base}.{alias.name}" for alias in node.names)
                else:
                    continue
                for name in names:
                    if not name.startswith("aiops_diagnostics."):
                        continue
                    parts = name.split(".")
                    is_retired = (len(parts) >= 2 and parts[1] in RETIRED_MODULES) or (
                        len(parts) >= 3 and f"{parts[1]}.{parts[2]}" in RETIRED_SUBMODULES
                    )
                    if is_retired:
                        offenders.append(f"{path.relative_to(root)}:{node.lineno}: {name}")
    assert not offenders, "\n".join(offenders)


def test_distribution_exposes_only_current_operations_and_services():
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())["project"]
    assert "aiops" not in project["scripts"]
    assert project["scripts"]["aiops-admin"] == "aiops_diagnostics.admin_cli:admin_app"
    assert not any("codex" in dependency or "keyring" in dependency for dependency in project["dependencies"])


def test_independent_admin_entry_uses_selected_private_config(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from aiops_diagnostics.admin_cli import admin_app

    config = tmp_path / "server.env"
    config.write_text("AIOPS_AGENT_MODEL=selected-model\n")
    config.chmod(0o600)
    manifest = tmp_path / "environment.toml"
    manifest.write_text("agents = []\n")
    observed = []

    def models(settings):
        observed.append(settings.agent.model)
        return ("aiops-api",)

    monkeypatch.delenv("AIOPS_AGENT_MODEL", raising=False)
    monkeypatch.setattr("aiops_diagnostics.publication.agent_lifecycle.allowed_models_from_settings", models)
    result = CliRunner().invoke(
        admin_app,
        [
            "--config",
            str(config),
            "reconcile",
            str(manifest),
            "--db",
            str(tmp_path / "gateway.db"),
            "--dry-run",
        ],
    )
    assert result.exit_code == 0, result.output
    assert observed == ["selected-model"]


@pytest.mark.parametrize(
    "method,path",
    [
        ("post", "/v1/enroll"),
        ("get", "/v1/runs"),
        ("post", "/v1/runs"),
        ("get", "/v1/runs/old/events"),
        ("get", "/v1/runs/old/evidence"),
        ("post", "/v1/standard/diagnoses"),
        ("get", "/v1/standard/diagnoses/old"),
        ("post", "/v1/standard/diagnoses/old/cancel"),
        ("post", "/v1/agents/old/debug-run"),
        ("post", "/v1/internal/charging-status/dify-read"),
        ("post", "/v1/dify/tools/order_snapshot"),
        ("post", "/v1/dify/ops/tenant/order_list"),
        ("post", "/v1/dify/publish"),
        ("post", "/v1/dify/retract"),
        ("post", "/v1/dify/restore"),
        ("post", "/v1/dify/versions"),
        ("post", "/v1/operator/publish"),
        ("post", "/v1/dify/trial"),
        ("get", "/v1/dify/trial/tr_old"),
        ("post", "/v1/dify/trial/qa_old/cancel"),
    ],
)
def test_retired_routes_are_absent(tmp_path, method, path):
    client, _ = _client(tmp_path)
    assert client.request(method, path, json={}).status_code == 404


def test_consumer_order_shortcut_uses_its_workflow(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        wire(env, monkeypatch, tmp_path)
        response = env["client"].post(
            "/v1/assistant/questions",
            headers=HEADERS,
            json={
                "question": "帮我检测这个订单的充电异常",
                "order_no": ORDER_A,
                "shortcut_code": "smart_diagnosis",
            },
        )
        assert response.status_code == 202, response.text
        result = done(env, response.json()["qa_id"]).json()
        assert result["status"] == "completed", result
        assert (
            env["app"].state.gateway.agent_run_store.by_qa(response.json()["qa_id"]).expected_node_id
            == "native-inproc"
        )
        assert env["upstream"].calls == 1
        with sqlite3.connect(env["db"]) as connection:
            assert connection.execute("SELECT count(*) FROM async_jobs WHERE kind='order'").fetchone()[0] == 0


def test_unconfigured_business_route_does_not_create_a_python_job(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        configure(env, monkeypatch)
        env["settings"].consumer_chatflow_enabled = False
        response = env["client"].post(
            "/v1/assistant/questions", headers=HEADERS, json={"question": "怎么充电？"}
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "CHAT_ROUTE_UNAVAILABLE"
        assert not Client.calls


@pytest.mark.parametrize(
    "extra", [{"prompt": "旧草稿"}, {"allowed_tools": ["order_snapshot"]}, {"tenant_id": "other"}]
)
def test_trial_rejects_python_drafts_and_caller_scope(tmp_path, extra):
    client, runtime = _client(tmp_path)
    body = {
        "order_no": ORDER,
        "app_id": "11111111-2222-3333-4444-555555555555",
        "question": "怎么充电",
        **extra,
    }
    assert (
        client.post(
            "/v1/dify/management/trial",
            json=body,
            headers={"Authorization": "Bearer " + TRIAL_KEY},
        ).status_code
        == 422
    )
    assert runtime.started == []


def test_trial_authentication_and_binding_are_required(tmp_path):
    client, runtime = _client(tmp_path)
    body = {"order_no": ORDER, "app_id": "11111111-2222-3333-4444-555555555555", "question": "怎么充电"}
    # 旧 /v1/dify/trial* 已按 ADR-0377 彻底退役（无论是否携带 trial key 均 404）。
    assert (
        client.post("/v1/dify/trial", json=body, headers={"Authorization": "Bearer " + TRIAL_KEY}).status_code
        == 404
    )
    assert (
        client.get("/v1/dify/trial/tr_old", headers={"Authorization": "Bearer " + TRIAL_KEY}).status_code
        == 404
    )
    assert (
        client.post(
            "/v1/dify/trial/qa_old/cancel",
            json={"app_id": body["app_id"]},
            headers={"Authorization": "Bearer " + TRIAL_KEY},
        ).status_code
        == 404
    )
    # 现役受管客户端试运行 /v1/dify/management/trial 仍强制凭据与绑定校验。
    assert client.post("/v1/dify/management/trial", json=body).status_code == 401
    assert (
        client.post(
            "/v1/dify/management/trial", json=body, headers={"Authorization": "Bearer wrong"}
        ).status_code
        == 403
    )
    assert runtime.started == []
    client, _ = _client(tmp_path, dify_trial_api_key="", dify_trial_debug_tenant="")
    assert (
        client.post(
            "/v1/dify/management/trial", json=body, headers={"Authorization": "Bearer " + TRIAL_KEY}
        ).status_code
        == 404
    )


def test_opening_old_database_preserves_retired_data(tmp_path):
    from aiops_diagnostics.gateway.gateway_store import GatewayStore

    path = tmp_path / "old.db"
    with sqlite3.connect(path) as connection:
        from gateway.test_database_initialization import LEGACY_DIFY

        connection.execute(LEGACY_DIFY)
        connection.execute("CREATE TABLE runs (run_id TEXT, result_json TEXT)")
        connection.execute("INSERT INTO runs VALUES ('old', 'evidence')")
    GatewayStore(path)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT * FROM runs").fetchall() == [("old", "evidence")]
    fresh = tmp_path / "fresh.db"
    GatewayStore(fresh)
    with sqlite3.connect(fresh) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not tables.intersection({"runs", "devices", "enrollment_codes", "events"})


def test_offline_artifact_pool_and_orphan_gateway_scripts_are_retired() -> None:
    """离线制品池模块、artifact_pool_status 动作与 4 个孤立旧脚本已按 ADR-0379 彻底退役。"""
    from dify_console_bridge.self_service_bridge import _WIZARD_ACTIONS as BRIDGE_WIZARD_ACTIONS

    from aiops_diagnostics.onboarding import wizard_dispatch

    assert importlib.util.find_spec("aiops_diagnostics.onboarding.artifact_pool") is None
    assert "artifact_pool_status" not in wizard_dispatch.SUPPORTED_WIZARD_ACTIONS
    assert "artifact_pool_status" not in BRIDGE_WIZARD_ACTIONS

    root = Path(__file__).resolve().parents[1]
    retired_scripts = (
        root / "ops/environments/gateway/build.sh",
        root / "ops/environments/gateway/install-worker.sh",
        root / "ops/environments/gateway/aiops-site-preflight.service",
        root / "ops/environments/gateway/aiops-site-preflight.timer",
    )
    for path in retired_scripts:
        assert not path.exists(), f"孤立旧脚本应已退役删除: {path.relative_to(root)}"


def test_java_node_assets_and_routes_retired(tmp_path, monkeypatch):
    from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings

    root = Path(__file__).resolve().parents[1]
    assert not (root / "services/execution-node").exists()
    assert not (root / "deploy/node-runtime").exists()
    locations = [
        line.strip()
        for line in (root / "deploy/gateway-tool-ingress.conf.template").read_text().splitlines()
        if line.strip().startswith("location ")
    ]
    assert locations == ["location = /v1/internal/remote-tools/execute {"]
    monkeypatch.setenv("AIOPS_GATEWAY_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("AIOPS_GATEWAY_CHAT_NODE_TARGETS_FILE", str(tmp_path / "retired-targets.json"))
    settings = GatewayServerSettings.from_env()
    assert not settings.chat_node_targets_file

    client, _ = _client(tmp_path, chat_node_targets_file=settings.chat_node_targets_file)
    registered = {r.path for r in client.app.routes}
    assert "/v1/internal/remote-tools/execute" in registered
    old = [("POST", "execution-node/capabilities")]
    for method, suffix, alias in (
        ("POST", "claims", "charging-status/claims/{run_id}"),
        ("POST", "execution-config", "charging-status/execution-config/{run_id}"),
        ("POST", "loop-completions", "charging-status/completions/{run_id}"),
        ("GET", "consumer-tools/{path:path}", "consumer-tools/{run_id}/{path:path}"),
        ("GET", "cpms/{path:path}", "operator-runs/{run_id}/cpms/{path:path}"),
        ("POST", "tools/{tool}/authorization", "operator-runs/{run_id}/tools/{tool}/authorization"),
        ("POST", "tools/{tool}/evidence", "operator-runs/{run_id}/tools/{tool}/evidence"),
        ("POST", "stream-chunks", "operator-runs/{run_id}/stream-chunks"),
        ("POST", "completions", "operator-runs/{run_id}/completions"),
    ):
        old.extend(((method, "runs/{run_id}/" + suffix), (method, alias)))
    for method, route in old:
        path = "/v1/internal/" + route
        assert path not in registered
        url = path.replace("{run_id}", "run_test").replace("{path:path}", "test").replace("{tool}", "test")
        assert client.request(method, url).status_code == 404
