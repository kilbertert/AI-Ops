#!/usr/bin/env python3
"""渲染原生工具与 Dify 回调入口，或独立的原生回合试点入口。"""

from __future__ import annotations

import argparse
import ipaddress
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCATIONS = ROOT / "deploy/gateway-tool-ingress.conf.template"


def render_ingress(gateway: str, sources: list[str]) -> str:
    """生成既有TLS虚拟主机的server扩展；部署授权仍由运维单独核对。"""
    if not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", gateway):
        raise ValueError("接入上游必须为本机固定IPv4回环端口")
    if not 1 <= int(gateway.rsplit(":", 1)[1]) <= 65535:
        raise ValueError("上游端口无效")
    if not 1 <= len(sources) <= 8 or len(set(sources)) != len(sources):
        raise ValueError("需要1至8个不重复的来源IP")
    for source in sources:
        if str(ipaddress.IPv4Address(source)) != source:
            raise ValueError("来源必须为规范IPv4地址，不接受网段或转发头")
    allowed = "|".join(source.replace(".", "[.]") for source in sources)
    node = LOCATIONS.read_text().replace("${AIOPS_PRODUCTION_GATEWAY}", gateway)
    node = re.sub(
        r"limit_except (GET|POST) \{ deny all; \}",
        lambda m: f"if ($request_method != {m[1]}) {{ return 405; }}",
        node,
    )
    consumer = (
        (ROOT / "ops/nginx/dify-consumer-callback.conf")
        .read_text()
        .replace("http://172.18.0.1:8788", gateway)
        .replace(
            "proxy_set_header Authorization $http_authorization;",
            "proxy_set_header Authorization $http_authorization;\n"
            "    proxy_set_header Content-Type $http_content_type;",
        )
    )
    # 旧订单状态DSL仍用独立回调，复用同一POST代理合同，避免新入口遮蔽它。
    legacy = consumer[consumer.index("location = /v1/internal/consumer-data/agent {") :]
    consumer += legacy.replace("/v1/internal/consumer-data/agent", "/v1/internal/charging-status/dify-read")
    guard = (
        '    if ($https != "on") { return 403; }\n'
        f'    if ($realip_remote_addr !~ "^({allowed})$") {{ return 403; }}\n'
    )
    # 子location有自己的rewrite指令时不继承父层if，故每个允许路径独立校验。
    routes = re.sub(r"(^\s*location [^\n]+\{\n)", lambda m: m[1] + guard, node + consumer, flags=re.M)
    return (
        "# AI-Ops工具入口；只安装于已批准的TLS虚拟主机，不修改公司应用。\n"
        "location ^~ /v1/internal/ {\n"
        "    access_log off;\n    error_log /dev/null;\n"
        "    client_max_body_size 256k;\n    proxy_pass_request_headers off;\n"
        "    proxy_next_upstream off;\n    proxy_cache off;\n"
        "    proxy_buffering off;\n    proxy_connect_timeout 5s;\n"
        "    proxy_send_timeout 60s;\n    proxy_read_timeout 60s;\n"
        + routes
        + "\n    location ~ ^/v1/internal/ { return 404; }\n}\n"
    )


def render_native_turn_ingress(role: str, gateway: str, sources: list[str]) -> str:
    """仅生成获批 TLS server 内的一条试点路径，不加入常规环境入口。"""
    if role not in {"control-plane", "customer-edge"} or len(sources) != 1:
        raise ValueError("原生试点必须选一个角色和一个对端 IPv4")
    peer = ipaddress.IPv4Address(sources[0])
    if str(peer) != sources[0] or peer.is_multicast or peer.is_unspecified or peer.is_reserved:
        raise ValueError("无效对端 IPv4")
    # 中心可沿用已登记的本机私有网桥；边缘只能走本机回环。
    match = re.fullmatch(r"http://([0-9.]+):([1-9][0-9]{0,4})", gateway)
    if not match or int(match[2]) > 65535:
        raise ValueError("上游须为本机固定 IPv4 与端口")
    upstream = ipaddress.IPv4Address(match[1])
    bridge = role == "control-plane" and any(
        upstream in ipaddress.IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    )
    if not upstream.is_loopback and not bridge:
        raise ValueError("上游不是本机回环或中心私有网桥")
    if role == "control-plane":
        path, header, body, timeout = "/v1/internal/native-turns", "X-AIOps-Native-Assertion", "1k", "305s"
    else:
        path, header, body, timeout = "/v1/internal/native-turns/callback", "X-AIOps-Native-Peer", "1m", "15s"
    variable = "$http_" + header.lower().replace("-", "_")
    return f"""# 仅在此角色已批准的 HTTPS 虚拟主机内 include。
location = {path} {{
    if ($https != "on") {{ return 403; }}
    if ($realip_remote_addr != "{peer}") {{ return 403; }}
    if ($request_uri != "{path}") {{ return 400; }}
    if ($request_method != POST) {{ return 405; }}
    if ($http_authorization != "") {{ return 403; }}
    if ($http_proxy_authorization != "") {{ return 403; }}
    if ($http_x_aiops_source_key != "") {{ return 403; }}
    if ($http_cookie != "") {{ return 403; }}
    if ($http_third_session != "") {{ return 403; }}
    if ($http_x_third_session != "") {{ return 403; }}
    if ($http_x_aiops_console_session != "") {{ return 403; }}
    if ({variable} = "") {{ return 401; }}
    access_log off;
    error_log /dev/null;
    client_max_body_size {body};
    client_body_buffer_size {body};
    proxy_request_buffering on;
    proxy_pass_request_headers off;
    proxy_set_header Content-Type $http_content_type;
    proxy_set_header {header} {variable};
    proxy_pass {gateway};
    proxy_next_upstream off;
    proxy_cache off;
    proxy_buffering off;
    proxy_connect_timeout 5s;
    proxy_read_timeout {timeout};
    add_header Cache-Control no-store always;
}}
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway", required=True, help="生产网关回调地址")
    parser.add_argument("--ingress", action="store_true", help="生成既有HTTPS虚拟主机的扩展片段")
    parser.add_argument("--allow-source", action="append", default=[], help="获准的实际连接来源IPv4")
    parser.add_argument("--out", type=Path, help="写到哪里；省略则打印到 stdout")
    parser.add_argument(
        "--native-turn-ingress",
        choices=("control-plane", "customer-edge"),
        help="仅生成此角色的原生回合试点 HTTPS 入口，不安装或重载",
    )
    args = parser.parse_args()
    if args.native_turn_ingress:
        if args.ingress:
            parser.error("原生试点入口不能与其他模式混用")
        text = render_native_turn_ingress(args.native_turn_ingress, args.gateway, args.allow_source)
    elif args.ingress:
        text = render_ingress(args.gateway, args.allow_source)
    else:
        parser.error("请选择工具入口或原生回合试点入口")
    if args.out:
        args.out.write_text(text, encoding="utf-8")
        print(f"已写入 {args.out}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
