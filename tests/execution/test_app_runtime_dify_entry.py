"""APP-RUNTIME-02：App 聊天 → Dify Workflow → 受限取数 → 原 GET。

这一组测的是**接线与判据**，跑在本仓真实代码上：

  * 真实的绑定表解析（`engine` 判别、半配拒绝、旧节点登记兼容）；
  * 真实的取数凭据（签发、过期、撤销、一次性消费）；
  * 真实执行记录（`chat_dify_runs`）；
  * 真实的 Dify 路线 worker 与回调端点。

替身只有两类：**Dify 服务本身**（一个本地 HTTP 桩，因为本文件不是整链验收 ——
真 Dify 的整链在 `tools/experiments/m2_close/m3node/verify_dify_chat_entry.py`）与 CPMS（合成上游）。

这一组的强判据是**计数**：授权不满足时业务请求必须是 0；正常对照必须证明不是"全拒假绿"。
"""

from __future__ import annotations

import json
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


# --------------------------------------------------------------------------
# Dify 的 HTTP 桩：只扮演"编排平台"，不扮演网关
# --------------------------------------------------------------------------


class _DifyStub:
    """模拟 Dify Service API 的两个端点（run / stop），并**自己**去调网关的取数端点。

    这一点是刻意的：真 Dify 的 HTTP 步骤是它自己去调网关的，桩也必须这样 ——
    否则测到的就是"Python 替 Dify 取数"，而那正是本片要排除的形态。
    """

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.stops: list[str] = []
        self.paths: list[str] = []
        self.before_started = None
        self.stop_status = 200
        self.latest_workflow_id = WORKFLOW_ID
        self.identity_override: dict = {}
        self.finish_override: dict = {}
        self.drop_finish = False
        self.fail = False
        # 真 Dify 的 HTTP 步骤把响应体当文本，端节点拿回的是 JSON **字符串**。
        # 这几个开关让桩能复现那一种形状（以及三种应当被拒的形状）。
        self.snapshot_as_text = False
        self.snapshot_extra: dict = {}
        self.snapshot_raw_text = ""
        # 取数回调完成之后、返回结果之前的一个钩子（模拟"运维在这一轮期间改了登记"）。
        self.after_callback = None
        self.skip_callback = False
        self.fake_snapshot: dict = {}
        self.gateway_base = ""
        self.token_seen: list[str] = []
        self.runs: dict[str, dict] = {}
        self._server = None

    def start(self) -> str:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def _reply(self, payload: dict, status: int = 200) -> None:
                if getattr(self, "streaming", False):
                    if not stub.drop_finish:
                        payload["event"] = "workflow_finished"
                        payload.update(stub.finish_override)
                        self._event(payload)
                    return
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _event(self, payload):
                self.wfile.write(("data: " + json.dumps(payload) + "\n\n").encode())
                self.wfile.flush()

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                raw = json.loads(self.rfile.read(length) or b"{}")
                if self.path.endswith("/stop"):
                    task_id = self.path.split("/")[-2]
                    stub.stops.append(task_id)
                    return self._reply({"result": "success"}, status=stub.stop_status)
                stub.calls.append(raw)
                stub.paths.append(self.path)
                if stub.fail:
                    return self._reply({"message": "boom"}, status=500)
                run_id = "run-" + str(len(stub.calls))
                selected = (
                    self.path.split("/")[-2] if self.path != "/v1/workflows/run" else stub.latest_workflow_id
                )
                self.selected_workflow = selected
                if raw.get("response_mode") == "streaming":
                    self.streaming = True
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    if stub.before_started:
                        stub.before_started()
                    event = {
                        "event": "workflow_started",
                        "task_id": "task-" + run_id,
                        "workflow_run_id": run_id,
                        "data": {"id": run_id, "workflow_id": selected},
                    }
                    event.update(stub.identity_override)
                    self._event(event)
                inputs = raw.get("inputs") or {}
                token = inputs.get("data_grant") or ""
                stub.token_seen.append(token)
                if stub.skip_callback:
                    # "图没调取数端点"这一种：不回调网关，直接给出一个形状合法的快照。
                    return self._reply(
                        {
                            "task_id": "task-" + run_id,
                            "workflow_run_id": run_id,
                            "data": {
                                "id": run_id,
                                "workflow_id": self.selected_workflow,
                                "status": "succeeded",
                                "outputs": {"answer": "ok", "snapshot": stub.fake_snapshot},
                            },
                        }
                    )
                # **证据点**：桩要用这个 token 自己去网关取数，成功与否决定 run 的结果。
                import urllib.error
                import urllib.request

                request = urllib.request.Request(
                    f"{stub.gateway_base}/v1/internal/charging-status/dify-read",
                    data=b"",
                    method="POST",
                    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                )
                try:
                    with urllib.request.urlopen(request, timeout=20) as response:
                        snapshot = json.loads(response.read().decode())
                    status = response.status
                except urllib.error.HTTPError as exc:
                    snapshot = {"error": exc.code, "body": exc.read().decode()[:200]}
                    status = exc.code
                except Exception as exc:  # noqa: BLE001
                    snapshot, status = {"error": type(exc).__name__}, 0
                if status != 200:
                    return self._reply(
                        {
                            "task_id": "task-" + run_id,
                            "workflow_run_id": run_id,
                            "data": {
                                "id": run_id,
                                "workflow_id": self.selected_workflow,
                                "status": "failed",
                                "outputs": {},
                            },
                        }
                    )
                stub.runs[run_id] = snapshot
                if stub.after_callback is not None:
                    stub.after_callback()
                if stub.snapshot_raw_text:
                    snapshot = stub.snapshot_raw_text
                elif stub.snapshot_as_text:
                    merged = {**snapshot, **stub.snapshot_extra} if isinstance(snapshot, dict) else snapshot
                    snapshot = json.dumps(merged, ensure_ascii=False)
                # **真 Dify 1.17.1 的 blocking 形状**：身份在外层、结果在 `data`。
                # 桩必须照抄这个两层形状 —— 桩把它拍平过一次，结果真链上取不到 task_id
                # 而单测全绿。
                return self._reply(
                    {
                        "task_id": "task-" + run_id,
                        "workflow_run_id": run_id,
                        "data": {
                            "id": run_id,
                            "workflow_id": self.selected_workflow,
                            "status": "succeeded",
                            "outputs": {"answer": "ok", "snapshot": snapshot},
                            "created_at": int(time.time()),
                        },
                    }
                )

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self._server.server_port}"

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()


@pytest.fixture()
def dify_stub():
    stub = _DifyStub()
    base = stub.start()
    try:
        yield stub, base
    finally:
        stub.stop()


# --------------------------------------------------------------------------
# 夹具：真 Gateway + Dify 路线绑定
# --------------------------------------------------------------------------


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
