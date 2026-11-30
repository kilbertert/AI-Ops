"""登录代理的 HTTP 边界（#772 B / #778）。

真跑一个监听中的代理，上游是**假公司 UPMS** 与**假 Dify**（真实监听、真实协议形状，
不对内部函数打桩）。每条安全判据都带**反例**：该拒的必须拒。

覆盖（对应票面验收标准）：正常登录得 Dify cookie；无编辑权限码被拒且不调用 Dify；
首次登录开户、二次登录映射到同一账号；公司登录失败透传为可读错误且不调用 Dify；
浏览器带来的公司令牌被忽略；TLS 未就绪拒绝服务；失败退避。

**不覆盖**（本地无法证明）：Dify 真的接受我们签的令牌 —— 那需要真实 Dify，已在 #778
的决策评论里用 36 上的只读验证证明（`HTTP=200 ROLE=owner`，且本模块的签名算法与 Dify
的 `PassportService.verify` 交叉核对通过）。
"""

from __future__ import annotations

import http.client
import json
import ssl
import subprocess
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from dify_console_bridge import bridge
from dify_login_proxy.company import CompanyAuthSettings
from dify_login_proxy.core import (
    CAPTCHA_ROUTE,
    LOGIN_ROUTE,
    LOGOUT_ROUTE,
    PUBLISH_CHECK_ROUTE,
    ConsoleSession,
    mint_console_session,
    sign_console_jwt,
)
from dify_login_proxy.environments import credentials
from dify_login_proxy.provision import DifyConsoleSettings, account_email_for
from dify_login_proxy.server import (
    LoginProxySettings,
    NotReady,
    assert_public_origin_is_https,
    make_server,
    safe_redirect_path,
)

from aiops_diagnostics.common.private_files import write_private_text
from aiops_diagnostics.onboarding.registry import apply

SECRET_KEY = "test-dify-secret-key-0123456789"
AES_KEY = "0123456789abcdef"
COMPANY_USER_ID = "a53ad893-6139-4566-a38a-0b77ed697631"
#: 本部署的环境标识（#864）。它参与邮箱派生，所以测试必须显式给一个。
ENVIRONMENT = "env-test"
DIFY_ACCOUNT_ID = "b647e9c0-1111-4222-8333-444455556666"
OWNER_ACCOUNT_ID = "c758f0d1-2222-4333-8444-555566667777"
EDIT_PERMISSION = "aiops:agent:edit"
PUBLISH_PERMISSION = "aiops:agent:publish"


class _FakeCompany(BaseHTTPRequestHandler):
    """假公司 UPMS：/code（JPEG）、/upms/token/login、/upms/user/info。"""

    calls: list[str] = []
    permissions: list[str] = [EDIT_PERMISSION]
    tenant_id: str = "T-1"
    user_type: str | None = None
    fail_login: str = ""  # "" | "password"
    #: "" | "empty" | "stale" | "wrong" —— 验证码过滤器的三种拒绝，真网关都回 428。
    captcha_fail: str = ""
    #: "" | "gateway" —— 网关层面的拒绝（401），不是"运营输错了"。
    gateway_reject: str = ""
    seen_password: str = ""
    seen_client_type: str = ""
    seen_token_header: str = ""

    def log_message(self, *args: Any) -> None:  # silence
        pass

    def do_GET(self) -> None:  # noqa: N802
        type(self).calls.append("GET " + self.path.split("?")[0])
        if self.path.startswith("/code"):
            # ⚠️ 生产网关**按 Accept 过滤**这个端点：不是 */* 就回 404（2026-10-16 实测）。
            # 替身必须复现这个行为，否则"带 Accept 也能过"会一直绿着，直到真上游上炸。
            accept = (self.headers.get("Accept") or "*/*").strip()
            if accept not in ("*/*", ""):
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = b"\xff\xd8\xff\xe0FAKEJPEG"
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/upms/user/info"):
            type(self).seen_client_type = self.headers.get("client-type", "")
            type(self).seen_token_header = self.headers.get("Authorization", "")
            sys_user: dict[str, Any] = {"id": COMPANY_USER_ID, "username": "zhang"}
            if type(self).user_type is not None:
                sys_user["type"] = type(self).user_type
            body = json.dumps(
                {
                    "code": 0,
                    "msg": "ok",
                    "data": {
                        "sysUser": sys_user,
                        "permissions": type(self).permissions,
                    },
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        type(self).calls.append("POST " + self.path.split("?")[0])
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)  # 消费掉 body（浏览器发的是空 body）
        from urllib.parse import parse_qs, urlsplit

        # ⚠️ 公司网关的两个过滤器都只读 **query string**（`uri.getRawQuery()`）：
        # 验证码校验读 `code`/`randomStr`，口令解密读 `password`。所以参数放 body 是
        # 静默失败 —— 替身早期只读 body，于是"参数放错了地方"这件事**永远绿着**，
        # 直到部署到真上游才暴露。**替身必须按 query 解析**，与真公司一致。
        params = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
        type(self).seen_password = params.get("password", "")
        # 真网关的 `ValidateCodeGatewayFilter`（2026-10-19 实测，41 部署的代理上回放过）：
        # 验证码这一关在密码之前，三个分支**都是 HTTP 428**，语义只在 `msg` 里。
        # 替身早先这一分支回的是 **200**，于是"428 被归成上游不可用"这件事永远绿着
        # —— 而线上表现是运营把验证码输错一次就被告知"公司登录服务暂时不可用"。
        if self.path.startswith("/upms/token/login"):
            branch = (
                type(self).captcha_fail
                or ("" if params.get("code") else "empty")
                or type(self).gateway_reject
            )
        else:
            branch = ""
        if branch:
            if branch == "gateway":
                # 401/403 在**登录端点**上不是"你输错了"：密码错是 200 + code:-1000。
                # 这两个码意味着网关本身拒了（Basic 凭据、来源限制…）。
                body = b'{"error":"unauthorized"}'
                self.send_response(401)
            else:
                messages = {"stale": "验证码失效", "wrong": "验证码错误", "empty": "验证码不能为空"}
                body = json.dumps({"code": 1, "msg": messages[branch], "data": None, "ok": False}).encode()
                self.send_response(428)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/upms/token/login"):
            if type(self).fail_login:
                payload = {"code": -1000, "msg": "用户名或密码错误，请重新输入"}
            else:
                # 成功：扁平 map（不是 {code,data}）
                token = sign_console_jwt(
                    {"id": COMPANY_USER_ID, "username": "zhang", "tenant_id": type(self).tenant_id},
                    "company-key",
                )
                payload = {
                    "access_token": token,
                    "refresh_token": token,
                    "expires_in": 960 * 60 * 1000,
                    "id": COMPANY_USER_ID,
                    "username": "zhang",
                    "tenant_id": type(self).tenant_id,
                }
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()


class _FakeDify(BaseHTTPRequestHandler):
    """假 Dify 控制台：邀请、激活、成员列表。"""

    calls: list[str] = []
    invite_returns_url: bool = True  # False ⇒ already_member（账号已存在）

    def log_message(self, *args: Any) -> None:  # silence
        pass

    def _read(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length)) if length else {}

    def _reply(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        type(self).calls.append("POST " + self.path)
        self._read()
        if self.path == "/console/api/logout":
            type(self).logout_headers = dict(self.headers)
            self._reply({"result": "success"})
            return
        if self.path.endswith("/members/invite-email"):
            email = account_email_for(COMPANY_USER_ID, environment=ENVIRONMENT)
            if type(self).invite_returns_url:
                # ⚠️ 键名照 Dify 1.17.1 实际回的 ``invitation_results``（2026-10-16 实测）——
                # 替身早期回的是 ``results``，于是解析器只认 ``results`` 也一直绿着，
                # 而线上拿不到 token ⇒ **激活被静默跳过** ⇒ 账号停在 pending 却能登录。
                self._reply(
                    {
                        "result": "success",
                        "invitation_results": [
                            {
                                "status": "success",
                                "email": email,
                                "url": f"https://console.invalid/activate?email={email}&token=INV-TOKEN",
                            }
                        ],
                        "tenant_id": "T-1",
                    },
                    status=201,
                )
            else:
                self._reply({"invitation_results": [{"status": "already_member", "email": email}]})
            return
        if self.path.endswith("/activate"):
            # ⚠️ 复现 Dify 的真规则（2026-10-16 实测踩到）：requests 一旦**带了控制台会话**，
            # 激活者就被当成 `current_account_with_tenant()` 那个账号，与邀请里编码的账号不符
            # ⇒ `InvitationAccountMismatchError`。我们的开户是"以 owner 身份激活别人的邀请"，
            # 于是必须走 **token-only**（不带 Authorization）。
            # 替身早期无条件回 success，所以"带会话去激活会静默失败"这件事一直绿着 ——
            # 而线上表现是账号留在 `pending`、登录却照样能用，极难发现。
            if self.headers.get("Authorization"):
                self._reply({"code": "invitation_account_mismatch", "message": "mismatch"}, status=400)
                return
            self._reply({"result": "success"})
            return
        self._reply({}, status=404)

    def do_GET(self) -> None:  # noqa: N802
        type(self).calls.append("GET " + self.path)
        if self.path.endswith("/members"):
            self._reply(
                {
                    "accounts": [
                        {
                            "id": DIFY_ACCOUNT_ID,
                            "email": account_email_for(COMPANY_USER_ID, environment=ENVIRONMENT),
                            "role": "editor",
                        }
                    ]
                }
            )
            return
        self._reply({}, status=404)


def _serve(handler_cls: type[BaseHTTPRequestHandler]) -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}"


#: `stack` fixture 里那个假公司的 URL。fixture 只 yield 了代理的地址，而有一条用例
#: 要直接对着**假公司**发请求（验证码的 Accept 行为），所以在这里记一份。
_FAKE_COMPANY_URL = ""


@pytest.fixture
def stack(tmp_path: Path):
    _FakeCompany.calls = []
    _FakeCompany.permissions = [EDIT_PERMISSION]
    _FakeCompany.fail_login = ""
    _FakeCompany.captcha_fail = ""
    _FakeCompany.gateway_reject = ""
    _FakeDify.calls = []
    _FakeDify.invite_returns_url = True
    company, company_url = _serve(_FakeCompany)
    dify, dify_url = _serve(_FakeDify)
    settings = LoginProxySettings(
        listen_host="127.0.0.1",
        listen_port=0,
        public_origin="https://console.example",
        company=CompanyAuthSettings(base_url=company_url, encode_key=AES_KEY, client_type="admin"),
        dify=DifyConsoleSettings(base_url=dify_url, secret_key=SECRET_KEY, environment=ENVIRONMENT),
        data_dir=str(tmp_path / "data"),
        edit_permission=EDIT_PERMISSION,
        publish_permission=PUBLISH_PERMISSION,
        owner_user_id=OWNER_ACCOUNT_ID,
        backoff_threshold=3,
        backoff_window_seconds=60,
    )
    proxy = make_server(settings)
    thread = threading.Thread(target=proxy.serve_forever, daemon=True)
    thread.start()
    host, port = proxy.server_address
    global _FAKE_COMPANY_URL
    _FAKE_COMPANY_URL = company_url
    try:
        yield f"http://{host}:{port}", Path(settings.data_dir)
    finally:
        proxy.shutdown()
        company.shutdown()
        dify.shutdown()


