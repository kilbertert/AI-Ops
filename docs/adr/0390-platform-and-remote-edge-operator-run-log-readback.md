---
status: active
---

# 390. 平台超管跨租户与远端客户节点管家运行日志只读排障打通

日期：2026-11-30
状态：已采纳；演进 [ADR-0242](0242-operator-run-metadata-readback.md)、[ADR-0249](0249-run-log-detail-projection.md)、[ADR-0251](0251-run-log-tool-summaries-and-readable-trace.md) 与 [ADR-0380](0380-unify-remote-app-publication-via-container-store-bundle.md)，在不新增公开或管理 HTTP 路由、零 SQLite Schema DDL 变更的前提下，为经核验的平台超管开放本机与远端边缘节点的管家运行日志只读脱敏排障通道，同时严格保持普通租户 B 端人员的既有本人范围隔离不变。

## 上下文

[ADR-0389](0389-complete-console-host-inversion-and-unify-studio-entry.md) 将全站智能体治理主入口统一至 `/aiops/studio` 后，平台超管（`company_user_type == "-1"`, `tenantId == "-1"`）在管理工作台查看客户管家运行日志（例如远端生产环境 `jiejia` 的 `operator-jiejia` 或中心控制面 `41` 的客户管家）并切换至「运行日志与步骤追踪」时，触发 `403 SETUP_APP_FORBIDDEN`。三层阻断根因如下：

1. **路由层硬拒跨租户超管身份**：`src/aiops_diagnostics/gateway/routers/operator_run_logs.py` 直接比较 `row["tenant_id"] != manager.tenant_id`（平台超管 `manager.tenant_id == "-1"` 必不等于客户租户编号），随后又调用 `context.self_service_operator_identity(session)` 要求公司场站范围，而平台超管本身不持有具体客户租户的业务场站权限。
2. **执行层查询仅支持单人单指纹自查**：`src/aiops_diagnostics/execution/operator_run_logs.py:read_runs()` 按 `(publication_app_id, scope_fingerprint, caller.b_user_id, effective_tenant_id)` 四元组过滤，无法在平台排障视角下按授权 `(app_id, tenant_id)` 聚合该租户内不同员工、不同场站范围发起的管家诊断轨迹（包括 `java` 节点运行与 `native` 原生运行）。
3. **远端客户边缘节点运行账本物理隔离**：独立部署客户环境（如 `jiejia`）的 `agent_runs` 与 `assistant_questions` 账本仅落盘于客户机 `/var/lib/aiops-access-<env>/gateway/gateway.db`，中心控制面 `41` 本地并无镜像，此前缺少跨主机只读读取通道。

## 决定

### 1. 双模态只读鉴权边界（绝不放宽普通租户隔离）

复用既有 `POST /v1/dify/management/run-logs`、`POST /v1/dify/management/run-logs/detail` 与同源桥 `run-logs` / `run-log` 动作（`ops/dify-exposure-registry.md` 维持 31 条零新增；`gateway_schema` 维持 `VERSION = 4` 零 DDL 变更）：

- **只读应用归属核验**：路由继续只读查询 `service.store.app(app_id)`（绝不触发惰性纳管 `service.managed()` 或写入 schema），校验 `row["entry"] == "operator"` 及 `service._caller_matches_row_env(manager, row)`（环境不匹配返回 `403 SETUP_ENVIRONMENT_MISMATCH`）。
- **普通租户 B 端人员（`manager.platform == False`）**：100% 沿用既有 ADR-0242 契约——要求 `row["tenant_id"] == manager.tenant_id`、现场执行 `context.self_service_operator_identity(session)` 刷新公司身份与场站指纹，并经 `read_runs()` 严格只读本人当前权限指纹内的记录；列表响应顶层附 `"scope_mode": "self"`。对 `remote_managed` 独立客户节点，因客户 CPMS 凭据严禁离开边缘机、中心控制面无法在线解析其场站范围，非平台账号请求运行日志一律 fail-closed 返回 `403 SETUP_PLATFORM_PERMISSION_REQUIRED`。
- **经核验的平台超管（`manager.platform == True`）**：在 `auth.identity(context, session)` 实时核验 UPMS `/user/info`（`type == "-1"` 且具备 `aiops:agent:edit` + `aiops:agent:publish` 或独立客户环境 `system_customer_override`）之后，经 `auth.require_target(context, manager, row["tenant_id"])` 实时核验目标租户可见性与环境登记启用态，允许以只读排障模式（列表响应顶层附 `"scope_mode": "tenant_admin"`）查看该 `(app_id, tenant_id)` 下的全部脱敏管家运行轨迹。

### 2. `L0` 租户级只读投影原语（`read_tenant_runs`）

在 `src/aiops_diagnostics/execution/operator_run_logs.py` 保留 `read_runs()` 原封不动，新增 `read_tenant_runs(store, tenant_id, app_id, *, page=1, limit=20, run_id=None)`：

