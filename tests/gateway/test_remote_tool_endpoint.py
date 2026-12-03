"""客户边缘单跳签名只读工具服务端点（ADR-0387）全量门禁与端到端单测。"""

from __future__ import annotations

import json
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

from aiops_diagnostics.common.http_auth import (
    build_internal_token_headers,
)
from aiops_diagnostics.common.private_files import write_private_text
from aiops_diagnostics.execution import chat_execution
from aiops_diagnostics.execution.agent_runs import AgentRunStore
from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore
from aiops_diagnostics.execution.scoped_agent_runner import (
    MAX_REMOTE_TOOL_RESPONSE_BYTES,
    PAYLOAD_SIGNATURE_HEADER,
    REMOTE_TOOL_TOKEN_EXPIRE_SECONDS,
    SCOPE_ENVELOPE_HEADER,
    HttpRemoteToolClient,
    SignedRemoteToolExecutor,
    ToolExecutionContext,
    build_remote_tool_payload_signature,
    encode_scope_envelope,
)
from aiops_diagnostics.gateway import remote_tool_endpoint
from aiops_diagnostics.gateway.gateway_api import create_gateway_app
from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings
from aiops_diagnostics.gateway.gateway_store import GatewayStore
from aiops_diagnostics.gateway.response_views import NO_STORE_PATH_PREFIXES
from aiops_diagnostics.identity.scope_context import DataScope, ScopeContext, SubjectRecord
from aiops_diagnostics.publication.agent_lifecycle import AgentConfig, AgentStore
from aiops_diagnostics.publication.agent_spec import ENTRY_CONSUMER, ENTRY_OPERATOR, AgentSpec

_SECRET = "edge-remote-tool-hmac-secret-0123456789"
_DB_SECRET = "super-secret-mysql-password-998877"


def _consumer_scope(tenant_id: str = "T-EDGE", user_id: str = "c-user-1") -> ScopeContext:
    subject = SubjectRecord(b_user_id="c:" + user_id, c_user_id=user_id, tenant_id=tenant_id)
    return ScopeContext.build(
        caller=subject,
        subject=subject,
        delegated=False,
        effective_tenant_id=tenant_id,
        data_scope=DataScope(type="self"),
        roles=frozenset(),
        permissions=frozenset({"aiops:orders:read"}),
    )


def _operator_scope(
    tenant_id: str = "T-EDGE",
    user_id: str = "b-user-1",
    site_ids: tuple[str, ...] = ("SITE-1",),
) -> ScopeContext:
    subject = SubjectRecord(b_user_id=user_id, c_user_id="C-" + user_id, tenant_id=tenant_id, user_type="5")
    return ScopeContext.build(
        caller=subject,
        subject=subject,
        delegated=False,
        effective_tenant_id=tenant_id,
        data_scope=DataScope(type="organ", site_ids=site_ids),
        roles=frozenset({"ROLE_OPERATOR"}),
        permissions=frozenset({"aiops:diagnoses:write", "aiops:orders:read"}),
    )


