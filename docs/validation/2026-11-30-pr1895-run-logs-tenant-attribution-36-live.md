# PR #1895 平台视角管家运行日志租户归属标识与表格宽度优化 36 生产部署及探针回执（2026-11-30）

- **适用版本与依据**：
  - 合并修订：`origin/main` `9217a48cf5ec6003597bf79e06660782f43e0d57`（PR [#1895](https://github.com/kilbertert/AI-Ops/pull/1895)，演进自 [ADR-0390](../adr/0390-platform-and-remote-edge-operator-run-log-readback.md)）。
  - 变更范围：仅 `services/aiops-console/`（`S2` 前端）：在平台超管（`scope_mode === 'tenant_admin'` / `platformView`）视角下，于「管家运行日志」标题徽章与「运行详情」卡片显式标注归属租户（环境 + 名称 + 租户 ID，名称与 ID 相同时自动去重），并在副标题/空态文案与日志表首列「所属租户」（`max-w-[144px]` 截断 + `title` 悬浮全称）展示当前租户名称与租户 ID（不透出个人操作员账号 `b_user_id`）；同步压缩表格 UTC 时间列为 `YYYY-MM-DD HH:MM:SS`（完整原始 ISO 保留于单元格 `title` 与详情页）并收紧列间距/问题列宽以缓解 `查看运行` 列横向挤压；普通单租户视角不展示任何租户归属徽章/列/明细行。
- **适用环境**：Dify 控制台宿主机 `36`（入口 `https://dify.ranlei.work/`）之 **`aiops-dify-edge` 双侧边车容器**；`deploy-web-1`、`deploy-api-1`/`worker`/`nginx`、控制面宿主机 `41` 与客户边缘节点 `jiejia` 在本批次**零改动、零重启**。
- **只读与验收边界声明**：本次变更零改动 `src/aiops_diagnostics/`（Schema v4 与 31 条暴露面零变化）、`deploy/` 与 `ops/dify-login-proxy/dify-login-page.html`；全程未修改业务库、宿主机 Nginx 片段与生产数据；本回执证明 `36` `aiops-dify-edge` 不可变 `@sha256` 镜像滚动上线、双容器 UID 隔离与零重启运行态、构建产物包含本次租户归属标记及本机回环/本地 TLS 非破坏性探针成立，**`business_accuracy="unconfirmed"`**，不替代真实公司超管/单租户账号在浏览器中的登录态交互与视觉验收。

## 一、部署前不可变镜像基线（UTC `2026-11-30T08:40Z`）

| 组件 | 部署前镜像（回滚基线） |
|---|---|
| `36` `aiops-dify-console-bridge` (`992:991`) / `aiops-dify-login-proxy` (`991:990`) | `qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-dify-edge@sha256:9a2d6d587b7d2e2369f3157a7f7617534f807847dea4b6a2295a37466d1c185d` |
| `36` `deploy-web-1` (`dify`) | `qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-dify-web@sha256:696e80b214ad053f2a2e8f6d62386df747ea048aa77fd8579efe30ac912395be`（本批次零改动零重建） |

## 二、标准发布工作流与滚动部署清单（UTC `2026-11-30T08:40Z–08:41Z`）

仅触发 `Release Dify Edge OCI Image`（未触碰 `deploy/dify-36/web-patches/**`，`Release Dify Web OCI Image` 未触发）：

| 组件 | GitHub Actions Run 与结果 | 不可变制品摘要（`@sha256`）与部署回执 |
|---|---|---|
| `aiops-dify-edge`（双侧边车与 `/aiops/*` SPA） | [`46383626725`](https://github.com/kilbertert/AI-Ops/actions/runs/46383626725) — **`SUCCESS`**（50s，绑定 `9217a48cf5ec`） | `qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-dify-edge@sha256:4e455016c20aa506d09588ce10a96bffd16051c7fa1d99539fcbe58695bee14a`；`bash deploy/dify-36/edge/deploy-edge-image.sh --image ... --service all --target 36` → **`DEPLOY_EDGE_OK service=all mode=deploy`** |

## 三、部署后非破坏性探针实测结果（脱敏，UTC `2026-11-30T08:41Z`）

> **探测来源说明**：在宿主机 `36` 本机通过 `http://127.0.0.1:10008`、本地 TLS（`curl --resolve dify.ranlei.work:443:127.0.0.1 https://dify.ranlei.work/signin`）及只读 `docker inspect` / 容器内前端静态产物核验执行。

| 检查项 | 请求 / 目标 | 实测响应 / 状态 | 判定 |
|---|---|---|---|
| `36` Edge 双容器运行态与 UID 隔离 | `docker inspect` `aiops-dify-console-bridge` & `aiops-dify-login-proxy` | 两容器均为 `state=running`、`restarts=0`；UID 严格隔离（`992:991` / `991:990`）；镜像精确匹配 `@sha256:4e455016c20a…` | 通过 |
| `36` Web 容器零扰动核验 | `docker inspect` `deploy-web-1` | `state=running`、`restarts=0`、`user=dify`，维持 `@sha256:696e80b214ad…` 未重建 | 通过 |
| 控制台构建产物生效核验 | `aiops-dify-console-bridge` 内 `/opt/aiops-edge/console-dist/assets/index-BuSFF4G8.js` | 确认包含 `data-aiops-run-logs-tenant-badge`、`归属租户：`、`所属租户：` | 通过 |
| 登录页回环与本地 TLS 探针 | `GET http://127.0.0.1:10008/signin` 与 `https://dify.ranlei.work/signin`（`--resolve` 本机） | 均返回 `200`、`Cache-Control: no-store` | 通过 |
| 未登录工作台鉴权重定向 | `GET http://127.0.0.1:10008/aiops/studio` | `HTTP/1.1 307`，`Location: /signin?redirect=%2Faiops%2Fstudio`，`Cache-Control: no-store` | 通过 |
| 管理桥匿名拒止 | 未登录 `POST http://127.0.0.1:10008/__aiops/manage`（`{"action":"studio-apps"}`） | `HTTP/1.1 403 Forbidden`，`Cache-Control: no-store`，单枚 `X-Request-Id` | 通过 |

## 四、一键回滚与未宣称范围

- **不可变回滚命令**（零 DDL/Nginx/Web 变更）：
  - 紧邻本批次的快捷回滚（从 `36` 现役台账读取上一版）：`bash deploy/dify-36/edge/deploy-edge-image.sh --rollback --service all --target 36`
  - 精确指定本批次前基线摘要（不受后续新发布改写台账影响）：`bash deploy/dify-36/edge/deploy-edge-image.sh --image qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-dify-edge@sha256:9a2d6d587b7d2e2369f3157a7f7617534f807847dea4b6a2295a37466d1c185d --service all --target 36`
- **未宣称范围（`business_accuracy="unconfirmed"`）**：
  - 未在本次发布窗口内使用真实 `system` 平台超管与普通单租户账号在真机浏览器登录 `https://dify.ranlei.work/` 实测 `/aiops/studio` 运行日志列表/详情页的视觉排布（相关逻辑已由 `services/aiops-console` 37 项 Vitest 覆盖 `tenant_admin`/`self` 双视角、Python 816 项回归测试与上下文隔离 `V1` 审查覆盖，待用户在浏览器刷新验收）；
  - 未执行真实大模型诊断问答回放，不宣称业务准确率变更。
