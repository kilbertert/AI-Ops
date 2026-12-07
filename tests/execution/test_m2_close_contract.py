"""委托执行的契约级验收：授权、生命周期与放行时点。

这些用例**不启动任何编排平台或执行节点**：它们证明 Gateway 这一侧的判据 ——
身份、订单可见性、记录的原子领取与终态、放行前复核、以及缓存声明。
执行节点上「工具集合只剩一个受控工具」那一类证据不在本文件，也不由它冒充。

替身的纪律（ADR-0030）：订单替身按同一套身份判据回答，不会比真授权器更宽松；
平台替身只负责「让节点来领一次」，不代替节点、也不代替模型。

逐个用例的编号与验收场景的对应见 `qa-plan.md` 的 DEL-REC 一节。
"""

from __future__ import annotations

import hashlib
import json
import stat
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aiops_diagnostics.execution import agent_runs
from aiops_diagnostics.execution.agent_runs import (
    ISSUED,
    RUNNING,
    SUCCEEDED,
    AgentRunConfig,
    AgentRunStore,
)
from aiops_diagnostics.gateway.gateway_api import create_gateway_app
from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings
from aiops_diagnostics.gateway.gateway_store import GatewayStore
from aiops_diagnostics.identity.caller_auth import CallerAuthError
from aiops_diagnostics.identity.scope_context import DataScope, ScopeContext, SubjectRecord

NODE_A_TOKEN = "node-token-alpha-0123456789"
NODE_A2_TOKEN = "node-token-alpha-2-0123456789"
NODE_B_TOKEN = "node-token-beta-0123456789"
HEADERS = {"Authorization": "Bearer verified-token", "X-Business-Entry": "consumer"}
DELEGATED = "/v1/orders/{order}/charging-status/delegated"


# --------------------------------------------------------------------------
# 替身
# --------------------------------------------------------------------------


def _scope(c_user: str = "USER-A", *, delegated: bool = False, scope_type: str = "self") -> ScopeContext:
    subject = SubjectRecord(b_user_id="", c_user_id=c_user, tenant_id="TENANT-A")
    return ScopeContext.build(
        caller=subject,
        subject=subject,
        delegated=delegated,
        effective_tenant_id="TENANT-A",
        data_scope=DataScope(type=scope_type),
        roles=frozenset(),
        permissions=frozenset({"aiops:orders:read"}),
        resolved_at=datetime(2026, 10, 17, tzinfo=UTC),
    )


class Resolver:
    def __init__(self) -> None:
        self.scope = _scope()

    def resolve(self, token: str, *, required_scope: str, **kwargs):
        if token != "verified-token":
            raise CallerAuthError("invalid", code="caller_auth.invalid")
        return self.scope


class Orders:
    """与真授权器同一套判据：订单属于该主体的 C 端用户才可见。"""

    DEFAULT = {"ORDER-A": "USER-A", "ORDER-B": "USER-B", "ORDER-C": "USER-A"}

    def __init__(self) -> None:
        self.ownership = dict(self.DEFAULT)
        self.unavailable = False
        self.calls: list[tuple[str, str]] = []
        #: 只在第 N 次「允许」回调里执行一次，用来在**最后一次授权内部**制造交错（R2-1）。
        #: 用次数而不是「下一次」：领取路径上有两次授权（领取前的预检 + 放行前的终检），
        #: 只挂「下一次」会落在预检里 —— 测到的并不是放行判定本身。
        self.mutations_at: dict[int, Callable[[], None]] = {}
        self.allow_count = 0
        self.mutations: list[int] = []

    def can_access(self, context: ScopeContext, order_no: str) -> bool:
        self.calls.append((context.subject.c_user_id or "", order_no))
        if self.unavailable:
            raise CallerAuthError("unavailable", code="caller_auth.unavailable")
        allowed = (
            context.data_scope.type == "self" and self.ownership.get(order_no) == context.subject.c_user_id
        )
        if allowed:
            self.allow_count += 1
            action = self.mutations_at.pop(self.allow_count, None)
            if action is not None:
                action()
                self.mutations.append(self.allow_count)
        return allowed


