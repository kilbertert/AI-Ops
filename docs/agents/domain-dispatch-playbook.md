# 正交五域与四波次无感自动派单手册

> 主控根据需求和仓库证据派工，不要求用户指定模式、域代号或输入 `/swarm`。路径归属、串行热点与各域验证命令以 [`.fleet-kit.json`](../../.fleet-kit.json) 为准；通用决策规则由开发机受管的 `trendpower-sdlc` 提供。需要查路径归属时用 `fleet-domain-topology --summary`。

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

## 二、先确定交付物，再决定是否并行

主控按[阶段合入条件](actions-delivery.md#阶段合入条件)确定哪些成果能在现有前置条件下分别验收，而非等待另一分支补完。在计划中填写高风险行为（`high_risk`）、下游内核契约变化（`kernel_contract`）和候选切片（`slices`）；每片说明可观察的产出（`outcome`）、自己的验收判据（`acceptance`）和具体文件写集（`paths`）。各片的验收不能互相依赖；动同一状态机、补同一行为的单测或同步手册都不能据此拆出第二位作者。

例如，调整管理台运行日志的租户显示并同步管家排障手册，虽然触及 S2 和 S1b，却只有一个可验收结果。以下为这项改动的最小候选路径示例：

```bash
fleet-domain-topology --repo . --classify \
  --paths 'services/aiops-console/src/components/aiops-operator-run-logs.tsx,docs/agents/operator-cpms/run-logs.md' \
  --plan-json - --json <<'JSON'
{"high_risk":true,"kernel_contract":false,"slices":[]}
JSON
```

命令从当前任务工作树根执行。若任一文件名含逗号，对每个候选文件分别传 `--path <文件>`，不要与 `--paths <csv>` 混用。

此例按 `single-session` 交给一位作者，租户边界仍由独立 V1 验证。每次执行都要读取三个结果：`dispatch_mode` 是作者分工，`contract_first=true` 要求先合兼容的内核契约，`v1_required=true` 要求合入前独立核验（包括原路径规则会要求 V1 的情形）。单作者同样遵守后两项。无路径归属、计划不合法或 CLI 不支持 `--plan-json` 时暂停派工，修正输入或刷新受管套件；不把旧版仅含路径的提示当新判决。

**`four-wave`：** 只有至少两片能分别验收、具体写集互斥且不含串行热点时才并行。不属于任何切片的候选文件留给协调者，不隐式授权给 Worker。用户未显式输入 `/swarm` 时，主控通过 `hey-my-buddy` 和原生子智能体在后台完成以下步骤：

- **Wave 0 — 契约先行（单点串行，消除耦合串扰）**
  - 先由主控会话完成 Doc-first 设计并划定各并行切片的文件写集与预分配 ADR 编号（例如分支 A 用 `N`，分支 B 用 `N+1`）。
  - 若涉及 `L0` 公共契约（`AgentSpec`、`TurnGuard`、Schema、内部签名端点），将契约文件留给协调者，不列入 Worker 写集；先单独提交并合并兼容契约 PR 至 `main`。若不改契约，无需另开内核 PR。
  - **完成判据**：各片写集及所需 ADR 编号已锁定；`contract_first=true` 时，在兼容契约合入、同步新基线后，主控以剩余候选文件重新运行 `--classify --plan-json`，只按新判决启动各片。
- **Wave 1 — 写集隔离并行（多 `dev-worktree` 并发）**
  - 按已判定的切片各建一个独立 `dev-worktree`，不按域数量建树（或经 `hey-my-buddy` 派发 `codex-main`，强制 `"checkout": "worktree"` 与窄 `writeScope`）。
  - 业务分支**严禁**修改 `serial_paths`（`VERSION`、`RELEASE-NOTES.md`、`pyproject.toml`、`uv.lock` 等）。
  - 每个 Worker 交付本片源码与相应单测。提交前及协调者 `accept` 前，对照实际差异与该片具体路径，运行涉及域的 `verify`。写集检查在待验 Worker 实际工作树根以 `--repo .` 运行，不沿用 SessionStart 的主检出；在 `--allow` 所列域内用 `--allow-path` 锁定本片每个具体文件。例如一个 S2 切片只改组件与配套单测时：
    ```bash
    fleet-domain-topology --repo . --enforce --base origin/main --allow S2 \
      --allow-path services/aiops-console/src/components/aiops-operator-run-logs.tsx \
      --allow-path services/aiops-console/src/App.test.tsx
    ```
  - **含 ADR 的收口**：若按[决策记录约定](architecture-decisions.md)须同 PR 提交 ADR，由协调者在最终 rebase 时补入预留编号的 ADR 及获准改动的索引、水位文件。在该分支实际工作树根复验时，`--repo . --enforce --base origin/main` 的文件白名单从**原切片清单**扩展：保留原有的每一个 `--allow-path`，再为具体 ADR 文件、`docs/adr-index.md`、`docs/doc-lifecycle.json` 中获准改动的文件各加一个 `--allow-path`。域清单加入 `V1`；确需更新串行文件时才加 `--allow-serial`。用这份清单复验整条分支，不从最终 diff 反推授权。
  - **完成判据**：差异限于该切片、域级守卫退出码为 `0`，且切片验收与涉及域的 `verify` 均通过。
- **Wave 2 — 上下文隔离对抗验证（`V1` IV&V）**
  - 使用下方第三节模板启动全新上下文的 `V1` 验证智能体；修复-复验循环上限 **2 轮**，超限即停手回架构复盘。
- **Wave 3 — 串行收口、定版与灰度（`P1` + `V1`）**
  - 按下三角依赖顺序（`L0 → S1a/S1b/S2 → P1`）逐个 Squash 合入 `main`。
  - 所有业务 PR 合入后，再由 `P1` 单独开串行定版 PR 同步版本元数据（`fleet-domain-topology --enforce --base origin/main --allow P1 --allow-serial`），随后按分层维护窗口上线并在 `docs/validation/` 留下实网与只读 SQL 对账回执。
  - 完成后通过 `dev-worktree retire` 回收全部工作树，必要时用 `/learn` 沉淀规则至 `AGENTS.md` 或 `Agent-Team-Memory`，不长期保留常驻模块聊天窗口。

- **合并前预检与事件优先评审（评审时机见 ADR-0397；CI 分片见 ADR-0392）**：
  - 每次 `git push` 或开 Ready PR 前先跑 <15 秒本地快门（`ruff` + `policy-gate` + `fleet-domain-topology --enforce` + 定向 `-n 0` 单测，高风险改动先完成下方 `V1` 核验）；
  - 标 Ready 后按[交付手册](actions-delivery.md)处理当前修订的评审与 CI 失败事件；通知遗漏才补查。
  - 严禁以「已划分正交五域」为由在合入 `main` 前关闭全量测试——正交五域隔离的是 Git 写集而非无环运行期导入图，远端 CI 通过 `fleet-kit/actions/ci-{plan,shard,verify}@v1` 的 6 路 LPT 水平分片并发完成本次应跑的测试和构建；以 CI 摘要中的分档与重型路由为准。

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
