# 正交五域与四波次无感自动派单手册

> **无感自治原则**：本手册供智能体在静默判定为 `dispatch_mode=four-wave`（或 `kernel_contract_advisory=true` 且确认改变下游契约）时按需加载，**严禁把分流判断、域代号、`fleet-domain-topology` 命令或 `/swarm` 指令转嫁给用户**。用户只需自然语言提需求；若用户未显式输入 `/swarm`，由主控会话直接在后台经 `hey-my-buddy`（独立 `worktree`）与原生子智能体（`invoke_subagent` / `Task`）完成四波次编排与独立 `V1` 验收。
> **机器真源**：精确路径边界、串行热点与默认验证命令以根层 [`.fleet-kit.json`](../../.fleet-kit.json) 为唯一权威（由 `trendpower-sdlc` L0 内核及其只读投影镜像 `kilbertert/fleet-kit@v1` 自动校验；已配置 `SessionStart` Hook `fleet-domain-topology-hook` 的开发机启动即自动注入，未将 `~/.local/bin` 加入 `PATH` 的环境可直接调用 `~/.local/bin/fleet-domain-topology` 或 `python3 <fleet-kit>/packages/fleet_core/domain_topology.py`）；智能体随时静默调用：
> ```bash
> fleet-domain-topology --summary
> fleet-domain-topology --classify --paths "<候选文件逗号分隔>" --json
> ```

---

## 一、五域拓扑与双引擎路由表

| 域 ID | 拓扑角色 | 业务定位与隐藏秘密 | 推荐主执行引擎 |
| :--- | :--- | :--- | :--- |
| **`L0`** | `kernel`（设计规则底座） | `ScopeContext` 只读公理、`TurnGuard`、`AgentSpec`、`ScopedAgentRunner`、SQLite `VERSION=4`、双角色与 HMAC 签名协议 | `agy` 主控规划 + `codex-deep`（复杂并发/协议/状态机） |
| **`S1a`** | `stream`（C 端价值流） | C 端客服问答、多轮会话、FAQ、知识检索与媒体脱敏（含同域 `tests/` 单测） | `codex-main`（重型业务逻辑）或 `agy`（常规迭代） |
| **`S1b`** | `stream`（管家与健康价值流） | 管家 13 工具排障、账单/6 类商城清分核算、电池健康 `health-v3` 遥测与 CPMS 集成（含同域 `tests/` 单测） | `codex-main`（核算/工具规则）或 `agy`（SOP 与小修） |
| **`S2`** | `stream` + ACL（管理台与编排防腐） | `/aiops/*` 独立管理台前端、边缘桥鉴权隔离与 Dify 31 条契约路由单向适配器 | `agy`（前端 React UI + `browser` 实测）+ `codex-main`（后端桥） |
| **`P1`** | `platform`（交付平台） | `onboarding/`、V2.1 ACR 容器分发、`host_release_agent`、只读排空守卫、CI/CD 与版本定版 | `codex-main`/`codex-deep`（运维状态机与回滚对称）+ `agy` 编排 |
| **`V1`** | `verifier`（独立对抗验证 IV&V） | 架构适应度门禁（AST 锁/目录锁）、黑盒 `verify-aiops-gateway`、对抗探针与实网 SQL 对账回执 | 独立新会话 / `/swarm` 专职 Verifier（高风险启用 `Claude Opus 5.5`） |

> **分工铁律**：模块内单元/行为测试（`tests/<职责>/`）由所属开发域（`L0`/`S1a`/`S1b`/`S2`/`P1`）在同 PR 内自写自闭环；**绝不把单测外包给 `V1`**。`V1` 专注上下文隔离的黑盒对抗验收、架构锁与实网灰度对账。

---

## 二、单会话 vs 四波次调度准则

1. **单域常规需求（`dispatch_mode = single-session`）**
   - 条件：改动仅落入单一 `S1a`、`S1b`、`S2` 或 `P1`，不改变 `L0` 公开接口或跨主机协议。
   - 做法：1 个会话 + 1 个 `dev-worktree` 写完源码与同域单测；若触及 Gateway 对外路由、鉴权或高风险边界，提交前按下方第三节拉起独立 **V1 子智能体**跑黑盒验证。
