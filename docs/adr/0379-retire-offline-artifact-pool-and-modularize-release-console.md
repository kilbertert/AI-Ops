---
status: active
---

# 379. 退役控制面离线制品池与孤立脚本，模块化拆解独立管理台并校准发版文档

日期：2026-11-29
状态：已采纳；演进并补充 [ADR-0358](0358-zero-cli-self-service-environment-onboarding.md)（零命令行自助开通 V2）、[ADR-0363](0363-customer-gateway-oci-container-distribution.md)（客户机 Gateway 阿里云 ACR OCI 单轨分发）与 [ADR-0368](0368-decouple-aiops-admin-console-from-dify-web.md)（独立管理台 `/aiops/*`），并明确保留仍支撑既有候选审计契约的 V1 模块边界。

## 上下文

[ADR-0363](0363-customer-gateway-oci-container-distribution.md) 已将新客户机冷装与已上线客户环境 Day-2 升级/回滚统一收敛至公司阿里云 ACR 不可变 OCI 容器镜像（`@sha256`）与随包发布的纯标准库执行器 `onboarding/host_release_agent.py`；[ADR-0368](0368-decouple-aiops-admin-console-from-dify-web.md) 与 [ADR-0377](0377-invert-console-host-and-move-operator-studio-to-aiops-console.md) 则将 `/aiops/*` 独立管理工作台迁出 Dify Next.js 并交由 `aiops-dify-edge` 同源托管。

在此基础上推进发版链路收敛前，仓库仍遗留四项直接拉高维护成本与认知摩擦的历史包袱：

1. **已退出主链的离线 wheelhouse 制品池残留**：`src/aiops_diagnostics/onboarding/artifact_pool.py`、管理动作 `artifact_pool_status`（跨越 `onboarding/wizard_dispatch.py`、`services/dify-console-bridge/dify_console_bridge/self_service_bridge.py` 与 `services/aiops-console/src/components/aiops-onboarding-wizard.tsx`）以及 `onboarding/release_governance.py` 中的 `_pool_path` / `pool_python_minors` / `pool_entries` 仍持续作为白名单与死逻辑保留，但实际冷装与升级已不再消费本地 `artifact-pool.json` 与 24 MiB 离线 `tar.gz`。
2. **零代码引用的孤立网关旧脚本残留**：`ops/environments/gateway/` 下仍留存 `build.sh`（离线 wheelhouse 打包）、`install-worker.sh`、`aiops-site-preflight.service` 与 `aiops-site-preflight.timer` 四个孤立资产，与仍在支撑既有 V1 候选审计测试的 `install.py`/`probe.py`/`publication.py`/`runtime_check.py`/`task.py`/`build-installer.sh` 混置，易误导运维与后续代理。
3. **独立管理台核心页面膨胀为巨型单文件**：`services/aiops-console/src/components/aiops-environments.tsx` 已膨胀至约 4,400 行，将共享类型与纯格式化函数、「连接配置」Tab 表单、「运行与排查」Tab 及全量任务历史明细揉在同一组件中，继续在其上迭代发版收敛能力极易造成冲突与无障碍/键盘导航回归。
4. **“发布/发版”术语重载与交付索引失真**：仓库文档同时用“发布/发版”指代代码版本定版、客户环境容器滚动升级、业务环境目录启用以及智能体配置快照发布四类截然不同的动作；同时 [`deploy/README.md`](../../deploy/README.md) 仍残留“CD 只覆盖 `deploy-41.sh`”“边缘侧边车走 `ops/` tarball + systemd 且代码在 `src/.../dify/`”等过时表述，[`docs/agents/environment-pipeline-map.md`](../agents/environment-pipeline-map.md) 与 [`ops/environments/gateway/README.md`](../../ops/environments/gateway/README.md) 亦缺少「现役 V2.1/OCI 主链 vs 历史 V1 候选审计链」的明确分界。

## 决定

### 1. 退役控制面离线 wheelhouse 制品池与 4 个孤立旧脚本

