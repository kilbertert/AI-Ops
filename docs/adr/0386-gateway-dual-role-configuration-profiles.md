---
status: active
---

# 386. Gateway 双角色配置 Profile 收敛（`AIOPS_GATEWAY_ROLE`）与运行时简化终态收口

日期：2026-11-29
状态：已采纳；承接 [ADR-0230](0230-gateway-setting-source-table.md)、[ADR-0383](0383-retain-dify-management-plane-and-retire-legacy-callbacks.md)、[ADR-0384](0384-turn-guard-capability-seam-and-domain-layer-isolation.md) 与 [ADR-0385](0385-unified-declarative-agent-spec-and-scoped-agent-runner.md)，完成「保留 Dify 受控管理面 + 分阶段运行时简化」总纲的**最终收官阶段（P4）**：在不破坏任何现役 `41`/`jiejia`/`95` 配置的前提下引入显式角色 Profile `AIOPS_GATEWAY_ROLE`（`compat` / `control-plane` / `customer-edge`），在启动期对中心控制面与客户边缘只读接入面实施 fail-closed 凭据/配置隔离，并完成全仓文档与规格树终态收口。

## 上下文

在完成 P1 认知收敛与 C 端 v1–5 退役（[ADR-0383](0383-retain-dify-management-plane-and-retire-legacy-callbacks.md)）、P2 `TurnGuard` 统一守卫与 10 核心包领域隔离（[ADR-0384](0384-turn-guard-capability-seam-and-domain-layer-isolation.md)）以及 P3 双端统一 `AgentSpec` 与原生 `ScopedAgentRunner`（[ADR-0385](0385-unified-declarative-agent-spec-and-scoped-agent-runner.md)）之后，同一份 `aiops-gateway` 制品在实际生产拓扑中明确承担两类物理安全边界截然不同的部署角色：

1. **中心控制与 Dify 管理/编排网关（`control-plane`，如 `41`）**：
   - 持有 Dify 控制台/发布/内网工作区开户凭据、RAGFlow 凭据加密与 embedding 密钥、多环境管理目录与受控开通清单，以及供中心原生运行器（`ScopedAgentRunner`）和辅助说明使用的模型 API Key；
   - 不应混配纯客户边缘的受限知识委派文件（`AIOPS_GATEWAY_KNOWLEDGE_DELEGATION_FILE`），也不应在缺少部署身份或缺少任何中心控制/管理面锚点时以控制面角色误启动。
2. **客户边缘只读接入网关（`customer-edge`，如 `95` / `jiejia`）**：
   - 部署在客户侧/边缘主机，仅负责本地调用方鉴权（`company_source_key` / `company_jwt_key` / `company_check_token_url` / `company_gateway_trust_file` / `third_session_service_token`）、只读业务数据/CPMS 接入、受限知识委派（`knowledge_delegation_file`）与本环境受管聊天路由；
   - **绝不应持有**中心 Dify 控制台/发布/内网开户/工作区模型/外接知识管理凭据、RAGFlow 租户加密/embedding/控制台密钥、中心多环境管理目录清单，或任何供客户机直接外联模型推理的 API Key。

此前 `GatewayServerSettings` 将 80+ 扁平字段统一列在同一张 `SETTING_SOURCES` 表与 `.env.example` 模板中，虽然已有单键半配置校验，但缺少**角色维度的启动期边界断言**：一旦运维在客户机 `production.env` 中误粘贴中心管理密钥或模型 API Key，Gateway 仍能静默启动；同时新接手运维也难以一眼区分哪些键归中心控制面、哪些键归客户边缘只读接入面。

此外，P3 审查识别出的 2 项边界加固（`cpms_device_offline` `device`/`site_id` 放行下划线 `_` 与 `NativeAgentTrial.execute` fail-closed 拒绝非 `consumer` `AgentSpec`）已前移合入 P3（[ADR-0385](0385-unified-declarative-agent-spec-and-scoped-agent-runner.md) / PR `#1854`）；本阶段聚焦双角色配置 Profile 收敛与全仓文档/规格树终态合拢。

## 决定

### 1. 引入双角色配置 Profile `AIOPS_GATEWAY_ROLE`（`gateway_config.py` & `gateway_config_groups.py`）

- 在 `SETTING_SOURCES` 与 `GatewayServerSettings` 新增字段：
  - `role: SettingSource("AIOPS_GATEWAY_ROLE", default="compat")`（`file=True`，遵循既有「进程环境优先于 `production.env`，缺失时回落默认值」单一规则）；
  - 合法角色枚举固定为 `GATEWAY_ROLES = frozenset({"compat", "control-plane", "customer-edge"})`；任何未知值（含显式空串或拼写变体）在 `GatewayServerSettings.validate()` 与 `HttpServerConfig.validate()` 启动期立即 fail-closed 抛出 `ValueError`，绝不静默降级。
