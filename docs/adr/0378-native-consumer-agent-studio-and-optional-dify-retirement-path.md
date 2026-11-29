---
status: active
---

# 378. 客户端客服（Consumer）原生执行器、独立表单工作台与 Dify 可选退役路径

日期：2026-11-29
状态：已采纳；完成四阶段架构收敛闭环（P0 [ADR-0375](0375-retire-legacy-dify-publish-routes-and-converge-app-bindings.md) → P1 [ADR-0376](0376-deepen-dify-package-into-unidirectional-adapter-ports.md) → P2 [ADR-0377](0377-invert-console-host-and-move-operator-studio-to-aiops-console.md) → P3 本记录），引入网关进程内受控原生客服执行器（`engine="native"`）与独立控制台原生客服表单工作台，严格保留 `engine="dify"` 无损共存与秒级回滚路径，并确立 `yidong-36` Dify 整栈的可观测退役触发判据。

## 上下文

阶段 P0–P2 已先后完成旧单密钥发布与试运行路由清理（[ADR-0375](0375-retire-legacy-dify-publish-routes-and-converge-app-bindings.md)）、`dify/` 单向三大深模块门面收口（[ADR-0376](0376-deepen-dify-package-into-unidirectional-adapter-ports.md)）以及 `/aiops/*` 故障域解耦与管家端原生工作台迁出（[ADR-0377](0377-invert-console-host-and-move-operator-studio-to-aiops-console.md)）。此时整个平台上只剩下 C 端客服（`consumer_service`）仍在运行时与编辑面依赖 `yidong-36` 上的 Dify。

2026-11-29 跨环境生产宿主机纯只读实证给出了决定性的拓扑事实：

- **`41` `gateway.db`（`user_version=4`）**：2 条活跃 `consumer_service` Dify 路由（v36、v2）**100% 严格符合** `src/aiops_diagnostics/consumer/agent_contract.py` 所强制的 `start:start -> answer:agent -> end:answer` 精确 3 节点 2 连线结构（`function_calling`、`trendpower/consumer_knowledge:0.0.2@*`、`callback_version=6`）；历史 14 节点 WF01 仅存于已替代旧版（v2–v19）与无绑定旧记录。
- **`jiejia` `gateway.db`（`user_version=4`）**：1 条活跃 `consumer_service` Dify 路由（v2，`callback_version=6`），对应 `36` Postgres 应用实测 3 节点 v6。
- **`95` `gateway.db`（`user_version=4`，全部已撤回）**：全部 8 个 C 端快照 100% 为 `callback_version=6` 3 节点结构。
- **`36` Dify Postgres 全库校验**：全部 **19 个 `advanced-chat` 应用共 37 条工作流（含全部已发布与 draft）37/37 = 100% 均为 `start -> answer -> end` 3 节点 2 连线结构，活跃自定义多分支 DAG = 0（0%）**。

同步沉淀确定性离线审计工具 `tools/verification/audit_consumer_dify_topology.py`（配单测 `tests/tooling/test_audit_consumer_dify_topology.py`），支持对 DSL YAML 目录与只读 Gateway SQLite（`agent_versions`）量化分类 `v6_fixed_3node`、`legacy_multinode` 与 `custom_dag`，避免未来凭主观记忆猜测现网拓扑。

既然生产 C 端 100% 运行在一个固定 3 节点的单 Agent 工具循环外壳上，继续强制经由外部 Dify 执行就只剩下纯额外复杂度：跨公网 SSE 往返、`<app_id>.key` 文件分发同步、`chat_data_grants` 短期回调授权折返，以及对 `yidong-36` Dify 宿主的强运行依赖。

## 决定

### 1. 新增网关进程内受控 Function-Calling 原生客服执行器（`engine="native"`）

