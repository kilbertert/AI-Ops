# 客户机 Gateway 容器分发与历史 V1 预演边界

本目录包含客户机 Gateway 的**现役阿里云 ACR OCI 容器构建/发布入口**（唯一生产主路线，见 [ADR-0363](../../../docs/adr/0363-customer-gateway-oci-container-distribution.md)），以及仅供既有候选审计契约与测试使用的历史 V1 安装器/探针资产（边界见 [ADR-0379](../../../docs/adr/0379-retire-offline-artifact-pool-and-modularize-release-console.md)）。历史 V1 预演判据沿用 [环境目录 Feature](../../../docs/acceptance/environment-directory.feature) D9/D10 及 [预检手册](../../../docs/agents/environment-onboarding-preflight.md)，不是已完成的安装或租户开通。

共享执行侧到目标环境的正式回调另见[既有HTTPS扩展入口](ingress.md)；预演本身不开放该入口。
目标模块向共享平台派发的反方向见[共享执行入口](execution-ingress.md)，与工具回调分别验证。
历史持久独立实例受管安装契约见[受管安装](install.md)，不从预演状态直接切业务流量。

## OCI 容器镜像分发（ADR-0363，唯一主路线）

所有新客户机冷装与 Day-2「版本与发版」升级回滚均统一走 **公司阿里云企业版 ACR 不可变容器镜像（`@sha256`）**：

1. **统一发布脚本构建推送**（日常由 `cd.yml` 自动调用；人工补发可跑 `release-gateway-image.yml` 或本地脚本）：
   ```bash
   AIOPS_GATEWAY_IMAGE_REPO=qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway \
   AIOPS_ACR_USERNAME=<user> \
   bash ops/environments/gateway/publish-release-image.sh --tag v1.43.23
   ```
   （脚本通过 `AIOPS_ACR_PASSWORD` 环境变量登录隔离 `DOCKER_CONFIG`，调用 `build-image.sh` 执行非 root `--read-only` 冒烟核验并上传 `gateway-image.json` 至 GitHub Release。）

2. **在 41 控制面写入受控 Registry 配置**（`0600`）：
   ```bash
   bash ops/environments/gateway/configure-registry.sh \
     --repository qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway \
     --no-pull-auth --central 41
   ```
   客户机动作统一收口在随包发布的纯标准库脚本 `src/aiops_diagnostics/onboarding/host_release_agent.py`，经 SSH stdin 投递执行；容器直接由 `systemd` `EnvironmentFile=/opt/aiops-access-<env>/container.env` 托管。

## 41 控制面 OCI 容器同构切换与回退规程（ADR-0382）

为使中央控制面 `41` 逐步与客户机只读 OCI 容器运行形态对齐，[ADR-0382](../../../docs/adr/0382-in-flight-graceful-drain-control-plane-oci-mode-and-release-prep.md) 提供受控可选的容器单元渲染器与 `deploy/deploy-41.sh --oci-image` 切换路径，但严格遵守以下治理边界：

- **切换与退役两步分离**：在独立受控运维窗口完成 `41` 宿主机 OCI 切换并稳定运行之前，日常发布**继续沿用默认 `deploy/deploy-41.sh --commit <sha>`（`src/` 同步模式）**，`.github/workflows/cd.yml` 作业拓扑保持零改动；待 OCI 模式验证稳定后再另立 PR 退役旧 `src/` 同步路径。
- **网页控制台永远禁止 `41` 自升级/回滚**：`/aiops/environments` 与 `wizard_dispatch.py` 对 `environment == "41"` 永久返回 `ENVIRONMENT_CONTROL_PLANE_USE_CD` 硬拒，防止控制面重启自身触发自举死锁。`41` 的部署、OCI 切换与回滚一律只能经外部 `cd.yml` 或人工授权调用 `deploy/deploy-41.sh`（经 `dev-host` 产物身份门禁）执行。
- **双平面执行依赖边界**：`ops/environments/gateway/Dockerfile` 已在基础层内置 `openssh-client`（`ssh` / `scp` / `ssh-keygen` / `ssh-keyscan`），并配合最小 3 行只读挂载 `/etc/aiops-41/container.passwd:/etc/passwd:ro`（仅映射 `root`/`nobody`/`aiops41` UID/GID，由 `render_control_plane_passwd()` 定义并由 `deploy/deploy-41.sh --oci-image` 自动生成、备份与回滚）满足 OpenSSH 的 `getpwuid` 校验，供 `41` 进程内客户主机登记、发现与远程应用发布（`host_enrollment` / `remote_app_management`）及客户机 SSH 隧道使用；`deploy/deploy-41.sh --oci-image` 切换前会在只读隔离容器内以实际 `aiops41` UID 离线实跑 `ssh -F /dev/null -G 127.0.0.1` 强制核验；异步 `wizard_jobs` 执行器（`wizard_worker.py` / `dev-host`）运行在开发宿主 `aiops-admin environment-task-worker`，不部署于服务宿主 `41`。

