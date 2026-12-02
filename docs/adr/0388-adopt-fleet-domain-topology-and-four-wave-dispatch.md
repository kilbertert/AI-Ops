---
status: active
---

# 388. 接入 `fleet-kit` 正交五域写集门禁与四波次多智能体派单规约

日期：2026-11-30
状态：已采纳；承接 [ADR-0376](0376-deepen-dify-package-into-unidirectional-adapter-ports.md)、[ADR-0384](0384-turn-guard-capability-seam-and-domain-layer-isolation.md) 与 `kilbertert/fleet-kit@v1`（`v1.3.0` / `ADR 0016`），以零拷贝薄壳方式在 `.fleet-kit.json` 声明全仓正交五域代码主权（`L0` / `S1a` / `S1b` / `S2` / `P1` / `V1`）与串行热点，并固化单会话与四波次多智能体协同派单规约。

其中按触及域数选择实现会话的规则由 [ADR-0399](0399-dispatch-independent-deliverables.md) 替代。下文保留当时决策，域归属、串行热点与独立 V1 继续生效。

## 上下文

2026-11-29 架构收敛战役（`#1843`～`#1867`，`v1.45.0`～`v1.46.2`）期间，人工按「AI-Ops 功能业务」「Dify」「功能发版」三板块并行指派三个长会话推进重构。事后取证表明，该三分法虽适合一次性历史债清创，但因混叠了三个非正交维度（业务流 × 外部供应商 × 交付生命周期）而引发严重并发串扰：

1. **写集高频重叠**：单日内 `dify ∩ 功能业务` 重叠 51 个文件、`发版 ∩ 功能业务` 重叠 24 个文件、`dify ∩ 发版` 重叠 18 个文件，9 个文件被三方同时修改；直接引发 `PR #1846` 架构重叠弃用、同机工作树 `pre-push` 互锁阻塞以及 `ADR-0378~0381` 编号冲突顺延。
2. **底座无主与模块孤儿**：`gateway/` 与核心内核缺少独立契约守门人，`services/aiops-console/`（1.76 万行前端）被两方割裂，`health/`、`tdengine_proxy.py`、`data/`、`knowledge/` 与 `integrations/cpms-java/` 长期缺乏显式归属。
3. **单测与独立对抗验证边界不清**：模块单测若抽离给独立会话会造成上下文翻倍与 PR 无法自证；而作者会话自测又存在自我确认偏误，无法捕获如 `v1.46.0` 实网灰度暴露的 Responses API 推理 token 截断等二阶故障。

## 决定

1. **采用 `fleet-kit@v1` 零拷贝声明式拓扑（不向本仓拷贝检查脚本）**：
   - 在 [`.fleet-kit.json`](../../.fleet-kit.json) 启用可选的 `domain_topology` 段，以唯一机器真源将全仓所有受控文件严格无重叠、零孤儿地划归 6 个正交域：
     - `L0`（`kernel`）：核心安全内核、运行引擎、共享存储与双角色配置底座；
     - `S1a`（`stream`）：C 端客服问答、会话与知识检索价值流；
     - `S1b`（`stream`）：B 端管家排障、清分核验、电池健康遥测与 CPMS 集成价值流；
     - `S2`（`stream` + ACL）：`/aiops/*` 独立管理台、边缘桥与 Dify 31 条契约路由单向适配器；
     - `P1`（`platform`）：`onboarding/`、`admin/`、部署脚本、CI/CD 与版本发布平台；
     - `V1`（`verifier`）：架构适应度门禁、黑盒验证工具、契约规格与实网验收回执。
   - 同步声明 `serial_paths`（`VERSION`、`RELEASE-NOTES.md`、`pyproject.toml`、`uv.lock`、`package.json`、`docs/adr-index.md`、`docs/doc-lifecycle.json`），明确这些串行热点禁止在并行功能分支中并发修改。
   - `Workflow policy`（`kilbertert/fleet-kit/actions/policy-gate@v1`）在每次 PR 自动执行 fail-closed `--self-check`（锁死 0 孤儿 / 0 重叠）并输出非阻断 `--classify` 域路由摘要。
2. **薄指针 + 按需派单手册 + 无感自动分流（遵循渐进披露与零用户心智税）**：
   - 依托 `fleet-kit@v1`（`v1.3.1`）提供的 `SessionStart` Hook 适配器 `fleet-domain-topology-hook`（跨 `agy` / `Claude Code` / `Codex` 启动期自动注入脱敏域拓扑）与 [`AGENTS.md`](../../AGENTS.md) 约 8 行薄路由指针，实现**默认静默自治**：智能体定位候选文件后静默执行 `fleet-domain-topology --classify --paths ... --json`，单域需求走单会话闭环（含同域 `tests/<职责>/` 单测），跨端或触及 `L0` 契约的需求按需加载 [`docs/agents/domain-dispatch-playbook.md`](../agents/domain-dispatch-playbook.md) 自动在后台用 `hey-my-buddy`（独立 `worktree`）与原生子智能体执行四波次，无需用户手动触发 `/swarm` 或运行 CLI。
   - 并行 Worker 交付前由协调者/Worker 静默通过 `fleet-domain-topology --enforce --base origin/main --allow <DOMAIN_ID>` 校验写集边界。
3. **对齐现役冲突面台账**：
   - 清理 [`tools/verification/conflict-surface.mjs`](../../tools/verification/conflict-surface.mjs) 中 `#1833` 已退役的 `.sandcastle/implement*.md` 与 `.afk-bootstrap.json` 残留条目，保留仍生效的 `ADR-0033` 串行提示，并纳入 `.fleet-kit.json`、`VERSION`、`docs/adr-index.md` 与 `docs/doc-lifecycle.json`。

## 备选方案与否决理由

- **在本仓 `tools/verification/` 自建专属 Python 域检查脚本**：最强理由是完全贴合本仓且不依赖跨仓发布。否决原因：违反 `fleet-kit` 零拷贝薄壳契约，其他同机项目接入时将被迫复制脚本并再次产生多仓漂移；将引擎下沉至 `fleet-kit@v1` 后一次升级全舰队生效。
- **把 `tests/` 整体划为独立“测试模块”并派专职智能体编写单测**：最强理由是开发与测试职责外观分离。否决原因：破坏“测试随职责归类”的局部性原则（`AGENTS.md` / `repository-layout.md`），导致测试智能体重复加载上下文、开发 PR 无法自证全绿；正确拆分是“单测内嵌各开发域 + `V1` 专司上下文隔离的黑盒对抗验收与架构门禁”。
- **在 GitHub CI 强制阻断任何跨两域的 PR**：最强理由是机械杜绝一切跨域变更。否决原因：日常合理的小范围跨域修复将被迫频繁写豁免，最终削弱门禁公信力；因此仅在 CI 阻断孤儿/重叠拓扑漂移，而将 `--enforce` 写集硬锁留给并行 Worker 派单阶段。

## 影响与约束

- **收益**：消除多智能体并行开发时的文件踩踏与无主孤儿模块，同时保持 `AGENTS.md` 体量紧凑（`< 8 KB`）与日常单域开发零额外流程税。
- **约束**：后续新增顶层目录或未匹配现有 glob 的受控文件时，必须在同一 PR 更新 `.fleet-kit.json` 的 `domain_topology` 归属，否则 `Workflow policy` 会 fail-closed 拦下。
