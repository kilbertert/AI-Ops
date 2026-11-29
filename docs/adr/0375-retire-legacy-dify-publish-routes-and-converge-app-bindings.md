---
status: active
supersedes: ["0018"]
---

# 375. 退役旧版 Dify 发布/版本路由、清理异步开通死队列并收敛受管应用与开场白真源

日期：2026-11-29
状态：已采纳；取代 [ADR-0018](0018-operator-publish-route-shared-key.md)（旧独立共享密钥与旧会话单点发布路由已全部由 `/v1/dify/management/*` 受控管理面承接），并同步修订 [ADR-0127](0127-publish-switches-the-route-and-retract-keeps-the-row.md)（撤回与恢复入口迁至受控管理面）与 [ADR-0162](0162-dify-self-service-owns-managed-operator-apps.md)（清理已退役 `operator_setup_jobs` 异步队列逻辑及启动期反向覆盖）。

## 上下文

随着受控管理面（`/v1/dify/management/*` + 侧边车 `/__aiops/manage`）、独立工作台（`/aiops/*`，[ADR-0368](0368-decouple-aiops-admin-console-from-dify-web.md)）及单控制面多环境受管发布与按环境独立登录（[ADR-0372](0372-single-control-plane-cross-env-dify-management-and-retire-legacy-tenant-setup.md)、[ADR-0373](0373-per-environment-console-login-and-scoped-tenant-directory.md)）相继落地，早期围绕单一共享密钥与单机注册表建立的历史发布路径已完全冗余并制造持续的维护与漂移风险：

1. **旧发布/版本/试运行桥路由长期零业务流量，但仍扩大暴露面**：
   - Gateway 仍暴露 `POST /v1/dify/{publish,retract,restore,versions}` 与 `POST /v1/operator/publish`（源自 ADR-0018），`dify-console-bridge` 与 36 Nginx 仍保留 `/__aiops/{publish,retract,restore,versions,trial,trial/result}` 6 条旧路由。
   - 2026-11-29 生产宿主机纯只读实证确认：
     - **`41`（现役 `aiops-gateway-41` `v1.44.1`）**：`journalctl` 近两月零命中；Nginx 访问日志中 `POST /v1/dify/{publish,retract,restore}` 末次调用为 `2026-10-30`～`11-01`（近 27–30 天 0 次），`/v1/dify/versions` 全程 0 次；而现役 `/v1/dify/management/*` 累计超过 23,000 次且持续活跃至 `2026-11-28`。
     - **`36`（Dify 宿主）**：Nginx 访问日志中 `/__aiops/{publish,retract,restore,versions,trial,trial/result}` 末次业务命中为 `2026-10-25`～`11-01`（近 27–30 天 0 次），现役 `POST /__aiops/manage` 达 23,400 次；`aiops-dify-console-bridge` 容器近 13 小时日志仅在启动后 150ms 内出现 2 次 `POST /__aiops/publish 403`，与 `deploy/dify-36/edge/deploy-edge-image.sh` 中 `probe_service()` 探活完全吻合。
   - **必须保留的在役边界**：同一实证显示 `41` 上 `POST /v1/dify/trial`（374 次）与 `GET /v1/dify/trial/{qa_id}`（9,376 次）及 `36` 上 `POST /__aiops/operator-preview`（331 次）活跃至 `2026-11-23` 且一一对应，证明 `/v1/dify/trial*` 仍承载现役 36 管家预览链路，须保留至阶段 P2 完成管家能力迁出 Dify 后再下线。
2. **`operator_setup_jobs` 异步队列已成为死代码**：
   - ADR-0372 已彻底退役 `/apps` 顶部「复制并开通客户 AI 服务」与 `/v1/dify/management/{catalogue,operations}`，但 `self_service_store.py` 仍保留整套作业队列读写方法，`self_service_api.py` 启动仍执行 `recover()`，环境迁移与巡检脚本仍扫描该表。
   - `41` `gateway.db`（`user_version=4`）只读统计确认：`operator_setup_jobs` 仅存 10 条历史终态行，**活跃行 = 0、有效租约 = 0**。
3. **受管应用登记与开场白读取存在双源漂移**：
   - `gateway/routers/shortcuts.py` 中 `_dify_starters()` 仅经 `dify_app_registry` 反查开场白与预设问题，导致 `dify_app_registry.is_configured()` 引发隐式全机相变，且绕过了 `jiejia` 等多环境以 `chat_route_bindings` 为真源的受管路由。`41` 实测 `dify_app_registry` 现存 3 行对应快照的 `opening_statement`/`suggested_questions` 均为空（线上零命中）。
   - `self_service_api.py` 启动同步会反复回写已由管理面纳管的 `operator_apps` 行，诱发无意义的 `repair_entry` 覆盖循环。

## 决定

