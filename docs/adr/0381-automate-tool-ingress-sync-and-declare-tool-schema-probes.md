---
status: active
---

# 381. 隔离回调宿主私有 Lua、自动同步 Day-2 工具入口并声明全量工具数据面准入探针

日期：2026-11-29
状态：已采纳；补充 [ADR-0181](0181-a-tool-is-a-declaration.md)（只读工具静态声明）、[ADR-0188](0188-the-gateway-may-not-run-ahead-of-the-node.md)（网关不先于节点上线）、[ADR-0358](0358-zero-cli-self-service-environment-onboarding.md)（零命令行自助开通与数据面预检）、[ADR-0361](0361-day2-environment-release-upgrade-and-rollback.md)（Day-2 环境升级与回滚）、[ADR-0363](0363-customer-gateway-oci-container-distribution.md)（OCI 不可变容器分发）与 [ADR-0374](0374-operator-mall-settlement-verification.md)（管家端商城结算核验），并延续 [ADR-0380](0380-unify-remote-app-publication-via-container-store-bundle.md) 确立的纯宿主机执行器边界。

## 上下文

以 `v1.44.0`（[ADR-0374](0374-operator-mall-settlement-verification.md) 管家端商城结算金额核验，将只读工具由 11 项扩展至 13 项，新增 `cpms_order_settlement` 与 `cpms_order_settlement_check`）上线过程为例，仓库虽然已将工具声明收口于 `src/aiops_diagnostics/operator/operator_tools.json`、并将客户机升级收敛至阿里云 ACR 不可变 OCI 镜像，但每当新增只读工具推向生产与客户机时，仍集中暴露出三类运维摩擦：

1. **`41` 重渲染 `gateway-callback.conf` 须手工传 `--lua-directives`，极易漏掉宿主机 2 行 Lua 配置**：`deploy/node-runtime/gateway-callback.conf.template` 原仅通过 `${AIOPS_NODE_LUA_DIRECTIVES}` 占位符拼接宿主私有指令。每次工具清单变动后重跑 `tools/content/render_node_callback.py` 生成 `/etc/aiops-node-runtime/gateway-callback.conf` 时，运维必须手动记起并传入 `--lua-directives`（例如 `41` 含 OpenResty/Lua 模块的 Nginx 必需的 `lua_package_path` 与 `lua_package_cpath` 两行配置）。一旦漏传，渲染出的新配置会直接覆盖掉原文件中的两行 Lua 指令，导致 `nginx -t` 或启动报错找不到 `resty.core`；反之若直接把两行 Lua 写死在模板中，又会导致普通不含 Lua 模块的 Nginx 无法启动。
2. **客户机 Day-2 升级仅同步 `aiops-user-ingress.conf`，未同步 `/v1/internal/` 工具入口 `aiops-tool-ingress.conf`**：[ADR-0361](0361-day2-environment-release-upgrade-and-rollback.md) 与 [ADR-0363](0363-customer-gateway-oci-container-distribution.md) 已实现 Day-2 升级自动对比并原子同步公开用户入口 `aiops-user-ingress.conf` 与 `environment-user-ingress-proxy.inc`，却没有同步位于 `/www/server/panel/vhost/nginx/extension/<api_domain>/aiops-tool-ingress.conf` 的受限 `/v1/internal/` 工具回调入口。由于工具入口采用由 `operator_tools.json` 派生的逐工具精确路径白名单，客户机容器通过管理台升级到包含新工具的镜像后，如果未再手工运行 `render_node_callback.py --ingress --allow-source ...` 覆盖该文件，新工具回调就会被 `location ~ ^/v1/internal/ { return 404; }` 拦截，在运行期退化为模糊的 `cpms_unavailable`。
3. **缺少按工具声明的数据面表/列准入探针，库表方言差异上线后才暴露**：`src/aiops_diagnostics/onboarding/data_preflight.py` 此前只校验 12 张基础表的只读权限（`REQUIRED_MYSQL_TABLES`）与 2 条复合索引（`REQUIRED_MYSQL_INDEXES`），并未按单个工具声明其依赖的 MySQL 库、表与必需列。`v1.44.0` 上线商城结算核验时，`qumall_mall.shop_level` 使用 BIGINT 软删列 `deleted_at`（有效行为 `deleted_at IS NULL OR deleted_at = 0`）而非 `del_flag`，以及 `qumall_mall.{order_info,order_item,shop_info,shop_level}` 的具体列方言差异，因缺少工具级前置准入探针而直到实网运行期才暴露；同时仓库也缺少 CI 守卫来强制未来新增第 14 个工具时同步登记其数据面依赖。

