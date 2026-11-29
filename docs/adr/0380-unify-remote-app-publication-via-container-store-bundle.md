---
status: active
---

# 380. 消除宿主机裸 SQLite 双写，统一经容器内标准 Store 契约执行远端应用发布

日期：2026-11-29
状态：已采纳；演进 [ADR-0372](0372-single-control-plane-cross-env-dify-management-and-retire-legacy-tenant-setup.md) 第 2 条中远端 `gateway.db` 的写入载体实现（保留 ADR-0372「客户机 `gateway.db` 唯一真相源 + Dify 私钥不出 41」核心决策），并衔接 [ADR-0363](0363-customer-gateway-oci-container-distribution.md)（OCI 不可变容器分发）、[ADR-0376](0376-deepen-dify-package-into-unidirectional-adapter-ports.md)（`dify/` 单向适配器门面）与 [ADR-0377](0377-invert-console-host-and-move-operator-studio-to-aiops-console.md)（双端原生智能体工作台）。

## 上下文

[ADR-0372](0372-single-control-plane-cross-env-dify-management-and-retire-legacy-tenant-setup.md) 确立了「中央控制面 `41` 持有 Dify 管理员私钥并编译冻结快照、客户机 `gateway.db` 作为远端运行路由唯一真相源」的跨环境受管发布架构。落地初期，为在不预装 Python 包的客户机宿主机上操作 `gateway.db`，我们在纯标准库宿主机执行器 `src/aiops_diagnostics/onboarding/host_release_agent.py` 中编写了约 445 行裸 `sqlite3` 代码（`cmd_app_state`、`cmd_app_publish`、`cmd_app_versions`、`cmd_app_change_version`、`cmd_app_knowledge_grant`），手动重写了 `agents`、`agent_versions`、`chat_route_bindings`、`operator_apps`、`consumer_knowledge_grants` 五张核心业务表的读写事务，并由 `remote_app_management.py` 经 SSH 执行 `python3 - <subcmd> <json>` 投递脚本运行。

随着 [ADR-0363](0363-customer-gateway-oci-container-distribution.md) 完成客户机 Gateway 全面 OCI 容器化（每个客户环境均运行包含完整 `aiops-admin` 可执行文件的不可变容器 `aiops-access-<env>`），这套宿主机裸 SQLite 机制已暴露出四类结构性风险：

1. **双轨漂移风险**：同一套业务状态变更在标准领域 Store（`AgentStore`、`ChatRouteBindingStore`、`SelfServiceStore`、`KnowledgeGrants`）与 `host_release_agent.py` 裸 SQLite 两处平行维护。每当业务不变量、列定义、乐观锁逻辑或标识规范演进（例如 [ADR-0377](0377-invert-console-host-and-move-operator-studio-to-aiops-console.md) 引入 `native-(?:operator|consumer)-*` 应用 ID），都必须手写同步第二份 SQL 实现；现实中 `cmd_app_state` 就已出现列名漂移（手写查询 `agent_runs.status`，而权威 `gateway_schema` 定义列名为 `state`，错误被 `except sqlite3.OperationalError` 静默吞掉）。
2. **`root` WAL/SHM 权限污染风险**：宿主机 SSH 执行器以高权限用户启动，被迫在每次打开库文件前手写 `_drop_to_owner()` 调用 `os.setgid` / `os.setuid` 临时降权至 `gateway.db` 属主 UID/GID，以防止 `root` 遗留 `gateway.db-wal` / `gateway.db-shm` 文件锁死容器内非 root Gateway 进程的写权限。这种进程级手工降权高度脆弱，任何分支在降权前创建目录或密钥文件都会破坏文件属主。
3. **SSH Shell 参数拆参风险（`v1.43.27` 真实事故）**：控制面原通过 `python3 - <subcmd> <json>` 将整段发布快照 JSON 拼接进远程命令行参数（argv），不仅受限于操作系统 `ARG_MAX`，还因远程 shell 对 JSON 内容做空白/引号拆分直接引发了 `v1.43.27`（`#1831`）线上故障，只能靠补丁式 `shlex.quote` 勉强兜底。
4. **跨 Schema 版本写崩风险**：`host_release_agent.py` 的源码随控制面 `41` 版本下发，而客户机运行的是客户机当前部署的容器镜像。一旦控制面升级携带了新 Schema 假设并绕过 `gateway_schema.ensure()` 与标准 Store 直接对旧客户机 `gateway.db` 裸写 SQL，极易在混合版本窗口内写坏表结构或破坏旧容器运行不变量。

## 决定

### 1. 新增统一应用契约包模块 `src/aiops_diagnostics/onboarding/app_bundle.py`（`aiops-app-bundle/1`）

