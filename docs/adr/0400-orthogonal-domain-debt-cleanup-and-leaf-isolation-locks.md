---
status: active
---

# 400. 正交五域分波次技术债清创、跨层单向依赖永久 AST 锁与文档生命周期收口

日期：2026-12-02  
状态：已采纳（Accepted）；承接 [ADR-0384](0384-turn-guard-capability-seam-and-domain-layer-isolation.md)、[ADR-0388](0388-adopt-fleet-domain-topology-and-four-wave-dispatch.md)、[ADR-0397](0397-event-first-review.md) 与 [ADR-0399](0399-dispatch-independent-deliverables.md)，记录全仓四波次历史技术债清创战役的架构边界收敛，并以永久 AST 回归锁防止叶层与跨流反向依赖回潮。

## 上下文

截至 `f1d4b029`（`ADR-0399` 合入后），仓内已具备 `.fleet-kit.json` 六域零孤儿/零重叠拓扑与按独立可验收成果派工机制，但仍沉积了四类结构性历史技术债：

1. **核心叶层与业务流之间的反向/跨流依赖**：
   - `common/environment_registry.py` 反向导入 `gateway/deployment_environment.py`，破坏 `common/` 纯叶与 `python3 -S` 最小依赖边界；
   - `data/offline_source.py` 反向导入 `operator/device_offline.py`（时间窗与离线分析耦合在业务层）；
   - `operator/operator_agent.py` 与 `operator/operator_cpms.py` 跨流导入 `consumer/presentation.py` 的 `readable_time`（`S1b → S1a` 跨流耦合），`gateway/chat_job_runner.py` 跨层导入 `conversation/conversation_store.py` 的 `TurnCompletionMetadata`。
2. **多域高行龄巨石模块集中膨胀**：
   - `L0`：`execution/scoped_agent_runner.py`（1,704 行，单个 `run()` 方法 755 行）；
   - `S1a`：`knowledge/knowledge_retrieval.py`（1,214 行，检索与签名/Byte-Range 媒体代理混杂）；
   - `S1b`：`data/sources.py`（1,569 行，连接/隧道管理与只读聚合/结算 SQL 混杂）；
   - `S2`：`services/aiops-console/src/components/aiops-agent-studio.tsx`（2,045 行）与 `aiops-environment-releases.tsx`（1,771 行，且缺独立组件单测）；
   - `P1`：`onboarding/wizard_worker.py`（1,291 行）与 `onboarding/wizard_provision.py`（1,173 行）。
3. **缺少针对叶层与 `S1b ↛ S1a` 的永久自动化守卫**：`tests/execution/test_domain_layer_isolation.py` 仅锁定 10 个核心包不反向导入 `onboarding`/`admin`/`gateway.{routers,gateway_api}`，尚未覆盖 `common/`、`data/` 与 `S1b → S1a`。
4. **文档生命周期漂移与交付索引膨胀**：`llmdoc/deployment/delivery-and-hosts.mdx` 落后源码 25 次提交（触发 `tp-doc-gc audit` 强漂移告警）；`docs/agents/current-delivery-state.md` 的 `## 环境目录与开通试点` 节累积了 31 条 `v1.14`–`v1.39` 已被现役行替代的中间建设记录。

## 决定

