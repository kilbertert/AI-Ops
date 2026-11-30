---
status: active
---

# 396. 管家周期可用报告 Phase-1b：受控五维取证归因闭环与四段式标准报告装配

日期：2026-11-30。适用范围：禅道 #13261 第一期完整闭环（Phase-1b，延续 [ADR-0395](0395-periodic-site-availability-report-phase1a.md)）。

## 上下文

[ADR-0395](0395-periodic-site-availability-report-phase1a.md) 落地了周期可用报告的异步接口（`/v1/site-ops/availability-reports`）、Stage-1 确定性枪秒核算引擎与 5 项只读原子取证工具骨架，并将 AI 归因显式保持在 `pending_phase1b`。

对照第一期详细研发方案，仍需完成三项核心闭环才能交付完整的一期报告：

1. **五维只读取证与实库 MySQL 8.0 口径对齐**：生产只读库中 `ch_device_type` 型号字段为 `pile_brand`/`name`/`pile_type`/`child_device_num`/`pile_power`/`gun_voltage_upper`/`gun_voltage_floor`/`gun_rated_current`/`gun_power`，且 `iot_device_failure_records`（`utf8mb4_general_ci`）与 `ch_order_info` / `iot_device_offline_monitor`（`utf8mb4_0900_ai_ci`）排序规则不同，跨表 `UNION ALL` 或 `JOIN` 会触发 MySQL Error 1267。
2. **Stage-2 受控 AI 取证归因闭环**：围绕 Stage-1 折叠后的《周期异常现象基线包》，以有限轮次调用五大只读原子取证工具交叉印证，将每个异常事件簇收敛至 6 大标准归因分类并附带客观证据摘要，且绝不让模型修改任何 Stage-1 客观数字。
3. **Stage-3 四段式标准报告装配与确定性渲染**：将 Stage-1 客观指标（含有效运营设备总数、完整异常收敛漏斗、分站主型号、无阈值持续失联设备 `spec`/`protocol`、亚健康设备候选与固件/协议/型号/品牌横向稳定性切片）与 Stage-2 归因结论合并，输出结构化四段报告与确定性 `report_markdown`；在无异常、`customer-edge` 角色（无外联模型凭据）或模型不可用/超时场景下，诚实降级并完整保留 Stage-1 数值。

## 决定

- **严格三阶段解耦与数字红线。**
  - **Stage-1（后端确定性基线）**：`data/periodic_availability_source.py` 与 `operator/periodic_availability.py` 负责租户与站点交集收敛、跨窗截断与同枪重叠去重、5 分钟高频抖动折叠、正常业务停机剥离（空白归一化以同时识别 `"APP 远程停止"` 与 `"APP远程停止"`）、未来窗尾截断保护（`as_of` 存在时避免把未发生时段误计为故障时长）、运营设备数与分站主型号聚合、无阈值持续失联 `spec`/`protocol` 提取、全自愈亚健康设备预警筛选以及固件/协议/型号/品牌横向稳定性切片。
  - **Stage-2（受控 AI 自主取证归因）**：新增 `operator/periodic_availability_attribution.py`，复用 `common/model_request.py::chat_tool_step`（兼容 `responses` 与 `chat` 双协议，遵循 `responses` 最小输出预算下限 8192 token）。模型仅接收精简的《周期异常现象基线包》，最多执行 5 轮推理、单轮最多并发 6 次取证、总计最多 18 次工具调用、总墙钟预算 90 秒。每次取证都复用当前作业已冻结 `QueryScope` 的只读 `MySQLSource`，返回经脱敏与长度截断的结构化 JSON。模型最终输出受控 JSON，每个事件簇只能归入 6 大标准分类之一（`hardware_fault` / `single_device_network` / `site_common_cause` / `rated_parameter_mismatch` / `firmware_or_protocol_batch` / `insufficient_evidence`），幻觉或越界标识一律丢弃并由后端回落为 `insufficient_evidence`。
  - **Stage-3（确定性四段装配与 Markdown 渲染）**：新增 `operator/periodic_availability_report.py`，完全由后端依据 Stage-1 精确数值与 Stage-2 已校验分类计算六类归因分布件数、波及异常单数与占比，绝不采信模型算术；统一输出向后兼容的顶层 KPI 字段、四段结构化 `sections`（`overview`、`root_cause_distribution`、`site_operations`、`quality_insights`）、审计轨迹 `ai_diagnosis_trace` 及面向业务交付的 `report_markdown`。
