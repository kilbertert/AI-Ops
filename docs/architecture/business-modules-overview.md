# 业务模块现态全景（新工程师一页入口）

> **定位**：面向零背景新工程师的**现态架构与代码入口全景**，帮你用 10 分钟建立全局心智模型。
> 任意环境的**当前运行版本、启用状态与真实线上验收证据**属于时点审计台账，请查 [当前交付索引](../agents/current-delivery-state.md)（源码已合并 ≠ 已部署 ≠ 业务已验收）。

---

## 一、一条不可违背的核心公理：`ScopeContext` 只读边界

AI-Ops 面向公司 C 端用户与 B 端充电运营管家，**全链路严格只读**（严禁退款、补发、重算落库、停充、改单、修改配置、重放消息或重启服务）：

- **身份与数据范围唯一真源**：所有请求在入口经 `identity/caller_auth.py` 解析为不可变 `ScopeContext`（携带租户、主体、站点/本人数据范围与能力来源档 `asserted/derived/unasserted`），请求体与模型输出**永远不得放宽范围**。
- **订单与知识双重重验**：订单可见性由 `identity/order_visibility.py` 与 `identity/query_scope.py` 共用；每轮取数均签发短期受限授权（`DataGrant` / 工具授权令牌），统一经 `execution/turn_guard.py` 的 `TurnGuard` 协议在入口准入、工具调用前后、终态交付与回读时逐次复核（ADR-0384），越权与不存在统一返回 `404`。
- **模型只做理解与表达，不做鉴权与核算**：模型永远不接触数据库凭据、登录令牌或任意 SQL；关键金额、状态码与清分规则全部由确定性代码计算并附带缺口标注。

---

## 二、四项现役纯业务能力与在线真实路径

```mermaid
flowchart LR
  User["公司 C 端 / 管家 App 与后台抽屉"] --> GW["Python Gateway (aiops-gateway)"]
  GW -->|"1. C 端客服 v6"| DifyAgent["Dify 官方 Function Calling Agent"]
  DifyAgent -->|"POST /v1/internal/consumer-data/agent"| GW
  GW -->|"2. 管家诊断"| Node["Java 执行节点 (services/execution-node)"]
  Node -->|"POST /v1/internal/operator-runs/{run_id}/*"| GW
  GW -->|"3. 电池健康 / 4. 运维聚合 & FAQ"| Data["只读 CPMS API / MySQL / TDengine / kb-service"]
  Console["独立管理台 /aiops/* & Dify 客服画布"] -->|"受控治理 /v1/dify/management/*"| GW
```

