# Dify 可达的公司系统面 —— 登记表（#583 / PRD #577）

> **这份文件是唯一声明处。** PRD #577 把这条判据写成一句可回归的话：
> **Dify 能触达的公司系统面 = 我们显式暴露、逐个审过的工具端点集合。**
> 集合在这里；集合**之外**一律不可达。`tests/dify/test_dify_exposure_registry.py` 在 CI 里
> 断言"实际暴露的端点集合 == 本表声明的集合"，新增端点却漏登记即失败。

登记的是**面**，不是通道：Dify 打到我们的那一跳叫什么、谁鉴权、哪些方法在跑。
地址、端口、凭据一律不在这里 —— 那些在库外的运维记录里。

> **下面那张表的列序是契约**：`面 | 路径 | 方法 | 鉴权 | 为什么它在集合里`。
> 路径写在反引号里，方法是大写 HTTP 动词，**最后两列不得留空**。CI 按**单元格位置**
> 解析它（不是按"以路径开头"匹配），所以加一列或换顺序会让判据当场变红，
> 而不是安静地解析出空集合。

## 一、暴露给 Dify 的端点

候选knowledge-connect复用知识清单/检索两条入口，另用绑定环境、租户、工作区和单库的`ckx_` Bearer。
任务、当前授权、目录输入与工作区唯一归属控制准入；素材按同一范围复核。此身份不读默认来源，
不授权应用发布或公司数据访问，不新增公网入口。原共享production/debug凭据合同保持。

