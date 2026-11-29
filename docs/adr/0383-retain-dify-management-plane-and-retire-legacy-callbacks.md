---
status: active
---

# 383. 确立「保留 Dify 受控管理面 + 分阶段运行时简化」总纲并退役 C 端 v1–5 历史回调与意图分类器

日期：2026-11-29
状态：已采纳；承接 [ADR-0375](0375-retire-legacy-dify-publish-routes-and-converge-app-bindings.md)、[ADR-0376](0376-deepen-dify-package-into-unidirectional-adapter-ports.md) 与 [ADR-0377](0377-invert-console-host-and-move-operator-studio-to-aiops-console.md)，确立长期保留 Dify 作为受控管理/编排/知识库平台并分 P1–P4 简化后端运行时的总纲，并在阶段 P1 落地认知入口重构、三份 SOP 对齐与 C 端 `callback_version` 1–5 历史代码退役。

## 上下文

在连续完成旧发布路由收敛（ADR-0375）、`dify/` 单向外部协议适配器三端口收口（ADR-0376）以及边缘会话鉴权解耦与独立管理台原生管家工作台建设（ADR-0377）之后，系统仍有三类结构性复杂度阻滞日常开发与新人接手：

1. **战略定位亟需统一，防止陷入「重造完整 Dify 后台」的负向投入**：
   - ADR-0377 已将 `/__aiops/manage` 会话鉴权从 Dify API 容器故障域解耦、把管家工作台迁入 `services/aiops-console/` 并将暴露登记表演进至现役 **31 条**；但多租户工作区隔离、外部知识库目录与检索连接、C 端客服工作流可视化画布以及受控 `/v1/dify/management/*` 治理链仍由 Dify 与边缘旁路稳定承载。
   - 若贸然走向「全面退役 Dify 并从零自研工作流编辑器与工作区/知识库管理后台」，会在非核心竞争面引入高昂的前后端长期维护债；相反，真正的复杂性痛点集中在 **本仓 Python 后端运行态的历史包袱、跨层反向依赖与双执行器重复编排**。
2. **认知入口与三份 SOP 职责定位混杂**：
   - 零背景新工程师进入仓库时缺少一页式现态业务模块全景入口，容易把时点发版与验收审计台账（`docs/agents/current-delivery-state.md`）误读为系统设计总览；该台账第 102 行持久化栏仍停留在旧 `VERSION=3` 记载，而源码 `gateway_schema.py` 早已按 [ADR-0340](0340-async-jobs-schema-v4-and-docs-archival.md) 升级至 `VERSION=4`。
   - 仓库根层 `SOP.md` 记载了人工 DBA/二线排障所需的底层表（含 AI 尚未开放的 `tx_data`、Redis 同步队列与直连 SQL），而现役 AI 智能体行为契约位于 `src/aiops_diagnostics/operator/operator_sop.md`；两者的定位边界缺少顶层声明，且缺少回归测试锁定代码侧状态码与核算规则（`data/order_status.py`、`operator/order_billing.py`、`operator/order_settlement.py`）与现役 `operator_sop.md` 同步不漂移。
3. **C 端 `callback_version` 1–5 历史活化石与旧意图分类器常驻主路径**：
   - 现役 C 端客服（WF01）已统一运行在 `callback_version == 6`（Dify 官方 Function Calling Agent，见 [ADR-0232](0232-consumer-agent-conversation.md) / [ADR-0250](0250-natural-replies-and-nonblocking-currency.md)）。
   - 但 `src/aiops_diagnostics/consumer/legacy_callbacks.py`（约 660 行）、`src/aiops_diagnostics/consumer/consumer_intent.py`（互斥意图分类器 + `GatewayRuntime.classify_consumer`）、`gateway/routers/assistant.py` 中的 `_resolve_legacy_consumer_chatflow`、`agent_contract.py` 中 250 余行 v2–5 校验分支以及旧 `/v1/internal/consumer-knowledge` / `/v1/internal/consumer-data/{knowledge,status,billing}` 执行链仍耦合在核心发布、试运行、调度与回读守卫中，每次修改 C 端路由或安全守卫都必须维护两套并存协议。

## 决定

### 1. 确立「保留 Dify 受控管理面 + P1–P4 后端运行时简化」总纲