## 决定

### 1. 回调 Nginx 宿主私有 Lua 物理隔离

- 在 `deploy/node-runtime/gateway-callback.conf.template` 的 `http {` 块内紧邻 `${AIOPS_NODE_LUA_DIRECTIVES}` 新增通配符包含指令：
  ```nginx
  include ${AIOPS_NODE_CONFIG}/lua-*.conf;
  ```
- **保留 `${AIOPS_NODE_LUA_DIRECTIVES}` 占位符与 `tools/content/render_node_callback.py --lua-directives` 参数**，保证既有渲染命令行与单测完全兼容。
- **物理隔离效果**：
  - 不含 Lua 模块的普通 Nginx 宿主机在 `${AIOPS_NODE_CONFIG}` 目录中不存在 `lua-*.conf` 文件时，Nginx 原生通配符 `include` 匹配零文件并自动跳过，零配置负担；
  - 含 Lua 模块的宿主机（如 `41`）只需在 `${AIOPS_NODE_CONFIG}/lua-local.conf` 一次性落盘 `lua_package_path` / `lua_package_cpath` 两行私有配置，此后无论因工具清单变更重渲染多少次 `gateway-callback.conf`（即使不传 `--lua-directives`），宿主私有 Lua 指令均稳定保留、永不丢失。
- 由 `tests/test_node_runtime_deploy.py` 使用真实 `nginx` 进程覆盖双场景验证（无 `lua-*.conf` 零文件启动通过 + 放置 `lua-local.conf` 后不传 `--lua-directives` 重渲染仍加载生效）。

### 2. Day-2 升级自动同步 `aiops-tool-ingress.conf`（严守逐工具精确路径安全防线）

保持 `deploy/node-runtime/gateway-callback-locations.conf.template` 与 `render_node_callback.render_ingress` 确立的**逐工具精确路径正则**（`AIOPS_NODE_TOOL_NAMES`、`AIOPS_NODE_TOOL_PATHS`）、逐 `location` 强制 HTTPS（`$https != "on"` 拒绝）与来源 IPv4 白名单（`$realip_remote_addr`）防线零放松，并在升级链路三处贯通自动同步与原子回滚：

- **`src/aiops_diagnostics/onboarding/host_release_agent.py`**（严格维持 ADR-0380 纯宿主机执行器边界，保持零 `sqlite3`、零 `cmd_app_*`）：
  - `cmd_probe`：当 `api_domain` 存在时，额外只读读取 `NGINX_VHOST_EXT_BASE / api_domain / "aiops-tool-ingress.conf"`，存在则返回 `tool_conf` 文本，否则返回空串 `""`，保持全部既有返回字段兼容；
  - `cmd_sync_nginx`：当暂存目录包含 `stage / "aiops-tool-ingress.conf"` 时，与 `aiops-user-ingress.conf`、`environment-user-ingress-proxy.inc` 一并执行字节级比对、在 `0700` 备份目录归档原文件、原子写入（`0644`）并执行 `nginx -t` 守卫（校验失败立即恢复全部备份）；返回体新增 `"tool_nginx_changed": bool`，同时 `"nginx_changed"` 保持为任意受控入口发生变更的并集；
  - `_restore_nginx_backup`、`cmd_switch` 与 `cmd_rollback`：备份目录含 `aiops-tool-ingress.conf` 时一并原子恢复；`cmd_switch` 待新容器 `/health` 校验通过后再执行 `nginx -s reload`，异常时自动连同旧容器与 Nginx 备份整体回退；人工触发 `cmd_rollback` 时同样自动恢复 `aiops-tool-ingress.conf` 备份、校验并重载。