1. **按正交五域 + 四波次调度完成全仓历史技术债清创（零对外契约破坏）**：
   - **Wave 0（`L0` 内核契约先行，PR `#1917` / `9fc3c7e1`）**：将部署环境校验、时间格式化与会话轮次元数据下沉至 `common/deployment_environment.py`、`common/scalar_rules.py` 与 `common/turn_metadata.py`（`common/` 对包外导入边降至 **0**）；拆解 `scoped_agent_runner.py`（`1,704 → 759` 行，`run()` `755 → 97` 行）为 `remote_tool_protocol.py` 与 `runner_tool_guards.py` 并保持全符号兼容重导出。
   - **Wave 1 & Wave 2（四域写集严格互斥并行实现 + 独立上下文 `V1` 对抗核验 + 串行 Squash 合入）**：
     - `S1a`（PR `#1920` / `d1fe8199`）：`knowledge_retrieval.py`（`1,214 → 586` 行）抽离 `media_delivery.py`；`consumer/presentation.py` 与 `conversation/conversation_store.py` 收口为 `common` 原语恒等重导出；
     - `S1b`（PR `#1921` / `b04626f6`）：切断 `S1b → S1a` 与 `data/ → operator/` 反向依赖（新增 `data/time_window.py`，离线分析迁入 `data/offline_source.py`，`operator/device_offline.py` 收口为 6 行重导出门面）；`data/sources.py`（`1,569 → 843` 行）抽离 `data/mysql_analytics_queries.py` 并完整保留 `sources.pymysql.connect` 猴子补丁接缝与 `SourceError` 类恒等；
     - `S2`（PR `#1919` / `7c9d8942`）：`aiops-agent-studio.tsx`（`2,045 → 519` 行）拆分为 `studio-types.ts`、`studio-entry-cards.tsx`、`studio-operator-workspace.tsx`、`studio-consumer-workspace.tsx`；`aiops-environment-releases.tsx`（`1,771 → 1,395` 行）抽离 `aiops-environment-releases-shared.tsx` 并新增 `aiops-environment-releases.test.tsx`（5 项单测）；
     - `P1`（PR `#1918` / `4385c102`）：`wizard_worker.py`（`1,291 → 491` 行）抽离 `wizard_host_steps.py`、`wizard_provision.py`（`1,173 → 716` 行）抽离 `wizard_target_seed.py`（AST 校验零裸 `sqlite3.connect`），完整保留既有 `monkeypatch.setattr` 接缝并同步刷新 `llmdoc/deployment/delivery-and-hosts.mdx` 至 ADR-0379～0382 现役语义。
2. **在 `V1` 永久固化三条 AST 依赖隔离回归锁（Wave 3）**：
   - 扩展 [`tests/execution/test_domain_layer_isolation.py`](../../tests/execution/test_domain_layer_isolation.py)，基于同一覆盖顶层绝对导入、相对导入与函数内延迟导入的 AST 扫描器，永久强制：
     1. `src/aiops_diagnostics/common/**/*.py` 对任何非 `common` 的 `aiops_diagnostics.*` 导入边严格为 **0**；
     2. `src/aiops_diagnostics/data/**/*.py` 对 `{operator, consumer, conversation, knowledge, dify, gateway, execution, publication, onboarding, admin}` 导入边严格为 **0**（仅允许 `common` / `identity` / `data`）；
     3. `src/aiops_diagnostics/{operator, health, data}/**/*.py` 对 `{consumer, conversation, knowledge}` 导入边严格为 **0**（`S1b ↛ S1a`）；
   - 为三条新锁全部配套 `tmp_path` 自证负例测试，防止扫描器静默空转。
3. **文档生命周期收口与无损压实（Wave 3）**：
   - 将 [`llmdoc/meta.json`](../../llmdoc/meta.json) 中 `deployment/delivery-and-hosts.mdx` 已失效的 `validatedRevision` 显式校准至 Wave 1 合入修订 `4385c102`，与 Wave 1 正文更新共同完成 `tp-doc-gc audit` `llmdoc` 强漂移告警从 `1 → 0` 的闭环收口；
   - 依“本页不累积发布历史”原则将 [`docs/agents/current-delivery-state.md`](../agents/current-delivery-state.md) 中 31 条已被 `1.40`–`1.47` 现役行替代的 `v1.14`–`v1.39` 历史中间行压实为 1 条结构化历史里程碑索引行，完整保留全部现役环境状态、所有 `未宣称/Untried` 边界以及这 31 条行直接引用的全部 39 份 `docs/validation/*.md` 回执链接（其中 38 份为该段独有），确保 `tp-doc-gc audit` 不可达回执计数不增加（维持 `10`，未触发增量）。

## 被否掉的替代形态