### 分步切换规程

1. **生成与核对控制面同构 systemd 单元（只读预览）**：
   调用 `src/aiops_diagnostics/onboarding/container_registry.py` 中的 `render_control_plane_systemd_unit()` 生成与客户机同构的平铺 Docker `systemd` 单元（`--read-only`、`--network host`、`--user ${RUN_UID}:${RUN_GID}`、`--tmpfs /tmp:rw,noexec,nosuid,size=64m`、`--security-opt no-new-privileges:true`、`--cap-drop ALL`、`EnvironmentFile=/opt/aiops-41/container.env`，只读挂载 `/etc/aiops-41:ro`、读写挂载 `/var/lib/aiops-41:rw`，严禁 `:latest`）：
   ```bash
   uv run python -c 'from aiops_diagnostics.onboarding.container_registry import render_control_plane_systemd_unit; print(render_control_plane_systemd_unit("41"))'
   ```
2. **干跑演练 OCI 远端切换块（不碰 `41`）**：
   确认目标修订已由 `publish-release-image.sh` 推送至公司阿里云 ACR 并取得不可变摘要 `<repo>@sha256:<64hex>` 后，先执行 `--dry-run` 核对将要运行的远端脚本：
   ```bash
   deploy/deploy-41.sh --commit <完整SHA> \
     --oci-image qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@sha256:<64hex> \
     --dry-run
   ```
   （`--oci-image` 仅接受带 `@sha256:<64hex>` 的合法不可变引用，拒绝 `:latest`、缺摘要或含 shell 元字符的输入，且必须与 `--commit` 或 `--rollback-to` 配合使用。）
3. **运维窗口一次性落盘宿主机容器单元（保留旧 venv 以便随时回退）**：
   在 `41` 宿主机备份既有 `/etc/systemd/system/aiops-gateway-41.service`，**保留 `/opt/aiops-41/.venv` 与 `/opt/aiops-41/src` 不删除**；按 `render_control_plane_systemd_unit("41")` 写入容器版单元并准备不含明文密钥的 `/opt/aiops-41/container.env`（可用 `render_control_plane_container_env()` 生成，含 `IMAGE_REF`、`RUN_UID`、`RUN_GID` 与默认 `AIOPS_GATEWAY_ROLE=control-plane`，且后加载的 `/etc/aiops-41/gateway.env` 仍可在回滚时以 `AIOPS_GATEWAY_ROLE=compat` 覆盖），执行 `systemctl daemon-reload`。
4. **执行受控 OCI 切换（默认启用在飞优雅排空）**：
   去掉 `--dry-run` 执行 `deploy/deploy-41.sh --commit <完整SHA> --oci-image <repo>@sha256:<64hex>`。脚本跳过 `src/` tarball 上传，在远端依次拉取不可变镜像、验证镜像内 `__version__` 与 `openssh-client`（`ssh`/`scp`/`ssh-keygen`/`ssh-keyscan`）、以服务身份只读打开 `file:<db>?mode=ro` 等待 4 张重启敏感表（`agent_runs.state`、`async_jobs.status`、`assistant_questions.status`、`health_report_jobs.status`）排空（默认上限 `DRAIN_TIMEOUT_SEC=45` 秒；超时输出 `in-flight-drain=refused` 干净中止、不改写 `container.env` 也不中断旧服务；经业务确认需强制立即切换时可显式传 `--force-drain` 或设 `FORCE_DRAIN=1`）、原子备份并替换 `/opt/aiops-41/container.env`、重启服务并核验 `/health`。自检失败时自动还原 `container.env.bak` 并重启旧镜像。

### 回滚边界

- **OCI 容器内紧急版本回退（零延迟跳过排空）**：
  ```bash
  deploy/deploy-41.sh --rollback-to <已知良好SHA> \
    --oci-image qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@sha256:<旧64hex>
  ```
  `--rollback-to` 自动跳过在飞排空等待与过期审批门禁，直接回切至上一已知良好不可变镜像并复核 `/health`。
- **切回既有 `src/` + `editable venv` 模式**：因切换期保留了原 `aiops-gateway-41.service` 备份与 `/opt/aiops-41/.venv`，如遇容器宿主机环境问题，恢复备份的旧 systemd unit 并 `systemctl daemon-reload` 后，直接执行不带 `--oci-image` 的 `deploy/deploy-41.sh --rollback-to <已知良好SHA>` 即可回到既有 `src/` 同步运行态。
- **数据与验收边界**：`gateway_schema.py` 维持 `VERSION = 4` 不变，切换与回退均零数据库迁移、无需修库；`/health` 自检通过仅证明技术健康与镜像修订一致，不替代真实用户业务验收（见 [41 环境运维手册](../../../docs/agents/env-41-runbook.md)）。

