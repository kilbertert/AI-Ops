#!/usr/bin/env python3
"""独立验收：不 import 候选树的测试文件，自己起 app、自己造替身、自己判。

这是 Codex 在本仓的验收思路：读候选的实现，用**另一份**驱动代码去证同样的判据。
它不复用 `tests/execution/test_m2_close_contract.py` 的任何 helper —— 复用会把「测试和实现
一起错」的可能性原样带进验收。

用法（从候选树根，用该树的解释器）：
  <candidate>/.venv/bin/python /path/to/self_accept.py --repo <candidate>

退出码 0 = 全部判据成立；1 = 有判据不成立（逐条打印）；2 = 环境不足。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import stat
import sys
import tempfile
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--repo", required=True, type=Path)
parser.add_argument("--out", type=Path)
args = parser.parse_args()
REPO = args.repo.resolve()
sys.path.insert(0, str(REPO / "src"))

from fastapi.testclient import TestClient  # noqa: E402

from aiops_diagnostics.gateway.gateway_api import create_gateway_app  # noqa: E402
from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings  # noqa: E402
from aiops_diagnostics.gateway.gateway_store import GatewayStore  # noqa: E402
from aiops_diagnostics.identity.caller_auth import CallerAuthError  # noqa: E402
from aiops_diagnostics.identity.scope_context import DataScope, ScopeContext, SubjectRecord  # noqa: E402

NODE_1 = "accept-node-1"
NODE_2 = "accept-node-2"
TOKEN_1 = "accept-token-1-0123456789"
TOKEN_2 = "accept-token-2-0123456789"
CALLER = "accept-caller-token"
TENANT = "TENANT-ACC"
USER = "USER-ACC"
HEADERS = {"Authorization": f"Bearer {CALLER}", "X-Business-Entry": "consumer"}
DELEGATE = "/v1/orders/{order}/charging-status/delegated"
CLAIM = "/v1/internal/charging-status/claims/{run}"

checks: list[dict[str, object]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": detail})


def scope() -> ScopeContext:
    subject = SubjectRecord(b_user_id="", c_user_id=USER, tenant_id=TENANT)
    return ScopeContext.build(
        caller=subject,
        subject=subject,
        delegated=False,
        effective_tenant_id=TENANT,
        data_scope=DataScope(type="self"),
        roles=frozenset(),
        permissions=frozenset({"aiops:orders:read"}),
        resolved_at=datetime(2026, 10, 18, tzinfo=UTC),
    )


class Resolver:
    def resolve(self, token: str, *, required_scope: str, **_kwargs):
        if token != CALLER:
            raise CallerAuthError("invalid", code="caller_auth.invalid")
        return scope()


class Orders:
    """订单授权替身：`owner` 可变，`down` 可置位。判据与真授权器同一条。"""

    def __init__(self) -> None:
        self.owner = {"ORDER-1": USER}
        self.down = False
        self.allow_calls = 0
        self.hook_at: int | None = None
        self.hook = None
        self.hook_fired = False

    def can_access(self, context: ScopeContext, order_no: str) -> bool:
        if self.down:
            raise CallerAuthError("unavailable", code="caller_auth.unavailable")
        allowed = context.data_scope.type == "self" and self.owner.get(order_no) == USER
        if allowed:
            self.allow_calls += 1
            if self.hook_at == self.allow_calls:
                self.hook_fired = True
                assert self.hook is not None
                self.hook()
        return allowed


class Runtime:
    def shutdown(self) -> None:
        pass


def cpms() -> tuple[HTTPServer, dict]:
    state = {"calls": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_a: object) -> None:
            pass

        def do_GET(self) -> None:  # noqa: N802
            prefix = "/pile/chOrderInfo/chargingInfo/"
            order = self.path[len(prefix) :] if self.path.startswith(prefix) else ""
            if order == "ORDER-1":
                state["calls"] += 1
                payload = {
                    "code": 0,
                    "msg": "ok",
                    "data": {"orderNo": order, "status": "0", "plateNo": "NOPE", "userId": "NOPE"},
                }
            else:
                payload = {"code": 1, "msg": "missing", "data": None}
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["base"] = f"http://127.0.0.1:{server.server_port}/pile"
    return server, state


def config_file(root: Path, expected_node: str = NODE_1) -> Path:
    path = root / "agent-runs.json"
    path.write_text(
        json.dumps(
            {
                "environment": "env-acc",
                "snail_base_url": "http://127.0.0.1:1",
                "snail_app_id": "accept-app",
                "snail_app_token": "accept-app-token",
                "snail_agent_id": 3,
                "snail_open_id": "accept-open",
                "expected_node_id": expected_node,
                "nodes": [
                    {
                        "node_id": NODE_1,
                        "environment": "env-acc",
                        "token_sha256": hashlib.sha256(TOKEN_1.encode()).hexdigest(),
                    },
                    {
                        "node_id": NODE_2,
                        "environment": "env-acc",
                        "token_sha256": hashlib.sha256(TOKEN_2.encode()).hexdigest(),
                    },
                ],
            }
        )
    )
    path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    return path


def build(root: Path, upstream: str):
    cfg = config_file(root)
    prod = root / "production.env"
    prod.write_text("# synthetic acceptance\n")
    prod.chmod(0o600)
    settings = GatewayServerSettings(
        data_home=root,
        database_file=root / "gateway.db",
        server_config_file=prod,
        charging_status_base_url=upstream,
        execution_environment="env-acc",
        agent_run_config_file=str(cfg),
    )
    orders = Orders()
    app = create_gateway_app(
        settings=settings,
        store=GatewayStore(settings.database_file),
        runtime=Runtime(),
        caller_resolver=Resolver(),
        order_authorizer=orders,
    )
    return TestClient(app)


def main() -> int:
    server, state = cpms()
    try:
        with (
            tempfile.TemporaryDirectory(prefix="m2-self-accept-") as root,
            build(Path(root), state["base"]) as client,
        ):
            for headers in ({}, HEADERS):
                response = client.post(DELEGATE.format(order="ORDER-1"), headers=headers, json={})
                check("委派入口已退役", response.status_code == 404, str(response.status_code))
            check("未调用 CPMS", state["calls"] == 0)
            url = "/v1/orders/ORDER-1/charging-status"
            check("直读需登录", client.get(url).status_code == 401)
            response = client.get(url, headers=HEADERS)
            check(
                "本人订单直读", response.status_code == 200 and state["calls"] == 1, str(response.status_code)
            )
            check("不得缓存订单状态", response.headers.get("cache-control") == "no-store")
    finally:
        server.shutdown()
        server.server_close()

    status = "PASS" if all(c["ok"] for c in checks) else "FAIL"
    report = {
        "kind": "m2_self_acceptance",
        # 公开报告里不写开发机绝对路径：只留目录名。
        "repo": REPO.name,
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "status": status,
        "checks": checks,
    }
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f"{status}: {len(checks)} 项")
    for c in checks:
        if not c["ok"]:
            print(f"  - {c['name']}: {c['detail']}", file=sys.stderr)
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