def _call(
    base: str, path: str, body: dict[str, Any] | None = None, *, headers: dict[str, str] | None = None
) -> tuple[int, dict[str, Any], dict[str, str]]:
    connection = http.client.HTTPConnection(base.removeprefix("http://"))
    connection.request(
        "POST",
        path,
        body=json.dumps(body or {}),
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    response = connection.getresponse()
    payload = json.loads(response.read())
    raw_headers = response.getheaders()
    connection.close()
    cookies = "; ".join(v for k, v in raw_headers if k.lower() == "set-cookie")
    headers = {k.lower(): v for k, v in raw_headers}
    headers["set-cookie-all"] = cookies
    return response.status, payload, headers


#: 宿主 nginx 在 TLS 入口上设的那一个头。代理按**请求**判 TLS（#849），所以正常
#: 登录用例必须带上它 —— 不带就等于模拟"经明文入口进来"，那本来就该被拒。
TLS_HEADERS = {"X-Forwarded-Proto": "https"}


def _login(
    base: str, *, headers: dict[str, str] | None = None, **overrides: Any
) -> tuple[int, dict[str, Any], dict[str, str]]:
    body = {"username": "zhang", "password": "pw", "randomStr": "abc123", "code": "1234"}
    body.update(overrides)
    return _call(base, LOGIN_ROUTE, body, headers={**TLS_HEADERS, **(headers or {})})


def _logout(base: str) -> tuple[int, dict[str, Any], dict[str, str]]:
    return _call(base, LOGOUT_ROUTE)


# --------------------------------------------------------------------------- #
# redirect 白名单：登录页把 Dify 送来的 redirect_url 原样带进来（开放重定向）      #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "raw",
    [
        "//evil.test",
        "//evil.test/path",
        "/\\evil.test",
        "https://evil.test",
        "http://evil.test/apps",
        "javascript:alert(1)",
        "\\\\evil.test",
        "/apps\r\nSet-Cookie: x=1",
        "/apps\nX: 1",
        "/\t/evil.test",
        "/\x00/evil.test",
        "/\x0b/evil.test",
        "/\x7f/evil.test",
        "/apps\t?raw=1",
        "",
        "   ",
        "apps",
        "/a" * 400,  # 超过 512 字符上限
        None,
        123,
    ],
)
def test_an_offsite_or_malformed_redirect_falls_back_to_the_root(raw: Any) -> None:
    """不合法一律回落 ``/`` —— 这一页接公司口令，不能当钓鱼跳板。

    `//evil.test` 与 `/\\evil.test` 都是浏览器认的**协议相对 URL**（会跳到外站），
    所以它们必须与 `https://evil.test` 同样被拒。
    """
    assert safe_redirect_path(raw) == "/"


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("/", "/"),
        ("/apps", "/apps"),
        ("/apps?page=2", "/apps?page=2"),
        ("/app/abc/configuration", "/app/abc/configuration"),
        ("  /apps  ", "/apps"),
    ],
)
def test_a_same_site_relative_path_is_kept(raw: str, expected: str) -> None:
    assert safe_redirect_path(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("/", "/aiops/studio"),
        ("/apps", "/aiops/studio"),
        ("/apps/", "/aiops/studio"),
        ("//evil.test", "/aiops/studio"),
        ("/\t/evil.test", "/aiops/studio"),
        ("/\x00/evil.test", "/aiops/studio"),
        ("/apps?raw=1", "/apps?raw=1"),
        ("/datasets", "/datasets"),
        ("/aiops/environments", "/aiops/environments"),
        ("/app/abc/workflow", "/app/abc/workflow"),
    ],
)
def test_the_login_response_carries_the_validated_redirect(stack, raw, expected) -> None:
    status, payload, _headers = _login(stack[0], redirect=raw)
    assert status == 200
    assert payload["redirect"] == expected


def test_prefixed_cookies_refuse_to_be_issued_without_secure() -> None:
    """带 `__Host-` 前缀却不带 `Secure` 时**直接报错**，而不是发一个浏览器会丢掉的 cookie。

    静默丢弃的表现是"登录成功但立刻又要求登录"，而界面上完全看不出原因 ——
    所以宁可在这里失败。
    """
    session = mint_console_session(
        "acct-1", secret_key=SECRET_KEY, deployment_edition="COMMUNITY", access_expire_minutes=60
    )
    with pytest.raises(ValueError, match="Secure"):
        session.cookies(secure=False)
    assert session.cookies(secure=True)  # 反过来是正常的
    # 显式关掉前缀（例如本地 http 调试）时不该报错。
    plain = ConsoleSession(access_token="a", csrf_token="c", cookie_prefix="")
    assert plain.cookies(secure=False)


# --------------------------------------------------------------------------- #
# 正向                                                                        #
# --------------------------------------------------------------------------- #


def test_a_company_login_yields_a_dify_session_cookie(stack) -> None:
    """正常登录：拿到三枚 cookie，且 access 是一枚能被 Dify 验的 JWT。"""
    base, _data = stack
    status, payload, headers = _login(base)
    assert status == 200, payload
    assert payload["ok"] is True and payload["redirect"] == "/aiops/studio"
    cookies = headers["set-cookie-all"]
    assert "access_token=" in cookies and "csrf_token=" in cookies
    # 目标是"给浏览器一枚 Dify 会接受的会话"：形状必须是三段 JWT。
    assert cookies.count("access_token=") >= 1


def test_the_session_cookies_carry_the_host_prefix_and_secure(stack) -> None:
    """三枚 cookie 的名字必须带 `__Host-` 前缀，且带 `Secure`（#776）。

    判据是**名字**，不是子串：`"access_token=" in cookies` 对
    `__Host-access_token=` 也为真，所以那条断言在前缀漏掉时**照样绿**。
    而漏掉的后果是控制台读不到会话 —— "登录成功但立刻又要求登录"，界面上看不出原因。

    `__Host-` 同时要求 `Secure`、`Path=/`、不得带 `Domain`：浏览器会**静默丢弃**
    不满足的三条，所以逐条断言。
    """
    _status, _payload, headers = _login(stack[0])
    cookies = headers["set-cookie-all"]
    for name in ("access_token", "refresh_token", "csrf_token"):
        assert f"__Host-{name}=" in cookies, cookies
        assert f" {name}=" not in cookies.replace(f"__Host-{name}=", ""), (
            f"还有一枚不带前缀的 {name} —— 两枚同名 cookie 会让谁生效变得不可预期"
        )
    assert cookies.count("; Secure") >= 3
    assert "Domain=" not in cookies
    assert cookies.count("Path=/") >= 3


def test_logout_clears_the_prefixed_cookies(stack) -> None:
    """登出清的是**带前缀的**那三枚 —— 清另一个名字等于什么都没做。"""
    base, _data = stack
    status, payload, headers = _logout(base)
    assert status == 200 and payload["ok"] is True
    cookies = headers["set-cookie-all"]
    for name in ("access_token", "refresh_token", "csrf_token"):
        assert f"__Host-{name}=;" in cookies, cookies


def test_the_first_login_provisions_an_editor_and_the_second_reuses_it(stack) -> None:
    """首次登录开户（邀请+激活→editor）；二次登录映射到**同一**账号，不再邀请。"""
    assert _login(stack[0])[0] == 200
    assert any("invite-email" in call for call in _FakeDify.calls)
    assert any("activate" in call for call in _FakeDify.calls)
    first = _FakeDify.calls.count("POST /console/api/workspaces/current/members/invite-email")

    _login(stack[0])
    second = _FakeDify.calls.count("POST /console/api/workspaces/current/members/invite-email")
    assert second == first == 1, "二次登录又邀请了一次 —— 会给同一个人开出第二个账号"


def test_a_pre_environment_mapping_is_retagged_in_place_keeping_the_account(stack) -> None:
    """#864 的迁移判据：**旧映射换邮箱列，但不换 Dify 账号**。

    加环境前缀之前建的映射，其 `dify_email` 是没有前缀的旧值。修法有两种：

    - 按新邮箱**再开一个** Dify 账号 ⇒ 旧账号上的历史编辑与发布记录失去归属；
    - **只改 `dify_email` 这一列** ⇒ 会话按 `account_id` 签、`by_dify_account` 按 id
      反查，身份路径一条都不经过邮箱，所以什么都不动。

    选后者。这条用例钉住：一次登录之后，`dify_account_id` 没变、`dify_email` 变了、
    而且**没有再邀请一次**（那会开出第二个账号）。
    """
    base, data_dir = stack
    assert _login(base)[0] == 200
    row = _proxy_mapping(data_dir)
    account_before = row["dify_account_id"]
    invities_before = _FakeDify.calls.count("POST /console/api/workspaces/current/members/invite-email")

    # 把它改回"加环境前缀之前"的形状：邮箱没有前缀
    import sqlite3

    with sqlite3.connect(data_dir / "mappings.db") as connection:
        connection.execute(
            "UPDATE dify_login_mappings SET dify_email = ? WHERE company_user_id = ?",
            (f"{COMPANY_USER_ID}@aiops-login.invalid", COMPANY_USER_ID),
        )

    assert _login(base)[0] == 200
    after = _proxy_mapping(data_dir)

    assert after["dify_account_id"] == account_before, "迁移换了 Dify 账号 —— 历史归属会断"
    assert after["dify_email"] == account_email_for(COMPANY_USER_ID, environment=ENVIRONMENT), "邮箱没有重标"
    assert (
        _FakeDify.calls.count("POST /console/api/workspaces/current/members/invite-email") == invities_before
    ), "迁移期间又邀请了一次 —— 会开出第二个账号"

    actions = [entry["action"] for entry in _audit_entries(data_dir)]
    assert "email_retagged" in actions, f"没有留下迁移审计：{actions}"


def _audit_entries(data_dir: Path) -> list[dict[str, Any]]:
    import sqlite3

    with sqlite3.connect(data_dir / "mappings.db") as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute("SELECT * FROM dify_login_audit")]


def test_the_account_email_is_deterministic_and_undeliverable() -> None:
    assert account_email_for(COMPANY_USER_ID, environment=ENVIRONMENT) == account_email_for(
        COMPANY_USER_ID, environment=ENVIRONMENT
    )
    assert account_email_for(COMPANY_USER_ID, environment=ENVIRONMENT).endswith("@aiops-login.invalid")


def test_the_same_company_user_in_two_environments_is_two_dify_accounts() -> None:
    """#864 的回归判据：**同一个公司用户 id、两个环境 ⇒ 两个邮箱**。

    两套 UPMS 是两套独立数据库，`sys_user.id` 各自生成；撞号时如果邮箱只按 id 派生，
    两个不同的人会映射到**同一个 Dify 账号**（账号是全局的，不属于任何 workspace），
    于是 B 环境的代理能为它签会话、进 A 环境那个人的 workspace。这是越权，不是登录失败。

    判据钉两件事，缺一不可：
    - 两个环境给出**不同的**邮箱（隔离）；
    - 同一环境内仍然**确定性**（同一用户二次登录不能换账号，否则历史编辑与发布记录会断）。
    """
    a = account_email_for("1454348737375174658", environment="41")
    b = account_email_for("1454348737375174658", environment="95")

    assert a != b, f"两个环境给了同一个邮箱 —— 撞号时会串到同一个 Dify 账号：{a}"
    assert a == account_email_for("1454348737375174658", environment="41"), "同一环境内不确定"
    assert a.startswith("41-") and b.startswith("95-")
    assert a.endswith("@aiops-login.invalid") and b.endswith("@aiops-login.invalid")


def test_two_environment_labels_cannot_normalize_into_the_same_prefix() -> None:
    """#864 评审：环境**不归一化**，所以两个不同的字符串不可能折成同一个前缀。

    第一版把环境也用"把不安全字符换成 `-`"处理 —— 于是 `prod.41` 与 `prod/41` 都成了
    `prod-41`，两个部署可以配出两个不同的字符串、却仍然落到同一个 Dify 账号，
    正好把这条缺陷放回来。

    判据：任何含非规范字符的环境**直接报错**，不替换、不猜。
    """
    from dify_login_proxy.provision import DifyProvisionError

    for bad in ("prod.41", "prod/41", "prod 41", "Prod-41", "-41", "41-", "a" * 40):
        with pytest.raises(DifyProvisionError):
            account_email_for(COMPANY_USER_ID, environment=bad)

    # 规范形式照常工作，且**互为不同**
    assert account_email_for(COMPANY_USER_ID, environment="prod-41") != account_email_for(
        COMPANY_USER_ID, environment="prod_41"
    )
    assert account_email_for(COMPANY_USER_ID, environment="prod-41") == account_email_for(
        COMPANY_USER_ID, environment="prod-41"
    )


def test_an_empty_environment_is_a_configuration_error_not_a_silent_fallback() -> None:
    """环境为空必须**报错**，不能回落成"只按 id"——那正好把缺陷放回来。

    这条比"格式对不对"重要：`AIOPS_LOGIN_PROXY_ENVIRONMENT` 的默认值如果是空串，
    漏配的部署会静默退化成旧行为（撞号共享账号），而启动一切正常。

    两个入口都要拒：派生函数本身，以及构造 settings 的时候（后者更早、更容易被发现）。
    """
    from dify_login_proxy.provision import DifyProvisionError

    for empty in ("", "   ", "-"):
        with pytest.raises(DifyProvisionError):
            account_email_for(COMPANY_USER_ID, environment=empty)
        with pytest.raises(DifyProvisionError):
            DifyConsoleSettings(base_url="http://dify.invalid", secret_key=SECRET_KEY, environment=empty)


