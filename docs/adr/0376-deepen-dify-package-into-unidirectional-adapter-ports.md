---
status: active
---

# 376. 将 `dify/` 收口为单向外部协议适配器并建立三大深模块门面

日期：2026-11-29
状态：已采纳；承接 [ADR-0161](0161-group-dify-integration-package.md)、[ADR-0338](0338-isolate-dify-sidecar-services.md) 与 [ADR-0339](0339-onboarding-convergence-zero-cycles-and-cli-split.md)，将 `src/aiops_diagnostics/dify/` 收敛为严格单向的外部 Dify 协议适配与专属表存储层，建立三大深模块门面（`DifyWorkspacePort` / `DifyStudioPort` / `DifyChatRuntimePort`）并以 AST 回归锁永久守卫。

## 上下文

在 [ADR-0161](0161-group-dify-integration-package.md) 将 Dify 集成代码归包、[ADR-0339](0339-onboarding-convergence-zero-cycles-and-cli-split.md) 收敛 `onboarding/` 并达成全包零循环、以及 [ADR-0375](0375-retire-legacy-dify-publish-routes-and-converge-app-bindings.md) 清理旧发布/版本路由之后，`src/aiops_diagnostics/dify/` 仍是一个宽而浅的混合中枢（原 33 个 `.py` 模块），存在三类结构性债：

1. **非 Dify 协议的平台控制面代码混居在 `dify/` 内，形成反向依赖**：
   - 跨环境受管应用生命周期（`remote_app_management.py`、`self_service.py`、`self_service_prepare.py`、`self_service_identity.py`、`self_service_config.py`）、Gateway HTTP 管理路由（`self_service_api.py`、`operator_run_logs_api.py`）以及工作流试运行编排（`dify_workflow_trial.py`）均停留在 `dify/` 包内，迫使 `dify/` 反向导入 `consumer`、`operator`、`onboarding`、`publication`、`execution` 与 `gateway` 控制面模块。
   - `dify_dsl_pull.py` 与 `dify_dsl_mapping.py` 将纯 YAML/DSL 解析与 `consumer.agent_contract`、`publication.agent_lifecycle` / `agent_manifest` 领域编译及 `AgentManager` 收敛纠缠在同一层。
2. **缺少稳定深模块门面，包外调用方直接穿透 20+ 内部子模块**：
   - `onboarding/`、`consumer/`、`execution/`、`publication/`、`gateway/`、`admin/` 与旁路服务直接导入 20 余个内部 Dify 模块。后续阶段 P2（管家能力迁出 Dify 至独立工作台）与阶段 P3（C 端配置原生化）若调整或替换 Dify 编排交互，改动会横向扩散到全仓调用方。
3. **边缘容器运行时依赖约束需要机审兜底**：
   - `services/dify-login-proxy/` 在共享轻量化 `aiops-dify-edge` OCI 容器内导入 `aiops_diagnostics.dify` 门面，该镜像不安装 `PyYAML` 等重型第三方包；若 `dify/` 顶层出现 `import yaml`，将导致边缘容器启动即崩。

## 决定

### 1. 确立严格单向无环 DAG 分层与 `dify/` 外部依赖白名单

全仓 `src/aiops_diagnostics/` 遵循单向分层（与 `tests/test_readme_architecture.py` 全包零环检查协同生效）：

```
common → identity / data → knowledge / conversation → dify（纯外部协议适配器与自身表存储）
  → publication → execution → consumer / operator → onboarding → gateway / admin
```

- `src/aiops_diagnostics/dify/**/*.py` 对 `consumer`、`operator`、`onboarding`、`publication`、`execution`、`admin` 以及 `gateway.{routers, gateway_api, gateway_runtime, gateway_store, dify_publish_ops}` 的导入边数强制为 **0**。
- `dify/` 仅允许依赖包外叶子原语白名单：`common.*`、`identity.scope_context`、`gateway.{gateway_db, gateway_schema, deployment_environment}`。

### 2. 按真实职责迁出平台控制面代码，不保留旧路径转发壳

遵循 `AGENTS.md` 目录与模块归属规则，一次性同步全仓调用方、动态导入、`services/dify-login-proxy/`、`deploy/deploy-41.sh`、`deploy/dify-36/edge/build-edge-image.sh`、`tools/`、单测与 `.spec/` 锚点，**绝不保留旧路径转发壳**：