1. **单会话一次性重构全部 37+ 文件并提交单一巨型 PR**：
   - *最强理由*：省去 6 次 PR 串行变基与多轮 CI 排队，单次合入即可同时落盘代码与架构锁。
   - *否决原因*：单次修改横跨内核、C/B 端后端、React 控制台、交付向导与文档，PR 评审面与故障归因半径失控，一旦 CI 或实网回归难以单点回滚；拆分为 `L0` 契约先行 + 四域正交互斥切片后，每个 PR 可独立通过 `fleet-domain-topology --enforce`、独立上下文 `V1` 对抗核验与一键 `git revert`。
2. **拆解巨石模块时直接删除旧路径重导出与测试猴子补丁接缝，要求调用方同步改写**：
   - *最强理由*：模块导出面更干净，没有额外的兼容薄层。
   - *否决原因*：仓内存在数十处既有 `monkeypatch.setattr`（如 `sources.pymysql.connect` 32 处、`wizard_provision`/`wizard_worker` 41+ 处）与外部模块导入；强行切断接缝会在非目标域引发连锁改动，破坏写集正交性并显著放大回归风险。因此坚持“先内聚拆解 + 对象恒等（`is`）重导出 + 接缝回归单测”，未来仅在对应调用方自然演进时渐进收缩。
3. **仅在文档与代码评审清单中声明 `common/` / `data/` / `S1b ↛ S1a` 分层原则，不写入 CI AST 锁**：
   - *最强理由*：避免在测试目录增加维护代码，短时间内对日常开发零约束。
   - *否决原因*：历史清创前出现的所有反向与跨流依赖恰恰都是在“仅有口头/文档约定”期间逐步沉积的；遵循 Trust Inverted Pyramid，唯有带 `tmp_path` 自证负例的确定性 AST 门禁才能确保本次清创成果不随后续迭代回潮。
4. **压实 `current-delivery-state.md` 时直接删除历史行及其中引用的回执链接**：
   - *最强理由*：页面字节数更小、观感最简短。
   - *否决原因*：实测 31 条历史行直接链接 39 份 `docs/validation/*.md` 回执（其中 38 份仅由被删行引用，且经二次引用再关联 3 份传递可达回执）；直接删除会导致 `tp-doc-gc audit` 的不可达回执传递闭包从 `10` 暴增至 `51`（增量 `+41`，直接击穿 `bloat_unreachable_receipts: 30` 阈值），将历史证据误送入垃圾回收。采用“现役行独立展示 + 历史里程碑单行汇总保留全部 39 份回执指针”兼顾可读性与证据链可达性。

## 后果

- **正向收益**：
  - 全仓 7 处超千行巨石模块全部完成拆解（其中 6 处降至千行以内，`aiops-environment-releases.tsx` 从 1,771 行降至 1,395 行并补齐独立组件单测），且 31 条 Dify 暴露面、SQLite `gateway_schema` `VERSION = 4`、`python3 -S` 零第三方依赖约束、`.spec/` 锚点与全仓既有单测 100% 零破坏。
  - `common/` 纯叶、`data/` 零上行依赖与 `S1b ↛ S1a` 成为 CI 强制执行的永久不变式。
  - `tp-doc-gc audit` 的 `llmdoc` 强漂移告警由清创前的 `1` 收口为 `0`（Wave 1 正文刷新 + Wave 3 显式锁定 `validatedRevision`），文档水位线推进至 `0400`。
- **成本与约束**：
  - 拆分模块在原入口保留了薄兼容重导出层（如 `gateway/deployment_environment.py`、`operator/device_offline.py`、`knowledge_retrieval.py` 媒体导出、`wizard_worker.py` 接缝包装），后续新增功能应直接面向新模块而非继续向旧入口堆积逻辑。
  - 任何未来需要被 `S1a` 与 `S1b` 共享的纯函数/数据结构，必须先在 `common/`（或无业务语义的数据基础层 `data/`）沉淀为独立契约，CI 将 fail-closed 拦截跨流或反向捷径导入。
  - 在 GitHub 分支保护要求 PR 领先最新 `main` 的规则下，多路并行切片合入需依次变基并复跑约 2 分钟 6 分片 CI；由于写集严格正交，变基全程零冲突，但调度方须预留串行合入窗口。
