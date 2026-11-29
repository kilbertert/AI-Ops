---
status: active
---

# 385. 保留 Dify 管理面下的双端统一声明式 `AgentSpec` 与中心受控原生 `ScopedAgentRunner`

日期：2026-11-29
状态：已采纳；承接 [ADR-0376](0376-deepen-dify-package-into-unidirectional-adapter-ports.md)、[ADR-0377](0377-invert-console-host-and-move-operator-studio-to-aiops-console.md)、[ADR-0383](0383-retain-dify-management-plane-and-retire-legacy-callbacks.md) 与 [ADR-0384](0384-turn-guard-capability-seam-and-domain-layer-isolation.md)，落地「保留 Dify 受控管理面 + 分阶段运行时简化」总纲的**阶段 P3**：在**零 DDL 改动**与**保留现役 31 条 Dify 管理/知识暴露面**前提下，建立双端统一的声明式版本契约 `AgentSpec`（`aiops-agent-spec/1`）与中心受控原生工具循环引擎 `ScopedAgentRunner`，以 `engine="native"` 按租户/版本显式启用，与现役 `engine="dify"`、`engine="node"` 平行共存并支持秒级回滚。

## 上下文

完成 P1（[ADR-0383](0383-retain-dify-management-plane-and-retire-legacy-callbacks.md)）认知收敛与 C 端 v1–5 退役、P2（[ADR-0384](0384-turn-guard-capability-seam-and-domain-layer-isolation.md)）`TurnGuard` 统一守卫与 10 核心包零 `onboarding` 隔离之后，现役两条聊天执行路径仍各自绑定外部重型运行态：

1. **C 端 `engine="dify"` 存在 5 跳回旋镖调用链**：请求进入 Gateway → 签发短期 `DataGrant` → 调远端 Dify Chatflow API → Dify 调模型与插件 → 插件经公网/内网回呼 Gateway `/v1/internal/consumer-data/agent` → Gateway 鉴权取数再回传 Dify → Dify 回传 Gateway 渲染交付。任何一次工具调用都要横跨 2 个独立进程与多次网络序列化，且取消/超预算/撤权依赖跨进程中断。
2. **管家端 `engine="node"` 需维护独立的 Java 执行节点与二次模型复核开销**：本地 `41` 环境请求经 Gateway → Snail 编排平台 → Java 执行节点 → 多次回调 Gateway `/v1/internal/operator-runs/{run_id}/*` → Gateway 代理取数再回传节点 → 节点终局回传后再起一次模型语义复核。对于与 Gateway 同主机/同信任域的环境，5 跳代理链路增加排障面与时延，但又不能破坏「客户机数据库凭据永不上交中心控制面、模型 API Key 永不离开中心控制面」的跨主机安全边界。
3. **双端版本契约割裂**：C 端依赖 Dify 导出图的 `workflow` + `consumer_service`，管家端依赖 `node_manifest`（`operator-agent/1`），两套格式缺乏统一的声明式快照契约，导致管理面编排体验与运行时执行模型紧耦合。

同时必须严守四条不可逾越的前提不变量：
- **保留 Dify 唯一受控管理与知识面**：运营继续在 Dify Studio / `/aiops/*` 编辑提示词、选择模型、授权知识库并触发试运行/发版，[`ops/dify-exposure-registry.md`](../../ops/dify-exposure-registry.md) 精确维持现役 **31 条**零改动，`dify/` 适配器接缝与 `python3 -S` 零依赖导入保持不变；
- **SQLite Schema 零改动**：`src/aiops_diagnostics/gateway/gateway_schema.py` 维持 `VERSION = 4` 零改动；
- **合入与启用分离 + 秒级回滚**：现役 `engine="dify"` 与 `engine="node"` 绑定路径行为 100% 不变，`engine="native"` 按租户/版本显式启用，随时可通过既有版本恢复秒级切回 `dify` / `node`；
- **零新增重型第三方依赖、严格单向无环**：模型工具循环基于既有 `common/bounded_http.py` 标准库实现，10 个核心业务/基础包继续满足 `tests/execution/test_domain_layer_isolation.py` 0 违规与 `tests/test_readme_architecture.py` 全包严格无环。

## 决定

### 1. 双端统一声明式契约 `AgentSpec` 与 Dify DSL 编译（`publication/agent_spec.py`、`publication/dify_dsl_sync.py`）

