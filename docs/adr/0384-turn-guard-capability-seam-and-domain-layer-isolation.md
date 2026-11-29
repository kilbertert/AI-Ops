---
status: active
---

# 384. 引入 `TurnGuard` 统一轮次能力接缝、10 核心包零 `onboarding` 隔离与内部语义正名

日期：2026-11-29
状态：已采纳；承接 [ADR-0339](0339-onboarding-convergence-zero-cycles-and-cli-split.md)、[ADR-0376](0376-deepen-dify-package-into-unidirectional-adapter-ports.md) 与 [ADR-0383](0383-retain-dify-management-plane-and-retire-legacy-callbacks.md)，落地「保留 Dify 受控管理面 + 分阶段运行时简化」总纲的**阶段 P2**：建立 `TurnGuard` 统一轮次能力守卫深模块、将 10 个核心业务/基础包对 `onboarding`/`admin`/`gateway.{routers, gateway_api}` 的反向依赖彻底清零并加锁，以及在零破坏混合版本兼容前提下完成 `GatewayStore` 与 `internal_callbacks` 语义正名。

## 上下文

阶段 P1（ADR-0383）完成认知入口重构、三份 SOP 对齐与 C 端 v1–5 历史代码退役后，对 `src/aiops_diagnostics/` 10 个核心业务与基础包（`common`、`identity`、`data`、`health`、`conversation`、`knowledge`、`publication`、`consumer`、`operator`、`execution`）做全量 AST 依赖与安全路径扫描，暴露出三类阻碍 P3 原生运行器（`AgentSpec` + `ScopedAgentRunner`）落地的结构性债务：

1. **10 个核心业务/基础包存在 15 条反向依赖指向编排控制面 `onboarding/`**：
   - `identity/caller_auth.py`、`consumer/{consumer_agent,consumer_binding,consumer_tool_grants,knowledge_access}.py`、`operator/cpms_task_store.py` 与 `execution/node_publication.py` 直接导入 `onboarding.registry`（`EnvironmentRegistry`、`RegistryError`、`for_settings`、`require_registered`）与 `onboarding.business_environments`；
   - `knowledge/delegated_knowledge_client.py` 仅为防 JSON 重复键反向导入 `onboarding.registry._unique_object`；
   - `knowledge/media_service.py` 在 3 处直接导入 `onboarding.candidate_knowledge` 硬编码处理 `dify-candidate:` 媒体前缀；
   - `execution/chat_execution.py` 与 `execution/node_publication.py` 在 3 处反向导入 `onboarding.self_service_config.profiles`。
   - 虽然 ADR-0339 已保证全包无环，但「核心领域包依赖上线编排包 `onboarding/`」导致领域逻辑无法独立理解、独立测试或独立演进。
2. **线上正式轮次、管理台 Studio 试运行与停用候选试运行的权限守卫与特判散落多处**：
   - `consumer/consumer_agent.py`（6 处）与 `consumer/consumer_trial.py`（4 处）充斥 `if trial is not None and trial.candidate is not None:` 条件分支与内联 `valid()` 闭包，把「停用候选环境的远程/本地租约逻辑」直接揉进 C 端主业务路径；
   - `gateway/routers/internal_callbacks.py` 直接导入 `onboarding.{candidate_knowledge, candidate_trial}` 硬编码 `ckx_` / `ect_` 令牌前缀分支。
   - 若直接在此基础上叠加 P3 原生 `ScopedAgentRunner`，三种执行态的安全守卫（入口准入、工具调用前后防 TOCTOU 复核、证据交付与回读复核）会被再次复制一份，放大越权/撤权漂移风险。
3. **持久层查询方法与内部回调路径存在历史「语义寄生」**：
   - ADR-0340 已将 SQLite 表 `standard_diagnoses` 原子重命名为 `async_jobs`（Schema v4），但 `GatewayStore` 上层仍沿用旧方法名 `get_standard_diagnosis()` 承载运维分析（`an_`）与管理台/候选试运行（`tr_`）查询，误导新工程师；
   - `gateway/routers/internal_callbacks.py` 中管家与通用执行节点的多条运行态回调仍寄生在历史 `/v1/internal/charging-status/execution-config/{run_id}` 与 `/v1/internal/operator-runs/{run_id}/*` 路径下，但现役 Java 执行节点仍在生产调用旧路径，不能破坏式直接删改。

