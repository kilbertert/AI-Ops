"""网关夹具、历史绑定拒绝与一次性取数凭据约束。"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from aiops_diagnostics.common.config import Settings
from aiops_diagnostics.conversation.faq import FAQCatalog, PlatformIdentityResolver
from aiops_diagnostics.execution import chat_data_grant, chat_execution
from aiops_diagnostics.execution.agent_runs import AgentRunStore
from aiops_diagnostics.gateway.gateway_api import create_gateway_app
from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings
from aiops_diagnostics.gateway.gateway_runtime import GatewayRuntime
from aiops_diagnostics.gateway.gateway_store import GatewayStore
from execution.test_app_runtime_node_entry import (
    ORDER_A,
    ORDER_B,
    _bindings_file,
    _cpms,
    _Directory,
    _orders_source,
    _Resolver,
)
from execution.test_m2_close_contract import Orders, _write_config
from execution.test_m3_gateway_exec_config import _write_manifest

HEADERS = {"Authorization": "Bearer token-a", "X-Business-Entry": "consumer"}
LATEST = "check my latest order status"
WORKFLOW_ID = "11111111-2222-3333-4444-555555555555"


@contextmanager
def dify_chat(tmp_path, monkeypatch, *, stub_base: str, engine: str | None = None):
    with _cpms({ORDER_A, ORDER_B}) as upstream:
        monkeypatch.setattr("aiops_diagnostics.gateway.gateway_api.scoped_mysql_source", _orders_source)
        production = tmp_path / "production.env"
        production.write_text("# synthetic\n")
        production.chmod(0o600)

        key_file = tmp_path / "dify.key"
        key_file.write_text("app-service-key-not-a-real-one\n")
        key_file.chmod(0o600)
        entries: list[dict[str, str]] = [
            {
                "engine": engine,
                "environment": "env-a",
                "tenant_id": "TENANT-A",
                "entry": "consumer",
                "scenario": chat_execution.SCENARIO_OWN_ORDER_STATUS,
                "workflow_id": WORKFLOW_ID,
                "workflow_key_file": str(key_file),
            }
        ]
        bindings = _bindings_file(tmp_path / "chat-bindings.json", entries)

        settings = GatewayServerSettings(
            data_home=tmp_path,
            database_file=tmp_path / "gateway.db",
            server_config_file=production,
            consumer_order_chat_enabled=True,
            charging_status_base_url=upstream["base"],
            execution_environment="env-a",
            agent_run_config_file="",
            chat_execution_bindings_file=str(bindings) if engine is not None else "",
            dify_chat_base_url=stub_base,
        )
        store = GatewayStore(settings.database_file)
        runtime = GatewayRuntime(store, settings, Settings())
        runtime.agent_run_store = AgentRunStore(settings.database_file)
        orders = Orders()
        orders.ownership = {ORDER_A: "USER-A", ORDER_B: "USER-A"}
        app = create_gateway_app(
            settings=settings,
            store=store,
            runtime=runtime,
            caller_resolver=_Resolver(),
            order_authorizer=orders,
            platform_resolver=PlatformIdentityResolver(_Directory()),
            faq_catalog=FAQCatalog.bundled(),
        )
        # 真实监听：Dify 桩要**自己**打回来，TestClient 不是真实 socket。
        import socket

        import uvicorn

        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        client = TestClient(app)
        live = app.state.gateway.settings

        class _Upstream:
            calls = property(lambda self: upstream["state"]["calls"])

            def __getitem__(self, key):
                return self.calls if key == "calls" else upstream[key]

        yield {
            "app": app,
            "client": client,
            "settings": live,
            "orders": orders,
            "upstream": _Upstream(),
            "bindings": bindings,
            "key_file": key_file,
            "db": settings.database_file,
            "gateway_base": f"http://127.0.0.1:{port}",
        }
        client.close()
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()


def ask(client, question=LATEST):
    return client.post("/v1/assistant/questions", headers=HEADERS, json={"question": question})


def wait_terminal(client, qa_id: str, *, timeout: float = 60.0) -> dict:
    deadline = time.monotonic() + timeout
    last: dict = {}
    while time.monotonic() < deadline:
        response = client.get(f"/v1/assistant/questions/{qa_id}", headers=HEADERS)
        if response.status_code == 200:
            last = response.json()
            if last.get("status") in {"completed", "failed", "cancelled", "expired"}:
                return last
        time.sleep(0.02)
    return last


# --------------------------------------------------------------------------
# 绑定表：engine 判别
# --------------------------------------------------------------------------


def test_a_node_binding_without_engine_is_retired(tmp_path):
    """没有引擎名的旧文件不能被当作原生绑定。"""
    config = _write_config(tmp_path)
    manifest = _write_manifest(tmp_path)
    path = _bindings_file(
        tmp_path / "b.json",
        [
            {
                "environment": "env-a",
                "tenant_id": "TENANT-A",
                "entry": "consumer",
                "scenario": chat_execution.SCENARIO_OWN_ORDER_STATUS,
                "config_file": str(config),
                "manifest_file": str(manifest),
            }
        ],
    )
    with pytest.raises(chat_execution.ChatBindingError, match="ROUTE_ENGINE_RETIRED"):
        chat_execution.load_bindings(path)


def test_a_dify_binding_must_not_carry_node_config(tmp_path):
    """Dify 登记带节点配置 ⇒ 拒绝：否则读者会以为它还在跑节点。"""
    key_file = tmp_path / "k"
    key_file.write_text("k\n")
    key_file.chmod(0o600)
    path = _bindings_file(
        tmp_path / "b.json",
        [
            {
                "engine": "dify",
                "environment": "env-a",
                "tenant_id": "TENANT-A",
                "entry": "consumer",
                "scenario": chat_execution.SCENARIO_OWN_ORDER_STATUS,
                "workflow_id": WORKFLOW_ID,
                "workflow_key_file": str(key_file),
                "config_file": "/somewhere",
            }
        ],
    )
    with pytest.raises(chat_execution.ChatBindingError):
        chat_execution.load_bindings(path)


def test_two_bindings_for_one_scenario_are_refused(tmp_path):
    """同一场景两条登记 = 这个场景该走哪个引擎没有唯一答案。拒绝，不按文件顺序裁决。"""
    from execution.test_scoped_agent_runner import _consumer_spec

    row = {
        "environment": "env-a",
        "tenant_id": "TENANT-A",
        "entry": "consumer",
        "scenario": chat_execution.SCENARIO_CONSUMER_SERVICE,
        "engine": "native",
        "agent_spec": _consumer_spec(environment="env-a", tenant_id="TENANT-A").to_dict(),
    }
    path = _bindings_file(tmp_path / "b.json", [row, dict(row)])
    with pytest.raises(chat_execution.ChatBindingError, match="duplicate"):
        chat_execution.load_bindings(path)


def test_an_unknown_engine_is_refused(tmp_path):
    key_file = tmp_path / "k"
    key_file.write_text("k\n")
    key_file.chmod(0o600)
    path = _bindings_file(
        tmp_path / "b.json",
        [
            {
                "engine": "difyx",
                "environment": "env-a",
                "tenant_id": "TENANT-A",
                "entry": "consumer",
                "scenario": chat_execution.SCENARIO_OWN_ORDER_STATUS,
                "workflow_id": WORKFLOW_ID,
                "workflow_key_file": str(key_file),
            }
        ],
    )
    with pytest.raises(chat_execution.ChatBindingError):
        chat_execution.load_bindings(path)


# --------------------------------------------------------------------------
# 取数凭据
# --------------------------------------------------------------------------


def test_a_grant_is_unusable_once_revoked(tmp_path):
    store = chat_data_grant.DataGrantStore(tmp_path / "g.db")
    token, grant = store.issue(
        scope_fingerprint="f" * 64,
        order_no=ORDER_A,
        environment="env-a",
        tenant_id="TENANT-A",
        qa_id="qa_x",
        workflow_id=WORKFLOW_ID,
    )
    assert chat_data_grant.usable(store.by_token(token)) is not None
    store.revoke(grant.grant_id)
    with pytest.raises(chat_data_grant.DataGrantError) as raised:
        chat_data_grant.usable(store.by_token(token))
    assert raised.value.code == "GRANT_REVOKED"


def test_a_grant_is_unusable_once_expired(tmp_path):
    store = chat_data_grant.DataGrantStore(tmp_path / "g.db")
    token, grant = store.issue(
        scope_fingerprint="f" * 64,
        order_no=ORDER_A,
        environment="env-a",
        tenant_id="TENANT-A",
        qa_id="qa_x",
        workflow_id=WORKFLOW_ID,
    )
    import sqlite3
    from datetime import UTC, datetime, timedelta

    past = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
    with sqlite3.connect(tmp_path / "g.db") as conn:
        conn.execute("UPDATE chat_data_grants SET expires_at = ? WHERE grant_id = ?", (past, grant.grant_id))
    with pytest.raises(chat_data_grant.DataGrantError) as raised:
        chat_data_grant.usable(store.by_token(token))
    assert raised.value.code == "GRANT_EXPIRED"


def test_a_grant_can_only_be_consumed_once(tmp_path):
    store = chat_data_grant.DataGrantStore(tmp_path / "g.db")
    _token, grant = store.issue(
        scope_fingerprint="f" * 64,
        order_no=ORDER_A,
        environment="env-a",
        tenant_id="TENANT-A",
        qa_id="qa_x",
        workflow_id=WORKFLOW_ID,
    )
    assert store.consume(grant.grant_id) is True
    assert store.consume(grant.grant_id) is False


def test_the_token_is_not_stored_in_plain_text(tmp_path):
    """库里只有哈希：一个能读库的人不该拿到可用的凭据。"""
    path = tmp_path / "g.db"
    store = chat_data_grant.DataGrantStore(path)
    token, _grant = store.issue(
        scope_fingerprint="f" * 64,
        order_no=ORDER_A,
        environment="env-a",
        tenant_id="TENANT-A",
        qa_id="qa_x",
        workflow_id=WORKFLOW_ID,
    )
    raw = path.read_bytes()
    assert token.encode() not in raw
