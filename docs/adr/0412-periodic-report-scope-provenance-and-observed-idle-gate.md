---
status: active
---

# 412. 周期报告端到端保真查询范围来源，并按真实观测时长门控闲置派单与披露未完结周期

日期：2026-12-07。状态：已采纳。

## 上下文

[ADR-0404](0404-periodic-report-fault-dictionary-and-actionable-ops-layout.md)、[ADR-0408](0408-periodic-report-display-summary-card-and-pdf-export.md) 与 [ADR-0409](0409-periodic-report-11-language-i18n-and-bundled-pdf-fonts.md) 落地后，实际单站周报与周一未完结周期复测暴露出两项由“语义来源在边界处丢失”引发的深层缺陷：

1. **查询范围语义在装配与导出边界丢失**：请求侧传入的 `site_ids` 仅保存于 `async_jobs.site_ids_json` 并在 HTTP 摘要卡视图消费，未传递至 `assemble_periodic_report()` 与 `render_periodic_availability_report()`。导致简体中文 Markdown/PDF/DOCX 副标题始终硬编码「运营范围：全部授权场站」，其余 10 语种则反向硬编码「已选 N 站」，在用户单选某场站时造成报告顶栏与摘要卡口径矛盾，极易误导运营认为系统漏拉了其他场站。
2. **闲置派单混淆“名义周期标签”与“真实观测时长”**：`_dispatch_site()` 仅依据 `period_type in ("weekly", "monthly")` 判定「设备 100% 在线且 0 订单」的 P2 闲置占位派单，忽略 `effective_end - window_start` 的真实观测时长。当用户在周一或月初查询未完结的「本周/本月」（实际仅过去十余小时）或自定义短窗并标记为 `weekly` 时，系统仍误发「排查燃油车占位、地锁未开或施工围挡」P2 派单，且第一章综述未明确说明当前窗口尚未结束，放大了用户对“零订单漏数”的误解。

## 决定

- **端到端保真 `scope_mode` 并统一单点范围文案**：
  - `compute_report()` 将原始请求 `requested_site_ids` 传入 `assemble_periodic_report()`，仅在 `overview.meta` 写入枚举 `"scope_mode": "selected" | "all"`（零 DDL 迁移、不落库原始未授权 `site_ids`，避免越权 ID 回显与大列表载荷膨胀）。
  - 统一 `periodic_availability_report._scope_label()` 作为 11 语种唯一范围文案真源，同时服务摘要卡、Markdown、PDF、DOCX 与 XLSX「统计范围」行：单选且存在授权站名时显示站名（如「选定场站：站名」），全量查询显示「全部授权场站」，空交集 `SCOPE_EMPTY` 仅显示计数而不回显未授权 ID。
  - `GatewayRuntime.get_periodic_availability_report()` 解码 `async_jobs.site_ids_json` 为 `site_ids`，并由 `/file`、`/export` 与异步下载中心导出全链路透传至 `render_periodic_availability_report(..., site_ids=...)`（同时纳入导出 LRU 缓存键），使历史已落盘单站/多站报告在不改库前提下导出即自动修正顶栏。
- **按真实观测时长门控 P2 闲置派单，并在 11 语种综述显式披露未完结周期**：
  - 确立 `MIN_IDLE_OBSERVATION_SECONDS = 86_400`（24 小时，覆盖一个完整日夜充放电周期）。仅当 `observed_seconds = max(0, (effective_end - window_start)) >= 86_400` 时，周报/月报的 100% 在线零订单站点才触发 P2 闲置占位派单；P0 硬件故障/持续失联、P1 假在线与 P2 亚健康预警不受此门槛影响。
  - 当 `effective_end < window_end`（未完结周期）时，在全部 11 语种第一章综述首段追加本地化 `partial_window_note`（明确展示截止时刻与已观测时长，并提示复盘完整周期可改选已结束周期或近 7/30 天）。

## 被否掉的替代形态

- **在 `overview.meta` 中直接持久化完整 `requested_site_ids` 列表**：既可能把越权请求的 `site_id` 持久化进报告载荷，又会在多站筛选（最多 1,000 站）时重复放大 `result_json`。
- **导出时篡改历史冻结报告的 `dispatch_priorities`**：会导致 `GET /availability-reports/{id}` JSON 与 `/file` PDF 对同一份冻结报告出现派单级别不一致；历史报告保持已冻结派单结论不变，仅通过已落库的 `site_ids_json` 补正导出范围展示。
- **彻底取消周/月报闲置 P2 派单或对所有 P2 均加 24 小时门槛**：前者会丢失真实连续多日无人使用/占位场站的运营价值，后者会延迟真实高频抽风（亚健康预警）的及时暴露。

## 后果与验收

- 单选、多选与全量授权报告在摘要卡、Markdown、PDF、DOCX、XLSX 全部 11 语种中范围口径完全一致，历史单站报告重新导出即自动纠偏。
- 未完结短窗口（如周一 17.7 小时周报）不再误报“燃油车占位/地锁未开”P2 派单，并在第一章首段清晰提示实际截止时间与观测时长；超过 24 小时的未完结周期或完整周/月报继续正常识别闲置场站。
- 自动化测试覆盖单站/多站/全量/越权空交集范围渲染、历史报告透传 `site_ids` 导出与缓存隔离、17.7h / 24h / 36h 边界与亚健康保留、11 语种零中文泄漏及泰/高棉语 PDF 渲染。