- 新增 `src/aiops_diagnostics/consumer/consumer_native_runtime.py`，复用 `common/model_request.py` 受控模型出口，在 Gateway 进程内直接执行 Function-Calling 工具循环，调用 `consumer_agent.py` 既有的 5 项只读能力（`knowledge`、`orders`、`status`、`billing`、`support`）。
- **与现役 v6 完全等价的安全与交付不变量**：
  - 正式对话严格限定本人范围（`data_scope.type == "self"`、`not delegated`、有效 `c_user_id`）；试运行严格按显式授权范围；
  - 复用 `consumer_agent.conversation_context`（最多 6 轮已授权有界历史，固定携带 `historical_results_are_not_current=True`）；
  - 单轮最多 `maximum_iterations`（1–8）且总工具调用 `<= 8`（失败同样计入预算）、180s 运行超时、支持实时取消中断；
  - 保持确定性账单/状态原值呈现、脱敏、媒体签名与来源记录，并在交付与回读前复核当前授权与路由版本；
  - **彻底消除跨公网折返**：零 Dify 外呼、零 `<app_id>.key` 文件依赖、零公网 `chat_data_grants` 回调链。
- 贯通 `execution/chat_route_bindings.py`（支持 `engine="native"` 并保留 `"dify"` 与 `"node"`）、`execution/chat_execution.py`、`gateway/consumer_chat_dispatch.py`、`onboarding/remote_app_management.py` 及 `ops/environments/gateway/host_release_agent.py`（支持远端客户机原子发布 `engine="native"` 及秒级恢复历史 `engine="dify"`）。

### 2. 在 `services/aiops-console/` 补齐客户端客服原生表单工作台与 3 条受控管理端点

- **新增 3 条受控管理端点（Gateway `/v1/dify/management/consumer/*` + Bridge `/__aiops/manage` 精确白名单）**，并让 `studio-apps` 为每条受管应用返回 `engine` 字段（`"node" | "native" | "dify"`）：
  1. `POST /v1/dify/management/consumer/studio`（`consumer-studio`）：兼容存量 UUID `app_id` 无缝回读当前指令、开场白、预设问题、选库与能力开关，亦支持按 `(environment, tenant_id)` 零 Dify 初始化 `native-consumer-<env>-<tenant>`。
  2. `POST /v1/dify/management/consumer/publish`（`consumer-studio-publish`）：严格校验 `instruction`（非空且 `<= 16000` 字符）、`1 <= maximum_iterations <= 8`、所选 `knowledge_base_ids` 归属本租户且已显式对客授权、以及 `revision` 乐观锁；直接冻结原生快照写入 `agent_versions` 并原子切换 `chat_route_bindings(engine="native")`（本机或远端 SSH）。
  3. `POST /v1/dify/management/consumer/preview`（`consumer-studio-preview`）：使用未保存表单草稿直跑 `consumer_native_runtime` 试运行（零 Dify 调用），复用既有 `trial-result` 与 `trial-cancel` 轮询和停止。
- 同步更新 [`ops/dify-exposure-registry.md`](../../ops/dify-exposure-registry.md)，在 P2 既有 31 行基础上补齐上述 3 条 `POST` 端点，总计 **34 行**严格满足五列位置契约。
- **前端双端完整原生闭环（`services/aiops-console/src/components/aiops-agent-studio.tsx`）**：
  - 展示引擎徽标（`原生引擎` / `Dify 兼容引擎` 与秒级回滚提示）与环境/租户防呆徽标；
  - 提供客服指令（`instruction`）多行编辑器、开场白（`opening_statement`）与预设问题列表（`suggested_questions`）、最大迭代次数（1–8）、对客知识库授权（`knowledge-access`）与本应用选库勾选联动、业务能力开关（`live_order_status` / `live_billing_record`）；
  - 支持一键发布（远端环境弹 `AlertDialog` 二次确认）、历史版本撤回/恢复（`versions` / `version`）与站内原生预览轮询/取消；对仍持有 UUID `app_id` 的存量应用保留低优先级折叠次级「打开旧画布（兼容）」入口。

