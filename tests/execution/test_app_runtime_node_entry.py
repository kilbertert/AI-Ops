"""旧节点与 Dify 文件登记不能激活；无绑定时保持原来的订单直读和本人范围。"""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aiops_diagnostics.common.config import Settings
from aiops_diagnostics.conversation.faq import FAQCatalog, PlatformIdentityResolver, PlatformRoleRecord
from aiops_diagnostics.execution import chat_execution
from aiops_diagnostics.execution.agent_runs import AgentRunStore
from aiops_diagnostics.gateway.gateway_api import create_gateway_app
from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings
from aiops_diagnostics.gateway.gateway_runtime import GatewayRuntime
from aiops_diagnostics.gateway.gateway_store import GatewayStore
from execution.test_m2_close_contract import Orders

NODE_A2_TOKEN = "node-token-beta-0123456789"

TOKENS = {
    "token-a": ("USER-A", "TENANT-A"),
    "token-b": ("USER-B", "TENANT-B"),
    "token-c": ("USER-C", "TENANT-C"),  # 未登记的租户
}
LATEST = "check my latest order status"
ORDER_A = "ORDER-A-1"
ORDER_B = "ORDER-B-2"
ORDER_C = "ORDER-C-3"
SPECIFIED_QUESTION = f"check order {ORDER_B} status"


def headers(token: str = "token-a") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Business-Entry": "consumer"}


HEADERS = headers()


class _Resolver:
    """三个固定令牌映射到三个主体；每个主体落在**自己**的租户里。"""

    def resolve(self, token: str, *, required_scope: str, **kwargs):
        from aiops_diagnostics.identity.caller_auth import CallerAuthError
        from aiops_diagnostics.identity.scope_context import DataScope, ScopeContext, SubjectRecord

        if token not in TOKENS:
            raise CallerAuthError("invalid", code="caller_auth.invalid")
        c_user_id, tenant_id = TOKENS[token]
        subject = SubjectRecord(b_user_id="", c_user_id=c_user_id, tenant_id=tenant_id)
        return ScopeContext.build(
            caller=subject,
            subject=subject,
            delegated=False,
            effective_tenant_id=tenant_id,
            data_scope=DataScope(type="self"),
            roles=frozenset(),
            permissions=frozenset({"aiops:orders:read"}),
            resolved_at=__import__("datetime").datetime.now(__import__("datetime").UTC),
        )


class _Directory:
    """平台判定：该主体在 consumer 内容域可用。与生产同一入口判据，只是没有数据库。"""

    def roles_for_c_user(self, c_user_id: str, tenant_id: str):
        return (PlatformRoleRecord("", c_user_id, tenant_id, "admin"),)

    def roles_for_b_user(self, b_user_id: str, tenant_id: str):
        return ()


def _bindings_file(
    path: Path,
    entries: list[dict[str, str]],
) -> Path:
    path.write_text(json.dumps({"schema": chat_execution.BINDINGS_SCHEMA, "bindings": entries}))
    path.chmod(0o600)
    return path


@contextmanager
def direct_chat(tmp_path, monkeypatch):
    with _cpms({ORDER_A, ORDER_B, ORDER_C}) as upstream:
        monkeypatch.setattr("aiops_diagnostics.gateway.gateway_api.scoped_mysql_source", _orders_source)
        production = tmp_path / "production.env"
        production.write_text("# synthetic\n")
        production.chmod(0o600)

        settings = GatewayServerSettings(
            data_home=tmp_path,
            database_file=tmp_path / "gateway.db",
            server_config_file=production,
            consumer_order_chat_enabled=True,
            charging_status_base_url=upstream["base"],
            execution_environment="env-a",
            # 委派入口的绑定**不配**：聊天路线要用自己的那一套，只留聊天绑定也能跑完。
            agent_run_config_file="",
            chat_execution_bindings_file="",
        )
        store = GatewayStore(settings.database_file)
        runtime = GatewayRuntime(store, settings, Settings())
        runtime.agent_run_store = AgentRunStore(settings.database_file)
        orders = Orders()
        orders.ownership = {ORDER_A: "USER-A", ORDER_C: "USER-A", ORDER_B: "USER-B"}
        app = create_gateway_app(
            settings=settings,
            store=store,
            runtime=runtime,
            caller_resolver=_Resolver(),
            order_authorizer=orders,
            platform_resolver=PlatformIdentityResolver(_Directory()),
            faq_catalog=FAQCatalog.bundled(),
        )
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
        }
        client.close()