- **移除离线制品池实现与死动作**：
  - 删除 `src/aiops_diagnostics/onboarding/artifact_pool.py` 及其专项测试 `tests/operations/test_onboarding_infra_pool.py`。
  - 从 `src/aiops_diagnostics/onboarding/wizard_dispatch.py`（`SUPPORTED_WIZARD_ACTIONS`、分派分支与 `ArtifactPoolRefused` 捕获）、`services/dify-console-bridge/dify_console_bridge/self_service_bridge.py`（`_WIZARD_ACTIONS`）及前端 `services/aiops-console/src/components/aiops-onboarding-wizard.tsx` 中同步移除 `artifact_pool_status`；提交已退役的 `wizard_action: "artifact_pool_status"` 时由白名单明确拒绝。
  - 从 `src/aiops_diagnostics/onboarding/release_governance.py` 清理 `_pool_path`、`pool_python_minors` / `pool_entries` 死逻辑，使版本目录唯一绑定 `origin/main` 不可变注释标签与阿里云 ACR OCI 镜像元数据。
- **删除 4 个零代码引用的孤立脚本/单元**：移除 `ops/environments/gateway/build.sh`、`install-worker.sh`、`aiops-site-preflight.service`、`aiops-site-preflight.timer`。
- **明确保留 V1 候选审计契约边界**：保留 `ops/environments/gateway/{install.py,probe.py,publication.py,runtime_check.py,task.py,build-installer.sh,install.md}` 以及 `onboarding/` 中对应的 `environment_tasks`、`task_ssh_runner.py`、`installation.py`、`validation.py`、`publication.py`、`orchestration.py` 等模块，继续支撑 `docs/acceptance/environment-directory.feature` 与全套 `tests/gateway/test_environment_*.py` 契约验证，同时在文档中明确其仅作历史 V1 候选审计保留、禁止新增生产特性。

### 2. 按 Tab 边界模块化拆解独立管理台 `aiops-environments.tsx`

- 在 `services/aiops-console/src/components/` 下按 Tab 与职责边界拆出五个高内聚、零循环依赖的子模块：
  - `aiops-environments-types.ts`：共享 TypeScript 类型接口、常量映射、纯状态格式化与只读辅助函数；
  - `aiops-environments-shared.tsx`：共享轻量展示与确认原语（`StatusPill`、`CopyableChip`、`CompactProgressSteps`、`PublishConfirmButton`）；
  - `aiops-environments-onboard-tab.tsx`：「开通与租户」Tab 子组件；
  - `aiops-environments-config-tab.tsx`：「连接配置」Tab 表单与保存/还原交互子组件；
  - `aiops-environments-ops-tab.tsx`：「运行与排查」Tab 及任务历史明细子组件。
- `aiops-environments.tsx` 收口为清晰的顶层状态与 Tab 编排壳，严格保持全部既有可见中文文案、`id`/`role="tab"`/`aria-*` 无障碍属性、键盘左右导航、按钮点击行为与外部 props 100% 不变，绝不引入任何 `@langgenius/dify-ui` 依赖。

### 3. 统一四类发布术语并校准交付文档真源

- 在 [`GLOSSARY.md`](../../GLOSSARY.md) 新增并严格区分四个权威词条（均附 `_Avoid_` 反例）：**版本发版（Code Release）**、**环境升级（Environment Rollout）**、**环境启用（Environment Activation）**、**智能体发布（Agent Snapshot Publish）**。
- 校准 [`deploy/README.md`](../../deploy/README.md)（如实反映 `.github/workflows/cd.yml` 的 `deploy-41` / `release-notes` / `release-gateway-image` 三段作业，补齐 `release-dify-edge-image.yml` 与 `release-dify-web-image.yml`，更正 `services/dify-console-bridge/`、`services/dify-login-proxy/`、`services/aiops-console/` 经阿里云 ACR `aiops-dify-edge@sha256` 双 UID 容器交付并指向 [`deploy/dify-36/ARCHITECTURE.md`](../../deploy/dify-36/ARCHITECTURE.md)）。
- 更新 [`docs/agents/environment-pipeline-map.md`](../agents/environment-pipeline-map.md)（顶部新增「现役 V2.1/OCI 主链 vs 历史 V1 候选审计链」一眼分清对照表并移除 `artifact_pool.py`）、[`ops/environments/gateway/README.md`](../../ops/environments/gateway/README.md)（移除 `build.sh` 示例，标明退役与 V1 保留边界）与 [`ops/README.md`](../../ops/README.md)。

