"""正式配置边界，以及真正 nginx 的路径/认证透传。"""

import json
import re
import shutil
import socket
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.nginx

DEPLOY = Path(__file__).resolve().parents[1] / "deploy/node-runtime"


def test_runtime_is_internal_and_keeps_credentials_separate():
    config = yaml.safe_load((DEPLOY / "compose.yaml").read_text())
    services = config["services"]
    assert services["model-proxy"]["entrypoint"] == [
        "python",
        "/opt/aiops-src/services/model-proxy/model_proxy.py",
    ]
    assert set(services) == {"store", "platform", "node", "model-proxy"}
    for name in ("node", "platform", "store"):
        assert all(config["networks"][n]["internal"] for n in services[name]["networks"])
    assert services["platform"]["networks"]["trial"]["ipv4_address"] == "${AIOPS_NODE_PLATFORM_ADDRESS:?}"
    assert all(not s.get("ports") for s in services.values())
    for name in ("node", "platform", "model-proxy"):
        assert services[name]["user"] == "${AIOPS_NODE_UID:?}:${AIOPS_NODE_GID:?}"
    assert "--aiops.node.managed-publication=true" in services["node"]["command"]
    assert "upstream_api_key" not in json.dumps(services["node"])
    assert all("/etc/aiops-41" not in v for s in services.values() for v in s.get("volumes", []))
    assert services["model-proxy"]["volumes"] == [
        "${AIOPS_NODE_CONFIG:?}/model-proxy:/etc/m2live:ro",
        "${AIOPS_NODE_CONFIG:?}/tls/proxy:/etc/m2live-tls:ro",
    ]


def test_node_tool_declaration_mount_matches_the_jvm_path():
    node = yaml.safe_load((DEPLOY / "compose.yaml").read_text())["services"]["node"]
    options = [part for part in node["command"] if part.startswith("-Daiops.node.tools-file=")]
    assert len(options) == 1, "节点命令必须显式加载工具声明"
    assert node["command"].index(options[0]) < node["command"].index("-jar")
    target = options[0].split("=", 1)[1]
    mount = next(
        volume for volume in node["volumes"] if isinstance(volume, dict) and volume["target"] == target
    )
    assert mount == {
        "type": "bind",
        "source": "${AIOPS_NODE_CONFIG:?}/node/operator-tools.json",
        "target": target,
        "read_only": True,
        "bind": {"create_host_path": False},
    }


