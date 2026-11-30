"""C 端定位请求头端到端契约单测（/v1/sites、native、Dify、remote-tools 与脱敏保真，ZT-66892）。"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from execution.test_app_runtime_dify_entry import HEADERS as DIFY_HEADERS
from execution.test_app_runtime_dify_entry import dify_chat
from execution.test_scoped_agent_runner import _consumer_spec, _setup_native_consumer_route
from fastapi.testclient import TestClient
from gateway.test_remote_tool_endpoint import _SECRET as REMOTE_SECRET
from gateway.test_remote_tool_endpoint import _consumer_scope, _make_edge_app, _signed_request

from aiops_diagnostics.common.caller_location import (
    CALLER_LOCATION_HEADER,
    encode_caller_location_envelope,
    parse_caller_location_headers,
)
from aiops_diagnostics.common.config import ProviderConfig
from aiops_diagnostics.common.model_request import ModelTurnResult, ToolCall
from aiops_diagnostics.common.private_files import write_private_text
from aiops_diagnostics.consumer import consumer_agent, consumer_sites
from aiops_diagnostics.conversation.faq import PlatformIdentityResolver
from aiops_diagnostics.data.sources import SourceError
from aiops_diagnostics.dify.dify_chatflow import ChatflowReply
from aiops_diagnostics.execution.scoped_agent_runner import (
    REMOTE_TOOL_TOKEN_EXPIRE_SECONDS,
    SignedRemoteToolExecutor,
    ToolExecutionContext,
    build_remote_tool_payload_signature,
    encode_scope_envelope,
    verify_remote_tool_payload_signature,
)
from aiops_diagnostics.gateway.gateway_api import create_gateway_app
from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings
from aiops_diagnostics.gateway.gateway_runtime import GatewayRuntime
from aiops_diagnostics.gateway.gateway_store import GatewayStore
from aiops_diagnostics.publication.agent_spec import ENTRY_CONSUMER, AgentSpec
from consumer.test_consumer_agent import wire as wire_dify_agent
from consumer.test_consumer_chat_service import Client as DifyStubClient
from consumer.test_consumer_chat_service import done as poll_dify_done
from consumer.test_consumer_sites import HEADERS as SITES_HEADERS
from consumer.test_consumer_sites import _Caller, _Directory
from consumer.test_consumer_sites import client as sites_client
from consumer.test_consumer_sites import order as fake_order
from consumer.test_consumer_sites import page as fake_page
from consumer.test_consumer_sites import site as fake_site
from consumer.test_consumer_sites import wire as wire_own_sites

SAMPLE_NEARBY_SITES = [
    {
        "site_id": "1900000000000000101",
        "id": "1900000000000000101",
        "tenant_id": "T-1",
        "shop_id": "2900000000000000101",
        "name": "天河中心充电站",
        "address": "广州市天河区体育西路 101 号",
        "longitude": 113.325000,
        "latitude": 23.107000,
        "distance_km": 0.082,
        "opening_hours": "00:00-24:00",
        "station_status": 50,
        "device_count": 10,
        "online_device_count": 9,
        "customer_service": {
            "service_phone": "400-800-8888",
            "contact_person": "陈站长",
            "contact_phone": "13800138111",
            "staff_names": ["天河客服"],
            "has_configured_staff": True,
            "online_status": "unknown",
        },
    }
]


class _FakeMySQLSource:
    def __init__(self, rows: list[dict[str, Any]], calls: list[dict[str, Any]]) -> None:
        self._rows = rows
        self._calls = calls

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def nearby_sites(self, **kwargs):
        self._calls.append(dict(kwargs))
        return list(self._rows)


# ---------------------------------------------------------------------------
# 1. GET /v1/sites：默认 own_orders 零回归 + scope=nearby 严格 fail-closed
# ---------------------------------------------------------------------------


def test_get_sites_default_keeps_own_orders_even_with_location_headers(tmp_path: Path, monkeypatch) -> None:
    """小程序所有 /v1/* 请求都会附带经纬度头；默认 GET /v1/sites 必须保持 own_orders 口径不变。"""
    wire_own_sites(
        monkeypatch,
        orders=lambda _spec: fake_page([fake_order("SITE-OWN")]),
        sites=lambda _spec: fake_page(
            [fake_site("SITE-OWN", "本人订单站"), fake_site("SITE-OTHER", "他人站")]
        ),
    )
    with sites_client(tmp_path) as http:
        resp = http.get(
            "/v1/sites",
            headers={**SITES_HEADERS, "longitude": "113.324520", "latitude": "23.106414"},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["scope"] == "own_orders"
    assert [s["id"] for s in body["sites"]] == ["SITE-OWN"]


def test_get_sites_nearby_fail_closed_and_success(tmp_path: Path, monkeypatch) -> None:
    """scope=nearby：空头 400 LOCATION_PERMISSION_REQUIRED，脏头 400 INVALID_LOCATION，合法头 200。"""
    mysql_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "aiops_diagnostics.consumer.consumer_sites.scoped_mysql_source",
        lambda settings, scope: _FakeMySQLSource(SAMPLE_NEARBY_SITES, mysql_calls),
    )

    with sites_client(tmp_path) as http:
        # 即使 server_config_file 被删，未授权/脏定位仍先于配置加载返回 400
        (tmp_path / "production.env").unlink()
        empty_resp = http.get(
            "/v1/sites?scope=nearby",
            headers={**SITES_HEADERS, "longitude": "", "latitude": ""},
        )
        assert empty_resp.status_code == 400, empty_resp.text
        assert empty_resp.json()["error"]["code"] == "LOCATION_PERMISSION_REQUIRED"

        dirty_resp = http.get(
            "/v1/sites?scope=nearby",
            headers={**SITES_HEADERS, "longitude": "999", "latitude": "23.1"},
        )
        assert dirty_resp.status_code == 400, dirty_resp.text
        assert dirty_resp.json()["error"]["code"] == "INVALID_LOCATION"

        bad_scope = http.get("/v1/sites?scope=all_tenant", headers=SITES_HEADERS)
        assert bad_scope.status_code == 400
        assert bad_scope.json()["error"]["code"] == "SITES_INVALID_QUERY"
        assert mysql_calls == [], "未通过坐标校验时严禁触碰 MySQL"

        (tmp_path / "production.env").touch(mode=0o600)
        ok_resp = http.get(
            "/v1/sites?scope=nearby&limit=3",
            headers={**SITES_HEADERS, "longitude": "113.324520", "latitude": "23.106414"},
        )
    assert ok_resp.status_code == 200, ok_resp.text
    body = ok_resp.json()
    assert body["scope"] == "nearby"
    assert body["shown"] == 1
    assert body["sites"][0]["site_id"] == "1900000000000000101"
    assert body["sites"][0]["customer_service"]["service_phone"] == "400-800-8888"
    assert len(mysql_calls) == 1
    assert mysql_calls[0]["limit"] == 3


# ---------------------------------------------------------------------------
# 2. 原生 C 端 /v1/assistant/questions：空/脏定位不 400，nearby_sites/support 正确运行且保真脱敏
# ---------------------------------------------------------------------------


def _build_native_consumer_client(
    tmp_path: Path,
    monkeypatch,
    *,
    model_step,
    nearby_rows: list[dict[str, Any]],
    mysql_calls: list[dict[str, Any]],
) -> tuple[TestClient, GatewayRuntime]:
    cfg = tmp_path / "production.env"
    cfg.touch(mode=0o600)
    spec = _consumer_spec(tenant_id="T-1", kb_ids=(), tools=("nearby_sites", "support"))
    db_file, *_ = _setup_native_consumer_route(tmp_path, tenant_id="T-1", spec=spec)
    reg_file = tmp_path / "environment.json"
    write_private_text(
        reg_file,
        json.dumps(
            {
                "schema": "aiops-environment-registry/2",
                "revision": 1,
                "audit": [{"revision": 1, "actor": "test", "at": "2026-11-30T00:00:00+00:00"}],
                "managers": [],
                "environments": [
                    {
                        "id": "test",
                        "name": "Env A",
                        "enabled": True,
                        "gateway_url": "https://127.0.0.1",
                        "cpms_base_url": "https://127.0.0.1",
                        "company_gateway_url": "https://127.0.0.1",
                        "config_ref": str(cfg),
                        "tenants": [{"id": "T-1", "name": "Tenant 1", "enabled": True}],
                    }
                ],
            }
        ),
    )
    settings = GatewayServerSettings(
        data_home=tmp_path,
        database_file=db_file,
        server_config_file=cfg,
        environment="test",
        execution_environment="test",
        environment_registry_file=str(reg_file),
        chat_route_bindings_file=str(db_file),
        consumer_chatflow_enabled=True,
        dify_chat_base_url="http://127.0.0.1:1",
        charging_status_base_url="https://127.0.0.1",
    )
    store = GatewayStore(db_file)
    runtime = GatewayRuntime.from_settings(store, settings)
    runtime._native_model_transport = lambda _spec: (  # type: ignore[attr-defined]
        ProviderConfig(name="stub", base_url="http://127.0.0.1:9", wire_api="responses", model="stub"),
        "sk-stub-native-key-0123456789",
    )
    runtime._native_model_step = model_step  # type: ignore[attr-defined]

    monkeypatch.setattr(
        "aiops_diagnostics.consumer.consumer_sites.scoped_mysql_source",
        lambda _settings, _scope: _FakeMySQLSource(nearby_rows, mysql_calls),
    )
    app = create_gateway_app(
        settings=settings,
        store=store,
        runtime=runtime,
        caller_resolver=_Caller(),
        platform_resolver=PlatformIdentityResolver(_Directory()),
    )
    return TestClient(app), runtime


def _wait_qa(http: TestClient, qa_id: str) -> dict[str, Any]:
    for _ in range(100):
        resp = http.get(f"/v1/assistant/questions/{qa_id}", headers=SITES_HEADERS)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        if data["status"] in {"completed", "failed", "cancelled"}:
            return data
        time.sleep(0.02)
    raise AssertionError(f"qa {qa_id} did not reach terminal status")


def test_native_consumer_chat_handles_empty_dirty_and_valid_location_headers(
    tmp_path: Path, monkeypatch
) -> None:
    """空/脏定位仍受理；合法定位返回附近场站与已核验的电话。"""
    mysql_calls: list[dict[str, Any]] = []
    seen_tool_messages: list[dict[str, Any]] = []
    step_state = {"mode": "empty"}

    def fake_model_step(**kwargs):
        messages = kwargs["messages"]
        tool_msgs = [json.loads(m["content"]) for m in messages if m.get("role") == "tool"]
        if not tool_msgs:
            if step_state["mode"] in {"empty", "dirty"}:
                return ModelTurnResult(
                    content="",
                    tool_calls=(ToolCall(id="tc-1", name="nearby_sites", arguments_json="{}"),),
                    finish_reason="tool_calls",
                )
            return ModelTurnResult(
                content="",
                tool_calls=(
                    ToolCall(id="tc-1", name="nearby_sites", arguments_json='{"limit": 3}'),
                    ToolCall(id="tc-2", name="support", arguments_json="{}"),
                ),
                finish_reason="tool_calls",
            )
        seen_tool_messages.extend(tool_msgs)
        if step_state["mode"] == "empty":
            return ModelTurnResult(
                content="您暂未开启定位权限，请开启定位或告知场站名称。", finish_reason="stop"
            )
        if step_state["mode"] == "dirty":
            return ModelTurnResult(content="定位坐标异常，请重新定位后重试。", finish_reason="stop")
        return ModelTurnResult(
            content=(
                "最近的场站是天河中心充电站（站号 1900000000000000101），"
                "站场客服电话 400-800-8888，值班站长电话 13800138111；"
                "未核实私号 13999998888 不应展示。"
            ),
            finish_reason="stop",
        )

    http, _runtime = _build_native_consumer_client(
        tmp_path,
        monkeypatch,
        model_step=fake_model_step,
        nearby_rows=SAMPLE_NEARBY_SITES,
        mysql_calls=mysql_calls,
    )
    with http:
        # 1) 空请求头：不返回 400，受理 202，nearby_sites fail-closed 返回 LOCATION_PERMISSION_REQUIRED
        step_state["mode"] = "empty"
        r1 = http.post(
            "/v1/assistant/questions",
            headers={**SITES_HEADERS, "longitude": "", "latitude": ""},
            json={"question": "附近最近的充电站在哪？"},
        )
        assert r1.status_code == 202, r1.text
        q1 = _wait_qa(http, r1.json()["qa_id"])
        assert q1["status"] == "completed", q1
        assert seen_tool_messages[-1]["code"] == "LOCATION_PERMISSION_REQUIRED"
        assert mysql_calls == []

        # 2) 脏请求头：不返回 400，受理 202，nearby_sites fail-closed 返回 INVALID_LOCATION
        step_state["mode"] = "dirty"
        r2 = http.post(
            "/v1/assistant/questions",
            headers={**SITES_HEADERS, "longitude": "0", "latitude": "0"},
            json={"question": "附近充电站客服电话是多少？"},
        )
        assert r2.status_code == 202, r2.text
        q2 = _wait_qa(http, r2.json()["qa_id"])
        assert q2["status"] == "completed", q2
        assert seen_tool_messages[-1]["code"] == "INVALID_LOCATION"
        assert mysql_calls == []

        # 3) 合法 WGS84：nearby_sites + support 命中并保留已核验站号/场站电话，同时脱敏未核实手机号
        step_state["mode"] = "valid"
        seen_tool_messages.clear()
        r3 = http.post(
            "/v1/assistant/questions",
            headers={**SITES_HEADERS, "longitude": "113.324520", "latitude": "23.106414"},
            json={"question": "帮我查最近的充电站和站场客服电话"},
        )
        assert r3.status_code == 202, r3.text
        q3 = _wait_qa(http, r3.json()["qa_id"])
        assert q3["status"] == "completed", q3
        assert any(m.get("status") == "found" and m.get("sites") for m in seen_tool_messages)
        support_msg = next(m for m in seen_tool_messages if "nearby_station_support" in m)
        assert support_msg["location_status"] == "granted"
        assert support_msg["nearby_station_support"][0]["customer_service"]["service_phone"] == "400-800-8888"

        final_text = "\n".join(b["text"] for b in q3["result"]["blocks"] if b.get("kind") == "text")
        assert "1900000000000000101" in final_text
        assert "400-800-8888" in final_text
        assert "13800138111" in final_text
        assert "13999998888" not in final_text


# ---------------------------------------------------------------------------
# 3. Dify v6 C 端回调路径：位置存入 run context、inputs 集合零变化
# ---------------------------------------------------------------------------


def test_dify_v6_consumer_callback_supports_nearby_sites_and_support_enrichment(
    tmp_path: Path, monkeypatch
) -> None:
    mysql_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "aiops_diagnostics.consumer.consumer_sites.scoped_mysql_source",
        lambda _settings, _scope: _FakeMySQLSource(SAMPLE_NEARBY_SITES, mysql_calls),
    )
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        wire_dify_agent(env, monkeypatch, tmp_path)
        observed: list[dict[str, Any]] = []

        class _NearbyDifyAgent(DifyStubClient):
            def run(self, **kwargs):
                ids = [str(uuid.uuid4()) for _ in range(4)]
                kwargs["on_started"](*ids)
                # 保持 Dify inputs 集合不变（兼容既有已发布工作流）
                assert set(kwargs["inputs"]) == {"language", "data_grant", "conversation_context"}
                token = kwargs["inputs"]["data_grant"]
                for resource in ("nearby_sites", "support"):
                    r = env["client"].post(
                        "/v1/internal/consumer-data/agent",
                        headers={"Authorization": "Bearer " + token},
                        json={"resource": resource, "knowledge_base_ids": ["kb-own"]},
                    )
                    assert r.status_code == 200, r.text
                    observed.append({"resource": resource, "body": r.json()})
                return ChatflowReply(
                    *ids,
                    "最近场站为天河中心充电站，客服电话 400-800-8888，"
                    "值班电话 13800138111，私号 13999998888。",
                    {},
                )

        monkeypatch.setattr(
            "aiops_diagnostics.consumer.consumer_chat_service.DifyChatflowClient", _NearbyDifyAgent
        )
        # 3a) 未授权定位：nearby_sites fail-closed，support 标注 permission_not_granted
        resp_denied = env["client"].post(
            "/v1/assistant/questions",
            headers={**DIFY_HEADERS, "longitude": "", "latitude": ""},
            json={"question": "附近充电站"},
        )
        assert resp_denied.status_code == 202, resp_denied.text
        done_denied = poll_dify_done(env, resp_denied.json()["qa_id"])
        assert done_denied.status_code == 200 and done_denied.json()["status"] == "completed"
        assert observed[0]["body"]["code"] == "LOCATION_PERMISSION_REQUIRED"
        assert observed[1]["body"]["location_status"] == "permission_not_granted"
        assert observed[1]["body"]["nearby_station_support"] == []
        assert mysql_calls == []

        # 3b) 已授权定位：nearby_sites 与 support 均返回场站信息，终局答复保真已核验电话并脱敏未核实手机号
        observed.clear()
        resp_ok = env["client"].post(
            "/v1/assistant/questions",
            headers={**DIFY_HEADERS, "longitude": "113.324520", "latitude": "23.106414"},
            json={"question": "离我最近的充电站客服电话"},
        )
        assert resp_ok.status_code == 202, resp_ok.text
        done_ok = poll_dify_done(env, resp_ok.json()["qa_id"])
        assert done_ok.status_code == 200 and done_ok.json()["status"] == "completed", done_ok.text
        assert observed[0]["body"]["status"] == "found"
        assert observed[0]["body"]["sites"][0]["site_id"] == "1900000000000000101"
        assert observed[1]["body"]["nearby_station_support"][0]["name"] == "天河中心充电站"
        text = done_ok.json()["result"]["blocks"][0]["text"]
        assert "400-800-8888" in text
        assert "13800138111" in text
        assert "13999998888" not in text


# ---------------------------------------------------------------------------
# 4. 跨主机单跳签名只读工具端点：向后兼容签名 + 防篡改位置信封 + 电话脱敏保真
# ---------------------------------------------------------------------------


def test_remote_tool_signature_backward_compatible_and_caller_location_tamper_rejected(
    tmp_path: Path, monkeypatch
) -> None:
    caller = _consumer_scope(tenant_id="T-EDGE", user_id="c-user-1")
    ts = int(time.time())
    scope_env = encode_scope_envelope(caller)

    # 无位置信封时签名与历史 v1 调用完全一致
    sig_legacy = build_remote_tool_payload_signature(
        REMOTE_SECRET,
        timestamp=ts,
        expire_seconds=REMOTE_TOOL_TOKEN_EXPIRE_SECONDS,
        environment="edge-test",
        tenant_id=caller.effective_tenant_id,
        scope_fingerprint=caller.scope_fingerprint,
        run_id="run_compat_1",
        entry=ENTRY_CONSUMER,
        tool_name="support",
        arguments={},
        scope_envelope=scope_env,
    )
    assert verify_remote_tool_payload_signature(
        sig_legacy,
        REMOTE_SECRET,
        timestamp=ts,
        expire_seconds=REMOTE_TOOL_TOKEN_EXPIRE_SECONDS,
        environment="edge-test",
        tenant_id=caller.effective_tenant_id,
        scope_fingerprint=caller.scope_fingerprint,
        run_id="run_compat_1",
        entry=ENTRY_CONSUMER,
        tool_name="support",
        arguments={},
        scope_envelope=scope_env,
        caller_location_envelope="",
    )

    # 边缘端点：篡改位置信封必须 401；合法签名携带位置成功返回并保留已核验场站电话（含首尾空白）
    mysql_calls: list[dict[str, Any]] = []
    edge_rows = [
        {
            **SAMPLE_NEARBY_SITES[0],
            "tenant_id": "T-EDGE",
            "address": "测试区 1 号（严禁泄露 13999998888）",
            "customer_service": {
                **SAMPLE_NEARBY_SITES[0]["customer_service"],
                "contact_phone": " 13800138111 ",
            },
        }
    ]
    monkeypatch.setattr(
        "aiops_diagnostics.consumer.consumer_sites.scoped_mysql_source",
        lambda _settings, _scope: _FakeMySQLSource(edge_rows, mysql_calls),
    )

    app, _settings, _store = _make_edge_app(tmp_path, environment="edge-test")
    loc = parse_caller_location_headers("113.324520", "23.106414")
    loc_env = encode_caller_location_envelope(loc)
    tampered_env = encode_caller_location_envelope(parse_caller_location_headers("114.057868", "22.543099"))

    with TestClient(app) as http:
        for tool, args in (
            ("nearby_sites", {"limit": True}),
            ("nearby_sites", {"radius_km": None}),
            ("nearby_sites", {"name": ["unexpected"]}),
            ("nearby_sites", {"address": {"nested": "value"}}),
            ("knowledge", {"query": 2}),
        ):
            headers, body = _signed_request(
                caller=caller, environment="edge-test", tool_name=tool, arguments=args
            )
            invalid = http.post("/v1/internal/remote-tools/execute", headers=headers, json=body)
            assert invalid.status_code == 400
            assert invalid.json()["error"]["code"] == "REMOTE_TOOL_PAYLOAD_INVALID"

        # 4a) 篡改位置信封 → 401
        bad_headers, bad_body = _signed_request(
            caller=caller,
            environment="edge-test",
            tool_name="nearby_sites",
            arguments={"limit": 2},
        )
        bad_headers[CALLER_LOCATION_HEADER] = tampered_env
        resp_tampered = http.post("/v1/internal/remote-tools/execute", headers=bad_headers, json=bad_body)
        assert resp_tampered.status_code == 401
        assert resp_tampered.json()["error"]["code"] == "REMOTE_TOOL_AUTH_REJECTED"

        # 4b) 通过 SignedRemoteToolExecutor 正常单跳调用 nearby_sites
        class _TestClientRemote:
            def invoke_signed(
                self,
                *,
                tool_name,
                arguments,
                scope_fingerprint,
                tenant_id,
                environment,
                run_id,
                entry,
                headers,
            ):
                assert headers[CALLER_LOCATION_HEADER] == loc_env
                r = http.post(
                    "/v1/internal/remote-tools/execute",
                    headers=dict(headers),
                    json={
                        "tool_name": tool_name,
                        "arguments": dict(arguments),
                        "scope_fingerprint": scope_fingerprint,
                        "tenant_id": tenant_id,
                        "environment": environment,
                        "run_id": run_id,
                        "entry": entry,
                    },
                )
                assert r.status_code == 200, r.text
                return r.json()

        spec = AgentSpec(
            entry=ENTRY_CONSUMER,
            system_prompt="edge consumer",
            allowed_tools=("knowledge", "orders", "status", "billing", "support", "nearby_sites"),
            model="deepseek-v4-flash",
        )
        executor = SignedRemoteToolExecutor(_TestClientRemote(), signing_secret=REMOTE_SECRET)
        exec_ctx = ToolExecutionContext(
            caller=caller,
            spec=spec,
            run_id="run_remote_loc_001",
            qa_id="qa_remote_loc_001",
            environment="edge-test",
            question="附近充电站",
            language="zh",
            selected_order="",
            active_order="",
            bound_order="",
            runtime=None,
            guard=consumer_agent.live_turn_guard(caller, None),  # type: ignore[arg-type]
            caller_location=loc,
        )
        result = executor.execute("nearby_sites", {"limit": 2}, context=exec_ctx)
        assert result.status == "found"
        site = result.payload["sites"][0]
        assert site["site_id"] == "1900000000000000101"
        assert site["customer_service"]["service_phone"] == "400-800-8888"
        assert site["customer_service"]["contact_phone"].strip() == "13800138111"
        assert "13999998888" not in site["address"]
        assert "REDACTED" in site["address"]


def test_parse_limit_rejects_bool_float_underscore_and_support_refuses_tenant_mismatch(
    tmp_path: Path, monkeypatch
) -> None:
    """parse_limit 拒绝 bool/float/下划线；support 遇到跨租户越界 fail-closed 不返回 found。"""
    import pytest

    for bad_limit in (True, False, 3.9, "1_0"):
        with pytest.raises(consumer_sites.ConsumerSitesRefused) as exc_info:
            consumer_sites.parse_limit(bad_limit)  # type: ignore[arg-type]
        assert exc_info.value.code == "SITES_INVALID_QUERY"

    # 验证带首尾空白与带区号(+86)的已核验电话在 final_answer 与远端工具响应中均保留，同段未核验私号脱敏
    padded_ctx = {
        "conversation": {},
        "calls": [
            {
                "tool": "nearby_sites",
                "result": {
                    "status": "found",
                    "sites": [
                        {
                            "site_id": "1900000000000000101",
                            "customer_service": {
                                "service_phone": " +86 13800138111 ",
                                "contact_phone": " 13800138222 ",
                            },
                        }
                    ],
                },
            }
        ],
    }
    rendered = consumer_agent.final_answer(
        "场站电话 +86 13800138111，值班 13800138222，私号 13999998888。", padded_ctx
    )
    text = rendered["blocks"][0]["text"]
    assert "+86 13800138111" in text and "13800138222" in text and "13999998888" not in text

    from aiops_diagnostics.execution.scoped_agent_runner import ToolExecutionResult
    from aiops_diagnostics.gateway.remote_tool_endpoint import _serialize_tool_result

    serialized = _serialize_tool_result(
        ToolExecutionResult(
            tool_name="nearby_sites",
            status="found",
            payload={
                "status": "found",
                "sites": [
                    {
                        "site_id": "1900000000000000101",
                        "customer_service": {
                            "service_phone": "+86 13800138111",
                            "note": "客服 +86 13800138111，未核验 13999998888",
                        },
                    }
                ],
            },
        ),
        caller=_consumer_scope(tenant_id="T-EDGE", user_id="c-user-1"),
        secret_values=(),
    )
    serialized_cs = serialized["payload"]["sites"][0]["customer_service"]
    assert serialized_cs["service_phone"] == "+86 13800138111"
    assert "+86 13800138111" in serialized_cs["note"]
    assert "13999998888" not in serialized_cs["note"]

    # 验证 support 遇到跨租户异常时 fail-closed（不静默降级返回 found）
    class _MismatchSource:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def nearby_sites(self, **kwargs):
            raise SourceError("nearby site row is outside the tenant", code="mysql.tenant_mismatch")

    monkeypatch.setattr(
        "aiops_diagnostics.consumer.consumer_sites.scoped_mysql_source",
        lambda _settings, _scope: _MismatchSource(),
    )
    app, _settings, _store = _make_edge_app(tmp_path, environment="edge-test")
    caller = _consumer_scope(tenant_id="T-EDGE", user_id="c-user-1")
    loc = parse_caller_location_headers("113.324520", "23.106414")
    spec = AgentSpec(
        entry=ENTRY_CONSUMER,
        system_prompt="edge consumer",
        allowed_tools=("knowledge", "orders", "status", "billing", "support", "nearby_sites"),
        model="deepseek-v4-flash",
    )
    with TestClient(app) as http:

        class _Remote:
            def invoke_signed(
                self,
                *,
                tool_name,
                arguments,
                scope_fingerprint,
                tenant_id,
                environment,
                run_id,
                entry,
                headers,
            ):
                r = http.post(
                    "/v1/internal/remote-tools/execute",
                    headers=dict(headers),
                    json={
                        "tool_name": tool_name,
                        "arguments": dict(arguments),
                        "scope_fingerprint": scope_fingerprint,
                        "tenant_id": tenant_id,
                        "environment": environment,
                        "run_id": run_id,
                        "entry": entry,
                    },
                )
                assert r.status_code == 200, r.text
                return r.json()

        executor = SignedRemoteToolExecutor(_Remote(), signing_secret=REMOTE_SECRET)
        exec_ctx = ToolExecutionContext(
            caller=caller,
            spec=spec,
            run_id="run_mismatch_support",
            qa_id="qa_mismatch_support",
            environment="edge-test",
            question="站场客服",
            language="zh",
            selected_order="",
            active_order="",
            bound_order="",
            runtime=None,
            guard=consumer_agent.live_turn_guard(caller, None),  # type: ignore[arg-type]
            caller_location=loc,
        )
        res = executor.execute("support", {}, context=exec_ctx)
        assert res.status == "refused"
        assert res.refusal_code == "SITES_SCOPE_MISMATCH"