- **`src/aiops_diagnostics/onboarding/release_worker.py`**：
  - 新增 `_extract_allowed_tool_sources(tool_conf)`：从客户机现役 `aiops-tool-ingress.conf` 解析 `if ($realip_remote_addr !~ "^(...)$")` 中的已批准来源 IPv4 列表（将 `[.]` 还原为 `.`、逐项按规范 IPv4 校验并去重保序），确保升级完整沿用客户机既有获批来源而不手工硬编码；
  - 新增 `_render_revision_tool_ingress(root, revision, local_port, sources)`：仅通过只读 `git show <revision>:...` 读取目标修订的 `src/aiops_diagnostics/operator/operator_tools.json`、`deploy/node-runtime/gateway-callback-locations.conf.template` 与 `ops/nginx/dify-consumer-callback.conf`（绝不改动工作树），按与 `render_node_callback.render_ingress` 一致的逐工具精确白名单规则渲染目标版 `aiops-tool-ingress.conf` 并计算 `tool_ingress_sha256`；
  - `probe_customer_release_state`：依据 `tool_conf` 输出 `tool_ingress_present` 与规范化后的 `current_tool_ingress_sha256`；
  - `execute_environment_upgrade_job`：仅当探测到客户机已存在现役 `aiops-tool-ingress.conf` 且可解析出合法来源 IPv4 时，渲染目标修订的 `aiops-tool-ingress.conf` 并投递至暂存目录交由 `cmd_sync_nginx` / `cmd_switch` 原子同步；若客户机原本无 `aiops-tool-ingress.conf`，则自动跳过，绝不擅自为未开通环境新增 `/v1/internal/` 暴露面。
- **`src/aiops_diagnostics/onboarding/release_governance.py`**：
  - 在 `collect_git_annotated_releases`、`save_release_catalog` 与 `build_release_overview` 中非破坏性扩展 `tool_ingress_sha256` 与 `tool_ingress_changed` 字段，在管理面版本差异视图直观展示工具入口是否需要同步；历史目录条目缺失该字段时平滑默认空串 / `False`，不影响既有字段与前端消费。

### 3. 全量 13 工具 `TOOL_SCHEMA_PROBES` 与只读 `toolpack_preflight` 动作（零改动 `operator_tools.json` 原始字节）

- **严守 `operator_tools.json` 原始字节零变动**：`src/aiops_diagnostics/execution/node_capabilities.py` 与 `src/aiops_diagnostics/onboarding/overview.py` 通过 `operator_tools.json` 文件原始字节的 SHA-256（`tools_sha256`）校验现役 Java 执行节点兼容性。本决定不在 `operator_tools.json` 中塞入任何探针元数据，而是将数据面表/列准入声明独立收口在 `onboarding/data_preflight.py`。
- **全量 13 工具探针注册表与纯只读评估器（`src/aiops_diagnostics/onboarding/data_preflight.py`）**：
  - 定义静态映射 `TOOL_SCHEMA_PROBES: dict[str, tuple[dict[str, Any], ...]]`，显式覆盖 `operator_tools.names()` 全部 13 个声明工具。每条探针以纯只读静态字典声明 `database`、`table`、`required_columns`（非空字符串元组）与 `note`（简明中文说明）；无需额外专有库表或纯内存确定性计算的工具则显式映射为 `()` 或其依赖基础表，杜绝隐式遗漏。
  - `cpms_order_settlement` 与 `cpms_order_settlement_check` 显式声明对 `qumall_mall.shop_level`（含 `id`、`tenant_id`、`deleted_at` 等实际查询列）及 `src/aiops_diagnostics/data/sources.py` 中商城结算 SQL 真实涉及的表与列，绝不编造不存在的表名或列名。
  - 提供纯只读、零秘密评估函数 `evaluate_toolpack_readiness(observed_tables=..., *, preflight_report=...)`，输出结构化报告（`schema: "aiops-toolpack-preflight/1"`、`total_tools`、`ready_tools`、`blocked_tools`、`all_ready`），逐工具标明缺表或缺失列名，严禁回显凭据、主机地址或真实业务行。