def test_settings_reject_a_non_canonical_environment_at_construction() -> None:
    """构造 settings 时必须用**与派生同一条**判据，不能只查"非空"。

    否则 `prod.41` 能让代理**正常启动**，然后在每一个已授权用户登录时抛
    `DifyProvisionError` —— 那表现成"登录服务坏了"，不是"配置写错了"。
    一个配置错误必须在启动时报。
    """
    from dify_login_proxy.provision import DifyProvisionError

    with pytest.raises(DifyProvisionError):
        DifyConsoleSettings(base_url="http://dify.invalid", secret_key=SECRET_KEY, environment="prod.41")

    # 规范形式照常构造
    settings = DifyConsoleSettings(
        base_url="http://dify.invalid", secret_key=SECRET_KEY, environment="prod-41"
    )
    assert settings.environment == "prod-41"


def test_the_captcha_is_relayed_as_an_image(stack) -> None:
    connection = http.client.HTTPConnection(stack[0].removeprefix("http://"))
    connection.request("GET", f"{CAPTCHA_ROUTE}?randomStr=abc123")
    response = connection.getresponse()
    body = response.read()
    content_type = response.getheader("Content-Type", "")
    connection.close()
    assert response.status == 200
    assert content_type.startswith("image/")
    assert body.startswith(b"\xff\xd8\xff"), "不是一张 JPEG"


def test_the_captcha_request_does_not_pin_an_accept_type(stack) -> None:
    """代理取验证码时**不得**指定 Accept（生产网关按 Accept 过滤，非 `*/*` 一律 404）。

    2026-10-16 部署后实测：第一版发 `Accept: image/jpeg` ⇒ 公司网关回 **404**，
    表现为"验证码取不到"，完全看不出是内容协商。54 个单测当时全绿 —— 因为替身
    不看 Accept。**替身现在复现这个行为**，于是这条用例会红在 `fetch_captcha` 上，
    而不是等到真上游。

    `_FakeCompany` 的地址从它自己的 `_serve` 拿不到（fixture 只 yield 了代理），
    所以直接复用 fixture 里那个假公司的 URL —— 见 fixture 顶部。
    """
    from dify_login_proxy.company import CompanyAuthSettings, fetch_captcha

    settings = CompanyAuthSettings(base_url=_FAKE_COMPANY_URL, client_type="admin")
    body, content_type = fetch_captcha(settings, "abc123")
    assert body.startswith(b"\xff\xd8\xff")
    assert content_type.startswith("image/")


# --------------------------------------------------------------------------- #
# 反例：该拒的必须拒                                                           #
# --------------------------------------------------------------------------- #


def test_a_user_without_the_edit_permission_is_refused_and_dify_is_never_called(stack) -> None:
    """无编辑权限码 ⇒ 拒绝，且**不开户**（用户故事 4：明确告诉他去找谁开权限）。"""
    _FakeCompany.permissions = ["some:other:permission"]
    status, payload, _ = _login(stack[0])
    assert status == 403
    assert "可编辑智能体" in payload["reason"]
    assert _FakeDify.calls == [], "没有编辑权限却调用了 Dify —— 会开出不该有的账号"


def test_a_wrong_password_is_refused_without_touching_dify(stack) -> None:
    """公司登录失败（200 + ``code:-1000``）⇒ 可读原因，且**不调用 Dify**。"""
    _FakeCompany.fail_login = "password"
    status, payload, _ = _login(stack[0])
    assert status == 403
    assert "密码" in payload["reason"]
    assert _FakeDify.calls == []


@pytest.mark.parametrize(
    ("branch", "expected"),
    [
        ("wrong", "验证码不正确或已失效"),
        ("stale", "验证码不正确或已失效"),
        ("empty", "验证码不正确或已失效"),
    ],
)
def test_the_captcha_filters_428_is_a_rejection_not_an_outage(stack, branch, expected) -> None:
    """验证码被公司拒绝 ⇒ **运营的输入问题**，不是"服务不可用"。

    这是本票的回归判据。真网关对三个验证码分支都回 428（2026-10-19 在 41 上实测），
    而通用默认只把 401/403 认作凭据拒绝 ⇒ 428 落进"上游不可用"，运营输错一次验证码就
    被告知"公司登录服务暂时不可用"。

    判据钉的是**状态码与文案**，不是"服务不可用这句话有没有出现"—— 后者在没有网络
    的替身里永远成立，正是这种形状让缺陷绿了三周。
    """
    _FakeCompany.captcha_fail = branch
    status, payload, _ = _login(stack[0])
    assert status == 403, f"{branch}: 验证码拒绝被当成了上游故障（{status}）"
    assert expected in payload["reason"], payload["reason"]
    assert "暂时不可用" not in payload["reason"]
    assert _FakeDify.calls == [], "验证码没过却调用了 Dify"


def test_a_gateway_level_rejection_is_not_blamed_on_the_operator(stack) -> None:
    """登录端点上的 401/403 是**网关的问题**，不是"你密码错了"。

    实测（2026-10-19）：密码错是 **200 + `code:-1000`**；401/403 意味着网关自己拒了
    （我们配的 Basic 凭据、来源限制、网关故障）。把它说成"你输错了"会把运维引去查一个
    不存在的输错 —— 与本次要修的缺陷是同一类错误，方向相反。

    判据：401 ⇒ 502 + 「暂时不可用」，且**不是**「密码不正确」。
    """
    _FakeCompany.gateway_reject = "gateway"
    status, payload, _ = _login(stack[0])
    assert status == 502, f"网关拒绝被说成了运营输错：{status} {payload}"
    assert "暂时不可用" in payload["reason"]
    assert "密码" not in payload["reason"]


def test_a_genuinely_unreachable_company_is_still_reported_as_an_outage(stack, monkeypatch) -> None:
    """反向判据：真的连不上公司时**仍然**是 502 + 「暂时不可用」。

    没有这一条，把 428 归成拒绝的修法可以顺手把所有失败都说成"你输错了" ——
    那对运营更糟：他会一直重试一个已经挂掉的上游。

    打在 ``urlopen`` 而不是 ``request_json`` 上：要走的正是**分类管线**本身
    （传输故障 → unavailable），把那一步短路掉就把这段判据测没了。
    """
    import urllib.request

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise ConnectionError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    status, payload, _ = _login(stack[0])
    assert status == 502
    assert "暂时不可用" in payload["reason"]


def test_the_password_is_sent_aes_encrypted_never_plaintext(stack) -> None:
    """公司网关要求 AES：明文出去会被解成乱码（表现为登录失败）。"""
    _login(stack[0], password="my-secret-pw")
    seen = _FakeCompany.seen_password
    assert seen and seen != "my-secret-pw"
    assert "my-secret-pw" not in seen


def test_a_browser_supplied_company_token_is_ignored(stack) -> None:
    """浏览器塞一个公司令牌到请求里 —— 它不参与登录，身份只来自代理自己的交换。"""
    base, data_dir = stack
    forged = sign_console_jwt({"id": "ATTACKER", "username": "attacker"}, "made-up-key")
    connection = http.client.HTTPConnection(base.removeprefix("http://"))
    connection.request(
        "POST",
        LOGIN_ROUTE,
        body=json.dumps({"username": "zhang", "password": "pw", "randomStr": "abc123", "code": "1234"}),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {forged}",
            "X-Company-Token": forged,
            **TLS_HEADERS,
        },
    )
    response = connection.getresponse()
    response.read()
    connection.close()
    assert response.status == 200
    # 映射表里落的必须是**公司交换**得到的用户，不是令牌里的 ATTACKER。
    me = _proxy_mapping(data_dir)
    assert me["company_user_id"] == COMPANY_USER_ID
    assert me["company_user_id"] != "ATTACKER"


def _proxy_mapping(data_dir: Path) -> dict[str, Any]:
    import sqlite3

    with sqlite3.connect(data_dir / "mappings.db") as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute("SELECT * FROM dify_login_mappings").fetchone()
    return dict(row)


def test_a_plaintext_entry_never_receives_company_credentials(stack) -> None:
    """明文入口不收口令 —— 而且**一个请求都不往公司发**。

    10008 是 `listen 10008` 的明文入口、公网可达，与 TLS 入口共用同一份 nginx 配置。
    实测（2026-10-19）：向它 POST 一个明文 password，代理照常 AES 加密后发往公司。

    那句「公司密码不得经明文 HTTP 传输」原本只看**配置字符串**
    （`AIOPS_LOGIN_PROXY_PUBLIC_ORIGIN` 是不是 https），证明不了**这一次**请求从哪进来。

    ## 判据为什么钉"公司零调用"

    只看状态码不够：代理完全可以在拒掉之前先把口令发出去（那就是真正的泄漏）。
    `_FakeCompany.calls` 里有任何一条，就说明口令已经离开过这台机器。
    """
    _FakeCompany.calls = []
    base = stack[0]
    connection = http.client.HTTPConnection(base.removeprefix("http://"))
    connection.request(
        "POST",
        LOGIN_ROUTE,
        body=json.dumps(
            {"username": "zhang", "password": "plaintext-secret", "randomStr": "abc123", "code": "1234"}
        ),
        headers={"Content-Type": "application/json"},  # 没有 X-Forwarded-Proto ⇒ 明文
    )
    response = connection.getresponse()
    payload = json.loads(response.read())
    connection.close()

    assert response.status == 400, f"明文入口收下了口令：{response.status} {payload}"
    assert "https" in payload["reason"], payload["reason"]
    assert _FakeCompany.calls == [], f"口令已经发往公司：{_FakeCompany.calls}"


def test_a_plain_http_forwarded_proto_is_also_refused(stack) -> None:
    """nginx 明说 `http` 时同样拒绝 —— 判据是"是不是 https"，不是"头在不在"。"""
    status, payload, _ = _call(
        stack[0],
        LOGIN_ROUTE,
        {"username": "zhang", "password": "pw", "randomStr": "abc123", "code": "1234"},
        headers={"X-Forwarded-Proto": "http"},
    )
    assert status == 400
    assert _FakeCompany.calls == []


def test_the_captcha_is_still_relayed_over_plain_http(stack) -> None:
    """验证码取图不受影响：它不含凭据，而且登录页在揭示错误之前就要先把图显示出来。

    拦住它只会让明文入口的页面变成一张空白图，把"你走错了入口"藏起来。
    """
    connection = http.client.HTTPConnection(stack[0].removeprefix("http://"))
    connection.request("GET", f"{CAPTCHA_ROUTE}?randomStr=abc123")
    response = connection.getresponse()
    body = response.read()
    connection.close()
    assert response.status == 200
    assert body.startswith(b"\xff\xd8\xff")


def test_repeated_failures_trigger_backoff(stack) -> None:
    """连续失败退避：阈值一到就 429，不给继续猜密码。"""
    _FakeCompany.fail_login = "password"
    statuses = [_login(stack[0])[0] for _ in range(4)]
    assert 429 in statuses, f"没有触发退避：{statuses}"
    assert statuses[-1] == 429


def test_one_operator_failing_does_not_lock_out_everyone_else(stack) -> None:
    """退避的来源是**运营的地址**，不是 nginx 的。

    这个进程只监听回环，所有浏览器都经宿主 nginx 进来 ⇒ ``client_address`` 恒为
    127.0.0.1。按它计数等于把来源这一维抹平成常量（2026-10-19 在 41 实测：6 个不同
    用户名连续失败，第 5 个起全部 429，窗口 300 秒）。nginx 已经设了 ``X-Real-IP``。

    判据：同一条代理连接、6 个**不同**来源地址各失败一次 ⇒ 没有一个被 429。
    """
    _FakeCompany.fail_login = "password"
    statuses = [
        _login(stack[0], headers={"X-Real-IP": f"203.0.113.{n}"}, username=f"operator-{n}")[0]
        for n in range(1, 7)
    ]
    assert 429 not in statuses, f"一个运营的失败锁死了其他人：{statuses}"