## 决定

### 1. 建立深模块 `src/aiops_diagnostics/execution/turn_guard.py`（`TurnGuard` 统一能力守卫接缝）

- 在 `execution/turn_guard.py`（零 `onboarding` 依赖、零 `consumer` 依赖）定义结构化 `@runtime_checkable` `TurnGuard(Protocol)`，将异步长任务与受控工具回调的**三点生命周期安全不变量**收口为单一契约：
  1. **入口与路由活性**：`verify_tenant_admission(runtime)`、`verify_binding_current(runtime)`、`verify_active(runtime)`、`verify_current(settings)`；
  2. **工具调用前后双向守卫（防 TOCTOU 撤权窗口）**：`verify_callback_active(runtime, *, run, grant, grants, binding_identity)`（严格保真既有检查顺序：租户登记准入 → 一次性凭据与运行态存活 → 绑定/源路由不变 → 绑定摘要一致）、`validate_tool_request(run, resource, order_no)`、`authorize_order(runtime, order_no)`、`authorize_knowledge(runtime)`、`read_knowledge(...)`、`read_order_data(...)`；
  3. **交付、回读与清理**：`authorize_evidence(runtime, context, *, referenced_orders, used_knowledge)`、`read_job(runtime, job_id)`、`prepare_temp_app(...)`、`close()`。
- **三种实现严格按分层归位**：
  - `LiveTurnGuard`（`execution/turn_guard.py`）：线上正式 C 端轮次守卫，核验 `require_registered`、`consumer_chatflow_enabled`、已发布绑定与本机订单/知识权限，`read_job` 读 `assistant_questions`；
  - `StudioTrialTurnGuard`（`execution/turn_guard.py`）：管理台与 Dify Studio 草稿/路由预览守卫，拒绝 `orders` 列表并锁定预览选中订单，核验受管草稿行或正式路由 `revision` 未变，`read_job` 读 `get_studio_trial_job`；
  - `CandidateTurnGuard`（**留在 `onboarding/consumer_trial.py`**，经 `ConsumerTrial(guard=...)` 构造注入下游）：封装 `RemoteCandidate` / `LocalConsumer` 候选租约，按设计跳过本机 `require_registered`、强制要求候选试运行存在 `calls` 工具执行证据、以确定性 `uuid5(IMPORT_NAMESPACE, ...)` 创建临时应用并保持 `enable_site=False`，`finally` 无条件 `close()`。
- 重构 `consumer/consumer_agent.py`、`consumer/consumer_trial.py` 与 `consumer/consumer_chat_service.py` 全部经 `TurnGuard` 驱动，彻底清除 `consumer/` 内的 `trial.candidate` 属性特判与重复手写 `valid()` 守卫。

### 2. 斩断 10 核心业务/基础包全部 15 条反向依赖至 0，并立永久 AST 回归锁

- **下沉只读共享原语至 `common/` 与 `execution/`**：
  - `common/scalar_rules.py` 新增 `unique_json_object`（供 `knowledge/delegated_knowledge_client.py` 与 `onboarding/registry.py` 复用）；
  - 新建 `common/environment_registry.py`（纯标准库、零第三方依赖，保持 `python3 -S` 边缘容器兼容），承接 `EnvironmentRegistryError`、`EnvironmentRegistry` 只读冻结视图、`load`、`validate`、`validate_managers`、`require_registered` 与 `for_settings`；`onboarding/registry.py` 保留写路径（`apply`、`migrate`、`_write`）并复用上述原语，将 `RegistryError` 设为 `EnvironmentRegistryError` 同类别名以确保双向捕获等价；
  - 将纯只读清单 `onboarding/business_environments.py` 整体迁至 `common/business_environments.py`（按 `AGENTS.md` 规范不建旧路径转发壳，同步全部调用方）；
  - 新建 `execution/operator_profiles.py` 承接纯只读配置加载器 `profiles()` 与 `approved_model_names()`；`onboarding/self_service_config.py` 保留 `app_binding()` 并复用下沉函数。