- **CI 静态全覆盖门禁（`tests/operations/test_operator_tools.py`）**：
  - 新增 `test_every_declared_operator_tool_has_explicit_schema_probe_mapping()`，断言 `set(data_preflight.TOOL_SCHEMA_PROBES) == set(operator_tools.names())` 及每条探针结构完整。未来新增第 14 个工具若漏登数据面探针，CI 立即红灯阻断。
- **暴露受控只读动作 `toolpack_preflight`（`wizard_dispatch.py` 与 `self_service_bridge.py`）**：
  - 在 `src/aiops_diagnostics/onboarding/wizard_dispatch.py`（`SUPPORTED_WIZARD_ACTIONS`）与 `services/dify-console-bridge/dify_console_bridge/self_service_bridge.py`（`_WIZARD_ACTIONS`）同步加入只读动作 `"toolpack_preflight"`，保持两侧动作白名单严格一致（18 项）。
  - 在 `WizardRuntimeHooks` 增加可选只读钩子 `toolpack_probe_runner`；派发时严格校验目录授权、精确字段白名单（仅允许 `{"environment"}` 或可选 `{"environment", "tools"}`，且 `tools` 必须为已声明工具名子集）与宿主已引导钉扎前提（未引导返回 `ENVIRONMENT_HOST_NOT_ENROLLED`）；未注入钩子时返回干净的只读不可用错误码（绝不直连真实主机），调用 `data_preflight.evaluate_toolpack_readiness` 并经 `wizard_jobs.sanitize_public_dict` 净化后返回。

### 阶段合入条件、混合版本兼容与回滚策略