- 新增纯数据契约模块 `src/aiops_diagnostics/publication/agent_spec.py`，定义不可变冻结结构 `AgentSpec`（`schema="aiops-agent-spec/1"`）：
  - `entry in {"consumer", "operator"}`、`system_prompt`、`model`、`allowed_tools: tuple[str, ...]`、`knowledge_base_ids: tuple[str, ...]`、`opening_statement`、`suggested_questions`、`max_steps`（C 端上限 `8`、管家上限 `12`）、`live_order_status`、`live_billing_record`，以及可选 `model_options`、`output_contract`、`content_snapshot`、`source_digest`；
  - 严格按 `entry` 校验工具白名单：`entry == "consumer"` 只允许 5 项 C 端只读工具（`knowledge`/`orders`/`status`/`billing`/`support`），`entry == "operator"` 只允许复用 `operator/operator_tools.py` 唯一声明（`operator_tools.json`）的 13 项 CPMS/时序/计费/清分只读工具，禁止跨端越界与重复声明；
  - 提供规范 JSON 序列化/反序列化（`to_dict` / `from_dict`）、确定性 SHA-256 指纹（`fingerprint()`）与版本快照读写辅助（`embed_in_snapshot` / `extract_from_snapshot`），直接存入既有 `agent_versions.snapshot_json["agent_spec"]`（零 DDL 改动）。
- 扩展 `src/aiops_diagnostics/publication/dify_dsl_sync.py`：
  - 新增 `compile_dsl_to_agent_spec(dsl_text, *, entry, ...)`，支持从 Dify 导出的 C 端 v6 Agent Chatflow DSL 与管家端 Chat/Agent-Chat DSL 直接编译生成 `AgentSpec`；
  - `sync_workflow_from_dify` 在冻结 `agent_versions.snapshot_json` 时同步并存写入 `"agent_spec"`（同时完整保留旧 `workflow`/`consumer_service` 字段，确保 `engine="dify"` 执行与版本回滚零退化）；
  - `execution/node_publication.py` 在冻结管家 `node_manifest` 版本时亦同步并存写入 `"agent_spec"`，使同一历史版本既可运行在 `engine="node"` 亦可无缝切至 `engine="native"`。

### 2. 标准库模型工具循环原语（`common/model_request.py`）

- 完整保留既有 `structured_request`（零回归），在 `src/aiops_diagnostics/common/model_request.py` 新增：
  - 冻结数据类 `ToolCall(id, name, arguments_json)` 与 `ModelTurnResult(content, tool_calls, finish_reason, usage)`；
  - `chat_tool_step(*, provider, api_key, messages, tools, model=None, max_output_tokens=2048, temperature=None, reasoning_effort=None, timeout=60.0, on_delta=None, cancel_check=None) -> ModelTurnResult`（同时导出别名 `tool_turn_request`）；
  - 基于既有 `common/bounded_http.py`（纯标准库 `urllib.request`，不新增第三方重依赖），双向兼容 `provider.wire_api in {"chat", "responses"}`（直接对接既有 `services/model-proxy` `/v1/chat/completions` 与 OpenAI Responses `/responses`），支持 OpenAI 风格 `tools`/`tool_calls`、流式 SSE 增量文本回调 `on_delta`（直推 `qa_events` `message_delta`）与逐帧 `cancel_check` 中断；所有传输/鉴权/额度/解析异常统一经既有 `_unavailable` 映射为受限 `ModelRequestError`，绝不泄漏上游正文或模型 API Key。

### 3. 统一受控工具目录、零 DDL 原生运行账本与中心原生 `ScopedAgentRunner`

- **统一工具目录（`src/aiops_diagnostics/execution/tool_catalog.py`）**：
  - 将 C 端 5 项只读工具与管家端 13 项只读工具（直接读取 `operator/operator_tools.py`，零重复声明）封装为统一 `ScopedToolDefinition` 与 OpenAI Function Calling schema 生成器；按 `entry` 与 `applies_to` 严格隔离双端边界，C 端绝不可触达任何管家工具。
- **零 DDL 复用 `agent_runs`（`src/aiops_diagnostics/execution/agent_runs.py`）**：
  - 新增 `AgentRunStore.issue_native(...)`：写入既有 `agent_runs` 表（`expected_node_id="native-inproc"`, `actual_node_id="native-inproc"`, `node_build="native"`, `exec_config_state="matched"`, `observed_agent_version=expected_agent_version`, `state="running"`），零 DDL 复用全部 `agent_runs` 追踪、`trace_json`、`tool_summaries_json` 与 `/v1/dify/management/run-logs` 回读（`operator_run_logs.py` 对 `node_build == "native"` 投影 `source="native"`，Java 节点维持 `source="java"`）。