def _orders_source(_settings, scope):
    """与生产同一条选单形状：本人可见的订单按 (created_time, id) 倒序。"""
    import contextlib as _ctx
    from types import SimpleNamespace

    owners = {ORDER_A: "USER-A", ORDER_C: "USER-A", ORDER_B: "USER-B"}
    rows = [
        {"order_no": ORDER_A, "created_time": "2026-10-15 09:33:35", "id": "3"},
        {"order_no": ORDER_B, "created_time": "2026-10-14 10:00:00", "id": "2"},
        {"order_no": ORDER_C, "created_time": "2026-10-13 16:59:31", "id": "1"},
    ]
    mine = [row for row in rows if owners[row["order_no"]] == getattr(scope, "user_id", None)]
    source = SimpleNamespace(
        list_orders=lambda **_: mine,
        get_orders=lambda no: [row for row in mine if row["order_no"] == no],
        mall_billing_records=lambda *_: None,
    )
    return _ctx.contextmanager(lambda: (yield source))()


@contextmanager
def _cpms(known_orders):
    """与真实上游同形的 CPMS 桩，但认**本文件**的订单号。"""
    import json as _json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    state = {"calls": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_GET(self):
            prefix = "/charging-pile/chOrderInfo/chargingInfo/"
            order_no = self.path[len(prefix) :] if self.path.startswith(prefix) else ""
            ok = order_no in known_orders
            payload = (
                {
                    "code": 0,
                    "msg": "success",
                    "data": {"orderNo": order_no, "status": "0", "plateNo": "DO-NOT-LEAK"},
                }
                if ok
                else {"code": 1, "msg": "not found", "data": None, "ok": False}
            )
            if ok:
                state["calls"] += 1
            body = _json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {"base": f"http://127.0.0.1:{server.server_port}/charging-pile", "calls": 0, "state": state}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def ask(client, question=LATEST, token: str = "token-a", **body):
    return client.post("/v1/assistant/questions", headers=headers(token), json={"question": question, **body})


def test_unbound_route_keeps_the_original_direct_read(tmp_path, monkeypatch):
    with direct_chat(tmp_path, monkeypatch) as f:
        response = ask(f["client"])
        assert response.status_code == 202
        body = response.json()
        assert body["status"] == "completed"
        assert (tmp_path / "consumer-order-chat" / (body["qa_id"] + ".json")).exists()
        assert AgentRunStore(f["settings"].database_file).by_qa(body["qa_id"]) is None


@pytest.mark.parametrize("engine", [None, "node", "dify"])
def test_declared_retired_binding_never_dispatches_or_falls_back(tmp_path, monkeypatch, engine):
    with direct_chat(tmp_path, monkeypatch) as env:
        row = {
            "environment": "env-a",
            "tenant_id": "TENANT-A",
            "entry": "consumer",
            "scenario": chat_execution.SCENARIO_OWN_ORDER_STATUS,
        }
        if engine is not None:
            row["engine"] = engine
        env["settings"].chat_execution_bindings_file = str(_bindings_file(tmp_path / "retired.json", [row]))
        r = ask(env["client"])
        assert r.status_code == 503 and r.json()["error"]["code"] == "EXEC_CONFIG_UNAVAILABLE"
        assert not env["upstream"].calls
        with env["app"].state.gateway.store._connection() as db:
            assert not db.execute("SELECT 1 FROM agent_runs").fetchone()