def test_nginx_forwards_only_node_posts_with_original_credentials(tmp_path):
    nginx = shutil.which("nginx")
    if not nginx:
        pytest.skip("nginx 未安装；该环境不证明实际代理行为")
    certificate = tmp_path / "tls/callback"
    certificate.mkdir(parents=True)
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
            "/CN=callback.test",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(certificate / "server.key"),
            "-out",
            str(certificate / "server.crt"),
        ],
        check=True,
        capture_output=True,
    )
    context = ssl.create_default_context(cafile=str(certificate / "server.crt"))
    seen = []
    contracts = []
    remote_headers = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append((self.path, self.headers.get("Authorization"), None, b""))
            self.send_response(204)
            self.end_headers()

        def do_POST(self):  # noqa: N802
            contracts.append(self.headers.get("X-AI-Ops-Tool-Contract"))
            seen.append(
                (
                    self.path,
                    self.headers.get("Authorization"),
                    self.headers.get("X-AI-Ops-Exec-Config"),
                    self.rfile.read(int(self.headers["Content-Length"])),
                )
            )
            if self.path == "/v1/internal/remote-tools/execute":
                remote_headers.append(
                    {
                        "Content-Type": self.headers.get("Content-Type"),
                        "Authorization": self.headers.get("Authorization"),
                        "X-Internal-Token": self.headers.get("X-Internal-Token"),
                        "X-Request-Timestamp": self.headers.get("X-Request-Timestamp"),
                        "X-AI-Ops-Payload-Signature": self.headers.get("X-AI-Ops-Payload-Signature"),
                        "X-AI-Ops-Scope-Envelope": self.headers.get("X-AI-Ops-Scope-Envelope"),
                        "X-AI-Ops-Caller-Location": self.headers.get("X-AI-Ops-Caller-Location"),
                        "X-AI-Ops-Scope-Fingerprint": self.headers.get("X-AI-Ops-Scope-Fingerprint"),
                        "X-AI-Ops-Tenant-Id": self.headers.get("X-AI-Ops-Tenant-Id"),
                        "X-AI-Ops-Environment": self.headers.get("X-AI-Ops-Environment"),
                        "X-AI-Ops-Run-Id": self.headers.get("X-AI-Ops-Run-Id"),
                        "X-AI-Ops-Entry": self.headers.get("X-AI-Ops-Entry"),
                    }
                )
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_):
            pass

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    import runpy

    renderer = runpy.run_path(str(DEPLOY.parents[1] / "tools/content/render_node_callback.py"))
    text = renderer["render"](
        "127.0.0.1", str(tmp_path), str(tmp_path), f"http://127.0.0.1:{upstream.server_port}"
    )
    assert "lua_package_path" not in text
    extras = 'lua_package_path "/synthetic/?.lua;;";'
    assert extras in renderer["render"](
        "127.0.0.1", str(tmp_path), str(tmp_path), "http://127.0.0.1:1", extras
    )
    config = tmp_path / "nginx.conf"
    config.write_text(text.replace(":8788", f":{port}"))
    proc = subprocess.Popen(
        [nginx, "-e", "stderr", "-c", str(config), "-g", "daemon off;"], stderr=subprocess.PIPE
    )
    try:
        for _ in range(100):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                assert proc.poll() is None, proc.stderr.read().decode()
                time.sleep(0.02)
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context)
        )
        path = "/v1/internal/charging-status/claims/run_test"
        untrusted = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with pytest.raises(urllib.error.URLError) as error:
            untrusted.open(f"https://127.0.0.1:{port}{path}", data=b"{}", timeout=2)
        assert isinstance(error.value.reason, ssl.SSLCertVerificationError)
        with pytest.raises(urllib.error.HTTPError) as error:
            opener.open(f"http://127.0.0.1:{port}{path}", data=b"{}", timeout=2)
        assert error.value.code == 400
        assert seen == []
        for endpoint in ("claims", "completions", "execution-config"):
            path = f"/v1/internal/charging-status/{endpoint}/run_test"
            req = urllib.request.Request(
                f"https://127.0.0.1:{port}{path}",
                data=b"{}",
                headers={"Authorization": "Bearer synthetic", "X-AI-Ops-Exec-Config": "digest"},
            )
            with opener.open(req, timeout=2) as res:
                assert res.status == 204
            assert seen[-1] == (path, "Bearer synthetic", "digest", b"{}")
        for path, method in [
            ("/v1/assistant/questions", "POST"),
            ("/v1/internal/charging-status/claims/run_test", "GET"),
            ("/v1/internal/charging-status/claims/not-a-run", "POST"),
        ]:
            with pytest.raises(urllib.error.HTTPError) as error:
                opener.open(
                    urllib.request.Request(f"https://127.0.0.1:{port}{path}", method=method), timeout=2
                )
            assert error.value.code in (403, 404)
        assert len(seen) == 3
        root = "/v1/internal/operator-runs/run_test"
        from aiops_diagnostics.operator import operator_tools

        tails = ["completions", "stream-chunks"] + [
            f"tools/{tool.name}/{action}"
            for tool in operator_tools.tools()
            for action in ("authorization", "evidence")
        ]
        for tail in tails:
            path = root + "/" + tail
            with opener.open(
                urllib.request.Request(
                    f"https://127.0.0.1:{port}{path}",
                    data=b"{}",
                    headers={
                        "Authorization": "Bearer node-token",
                        "X-AI-Ops-Exec-Config": "manifest",
                        "X-AI-Ops-Tool-Contract": "request-target/1",
                    },
                ),
                timeout=2,
            ) as res:
                assert res.status == 204
            assert seen[-1] == (path, "Bearer node-token", "manifest", b"{}")
            assert contracts[-1] == "request-target/1"
        path = root + "/cpms/iotChargingDevice/getChargingMonitor/ORDER-1?current=1&size=50"
        with opener.open(
            urllib.request.Request(
                f"https://127.0.0.1:{port}{path}", headers={"Authorization": "Bearer task-grant"}
            ),
            timeout=2,
        ) as res:
            assert res.status == 204
        assert seen[-1] == (path, "Bearer task-grant", None, b"")
        for tool in operator_tools.tools():
            target = tool.request({"order_no": "ORDER-1", "name": "天河"})
            path = root + "/cpms" + target["path"] + "?" + target["query"]
            with opener.open(
                urllib.request.Request(
                    f"https://127.0.0.1:{port}{path}", headers={"Authorization": "Bearer task-grant"}
                ),
                timeout=2,
            ) as res:
                assert res.status == 204
            assert seen[-1] == (path, "Bearer task-grant", None, b"")
        path = "/v1/internal/consumer-tools/run_test/chSite/page?current=1&size=50"
        with opener.open(
            urllib.request.Request(
                f"https://127.0.0.1:{port}{path}", headers={"Authorization": "Bearer task-grant"}
            ),
            timeout=2,
        ) as res:
            assert res.status == 204
        remote_path = "/v1/internal/remote-tools/execute"
        with opener.open(
            urllib.request.Request(
                f"https://127.0.0.1:{port}{remote_path}",
                data=b'{"tool_name":"support"}',
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer must-be-stripped",
                    "X-Internal-Token": "tok-123",
                    "X-Request-Timestamp": "1730000000",
                    "X-AI-Ops-Payload-Signature": "sig-abc",
                    "X-AI-Ops-Scope-Envelope": "env-xyz",
                    "X-AI-Ops-Caller-Location": "loc-xyz",
                    "X-AI-Ops-Scope-Fingerprint": "fp-1",
                    "X-AI-Ops-Tenant-Id": "T-1",
                    "X-AI-Ops-Environment": "jiejia",
                    "X-AI-Ops-Run-Id": "run_1",
                    "X-AI-Ops-Entry": "consumer",
                },
            ),
            timeout=2,
        ) as res:
            assert res.status == 204
        assert remote_headers == [
            {
                "Content-Type": "application/json",
                "Authorization": None,
                "X-Internal-Token": "tok-123",
                "X-Request-Timestamp": "1730000000",
                "X-AI-Ops-Payload-Signature": "sig-abc",
                "X-AI-Ops-Scope-Envelope": "env-xyz",
                "X-AI-Ops-Caller-Location": "loc-xyz",
                "X-AI-Ops-Scope-Fingerprint": "fp-1",
                "X-AI-Ops-Tenant-Id": "T-1",
                "X-AI-Ops-Environment": "jiejia",
                "X-AI-Ops-Run-Id": "run_1",
                "X-AI-Ops-Entry": "consumer",
            }
        ]
        before_refused = len(seen)
        for path, method in [
            (remote_path, "GET"),
            (remote_path + "/extra", "POST"),
            (root + "/tools/shell/authorization", "POST"),
            # 每条 path_template **各自**成立，不统一加可选尾段：站点分页没有尾段，
            # 订单详情必须有单号。这两种形状实测会被渲染器放行的，只有通过前缀兜底才会。
            (root + "/cpms/chSite/page/ORDER-1", "GET"),
            (root + "/cpms/chSite/pageBOGUS", "GET"),
            (root + "/cpms/chSite/page/EXTRA", "GET"),
            # 新账务路径是/chOrderInfo/{order}；无尾段才是缺订单。
            # 订单值与路径逐字匹配仍由Gateway任务授权校验。
            (root + "/cpms/chOrderInfo", "GET"),
            ("/v1/internal/consumer-tools/run_test/chOrderInfo/getOrderInfoDetail/ORDER-1", "GET"),
            ("/v1/internal/consumer-tools/run_test/chSite/page", "POST"),
            (root + "/cpms/chOrderInfo/stopCharging/ORDER-1", "GET"),
            (root + "/cpms/chOrderInfo/getOrderInfoDetail/ORDER-1", "POST"),
        ]:
            with pytest.raises(urllib.error.HTTPError) as error:
                opener.open(
                    urllib.request.Request(f"https://127.0.0.1:{port}{path}", method=method), timeout=2
                )
            assert error.value.code in (403, 404)
        assert len(seen) == before_refused
        # 被拒的请求不能带走进程：正则回溯或错配把 nginx 打崩，白名单看起来「生效」，
        # 实际是上游全断。断言放在请求之后。
        assert proc.poll() is None
    finally:
        proc.terminate()
        proc.communicate(timeout=5)
        upstream.shutdown()