| 业务能力 | 在线入口与执行路径 | 权威规则与核心模块 |
|---|---|---|
| **1. C 端客服（WF01，仅 `callback_version=6`）** | `POST /v1/assistant/questions`（`platform=consumer`）→ Gateway 冻结正式路由、最近 6 轮已授权历史；按路由引擎走 `engine="dify"`（Dify 官方 Agent 回调 `POST /v1/internal/consumer-data/agent`）或按租户显式启用的 `engine="native"`（中心 `ScopedAgentRunner` 进程内直调 5 类受控资源，预算 8 次）→ 脱敏、URL 白名单闸、先撤权再落 `completed` | 契约：`consumer/agent_contract.py`（`MIN_SERVICEABLE_CALLBACK_VERSION=6`，ADR-0383）、`publication/agent_spec.py`（`aiops-agent-spec/1`，ADR-0385）<br>执行与回读：`consumer/consumer_chat_service.py`、`consumer/consumer_agent.py`、`consumer/consumer_binding.py`、`execution/scoped_agent_runner.py`<br>账单与展示：`consumer/billing.py`、`consumer/presentation.py`、`consumer/consumer_documents.py`<br>知识与媒体：`consumer/knowledge_access.py`、`knowledge/media_service.py` |
| **2. 管家异常排查与清分核验（Operator / CPMS）** | `POST /v1/assistant/questions`（`platform=operator`，支持 AI 抽屉附件与 SSE 增量流）→ Gateway 解析公司 OAuth2 Bearer 与站点范围；按路由引擎走 `engine="node"`（Java 执行节点回调 `/v1/internal/runs/{run_id}/*`）或按租户显式启用的 `engine="native"`（中心 `ScopedAgentRunner` 进程内直调 13 工具，预算 12 轮，远端经签名只读 `RemoteToolExecutor` 取证）→ 脱敏与 `qa_events` 交付 | **AI 唯一权威 SOP**：[`operator/operator_sop.md`](../../src/aiops_diagnostics/operator/operator_sop.md)<br>工具声明唯一真源：`operator/operator_tools.json` + `execution/tool_catalog.py`<br>确定性核算：`data/order_status.py`（状态码 0/1/2/3/5）、`operator/order_billing.py`（4 项车主账单规则）、`operator/order_settlement.py`（6 类商城清分规则与 3 种模式）<br>编排与日志：`operator/operator_cpms.py`、`operator/cpms_task_store.py`、`operator/cpms_proxy.py`、`execution/scoped_agent_runner.py`、`gateway/routers/operator_run_logs.py` |
| **3. 电池充电健康报告（`health-v3`）** | `POST /v1/health-report-jobs` / `GET /v1/health-report-jobs/{job_id}` → 异步作业读取订单与 TDengine/`tsdata` 遥测 → 确定性规则引擎产出评分、缺陷标签与 11 语枪温/SOC/功率曲线 | 执行器：`health/health_job_runner.py`、`health/health_report.py`、`health/rules.py`<br>只读取数：`data/sources.py`、`data/tsdata_source.py`、`tdengine_proxy.py` |
| **4. 运维聚合分析与固定产品入口** | 运维分析（`OPERATIONS_REVIEW` 四卡统计：失败率、设备离线、故障码与受约束说明）；固定已发布 FAQ、快捷动作与首页横幅（不触发大模型，不读订单） | 运维分析：`operator/ops_analysis.py`、`operator/ops_analysis_runner.py`、`operator/ops_analysis_narrative.py`<br>固定内容：`conversation/faq.py`、`conversation/conversation_store.py`、`publication/shortcut_lifecycle.py` |

> **三份 SOP 职责分工**：根层 [`SOP.md`](../../SOP.md) 与 `充电桩问题排查SOP.md` 是**人工 DBA / 二线工程师**的底层排障手册（含 AI 未开放的硬件 `tx_data`、Redis 同步队列与直连 SQL）；现役 AI 智能体的行为与缺口口径**唯一以 [`operator_sop.md`](../../src/aiops_diagnostics/operator/operator_sop.md) 为准**，并由 `tests/operations/test_sop_domain_alignment.py` 机审锁定与代码规则同步。

---

## 三、Dify 受控管理面、独立控制台与持久化边界

依据 [ADR-0376](../adr/0376-deepen-dify-package-into-unidirectional-adapter-ports.md)、[ADR-0377](../adr/0377-invert-console-host-and-move-operator-studio-to-aiops-console.md)、[ADR-0383](../adr/0383-retain-dify-management-plane-and-retire-legacy-callbacks.md)、[ADR-0384](../adr/0384-turn-guard-capability-seam-and-domain-layer-isolation.md)、[ADR-0385](../adr/0385-unified-declarative-agent-spec-and-scoped-agent-runner.md) 与 [ADR-0386](../adr/0386-gateway-dual-role-configuration-profiles.md)，系统长期保留 Dify 作为受控管理与编排平台，并在边缘、领域层、运行引擎与双角色配置四层严守清晰接缝：