- 在 `gateway/gateway_config_groups.py` 将 `role` 归入 `HttpServerConfig`（保持 `CONFIG_GROUP_TYPES` 五组对 `GatewayServerSettings` 全部公开字段的无遗漏、无重复划分），并新增冻结结构化只读角色视图 `GatewayRoleProfile`（经 `GatewayServerSettings.role_profile` 属性暴露）及统一校验入口 `GatewayRoleProfile.validate(settings)`：
  - **`role == "compat"`（默认）**：向后兼容模式；角色校验为空操作，与未设置 `AIOPS_GATEWAY_ROLE` 的现役 `41`/`jiejia`/`95` 启动校验行为**逐字一致**。
  - **`role == "control-plane"`（中心控制与 Dify 管理/编排面）**：
    1. 必须显式配置规范的部署环境标识 `AIOPS_GATEWAY_ENVIRONMENT`（复用唯一权威 `require_deployment_identity`）；
    2. 至少配置一项中心控制/管理面锚点字段：`dify_publish_api_key`、`dify_console_base_url`、`dify_inner_api_base_url`、`environment_management_registry_file` 或 `environment_onboarding_file`（避免空骨架或误复制边缘配置冒充控制面启动）；
    3. 中心管理对项自洽：`dify_inner_api_base_url` 与 `dify_inner_api_key`、`ragflow_embedding_base_url` 与 `ragflow_embedding_api_key` 若配置任一侧则必须成对配置（结合既有 `DifyIntegrationConfig.validate()` 的 `dify_console_*`/`dify_publish_*` 校验）；
    4. 拒绝自相矛盾的纯客户边缘限制配置：`knowledge_delegation_file`（`AIOPS_GATEWAY_KNOWLEDGE_DELEGATION_FILE`）不得出现在中心控制面。
  - **`role == "customer-edge"`（客户边缘最小只读接入面）**：
    1. 必须显式配置规范的部署环境标识 `AIOPS_GATEWAY_ENVIRONMENT`；
    2. 启动期**强制 fail-closed 断言零中心管理凭据与零 Dify 控制台/工作区/RAGFlow 管理配置**，拒绝以下任一字段非空：
       - Dify 控制台/发布/内网开户/工作区模型/外接知识管理与试运行面：`dify_console_base_url`、`dify_console_api_key`、`dify_external_knowledge_api_id`、`dify_publish_api_key`、`dify_inner_api_base_url`、`dify_inner_api_key`、`dify_workspace_model_api_key`、`dify_knowledge_api_key`、`dify_knowledge_bindings`、`dify_debug_api_key`、`dify_debug_tenant`、`dify_debug_knowledge_ids`、`dify_trial_api_key`、`dify_trial_debug_tenant`；
       - RAGFlow 管理加密/embedding/控制台代理面：`ragflow_credential_key`、`ragflow_embedding_base_url`、`ragflow_embedding_api_key`、`ragflow_console_base_url`、`ragflow_console_public_url`、`ragflow_console_public_pem`、`ragflow_console_cookie_domain`；
       - 中心多环境目录/开通/安装面：`environment_management_registry_file`、`environment_onboarding_file`、`environment_installation_file`、`business_environments_file`。
    3. 启动期同时静态核查进程环境（`os.environ`）、`server_config_file` 原文（防止进程环境以空串覆盖磁盘残留中心密钥；若存在且可读，经 `validate_private_file` + `dotenv_values(..., interpolate=False)` 校验）以及显式/隐式模型密钥目录（含 `AIOPS_CODEX_KEY_DIR`、`<AIOPS_CONFIG_HOME>/keys`、`<AIOPS_HOME>/keys`、`default_key_dir()` 与配置同级 `keys/` 中的 `default.key` / `aiops-api.key` / 已声明 provider 槽位文件），禁止配置任何供客户机直接外联推理的模型 API Key（含 `AIOPS_CODEX_API_KEY_ENV` 与 `AIOPS_PROVIDERS` 间接引用；报错仅列出违规键名/槽位名，绝不输出任何密钥明文）；同时受管客户单元（`container_registry.py`、`ops/environments/gateway/install.py`）不再注入 `AIOPS_CODEX_KEY_DIR`（仅保留 `AIOPS_GATEWAY_CHAT_DIFY_KEY_DIR`），既有共享 Dify key 目录在无模型槽位文件时平滑迁移，且运行时对 `customer-edge` 实施二次兜底禁止外联模型调用；
    4. 完整放行客户边缘合法只读与鉴权配置：`company_source_key`、`company_jwt_key`、`company_check_token_url` / `company_token_client_*`、`company_gateway_trust_file`、`third_session_service_token`、`knowledge_delegation_file`、`environment_registry_file`、`charging_status_base_url`、`dify_chat_base_url`、`chat_route_bindings_file`、`chat_dify_key_dir`、`chat_node_targets_file`、`operator_profiles_file`、`consumer_publication_targets_file`、`environment_task_key` 等。
