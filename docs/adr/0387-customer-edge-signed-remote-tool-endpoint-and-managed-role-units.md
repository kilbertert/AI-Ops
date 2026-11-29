---
status: active
---

# 387. 客户边缘单跳签名只读工具服务端点与受管双角色单元模板

日期：2026-11-29
状态：已采纳；承接 [ADR-0381](0381-automate-tool-ingress-sync-and-declare-tool-schema-probes.md)、[ADR-0385](0385-unified-declarative-agent-spec-and-scoped-agent-runner.md) 与 [ADR-0386](0386-gateway-dual-role-configuration-profiles.md)，补齐中心受控原生运行器（`ScopedAgentRunner`）跨主机只读取证的客户边缘服务端点 `POST /v1/internal/remote-tools/execute`、全载荷 HMAC-SHA256 防篡改协议、客户机工具入口 Nginx 白名单同步，以及受管 `systemd` 容器/本机单元模板的显式双角色声明（`AIOPS_GATEWAY_ROLE=customer-edge` / `control-plane`）。

## 上下文

在 [ADR-0385](0385-unified-declarative-agent-spec-and-scoped-agent-runner.md) 与 [ADR-0386](0386-gateway-dual-role-configuration-profiles.md) 随 `v1.45.0` 合入之后，系统已经具备中心原生引擎客户端侧的 `SignedRemoteToolExecutor` / `HttpRemoteToolClient` 协议与启动期双角色配置 Profile `AIOPS_GATEWAY_ROLE`，但落地到生产维护窗口还存在两处明确缺口：

1. **客户端与服务端尚未闭合**：`HttpRemoteToolClient` 已固定请求 `POST /v1/internal/remote-tools/execute`，而客户边缘 Gateway 尚未注册该路由，且客户机 Nginx 工具入口模板 `deploy/node-runtime/gateway-callback-locations.conf.template` 未将其列入白名单；同时客户端此前仅对 `timestamp:expire_seconds` 签名（`X-Internal-Token`），尚未将请求体关键字段（`environment` / `tenant_id` / `scope_fingerprint` / `run_id` / `entry` / `tool_name` / `arguments`）与跨主机 `ScopeContext` 信封一起绑定进 HMAC 签名。
2. **受管单元尚未默认固化显式角色**：`container_registry.py` 的 `render_container_systemd_unit()` / `render_control_plane_systemd_unit()` 与 `ops/environments/gateway/install.py` 仍未显式声明 `AIOPS_GATEWAY_ROLE`，导致新发版或 Day-2 升级后的客户边缘机仍默认停留在 `compat` 过渡档，无法在客户机随 `v1.46.0` OCI 升级时一次性收口为 `customer-edge`。

## 决定

### 1. 载荷级 HMAC-SHA256 与不可变 `ScopeContext` 信封协议（`execution/scoped_agent_runner.py`）

- 保持 `RemoteToolClient.invoke_signed` 既有 8 参公开协议签名不变，新增协议常量与纯函数：
  - `REMOTE_TOOL_TOKEN_EXPIRE_SECONDS = 120`；
  - `PAYLOAD_SIGNATURE_HEADER = "X-AI-Ops-Payload-Signature"`、`SCOPE_ENVELOPE_HEADER = "X-AI-Ops-Scope-Envelope"`（`MAX_SCOPE_ENVELOPE_BYTES = 4096`）；
  - `encode_scope_envelope` / `decode_scope_envelope`（复用 `execution/agent_runs.py` 的 `scope_to_json` / `scope_from_json`，保持 `execution/` 零反向依赖）；
  - `build_remote_tool_payload_signature` / `verify_remote_tool_payload_signature`（对规范化 JSON 载荷计算常量时间比对的 HMAC-SHA256，覆盖 `timestamp`、`expire_seconds`、`environment`、`tenant_id`、`scope_fingerprint`、`run_id`、`entry`、`tool_name`、`arguments` 与 `scope_envelope`，支持双密钥轮换序列）。
- `SignedRemoteToolExecutor.execute` 在单次时间戳下同步生成 `X-Internal-Token`、`X-Request-Timestamp`、`X-AI-Ops-Scope-Envelope`、`X-AI-Ops-Payload-Signature` 与 5 项 `X-AI-Ops-*` 身份绑定头，模型 API Key 绝不进入该调用路径。

### 2. 客户边缘单跳签名只读工具服务端点（`gateway/remote_tool_endpoint.py`）