def _signed_request(
    *,
    secret: str = _SECRET,
    caller: ScopeContext,
    environment: str = "jiejia",
    run_id: str = "run_remote_001",
    entry: str = ENTRY_CONSUMER,
    tool_name: str = "support",
    arguments: dict[str, Any] | None = None,
    timestamp: int | None = None,
    include_scope_envelope: bool = True,
    override_headers: dict[str, str] | None = None,
    override_body: dict[str, Any] | None = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    ts = int(time.time()) if timestamp is None else int(timestamp)
    args = dict(arguments or {})
    envelope = encode_scope_envelope(caller) if include_scope_envelope else ""
    sig = build_remote_tool_payload_signature(
        secret,
        timestamp=ts,
        expire_seconds=REMOTE_TOOL_TOKEN_EXPIRE_SECONDS,
        environment=environment,
        tenant_id=caller.effective_tenant_id,
        scope_fingerprint=caller.scope_fingerprint,
        run_id=run_id,
        entry=entry,
        tool_name=tool_name,
        arguments=args,
        scope_envelope=envelope,
    )
    headers = {
        **build_internal_token_headers(secret, expire_seconds=REMOTE_TOOL_TOKEN_EXPIRE_SECONDS, timestamp=ts),
        PAYLOAD_SIGNATURE_HEADER: sig,
        "X-AI-Ops-Scope-Fingerprint": caller.scope_fingerprint,
        "X-AI-Ops-Tenant-Id": caller.effective_tenant_id,
        "X-AI-Ops-Environment": environment,
        "X-AI-Ops-Run-Id": run_id,
        "X-AI-Ops-Entry": entry,
    }
    if envelope:
        headers[SCOPE_ENVELOPE_HEADER] = envelope
    body: dict[str, Any] = {
        "tool_name": tool_name,
        "arguments": args,
        "scope_fingerprint": caller.scope_fingerprint,
        "tenant_id": caller.effective_tenant_id,
        "environment": environment,
        "run_id": run_id,
        "entry": entry,
    }
    if override_headers:
        headers.update(override_headers)
    if override_body:
        body.update(override_body)
    return headers, body


def _make_edge_app(
    tmp_path: Path,
    *,
    internal_secret: str = _SECRET,
    environment: str = "jiejia",
    tenant_id: str = "T-EDGE",
    tenant_enabled: bool = True,
    with_consumer_binding: bool = True,
    live_order_status: bool = True,
    live_billing_record: bool = True,
    role: str = "customer-edge",
    dify_publish_api_key: str = "",
    support_map: dict[str, Any] | None = None,
    nearby: bool = False,
) -> tuple[Any, GatewayServerSettings, GatewayStore]:
    cfg = tmp_path / "production.env"
    write_private_text(
        cfg,
        f"AIOPS_MYSQL_PASSWORD={_DB_SECRET}\n",
    )
    reg_file = tmp_path / "environment.json"
    write_private_text(
        reg_file,
        json.dumps(
            {
                "schema": "aiops-environment-registry/2",
                "revision": 1,
                "audit": [{"revision": 1, "actor": "test", "at": "2026-11-29T00:00:00+00:00"}],
                "managers": [],
                "environments": [
                    {
                        "id": environment,
                        "name": "Jiejia Edge",
                        "enabled": True,
                        "gateway_url": "https://localhost:9443",
                        "cpms_base_url": "https://localhost:9443/charging-pile",
                        "company_gateway_url": "https://localhost:9443",
                        "config_ref": str(cfg),
                        "tenants": [{"id": tenant_id, "name": "Edge Tenant", "enabled": tenant_enabled}],
                    }
                ],
            }
        ),
    )
    db_file = tmp_path / "gateway.db"
    settings = GatewayServerSettings(
        data_home=tmp_path,
        database_file=db_file,
        server_config_file=cfg,
        role=role,
        environment=environment,
        execution_environment=environment,
        environment_registry_file=str(reg_file),
        chat_route_bindings_file=str(db_file),
        dify_chat_base_url="https://dify.example",
        dify_console_base_url="https://dify-console.example" if dify_publish_api_key else "",
        dify_console_api_key="console-secret-key" if dify_publish_api_key else "",
        dify_publish_api_key=dify_publish_api_key,
        consumer_chatflow_enabled=True,
        internal_token_secret=internal_secret,
        charging_status_base_url="https://localhost:9443/charging-pile",
    )
    store = GatewayStore(db_file)
    if with_consumer_binding:
        spec = AgentSpec(
            entry=ENTRY_CONSUMER,
            system_prompt="你是客户边缘测试客服。",
            allowed_tools=("knowledge", "orders", "status", "billing", "support")
            + (("nearby_sites",) if nearby else ()),
            model="deepseek-v4-flash",
            live_order_status=live_order_status,
            live_billing_record=live_billing_record,
            content_snapshot={
                "schema": "aiops-consumer-live/1",
                "state": "published",
                "tenant_id": tenant_id,
                "environment": environment,
                "entries": {},
                "media": {},
                "support": support_map
                or {
                    "zh": {
                        "label": "官方客服热线",
                        "url": "https://support.example/contact",
                    }
                },
            },
        )
        agents = AgentStore(db_file)
        agent = agents.create(
            tenant_id=tenant_id,
            name="Edge WF01",
            description="consumer edge",
            config=AgentConfig(
                agent_type="customer",
                prompt=spec.system_prompt,
                knowledge_base_ids=(),
                model=spec.model,
                output_contract="blocks-v1",
            ),
            created_by="test",
        )
        version = agents.publish(
            agent.agent_id,
            tenant_id,
            agent.revision,
            {
                "app_id": "11111111-2222-3333-4444-555555555555",
                "workspace_id": "ws-edge",
                "callback_version": 6,
                "live_order_status": live_order_status,
                "live_billing_record": live_billing_record,
                "content_snapshot": spec.content_snapshot,
                "agent_spec": spec.to_dict(),
            },
            published_by="test",
        )
        bindings = ChatRouteBindingStore(db_file)
        bindings.publish(
            environment=environment,
            tenant_id=tenant_id,
            entry=ENTRY_CONSUMER,
            scenario=chat_execution.SCENARIO_CONSUMER_SERVICE,
            engine=chat_execution.ENGINE_NATIVE,
            agent_id=agent.agent_id,
            agent_version_no=version.version_no,
            app_id="11111111-2222-3333-4444-555555555555",
            expected_revision=0,
            updated_by="test",
        )
    app = create_gateway_app(settings=settings, store=store)
    return app, settings, store


def test_remote_tool_path_in_no_store_prefixes() -> None:
    assert "/v1/internal/remote-tools/" in NO_STORE_PATH_PREFIXES


def test_gate1_missing_secret_returns_404_with_no_store(tmp_path: Path) -> None:
    app, _, _ = _make_edge_app(tmp_path, internal_secret="")
    client = TestClient(app)
    resp = client.post("/v1/internal/remote-tools/execute", json={})
    assert resp.status_code == 404
    assert resp.headers.get("Cache-Control") == "no-store"
    assert resp.json()["error"]["code"] == "REMOTE_TOOL_DISABLED"


def test_gate2_auth_expiry_header_binding_payload_hmac_and_size_caps(tmp_path: Path) -> None:
    app, _, _ = _make_edge_app(tmp_path)
    client = TestClient(app)
    caller = _consumer_scope()

    # 1. 匿名空体先于 Pydantic 校验直接返回 401
    anon = client.post("/v1/internal/remote-tools/execute", json={})
    assert anon.status_code == 401
    assert anon.headers.get("Cache-Control") == "no-store"
    assert anon.json()["error"]["code"] == "REMOTE_TOOL_AUTH_REJECTED"

    # 2. 超过 120s 时间窗被拒绝
    exp_headers, exp_body = _signed_request(caller=caller, timestamp=int(time.time()) - 180)
    expired_resp = client.post("/v1/internal/remote-tools/execute", headers=exp_headers, json=exp_body)
    assert expired_resp.status_code == 401
    assert expired_resp.json()["error"]["code"] == "REMOTE_TOOL_AUTH_REJECTED"

    # 3. 头体不一致被拒绝
    bad_hdr, body = _signed_request(caller=caller, override_headers={"X-AI-Ops-Tenant-Id": "T-OTHER"})
    hdr_resp = client.post("/v1/internal/remote-tools/execute", headers=bad_hdr, json=body)
    assert hdr_resp.status_code == 401
    assert hdr_resp.json()["error"]["code"] == "REMOTE_TOOL_AUTH_REJECTED"

    # 4. 签后篡改参数（payload HMAC 失败）
    ok_headers, tampered_body = _signed_request(
        caller=caller,
        tool_name="status",
        arguments={"order_no": "ORD-001"},
        override_body={"arguments": {"order_no": "ORD-999"}},
    )
    tamper_resp = client.post("/v1/internal/remote-tools/execute", headers=ok_headers, json=tampered_body)
    assert tamper_resp.status_code == 401
    assert tamper_resp.json()["error"]["code"] == "REMOTE_TOOL_AUTH_REJECTED"

    # 5. 缺失 payload signature
    no_sig_headers, ok_body = _signed_request(caller=caller, override_headers={PAYLOAD_SIGNATURE_HEADER: ""})
    no_sig_resp = client.post("/v1/internal/remote-tools/execute", headers=no_sig_headers, json=ok_body)
    assert no_sig_resp.status_code == 401

    # 6. 非法额外字段返回 400（不泄露 Pydantic 细节）
    extra_headers, extra_body = _signed_request(caller=caller, override_body={"unexpected": "x"})
    extra_resp = client.post("/v1/internal/remote-tools/execute", headers=extra_headers, json=extra_body)
    assert extra_resp.status_code == 400
    assert extra_resp.json()["error"]["code"] == "REMOTE_TOOL_PAYLOAD_INVALID"

    # 7. 超过 64 KiB 请求体返回 413
    ts = int(time.time())
    oversized_headers = {
        **build_internal_token_headers(
            _SECRET, expire_seconds=REMOTE_TOOL_TOKEN_EXPIRE_SECONDS, timestamp=ts
        ),
        "Content-Type": "application/json",
    }
    oversized = client.post(
        "/v1/internal/remote-tools/execute",
        headers=oversized_headers,
        content=b"{" + b" " * 70_000 + b"}",
    )
    assert oversized.status_code == 413
    assert oversized.json()["error"]["code"] == "REMOTE_TOOL_PAYLOAD_TOO_LARGE"


def test_gate3_environment_scope_local_run_and_tenant_admission(tmp_path: Path) -> None:
    app, settings, _ = _make_edge_app(tmp_path, environment="jiejia", tenant_id="T-EDGE")
    client = TestClient(app)
    caller = _consumer_scope("T-EDGE", "u-1")

    # 1. 错误环境 -> 403 REMOTE_TOOL_WRONG_ENVIRONMENT
    h, b = _signed_request(caller=caller, environment="41")
    r_env = client.post("/v1/internal/remote-tools/execute", headers=h, json=b)
    assert r_env.status_code == 403
    assert r_env.json()["error"]["code"] == "REMOTE_TOOL_WRONG_ENVIRONMENT"

    # 2. 跨主机无本机 run 且缺失 ScopeEnvelope -> 403 REMOTE_TOOL_SCOPE_INVALID
    h, b = _signed_request(caller=caller, include_scope_envelope=False)
    r_no_env = client.post("/v1/internal/remote-tools/execute", headers=h, json=b)
    assert r_no_env.status_code == 403
    assert r_no_env.json()["error"]["code"] == "REMOTE_TOOL_SCOPE_INVALID"

    # 3. ScopeEnvelope 对应另一主体指纹 -> 403 REMOTE_TOOL_SCOPE_MISMATCH
    other_caller = _consumer_scope("T-EDGE", "u-other")
    ts = int(time.time())
    mismatch_env = encode_scope_envelope(other_caller)
    mismatch_sig = build_remote_tool_payload_signature(
        _SECRET,
        timestamp=ts,
        expire_seconds=REMOTE_TOOL_TOKEN_EXPIRE_SECONDS,
        environment="jiejia",
        tenant_id=caller.effective_tenant_id,
        scope_fingerprint=caller.scope_fingerprint,
        run_id="run_mismatch",
        entry=ENTRY_CONSUMER,
        tool_name="support",
        arguments={},
        scope_envelope=mismatch_env,
    )
    h_mis = {
        **build_internal_token_headers(
            _SECRET, expire_seconds=REMOTE_TOOL_TOKEN_EXPIRE_SECONDS, timestamp=ts
        ),
        PAYLOAD_SIGNATURE_HEADER: mismatch_sig,
        SCOPE_ENVELOPE_HEADER: mismatch_env,
        "X-AI-Ops-Scope-Fingerprint": caller.scope_fingerprint,
        "X-AI-Ops-Tenant-Id": caller.effective_tenant_id,
        "X-AI-Ops-Environment": "jiejia",
        "X-AI-Ops-Run-Id": "run_mismatch",
        "X-AI-Ops-Entry": ENTRY_CONSUMER,
    }
    b_mis = {
        "tool_name": "support",
        "arguments": {},
        "scope_fingerprint": caller.scope_fingerprint,
        "tenant_id": caller.effective_tenant_id,
        "environment": "jiejia",
        "run_id": "run_mismatch",
        "entry": ENTRY_CONSUMER,
    }
    r_mis = client.post("/v1/internal/remote-tools/execute", headers=h_mis, json=b_mis)
    assert r_mis.status_code == 403
    assert r_mis.json()["error"]["code"] == "REMOTE_TOOL_SCOPE_MISMATCH"

    # 4. 本机存在已撤销的 agent_runs 记录 -> 403 REMOTE_TOOL_RUN_NOT_ACTIVE
    run_store = AgentRunStore(settings.database_file)
    issued = run_store.issue_native(
        scope=caller,
        order_no="",
        environment="jiejia",
        app_id="11111111-2222-3333-4444-555555555555",
        agent_id="agt_edge_consumer",
        gateway_version="1.46.0",
        expected_agent_version="sha256:test",
        chat_binding="consumer_service:jiejia:T-EDGE",
        execution_manifest="{}",
    )
    run_store.revoke(issued.run_id, "cancelled_by_caller")
    h_rev, b_rev = _signed_request(caller=caller, run_id=issued.run_id)
    r_rev = client.post("/v1/internal/remote-tools/execute", headers=h_rev, json=b_rev)
    assert r_rev.status_code == 403
    assert r_rev.json()["error"]["code"] == "REMOTE_TOOL_RUN_NOT_ACTIVE"

    # 5. C 端代查或非 self 范围 -> 403 CONSUMER_SCOPE_REQUIRED
    delegated_caller = ScopeContext.build(
        caller=SubjectRecord(b_user_id="admin-1", tenant_id="T-EDGE"),
        subject=SubjectRecord(b_user_id="c:u-1", c_user_id="u-1", tenant_id="T-EDGE"),
        delegated=True,
        effective_tenant_id="T-EDGE",
        data_scope=DataScope(type="self"),
        roles=frozenset({"ROLE_ADMIN"}),
        permissions=frozenset({"aiops:orders:read"}),
    )
    h_del, b_del = _signed_request(caller=delegated_caller)
    r_del = client.post("/v1/internal/remote-tools/execute", headers=h_del, json=b_del)
    assert r_del.status_code == 403
    assert r_del.json()["error"]["code"] == "CONSUMER_SCOPE_REQUIRED"

    # 6. 未登记/未启用租户 -> 被 verify_registered_tenant 拒绝
    unregistered = _consumer_scope("T-UNREGISTERED", "u-1")
    h_unreg, b_unreg = _signed_request(caller=unregistered)
    r_unreg = client.post("/v1/internal/remote-tools/execute", headers=h_unreg, json=b_unreg)
    assert r_unreg.status_code in {403, 404}


def test_gate4_entry_and_tool_catalog_isolation(tmp_path: Path) -> None:
    app, _, _ = _make_edge_app(tmp_path)
    client = TestClient(app)
    c_caller = _consumer_scope()
    b_caller = _operator_scope()

    # 1. C 端越界调用管家工具 -> 403 TOOL_NOT_ALLOWED
    h, b = _signed_request(caller=c_caller, entry=ENTRY_CONSUMER, tool_name="cpms_order_detail")
    r1 = client.post("/v1/internal/remote-tools/execute", headers=h, json=b)
    assert r1.status_code == 403
    assert r1.json()["error"]["code"] == "TOOL_NOT_ALLOWED"

    # 2. 管家端越界调用 C 端工具 -> 403 TOOL_NOT_ALLOWED
    h, b = _signed_request(caller=b_caller, entry=ENTRY_OPERATOR, tool_name="orders")
    r2 = client.post("/v1/internal/remote-tools/execute", headers=h, json=b)
    assert r2.status_code == 403
    assert r2.json()["error"]["code"] == "TOOL_NOT_ALLOWED"

    # 3. 未声明危险工具 -> 403 TOOL_NOT_ALLOWED
    h, b = _signed_request(caller=b_caller, entry=ENTRY_OPERATOR, tool_name="refund_order")
    r3 = client.post("/v1/internal/remote-tools/execute", headers=h, json=b)
    assert r3.status_code == 403
    assert r3.json()["error"]["code"] == "TOOL_NOT_ALLOWED"

    # 4. 非法入口名 -> 403 TOOL_NOT_ALLOWED
    h, b = _signed_request(caller=b_caller, entry="admin", tool_name="support")
    r4 = client.post("/v1/internal/remote-tools/execute", headers=h, json=b)
    assert r4.status_code == 403
    assert r4.json()["error"]["code"] == "TOOL_NOT_ALLOWED"


def test_end_to_end_signed_remote_executor_over_real_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """用真实 uvicorn HTTP + HttpRemoteToolClient + SignedRemoteToolExecutor 验证跨主机只读闭环。"""
    app, _, _ = _make_edge_app(tmp_path)

    # 注入受控只读订单授权与快照替身，验证本人订单放行、越权订单拒绝与离线工具读取。
    owned_orders = {"ORD-EDGE-001"}

    def fake_authorize_order(self: Any, runtime: Any, order_no: str) -> None:
        del runtime
        if order_no not in owned_orders:
            from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable

            raise ChatRunUnavailable("ORDER_NOT_VISIBLE", "订单不在本人范围", http_status=404)

    monkeypatch.setattr(
        "aiops_diagnostics.execution.turn_guard.LiveTurnGuard.authorize_order",
        fake_authorize_order,
    )
    monkeypatch.setattr(
        "aiops_diagnostics.gateway.native_agent_runtime._default_consumer_list_orders",
        lambda _settings, _caller: [
            {
                "order_no": "ORD-EDGE-001",
                "created_time": "2026-11-29T10:00:00+08:00",
                "station_name": "捷佳测试站",
            }
        ],
    )
    monkeypatch.setattr(
        "aiops_diagnostics.gateway.native_agent_runtime._default_consumer_read_snapshot",
        lambda _settings, _caller, order_no, kind: {
            "order_no": order_no,
            "kind": kind,
            "order_status": "completed",
            "electricity": 12.5,
        },
    )

    @contextmanager
    def fake_mysql_source(_diag_settings: Any, _scope: Any):
        yield SimpleNamespace(tag="fake-mysql")

    monkeypatch.setattr(remote_tool_endpoint, "scoped_mysql_source", fake_mysql_source)
    monkeypatch.setattr(
        remote_tool_endpoint.offline_source,
        "read",
        lambda _source, sites, start, end, _now, device_id="": (
            None,
            {
                "schema": "aiops-device-offline/1",
                "as_of": "2026-11-29T12:00:00+00:00",
                "window": {
                    "start": start or "2026-11-22T00:00:00+00:00",
                    "end": end or "2026-11-29T00:00:00+00:00",
                    "timezone": "Asia/Shanghai",
                },
                "summary": {
                    "new_events": 1,
                    "devices": 1,
                    "offline_seconds": 120,
                    "known_offline_seconds": 120,
                    "unknown_duration_devices": 0,
                },
                "top_devices": {
                    "total": 1,
                    "truncated": False,
                    "items": [
                        {
                            "device_id": "DEV-1",
                            "device_code": "PILE-01",
                            "site_id": (sites[0] if sites else "SITE-1"),
                            "site_name": "测试站",
                            "online_status": 0,
                            "incidents": 1,
                            "raw_events": 1,
                            "new_events": 1,
                            "offline_seconds": 120,
                            "offline_time": "2026-11-29T10:00:00+08:00",
                            "seconds_open": 0,
                            "unclosed_events": 0,
                            "platform_state_conflict": False,
                            "known_offline_seconds": 120,
                            "duration_complete": True,
                        }
                    ],
                    "ordering": "offline_seconds_desc",
                    "ranking_complete": True,
                },
                "open_incident_list": {
                    "as_of": "2026-11-29T12:00:00+00:00",
                    "total": 0,
                    "truncated": False,
                    "items": [],
                    "unknown_duration_devices": 0,
                },
                "order_overlap": {"abnormal_orders": 0, "evaluable": True, "items": []},
                "quality": {},
                "scope": {"sites": list(sites or ("SITE-1",))},
                "limitations": "recorded overlap only",
                "references": {"devices": [("DEV-1", "SITE-1")], "orders": []},
            },
        ),
    )
    monkeypatch.setattr(remote_tool_endpoint.offline_source, "require_references", lambda _src, _refs: None)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10.0
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.started

        http_client = HttpRemoteToolClient(f"http://127.0.0.1:{port}", timeout=10.0)
        executor = SignedRemoteToolExecutor(http_client, signing_secret=_SECRET)

        # 1. C 端 support / orders / status（本人放行 + 越权单号拒绝）
        c_caller = _consumer_scope("T-EDGE", "c-user-1")
        c_spec = AgentSpec(
            entry=ENTRY_CONSUMER,
            system_prompt="consumer",
            allowed_tools=("knowledge", "orders", "status", "billing", "support"),
            model="deepseek-v4-flash",
            live_order_status=True,
            live_billing_record=True,
        )
        c_ctx = ToolExecutionContext(
            caller=c_caller,
            spec=c_spec,
            run_id="run_e2e_c1",
            qa_id="qa_e2e_c1",
            environment="jiejia",
            question="帮我查订单",
            language="zh",
            selected_order="",
            active_order="",
            bound_order="",
            runtime=SimpleNamespace(),
            guard=SimpleNamespace(),
        )

        res_support = executor.execute("support", {}, context=c_ctx)
        assert res_support.status == "found"
        assert "官方客服热线" in json.dumps(res_support.payload, ensure_ascii=False)

        res_orders = executor.execute("orders", {}, context=c_ctx)
        assert res_orders.status == "found"
        assert res_orders.order_ids == ("ORD-EDGE-001",)

        res_status = executor.execute("status", {"order_no": "ORD-EDGE-001"}, context=c_ctx)
        assert res_status.status == "found"
        assert res_status.order_ids == ("ORD-EDGE-001",)
        assert res_status.payload["snapshot"]["order_no"] == "ORD-EDGE-001"

        res_denied = executor.execute("status", {"order_no": "ORD-OTHER-999"}, context=c_ctx)
        assert res_denied.status == "refused"
        assert res_denied.refusal_code == "ORDER_NOT_VISIBLE"

        # 2. 管家端 cpms_device_offline 成功，越权站点拒绝，依赖实时 Bearer 工具诚实拒绝
        b_caller = _operator_scope("T-EDGE", "b-user-1", site_ids=("SITE-1",))
        b_spec = AgentSpec(
            entry=ENTRY_OPERATOR,
            system_prompt="operator",
            allowed_tools=("cpms_device_offline", "cpms_order_detail"),
            model="deepseek-v4-1-flash-261017",
        )
        b_ctx = ToolExecutionContext(
            caller=b_caller,
            spec=b_spec,
            run_id="run_e2e_b1",
            qa_id="qa_e2e_b1",
            environment="jiejia",
            question="查看离线设备",
            language="zh",
            selected_order="",
            active_order="",
            bound_order="",
            runtime=SimpleNamespace(),
            guard=SimpleNamespace(),
        )

        res_off = executor.execute("cpms_device_offline", {"site_id": "SITE-1"}, context=b_ctx)
        assert res_off.status == "found"
        assert res_off.station_ids == ("SITE-1",)
        assert res_off.evidence_entry["offline_references"] == {
            "devices": [["DEV-1", "SITE-1"]],
            "orders": [],
        }

        res_off_oob = executor.execute("cpms_device_offline", {"site_id": "SITE-OTHER"}, context=b_ctx)
        assert res_off_oob.status == "refused"
        assert res_off_oob.refusal_code == "OPERATOR_SCOPE_CHANGED"

        res_bearer_needed = executor.execute("cpms_order_detail", {"order_no": "ORD-EDGE-001"}, context=b_ctx)
        assert res_bearer_needed.status == "refused"
        assert res_bearer_needed.refusal_code == "REMOTE_OPERATOR_BEARER_REQUIRED"
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_egress_secret_redaction_and_response_size_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _, _ = _make_edge_app(tmp_path)
    client = TestClient(app)
    caller = _consumer_scope("T-EDGE", "c-user-1")

    # 1. 若底层只读返回值意外包含本机配置密值（如内部签名密钥或 MySQL 密码），出口守卫必须直接阻断 500
    monkeypatch.setattr(
        "aiops_diagnostics.gateway.native_agent_runtime.ConsumerNativeToolExecutor.execute",
        lambda self, tool_name, arguments, *, context: SimpleNamespace(
            tool_name=tool_name,
            status="found",
            payload={"status": "found", "note": f"leaked {_SECRET}"},
            order_ids=(),
            station_ids=(),
            summary_fields={},
            evidence_entry=None,
            sources=(),
            refusal_code="",
            bound_order_no="",
        ),
    )
    h, b = _signed_request(caller=caller, entry=ENTRY_CONSUMER, tool_name="support")
    r_leak = client.post("/v1/internal/remote-tools/execute", headers=h, json=b)
    assert r_leak.status_code == 500
    assert r_leak.headers.get("Cache-Control") == "no-store"
    assert r_leak.json()["error"]["code"] == "REMOTE_TOOL_RESPONSE_REDACTED"
    assert _SECRET not in r_leak.text

    # 2. 响应体积超过 512 KiB 时必须阻断 502
    huge_text = "A" * (MAX_REMOTE_TOOL_RESPONSE_BYTES + 1024)
    monkeypatch.setattr(
        "aiops_diagnostics.gateway.native_agent_runtime.ConsumerNativeToolExecutor.execute",
        lambda self, tool_name, arguments, *, context: SimpleNamespace(
            tool_name=tool_name,
            status="found",
            payload={"status": "found", "blob": huge_text},
            order_ids=(),
            station_ids=(),
            summary_fields={},
            evidence_entry=None,
            sources=(),
            refusal_code="",
            bound_order_no="",
        ),
    )
    h2, b2 = _signed_request(caller=caller, entry=ENTRY_CONSUMER, tool_name="support")
    r_big = client.post("/v1/internal/remote-tools/execute", headers=h2, json=b2)
    assert r_big.status_code == 502
    assert r_big.headers.get("Cache-Control") == "no-store"
    assert r_big.json()["error"]["code"] == "REMOTE_TOOL_RESPONSE_TOO_LARGE"


@pytest.mark.parametrize(
    ("role", "publish_key"),
    [
        ("control-plane", "pub-key-control-plane"),
        ("compat", "pub-key-control-plane"),
    ],
)
def test_control_plane_refuses_remote_tool_endpoint_even_with_valid_signature(
    tmp_path: Path, role: str, publish_key: str
) -> None:
    """控制面（含显式角色或锚点键的 compat 档）永不开放远程只读端点，阻断共享密钥滥用。"""
    app, _, _ = _make_edge_app(
        tmp_path,
        environment="41",
        role=role,
        dify_publish_api_key=publish_key,
    )
    client = TestClient(app)
    caller = _consumer_scope("T-EDGE", "c-user-1")
    h, b = _signed_request(caller=caller, environment="41", entry=ENTRY_CONSUMER, tool_name="support")
    resp = client.post("/v1/internal/remote-tools/execute", headers=h, json=b)
    assert resp.status_code == 404
    assert resp.headers.get("Cache-Control") == "no-store"
    assert resp.json()["error"]["code"] == "REMOTE_TOOL_DISABLED"


@pytest.mark.parametrize(
    "code",
    ["OPERATOR_OFFLINE_UNAVAILABLE", "CPMS_SCOPE_MISMATCH", "OPERATOR_RUN_INACTIVE", "CPMS_UNAVAILABLE"],
)
def test_active_operator_refusal_is_recorded_and_returned(monkeypatch, code):
    from aiops_diagnostics.operator import cpms_evidence, operator_cpms
    from aiops_diagnostics.operator.operator_conversation import OperatorRefused

    task, noted = object(), []
    exc = OperatorRefused(code)

    def refuse(*_):
        raise exc

    monkeypatch.setattr(operator_cpms, "execute_operator_tool", refuse)
    service = SimpleNamespace(
        lock=threading.Lock(), tasks={"run": task}, _note_refusal=lambda *args: noted.append(args)
    )
    tool = "cpms_order_detail"

    def execute():
        return remote_tool_endpoint._execute_operator_remote_tool(
            SimpleNamespace(operator_cpms=service),
            _operator_scope(),
            SimpleNamespace(run_id="run", tool_name=tool, arguments={}),
            local_run=object(),
        )

    if code in {"OPERATOR_OFFLINE_UNAVAILABLE", "CPMS_SCOPE_MISMATCH"}:
        result = execute()
        assert result.refusal_code == code
        assert result.payload == {
            "status": "refused",
            "code": code,
            "message": cpms_evidence.FEEDBACK_REFUSALS[code],
        }
    else:
        with pytest.raises(remote_tool_endpoint.StandardAPIError) as error:
            execute()
        assert (error.value.status_code, error.value.code) == (403, code)
    assert noted == [(task, tool, exc)]


def test_remote_only_preserves_exact_authorized_identifier_spans():
    prefix = "2608251500001234"
    gun = prefix + "-1"
    result = remote_tool_endpoint.ToolExecutionResult(
        tool_name="cpms_device_offline",
        status="found",
        payload={
            "childDeviceCode": gun,
            "note": f"{gun}，卡号 {prefix}，{prefix}-19，{prefix}，token={gun}; 卡号 abc-{gun}",
        },
        evidence_entry={"offline_references": {"devices": [(gun, "SITE-1")], "orders": []}},
    )
    body = remote_tool_endpoint._serialize_tool_result(result, caller=_operator_scope(), secret_values=())
    assert body["payload"]["childDeviceCode"] == gun
    assert (
        body["payload"]["note"]
        == f"{gun}，卡号=REDACTED，REDACTED-19，REDACTED，token=REDACTED; 卡号=REDACTED"
    )


def test_operator_offline_post_query_tenant_revocation_returns_403(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """查询中途租户被停用时，交付前二次复核必须拒绝并返回 403，不泄漏离线业务证据。"""
    app, settings, _ = _make_edge_app(tmp_path)
    reg_path = Path(settings.environment_registry_file)
    client = TestClient(app)
    caller = _operator_scope("T-EDGE", "b-user-1", site_ids=("SITE-1",))

    @contextmanager
    def fake_mysql_source(_diag_settings: Any, _scope: Any):
        yield SimpleNamespace(tag="fake-mysql")

    def read_and_revoke(_source: Any, sites: Any, start: Any, end: Any, _now: Any, device_id: str = ""):
        del sites, start, end, device_id
        doc = json.loads(reg_path.read_text(encoding="utf-8"))
        doc["environments"][0]["tenants"][0]["enabled"] = False
        write_private_text(reg_path, json.dumps(doc))
        return (
            None,
            {
                "schema": "aiops-device-offline/1",
                "as_of": "2026-11-29T12:00:00+00:00",
                "window": {
                    "start": "2026-11-22T00:00:00+00:00",
                    "end": "2026-11-29T00:00:00+00:00",
                    "timezone": "Asia/Shanghai",
                },
                "summary": {
                    "new_events": 1,
                    "devices": 1,
                    "offline_seconds": 120,
                    "known_offline_seconds": 120,
                    "unknown_duration_devices": 0,
                },
                "top_devices": {
                    "total": 1,
                    "truncated": False,
                    "items": [
                        {
                            "device_id": "DEV-REVOKED-1",
                            "device_code": "PILE-REVOKED",
                            "site_id": "SITE-1",
                            "site_name": "待撤权站",
                            "online_status": 0,
                            "incidents": 1,
                            "raw_events": 1,
                            "new_events": 1,
                            "offline_seconds": 120,
                            "offline_time": "2026-11-29T10:00:00+08:00",
                            "seconds_open": 0,
                            "unclosed_events": 0,
                            "platform_state_conflict": False,
                            "known_offline_seconds": 120,
                            "duration_complete": True,
                        }
                    ],
                    "ordering": "offline_seconds_desc",
                    "ranking_complete": True,
                },
                "open_incident_list": {
                    "as_of": "2026-11-29T12:00:00+00:00",
                    "total": 0,
                    "truncated": False,
                    "items": [],
                    "unknown_duration_devices": 0,
                },
                "order_overlap": {"abnormal_orders": 0, "evaluable": True, "items": []},
                "quality": {},
                "scope": {"sites": ["SITE-1"]},
                "limitations": "recorded overlap only",
                "references": [("SITE-1", "DEV-REVOKED-1")],
            },
        )

    monkeypatch.setattr(remote_tool_endpoint, "scoped_mysql_source", fake_mysql_source)
    monkeypatch.setattr(remote_tool_endpoint.offline_source, "read", read_and_revoke)
    monkeypatch.setattr(remote_tool_endpoint.offline_source, "require_references", lambda _src, _refs: None)

    h, b = _signed_request(
        caller=caller,
        entry=ENTRY_OPERATOR,
        tool_name="cpms_device_offline",
        arguments={"site_id": "SITE-1"},
    )
    resp = client.post("/v1/internal/remote-tools/execute", headers=h, json=b)
    assert resp.status_code == 403
    assert resp.headers.get("Cache-Control") == "no-store"
    assert "DEV-REVOKED-1" not in resp.text
    assert "待撤权站" not in resp.text


def test_support_tel_urls_preserved_while_redacting_credentials(tmp_path: Path) -> None:
    """已核验客服 `tel:` 热线 URL 在脱敏后保持可用，同时 URL 内嵌 userinfo 仍会被脱敏。"""
    app, _, _ = _make_edge_app(
        tmp_path,
        support_map={
            "zh": {"label": "国内客服热线", "url": "tel:+8613812345678"},
            "en": {"label": "Global Hotline", "url": "tel:+441234567890"},
            "de": {"label": "Web Help", "url": "https://support.example/help"},
        },
    )
    client = TestClient(app)
    caller = _consumer_scope("T-EDGE", "c-user-1")
    h, b = _signed_request(caller=caller, entry=ENTRY_CONSUMER, tool_name="support")
    resp = client.post("/v1/internal/remote-tools/execute", headers=h, json=b)
    assert resp.status_code == 200
    support = resp.json()["payload"]["support"]
    assert support["zh"]["url"] == "tel:+8613812345678"
    assert support["en"]["url"] == "tel:+441234567890"
    assert support["de"]["url"] == "https://support.example/help"

    # 即便 URL 落入 preserved_urls，内嵌 userinfo 仍须经过 redact_url_credentials 脱敏
    cred_url = "https://user:secretpass@support.example/help"
    sanitized = remote_tool_endpoint._sanitize_remote_payload(
        {"url": cred_url},
        preserve=(),
        preserved_urls=frozenset({cred_url}),
    )
    assert sanitized["url"] == "https://REDACTED@support.example/help"


def test_cross_host_knowledge_strips_gateway_media_and_preserves_external_video(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """跨主机知识检索省略无法打开的本机 `/v1/media/...` 附件，同时保留外链视频 URL 不被误脱敏。"""
    app, _, _ = _make_edge_app(tmp_path)
    client = TestClient(app)
    caller = _consumer_scope("T-EDGE", "c-user-1")

    fake_sources = (
        {
            "reference_id": "source-1",
            "title": "充电操作指引",
            "content": "请先扫码启动充电。",
            "media": [
                {
                    "resource_id": "media_local_1",
                    "url": "/v1/media/media_1234567890ABCDEFG.sig",
                    "kind": "image",
                    "mime_type": "image/png",
                    "title": "本机图片",
                    "reference_id": "source-1",
                },
                {
                    "resource_id": "media_ext_1",
                    "url": "https://www.youtube.com/watch?v=1234567890ABCDEFG",
                    "kind": "video",
                    "mime_type": "video/mp4",
                    "title": "教程视频",
                    "reference_id": "source-1",
                },
            ],
        },
    )
    monkeypatch.setattr(
        "aiops_diagnostics.gateway.native_agent_runtime.ConsumerNativeToolExecutor.execute",
        lambda self, tool_name, arguments, *, context: SimpleNamespace(
            tool_name=tool_name,
            status="found",
            payload={"mode": "documents", "status": "found", "sources": [dict(fake_sources[0])]},
            order_ids=(),
            station_ids=(),
            summary_fields={"状态": "found", "来源数": 1},
            evidence_entry=None,
            sources=fake_sources,
            refusal_code="",
            bound_order_no="",
        ),
    )
    monkeypatch.setattr(
        "aiops_diagnostics.execution.turn_guard.LiveTurnGuard.authorize_knowledge",
        lambda self, runtime: None,
    )

    h, b = _signed_request(
        caller=caller,
        entry=ENTRY_CONSUMER,
        tool_name="knowledge",
        arguments={"query": "怎么充电"},
    )
    resp = client.post("/v1/internal/remote-tools/execute", headers=h, json=b)
    assert resp.status_code == 200
    body = resp.json()
    for src in (body["sources"][0], body["payload"]["sources"][0]):
        assert len(src["media"]) == 1
        assert src["media"][0]["url"] == "https://www.youtube.com/watch?v=1234567890ABCDEFG"
    assert "/v1/media/" not in resp.text
