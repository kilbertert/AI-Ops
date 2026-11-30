---
status: active
---

# 389. 完成控制台前端主客反转：统一 `/aiops/studio` 默认入口、服务端双能力门禁与管家假现场封堵

日期：2026-11-30
状态：已采纳；演进 [ADR-0368](0368-decouple-aiops-admin-console-from-dify-web.md)、[ADR-0377](0377-invert-console-host-and-move-operator-studio-to-aiops-console.md) 与 [ADR-0383](0383-retain-dify-management-plane-and-retire-legacy-callbacks.md)，在不新增网关暴露路由与零 DDL 改动前提下，完成前端信息架构的主客关系彻底反转，将 `/aiops/studio` 确立为唯一默认智能体工作台入口，并消除管家假发布现场与跨租户串工作区隐患。

## 上下文

完成 [ADR-0377](0377-invert-console-host-and-move-operator-studio-to-aiops-console.md)（会话鉴权解耦 Dify 容器、原生管家工作台迁入 `services/aiops-console/` 并瘦身 Dify Web 补丁）与 [ADR-0385](0385-unified-declarative-agent-spec-and-scoped-agent-runner.md)（双端统一 `AgentSpec` 与原生 `ScopedAgentRunner`）后，后端控制面主客关系已完成反转，但前端入口与导航动线仍停留在旧的「Dify `/apps` 为主站、`/aiops/studio` 为附属页」结构，暴露出四项高危与高熵问题：

1. **管家端 `/app/<uuid>/configuration` 静默假发布陷阱（最高危）**：ADR-0377 已从 `04-self-service.patch` 移除管家配置页的受管发布钩子与预览劫持，但 `/apps` 列表与历史书签仍可点击旧管家 `AGENT` 卡片进入 `/app/<uuid>/configuration`。运营在该页修改提示词、点 Dify 原生发布或右侧调试仅写入 Dify 内部表，完全不更新 `agent_versions` 与 `chat_route_bindings`，造成生产零生效的静默误操作。
2. **领域对象粒度错位与多卡片僵尸噪音**：业务上每个 `(环境, 租户, 业务端)` 最多只有 1 条生效 `chat_route_bindings`，但 Dify `/apps` 裸露底层容器历次候选导入、重试副本与废弃实例（例如同一租户出现 6 张同名卡片及侧栏底部 `WEB APPS` 重复项），且敞开 `+ 创建` 与拖入 DSL 诱导制造不受管孤儿应用；同时 `/aiops/studio` 左侧目录也会平铺同端多个历史受管 `app_id`。
3. **跨租户下钻漏切 Dify 工作区导致 `404/403` 或串空间**：Dify 依赖服务端有状态的 `current_tenant_id` 校验应用与知识库归属。此前 `aiops-console` 顶栏 `知识库`（裸 `<a href="/datasets">`）与 `ConsumerStudioWorkspace` 的 `打开工作流画布`（裸 `<a href="/app/<id>/workflow">`）均未先调用 `manage('workspace', { workspace_id })` 触发 `_switch_workspace`，平台账号切换租户后点击会报无权访问或误进上一个租户的知识库。
4. **登录落点与角色导航倒置**：登录代理默认回落 `/` 与 `/apps`，`dify-console-bridge` 的 `/aiops` 根路径默认指向需显式目录权限的 `/aiops/environments`（普通租户运营误入即撞 `403`）；Dify 侧栏缺少 `/aiops/studio` 一级入口，而 `aiops-console` 右上角反而挂着把人送回 `/apps` 的「返回 Dify 控制台」按钮。

## 决定

### 1. 默认入口彻底反转至 `/aiops/studio`（独立于 Dify 容器故障域）

