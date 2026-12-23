# AI-Ops 仓库开发共识

本文件仅补充 AI-Ops 常驻约束；服务器级 `AGENTS.md`、Git/PR/CI 与凭据安全规则优先适用，不得放宽。

## 文档语言

- 工程/部署/验收文档（`README.md`、`docs/`、`ops/`、配置注释、回执）与业务 SOP 以中文为准，英文术语仅作辅助；命令、环境变量、JSON 字段、代码标识与协议名保留英文，首次出现附中文解释。

## 目录与模块归属（强制）

- 新增或移动代码、测试、资源、工具、服务与部署资产前先读[现行目录规则](docs/architecture/repository-layout.md#现行目录规则)，通过 `uv run pytest tests/test_repository_layout.py`（测试随职责归类，资源随使用包，依赖单向无环）。
- 新增一级目录或根层入口须同 PR 说明理由并同步目录规范与清单；移动文件须一次性同步调用、动态导入、资源、脚本与文档，保留错误处理与权限校验，**不建立旧路径转发壳**。

## Doc-first 与文档交付

- 重要或高风险变更前读[文档维护流程](docs/README.md#变更前与交付时)：复用既有 Issue/Feature/QA 锁定契约与可观察验收（独立生命周期才另建 brief；提案与现行合同分离，禁以代码改写获批需求或新建重复进度页）；就地更新现行段落，持久验收在 `docs/validation/` 只留一份绑定版本、环境与范围的脱敏回执（保留历史失败，原始日志私有，禁由模型调用或源码声明推导生产启用与业务验收）。
- 查现态按**领域、组件、环境**读[交付索引](docs/agents/current-delivery-state.md)（禁按文件名取“最新”，严守**已合并 ≠ 已部署 ≠ 已启用 ≠ 已验收**）；实操前读[环境手册](docs/agents/env-41-runbook.md)并从受控位置取凭据。

## 业务边界与运行态契约

- **v1 只读诊断边界**：第一版只允许只读诊断与证据交付，严禁重算、补发、退款、修改订单、修改配置、重放消息、消费游标或重启服务；无工程师确认的真实故障结论不得宣称业务准确率已验收；新增动作能力须另行设计审批、权限与审计账本。
- **Dify 契约兼容与原生运行器**：保持 [`ops/dify-exposure-registry.md`](ops/dify-exposure-registry.md) 登记的 Dify 受控管理/知识契约路由、公开 OpenAPI 与 SQLite `gateway_schema`（`VERSION = 4`）向后兼容；双端聊天执行统一收敛至声明式 `AgentSpec` 与进程内 `ScopedAgentRunner`（`engine="native"`），经 `chat_route_bindings` 保障受控版本秒级回退与历史记录只读兼容（[ADR-0383](docs/adr/0383-retain-dify-management-plane-and-retire-legacy-callbacks.md)、[ADR-0385](docs/adr/0385-unified-declarative-agent-spec-and-scoped-agent-runner.md)、[ADR-0410](docs/adr/0410-retire-legacy-dify-and-java-node-chat-runtimes.md)）。
- **双角色与跨主机签名边界**：`AIOPS_GATEWAY_ROLE` 隔离 `control-plane`、`customer-edge` 与 `compat`——**模型 API Key 只留控制面，客户库与 CPMS 凭据只留边缘机**。`POST /v1/internal/remote-tools/execute` 仅对边缘开放（`control-plane` 及含控制面锚点的 `compat` 硬拒 `404 REMOTE_TOOL_DISABLED`），强制 `ScopeContext` 信封与载荷 HMAC-SHA256、查询前后复核租户激活态防 TOCTOU，并剥离边缘相对 `/v1/media/`（保留外链与官方 `tel:`）；受管单元角色注入与 `host_release_agent` `unit_backup_path` 独立回滚对称见[配置参考](docs/agents/config-reference.md)、[ADR-0386](docs/adr/0386-gateway-dual-role-configuration-profiles.md)、[ADR-0387](docs/adr/0387-customer-edge-signed-remote-tool-endpoint-and-managed-role-units.md)。
- **Responses 预算与灰度人工签收**：OpenAI Responses API（`wire_api="responses"`）合并计入 reasoning 与可见输出，`ScopedAgentRunner` 维持 `MIN_RESPONSES_MAX_OUTPUT_TOKENS = 8192` 下限（更高值与 `wire_api="chat"` 配置原样透传）防 `MODEL_OUTPUT_TRUNCATED`；扩面原生路由或跨主机派发须按 [ADR-0188](docs/adr/0188-the-gateway-may-not-run-ahead-of-the-node.md) 先完成边缘升级与签名端点实网验证，经试点真实 HTTPS 问答与只读 SQL/CPMS 对账并获**人工签收**。

## 正交五域与多智能体调度收敛

- **拓扑真源与计划判决**：`{L0, S1a, S1b, S2, P1, V1}` 正交域与 `serial_paths` 唯一真源为 [`.fleet-kit.json`](.fleet-kit.json)（零孤儿、零重叠，对用户无感，禁让用户手跑 CLI、指定域代号或输 `/swarm`）。派工前按[派单手册](docs/agents/domain-dispatch-playbook.md)静默执行 `fleet-domain-topology --repo . --classify --paths "<csv>" --plan-json - --json`（计划无效或工具过期先修复，禁按纯路径提示派工），分别执行 `dispatch_mode`、`contract_first`（内核契约先行）与 `v1_required`（合入前独立 `V1` 核验）。**日常功能分支严禁修改 `VERSION`、`RELEASE-NOTES.md` 等 `serial_paths`**。
- **多智能体调度收敛（[ADR-0388](docs/adr/0388-adopt-fleet-domain-topology-and-four-wave-dispatch.md) / [ADR-0399](docs/adr/0399-dispatch-independent-deliverables.md)）**：
  1. **一成果一作者**：按可独立验收成果派工，单作者闭环源码、同域单测与文档（禁按目录/域数硬拆，禁把单测外包给 `V1`）；仅多个独立可验收且写集互斥的切片才开独立 `dev-worktree` 并行；
  2. **审查验证上下文隔离**：Reviewer 与 `V1` 须与作者上下文物理隔离，仅接收 diff、目标契约与验证命令（修复-复验上限 2 轮）；
  3. **Fleet 仅司分类与写集门禁**：`fleet-domain-topology` 只做域分类、计划判定与 `--enforce` 写集硬锁，不充当第二套竞争调度器；实际派发收敛至宿主原生子智能体或受管隔离工作树。
- **跨宿主技能与试点门禁（[ADR-0391](docs/adr/0391-enable-multi-agent-sdlc-pilot-and-workspace-skills.md)）**：`.agents/skills.json` 与 `.agents/skills/` 暴露项目验证技能，`python3 tools/verification/sdlc_pilot_check.py --base origin/main` 联动本机守卫与 CI `--policy-gate`（[SDLC 试点手册](docs/agents/sdlc-pilot-workflow.md)）。

## 验证与交付

- 拆大需求、备阶段 PR 或组件上线前执行[阶段合入条件](docs/agents/actions-delivery.md#阶段合入条件)（子任务须有独立可部署证据，共享路径不得借未启用父需求推迟回归）；单 PR 单逻辑任务，运行匹配风险的 formatter、静态检查、测试与构建（AI 审查不替代确定性 CI 与人工判断）。
- 旧 CLI 与便携打包已退役，CI 验证 Linux 服务 wheel/sdist 与部署镜像，运维入口统一为 `aiops-admin`（[旧执行器退役](docs/runtime-retirement.md)）。
- 改动 Gateway 对外行为（路由、鉴权、注册、响应形状）时单测不足为证：须用 `verify-aiops-gateway` skill 在**一次性临时数据根**实跑驱动留证——**永不对真实 `AIOPS_DATA_HOME` 运行**，**严禁将设备令牌写入证据或提交**；如实声明本地无法证明的远端依赖（`/diag/*` 真实诊断、模型驱动 run、KB 活性），不把本地绿灯当作覆盖。
