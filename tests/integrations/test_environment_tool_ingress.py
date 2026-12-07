"""真实HTTPS扩展入口：限定实际连接来源、声明工具和固定本机上游。"""

import http.client
import json
import runpy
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

from aiops_diagnostics.onboarding import release_consumer_broker as broker
from aiops_diagnostics.onboarding.release_governance import render_tool_ingress_conf

pytestmark = pytest.mark.nginx

ROOT = Path(__file__).resolve().parents[2]
renderer = runpy.run_path(str(ROOT / "tools/content/render_node_callback.py"))
render = renderer["render_ingress"]
render_native = renderer["render_native_turn_ingress"]


@pytest.mark.parametrize(
    ("gateway", "sources"),
    [
        ("https://remote.example:443", ["127.0.0.1"]),
        ("http://127.0.0.1:0", ["127.0.0.1"]),
        ("http://127.0.0.1:1;return 200", ["127.0.0.1"]),
        ("http://127.0.0.1:1", ["127.0.0.0/8"]),
        ("http://127.0.0.1:1", []),
        ("http://127.0.0.1:1", ["127.0.0.1", "127.0.0.1"]),
    ],
)
def test_reject_untrusted_deployment_parameters(gateway, sources):
    with pytest.raises(ValueError):
        render(gateway, sources)


@pytest.mark.parametrize(
    ("role", "gateway", "sources"),
    [
        ("unknown", "http://127.0.0.1:8788", ["192.0.2.1"]),
        ("control-plane", "http://example.test:8788", ["192.0.2.1"]),
        ("control-plane", "http://169.254.169.254:8788", ["192.0.2.1"]),
        ("customer-edge", "http://10.0.0.1:8788", ["192.0.2.1"]),
        ("customer-edge", "http://127.0.0.1:99999", ["192.0.2.1"]),
        ("customer-edge", "http://127.0.0.1:8788", ["0.0.0.0/0"]),
        ("customer-edge", "http://127.0.0.1:8788", ["192.0.2.1", "192.0.2.2"]),
    ],
)
def test_native_pilot_refuses_unscoped_ingress(role, gateway, sources):
    with pytest.raises(ValueError):
        render_native(role, gateway, sources)


def test_tool_ingress_matches_release_renderer():
    assert render("http://127.0.0.1:8788", ["127.0.0.1"]) == render_tool_ingress_conf(
        renderer["LOCATIONS"].read_text(),
        (ROOT / "ops/nginx/dify-consumer-callback.conf").read_text(),
        local_port=8788,
        sources=["127.0.0.1"],
    )