| 面 | 路径 | 方法 | 鉴权 | 为什么它在集合里 |
|---|---|---|---|---|
| 知识检索适配 | `/v1/dify/retrieval` | POST | 共享凭据（Bearer，`AIOPS_GATEWAY_DIFY_KNOWLEDGE_API_KEY`） | Dify 的 External Knowledge API 目标。Dify 控制台里挂"外接知识库"时，运营填的 endpoint 加 `/retrieval` 就打到这里（#581）。租户与知识库集合由**我们的** `AIOPS_GATEWAY_DIFY_KNOWLEDGE_BINDINGS` 决定，请求体里两者都没有 |
| **知识源清单（只读）** | `/v1/dify/knowledge` | GET | 共享凭据（Bearer，`AIOPS_GATEWAY_DIFY_KNOWLEDGE_API_KEY`，与检索同一把） | 让 Dify 控制台的「连接外部知识库」对话框能把 `knowledge_id` 渲染成**下拉选择**而不是空白输入框（PRD「前端点击完成知识库配置」）。返回的正是**检索会接受的那组** `knowledge_id`：同一凭据、同一登记表，所以选项里出现的每一个都检索得到；不读取任何数据源、不执行检索、不写任何状态。调试身份只看到它自己的子集 —— 预览界面不得展示预览用不了的选项 |
| **工作区查询（内部，非 Dify）** | `/v1/dify/workspace` | GET | **网关自己的内部令牌**（`X-Internal-Token` + `X-Request-Timestamp`，HMAC，`AIOPS_GATEWAY_INTERNAL_TOKEN_SECRET`） | 回答"这个租户在本环境里的 workspace 是哪一个"（#879 / ADR-0059）。**调用方是我们自己的另外两个进程**（登录代理、发布桥），不是 Dify —— 它登记在这里，是因为 CI 的判据按 `/v1/dify/` 前缀取集合，不登记等于在这条判据里开一个洞。Dify 拿不到这把令牌，所以它**不**扩大 Dify 的可达面；输出也只有一个 UUID，拿到它还得有 `ADMIN_API_KEY` |
| 业务环境目录 | `/v1/dify/management/environments` | GET | 发布服务key＋正常公司会话＋显式环境授权 | 仅返回获授权环境与已登记租户，不返回连接/配置/授权主体 |
| 环境连接草稿目录 | `/v1/dify/management/environment-drafts` | GET | 发布服务key＋活动公司会话＋显式目录授权 | 返回获授权连接草稿、生效摘要与只读运行总览，不返回配置路径/管理员/秘密正文 |
| 环境运行只读总览 | `/v1/dify/management/environment-overview` | GET | 发布服务key＋活动公司会话＋显式目录授权 | 仅读本地账本返回获授权环境的租户工作区/双端应用/知识授权/能力验证与节点状态（控制环境实时心跳、远端任务点时回执），不发起远端探测、不返回配置路径/管理员/凭据正文 |
| 环境连接草稿保存 | `/v1/dify/management/environment-drafts` | POST | 同上＋草稿/目录双版本 | 仅保存草稿，不发网络请求、不改变运行准入；拒绝凭据URL和额外字段 |
| 开通计划文件预检与回读 | `/v1/dify/management/environment-plans` | POST | 发布服务key＋活动公司会话＋显式目录授权＋草稿/目录版本 | 仅持久化冻结计划或回读，不执行安装、探测或激活；文件摘要不代表现场验收 |
| 中央现场预检任务 | `/v1/dify/management/environment-tasks` | POST | 发布服务key＋活动公司会话＋显式环境授权 | 按冻结计划发起、按环境查看、回读/安全取消；只由独立受管执行端取证，不安装或激活；不接受浏览器提交结果 |
| 环境自助开通向导（V2） | `/v1/dify/management/environment-wizard` | POST | 发布服务key＋活动公司会话＋显式目录授权 | 受控白名单动作（双模式主机引导、自动环境发现、二次确认白名单库修复、全栈基建与免 JSON 验收），零明文密码持久化（ADR-0357） |
| 业务环境准入维护 | `/v1/dify/management/environments` | POST | 同上，预期目录版本 | 仅名称/准入更新；拒绝URL、路径、管理员和新租户注入 |
| 管家管理状态 | `/v1/dify/management/status` | POST | 同上，校验app租户归属 | 返回实际模型和正式版本；非受管应用不启用 |
| 当前账号可用性 | `/v1/dify/management/readiness` | POST | 同上，当前公司身份 | 返回自身站点范围是否可用，不读取订单 |
| 管家运行日志列表 | `/v1/dify/management/run-logs` | POST | 发布服务key＋同源Dify会话与应用访问权＋当前公司本人权限 | 有界分页读取当前应用本人的Java运行元数据，刷新权限，不返回业务快照或答案 |
| 管家运行日志详情 | `/v1/dify/management/run-logs/detail` | POST | 同列表，逐请求核对本人、租户、应用与当前范围 | 读取已持久化阶段及耗时；结果过期不恢复业务结果，响应no-store |
| 客户端草稿预览 | `/v1/dify/management/trial` | POST | 试用服务key＋正常公司Dify会话 | 当前客户受管应用，真实公司数据范围，临时应用运行不发布 |
| 客户端预览回读 | `/v1/dify/management/trial/result` | POST | 同上＋同主体与来源app | 重新核对公司范围、草稿归属及执行证据 |
| 客户端预览停止 | `/v1/dify/management/trial/cancel` | POST | 同上＋同主体与来源app | 撤销本轮取数并落取消终态，不操作公司业务数据 |
| 本客户知识库目录 | `/v1/dify/management/knowledge` | POST | 发布服务key＋正常公司Dify会话＋app归属 | 仅本客户库名与对客授权状态，不返回正文 |
| 知识对客授权 | `/v1/dify/management/knowledge/access` | POST | 同上，另核对库归属 | 显式允许或关闭消费者访问，默认内部，不改公司业务数据 |
| 发布当前管家 | `/v1/dify/management/publish` | POST | 同上，app归属与草稿摘要/revision | 冻结当前保存草稿；原子推进路由与来源登记 |
| 管家历史版本 | `/v1/dify/management/versions` | POST | 同上，app归属 | 只列当前应用的版本 |
| 撤回或恢复管家 | `/v1/dify/management/version` | POST | 同上，版本归属与revision | 显式变更当前正式指针，保留历史与审计 |
| 管理工作区授权 | `/v1/dify/management/workspace` | POST | 发布服务key＋正常公司Dify会话 | 本租户或平台授权客户范围 |
| 平台当前账号加入工作区 | `/v1/dify/management/workspace/member` | POST | 同上，另回查登录映射与平台目录 | 仅当前验证账号，原生editor成员关系 |
| 双端受管智能体目录 | `/v1/dify/management/studio/apps` | POST | 发布服务key＋经 `login-proxy` 核验的活动公司会话＋环境/租户授权 | 返回当前登录环境获授权的管家与客服双端应用目录、正式版本与渠道状态，不返回凭据或底层配置路径（ADR-0377） |
| 原生管家工作台回读 | `/v1/dify/management/operator/studio` | POST | 同上，核对 app/租户归属与本环境权限 | 读取或按 `(environment, tenant_id)` 初始化管家提示词、工具白名单、权威工具清单与当前版本，兼容既有 UUID 与 `native-operator-*` 零 Dify 应用（ADR-0377） |
| 原生管家直连发版 | `/v1/dify/management/operator/publish` | POST | 同上，核对提示词/工具白名单与 `revision` 乐观锁 | 经 `node_publication` 直接编译冻结 `node_manifest` 落库 `agent_versions` 与 `chat_route_bindings`（含远端受管发布），零 Dify `export_dsl` 依赖（ADR-0377） |
| 原生管家试运行（启动） | `/v1/dify/management/operator/preview` | POST | 同上，按当前公司本人权限与站点范围 | 复用 `start_operator_cpms` 以草稿提示词与工具白名单启动原生只读预览（零 Dify、零假 SSE），不改正式版本或路由（ADR-0377） |
| 原生管家试运行（轮询回读） | `/v1/dify/management/operator/preview/result` | POST | 同上＋核对本人主体、范围与 `app_id` | 轮询读取本次原生管家试运行状态、诊断摘要、证据与拒绝提示，不读取正式业务结果（ADR-0377） |
| 原生管家试运行（取消） | `/v1/dify/management/operator/preview/cancel` | POST | 同上＋核对本人主体、范围与 `app_id` | 撤销本次原生管家试运行取数授权并落取消终态，不可取消正式任务、不写业务数据（ADR-0377） |
| 原生客服工作台回读 | `/v1/dify/management/consumer/studio` | POST | 发布服务key＋经 `login-proxy` 核验的活动公司会话＋环境/租户授权 | 读取或按 `(environment, tenant_id)` 初始化客户端客服指令、开场白、预设问题、迭代上限、选库与能力开关，兼容既有 UUID 与 `native-consumer-*` 零 Dify 应用（ADR-0378） |
| 原生客服直连发版 | `/v1/dify/management/consumer/publish` | POST | 同上，核对指令/迭代上限/已授权知识库归属与 `revision` 乐观锁 | 冻结客户端客服原生配置快照写入 `agent_versions` 并原子切换 `chat_route_bindings(engine="native")`（含远端受管发布），保留历史 `engine="dify"` 版本可秒级回滚（ADR-0378） |
| 原生客服草稿试运行 | `/v1/dify/management/consumer/preview` | POST | 同上，按当前公司授权范围与应用归属 | 使用未保存表单草稿在网关进程内直跑 `consumer_native_runtime` 只读预览（零 Dify 调用），复用 `trial/result` 与 `trial/cancel` 轮询与停止，不改正式版本或路由（ADR-0378） |