def test_the_same_source_still_backs_off(stack) -> None:
    """反向判据：**同一个**来源连续失败仍然退避 —— 修来源判定不能把退避本身修没了。"""
    _FakeCompany.fail_login = "password"
    statuses = [_login(stack[0], headers={"X-Real-IP": "203.0.113.9"}, username="zhang")[0] for _ in range(4)]
    assert statuses[-1] == 429, f"同一来源却没有退避：{statuses}"


def test_rotating_both_keys_still_hits_a_global_cap(stack) -> None:
    """伪造来源头 + 轮换用户名**不能换来无限次尝试**。

    Devin 在 PR #851 指出：能连上 10119 的本机进程同样能自带 `X-Real-IP`，轮换它加
    轮换用户名就能同时绕过 `src:` 与 `acct:` 两条键。应用层分不出"这是 nginx 还是本机
    进程"，所以不假装能分 —— 另记一条与来源无关的全局键，把收益封在倍数以内。

    fixture 的阈值是 3、倍数 5 ⇒ 第 16 次必然 429。
    """
    _FakeCompany.fail_login = "password"
    statuses = [
        _login(stack[0], headers={"X-Real-IP": f"198.51.100.{n}"}, username=f"rotating-{n}")[0]
        for n in range(1, 20)
    ]
    assert 429 in statuses, f"轮换两条键就绕过了退避：{statuses}"
    assert statuses[:15] == [403] * 15, statuses[:15]


def test_the_same_account_backs_off_across_sources(stack) -> None:
    """账号这个键仍然跨来源生效：换 IP 不能换来无限次猜同一个账号。"""
    _FakeCompany.fail_login = "password"
    statuses = [
        _login(stack[0], headers={"X-Real-IP": f"203.0.113.{n}"}, username="zhang")[0] for n in range(1, 5)
    ]
    assert statuses[-1] == 429, f"换来源就绕过了账号退避：{statuses}"


def test_a_logged_rejection_carries_a_result_code_and_no_secrets(stack, caplog) -> None:
    """失败必须留下**可据以行动**的一行：结果码 + 来源，且不含任何凭据。

    这一条来自一次真实的排查代价：2026-10-19 的那次 502 在 journal 里只有
    ``"POST /__aiops/login" 502``，八种成因无法区分，只能靠回放重建。
    """
    _FakeCompany.fail_login = "password"
    with caplog.at_level("WARNING", logger="aiops.dify_login_proxy.server"):
        _login(stack[0], password="super-secret-pw", headers={"X-Real-IP": "203.0.113.77"})
    messages = [r.getMessage() for r in caplog.records]
    assert any("COMPANY_LOGIN_REJECTED" in m for m in messages), messages
    assert any("203.0.113.77" in m for m in messages), "来源没进日志，退避问题无从查起"
    joined = "\n".join(messages)
    assert "super-secret-pw" not in joined
    assert "1234" not in joined, "验证码字符不得进日志"


def test_a_forged_x_forwarded_for_does_not_change_the_source(stack) -> None:
    """只认 ``X-Real-IP``（nginx 覆盖写），不认客户端可自带的 ``X-Forwarded-For``。

    采信后者等于给"换一个假 IP 绕过退避"开门。

    判据方向要看清：6 个**不同**用户名、每个带一个新的 ``X-Forwarded-For``。若那个头
    被当成了来源，6 次都会是 403（各自独立）；实际应当仍然是同一个来源 ⇒ 第 4 次起 429。
    """
    _FakeCompany.fail_login = "password"
    statuses = [
        _login(stack[0], headers={"X-Forwarded-For": f"198.51.100.{n}"}, username=f"spoof-{n}")[0]
        for n in range(1, 7)
    ]
    assert 429 in statuses, f"X-Forwarded-For 被当成了来源，退避被绕过：{statuses}"


# --------------------------------------------------------------------------- #
# TLS 硬前置                                                                  #
# --------------------------------------------------------------------------- #


def test_the_proxy_refuses_a_non_https_public_origin() -> None:
    with pytest.raises(NotReady):
        assert_public_origin_is_https("http://console.example")
    assert assert_public_origin_is_https("https://console.example/") == "https://console.example"


def test_login_proxy_settings_refuse_to_build_without_https(tmp_path: Path) -> None:
    with pytest.raises(NotReady):
        LoginProxySettings(
            listen_host="127.0.0.1",
            listen_port=10119,
            public_origin="http://console.example",
            company=CompanyAuthSettings(base_url="http://company.invalid", encode_key=AES_KEY),
            dify=DifyConsoleSettings(
                base_url="http://dify.invalid", secret_key=SECRET_KEY, environment=ENVIRONMENT
            ),
            data_dir=str(tmp_path),
            edit_permission=EDIT_PERMISSION,
        )


# --------------------------------------------------------------------------- #
# 会话形状（与 Dify 的约定）                                                   #
# --------------------------------------------------------------------------- #


def test_the_minted_session_has_the_shape_dify_verifies() -> None:
    """载荷必须与 `get_account_jwt_token_for_account_id` 逐字段一致。"""
    import base64

    session = mint_console_session(
        DIFY_ACCOUNT_ID,
        secret_key=SECRET_KEY,
        deployment_edition="COMMUNITY",
        access_expire_minutes=60,
    )
    parts = session.access_token.split(".")
    assert len(parts) == 3
    payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=="))
    assert payload["user_id"] == DIFY_ACCOUNT_ID
    assert payload["iss"] == "COMMUNITY"
    assert payload["sub"] == "Console API Passport"
    # csrf 的 sub 必须是 user_id（Dify 的 check_csrf_token 要求）。
    csrf = json.loads(base64.urlsafe_b64decode(session.csrf_token.split(".")[1] + "=="))
    assert csrf["sub"] == DIFY_ACCOUNT_ID


# --------------------------------------------------------------------------- #
# #779 账号生命周期：登录时按权限码封禁/解封（自签模型下封禁是**我们自己的映射**）  #
# --------------------------------------------------------------------------- #


def _audit(data_dir: Path) -> list[dict[str, Any]]:
    import sqlite3

    with sqlite3.connect(data_dir / "mappings.db") as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute("SELECT * FROM dify_login_audit ORDER BY id").fetchall()
    return [dict(row) for row in rows]


def _status(data_dir: Path) -> str:
    import sqlite3

    with sqlite3.connect(data_dir / "mappings.db") as connection:
        row = connection.execute("SELECT status FROM dify_login_mappings LIMIT 1").fetchone()
    return str(row[0]) if row else ""


def test_losing_the_edit_permission_disables_the_mapping(stack) -> None:
    """失权后的下一次登录：被拒，且映射置为 disabled，审计记 `revoked`。

    "封禁"在自签模型下是我们自己的映射状态（Dify 无 ban 接口、成员移除不可逆，见代码注释）。
    """
    base, data_dir = stack
    assert _login(base)[0] == 200
    assert _status(data_dir) == "active"

    _FakeCompany.permissions = []  # 公司侧撤掉了编辑权限码
    status, payload, _ = _login(base)
    assert status == 403
    assert "可编辑智能体" in payload["reason"]
    assert _status(data_dir) == "disabled"
    assert any(row["action"] == "revoked" for row in _audit(data_dir))


def test_regaining_the_permission_reactivates_the_mapping(stack) -> None:
    """重新获得权限码后再登录：放行，映射改回 active，审计记 `reactivated`。

    这是与封禁**可逆**的那一半 —— 没有它，"撤权"就成了一次性死刑。
    """
    base, data_dir = stack
    assert _login(base)[0] == 200
    _FakeCompany.permissions = []
    assert _login(base)[0] == 403
    assert _status(data_dir) == "disabled"

    _FakeCompany.permissions = [EDIT_PERMISSION]
    status, _, _ = _login(base)
    assert status == 200
    assert _status(data_dir) == "active"
    assert any(row["action"] == "reactivated" for row in _audit(data_dir))


def test_a_bad_password_never_disables_the_mapping(stack) -> None:
    """公司登录**失败**（密码错）绝不封禁 —— 一次手误不该变成一次锁定。"""
    base, data_dir = stack
    assert _login(base)[0] == 200
    _FakeCompany.fail_login = "password"
    assert _login(base)[0] == 403
    assert _status(data_dir) == "active", "密码错把映射封了 —— 会把一次手误变成一次锁定"
    assert not any(row["action"] == "revoked" for row in _audit(data_dir))


def test_a_never_authorised_user_is_denied_and_never_provisioned(stack) -> None:
    """从头就没有编辑权限码 ⇒ 拒绝、**不开户**、审计记 denied。"""
    base, data_dir = stack
    _FakeCompany.permissions = []
    assert _login(base)[0] == 403
    assert _FakeDify.calls == []
    assert any(row["action"] == "denied" for row in _audit(data_dir))


def test_the_session_lifetime_defines_the_revocation_window(stack) -> None:
    """撤权窗口 = 会话寿命：`access` 与 `refresh` 的 Max-Age 必须**相等且等于配置值**。

    会话是无状态的（Dify 不查会话存储），所以一枚已签出的令牌在它的有效期里一直有效 ——
    部署要把这个窗口调小只能靠这个配置，测试钉住"两个都跟着它走"。
    """
    base, _ = stack
    _, _, headers = _login(base)
    cookies = headers["set-cookie-all"]
    ages = [segment.strip() for segment in cookies.split(";") if segment.strip().startswith("Max-Age=")]
    assert ages, cookies
    assert set(ages) == {"Max-Age=3600"}, f"access/refresh 寿命不一致或不是配置值：{ages}"


# --------------------------------------------------------------------------- #
# #780 发布权查询端点：验我们自签的会话 → 查映射 → 答能不能发布                    #
# --------------------------------------------------------------------------- #


def _check_publish(base: str, session: str) -> dict[str, Any]:
    connection = http.client.HTTPConnection(base.removeprefix("http://"))
    connection.request(
        "POST",
        PUBLISH_CHECK_ROUTE,
        body=json.dumps({"session": session}),
        headers={"Content-Type": "application/json"},
    )
    response = connection.getresponse()
    payload = json.loads(response.read())
    connection.close()
    return payload


def _login_and_get_session(base: str) -> str:
    """登录一次，取**我们下发的 access token**（Dify 会话 cookie 的值）。"""
    import re

    _, _, headers = _login(base)
    cookies = headers["set-cookie-all"]
    match = re.search(r"(?<!refresh_)(?<!csrf_)access_token=([^;]+)", cookies)
    assert match, cookies
    return match.group(1)


def test_the_publish_check_allows_a_session_whose_user_has_the_publish_permission(stack) -> None:
    base, data_dir = stack
    session = _login_and_get_session(base)
    # 默认只有编辑权码 ⇒ 拒。
    denied = _check_publish(base, session)
    assert denied["allowed"] is False
    assert denied["reason"] == "MISSING_PUBLISH_PERMISSION"
    # 给上发布权码再登录一次 ⇒ 放行，且带回审计要的三个字段。
    _FakeCompany.permissions = [EDIT_PERMISSION, PUBLISH_PERMISSION]
    session2 = _login_and_get_session(base)
    allowed = _check_publish(base, session2)
    assert allowed["allowed"] is True
    assert allowed["company_user_id"] == COMPANY_USER_ID
    assert allowed["dify_account_id"]


def test_the_publish_check_refuses_a_forged_session(stack) -> None:
    """伪造/无效会话 ⇒ 拒，且**不透露**是"没这个映射"还是"会话无效"以外的细节。"""
    base, _ = stack
    forged = sign_console_jwt({"user_id": DIFY_ACCOUNT_ID, "exp": 4102444800}, "wrong-key")
    verdict = _check_publish(base, forged)
    assert verdict["allowed"] is False
    assert verdict["reason"] == "SESSION_INVALID"


def test_the_publish_check_refuses_an_account_with_no_mapping(stack) -> None:
    """会话是我们签的，但那个 Dify 账号不在映射表里 ⇒ NO_MAPPING。"""
    base, _ = stack
    orphan = mint_console_session(
        "11111111-2222-3333-4444-555555555555",
        secret_key=SECRET_KEY,
        deployment_edition="COMMUNITY",
        access_expire_minutes=60,
    )
    verdict = _check_publish(base, orphan.access_token)
    assert verdict["allowed"] is False
    assert verdict["reason"] == "NO_MAPPING"


