---
status: active
---

# 382. 在飞任务优雅排空、控制面 41 受控 OCI 模式与单命令版本准备

日期：2026-11-29
状态：已采纳；补充 [ADR-0348](0348-release-on-main-sha-dispatch.md)（`main` SHA 显式版本发布）、[ADR-0361](0361-day2-environment-release-upgrade-and-rollback.md)（Day-2 环境升级与原子回滚）、[ADR-0362](0362-public-openapi-single-source-user-ingress.md)（公开 OpenAPI 驱动用户入口对齐）、[ADR-0363](0363-customer-gateway-oci-container-distribution.md)（客户机 OCI 容器分发）与 [ADR-0380](0380-unify-remote-app-publication-via-container-store-bundle.md)（宿主机执行器零 SQLite 写入边界），不改变现役控制面 `.github/workflows/cd.yml` 作业拓扑与 `gateway_schema` 版本。

## 上下文

随着 [ADR-0363](0363-customer-gateway-oci-container-distribution.md) 完成客户机 Gateway 阿里云 ACR 不可变 OCI 镜像分发、[ADR-0380](0380-unify-remote-app-publication-via-container-store-bundle.md) 收口远端应用发布至容器内标准 Store 契约、[ADR-0381](0381-automate-tool-ingress-sync-and-declare-tool-schema-probes.md) 实现工具入口自动同步与数据面探针门禁，秒级 OCI 发版链路已经成熟。但在发版动作变得足够轻量、频次明显提高之后，系统暴露出三类三阶运行行为与交付治理风险：

1. **高频升级直接重启容器，打断 30–55 秒在飞诊断并暴露 `QA_INTERRUPTED_BY_RESTART`**：无论是客户机在管理台一键触发 `host_release_agent.py` `cmd_switch`，还是控制面 `41` 通过 `deploy/deploy-41.sh` 执行 `systemctl restart aiops-gateway-41.service`，切换前均未检查目标实例 `gateway.db` 中是否存在正在进行的诊断或异步分析任务。由于一次完整的订单/站点/结算诊断通常持续 30–55 秒，直接重启进程会触发新实例启动时的 `recover_interrupted_jobs()` 将在飞作业统一标为失败，终端用户在问答界面直接看到 `QA_INTERRUPTED_BY_RESTART`。
2. **控制面 `41` 与客户机仍存在 `editable venv` 与只读 OCI 容器的运行形态分叉**：所有客户机已统一运行基于不可变 `@sha256` 镜像的只读 Docker 容器（平铺 systemd unit + `container.env`），但控制面 `41` 至今仍沿用 `/opt/aiops-41/.venv` 的 `editable venv` 加 `rsync` 同步 `src/` 模式。这种分叉导致依赖漂移仍需人工走独立更新流程（`docs/agents/env-41-dependency-update.md`），且运维与排障被迫长期维护两套运行心智；同时 `41` 又不能简单放入网页发版台自升级，也不能在未验证前一步硬切破坏现役 `cd.yml` 交付通路。
3. **每次发版批次准备需手工同步 4 处版本号、`RELEASE-NOTES.md` 章节与 `user_ingress_manifest`，极易遗漏**：按 [ADR-0348](0348-release-on-main-sha-dispatch.md) 与 `tests/test_release_version.py` 的契约，每次准备正式版本批次必须同步更新 `VERSION`、`pyproject.toml`（`[project].version`）、`src/aiops_diagnostics/__init__.py`（`__version__`）与 `uv.lock`（仅本项目 `aiops-diagnostics` 包块），在同 PR 由人撰写 `RELEASE-NOTES.md` 的 `## [X.Y.Z]` 章节，并确保 `ops/nginx/environment-user-ingress.conf` / `ops/nginx/environment-user-ingress-routes.txt` 与 `src/aiops_diagnostics/gateway/user_ingress_manifest.py` 渲染输出严格一致。此前缺乏单命令收口工具，完全依赖人工逐文件修改，容易发生版本号漂移、误改 `uv.lock` 其他依赖块或漏更入口清单，到 CI 阶段才暴露返工。

## 决定

### 1. 在飞任务优雅排空门（Graceful Drain）

在客户机切换与控制面 `41` 重启前建立统一的**只读、有界、默认 fail-closed** 在飞任务排空门，状态列口径严格对齐权威 `src/aiops_diagnostics/gateway/gateway_schema.py` 与 `GatewayStore.recover_interrupted_jobs()` 覆盖的全部 4 张重启敏感表（`agent_runs.state IN ('issued', 'running')`、`async_jobs.status IN ('queued', 'running')`、`assistant_questions.status IN ('queued', 'running')`、`health_report_jobs.status IN ('queued', 'running')`，杜绝将 `agent_runs.state` 误写为 `status` 的历史列名漂移）：

