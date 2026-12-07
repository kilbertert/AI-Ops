---
status: active
---

# 411. 周期报告未恢复故障按物理故障去重、导出有界串行缓存，并向管家运行日志只读投影周期作业

日期：2026-12-07。状态：已采纳。

## 上下文

[ADR-0395](0395-periodic-site-availability-report-phase1a.md) 与 [ADR-0408](0408-periodic-report-display-summary-card-and-pdf-export.md) 上线周期可用报告及 PDF 导出后，在高噪声多站客户环境中同时暴露两项根因缺陷：

1. **导出 OOM 导致移动端长时间加载失败**：Stage-1 基线引擎对 `continuously_offline_devices` 按 `device_id` 去重、对窗内 `fault_clusters` 做事件簇折叠，唯独对 `unrecovered_hardware_faults` 直接逐条追加原始未闭合故障行。当个别老旧交流桩长期重复上报未恢复告警（单桩数千条 `recover_time IS NULL` 记录）时，单份 `result_json` 膨胀至十余 MB，ReportLab 在客户边缘受管容器 `384 MiB` 内存上限内构造数万个段落对象，反复触发内核 OOM-Kill（`SIGKILL` / exit 137），导致连接中断与客户端持续等待。
2. **管家运行日志缺失周期报告记录**：[ADR-0242](0242-operator-run-metadata-readback.md) 与 [ADR-0390](0390-platform-and-remote-edge-operator-run-log-readback.md) 提供的运行日志查询仅扫描 `agent_runs`（`operation = 'operator_agent'`），而周期报告按 [ADR-0340](0340-async-jobs-schema-v4-and-docs-archival.md) 写入 `async_jobs`（`kind = 'periodic_availability'`，主键前缀 `par_`），导致平台与租户管理台完全看不到周期报告执行记录与重启中断原因。

## 决定

- **Stage-1 未恢复故障按物理故障态去重并保留重复计数**：在 `periodic_availability.py` 新增 `merge_open_fault`，按 `(device_id, child_device_id, error_code_or_reason)` 折叠未闭合硬件故障行，保留首次发生时间 `fault_time`、最近发生时间 `latest_fault_time` 与累加字段 `open_record_count`。11 语种报告正文与导出表格在 `open_record_count > 1` 时通过 `open_fault_suffix` 追加本地化重复条数提示，兼顾真实未恢复物理项口径与原始告警频次溯源。
- **导出侧兼容历史大报告、串行渲染与有界字节缓存**：`periodic_report_export._sections()` 在读取历史已持久化报告时同样调用 `_dedupe_open_faults()` 折叠未聚合数据，无需数据库迁移或历史重算即可立即消除历史报告导出 OOM；`render_periodic_availability_report()` 以进程内互斥锁串行化重排渲染，并维护按内容 SHA-256 摘要、格式、语言、时区与窗口元数据定键的有界 LRU 缓存（最多 4 项、总字节上限 `8 MiB`，不持有原始大字典）。
- **客户边缘受管容器内存限额由 `384m` 提升至 `512m`**：考虑到系统 CJK 字体加载后的常驻 RSS 开销及常规并发余量，在 `container_registry.py` 受管 systemd 单元模板中将客户边缘容器 `--memory` 上调至 `512m`，作为去重与串行渲染之后的正交安全余量。
- **零 DDL 迁移、只读投影 `async_jobs` 至管家运行日志**：保持 `gateway_schema.py` `VERSION = 4` 不变。`execution/operator_run_logs.py` 在同一物理只读事务（`?mode=ro`）内通过 `UNION ALL` 按 `(created_at DESC, run_id DESC)` 合并分页 `agent_runs` 与 `async_jobs`（`kind = 'periodic_availability'`），仅投影白名单元数据列，严禁 `SELECT result_json` 或 `error_message` 原始文本。本人视角强制匹配 `(tenant_id, scope_fingerprint)`；平台排障视角仅在目标 `app_id` 已在 `operator_apps` 或 `chat_route_bindings` 登记且归属该租户时纳入周期作业。同步扩展 Gateway 路由、`app_bundle`、`dify-console-bridge` 与 `aiops-console` 支持 `par_[0-9a-f]{32}` 详情查询，并在管理台展示 `periodic_report` 来源与周期报告终态原因标签。

## 被否掉的替代形态

- **仅调高容器内存上限或仅对 PDF 表格硬截断**：仅加内存无法抵御长期重复告警持续增长（最终仍会突破新上限），也会把数千条重复日志污染给一线运维卡片；仅在导出端截断则会让摘要卡数字与明细表口径分裂。
- **把周期报告双写进 `agent_runs` 或新增宽表**：会引入跨表双写一致性和状态机漂移风险，且增加不必要的 Schema 迁移成本；只读元数据投影复用既有单一事实源（`async_jobs`），零迁移且内存开销恒定为 O(1)。
- **将渲染后的 PDF 持久化回 SQLite**：会使轻量边缘 SQLite 随导出语言、时区与格式组合迅速膨胀；有界内存缓存与去重后的秒级渲染已能满足重复点击响应要求。

## 后果与验收

- 既有历史未折叠大报告（如单站数千条未恢复故障记录）在新版网关上线后，摘要卡与 PDF/DOCX/XLSX 导出均自动按物理故障折叠并在秒级完成，峰值内存回落至百 MiB 内。
- 管家运行日志列表与详情同步呈现周期报告记录与重启中断/失败原因码；需注意远端控制面与边缘管理台升级存在边界——客户网关与控制面升级后列表即可展示周期报告，点击 `par_` 详情穿透需同步升级 `aiops-dify-edge`（含 `dify-console-bridge` 与 `aiops-console`）。
- 自动化测试覆盖 Stage-1 去重与 11 语种重复条数渲染、历史 7,281 条未折叠报告三格式导出、并发单飞与有界缓存淘汰、只读事务零写库与禁读 `result_json` 断言、租户与 `scope_fingerprint` 隔离、桥层与管理台 `par_` 校验及受管容器 `512m` 单元渲染。