- 角色校验在 `GatewayServerSettings.validate()` 中位于无副作用校验阶段（先于 `validate_route_bindings_store`），拒绝启动时绝不创建缺失的 SQLite 路由库；同时 `gateway_server.py` 与 `gateway_api.py` 在启动日志记录生效的 `role`（不改变 `/health` 与任何公开 HTTP 响应形状）。

### 2. `.env.example` 与 `docs/agents/config-reference.md` 双角色分节收敛

- 重排 `.env.example` 的网关分段注释，按「核心角色 `AIOPS_GATEWAY_ROLE`」「网关公共基础与调用方鉴权」「中心控制面（`control-plane`，含 Dify 管理面与 RAGFlow 治理）」「客户边缘只读接入面（`customer-edge`）」清晰归类，同时严格维持 `SETTING_SOURCES ∪ {DATA_HOME, DATABASE_FILE, SERVER_CONFIG_FILE}` 逐键唯一与 `# 仅进程环境` 标记精确镜像（`tests/test_env_example.py` 全绿）。
- 在 `docs/agents/config-reference.md` 补充「双角色最小配置 Profile（`control-plane` vs `customer-edge` vs `compat`）」对照表与两类主机的最小必需键/禁止键清单。

### 3. 全仓文档与规格树终态合拢

- 同步收口 `README.md`、`docs/system-architecture.md`、`docs/architecture/business-modules-overview.md`（保持 ≤180 行精炼一页全景，覆盖 P1–P4 终态）、`docs/architecture/repository-layout.md`、`.spec/ai-ops/l6-boundary/spec.md` 与 `llmdoc/{gateway/gateway-runtime.mdx,execution-model.mdx}`。
- 前述 2 项 P3 边界加固已随 P3（ADR-0385 / PR `#1854`）先行落入主干并在本阶段保持零回退。

### 4. 阶段合入条件、混合版本兼容与秒级回滚（遵循 [`docs/agents/actions-delivery.md`](../agents/actions-delivery.md#阶段合入条件)）

- **保护面零破坏**：
  - [`ops/dify-exposure-registry.md`](../../ops/dify-exposure-registry.md) 精确维持 **31 条**零改动；
  - `src/aiops_diagnostics/gateway/gateway_schema.py` 维持 `VERSION = 4` 零改动；
  - `pyproject.toml` / `uv.lock` 零新增依赖；
  - `tests/dify/test_dify_adapter_seam.py`（含 `python3 -S` 顶层零 `yaml`/`dotenv` 导入）、`tests/execution/test_domain_layer_isolation.py`、`tests/test_readme_architecture.py`（全包零环）、`tests/test_env_example.py` 全绿。
- **100% 向后兼容与混合版本上线顺序**：
  - 合入并升级 Gateway 制品后，所有未显式设置 `AIOPS_GATEWAY_ROLE` 的现役部署（`41`、`jiejia`、`95`）自动落入 `compat` 默认档，启动行为与升级前逐字一致，零破坏窗口；
  - 后续由运维按单机窗口独立切入严格模式：在 `41` 配置 `AIOPS_GATEWAY_ROLE=control-plane`，在客户边缘机配置 `AIOPS_GATEWAY_ROLE=customer-edge` 并重启自检；中心与边缘无需同步停机切换，天然支持混合版本共存。
- **秒级回滚策略**：
  - **配置级秒级回滚**：任意主机启用 `control-plane` 或 `customer-edge` 后若因历史残留键被启动闸拦截，立即将 `AIOPS_GATEWAY_ROLE` 改回 `compat`（或删除该键）重启即可秒级恢复原启动行为；
  - **制品级回滚**：零 DDL、零路由契约改动，将 Gateway 制品直接回退至 P3 合并提交（`ce036ddd`）即可完整还原。
- **验收边界**：
  - 本阶段本地门禁覆盖 Ruff、`compileall`、`conflict-surface`、`doc_impact`、`python3 -S` 零依赖导入、全包零环锁、10 核心包隔离锁、31 条 Dify 暴露面锁、`.env.example` 与 `SETTING_SOURCES` 镜像锁、双角色配置 Profile 单测（`tests/gateway/test_gateway_role_profiles.py`）、全量 pytest（`>= 4000` passed、`<= 10` skipped）、`verify-aiops-gateway` 临时数据根实跑与 `uv build`；
  - **诚实声明本地边界**：上述本地门禁可证明双角色配置解析/fail-closed 校验、API 契约与鉴权模型，**不能**替代真实 `41`/`jiejia` 生产 `production.env` 实机启动核验、远端 Dify/模型调用或真实故障诊断业务准确率验收。

