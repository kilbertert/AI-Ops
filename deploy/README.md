# 部署索引

本目录是各部署件的成组资产。「部署到哪」的主机名册在仓库根 `.dev-host.toml`（主机细节只记逻辑名，不含凭据）。

**发版与镜像流水线分工**：`.github/workflows/cd.yml`（按 `main` 上人工选定的完整 `target_sha` 手动触发）串行包含三段作业：`deploy-41`（`deploy-41.sh` rsync `src/` 到 41 控制面）、`release-notes`（生成同标签 GitHub Release 说明）与 `release-gateway-image`（构建并推送不可变 `@sha256` 客户机 Gateway 镜像至公司阿里云 ACR，另保留人工补发入口 `.github/workflows/release-gateway-image.yml`）。面向 36 宿主的两条容器镜像流水线按 `main` 路径自动触发（亦可手动触发）：`.github/workflows/release-dify-edge-image.yml` 产出 `aiops-dify-edge@sha256`（独立管理台与双侧边车），`.github/workflows/release-dify-web-image.yml` 产出 `aiops-dify-web@sha256`（Dify Web 补丁前端）；这两条工作流只推送不可变镜像，宿主机切换仍由受控 `deploy-edge-image.sh` / `deploy-web-image.sh` 执行。其余一切——nginx 片段、H5 静态件、Dify 后端补丁、插件——各走各的手工或独立程序，并在[手工部署台账](manual-deploys.md)登记。**「CI 绿了」或「镜像已推 ACR」不等于「线上已部署」**，确认生产状态以台账、交付索引与各件 README 为准。

## 命名约定

- 名称里的数字是**主机逻辑名**：`41`=生产网关宿主，`36`=共享 Dify 宿主，`95`/`124`=其他业务环境；映射以 `.dev-host.toml` 为准。
- `mN-*` 形如 `m2-live-03` 的是**里程碑试验代号**，不是主机；`tools/experiments/` 下的 `m2_close` 等同理。
- 不带数字的通用名（`kb-service/`）是生产件。

## 部署面总表

| 资产 | 目标 | 机制 | 性质 | 说明 |
|---|---|---|---|---|
| `deploy-41.sh` | 41 `/opt/aiops-41/src`（配套客户机镜像推至阿里云 ACR） | `dev-host` CLI rsync `src/`；`.github/workflows/cd.yml` 串行编排 `deploy-41` → `release-notes` → `release-gateway-image`（人工补发镜像见 `.github/workflows/release-gateway-image.yml`） | 生产 | 唯一 `41` 控制面 CD 入口；`dev-host` 命令不在本仓，测试用 `tests/fixtures/dev-host-stub/` 顶替 |
| `manual-deploys.md` + `record-manual-deploy.sh` | 41 | 手工动作 + 台账登记 | 生产 | CD 之外到达生产的一切变更必须留痕 |
| `check-41-editable.sh` | 41 | 部署前置检查 | 生产 | 防 `uv sync` 静默替换 editable 安装 |
| `routing-window.sh`、`classify-remote-result.sh`、`test-rollback-classifier.sh` | 41 | 观察/回滚分类辅助 | 生产 | 见各文件头注释（`routing-window.sh` 待 `tests/test_cd_deploy_scripts.py` 并发分支释放后退役；已完成的 2026-10-10 `d4-cutover.py` 已随 ADR-0342 退役，历史脚本见 Git `a4cf295e:deploy/d4-cutover.py`） |
| `operator-h5.py`、`company-gitlab-api.sh` | 41 / 公司 GitLab | 专项部署辅助 | 生产 | 见各文件头注释 |
| `device-offline-index.sql` | 业务库 | 既有索引维护脚本 | 需单独批准 | 设备离线工具所需索引；Gateway 发布不执行此脚本 |
| `gateway-tool-ingress.conf.template` | 客户边缘 Gateway | 精确 Nginx location | 生产 | 签名只读工具入口；与 Dify 回调合成工具片段，独立于原生回合试点入口 |
| `m2-live-03/` | 41（隔离网络与数据目录） | 固定镜像容器栈 | 试验 | 受控试运行栈，**运行栈不是生产的一部分**；其中的 `build-image.sh` 仍用于 Gateway 镜像构建 |
| `dify-36/` | 36 `/opt/dify` | docker-compose + 阿里云 ACR `aiops-dify-web@sha256`（`web-patches/` 经 `.github/workflows/release-dify-web-image.yml` 构建）+ 上游 Dify 1.17.1 后端补丁 | 生产 | 共享 Dify 宿主；唯一总览与升级入口见 [dify-36/ARCHITECTURE.md](dify-36/ARCHITECTURE.md)（ADR-0365 / ADR-0366）；补丁随上游主版本升级需逐个重打 |
| `dify-chat/` | 36 Dify | DSL 应用定义 | 生产 | 权威状态在 Dify 控制台，仓内 DSL 是声明态，经 `aiops-admin pull-dify`/`reconcile` 对账 |
| `kb-service/` | 36 `/opt/ragflow-kb` | sha 锁定补丁 + 运维脚本 | 生产 | 目标服务源码不在本仓 |
| `services/dify-console-bridge/`、`services/dify-login-proxy/`、`services/aiops-console/`（边缘 Nginx 片段在 `ops/dify-console-bridge/`、`ops/dify-login-proxy/`） | 36 | 阿里云 ACR 不可变镜像 `aiops-dify-edge@sha256` 双 UID 隔离容器（`aiopsbridge` / `aiopslogin`）+ 宿主 Nginx；构建推送在 `.github/workflows/release-dify-edge-image.yml`，切换回滚在 `deploy/dify-36/edge/deploy-edge-image.sh` | 生产 | 唯一架构与运维入口见 [dify-36/ARCHITECTURE.md](dify-36/ARCHITECTURE.md)（ADR-0338 / ADR-0367 / ADR-0368 / ADR-0369）；旧 `ops/` tarball + systemd 打包资产已退役，改服务行为改 `services/` 对应独立包 |
| `ops/dify-inner-api` | 转发器在 36，SSH 隧道单元在 41 | `build-bundle.sh` 打包同目录 `aiops-inner-api-forward.py` + `aiops-inner-api-tunnel.service` | 生产 | stdlib 转发 `127.0.0.1:15001→docker api:5001`；src 侧同名模块是它的**客户端**，不是同一件东西 |
| `ops/environments/` | 95、124、gateway 等 | 客户机 Gateway 阿里云 ACR OCI `@sha256` 容器冷装与 Day-2 升级回滚（ADR-0363 / ADR-0379）+ 环境清单 | 生产 | 见 [ops/README.md](../ops/README.md) 与 [ops/environments/gateway/README.md](../ops/environments/gateway/README.md) |
| `integrations/cpms-java/` | — | 无部署 | 搁置 | 唯一消费方 `/diag/*` 已退役（见其 README）；契约测试保留防漂移 |
| `plugins/consumer_knowledge` | 36 Dify 插件守护 | `dify-plugin` CLI 打包 | 生产 | 与 `src/.../consumer/consumer_knowledge.py` 是一组的两半 |

新增部署面先在本表登记归属；跨主机的暴露面或入口变化属于单独评审事项。