- **登录代理层（`services/dify-login-proxy/dify_login_proxy/server.py`）**：保持 `safe_redirect_path(raw)` 纯站内相对路径安全白名单不变；新增常量 `DEFAULT_CONSOLE_LANDING = "/aiops/studio"` 与 `login_redirect_path(raw)`，在 `LoginProxyHandler._login()` 返回响应前将缺省 `/`、非法回落 `/` 及 Dify 未登录默认送来的 `/apps`、`/apps/` 归一化为 `/aiops/studio`，同时原样保留 `/apps?raw=1`、`/datasets`、`/aiops/environments`、`/app/<id>/workflow` 等显式业务深链。`ops/dify-login-proxy/dify-login-page.html` 维持既有「服务端唯一裁决 redirect」契约零修改，避免与 `36` 宿主机静态文件漂移。
- **同源桥与独立工作台（`services/dify-console-bridge/dify_console_bridge/bridge.py`、`services/aiops-console/src/App.tsx`）**：无会话访问 `/aiops` / `/aiops/` 返回 `307 /signin?redirect=%2Faiops%2Fstudio`（`/aiops/environments` 仍保持 `307 /signin?redirect=%2Faiops%2Fenvironments`）；`App.tsx` 仅在路径前缀为 `/aiops/environments` 时渲染环境目录，其余默认进入 `AgentStudio`（停用环境恢复态下若已确认目录管理权则自动切至环境目录），确保即使 Dify 容器组维护或 `502`，登录与 `/aiops/studio` 管家治理仍零中断直达。

### 2. 严格服务端双能力拆分，零前端角色/展示名猜测

- **严禁前端以 Dify 工作区角色或展示名推导平台超管**：Dify 工作区的 `owner`/`admin` 仅代表当前工作区角色（不代表平台超管），`userProfile.name === "system"` 仅是展示名（可碰撞），`manage('environments', {})` 返回 `200` 包含仅获单环境授权的非平台目录管理员，三者均不得作为平台超管判据。
- **`platform_account`（平台超管，严格服务端核验）**：在 `services/dify-console-bridge/dify_console_bridge/self_service_bridge.py` 处理 `action == "studio-apps"` 返回 `200` 时，仅依据 `login-proxy /__aiops/publish/check` 核验的 `verdict["company_user_type"] == PLATFORM_USER_TYPE ("-1")` 注入 `platform_account: bool`（未完成、403、旧桥缺字段或异常一律 fail-closed 视为 `false`）。唯一控制：
  - `aiops-console` 顶栏与环境页租户行的「底层容器排障 (`/apps?raw=1`)」入口；
  - Dify Web `/apps?raw=1` 原始容器排障视图（核验完成前仅展示中性占位，绝不提前挂载 `<List />`；非 `platform_account === true` 一律归流 `/aiops/studio`）；
  - Dify 左侧栏 `Skills` (`/skills`) 与 `集成` (`/integrations/model-provider`)。
- **`canManageEnvironments`（环境目录管理权，独立服务端核验）**：仅以 `manage('environments', {})` 返回 HTTP `200` 判定，唯一控制 `aiops-console` 顶栏与 Dify 左侧栏中「环境与租户 (`/aiops/environments`)」的可见性，绝不授予 `/apps?raw=1`、`Skills` 或 `集成`。
- **`127.0.0.1:10009` 宿主机 SSH 回环应急入口豁免**：依据 `ops/dify-console-bridge/dify-console-10008.conf`，`127.0.0.1:10009` 仅绑宿主机回环直连 Dify `10018`（未挂载 `/aiops/*` 与 `/__aiops/manage`）。仅在 `window.location.hostname ∈ {"127.0.0.1", "localhost"}` 且 `window.location.port === "10009"` 时保留原生应用入口与排障侧栏，避免应急隧道跳入 404；该回环豁免不授予任何服务端管理权限。

### 3. `/aiops/studio` 单槽双端收敛与跨租户受控工作区切换

- **每租户固定双槽位**：`services/aiops-console/src/components/aiops-agent-studio.tsx` 左侧「双端智能体目录」对每个 `(environment, tenant_id)` 严格只渲染 1 张管家卡与 1 张客户端客服卡（默认选中生效/主版本实例）；同端存在多个历史受管 `app_id` 时，收纳于右半屏顶部「切换历史受管实例（共 N 个）」选择器，杜绝多卡片视觉噪音。
- **跨租户下钻强制前置切空间**：
  - `ConsumerStudioWorkspace` 点击「打开工作流画布」改为受控异步动作：若 `app.workspace_id` 非空，先 `await manage('workspace', { workspace_id })` 完成成员授权与 Dify 工作区切换，成功后再跳 `/app/<app_id>/workflow`；失败则原地报错阻断跳转。
  - `App.tsx` 移除「返回 Dify 控制台 (`/apps`)」，新增独立顶栏「退出登录」（先调 `/console/api/logout`，上游不可达时降级 `/__aiops/login/logout` 清 Cookie 回 `/signin`，保障纯管家租户可随时安全登出）；当所选管家应用缺少 `workspace_id` 时，`activeWorkspaceId` 回退到同一 `(environment, tenant_id)` 下兄弟应用的 `workspace_id`。存在 `activeWorkspaceId` 时，顶栏「知识库」与「底层容器排障」（`<a href="/apps?raw=1">`）均先 `await manage('workspace', { workspace_id })`；成功后分别进入 `/__aiops/knowledge-open?workspace=...` 与 `/apps?raw=1`，失败则原地报错，不跳转。

