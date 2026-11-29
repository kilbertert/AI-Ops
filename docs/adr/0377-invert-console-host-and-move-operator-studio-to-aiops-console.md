---
status: active
---

# 377. 反转控制台主客关系：会话鉴权解耦 Dify 容器并将管家工作台迁入独立控制台

日期：2026-11-29
状态：已采纳；演进 [ADR-0368](0368-decouple-aiops-admin-console-from-dify-web.md)（将 `/aiops/*` 从环境目录扩展为双端统一「智能体工作台」），并闭环完成 [ADR-0375](0375-retire-legacy-dify-publish-routes-and-converge-app-bindings.md) 预留的 `/v1/dify/trial*` 与 `/__aiops/operator-preview*` 阶段 P2 退役。

## 上下文

完成 P0 旧路由收敛（[ADR-0375](0375-retire-legacy-dify-publish-routes-and-converge-app-bindings.md)）与 P1 单向深模块门面（[ADR-0376](0376-deepen-dify-package-into-unidirectional-adapter-ports.md)）后，管家端（Operator / CPMS）的真实模型执行早已全部运行在独立 Java 执行节点（`ENGINE_NODE`），但运营编辑、预览、发版与运行日志仍深度寄生在 Dify 宿主内，引发四项结构性瓶颈：

1. **故障域倒置**：`/aiops/*` 虽已迁出 Dify Next.js（ADR-0368），但边缘桥 `dify-console-bridge` 的 `_verify_browser_session` 每次处理 `/__aiops/manage` 仍必须回源请求 Dify API 容器（`/console/api/workspaces/current/summary`）。一旦 Dify API 容器重启或 502，连完全不依赖 Dify 执行的管家管理与环境工作台也会整体不可用。
2. **管家端在 Dify 内强行伪装成单模型聊天应用**：通过 `deploy/dify-36/web-patches/1.17.1/04-self-service.patch`、`14-operator-run-logs.patch`、`08-operator-followup-tests.patch` 劫持 Dify 的配置页、发布钩子、单模型调试面板与日志页，并在边缘桥维护 `/__aiops/operator-preview` 假 SSE 转换层反调旧 `/v1/dify/trial*`，造成每次升级 Dify Web 镜像（约 6 分钟）都须维护脆弱的上游源码补丁。
3. **发布链无谓经过 Dify DSL 往返**：管家端实际落库到 `agent_versions` 与 `chat_route_bindings` 的只有系统提示词与工具白名单编译出的 `node_manifest`，却要绕道 Dify 保存草稿再 `export_dsl` 拉回，额外增加故障点且阻止新租户零 Dify 开通管家。
4. **双端入口割裂担忧**：若只把管家迁到 `/aiops/*` 而把客户端客服完全留在 Dify 侧，运营日常需要在两套风格割裂的界面间反复跳转。

## 决定

### 1. 反转主客关系：解除 `/__aiops/manage` 对 Dify API 容器的鉴权强依赖

- 改造 `services/dify-console-bridge/dify_console_bridge/self_service_bridge.py` 中 `_verify_browser_session`：在配置了 `login_proxy_url` 的标准部署下，改为直接调用同机 `login-proxy` 的 `/__aiops/publish/check` 核验浏览器同源会话与公司管理权（按 ADR-0373 放行租户自有工作区、受管环境 `system` 超管及持有公司编辑/发布权限码的账号），**不再请求 `dify_base_url + "/console/api/workspaces/current/summary"`**（仅未配置 `login_proxy_url` 的历史独立模式才回退查 Dify）。
- 故障域隔离回归锁：新增单测证明当 Dify API 容器返回 `502` 或连接异常时，`/__aiops/manage` 与 `/aiops/*` 独立工作台仍稳定返回 `200`，管家编辑、发版、回滚与预览不受影响。

### 2. 在 `services/aiops-console/` 建设双端统一「智能体工作台」并打通原生管家全闭环