- **协议注册替代硬编码前缀特判**：
  - 在 `knowledge/media_service.py` 定义 `MediaGrantHandler(Protocol)` 与 `register_media_grant_handler` / `unregister_media_grant_handler`（支持运行时级优先 + 进程级注册表，未注册前缀默认 fail-closed）；`onboarding/candidate_knowledge.py` 提供 `CandidateMediaGrantHandler` 并在 `onboarding/trial.py:register` 装配期注册 `dify-candidate:`，拉取前后均复核活性防止 TOCTOU；
  - 在 `gateway/routers/internal_callbacks.py` 定义 `CatalogueTokenDispatcher` / `ConsumerCallbackDispatcher` 协议与注册函数，由 `onboarding/trial.py:register` 注册 `ckx_` 目录凭据与 `ect_` 候选回调处理器，清零 `internal_callbacks.py` 对 `onboarding` 的导入。
- **永久 AST 回归锁**：新增 `tests/execution/test_domain_layer_isolation.py`（归入已有 `tests/execution/` 职责目录，不膨胀根层白名单），扫描顶层导入、相对导入与函数内延迟导入，永久锁定：
  1. `{common, identity, data, health, conversation, knowledge, publication, consumer, operator, execution}` 10 个核心包对 `onboarding`、`admin`、`gateway.routers`、`gateway.gateway_api` 的导入边数 **严格 == 0**；
  2. `consumer/consumer_agent.py` 与 `consumer/consumer_trial.py` 零 `.candidate` 特判；
  3. `gateway/routers/internal_callbacks.py` 零 `onboarding` 导入；
  4. `src/aiops_diagnostics/`（除 `gateway_store.py` 兼容别名定义外）零 `get_standard_diagnosis` 调用。

### 3. 消除 `GatewayStore` 与 `internal_callbacks.py` 语义寄生（零破坏混合版本兼容）

- **持久化方法语义正名（Schema v4 零改动）**：
  - 在 `gateway/gateway_store.py` 补齐 `get_async_job(job_id, scope_fingerprint, *, allowed_prefixes=...)`、`get_ops_analysis_job(analysis_id, scope_fingerprint)`（仅接受 `an_`）与 `get_studio_trial_job(trial_id, scope_fingerprint)`（仅接受 `tr_`）；
  - 将 `gateway/gateway_runtime.py`（`get_operations_analysis`、`get_trial`）及 `execution/turn_guard.py` 全部生产调用迁移至对应语义方法；保留 `get_standard_diagnosis` 兼容别名（明确标注仅用于存量测试与混合期兼容），`gateway_schema.py` 维持 `VERSION = 4` 零改动。
- **内部回调路由正名别名（新旧双路径并存）**：
  - 在 `gateway/routers/internal_callbacks.py` 为全部按 `run_id` 寻址的内部回调挂接正名路由别名（双装饰器共用同一处理函数与鉴权逻辑），同时**完整保留全部旧 `/v1/internal/charging-status/*`、`/v1/internal/operator-runs/*` 与 `/v1/internal/consumer-tools/*` 路径不删**：
    - `POST /v1/internal/runs/{run_id}/claims` ↔ `POST /v1/internal/charging-status/claims/{run_id}`
    - `POST /v1/internal/runs/{run_id}/execution-config` ↔ `POST /v1/internal/charging-status/execution-config/{run_id}`
    - `POST /v1/internal/runs/{run_id}/tools/{tool}/authorization` ↔ `POST /v1/internal/operator-runs/{run_id}/tools/{tool}/authorization`
    - `POST /v1/internal/runs/{run_id}/tools/{tool}/evidence` ↔ `POST /v1/internal/operator-runs/{run_id}/tools/{tool}/evidence`
    - `GET /v1/internal/runs/{run_id}/consumer-tools/{path:path}` ↔ `GET /v1/internal/consumer-tools/{run_id}/{path:path}`
    - `GET /v1/internal/runs/{run_id}/cpms/{path:path}` ↔ `GET /v1/internal/operator-runs/{run_id}/cpms/{path:path}`
    - `POST /v1/internal/runs/{run_id}/stream-chunks` ↔ `POST /v1/internal/operator-runs/{run_id}/stream-chunks`
    - `POST /v1/internal/runs/{run_id}/completions` ↔ `POST /v1/internal/operator-runs/{run_id}/completions`
    - `POST /v1/internal/runs/{run_id}/loop-completions` ↔ `POST /v1/internal/charging-status/completions/{run_id}`
  - 在 `gateway/response_views.py` 的 `NO_STORE_PATH_PREFIXES` 增补 `"/v1/internal/runs/"`，确保正名路径的异常响应与旧路径同样强制携带 `Cache-Control: no-store`。