- **客户机侧（`host_release_agent.py` + `release_worker.py` + `wizard_dispatch.py` + `aiops-environment-releases.tsx`）**：
  - 在 `src/aiops_diagnostics/onboarding/host_release_agent.py` 新增纯只读探测函数 `_count_in_flight_jobs(db_path)` 与有界等待函数 `_wait_for_drain(db_path, *, timeout_sec=45.0, poll_interval=1.0)`。
  - 数据库访问**强制使用只读 URI**：`sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=3.0)`（当 `-wal` / `-shm` 侧文件均不存在时附带 `&immutable=1`），绝不使用读写模式、绝不在 `root` 身份下创建 `gateway.db-wal` / `gateway.db-shm` 文件。仅当库路径确实不存在或表缺失时安全返回 `0`；目录、悬空符号链接或其他不可读取的库路径不得按空库放行；若查询期间遭遇 SQLite 锁竞争（`locked` / `busy`），在有界窗口内持续重试，超时后明确 fail-closed 抛出 `IN_FLIGHT_JOBS_ACTIVE:db_locked=1`（其他非缺表查询异常抛出 `IN_FLIGHT_DRAIN_FAILED`），绝不将锁超时静默吞成 `0` 放行重启。
  - **精化并严守 ADR-0380 宿主机边界**：`host_release_agent.py` 继续严禁任何 `cmd_app_*` 命令与任何 SQLite 写操作（`INSERT`/`UPDATE`/`DELETE`/`BEGIN IMMEDIATE`/`_drop_to_owner`/`_open_gateway_db`），仅允许上述只读 `?mode=ro` 排空查询，并由 `tests/dify/test_remote_app_management.py` 源码断言锁死该架构不变量。
  - 在 `cmd_switch` 改写 `container.env` 与执行 `systemctl restart` **之前**调用 `_wait_for_drain`（除非载荷显式指定 `force_drain=True`）。若在有界窗口内（默认 `45` 秒）排空完成则继续切换；若超时后仍有活跃任务或数据库持续锁冲突，立即 fail-closed 抛出 `IN_FLIGHT_JOBS_ACTIVE`（附 4 表活跃计数或 `db_locked=1`），**绝不修改 `container.env`，也绝不触发多余的 `systemctl restart`**（仅清理暂存目录并在 `nginx_changed` 时恢复并 `nginx -t && nginx -s reload` 还原旧 Nginx 路由），保证旧容器零中断跑完当前在飞任务。
  - 失败候选的入口回退按本次写入摘要恢复：升级前缺失的同批受管文件仅在内容仍由本轮持有时删除；用户入口和代理 include 有任一外部改动时整对保留。配置检查失败、排空拒绝和自动切换回退复用此规则。已成功升级后的手动回滚仍仅恢复既有备份文件，并沿用现行公开入口验收，不在此处变更其合同。
  - 在 `src/aiops_diagnostics/onboarding/wizard_dispatch.py` 的 `environment_upgrade` 载荷白名单中新增可选字段 `force_drain`（严格 `bool`，默认 `False`）与 `drain_timeout_sec`（可选 `int`，范围 `0 <= x <= 300`，默认 `45`），经 `src/aiops_diagnostics/onboarding/release_worker.py` 透传至 `host_release_agent.py`；在 `services/aiops-console/src/components/aiops-environment-releases.tsx` 升级操作区提供默认**不勾选**的「强制立即切换（跳过在飞诊断排空等待）」复选框，仅在运维人员明确确认时传入 `force_drain: true`。
  - 客户机一键紧急回滚（`environment_rollback` / `cmd_rollback`）自动跳过在飞排空等待，确保故障止血零延迟。