- **兼容存量 UUID 与零 Dify 原生标识**：`app_id` 校验规则（`self_service_bridge.py`、`gateway/routers/dify_management.py`、`gateway/routers/operator_run_logs.py`、`onboarding/managed_apps.py`）同时兼容既有 UUID（`[a-f0-9-]{36}`）与原生受管 ID（`native-(?:operator|consumer)-[a-z0-9_-]{1,64}`），对现网 `41`/`jiejia` 存量 UUID `app_id` 及历史 `agent_versions` 保持零迁移无缝回读。
- **新增 6 条受控管理端点（Gateway `/v1/dify/management/*`）及对应桥动作（`/__aiops/manage` 精确白名单）**：
  1. `POST /v1/dify/management/studio/apps`（`studio-apps`）：按登录环境与租户权限返回双端（管家端 + 客户端客服）受管应用列表、正式版本、`route_revision`、渠道与远端受管标记。
  2. `POST /v1/dify/management/operator/studio`（`operator-studio`）：支持按既有 UUID `app_id` 回读存量已发布提示词、工具白名单与版本，或按 `(environment, tenant_id)` 零 Dify 初始化 `native-operator-<env>-<tenant>`；权威可用工具清单直接取自 `operator/operator_tools.json`。
  3. `POST /v1/dify/management/operator/publish`（`operator-studio-publish`）：校验提示词（非空且 `<= 16000` 字符）、工具白名单与 `revision` 乐观锁后，直接经 `node_publication` 编译冻结 `node_manifest` 写入 `agent_versions` 与 `chat_route_bindings`（远端客户环境沿用 ADR-0372 `remote_app_management` + 客户机 SQLite 原子提交），**零 Dify `export_dsl` 调用**；发布审计账本 `dify_account_id` 允许为空（按公司操作者身份记账）。
  4. `POST /v1/dify/management/operator/preview`（`operator-preview`）：直接复用 `start_operator_cpms` 以草稿提示词与工具白名单启动原生只读预览（零 Dify、零假 SSE）。
  5. `POST /v1/dify/management/operator/preview/result`（`operator-preview-result`）：核对本人主体、站点范围与 `app_id` 后 JSON 轮询返回诊断摘要、证据与拒绝原因。
  6. `POST /v1/dify/management/operator/preview/cancel`（`operator-preview-cancel`）：撤销本轮取数授权并落取消终态。
- **零 Dify 初始化兼容**：`onboarding/operator_prep.py` 与 `onboarding/wizard_provision.py` 支持零 Dify 依赖初始化新租户管家默认配置，同时兼容现役 Dify 路径直至按需切换。
- **前端双端统一工作台（`services/aiops-console/`）**：
  - `src/App.tsx` 顶栏新增「环境与租户」与「智能体工作台」一级切换，`aiops-environments.tsx` 租户行提供直达「智能体工作台」入口。
  - 新建 `src/components/aiops-agent-studio.tsx`：左侧/顶部同屏展示当前环境双端受管卡片；管家端提供 SOP 多行编辑器、权威工具开关、未发布改动提示、一键发布（远端环境弹二次确认）、历史版本撤回/恢复、原生 JSON 轮询预览与取消、以及内嵌运行日志 Tab；客户端客服同屏展示正式版本状态、对客知识库授权开关、版本撤回/恢复、草稿预览与按需外链「打开工作流画布」（`/app/<app_id>/workflow`），避免双后台割裂体验。
  - 新建 `src/components/aiops-operator-run-logs.tsx`：完整无损迁移原 `deploy/dify-36/web-patches/1.17.1/aiops-operator-run-logs.tsx` 的状态/原因码/工具映射、分页列表与步骤工具摘要明细，彻底脱离 `@langgenius/dify-ui` 依赖。

### 3. 瘦身 Dify Web 前端补丁并彻底退役假 SSE 桥与旧 `/v1/dify/trial*` 路由