### 4. 阶段合入条件、混合版本兼容与回滚策略（遵循 [`docs/agents/actions-delivery.md`](../agents/actions-delivery.md#阶段合入条件)）

- **对外契约、Dify 暴露面与 Schema 守恒**：
  - [`ops/dify-exposure-registry.md`](../../ops/dify-exposure-registry.md) 精确维持 **31 条**零改动（`/v1/internal/runs/*` 为纯内部节点回调面，不进入 `/v1/dify/*` 暴露面）；
  - `src/aiops_diagnostics/gateway/gateway_schema.py` 维持 `VERSION = 4` 零改动；
  - `services/dify-console-bridge/`、`services/dify-login-proxy/`、`services/aiops-console/` 与 `services/execution-node/` 均无需改码即可与新版 Gateway 协同运行，`python3 -S` 边缘零依赖导入 `aiops_diagnostics.dify` 与 `aiops_diagnostics.onboarding.registry` 保持 100% 通过。
- **混合版本上线顺序与零中断窗**：
  - 本阶段先在 Gateway 侧以双路径方式开放 `/v1/internal/runs/{run_id}/*` 并完整保留旧路径，因此无需与 Java 执行节点同步停机或强制先后顺序；后续阶段 P3/P4 如将客户端或节点切换至 `/v1/internal/runs/{run_id}/*`，需确保所有目标 Gateway 已先升级至含本 ADR 的版本后再推进调用方，待全网旧节点下线后再评估旧路径退役。
- **回滚策略**：
  - 因零 DDL 改动、零公网/Dify 协议破坏且保留全部旧内部回调路径与 `onboarding/registry.py` 兼容入口，直接回滚 Gateway 制品至 P1 合并提交（`e477102d`）即可即时恢复，无需数据迁移或边车联动回滚。
- **验收边界**：
  - 本阶段自动化验证覆盖 Ruff、全量单元测试（`>= 4000` passed、`<= 10` skipped）、`test_domain_layer_isolation.py`、`test_turn_guard.py`、`test_internal_run_callbacks_and_store_naming.py`、`test_dify_adapter_seam.py`（含 `python3 -S`）、`test_dify_exposure_registry.py`（31 条）、`test_readme_architecture.py`（全包零环）、`verify-aiops-gateway` 临时数据根实跑与 `uv build`；不替代远端 Dify、真实大模型或生产宿主机业务验收。

## 备选方案

1. **在 `consumer/` 内部保留 `trial.candidate` 条件分支，只把 15 条 `onboarding` 导入边下沉而不抽象 `TurnGuard`**：
   - *最强理由*：改动面更小，不需要重塑 `ConsumerTrial` 构造参数与 `consumer_agent.callback` 控制流，短期回归风险最低。
   - *落选原因*：阶段 P3 即将引入统一原生运行器 `ScopedAgentRunner`，若此时不把线上、Studio 预览与停用候选三种模式的三点安全守卫收敛到统一 `TurnGuard` 协议，P3 就不得不在新旧两条执行链里各维护一份 `trial.candidate` 特判与 `valid()` 守卫，直接放大 TOCTOU 撤权漏检风险。