## 备选方案

1. **将 `aiops-gateway` 拆分为两个独立的 Python 包或两套 Docker 镜像（`aiops-gateway-control-plane` 与 `aiops-gateway-edge`）**：
   - *最强理由*：代码物理分离，客户边缘镜像中从源头不包含 Dify 管理路由与控制面代码。
   - *落选原因*：会立刻制造双倍构建/发布/CD/ACR 镜像维护面，并与既有单一 `aiops-gateway` 制品签名、OCI 镜像交付（ADR-0363）与 `ops/dify-exposure-registry.md` 31 条路由一致性门禁冲突；且路由层本身已遵循「未配凭据即 404」机制，通过启动期 `AIOPS_GATEWAY_ROLE` fail-closed 校验阻止敏感凭据落盘与加载，即可在不分裂发布流水线的前提下达成同等级别的安全防误配保护。
2. **不设 `compat` 默认值，强制所有现役部署升级后必须显式填写 `AIOPS_GATEWAY_ROLE`**：
   - *最强理由*：一步到位消除过渡期，迫使所有环境立刻显式声明角色。
   - *落选原因*：违反本仓「合入与启用分离」及「现役 `production.env` 100% 向后兼容」红线，会导致 `41` 与客户机在标准 CD 升级时因尚未写入新环境变量而大面积拒绝启动，放大上线风险；设 `default="compat"` 让制品升级与角色收紧解耦，既安全又支持秒级回退。
3. **仅在 `.env.example` 与文档中做分组注释约定，不在 `GatewayServerSettings.validate()` 内实施强校验**：
   - *最强理由*：零代码侵入，不会在启动阶段阻断任何历史或非常规配置组合。
   - *落选原因*：文档约定无法阻止「复制 41 `production.env` 改几行就贴到客户机」这类高危人为误配；本仓安全公理明确要求边界由代码 harness 强制执行而非文档承诺，必须在 `validate()` 启动期 fail-closed 拦截。
4. **在 `customer-edge` 模式下按角色动态增删 FastAPI 路由注册表**：
   - *最强理由*：客户边缘进程 OpenAPI/路由表中完全不挂载任何 `/v1/dify/*` 路由。
   - *落选原因*：网关已通过「未配置凭据即 404 + `public_openapi` 显式白名单」保护全部非公开路由，且 `ops/dify-exposure-registry.md` 门禁依赖单一静态路由表校验；在 `validate()` 阶段阻断所有 Dify 管理/控制台/RAGFlow 凭据即可使对应管理端点严格 404，同时保持路由表与 OpenAPI 装配高度确定、无角色分叉复杂度。

## 后果

- **收益**：
  - **角色边界由代码启动闸强制兜底**：`customer-edge` 模式下任何误配的 Dify 控制台/发布/内网开户/工作区模型/外接知识密钥、RAGFlow 管理/控制台密钥、中心多环境目录文件或模型 API Key 都在进程监听端口前即刻 fail-closed 拒启，同时完整兼容客户边缘合法鉴权与只读委派配置；`control-plane` 模式确保部署身份、中心管理锚点与配置自洽，杜绝纯边缘委派配置混入中心面。
  - **100% 现役兼容 + 秒级回滚**：默认 `compat` 零破坏全部现役部署与测试；单机切换显式角色后随时可回切 `compat` 秒级恢复。
  - **P1–P4 运行时简化圆满收官**：结合 P1（ADR-0383）、P2（ADR-0384）、P3（ADR-0385）与本 ADR-0386，完成从战略定位、核心领域隔离、双端统一声明式运行器到双角色配置 Profile 的完整架构收口，且 31 条 Dify 暴露面、Schema v4、零依赖膨胀与全包零环四项核心红线全程零违背。
- **代价与限制**：
  - 过渡期内需要维护 `compat` 默认档，直到线上 `41` 与各客户边缘主机陆续完成显式 `AIOPS_GATEWAY_ROLE` 切换后再评估是否收紧默认提示。
  - 客户边缘的模型 API Key 静态核查覆盖所有 AI-Ops 声明的模型密钥环境变量与私有 `production.env` 键名（含 `AIOPS_CODEX_API_KEY_ENV` 与 `AIOPS_PROVIDERS` 间接引用），不会越权扫描宿主无关环境变量或文件系统中的未声明任意文件；运维仍须遵守最小权限主机隔离规范。
  - 真实 `41` 与客户机（如 `jiejia`）的显式角色切换仍须在独立维护窗口中结合现场 `production.env` 逐台核验，不得由本地自动化测试推导线上配置无残留。