- **移除 Dify Web 管家专属补丁**：删除 `deploy/dify-36/web-patches/1.17.1/` 下 `14-operator-run-logs.patch`、`aiops-operator-run-logs.tsx`、`aiops-operator-run-logs.browser.spec.tsx` 与 `08-operator-followup-tests.patch`；精简 `04-self-service.patch` 仅保留 `web/service/base.ts` 的 `/__aiops/` 透传（移除 4 处管家单模型劫持）；同步清理 `build-web-image.sh` 补丁清单与上游文件校验（全集由 16 个 `.patch` 瘦身至 14 个）。
- **退役假 SSE 桥与旧试运行路由**：
  - 从 `services/dify-console-bridge` 与 `ops/dify-console-bridge/dify-console-publish.conf` 删除 `/__aiops/operator-preview` 与 `/__aiops/operator-preview/cancel`。
  - 从 `src/aiops_diagnostics/gateway/routers/dify_console.py` 移除旧 `POST /v1/dify/trial`、`GET /v1/dify/trial/{trial_id}`、`POST /v1/dify/trial/{trial_id}/cancel` 及对应死代码（保持 `gateway_config.py` 对存量 `.env` 中 `dify_trial_api_key` 等键宽容读取，不因旧环境配置文件未删键而阻塞启动）。
  - 同步更新 [`ops/dify-exposure-registry.md`](../../ops/dify-exposure-registry.md)（移除上述 3 条旧试运行行、新增上述 6 条受管工作台行，总计 31 条严格满足五列契约）。

### 4. 阶段合入条件、混合版本兼容与分步部署顺序（遵循 [`docs/agents/actions-delivery.md`](../agents/actions-delivery.md#阶段合入条件)）

- **Schema 守恒**：`src/aiops_diagnostics/gateway/gateway_schema.py` 全程维持 `VERSION = 4` 零改动，不删表、不改列，存量 UUID `app_id` 与历史 `agent_versions` 零迁移原样可读。
- **推荐分步上线顺序（支持混合版本平滑过渡）**：
  1. **先发新版 Gateway（含 6 条新 `/v1/dify/management/{studio/apps,operator/*}` 端点）**：旧版 `aiops-dify-edge` 与 `aiops-dify-web` 仍可正常工作（仅在切换期原 Dify 管家旧预览按钮会因 `/v1/dify/trial*` 退役返回 404，建议与步骤 2 紧邻窗口发布）。
  2. **紧接着发新版 `aiops-dify-edge`（含独立工作台 SPA 与 `login-proxy` 会话直验）并同步更新 36 Nginx 片段（移除 `/__aiops/operator-preview*`）**：运营立即在 `/aiops/*` 获得双端统一「智能体工作台」与原生管家全闭环，且彻底脱离 Dify API 容器故障域。
  3. **最后滚动升级 `aiops-dify-web`（瘦身后的 14 补丁镜像）**：清理 Dify 内遗留的旧管家单模型劫持与日志入口。
- **回滚与恢复条件**：Schema 仍为 `VERSION = 4`，存量 UUID `app_id` 不变，既有制品可回退且不需要数据库迁移。但制品可独立回退，不代表混合版本能恢复全部功能：新版 Edge 的 `/aiops/studio` 依赖新版 Gateway 的 `/v1/dify/management/studio/apps` 和 `/v1/dify/management/operator/*`，单独回退 Gateway 会让这些请求返回 404；单独回退 Edge 也不会让新版 Gateway 恢复已退役的 `/v1/dify/trial*`。若要恢复旧版管家预览入口，应协调回退 Gateway、Edge（含对应 36 Nginx 配置）和 Web 到匹配的旧版组合，再验证编辑、发布与预览；Edge / Web 的制品回退分别使用 `deploy-edge-image.sh --rollback` / `deploy-web-image.sh --rollback`。
- **验收边界**：本阶段自动化验证覆盖后端/桥/前端 Vitest、AST 接缝锁、31 条暴露登记表集合相等、临时数据根 `verify-aiops-gateway` 及无 Dify 故障域隔离回归；**不替代** `41`/`36`/客户机真实部署后的线上端到端验收。

## 备选方案

