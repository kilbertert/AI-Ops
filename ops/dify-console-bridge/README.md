# Dify 控制台里的「发布到 AI-Ops」按钮（#577 的最后一跳）

> **标准 ACR 发布与 36 总览**：本服务现已收敛至 `aiops-dify-edge` OCI 镜像（与登录代理共享构建镜像、双容器隔离运行，见 [`deploy/dify-36/ARCHITECTURE.md`](../../deploy/dify-36/ARCHITECTURE.md)、ADR-0367 与 ADR-0369）；旧 `build-bundle.sh` / `deploy.sh` tar 打包脚本与宿主 systemd 单元已彻底退役删除。

受限Dify服务API入口、正式用途及合并制品安装与恢复见[操作手册](../../docs/agents/shared-dify-https-fallback.md)。
它不提供控制台或内部管理服务；是否已部署以交付回执为准。

**这是什么**：为控制台与独立工作台提供同源 `/__aiops/*` HTTP 管理桥服务（`manage`/`knowledge-open`/`knowledge-sync`）及 `/aiops/*` 独立管理台静态托管（`services/aiops-console/`，ADR-0368 / ADR-0377）。旧 `/__aiops/{publish,retract,restore,versions,trial,trial/result}` 路由与网关旧 `/v1/dify/{publish,retract,restore,versions}`、`/v1/operator/publish` 已按 **ADR-0375** 退役；旧 `/__aiops/operator-preview*` 假 SSE 桥与 `/v1/dify/trial*` 已按 **ADR-0377** 退役，受控管理、原生管家发版与 JSON 轮询预览统一收敛至 `/__aiops/manage` → `/v1/dify/management/*`，且 `/__aiops/manage` 在标准 `login-proxy` 模式下不再依赖 Dify API 容器鉴权。编排页内嵌扩展组件位于 [`deploy/dify-36/web-patches/`](../../deploy/dify-36/web-patches/README.md)，不再使用 Nginx `sub_filter` 运行时 JS 注入（ADR-0366）。

决定的论证在 **ADR-0021**、**ADR-0338**、**ADR-0366 ~ 0369**、**ADR-0375** 与 **ADR-0377**；后端桥独立位于 `services/dify-console-bridge/dify_console_bridge/`。
本目录主要保留**边缘 Nginx 配置与服务 API 回退资产**。

管家编排、工具配置、直连发版、原生预览与运行日志已按 **ADR-0377** 整体迁入 `/aiops/*` 独立工作台（`/aiops/studio`），通过 `/__aiops/manage` 完成全闭环。

## 现行部署与回滚（ACR OCI）

代码合入 `main` 后，[`.github/workflows/release-dify-edge-image.yml`](../../.github/workflows/release-dify-edge-image.yml) 会自动构建并推送不可变 `@sha256` 镜像 `aiops-dify-edge` 至公司阿里云 ACR；在开发机执行一条命令即可完成 `36` 上的隔离容器切换与健康探活：

```bash
bash deploy/dify-36/edge/deploy-edge-image.sh --image <AIOPS_DIFY_EDGE_IMAGE_REPO>@sha256:<64hex> --service all
bash deploy/dify-36/edge/deploy-edge-image.sh --rollback --service all
```

## 组件与安装位置

| 文件 | 装到 | 作用 |
|---|---|---|
| `dify-console-TLS.conf` | `/www/server/panel/vhost/nginx/` (36) | **TLS 域名入口**（#776）：`dify.ranlei.work` 的 80 跳转 + 443，反代到 10008 |
| `dify-console-10008.conf` | `/www/server/panel/vhost/nginx/` (36) | 10008 server 块：转发 Dify + 挂载桥与登录代理 snippet |
| `dify-console-publish.conf` | `/www/server/panel/vhost/nginx/snippets/` | 桥的同源 `/__aiops/*` 与 `/aiops` 转发（含 cookie、CSRF 与 `X-Request-Id`） |
| 容器 `aiops-dify-console-bridge` | 36 Docker (`aiops-dify-edge@sha256`) | 以 `aiopsbridge` 只读运行的发布桥容器（管理见 `deploy-edge-image.sh`） |

## 拓扑

```
浏览器 ──► https://dify.ranlei.work（dify-console-TLS.conf，443）
             └─► 127.0.0.1:10008（dify-console-10008.conf）
                   ├─ /            ──► 127.0.0.1:10018（Dify 自己的 nginx / web 含直编扩展组件）
                   └─ /__aiops/*   ──► 127.0.0.1:10118（桥）
```

**TLS 那一层反代到 10008，不是 10018。** 登录收口与发布桥的 `/__aiops/*` 转发都在 10008 那一层；指到 10018 会把它们整个绕过。10008 同时是本次变更的**回滚路径**。

**Dify 的发布端口必须收进回环**：`deploy/docker-compose.yaml` 里 `127.0.0.1:${DIFY_EXPOSE_PORT:-10018}:80`。

## 关键注意点

