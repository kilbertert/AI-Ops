#!/usr/bin/env python3
"""把 `gateway-callback.conf.template` 渲染成可在宿主上直接用的配置。

模板里的**具名部署占位符**（`AIOPS_NODE_BRIDGE` / `AIOPS_NODE_STATE` /
`AIOPS_NODE_CONFIG` / `AIOPS_PRODUCTION_GATEWAY`）仍由部署方给值；本脚本只负责
两个**从声明推导**的占位符：

| 占位符 | 内容 |
|---|---|
| `AIOPS_NODE_TOOL_NAMES` | `operator_tools.json` 里全部工具名，`\\|` 连接 |
| `AIOPS_NODE_TOOL_PATHS` | 同上，路径模板去掉请求参数、按 `\\|` 连接 |

**为什么必须推导**：这两处白名单曾经手写，2026-11-02 站点工具就是这样漏掉的 ——
声明里加了 `cpms_site_search`，模板没跟，节点调用被 `location / { return 404; }`
吃掉，运行期只看到 `cpms_unavailable`（不是 403：请求根本没到网关）。

    python tools/content/render_node_callback.py \\
        --bridge 172.30.41.1 --state /var/lib/aiops-node-runtime \\
        --config /etc/aiops-node-runtime \\
        --gateway http://172.18.0.1:8788 --out /tmp/gateway-callback.conf

用途是**校验与生成**：宿主上的 `/etc/aiops-node-runtime/gateway-callback.conf`
由它渲染，改声明后重跑一次即可，不要手改那份配置。

**不能无参数 envsubst**：模板里有 nginx 自身的 `$http_authorization` 等变量，
无参数替换会一起抹掉（README 早有这条警告）。本脚本只替换 `${AIOPS_*}`。
"""

from __future__ import annotations

import argparse
import ipaddress
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "deploy/node-runtime/gateway-callback.conf.template"
LOCATIONS = TEMPLATE.with_name("gateway-callback-locations.conf.template")
PLACEHOLDER = re.compile(r"\$\{(AIOPS_[A-Z0-9_]+)\}")


def tool_names() -> str:
    from aiops_diagnostics.operator import operator_tools

    return "|".join(tool.name for tool in operator_tools.tools())


def tool_paths() -> str:
    """取数路径的**完整模板**，每条都逐字正则转义。

    `/chOrderInfo/getOrderInfoDetail/{order_no}` → `chOrderInfo/getOrderInfoDetail/[A-Za-z0-9_-]{1,80}`
    `/chSite/page`                              → `chSite/page`

    **不统一加可选尾段**：那样会放行 `chSite/page/ORDER-1`（站点分页没有尾段）和
    `chOrderInfo/getOrderInfoDetail`（订单路径必须有单号），而这两条都不是声明里写过的
    形状。白名单在这里是「每条 path_template 各自成立」，不是「像某个前缀就行」。
    """
    from aiops_diagnostics.operator import operator_tools

    paths = []
    for tool in operator_tools.tools():
        path = re.escape(tool.path_template.lstrip("/"))
        paths.append(re.sub(r"\\\{[a-z_]{1,32}\\\}", "[A-Za-z0-9_-]{1,80}", path))
    return "|".join(paths)


def render(bridge: str, state: str, config: str, gateway: str, lua_directives: str = "") -> str:
    values = {
        "AIOPS_NODE_BRIDGE": bridge,
        "AIOPS_NODE_STATE": state,
        "AIOPS_NODE_CONFIG": config,
        "AIOPS_PRODUCTION_GATEWAY": gateway,
        "AIOPS_NODE_TOOL_NAMES": tool_names(),
        "AIOPS_NODE_TOOL_PATHS": tool_paths(),
        # 空串是**正确值**：普通 nginx 不支持 Lua 指令，模板里那两项留空即可
        # （整行变成一个空行）。带 lua 模块的宿主把自己的两行参数传进来。
        "AIOPS_NODE_LUA_DIRECTIVES": lua_directives,
    }
    text = TEMPLATE.read_text(encoding="utf-8").replace(
        "${AIOPS_NODE_LOCATIONS}", LOCATIONS.read_text(encoding="utf-8")
    )
    missing = {m.group(1) for m in PLACEHOLDER.finditer(text)} - set(values)
    if missing:
        raise SystemExit(f"模板里有未提供的占位符：{sorted(missing)}")
    return PLACEHOLDER.sub(lambda m: values[m.group(1)], text)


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
    values = {
        "AIOPS_PRODUCTION_GATEWAY": gateway,
        "AIOPS_NODE_TOOL_NAMES": tool_names(),
        "AIOPS_NODE_TOOL_PATHS": tool_paths(),
    }
    node = PLACEHOLDER.sub(lambda m: values[m.group(1)], LOCATIONS.read_text())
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


