# Dify @ 36 宿主总览与交接索引（唯一架构入口）

> **给新接手工程师的一页纸地图**：理解 `yidong-36`（`https://dify.ranlei.work`）上 AI-Ops 独立控制台边缘双侧边车与可选历史 Dify 容器组怎么协同、凭据放在哪、升级走哪条命令，看本文件即可；各历史 `README.md` 仅作细节参考。
>
> **定位演进（ADR-0377 / ADR-0378）**：`/aiops/*`（环境管理 + 双端完整原生「智能体工作台」）与 `/__aiops/manage` 已彻底解耦 Dify API 故障域，全栈支持 **100% 零 Dify 依赖冷启与运行**；本机 Dify 上游容器组（`deploy-web-1` / `deploy-api-1` 等）已退居**可选历史 C 端兼容子组件**（仅用于存量 `engine="dify"` 路由兼容与秒级回滚，满足 ADR-0378 四条可观测判据后另立变更单整体退役）。

## 1. 一张图看清运行拓扑

```
浏览器 (https://dify.ranlei.work)
  │
  ▼
宿主 Nginx (TLS 443 -> 127.0.0.1:10008, 配置见 ops/dify-console-bridge/dify-console-10008.conf)
  ├─ /signin                         ──► 静态自包含登录页 /srv/aiops-console-assets/dify-login-page.html
  ├─ /__aiops/login*                 ──► 127.0.0.1:10119 容器 aiops-dify-login-proxy   [uid=aiopslogin]
  ├─ /__aiops/manage|knowledge-*     ──► 127.0.0.1:10118 容器 aiops-dify-console-bridge [uid=aiopsbridge]
  ├─ /aiops/* (环境与双端工作台 SPA) ──► 127.0.0.1:10118 容器 aiops-dify-console-bridge [console-dist SPA]
  └─ /console/* /api/* /apps /...    ──► 127.0.0.1:10018 Dify 上游容器组（可选历史 C 端兼容子组件；与 /aiops/* 故障域隔离）
                                           ├─ deploy-web-1  (ACR 镜像 aiops-dify-web@sha256)
                                           ├─ deploy-api-1  (5001 ◄── 127.0.0.1:15001 aiops-inner-api-forward.service)
                                           └─ worker / db_postgres / redis / plugin_daemon / ssrf_proxy / weaviate
```

## 2. 四类组件与职责/隔离边界（不混用、不共用密钥）

| 组件 | 交付物（阿里云 ACR / 宿主机） | 运行形态与 OS 身份 | 核心职责 | 只读/读写目录与密钥 |
|---|---|---|---|---|
| **Dify Web 前端（可选兼容）** | `qushi-registry.../release/aiops-dify-web@sha256:...` | Docker (`deploy-web-1`) | 仅保留历史 C 端兼容画布受管发布条与 RAGFlow 入口卡（管家专属日志/单模型劫持已按 ADR-0377 迁出，C 端日常编辑已按 ADR-0378 迁入 `/aiops/studio`） | 无宿主机私有盘密钥 |
| **控制台发布/管理桥（含独立工作台）** | `qushi-registry.../release/aiops-dify-edge@sha256:...` | Docker (`aiops-dify-console-bridge`, `aiopsbridge`, `--network host --read-only`) | 同源 `/__aiops/manage`（经 `login-proxy` 核验会话，与 Dify API 容器故障域隔离，见 ADR-0377）、知识库跳转/同步及 `/aiops/*` 双端完整原生管理工作台（管家 + 客服表单编辑/预览/发版/回滚/运行日志，ADR-0377 / ADR-0378） | Env: `/etc/aiops-console-bridge/bridge.env`；只读挂载 `/var/lib/aiops-console-bridge` |
| **公司账号登录代理** | **同上 `aiops-dify-edge@sha256:...`** | Docker (`aiops-dify-login-proxy`, `aiopslogin`, `--network host --read-only`) | 公司账号密码验证码换取 Dify 会话、`mappings.db`、`/__aiops/publish-check` | Env: `/etc/aiops-login-proxy/login-proxy.env`（独享 `DIFY_SECRET_KEY` / `COMPANY_AES_KEY`）；读写挂载 `/var/lib/aiops-login-proxy` |
| **Inner API 转发器** | `/usr/local/bin/aiops-inner-api-forward` | systemd (`aiops-inner-api-forward.service`) | 通过宿主机 `docker inspect` 动态追踪 `deploy-api-1:5001` 并监听 `127.0.0.1:15001` | 需读取 `/var/run/docker.sock`，保留宿主机 systemd |

> **关键安全不变量（ADR-0023 / ADR-0367）**：`console-bridge` 与 `login-proxy` **共享同一份只读 OCI 构建镜像**，但在运行时必须是**两个独立容器、两个不同 Linux UID/GID（`aiopsbridge` vs `aiopslogin`）、两套独立 env 与数据卷**；`aiopsbridge` 永远拿不到 `DIFY_SECRET_KEY` 与 `COMPANY_AES_KEY`。

## 3. 标准发布与回滚命令

- **升级 Dify Web 前端**（修改 `deploy/dify-36/web-patches/**` 后由 `.github/workflows/release-dify-web-image.yml` 自动推送 ACR）：
  ```bash
  bash deploy/dify-36/web-patches/deploy-web-image.sh --image <AIOPS_DIFY_WEB_IMAGE_REPO>@sha256:<64hex>
  bash deploy/dify-36/web-patches/deploy-web-image.sh --rollback
  ```