1. **彻底退役 5 条 Gateway 旧发布/版本路由与 6 条侧边车旧桥路由**：
   - Gateway（`src/aiops_diagnostics/gateway/routers/dify_console.py`）移除 `POST /v1/dify/{publish,retract,restore,versions}` 与 `POST /v1/operator/publish`，同步清理 `dify_publish_ops.py`、`gateway_api.py`、`dependencies.py`（移除仅服务旧 4 路由的 `dify_publish_credential`，**保留** `settings.dify_publish_api_key` 及启动期密钥独立性校验继续服务 `/v1/dify/management/*`）与 `schemas.py` 对应死代码。
   - 侧边车 `dify-console-bridge`（`bridge.py` / `config.py` / `workflows.py` / `client.py`）与 `ops/dify-console-bridge/{dify-console-publish.conf,README.md}` 移除 6 条零调用旧路由 `/__aiops/{publish,retract,restore,versions,trial,trial/result}` 及死符号；**保留** `/__aiops/manage`、`/aiops*`、`/__aiops/operator-preview*`、`/__aiops/knowledge-*`，并保持 `BridgeSettings.from_env()` 向后兼容 `36` 既有 `bridge.env`。
   - `deploy/dify-36/edge/deploy-edge-image.sh` 中 `probe_service()` 将 `127.0.0.1:10118` 与 `127.0.0.1:10008` 的启动探活路径由 `/__aiops/publish` 切换为 `/__aiops/manage`（裸 `POST` 同样返回 `403`，兼容新旧 Nginx）。
   - 同步更新 [`ops/dify-exposure-registry.md`](../../ops/dify-exposure-registry.md)，精确移除已下线的 4 条 `/v1/dify/{publish,restore,versions,retract}` 表格行，严格保持五列位置契约与 CI 路由集合相等。
   - **显式保留至 P2**：`/v1/dify/trial`、`/v1/dify/trial/{trial_id}`、`/v1/dify/trial/{trial_id}/cancel` 与侧边车 `/__aiops/operator-preview*` 在本阶段完整保留，直至阶段 P2 将管家预览与日志迁入 `services/aiops-console/`。
2. **清理 `operator_setup_jobs` 死队列逻辑，冻结 `gateway_schema.py` `VERSION = 4` 不删表**：
   - 移除 `self_service_store.py` 异步作业队列方法、`self_service_api.py` 启动 `recover()`，以及 `onboarding/execution_adoption_restore.py` 与 `ops/environments/gateway/runtime_check.py` 对 `operator_setup_jobs` 的活跃扫描。
   - **Schema 兼容铁律**：保持 `src/aiops_diagnostics/gateway/gateway_schema.py` 的 `VERSION = 4` 不变，**绝不 `DROP TABLE` 或物理改表名**（静态保留 `operator_setup_jobs` 与 `dify_app_registry` 表结构与历史行），确保现役 `41` / `jiejia` / `95`（均为 `user_version=4`）随时可按既有制品回滚至 `v1.44.1`。
3. **收敛开场白与受管应用纳管真源**：
   - `gateway/routers/shortcuts.py` `_dify_starters()` 改为优先读取 `ChatRouteBindingStore`（`chat_route_bindings` 当前环境 `state='active'` 行）冻结的 `(agent_id, agent_version_no)`，仅在无活动受管绑定时回退 `dify_app_registry`，消除 `dify_app_registry.is_configured()` 隐式全机相变，并使多环境受管路由原生一致生效。
   - `self_service_api.py` 启动纳管收敛为仅对 `operator_apps` 尚未登记的 `app_id` 执行幂等补齐，不再每次启动反向覆盖既有受管行或触发 `repair_entry` 覆盖循环。