**以上为现役适配面和受控管理面（共 34 条）。** PRD #577 说集合"至少包含知识检索适配路由，以及智能体运行所需的只读工具
端点"。第二类**今天一个都还没有**：智能体的运行在我们侧（那是 PRD 的核心边界），Dify 侧
仅退居可选历史 C 端兼容编排与执行引擎（ADR-0378）；预览要打公司数据需要一条**专门的调试身份**（#586），而那条身份还不
存在。所以给 Dify 的只有这几跳。
**新增或退役任何面向 Dify 的端点，必须同时更新这张表** —— CI 会拦漏登记或残留已删端点的提交。

### 为什么受控管理面包含配置写入端点（显式例外，不放宽只读业务边界）

本节原来写着「任何会改生产数据的端点都不得进这张表」。早期 [ADR-0018](../docs/adr/0018-operator-publish-route-shared-key.md) 曾以独立共享密钥开放 `/v1/dify/{publish,restore,versions,retract}`，已由 **[ADR-0375](../docs/adr/0375-retire-legacy-dify-publish-routes-and-converge-app-bindings.md) 退役**；随后阶段 P0 暂留的 3 条旧试运行端点（`/v1/dify/trial`、`/v1/dify/trial/{trial_id}`、`/v1/dify/trial/{trial_id}/cancel`）亦已随管家端迁入独立工作台由 **[ADR-0377](../docs/adr/0377-invert-console-host-and-move-operator-studio-to-aiops-console.md) 正式退役**（2026-11-29）。