def test_settings_reject_a_session_lifetime_outside_the_allowed_range() -> None:
    """会话寿命在**构造时**校验，不在登录时（ADR-0136）。

    这枚 cookie 是永久凭据而不是"记住我"的开关：拿到它就拿到该账号。所以上限存在
    （一年），下界也存在（1 分钟，否则等于每次请求后立刻失效）。一个配置失误必须在
    启动时报，不能表现成"登录服务坏了"——与上面 environment 那条判据同一形状。
    """
    from dify_login_proxy.provision import DifyProvisionError

    for bad in (0, -1, 366 * 24 * 60 + 1):
        with pytest.raises(DifyProvisionError):
            DifyConsoleSettings(
                base_url="http://dify.invalid",
                secret_key=SECRET_KEY,
                environment="prod-41",
                access_expire_minutes=bad,
            )


def test_a_long_lived_session_is_signed_and_its_cookie_has_no_expiry_cap_below_it() -> None:
    """**30 天的会话真的签得出来，且 cookie 的 Max-Age 跟着它走。**

    这是运营报的那个缺陷的判据：登录状态维持不了很久。`refresh` 与 `access` 同值、
    代理没有刷新端点，所以 `exp` 与 `Max-Age` **就是**两次登录之间能待多久。
    """
    from dify_login_proxy.core import mint_console_session

    thirty_days = 30 * 24 * 60
    session = mint_console_session(
        OWNER_ACCOUNT_ID,
        secret_key=SECRET_KEY,
        deployment_edition="COMMUNITY",
        access_expire_minutes=thirty_days,
    )

    cookies = session.cookies(secure=True)
    assert all(f"Max-Age={thirty_days * 60}" in c for c in cookies), cookies

    # 令牌本身也远未过期：解出来核 exp。
    import time as _time

    from dify_login_proxy.core import verify_console_jwt

    claims = verify_console_jwt(session.access_token, SECRET_KEY)
    assert claims is not None
    assert claims["exp"] - int(_time.time()) > 29 * 24 * 60 * 60


def test_a_tenant_account_publishes_in_its_own_workspace_without_the_global_code(stack) -> None:
    """ADR-0139：租户账号在自己 workspace 里发布，**不要**平台全局发布码。

    隔离在 workspace 那一层（ADR-0073 已把发布钉死在发起人所在的 workspace），所以这道
    门与准入是同一条边界。这条同时钉住"映射里有 workspace_joined 才算数"—— 它是
    "这个人已经在他自己的 workspace 里"的本地事实（ADR-0072）。
    """
    base, data_dir = stack
    _FakeCompany.permissions = [EDIT_PERMISSION]  # 只有编辑码，没有平台发布码
    session = _login_and_get_session(base)

    assert _check_publish(base, session)["allowed"] is False, "登录时还没 join 过 —— 不该放行"

    # 模拟一次成功的 join（`_workspace_joined_once` 不在这里重跑整条链）。
    import sqlite3

    with sqlite3.connect(data_dir / "mappings.db") as connection:
        connection.execute(
            "UPDATE dify_login_mappings SET workspace_id = ?, workspace_joined = 1", ("ws-tenant",)
        )
    assert _check_publish(base, session)["allowed"] is True


def test_a_platform_account_still_needs_the_global_publish_code(stack) -> None:
    """平台账号（`type=-1`）**没有**平台发布码 ⇒ 仍然拒。

    反向判据：把那句的 `tenant_account` 判断删掉，`system` 这类账号会因为"有 workspace"
    直接拿到发布权 —— 而它所在的平台 workspace 是所有人共用的一间。
    """
    base, data_dir = stack
    _FakeCompany.permissions = [EDIT_PERMISSION]
    session = _login_and_get_session(base)
    import sqlite3

    with sqlite3.connect(data_dir / "mappings.db") as connection:
        connection.execute(
            "UPDATE dify_login_mappings SET user_type = ?, workspace_joined = 1",
            ("-1",),
        )
    assert _check_publish(base, session)["allowed"] is False
    assert _check_publish(base, session)["reason"] == "MISSING_PUBLISH_PERMISSION"


def test_publish_check_refuses_session_after_logout(stack) -> None:
    base, _ = stack
    session = _login_and_get_session(base)
    assert _check_publish(base, session)["dify_account_id"]
    status, _, _ = _call(
        base,
        LOGOUT_ROUTE,
        headers={"Cookie": "__Host-access_token=" + session},
    )
    assert status == 200
    assert _check_publish(base, session) == {"allowed": False, "reason": "SESSION_LOGIN_REQUIRED"}