def test_nginx_callback_loads_optional_host_lua_conf_via_include(tmp_path):
    """宿主私有 Lua 配置物理隔离到 `${AIOPS_NODE_CONFIG}/lua-*.conf`：缺失可启动，存在即实际加载。"""
    nginx = shutil.which("nginx")
    if not nginx:
        pytest.skip("nginx 未安装；该环境不证明实际 include 行为")

    certificate = tmp_path / "tls/callback"
    certificate.mkdir(parents=True)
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
            "/CN=callback.test",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(certificate / "server.key"),
            "-out",
            str(certificate / "server.crt"),
        ],
        check=True,
        capture_output=True,
    )
    context = ssl.create_default_context(cafile=str(certificate / "server.crt"))
    seen: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            seen.append(self.path)
            _ = self.rfile.read(int(self.headers.get("Content-Length") or "0"))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_):
            pass

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]

        import runpy

        renderer = runpy.run_path(str(DEPLOY.parents[1] / "tools/content/render_node_callback.py"))
        expected_include = f"include {tmp_path}/lua-*.conf;"

        # 1. 目录中没有任何 lua-*.conf：不传 --lua-directives 渲染，nginx 正常校验、启动并通过回调。
        assert list(tmp_path.glob("lua-*.conf")) == []
        rendered_empty = renderer["render"](
            "127.0.0.1", str(tmp_path), str(tmp_path), f"http://127.0.0.1:{upstream.server_port}"
        )
        assert expected_include in rendered_empty
        assert "lua_package_path" not in rendered_empty
        config = tmp_path / "nginx.conf"
        config.write_text(rendered_empty.replace(":8788", f":{port}"), encoding="utf-8")

        chk_empty = subprocess.run(
            [nginx, "-t", "-e", "stderr", "-c", str(config)],
            capture_output=True,
            text=True,
        )
        assert chk_empty.returncode == 0, chk_empty.stderr

        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context)
        )

        def _probe_live_nginx() -> None:
            proc = subprocess.Popen(
                [nginx, "-e", "stderr", "-c", str(config), "-g", "daemon off;"],
                stderr=subprocess.PIPE,
            )
            try:
                for _ in range(100):
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                            break
                    except OSError:
                        assert proc.poll() is None, proc.stderr.read().decode()
                        time.sleep(0.02)
                req = urllib.request.Request(
                    f"https://127.0.0.1:{port}/v1/internal/execution-node/capabilities",
                    data=b"{}",
                    headers={"Authorization": "Bearer node-token", "Content-Type": "application/json"},
                )
                with opener.open(req, timeout=2) as res:
                    assert res.status == 204
            finally:
                proc.terminate()
                proc.communicate(timeout=5)

        _probe_live_nginx()
        assert seen == ["/v1/internal/execution-node/capabilities"]

        # 2. 放置宿主私有 lua-local.conf，不传 --lua-directives 重渲染，
        # 确认 nginx -T 实际加载该文件并可启动。
        lua_local = tmp_path / "lua-local.conf"
        lua_local.write_text(
            "map $http_x_probe $aiops_lua_probe {\n    default 0;\n    1 1;\n}\n",
            encoding="utf-8",
        )
        rendered_with_local = renderer["render"](
            "127.0.0.1", str(tmp_path), str(tmp_path), f"http://127.0.0.1:{upstream.server_port}"
        )
        assert expected_include in rendered_with_local
        config.write_text(rendered_with_local.replace(":8788", f":{port}"), encoding="utf-8")

        dump = subprocess.run(
            [nginx, "-T", "-e", "stderr", "-c", str(config)],
            capture_output=True,
            text=True,
        )
        assert dump.returncode == 0, dump.stderr
        assert f"# configuration file {lua_local}:" in dump.stdout
        assert "map $http_x_probe $aiops_lua_probe" in dump.stdout

        _probe_live_nginx()
        assert len(seen) == 2

        # 对照验证：若匹配到的 lua-*.conf 存在语法错误，nginx -t 必失败，证明 include 真实生效。
        lua_bad = tmp_path / "lua-invalid.conf"
        lua_bad.write_text("aiops_invalid_http_directive_for_test on;\n", encoding="utf-8")
        try:
            chk_bad = subprocess.run(
                [nginx, "-t", "-e", "stderr", "-c", str(config)],
                capture_output=True,
                text=True,
            )
            assert chk_bad.returncode != 0
        finally:
            lua_bad.unlink(missing_ok=True)
        chk_ok_again = subprocess.run(
            [nginx, "-t", "-e", "stderr", "-c", str(config)],
            capture_output=True,
            text=True,
        )
        assert chk_ok_again.returncode == 0, chk_ok_again.stderr
    finally:
        upstream.shutdown()