- **中心受控原生运行器（`src/aiops_diagnostics/execution/scoped_agent_runner.py`）**：
  - **严格分层无环**：`scoped_agent_runner.py` 位于 `execution/`，零导入 `onboarding`、`admin`、`gateway.{routers,gateway_api}`、`consumer` 与 `operator`；具体业务工具执行与渲染通过 `ScopedToolExecutor` / `AnswerRenderer` Protocol 由 `gateway/native_agent_runtime.py` 装配注入；
  - **`TurnGuard` 全程三点护航（防 TOCTOU）**：轮次启动前、每次模型请求前、每次工具调用前与调用后、终局交付前均执行 `cancel_check()`、`guard.verify_active(runtime)` 以及对象权限复核（`guard.authorize_order` / `guard.authorize_knowledge` / `guard.authorize_evidence`），完整保留 ADR-0176 原提问子串与候选单号守卫；
  - **严格有界预算**：C 端最多 **8 次**工具调用、管家端最多 **12 轮**模型迭代；超预算时诚实拒绝且不编造未核实事实；
  - **Responses API 推理输出预算对齐（`v1.46.1` 灰度实测修订）**：按 OpenAI Responses API 规范，`/v1/responses` 将推理 token 与可见输出合并计入 `max_output_tokens`（`41` 实测 `deepseek-v4-flash` 510 字结算回答消耗 `1973` output tokens）。为避免历史 Dify `/v1/chat/completions` 工作流遗留的可见输出上限（如 `max_tokens=1000`）或旧默认 `2048` 触发 `MODEL_OUTPUT_TRUNCATED`，`ScopedAgentRunner` 将缺省上限设为 `DEFAULT_MAX_OUTPUT_TOKENS = 8192`，并在 `provider.wire_api == "responses"` 时施加 `MIN_RESPONSES_MAX_OUTPUT_TOKENS = 8192` 下限（高于下限的显式配置与 `wire_api == "chat"` 的显式 `max_tokens` 仍原样透传）；
  - **消除 5 跳代理与二次模型审查，保留确定性核算与归属校验**：本地环境（如 `41`）进程内直调 C 端 `consumer_agent._query` 与管家端 `operator_cpms.execute_operator_tool`（复用 `cpms_proxy.proxy_inner` 与确定性 `order_billing.verify` / `order_settlement.verify` / `order_analysis`），交付前执行确定性订单/站名归属与凭据脱敏检查，免去多余的二次模型审查；
  - **跨主机安全边界（`RemoteToolExecutor` / `RemoteToolClient` Protocol + `SignedRemoteToolExecutor`）**：远端客户环境通过单一受控签名只读接口抽象（HMAC 签名 + 绑定租户/环境/主体指纹 + 有界只读响应投影）取证；**模型 API Key 永不离开中心控制面，客户机数据库与 CPMS 凭据永不上交中心面**；
  - **同构事件流与响应**：实时向既有 `qa_events`（`assistant_qa_events` 表）写入 `run_started`、`step_started`、`step_finished`、`message_delta`、`citations`、`message_done` / `run_failed` / `run_cancelled`，输出与既有前端/抽屉 100% 同构的 `blocks` + `citations` + 签名媒体响应。

### 4. 网关路由、撤回收敛与受管试运行无损接入 `engine="native"`

- **路由绑定扩展（`execution/chat_route_bindings.py`、`execution/chat_execution.py`、`publication/route_advancement.py`）**：
  - 增设 `ENGINE_NATIVE = "native"`、`NATIVE_RUN_PREFIX = "native-agent:"` 与 `ChatBinding.agent_spec`；
  - `_bindings_from_store` / `binding_for_version` / `_validate_binding` 对 `engine == "native"` 校验 `snapshot["agent_spec"]`，不要求 `workflow_key_file` 或 `node_config_file`；`advance_route_binding(..., engine="native")` 跳过 Dify `workflow_id`/`workflow_key_ref` 强制要求并复用既有 CAS `revision` 锁。