| 迁移方向 | 变更清单 |
|---|---|
| 迁至 `src/aiops_diagnostics/onboarding/` | `dify/remote_app_management.py` → `onboarding/remote_app_management.py`；`dify/self_service.py` → `onboarding/managed_apps.py`；`dify/self_service_prepare.py` → `onboarding/self_service_prepare.py`；`dify/self_service_identity.py` → `onboarding/self_service_identity.py`；`dify/self_service_config.py` → `onboarding/self_service_config.py` |
| 迁至 `src/aiops_diagnostics/gateway/routers/` | `dify/self_service_api.py` → `gateway/routers/dify_management.py`；`dify/operator_run_logs_api.py` → `gateway/routers/operator_run_logs.py` |
| 迁至 `src/aiops_diagnostics/execution/` | `dify/dify_workflow_trial.py` → `execution/dify_workflow_trial.py` |
| 拆分上移至 `src/aiops_diagnostics/publication/` | 新增 `publication/dify_dsl_sync.py` 承接领域编译、`consumer.agent_contract` 校验与 `AgentManager` 收敛（`map_dsl_to_config` / `pull_agent_draft` / `converge_agent_draft` / `sync_workflow_from_dify` / `sync_binding_from_dify` 等）并删除 `dify/dify_dsl_pull.py`；`dify/dify_dsl_mapping.py` 仅留纯 YAML/DSL 提取（`yaml` 函数内延迟导入） |
| 叶子原语下沉与依赖反转 | 新增 `common/setup_errors.py`（`SetupRefused`）；`common/scalar_rules.py` 新增 `REFERENCE_PATTERN` 与 `window_expired`；`common/async_job_lifecycle.py` 导出 `JOB_TABLES`；`common/platform_constants.py` 新增 `DIFY_IMPORT_NAMESPACE` / `auto_knowledge_id`；`dify/dify_knowledge_api.py` 改用结构化 `Protocol` 解耦 `knowledge/knowledge_retrieval.py`；`key_file_for_app` 归属反转至 `dify/service_keys.py` |

收敛后 `src/aiops_diagnostics/dify/` 仅留存 25 个 `.py`（含 `__init__.py`、`ports.py` 及纯协议/存储实现模块）与 `dify_workspace_template.dsl.yml`。

### 3. 建立三大深模块门面（`dify/ports.py` + `dify/__init__.py`）

新增 `src/aiops_diagnostics/dify/ports.py` 并在 `src/aiops_diagnostics/dify/__init__.py` 统一重导出，将 Dify 外部交互收口为三个按生命周期划分的深模块端口：

1. **`DifyWorkspacePort`**：工作区解析、租约占位、成员入组、目录同步与就绪检查（`from_settings`, `resolve`, `tenant_for_workspace`, `entry_for_workspace`, `list_for_environment`, `claim`, `ensure_workspace`, `reconcile_by_name`, `grant_tenant_access`, `ensure_ready`, `join_account`）。
2. **`DifyStudioPort`**：应用详情/导入导出、工作流发布、Service Key 幂等签发、外部知识连接/数据集同步/检索适配与调试身份（`from_settings`, `dsl_source`, `dsl_client`, `export_dsl`, `import_app_dsl`, `publish_workflow`, `delete_app`, `extract_workflow_content`, `declared_dataset_ids`, `ensure_service_key`, `list_service_keys`, `storage_ready`, `key_path`, `ensure_knowledge_connection`, `sync_knowledge_datasets`, `libraries_for`, `parse_retrieval_request`, `render_retrieval_records`, `debug_identity`）。
3. **`DifyChatRuntimePort`**：Chatflow/Workflow 流式调用、传图、停止与 `DifyRunStore`（`from_settings`, `runs`, `chatflow`, `workflow`, `run_chatflow`, `upload_photo`, `stop_chatflow`, `run_workflow`, `stop_workflow`, `load_workflow_key`, `still_valid`）。

配套协议类型、异常、常量与纯函数一并经 `aiops_diagnostics.dify` / `aiops_diagnostics.dify.ports` 公开导出。全仓 `src/aiops_diagnostics/` 中所有非 `dify` 包统一仅从该公开门面导入，禁止越过门面直连内部实现子模块。

### 4. 新增永久 AST 架构回归锁 `tests/dify/test_dify_adapter_seam.py`

覆盖绝对导入、相对导入与函数内延迟导入，在 CI 中静态断言三条不变量：

1. `src/aiops_diagnostics/dify/**/*.py` 对禁止上层业务包与 Gateway 控制面的导入边数 **== 0**，且全部包外依赖均落在显式白名单内；
2. `src/aiops_diagnostics/` 中所有非 `dify` 包对 `aiops_diagnostics.dify.*` 的导入只能命中 `aiops_diagnostics.dify` 或 `aiops_diagnostics.dify.ports`；
3. `src/aiops_diagnostics/dify/*.py` 顶层不得存在 `yaml` 导入，确保 `aiops-dify-edge` 容器零额外依赖导入门面。

### 5. 阶段合入条件、混合版本兼容与回滚策略（遵循 [`docs/agents/actions-delivery.md`](../agents/actions-delivery.md#阶段合入条件)）

