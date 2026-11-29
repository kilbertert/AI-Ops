---
title: l6-boundary
desc: 进程边界与入口——服务入口与业务路由
hue: 0
code:
  - src/aiops_diagnostics/gateway/gateway_api.py
related:
  - src/aiops_diagnostics/gateway/gateway_runtime.py
  - src/aiops_diagnostics/gateway_server.py
  - src/aiops_diagnostics/gateway/isolation_guard.py
  - src/aiops_diagnostics/gateway/gateway_config.py
  - src/aiops_diagnostics/gateway/gateway_config_groups.py
  - src/aiops_diagnostics/gateway/gateway_logging.py
  - src/aiops_diagnostics/gateway/remote_tool_endpoint.py
  - src/aiops_diagnostics/admin_cli.py
  - src/aiops_diagnostics/tdengine_proxy.py
  - src/aiops_diagnostics/execution/execution_manifest.py
  - src/aiops_diagnostics/execution/operator_profiles.py
  - src/aiops_diagnostics/common/environment_registry.py
  - src/aiops_diagnostics/common/business_environments.py
---
# l6-boundary

服务入口为 `aiops-gateway serve`，运维入口为 `aiops-admin`，只读 TDengine 代理独立运行。

## raw source

公司 App/H5 的凭据经 Gateway 解析，设备注册与旧诊断接口已退役。
旧执行器与 CLI 不再是可选回退；Dify 试用要求已登记 app_id。

## 不变量

- **权限必须经 `ScopeContext`**，不能从请求体取 `user_id`/`tenant_id` 当授权依据。
- **新增读取入口默认关闭，且不得自带一份授权。** `GET /v1/orders/{order_no}/charging-status`
  在未配置 `AIOPS_GATEWAY_CHARGING_STATUS_BASE_URL` 时按 404 处理（路由不存在），
  配置后也只接受 consumer 的非代查本人范围，并**复用** [[l1-domain/order-visibility]]
  的既有判定后才允许打业务接口；越权与不存在同为 404，授权源不可用是 503。
  `Cache-Control: no-store` 加在这一组路径的成功与错误响应上。
- `tdengine_proxy` 是**严格只读白名单代理**，且只监听回环：它是 SQL 进入 TDengine 的唯一门。
- **试运行实例必须在打开任何库之前证明自己隔离**。`gateway_server serve` 读到
  `M2LIVE_ISOLATION_ROOT` 时，先由 `isolation_guard` 核对可写状态、只读业务依赖与运行 UID；
  任一条不成立就不监听端口。未设置该变量时门禁是空操作，生产启动路径逐字不变 ——
  这条区别本身就是「试运行实例不能写生产库」的机制，而不是一段文档承诺。
- **执行配置身份在签发时固定、领取时对照，且未启用时逐字不变**。配置了
  `AIOPS_GATEWAY_EXECUTION_MANIFEST_FILE` 的网关把清单的**原始字节 sha256** 写进 run 记录；
  节点领取时必须回传同一身份，不等或缺失 ⇒ 记录**落终态**（`failed` + `reason=exec_config_drift`）
  且**不返回快照**（三条放行路径共用同一段判定，含首次领取、成功快照重试、竞争后放行）。
  未配置时行为与今天逐字一致 —— 这由 GW-04 钉住，而不是一句承诺。
  列变更走幂等真迁移，旧记录保持 `null`，不回填。
  签发时重读清单只影响新 run；已有 run 继续对照记录中的期望，清单轮换不等于撤销已有 run。
  **身份比较、记录写入与据以放行的状态必须同处一个写事务**：写不进去就是不放行，
  返回给调用方的必须是写入之后读到的记录，否则另一请求的拒绝提交后仍会放出快照。
  最终放行事务提交是判定时点；此前提交的撤销必须拒绝，此后提交的撤销阻止后续领取，
  不承诺撤回已经获准发送的响应。
  **有效期在同一事务内按既有语义核对**（`expires_at <= now` 即过期，复用读路径的收敛语句）：
  拿记录的那一刻有效不等于放行这一瞬间有效，只查状态不查有效期会让过期记录照样交出正文。
  **「已固定期望」不等于「已核对成功」**：回执的 `agent_version` 只在核对一致后给出，
  未核实时为 `null` 且显式标缺口。见 ADR-0052 与 `execution_manifest`。