2. **一次性删除旧 `/v1/internal/charging-status/*` 与 `/v1/internal/operator-runs/*` 路径，并物理删除 `GatewayStore.get_standard_diagnosis`**：
   - *最强理由*：路由表和存储接口一步彻底干净，不再保留任何历史别名。
   - *落选原因*：现役 Java 执行节点（`services/execution-node`）与存量部署脚本/外围测试仍调用旧内部回调路径，直接删路径会在混合版本发布窗口造成全线 404 中断，违反 ADR-0188 与阶段合入条件；双路径并存 + 保留 `get_standard_diagnosis` 兼容别名可实现零破坏平滑演进。
3. **在 `onboarding/business_environments.py` 留下旧路径转发壳，同时把 `test_domain_layer_isolation.py` 放在 `tests/` 根层**：
   - *最强理由*：文件命名与旧路径保持表面不变。
   - *落选原因*：`onboarding/business_environments.py` 为纯只读模块且仓内仅有 3 处内部调用，留空壳违背 `AGENTS.md`「不建立旧路径转发壳」红线；而 `tests/` 根层受 `test_repository_layout.py` 白名单锁死，将 AST 架构锁放入已有 `tests/execution/` 职责目录更符合目录规范且零白名单膨胀。
4. **把 `CandidateTurnGuard` 与 `dify-candidate:` 媒体逻辑也一起下沉进 `execution/` 或 `knowledge/`**：
   - *最强理由*：无需设计 `MediaGrantHandler` 注册表或构造注入，所有分支集中在一处直接可见。
   - *落选原因*：停用候选逻辑强依赖 `onboarding` 的草稿/计划/任务账本（`drafts`/`plans`/`tasks`）与远端候选验证态，强行下沉会把整条 `onboarding` 接入流水线拖入核心业务层，破坏分层隔离的根本目标。

## 后果

- **收益**：
  - **严格单向分层落锁**：10 个核心业务/基础包对 `onboarding`/`admin`/`gateway.{routers, gateway_api}` 依赖边由 15 条降至 **0**，并由 `tests/execution/test_domain_layer_isolation.py` 永久防回归。
  - **三点安全不变量单一权威**：线上正式轮次（`LiveTurnGuard`）、Studio 预览（`StudioTrialTurnGuard`）与停用候选（`CandidateTurnGuard`）共享同一 `TurnGuard` 协议与双向回调校验序列，消除 `consumer/` 中 10 处散落 `candidate` 特判，为阶段 P3 原生 `ScopedAgentRunner` 直接复用守卫接缝铺平道路。
  - **语义清晰且混合版本零风险**：生产源码全面迁至 `get_async_job` / `get_ops_analysis_job` / `get_studio_trial_job` 并开放 `/v1/internal/runs/{run_id}/*` 正名路由与 `no-store` 保护，同时 100% 兼容现役 Java 执行节点、31 条 Dify 暴露面、Schema v4 与 `python3 -S` 边缘容器启动。
- **代价与限制**：
  - `onboarding/trial.py:register` 在应用装配期承担了 `dify-candidate:` 媒体处理器与 `ckx_`/`ect_` 前缀分发器的注册责任；单测若绕过 `create_gateway_app` 直接构造极简 `FastAPI` + `internal_callbacks.register`，需显式注册所需自定义前缀（`candidate_knowledge` 模块加载期仍自动注册进程级 `dify-candidate:` 处理器以兼容存量隔离单测）。
  - 新旧两套 `/v1/internal/*` 回调路由及 `GatewayStore.get_standard_diagnosis` 兼容别名将在混合版本过渡期并存，直至后续阶段确认所有执行节点与调用方切换完成后再统一清退。
  - 管家端候选租约（`operator/cpms_task_store.py` 的 `candidate_authorizations` / `authorize_readback(candidate_authorize=...)`）本身已使用回调注入且对 `onboarding` 为零导入，本阶段保持其稳定合同不动，留待 P3 原生运行器统一编排时进一步收口。