- **与 ADR-0377 的衔接与明确边界**：完整沿用 ADR-0377 已落地的边缘会话鉴权故障域隔离、独立管理台 `/aiops/*` 原生管家工作台与现役 **31 条**暴露面契约（[`ops/dify-exposure-registry.md`](../../ops/dify-exposure-registry.md) 保持零改动），**明确不走退役 Dify 的路线**。Dify 长期承载多租户工作区隔离、外部知识库目录/检索接入、C 端客服工作流画布与受控 `/v1/dify/management/*` 治理协作；`services/dify-console-bridge/`、`services/dify-login-proxy/` 与 `src/aiops_diagnostics/dify/` 三大单向深模块门面（`DifyWorkspacePort` / `DifyStudioPort` / `DifyChatRuntimePort`，且顶层严禁引入 `yaml`/`dotenv`）保持长期稳定。
- **SQLite Schema 守恒**：`src/aiops_diagnostics/gateway/gateway_schema.py` 全程维持 `VERSION = 4` 零改动，不删表、不改列、不破坏历史版本快照可读性。
- **四阶段后端简化路线**：
  - **阶段 P1（本 ADR-0383）**：认知入口重构、三份 SOP 对齐与回归锁、设立 `MIN_SERVICEABLE_CALLBACK_VERSION = 6` 并彻底退役 `legacy_callbacks.py` 与 `consumer_intent.py`。
  - **阶段 P2（规划 ADR-0384）**：清理 10 个领域核心包对 `onboarding/` 的 15 条反向依赖至 0，以结构化 `TurnGuard` 与媒体前缀注册接缝替换散落的 `trial.candidate`/`ect_`/`ckx_` 特判。
  - **阶段 P3（规划 ADR-0385）**：在保留 Dify 管理面与现有 Schema v4（复用 `agent_runs` + `qa_events`）前提下引入声明式 `AgentSpec` 与原生 `ScopedAgentRunner`。
  - **阶段 P4（规划 ADR-0386）**：完成双角色配置 Profile 收敛、可观测性收口与四阶段收官。

### 2. 重构新工程师认知入口并建立三份 SOP 对齐回归锁