def test_tls_extension_preserves_company_routes_and_restricts_tools(tmp_path):
    binary = shutil.which("nginx")
    if not binary:
        pytest.skip("nginx未安装，不能证明真实入口")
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
            "subjectAltName=DNS:localhost",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    seen, processes = [], []

    class Upstream(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):  # noqa: N802
            seen.append(
                (self.path, dict(self.headers), self.rfile.read(int(self.headers.get("Content-Length", 0))))
            )
            ok = self.headers.get("Authorization") == "Bearer fixture-run"
            self.send_response(200 if ok else 401)
            self.end_headers()
            self.wfile.write(json.dumps({"authorized": ok}).encode())

        do_POST = do_GET

    server = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def start(source, tls=True, native=None):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        folder = tmp_path / str(port)
        folder.mkdir()
        content = render(f"http://127.0.0.1:{server.server_port}", [source])
        if native:
            content += render_native(native, f"http://127.0.0.1:{server.server_port}", [source])
        config = folder / "nginx.conf"
        config.write_text(
            f"pid {folder}/pid; error_log {folder}/error.log warn; events {{}} "
            "http { access_log off; proxy_http_version 1.1; proxy_request_buffering off; server {\n"
            f"listen 127.0.0.1:{port} {'ssl' if tls else ''};\n"
            f"ssl_certificate {cert}; ssl_certificate_key {key};\n"
            "set_real_ip_from 127.0.0.1; real_ip_header X-Forwarded-For;\n"
            "location / { return 418; }\n" + content + "\n} }\n"
        )
        proc = subprocess.Popen(
            [binary, "-e", "stderr", "-c", str(config), "-g", "daemon off;"], stderr=subprocess.PIPE
        )
        processes.append(proc)
        for _ in range(100):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    return f"{'https' if tls else 'http'}://localhost:{port}"
            except OSError:
                assert proc.poll() is None, proc.stderr.read().decode()
                time.sleep(0.02)
        pytest.fail("nginx未启动")

    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(cert))),
    )

    def call(base, path, method="POST", token="fixture-run", payload=b"{}", **headers):
        req = urllib.request.Request(
            base + path,
            data=payload if method == "POST" else None,
            method=method,
            headers={
                **({"Authorization": f"Bearer {token}"} if token is not None else {}),
                "Content-Type": "application/json",
                **headers,
            },
        )
        try:
            response = opener.open(req, timeout=3)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            return response.status

    try:
        base = start("127.0.0.1")
        # 测试上游只认原有运行令牌：401 且 seen 新增即代表代理到达，并非签名验证通过。
        turns = "/v1/internal/native-turns"
        peer_header = "X-AIOps-Native-Peer"
        for role, suffix, header in (
            ("control-plane", "", "X-AIOps-Native-Assertion"),
            ("customer-edge", "/callback", peer_header),
        ):
            exact = turns + suffix
            assert call(base, exact, token=None, **{header: "fixture"}) == 404
            target = start("127.0.0.1", native=role)
            before = len(seen)
            assert call(target, exact, token=None, **{header: "fixture", "X-Extra": "secret-marker"}) == 401
            assert len(seen) == before + 1 and seen[-1][1][header] == "fixture"
            # 宿主禁用请求缓冲时，试点仍须先验完整分块正文再送上游。
            conn = http.client.HTTPSConnection(
                "localhost",
                int(target.rsplit(":", 1)[1]),
                context=ssl.create_default_context(cafile=str(cert)),
            )
            try:
                conn.request(
                    "POST",
                    exact,
                    body=iter((b"x" * 512, b"y" * 1024)),
                    headers={header: "fixture"},
                    encode_chunked=True,
                )
                expected = 413 if role == "control-plane" else 401
                assert conn.getresponse().status == expected
                assert len(seen) == before + (1 if role == "control-plane" else 2)
            finally:
                conn.close()

            assert "X-Extra" not in seen[-1][1] and "Authorization" not in seen[-1][1]
            before = len(seen)
            assert call(target, exact, method="GET", token=None, **{header: "fixture"}) == 405
            assert call(target, exact + "?query=1", token=None, **{header: "fixture"}) == 400
            size = 1024 if role == "control-plane" else 1024 * 1024
            assert call(target, exact, token=None, payload=b"x" * (size + 1), **{header: "fixture"}) == 413
            assert (
                call(target, turns + ("" if suffix else "/callback"), token=None, **{header: "fixture"})
                == 404
            )
            assert call(target, exact, **{header: "fixture"}) == 403
            assert call(target, exact, token=None) == 401 and len(seen) == before
            assert (
                call(
                    start("192.0.2.10", native=role),
                    exact,
                    token=None,
                    **{header: "fixture", "X-Forwarded-For": "192.0.2.10"},
                )
                == 403
            )
            assert (
                call(start("127.0.0.1", tls=False, native=role), exact, token=None, **{header: "fixture"})
                == 403
            )
            assert len(seen) == before
        assert call(base, "/v1/internal/remote-tools/execute", token=None, **{peer_header: "fixture"}) == 401
        assert seen[-1][1][peer_header] == "fixture"
        assert (
            call(
                base,
                "/v1/internal/remote-tools/execute",
                token=None,
                **{"X-AIOps-Candidate-Token": "fixture"},
            )
            == 401
        )
        assert seen[-1][1]["X-AIOps-Candidate-Token"] == "fixture"
        path = "/v1/internal/consumer-data/agent"
        assert call(base, path, token="") == 401
        payload = b'{"question": "status"}'
        timestamp = str(int(time.time()))
        secret = "fixture-callback-key"
        signature = broker.callback_signature(secret, "fixture-run", timestamp, payload)
        signed = {broker.TIMESTAMP_HEADER: timestamp, broker.SIGNATURE_HEADER: signature}
        forged = {"X-Third-Session": "forged", "X-AIOps-Source-Key": "forged"}
        assert call(base, path, payload=payload, **signed, **forged) == 200
        _, headers, body = seen[-1]
        assert headers["Content-Type"] == "application/json"
        assert {key: headers[key] for key in signed} == signed
        assert not {h.lower() for h in forged} & {h.lower() for h in headers}
        broker.verify_callback_signature(
            secret,
            headers["Authorization"].removeprefix("Bearer "),
            headers[broker.TIMESTAMP_HEADER],
            headers[broker.SIGNATURE_HEADER],
            body,
        )
        for sibling, method in (
            ("consumer-data/status", "POST"),
            ("consumer-data/billing", "POST"),
            ("consumer-data/knowledge", "POST"),
            ("consumer-knowledge", "POST"),
            ("consumer-knowledge/catalogue", "GET"),
        ):
            assert call(base, "/v1/internal/" + sibling, method=method, **signed) == 200
            assert not {h.lower() for h in signed} & {h.lower() for h in seen[-1][1]}
        assert call(base, "/v1/internal/execution-node/capabilities") == 404
        assert call(base, "/v1/internal/charging-status/dify-read") == 404
        prefix = "/v1/internal/operator-runs/run_probe"
        assert call(base, prefix + "/cpms/chSite/page", "GET") == 404
        before = len(seen)
        for bad in (prefix + "/cpms/unknown", prefix + "/tools/not_declared/evidence", "/v1/internal/admin"):
            assert call(base, bad) == 404
        assert call(base, path, "GET") == 405
        assert call(base, "/v1/internal/charging-status/dify-read", "GET") == 404
        assert call(base, prefix + "/cpms/chSite/page", "HEAD") == 404
        assert call(base, "/v1/internal/consumer-knowledge/catalogue", "HEAD") == 405
        assert call(base, "/v1/assistant/questions") == 418
        assert call(base, "/upms/user/info", "GET") == 418
        assert len(seen) == before
        conn = http.client.HTTPSConnection(
            "localhost", int(base.rsplit(":", 1)[1]), context=ssl.create_default_context(cafile=str(cert))
        )
        try:
            conn.putrequest("POST", path)
            conn.putheader("Authorization", "Bearer duplicate-secret-marker")
            conn.putheader("Authorization", "Bearer another-secret-marker")
            conn.putheader("Content-Length", "0")
            conn.endheaders()
            assert conn.getresponse().status == 400
        finally:
            conn.close()
        assert len(seen) == before
        for log in tmp_path.rglob("*.log"):
            assert "secret-marker" not in log.read_text()
        denied = start("192.0.2.10")
        assert call(denied, path, **{"X-Forwarded-For": "192.0.2.10", "X-Real-IP": "192.0.2.10"}) == 403
        assert call(start("127.0.0.1", tls=False), path) == 403
        assert len(seen) == before
    finally:
        for proc in processes:
            proc.terminate()
            proc.wait(timeout=5)
        server.shutdown()
        server.server_close()
