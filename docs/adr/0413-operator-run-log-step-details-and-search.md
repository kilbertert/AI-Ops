---
status: active
---

# 413. 管家运行日志详情支持受控脱敏的每步真实执行明细与关键词搜索

日期：2026-12-08。状态：已采纳；演进 [ADR-0242](0242-operator-run-metadata-readback.md)、[ADR-0249](0249-run-log-detail-projection.md)、[ADR-0251](0251-run-log-tool-summaries-and-readable-trace.md) 与 [ADR-0390](0390-platform-and-remote-edge-operator-run-log-readback.md)，在零数据库 Schema DDL、零新增 HTTP 路由的前提下，为单条运行详情端点（`POST /v1/dify/management/run-logs/detail`）增补受控脱敏的 `step_details` 投影，并同步清理剩余工具摘要里的截断字典 JSON，使运营与排障人员能够在管理台按关键词搜索并展开查看每一步真实的调用入参、核验项明细与结构化返回。

## 上下文

[ADR-0251](0251-run-log-tool-summaries-and-readable-trace.md) 引入的 `tool_summaries` 受单字段 32 字符与列表仅记 `N项` 的硬约束限制，在真实生产排障中暴露两类核心体验缺口：

1. **摘要层仍有未清洗的字典字段与截断信息**：例如 `cpms_order_settlement` 的 `settlement`、`settlement_mode` 仍以截断 JSON 片段展示（`{"mallOrderStatus":"3","settleme`、`{"effective_mode":0,"label":"电费单`）；`cpms_order_amount_check` 与 `cpms_order_settlement_check` 的 7–10 项清分/金额核验结果仅显示 `7项`/`10项`，限制说明被拦腰截断，运营看到“账面清分不一致”却无法定位究竟是哪一项、差额是多少。
2. **无法展开核查每步真实执行详情与跨步检索**：现有 `agent_runs.snapshot_json` 已完整落盘每次工具调用的 `calls`（入参 `arguments` 与返回 `result`）及 `evidence[tool].data`（含完整 `checks[]`、`limitations[]` 与对账数字），但详情接口此前未投影该层，导致排障人员仍需依赖人工猜想或查库。

## 决定

### 1. 列表与详情严格分层（零 DDL、零新增路由）

- **列表端点（`POST /v1/dify/management/run-logs`，`run_id is None`）保持 31 字段轻量白名单不变**：严禁在列表分页响应中投影 `step_details`，避免列表响应膨胀及破坏既有列表脱敏契约。
- **单条详情端点（`POST /v1/dify/management/run-logs/detail`，`run_id is not None`）新增 `step_details` 列表**：
  - 复用既有物理只读连接（`?mode=ro`）、`Cache-Control: no-store` 与 `self` / `tenant_admin` 双模态鉴权闸，零 SQLite 写入、零新增公网/管理路由（`ops/dify-exposure-registry.md` 维持 31 条）、`gateway_schema` 维持 `VERSION = 4`。
  - 数据来源于既有 `agent_runs.snapshot_json` 的 `calls`（优先）与 `evidence`（历史兼容回退），**严格限定于 `operator_tools.names()` 声明白名单内的工具**，未声明或注入键一律丢弃。
  - 每条 `step_details` 元素采用统一受控结构：`index`（1 起序号）、`tool`、`status`、`arguments`、`refusal`、`data`、`truncated`。周期报告（`par_*`）固定返回空列表 `[]`。

### 2. 硬安全红线与有界裁剪（Fail-Closed）

- **绝对禁止投影**：模型最终答复原文（`answer`、`rendered_result`）、未声明工具、凭据密钥、发起员工身份与内部绑定标识。
- **递归键名清洗 + 值级脱敏**：投影前递归遍历所有字典与数组，剥离键名命中敏感词表（`token` / `secret` / `password` / `authorization` / `cookie` / `credential` / `api_key` / `private_key` / `scope_fingerprint` / `chat_binding` / `b_user_id` / `open_id` / `mobile` / `phone` / `id_card` / `bank_card` / `email` 等）的字段，并对所有字符串执行 `common.redaction.redact_text` 脱敏。
- **确定性体积封顶**：单字符串 ≤1024 字符、嵌套深度 ≤6、单对象 ≤40 键、单数组 ≤30 项（完整覆盖金额/结算核验全部 7–10 项明细，同时有界截断长遥测数组）、单步 ≤16 KiB、全运行 `step_details` ≤128 KiB（远低于 `app_bundle` 512 KiB 与 `dify-console-bridge` 1 MiB 响应上限），发生任何裁剪时显式标记 `truncated: true`。

### 3. 全量 13 工具摘要清洗与前端搜索/展开交互

- `cpms_evidence.extract_tool_summary_fields` 统一清洗 `cpms_order_settlement`（`settlement_mode` 取 `label`、`settlement` 提取可读结算摘要）、`cpms_device_offline`（`window` 格式化时间窗、`summary` 提取标量摘要）与 `cpms_order_communications`（`sources` 记数据源数），不再将原始字典抛入 32 字符截断器；前端同时对历史已落库脏 JSON 做只读兼容解析。
- 独立管理台 [aiops-operator-run-logs.tsx](../../services/aiops-console/src/components/aiops-operator-run-logs.tsx) 为「执行步骤与业务发现」新增顶部关键词搜索栏（实时匹配步骤名、入参、核验项、字段名与数值，自动展开命中步骤并高亮命中文本）、「全部展开 / 全部收起」控制、单步展开抽屉（含调用入参、金额/结算核验专用明细表、通用结构化字段树以及「原始 JSON / 一键复制」视图切换）。

## 备选方案与权衡

- **按需再新增 `/run-logs/step-detail` 二次查询接口**：会扩大 `ops/dify-exposure-registry.md` 暴露面与桥层路由，且无法支持跨全步骤即时搜索。单条详情接口在 128 KiB 严格封顶下一次返回全部步骤脱敏明细，可零新路由支持跨步实时搜索与即时展开。
- **仅在 `result_expired == false` 时返回 `step_details`**：运行结果 TTL 仅 30 分钟，运营日常排障查看的绝大多数历史运行均已过期；参照 [ADR-0249](0249-run-log-detail-projection.md) 与 [ADR-0251](0251-run-log-tool-summaries-and-readable-trace.md) 的排障取舍，`step_details` 仅包含已授权的脱敏工具核验结构，不含模型答复原文，过期后仍可只读排障。

## 后果与跨端兼容

- `36` 独立管理台先升级后，旧控制面/旧客户边缘节点未返回 `step_details` 时前端平滑降级提示（不报错），同时立即美化历史 `settlement` / `settlement_mode` 残缺 JSON；`41` 控制面与远端边缘节点（如 `jiejia`）升级后，历史已落库的 `snapshot_json` 立即支持展开与搜索全部真实执行明细，无需数据迁移。