- **网关派发、回读守卫与撤回收敛（`gateway/native_agent_runtime.py`、`gateway/chat_job_runner.py`、`gateway/gateway_runtime.py`、`gateway/routers/assistant.py`、`gateway/consumer_chat_dispatch.py`、`gateway/routers/dify_management.py`、`onboarding/managed_apps.py`）**：
  - `assistant.py` 对 `binding.engine == "native"` 分派至 `execute_native_agent_qa`，现役 `engine == "dify"` 与 `engine == "node"` 路径 100% 不变；
  - `consumer_chat_dispatch.py` 新增 `_require_current_native_agent_qa` 覆盖原生 QA 的 `agent_runs` 快照一致性、`deliverable(run)` TTL 窗、路由撤回 `410` 与 `TurnGuard` 二次核权；
  - `chat_job_runner.py:settle_retracted_runs` 覆盖 `engine in {"node", "native"}`，原子吊销在飞 `agent_runs`、触发取消事件并补发 `run_cancelled`；
  - `dify_management.py:_backfill_knowledge_grants` 兼容 `route.engine in {"dify", "native"}`；`managed_apps.py:_channel_observed` 与 `change_version` 覆盖原生路由的接入观测、撤回收敛与版本恢复（含 `native` ↔ `dify`/`node` 秒级回滚）；
  - 受管草稿试运行支持将 `AgentSpec` 草稿经 `StudioTrialTurnGuard` + `ScopedAgentRunner` 直接试运行，不推进正式版本。

### 5. 阶段合入条件、混合版本兼容与秒级回滚（遵循 [`docs/agents/actions-delivery.md`](../agents/actions-delivery.md#阶段合入条件)）

- **对外契约、Dify 暴露面与 Schema 守恒**：
  - [`ops/dify-exposure-registry.md`](../../ops/dify-exposure-registry.md) 精确维持 **31 条**零改动；
  - `src/aiops_diagnostics/gateway/gateway_schema.py` 维持 `VERSION = 4` 零改动；
  - `src/aiops_diagnostics/dify/`、`services/dify-console-bridge/`、`services/dify-login-proxy/`、`services/execution-node/` 与 `services/aiops-console/` 均保持向后兼容，`python3 -S` 零依赖边缘导入全绿。
- **合入与启用分离 & 混合版本上线顺序**：
  - 本阶段合入 `main` 后默认不改写任何现网路由行，所有存量 `engine="dify"` / `engine="node"` 租户零感知继续按原引擎运行；
  - 启用 `engine="native"` 需按单租户显式推进目标路由绑定（且中心控制面已配置 `AgentSettings` 模型 provider 与私有 API Key 槽位）；远端客户环境在部署单跳只读执行端点前不得切至 `native` 远端模式。
- **秒级回滚策略**：
  - **租户级秒级回滚**：通过 `/v1/dify/management/version` 将该租户路由恢复至任一历史 `dify`/`node` 版本（或将 `chat_route_bindings.engine` 切回既有版本快照），路由指针按 `revision` CAS 即时生效，同时 `settle_retracted_runs` 自动收敛在飞 `native` 任务，全程无需重启或 DDL 回退；
  - **制品级回滚**：零 DDL 不代表 P2 支持 `engine="native"`。尚未启用原生绑定时，可将 Gateway 制品回退至 P2 合并提交（`c9cfea82`）。若已启用，先在 P3 仍运行时，通过受控版本管理将所有受影响的生效 `native` 绑定恢复到各自兼容的 `dify` / `node` 版本；核验目标环境不再有生效的 `native` 绑定，再回退 Gateway 制品并验证路由与执行。不能完成绑定恢复时，不要直接回退到 P2。
- **验收边界**：
  - 本阶段自动化门禁覆盖 Ruff、`compileall`、`conflict-surface`、`doc_impact`、`python3 -S` 边缘导入、全包零环锁、10 核心包隔离锁、31 条暴露面锁、`AgentSpec`/`ScopedAgentRunner` Bitter-Double 单测与集成测试、全量 pytest（`>= 4000` passed、`<= 10` skipped）、`verify-aiops-gateway` 临时数据根实跑与 `uv build`；
  - **诚实声明本地边界**：上述本地门禁可证明 API 契约、鉴权与 `TurnGuard` 边界、`ScopedAgentRunner` 工具循环与状态机、SSE 事件流与秒级回滚，**不能**替代真实远端大模型推理、真实生产 CPMS/RAGFlow 联调或真实故障诊断业务准确率验收。

## 备选方案

