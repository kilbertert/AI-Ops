"""原生管家工作台同源桥契约、旧假 SSE 路由退役与 Dify 故障域隔离测试（ADR-0377）。"""

from __future__ import annotations

import http.client
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from dify.test_dify_console_publish import (
    APP_ID,
    CSRF,
    ORIGIN,
    PUBLISH_KEY,
    SESSION,
    TENANT_ID,
    TRIAL_KEY,
    _browser_headers,
)
from dify_console_bridge.bridge import BridgeSettings, make_server

NATIVE_OP_APP_ID = "native-operator-41-t-1"
CONVERSATION_ID = "conv_" + "a" * 32
QA_ID = "qa_" + "b" * 32


class _MockService:
    """隔离模拟 login-proxy / Gateway / Dify，按端口严格分离故障域。"""

    def __init__(self, handler_cls: type[BaseHTTPRequestHandler]) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _closed_port_url() -> str:
    """分配一个随即关闭的本地端口，确保任何连接尝试立刻抛 ConnectionRefusedError。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return f"http://127.0.0.1:{port}"


@pytest.fixture
def isolated_stack(tmp_path):
    """三服务物理分端口：login-proxy、Gateway、Dify（可注入 502 或断网），验证故障域彻底隔离。"""
    state: dict[str, Any] = {
        "login_calls": [],
        "gateway_calls": [],
        "dify_calls": [],
        "verdict_status": 200,
        "verdict_body": {
            "allowed": True,
            "reason": "",
            "business_admitted": True,
            "company_user_id": "B-42",
            "company_username": "ops",
            "dify_account_id": "acc-1",
            "company_tenant_id": "T-1",
            "company_user_type": "5",
        },
        "dify_status": 502,
        "gateway_status": 200,
        "gateway_body": {"ok": True},
    }

    def _make_handler(bucket: str):
        class Handler(BaseHTTPRequestHandler):
            def _handle(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                call = {
                    "method": method,
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": json.loads(raw) if raw else None,
                }
                state[f"{bucket}_calls"].append(call)
                if bucket == "login":
                    status, payload = state["verdict_status"], state["verdict_body"]
                elif bucket == "dify":
                    status, payload = state["dify_status"], {"error": "dify_down"}
                else:
                    status, payload = state["gateway_status"], state["gateway_body"]
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802
                self._handle("GET")

            def do_POST(self) -> None:  # noqa: N802
                self._handle("POST")

            def log_message(self, *_: Any) -> None:
                pass

        return Handler

    login_srv = _MockService(_make_handler("login"))
    gw_srv = _MockService(_make_handler("gateway"))
    dify_srv = _MockService(_make_handler("dify"))
    dist = tmp_path / "console-dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><html><body>studio</body></html>", encoding="utf-8")

    bridge_srv = make_server(
        BridgeSettings(
            listen_host="127.0.0.1",
            listen_port=0,
            dify_base_url=dify_srv.base,
            gateway_base_url=gw_srv.base,
            publish_key=PUBLISH_KEY,
            trial_key=TRIAL_KEY,
            console_origin=ORIGIN,
            workspace_id=TENANT_ID,
            login_proxy_url=login_srv.base,
            console_dist_dir=str(dist),
        )
    )
    threading.Thread(target=bridge_srv.serve_forever, daemon=True).start()
    try:
        yield {
            "address": bridge_srv.server_address[:2],
            "state": state,
            "login": login_srv,
            "gateway": gw_srv,
            "dify": dify_srv,
            "dist": dist,
            "bridge_server": bridge_srv,
        }
    finally:
        bridge_srv.shutdown()
        bridge_srv.server_close()
        login_srv.close()
        gw_srv.close()
        dify_srv.close()


def _send(
    address: tuple[str, int],
    path: str,
    payload: dict[str, Any] | None = None,
    headers: list[tuple[str, str]] | None = None,
    method: str = "POST",
) -> tuple[int, dict[str, str], str]:
    conn = http.client.HTTPConnection(*address, timeout=5)
    req_headers = dict(headers if headers is not None else _browser_headers(Referer=f"{ORIGIN}/aiops/studio"))
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else b""
    conn.request(method, path, body if method == "POST" else None, req_headers)
    resp = conn.getresponse()
    raw = resp.read().decode("utf-8")
    conn.close()
    return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw


@pytest.mark.parametrize(
    "retired_path",
    ["/__aiops/operator-preview", "/__aiops/operator-preview/cancel"],
)
def test_legacy_operator_preview_sse_routes_are_retired_404(isolated_stack, retired_path):
    """ADR-0377：旧 `/__aiops/operator-preview*` 假 SSE 桥已彻底退役返回 404，不触达任何上游。"""
    status, _, _ = _send(
        isolated_stack["address"],
        retired_path,
        {"app_id": APP_ID, "query": "检查订单", "pre_prompt": "sop", "tools": []},
    )
    assert status == 404
    assert isolated_stack["state"]["gateway_calls"] == []
    assert isolated_stack["state"]["dify_calls"] == []


@pytest.mark.parametrize("dify_mode", ["http_502", "connection_refused"])
@pytest.mark.parametrize(
    "payload,expected_path",
    [
        ({"action": "environments"}, "/v1/dify/management/environments"),
        ({"action": "studio-apps"}, "/v1/dify/management/studio/apps"),
        (
            {"action": "studio-apps", "environment": "41", "tenant_id": "T-1"},
            "/v1/dify/management/studio/apps",
        ),
        (
            {"action": "operator-studio", "app_id": NATIVE_OP_APP_ID},
            "/v1/dify/management/operator/studio",
        ),
        (
            {"action": "operator-studio", "environment": "41", "tenant_id": "T-1"},
            "/v1/dify/management/operator/studio",
        ),
        (
            {
                "action": "operator-studio-publish",
                "app_id": NATIVE_OP_APP_ID,
                "revision": 2,
                "prompt": "原生管家 SOP",
                "tools": ["cpms_order_detail", "cpms_order_billing"],
            },
            "/v1/dify/management/operator/publish",
        ),
        (
            {
                "action": "operator-preview",
                "app_id": NATIVE_OP_APP_ID,
                "prompt": "原生预览 SOP",
                "tools": ["cpms_order_detail"],
                "question": "检查订单 ORD-2026.10:01",
                "order_no": "ORD-2026.10:01",
                "conversation_id": CONVERSATION_ID,
            },
            "/v1/dify/management/operator/preview",
        ),
        (
            {
                "action": "operator-preview-result",
                "app_id": NATIVE_OP_APP_ID,
                "trial_id": QA_ID,
            },
            "/v1/dify/management/operator/preview/result",
        ),
        (
            {
                "action": "operator-preview-cancel",
                "app_id": NATIVE_OP_APP_ID,
                "trial_id": QA_ID,
            },
            "/v1/dify/management/operator/preview/cancel",
        ),
        (
            {"action": "versions", "app_id": NATIVE_OP_APP_ID},
            "/v1/dify/management/versions",
        ),
        (
            {"action": "run-logs", "app_id": NATIVE_OP_APP_ID, "page": 1, "limit": 20},
            "/v1/dify/management/run-logs",
        ),
    ],
)
def test_manage_survives_dify_outage_via_login_proxy(isolated_stack, dify_mode, payload, expected_path):
    """ADR-0377 故障域隔离锁：Dify 返回 502 或端口断连时，`/__aiops/manage` 经 login-proxy 仍 200 成功。"""
    from dataclasses import replace

    state = isolated_stack["state"]
    handler_cls = isolated_stack["bridge_server"].RequestHandlerClass
    orig_settings = handler_cls.settings
    if dify_mode == "connection_refused":
        handler_cls.settings = replace(orig_settings, dify_base_url=_closed_port_url())
    else:
        state["dify_status"] = 502
    try:
        status, _, raw = _send(isolated_stack["address"], "/__aiops/manage", payload)
        assert status == 200, raw
        assert json.loads(raw) == {"ok": True}
        assert state["dify_calls"] == [], "配置 login_proxy_url 后管理动作绝不得回源 Dify API"
        assert len(state["login_calls"]) >= 1
        assert state["gateway_calls"][-1]["path"] == expected_path
        assert state["gateway_calls"][-1]["headers"]["authorization"] == f"Bearer {PUBLISH_KEY}"
        assert state["gateway_calls"][-1]["headers"]["x-aiops-console-session"] == SESSION
    finally:
        handler_cls.settings = orig_settings


def test_manage_rejects_unpermitted_login_proxy_account(isolated_stack):
    state = isolated_stack["state"]
    state["verdict_body"] = {
        "allowed": False,
        "reason": "MISSING_PUBLISH_PERMISSION",
        "business_admitted": True,
        "company_user_id": "B-99",
        "company_tenant_id": "-1",
        "company_user_type": "-1",
    }
    status, _, _ = _send(isolated_stack["address"], "/__aiops/manage", {"action": "studio-apps"})
    assert status == 403
    assert state["gateway_calls"] == []
    assert state["dify_calls"] == []


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"action": "studio-apps", "enabled": True},
        {"action": "studio-apps", "environment": "../escape"},
        {"action": "operator-studio", "app_id": "not-an-app"},
        {"action": "operator-studio", "prompt": "cross-action"},
        {
            "action": "operator-studio-publish",
            "app_id": NATIVE_OP_APP_ID,
            "revision": 0,
            "prompt": "   ",
            "tools": [],
        },
        {
            "action": "operator-studio-publish",
            "app_id": NATIVE_OP_APP_ID,
            "revision": 0,
            "prompt": "x" * 16001,
            "tools": [],
        },
        {
            "action": "operator-studio-publish",
            "app_id": NATIVE_OP_APP_ID,
            "revision": 0,
            "prompt": "sop",
            "tools": ["cpms_order_detail", "cpms_order_detail"],
        },
        {
            "action": "operator-studio-publish",
            "app_id": NATIVE_OP_APP_ID,
            "revision": -1,
            "prompt": "sop",
            "tools": [],
        },
        {
            "action": "operator-preview",
            "app_id": NATIVE_OP_APP_ID,
            "prompt": "sop",
            "tools": [],
            "question": "q",
            "conversation_id": "bad-conv",
        },
        {
            "action": "operator-preview",
            "app_id": NATIVE_OP_APP_ID,
            "prompt": "sop",
            "tools": [],
            "question": "q",
            "order_no": "has space",
        },
        {
            "action": "operator-preview-result",
            "app_id": NATIVE_OP_APP_ID,
            "trial_id": "tr_" + "a" * 32,
        },
        {
            "action": "operator-preview-cancel",
            "app_id": NATIVE_OP_APP_ID,
            "trial_id": "bad",
        },
        {"action": "status", "app_id": APP_ID, "prompt": "injected"},
        {"action": "status", "app_id": APP_ID, "conversation_id": CONVERSATION_ID},
    ],
)
def test_bridge_rejects_invalid_studio_and_preview_payloads_before_gateway(isolated_stack, bad_payload):
    status, _, _ = _send(isolated_stack["address"], "/__aiops/manage", bad_payload)
    assert status == 400
    assert isolated_stack["state"]["gateway_calls"] == []


def test_aiops_studio_page_serves_spa_and_redirects_unauthenticated(isolated_stack):
    st_anon, hdr_anon, _ = _send(
        isolated_stack["address"], "/aiops/studio", payload=None, headers=[], method="GET"
    )
    assert st_anon == 307
    assert hdr_anon["location"] == "/signin?redirect=%2Faiops%2Fstudio"

    st_ok, hdr_ok, body_ok = _send(
        isolated_stack["address"],
        "/aiops/studio",
        payload=None,
        headers=[("Cookie", f"access_token={SESSION}; csrf_token={CSRF}")],
        method="GET",
    )
    assert st_ok == 200
    assert "studio" in body_ok
    assert hdr_ok["x-frame-options"] == "DENY"
    assert isolated_stack["state"]["dify_calls"] == []
