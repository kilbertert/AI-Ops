"""控制台同源后端桥配置、输入解析、知识同步与旧路由退役测试（ADR-0021 / ADR-0375）。

旧 ``/__aiops/{publish,retract,restore,versions,trial,trial/result}`` 路由已按 ADR-0375 退役，
统一收敛至 ``/__aiops/manage``；本文件保留供双端管理、管家日志与原生预览复用的共享夹具，
覆盖配置/Origin/Referer/Cookie 校验、知识库同步与全部旧桥路由 404 退役守卫。
"""

from __future__ import annotations

import http.client
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from dify_console_bridge import bridge as bridge_module
from dify_console_bridge.bridge import (
    DEFAULT_ALLOWED_ROLES,
    BridgeSettings,
    ConsoleSession,
    app_id_from_referer,
    console_session_from_headers,
    make_server,
    normalize_origin,
    parse_allowed_roles,
)

APP_ID = "8e36f0a6-324c-4003-b573-7444cc649411"
TENANT_ID = "1b2c3d4e-0000-4000-8000-000000000001"
SESSION = "a-dify-session-cookie"
CSRF = "a-dify-csrf-token"
ORIGIN = "http://console.local:10008"
REFERER = f"{ORIGIN}/app/{APP_ID}/configuration"
PUBLISH_KEY = "server-side-publish-key"
TRIAL_KEY = "server-side-trial-key"
SUMMARY_PATH = "/console/api/workspaces/current/summary"
TRIAL_GATEWAY_PATH = "/v1/dify/trial"


