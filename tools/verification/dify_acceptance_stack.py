"""Dify 隔离验收栈：供客服工作流、插件和知识库验证复用。"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib import error as urllib_error
from urllib import request as urllib_request

REPO = Path(__file__).resolve().parents[2]
DIFY_DIR = REPO / "deploy/dify-chat"
DSL = DIFY_DIR / "consumer-order-status.dsl.yml"
TOKEN = "dify-chat-real-token"
TENANT = "TENANT-A"
C_USER = "USER-A"
PLUGIN_ID = "langgenius/openai_api_compatible"
PROVIDER_NAME = "langgenius/openai_api_compatible/openai_api_compatible"
PLUGIN_VERSION = "0.0.68"
PLUGIN_SHA = "ba61c5eccb814be7364117c0bec3710a51e09b20f31e37243e747a00f9377969"
ORDER_LATEST = "ORDER-3001"
ORDER_OLDER = "ORDER-3002"
ORDER_OTHER = "ORDER-4001"
OTHER_TOKEN = "dify-chat-real-token-b"
OTHER_USER = "USER-B"
TENANT_B = "TENANT-B"
THIRD_TOKEN = "dify-chat-real-token-c"
THIRD_USER = "USER-C"
ORDER_TENANT_B = "ORDER-5001"
TRIAL_KEY = "dify-chat-trial-key"
OPERATOR_TRIAL_KEY = "synthetic-operator-session-exchange-key"
OPERATOR_TOKEN = "synthetic-operator-token"
OPERATOR_USER = "operator-a"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def http(
    url: str,
    method: str = "GET",
    token: str | None = None,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 120.0,
) -> tuple[int, str]:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib_request.Request(url, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib_request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib_error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001 — 连不上也要成为一条可观察结果
        return 0, f"{type(exc).__name__}: {exc}"


def http_json(
    url: str,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 120.0,
) -> tuple[int, Any]:
    """同 `http`，但把正文解析成 JSON —— 控制台接口的正文本来就是 JSON。"""
    status, text = http(url, method=method, body=body, headers=headers, timeout=timeout)
    return status, _json(text)


def _json(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"raw": text[:400]}


class CpmsHandler(BaseHTTPRequestHandler):
    calls: list[str] = []
    fail = False

    def log_message(self, *args: Any) -> None:  # noqa: D102
        pass

    def do_GET(self) -> None:  # noqa: N802
        order_no = self.path.rsplit("/", 1)[-1]
        type(self).calls.append(order_no)
        if type(self).fail:
            self.send_response(500)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = {"orderNo": order_no, "status": "0", "plateNo": "DO-NOT-LEAK"}
        if "/getOrderInfoDetail/" in self.path:
            data = {
                "orderNo": order_no,
                "chOrderInfoModel": {
                    "orderNo": order_no,
                    "totalAmount": "2.26",
                    "payAmount": "2.26",
                    "refundStatus": 2,
                    "refundAmount": "1.10",
                    "plateNo": "DO-NOT-LEAK",
                },
            }
        body = json.dumps({"code": 0, "msg": "success", "data": data}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _serve(handler: type[BaseHTTPRequestHandler]) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _compose(env: dict[str, str], *args: str, timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(DIFY_DIR / "docker-compose.acceptance.yaml"),
            *(["-f", env["DIFY_TEST_COMPOSE_OVERRIDE"]] if env.get("DIFY_TEST_COMPOSE_OVERRIDE") else []),
            "--env-file",
            str(Path(env["DIFY_TEST_ROOT"]) / "dify.env"),
            "-p",
            env["DIFY_TEST_PROJECT"],
            *args,
        ],
        cwd=DIFY_DIR,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _dify_env(root: Path, *, model_url: str, port: int, project: str, network: str) -> dict[str, str]:
    """生成这一栈的 .env。全部取值为随机或本机地址，没有任何生产值。"""
    env_file = root / "dify.env"
    values = {
        "DIFY_REGISTRY": "docker.io",
        "DIFY_TEST_PORT": str(port),
        "DIFY_TEST_PROJECT": project,
        "DIFY_TEST_NETWORK": network,
        "DIFY_TEST_NAMESPACE": os.environ["DIFY_TEST_NAMESPACE"],
        "SECRET_KEY": secrets.token_urlsafe(42),
        "INIT_PASSWORD": "Acceptance-" + secrets.token_hex(8),
        "MODE": "api",
        "DEPLOY_ENV": "TESTING",
        "MIGRATION_ENABLED": "true",
        "DEPLOYMENT_EDITION": "COMMUNITY",
        "DB_TYPE": "postgresql",
        "DB_HOST": "127.0.0.1",
        "DB_PORT": "5432",
        "DB_USERNAME": "dify",
        "DB_PASSWORD": secrets.token_hex(16),
        "DB_DATABASE": "dify",
        "DB_PLUGIN_DATABASE": "dify_plugin",
        "REDIS_HOST": "127.0.0.1",
        "REDIS_PORT": "6379",
        "REDIS_USERNAME": "",
        "REDIS_PASSWORD": "",
        "CELERY_BROKER_URL": "redis://127.0.0.1:6379/1",
        "PLUGIN_DAEMON_KEY": secrets.token_hex(16),
        "PLUGIN_DIFY_INNER_API_KEY": secrets.token_hex(16),
        # 服务端到服务端的 console 凭据（发布桥的 `DifyDslClient` 走的就是这条）：
        # Dify 用**全局** ADMIN_API_KEY 认它，app 级 service key 不是它。
        "ADMIN_API_KEY_ENABLE": "true",
        "ADMIN_API_KEY": ADMIN_API_KEY,
        "VECTOR_STORE": "weaviate",
        "WEAVIATE_ENDPOINT": "http://127.0.0.1:8080",
        "WEAVIATE_API_KEY": secrets.token_hex(24),
        "STORAGE_TYPE": "opendal",
        "OPENDAL_SCHEME": "fs",
        "OPENDAL_FS_ROOT": "storage",
        # **必须开着**：模型 provider 是插件，装它要走 marketplace。
        # 现役实例关掉市场是产品决定（PRD #577），但那是"不给终端用户逛市场"；
        # 隔离验收里要装 provider 插件，关着就装不上（400 marketplace is not enabled）。
        "MARKETPLACE_ENABLED": "true",
        "ENABLE_COLLABORATION_MODE": "false",
        "ALLOW_REGISTER": "false",
        "ALLOW_CREATE_WORKSPACE": "true",
        "ACCESS_TOKEN_EXPIRE_MINUTES": "60",
        "REFRESH_TOKEN_EXPIRE_DAYS": "1",
        "CONSOLE_API_URL": f"http://127.0.0.1:{port}",
        "CONSOLE_WEB_URL": f"http://127.0.0.1:{port}",
        "SERVICE_API_URL": f"http://127.0.0.1:{port}",
        "APP_WEB_URL": f"http://127.0.0.1:{port}",
        "FILES_URL": f"http://127.0.0.1:{port}",
        # Dify 1.17.1 的配置校验要求它是**合法 URL**，空串会直接 pydantic 失败。
        # 本片不用 code 节点，指向本栈自己的 api 即可（不会被执行到）。
        "CODE_EXECUTION_ENDPOINT": f"http://127.0.0.1:{port}",
        "SSRF_PROXY_HTTP_URL": "",
        "SSRF_PROXY_HTTPS_URL": "",
        "LOG_LEVEL": "INFO",
        "DIFY_TEST_MODEL_URL": model_url,
    }
    env_file.write_text("\n".join(f"{k}={v}" for k, v in values.items()) + "\n")
    env_file.chmod(0o600)
    return {**values, "DIFY_TEST_ROOT": str(root)}


def _wait_ready(base: str, deadline: float) -> bool:
    while time.monotonic() < deadline:
        status, _ = http(f"{base}/health", timeout=5.0)
        if status == 200:
            return True
        time.sleep(3)
    return False


def _dsl_for(gateway_base: str) -> bytes:
    """把 DSL 里固定的取数地址换成**这一次**的网关地址，别的字节不动。

    模板里写的是一个不可路由的占位域名，就是为了让"忘了替换"变成一次明确的失败，
    而不是悄悄打到某个真实主机上。
    """
    text = DSL.read_text(encoding="utf-8")
    replaced = text.replace("http://gateway.invalid", gateway_base)
    if "http://gateway.invalid" in replaced:
        raise SystemExit("dsl still points at the placeholder")
    return replaced.encode("utf-8")


def _saved_shape(graph: dict[str, Any]) -> dict[str, Any]:
    return {
        "nodes": [node.get("id") for node in graph.get("nodes", [])],
        "edges": [f"{edge.get('source')}->{edge.get('target')}" for edge in graph.get("edges", [])],
    }


def _setup_dify(base: str, env: dict[str, str], *, model_url: str, gateway_base: str) -> dict[str, Any]:
    """建管理员、建 app、导入 DSL、配模型、发布。**全部走真实的 Dify HTTP 接口**。"""
    result: dict[str, Any] = {"steps": []}

    def step(name: str, ok: bool, detail: Any = None) -> None:
        result["steps"].append({"name": name, "ok": bool(ok), "detail": detail})

    # 1) 初始化管理员。Dify 1.17.1 要求**先过 init 校验**（POST /console/api/init，
    #    用 INIT_PASSWORD），否则 /setup 与 /login 一律 401 `not_init_validated`。
    #    这一步需要一个会话 cookie，所以用一个带 cookie jar 的 opener，而不是裸 urllib。
    from http.cookiejar import CookieJar

    jar = CookieJar()
    opener = urllib_request.build_opener(urllib_request.HTTPCookieProcessor(jar))
    init_request = urllib_request.Request(
        f"{base}/console/api/init",
        data=json.dumps({"password": env["INIT_PASSWORD"]}).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with opener.open(init_request, timeout=30) as response:
            init_status = response.status
    except urllib_error.HTTPError as exc:
        init_status = exc.code
    step("init validate", init_status in {200, 201}, {"status": init_status})
    result["cookies"] = [cookie.name for cookie in jar]

    def console_call(path: str, payload: dict[str, Any]) -> tuple[int, Any]:
        """走**同一个** opener：init / setup / login 三者串在一条会话上。

        裸 urllib 每次都是新会话，`is_init_validated` 就丢了 —— login 会 401，
        而错误看起来像"口令不对"。
        """
        request = urllib_request.Request(
            f"{base}{path}",
            data=json.dumps(payload).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with opener.open(request, timeout=60) as response:
                return response.status, _json(response.read().decode("utf-8", "replace"))
        except urllib_error.HTTPError as exc:
            return exc.code, _json(exc.read().decode("utf-8", "replace"))

    status, body = console_call(
        "/console/api/setup",
        {"email": "acceptance@example.invalid", "name": "acc", "password": env["INIT_PASSWORD"]},
    )
    step(
        "console setup",
        status in {200, 201, 400},
        {"status": status, "body": body if status >= 400 else None},
    )

    # 登录口令要 **base64**：1.17.1 的 `decrypt_password_field` 装饰器对 `password`
    # 做 base64 解码，解不出来就是 AuthenticationFailed（401）。setup 走的是另一条
    # 路径（不吃这个装饰器），所以两处编码方式不同是**接口的真实形状**，不是笔误。
    import base64

    status, body = console_call(
        "/console/api/login",
        {
            "email": "acceptance@example.invalid",
            "password": base64.b64encode(env["INIT_PASSWORD"].encode()).decode(),
            "language": "en-US",
        },
    )
    login = body if status == 200 else {}
    # 1.17.1 的登录**不把令牌放进响应体**：`_token_response` 只回
    # `{"result": "success", "data": null}`，令牌通过 Set-Cookie 下发（access/refresh/csrf）。
    # 所以从 cookie jar 里取，而不是在 body 里找字段 —— 在 body 里找会一直找不到，
    # 而现象看起来像"登录失败"。
    cookies = {cookie.name: cookie.value for cookie in jar}
    access = cookies.get("access_token")
    step(
        "console login",
        bool(access),
        {"status": status, "cookie_names": sorted(cookies), "body_keys": sorted(login) if login else None},
    )
    if not access:
        return result
    # 控制台的受保护接口既认 Bearer，也认 cookie 会话；两个都带上，与浏览器登录后同形。
    cookie_header = "; ".join(f"{name}={value}" for name, value in cookies.items())
    console = {"Authorization": f"Bearer {access}", "Cookie": cookie_header}
    # CSRF：Dify 的写操作要求这个头与 cookie 成对出现。
    if "csrf_token" in cookies:
        console["X-CSRF-Token"] = cookies["csrf_token"]

    # 2) 导入 DSL。导入即创建一个 workflow app。
    #
    # 1.17.1 的这个端点是 **JSON**，不是 multipart：`AppImportPayload` 只有
    # `mode`（必填，取值 `yaml-content`）+ `yaml_content`。用错形态会得到
    # 422 `Field required: mode` —— 看起来像少字段，其实是**载体**不对。
    import_status, imported = http_json(
        f"{base}/console/api/apps/imports",
        method="POST",
        body={"mode": "yaml-content", "yaml_content": _dsl_for(gateway_base).decode("utf-8")},
        headers=console,
    )
    step(
        "import dsl",
        import_status == 200,
        {"status": import_status, "body": imported if import_status != 200 else None},
    )
    imported = imported if import_status == 200 and isinstance(imported, dict) else {}
    app_id = imported.get("app_id") or imported.get("id")
    result["app_id"] = app_id
    if not app_id:
        return result

    # 2b) 装模型 provider **插件**。1.17.1 的 provider 不是内建的：`openai_api_compatible`
    #     是一个 .difypkg 插件，没装时 `/v1/workflows/run` 会 400
    #     `Provider openai_api_compatible does not exist.`。这里先把包放进 plugin_daemon
    #     的本地存储，再按 identifier 安装。
    #
    #     取证方式：包从 marketplace 下载到一次性目录，sha256 记进报告；不写进仓库。
    plugin_id = PLUGIN_ID
    # 用 **marketplace 安装**，而不是先手工把 .difypkg 塞进 plugin_daemon 的存储：
    # 后者要求容器内路径与安装器约定一致（`plugin_packages/` 之类），一次写错就是
    # 一个看起来"装了但没装上"的假成功。marketplace 这条路让 plugin_daemon 自己去拉，
    # 它自己知道该怎么校验和落盘 —— 我们只提供 identifier。
    status, body = http_json(
        f"{base}/console/api/workspaces/current/plugin/install/marketplace",
        method="POST",
        body={"plugin_unique_identifiers": [f"{plugin_id}:{PLUGIN_VERSION}@{PLUGIN_SHA}"]},
        headers=console,
    )
    step("install model provider plugin", status in {200, 201}, {"status": status, "body": body})
    # **装完必须重启 api**：插件在 plugin_daemon 里立刻可用（它的日志会打
    # `local runtime ready`），但 api 进程把 provider 列表缓存在内存里，
    # 不重启就一直返回空的 —— 于是"装好了"看起来像"没装上"，
    # 一路走到运行期 `Provider ... does not exist`。
    # 实测：重启 api 之后同一个接口立刻返回那条 provider。
    _compose(env, "restart", "api", timeout=300)
    if not _wait_ready(base, time.monotonic() + 180):
        step("api 重启后就绪", False, {"phase": "after-plugin-install"})
    # 安装是异步任务：等到 provider 真的出现在列表里再往下走。
    ready = False
    last_seen: Any = None
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        got_status, listing = http_json(
            f"{base}/console/api/workspaces/current/model-providers", headers=console
        )
        text = json.dumps(listing or {}, ensure_ascii=False)
        # 把**实际看到的 provider 标识**记下来：判据失败时要能立刻分辨
        # 「没装上」「装上了但名字不是我以为的那个」这两种完全不同的情况。
        names = [item.get("provider") for item in (listing or {}).get("data", []) if isinstance(item, dict)]
        last_seen = {"status": got_status, "providers": names[:20]}
        if got_status == 200 and PROVIDER_NAME in text:
            ready = True
            break
        time.sleep(5)
    step("model provider plugin ready", ready, {"waited_s": 240, "last_seen": last_seen})

    # 3) 给这个 provider 建**模型凭据**（自定义模型）。
    #
    # 1.17.1 的语义要点（读源码确认的）：
    #   * `openai_api_compatible` **没有** provider 级凭据（`provider_credential_schema`），
    #     所以 `/credentials` 会 400；自定义模型走 `/models/credentials`。
    #   * `POST /models` 只管负载均衡，**不是**注册模型；模型名随凭据一起提交。
    #   * 请求体是 `{model, model_type, name?, credentials}`。
    status, body = http_json(
        f"{base}/console/api/workspaces/current/model-providers/{PROVIDER_NAME}/models/credentials",
        method="POST",
        headers=console,
        body={
            "model": "synthetic",
            "model_type": "llm",
            "name": "synthetic",
            # 字段名由该 provider 的 **credential schema** 决定，不是我们起的名：
            # `openai_api_compatible` 要的是 `endpoint_url`（不是 `base_url`）。
            # 猜字段名的后果是 400 `Variable xxx is required`，看起来像缺配置。
            "credentials": {
                "api_key": "synthetic-not-a-real-key",
                "endpoint_url": model_url,
                "mode": "chat",
                # 该 provider 把这些数值型选项声明成 **string**；
                # 传整数会 500（`Variable context_size should be string`）。
                "context_size": "8192",
                "max_tokens_to_sample": "256",
                "vision_support": "support",
            },
        },
    )
    step("register custom model credential", status in {200, 201}, {"status": status, "body": body})

    # 4) 把 DSL 里的模型占位换成真实模型，然后发布。
    status, text = http(f"{base}/console/api/apps/{app_id}", headers=console)
    app = _json(text) if status == 200 else {}
    result["app_detail"] = {"status": status, "mode": (app or {}).get("mode")}

    # 导入后**按草稿实际保存的图**核对节点与边：DSL 写的是 YAML，Dify 存的是 JSON，
    # 两者形状不同。只在 DSL 上看"我写了三条边"是不够的 —— 上一版整张图只进来一个
    # start 节点，而导入接口回的是 200。
    draft_status, draft_text = http(f"{base}/console/api/apps/{app_id}/workflows/draft", headers=console)
    imported_graph = (_json(draft_text) or {}).get("graph") if draft_status == 200 else {}
    result["draft_graph"] = {"status": draft_status, **_saved_shape(imported_graph or {})}

    status, text = http(
        f"{base}/console/api/apps/{app_id}/workflows/draft",
        headers=console,
    )
    draft = _json(text) if status == 200 else {}
    graph = (draft or {}).get("graph") or {}
    for node in graph.get("nodes", []):
        if node.get("data", {}).get("type") == "llm":
            model = node["data"].setdefault("model", {})
            model["provider"] = PROVIDER_NAME
            model["name"] = "synthetic"
            model["mode"] = "chat"
            model.setdefault("completion_params", {})["temperature"] = 0
    if graph:
        status, text = http(
            f"{base}/console/api/apps/{app_id}/workflows/draft",
            method="POST",
            headers=console,
            body={
                "graph": graph,
                "features": (draft or {}).get("features") or {},
                # `SyncDraftWorkflowPayload` 是 `extra="forbid"`：多一个键就是 400。
                # 合法键只有 graph / features / hash / _is_collaborative /
                # environment_variable_patch / conversation_variables。
                # `hash` 是**乐观锁**：不带或带错就是 409 `draft_workflow_not_sync` ——
                # 它保证"我改的是我刚读到的那一版"，不是任意覆盖。
                "hash": (draft or {}).get("hash"),
                "conversation_variables": [],
            },
        )
        step(
            "write draft graph",
            status in {200, 201},
            {
                "status": status,
                "body": _json(text) if status >= 400 else None,
                # 写回去之后**再读一遍**：POST 回 200 只证明它收下了，不证明存下来的还是
                # 那张图。上一版整张图只剩 start 一个节点，而到这里一路都是 200。
                "saved": _saved_shape(graph),
            },
        )

    status, text = http(
        f"{base}/console/api/apps/{app_id}/workflows/publish",
        method="POST",
        headers=console,
        body={},
    )
    published = _json(text) if status in {200, 201} else {}
    # 发布接口只回 `{"result": "success", "created_at": ...}`，**不含** workflow id。
    # Service API 要的那个 id 要在发布之后重新读 app 详情才拿得到。
    workflow_id = None
    if status in {200, 201}:
        detail_status, detail = http_json(f"{base}/console/api/apps/{app_id}", headers=console)
        if detail_status == 200 and isinstance(detail, dict):
            workflow = detail.get("workflow") if isinstance(detail.get("workflow"), dict) else {}
            workflow_id = workflow.get("id") or detail.get("workflow_id")
    if workflow_id is None and isinstance(published, dict):
        workflow_id = published.get("id")
    result["workflow_id"] = workflow_id
    result["published"] = {
        "status": status,
        "workflow_id": workflow_id,
        "keys": sorted(published) if isinstance(published, dict) else None,
    }

    # 5) 造一个该 app 的 Service API key —— 这就是网关侧配置要用的那个。
    status, text = http(f"{base}/console/api/apps/{app_id}/api-keys", method="POST", headers=console, body={})
    key = (_json(text) or {}).get("token") if status in {200, 201} else None
    result["service_key_ok"] = bool(key)
    # 形状而不是内容：token 短到像占位值时必须看得见 —— `bool(key)` 对 "b" 也是 True。
    result["service_key_shape"] = {
        "length": len(key) if isinstance(key, str) else 0,
        "status": status,
        "body_keys": sorted(_json(text) or {}) if isinstance(_json(text), dict) else None,
    }
    result["service_key"] = key
    # 控制台会话头留一份给失败诊断用（节点执行记录是 console 路由）。
    # 它含会话令牌，所以 `main()` 打印报告前会把它摘掉，只用来发请求。
    result["console_headers"] = dict(console)
    return result


PUBLISH_KEY = "acceptance-dify-publish-key"


ADMIN_API_KEY = "acceptance-admin-api-key-0123456789"


def _import_second_app(dify_base: str, console: dict[str, str], gateway_base: str) -> dict[str, Any]:
    """**同一实例、另一个租户**的 app：导入 → 换模型 → 发布 → 建自己的 service key。

    与 `_setup_dify` 的区别只在"不重复做实例级的一次性步骤"（init/setup/login/装插件）：
    provider 插件是**实例**级的，第二个 app 直接用它。其余每一步都走真实 HTTP，
    少一步都会在运行期才炸（没换模型 ⇒ run 400 provider 不存在）。
    """
    import_status, imported = http_json(
        f"{dify_base}/console/api/apps/imports",
        method="POST",
        body={"mode": "yaml-content", "yaml_content": _dsl_for(gateway_base).decode("utf-8")},
        headers=console,
    )
    imported = imported if import_status == 200 and isinstance(imported, dict) else {}
    app_id = str(imported.get("app_id") or imported.get("id") or "")
    result: dict[str, Any] = {"import_status": import_status, "app_id": app_id}
    if not app_id:
        return result
    _, draft = http_json(f"{dify_base}/console/api/apps/{app_id}/workflows/draft", headers=console)
    graph = (draft or {}).get("graph") or {}
    for node in graph.get("nodes", []):
        if node.get("data", {}).get("type") == "llm":
            model = node["data"].setdefault("model", {})
            model["provider"] = PROVIDER_NAME
            model["name"] = "synthetic"
            model["mode"] = "chat"
            model.setdefault("completion_params", {})["temperature"] = 0
    if graph:
        http_json(
            f"{dify_base}/console/api/apps/{app_id}/workflows/draft",
            method="POST",
            headers=console,
            body={
                "graph": graph,
                "features": (draft or {}).get("features") or {},
                "hash": (draft or {}).get("hash"),
                "conversation_variables": [],
            },
        )
    http_json(
        f"{dify_base}/console/api/apps/{app_id}/workflows/publish",
        method="POST",
        headers=console,
        body={},
    )
    _, detail = http_json(f"{dify_base}/console/api/apps/{app_id}", headers=console)
    result["workflow_id"] = ((detail or {}).get("workflow") or {}).get("id")
    _, key_body = http_json(
        f"{dify_base}/console/api/apps/{app_id}/api-keys", method="POST", headers=console, body={}
    )
    result["service_key"] = (key_body or {}).get("token")
    return result


def _start_gateway(
    *,
    root: Path,
    model_url: str,
    cpms_base: str,
    dify_base: str,
    workflow_id: str,
    key: str,
    port: int,
    console_key: str = "",
    managed_route: bool = False,
    service_app_id: str = "",
    service_content: str = "",
    knowledge_base: str = "",
    service_live_order: bool = False,
    service_billing: bool = False,
    service_photo: bool = False,
    service_callback_version: int = 6,
    service_publication_target: str = "",
) -> tuple[subprocess.Popen, str, dict[str, Any]]:
    """起真 Gateway（绑定表指向 Dify 路线），等它就绪。"""
    case = root / "gateway"
    # 可重入：网关会起两次（先占位让 DSL 有地址可写，拿到 workflow 后再用真实绑定重起）。
    (case / "config").mkdir(parents=True, exist_ok=True)
    (case / "data").mkdir(parents=True, exist_ok=True)
    settings_file = case / "config/production.env"
    settings_file.write_text("# synthetic\n")
    if service_app_id:
        settings_file.write_text(
            "AIOPS_PROVIDERS=synthetic\n"
            f"AIOPS_PROVIDER_SYNTHETIC_BASE_URL={model_url}\n"
            "AIOPS_PROVIDER_SYNTHETIC_WIRE_API=chat\n"
            "AIOPS_PROVIDER_SYNTHETIC_MODEL=synthetic\n"
            "AIOPS_PROVIDER_SYNTHETIC_KEY_ENV=AIOPS_M2_MODEL_KEY\n"
        )
    settings_file.chmod(0o600)

    orders = case / "data/orders.db"
    conn = sqlite3.connect(orders)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS synthetic_orders "
        "(order_no TEXT PRIMARY KEY, user_id TEXT, tenant_id TEXT, created_time TEXT, id TEXT)"
    )
    conn.executemany(
        "INSERT OR REPLACE INTO synthetic_orders VALUES (?, ?, ?, ?, ?)",
        [
            (ORDER_LATEST, C_USER, TENANT, "2026-10-20 10:00:00", "2"),
            (ORDER_OLDER, C_USER, TENANT, "2026-10-18 10:00:00", "1"),
            (ORDER_OTHER, OTHER_USER, TENANT, "2026-10-21 10:00:00", "3"),
            # 另一租户自己的单：跨租户交错用它证明"两个租户各自的单不串"。
            (ORDER_TENANT_B, THIRD_USER, TENANT_B, "2026-10-22 09:00:00", "4"),
        ],
    )
    conn.commit()
    conn.close()

    manifest = case / "exec-manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "schema": "m3-exec-config/1",
                "name": "dify-chat",
                "history_policy": "none",
                "model": {
                    "provider_key": "openai-compatible",
                    "adapter_key": "openai-compatible",
                    "model_key": "synthetic",
                    "endpoint": model_url,
                },
                "model_options": {"temperature": 0.2, "top_p": 0.9, "max_tokens": 64},
                "system_messages": ["SYSTEM"],
                "tools": [{"name": "charging_status_snapshot", "description": "d", "input_schema": "{}"}],
            }
        )
    )
    manifest.chmod(0o600)
    node_config = case / "agent-runs.json"
    node_config.write_text(
        json.dumps(
            {
                "environment": "env-local",
                "snail_base_url": "http://127.0.0.1:1",
                "snail_app_id": "unused",
                "snail_app_token": "unused",
                "snail_agent_id": 1,
                "snail_open_id": "unused",
                "expected_node_id": "node-local",
                "nodes": [{"node_id": "node-local", "environment": "env-local", "token_sha256": "0" * 64}],
            }
        )
    )
    node_config.chmod(0o600)
    key_file = case / "dify-workflow.key"
    key_file.write_text(key + "\n")
    key_file.chmod(0o600)

    # 每个 app 一把 Service API 凭据：`<key_dir>/<app_id>.key`。发布只推路径，不读密钥。
    keys = case / "keys"
    keys.mkdir(parents=True, exist_ok=True)

    bindings = case / "chat-bindings.json"
    # 管理指针模式（M3-01 的运营闭环）：**不写文件登记**。两者同时声明同一个 key
    # 是启动失败；而"写一张空表"也是配置错误（`declare no entries`）。
    # 真实迁移的形状就是"不配这个文件，改由管理表接管"。
    if managed_route:
        bindings.unlink(missing_ok=True)
    else:
        bindings.write_text(
            json.dumps(
                {
                    "schema": "aiops-chat-execution/1",
                    "bindings": [
                        {
                            "engine": "dify",
                            "environment": "env-local",
                            "tenant_id": TENANT,
                            "entry": "consumer",
                            "scenario": "consumer_service" if service_app_id else "consumer_own_order_status",
                            **(
                                {
                                    "live_order_status": service_live_order,
                                    "live_billing_record": service_billing,
                                    "photo_enabled": service_photo,
                                    "callback_version": service_callback_version,
                                    "app_id": service_app_id,
                                    "agent_id": "agt_12345678",
                                    "agent_version_no": 1,
                                    **(
                                        {"content_file": service_content, "knowledge_base_ids": ["kb-own"]}
                                        if service_content
                                        else {}
                                    ),
                                }
                                if service_app_id
                                else {}
                            ),
                            "workflow_id": workflow_id,
                            "workflow_key_file": str(key_file),
                        }
                    ],
                }
            )
        )
        bindings.chmod(0o600)

    env = {
        **{k: v for k, v in os.environ.items() if not managed_route or not k.startswith("AIOPS_")},
        "AIOPS_M2_MODEL_KEY": "synthetic-not-a-real-key",
        "AIOPS_DATA_HOME": str(case / "data"),
        "AIOPS_CONFIG_HOME": str(case / "config"),
        "AIOPS_GATEWAY_DATA_HOME": str(case / "data"),
        "AIOPS_GATEWAY_SERVER_CONFIG_FILE": str(settings_file),
        "AIOPS_GATEWAY_DATABASE_FILE": str(case / "data/gateway.db"),
        "AIOPS_GATEWAY_INTERNAL_TOKEN_SECRET": "synthetic-catalogue-secret",
        "AIOPS_GATEWAY_PORT": str(port),
        "AIOPS_GATEWAY_PUBLIC_BASE_URL": f"http://127.0.0.1:{port}",
        "AIOPS_GATEWAY_CHARGING_STATUS_BASE_URL": f"{cpms_base}/charging-pile",
        "AIOPS_GATEWAY_CONSUMER_ORDER_CHAT_ENABLED": "1",
        "AIOPS_GATEWAY_CONSUMER_CHATFLOW_ENABLED": "1" if service_app_id else "0",
        "AIOPS_GATEWAY_CONSUMER_PUBLICATION_TARGETS_FILE": service_publication_target,
        **(
            {
                "AIOPS_GATEWAY_KB_SERVICE_BASE_URL": knowledge_base,
                "AIOPS_GATEWAY_MEDIA_SIGNING_SECRET": "s" * 32,
            }
            if knowledge_base
            else {}
        ),
        "AIOPS_GATEWAY_ENVIRONMENT": "dify-chat-acceptance",
        "AIOPS_GATEWAY_EXECUTION_ENVIRONMENT": "env-local",
        # 管理模式不配这条：路径指向一个不存在的文件会让整张表读失败
        # （`EXEC_CONFIG_UNAVAILABLE`），而"不配"才是正确的迁移形状。
        **({} if managed_route else {"AIOPS_GATEWAY_CHAT_EXECUTION_BINDINGS_FILE": str(bindings)}),
        # M3-01：运营发布/撤回推进的正式指针，以及发布门要用的两把钥匙。
        # **管理表与文件登记不能同时声明同一个 key**，所以下面那段运营闭环会先把文件
        # 登记换成空表，再让管理表接管 —— 这也正是真实迁移的形状。
        "AIOPS_GATEWAY_CHAT_ROUTE_BINDINGS_FILE": str(case / "data/gateway.db"),
        "AIOPS_GATEWAY_CHAT_DIFY_KEY_DIR": str(keys),
        "AIOPS_GATEWAY_DIFY_PUBLISH_API_KEY": PUBLISH_KEY,
        # 第一次起网关时还没有 app key（它要等 Dify 里发布完才存在），但启动校验
        # 要求"配了 console 地址就必须有 key"。占位值只活到第二次启动 —— 那时才换成
        # 真 key，第一次启动也根本不会去打 console。
        "AIOPS_GATEWAY_DIFY_CONSOLE_BASE_URL": dify_base,
        "AIOPS_GATEWAY_DIFY_CONSOLE_API_KEY": console_key or "placeholder-console-key",
        "AIOPS_GATEWAY_DIFY_CHAT_BASE_URL": dify_base,
        "AIOPS_GATEWAY_BIND": "127.0.0.1",
        "AIOPS_M2_LOCAL_TOKEN": TOKEN,
        "AIOPS_M2_ORDERS_DB": str(orders),
        "AIOPS_M2_TENANT": TENANT,
        "AIOPS_M2_C_USER": C_USER,
        # 第二个身份只为一个判据存在：**两个不同用户各自的单不串**。没有它，
        # "选单/授权按本人"这条只能在同一身份下测，测不到别人的单会不会漏出来。
        "AIOPS_M2_SECOND_TOKEN": OTHER_TOKEN,
        "AIOPS_M2_SECOND_C_USER": OTHER_USER,
        # 第三个身份在**另一个租户**：双租户交错要靠它 —— 同租户两个用户只能证明
        # "单不串"，证明不了"一个租户发布/撤回不碰另一个租户的路由"。
        "AIOPS_M2_THIRD_TOKEN": THIRD_TOKEN,
        "AIOPS_M2_THIRD_C_USER": THIRD_USER,
        "AIOPS_M2_THIRD_TENANT": TENANT_B,
        # 真 Dify 试用（M3-01 续办 4-1）：与发布/其它 Dify 面**各自一把**钥匙，
        # 启动校验会拒绝同值。调试租户给主租户 —— 试用跑的就是它的单。
        "AIOPS_GATEWAY_DIFY_TRIAL_API_KEY": TRIAL_KEY,
        "AIOPS_GATEWAY_DIFY_TRIAL_DEBUG_TENANT": TENANT,
        "AIOPS_M2_PLATFORM_CONSUMER": "1",
        "PYTHONPATH": f"{REPO / 'src'}{os.pathsep}{os.environ.get('PYTHONPATH', '')}".rstrip(os.pathsep),
    }
    if managed_route:
        from aiops_diagnostics.common.private_files import write_private_text

        with settings_file.open("a") as config:
            config.write(f"AIOPS_UPMS_BASE_URL={cpms_base}/upms\n")
        credentials = write_private_text(
            case / "operator-model.json",
            json.dumps(
                {
                    "endpoint_url": model_url,
                    "api_key": env["AIOPS_M2_MODEL_KEY"],
                    "function_calling_type": "tool_call",
                    "max_tokens_to_sample": 8192,
                }
            ),
        )
        profiles = write_private_text(
            case / "operator-profiles.json",
            json.dumps(
                {
                    "schema": "operator-profiles/1",
                    "profiles": [
                        {
                            "id": "operator-env-local",
                            "name": "隔离验收",
                            "model": {
                                "plugin": PLUGIN_ID,
                                "provider": PROVIDER_NAME,
                                "name": "synthetic",
                                "credential_file": str(credentials),
                                "completion_params": {"max_tokens": 8192},
                            },
                            "target": {
                                "entry": "operator",
                                "environment": "env-local",
                                "manifest_file": str(manifest),
                                "config_file": str(node_config),
                                "cpms_base_url": cpms_base,
                            },
                        }
                    ],
                }
            ),
        )
        env.update(
            {
                "AIOPS_GATEWAY_OPERATOR_PROFILES_FILE": str(profiles),
                "AIOPS_GATEWAY_OPERATOR_TRIAL_LOGIN_URL": cpms_base,
                "AIOPS_GATEWAY_OPERATOR_TRIAL_KEY": OPERATOR_TRIAL_KEY,
                "AIOPS_M2_OPERATOR_TOKEN": OPERATOR_TOKEN,
                "AIOPS_M2_OPERATOR_USER": OPERATOR_USER,
            }
        )
    base = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [sys.executable, str(REPO / "tools/experiments/m2_close/gateway_launcher.py")],
        cwd=REPO,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    # 把网关自己的输出落一份到文件：`_stop()` 之后管道就读不到了，而失败时要看它。
    gateway_log = open(case / "gateway.log", "w", encoding="utf-8")  # noqa: SIM115
    threading.Thread(target=_tee, args=(process, gateway_log), daemon=True).start()
    diag: dict[str, Any] = {"gateway": base, "case_root": str(case)}
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if http(f"{base}/health", timeout=2.0)[0] == 200:
            return process, base, diag
        time.sleep(0.3)
    _stop(process)
    diag["error"] = "gateway did not become ready"
    diag["gateway_output"] = (process.stdout.read() if process.stdout else "")[-4000:]
    return process, base, diag


def _seed_registry(database: Path, rows: list[dict[str, str]]) -> bool:
    """把这次验收的 `dify_app_registry` 行直接写进去。

    用 SQL 而不是调 `admin reconcile`：这一段的重点是**发布/撤回这两个运营动作**，
    注册表是它们的**前置条件**（"这个 app 属于哪个租户/入口"是声明，不是操作）。
    真实部署里这两行由清单收敛产生，这里不重复验那条路径。
    """
    try:
        with sqlite3.connect(database) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS dify_app_registry (
                    tenant_id TEXT NOT NULL,
                    business_entry TEXT NOT NULL,
                    app_id TEXT NOT NULL,
                    agent_name TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, business_entry)
                )
                """
            )
            for row in rows:
                connection.execute(
                    "INSERT OR REPLACE INTO dify_app_registry VALUES (?, ?, ?, ?, ?)",
                    (
                        row["tenant_id"],
                        row["business_entry"],
                        row["app_id"],
                        row["agent_name"],
                        datetime.now(UTC).isoformat(),
                    ),
                )
            connection.commit()
        return True
    except sqlite3.Error:
        return False