1. **CSRF 头必须转下去。** Dify 的 `/console/api/*` 除了 cookie 还要 `X-CSRF-Token`，少了它一律 401 `CSRF token is missing or invalid`。桥和 nginx snippet 两处都要带。
2. **⚠️ cookie 名随 scheme 变，读 cookie 必须两种前缀都试。** Dify 在 **https 且 `COOKIE_DOMAIN` 为空**时给控制台 cookie 加 `__Host-` 前缀（`api/libs/token.py`）。前端直编组件（如 `aiops-knowledge-open.tsx`）与桥侧 `console_session_from_headers` 均同时兼容 `__Host-csrf_token` 与 `csrf_token`。

## 桥读什么

`/etc/aiops-console-bridge/bridge.env`（**0600 root**）：

```
AIOPS_CONSOLE_BRIDGE_PUBLISH_API_KEY=…  # 服务端持有；**不进浏览器**（旧键 AIOPS_GATEWAY_DIFY_PUBLISH_API_KEY 仅过渡兜底，若需回滚旧版本桥，bridge.env 仍须保留旧键）
AIOPS_CONSOLE_BRIDGE_TRIAL_API_KEY=…    # 可选；旧键 AIOPS_GATEWAY_DIFY_TRIAL_API_KEY 仅过渡兜底
AIOPS_CONSOLE_BRIDGE_DIFY_URL=http://127.0.0.1:10018
AIOPS_CONSOLE_BRIDGE_GATEWAY_URL=https://api.mall.qushiyun.com
AIOPS_CONSOLE_BRIDGE_HOST=127.0.0.1
AIOPS_CONSOLE_BRIDGE_PORT=10118
AIOPS_CONSOLE_BRIDGE_CONSOLE_ORIGIN=<浏览器实际访问的控制台 origin>
AIOPS_CONSOLE_BRIDGE_WORKSPACE_ID=<**迁移期**的钉住工作区 ID>
# 配了这一行 ⇒ 桥按**发起人所在租户**解析 workspace（#884），上面那个常量不再参与判定。
# 留空 ⇒ 迁移期行为：仍按 `WORKSPACE_ID` 判，逐字不变。
AIOPS_CONSOLE_BRIDGE_GATEWAY_INTERNAL_TOKEN=
AIOPS_CONSOLE_BRIDGE_ALLOWED_ROLES=owner,admin
# 留空 ⇒ **过渡行为**（按 Dify 的 owner/admin 判）。填了 ⇒ 放行判据改为
# 「登录代理说这个会话对应的公司用户持有发布权限码」（#780）。
AIOPS_CONSOLE_BRIDGE_LOGIN_PROXY_URL=http://127.0.0.1:10119
```

**`AIOPS_CONSOLE_BRIDGE_LOGIN_PROXY_URL` 的三种含义要分清**（#780 / #782 / ADR-0028）：

它是**公司身份的来源开关** —— 一个键同时决定三件事（发布权、试运行的订单范围、
审计发起人），所以"半开"不可能发生：

| 状态 | 发布权 | 试运行的订单范围 |
|---|---|---|
| **留空** | Dify owner/admin（过渡行为） | 固定调试租户 |
| **配了，代理可达** | 公司 `aiops:agent:publish` 权限码 | **发起人的公司身份** |
| **配了，代理查不通** | **拒**（fail-closed） | **拒**（共享HTTP入口不能确认环境，不回落默认Gateway） |

共享HTTP入口依ADR0276统一拒绝代理不可达，避免无法确认环境时使用默认Gateway。
旧 `/__aiops/{publish,retract,restore,versions,trial,trial/result}` 及网关 `/v1/dify/{publish,retract,restore,versions}`、`/v1/operator/publish` 已于 ADR-0375 退役；旧 `/__aiops/operator-preview*` 假 SSE 桥与 `/v1/dify/trial*` 已于 ADR-0377 退役，所有受管发布、版本回滚、撤回、客户端预览与原生管家工作台/预览均通过 `/__aiops/manage` 转发至 `/v1/dify/management/*`。

## 失败的方向

**桥层异常 = 管理面板与预览不可用，Dify 控制台本身不受影响。** 所有发布、版本切回与撤回均走受控 `/__aiops/manage` → `/v1/dify/management/*` 或运维 CLI。

## 包路径迁移

桥构建制品包含独立服务包 `dify_console_bridge/` 与最小标准库原语子集 `aiops_diagnostics/`。包内 `deploy.sh` 将现役 `ExecStart` 的模块段
从 `aiops_diagnostics.dify_console_publish` 或 `aiops_diagnostics.dify.dify_console_publish` 统一改为 `dify_console_bridge`，
不覆盖 User/Group 和环境设置；代码与单元一起备份，失败一起恢复并 daemon-reload。
未升级的旧桥包与旧单元继续配套运行，Gateway CD不替它切换。

共享多环境模式的凭据形状、成套启用与恢复步骤见[登录代理手册](../../docs/agents/dify-login-proxy-36-runbook.md#共享入口选择环境adr0276)。仅配置 `AIOPS_CONSOLE_BRIDGE_ENVIRONMENT_CREDENTIALS_FILE` 并不能开通环境；它还依赖同版本活动登录响应与目标真实工作区。