- **升级 Dify Edge 双侧边车**（修改 `services/aiops-console/**`、`services/dify-*` 或共享依赖后由 `.github/workflows/release-dify-edge-image.yml` 自动推送 ACR）：
  ```bash
  bash deploy/dify-36/edge/deploy-edge-image.sh --image <AIOPS_DIFY_EDGE_IMAGE_REPO>@sha256:<64hex> --service all
  bash deploy/dify-36/edge/deploy-edge-image.sh --rollback --service all
  ```
  升级失败触发自动回滚时，`AUTO_ROLLBACK_FAILED:<服务>` 表示该服务的恢复命令失败，需核对运行状态并人工恢复；脚本仍会尝试恢复其余侧边车，不会报告 `AUTO_ROLLED_BACK`。
- **本地验证 OCI 构建**（不推送 ACR）：
  ```bash
  bash deploy/dify-36/edge/build-edge-image.sh
  ```

## 4. 变更归属速查表（改什么去哪里找、编译谁）

| 想改的内容 | 代码位置 | 发布流与构建耗时 | 说明 |
|---|---|---|---|
| **独立管理台**（`/aiops/*`：环境与租户 + 双端原生智能体工作台：管家 SOP/工具/预览/日志 + 客服表单/知识授权/预览/发版） | `services/aiops-console/` | 自动构建 `aiops-dify-edge`（约 30s） | 脱离 Dify Next.js 与 Dify API 故障域独立打包（ADR-0368 / ADR-0369 / ADR-0377 / ADR-0378） |
| **边缘鉴权与同源桥**（`/__aiops/manage`、`/__aiops/knowledge-*`、`/__aiops/login*`） | `services/dify-console-bridge/`、`services/dify-login-proxy/` | 同上，仅重建 `aiops-dify-edge` | 旧 `build-bundle.sh` / systemd 已退役（ADR-0369）；旧 `/__aiops/operator-preview*` 已退役（ADR-0377） |
| **Dify 内嵌前端扩展（可选兼容）**（历史 C 端工作流发布条、RAGFlow 入口卡） | `deploy/dify-36/web-patches/1.17.1/` | 自动构建 `aiops-dify-web`（约 6m） | 14 个 `.patch` 强绑定上游 `1.17.1`；待全量 C 端切至 `native` 并满足 ADR-0378 退役判据后一并归档下线 |
| **Dify 后端补丁（可选兼容）**（idempotent import 等） | `deploy/dify-36/patches/1.17.1/` | 手工 `apply.sh` 只读挂载 `api`/`worker` | 仅历史兼容模式保留，随 Dify 上游容器受控退役（ADR-0378） |

## 5. Dify 上游容器组的受控退役路径（ADR-0378）

完成四阶段收敛（ADR-0375 ~ ADR-0378）后，生产与新客户环境可在 `node`（管家）+ `native`（客服）组合下 **100% 零 Dify 依赖运行**。本宿主机 Dify 上游容器组仅在同时满足以下四条可观测判据后另立变更单整体下线（不借代码重构盲拆）：

1. 全部受管环境活跃 `chat_route_bindings` 中 `engine="dify"` 行数归 **0**，且稳定度过业务灰度观察窗无回滚；
2. `tools/verification/audit_consumer_dify_topology.py` 复核无活跃自定义多分支工作流；
3. `yidong-36` Nginx 与 Dify Service API 连续 14–30 天只读日志确认 C 端业务调用与运营画布编辑流量均为 **0**；
4. 发布负责人与业务方书面确认放弃一键回切 `engine="dify"`（下线 Dify 上游容器后，`aiops-dify-edge` 仍可独立托管 `/aiops/*` 与 `login-proxy`）。

## 6. 跨跳排障速查（`X-Request-Id`）

Nginx 边缘片段（`dify-console-publish.conf` 与 `dify-login-proxy.conf`）会为每个 `/__aiops/*`、`/aiops/*` 与 `/console/api/logout` 请求生成并透传 `X-Request-Id`（响应只保留一枚由 Nginx 写入的 ID，避免与侧边车回显重复）。出现 403 / 502 时：
1. 在浏览器 DevTools → Network 复制响应头里的 `X-Request-Id`；
2. 在 `36` 按同一个 ID 直接对齐三跳日志：
   ```bash
   dev-host exec 36 --allow-service-exec -- "docker logs --since 15m aiops-dify-console-bridge 2>&1 | grep <X-Request-Id>"
   dev-host exec 36 --allow-service-exec -- "docker logs --since 15m aiops-dify-login-proxy 2>&1 | grep <X-Request-Id>"
   ```

## 7. 按需深挖的子文档

- 现行生效架构决策总表：[现行 ADR 索引（含 Dify 生效决策对照）](../../docs/adr-index.md)
- Dify 实例与上游容器基准：[deploy/dify-36/README.md](README.md)
- 前端源码补丁与 Web ACR 流水线：[deploy/dify-36/web-patches/README.md](web-patches/README.md)
- 发布桥路由合同与 Nginx 配置：[ops/dify-console-bridge/README.md](../../ops/dify-console-bridge/README.md)
- 公司登录代理状态机与环境变量说明：[ops/dify-login-proxy/README.md](../../ops/dify-login-proxy/README.md)
- Inner API 转发器设计依据：[ops/dify-inner-api/README.md](../../ops/dify-inner-api/README.md)