def test_operator_token_endpoint_requires_separate_key_and_real_session(tmp_path, monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace

    from dify_login_proxy.server import LoginProxyHandler

    key = "separate-operator-trial-key-" + "a" * 32
    settings = LoginProxySettings(
        listen_host="127.0.0.1",
        listen_port=0,
        public_origin="https://console.example",
        company=CompanyAuthSettings(base_url="http://127.0.0.1:1"),
        dify=DifyConsoleSettings(
            base_url="http://127.0.0.1:1", secret_key=SECRET_KEY, environment=ENVIRONMENT
        ),
        data_dir=str(tmp_path),
        edit_permission=EDIT_PERMISSION,
        operator_trial_key=key,
    )
    seen = []

    def read(session):
        seen.append(session)
        return {"token": "company-private", "user_id": "u", "tenant_id": "t"} if session == "valid" else None

    handler = type(
        "OperatorLoginHandler",
        (LoginProxyHandler,),
        {"settings": settings, "service": SimpleNamespace(operator_token=read)},
    )
    server, base = _serve(handler)
    try:
        path = "/__aiops/internal/operator-token"
        assert _call(base, path, {"session": "valid"})[0] == 403
        assert seen == []
        status, body, headers = _call(
            base, path, {"session": "valid"}, headers={"Authorization": "Bearer " + key}
        )
        assert status == 200 and body["token"] == "company-private" and headers["cache-control"] == "no-store"
        assert _call(base, path, {"session": "wrong"}, headers={"Authorization": "Bearer " + key})[0] == 403
        handler.settings = replace(settings, operator_trial_key="")
        assert _call(base, path, {"session": "valid"}, headers={"Authorization": "Bearer " + key})[0] == 403
    finally:
        server.shutdown()
        server.server_close()


def test_same_company_token_does_not_exchange_console_sessions_between_environments(tmp_path):
    """共享公司签名与同号主体时，只有本环境亲自登录建立的会话可换取业务凭据。"""
    from http.cookies import SimpleCookie

    _FakeCompany.calls = []
    _FakeCompany.permissions = [EDIT_PERMISSION]
    _FakeCompany.fail_login = _FakeCompany.captcha_fail = _FakeCompany.gateway_reject = ""
    company, company_url = _serve(_FakeCompany)
    proxies = []
    key = "isolated-login-exchange-" + "a" * 32
    accounts = ["b647e9c0-1111-4222-8333-444455556666", "c758f0d1-2222-4333-8444-555566667777"]
    try:
        for environment, account in zip(("env-a", "env-b"), accounts, strict=True):
            settings = LoginProxySettings(
                listen_host="127.0.0.1",
                listen_port=0,
                public_origin="https://console.example",
                company=CompanyAuthSettings(base_url=company_url, encode_key=AES_KEY),
                dify=DifyConsoleSettings(
                    base_url="http://127.0.0.1:1", secret_key=SECRET_KEY, environment=environment
                ),
                data_dir=str(tmp_path / environment),
                edit_permission=EDIT_PERMISSION,
                operator_trial_key=key,
            )
            server = make_server(settings)
            # 已开户账号，Dify映射分别属于两个环境；公司用户/租户编号故意完全相同。
            server.RequestHandlerClass.service.store.upsert(
                company_user_id=COMPANY_USER_ID,
                username="zhang",
                tenant_id="T-1",
                dify_account_id=account,
                dify_email=account_email_for(COMPANY_USER_ID, environment=environment),
                permissions=(EDIT_PERMISSION,),
            )
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            proxies.append((server, thread, f"http://127.0.0.1:{server.server_address[1]}"))

        def exchange(base, session):
            return _call(
                base,
                "/__aiops/internal/operator-token",
                {"session": session},
                headers={"Authorization": "Bearer " + key},
            )

        # 签名有效且账号已登记，也不等于该会话在这里完成过公司登录。
        unbound = mint_console_session(
            accounts[1], secret_key=SECRET_KEY, deployment_edition="COMMUNITY", access_expire_minutes=60
        ).access_token
        assert exchange(proxies[1][2], unbound)[0] == 403
        assert _check_publish(proxies[1][2], unbound) == {
            "allowed": False,
            "reason": "SESSION_LOGIN_REQUIRED",
        }
        sessions, tokens = [], []
        for _, _, base in proxies:
            status, body, headers = _login(base)
            assert status == 200 and body["ok"] is True
            cookies = SimpleCookie()
            cookies.load(headers["set-cookie-all"])
            session = cookies["__Host-access_token"].value
            status, result, _ = exchange(base, session)
            assert status == 200
            assert result["user_id"] == COMPANY_USER_ID and result["tenant_id"] == "T-1"
            sessions.append(session)
            tokens.append(result["token"])

        assert tokens[0] == tokens[1]  # 最弱的旧公司令牌条件，隔离不能靠令牌文本不同。
        assert sessions[0] != sessions[1]
        for index, (_, _, base) in enumerate(proxies):
            assert exchange(base, sessions[1 - index])[0] == 403
            assert exchange(base, tokens[index])[0] == 403
            assert exchange(base, sessions[index])[0] == 200
            assert "company_user_id" not in _check_publish(base, sessions[1 - index])
            assert _check_publish(base, sessions[index])["company_user_id"] == COMPANY_USER_ID
        _call(
            proxies[0][2],
            LOGOUT_ROUTE,
            headers={"Cookie": "__Host-access_token=" + sessions[0]},
        )
        assert exchange(proxies[0][2], sessions[0])[0] == 403
        assert exchange(proxies[1][2], sessions[1])[0] == 200
        assert _check_publish(proxies[0][2], sessions[0]) == {
            "allowed": False,
            "reason": "SESSION_LOGIN_REQUIRED",
        }
        assert _check_publish(proxies[1][2], sessions[1])["company_user_id"] == COMPANY_USER_ID
    finally:
        for server, thread, _ in proxies:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
        company.shutdown()
        company.server_close()


@pytest.mark.parametrize("extra_cookie", ["", "broken; ", 'bad="unterminated; '])
def test_native_logout_revokes_binding_and_forwards_only_current_session(stack, extra_cookie):
    from http.cookies import SimpleCookie

    base, _ = stack
    _, _, headers = _login(base)
    cookies = SimpleCookie()
    cookies.load(headers["set-cookie-all"])
    session = cookies["__Host-access_token"].value
    csrf = cookies["__Host-csrf_token"].value
    assert _check_publish(base, session)["company_user_id"] == COMPANY_USER_ID
    status, _, _ = _call(
        base, "/console/api/logout", {}, headers={"Cookie": "__Host-access_token=" + session}
    )
    assert status == 403
    assert _check_publish(base, session)["company_user_id"] == COMPANY_USER_ID
    status, body, headers = _call(
        base,
        "/console/api/logout",
        {},
        headers={
            "Cookie": extra_cookie + f"__Host-access_token={session}; __Host-csrf_token={csrf}",
            "X-CSRF-Token": csrf,
        },
    )
    assert status == 200 and body == {"result": "success"}
    assert "Max-Age=0" in headers["set-cookie-all"]
    assert "POST /console/api/logout" in _FakeDify.calls
    assert session in _FakeDify.logout_headers["Cookie"]
    assert _check_publish(base, session) == {"allowed": False, "reason": "SESSION_LOGIN_REQUIRED"}


def test_native_logout_failure_still_revokes_binding(stack, monkeypatch):
    from http.cookies import SimpleCookie

    from aiops_diagnostics.common import bounded_http

    base, _ = stack
    _, _, headers = _login(base)
    cookies = SimpleCookie()
    cookies.load(headers["set-cookie-all"])
    session = cookies["__Host-access_token"].value
    csrf = cookies["__Host-csrf_token"].value

    def failed(*args, **kwargs):
        raise ValueError("upstream-secret-must-not-leak")

    monkeypatch.setattr(bounded_http, "request_json", failed)
    status, body, _ = _call(
        base,
        "/console/api/logout",
        {},
        headers={
            "Cookie": f"__Host-access_token={session}; __Host-csrf_token={csrf}",
            "X-CSRF-Token": csrf,
        },
    )
    assert status == 502 and "upstream-secret" not in json.dumps(body)
    assert _check_publish(base, session) == {"allowed": False, "reason": "SESSION_LOGIN_REQUIRED"}


# D19：同号主体跨环境隔离；真实HTTP替身，不代表生产业务验收。


def get(base, path):
    conn = http.client.HTTPConnection(base.removeprefix("http://"), timeout=5)
    conn.request("GET", path)
    response = conn.getresponse()
    result = response.status, response.read()
    conn.close()
    return result


@pytest.fixture
def environments(tmp_path, monkeypatch):
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    monkeypatch.setattr(urllib.request, "_opener", None)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    servers, companies, gateways, rows, login_keys, bridge_keys = [], {}, {}, [], [], []

    def start(handler=None, *, secure=False, server=None):
        server = server or ThreadingHTTPServer(("127.0.0.1", 0), handler)
        if secure:
            server.socket = tls.wrap_socket(server.socket, server_side=True)
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"{'https' if secure else 'http'}://127.0.0.1:{server.server_port}"

    class Dify(_FakeDify):
        accounts = {}

        def do_POST(self):  # noqa: N802
            body = self._read()
            if self.path.endswith("/members/invite-email"):
                email = body["emails"][0]
                self.accounts[email] = "account-" + email.split("-")[1]
                self._reply({"invitation_results": [{"status": "already_member", "email": email}]})
            else:
                self._reply({"result": "success"})

        def do_GET(self):  # noqa: N802
            if self.path.endswith("/members"):
                self._reply(
                    {
                        "accounts": [
                            {"id": account, "email": email, "role": "editor"}
                            for email, account in self.accounts.items()
                        ]
                    }
                )
            else:
                self._reply({"id": "ws", "role": "owner"})

    dify_url = start(Dify)
    for name in ("env-a", "env-b"):
        company = type(
            "Company",
            (_FakeCompany,),
            {
                "calls": [],
                "permissions": [EDIT_PERMISSION],
                "fail_login": "",
                "captcha_fail": "",
                "gateway_reject": "",
            },
        )
        companies[name] = company
        company_url = start(company, secure=True)

        class Gateway(_FakeDify):
            calls = []

            def do_GET(self):  # noqa: N802
                type(self).calls.append((self.path, dict(self.headers)))
                self._reply({"workspace_id": "ws", "environment": self.environment})

            def do_POST(self):  # noqa: N802
                type(self).calls.append((self.path, dict(self.headers)))
                self._read()
                self._reply({"environment": self.environment})

        gateway = type("Gateway", (Gateway,), {"environment": name, "calls": []})
        gateways[name] = gateway
        gateway_url = start(gateway)
        rows.append(
            {
                "id": name,
                "name": name,
                "enabled": True,
                "gateway_url": gateway_url,
                "cpms_base_url": company_url + "/charging-pile",
                "company_gateway_url": company_url,
                "config_ref": str(tmp_path / (name + ".env")),
                "tenants": [{"id": "T-1", "name": "同号租户", "enabled": True}],
            }
        )
        login_keys.append(
            {
                "id": name,
                "encode_key": AES_KEY,
                "basic_auth": "",
                "client_type": "admin",
                "info_client_type": "",
                "gateway_internal_token": name * 8,
                "operator_trial_key": name * 9,
            }
        )
        bridge_keys.append(
            {"id": name, "publish_key": name * 10, "trial_key": name * 11, "gateway_internal_token": name * 8}
        )
    registry = tmp_path / "registry" / "directory.json"
    apply(registry, rows, expected_revision=0, actor="fixture", managers=[])
    login_file, bridge_file = tmp_path / "login.json", tmp_path / "bridge.json"
    for file, entries in ((login_file, login_keys), (bridge_file, bridge_keys)):
        write_private_text(
            file, json.dumps({"schema": "aiops-console-environments/1", "credentials": entries})
        )
    settings = LoginProxySettings(
        listen_host="127.0.0.1",
        listen_port=0,
        public_origin="https://console.example",
        data_dir=str(tmp_path / "data"),
        company=CompanyAuthSettings(base_url=rows[0]["company_gateway_url"], encode_key=AES_KEY),
        dify=DifyConsoleSettings(base_url=dify_url, secret_key=SECRET_KEY, environment="env-a"),
        owner_user_id=OWNER_ACCOUNT_ID,
        edit_permission=EDIT_PERMISSION,
        gateway_url=rows[0]["gateway_url"],
        gateway_internal_token="i" * 32,
        inner_api_base_url=dify_url,
        inner_api_key="i" * 32,
        environment_registry_file=str(registry),
        environment_credentials_file=str(login_file),
        backoff_threshold=50,
    )
    login_server = make_server(settings)
    login_url = start(server=login_server)
    bridge_server = bridge.make_server(
        bridge.BridgeSettings(
            listen_host="127.0.0.1",
            listen_port=0,
            dify_base_url=dify_url,
            gateway_base_url=rows[0]["gateway_url"],
            publish_key="unused",
            console_origin=settings.public_origin,
            workspace_id="ws",
            login_proxy_url=login_url,
            environment_credentials_file=str(bridge_file),
        )
    )
    bridge_url = start(server=bridge_server)
    try:
        yield locals()
    finally:
        for server in reversed(servers):
            server.shutdown()
            server.server_close()


def login(stack, env, nonce):
    assert get(stack["login_url"], f"/__aiops/login/captcha?randomStr={nonce}&environment={env}")[0] == 200
    status, body, headers = _login(stack["login_url"], environment=env, randomStr=nonce)
    assert status == 200, body
    cookies = SimpleCookie(headers["set-cookie-all"])
    return {
        "Cookie": "; ".join(f"{k}={v.value}" for k, v in cookies.items()),
        "X-CSRF-Token": cookies["__Host-csrf_token"].value,
        "Origin": "https://console.example",
        "Referer": "https://console.example/apps",
        "X-Environment": "env-a",
    }, cookies["__Host-access_token"].value


def test_same_identity_routes_by_active_login_and_revocation(environments):
    s = environments
    catalogue = json.loads(get(s["login_url"], "/__aiops/login/environments")[1])
    assert catalogue == {
        "environments": [{"id": n, "name": n} for n in ("env-a", "env-b")],
        "selection_required": True,
    }
    sessions = {n: login(s, n, "nonce" + n.replace("-", "")) for n in ("env-a", "env-b")}
    for name, (_, token) in sessions.items():
        verdict = _call(s["login_url"], PUBLISH_CHECK_ROUTE, {"session": token})[1]
        assert verdict["environment"] == name and verdict["company_user_id"] == COMPANY_USER_ID
        assert verdict["company_tenant_id"] == "T-1"
        assert (
            _call(
                s["login_url"],
                "/__aiops/internal/operator-token",
                {"session": token},
                headers={"Authorization": "Bearer " + name * 9},
            )[0]
            == 200
        )
    wrong = _call(
        s["login_url"],
        "/__aiops/internal/operator-token",
        {"session": sessions["env-b"][1]},
        headers={"Authorization": "Bearer " + "env-a" * 9},
    )
    assert wrong[0] == 403
    for g in s["gateways"].values():
        g.calls.clear()

    def manage(name):
        status, result, _ = _call(
            s["bridge_url"], "/__aiops/manage", {"action": "environments"}, headers=sessions[name][0]
        )
        assert status == 200 and result["environment"] == name

    # 原知识选择器不发CSRF头，顶层新标签导航可能不发Referer。
    headers = {k: v for k, v in sessions["env-b"][0].items() if k != "X-CSRF-Token"}
    sync = _call(s["bridge_url"], "/__aiops/knowledge-sync", headers=headers)
    assert sync[0] == 200 and sync[1] == {"changed": 0, "created": 0}
    conn = http.client.HTTPConnection(s["bridge_url"].removeprefix("http://"))
    conn.request("GET", "/__aiops/knowledge-open", headers={"Cookie": headers["Cookie"]})
    response = conn.getresponse()
    assert response.status == 400 and "缺少当前工作区" in response.read().decode()
    conn.close()
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(manage, ["env-a", "env-b"] * 4))
    for g in s["gateways"].values():
        assert len(g.calls) == 4
    a, b = [s["login_server"].RequestHandlerClass.environments.entries[n][1] for n in ("env-a", "env-b")]
    assert a.store.get(COMPANY_USER_ID)["dify_account_id"] != b.store.get(COMPANY_USER_ID)["dify_account_id"]
    assert a.store.path == s["tmp_path"] / "data/mappings.db"
    assert b.store.path == s["tmp_path"] / "data/environments/env-b/mappings.db"
    assert _call(s["login_url"], LOGOUT_ROUTE, headers=sessions["env-b"][0])[0] == 200
    assert (
        _call(s["bridge_url"], "/__aiops/manage", {"action": "environments"}, headers=sessions["env-b"][0])[0]
        == 401
    )
    assert len(s["gateways"]["env-b"].calls) == 4
    s["rows"][0]["enabled"] = False
    apply(s["registry"], s["rows"], expected_revision=1, actor="fixture", managers=[])
    assert (
        _call(s["bridge_url"], "/__aiops/manage", {"action": "environments"}, headers=sessions["env-a"][0])[0]
        == 401
    )
    assert len(s["gateways"]["env-a"].calls) == 4


def test_captcha_cannot_change_environment_or_replay(environments):
    s = environments
    for suffix in ("", "&environment=unknown", "&environment=env-a&environment=env-b"):
        assert get(s["login_url"], "/__aiops/login/captcha?randomStr=abc123" + suffix)[0] in (400, 403)
    assert get(s["login_url"], "/__aiops/login/captcha?randomStr=abc123&environment=env-a")[0] == 200
    assert _login(s["login_url"], environment="env-b")[0] == 403
    assert _login(s["login_url"], environment="env-a")[0] == 403
    assert all(not any(c.startswith("POST") for c in company.calls) for company in s["companies"].values())
    s["rows"][0]["company_gateway_url"] = "https://changed.example"
    apply(s["registry"], s["rows"], expected_revision=1, actor="fixture", managers=[])
    assert get(s["login_url"], "/__aiops/login/captcha?randomStr=newnonce&environment=env-a")[0] == 403
    s["registry"].unlink()
    assert json.loads(get(s["login_url"], "/__aiops/login/environments")[1])["environments"] == []


@pytest.mark.parametrize(
    "raw",
    [
        "[]",
        '{"schema":1,"schema":2}',
        '{"schema":"aiops-console-environments/1","credentials":[{"id":"../escape"}]}',
    ],
)
def test_ambiguous_credentials_refused(tmp_path, raw):
    path = write_private_text(tmp_path / "credentials.json", raw)
    with pytest.raises(ValueError):
        credentials(path)


def test_captcha_source_limit_and_failed_fetch_release(environments, monkeypatch):
    from dify_login_proxy import server

    s = environments
    original = server.fetch_captcha

    def unavailable(*args):
        raise server.CompanyUnreachable("fixture", "unavailable")

    monkeypatch.setattr(server, "fetch_captcha", unavailable)
    path = "/__aiops/login/captcha?randomStr=retry123&environment=env-a"
    assert get(s["login_url"], path)[0] == 502
    monkeypatch.setattr(server, "fetch_captcha", original)
    assert get(s["login_url"], path)[0] == 200
    for i in range(29):
        assert get(s["login_url"], f"/__aiops/login/captcha?randomStr=nonce{i}&environment=env-a")[0] == 200
    before = len(s["companies"]["env-a"].calls)
    assert get(s["login_url"], "/__aiops/login/captcha?randomStr=blocked&environment=env-a")[0] == 429
    assert len(s["companies"]["env-a"].calls) == before


