#!/usr/bin/env python3
"""用明确提供的会话驱动隔离栈 M3；不选择客户会话，不替换 Gateway 解析器。

preflight 只检查私有输入文件，零 HTTP；run 核对本人订单直读与委派入口退役。
输入文件不是登录来源证明：本人授权、正常登录和目标使用正式 gateway_server 入口
须按 docs/agents/m3-user-entry-acceptance.md 核对，工具不能据此声称 App 已验收。
服务令牌只读栈配置；会话、订单只读显式文件。复用 live_replay 的独占标记、
回环限制、拒绝重定向、私有证据写入。默认不访问任何模型或业务接口。
"""

from __future__ import annotations

import argparse
import http.client
import io
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_replay  # noqa: E402 - 复用同目录的验收原语

Refused = live_replay.Refused
Incomplete = live_replay.Incomplete
SERVICE_TOKEN_KEY = "AIOPS_GATEWAY_THIRD_SESSION_SERVICE_TOKEN"
DEFAULT_STACK_CONFIG = Path(os.environ.get("M2LIVE_CONFIG", "/etc/aiops-m2-live"))
ROUTE = "/v1/orders/{order_no}/charging-status"


def read_session(path: Path) -> str:
    lines = live_replay._private_file(path, what="一行已授权 thirdSession").splitlines()
    if len(lines) != 1 or not lines[0] or len(lines[0]) > 256:
        raise Refused("会话文件须恰好一行非空值，长度不超过 256")
    session = lines[0]
    # HTTP 头必须可编码且不能携带控制字符；不把错误输入原文回显。
    if not session.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in session):
        raise Refused("会话文件含空白或不支持的 HTTP 头字符")
    return session


def read_service_token(config: Path) -> str:
    values = []
    # gateway.env 是进程环境，非空时优先于 runtime.env；与 Gateway 取值顺序相同。
    for name in ("gateway/gateway.env", "gateway/runtime.env"):
        path = config / name
        if not os.path.lexists(path):
            continue
        text = live_replay._private_file(path, what="隔离栈私有配置")
        parsed = dotenv_values(stream=io.StringIO(text), interpolate=False)
        value = (parsed.get(SERVICE_TOKEN_KEY) or "").strip()
        if value:
            values.append(value)
    if not values:
        raise Refused("隔离栈私有配置缺少服务令牌")
    token = values[0]
    if "${" in token or not token.isascii() or any(ord(c) <= 32 or ord(c) == 127 for c in token):
        raise Refused("服务令牌须为已解析的 HTTP 头值")
    return token


def preflight(*, session_file: Path, order_file: Path, stack_config: Path, base_url: str) -> dict[str, Any]:
    return {
        "base_url": live_replay.validate_base_url(base_url),
        "order_no": live_replay.read_order_no(order_file),
        "session": read_session(session_file),
        "service_token": read_service_token(stack_config),
    }


def _request(url, *, method, headers, timeout):
    request = urllib.request.Request(
        url, method=method, headers=headers, data=b"{}" if method == "POST" else None
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), live_replay._NoRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, live_replay._load(response.read()), response.headers.get("Cache-Control")
    except urllib.error.HTTPError as error:
        return error.code, None, None
    except (OSError, http.client.HTTPException):
        return None, None, None


def _write(out: Path, name: str, payload: dict[str, Any], *, secrets: tuple[str, ...]) -> Path:
    body = json.dumps(payload, ensure_ascii=False)
    for secret in secrets:
        body = live_replay.redact(body, extra=json.dumps(secret, ensure_ascii=False)[1:-1])
    return live_replay._write_evidence(out, name, json.loads(body), token="")


def cmd_preflight(args: argparse.Namespace) -> int:
    checked = preflight(
        session_file=Path(args.session_file),
        order_file=Path(args.order_file),
        stack_config=Path(args.stack_config),
        base_url=args.base_url,
    )
    payload = {
        "checked_at": live_replay._now(),
        "sent_requests": 0,
        "login_provenance_verified": False,
        "preflight": {
            "method": "GET",
            "path": ROUTE,
            "headers": ["Authorization", "X-Third-Session", "X-Business-Entry: consumer"],
        },
    }
    _write(Path(args.out), "preflight.json", payload, secrets=(checked["session"], checked["service_token"]))
    print(json.dumps({"input_files_valid": True, "sent_requests": 0, "login_provenance_verified": False}))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    checked = preflight(
        session_file=Path(args.session_file),
        order_file=Path(args.order_file),
        stack_config=Path(args.stack_config),
        base_url=args.base_url,
    )
    out = Path(args.out)
    secrets = (checked["session"], checked["service_token"], checked["order_no"])
    live_replay._claim_send_slot(out)
    url = checked["base_url"] + ROUTE.format(order_no=urllib.parse.quote(checked["order_no"], safe=""))
    status, body, cache = _request(
        url,
        method="GET",
        timeout=args.timeout,
        headers={
            "Authorization": "Bearer " + checked["service_token"],
            "X-Third-Session": checked["session"],
            "X-Business-Entry": "consumer",
        },
    )
    snapshot_ok = bool(
        status == 200
        and isinstance(body, dict)
        and body.get("order_no") == checked["order_no"]
        and body.get("source") == "cpms.chargingInfo"
        and isinstance(body.get("status_code"), str)
        and body["status_code"]
        and cache == "no-store"
    )
    retired = None
    trusted_entry = False
    if snapshot_ok:
        # 未升级的 Gateway 也不能因这次探测而派发订单。
        retired, _, _ = _request(url + "/delegated", method="POST", headers={}, timeout=args.timeout)
        log, rc = live_replay.docker_logs(args.gateway_container)
        trusted_entry = rc == 0 and '"substituted"' not in log
    confirmed = snapshot_ok and retired == 404 and trusted_entry
    receipt = {
        "received_at": live_replay._now(),
        "http_status": status,
        "snapshot_matches": snapshot_ok,
        "delegated_http_status": retired,
        "gateway_identity_check": trusted_entry,
        "confirmed": confirmed,
        "login_provenance_verified": False,
    }
    _write(out, "sent.json", receipt, secrets=secrets)
    print(json.dumps(receipt))
    return 0 if confirmed else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, function in (("preflight", cmd_preflight), ("run", cmd_run)):
        command = sub.add_parser(name)
        command.add_argument("--session-file", required=True)
        command.add_argument("--order-file", required=True)
        command.add_argument("--stack-config", default=str(DEFAULT_STACK_CONFIG))
        command.add_argument("--base-url", default="http://127.0.0.1:8794")
        command.add_argument("--out", required=True)
        if name == "run":
            command.add_argument("--gateway-container", default="m2live03-gateway")
            command.add_argument("--timeout", type=float, default=90.0)
        command.set_defaults(func=function)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except Refused as exc:
        print(f"拒绝：{exc}", file=sys.stderr)
        return 3
    except (Incomplete, OSError) as exc:
        print(f"前置或观测不完整：{type(exc).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