def render_egress(gateway: str) -> str:
    """共享节点的固定环境出口；只能代理声明工具，不提供CONNECT或任意URL。"""
    origin = urlsplit(gateway)
    host = origin.hostname or ""
    if (
        origin.scheme != "https"
        or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?", host)
        or not 1 <= (origin.port or 443) <= 65535
        or gateway != f"https://{host}" + (f":{origin.port}" if origin.port else "")
    ):
        raise ValueError("环境出口须为固定HTTPS源，不含凭据、路径或query")
    values = {
        "AIOPS_PRODUCTION_GATEWAY": gateway,
        "AIOPS_NODE_TOOL_NAMES": tool_names(),
        "AIOPS_NODE_TOOL_PATHS": tool_paths(),
    }
    routes = PLACEHOLDER.sub(lambda m: values[m[1]], LOCATIONS.read_text())
    routes = re.sub(
        r"limit_except (GET|POST) \{ deny all; \}",
        lambda m: f"if ($request_method != {m[1]}) {{ return 405; }}",
        routes,
    ).replace(
        f"proxy_pass {gateway};",
        f"proxy_pass {gateway};\n        proxy_set_header Host {origin.netloc};\n"
        "        proxy_set_header X-AI-Ops-Node-Build $http_x_ai_ops_node_build;",
    )
    return f"""pid /tmp/nginx.pid;
error_log /dev/null;
events {{ worker_connections 128; }}
http {{
    access_log off;
    client_body_temp_path /tmp/client;
    proxy_temp_path /tmp/proxy;
    fastcgi_temp_path /tmp/fastcgi;
    uwsgi_temp_path /tmp/uwsgi;
    scgi_temp_path /tmp/scgi;
    server {{
        listen 9443 ssl;
        ssl_certificate /etc/aiops-tls/server.crt;
        ssl_certificate_key /etc/aiops-tls/server.key;
        ssl_protocols TLSv1.2 TLSv1.3;
        # location匹配的是解码/规范化URI；声明路径必须与原始路径相同。
        set $aiops_callback_path $request_uri;
        if ($request_uri ~ "^([^?]*)") {{ set $aiops_callback_path $1; }}
        if ($aiops_callback_path != $uri) {{ return 400; }}
        client_max_body_size 256k;
        proxy_pass_request_headers off;
        proxy_http_version 1.1;
        proxy_ssl_server_name on;
        proxy_ssl_name {host};
        proxy_ssl_trusted_certificate /etc/ssl/certs/ca-certificates.crt;
        proxy_ssl_verify on;
        proxy_ssl_verify_depth 3;
        proxy_connect_timeout 5s;
        proxy_send_timeout 45s;
        proxy_next_upstream off;
        proxy_cache off;
        proxy_buffering off;
{routes}
        location / {{ return 404; }}
    }}
}}
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bridge", help="节点内部网桥地址，例如 172.30.41.1")
    parser.add_argument("--state", help="状态目录，例如 /var/lib/aiops-node-runtime")
    parser.add_argument("--config", help="配置目录，例如 /etc/aiops-node-runtime")
    parser.add_argument("--gateway", required=True, help="生产网关回调地址")
    parser.add_argument("--ingress", action="store_true", help="生成既有HTTPS虚拟主机的扩展片段")
    parser.add_argument("--environment-egress", action="store_true", help="生成共享节点固定环境回调出口")
    parser.add_argument("--allow-source", action="append", default=[], help="获准的实际连接来源IPv4")
    parser.add_argument(
        "--lua-directives",
        default="",
        help="带 lua 模块的 nginx 构建才传（例如 41 的两行 lua_package_*）；普通 nginx 留空",
    )
    parser.add_argument("--out", type=Path, help="写到哪里；省略则打印到 stdout")
    parser.add_argument(
        "--native-turn-ingress",
        choices=("control-plane", "customer-edge"),
        help="仅生成此角色的原生回合试点 HTTPS 入口，不安装或重载",
    )
    args = parser.parse_args()
    if args.native_turn_ingress:
        if any(
            (args.ingress, args.environment_egress, args.bridge, args.state, args.config, args.lua_directives)
        ):
            parser.error("原生试点入口不能与其他模式混用")
        text = render_native_turn_ingress(args.native_turn_ingress, args.gateway, args.allow_source)
    elif args.environment_egress:
        if any((args.ingress, args.bridge, args.state, args.config, args.lua_directives, args.allow_source)):
            parser.error("环境出口只接受gateway/out")
        text = render_egress(args.gateway)
    elif args.ingress:
        if any((args.bridge, args.state, args.config, args.lua_directives)):
            parser.error("扩展片段不接受独立server配置")
        text = render_ingress(args.gateway, args.allow_source)
    else:
        if not all((args.bridge, args.state, args.config)) or args.allow_source:
            parser.error("独立server需要bridge/state/config且不接受allow-source")
        text = render(args.bridge, args.state, args.config, args.gateway, args.lua_directives)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
        print(f"已写入 {args.out}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
