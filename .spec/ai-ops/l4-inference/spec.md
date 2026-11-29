---
title: l4-inference
desc: 业务路线与一次性模型请求
code:
  - src/aiops_diagnostics/common/model_request.py
related:
  - src/aiops_diagnostics/consumer/consumer_chat_service.py
  - src/aiops_diagnostics/execution/turn_guard.py
  - src/aiops_diagnostics/execution/tool_catalog.py
  - src/aiops_diagnostics/execution/scoped_agent_runner.py
  - src/aiops_diagnostics/publication/agent_spec.py
  - src/aiops_diagnostics/gateway/native_agent_runtime.py
  - src/aiops_diagnostics/consumer/presentation.py
  - src/aiops_diagnostics/operator/ops_analysis_narrative.py
  - src/aiops_diagnostics/dify/dify_trial.py
  - src/aiops_diagnostics/common/answer_language.py
  - src/aiops_diagnostics/publication/qa_rag.py
  - src/aiops_diagnostics/publication/agent_debug.py
  - src/aiops_diagnostics/publication/dify_dsl_sync.py
  - src/aiops_diagnostics/conversation/faq.py
  - src/aiops_diagnostics/publication/agent_manifest.py
  - src/aiops_diagnostics/conversation/clarification.py
  - src/aiops_diagnostics/dify/dify_tools_catalog.py
  - services/dify-console-bridge/dify_console_bridge/bridge.py
  - src/aiops_diagnostics/dify/dify_knowledge_api.py
  - src/aiops_diagnostics/publication/agent_content.py
  - src/aiops_diagnostics/dify/dify_debug_identity.py
  - src/aiops_diagnostics/publication/shortcut_migration.py
---
# l4-inference

## raw source

C端走已登记 Dify 工作流（`engine="dify"`），管家走 Java 节点（`engine="node"`）；按租户/版本显式启用 `engine="native"` 时，双端统一由中心 `ScopedAgentRunner` 基于声明式 `AgentSpec` 执行。试用按应用绑定走对应草稿路线。
Python Thin Harness、诊断 CLI、通用问答/分类回退不属于当前架构。

## 不变量

- 入口缺少业务绑定时明确拒绝，不回落旧执行器或旧 FAQ 匹配；C 端强制 `MIN_SERVICEABLE_CALLBACK_VERSION = 6`（ADR-0383），旧意图分类器（`consumer_intent.py`）与 v1–5 回调（`legacy_callbacks.py`）已退役；线上、Studio 预览与停用候选的三点安全守卫统一经 `execution/turn_guard.py`（`TurnGuard` 协议，ADR-0384）执行，业务核心层零 `onboarding` 反向依赖。
- 按 ADR-0385，双端统一声明式 `AgentSpec` 存在 `agent_versions.snapshot_json["agent_spec"]`（零 DDL 改动）；`model_request.chat_tool_step` 基于标准库 `bounded_http` 兼容 `chat`/`responses` 双协议流式工具调用；`ScopedAgentRunner` 全程受 `TurnGuard` 三点守卫与严格预算约束（C 端 ≤ 8 次工具调用、管家 ≤ 12 轮模型迭代），模型 API Key 永不离开中心面，远端客户机经签名只读 `RemoteToolExecutor` 取证，支持秒级回滚至 `dify`/`node`。
- 运维聚合说明等一次性模型辅助请求只有一次有界 HTTP 请求，不生成工具调用、任意 shell 或持久线程。
- 结构化输出不完整、拒绝、工具调用均拒绝；语言守卫在业务定稿点执行。
- 发布/知识元数据校验保留，旧 Python 草稿与工具名单不再执行。