### 3. 严格保留 `engine="dify"` 无损共存、零 Dify 可运行与观测触发退役判据

- **双引擎无损共存与秒级回滚**：本阶段**绝不**删除 `engine="dify"` 代码或强切现役 `41`/`jiejia` 线上路由。新旧引擎在 `chat_route_bindings` 上共存：任一租户发布新版即原子切入 `engine="native"`，若出现回答质量或业务偏差，直接在版本列表恢复历史版本即可秒级切回原 `engine="dify"` 不可变快照。
- **全栈 100% 零 Dify 依赖可冷启与运行**：当目标环境未配置任何 `dify_*` 环境变量且路由采用 `node`（管家）+ `native`（客服）时，Gateway 启动、新租户开通（`onboarding/consumer_prep.py` / `wizard_provision.py`）、双端表单编辑、预览、发布与正式问答均可完整运行，不访问任何 Dify 接口（由专项集成测试永久锁定）。
- **Schema 守恒**：`src/aiops_diagnostics/gateway/gateway_schema.py` 跨 P0–P3 全程保持 `VERSION = 4` 零改动，不删表、不改列。
- **`yidong-36` Dify 整栈彻底下线的观测触发判据（不借本阶段盲拆线上运行面）**：
  Dify 现已退居可选历史 C 端兼容子组件；未来另立清理 PR 及运维下线 `yidong-36` Dify 容器组须**同时满足全部四条可观测判据**：
  1. 全量生产与受管客户环境（`41`、`jiejia` 及后续环境）活跃 `chat_route_bindings` 中 `engine="dify"` 行数归 **0**，且稳定通过业务灰度观察窗无回滚；
  2. `tools/verification/audit_consumer_dify_topology.py` 复核确认零活跃自定义多分支工作流；
  3. `yidong-36` Nginx 与 Dify Service API 连续 14–30 天只读访问日志实测外部 C 端调用与运营画布编辑流量均为 **0**；
  4. 发布负责人与业务方书面确认不再需要一键回切 `engine="dify"` 后，再另立 ADR 清理 Dify 上游容器、剩余 14 个 Web 补丁与 `dify/` 历史兼容层（`aiops-dify-edge` 可继续独立托管 `/aiops/*` 与 `login-proxy`）。

### 4. 阶段合入条件、混合版本兼容与部署顺序（遵循 [`docs/agents/actions-delivery.md`](../agents/actions-delivery.md#阶段合入条件)）

- **受影响组件**：控制面与客户机 Gateway（含远端 `host_release_agent.py`）、`36` 边缘镜像 `aiops-dify-edge`（`console-bridge` + `aiops-console` SPA）。
- **推荐分步部署顺序**：
  1. 先按标准 CD 发布新版控制面与客户机 Gateway（同步远端 `host_release_agent.py`）：现有 `engine="dify"` 绑定继续零感知运行，同时新端点 `/v1/dify/management/consumer/{studio,publish,preview}` 与 `engine="native"` 就绪。
  2. 再滚动升级 `aiops-dify-edge`（发布 `services/aiops-console/` 新版客服原生表单工作台与桥动作白名单）。
  3. 按租户逐个在 `/aiops/studio` 预览验证后发布切入 `engine="native"`，保留原历史版随时秒级回滚。
- **验收边界**：全量确定性 CI、P1 接缝锁、零 Dify 集成测试、34 条暴露表集合相等、独立前端 Vitest/构建与临时数据根 `verify-aiops-gateway` 可证明架构与契约闭环；**不替代**真实宿主机部署后的线上灰度与业务回答准确率验收。

## 备选方案

