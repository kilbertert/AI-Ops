# ADR-0389 控制台主入口反转与智能体工作台统一收口 36 生产部署及线上非破坏性探针回执（2026-11-30）

- **适用版本与依据**：
  - 合并修订：`origin/main` `5a65f9aeb31120649276dfa389b2c5924c314bed`（PR [#1879](https://github.com/kilbertert/AI-Ops/pull/1879)，替代并收口 PR [#1877](https://github.com/kilbertert/AI-Ops/pull/1877)）。
  - 架构决策：[ADR-0389](../adr/0389-complete-console-host-inversion-and-unify-studio-entry.md)（演进 [ADR-0368](../adr/0368-decouple-aiops-admin-console-from-dify-web.md) 与 [ADR-0377](../adr/0377-invert-console-host-and-move-operator-studio-to-aiops-console.md)）。
- **适用环境**：Dify 控制台宿主机 `36`（`yidong-36`，公网入口 `https://dify.ranlei.work`），并核验控制面宿主机 `41`（`aiops-41`，内网 `172.18.0.1:8788`）零改动、零重启。
- **只读与验收边界声明**：本次变更零改动 `src/aiops_diagnostics/`（Schema v4 与 31 条暴露面零变化）及 `ops/dify-login-proxy/dify-login-page.html`；全程未修改业务库、宿主机 Nginx 片段、Dify API/Worker 容器与生产数据；本回执仅证明不可变 `@sha256` 镜像顺序滚动上线、容器双 UID 隔离运行态、公网未登录跳转与鉴权守卫等**非破坏性线上契约与探针验证**成立，**`business_accuracy="unconfirmed"`**，不替代真实公司账号登录后浏览器交互点击、真实编辑/发版、大模型诊断回放或工程师业务准确率签收。

## 一、部署前只读基线（UTC `2026-11-30T03:05Z`）

| 主机 / 组件 | 部署前运行态与不可变镜像基线 |
|---|---|
| `36` `aiops-dify-console-bridge` (`992:991`) | `status=running`、`restarts=0`、`started=2026-11-29T18:10:35Z`、`qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-dify-edge@sha256:686133b1298fba7ae44eb76a69fd1db4d65a6012d4a891b72d8037fdfc888e49` |
| `36` `aiops-dify-login-proxy` (`991:990`) | `status=running`、`restarts=0`、`started=2026-11-29T18:10:35Z`、同上 `aiops-dify-edge@sha256:686133b1…` |
| `36` `deploy-web-1` (`dify`) | `status=running`、`restarts=0`、`started=2026-11-29T12:12:21Z`、`qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-dify-web@sha256:46fe3189d6d8a4fc02076e426c3ff6130a0c3b7cc7b7f8bbb740534f008e9273` |
| `36` `deploy-api-1` / `deploy-worker-1` / `deploy-nginx-1` | 全部 `status=running`、`restarts=0`（Dify 1.17.1，运行时长 11 天 / 5 周） |
| `41` `aiops-gateway` | `GET http://172.18.0.1:8788/health` → `200`，`version="1.46.3+8e047731049f"`、`business_mutations="disabled"` |

## 二、标准发布工作流与顺序滚动部署清单

严格遵循 ADR-0389 §5「**先 `aiops-dify-edge`、后 `aiops-dify-web`**」顺序，确保服务端 `studio-apps.platform_account` 投影在前端启用超管门禁前已就绪：

| 顺序 / 组件 | GitHub Actions Run 与结果 | 不可变制品摘要（`@sha256`）与部署回执 |
|---|---|---|
| ① `aiops-dify-edge`（双侧边车与 `/aiops/*` SPA） | [`46351040813`](https://github.com/kilbertert/AI-Ops/actions/runs/46351040813) — **`SUCCESS`**（37s，绑定 `5a65f9aeb311`） | `qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-dify-edge@sha256:35681bfe7a86d68332a9cb007300687a4e460ae3b7c8a58f06647ee38da5d896`；`bash deploy/dify-36/edge/deploy-edge-image.sh --image ... --service all --target 36` → **`DEPLOY_EDGE_OK service=all mode=deploy`**（`2026-11-30T04:07:24Z`） |
| ② `aiops-dify-web`（Dify 1.17.1 + 15 补丁） | [`46351040846`](https://github.com/kilbertert/AI-Ops/actions/runs/46351040846) — **`SUCCESS`**（5m20s，绑定 `5a65f9aeb311`） | `qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-dify-web@sha256:9902bd2ffddcf6b7edcd8e807362c2ec847b7fe894fe8a6ff7950bb527f1e904`；`bash deploy/dify-36/web-patches/deploy-web-image.sh --image ... --target 36` → 退出码 `0`（仅 `--force-recreate` 重建 `deploy-web-1`，`2026-11-30T04:12:18Z`） |

## 三、部署后线上非破坏性探针实测结果（脱敏，UTC `2026-11-30T04:12Z`）

> **探测来源说明**：公网 HTTPS 实测均在境内宿主机 `36` 经真实公网域名 `https://dify.ranlei.work` TLS 发起，并辅以 `36` 容器运行时核验与 `41` 内网 `/health` 核验。

| 检查项 | 请求 / 目标 | 实测响应 / 状态 | 判定 |
|---|---|---|---|
| `36` Edge 双容器运行态与 UID 隔离 | `docker inspect` `aiops-dify-console-bridge` & `aiops-dify-login-proxy` | 两容器均为 `status=running`、`restarts=0`、`started=2026-11-30T04:07:24Z`；UID 严格隔离（`992:991` / `991:990`）；`RepoDigests` 均精确匹配 `@sha256:35681bfe7a86…` | 通过 |
| `36` Web 容器运行态与伴随容器零扰动 | `docker inspect` `deploy-web-1` / `api` / `worker` / `nginx` | `deploy-web-1` `status=running`、`restarts=0`、`user=dify`、`RepoDigests` 精确匹配 `@sha256:9902bd2ffddc…`；`deploy-api-1`/`worker` 维持 `2026-11-18` 启动时长，`deploy-nginx-1` 维持 `2026-10-20` 启动时长，零重建 | 通过 |
| `https://dify.ranlei.work` 登录页 | `GET /signin` | `HTTP/2 200`，`cache-control: no-store` | 通过 |
| `https://dify.ranlei.work` 新默认入口反转（ADR-0389） | 未登录 `GET /aiops` 与 `GET /aiops/` | 均返回 **`HTTP/2 307`**，`location: /signin?redirect=%2Faiops%2Fstudio`、`cache-control: no-store`、单枚 `x-request-id` | 通过 |
| `https://dify.ranlei.work` 工作台与环境目录鉴权重定向 | 未登录 `GET /aiops/studio` 与 `GET /aiops/environments` | `/aiops/studio` → **`HTTP/2 307`** `location: /signin?redirect=%2Faiops%2Fstudio`；`/aiops/environments` → **`HTTP/2 307`** `location: /signin?redirect=%2Faiops%2Fenvironments`（均含 `no-store` 与单枚 `x-request-id`） | 通过 |
| `https://dify.ranlei.work` 管理桥匿名拒止 | 未登录 `POST /__aiops/manage`（`application/json`，`{}`） | **`HTTP/2 403`** JSON `{"published": false, "reason": "请从Dify控制台操作", "action": ""}`，携带 `cache-control: no-store` 与单枚 `x-request-id` | 通过 |
| `41` 控制面零扰动与零重启 | `GET http://172.18.0.1:8788/health` & `systemctl show -p MainPID,ActiveEnterTimestamp aiops-gateway-41.service` | `HTTP 200`，`{"ok":true,"service":"aiops-gateway","version":"1.46.3+8e047731049f","api_version":"v1","platform":"linux","business_mutations":"disabled"}`；`MainPID=2498970`、`ActiveEnterTimestamp=Mon 2026-11-30 02:12:03 CST`（`2026-11-29T18:12:03Z`，早于本次发布窗口 10 小时起持续运行，零重启） | 通过 |

## 四、一键回滚与未宣称范围

- **不可变回滚命令**（逆序：先 Web、后 Edge，零 DDL/Nginx 变更）：
  - `bash deploy/dify-36/web-patches/deploy-web-image.sh --rollback --target 36`（恢复至 `@sha256:46fe3189…`）
  - `bash deploy/dify-36/edge/deploy-edge-image.sh --rollback --service all --target 36`（恢复至 `@sha256:686133b1…`）
- **未宣称范围（`business_accuracy="unconfirmed"`）**：
  - 未在本次发布窗口内使用真实公司账号登录 `https://dify.ranlei.work` 执行登录态浏览器交互验证（含平台超管 `/apps?raw=1` 排障视图、普通租户侧栏与 `/app/<id>/configuration` 拦截重定向、跨租户工作区切换与顶栏 `退出登录` 实网点击）；上述逻辑已由 `services/aiops-console` 33 项 Vitest、`deploy/dify-36/web-patches` 20 项 Vitest、Python `tests/dify/` 全量回归与独立 `V1` 核验覆盖，线上真账号登录态体验留待实际操作窗口顺带复核。
  - 未执行真实大模型诊断问答回放，不宣称业务准确率变更。
