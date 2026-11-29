---
title: tool-allowlist
desc: 节点工具按当前任务清单授权
code:
  - src/aiops_diagnostics/operator/operator_cpms.py
related:
  - src/aiops_diagnostics/execution/execution_manifest.py
  - src/aiops_diagnostics/execution/node_publication.py
  - src/aiops_diagnostics/execution/tool_catalog.py
  - src/aiops_diagnostics/publication/agent_spec.py
---
# tool-allowlist

## raw source

旧七工具及共享租户 provider 已退役；管家节点工具由 `src/aiops_diagnostics/operator/operator_tools.json` 唯一声明，由任务绑定、发布清单与双端统一 `AgentSpec` / `tool_catalog.py`（ADR-0385）共同约束，C 端与管家端工具目录按 `entry` 严格隔离。

## 不变量

- 任务、节点、公司主体、订单和发布版本必须一致，读前/完成/回读均复核。
- 模型不能提交 SQL、改租户或取得共享业务凭据。
- 空工具集合不自动恢复默认；草稿试用不推进正式发布指针。
- 结果引用本轮证据，不声称执行过退款/修改等业务动作。