1. **在本阶段直接删掉 `engine="dify"` 代码、14 个 Web 补丁并同步下线 `yidong-36` Dify 容器（一步到位一刀切）**：
   - *最强理由*：立即彻底清空 `dify/` 25 个历史兼容模块与整套 Dify 运维面，仓库和生产拓扑一步达到终态极简，省去双引擎共存期的维护成本。
   - *落选原因*：强制把现网 `41` 与 `jiejia` 已验收的 C 端线上流量一次性切至新执行器并截断秒级回滚路径，放大生产质量与可用性风险，直接违背 `actions-delivery.md` 的渐进交付与可恢复准则；以 `engine="native"` / `"dify"` 无损共存先完成租户灰度与观察窗，待 36 实测零流量后再另立清理 PR 才是零风险退场路径。
2. **将 C 端客服执行器迁入客户机 Java Execution Node（与管家端统一为一个 Java 执行引擎）**：
   - *最强理由*：在运行时层把管家与客服彻底收敛到唯一的 Java 执行节点，不再同时维护 Python 进程内模型循环与 Java 节点两套执行代码。
   - *落选原因*：C 端客服 5 项只读工具（`knowledge`/`orders`/`status`/`billing`/`support`）与本人会话上下文均原生位于 Python Gateway（`consumer_agent.py`），若塞入 Java Node 仍需把每项取数跨进程/跨网回调回 Gateway，且会迫使轻量客户环境强绑 JVM 节点部署拓扑；在网关进程内复用 `common/model_request.py` 直调 `consumer_agent.py` 延迟更低、无跨进程授权令牌暴露、运维面最轻。
3. **永久保留 Dify 作为 C 端画布与执行运行时，仅在 `/aiops/*` 提供只读卡片与外链**：
   - *最强理由*：零新运行时代码改动，直接沿用既有 Chatflow 与插件机制。
   - *落选原因*：实证 37/37 条 C 端工作流 100% 只是固定 3 节点单 Agent 壳，却让每轮客服对话持续承担跨公网折返、`<app_id>.key` 同步、`chat_data_grants` 回调暴露、Dify 1.17.1 升级维护与单点宿主故障成本；随着管家端已迁出，继续为单一固定模板长期绑定外部重型编排栈得不偿失。

## 后果

- **收益（一阶 / 二阶 / 三阶影响）**：
  - **一阶（执行链与产品体验）**：C 端单轮对话在 Gateway 进程内直连模型与 `consumer_agent.py`，彻底消除跨公网折返、`<app_id>.key` 文件与 `chat_data_grants` 回调链；运营在 `/aiops/studio` 一站式完成管家与客服双端的提示词、知识授权/选库、能力开关、站内预览、发布与历史回滚。
  - **二阶（零 Dify 依赖冷启与故障域收口）**：新环境与已完成切换的环境可 **100% 零 Dify 依赖冷启、开户、管理与运行**（不配置任何 `dify_*` 环境变量即可完整运转），显著降低客户机接入与日常运维复杂度。
  - **三阶（可验证退场路径）**：P0–P3 四阶段完整收口（旧路由退役 → 深模块接缝锁定 → 控制台主客反转与管家迁出 → 客服原生化与双引擎共存），后续达成四条可观测判据即可无痛退役 `yidong-36` Dify 整栈。
- **代价与限制**：
  - **双引擎共存维护期**：在满足四条退役判据并执行清理 PR 之前，仓库仍需同时维护 `engine="native"` 与 `engine="dify"` 两条 C 端执行分支及回归测试；`ops/dify-exposure-registry.md` 暂扩至 34 行（全部落在双重鉴权 `/v1/dify/management/*` 下）。
  - **网关进程模型调用预算与灰度复核**：`engine="native"` 在网关进程内通过 `common/model_request.py` 发起受控多轮模型调用，租户切流期间需观察网关模型出口配额、180s 超时与并发负载；自动化测试绿灯不等于业务回答准确率验收，仍须经真实灰度复核。
  - **刻意不支持任意多分支自定义 DAG**：原生表单工作台严格围绕实证 3 节点单 Agent 模型设计；未来如确有复杂多分支可视化编排诉求，应按独立需求评审，而非重新引入高耦合外部壳层。