- **领取成功不等于整轮完成**（M3-NODE-LINK-01）。启用清单的 run 在领取并缓存快照后
  **仍是 `running`**；只有节点用
  `POST /v1/internal/charging-status/completions/{run_id}` 显式确认、且回传的身份与本
  run 签发时固定的期望逐字相等、记录仍在 `running` 且已有快照、此刻未过期，才转
  `succeeded`。取消与进程退出没有回调 ⇒ 停在 `running` 由既有 TTL 收敛为 `expired`，
  **`running` + 快照永远不会被读成成功**。未启用清单时该端点回
  `409 AGENT_RUN_COMPLETION_NOT_TRACKED` 且**一个列都不改**；已完成的记录不被迟到通知
  改写；同状态不同原因的通知是冲突而不是幂等。
  **默认关闭不等于库无变化**：初始化即 `ALTER TABLE` 补列，部署影响需单独评估。
- 适配器对客户端**完全透明**：它修复上游的两个兼容缺口，不引入新语义。
- **日志配置必须显式**：在这一层出现之前，网关根本没配过 logging——uvicorn 只给自身挂 handler，
  root 停在 WARNING 且无 handler，于是 `aiops.*` 的 INFO 一行都没出去过（实测 0 行）。
  给 root 挂 handler 是这一层的职责，且级别写错即启动失败。
- **双角色配置 Profile 启动期 Fail-Closed 收敛（ADR-0386）**：`AIOPS_GATEWAY_ROLE` 合法取值固定为
  `compat`（默认）、`control-plane` 与 `customer-edge`；未知值或显式空串在 `validate()` 启动期立即
  拒启且不创建缺失的路由数据库。默认 `compat` 与现役部署逐字兼容；`control-plane` 强制显式
  `AIOPS_GATEWAY_ENVIRONMENT`、至少一项中心管理面锚点与对项自洽，且拒配纯边缘 `knowledge_delegation_file`；
  `customer-edge` 强制显式 `AIOPS_GATEWAY_ENVIRONMENT` 并 fail-closed 断言零中心 Dify/RAGFlow
  管理凭据、零多环境管理目录与零外联模型推理 API Key（同时核查进程环境与可读私有 `production.env`，
  报错仅列违规键名不泄密），完整放行客户边缘合法鉴权与只读委派配置。
- **客户边缘单跳签名只读工具端点（ADR-0387）**：`POST /v1/internal/remote-tools/execute` 串联执行
  四道 fail-closed 门禁：① `internal_token_secret` 缺失返回 `404`；② `X-Internal-Token`
  （`expire_seconds=120`）、`<= 64 KiB` 严格体（`extra="forbid"`）、5 项 `X-AI-Ops-*` 头体一致与
  全载荷 HMAC-SHA256 `X-AI-Ops-Payload-Signature` 任一失败返回 `401`；③ 本机执行环境、活动运行态或
  已签名 `X-AI-Ops-Scope-Envelope`、`scope_fingerprint`/`tenant_id`、C 端本人范围与已登记租户准入
  任一失败返回 `403`/`404`；④ 双端互斥工具目录白名单拒绝越端或未声明工具返回 `403`。执行面仅使用
  客户边缘本机只读数据源（不转发用户 CPMS Bearer，不外联模型），出口强制凭据脱敏、明文密值阻断、
  `<= 512 KiB` 上限与 `Cache-Control: no-store`；Nginx 模板仅透传显式声明的 10 个头并受 HTTPS 与
  源 IP 白名单锁定。