### 阶段合入条件、混合版本兼容与回滚策略

遵循 [`docs/agents/actions-delivery.md`](../agents/actions-delivery.md#阶段合入条件) 的可独立部署增量要求：

- **持久化 Schema 零迁移**：`src/aiops_diagnostics/gateway/gateway_schema.py` 维持 `VERSION = 4` 零改动，不删表、不改列；`onboarding/drafts.py` 维护的 `environment_tasks` 与 `wizard_jobs` 表结构保持原样。控制面宿主磁盘若仍存在历史 `artifact-pool.json` 文件将被自动忽略，不阻塞进程启动或版本目录读取。
- **保留 V1 候选审计路径**：`environment_tasks`、`task_ssh_runner.py` 与 `ops/environments/gateway/{install.py,probe.py,publication.py,runtime_check.py,task.py,build-installer.sh}` 的既有接口与测试契约维持 100% 兼容，不破坏历史任务只读查看与既有审计用例。
- **受影响组件、混合版本组合与推荐部署顺序**：
  - 本阶段仅涉及 **36 `aiops-dify-edge`**（含 `services/aiops-console/` SPA 与 `services/dify-console-bridge/` 动作白名单）和 **41 控制面 Gateway**；已上线客户机 Gateway 容器、`aiops-dify-web`、Java 执行节点与 `dify-login-proxy` 行为不变，无需联动更新。
  - **推荐部署顺序**：先部署新版 `aiops-dify-edge`（`deploy-edge-image.sh`），再经标准 `cd.yml` 部署新版 `41` 控制面 Gateway。新版前端已彻底移除 `artifact_pool_status` 调用，搭配旧版 `41` Gateway 零报错、零功能退化；若反向先更新 `41` Gateway 而旧版 `aiops-console` 仍在运行，仅在切换窗口内打开自助开通向导刷新池计数时收到明确拒绝，不影响冷装、Day-2 升级、诊断主链及线上业务流量。
- **独立回滚条件**：因 Schema 维持 `VERSION = 4`、无新增配置键且零数据结构变更，控制面 `41` Gateway 与 `36` `aiops-dify-edge` 均可随时按既有不可变制品独立回滚（`41` 制品恢复 / `deploy-edge-image.sh --rollback`），无需修库或人工数据回填。
- **验证与诚实边界**：本阶段自动化验证覆盖后端/同源桥/全量 pytest（临时 `AIOPS_DATA_HOME`）、Ruff、AST 无环与适配器接缝锁、`services/aiops-console` TypeScript/Vitest/Vite 构建、`tests/test_readme_architecture.py`、`policy-gate`、`doc-gc`、`spex spec lint` 与 `conflict-surface`；上述结果证明代码契约、文档与前后端打包正确性，**不替代** `41`/`36`/客户机真实部署后的线上端到端验收，也不宣称业务诊断准确率已获人工验收。

## 备选方案

1. **一并删除 V1 `environment_tasks` 与 `ops/environments/gateway/{install.py,probe.py,publication.py}`**
   - *最强理由*：一次性消除 V1 离线候选链路与 V2.1 OCI 开通链路并存的局面，大幅减少 `onboarding/` 与 `ops/environments/gateway/` 文件数量，让代码库在第一阶段就只剩单一开通范式。
   - *落选原因*：`onboarding/task_ssh_runner.py`、`installation.py`、`validation.py`、`publication.py`、`orchestration.py` 以及 `docs/acceptance/environment-directory.feature` 和 18 个 `tests/gateway/test_environment_*.py` 契约测试均直接依赖 `environment_tasks` 表、`build-installer.sh` 与 `install.py`/`probe.py`/`publication.py`。在尚未完成 V1 候选审计替代验收与独立评审前强行一刀切删除，会成片破坏既有候选审计契约、违反「每个阶段独立可部署且可安全回滚」原则。因此本阶段只清零引用的离线制品池与 4 个孤立脚本，显式标明 V1 保留边界。
2. **继续保留 `artifact_pool_status` 后端接口与 `artifact_pool.py`，仅在前端 UI 隐藏显示**
   - *最强理由*：对旧版前端缓存或潜在脚本调用方零破坏，后端与边缘桥几乎无需改动，短期变更面最小。
   - *落选原因*：ADR-0363 已确立阿里云 ACR OCI 容器镜像为唯一分发路径，控制面离线 wheelhouse 制品池已无任何真实写入与消费路径。继续在 `wizard_dispatch.py`、`self_service_bridge.py` 白名单与 `release_governance.py` 中维护僵尸接口，只会扩大受控管理面审计范围、保留误导性的 `pool_python_minors` 死逻辑并拖累后续发版收敛阶段；且 `artifact_pool_status` 仅服务站内受管控制台而非公开 `/v1/` 契约，应彻底退役并由单测锁死拒绝语义。
3. **不拆解 `aiops-environments.tsx`，维持约 4,400 行单文件直到全部发版阶段完工后再整理**
   - *最强理由*：短期内省去抽离子组件与 props 接口整理的成本，避免纯结构重构引入意外的 React 渲染或交互回归。
   - *落选原因*：将类型定义、格式化工具、「连接配置」表单与「运行与排查」任务历史全部堆在一个 4,400 行组件内，会使后续每个发版收敛阶段都在高耦合巨型文件上叠改，既拉高合并冲突率，又放大无障碍与键盘导航回归风险。在 Stage 1 趁业务行为零变化时按 Tab 边界完成纯拆解，并用既有 `App.test.tsx` + TypeScript 严检 + 生产构建验证 100% 行为等价，是整体风险更低的演进顺序。

## 后果

- **收益**：
  - 控制面、同源桥与独立管理台彻底清除离线 wheelhouse 制品池（`artifact_pool.py`、`artifact_pool_status`、`pool_python_minors`）与 4 个零引用孤立脚本（`build.sh`、`install-worker.sh`、`aiops-site-preflight.service`、`aiops-site-preflight.timer`），受控动作白名单更紧凑，实现与 ADR-0363 OCI 单轨分发一致。
  - `aiops-environments.tsx` 按职责拆分为顶层编排壳与五个零循环依赖子模块（`aiops-environments-types.ts`、`aiops-environments-shared.tsx`、`aiops-environments-onboard-tab.tsx`、`aiops-environments-config-tab.tsx`、`aiops-environments-ops-tab.tsx`），保持既有中文文案、无障碍属性与零 `@langgenius/dify-ui` 约束不变，显著改善后续发版收敛阶段的可维护性。
  - `GLOSSARY.md` 固化四类“发布/发版”的清晰语义边界，`deploy/README.md`、`ops/README.md`、`ops/environments/gateway/README.md` 与 `docs/agents/environment-pipeline-map.md` 与现役 ACR OCI + V2.1 架构事实对齐，消除过时 tarball/systemd/`build.sh` 误导。
- **代价与限制**：
  - 提交 `wizard_action: "artifact_pool_status"` 的旧客户端或手工脚本将被管理面与同源桥明确拒绝；上线时需按「先更 `aiops-dify-edge`、再更 `41` Gateway」顺序滚动以消除窗口期拒绝提示。
  - `build.sh` 与 `install-worker.sh`/`aiops-site-preflight.*` 删除后不再作为受支持的打包或轮询入口；如仅需追溯历史做法，只能从 Git 历史查阅。
  - V1 候选审计链（`environment_tasks`、`task_ssh_runner.py`、`install.py`/`probe.py`/`publication.py`/`build-installer.sh`）在本阶段继续保留，仓库短期内仍存在两层环境编排代码，需依靠 [`docs/agents/environment-pipeline-map.md`](../agents/environment-pipeline-map.md) 顶部对照表与代码审查严禁向 V1 路径追加新生产特性。