当前表中保留的 `/v1/dify/management/*`（含 P2 的 6 条独立工作台/原生管家端点与 P3 按 [ADR-0378](../docs/adr/0378-native-consumer-agent-studio-and-optional-dify-retirement-path.md) 新增的 3 条原生客服工作台端点）属于**有界显式例外**，不放宽「禁止改生产业务数据」的红线：

- **它们改的不是生产业务数据，而是 AI-Ops 自身的智能体配置与运行目录。** 不碰充电库、不碰任何订单/
  用户/TDengine 数据，也不执行任何公司侧业务写操作。发布与回滚写的是受管环境 `gateway.db` 里的
  `agent_versions` 与 `chat_route_bindings`（带 `revision` 乐观锁），走同一道发布门与审计账本；原生管家（`engine="node"`）与原生客服（`engine="native"`）直连发布均不经过 Dify `export_dsl`。
- **双重身份与最小作用域强校验，且会话核验解耦 Dify 容器。** 全部 `/v1/dify/management/*`
  均要求「独立发布/试用服务密钥（`AIOPS_GATEWAY_DIFY_PUBLISH_API_KEY` / `TRIAL_API_KEY`，启动期强制与知识库/调试/控制台凭据互不相同）＋ 服务端校验的活动公司会话（边缘桥改经 `login-proxy` 核验，与 Dify API 容器故障域隔离）＋ 租户/应用/环境显式授权」，按人记账（ADR-0024 / ADR-0028 / ADR-0373 / ADR-0377 / ADR-0378）。
- **人工显式触发，不做定时覆盖。** 管家与客服草稿均须由运营显式触发发布并校验白名单/摘要/选库授权与 `revision`；重复发布内容未变时收敛为 no-op，撤回仅标 `retracted` 永不删行（ADR-0127）；客服切至 `engine="native"` 后仍可一键恢复历史 `engine="dify"` 版本。
- **原生双端预览不写正式状态。** `/v1/dify/management/operator/preview*`（复用 `start_operator_cpms`）与 `/v1/dify/management/consumer/preview`（直跑 `consumer_native_runtime`，复用 `trial/result` / `trial/cancel`）均以 JSON 轮询方式运行只读诊断/问答预览，不产生正式版本、不修改路由指针，并支持随时撤销本轮取数授权。


## 二、集合**之外**一律不可达

这条是判据的后半句，与前表同等重要：

- **无数据库连接**：Dify 侧没有任何 MySQL / PostgreSQL / TDengine 凭据，也不在能到这些
  端口的网络位置。本仓的直连库能力（`AIOPS_MYSQL_*` 等）只在网关与诊断主机上存在。
- **无 Redis**：同上。会话/游标那类 Redis 语义只在我们的运行时里。
- **无 kb-service / RAGFlow 内部端口**：Dify 打知识那一跳**只能**落在上表的适配路由上；
  kb-service 与 RAGFlow 的端口不向 Dify 暴露，也不加入它的可达网段。