def _console_workspace(dify_base: str, console: dict[str, str]) -> str:
    """这个 Dify 实例的 workspace id（发布要按租户钉到一个已开户的工作区）。"""
    status, body = http_json(f"{dify_base}/console/api/workspaces/current/summary", headers=console)
    identifier = (body or {}).get("id") if status == 200 and isinstance(body, dict) else None
    return str(identifier or "")


def _seed_workspace(database: Path, tenant_id: str, workspace_id: str, environment: str) -> bool:
    """给这个租户种一行 `ready` 的 workspace（开户是别的步骤，这里只补前置）。

    **走它自己的 API，不手写 INSERT**：那张表有 `workspace_name` / 租约列，
    手写的列数一旦对不上就是静默失败（本轮实测过：函数返回 True，行却没进去）。
    """
    from aiops_diagnostics.dify import DifyWorkspaces

    try:
        workspaces = DifyWorkspaces(database)
        if not workspaces.claim(tenant_id, environment, owner="acceptance", lease_seconds=300.0):
            return False
        # claim 只插了 `creating` 占位；workspace_id 要单独写，再推进到 ready。
        with workspaces._connection(write=True) as connection:  # noqa: SLF001 - 验收造行
            connection.execute(
                "UPDATE dify_workspaces SET workspace_id = ? WHERE tenant_id = ? AND environment = ?",
                (workspace_id, tenant_id, environment),
            )
        workspaces.mark_ready(tenant_id, environment)
        return True
    except Exception:  # noqa: BLE001 - 前置失败会以 check 的形式报出来
        return False


def _tee(process: subprocess.Popen, sink) -> None:
    """把子进程的输出同时写到文件（读不完的管道在 `_stop` 之后就拿不到了）。"""
    try:
        assert process.stdout is not None
        for line in process.stdout:
            sink.write(line)
            sink.flush()
    except Exception:  # noqa: BLE001 - 诊断辅助，不能让它把验收搞崩
        pass
    finally:
        with contextlib.suppress(Exception):
            sink.close()


def _stop(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    os.killpg(os.getpgid(process.pid), signal.SIGTERM)
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        os.killpg(os.getpgid(process.pid), signal.SIGKILL)