class _Upstream:
    """同时扮演 Dify 与网关的极简上游，记录它被怎么问的（含**全部**请求头）。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.summary_status = 200
        self.summary_body: Any = {"id": TENANT_ID, "name": "ws", "role": "owner", "plan": None, "credits": -1}
        self.app_status = 200
        self.app_body: Any = {"id": APP_ID, "name": "agent"}
        self.redirects: dict[str, tuple[int, str]] = {}
        self.base = ""
        self.knowledge_sync_body: Any = {"changed": 0, "created": 0}
        self.workspace_lookup_status = 404
        self.workspace_lookup_body: Any = {"error": {"code": "DIFY_WORKSPACE_UNRESOLVED", "message": "x"}}
        self.verdict_body: Any = {"allowed": False, "reason": "MISSING_PUBLISH_PERMISSION"}
        self.trial_status = 202
        self.trial_body: Any = {"trial_id": "tr_abc123", "status": "queued"}
        self.trial_result_status = 200
        self.trial_result_body: Any = {"trial_id": "tr_abc123", "status": "queued"}


def _serve(upstream: _Upstream) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _record(self, method: str) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            call = {
                "method": method,
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "body": json.loads(raw) if raw else None,
            }
            upstream.calls.append(call)
            return call

        def _route(self, method: str) -> None:
            self._record(method)
            for prefix, (status, location) in upstream.redirects.items():
                if self.path.startswith(prefix):
                    self.send_response(status)
                    self.send_header("Location", location)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            if self.path == SUMMARY_PATH:
                self._reply(upstream.summary_status, upstream.summary_body)
            elif self.path.startswith("/console/api/apps/"):
                self._reply(upstream.app_status, upstream.app_body)
            elif self.path == TRIAL_GATEWAY_PATH and method == "POST":
                self._reply(upstream.trial_status, upstream.trial_body)
            elif self.path.startswith(TRIAL_GATEWAY_PATH + "/") and method == "GET":
                self._reply(upstream.trial_result_status, upstream.trial_result_body)
            elif self.path.startswith("/v1/internal/knowledge/sync"):
                self._reply(200, upstream.knowledge_sync_body)
            elif self.path.startswith("/v1/dify/workspace"):
                self._reply(upstream.workspace_lookup_status, upstream.workspace_lookup_body)
            elif self.path == "/__aiops/publish/check":
                self._reply(200, upstream.verdict_body)
            else:
                self._reply(404, {"code": "not_found"})

        def do_GET(self) -> None:  # noqa: N802
            self._route("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._route("POST")

        def _reply(self, status: int, payload: Any) -> None:
            body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host, port = server.server_address[:2]
    upstream.base = f"http://{host}:{port}"
    return server


def _fixture(up: _Upstream) -> Any:
    server = _serve(up)
    yield up
    server.shutdown()
    server.server_close()


@pytest.fixture
def upstream() -> Any:
    yield from _fixture(_Upstream())


@pytest.fixture
def _sync_upstream() -> Any:
    yield from _fixture(_Upstream())


@pytest.fixture
def bridge(upstream: _Upstream) -> Any:
    settings = BridgeSettings(
        listen_host="127.0.0.1",
        listen_port=0,
        dify_base_url=upstream.base,
        gateway_base_url=upstream.base,
        publish_key=PUBLISH_KEY,
        console_origin=ORIGIN,
        workspace_id=TENANT_ID,
    )
    server = make_server(settings)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[:2]
    server.shutdown()
    server.server_close()


@pytest.fixture
def trial_bridge(upstream: _Upstream) -> Any:
    settings = BridgeSettings(
        listen_host="127.0.0.1",
        listen_port=0,
        dify_base_url=upstream.base,
        gateway_base_url=upstream.base,
        publish_key=PUBLISH_KEY,
        trial_key=TRIAL_KEY,
        console_origin=ORIGIN,
        workspace_id=TENANT_ID,
    )
    server = make_server(settings)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[:2]
    server.shutdown()
    server.server_close()


def _browser_headers(**overrides: str | None) -> list[tuple[str, str]]:
    """浏览器同源管理请求头。值为 ``None`` 即去掉该头。"""
    headers: dict[str, str | None] = {
        "Cookie": f"locale=zh-Hans; access_token={SESSION}; csrf_token={CSRF}",
        "X-CSRF-Token": CSRF,
        "Origin": ORIGIN,
        "Referer": REFERER,
        "Sec-Fetch-Site": "same-origin",
        "Content-Type": "application/json",
    }
    headers.update({k.replace("_", "-"): v for k, v in overrides.items()})
    return [(k, v) for k, v in headers.items() if v is not None]


def _post(
    address: tuple[str, int],
    *,
    path: str = "/__aiops/manage",
    headers: list[tuple[str, str]] | None = None,
    body: bytes | None = b"{}",
    content_length: str | None = None,
) -> tuple[int, dict[str, Any]]:
    """手工拼请求，以便发出 ``http.client`` 平时不让发的畸形 ``Content-Length``。"""
    conn = http.client.HTTPConnection(*address, timeout=5)
    try:
        conn.putrequest("POST", path, skip_accept_encoding=True)
        for name, value in headers if headers is not None else _browser_headers():
            conn.putheader(name, value)
        if content_length is not None:
            conn.putheader("Content-Length", content_length)
        elif body is not None:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body if content_length is None else None)
        response = conn.getresponse()
        raw = response.read()
        return response.status, json.loads(raw) if raw else {}
    finally:
        conn.close()


# ── Origin / Referer 解析 ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("http://console.local:10008", "http://console.local:10008"),
        ("http://console.local:10008/", "http://console.local:10008"),
        ("HTTPS://Console.Local", "https://console.local"),
        ("https://console.local:443", "https://console.local"),
        ("http://console.local:80", "http://console.local"),
    ],
)
def test_the_console_origin_is_normalized(raw: str, expected: str) -> None:
    assert normalize_origin(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "null",
        "console.local",
        "ftp://console.local",
        "http://",
        "http://console.local/app",
        "http://console.local?x=1",
        "http://user:pw@console.local",
        "http://console.local:notaport",
    ],
)
def test_a_malformed_origin_is_none(raw: str | None) -> None:
    assert normalize_origin(raw) is None


def test_the_app_id_comes_from_the_page_url() -> None:
    assert app_id_from_referer(REFERER, console_origin=ORIGIN) == APP_ID
    assert app_id_from_referer(f"{REFERER}?tab=1#frag", console_origin=ORIGIN) == APP_ID
    assert app_id_from_referer(f"{ORIGIN}/app/{APP_ID}/workflow", console_origin=ORIGIN) == APP_ID


@pytest.mark.parametrize(
    "referer",
    [
        None,
        "",
        f"{ORIGIN}/",
        f"{ORIGIN}/apps",
        f"{ORIGIN}/app/",
        f"{ORIGIN}/app/{APP_ID}",
        f"{ORIGIN}/app/settings/configuration",
        f"{ORIGIN}/app/not-a-uuid-at-all/configuration",
        f"{ORIGIN}/app/{APP_ID.replace('-', '')}/configuration",
        f"{ORIGIN}/app/{{{APP_ID}}}/configuration",
        f"{ORIGIN}/app/{APP_ID.upper()}/configuration",
        f"{ORIGIN}/app/{APP_ID}%2F../configuration",
        "not a url at all",
        f"http://evil.example/app/{APP_ID}/configuration",
        f"https://console.local:10008/app/{APP_ID}/configuration",
        f"http://console.local:10009/app/{APP_ID}/configuration",
        f"http://console.local.evil.example:10008/app/{APP_ID}/configuration",
        f"http://x@console.local:10008/app/{APP_ID}/configuration",
        f"/app/{APP_ID}/configuration",
    ],
)
def test_a_referer_that_does_not_name_an_app_on_our_console_is_refused(referer: str | None) -> None:
    assert app_id_from_referer(referer, console_origin=ORIGIN) is None


# ── 会话解析 ───────────────────────────────────────────────────────────────


def test_the_session_is_read_from_among_other_cookies() -> None:
    session = console_session_from_headers(f"a=1; access_token={SESSION}; b=2; csrf_token={CSRF}", CSRF)
    assert session == ConsoleSession(access_token=SESSION, csrf_token=CSRF)
    assert session.cookie_header() == f"access_token={SESSION}; csrf_token={CSRF}"


def test_the_session_repr_does_not_print_the_tokens() -> None:
    text = repr(ConsoleSession(access_token=SESSION, csrf_token=CSRF))
    assert SESSION not in text
    assert CSRF not in text


@pytest.mark.parametrize(
    ("cookie", "csrf"),
    [
        (None, CSRF),
        ("", CSRF),
        ("other=1", CSRF),
        (f"csrf_token={CSRF}", CSRF),
        (f"access_token={SESSION}", CSRF),
        (f"access_token=; csrf_token={CSRF}", CSRF),
        (f"access_token; csrf_token={CSRF}", CSRF),
        (f"access_token={SESSION}; csrf_token={CSRF}", None),
        (f"access_token={SESSION}; csrf_token={CSRF}", ""),
        (f"access_token={SESSION}; csrf_token={CSRF}", "another-token"),
        (f"access_token={SESSION}; access_token=other; csrf_token={CSRF}", CSRF),
        (f"access_token={SESSION}; csrf_token={CSRF}; csrf_token={CSRF}", CSRF),
        (f"access_token={SESSION}\r\nX-Evil: 1; csrf_token={CSRF}", CSRF),
        (f'access_token="{SESSION}"; csrf_token={CSRF}', CSRF),
        (f"access_token={SESSION},x; csrf_token={CSRF}", CSRF),
        (f"access_token={'a' * 8193}; csrf_token={CSRF}", CSRF),
        (f"access_token={SESSION}; csrf_token={CSRF} x", f"{CSRF} x"),
    ],
)
def test_an_incomplete_or_malformed_console_credential_is_none(cookie: str | None, csrf: str | None) -> None:
    assert console_session_from_headers(cookie, csrf) is None


# ── 配置与环境变量兼容 ─────────────────────────────────────────────────────


def test_the_default_allowed_roles_are_owner_and_admin() -> None:
    assert frozenset({"owner", "admin"}) == DEFAULT_ALLOWED_ROLES
    assert parse_allowed_roles(None) == DEFAULT_ALLOWED_ROLES
    assert parse_allowed_roles("") == DEFAULT_ALLOWED_ROLES
    assert parse_allowed_roles(" owner , editor ") == frozenset({"owner", "editor"})


@pytest.mark.parametrize("raw", ["root", "owner,superuser", " , ", "Owner"])
def test_an_unknown_role_in_config_fails_fast(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_allowed_roles(raw)


_REQUIRED_ENV = {
    "AIOPS_CONSOLE_BRIDGE_DIFY_URL": "http://127.0.0.1:10018",
    "AIOPS_CONSOLE_BRIDGE_GATEWAY_URL": "https://gateway.example",
    "AIOPS_CONSOLE_BRIDGE_CONSOLE_ORIGIN": "http://console.local:10008/",
    "AIOPS_GATEWAY_DIFY_PUBLISH_API_KEY": PUBLISH_KEY,
    "AIOPS_CONSOLE_BRIDGE_WORKSPACE_ID": f"  {TENANT_ID}  ",
}


def test_settings_require_an_explicit_console_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in _REQUIRED_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("AIOPS_CONSOLE_BRIDGE_ALLOWED_ROLES", raising=False)
    settings = BridgeSettings.from_env()
    assert settings.console_origin == "http://console.local:10008"
    assert settings.workspace_id == TENANT_ID
    assert settings.allowed_roles == DEFAULT_ALLOWED_ROLES

    monkeypatch.delenv("AIOPS_CONSOLE_BRIDGE_CONSOLE_ORIGIN")
    with pytest.raises(ValueError, match="AIOPS_CONSOLE_BRIDGE_CONSOLE_ORIGIN"):
        BridgeSettings.from_env()


@pytest.mark.parametrize("origin", ["console.local", "http://console.local/app", "null"])
def test_settings_reject_a_malformed_console_origin(monkeypatch: pytest.MonkeyPatch, origin: str) -> None:
    for name, value in _REQUIRED_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("AIOPS_CONSOLE_BRIDGE_CONSOLE_ORIGIN", origin)
    with pytest.raises(ValueError, match="AIOPS_CONSOLE_BRIDGE_CONSOLE_ORIGIN"):
        BridgeSettings.from_env()


def test_settings_cannot_be_built_with_an_unnormalized_origin() -> None:
    with pytest.raises(ValueError):
        BridgeSettings(
            listen_host="127.0.0.1",
            listen_port=0,
            dify_base_url="http://127.0.0.1:1",
            gateway_base_url="http://127.0.0.1:1",
            publish_key=PUBLISH_KEY,
            console_origin="http://console.local:10008/",
            workspace_id=TENANT_ID,
        )


@pytest.mark.parametrize("value", [None, "", "   "])
def test_settings_require_a_pinned_workspace(monkeypatch: pytest.MonkeyPatch, value: str | None) -> None:
    for name, env_value in _REQUIRED_ENV.items():
        monkeypatch.setenv(name, env_value)
    if value is None:
        monkeypatch.delenv("AIOPS_CONSOLE_BRIDGE_WORKSPACE_ID")
    else:
        monkeypatch.setenv("AIOPS_CONSOLE_BRIDGE_WORKSPACE_ID", value)
    with pytest.raises(ValueError, match="AIOPS_CONSOLE_BRIDGE_WORKSPACE_ID"):
        BridgeSettings.from_env()


@pytest.mark.parametrize("workspace_id", ["", "   ", f" {TENANT_ID}"])
def test_settings_cannot_be_built_without_a_clean_workspace(workspace_id: str) -> None:
    with pytest.raises(ValueError):
        BridgeSettings(
            listen_host="127.0.0.1",
            listen_port=0,
            dify_base_url="http://127.0.0.1:1",
            gateway_base_url="http://127.0.0.1:1",
            publish_key=PUBLISH_KEY,
            console_origin=ORIGIN,
            workspace_id=workspace_id,
        )


# ── ADR-0375 旧桥路由退役守卫与探活契约 ────────────────────────────────────


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("/__aiops/publish", b"{}"),
        ("/__aiops/retract", b"{}"),
        ("/__aiops/restore", b'{"version_no": 1}'),
        ("/__aiops/versions", b"{}"),
        ("/__aiops/trial", b'{"order_no": "ORD-1"}'),
        ("/__aiops/trial/result", b'{"trial_id": "tr_abc123"}'),
    ],
)
def test_retired_legacy_bridge_routes_return_404_without_touching_upstream(
    trial_bridge: Any, upstream: _Upstream, path: str, payload: bytes
) -> None:
    """6 条旧桥路由在带完整浏览器头与裸 POST 两种形态下均立即返回 404，不触发任何上游请求。"""
    status_auth, _ = _post(trial_bridge, path=path, body=payload)
    status_bare, _ = _post(trial_bridge, path=path, headers=[], body=b"")
    assert status_auth == 404
    assert status_bare == 404
    assert upstream.calls == []


def test_bare_post_to_manage_returns_403_for_edge_probe_contract(bridge: Any, upstream: _Upstream) -> None:
    """`deploy-edge-image.sh` 探活使用裸 `POST /__aiops/manage`，必须返回 403 且不打上游。"""
    status, _ = _post(bridge, path="/__aiops/manage", headers=[], body=b"")
    assert status == 403
    assert upstream.calls == []


def test_retired_legacy_workflow_functions_are_absent() -> None:
    for removed in ("publish_current_app", "submit_trial", "read_trial"):
        assert not hasattr(bridge_module, removed), f"已退役桥函数仍暴露: {removed}"


# ── 知识库同步 ─────────────────────────────────────────────────────────────


def test_knowledge_sync_prefers_changed_over_created(_sync_upstream: _Upstream) -> None:
    from dify_console_bridge.bridge import _knowledge_sync_payload

    _sync_upstream.knowledge_sync_body = {"changed": 3, "created": 1}
    changed = _knowledge_sync_payload(_sync_upstream.base, "token", workspace_id="ws-1", timeout=5.0)
    assert changed == 3, "改名/退休也要算进变化数"


def test_knowledge_sync_falls_back_to_created_for_an_old_gateway(_sync_upstream: _Upstream) -> None:
    from dify_console_bridge.bridge import _knowledge_sync_payload

    _sync_upstream.knowledge_sync_body = {"created": 2}
    changed = _knowledge_sync_payload(_sync_upstream.base, "token", workspace_id="ws-1", timeout=5.0)
    assert changed == 2


# ── 常量共享与环境变量回退 ────────────────────────────────────────────────


def test_the_inlined_platform_constants_match_their_sources() -> None:
    """平台哨兵常量由 `common.platform_constants` 唯一声明，被桥、登录代理与 Gateway 共享（ADR-0338）。"""
    from dify_console_bridge import bridge
    from dify_login_proxy import service

    from aiops_diagnostics.common import platform_constants
    from aiops_diagnostics.dify import dify_workspaces
    from aiops_diagnostics.publication import shortcut_lifecycle

    assert bridge.PLATFORM_USER_TYPE is platform_constants.PLATFORM_USER_TYPE
    assert service.PLATFORM_USER_TYPE is platform_constants.PLATFORM_USER_TYPE
    assert bridge.DIFY_PLATFORM_WORKSPACE_ID is platform_constants.DIFY_PLATFORM_WORKSPACE_ID
    assert dify_workspaces.DIFY_PLATFORM_WORKSPACE_ID is platform_constants.DIFY_PLATFORM_WORKSPACE_ID
    assert not hasattr(bridge, "PLATFORM_TENANT_ID")
    assert not hasattr(dify_workspaces, "PLATFORM_TENANT_ID")
    assert shortcut_lifecycle.SHORTCUT_PLATFORM_SCOPE != bridge.DIFY_PLATFORM_WORKSPACE_ID


def test_console_bridge_prefers_own_prefix_and_keeps_legacy_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """console-bridge 优先读专属 AIOPS_CONSOLE_BRIDGE_* 键，未设时兼容旧 Gateway 键。"""
    base_env = {
        "AIOPS_CONSOLE_BRIDGE_CONSOLE_ORIGIN": "https://console.example",
        "AIOPS_CONSOLE_BRIDGE_DIFY_URL": "http://127.0.0.1:5001",
        "AIOPS_CONSOLE_BRIDGE_GATEWAY_URL": "https://gateway.example",
        "AIOPS_CONSOLE_BRIDGE_WORKSPACE_ID": "ws-1",
    }
    for key in (
        "AIOPS_CONSOLE_BRIDGE_PUBLISH_API_KEY",
        "AIOPS_CONSOLE_BRIDGE_TRIAL_API_KEY",
        "AIOPS_GATEWAY_DIFY_PUBLISH_API_KEY",
        "AIOPS_GATEWAY_DIFY_TRIAL_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in base_env.items():
        monkeypatch.setenv(key, value)

    monkeypatch.setenv("AIOPS_GATEWAY_DIFY_PUBLISH_API_KEY", "legacy-pub-key")
    monkeypatch.setenv("AIOPS_GATEWAY_DIFY_TRIAL_API_KEY", "legacy-trial-key")
    legacy = BridgeSettings.from_env()
    assert legacy.publish_key == "legacy-pub-key"
    assert legacy.trial_key == "legacy-trial-key"

    monkeypatch.setenv("AIOPS_CONSOLE_BRIDGE_PUBLISH_API_KEY", "bridge-pub-key")
    monkeypatch.setenv("AIOPS_CONSOLE_BRIDGE_TRIAL_API_KEY", "bridge-trial-key")
    scoped = BridgeSettings.from_env()
    assert scoped.publish_key == "bridge-pub-key"
    assert scoped.trial_key == "bridge-trial-key"