def test_multi_login_with_legacy_bridge_never_falls_back(environments):
    from dataclasses import replace

    s = environments
    headers, _ = login(s, "env-b", "legacy123")
    handler = s["bridge_server"].RequestHandlerClass
    handler.settings = replace(handler.settings, environment_credentials_file="")
    for gateway in s["gateways"].values():
        gateway.calls.clear()
    status, _, _ = _call(s["bridge_url"], "/__aiops/manage", {"action": "environments"}, headers=headers)
    assert status == 403
    assert all(not gateway.calls for gateway in s["gateways"].values())


def test_logged_out_multi_session_cannot_use_legacy_trial_fallback(environments):
    from dataclasses import replace

    s = environments
    headers, _ = login(s, "env-b", "revoked123")
    assert _call(s["login_url"], LOGOUT_ROUTE, headers=headers)[0] == 200
    handler = s["bridge_server"].RequestHandlerClass
    handler.settings = replace(handler.settings, environment_credentials_file="", trial_key="env-a" * 11)
    headers["Referer"] = "https://console.example/app/12345678-1234-1234-1234-123456789012/workflow"
    for gateway in s["gateways"].values():
        gateway.calls.clear()
    # 旧 /__aiops/trial（ADR-0375）与 /__aiops/operator-preview（ADR-0377）均已退役（直接 404）；
    # 现役 /__aiops/manage 原生管家预览动作在登出后 401 拒绝。
    retired_status, _, _ = _call(
        s["bridge_url"], "/__aiops/trial", {"order_no": "HACK-LOCAL-001"}, headers=headers
    )
    assert retired_status == 404
    retired_preview, _, _ = _call(
        s["bridge_url"],
        "/__aiops/operator-preview",
        {
            "app_id": "12345678-1234-1234-1234-123456789012",
            "query": "检查订单",
            "pre_prompt": "sop",
            "tools": [],
        },
        headers=headers,
    )
    assert retired_preview == 404
    status, _, _ = _call(
        s["bridge_url"],
        "/__aiops/manage",
        {
            "action": "operator-preview",
            "app_id": "12345678-1234-1234-1234-123456789012",
            "prompt": "sop",
            "tools": [],
            "question": "检查订单",
        },
        headers=headers,
    )
    assert status == 401
    assert all(not gateway.calls for gateway in s["gateways"].values())


def test_platform_admin_registry_admission_and_spoof_refusal(tmp_path):
    """ADR-0332：单环境登录代理下平台账号按环境启用准入，伪造哨兵/业务租户拒绝，目录管理员停用仍可登录。"""
    company_cls = type(
        "PlatformCompany",
        (_FakeCompany,),
        {
            "calls": [],
            "permissions": [EDIT_PERMISSION, PUBLISH_PERMISSION],
            "tenant_id": "-1",
            "user_type": "-1",
            "fail_login": "",
            "captcha_fail": "",
            "gateway_reject": "",
        },
    )
    dify_cls = type("PlatformDify", (_FakeDify,), {"calls": [], "invite_returns_url": True})
    company_srv = ThreadingHTTPServer(("127.0.0.1", 0), company_cls)
    dify_srv = ThreadingHTTPServer(("127.0.0.1", 0), dify_cls)
    for srv in (company_srv, dify_srv):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    company_url = f"http://127.0.0.1:{company_srv.server_port}"
    dify_url = f"http://127.0.0.1:{dify_srv.server_port}"
    registry = tmp_path / "registry" / "directory.json"
    rows = [
        {
            "id": ENVIRONMENT,
            "name": "41",
            "enabled": True,
            "gateway_url": "http://127.0.0.1:1",
            "cpms_base_url": "https://cpms.example.test",
            "company_gateway_url": "https://company.example.test",
            "config_ref": str(tmp_path / "env-test.env"),
            "tenants": [{"id": "T-1", "name": "业务租户", "enabled": False}],
        }
    ]
    apply(registry, rows, expected_revision=0, actor="fixture", managers=[])
    login_srv = None
    try:
        settings = LoginProxySettings(
            listen_host="127.0.0.1",
            listen_port=0,
            public_origin="https://console.example",
            data_dir=str(tmp_path / "data"),
            company=CompanyAuthSettings(base_url=company_url, encode_key=AES_KEY),
            dify=DifyConsoleSettings(base_url=dify_url, secret_key=SECRET_KEY, environment=ENVIRONMENT),
            owner_user_id=OWNER_ACCOUNT_ID,
            edit_permission=EDIT_PERMISSION,
            publish_permission=PUBLISH_PERMISSION,
            gateway_url="http://127.0.0.1:1",
            gateway_internal_token="g" * 32,
            inner_api_base_url=dify_url,
            inner_api_key="i" * 32,
            operator_trial_key="k" * 32,
            environment_registry_file=str(registry),
            backoff_threshold=50,
        )
        # 无独立 Gateway 监听，去掉 workspace_directory 以聚焦准入门；同时验证构造期 gateway_url 对齐。
        login_srv = make_server(settings)
        login_srv.RequestHandlerClass.service.workspace_directory = None
        threading.Thread(target=login_srv.serve_forever, daemon=True).start()
        login_url = f"http://127.0.0.1:{login_srv.server_port}"

        # 1) 真实平台管理员（type=-1 且 tenant_id=-1）在启用环境可登录、publish-check 放行。
        status, body, headers = _login(login_url)
        assert status == 200, body
        session = SimpleCookie(headers["set-cookie-all"])["__Host-access_token"].value
        verdict = _check_publish(login_url, session)
        assert verdict["allowed"] is True and verdict["business_admitted"] is True
        assert verdict["company_tenant_id"] == "-1" and verdict["company_user_type"] == "-1"

        # 2) 非平台类型伪造 tenant_id=-1 必须被拒。
        company_cls.user_type = "1"
        assert _login(login_url)[0] == 403

        # 3) 平台类型配停用业务租户必须被拒（不得按 platform 豁免业务租户）。
        company_cls.tenant_id = "T-1"
        company_cls.user_type = "-1"
        assert _login(login_url)[0] == 403

        # 4) 环境停用且非目录管理员：平台管理员被拒，且原会话立即失效。
        company_cls.tenant_id = "-1"
        rows[0]["enabled"] = False
        apply(registry, rows, expected_revision=1, actor="fixture", managers=[])
        assert _login(login_url)[0] == 403
        assert _check_publish(login_url, session)["allowed"] is False

        # 5) 显式登记为目录管理员后：停用环境仍拒绝新登录（不签发新 Dify 编辑会话），
        #    但停用前已持有的原活动会话可继续换取令牌供目录恢复，且 publish/business_admitted 为假。
        apply(
            registry,
            rows,
            expected_revision=2,
            actor="fixture",
            managers=[
                {
                    "environment": ENVIRONMENT,
                    "tenant_id": "-1",
                    "user_id": COMPANY_USER_ID,
                    "environments": ["*"],
                }
            ],
        )
        assert _login(login_url)[0] == 403
        verdict = _check_publish(login_url, session)
        assert verdict["company_user_id"] == COMPANY_USER_ID
        assert verdict["allowed"] is False
        assert verdict["reason"] == "TENANT_ENVIRONMENT_NOT_ENABLED"
        assert verdict["business_admitted"] is False
        assert (
            _call(
                login_url,
                "/__aiops/internal/operator-token",
                {"session": session},
                headers={"Authorization": "Bearer " + "k" * 32},
            )[0]
            == 200
        )
    finally:
        for srv in (login_srv, dify_srv, company_srv):
            if srv is not None:
                srv.shutdown()
                srv.server_close()


def test_directory_manager_survives_disabled_env_without_business_access(environments):
    """ADR-0332：多环境桥下目录管理员在停用环境后仍可调用目录管理，但发布/试运行/知识入口全部拒绝。"""
    s = environments
    s["companies"]["env-a"].tenant_id = "-1"
    s["companies"]["env-a"].user_type = "-1"
    s["companies"]["env-a"].permissions = [EDIT_PERMISSION, PUBLISH_PERMISSION]
    managers = [
        {"environment": "env-a", "tenant_id": "-1", "user_id": COMPANY_USER_ID, "environments": ["env-a"]}
    ]
    apply(s["registry"], s["rows"], expected_revision=1, actor="fixture", managers=managers)
    headers, token = login(s, "env-a", "mgrnonce1")
    for g in s["gateways"].values():
        g.calls.clear()

    # 停用 env-a：目录管理员活动会话仍可通过 /__aiops/manage 恢复目录，但业务桥路由一律 403。
    s["rows"][0]["enabled"] = False
    apply(s["registry"], s["rows"], expected_revision=2, actor="fixture", managers=managers)
    verdict = _call(s["login_url"], PUBLISH_CHECK_ROUTE, {"session": token})[1]
    assert verdict["company_user_id"] == COMPANY_USER_ID
    assert verdict["allowed"] is False and verdict["business_admitted"] is False
    status, body, _ = _call(s["bridge_url"], "/__aiops/manage", {"action": "environments"}, headers=headers)
    assert status == 200 and body["environment"] == "env-a"
    assert len(s["gateways"]["env-a"].calls) == 1

    app_headers = {
        **headers,
        "Referer": "https://console.example/app/12345678-1234-1234-1234-123456789012/workflow",
    }
    assert _call(s["bridge_url"], "/__aiops/trial", {"order_no": "ORD-1"}, headers=app_headers)[0] == 404
    assert _call(s["bridge_url"], "/__aiops/publish", {}, headers=app_headers)[0] == 404
    assert (
        _call(
            s["bridge_url"],
            "/__aiops/operator-preview",
            {
                "app_id": "12345678-1234-1234-1234-123456789012",
                "query": "检查订单",
                "pre_prompt": "sop",
                "tools": [],
            },
            headers=app_headers,
        )[0]
        == 404
    )
    assert (
        _call(
            s["bridge_url"],
            "/__aiops/manage",
            {
                "action": "operator-preview",
                "app_id": "12345678-1234-1234-1234-123456789012",
                "prompt": "sop",
                "tools": [],
                "question": "检查订单",
            },
            headers=app_headers,
        )[0]
        == 403
    )
    assert (
        _call(
            s["bridge_url"],
            "/__aiops/knowledge-sync?workspace=12345678-1234-1234-1234-123456789012",
            headers=headers,
        )[0]
        == 403
    )
    conn = http.client.HTTPConnection(s["bridge_url"].removeprefix("http://"))
    conn.request(
        "GET",
        "/__aiops/knowledge-open?workspace=12345678-1234-1234-1234-123456789012",
        headers={"Cookie": headers["Cookie"]},
    )
    assert conn.getresponse().status == 403
    conn.close()
    assert len(s["gateways"]["env-a"].calls) == 1

    # 移除目录管理员或 company_gateway_url 漂移均立即拒绝（401）。
    apply(s["registry"], s["rows"], expected_revision=3, actor="fixture", managers=[])
    assert _call(s["bridge_url"], "/__aiops/manage", {"action": "environments"}, headers=headers)[0] == 401
    s["rows"][0]["company_gateway_url"] = "https://drifted.example.test"
    apply(s["registry"], s["rows"], expected_revision=4, actor="fixture", managers=managers)
    assert _call(s["bridge_url"], "/__aiops/manage", {"action": "environments"}, headers=headers)[0] == 401