class Runtime:
    def shutdown(self) -> None:
        pass


@contextmanager
def cpms_stub():
    """与真实上游同形的桩 CPMS：``code/data`` 信封，查无此单非零 code，正文带敏感字段。

    带敏感字段是刻意的：接口的字段裁剪必须在这里被证出来，而不是靠读代码相信。
    """
    state = {"calls": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args: object) -> None:
            pass

        def do_GET(self) -> None:  # noqa: N802
            prefix = "/charging-pile/chOrderInfo/chargingInfo/"
            order_no = self.path[len(prefix) :] if self.path.startswith(prefix) else ""
            payload = (
                {
                    "code": 0,
                    "msg": "success",
                    "data": {
                        "orderNo": order_no,
                        "status": "0",
                        "plateNo": "DO-NOT-LEAK",
                        "userId": "DO-NOT-LEAK",
                        "deviceId": "DO-NOT-LEAK",
                    },
                }
                if order_no in Orders.DEFAULT
                else {"code": 1, "msg": f"订单{order_no}不存在", "data": None, "ok": False}
            )
            if order_no in Orders.DEFAULT:
                state["calls"] += 1
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        state["base"] = f"http://127.0.0.1:{server.server_port}/charging-pile"
        yield state
    finally:
        server.shutdown()
        thread.join(timeout=5)


def _write_config(tmp_path: Path, *, node_token: str = NODE_A_TOKEN) -> Path:
    path = tmp_path / "agent-runs.json"
    path.write_text(
        json.dumps(
            {
                "environment": "env-a",
                "snail_base_url": "http://127.0.0.1:1",
                "snail_app_id": "aiops-alpha",
                "snail_app_token": "app-token-alpha",
                "snail_agent_id": 7,
                "snail_open_id": "open-id-alpha",
                "expected_node_id": "node-a1",
                "nodes": [
                    {
                        "node_id": "node-a1",
                        "environment": "env-a",
                        "token_sha256": hashlib.sha256(node_token.encode()).hexdigest(),
                    },
                    {
                        "node_id": "node-a2",
                        "environment": "env-a",
                        "token_sha256": hashlib.sha256(NODE_A2_TOKEN.encode()).hexdigest(),
                    },
                ],
            }
        )
    )
    path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    return path


def _app(tmp_path, *, monkeypatch, node_token: str = NODE_A_TOKEN, upstream_base: str = ""):
    config_file = _write_config(tmp_path, node_token=node_token)
    production = tmp_path / "production.env"
    production.write_text("# synthetic\n")
    settings = GatewayServerSettings(
        data_home=tmp_path,
        database_file=tmp_path / "gateway.db",
        server_config_file=production,
        charging_status_base_url=upstream_base or "http://127.0.0.1:1/charging-pile",
        execution_environment="env-a",
        agent_run_config_file=str(config_file),
    )
    resolver = Resolver()
    orders = Orders()
    app = create_gateway_app(
        settings=settings,
        store=GatewayStore(settings.database_file),
        runtime=Runtime(),
        caller_resolver=resolver,
        order_authorizer=orders,
    )
    return {
        "app": app,
        "client": TestClient(app),
        "orders": orders,
        "resolver": resolver,
        "store": AgentRunStore(tmp_path / "gateway.db"),
        "config": config_file,
    }


def _delegate(fixture, order: str = "ORDER-A", headers=None):
    # ``headers=None`` 必须保持「用默认头」；用 ``or`` 会把空 dict 变成默认头，
    # 于是「不带凭据」的负例其实带着凭据 —— 一个能让整组负例假通过的写法。
    return fixture["client"].post(
        DELEGATED.format(order=order), headers=HEADERS if headers is None else headers, json={}
    )


def _historical_run(fixture, order="ORDER-A"):
    """构造退役前已签发的运行；领取、授权与最终放行仍经过真实接口。"""
    settings = fixture["app"].state.gateway.settings
    from aiops_diagnostics.execution import execution_manifest

    manifest = execution_manifest.load(settings.execution_manifest_file)
    return (
        fixture["store"]
        .issue(
            scope=fixture["resolver"].scope,
            order_no=order,
            config=AgentRunConfig.load(fixture["config"]),
            gateway_version="test",
            expected_agent_version=manifest.identity if manifest is not None else None,
        )
        .run_id
    )