# --------------------------------------------------------------------------
# 节点制品记录：源码摘要必须跟着源码走
# --------------------------------------------------------------------------
def _digest_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("node_source_digest", DEPLOY / "source_digest.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_node_source_digest_matches_the_lock():
    """「节点源码改了但制品记录没更新」必须在 CI 变红。

    2026-10-30 的线上故障就是这样漏过去的：`images.lock.json` 的 `node.sha256` 是个死常量，
    而当时唯一的测试只断言「lock 与 HOST-CHANGE **两个常量彼此一致**」—— 两个常量互相点头，
    谁也没看真实源码。CI 不构建 Java，所以 jar 摘要验不了；源码摘要不需要 JDK。
    """
    module = _digest_module()
    value, count = module.digest()
    assert count > 10, "源码摘要只覆盖了很少的文件，规则可能写错了"
    assert value == module.locked(), (
        "services/execution-node 的源码摘要与 images.lock.json 不一致：\n"
        "  改了节点源码 → 按 deploy/node-runtime/README.md 构建并部署，然后更新\n"
        "  images.lock.json 的 node.source_sha256 / sha256 / bytes / source_commit。\n"
        "  只改文档或注释也照样要更新（摘要按字节算），这是有意的：制品记录必须指向真实源码。"
    )


def test_node_source_commit_is_a_real_commit():
    """`node.source_commit` 必须是一个提交号，不能是分支名或占位符。

    2026-10-31：#1239 把它写成了分支名占位符
    `pending-merge:fix/dual-entry-runtime-compatibility` 并合入 main。它不影响任何校验
    （jar 摘要与源码摘要各验各的），所以没人发现——但它是这一块唯一的「这是哪份源码」
    的指路字段，写成非 SHA 就等于把指路牌摘了。

    **判据是格式，不是"这个提交在历史里"**：CI 是 `fetch-depth: 1` 的浅克隆，祖先提交
    在检出里根本不存在，按可达性断言会让正确的值在 CI 里假红（本 PR 第一次推送就是这样）。
    而这次真正的缺陷形态恰是「不是 SHA」，格式校验抓得住它，且与克隆深度无关。
    """
    locked = json.loads((DEPLOY.parent / "m2-live-03" / "images.lock.json").read_text(encoding="utf-8"))
    commit = locked["node"]["source_commit"]
    assert re.fullmatch(r"[0-9a-f]{7,40}", commit), (
        f"images.lock.json 的 node.source_commit={commit!r} 不是提交号。"
        " 节点制品记录必须指向真实源码修订，不能写分支名或占位符。"
    )


def test_the_source_digest_actually_depends_on_the_source(tmp_path: Path):
    """对照组：源码变了摘要必须变，否则上面那条只是「函数恒返回同一个值」。"""
    module = _digest_module()
    base, _ = module.digest()
    copy = tmp_path / "node"
    shutil.copytree(module.SOURCE, copy, ignore=shutil.ignore_patterns("target", "__pycache__"))
    target = copy / "pom.xml"
    target.write_text(target.read_text(encoding="utf-8") + "\n<!-- one more comment -->\n", encoding="utf-8")
    changed, _ = module.digest(copy)
    assert changed != base
    # 构建产物不参与摘要：往 target/ 里丢文件不该改变它。
    (copy / "target").mkdir(exist_ok=True)
    (copy / "target" / "junk.jar").write_bytes(b"x")
    assert module.digest(copy)[0] == changed
