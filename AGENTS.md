# AI-Ops 仓库开发共识

本文件只补充 AI-Ops 项目的约束；服务器级 `AGENTS.md`、Git/PR/CI、凭据和安全规则仍然优先适用，不能被本文件放宽。

## 文档语言

- 面向工程师、部署人员和业务验收人员的文档必须以中文为主：`README.md`、`docs/`、`ops/README.md`、配置模板注释和验收记录均适用。
- 命令、环境变量、JSON 字段、代码标识、协议名称和必要的英文原文保持不变，并在首次出现时给出中文解释。
- 业务 SOP 以中文为准；英文技术术语只能作为辅助，不得替代中文结论、限制条件和操作说明。

## 目录与模块归属（强制）

- 新增或移动源码、测试、资源、工具、服务或部署资产前，先读
  [目录规范](docs/architecture/repository-layout.md#现行目录规则)，按职责选择既有目录。
- 文件放置必须通过 `uv run pytest tests/test_repository_layout.py`；测试随职责归类，资源跟随使用它的包。
- 新增一级职责目录或根层入口时，在同一 PR 中说明现有目录不能承载的原因，同步目录规范与检查清单。
  模块职责和依赖方向由代码审查核对，不能把路径检查通过当作架构设计已通过。
- 移动文件必须同步调用、动态导入、资源加载、构建/部署脚本和当前文档，保留错误处理与权限校验；
  验收以原入口可运行为准，不建立旧路径转发壳。

## Doc-first 与文档交付

重要或高风险变更前，先读[文档维护流程](docs/README.md#变更前与交付时)，在已有任务中
确定权威契约、约束、可观察验收和必读来源。复用已有 Feature/QA；只有独立生命周期需要时
才另建 brief，琐碎可逆变更不另写。未实施提案与现行合同分开，不能用代码自动改写已批准需求。

交付时更新受影响的现行段落并明确替代关系；进度复用 Issue，普通检查引用 PR/CI，
需持久证据的事件只留一份验收回执，不再另写同内容的开发进度。历史失败与原始证据保留，
原始日志和生产记录保持私有。验收结果须绑定版本、环境和范围，不能由模型调用推导业务验收。
新文档须有不同的读者、用途或生命周期，并在原任务说明；仅放链接或重述状态不构成新建理由。

回答当前状态时从[交付索引](docs/agents/current-delivery-state.md)选择**本领域、组件、环境**的
证据，不按全目录文件名选“最新”。真实操作前读[环境手册](docs/agents/env-41-runbook.md)的相关章节，
新增可复用步骤更新对应手册；凭据从受控位置读取。检索摘要仅作路由，源变化只触发复核。

## 业务边界

- 第一版只允许诊断和证据交付，禁止重算、补发、退款、修改订单、修改配置、重放消息、消费游标和重启服务。
- 没有工程师确认的真实故障结论时，只能报告自动化验证、生产只读回放或真实模型验证，不能宣称业务准确率已经验收。
- 新增动作能力必须另行设计审批、权限和审计账本，不能在诊断工具中顺手加入。

## 双角色运行态、跨主机边界与原生灰度

- **管理面与执行面解耦（ADR-0383 / 0385）**：保留 `ops/dify-exposure-registry.md` 登记的 31 条 Dify 契约路由（含管理、知识检索与内部工作区查询）、公开 OpenAPI 与 SQLite `gateway_schema`（`VERSION = 4`）稳定；双端执行数据面统一收敛至声明式 `AgentSpec` 与进程内 `ScopedAgentRunner`（`engine="native"`），并通过 `chat_route_bindings` 保留 `dify`/`node` 原版本秒级回退路径。
- **跨主机签名只读边界纵深防御（ADR-0387）**：`POST /v1/internal/remote-tools/execute` 面向 `customer-edge`（及未命中控制面锚点的兼容过渡边缘实例）暴露，显式 `control-plane` 与命中控制面锚点的 `compat` 实例一律硬拒 `404 REMOTE_TOOL_DISABLED`；请求须绑定 `ScopeContext` 信封并校验载荷级 HMAC-SHA256，查询后复核租户激活态防 TOCTOU，跨主机返回须剥离边缘相对 `/v1/media/` 路径（保留外链与官方 `tel:`）；模型 API Key 只留控制面，客户库与 CPMS 凭据只留边缘机。
- **零明文凭据角色注入与回滚对称（ADR-0386 / 0387）**：控制面 OCI 单元采用 `--env-file .../container.env --env-file .../gateway.env` 顺序让受管环境文件可显式覆盖默认角色（严禁命令行 `-e AIOPS_GATEWAY_ROLE=` 压过 `gateway.env`）；边缘 OCI 单元与边缘非容器 systemd 单元分别经 `-e` 与 `/usr/bin/env` 固定为 `customer-edge`；`host_release_agent` 回滚必须独立恢复 `unit_backup_path`，不得绑在 `nginx_changed` 分支下。
- **分层上线与推理协议预算对齐（ADR-0188 / 0385 / 0387）**：OpenAI Responses API（`wire_api="responses"`）将 reasoning 与可见输出合并计入 `max_output_tokens`，`ScopedAgentRunner` 在 `responses` 路径维持 `MIN_RESPONSES_MAX_OUTPUT_TOKENS = 8192` 下限（显式更高值与 `wire_api="chat"` 正整数配置原样透传），防止历史 Chat Completions 小 `max_tokens` 触发 `MODEL_OUTPUT_TRUNCATED`；扩面 `engine="native"` 前须在试点租户跑通真实 HTTPS 问答与独立只读 SQL/CPMS 对账并获人工签收，远端客户环境须先完成目标边缘机升级与签名端点实网验证后再另行启用跨主机派发。

## 正交五域与无感自动派单

- 全仓按 `{L0, S1a, S1b, S2, P1, V1}` 正交代码主权域与串行热点（`serial_paths`）划分，唯一机器真源在 [`.fleet-kit.json`](.fleet-kit.json) 并由 `fleet-kit@v1` 自动校验零孤儿与零重叠；**分类与调度对用户保持无感**——严禁要求用户手动跑 `fleet-domain-topology`、指定域代号或输入 `/swarm`。
- 接到任何编码/修复/重构需求后，智能体定位候选目标文件并**静默执行** `fleet-domain-topology --classify --paths "<csv>" --json` 自动分流：
  - **单域常规需求**（`dispatch_mode=single-session` 且 `kernel_contract_advisory=false`，或仅改 `L0` 内部实现不破下游契约）：**1 个会话 + 1 个 `dev-worktree` 直接闭环**（同分支交付源码与 `tests/<职责>/` 单测）；触及 Gateway 对外行为或高风险边界时，合并前静默派上下文隔离的 **V1 子智能体**跑黑盒验证。
  - **跨端大特性 / 触及 `L0` 下游契约 / 季度重构**（`dispatch_mode=four-wave`，或 `kernel_contract_advisory=true` 且确认改变下游契约）：按需加载[正交五域派单手册](docs/agents/domain-dispatch-playbook.md)，自动在后台用 `hey-my-buddy`（独立 `worktree`）与原生子智能体执行 `L0 契约先行 → S1a/S1b/S2 写集隔离并行（--enforce）→ V1 独立黑盒挑刺 → P1 串行收口定版`（用户显式输入 `/swarm` 时复用 Swarm 面板，未输入时静默自治）；日常功能分支严禁修改 `VERSION` 与 `RELEASE-NOTES.md`。
- 派单影子试点：每个新工程需求由主控在派工前按[试点手册](docs/agents/sdlc-pilot-workflow.md#分流影子试点)留样，交付后回填；不向用户询问模式，不改变以上派单与高风险独验。
- **多智能体 SDLC 首个试点（ADR-0391）**：本仓通过 `.agents/skills.json` 与 `.agents/skills/` 向 Antigravity、Codex 与 Claude Code 统一暴露项目验证技能，并通过 `python3 tools/verification/sdlc_pilot_check.py --base origin/main` 联动宿主机 `trendpower-sdlc` 守卫与 CI 策略门禁；完整多宿主协同流程见[SDLC 试点手册](docs/agents/sdlc-pilot-workflow.md)。

## 验证与交付

- 拆分大需求、准备阶段 PR 或安排组件上线前，执行[阶段合入条件](docs/agents/actions-delivery.md#阶段合入条件)。
  子任务完成须有独立可部署证据；共享路径变化不能借未启用的父需求推迟回归。
- 代码、配置、打包或文档流程变更都要运行与风险匹配的 formatter、静态检查、测试和构建检查。
- 诊断/交互式/设备 CLI 与便携打包已退役；CI 验证 Linux 服务 wheel/sdist 与部署镜像。运维入口为 `aiops-admin`。
- 每次 PR 只解决一个逻辑任务；AI 审查是建议，不替代确定性 CI 和人工判断。
- 改动影响 Gateway 的对外行为（路由、鉴权、注册、响应形状）时，单测不足以作为证明：
  用 `verify-aiops-gateway` skill 在一次性数据根上把 gateway 真跑起来并驱动它，
  留下证据。该 skill 的 `features/` 列出可本地验证的范围。
- **该 skill 的边界要如实说**：它可证明 API 契约与鉴权模型，
  **不能**证明 `/diag/*` 真实诊断、模型驱动的 run、KB 活性——这些依赖远端服务。
  改动落在这些路径上时，明说本地无法证明，不要把本地绿灯当作覆盖。
- 验证跑在临时数据根上；**永不对真实 `AIOPS_DATA_HOME` 运行**，
  也**不要把设备令牌写进证据或提交**。