def _runs(tmp_path: Path) -> list[dict]:
    with AgentRunStore(tmp_path / "gateway.db")._connection() as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM agent_runs").fetchall()]


# --------------------------------------------------------------------------
# IC-02：不建授权、不调平台、不读业务
# --------------------------------------------------------------------------


def test_delegated_route_is_gone_but_direct_status_still_uses_order_authorization(tmp_path, monkeypatch):
    with cpms_stub() as upstream:
        f = _app(tmp_path, monkeypatch=monkeypatch, upstream_base=upstream["base"])
        for headers in ({}, HEADERS):
            assert _delegate(f, headers=headers).status_code == 404
        assert not _runs(tmp_path) and upstream["calls"] == 0
        direct = "/v1/orders/ORDER-A/charging-status"
        assert f["client"].get(direct).status_code == 401
        assert f["client"].get(direct, headers=HEADERS).status_code == 200
        assert upstream["calls"] == 1


# --------------------------------------------------------------------------
# IC-04 / IC-05：归属、并发、重试
# --------------------------------------------------------------------------


def test_ic05_two_threads_racing_to_claim_only_one_wins(tmp_path):
    config = AgentRunConfig.load(_write_config(tmp_path))
    store = AgentRunStore(tmp_path / "gateway.db")
    run = store.issue(scope=_scope(), order_no="ORDER-A", config=config, gateway_version="test")
    assert run.state == ISSUED
    results: list[bool] = []
    barrier = threading.Barrier(4)

    def claim() -> None:
        barrier.wait()
        results.append(store.claim(run.run_id))

    threads = [threading.Thread(target=claim) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == [False, False, False, True]
    assert store.get(run.run_id).state == RUNNING
    time.sleep(0.01)
    assert store.claim(run.run_id) is False


# --------------------------------------------------------------------------
# IC-06：过期、撤销、重启、配置纪律
# --------------------------------------------------------------------------


def test_ic06_restart_never_requeues_a_running_run(tmp_path, monkeypatch):
    fixture = _app(tmp_path, monkeypatch=monkeypatch)
    _historical_run(fixture)
    run_id = _runs(tmp_path)[0]["run_id"]
    assert fixture["store"].claim(run_id) is True
    reopened = AgentRunStore(tmp_path / "gateway.db")  # 新进程打开同一个库
    assert reopened.get(run_id).state == RUNNING
    assert reopened.claim(run_id) is False


def test_ic06_config_file_permissions_are_enforced(tmp_path):
    path = _write_config(tmp_path)
    path.chmod(0o644)
    with pytest.raises(agent_runs.AgentRunConfigError):
        AgentRunConfig.load(path)
    path.chmod(0o600)
    assert AgentRunConfig.load(path).environment == "env-a"


# --------------------------------------------------------------------------
# IC-10：执行位置来自认证，不来自自报
# --------------------------------------------------------------------------


def test_ic10_no_claim_means_no_success_evidence(tmp_path, monkeypatch):
    fixture = _app(tmp_path, monkeypatch=monkeypatch)
    _historical_run(fixture)
    run = fixture["store"].get(_runs(tmp_path)[0]["run_id"])
    assert run.state != SUCCEEDED
    assert run.actual_node_id is None and run.snapshot is None
    receipt = run.receipt()
    assert receipt["actual_node_id"] is None and receipt["result_sha256"] is None


# --------------------------------------------------------------------------
# 记录与配置的基本不变量
# --------------------------------------------------------------------------


def test_delegation_requires_charging_settings(tmp_path):
    settings = GatewayServerSettings(
        data_home=tmp_path,
        database_file=tmp_path / "gateway.db",
        server_config_file=tmp_path / "production.env",
        agent_run_config_file=str(_write_config(tmp_path)),
    )
    with pytest.raises(ValueError):
        settings.validate()
