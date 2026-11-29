# 手工部署留痕

**为什么有这个文件**：一次 CD 故障（连续 6 次 src 合并都没成功部署）之所以拖了很久没人
发现，是因为**同一时期有人在手工 rsync** —— 生产确实更新了，于是没有任何理由去看 CD。
**不可见的人工动作会连带隐藏本应被发现的异常**（历史记录见独立归档仓库
[`docs/validation.md`](https://github.com/kilbertert/AI-Ops-history-archive/blob/759e45e85b9731a4b44ac85c5d1a491d829f498e/docs/validation.md)
的「部署方式偏离了既有 CD」一节，详见 [ADR-0345](../docs/adr/0345-offload-legacy-receipts-to-archive-repo.md)）。

不是说手工部署本身有问题：它是 CD 不可用时的**应急路径**，`deploy-41.sh` 就是为它留的。
问题是**它不留痕**。所以：**任何绕过 CD 到达生产的变更，事后必须在这里追加一行。**

> 目的不是追责，是让「这次生产为什么是这个 commit」在事后可查 ——
> 只依赖当事人的记忆或聊天记录，等于没有记录。

## 怎么记

```bash
deploy/record-manual-deploy.sh <commit> "<为什么走手工>"
```

它会追加一行到本文件的表格，并**同时**打一份到 `gateway.db` 所在的运维记录里
（若目标主机可达）。**先部署、后补记**也可接受，但必须同一天。

## 记录

<!-- 新条目追加到表格末尾。列顺序：时间(UTC) / commit / 操作者 / 原因 / 事后核对 -->

| 时间 (UTC) | commit | 操作者 | 原因 | 事后核对 |
|---|---|---|---|---|
| 2026-09-23T05:51Z | `4a1ac3a4c041` | claude | 误判 run `35842173479` 卡住而抢在它前面手工 rsync；**这是错的**，CD 当时只是在等批准 | 三份运行时参考资料与 main 的 sha 逐一相同、`/health` 正常、非 venv 的 root 归属文件 0 个 —— **未造成偏差，但那是运气不是流程**。已停止手工部署 |
| 2026-10-12T01:28:56Z | `ddb6c2983c51` | claude | PR #709（#700 阶段 1 端到端取证）尚未合并 ⇒ CD 不会触发；但取证需要在真实租户上跑通修复后的分析面，故先手工 rsync 到 41 取证据。合并后 CD 会覆盖到同一棵树。 | `src/` 逐文件 sha 与 `ddb6c29` **完全相同**（216 个 `.py` 逐条比对）；`systemctl is-active` = active；`/health` 200；`cd.yml` 无待批准 run（最近的 CD run 都是 completed）；该次部署的改动已由 PR #709 承载，合并后 CD 会覆盖到同一棵树 |
| 2026-10-23T02:50:32Z | `017a61fb9f9c` | claude | H5 站点的 nginx 转发片段按产物身份安装到 41（先 nginx -t 再 reload）。**时序是先部署、后合并**：本行 02:50:32Z，PR #992 于 02:57Z 才合并 —— 不是「合并后部署」。CD 只部署 src/ 到 /opt/aiops-41，不管理宿主 vhost，因此这条变更不可能经由 CD 到达。回滚=删两个文件+reload。 | 两份产物 sha256 与提交逐字相同（`713dce44…`/`979197f5…`），`/root` 备份同值；`nginx -t` 通过，worker 于 `10:48:41` 整体换新一代而 master（6 月起的 26060）未重启；`/v1/` 探针四种形态符合预期（声明路径 → 401 JSON，管理面 → 200 HTML / 405）；真实 H5 页面 202→200 completed；`gateway.env`/`production.env` sha256 与窗口前基线逐字相同、网关 `active`（版本未变）；`cd.yml` 无待批准 run |
| 2026-10-25T11:36:21Z | `81b2d6f3589b` | claude | 用户批准WF01发布；H5签名媒体片段属于宿主Nginx制品，CD仅同步源码，因此按摘要安装后检查并reload。 | 片段摘要8e4c6041…、nginx检查/reload通过；实际图片30664字节可读，旧片段备份保留。此时间为补记时间，非部署开始时间 |
| 2026-10-25T11:36:26Z | `a198ecc1c500` | claude | 用户批准WF01发布；精确回调代理与正式配置按制品部署，独立于源码CD；公司H5合并制品及Dify版本另见本次验收记录。 | 回调摘要8f3cd292…；撤销凭据返回GRANT_REVOKED；WF01 V3真实29项通过，独立SQL/CPMS一致。源码CD成功，旧版本与恢复材料保留；此时间为补记时间 |

| 2026-11-04T07:49:47Z（补记，非安装时刻） | `ef04b883548c` | Codex | 连续问答的Dify桥/web与公司H5为配套制品，源码CD不安装它们；从已合并版本按各自标准脚本安装 | Gateway标准CD成功；原Dify两轮/原H5三轮成功；H5 MR!147合并构建594文件，旧静态根和镜像保留；路由与配置摘要一致，详见本轮生产验收 |
| 2026-11-04T07:49:47Z（补记，非安装时刻） | `0e4613158a3e` | Codex | 历史计费节点/声明/回调按node-runtime手册安装；首次遗漏回调白名单，真实预览失败后按合并renderer补齐 | 旧制品备份保留，其他三容器未变；节点先就绪，标准CD于06:00:35Z重跑、06:01:47Z成功；#1341修复提供方迁移422后正常发布v25；原入口与独立CPMS核对通过，保留一次JSON失败 |
| 2026-11-04T07:49:47Z（补记，非安装时刻） | `b3dfd4dc81a5` | Codex | 站点方案节点、声明和回调为源码CD之外的配套资产，按摘要上传并定点安装 | 节点/回调同版，其他三容器未变；标准CD第二次于07:40:26Z开始、07:41:37Z成功；原Dify/H5各两轮成功，四QA与独立CPMS规则一致，正式路由仍v25 |
| 2026-11-13T14:29:36Z | `08aee81e6bb7` | claude | 移除 ulink.h5 窄转发面上已退役 /v1/standard/diagnoses* 三条声明：宿主 vhost 扩展片段属宿主 Nginx 制品，CD 只同步源码，因此按产物身份安装后 nginx -t + reload。观测依据：10/29 退役后 16 天零调用。 | 已核对：远端 conf sha256 `24d33979…` 与 main 干净导出逐字相同（`--if-sha256` 锁旧值 `8e4c6041…`）；`nginx -t` 通过、reload 生效；实测 POST/POST-cancel→405、GET dx_→200 HTML 静态回退、`/v1/shortcuts`→401 JSON 仍达网关（转发面完好）；`cd.yml` 无待批准 run；主机侧留痕 `/var/lib/aiops-41/manual-deploys.log` 同记。回滚=重发旧 conf + reload |
| 2026-11-29T12:13:01Z | `1108f1fd0df6` | claude | `v1.45.0` 上线配套同步 `36`（`yidong-36`）宿主 Nginx 片段 `dify-console-publish.conf`（按 ADR-0375 / ADR-0377 移除已退役 `/__aiops/{publish,retract,restore,versions,trial*,operator-preview*}` 桥转发）；`cd.yml` 仅部署 `41` Gateway 源码，不管理 `36` 宿主 Nginx 配置，因此经 `dev-host write` 按产物摘要安装并校验重载。 | 同步前已备份至 `/var/backups/aiops-36/pre-v1.45.0-20261129T113406Z/dify-console-publish.conf.bak`（旧 SHA-256 `693ab4fe…`）；`dev-host write` 锁 `--if-sha256` 与 `--artifact-sha256` 写入 `/www/server/panel/vhost/nginx/snippets/dify-console-publish.conf`（`0644 root:root`，新 SHA-256 `b2e263a8c44af24848270ad1a2e20a40804d3fbcea840c733fdc926225121bf5`）；`/usr/bin/nginx -t` 与 `nginx -s reload` 通过；公网实测 `POST /__aiops/manage`→`403`（含单枚 `X-Request-Id`）、`/aiops/{environments,studio}`→`307`、退役 `/__aiops/{publish,trial,operator-preview}` `POST`/`GET` 全 `404`（零 `502`）；回滚=还原上述 `.bak` 后 `nginx -t && nginx -s reload` |
| 2026-11-29T16:33:00Z | `d79968d08a8d` | claude | `v1.46.0`（ADR-0386 / ADR-0387）上线后在独立维护窗口将 `41`（`aiops-41`）显式切换为控制面角色（`/etc/aiops-41/gateway.env` 追加 `AIOPS_GATEWAY_ROLE=control-plane`）；`cd.yml` 仅部署源码至 `/opt/aiops-41`，不改写宿主 `/etc/aiops-41/gateway.env`，故经 `dev-host write 41` 原子写入并重启 `aiops-gateway-41.service`。 | 事前已备份至 `/var/backups/aiops-41/pre-v1.46.0-20261130-001844/gateway.env.bak`（旧 SHA-256 `7e1acd92…`）；写入后新 SHA-256 `fb72c455d41fa7e80930ae39f424ae6313b9487a6ef2d301bffac6b07723086a`（`0600 aiops41:aiops41`）；随后 `v1.46.1` 标准 CD（`aa0eac9c2d16`，Run `46288798359`）上线后核验 `/proc/2238756/environ` 持续携带 `AIOPS_GATEWAY_ROLE=control-plane`，`GET /health` 返回 `1.46.1+aa0eac9c2d16`，`POST /v1/internal/remote-tools/execute` 匿名与合法签名均返回 `404 REMOTE_TOOL_DISABLED`；回滚=还原 `.bak` 并重启 `aiops-gateway-41.service` |