4. **阶段合入条件、混合版本兼容与回滚策略（遵循 [`docs/agents/actions-delivery.md`](../agents/actions-delivery.md#阶段合入条件)）**：
   - **受影响组件**：控制面/客户机 Gateway、`36` 边缘双侧边车镜像 `aiops-dify-edge`、`36` Nginx 配置片段（`dify-console-publish.conf`）与部署脚本 `deploy-edge-image.sh`。
   - **支持的新旧混合版本与推荐部署顺序**：
     1. 先部署新版 `aiops-dify-edge`（含 `deploy-edge-image.sh` 探活改 `/__aiops/manage`）：无论 `36` 宿主运行旧版还是新版 Nginx，`POST /__aiops/manage` 裸请求均返回 `403`，探活无缝通过；新版桥保留 `/__aiops/manage` 与 `/__aiops/operator-preview*`，对旧版 `v1.44.1` 与新版 Gateway 双向兼容。
     2. 再同步更新 `36` Nginx 片段（移除 6 条退役 `location = /__aiops/*`），随后按标准 CD 流程（[ADR-0348](0348-release-on-main-sha-dispatch.md)）发布新版 Gateway。
     3. 若反向顺序（先升级 Gateway 再升级 Edge）部署亦安全：近 27–30 天已实证零外部旧路由调用，所有在役控制台与管家预览流量均走 `/v1/dify/management/*` 与 `/v1/dify/trial*`。
   - **恢复条件与回滚方法**：因为 `gateway_schema.py` 维持 `VERSION = 4` 不删表且 `BridgeSettings.from_env()` 兼容既有 `bridge.env`，任意组件异常均可直接通过既有制品回滚（Gateway 回退 `v1.44.1` 镜像 / `deploy-edge-image.sh --rollback`）无损恢复，不依赖逆向数据迁移。
   - **本地验证与真实发布边界**：自动化单测、退役 404 守卫、暴露登记表集合相等测试与本地临时数据根 `verify-aiops-gateway` 可验证 API 契约与鉴权模型，**不替代**真实宿主机部署后的线上验收。

## 备选方案

1. **保留旧 `/v1/dify/{publish,retract,restore,versions}` 与 `/v1/operator/publish` 路由为长期兼容别名（仅加废弃标注）**：
   - *最强理由*：零破坏性；若存在尚未发现的离线脚本直接用共享密钥触发发布，无需调整即可继续工作，且本阶段可省去大范围死代码与测试夹具迁移成本。
   - *落选原因*：生产只读实证已确认近 27–30 天零外部业务流量；继续保留仅凭静态共享密钥（无活动公司会话、无 UPMS 按人权限与操作者审计）即可写生产路由指针的旁路写端点，直接违背 ADR-0024 / ADR-0028 / ADR-0373 的最小权限与按人记账原则，并持续放大双轨发布逻辑的漂移与回归成本。
2. **在本阶段同步升级 Schema 至 `VERSION = 5` 并物理 `DROP TABLE operator_setup_jobs` 与 `dify_app_registry`**：
   - *最强理由*：一次到位清理历史空壳表结构，避免后来者阅读 `gateway_schema.py` 时误以为两表仍有活跃写入。
   - *落选原因*：直接破坏与线上现役 `v1.44.1` 的零风险制品回滚能力——一旦 P0 上线后触发回滚，`v1.44.1` 在更高 `user_version` 或缺表状态下将无法安全启动。按 `actions-delivery.md` 阶段合入条件，必须先切断读写并平稳度过恢复窗口，物理退场留待后续单独评估。
3. **在 P0 一并下线 `/v1/dify/trial*` 与侧边车 `/__aiops/operator-preview*`**：
   - *最强理由*：一次性清空 `ops/dify-exposure-registry.md` 中所有非 `/v1/dify/management/*` 的试运行旧路由，避免 P0 与 P2 两次改动路由表与暴露登记表。
   - *落选原因*：生产日志实证 `36` `/__aiops/operator-preview`（331 次）与 `41` `/v1/dify/trial`（374 次）/ `GET /v1/dify/trial/{qa_id}`（9,376 次）仍为在役管家预览主链路；在 P2 将管家预览迁入 `services/aiops-console/` 前切除会直接中断现役运营预览能力。
4. **直接彻底删除 `shortcuts.py` 中对 `dify_app_registry` 的兜底回退**：
   - *最强理由*：使 `shortcuts.py` 完全不再引用历史 `dify_app_registry` 表，代码路径最短。
   - *落选原因*：优先查询 `chat_route_bindings`（`state='active'`）已消除 `is_configured()` 全机相变并打通多环境真源；保留无活动绑定时的只读兜底几乎零维护成本，同时保留对历史未迁移配置与旧测试回放的平滑兼容。

## 后果

- **收益**：
  - 面向 Dify 暴露面（[`ops/dify-exposure-registry.md`](../../ops/dify-exposure-registry.md)）缩减 4 条旧单密钥写端点（32 条收敛至 28 条），全部应用发布、撤回与历史恢复统一收口至「服务 key + 活动公司会话 + 应用/租户归属 + `revision` 乐观锁」的 `/v1/dify/management/*` 受控管理面。
  - 消除 `operator_setup_jobs` 死队列启动扫描与 `operator_apps` 重启反向覆盖抖动；`shortcuts.py` 开场白真源对齐 `chat_route_bindings`，跨环境行为一致。
  - 严格维持 `VERSION = 4` 不删表与 `bridge.env` 向后兼容，`41`/`36`/客户机具备独立滚动升级与分钟级无损回滚能力。
- **代价与限制**：
  - 任何历史脚本或手工调用 `POST /v1/dify/{publish,retract,restore,versions}`、`POST /v1/operator/publish` 或 `/__aiops/{publish,retract,restore,versions,trial,trial/result}` 将直接收到 `404`；发布与回滚须通过 `/aiops` 受控管理面或 `aiops-admin` 运维入口执行。
  - `gateway_schema.py` 在恢复窗口期内继续保留 `operator_setup_jobs` 与 `dify_app_registry` 静态表定义，形成受控的只读历史外壳。
  - `/v1/dify/trial*` 与 `/__aiops/operator-preview*` 暂留为跨阶段兼容债，须在 P2 管家预览迁出 Dify 后闭环退役。
  - [ADR-0018](0018-operator-publish-route-shared-key.md) 标记为 `superseded` 进入 30 天墓碑冷静期（到期后由 [ADR-0371](0371-automated-doc-lifecycle-and-compaction.md) Doc-GC 流程提示迁冷归档）。