- **暴露面唯一登记表**：Dify 与受控管理面可达的 Gateway 端点精确锁定在 [`ops/dify-exposure-registry.md`](../../ops/dify-exposure-registry.md)（现役 **31 条**，由 `tests/dify/test_dify_exposure_registry.py` 强制集合相等），覆盖外接知识检索/清单、工作区解析与双重身份保护的 `/v1/dify/management/*`。
- **双端统一管理入口（`/aiops/*`）**：`services/aiops-console/` 由边缘侧边车 `services/dify-console-bridge/` 同源托管，会话鉴权经 `services/dify-login-proxy/` 直验（与 Dify API 容器故障域隔离）。运营在同一工作台管理环境/租户、原生编辑/预览/直连发布管家端（含远端客户机 SSH 发布），并管理 C 端知识授权、草稿试运行、版本回滚及按需跳转 Dify 客服工作流画布。
- **Gateway 单向适配器接缝与核心领域层零反向依赖**：`src/aiops_diagnostics/dify/` 是纯外部协议适配器与专属表存储，统一经 `DifyWorkspacePort`、`DifyStudioPort`、`DifyChatRuntimePort` 公开门面暴露（`tests/dify/test_dify_adapter_seam.py` 守卫，顶层零 `yaml`/`dotenv`）；10 个核心业务/基础包（`common`、`identity`、`data`、`health`、`conversation`、`knowledge`、`publication`、`consumer`、`operator`、`execution`）对 `onboarding`、`admin` 与控制面路由的反向导入边已按 [ADR-0384](../adr/0384-turn-guard-capability-seam-and-domain-layer-isolation.md) 清零并由 `tests/execution/test_domain_layer_isolation.py` 永久锁定。
- **双角色配置 Profile 与单跳签名只读边缘端点（`AIOPS_GATEWAY_ROLE`）**：按 [ADR-0386](../adr/0386-gateway-dual-role-configuration-profiles.md) 与 [ADR-0387](../adr/0387-customer-edge-signed-remote-tool-endpoint-and-managed-role-units.md)，同一份 `aiops-gateway` 制品经 `GatewayRoleProfile` 明确划分 `compat`（默认兼容档）、`control-plane`（中心控制与 Dify 管理面）与 `customer-edge`（客户边缘最小只读接入面，启动期 fail-closed 断言零中心管理凭据与零模型 API Key），并由受管 OCI/本机 `systemd` 单元默认固化角色；客户边缘同步开放单跳签名只读端点 `POST /v1/internal/remote-tools/execute`（`gateway/remote_tool_endpoint.py`，经四道门禁、全载荷 HMAC-SHA256、`ScopeContext` 信封与 `aiops-tool-ingress.conf` 源 IP 白名单守卫，零改动 Dify 31 条暴露面与 Schema v4，详见 [配置参考](../agents/config-reference.md)）。
- **不可变版本与 SQLite 单点 Schema**：Gateway 全部状态（`agents`、`agent_versions`、`chat_route_bindings`、`agent_runs`、`chat_dify_runs`、`async_jobs`、`qa_events` 等 28 张表）由 `gateway/gateway_schema.py` 单点权威治理（现役 **`VERSION = 4`**，业务查询统一使用 `get_async_job` / `get_ops_analysis_job` / `get_studio_trial_job`，内部运行回调同时提供 `/v1/internal/runs/{run_id}/*` 正名路由与旧路径双兼容）。按 [ADR-0385](../adr/0385-unified-declarative-agent-spec-and-scoped-agent-runner.md)，双端版本快照并存冻结声明式 `AgentSpec`（`snapshot_json["agent_spec"]`），支持按租户/版本显式启用 `engine="native"` 并在任意时刻通过版本恢复秒级回滚至 `engine="dify"` 或 `engine="node"`。发布只追加不可变版本并按 `revision` 乐观锁推进路由指针；撤回标 `retracted` 永不删行；历史 v1–5 消费者快照只读可查，禁止恢复为 `active`（`409 CONSUMER_VERSION_UPGRADE_REQUIRED`）。

---

## 四、下一步阅读导航

| 你想解决的问题 | 直接去看 |
|---|---|
| 查看详细调用时序、失败语义与跨系统契约 | [系统架构](../system-architecture.md)、[词汇表](../../GLOSSARY.md) |
| 核对 41 / 36 / 客户机现网版本、启用范围与真实验收 | [当前交付索引](../agents/current-delivery-state.md)、[环境手册](../agents/env-41-runbook.md) |
| 查找为什么这样设计、哪些备选方案被否决 | [现行 ADR 索引](../adr-index.md) |
| 开始改代码、加文件、跑测试或准备阶段 PR | [AGENTS.md](../../AGENTS.md)、[现行目录规则](repository-layout.md#现行目录规则)、[Actions 交付手册](../agents/actions-delivery.md#阶段合入条件) |
| 查阅环境开通流水线、配置键与外部接口 | [流水线索引](../agents/environment-pipeline-map.md)、[配置参考](../agents/config-reference.md)、[功能测试接口文档](../testing-api-guide.md) |