遵循 [`docs/agents/actions-delivery.md`](../agents/actions-delivery.md#阶段合入条件) 的可独立部署增量要求：

- **Schema 零迁移与工具摘要零变动**：
  - `src/aiops_diagnostics/gateway/gateway_schema.py` 维持 `VERSION = 4` 不变，无任何数据库表/列变更；
  - `src/aiops_diagnostics/operator/operator_tools.json` 保持字节零变动，`tools_sha256` 完全不变，绝不触发 [ADR-0188](0188-the-gateway-may-not-run-ahead-of-the-node.md) / `node_capabilities.require_compatible` 对 `41` 现役 Java 执行节点的 `SETUP_EXECUTOR_INCOMPATIBLE` 不兼容阻断，Java 执行节点无需重建或重启。
- **受影响组件、混合版本兼容与滚动顺序**：
  - 本阶段仅涉及 **41 控制面 Gateway**（`host_release_agent.py`、`release_worker.py`、`release_governance.py`、`data_preflight.py`、`wizard_dispatch.py`）、**36 `aiops-dify-edge`**（`self_service_bridge.py` 白名单新增 `toolpack_preflight`）与 **回调模板资产**（`deploy/node-runtime/gateway-callback.conf.template`）；客户机运行中容器的既有线上推理路径、Java 执行节点、`aiops-dify-web` 与 `dify-login-proxy` 均不受破坏。
  - **无 `aiops-tool-ingress.conf` 旧环境平滑升级**：目标客户机不存在 `aiops-tool-ingress.conf` 时，`probe` 返回空串、升级自动跳过工具入口同步、差异视图默认 `tool_ingress_changed: False`，不引入多余错误也不扩大暴露面。
  - **推荐部署顺序**：`41` 控制面 Gateway 与 `36` `aiops-dify-edge` 可独立滚动；推荐先经标准 `cd.yml` 部署新版 `41` 控制面 Gateway，再滚动更新 `36` `aiops-dify-edge`（避免旧控制面拒收 `toolpack_preflight`）。`41` 宿主机在下次重渲染 `gateway-callback.conf` 前，先将现役两行 `lua_package_*` 写入 `/etc/aiops-node-runtime/lua-local.conf` 即可完成一次性物理隔离，旧 `--lua-directives` 参数持续兼容。
- **独立无损制品回滚**：
  - 控制面 `41` Gateway 与 `36` `aiops-dify-edge` 可随时按既有不可变制品独立回滚，无需修库或人工迁移；
  - 客户机升级若在 `aiops-tool-ingress.conf` 同步阶段遇 `nginx -t` 失败、容器 `/health` 失败或运维触发一键 `environment_rollback`，均由 `host_release_agent.py` 从 `0700` 备份目录原子还原全部受控 Nginx 入口文件与上一 `@sha256` 容器镜像。
- **验证与诚实边界**：自动化验证覆盖真实 `nginx` 验证 `lua-*.conf` 双场景、`_extract_allowed_tool_sources` / `_render_revision_tool_ingress` 精确渲染、`cmd_sync_nginx` / `cmd_switch` / `cmd_rollback` 同步与异常恢复、`host_release_agent.py` 零 `sqlite3` / 零 `cmd_app_*` 守卫、`TOOL_SCHEMA_PROBES` 全量 13 工具 CI 覆盖锁、`evaluate_toolpack_readiness` 缺表/缺列/脱敏单测、`toolpack_preflight` 权限与字段白名单测试以及 `policy-gate` / `doc-gc` / `test_readme_architecture.py`；上述自动化测试证明模板、同步回滚机制与探针契约正确性，**不替代**真机环境下的实网升级联调或生产数据库实测，亦不宣称业务诊断准确率已获人工验收。

## 备选方案

1. **放宽回调 Nginx 正则，改为 `/v1/internal/operator-runs/` 宽前缀转发**
   - *最强理由*：彻底省去每新增工具都要重渲染 `gateway-callback.conf` 与客户机 `aiops-tool-ingress.conf` 的同步步骤，工具列表无论怎样增长，Nginx 入口均零配置漂移，实现成本最低、表面最省心。
   - *落选原因*：直接削弱边缘代理层的纵深防御与最小暴露面边界（参见 [ADR-0181](0181-a-tool-is-a-declaration.md)、[ADR-0274](0274-bounded-shared-execution-ingress.md) 与 `tools/content/render_node_callback.py`）。宽前缀正则会放行未声明工具名、多余路径尾段（如给无尾段 `/chSite/page` 拼接任意子路径）乃至尚未获批暴露的内部路径，使网络边界退化为单点依赖应用层校验。将逐工具精确白名单纳入 Day-2 自动化渲染、备份与 `nginx -t` 守卫，既完整保留安全边界，又根除了手工漏同步。
2. **将 `schema_probe` 直接内嵌进 `src/aiops_diagnostics/operator/operator_tools.json`**
   - *最强理由*：研发人员新增工具时可在同一个 JSON 对象内紧挨 `request` 与 `evidence_fields` 一并声明数据面表/列依赖，形式上最接近“单一文件全声明”，减少跨文件对照。
   - *落选原因*：`execution/node_capabilities.py` 与 `onboarding/overview.py` 以 `operator_tools.json` 文件原始字节的 SHA-256（`tools_sha256`）作为 Gateway 与 Java 执行节点的运行时兼容契约（[ADR-0188](0188-the-gateway-may-not-run-ahead-of-the-node.md)）。一旦向该文件塞入仅服务开通预检的 `schema_probe` 字段，不仅立刻改变 `tools_sha256` 并阻断 `41` 现役 Java 节点（被迫无谓重建并重启运行中节点），而且今后每次修正探针列名或中文说明都会再次触发全网节点不兼容；此外，`operator_tools.json` 刻意不包含物理库表名，不应把底层 MySQL 结构泄漏进执行节点契约。将 `TOOL_SCHEMA_PROBES` 独立放在 `onboarding/data_preflight.py` 并由 `tests/operations/test_operator_tools.py` 做静态全集合等式锁守卫，既能获得同等的“漏登即红灯”保证，又维持了 `operator_tools.json` 零字节变动。
3. **在 GitHub-hosted `ci.yml` 增加 `mvn package` 自动构建 Java 执行节点**
   - *最强理由*：可在每次 PR 的公网 CI 中直接编译打包 `services/execution-node` 并校验 JAR 产物，自动暴露 Java 编译问题与依赖变动，无需仅靠 `source_digest.py` 源码摘要与内网构建机分步核对。
   - *落选原因*：`services/execution-node/pom.xml` 显式依赖公司内部预置包 `com.aizuda:snail-ai-agent-executor-starter:1.1.1`，该构件并不存在于 Maven Central，GitHub-hosted 公网 runner 无法拉取。在 `ci.yml` 中启用 `mvn package` 要么导致所有公网 PR 稳定失败，要么迫使仓库向公网 CI 暴露私有制品库凭据或提交内部二进制包，违背仓库凭证与安全隔离红线。因此维持 ADR-0188 确立的「公网 CI 校源码摘要 + 内网部署校 JAR 摘要」边界，并靠本 ADR 零改动 `operator_tools.json` 减少不必要的 Java 节点重建。

## 后果

- **收益**：
  - 回调 Nginx 模板通过 `include ${AIOPS_NODE_CONFIG}/lua-*.conf;` 与宿主私有 Lua 指令物理隔离，带 Lua 宿主（如 `41`）一次落盘后重渲染不再丢失配置，普通 Nginx 零文件自动跳过且保留 `--lua-directives` 向后兼容。
  - 客户机 Day-2 升级与一键回滚在不放松逐工具精确路径正则与来源 IPv4 白名单的前提下，自动完成 `aiops-tool-ingress.conf` 的解析、按修订渲染、`0700` 备份、`nginx -t` 校验、`/health` 后热重载及失败/回滚原子恢复，并在 `release_governance` 清晰展示 `tool_ingress_changed`。
  - `TOOL_SCHEMA_PROBES` 覆盖全部 13 个现役工具并由 `tests/operations/test_operator_tools.py` 静态锁死（新增工具漏登探针即 CI 红灯），搭配受控只读 `toolpack_preflight` 动作，使 `qumall_mall.shop_level.deleted_at` 类库表方言差异在上线前即可零秘密暴露。
  - `gateway_schema.py`（`VERSION = 4`）与 `operator_tools.json`（`tools_sha256`）均保持零改动，零数据库迁移、零现役 Java 节点不兼容阻断，支持各组件独立滚动与无损回滚。
- **代价与限制**：
  - 带 Lua 模块的宿主（如 `41`）需执行一次一次性落盘操作，将现役两行 `lua_package_*` 写入 `${AIOPS_NODE_CONFIG}/lua-local.conf`，此后才彻底告别手工传 `--lua-directives`。
  - Day-2 工具入口自动同步仅作用于已存在合法 `aiops-tool-ingress.conf`（含标准 `$realip_remote_addr` 来源 IPv4 白名单）的客户机；尚未开通工具入口或手工改写过非标准 Nginx 规则的客户机仍按标准开通/核对流程处理，升级不会静默新增 `/v1/internal/` 入口。
  - `TOOL_SCHEMA_PROBES` 校验的是数据面表/列存在性（schema readiness），不能替代真实业务数据语义验收、MySQL 排序规则（collation）兼容性实测或查询索引性能验证；`toolpack_preflight` 在主机未引导或未绑定 `toolpack_probe_runner` 钩子时严格 fail-closed 拒绝，不执行越权直连。
  - 受 `com.aizuda:snail-ai-agent-executor-starter:1.1.1` 内部依赖限制，GitHub-hosted `ci.yml` 仍不直接执行 `mvn package` 构建 Java 执行节点，节点源码改动仍须沿用 ADR-0188 规程在内网构建并同步 `images.lock.json`。