- 在 `gateway/routers/internal_callbacks.py` 注册 `POST /v1/internal/remote-tools/execute`，并将 `"/v1/internal/remote-tools/"` 加入 `gateway/response_views.py` 的 `NO_STORE_PATH_PREFIXES`。该端点仅服务控制面单跳取证，**不进入** `ops/dify-exposure-registry.md`（保持 Dify 31 条暴露面与 `gateway_schema.VERSION = 4` 零改动）。
- 严格执行四道串联门禁与出口守卫（全部 fail-closed）：
  1. **门禁 1（未配与控制面不可达）**：`internal_token_secret` 为空，或实例角色为 `control-plane` / 配置了任意 `CONTROL_PLANE_ANCHOR_FIELDS` 控制面锚点键时，直接返回 `404 REMOTE_TOOL_DISABLED`（阻断 `36` 登录代理等共享 `internal_token_secret` 进程在控制面上越权拉取业务数据，即便控制面处于 `compat` 过渡档亦受保护）；
  2. **门禁 2（双层 HMAC 与头体绑定）**：先验 `X-Internal-Token` + `X-Request-Timestamp`（`expire_seconds=120`），按 `<= 64 KiB` 读取请求体并用 `RemoteToolExecuteRequest`（`extra="forbid"`）校验，强制 5 个 `X-AI-Ops-*` 头与请求体一致，再验 `X-AI-Ops-Payload-Signature`；任意异常返回 `401 REMOTE_TOOL_AUTH_REJECTED`；
  3. **门禁 3（环境、运行态、范围与租户准入）**：强制 `payload.environment == 本机执行环境`（否则 `403 REMOTE_TOOL_WRONG_ENVIRONMENT`）；若本机 `agent_runs` 存在同 `run_id` 记录则复核其处于 `issued`/`running` 且未过期，跨主机运行则从已签名的 `X-AI-Ops-Scope-Envelope` 还原 `ScopeContext`；核对 `scope_fingerprint`/`tenant_id` 一致、C 端强制非代查本人范围，并在执行前后均执行 `verify_registered_tenant`（阻断查询中途租户撤权导致的 TOCTOU 泄数）；
  4. **门禁 4（双端互斥白名单）**：仅放行 `entry in {"consumer", "operator"}` 且 `tool_name in catalog_for_entry(entry)` 的声明只读工具（越端或未声明工具返回 `403 TOOL_NOT_ALLOWED`）；
  5. **本机只读执行与出口守卫**：
     - C 端复用 `ConsumerNativeToolExecutor` + `live_turn_guard` 对本机活动路由与本机数据源执行只读取证（执行前后均复核绑定与对象归属）；跨主机 `knowledge` 检索无本机 Dify 问答媒体会话记录时，省略无法打开的本机签名 `/v1/media/...` 附件，同时保留外链允许列表视频（`http(s)://...`）与正文引用；
     - 管家端对纯本机 MySQL 工具 `cpms_device_offline` 直接经 `scoped_mysql_source` + `offline_source.require_references` 及交付前二次 `verify_registered_tenant` 校验执行；若本机存在同 `run_id` 活动管家任务则复用 `operator_cpms.execute_operator_tool`（同样做交付前二次租户复核）；对依赖用户实时 CPMS Bearer 的跨主机无状态调用，显式返回 `status="refused"`（`REMOTE_OPERATOR_BEARER_REQUIRED`），绝不转发用户 Bearer 或猜测业务事实；
     - 出口经凭据脱敏（保留已核验 `support` 客服路由 URL 如 `tel:+86...` 与保留后的允许列表媒体 URL，同时仍清除 URL userinfo）、本机已知密值明文扫描阻断（命中即 `500 REMOTE_TOOL_RESPONSE_REDACTED`）、`<= 512 KiB` 响应封顶，并强制 `Cache-Control: no-store`。

### 3. 客户机工具入口 Nginx 白名单同步（`deploy/node-runtime/gateway-callback-locations.conf.template`）

- 在唯一回调位置模板追加精确匹配 `location = /v1/internal/remote-tools/execute`（`POST`-only、`client_max_body_size 64k`、显式仅透传 `Content-Type` 与 9 项签名/绑定头，剥离 `Authorization`/`Cookie`）。
- 经既有 [ADR-0381](0381-automate-tool-ingress-sync-and-declare-tool-schema-probes.md) 链路（`release_governance.render_tool_ingress_conf` + `host_release_agent.py`），客户机升级至 `v1.46.0` 时对**已有经审批工具入口与可识别控制面源 IP 的客户主机**自动携带 HTTPS 校验与既有源 IP 白名单原子同步 `aiops-tool-ingress.conf`、`nginx -t` 复核并备份，失败自动原子回滚；尚未开通工具入口的新客户主机仍在首次工具入口开通流程中按同一模板下发。

### 4. 受管 `systemd` 单元显式双角色声明（`container_registry.py`、`host_release_agent.py`、`deploy-41.sh` & `ops/environments/gateway/install.py`）