---

## 已退役资产与历史 V1 候选审计保留边界（ADR-0379）

- **已退役删除**：控制面离线 wheelhouse 制品池（`onboarding/artifact_pool.py`、`artifact_pool_status` 动作、`release_governance.py` 中的 `pool_python_minors` 逻辑）以及本目录的 4 个零引用孤立旧脚本/单元（`build.sh`、`install-worker.sh`、`aiops-site-preflight.service`、`aiops-site-preflight.timer`）**已按 [ADR-0379](../../../docs/adr/0379-retire-offline-artifact-pool-and-modularize-release-console.md) 正式退役**，不再作为任何冷装、预演或发版路径。
- **保留边界（仅限历史 V1 候选审计与测试）**：`install.py`、`probe.py`、`publication.py`、`runtime_check.py`、`task.py`、`build-installer.sh` 与 [`install.md`](install.md) 当前仍由 [环境目录 Feature](../../../docs/acceptance/environment-directory.feature)、`tests/gateway/test_environment_*.py` 及 `onboarding/task_ssh_runner.py` 消费，故按契约保留以维持既有候选审计与回归保护；**禁止将其用于新客户常规冷装/Day-2 升级，也禁止向该路径追加新生产特性**。

## 历史 V1 候选预演契约（`build-installer.sh` / `probe.py`）

历史 V1 预演中，安装器包从同一合并修订通过 `build-installer.sh` 打包取得，核对 SHA 与 `SHA256SUMS`；其中 `probe.py` 与随包导出的 `artifact_checks.py`（源自 `onboarding/artifacts.py`）须同修订配套，不能只上传探针到无预装 AI-Ops 的主机。主机已登记角色/所有者、SSH 公钥身份及项目路径；先只读核对受管 Python（仅接受 `/usr/bin` 或 `/usr/local/bin` 下 root 拥有且组/他人不可写的 `python3[.11|.12|.13]` 解析后最终目标）、已有非登录服务身份、CPU/内存/磁盘与旧实例流量，对公司业务库不做 DDL 或压力测试。

主机维护身份执行，应用仅使用已有项目服务账号；`--root` 是新建且 root 所有、不可被其他用户写入的项目父目录（代码父目录 `0755`，状态子目录 `0700`）：

```bash
python3 probe.py /private/gateway.tar.gz --sha256 <外层摘要> \
  --python /usr/bin/python3.12 --environment <环境编号> \
  --user <已有AI-Ops服务账号> --root /opt/aiops-candidate --verify-only
# 校验通过且本次预演获准后，去掉 --verify-only。
```

先对归档文件集、每个摘要及 Python 版本核验，再用真实服务账号执行父目录可穿越检查；不满足即拒绝，不自动改现有权限。运行时复制到新 root 并再次校验，离线安装、`pip check`，启动两个临时 systemd 服务，回环动态端口、不继承进程配置、状态根独立、无公司凭据。
单实例 `MemoryMax=384MiB`、`CPUQuota=50%`、`RuntimeMaxSec=180`、`TasksMax=32`，`PrivateNetwork=yes` 独立网络命名空间仅有自己的回环；启动后核对 namespace 与宿主不同，探针用 `nsenter` 进入该网络验证 HTTP。
健康请求耗时包含 `nsenter`/解释器启动开销，不代表业务请求延迟。这些是保护上限，不是容量合格阈值；systemd 必须支持相应属性，拒绝时不放宽后重试。
命令行环境、数据根与新进程不会读取旧业务配置，配置文件 `0600`、目录 `0700`。

每实例记录空闲 RSS/HWM、40 个健康请求/4 并发时的 RSS 与 cgroup 用量，以及双实例同时存在的 RSS 总和。
`/health` 必须匹配制品修订、业务只读；匿名问答必须拒绝。正常完成、启动失败或 TERM 都会停止本次临时单元；
只有确认进程已停才删除本次临时根，清理未确认则保留根并报失败。不停止旧服务、不写正式配置、不改公网路由。
按 [systemd-run](https://www.freedesktop.org/software/systemd/man/latest/systemd-run.html) 的临时单位和
[资源控制](https://www.freedesktop.org/software/systemd/man/latest/systemd.resource-control.html) 映射上述上限。

只验证已合并的固定制品；外层摘要、探针/校验模块 SHA、环境、时间及结果在私有运维账本记录。
通过仅说明基础冷启动/匿名拒绝和健康请求成本。真实订单、离线、知识、模型及共享节点成本、
HTTPS 两个方向工具往返、升级/回退和切流量仍须各自验收，不能据此激活目录。