- **控制面 `41` 侧（`deploy/deploy-41.sh`）**：
  - 在既有 `src/` 同步远端块与新增受控 OCI 远端块中，于替换源码 / `container.env` 与重启 `aiops-gateway-41.service` **之前**，当非 `--rollback-to` 且未设置 `--force-drain` / `FORCE_DRAIN=1` 时，通过 `runuser -u aiops41` 以只读 URI（`file:<db>?mode=ro`）查询上述全部 4 张表（`agent_runs.state`、`async_jobs.status`、`assistant_questions.status`、`health_report_jobs.status`），按 `DRAIN_TIMEOUT_SEC`（默认 `45` 秒）轮询等待排空，遇 SQLite 锁竞争在截止窗口内重试、超时仍锁定时返回失败拒绝切换。
  - 若排空超时，或无法读取配置指向的 Gateway 数据库（含缺失或查询失败），输出对应原因和 `in-flight-drain=refused`，以非零状态中止，**不替换源码、不改写配置、不重启旧服务**。不再按原规则将不可读数据库视为可放行；只有成功读取且尚无相关表的初始化库可以放行。
  - 支持显式 `--force-drain` 参数（或 `FORCE_DRAIN=1` 环境变量）按需跳过排空；`--rollback-to <sha>` 紧急回滚同样自动跳过排空等待，保证故障恢复不被阻塞。

### 2. 控制面 `41` 受控 OCI 模式与防自举死锁

遵循「切换与退役两步分离」原则，在不改动现役 `41` 默认行为与 `.github/workflows/cd.yml` 作业拓扑的前提下，打通控制面 `41` 向只读 OCI 容器同构演进的受控通道：

- **保留外部触发与网页自升级硬拒**：`.github/workflows/cd.yml`（经自托管 runner 与 `dev-host` 产物身份门禁）继续作为部署控制面 `41` 的唯一自动化通道；`wizard_dispatch.py` 对 `environment == "41"` 发起的网页 `environment_upgrade` 与 `environment_rollback` 永久保持硬拒（`ENVIRONMENT_CONTROL_PLANE_USE_CD`），从架构上杜绝控制面自举死锁。
- **双平面执行依赖边界与 `openssh-client` / 最小 passwd 映射**：
  - `aiops-gateway-41` 进程内需要直接调用 `ssh` / `scp` / `ssh-keygen` / `ssh-keyscan` 完成客户主机钉扎登记、实时发现与远程应用包发布（`host_enrollment.py`、`wizard_runtime.py`、`remote_app_management.py`），客户机实例亦可能启用 SSH 数据隧道（`data/sources.py`）；故在 `ops/environments/gateway/Dockerfile` 底座层预装 `openssh-client`，并通过只读挂载最小 3 行 `/etc/aiops-41/container.passwd:/etc/passwd:ro`（由 `container_registry.render_control_plane_passwd()` 定义并由 `deploy/deploy-41.sh --oci-image` 原子写入与备份回滚，仅映射 `root`、`nobody` 与 `aiops41` UID/GID，不暴露宿主机其他账号）满足 OpenSSH 在 `--user ${RUN_UID}:${RUN_GID}` 下的 `getpwuid` 校验。`deploy/deploy-41.sh --oci-image` 切换前的非 root 只读隔离冒烟阶段会以实际 `${RUN_UID}:${RUN_GID}` 挂载该最小 passwd 文件并离线实跑 `ssh -F /dev/null -G 127.0.0.1` 校验上述 4 个可执行文件与 UID 映射（缺失或失败即 `oci-runtime-deps=refused` 拒切，不碰旧服务）。
  - 异步 `wizard_jobs` 执行器（`wizard_worker.py` / `PinnedCustomerHost.from_central()`）所依赖的 `dev-host` 仅运行于**开发宿主**的 `aiops-admin environment-task-worker`（`task_ssh_runner.py`）；按服务器开发共识（`Host Fleet And Multi-Host Development`），服务宿主 `41` 绝不加入开发平面、亦不向容器内注入 `dev-host`。