### 4. Dify Web 退居受控子编辑器与假现场拦截（`deploy/dify-36/web-patches/1.17.1/`）

- **导航精简（`17-environment-directory-tab.patch`）**：将 Dify 左侧栏 `工作室 (/apps)` 替换为 `智能体工作台 (/aiops/studio)`，同步修正命令面板（`goto-anything/index.tsx`）路由键映射，隐藏 `主页`、`Agents`、`Marketplace` 与底部重复 `WEB APPS` 列表；顶部 Logo 指向 `/aiops/studio`；`环境与租户` 仅 `canManageEnvironments` 可见，`Skills` / `集成` 仅 `platform_account === true` 可见。
- **旧首页与 `/apps` 归流 + 管家假发布封堵（`11-home-only-tenant-apps.patch`、`19-console-host-inversion.patch`）**：
  - `/` 与未带 `?raw=1` 的 `/apps` 挂载即 `window.location.replace('/aiops/studio')`；带 `?raw=1` 且确认为 `platform_account === true` 时展示原生列表及适配深浅主题的信息态状态栏（`data-aiops-raw-debug-banner="true"`），有当前工作区名称时一并显示。在 `/apps?raw=1` 通过左上角 `WorkspaceCard` 切换工作区后原地刷新 `/apps?raw=1`，不再经 `/` 导回工作台。
  - `/app/<id>/configuration`（`configuration-view/index.tsx`）仅通过只读缓存的 `studio-apps` 目录（不触发 `status`/`adopt_draft` 写库）与 `cpms-node` 工具特征识别管家应用：命中的受管管家整页替换为带 `data-aiops-operator-migrated="true"` 的迁移卡并导回 `/aiops/studio?app=<id>&entry=operator`；未登记的 `cpms-node` 历史副本同样拦截并导回 `/aiops/studio`（不带失效 `?app=`）；迁移卡仅对已核验的平台超管额外展示「返回底层容器列表」（`/apps?raw=1`）链接；目录核验失败时 fail-closed 拒开旧编辑器；`127.0.0.1:10009` / `localhost:10009` 应急回环直接豁免放行原生配置页。
- **C 端画布一键回流（`aiops-workflow-managed.tsx`）**：在 `WorkflowManagedStrip` 顶栏按钮旁与抽屉内新增 `返回工作台` 链接直达 `/aiops/studio?app=<id>&entry=<entry>`；同步更新 `build-web-image.sh` 上游文件 SHA-256 锁定与落盘标记校验（15 个 `.patch`），并新增独立 Vitest 回归测试 `aiops-console-inversion.spec.tsx`。

### 5. 阶段合入条件、混合版本兼容与回滚策略（遵循 [`docs/agents/actions-delivery.md`](../agents/actions-delivery.md#阶段合入条件)）

- **对外契约与 Schema 守恒**：不改动 `src/aiops_diagnostics/` 任何源码、`gateway_schema.py` 维持 `VERSION = 4`、`ops/dify-exposure-registry.md` 精确维持 **31 条**，控制面 `41` 网关与客户边缘机无需升级或重启。
- **36 分步滚动升级顺序（支持平滑过渡）**：
  1. **先发新版 `aiops-dify-edge@sha256`（`deploy-edge-image.sh --service all`）**：`login-proxy` 立即将缺省登录与 `/apps` 归流至 `/aiops/studio`，`console-bridge` 开始在 `studio-apps` 透传 `platform_account` 并提供新版独立工作台 SPA（旧版 `aiops-dify-web` 仍完全兼容，不会因新增 JSON 字段报错）。
  2. **再发新版 `aiops-dify-web@sha256`（`deploy-web-image.sh`）**：启用精简侧栏、`/` 与 `/apps` 自动归流、`/apps?raw=1` 服务端超管门禁、管家 `/app/<id>/configuration` 拦截卡与画布「返回工作台」入口。注意：若先发 Web 再发 Edge，旧 Edge 不返回 `platform_account`，会导致 `/apps?raw=1` 与超管侧栏在切换窗口期内 fail-closed 隐藏，因此务必 **Edge 先行、Web 紧随**。