- 定义版本化契约常量 `APP_BUNDLE_SCHEMA = "aiops-app-bundle/1"`、受支持子命令白名单 `SUPPORTED_SUBCMDS = frozenset({"app-state", "app-publish", "app-versions", "app-change-version", "app-knowledge-grant"})` 及统一执行入口 `execute_app_bundle(bundle, *, etc_root=Path("/etc"), var_root=Path("/var/lib"))`。
- 入口强制校验协议版本 `schema == "aiops-app-bundle/1"`、子命令白名单、环境名字符白名单及 `app_id` 格式（同时兼容标准 UUID 与 ADR-0377 引入的 `native-(?:operator|consumer)-[a-z0-9_-]{1,64}`），非法请求一律 fail-closed 拒绝。
- **100% 复用既有四大标准领域 Store，禁止另写业务表裸 SQL**：
  - 复用 `AgentStore` / `AgentConfig`（`src/aiops_diagnostics/publication/agent_lifecycle.py`）管理 `agents` 与 `agent_versions`；
  - 复用 `ChatRouteBindingStore` / `RouteBindingError`（`src/aiops_diagnostics/execution/chat_route_bindings.py`）管理 `chat_route_bindings` 的 `revision` 乐观锁原子发布、撤回与历史版本恢复；
  - 复用 `SelfServiceStore`（遵循 [ADR-0376](0376-deepen-dify-package-into-unidirectional-adapter-ports.md) 适配器边界，仅经 `aiops_diagnostics.dify` 顶层门面导入，禁止深导入内部子模块）管理 `operator_apps`；
  - 复用 `KnowledgeGrants`（`src/aiops_diagnostics/consumer/knowledge_access.py`）管理 `consumer_knowledge_grants`。
- 操作 `gateway.db` 前校验库文件存在性并经权威 `gateway_schema.ensure(db_path)` 对齐表结构；消费端应用密钥（`key_content`）继续原子写入 `/var/lib/aiops-access-<env>/keys/<app_id>.key`（权限 `0600`）；输出 JSON 字典字段（`ok`、`conflict`、`refused`、`version_no`、`revision`、`state`、`action`、`versions`、`granted_knowledge_base_ids`、`operator_manifest_template`、`consumer_targets`、`channel_observed` 等）与现役调用方保持 100% 兼容。

### 2. 暴露容器内运维子命令 `aiops-admin environment-app-bundle`（有界 stdin JSON）

- 在 `src/aiops_diagnostics/admin/onboarding.py` 新增 Typer 子命令 `aiops-admin environment-app-bundle`（保留可选 `--etc-root` / `--var-root` 参数便于单元测试目录隔离，默认分别为 `/etc` 与 `/var/lib`）。
- 子命令仅从 `sys.stdin` 读取有界 JSON（上限 `512 KiB`），交由 `app_bundle.execute_app_bundle()` 执行并将结构化 JSON 结果输出至 `stdout`；遇到超限、非法 JSON、不支持的协议版本或业务拒绝时返回明确结构化错误或非零退出码。
- 因为该命令直接在客户机运行中容器 `aiops-access-<env>` 内执行，进程天然继承容器自身的非 root `run_uid:run_gid` 与挂载卷视图，且使用与线上 Gateway 完全同源的代码与 Schema 版本，从根源消除 WAL/SHM 权限污染与跨版本写库。

### 3. `remote_app_management.py` 切换至钉扎 SSH + `docker exec -i` 与 fail-closed 升级引导

- 删除 `src/aiops_diagnostics/onboarding/remote_app_management.py` 中的 `_AGENT_SCRIPT_PATH` 与 `_host_agent_source()`，不再向客户机投递 `host_release_agent.py` 源码执行应用管理操作。
- `run_remote_app_command()` 在严格校验 `environment` 字符白名单并用 `shlex.quote` 保护容器名后，经已钉扎 SSH（`host_enrollment.run_pinned_ssh`）执行：
  ```bash
  docker exec -i aiops-access-<env> /opt/aiops/venv/bin/aiops-admin environment-app-bundle
  ```
  并通过 `stdin_text` 传入封装后的 `{"schema": "aiops-app-bundle/1", "subcmd": subcmd, "payload": payload}` JSON 文本，彻底消除远程 shell argv 拆参与命令行长度隐患。
- **旧容器 fail-closed 门禁**：当目标客户机容器尚无 `environment-app-bundle` 子命令（如退出非零且 stderr 提示 `No such command` / 找不到该命令）或返回 `UNSUPPORTED_BUNDLE_SCHEMA` 时，严禁静默降级或回退裸 SQL，统一抛出 `SetupRefused("ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE")`，明确提示先对目标环境执行 OCI 升级。