- **输入 fail-closed**：要求 `tenant_id` 非空且不得为平台哨兵 `"-1"`，`app_id` 非空，否则直接抛出 `ValueError`。
- **严格隔离查询**：在同一只读连接内按 `publication_app_id = ? AND operation = 'operator_agent' AND json_extract(scope_json, '$.effective_tenant_id') = ?`（及可选 `run_id = ?`）倒序分页查询 `agent_runs`（同时覆盖 `source="java"` 与 `source="native"` 运行）；关联 `assistant_questions` 仅在同一连接上按 `qa_id IN (...)` 批量只读读取，且强制逐行校验 `(row["qa_id"], row["scope_fingerprint"]) == (run.qa_id, run.scope_fingerprint)` 且 `row["tenant_id"] in (None, "", tenant_id)`，杜绝错绑 `qa_id` 跨指纹/跨租户串读问题文本，亦不调用会执行过期写收敛的 `get_assistant_question`。
- **零扩大隐私面**：单条列表项与详情完全复用 `metadata()` 既有 31 个白名单字段，不新增字段；**绝不投影**模型回答正文、`snapshot_json`、证据 `data` 原文、完整工具参数、发起员工 `b_user_id`、`scope_fingerprint`、`chat_binding`、凭据令牌或自由文本异常原文。所有响应（含错误）维持 `Cache-Control: no-store`。

### 3. 远端客户边缘节点只读容器 Bundle 通道（`app-run-logs`）

复用 [ADR-0380](0380-unify-remote-app-publication-via-container-store-bundle.md) 的钉扎 SSH 容器内通道 `aiops-admin environment-app-bundle`（`aiops-app-bundle/1`），零新增客户机公网 HTTP 路由、零 Nginx 变更、零密钥外扩：

- `src/aiops_diagnostics/onboarding/app_bundle.py` 新增只读子命令 `"app-run-logs"`：
  - 校验 `environment`、`tenant_id`（非 `"-1"`）、`app_id`、可选 `run_id` 与有界 `page`/`limit`；
  - 使用 `gateway_db.connection(db_path, readonly=True)`（`?mode=ro` SQLite URI 物理只读连接），**严禁**调用会触发 `gateway_schema.ensure` 写检查的 `_resolve_gateway_db`；
  - 在只读连接内复核客户机本地 `operator_apps` 与 `chat_route_bindings` 归属（若 `app_id` 已登记给其他租户或非 `operator` 端，直接拒绝 `SETUP_APP_FORBIDDEN`），随后委托 `read_tenant_runs` 返回脱敏元数据。
- `src/aiops_diagnostics/onboarding/remote_app_management.py` 新增 `remote_operator_run_logs(...)`（仅允许 `caller.platform == True`），并将 `_is_upgrade_required_error` 扩展识别远端旧容器返回的 `UNSUPPORTED_BUNDLE_SUBCMD`，确定性映射为 `ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE`，避免旧客户机升级前出现不明确错误。

### 4. 管理台前端口径对齐（`services/aiops-console/`）

- `aiops-operator-run-logs.tsx` 将标题从硬编码「Java 运行日志」更新为「管家运行日志」（如实覆盖 `native` 与 `java` 双运行来源），按 `scope_mode === "tenant_admin"` 明确告知当前为平台脱敏排障视图；
- `manage.ts` 补全 `SETUP_APP_FORBIDDEN`、`SETUP_TENANT_FORBIDDEN`、`SETUP_ENVIRONMENT_MISMATCH`、`SETUP_PLATFORM_PERMISSION_REQUIRED`、`OPERATOR_RUN_NOT_FOUND`、`ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE` 与 `ENVIRONMENT_HOST_UNREACHABLE` 的中文错误说明。

## 备选方案与权衡

- **方案 A（仅在前端隐藏或禁用超管/远端运行日志 Tab）**：实现成本最低，但平台排障人员遇到客户管家报错或慢响应时仍需登录宿主机查 SQLite，违背零命令行运维方向，已按用户决策否决。
- **经公网 HTTP 扩展远端边缘机运行日志端点**：需要在客户机 Nginx 与控制面之间新增公开/内部 HTTP 暴露面与鉴权头。复用已钉扎 SSH 的容器内 `aiops-app-bundle/1` 通道可在零公网攻击面、零 Nginx 变动下以 `?mode=ro` 完成有界脱敏读取，运维成本与安全风险均更低。

## 后果

- **正面**：平台超管可在 `/aiops/studio` 统一只读排障本机与远端客户节点的 `java`/`native` 管家运行步骤与耗时，同时保持普通租户 B 端人员严格的本人场站隔离、零 SQLite 写入与零隐私泄露。
- **协同上线约束**：远端客户节点（如 `jiejia`）需经标准受管流程升级至包含 `"app-run-logs"` 子命令的 Gateway 镜像（`v1.47.0+`）后生效；升级前控制面会返回清晰的 `ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE` 中文指引，不影响既有发布、回滚与对话链路。