def test_auto_registry_sync_customer_env_login_and_bridge_isolation(tmp_path, monkeypatch):
    """ADR-0373：控制面自动同步目录 -> 客户环境动态上线、system/租户准入隔离、工作区切换与过渡清理。"""
    import ssl
    import subprocess
    from dataclasses import replace

    from dify_console_bridge import bridge

    from aiops_diagnostics.common.private_files import write_private_text
    from aiops_diagnostics.onboarding.registry import apply

    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-days",
            "1",
            "-nodes",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
        ],
        check=True,
        capture_output=True,
    )
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    monkeypatch.setattr(urllib.request, "_opener", None)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)

    servers = []

    def start(handler=None, *, secure=False, server=None):
        server = server or ThreadingHTTPServer(("127.0.0.1", 0), handler)
        if secure:
            server.socket = tls.wrap_socket(server.socket, server_side=True)
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"{'https' if secure else 'http'}://127.0.0.1:{server.server_port}"

    dify_events = {"joined": [], "switched": [], "deleted": []}

    class Dify(_FakeDify):
        accounts = {}

        def do_POST(self):  # noqa: N802
            body = self._read()
            if self.path.endswith("/members/invite-email"):
                email = body["emails"][0]
                uid = email.split("@")[0].replace("-", "")
                self.accounts[email] = f"acct-{uid}"
                self._reply(
                    {
                        "result": "success",
                        "tenant_id": "nursery-ws-0000",
                        "invitation_results": [
                            {
                                "status": "success",
                                "email": email,
                                "url": f"https://dify.test/activate?email={email}&token=tok-{uid}",
                            }
                        ],
                    }
                )
            elif self.path.endswith("/activate"):
                self._reply({"result": "success"})
            elif self.path.endswith("/enterprise/workspace/member"):
                dify_events["joined"].append((body["workspace_id"], body["account_id"], body["email"]))
                self._reply({"result": "success"})
            elif self.path.endswith("/workspaces/switch"):
                dify_events["switched"].append(body["tenant_id"])
                self._reply({"result": "success"})
            else:
                self._reply({"result": "success"})

        def do_DELETE(self):  # noqa: N802
            dify_events["deleted"].append(self.path)
            self._reply({"result": "success"})

        def do_GET(self):  # noqa: N802
            if self.path.endswith("/members"):
                self._reply(
                    {
                        "accounts": [
                            {"id": account, "email": email, "role": "editor"}
                            for email, account in self.accounts.items()
                        ]
                    }
                )
            else:
                self._reply({"id": "ws-jiejia-1", "role": "editor"})

    class CustomerCompany(_FakeCompany):
        calls = []
        permissions = []  # 客户 UPMS 无任何 aiops:* 菜单行
        tenant_id = "-1"
        user_type = "-1"
        fail_login = ""
        captcha_fail = ""
        gateway_reject = ""
        active_user = ("1454348737375174658", "system", "-1", "-1")

        def do_POST(self):  # noqa: N802
            type(self).calls.append("POST " + self.path.split("?")[0])
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            uid, uname, tid, _utype = type(self).active_user
            if self.path.startswith("/upms/token/login"):
                token = sign_console_jwt({"id": uid, "username": uname, "tenant_id": tid}, "company-key")
                body = json.dumps(
                    {"access_token": token, "id": uid, "username": uname, "tenant_id": tid}
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_GET(self):  # noqa: N802
            if self.path.startswith("/code"):
                super().do_GET()
                return
            type(self).calls.append("GET " + self.path.split("?")[0])
            uid, uname, tid, utype = type(self).active_user
            if self.path.startswith("/upms/user/info"):
                body = json.dumps(
                    {
                        "code": 0,
                        "msg": "ok",
                        "data": {
                            "sysUser": {"id": uid, "username": uname, "tenantId": tid, "type": utype},
                            "permissions": list(type(self).permissions),
                        },
                    }
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

    dify_url = start(Dify)
    ctrl_company_url = start(
        type(
            "CtrlCompany",
            (_FakeCompany,),
            {
                "calls": [],
                "permissions": [EDIT_PERMISSION, PUBLISH_PERMISSION],
                "fail_login": "",
                "captcha_fail": "",
                "gateway_reject": "",
            },
        ),
        secure=True,
    )
    cust_company_url = start(CustomerCompany, secure=True)

    # 先建控制面 registry（含 41 与 jiejia），而本地 36 种子 registry 仅含 41（模拟旧手工投影缺 jiejia）
    seed_registry = tmp_path / "seed" / "registry.json"
    ctrl_registry = tmp_path / "ctrl" / "registry.json"
    ctrl_gw_holder = {"url": ""}

    class ControlGateway(_FakeDify):
        calls = []

        def do_GET(self):  # noqa: N802
            type(self).calls.append((self.path, dict(self.headers)))
            if self.path.endswith("/management/environments"):
                self._reply({"ok": True, "session_environment": "jiejia"})
                return
            env_hdr = self.headers.get("X-AIOps-Workspace-Environment", "")
            if env_hdr == "*" and "tenant_id=__catalogue__" in self.path:
                doc = json.loads(ctrl_registry.read_text(encoding="utf-8"))
                self._reply({"registry": doc})
                return
            if env_hdr == "jiejia" and "tenant_id=platform" in self.path:
                self._reply(
                    {
                        "workspace_id": "ws-jiejia-1",
                        "workspace_ids": ["ws-jiejia-1", "ws-jiejia-2"],
                        "environment": "jiejia",
                    }
                )
                return
            if env_hdr == "jiejia" and "tenant_id=1990990768688599040" in self.path:
                self._reply(
                    {
                        "workspace_id": "ws-jiejia-1",
                        "workspace_ids": ["ws-jiejia-1"],
                        "environment": "jiejia",
                    }
                )
                return
            self._reply({"workspace_id": "ws-41", "workspace_ids": ["ws-41"], "environment": "41"})

        def do_POST(self):  # noqa: N802
            type(self).calls.append((self.path, dict(self.headers)))
            self._read()
            self._reply({"ok": True, "session_environment": "jiejia"})

    ctrl_gw_url = start(ControlGateway)
    ctrl_gw_holder["url"] = ctrl_gw_url

    row_41 = {
        "id": "41",
        "name": "41生产环境",
        "enabled": True,
        "gateway_url": ctrl_gw_url,
        "cpms_base_url": ctrl_company_url + "/charging-pile",
        "company_gateway_url": ctrl_company_url,
        "config_ref": str(tmp_path / "41.env"),
        "tenants": [{"id": "T-1", "name": "Ulink", "enabled": True}],
    }
    row_jiejia = {
        "id": "jiejia",
        "name": "捷佳四轮国内充电",
        "enabled": True,
        "gateway_url": "https://api.juxichongdian.cn",
        "cpms_base_url": cust_company_url + "/charging-pile",
        "company_gateway_url": cust_company_url,
        "config_ref": str(tmp_path / "jiejia.env"),
        "tenants": [{"id": "1990990768688599040", "name": "捷佳", "enabled": True}],
    }
    apply(seed_registry, [row_41], expected_revision=0, actor="seed", managers=[])
    apply(ctrl_registry, [row_41, row_jiejia], expected_revision=0, actor="ctrl", managers=[])

    login_file = tmp_path / "login-creds.json"
    bridge_file = tmp_path / "bridge-creds.json"
    write_private_text(
        login_file,
        json.dumps(
            {
                "schema": "aiops-console-environments/1",
                "credentials": [
                    {
                        "id": "41",
                        "encode_key": AES_KEY,
                        "basic_auth": "",
                        "client_type": "admin",
                        "info_client_type": "",
                        "gateway_internal_token": "41" * 16,
                        "operator_trial_key": "k" * 36,
                    }
                ],
            }
        ),
    )
    write_private_text(
        bridge_file,
        json.dumps(
            {
                "schema": "aiops-console-environments/1",
                "credentials": [
                    {
                        "id": "41",
                        "publish_key": "p" * 36,
                        "trial_key": "t" * 36,
                        "gateway_internal_token": "41" * 16,
                    }
                ],
            }
        ),
    )

    login_server = make_server(
        LoginProxySettings(
            listen_host="127.0.0.1",
            listen_port=0,
            public_origin="https://console.example",
            data_dir=str(tmp_path / "data"),
            company=CompanyAuthSettings(base_url=ctrl_company_url, encode_key=AES_KEY),
            dify=DifyConsoleSettings(base_url=dify_url, secret_key=SECRET_KEY, environment="41"),
            owner_user_id=OWNER_ACCOUNT_ID,
            edit_permission=EDIT_PERMISSION,
            publish_permission=PUBLISH_PERMISSION,
            gateway_url=ctrl_gw_url,
            gateway_internal_token="41" * 16,
            inner_api_base_url=dify_url,
            inner_api_key="i" * 32,
            environment_registry_file=str(seed_registry),
            environment_credentials_file=str(login_file),
            auto_registry_environments=True,
            backoff_threshold=50,
        )
    )
    login_url = start(server=login_server)
    bridge_server = bridge.make_server(
        bridge.BridgeSettings(
            listen_host="127.0.0.1",
            listen_port=0,
            dify_base_url=dify_url,
            gateway_base_url=ctrl_gw_url,
            publish_key="unused",
            console_origin="https://console.example",
            workspace_id="ws-41",
            login_proxy_url=login_url,
            environment_credentials_file=str(bridge_file),
            control_plane_managed_envs=True,
        )
    )
    bridge_url = start(server=bridge_server)

    try:
        # 1. 自动同步后 /__aiops/login/environments 同时返回 41 与 jiejia
        cat = json.loads(get(login_url, "/__aiops/login/environments")[1])
        assert cat == {
            "environments": [
                {"id": "41", "name": "41生产环境"},
                {"id": "jiejia", "name": "捷佳四轮国内充电"},
            ],
            "selection_required": True,
        }

        # 2. jiejia 非 system 的 type=-1 平台账号无权限码时必须拒绝（403）
        CustomerCompany.active_user = ("999001", "supply", "-1", "-1")
        assert get(login_url, "/__aiops/login/captcha?randomStr=nsys01&environment=jiejia")[0] == 200
        assert _login(login_url, username="supply", environment="jiejia", randomStr="nsys01")[0] == 403

        # 3. jiejia system 超管免写客户 UPMS 菜单行正常登录，加入本环境全部工作区、切换并清理过渡工作区
        CustomerCompany.active_user = ("1454348737375174658", "system", "-1", "-1")
        assert get(login_url, "/__aiops/login/captcha?randomStr=jsys01&environment=jiejia")[0] == 200
        st, body, hdrs = _login(login_url, username="system", environment="jiejia", randomStr="jsys01")
        assert st == 200, body
        cookies = SimpleCookie(hdrs["set-cookie-all"])
        sys_token = cookies["__Host-access_token"].value
        assert [w for w, _, _ in dify_events["joined"]] == ["ws-jiejia-1", "ws-jiejia-2"]
        assert dify_events["switched"] == ["ws-jiejia-1"]
        assert any(p.endswith("/members/acct-jiejia1454348737375174658") for p in dify_events["deleted"])

        verdict = _call(login_url, PUBLISH_CHECK_ROUTE, {"session": sys_token})[1]
        assert verdict["allowed"] is True
        assert verdict["environment"] == "jiejia"
        assert verdict["gateway_url"] == ctrl_gw_url

        ex_st, ex_body, _ = _call(
            login_url,
            "/__aiops/internal/operator-token",
            {"session": sys_token},
            headers={"Authorization": "Bearer " + "k" * 36},
        )
        assert ex_st == 200 and ex_body["environment"] == "jiejia"

        # 4. jiejia 独立租户账号正常登录并仅加入本租户工作区
        dify_events["joined"].clear()
        CustomerCompany.active_user = ("1990990769149558786", "jiejia", "1990990768688599040", "1")
        assert get(login_url, "/__aiops/login/captcha?randomStr=jten01&environment=jiejia")[0] == 200
        st2, body2, _ = _login(login_url, username="jiejia", environment="jiejia", randomStr="jten01")
        assert st2 == 200, body2
        assert [w for w, _, _ in dify_events["joined"]] == ["ws-jiejia-1"]

        # 5. 同源桥在 control_plane_managed_envs=True 下将 jiejia 会话路由至控制面，并拒绝非匹配控制面地址
        sys_headers = {
            "Cookie": "; ".join(f"{k}={v.value}" for k, v in cookies.items()),
            "X-CSRF-Token": cookies["__Host-csrf_token"].value,
            "Origin": "https://console.example",
            "Referer": "https://console.example/aiops/environments",
        }
        ControlGateway.calls.clear()
        m_st, m_body, _ = _call(
            bridge_url, "/__aiops/manage", {"action": "environments"}, headers=sys_headers
        )
        assert m_st == 200 and m_body["ok"] is True
        assert len(ControlGateway.calls) == 1

        # 安全防线：若桥配置的 gateway_base_url 与会话返回 gateway_url 不同，绝不复用控制面密钥（403）
        handler_cls = bridge_server.RequestHandlerClass
        orig_settings = handler_cls.settings
        handler_cls.settings = replace(orig_settings, gateway_base_url="https://other-control.example")
        try:
            refused_st, _, _ = _call(
                bridge_url, "/__aiops/manage", {"action": "environments"}, headers=sys_headers
            )
            assert refused_st == 403
        finally:
            handler_cls.settings = orig_settings
    finally:
        for server in reversed(servers):
            server.shutdown()
            server.server_close()