### 4. `host_release_agent.py` 删除全部 SQLite 与 `cmd_app_*` 代码，回归纯宿主机执行器

- 从 `src/aiops_diagnostics/onboarding/host_release_agent.py` 彻底删除 `import sqlite3`、`_drop_to_owner`、`_open_gateway_db`、`cmd_app_state`、`cmd_app_publish`、`cmd_app_versions`、`cmd_app_change_version`、`cmd_app_knowledge_grant`、`_SCENARIO_BY_ENTRY`、`_APP_ID_RE` 及 `_COMMANDS` 中 5 个 `app-*` 映射项。
- `host_release_agent.py` 收敛为纯粹的宿主机基础设施执行器，仅保留 6 个容器生命周期与 Nginx 宿主命令（`probe`、`pull-verify`、`sync-nginx`、`switch`、`rollback`、`cold-install`），不再触碰任何业务数据库文件；同时由单元测试源码断言锁死禁止重新导入 `sqlite3` 或新增 `cmd_app_` 命令。

### 阶段合入条件、混合版本兼容与回滚策略

遵循 [`docs/agents/actions-delivery.md`](../agents/actions-delivery.md#阶段合入条件) 的可独立部署增量约束：

- **持久化 Schema 零迁移**：`src/aiops_diagnostics/gateway/gateway_schema.py` 维持 `VERSION = 4` 不变，不新增、删除或修改任何数据库表与列；历史客户机 `gateway.db` 与 `/var/lib/aiops-access-<env>/keys/*.key` 无需任何手工迁移即可直接被新契约读写。
- **受影响组件、混合版本组合与推荐部署顺序**：
  - 本阶段仅涉及 **客户机 Gateway OCI 容器镜像**（新增 `aiops-admin environment-app-bundle`）与 **41 控制面 Gateway**（`remote_app_management.py` 改走 `docker exec -i` + `aiops-app-bundle/1`）；`aiops-dify-edge`、`aiops-dify-web`、Java 执行节点与 `dify-login-proxy` 无需联动修改。
  - **推荐部署顺序**：先在管理台「版本与发版」将各客户机环境升至包含 `environment-app-bundle` 的新版 ACR 不可变 OCI 镜像，再经标准 `cd.yml` 部署新版 41 控制面 Gateway 并执行跨环境提示词/应用发布。新版客户机镜像在控制面未升级前仍可正常运行线上诊断与对话流量，零兼容性冲突。
  - **控制面先升级时的混合版本行为**：若 41 控制面先于某台客户机升级，旧客户机线上 C 端与管家端推理请求 **零受影响**（线上运行时读路径完全不变）；仅当管理员在管理台对该旧客户机点击发布、回滚或授权时，控制面显式 fail-closed 返回 `ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE`，引导管理员先在「版本与发版」点击一次约 5 秒的 OCI 容器升级再重试发布，不产生半写入或跨版本损库风险。
- **独立回滚条件**：因数据库 Schema 维持 `VERSION = 4` 且零不可逆数据结构变更，41 控制面 Gateway 与客户机 OCI 容器镜像均可随时按既有不可变制品独立无损回滚（41 制品恢复 / 客户机「版本与发版」一键回滚至 `previous_release` 不可变 `@sha256` 镜像），无需修库或人工数据回填。
- **验证与诚实边界**：自动化验证覆盖 `app_bundle` 全量 5 个子命令（含 UUID 与 `native-*` 标识、CAS 冲突 `SETUP_ROUTE_CHANGED`、版本不匹配 `SETUP_VERSION_MISMATCH`、非法 Schema 拒绝）、`aiops-admin environment-app-bundle` Typer CLI 往返、`remote_app_management` 经 `docker exec -i` 调用与旧容器 `ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE` 拒绝、`host_release_agent.py` 禁 `sqlite3` 源码断言、Dify 适配器接缝 AST 锁、零循环导入、Ruff、policy-gate 与 doc-gc；上述验证证明契约、隔离与边界正确性，**不替代**在真实 41 控制面与客户机宿主完成 OCI 升级后的真机 SSH + `docker exec` 联调验收，亦不宣称业务诊断准确率已获人工验收。

## 备选方案

1. **保留 `host_release_agent.py` 裸 SQL 作为旧容器自动回退分支**
   - *最强理由*：在 41 控制面先于客户机升级的过渡窗口内，控制面可在探测到容器缺少 `environment-app-bundle` 时自动降级回旧裸 SQL 路径，管理员无需先升级客户机容器即可完成提示词发布，短期操作最“无感”。
   - *落选原因*：保留回退分支意味着 `host_release_agent.py` 中的 ~445 行裸 SQLite、`sqlite3` 导入、`_drop_to_owner` 降权 hack 与五张表双轨逻辑全部无法清除，双轨漂移和跨 Schema 版本写崩风险将继续长期潜伏；更糟的是，低频触发的回退代码极易失鲜，一旦命中反而成为生产损库隐患。[ADR-0363](0363-customer-gateway-oci-container-distribution.md) 已使客户机 OCI 升级成为管理台一键 5 秒无损操作，直接 fail-closed 返回 `ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE` 引导先升容器，远比维护双轨回退更安全、可预期。
2. **在客户机暴露公网或内网 HTTP 管理接口供 41 直连**
   - *最强理由*：控制面可直接通过常规 HTTPS JSON 请求调用客户机 Gateway 自身进程，省去 SSH 与 `docker exec` 封装，易于复用标准 HTTP 超时、链路追踪头与错误码语义，且同样在容器进程内访问 `gateway.db`。
   - *落选原因*：客户机分散在不同网络环境且通常通过宝塔 Nginx 面向公网提供业务入口，额外开放具备修改 `chat_route_bindings`、`agents` 与写入 `.key` 文件能力的高权限 HTTP 管理接口，会显著扩大公网/跨网攻击面，并迫使平台为每台客户机单独建设、轮换和吊销管理令牌或 mTLS 证书。相比之下，41 与客户机之间本就具备受控钉扎 SSH（`host_enrollment`）运维通道，复用钉扎 SSH 叠加 `docker exec -i` 即可实现“零公网管理写面 + 容器内同源 Store 执行”。
3. **在控制面本地维护远端路由镜像再异步对账**
   - *最强理由*：管理台发布、回滚与状态查询全部在 41 本地 SQLite 即时落盘返回，完全不受客户机短时网络波动或容器升级进度影响，再由后台任务异步将状态同步到客户机。
   - *落选原因*：直接破坏 [ADR-0372](0372-single-control-plane-cross-env-dify-management-and-retire-legacy-tenant-setup.md) 确立的「客户机 `gateway.db` 唯一真相源」核心不变量。当客户机执行 OCI 回滚、开通向导重跑、发生网络分区或多人并发编辑时，双源镜像极易脑裂并造成意外覆盖；同时系统仍需为异步下发编写远端写入协议、冲突解决与对账补偿状态机，复杂度和排障成本远高于同步调用 `aiops-app-bundle/1`。

## 后果

- **收益**：
  - 远端受管应用状态读取、发布、版本列表、撤回/恢复与知识库授权 100% 收口至权威标准 Store（`AgentStore`、`ChatRouteBindingStore`、`SelfServiceStore`、`KnowledgeGrants`）与 `gateway_schema`，永久消除五张业务表的裸 SQLite 双轨漂移。
  - `host_release_agent.py` 剔除全部 `sqlite3` 与 `cmd_app_*` 逻辑（瘦身约 440 余行），回归纯粹的宿主机容器/Nginx 基础设施执行器，并由测试源码断言锁死边界。
  - 容器内执行天然使用运行中容器的非 root `run_uid:run_gid` 与同版本代码，根除 `root` WAL/SHM 权限污染与跨 Schema 版本越权写库风险；有界 stdin JSON 彻底消灭远程 shell argv 拆参与命令行长度风险（结构性杜绝 `v1.43.27` 类事故再发）。
  - 完整保留 [ADR-0372](0372-single-control-plane-cross-env-dify-management-and-retire-legacy-tenant-setup.md)「客户机 `gateway.db` 唯一真相源 + Dify 私钥不出 41」安全模型，并无缝兼容 [ADR-0377](0377-invert-console-host-and-move-operator-studio-to-aiops-console.md) 原生管家直连发版与 `native-*` 标识契约。
- **代价与限制**：
  - 41 控制面升级后，停留在旧版 OCI 镜像（尚未包含 `aiops-admin environment-app-bundle`）的客户机在完成一次「版本与发版」OCI 升级前，无法执行新的远端提示词发布/回滚或知识库授权（显式返回 `ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE`）；线上已有路由与诊断推理不受影响。
  - 远端应用管理要求目标客户机 `aiops-access-<env>` 容器处于运行态（`docker exec -i` 依赖运行中容器）；若容器停机或宿主仍停留在已退役的裸 venv 模式，需先恢复容器或按 [ADR-0363](0363-customer-gateway-oci-container-distribution.md) 完成容器化切换。
  - `aiops-admin environment-app-bundle` 对 stdin 载荷强制执行 `512 KiB` 上限，超限输入将被 fail-closed 拒绝；未来若出现超大非文本产物，应通过外部受控引用传递而非塞入该 JSON 契约包。