1. **引入 LangGraph / PydanticAI / OpenAI Agents SDK 等第三方 Python Agent 框架实现 `ScopedAgentRunner`**：
   - *最强理由*：开箱提供多步工具循环、流式解析与结构化回调，初期样板代码更少。
   - *落选原因*：会引入重型传递依赖树、扩大供应链与 `uv.lock` 升级面，且外部框架的黑盒状态机难以在每次模型请求前、工具调用前后、证据交付前强制插入 `TurnGuard` 防 TOCTOU 复核与 ADR-0176 原提问守卫；基于既有 `common/bounded_http.py` 的约 200–400 行标准库循环更透明、零依赖膨胀且安全不变量完全可控。
2. **彻底删除 Dify 管理面并重写全套自建 C 端工作流画布与知识库后台**：
   - *最强理由*：远期彻底移除 Dify 容器栈，只剩单一进程。
   - *落选原因*：违背 [ADR-0383](0383-retain-dify-management-plane-and-retire-legacy-callbacks.md) 确立的「保留 Dify 管理面 + 简化运行态」总纲，且重造工作区隔离、知识同步与客服画布的工程代价极高；通过 `dify_dsl_sync` 把 Dify 草稿编译为 `AgentSpec`，既零成本保留运营现有操作面，又在运行态实现双端收敛。
3. **修改 SQLite Schema（升至 VERSION = 5）新增 `agent_specs` 与 `native_runs` 独立表**：
   - *最强理由*：原生运行与声明式规格在关系表层面独立建模，字段一目了然。
   - *落选原因*：违反本系列零 DDL 改动与秒级回滚前提，升级与回滚都会触发跨版本数据库迁移风险；而既有 `agent_versions.snapshot_json`、`chat_route_bindings.engine`（`TEXT NOT NULL`）、`agent_runs` 与 `assistant_qa_events` 已完整具备版本冻结、路由指针、轨迹/摘要与 SSE 事件流所需的全部列，零 DDL 复用即可无缝对接 `/v1/dify/management/run-logs` 与现有抽屉。
4. **在 `execution/scoped_agent_runner.py` 内直接导入 `consumer/` 与 `operator/` 实现工具执行，省去 `ScopedToolExecutor` Protocol**：
   - *最强理由*：减少一层 Protocol 装配代码，调用链直接可见。
   - *落选原因*：会让 `execution/` 反向耦合具体业务实现（并与 `consumer`/`operator` 已导入 `execution` 的边形成模块循环，触犯 `test_readme_architecture.py` 零环锁），同时也无法在远端客户机场景无缝替换为单跳签名只读 `RemoteToolExecutor`；通过 `ScopedToolExecutor` Protocol 在 `gateway/native_agent_runtime.py` 装配，既守住严格单向 DAG，又天然统一本地直调与远端代理两种部署形态。

## 后果

- **收益**：
  - **双端运行态统一收敛**：C 端 5 工具与管家端 13 工具共用同一声明式 `AgentSpec` 与同一 `ScopedAgentRunner` 引擎，共享 `TurnGuard` 三点守卫、有界预算（8 / 12）、实时 `qa_events` SSE 流与 `agent_runs` 运行日志投影。
  - **本地零 5 跳回旋镖 + 跨主机凭据零越界**：本地环境进程内直调受控工具与确定性核算器（`order_billing.verify` / `order_settlement.verify` / `order_analysis`），消除多余 HTTP 往返与二次模型审查；远端环境通过 `RemoteToolExecutor` 单跳签名只读抽象保持模型 Key 留中心、客户 DB 凭据留客户机。
  - **零 DDL、零 Dify 暴露面漂移、秒级回滚**：31 条 Dify 暴露面与 Schema v4 零改动，现役 `dify`/`node` 租户 100% 无感，按租户显式切入 `engine="native"` 并可随时经版本恢复秒级回退。
- **代价与限制**：
  - 过渡期内网关需同时维护 `dify`、`node`、`native` 三种路由引擎派发与回读守卫（直到后续阶段 P4 完成真实环境灰度切换与旧执行器清退评估）。
  - 远端客户机单跳只读服务端端点（消费 `SignedRemoteToolExecutor` 签名请求的客户侧受控入口）将在后续远端部署阶段随客户机 Gateway 版本成套上线；本阶段先行锁定中心侧 `RemoteToolClient` / `SignedRemoteToolExecutor` 协议接缝与签名校验契约。
  - 启用 `engine="native"` 的租户需在中心控制面配置可用 `AgentSettings` 模型 provider 与私有 API Key 槽位，且其真实验收需在真实模型与目标测试环境（如 `41`）中独立补验。
