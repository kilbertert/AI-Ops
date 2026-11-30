---
status: active
---

# 391. 启用多智能体 SDLC 试点门禁与跨宿主项目技能发现

日期：2026-11-30
状态：已采纳；承接 [ADR-0388](0388-adopt-fleet-domain-topology-and-four-wave-dispatch.md)（`fleet-kit` 正交五域写集门禁）与治理仓 `ai-products/trendpower-sdlc` v0.2.0，将 `AI-Ops` 作为首个活跃试点仓接入多智能体 SDLC 确定性门禁，并打通 Antigravity、Claude Code 与 Codex 的项目级验证技能发现。

## 上下文

`AI-Ops` 已在 ADR-0388 落地正交五域拓扑与无感自动派单，但在接入 `ai-products/trendpower-sdlc` 作为首个试点时暴露出三个跨宿主工程断点：

1. **项目级验证技能绑定单一宿主目录**：`verify-aiops-gateway` 与 `verify-aiops-client-e2e` 仅存放在 `.claude/skills/` 下，Claude Code 可直接发现，但 Antigravity（读取 `.agents/skills.json` / `.agents/skills/`）与 Codex（扫描 `.agents/skills/`）无法自动感知本仓运行时验证技能。
2. **本地 SDLC 任务元数据与严格目录门禁冲突**：`sdlc-workspace-bootstrap` 与内循环默认在工作树内生成 `.sdlc-run/`（任务包与决策账本）及 `.cache/sdlc/`，此前未加入 `.gitignore`，会直接触发 `tests/test_repository_layout.py` 失败或被误提交。
3. **缺少兼容公开 CI 的试点守卫桥接**：治理仓 `ai-products/trendpower-sdlc` 位于公司私有 GitLab，无法在公开 GitHub Actions 的 `Workflow policy`（无 `.venv` 环境）直接拉取；需要一层纯 Python 标准库的仓内试点校验器，在 CI 守住确定性基线，在本机开发机自动联动 `tp-look-for-harm`、`tp-stale-tree-guard` 与 `tp-commit-ledger-check`。

## 决定

1. **新增根层 `.agents/` 跨宿主技能发现入口（零复制）**：
   - 创建 [`.agents/skills.json`](../../.agents/skills.json)（指向 `.claude/skills`）与 `.agents/skills/{verify-aiops-gateway,verify-aiops-client-e2e}` 相对符号链接，保持 `.claude/skills/` 为唯一源码真相源。
   - 同步在 [`tests/test_repository_layout.py`](../../tests/test_repository_layout.py)、[`docs/architecture/repository-layout.md`](../architecture/repository-layout.md)、[`.llmdocignore`](../../.llmdocignore) 与 [`.fleet-kit.json`](../../.fleet-kit.json)（归属 `V1` 验证域）完成声明，保持 0 孤儿、0 重叠。
2. **忽略本地 SDLC 运行态产物并接入 `sdlc_pilot_check.py` 门禁**：
   - 在 [`.gitignore`](../../.gitignore) 忽略 `.sdlc-run/` 与 `.cache/sdlc/`。
   - 新增纯 Python 3 标准库校验脚本 [`tools/verification/sdlc_pilot_check.py`](../../tools/verification/sdlc_pilot_check.py) 及单元测试 [`tests/tooling/test_sdlc_pilot_check.py`](../../tests/tooling/test_sdlc_pilot_check.py)，并在 `.fleet-kit.json` 的 `policy_gate.custom_checks` 注册 `python3 tools/verification/sdlc_pilot_check.py --policy-gate`：
     - `--policy-gate` 机械校验 `.sdlc-run/` 零入库、`.agents/skills` 全部可读，以及凡带外部任务单标识（`ZT-*` / `Zentao:`）的提交必须满足 4 段 Commit Body 验证账本与单提交单目标（不干扰日常无外部单号的 GitHub 维护提交）；
     - 本地内循环模式（`python3 tools/verification/sdlc_pilot_check.py --base origin/main`）自动联动本机 `fleet-domain-topology`、`tp-look-for-harm` 与 `tp-stale-tree-guard`（传 `--require-sdlc` 时强制 fail-closed）。
3. **沉淀多智能体试点手册并坚守公开仓隐私边界**：
   - 新增中文手册 [`docs/agents/sdlc-pilot-workflow.md`](../agents/sdlc-pilot-workflow.md) 并在 [`AGENTS.md`](../../AGENTS.md)、[`docs/README.md`](../README.md) 与 [`llmdoc/governance/governance-afk.mdx`](../../llmdoc/governance/governance-afk.mdx) 建立入口；全部公开仓文档不写入内部服务地址、凭据路径、服务账号或宿主机绝对路径。

## 备选方案与否决理由

- **将 `.claude/skills/` 整体搬迁至 `.agents/skills/` 并删除 `.claude/skills/`**：最强理由是消除双目录映射、仅留一个路径。否决原因：现有大量文档、验收脚本与 Claude Code 习惯直接引用 `.claude/skills/verify-aiops-gateway/scripts/observe.py`，硬搬会破坏既有调用与历史回执可复现性；采用 `.agents/skills.json` + 相对符号链接即可在不破坏原入口的前提下实现全宿主零拷贝发现。
- **在 GitHub Actions `Workflow policy` 中拉取私有治理仓 `trendpower-sdlc` 并强制拦截 `Look-for-Harm`**：最强理由是 CI 与本地运行完全同源二进制。否决原因：`AI-Ops` 在 GitHub 为公开仓，公开 Runner 既不应持有公司内网私有仓访问凭据，也不应在无人值守 CI 中因常规 `deploy/` 或 `pyproject.toml` 升级触发未豁免阻断；由纯标准库 `--policy-gate` 守住确定性基线、本地内循环执行完整 Trust Pyramid 守卫更安全稳健。
- **仅在 Codex 桌面端安装插件而不调整 `AI-Ops` 仓内结构**：最强理由是零改动 `AI-Ops`。否决原因：违背多智能体解耦目标，Antigravity 与 Claude Code 仍无法自动发现本仓验证技能，且 `.sdlc-run/` 仍会污染工作树并缺少确定性试点门禁。

## 影响与约束

- **收益**：Antigravity、Claude Code、Codex 与 `hey-my-buddy` 在 `AI-Ops` 中共享同一套项目验证技能与试点门禁，不引入外部 CI 依赖或破坏日常 GitHub 维护流。
- **约束**：后续新增项目级验证技能时，需同步在 `.agents/skills/` 补齐相对符号链接（或由 `sdlc_pilot_check.py --policy-gate` 检出断链）；带 `Zentao:` / `ZT-*` 标识的提交必须完整填写 4 段 Commit Body 账本。