- **同构容器 systemd 单元渲染器（`container_registry.render_control_plane_systemd_unit()`）**：在 `src/aiops_diagnostics/onboarding/container_registry.py` 新增 `render_control_plane_systemd_unit(env="41")` 与 `render_control_plane_passwd(run_uid, run_gid, env="41")`，生成与客户机平铺容器单元完全同构的 `systemd` 配置——使用 `--read-only`、`--network host`、`--user ${RUN_UID}:${RUN_GID}`、`--tmpfs /tmp:rw,noexec,nosuid,size=64m`、`--security-opt no-new-privileges:true`、`--cap-drop ALL`、`EnvironmentFile=/opt/aiops-41/container.env`，只读挂载 `/etc/aiops-41:/etc/aiops-41:ro` 与 `/etc/aiops-41/container.passwd:/etc/passwd:ro`、读写挂载 `/var/lib/aiops-41:/var/lib/aiops-41:rw`（含客户主机清单与私钥目录），并强制使用 `@sha256:<64hex>` 不可变镜像摘要、严禁 `:latest`。
- **可选 `--oci-image` 受控切换模式（`deploy/deploy-41.sh`）**：为 `deploy/deploy-41.sh` 新增可选参数 `--oci-image <repo>@sha256:<64hex>`，严格按正则校验镜像引用格式（拒绝 `:latest`、缺 `@sha256`、含空白或 shell 元字符），仅与 `--commit` / `--rollback-to` 配合使用并支持 `--dry-run` 完整预览。传入 `--oci-image` 时不打包上传 `src/` tarball，而是执行独立受控 OCI 远端切换块（拉取不可变镜像、核验 `__version__` 与 `openssh-client` 依赖、执行在飞排空、原子备份并替换 `/opt/aiops-41/container.env`、重启服务与 `/health` 自检，失败自动回退 `container.env.bak`）。未显式传入 `--oci-image` 时，继续平滑沿用默认 `src/` 同步路径；具体分步切换与回退操作收口至 [`ops/environments/gateway/README.md`](../../ops/environments/gateway/README.md)。

### 3. 单命令版本准备工具（`tools/content/prepare_release.py`）

在 `tools/content/prepare_release.py`（严格落在 `tools/content/` 以通过 `tests/test_repository_layout.py` 归属检查，并在 [`tools/README.md`](../../tools/README.md) 登记）提供无副作用纯函数与 CLI 入口，统一收口版本批次准备与一致性检查：

- **CLI 契约**：必填 `--version X.Y.Z`（严格校验裸 SemVer `^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$`，拒绝 `v` 前缀或前导零），提供互斥模式 `--check`（默认）与 `--write`，支持 `--root <repo_root>`（用于单测隔离）与可选 `--skip-ingress-check`（默认不跳过）。
- **`--write` 原子同步 4 处版本号并强校发布说明**：精确同步 ① `VERSION`（`<version>\n`）、② `pyproject.toml` 中 `[project]` 段的 `version = "<version>"`、③ `src/aiops_diagnostics/__init__.py` 的 `__version__ = "<version>"`、④ `uv.lock` 中仅 `name = "aiops-diagnostics"` 对应 `[[package]]` 块的 `version = "<version>"`（绝不触碰任何第三方依赖版本）；同时检查 `RELEASE-NOTES.md` 是否已包含 `## [<version>]` 章节，缺失时明确报错非零退出，**严禁工具自动编造面向用户的发布说明**。
- **`--check` 只读核验**：核验上述 4 处版本号与目标版本完全一致、`RELEASE-NOTES.md` 包含目标章节，以及（未传 `--skip-ingress-check` 时）`ops/nginx/environment-user-ingress.conf` 与 `ops/nginx/environment-user-ingress-routes.txt` 与 `user_ingress_manifest` 渲染输出字节对齐，任一漂移返回非零退出码。

### 4. 阶段合入条件、混合版本兼容与回滚策略