- `container_registry.render_container_systemd_unit()` 注入 `-e AIOPS_GATEWAY_ROLE=customer-edge`；`host_release_agent.py` 在 `cmd_switch` 中独立持久化 `unit_backup_path` 至 `previous_release`，确保 `cmd_rollback` 即使在 `nginx_changed=False` 时也同步恢复升级前的旧 `systemd` 单元并执行 `systemctl daemon-reload`。
- `container_registry.render_control_plane_systemd_unit()` 与 `render_control_plane_container_env()` / `deploy/deploy-41.sh --oci-image` 将 `AIOPS_GATEWAY_ROLE=control-plane` 默认写入无密钥的 `/opt/aiops-<env>/container.env`，并以 `--env-file /opt/aiops-<env>/container.env --env-file /etc/aiops-<env>/gateway.env` 顺序注入容器，确保默认控制面角色的同时，运维修改 `gateway.env` 为 `AIOPS_GATEWAY_ROLE=compat` 并重启即可秒级生效（且不把 `gateway.env` 密钥注入宿主机 `systemd` 进程环境）。
- `ops/environments/gateway/install.py` 默认写入 `AIOPS_GATEWAY_ROLE=customer-edge`，同时向下兼容识别未含 `AIOPS_GATEWAY_ROLE` 和/或含历史 `AIOPS_CODEX_KEY_DIR` 的既有受管单元为可平滑升级的旧受管单元，并在回滚时按 `previous_unit_variant`（缺失时安全退回历史无角色单元）逐字节恢复原单元。

## 备选方案

1. **在 `aiops-tool-ingress.conf` 之外另建独立的客户机反代虚拟主机或端口**
   - 否决：需要额外开放公网端口与证书配置，且脱离既有 `release_governance` / `host_release_agent` 的原子升级与 `nginx -t` 自动回滚保障。复用 `gateway-callback-locations.conf.template` 可与客户机 OCI 升级在单次重启窗内原子成套生效。
2. **将用户 CPMS OAuth2 Bearer 随跨主机单跳请求一起发往客户边缘**
   - 否决：跨主机透传最终用户 OAuth2 Bearer 会扩大高敏凭据暴露面，违背最小权限与凭据隔离原则。需要实时用户 Bearer 的管家端工具在未建立受控会话委托前保持显式诚实拒答，不妥协凭据边界。
3. **只验 `X-Internal-Token` 时间戳令牌，不对请求体与 `ScopeContext` 信封签名**
   - 否决：时间窗内仅签 `timestamp:expire_seconds` 无法防止中间层或重放体篡改 `tool_name`、`arguments`、`tenant_id` 或 `scope_envelope`。引入完整载荷 HMAC-SHA256 仅增加一次标准库哈希计算即可杜绝体篡改。

## 后果

### 正面影响

- 客户机从旧版升级至 `v1.46.0` 时在单次维护重启窗内原子完成三件事：落地 `POST /v1/internal/remote-tools/execute`、切换 `AIOPS_GATEWAY_ROLE=customer-edge` 并剔除旧 `AIOPS_CODEX_KEY_DIR`、同步受源 IP 与 HTTPS 锁定的 `aiops-tool-ingress.conf`，同时保持 `production.env` 零修改。
- 中心控制面 `41` 与未来 OCI 控制面模板显式固化 `AIOPS_GATEWAY_ROLE=control-plane`，彻底消除配置角色漂移风险。
- 零修改 `ops/dify-exposure-registry.md`（31 条）、`public_openapi.py` 与 `gateway_schema.py`（`VERSION = 4`）。

### 限制与混布 / 回滚路径

- **分阶段上线顺序（承接 ADR-0188）**：本 ADR 先在客户边缘机随 `v1.46.0` 落地 `POST /v1/internal/remote-tools/execute` 服务端点并完成真机签名往返验证；`41` 上的 `native_agent_runtime.py` 继续使用进程内本机执行器直接访问同机 `41` MySQL/CPMS，待所有目标客户边缘机升级并验证稳定后，再于后续独立变更中为远端环境开启中心原生运行器自动跨主机派发，避免未升级客户机遇到不可达窗口。
- **混布兼容**：旧版客户机（`< v1.46.0`）未开放 `/v1/internal/remote-tools/execute`，中心面对旧版客户机调用时由 `HttpRemoteToolClient` 映射为可重试 `503 REMOTE_TOOL_UNAVAILABLE`，不影响现役 `dify`/`node` 路由；新版客户机升级前 `production.env` 无需新增配置键（复用既有共享 `AIOPS_GATEWAY_INTERNAL_TOKEN_SECRET`）。
- **回滚路径**：客户机支持一键 `environment_rollback` 自动恢复上一版本 OCI 镜像、升级前的旧 `systemd` 单元（`unit_backup_path`）与 `aiops-tool-ingress.conf` 备份；控制面 `41` 仅需将 `/etc/aiops-41/gateway.env` 的 `AIOPS_GATEWAY_ROLE` 改回 `compat` 并重启即可秒级回退。