- **对外契约与 Schema 零改动**：本阶段不增删任何 HTTP 路由、不改请求/响应形状与鉴权边界、`ops/dify-exposure-registry.md` 维持 28 条完全不变、`src/aiops_diagnostics/gateway/gateway_schema.py` 维持 `VERSION = 4` 零改动。
- **受影响组件与新旧版本组合**：Gateway、`aiops-admin`、`services/dify-login-proxy/`（同提交构建入 `aiops-dify-edge` OCI 镜像，由 `tests/test_console_bridge_deployment.py` 守卫 AST 依赖闭环）、`deploy/deploy-41.sh` 与 `deploy/dify-36/edge/build-edge-image.sh`。Gateway 与 `36` 边缘侧边车之间继续沿用既有 HTTP/HMAC 协议，支持分别独立升级与按既有制品回滚，无混合版本破坏窗口。
- **本地验收与非证明边界**：全量 pytest、`test_dify_adapter_seam.py`、`test_readme_architecture.py`（全包零环）、`test_console_bridge_deployment.py`、`spex spec lint` 与临时数据根 `verify-aiops-gateway` 可证明结构接缝与 API 契约零回归；不替代生产宿主机真实部署或远端 Dify/Java 执行验收。

## 备选方案

1. **在旧路径保留转发壳（re-export shim）以分批迁移调用方与单测**：
   - *最强理由*：单次 PR diff 更小，减少重构期批量更新百余处导入与测试 `monkeypatch` 路径的即时工作量，对引用旧内部路径的临时脚本更宽容。
   - *落选原因*：违反本仓 `AGENTS.md`「不建立旧路径转发壳」强制约束；转发壳会制造长期双路径入口并实质架空公开门面，导致 `test_dify_adapter_seam.py` 无法封死越层直连。ADR-0161 与 ADR-0339 的先例已验证一次性同步全仓调用方、部署脚本与测试成本可控且无历史包袱。
2. **仅迁出 8 个控制面模块，不建立三大深模块门面（允许包外继续直连 `dify/*` 内部模块）**：
   - *最强理由*：无需设计三端口门面类与重写包外导入语句，单靠移出反向依赖模块即可满足 `dify/` 向上零依赖。
   - *落选原因*：只拆方向不收窄宽度，上层业务包仍直接耦合 20 余个 Dify 细粒度实现模块；进入 P2/P3 替换管家预览、缩减 Dify 编排职责时，任何内部调整仍会波及全仓，失去设立适配器接缝的长期收益。
3. **引入抽象基类 / 独立依赖注入容器框架重写全部 Dify 客户端与 Store**：
   - *最强理由*：静态类型层面可实现最彻底的多后端可插拔架构，便于未来引入非 Dify 编排引擎。
   - *落选原因*：显著抬高样板代码与心智负担，偏离本仓既有的构造注入 + 结构化 `Protocol` 惯例（见 `.spec/ai-ops/l5-persistence/spec.md`）。以轻量级三端口门面加 `from_settings()` 聚合既有客户端与 Store，既给出清晰稳定的深模块边界，又保持最小实现复杂度。
4. **将 `dify_dsl_mapping.py` 整文件一并迁至 `publication/`，让 `dify/` 完全不接触 YAML**：
   - *最强理由*：可从源头消除 `dify/` 对 `PyYAML` 的任何依赖，避免 `aiops-dify-edge` 打包风险。
   - *落选原因*：Dify DSL 的 YAML 字段解析属于 Dify 外部格式协议细节（由 `DifyStudioPort` 统一对外提供），领域对象编译与 `AgentManager` 收敛才属于 `publication/`；将纯提取留在 `dify/` 并配以延迟导入 + 顶层零 `yaml` AST 守卫，职责划分更准确且同样保障镜像零额外依赖。

## 后果

- **收益**：
  - `src/aiops_diagnostics/dify/` 彻底收口为纯外部协议适配器与自身表存储（25 `.py` + 1 模板），对上层业务包与 Gateway 控制面反向依赖边降至 **0**，并由 `tests/dify/test_dify_adapter_seam.py` 永久机审锁定。
  - 包外全量调用方收敛至 `DifyWorkspacePort`、`DifyStudioPort`、`DifyChatRuntimePort` 与 `aiops_diagnostics.dify` 统一门面，为 P2（管家迁出 Dify）与 P3（C 端独立工作台化）奠定清晰、低耦合的演进接缝。
  - 保持对外接口、暴露表（28 条）与 SQLite Schema `VERSION = 4` 零变更，支持与线上版本安全独立升级与回滚。
- **代价与限制**：
  - 后续包外新增代码严禁直连 `aiops_diagnostics.dify.<internal_module>`，若需新能力必须显式纳入 `dify/ports.py`（及 `dify/__init__.py`）经审查放行。
  - 任何依赖旧内部路径（如 `dify/self_service.py`、`dify/dify_dsl_pull.py`、`dify/remote_app_management.py`）的仓外脚本须同步改用新职责模块或 `aiops_diagnostics.dify` 门面。
  - `dify/ports.py` 汇集了全部对外导出与三端口封装；P2/P3 进一步退役 Dify 编排能力时需同步精简公开符号清单，防止门面随演进再次膨胀。