2. **跨端大特性 / 触及 `L0` 契约 / 季度重构（`dispatch_mode = four-wave`）**
   - **Wave 0 — 契约先行（单点串行，消除耦合串扰）**
     - 先由主控会话完成 Doc-first 设计并划定各并行业务域的写集与预分配 ADR 编号（例如分支 A 用 `N`，分支 B 用 `N+1`）。
     - 若涉及 `L0` 公共契约（`AgentSpec`、`TurnGuard`、Schema、内部签名端点），先单独提交并合并 `L0` 小 PR 至 `main`；若不改 `L0` 契约，则无需伪造 `L0` PR。
     - **完成判据**：无 `L0` 改动时为「各域写集与 ADR 编号已锁定」；有 `L0` 改动时为「`L0` PR 已合入 `origin/main` 且本地主检出已快进同步」。
   - **Wave 1 — 写集隔离并行（多 `dev-worktree` 并发）**
     - 为互不重叠的 `S1a` / `S1b` / `S2` / `P1` 各自创建 `dev-worktree`（或经 `hey-my-buddy` 派发 `codex-main`，强制 `"checkout": "worktree"` 与窄 `writeScope`）。
     - 业务分支**严禁**修改 `serial_paths`（`VERSION`、`RELEASE-NOTES.md`、`pyproject.toml`、`uv.lock` 等）。
     - 每个 Worker 聚焦交付本域源码与同域 `tests/` 单测，提交前及协调者 `accept` 前必须跑通写集硬锁与本域 `verify` 测试：
       ```bash
       fleet-domain-topology --enforce --base origin/main --allow <DOMAIN_ID>
       ```
     - **含 ADR 变更的并行分支衔接**：`docs/adr/**` 归属 `V1`，`docs/adr-index.md` 与 `docs/doc-lifecycle.json` 属 `serial_paths`。Wave 1 Worker 先对纯本域实现跑通 `--allow <DOMAIN_ID>`；若该 PR 按 [architecture-decisions.md](architecture-decisions.md) 须同 PR 交付 ADR，在最终合并前 rebase 收口阶段由协调者（或经授权的 Worker）补入预留编号的 `docs/adr/NNNN-*.md` 及索引/水位线，并用 `--enforce --base origin/main --allow <DOMAIN_ID>,V1 --allow-serial` 复验整条分支后再推送。
     - **完成判据**：`--enforce` 退出码 `0` 且本域 `verify` 测试全绿。
   - **Wave 2 — 上下文隔离对抗验证（`V1` IV&V）**
     - 使用下方第三节模板启动全新上下文的 `V1` 验证智能体；修复-复验循环上限 **2 轮**，超限即停手回架构复盘。
   - **Wave 3 — 串行收口、定版与灰度（`P1` + `V1`）**
     - 按下三角依赖顺序（`L0 → S1a/S1b/S2 → P1`）逐个 Squash 合入 `main`。
     - 所有业务 PR 合入后，再由 `P1` 单独开串行定版 PR 同步版本元数据（`fleet-domain-topology --enforce --base origin/main --allow P1 --allow-serial`），随后按分层维护窗口上线并在 `docs/validation/` 留下实网与只读 SQL 对账回执。
     - 完成后通过 `dev-worktree retire` 回收全部工作树，必要时用 `/learn` 沉淀规则至 `AGENTS.md` 或 `Agent-Team-Memory`，不长期保留常驻模块聊天窗口。

- **合并前预检与 2.5m 抢占式评审协同（ADR-0392 / `fleet-kit@v1`）**：
  - 每次 `git push` 或开 Ready PR 前先跑 <15 秒本地快门（`ruff` + `policy-gate` + `fleet-domain-topology --enforce` + 定向 `-n 0` 单测，高风险改动先完成下方 `V1` 核验）；
  - PR 标 Ready 后不盲等远端全量 CI 结束才读 Devin Review，在 ~2.5 分钟并发核查评审线程与 `origin/main` 前进状态，若有整改或 base 漂移，一次性合并推送让 `cancel-in-progress: true` 截断在途旧跑；
  - 严禁以「已划分正交五域」为由在合入 `main` 前关闭全量测试——正交五域隔离的是 Git 写集而非无环运行期导入图，远端 CI 通过 `fleet-kit/actions/ci-{plan,shard,verify}@v1` 的 6 路 LPT 水平分片保住 100% 覆盖与低墙钟耗时。

---

## 三、V1 独立对抗验证官标准 Brief 模板（上下文物理隔离）

向独立验证子智能体或 `/swarm` Reviewer 派单时，**严禁传入作者的推理过程或自我辩解**，仅提供客观输入：

```text
角色：V1 独立对抗验证官（IV&V）。你与代码作者上下文完全隔离，仅对可观察证据负责。
审查对象：<工作树路径 / PR #编号 / git diff origin/main...HEAD>
目标契约：<关联 ADR / Feature / 验收判据链接>

必做核验：
1. 运行架构与拓扑守卫：
   - fleet-domain-topology --self-check
   - uv run pytest tests/test_repository_layout.py tests/test_readme_architecture.py tests/execution/test_domain_layer_isolation.py tests/dify/test_dify_adapter_seam.py tests/gateway/test_gateway_role_profiles.py tests/test_runtime_retirement.py
2. 若触及 Gateway 对外路由、鉴权或响应形状，在一次性临时数据根运行 verify-aiops-gateway（永不触碰真实 AIOPS_DATA_HOME，不记录设备令牌）。
3. 针对变更路径设计至少 2 个对抗/负向用例（越权 ScopeContext、畸形载荷、TOCTOU、回滚对称性或协议截断边界）。

输出要求：
- 仅报告真实命令退出码、观察到的正/负向行为与精确代码位置；
- 明确列出本地无法证明的远端依赖缺口（真实模型、KB 活性、生产环境）；
- 若发现阻断缺陷，给出最小可复现证据，不替作者静默改测试凑绿灯。
```