遵循 [`docs/agents/actions-delivery.md`](../agents/actions-delivery.md#阶段合入条件) 的可独立部署增量约束：

- **持久化 Schema、CD 拓扑与默认部署路径零破坏**：
  - `src/aiops_diagnostics/gateway/gateway_schema.py` 维持 `VERSION = 4` 不变，无任何数据库表/列迁移；
  - `.github/workflows/cd.yml` 作业拓扑、审批门与触发契约零改动；
  - 默认 `deploy/deploy-41.sh --commit <sha>` 完整兼容现役 `41` 宿主机既有 `editable venv` + `src/` 同步模式，所有新能力均为默认安全保护（默认排空、默认不强制）或按需显式启用（`--oci-image`、`--force-drain`、`force_drain`）。
- **受影响组件、混合版本组合与推荐部署顺序**：
  - 本阶段仅涉及 **41 控制面 Gateway**（`host_release_agent.py`、`release_worker.py`、`wizard_dispatch.py`、`container_registry.py`）、**36 `aiops-dify-edge`（`aiops-console` 静态构建产物）**、**部署脚本 `deploy/deploy-41.sh`** 及 **仓库发版准备脚本 `tools/content/prepare_release.py`**；客户机既有容器线上推理路径、Java 执行节点、`aiops-dify-web` 与 `dify-login-proxy` 均零变动。
  - **混合版本兼容**：`host_release_agent.py` 随控制面每次升级经 SSH stdin 投递执行，无需客户机预先升级镜像即可对任意现役客户机容器启用只读 `?mode=ro` 在飞排空；若 `aiops-console` 早于控制面升级且操作者勾选「强制立即切换」，旧控制面白名单会 fail-closed 返回 `ENVIRONMENT_WIZARD_INVALID`（默认不勾选时完全兼容）。因此**推荐顺序**为先经标准 `cd.yml` 部署新版 `41` 控制面，再滚动更新 `36` `aiops-dify-edge`；`41` 是否从 `src/` 模式切向 `--oci-image` 容器运行态则作为独立受控运维窗口择机演练与切换，不与本次代码合入耦合。
- **随时无损制品回滚**：因零数据库迁移与零不可逆格式变更，`41` 控制面与 `36` `aiops-dify-edge` 均可按既有不可变制品随时独立回滚；`41` 未来即使试切 `--oci-image`，也可通过 `--rollback-to <sha> --oci-image <旧镜像>` 容器内秒退，或恢复备份的旧 systemd unit 后运行无 `--oci-image` 的 `deploy/deploy-41.sh --rollback-to <sha>` 退回 `src/` 模式；客户机一键 `environment_rollback` 自动跳过排空秒级回退至上一 `@sha256` 镜像。
- **验证与诚实边界**：自动化验证覆盖 `host_release_agent.py` 只读排空（基于真实 `gateway_schema.ensure()` 建库验证 0 活跃放行、短时排空后放行、超时 `IN_FLIGHT_JOBS_ACTIVE` 且不调用 `systemctl restart`、`force_drain=True` 放行）、`test_remote_app_management.py` 禁 SQLite 写操作源码守卫、`render_control_plane_systemd_unit()` 契约、`wizard_dispatch` 白名单校验、`aiops-console` `typecheck`/`test`/`build`、`deploy/deploy-41.sh` `bash -n` 与 dry-run 远端块回归（排空门、`--force-drain`/`--rollback-to` 跳过排空、合法/非法 `--oci-image`）、`prepare_release.py` 隔离夹具与真实仓库 `--check`、`test_readme_architecture.py`、`policy-gate` 与 `doc-gc`；上述自动化测试证明脚本、协议与隔离边界正确性，**不替代**真实 `41` 宿主机切 OCI 容器时的现场联调验收，亦不宣称业务诊断准确率已获人工验收。

## 备选方案

1. **立即强制把 `41` 的 `cd.yml` 改为纯 OCI 镜像部署并直接切掉 `src/` 同步路径**
   - *最强理由*：一次变更即可彻底消除控制面 `41` 与客户机之间的运行形态分叉（`editable venv` vs 只读 OCI 容器），不再维护 `deploy-41.sh` 中的依赖漂移检查与 `rsync` 分支，也省去「双轨共存 → 受控窗口切换 → 后续 PR 退役旧路径」的两步治理周期。
   - *落选原因*：`41` 同时承载生产用户流量、全环境控制面与现役 `dev-host`、`/etc/aiops-41/{production,gateway}.env` 及 `172.18.0.1:8788` 容器网桥绑定。在尚未于独立受控窗口完成 `41` 宿主机容器单元落地、`/opt/aiops-41/container.env` 配置、ACR 拉取连通性与回退演练之前，直接改造 `cd.yml` 并删除 `src/` 路径违反 [`docs/agents/actions-delivery.md`](../agents/actions-delivery.md#阶段合入条件)「先追加兼容路径、验证稳定后再删旧路径」的阶段合入纪律；一旦现场容器权限或网络异常，将同时堵死常规紧急修复通道。先以可选 `--oci-image` + 同构单元渲染器提供受控迁移通道、待现网稳定后再另立 PR 退役 `src/` 分支，可确保任何时刻都有经过验证的回退路径。
2. **允许在 `/aiops/environments` 网页控制台直接升级或回滚控制面 `41`**
   - *最强理由*：运维人员可以在「版本与发版」单一界面内以完全一致的交互观测、升级并回滚包含 `41` 在内的全部环境，无需记忆“客户机走网页控制台、`41` 走 GitHub Actions `cd.yml`”的双入口分工。
   - *落选原因*：会引入不可解的**控制面自举死锁（self-hosting deadlock）**。网页发版任务由 `41` 自身的 Gateway API 与 `wizard_jobs` 后台线程执行并向前端回报状态；若允许 `41` 重启自身容器或 systemd 服务，执行切换的工作线程会在切换瞬间被终止，导致任务状态悬空、无法可靠触发或确认失败回滚；更严重的是，一旦新版本启动失败，承载一键回滚界面的控制面自身同样宕机，运维失去网页自救能力。此外，`41` 的发布必须经过 `cd.yml` 的 `production-41` 审批门、过期审批门禁与 [ADR-0188](0188-the-gateway-may-not-run-ahead-of-the-node.md) 节点制品闸门。因此必须永久维持 `ENVIRONMENT_CONTROL_PLANE_USE_CD` 硬拒，坚持外部控制面触发 `41` 部署。
3. **靠运维手册人工执行 SQLite 查询替代自动在飞排空门**
   - *最强理由*：零代码增量——既无需在 `host_release_agent.py` 引入只读 `sqlite3` 探测，也无需在 `deploy-41.sh` 增加远端轮询块或在控制台与 API 扩展 `force_drain` / `drain_timeout_sec` 参数，只需继续依赖运维手册中“重启前先确认无在飞作业”的人工纪律即可。
   - *落选原因*：人工检查与秒级 OCI 自助发版的高频操作节奏存在结构性冲突。当管理台已把客户机升级简化为一次点击、且 `cd.yml` 由审批门自动驱动 `deploy-41.sh` 时，操作者不可能每次都先 SSH 登录宿主机、构造只读 URI 分别查询 `agent_runs.state` 与 `async_jobs.status` 并手工等待 30–55 秒；一旦人工在 `root` 下误以默认读写模式打开 `gateway.db`，还会直接制造 `root` 属主 WAL/SHM 权限事故。将在飞排空固化为默认执行的只读代码护栏（超时 fail-closed 不打断旧容器，紧急场景提供显式 `force_drain` 与 `--rollback-to` 直通），才能可靠降低生产诊断被重启打断的风险。

## 后果

- **收益**：
  - 客户机升级与控制面 `41` 部署默认在切换前执行只读、有界的在飞任务排空，超时 fail-closed 且保持旧容器/旧服务零中断，显著降低常规发版打断 30–55 秒诊断并暴露 `QA_INTERRUPTED_BY_RESTART` 的概率；紧急回滚与显式 `force_drain` 仍保留零等待止血通路。
  - 客户机只读探测严格锁定 `file:<db>?mode=ro` 只读 URI 与权威列名（`agent_runs.state` / `async_jobs.status`），既彻底杜绝 `root` WAL/SHM 权限污染与列名静默漏检，又完整守住 ADR-0380 宿主机执行器零 SQLite 写入不变量。
  - 控制面 `41` 具备与客户机同构的 `render_control_plane_systemd_unit()` 与受控可选 `deploy/deploy-41.sh --oci-image` 切换路径，在不破坏现役 `cd.yml` 与 `src/` 同步的前提下消除了未来容器化切换的工程前置障碍，并继续通过 `ENVIRONMENT_CONTROL_PLANE_USE_CD` 防止网页自举死锁。
  - `tools/content/prepare_release.py` 将 4 处版本号原子同步、`RELEASE-NOTES.md` 人工说明门禁与 `user_ingress_manifest` 对齐收敛为单命令闭环，显著降低发版批次准备的手工错漏率。
- **代价与限制**：
  - 在高峰期连续有长耗时诊断涌入的环境上，默认 `45` 秒排空窗口可能耗尽并拒绝切换（`IN_FLIGHT_JOBS_ACTIVE` / `in-flight-drain=refused`）；运维需择低峰重试、在客户机侧按需提高 `drain_timeout_sec`（上限 `300s`），或经业务评估后显式启用 `force_drain` / `--force-drain`。
  - 本排空门为重启前只读快照轮询，**不**在 Nginx 或 Gateway 层引入排空期 503 拒新请求（quiesce）状态机；因此在末次探测返回 0 至 `systemctl restart` 生效的毫秒级窗口内，新进入的诊断请求仍存在极小概率被重启打断，这是避免扩大跨层耦合的有意权衡。
  - 在 `41` 控制面完成受控窗口切换并稳定运行前，`deploy/deploy-41.sh` 需在过渡期内同时维护默认 `src/` 同步与可选 `--oci-image` 两条远端块及对应回归测试；待切换稳定后再另立 PR 退役旧路径。
  - `tools/content/prepare_release.py --write` 刻意不自动生成 `RELEASE-NOTES.md` 内容：若未先手工补齐 `## [X.Y.Z]` 章节，命令会明确报错中止，以坚持面向用户的发布说明必须由人撰写的既有规范。