- **五维取证工具无跨表排序规则冲突。** `operator/periodic_availability_evidence.py` 全部工具在单一 `REPEATABLE READ` 只读快照内分表执行有界 `SELECT ... LIMIT` 并在 Python 侧合并排序或分组，彻底消除 `utf8mb4_general_ci` 与 `utf8mb4_0900_ai_ci` 跨表 `UNION ALL`/`JOIN` 引发的 MySQL 1267 错误；所有 `LEFT(..., %s)` 长度统一参数化为 `TEXT_CHARS`；`evidence_physical_specs` 对齐 `ch_device_type` 真实物理列（`pile_brand`/`name`/`pile_type`/`child_device_num`/`pile_power`/`gun_voltage_upper`/`gun_voltage_floor`/`gun_rated_current`/`gun_power`）并按“设备台账 → 最近订单 → 离线监控规格”三级兜底；`evidence_raw_order_snapshot` 补齐订单异常与计量快照字段并统一经 `sanitize_data` 与 `redact_text` 脱敏。
- **双角色边界与诚实降级状态机。** 延续 [ADR-0386](0386-gateway-dual-role-configuration-profiles.md) / [ADR-0387](0387-customer-edge-signed-remote-tool-endpoint-and-managed-role-units.md) 的安全边界，不在客户边缘角色外联模型推理；`ai_diagnosis_status` 收敛为 5 个诚实终态：
  - `completed`：受控取证与结构化归因完成；
  - `skipped_no_anomalies`：范围为空或周期内无有效异常、无未恢复故障/失联及无亚健康候选，跳过模型调用；
  - `skipped_customer_edge`：运行在 `customer-edge` 角色（无模型 API Key），保留完整 Stage-1 确定性四段报告与 Markdown；
  - `degraded_model_unavailable`：模型凭据缺失、额度耗尽、鉴权被拒或上游不可用，保留完整 Stage-1 确定性四段报告与降级说明；
  - `degraded_timeout_or_budget`：达到步数/时间预算或模型未产出合规结构化 JSON，保留完整 Stage-1 确定性四段报告并把未定性事件归为 `insufficient_evidence`。
- **沿用既有异步契约与 Schema v4。** 不改 SQLite Schema v4，不增新表，不改 `/v1/site-ops/availability-reports` 路由与鉴权边界；在 `gateway_runtime.py` 透传请求 `language` 至周期报告执行器，在 `common/i18n.py` 显式映射 `PERIODIC_REPORT_FAILED` 错误文案。

## 备选方案

- **由大模型直接生成整份四段报告正文与百分比统计（已否决）**：违背第一期研发方案“严禁大模型修改第一阶段任何客观数值”的工程红线，存在幻觉算错率、跨表口径漂移与降级后无报告可交付的风险。
- **在 SQL 中用 `COLLATE utf8mb4_0900_ai_ci` 强制跨表 `UNION ALL`（已否决）**：强制 `COLLATE` 易导致索引失效且在不同 MySQL / SQLite 测试方言间行为割裂；同快照内分表有界查询并在 Python 侧归并既免 1267 冲突又保持索引命中与方言一致。
- **在 `customer-edge` 节点配置模型 API Key 以直接执行 Stage-2（已否决）**：直接破坏 [ADR-0386](0386-gateway-dual-role-configuration-profiles.md)“模型 API Key 永不离开中心控制面”的安全不变量；边缘侧显式返回 `skipped_customer_edge` 确定性四段报告，中心控制面执行完整 Stage-1 + Stage-2 + Stage-3 闭环。

## 后果与验收

- **收益**：彻底落实第一期《AI 运维周期可用报告》三阶段流水线、五维原子取证能力、六大标准归因分布与四段式结构化/Markdown 输出；全部五项取证工具实库 MySQL 8.0 零排序规则/缺列异常；模型故障永不抹掉确定性 KPI。
- **验收**：覆盖单元算术与空白/未来窗边界测试、内存库五维取证（含 `ch_device_type` 真实列名与 `batch_attributes` 故障/离线横向聚合）、Stage-2 多轮并发工具调用/幻觉集群拦截/预算超时与缺密钥降级测试、Stage-3 四段报告结构与数字守恒断言，以及中心控制面实库真实模型取证闭环与边缘节点降级实测。
