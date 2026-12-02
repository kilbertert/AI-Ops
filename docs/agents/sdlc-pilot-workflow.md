# 多智能体 SDLC 试点运行手册（`AI-Ops` 首个样板间，ADR-0391）

本手册定义 `AI-Ops` 作为公司治理仓 `ai-products/trendpower-sdlc` 首个活跃试点仓的多智能体协同闭环。设计原则是**宿主无关（harness-agnostic）**：同一套技能、子智能体角色、MCP 连接与确定性守卫同时服务 **Antigravity（`agy`）**、**Claude Code**、**Codex**、**`hey-my-buddy`** 并行工作树与纯 CLI，不锁定单一客户端。

---

## 一、跨宿主发现与零复制原则

1. **仓内验证技能跨宿主可见**：
   - 本仓项目级验证技能（`verify-aiops-gateway`、`verify-aiops-client-e2e`）权威实现保持在 `.claude/skills/`；
   - 通过根层 [`.agents/skills.json`](../../.agents/skills.json)（供 Antigravity 等配置驱动宿主自动发现）与 `.agents/skills/*` 相对符号链接（供 Codex 与通用 `.agents` 宿主自动发现）实现零拷贝共享。
2. **宿主机治理套件统一安装**：
   - 在私有治理仓 `ai-products/trendpower-sdlc` 中运行 `./scripts/install-agent-kit.sh --apply`，即可一次性把 `tp-*`、`sdlc-workspace-bootstrap`、`tp-decision-log` 安装到用户 `PATH`，并同步挂载 Antigravity 插件、Claude Code 技能/子智能体/MCP、Codex 技能/子智能体/MCP 及共享 `.agents/skills`。
3. **公共仓隐私边界（硬约束）**：
   - 本仓为公开仓库，严禁提交任何凭据、令牌、内部运维系统地址、内部服务账号、客户明细或开发机绝对路径；
   - 本地任务包与决策账本（`.sdlc-run/`）及能力索引缓存（`.cache/sdlc/`）已加入 `.gitignore`，并由 `sdlc_pilot_check.py --policy-gate` 机械拦阻入库。

---

## 二、与正交五域（ADR-0388）协同的标准内循环

无论使用 `Antigravity`、`Claude Code`、`Codex` 还是 `hey-my-buddy` 执行，均沿同一确定性流水线推进：

1. **需求考古与路由（Module 1，可选）**：
   - 接到外部任务单时，通过 `tp-build-index` 刷新本地私有缓存中的 `AI-Ops` 能力索引，再用 `tp-req-intake` 生成四分类裁决与 `RequirementPacket`（引用精确 `repo:branch:file:line`）。
2. **L1 隔离工作树初始化**：
   - 外部任务单使用 `sdlc-workspace-bootstrap --repo ai-products/ai-ops --zt <id> --type <type> --slug <slug>`（或日常 GitHub 变更使用 `dev-worktree start`）拉起独立任务工作树，严禁在规范主检出直接改码。
3. **正式派工（ADR-0399）**：
   - 主控按[派单手册](domain-dispatch-playbook.md)在现有分类命令中提交交付计划；按结果安排作者、前置契约与独立验证，模块单测由实现者负责。
4. **L3 静态与试点守卫**：
   ```bash
   # 1. 仓内格式、架构与试点测试
   uv run ruff check . && uv run ruff format --check .
   uv run pytest tests/test_repository_layout.py tests/test_readme_architecture.py

   # 2. 联动执行 SDLC 试点门禁（本机装有 trendpower-sdlc 时自动串跑 tp-look-for-harm / tp-stale-tree-guard / tp-commit-ledger-check）
   python3 tools/verification/sdlc_pilot_check.py --base origin/main
   ```
5. **L4 真实运行验证与独立对抗复核**：
   - 涉及 Gateway 对外行为时，运行 `uv run python .claude/skills/verify-aiops-gateway/scripts/observe.py --out dist/verification/gateway`（一次性临时数据根，永不触碰真实 `AIOPS_DATA_HOME`）；
   - 合并前由上下文隔离的 `V1` / `dual-reviewer` 角色独立复核差异、架构边界与隐私红线；
   - 严守交付真相：**已合并 ≠ 已部署 ≠ 已验收**。

---

## 三、CI 与本地门禁分工

| 检查入口 | 运行环境 | 校验内容 | 缺失宿主机治理套件时行为 |
| --- | --- | --- | --- |
| `python3 tools/verification/sdlc_pilot_check.py --policy-gate` | GitHub `Workflow policy`（`.fleet-kit.json`）与本机 | 零跟踪 `.sdlc-run/`、`.agents/skills` 完整性；仅对含外部单号（`ZT-*` / `Zentao:`）的提交校验 4 段 Commit Body 验证账本与单提交单目标 | 纯 Python 标准库内置校验，零外部依赖 |
| `python3 tools/verification/sdlc_pilot_check.py --base origin/main` | 本机开发机（任意智能体宿主） | 上述全部检查 + `fleet-domain-topology --self-check` + `tp-look-for-harm` + `tp-stale-tree-guard` | 提示跳过外部守卫（传入 `--require-sdlc` 时 fail-closed 阻断） |

开发机安装或升级套件后，单独验收正式派工入口；上表的 `--self-check` 只证明路径归属，不证明计划判决或逐文件门禁可用：

1. 在本仓运行[派单手册的租户日志示例](domain-dispatch-playbook.md#二先确定交付物再决定是否并行)，核对 `dispatch_mode=single-session`、`contract_first=false`、`v1_required=true`。
2. 在一次性 Git 仓复制本仓拓扑，提交两个同属 S2 的文件作基线，再同时修改两者。以 `--enforce --base HEAD --allow S2` 检查实际差异：只给其中一个文件 `--allow-path` 时必须因另一个文件越界而失败；分别列出两个文件时必须通过。

任一步不符，先刷新受管套件再复验，不以仅含路径的输出启动任务。上述检查用于开发机派工，不改变 CI 的 `--policy-gate` 或其他仓库原有用法。
