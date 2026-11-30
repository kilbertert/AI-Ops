# PR #1887 底层容器排障视图体验修复与工作区自动同步 36 生产部署及探针回执（2026-11-30）

- **适用版本与依据**：
  - 合并修订：`origin/main` `98f16a59c045ff74b5ebe5f3e4d9b9c07e972cd9`（PR [#1887](https://github.com/kilbertert/AI-Ops/pull/1887)，演进自首轮 [ADR-0389](../adr/0389-complete-console-host-inversion-and-unify-studio-entry.md) PR [#1879](https://github.com/kilbertert/AI-Ops/pull/1879)）。
  - 变更范围：`services/aiops-console/`（顶栏「底层容器排障」前置同步当前选中租户 `activeWorkspaceId` + 同租户兄弟应用 `workspace_id` 回退）与 `deploy/dify-36/web-patches/1.17.1/`（`/apps?raw=1` 信息态超管状态栏含当前工作区名、`WorkspaceCard` 在 `/apps?raw=1` 切换工作区时原地刷新不跳回 `/`、管家迁移卡对已核验超管补充「返回底层容器列表」，15 份 `.patch` / 新增 3 项 `check_sha`）。
- **适用环境**：Dify 控制台宿主机 `36`（`yidong-36`，入口 `https://dify.ranlei.work/`）；控制面宿主机 `41`（`aiops-41`，内网 `172.18.0.1:8788`）与客户边缘节点 `jiejia` 在本批次零改动、零重启。
- **只读与验收边界声明**：本次变更零改动 `src/aiops_diagnostics/`（Schema v4 与 31 条暴露面零变化）及 `ops/dify-login-proxy/dify-login-page.html`；全程未修改业务库、宿主机 Nginx 片段、Dify API/Worker 容器与生产数据；本回执证明 `36` 双不可变 `@sha256` 镜像按「先 Edge、后 Web」顺序滚动上线、容器双 UID 隔离与零重启运行态及本机回环/本地 TLS 非破坏性探针成立，**`business_accuracy="unconfirmed"`**，不替代真实公司账号登录态浏览器点击、真实编辑/发版或大模型诊断回放。

## 一、部署前不可变镜像基线（UTC `2026-11-30T07:25Z`）

| 组件 | 部署前镜像（回滚基线） |
|---|---|
| `36` `aiops-dify-console-bridge` (`992:991`) / `aiops-dify-login-proxy` (`991:990`) | `qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-dify-edge@sha256:f932ce2ea6e8fd952d7f75a05bc4f1cb1764d20c4806807eaa01d7f6d017bdb6` |
| `36` `deploy-web-1` (`dify`) | `qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-dify-web@sha256:9902bd2ffddcf6b7edcd8e807362c2ec847b7fe894fe8a6ff7950bb527f1e904` |
| `36` `deploy-api-1` / `deploy-worker-1` / `deploy-nginx-1` | Dify `1.17.1`（持续运行 11 天 / 5 周，本批次零重建） |

## 二、标准发布工作流与顺序滚动部署清单（UTC `2026-11-30T07:25Z–08:03Z`）

严格遵循 ADR-0389 §5「**先 `aiops-dify-edge`、后 `aiops-dify-web`**」顺序：

| 顺序 / 组件 | GitHub Actions Run 与结果 | 不可变制品摘要（`@sha256`）与部署回执 |
|---|---|---|
| ① `aiops-dify-edge`（双侧边车与 `/aiops/*` SPA） | [`46373600422`](https://github.com/kilbertert/AI-Ops/actions/runs/46373600422) — **`SUCCESS`**（48s，绑定 `98f16a59c045`） | `qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-dify-edge@sha256:9a2d6d587b7d2e2369f3157a7f7617534f807847dea4b6a2295a37466d1c185d`；`bash deploy/dify-36/edge/deploy-edge-image.sh --image ... --service all --target 36` → **`DEPLOY_EDGE_OK service=all mode=deploy`** |
| ② `aiops-dify-web`（Dify 1.17.1 + 15 补丁） | [`46373600460`](https://github.com/kilbertert/AI-Ops/actions/runs/46373600460) — **`SUCCESS`**（首次推 ACR 超时后重跑 5m09s 通过，绑定 `98f16a59c045`） | `qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-dify-web@sha256:696e80b214ad053f2a2e8f6d62386df747ea048aa77fd8579efe30ac912395be`；`bash deploy/dify-36/web-patches/deploy-web-image.sh --image ... --target 36` → 退出码 `0`（仅 `--force-recreate` 重建 `deploy-web-1`，`deploy-api-1`/`worker`/`nginx` 零重建） |

## 三、部署后非破坏性探针实测结果（脱敏，UTC `2026-11-30T08:05Z`）

> **探测来源说明**：在宿主机 `36` 本机通过 `http://127.0.0.1:10008` 与本地 TLS（`curl --resolve dify.ranlei.work:443:127.0.0.1 https://dify.ranlei.work/signin`）执行，并核验 `36` 容器运行时与 `41` 内网 `/health`（开发机直连公网域名遇瞬时对端连接重置，未计入通过证据）。

| 检查项 | 请求 / 目标 | 实测响应 / 状态 | 判定 |
|---|---|---|---|
| `36` Edge 双容器运行态与 UID 隔离 | `docker inspect` `aiops-dify-console-bridge` & `aiops-dify-login-proxy` | 两容器均为 `status=running`、`restarts=0`；UID 严格隔离（`992:991` / `991:990`）；镜像精确匹配 `@sha256:9a2d6d587b7d…` | 通过 |
| `36` Web 容器运行态与伴随容器零扰动 | `docker inspect` `deploy-web-1` 与 `docker ps` | `deploy-web-1` `status=running`、`restarts=0`、`uid=dify`，镜像精确匹配 `@sha256:696e80b214ad…`；`deploy-api-1`/`worker`/`nginx` 零重启 | 通过 |
| 登录页回环与本地 TLS 探针 | `GET http://127.0.0.1:10008/signin` 与 `https://dify.ranlei.work/signin`（`--resolve` 本机） | 均返回 `200`、`Cache-Control: no-store` | 通过 |
| 未登录工作台鉴权重定向 | `GET http://127.0.0.1:10008/aiops/studio` | `HTTP/1.1 307`，`Location: /signin?redirect=%2Faiops%2Fstudio`，`Cache-Control: no-store`，单枚 `X-Request-Id` | 通过 |
| 未登录 `/apps?raw=1` 路由守卫 | `GET http://127.0.0.1:10008/apps?raw=1` | `HTTP/1.1 307`，`location: /auth/refresh?redirect_url=%2Fapps%3Fraw%3D1`，`no-store` | 通过 |
| 管理桥匿名拒止 | 未登录 `POST http://127.0.0.1:10008/__aiops/manage`（`{"action":"studio-apps"}`） | `HTTP/1.1 403 Forbidden`，`Cache-Control: no-store`，单枚 `X-Request-Id` | 通过 |
| `41` 控制面健康核验 | `GET http://172.18.0.1:8788/health` | `200` `{"ok":true,"service":"aiops-gateway","version":"1.47.1+1d2bdb9e36ba","business_mutations":"disabled"}`（本批次未触碰 `41` 代码与进程） | 通过 |

## 四、一键回滚与未宣称范围

- **不可变回滚命令**（逆序：先 Web、后 Edge，零 DDL/Nginx 变更）：
  - `bash deploy/dify-36/web-patches/deploy-web-image.sh --rollback --target 36`（恢复至 `@sha256:9902bd2ffddc…`）
  - `bash deploy/dify-36/edge/deploy-edge-image.sh --rollback --service all --target 36`（恢复至 `@sha256:f932ce2ea6e8…`）
- **未宣称范围（`business_accuracy="unconfirmed"`）**：
  - 未在本次发布窗口内使用真实公司账号在真机浏览器登录 `https://dify.ranlei.work/` 点击验证 `/aiops/studio` 顶栏「底层容器排障」切换工作区、`/apps?raw=1` 信息态横幅渲染及左上角 `WorkspaceCard` 原地切空间刷新（上述逻辑已由 `services/aiops-console` 36 项 Vitest、`deploy/dify-36/web-patches` 48 项 Vitest（含 20 项 `aiops-console-inversion` 与 28 项上游 `workspace-card`）、Python 816 项回归测试与上下文隔离 `V1` 验证覆盖）；
  - 未执行真实大模型诊断问答回放，不宣称业务准确率变更。