- 新建 [`docs/architecture/business-modules-overview.md`](../architecture/business-modules-overview.md)（≤180 行中文），用「1 条 `ScopeContext` 只读公理 + 4 项纯业务能力与在线真实路径 + Dify 管理面与独立控制台边界」替代零散拼读。
- 更新 [`README.md`](../../README.md)：「30 分钟新工程师必读路线」第 1 步指向 `docs/architecture/business-modules-overview.md`；明确 `docs/agents/current-delivery-state.md` 为**时点发版与验收审计台账**；更新安全与数据段 SOP 链接指向现役 `src/aiops_diagnostics/operator/operator_sop.md` 及确定性核算模块（`operator/order_billing.py`、`operator/order_settlement.py`），并移除指向已退役 `.py` 文件的引用。
- 依据 [`docs/README.md`](../README.md#变更前与交付时) 事实笔误订正规范，保留 `docs/agents/current-delivery-state.md` 第 102 行原 `#1716` `VERSION=3` 历史发版记录，并在同单元格明注现役持久化 Schema 已按 ADR-0340 升级至 `VERSION=4`。
- 保持根层 `SOP.md` 与 `充电桩问题排查SOP.md` 路径与文件名不动（遵守 `tests/test_repository_layout.py` 与 `tests/test_ci_test_tier.py` 锁定约束），在 `SOP.md` 顶部补充人工 DBA/二线排障底层参考定位声明框；新增 `tests/operations/test_sop_domain_alignment.py` 锁定 `data/order_status.py` 状态码、`operator/order_billing.py` 4 项计费核验规则与 `operator/order_settlement.py` 6 类清分规则/3 种模式与 `operator_sop.md` 口径一致。

### 3. 设立 `MIN_SERVICEABLE_CALLBACK_VERSION = 6` 并退役 `legacy_callbacks.py` 与 `consumer_intent.py`

- **最低可服务版本常量与编译闸**：在 `common/platform_constants.py` 声明并在 `src/aiops_diagnostics/consumer/agent_contract.py` 导出 `MIN_SERVICEABLE_CALLBACK_VERSION = 6`；`publication_settings()`（覆盖发布与试运行草稿编译）仅接受 `callback_version == 6` 的官方 Function Calling Agent 编排图，显式拒绝新发布或试运行 v1–5 旧图（抛出 `ConsumerFlowError`）。
- **绑定与快照校验收敛**：在 `src/aiops_diagnostics/execution/chat_execution.py`（`_parse_binding`、`validate_consumer_snapshot`、`binding_for_version`）将消费者 `callback_version` 合法集合收敛为 `{6}`。
- **历史只读可查、禁止恢复非 v6 路由**：在 `onboarding/managed_apps.py`（`change_version`）、`onboarding/remote_app_management.py` + `onboarding/app_bundle.py`（`remote_change_version` / `_handle_app_change_version`，承接 ADR-0380 容器内 Store 契约）与 `publication/route_advancement.py`（`advance_route_binding`）中：
  - `versions()` / `remote_versions()` 保持历史只读可查，不删除或改写历史 `agent_versions` 行；
  - 尝试将 `callback_version < 6`（或非整型）的历史消费者快照恢复或推进为正式 `active` 路由时，显式拒绝并返回 HTTP **`409`**（错误码 `CONSUMER_VERSION_UPGRADE_REQUIRED`）；尝试激活 `callback_version != 6`（即 `> 6`）的未支持版本时，显式拒绝并返回 HTTP **`409`**（错误码 `CONSUMER_VERSION_UNSUPPORTED`）。
- **多语言提示文案迁移与旧执行路径清理**：
  - 将 v6 仍在使用的 `message(kind, language)`（`consumer_clarification_message`）、`trial_message(error_code, language)` 与 `TRIAL_MESSAGES` 迁入 `src/aiops_diagnostics/consumer/presentation.py`，同步更新 `gateway/routers/assistant.py`、`gateway/consumer_chat_dispatch.py`、`gateway/routers/dify_console.py`、`gateway/trial_job_runner.py`。
  - 移除 `GatewayRuntime.classify_consumer`、`gateway/routers/assistant.py` 的 `_resolve_legacy_consumer_chatflow`、`consumer/consumer_chat_service.py` / `consumer/consumer_trial.py` / `gateway/routers/internal_callbacks.py` 中全部 `legacy_callbacks` 分支（保留 `/v1/internal/consumer-data/agent` 与 `/v1/internal/consumer-knowledge/catalogue` 100% 现役行为；向旧 `/v1/internal/consumer-knowledge` 或 `/v1/internal/consumer-data/{knowledge,status,billing}` 提交有效凭据一律返回 `403 GRANT_CAPABILITY_MISMATCH`，无凭据或无效凭据仍返回 `401`）。
  - 物理删除 `src/aiops_diagnostics/consumer/legacy_callbacks.py`、`src/aiops_diagnostics/consumer/consumer_intent.py` 与仅测试旧分类器的 `tools/verification/verify_consumer_intent.py`，并在 `tests/test_runtime_retirement.py` 增加不可导入与全仓代码零引用的永久退役断言。

### 4. 阶段合入条件、混合版本兼容与回滚策略（遵循 [`docs/agents/actions-delivery.md`](../agents/actions-delivery.md#阶段合入条件)）

- **对外契约与 Schema 守恒**：不增删任何公网/Dify 暴露路由，[`ops/dify-exposure-registry.md`](../../ops/dify-exposure-registry.md) 维持 **31 条**零改动，`src/aiops_diagnostics/gateway/gateway_schema.py` 维持 `VERSION = 4` 零改动，不修改 `services/dify-console-bridge/`、`services/dify-login-proxy/`、`services/aiops-console/` 或 `deploy/dify-36/` 边缘制品协议。
- **受影响组件与混合版本上线前提**：
  - 本阶段变更集中在 Gateway（Python 包）与容器内受管应用契约 `onboarding/app_bundle.py`（由控制面经已钉扎 SSH 在目标容器内执行）。
  - **上线前置核验**：任何待升级环境中当前处于 `active` 状态的 `consumer_service` 路由须已为 `callback_version == 6`（否则升级后 `select_binding` 将拒绝加载旧 `< 6` 绑定并在启动/请求期 fail-closed）。历史已封存的 v1–5 `agent_versions` 行留在数据库中只读可查，不影响现役 v6 路由启动。
  - **无混合版本破坏窗口**：边缘侧边车（`aiops-dify-edge`）、Dify Web 镜像（`aiops-dify-web`）、Java 执行节点（`services/execution-node`）与现役 v6 客服插件（`trendpower/consumer_knowledge:0.0.2`）均无需联动修改即可与新版 Gateway 协同运行。
- **回滚与恢复条件**：因 SQLite Schema 维持 `VERSION = 4` 且未删除任何历史 `agent_versions` 或 `chat_route_bindings` 记录，若某未完全迁至 v6 的环境意外提前升级，直接将 Gateway 回退至上一版本制品镜像（`3b6762f3` 基线）即可完整恢复旧运行行为，无需数据迁移；随后使用 `tools/content/upgrade_consumer_flow.py --agent-conversation` 将该租户草稿升级至 v6 并发布后再重新升级 Gateway。
- **验收边界**：本阶段自动化验证覆盖 Ruff、全量单元测试（`>= 4000` passed、`<= 10` skipped）、`test_sop_domain_alignment.py`、`test_runtime_retirement.py`、`test_dify_adapter_seam.py`、`test_dify_exposure_registry.py`（31 条）、`test_readme_architecture.py`（全包零环）、`verify-aiops-gateway` 临时数据根实跑、wheel/sdist 构建与 `python3 -S` 边缘零第三方依赖导入检查；不替代生产宿主机部署或远端 Dify/真实模型业务验收。

## 备选方案

1. **彻底退役 Dify，在本仓自研可视化编排画布、工作区隔离与外部知识库管理后台**：
   - *最强理由*：可从部署拓扑中彻底消除 Dify 容器组与 `web-patches` 升级负担，把全部前端控制面与运行时收拢到单一自研栈。
   - *落选原因*：工作区多租户成员治理、外接知识库连接配置与客服编排画布属于重交互平台能力，并非 AI-Ops 核心诊断差异化价值；重新自研会造成长期高维护成本，而 ADR-0376（单向三端口适配器）与 ADR-0377（独立管理台与会话鉴权解耦）已经把 Dify 的耦合与故障域隔离在清晰边界内。保留 Dify 管理面并集中简化后端运行时投入产出比更高。
2. **无限期保留 `legacy_callbacks.py` 与 `consumer_intent.py`，继续允许一键恢复 v1–5 历史消费者快照**：
   - *最强理由*：任意租户即使需要回退到数月前的 v1–5 旧图，也可无需重新发布直接切回旧版本指针，零兼容风险。
   - *落选原因*：现役 C 端已全面运行在 v6 Function Calling Agent，继续维护 800+ 行 v1–5 回调、旧意图分类器、旧结构化输出解析与数十个旧夹具单测，直接阻碍 P2 领域隔离与 P3 运行时统一。改为「历史版本只读可查、恢复 `< 6` 时明确返回 `409 CONSUMER_VERSION_UPGRADE_REQUIRED`」既守住审计连续性，又彻底清除活化石运行代码。
3. **在清退 v1–5 时同步从 SQLite `agent_versions` 删除历史 `< 6` 快照行并升级 Schema 至 `VERSION = 5`**：
   - *最强理由*：数据库内不再存留不可恢复的历史快照，运行态与存储态表象完全一致。
   - *落选原因*：破坏历史发布审计可追溯性与不可变版本约定（ADR-0127 / ADR-0244），且一旦引入 Schema 升级即增加线上停机/备份/不可逆回滚风险；保持 `gateway_schema.py` `VERSION = 4` 零改动并仅在激活指针门拦截 `< 6`，更安全且支持即时制品回滚。
4. **物理删除或移动仓库根层的 `SOP.md` 与 `充电桩问题排查SOP.md`**：
   - *最强理由*：彻底消除根层旧人工 SOP 与现役 `operator/operator_sop.md` 的名称混淆。
   - *落选原因*：既违背既有目录与 CI 路径分层锁（`tests/test_repository_layout.py`、`tests/test_ci_test_tier.py`），也会让二线/DBA 失去 `tx_data` 与 Redis 同步队列的底层排查手册。在 `SOP.md` 顶部补充权威边界声明框并用单测锁定 `operator_sop.md` 与代码口径一致，兼顾人工参考价值与 AI 契约单一真源。

## 后果

- **收益**：
  - 战略边界清晰化：确立「保留 Dify 受控管理面（31 条暴露面 + 三端口适配器）+ P1–P4 简化本仓运行时」总纲，消除后续阶段的方向摇摆。
  - 认知成本显著下降：新工程师可直接从 `docs/architecture/business-modules-overview.md` 一页掌握核心公理与 4 项业务主链；`current-delivery-state.md` 回归时点审计台账定位；`operator_sop.md` 与 `data/order_status.py` / `order_billing.py` / `order_settlement.py` 建立确定性对齐回归锁。
  - C 端运行时大幅瘦身：物理删除 `legacy_callbacks.py`、`consumer_intent.py` 与 `verify_consumer_intent.py`，移除 `GatewayRuntime.classify_consumer` 与 `_resolve_legacy_consumer_chatflow`，C 端发布、试运行、执行与回读统一收敛至 `callback_version == 6`，为 P2 领域隔离与 P3 统一运行器清除历史绊脚石。
- **代价与限制**：
  - 任何停留在 `callback_version < 6` 的历史消费者快照均无法再被激活为正式路由（恢复操作将返回 `409 CONSUMER_VERSION_UPGRADE_REQUIRED`），且旧 `/v1/internal/consumer-knowledge` 与 `/v1/internal/consumer-data/{knowledge,status,billing}` 回调不再执行取数；尚未升级至 v6 的旧草稿须先经 `tools/content/upgrade_consumer_flow.py --agent-conversation` 升级后重新发布。
  - 已在 `tests/test_runtime_retirement.py` 永久锁定 `consumer.legacy_callbacks` 与 `consumer.consumer_intent` 不可再引入，后续不得以临时兼容名义重新恢复旧互斥意图分类器或 v1–5 回调分支。
  - 历史文档（如早期 `docs/agents/consumer-wf01/` 演进记录与归档 ADR）中仍可能提及 `callback_version 1–5` 或旧分类器，仅作为历史背景，不代表现役运行时支持。