- **无写端点**：上表的方法列是 `POST`，但它调的是 kb-service 的**检索**端点，语义是只读
  （`KnowledgeSearchGuard` 同一条纪律）。任何会改生产数据的端点都不得进这张表 ——
  见 `AGENTS.md` 的业务边界：第一版只允许诊断和证据交付。

## 二·补、公网入口那一跳：`Authorization` 由谁提供（#614）

适配路由自己认的是**共享凭据**（`AIOPS_GATEWAY_DIFY_KNOWLEDGE_API_KEY`），而它在公网上
**前面还有一跳 nginx**。41 的 `location ^~ /v1/` 会用自己的服务令牌**覆盖** `Authorization`，
那样 Dify 的 key 到不了门（403 `DIFY_CREDENTIAL_REJECTED`，2026-10-09 实测）。

因此为 `/v1/dify/` 单开了一条**更长的前缀** location：保留客户端带来的 `Authorization`，
并且**不**注入入口 / 来源密钥 / 会话 —— Dify 是服务器，不是我们的用户。
形状、理由与验收三处观察点见 `docs/agents/env-41-runbook.md` §1.10。
这是**暴露形态的一次显式决定**（记录在 #614），不是布局细节。

## 二·补二、两种身份：凭据决定，请求不参与（#586）

同一条路由上有**两把凭据**，各自对应一个身份，且**只有凭据能决定它是谁**：

| 凭据 | 身份 | 能到哪 |
|---|---|---|
| `AIOPS_GATEWAY_DIFY_KNOWLEDGE_API_KEY` | `production` | 登记表里全部已登记的 `knowledge_id` |
| `AIOPS_GATEWAY_DIFY_DEBUG_API_KEY` | `debug` | **只有**固定测试租户下、列在调试子集里的 id |

- 身份只**收窄**：调试身份取不到生产范围内的东西；生产身份不受调试子集约束。
- 越权与「未登记」**同为 404** —— 403 会说「这条存在但你不能用」，那本身就是一次对登记表的泄漏。
- 请求里的头、查询串、body 字段**一个都不参与**判定（解析函数连请求对象都不接）。
- 调试三键（凭据 / 固定租户 / 子集）与生产两键一样走**服务端配置**文件；缺一不可、
  半配置是**启动错误**。子集为空 ⇒ 什么都取不到，**不是**「不收窄」。

## 三、三段落地，只有第 1 段进 CI

| 段 | 在哪跑 | 做什么 | 状态 |
|---|---|---|---|
| **1** | **CI**（`tests/dify/test_dify_exposure_registry.py`） | 静态回归：路由表里"面向 Dify 暴露的端点集合" == 本表声明的集合；挂接跳数只能是我们网关的适配路由，且**只读** | ✅ 已落地（11 例） |
| 2 | 验收制品（不进 CI） | 运行时探测：每个已暴露端点验证未授权被拒、授权按只读语义返回 | ✅ `tools/verification/check_dify_exposure.py --runtime`；结果随验收留档 |
| 3 | 验收制品（不进 CI） | 网络面探测：从 Dify 所在宿主的视角验证除登记集合外的公司系统面不可达 | ✅ `tools/verification/check_dify_exposure.py --network`；同上 |

段 2/段 3 要连真实端点与真实 Dify 宿主，**不进 CI**（CI 是 GitHub-hosted，没有那些东西）；
它们的脚本与结果随验收制品留档、可复跑。脚本的退出码与 `verify_banner_car_lookup.py`
同一纪律：`0` 通过 / `1` 有失败 / `2` **未取证**（没给做法、什么都没发）。

## 四、这条判据**不**证明什么

- 它不证明 Dify 那边**配了**这个 endpoint —— 那是运营在控制台里填的动作。
- 段 1 是**静态**的：它读路由表与源码，证明"我们这边暴露了什么"，不证明"运行中的进程
  真的只暴露这些"（那要有真进程才算，段 2 补这一半）。
- 它不证明网络可达性方向上的封锁 —— 段 3 才碰网络，且只在**有真实 Dify 宿主可达**时才
  算取证；否则如实记 2。