- **回滚与恢复条件**：两项制品均经不可变 `@sha256` 独立回滚（`deploy-web-image.sh --rollback`、`deploy-edge-image.sh --rollback --service all`），零 DDL 与宿主机配置文件变更。
- **验收边界**：本地自动化覆盖 Ruff、Python `tests/dify/` 与核心隔离/暴露/布局门禁、`aiops-console` TypeScript + 28 项 Vitest、Dify Web 补丁 `--fuzz=0` 全套演练与聚焦 Vitest（含 6 类身份与 `:10009` / 管家拦截断言）以及 `aiops-dify-edge` 非 root 只读 OCI 冒烟；生产部署后在 `36` 补齐公网未登录跳转、容器运行态与双 UID 隔离实网回执，**不宣称**已执行真实公司账号登录编辑/发版或业务诊断准确率验收。

## 备选方案

1. **在 `36` 宿主机 Nginx 层直接对 `/apps` 与 `/app/*/configuration` 返回 `302 /aiops/studio`**：
   - *最强理由*：改动量极小，不需重新编译 `aiops-dify-web` 镜像。
   - *落选原因*：会打断 Next.js App Router 客户端路由与 RSC 预取（`?_rsc=`），无法区分受管管家与未受管应用，也会封死平台超管 `?raw=1` 排障逃生口。
2. **用 Dify 工作区 `owner`/`admin`、`profile.name === "system"` 或 `environments` 读取成功替代服务端 `platform_account`**：
   - *最强理由*：无需改动 `self_service_bridge.py`，纯前端即可同步渲染。
   - *落选原因*：三者均非平台超管权威证明——租户工作区 owner/admin、撞名 `system` 的非超管账号以及单环境非平台目录管理员都会被误放行看到 `/apps?raw=1` 与 `Skills`/`集成`。由同源桥直接投影 `login-proxy` 已核验的 `company_user_type == "-1"` 为 `platform_account`，在不增加任何网关暴露路由的前提下做到严格服务端单一真源。
3. **在 `/aiops/studio` 直接新增客户端客服提示词与选库写库表单，立刻旁路 Dify 工作流画布**：
   - *最强理由*：客户端客服也无需任何跨页跳转。
   - *落选原因*：现网 `Ulink` 与远端客户机 `jiejia` 仍运行 `engine="dify"`，新客 5 步向导 `_select_consumer_source` 依赖复制现役 Dify Chatflow DSL，且秒级回滚（`native → dify`）要求快照并存合法 `workflow` 与 `agent_spec`；旁路草稿会制造双真源写偏（Write-Skew），违背 [ADR-0383](0383-retain-dify-management-plane-and-retire-legacy-callbacks.md)。

## 后果

- **收益**：
  - 运营与平台管理员统一从 `/aiops/studio` 按「1 租户 × 2 业务端」契约管理智能体，彻底告别 6 同名卡片猜谜与 `WEB APPS` 噪音。
  - 彻底封堵 `/app/<id>/configuration` 管家静默假发布陷阱，并修复跨租户点画布/知识库漏切工作区的串空间缺陷。
  - 严格区分「平台超管（`platform_account`）」与「环境目录管理员（`canManageEnvironments`）」，普通租户运营零 `403` 撞墙，同时保留超管 `/apps?raw=1` 与宿主机 `127.0.0.1:10009` 应急排障通路。
  - 零网关代码改动、零 DDL、零新增暴露路由（维持 31 条），为未来全网切完 `engine="native"` 后原地升级客服右半屏编辑器铺平无感迁移跑道。
- **代价与限制**：
  - Dify Web 补丁集由 14 个增至 15 个 `.patch`（新增 `19-console-host-inversion.patch`，同时移除 `17` 号补丁对上游 1700 行 `main-nav/__tests__/index.spec.tsx` 的脆弱侵入），Dify 上游升级时需同步核验新增的三个 `check_sha` 锚点。
  - 严格要求按「先 `aiops-dify-edge`、后 `aiops-dify-web`」顺序发布，避免旧桥缺少 `platform_account` 字段导致平台超管在过渡窗口短暂看不到 `/apps?raw=1`。
  - 历史 Dify 工作区内残留的旧候选应用仅从日常视野收口隐藏，不在本变更中做破坏性删库清理。