1. **继续把管家编排留在 Dify Web 补丁中，仅把运行日志迁到 `/aiops/*`**：
   - *最强理由*：省去建设原生管家编辑器、工具开关、JSON 轮询预览与 6 条新管理端点的开发量，保持所有智能体编辑入口形式上都留在 Dify 内。
   - *落选原因*：无法解除 `04-self-service.patch` 对 Dify 4 个上游核心文件的脆弱劫持，也无法去掉假 SSE 转换层、Dify `export_dsl` 无谓往返及 Dify API 容器单点故障风险；管家本就由 Java 节点执行，继续寄生 Dify 只放大长期升级成本。
2. **仅在 `/aiops/*` 放管家端，把客户端客服（知识授权、版本回滚、草稿预览）完全留在 Dify 侧**：
   - *最强理由*：前端工作台只需实现管家表单，范围更小、不重复承载客服状态卡片。
   - *落选原因*：会立刻制造“管家去 `/aiops/*`、客服回 Dify”的双后台割裂感，降低运营日常体验；在同一「智能体工作台」同屏聚合双端状态、知识授权、预览与版本管理，并按需外链客服工作流画布，既先拿下管家解耦红利，又为阶段 P3 补齐客服原生表单铺平统一入口。
3. **继续让 `/__aiops/manage` 调 Dify API 验会话，同时把 Dify API 做双活高可用**：
   - *最强理由*：无需改造 `self_service_bridge.py` 的 `_verify_browser_session` 鉴权逻辑。
   - *落选原因*：`login-proxy` 本就是本仓自控的会话签发与映射源（ADR-0023 / ADR-0373），绕道第三方上游 Dify API 验自己签发的会话本就架构倒置；直连 `login-proxy` 的 `/__aiops/publish/check` 实现零新增运维成本的故障域彻底隔离。
4. **为所有存量管家应用强制迁移 `app_id` 为 `native-operator-*` 并清理历史 UUID 绑定**：
   - *最强理由*：全库标识符格式完全统一，无需正则兼容两种 `app_id` 形态。
   - *落选原因*：会破坏 `chat_route_bindings`、`agent_versions` 与历史运行日志的既有主键关联，违反「Schema `VERSION = 4` 不动、可随时零风险制品回滚」铁律；双形态兼容允许存量应用零迁移就地托管、新开通应用原生零 Dify 起步。

## 后果

- **收益**：
  - `/aiops/*` 与 `/__aiops/manage` 会话鉴权彻底与 Dify API 容器解耦，Dify 维护或故障不再中断环境治理与管家端发版/预览/日志排障。
  - 管家端全生命周期（编辑 SOP/工具 → 原生预览/取消 → 直连发布/远端发布 → 版本撤回/恢复 → 运行日志与步骤明细）收口至 `services/aiops-console/`，彻底移除 `/__aiops/operator-preview` 假 SSE 桥、旧 `/v1/dify/trial*` 路由与 Dify Web 管家专属补丁（16 → 14 `.patch`），迭代构建耗时由 6 分钟级 Web 补丁降至 ~30 秒级独立前端。
  - 双端统一「智能体工作台」消除双后台割裂感，同时保持存量 UUID `app_id` 与 Schema `VERSION = 4` 零迁移兼容。
- **代价与限制**：
  - 任何仍调用旧 `/v1/dify/trial*` 或 `/__aiops/operator-preview*` 的调用方将收到 `404`；管家预览须经独立工作台 `/__aiops/manage`（`operator-preview*`）执行。
  - 暴露登记表（[`ops/dify-exposure-registry.md`](../../ops/dify-exposure-registry.md)）由 28 条变为 31 条（删 3 旧试运行、增 6 受管工作台端点），全部落在双重身份保护的 `/v1/dify/management/*` 前缀下。
  - 客户端客服（`consumer`）的工作流正文编辑在本阶段仍通过「打开工作流画布」跳转 Dify，待阶段 P3（ADR-0378）进一步补齐原生配置编辑闭环。
  - 审计账本 `publish_audit_ledger` 对零 Dify 原生发布的记录允许 `dify_account_id` 为空，审计追踪以公司用户主体（`company_user_id` / `actor`）为准。
