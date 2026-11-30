# ADR-0390 平台超管与远端客户节点管家运行日志只读排障 v1.47.0 三端滚动上线与实网验证回执（2026-11-30）

- **适用版本与合入脉络**：
  - `v1.47.0` @ `origin/main` `6a0325bbd8d86a3a9c030be5e60edda346e30a08`（PR [#1881](https://github.com/kilbertert/AI-Ops/pull/1881) `ef69b019` Wave 0 `ADR-0390` + `L0` `read_tenant_runs`；PR [#1882](https://github.com/kilbertert/AI-Ops/pull/1882) `7f608cec` Wave 1A `P1` `?mode=ro` `app-run-logs` 与 `U+2028`/`U+2029` 修复；PR [#1884](https://github.com/kilbertert/AI-Ops/pull/1884) `e06c883a` Wave 1B `S2` 双模态路由 + 管理台 UI + 手册同步，经独立 `V1` 对抗验证 PASS；PR [#1885](https://github.com/kilbertert/AI-Ops/pull/1885) `6a0325bb` 定版 `v1.47.0`）。
  - 架构决策：[ADR-0390](../adr/0390-platform-and-remote-edge-operator-run-log-readback.md)（演进 [ADR-0242](../adr/0242-operator-run-metadata-readback.md)、[ADR-0249](../adr/0249-run-log-detail-projection.md)、[ADR-0251](../adr/0251-run-log-tool-summaries-and-readable-trace.md) 与 [ADR-0380](../adr/0380-unify-remote-app-publication-via-container-store-bundle.md)）。
- **适用环境与范围**：
  - 中心控制面与网关宿主机 `41`（`aiops-41`，内网 `172.18.0.1:8788`）：经标准 `cd.yml` 升级至 **`1.47.0+6a0325bbd8d8`**，维持 `AIOPS_GATEWAY_ROLE=control-plane` 与 `business_mutations="disabled"`；
  - 控制台边缘宿主机 `36`（`yidong-36`，公网 `https://dify.ranlei.work/`）：滚动升级 `aiops-dify-edge` 双侧边车（`aiops-dify-console-bridge` `992:991` / `aiops-dify-login-proxy` `991:990`）至不可变摘要 `aiops-dify-edge@sha256:f932ce2ea6e8fd952d7f75a05bc4f1cb1764d20c4806807eaa01d7f6d017bdb6`（`deploy-web-1` / `api` / `worker` / `nginx` 零改动零重启）；
  - 客户边缘机 **`jiejia`**（`jiejia-gw`，租户 `1990990768688599040`）：经标准受管升级 `wizjob_035f4e9b8b3ec103a8118b55` 从 `1.46.0+d79968d08a8d` 滚动升级至 **`1.47.0+6a0325bbd8d8`**（`aiops-gateway@sha256:5f3d20a1c6d2a7b821e1186762cdca3edc06402db4c5cddd9b6694bd6be81e9b`），显式维持 `AIOPS_GATEWAY_ROLE=customer-edge`、`AIOPS_CODEX_KEY_DIR=None` 与 `/etc/aiops-access-jiejia/production.env` 零改动。
- **只读与验收边界声明**：
  - 全程零新增公开/管理 HTTP 路由（`ops/dify-exposure-registry.md` 维持 31 条）、零 SQLite Schema DDL 变更（`VERSION = 4`）、零业务写操作（`business_mutations="disabled"`）；
  - 本回执证明三端不可变制品上线、旧客户节点升级前优雅降级提示（`ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE`）、`jiejia` 受管无损升级、`41 → jiejia` `?mode=ro` 跨主机只读运行日志往返（8 条真实记录，精确 31 键白名单，零写库、零凭据/答复/证据明文泄露）、Python 直调 `remote_operator_run_logs` 的越权拒止与匿名 HTTP `403` 成立；**`business_accuracy="unconfirmed"`**，未携带真实公司登录态调用线上 `POST /v1/dify/management/run-logs`（`resolve_access` 路由层）、未执行真实大模型诊断推理问答、未在真机浏览器以公司账号交互点击验证。

## 一、三端标准发布与受管升级清单（UTC `2026-11-30T05:56Z–06:06Z`）

| 顺序 / 目标 | 工作流 / 受管任务与结果 | 不可变制品摘要与运行态核验 |
|---|---|---|
| ① `41` 控制面与客户机 OCI 发布 | `CD` Run [`46362916878`](https://github.com/kilbertert/AI-Ops/actions/runs/46362916878)（`deploy-41`、`release-notes`、`release-gateway-image` 3/3 **`SUCCESS`**） | 升级前 `41` 在飞任务 `0`；升级后 `GET http://172.18.0.1:8788/health` → `200` `1.47.0+6a0325bbd8d8`、`business_mutations="disabled"`、`MainPID=1823067 active`、`AIOPS_GATEWAY_ROLE=control-plane`；ACR 客户镜像 `qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@sha256:5f3d20a1c6d2a7b821e1186762cdca3edc06402db4c5cddd9b6694bd6be81e9b` |
| ② `36` 独立管理台边缘侧边车 | `Release Dify Edge OCI Image` Run [`46362862490`](https://github.com/kilbertert/AI-Ops/actions/runs/46362862490)（**`SUCCESS`**）；`bash deploy/dify-36/edge/deploy-edge-image.sh --image ... --service all --target 36` → **`DEPLOY_EDGE_OK service=all mode=deploy`** | 不可变镜像 `qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-dify-edge@sha256:f932ce2ea6e8fd952d7f75a05bc4f1cb1764d20c4806807eaa01d7f6d017bdb6`；双容器均为 `running`、`restarts=0`、UID `992:991` / `991:990`；`https://dify.ranlei.work/signin` → `200 no-store`，`/aiops/studio` → `307 /signin?redirect=%2Faiops%2Fstudio`（单枚 `x-request-id`） |
| ③ `jiejia` 客户边缘节点受管升级 | 同步目录含 `v1.47.0`；探测 `wizjob_48686cf4f4e7398f920ce6b9`（`passed=true`）；受管升级 `wizjob_035f4e9b8b3ec103a8118b55`（`force_drain=False`，5/5 子步 **`PASSED`**） | `1.46.0+d79968d08a8d` → `1.47.0+6a0325bbd8d8`；`nginx_changed=false`、`tool_nginx_changed=false`、`untouched_config_verified=true`、`smoke_passed=true`；容器 `status=running`、`restarts=0`、`AIOPS_GATEWAY_ROLE=customer-edge`、`AIOPS_CODEX_KEY_DIR=None`；`/etc/aiops-access-jiejia/production.env` SHA-256 维持 `03e595e6639e60b1321dfeeeeef62ffa26484cf6386dad88dc30b13bf3457947` 零变动 |

## 二、实网非破坏性只读验证结果（脱敏）

| 核验项 | 实测路径与条件 | 观察结果 | 判定 |
|---|---|---|---|
| 旧客户节点升级前优雅降级 | `jiejia` 升级前（`1.46.0`），在 `41` 以 `aiops41` 经 `run_remote_app_command` 调用 `app-run-logs` | 精确触发 `SetupRefused("ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE")`，与前端中文升级指引闭环 | 通过 |
| `41 → jiejia` 平台超管远端只读读取 | `jiejia` 升级至 `1.47.0` 后，经 `remote_operator_run_logs` 读取 `operator-jiejia`（`71a466cc-7298-58ef-bad2-7f6031239e8e`，租户 `1990990768688599040`）列表与首条详情（`run_X7d7WGDDnh7Is3H0E8GTAnB21AmZ8jELt3gWL3acUT4`） | 返回全部 `8` 条运行记录（`sources=['java']`，`states=['failed', 'succeeded']`，`has_more=False`），每条与详情均精确符合 31 字段白名单，详情与列表项完全一致，零写库、零凭据/明文泄露 | 通过 |
| 远端越权与类型隔离负向探针（Python 直调） | 在 `41` 直接调用 `remote_operator_run_logs(...)`（未经过 HTTP `resolve_access` 路由层），分别传入非平台账号、同租户 `consumer` 应用（`47e64e25-1588-5f4f-b350-97e37963fcc1`）及错租户（`1941847786056323072`） | 均触发 `SetupRefused` 硬拒，错误码依次为 `SETUP_PLATFORM_PERMISSION_REQUIRED`、`SETUP_APP_FORBIDDEN`、`SETUP_APP_FORBIDDEN` | 通过 |
| `41` 本机路由匿名拒止与双来源聚合 | `POST http://172.18.0.1:8788/v1/dify/management/run-logs` 匿名探针 + 本机只读 `?mode=ro` `read_tenant_runs` 校验试点租户优链充现役管家（`a000898b-fbef-58b6-853e-6b71c46c9a39`） | 匿名请求返回 `HTTP 403` + `Cache-Control: no-store`；本机只读聚合返回 `18` 条记录，完整覆盖 `sources=['java', 'native']` 与 `states=['failed', 'succeeded']` | 通过 |

## 三、一键回滚路径与未宣称范围

- **不可变回滚路径（本窗口未实跑回滚，均保留上一版不可变制品）**：
  - `36` 边缘侧边车：`bash deploy/dify-36/edge/deploy-edge-image.sh --rollback --service all --target 36`（恢复至 `@sha256:35681bfe7a86…`）；
  - `jiejia` 客户边缘节点：经受管向导 `environment_rollback` 恢复至 `1.46.0+d79968d08a8d`（`@sha256:0a9e385d6a9b…`）；
  - `41` 控制面：经 `cd.yml` 或主机回滚恢复至 `1.46.3+8e047731049f`。
- **未宣称范围（`business_accuracy="unconfirmed"`）**：
  - 未在本次发布窗口内携带真实公司登录态向线上 `41`/`36` 发起经 `resolve_access` 鉴权路由的登录态 HTTP 请求（`POST /v1/dify/management/run-logs` → `HTTP 200`/`403`），也未在真机浏览器登录 `https://dify.ranlei.work` 点击 `/aiops/studio` → `operator-jiejia` →「运行日志与步骤追踪」验证端到端渲染（`resolve_access` 权限判定与 HTTP 状态码映射已由 `tests/dify/test_operator_run_logs.py` 及独立 `V1` 临时数据根 `verify-aiops-gateway` HTTP 探针覆盖，前端渲染、副标题与错误翻译已由 `services/aiops-console` 34 项 Vitest 覆盖，跨主机只读通道与脱敏投影已由本回执实网验证）；
  - 未执行真实大模型诊断问答回放，不宣称业务准确率变更。
