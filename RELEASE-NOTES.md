# 发布说明

面向用户的发布说明，由人撰写。格式沿用 [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)，
版本号遵循 [Semantic Versioning](https://semver.org/spec/v2.0.0.html)。

> **这个文件不是 `CHANGELOG.md`，两者不要合并。** 实测 2026-10-23：用
> `dev-changelog` 从 Conventional Commits 生成的结果是纯 commit 标题，而本文件的条目
> 讲的是「用户会感知到什么、为什么、有什么代价」，两者**零交集**——它们记录的是不同的
> 事实。`CHANGELOG.md` 是生成物（gitignored，发布时由 `cd.yml` 产出）；本文件是人写的。
>
> **从 `0.2.0` 起，每一版都由人写面向用户的说明。** `0.1.0` 一节此前是 509 条
> commit 标题与中文条目的混合转载，已冻结为指向 git 历史的指针——见该节。
>
> **规则：每次修改 `VERSION` 的 PR 必须在同 PR 追加对应版本一节。** 缺写的版本
> 不事后补写（事后凭 commit 标题重构「用户感知」是编造），历史缺口原样保留。
> 当前缺口：`1.29.0`–`1.40.0`（截至 2026-11-23）。

## [1.58.5] - 2026-12-17

### Changed
- **全站前端升级至 Google Material Design 3（`m3.material.io`）设计体系（#2002）**：统一重构独立管理台（`/aiops/studio`、`/aiops/environments`、5 步自助开通向导、版本发版与管家运行追踪）、统一身份认证登录页（`/signin`）、Dify 1.17.1 受控子编辑器外观补丁与独立知识库挂接工具页（`GET /v1/knowledge`）；彻底移除旧版伪毛玻璃极光渐变与 SVG 位移折射滤镜，建立 6 级 M3 HCT 浅/深双主题色调表面层级、顶栏持久化深浅色切换、Portal + 焦点陷阱对话框及 WCAG AA 对比度与键盘导航支持；修复发版页未纳管主机漏传 `onOpenWizard` 入口与跨环境向导草稿防串味隔离。

### Fixed
- **周期报告预览与导出韧性修复（#1994、#1996、#1999）**：派生预览缓存不可用时自动降级直出已授权冻结报告；补齐大范围周期报告遗漏的场站元数据；零运营桩场景下 PDF/DOCX 计数不再误显示健康绿标。
- **原生配额失败与 SSE 事件落盘一致性修复（#1995）**：原生对话触发租户配额失败时确保失败状态与对应 SSE 事件原子提交一致。
- **文档与现役边界同步（#1997、#1998、#2000、#2001）**：订正 Dify 聊天执行退役后的试用与现役原生客服链说明，按同版本接口清单验收公开 OpenAPI 规范并移除已退役节点出口测试引用。

## [1.58.4] - 2026-12-11

### Added
- **周期可用报告交互式快速预览（`?view=preview`）与受鉴权离线单文件 HTML 导出（ADR-0414，#1987）**：复用既有 `GET /v1/site-ops/availability-reports/{report_id}` 路由，新增零 LLM、100% 确定性五屏交互式预览数据契约与 11 语种 UI 壳子包，并支持 `GET .../file?format=html` 受鉴权离线单文件 HTML 归档导出（零外链、带 CSP 响应头与安全转义），确保预览计数与 PDF/DOCX/XLSX 归档严格守恒。
- **周期报告透传站点行政区划码并离线解析省级短名（ZT-13272，#1991）**：`ch_site` 透传 `province_code`/`city_code`/`area_code`（缺列逐列兼容、权限错上抛），预览页依据 GB/T 2260 前两位离线解析省级短名，历史报告保持地址正则回退且非中文语种零中文泄漏。
- **周期报告预览分段分页、筛选与 24 小时静默派生缓存（ZT-13273，#1992）**：复用 `GET /v1/site-ops/availability-reports/{report_id}` 增加 `section`/`group`/`region`/`q`/`page`/`page_size` 可选参数（不传参数保持既有 `?view=full` / `?view=preview` 向后兼容），后端以伴生 SQLite 缓存与有界 LRU 按 `(report_id, scope_fingerprint, language)` 严格隔离存储派生预览，静默满 24 小时惰性清理且不删 `async_jobs` 原始冻结报告；缓存命中时实时刷新导出格式 `report_file` 元信息，`subhealthy_devices` 补齐站点区划筛选，不支持区划筛选的分段显式返回 HTTP 422；离线 HTML 抽屉同步改为分批渲染。

### Fixed
- **空资产/无观测站点场景健康结论校准（#1988、#1989、#1990）**：无站点观测、缺失资产或空资产范围时不再把概览故障/离线指标或派单结论误标为健康，单站报告明确区分缺失资产与健康证据。
- **管理台步骤追踪与检查栏细节修正（#1984、#1986）**：未采集耗时不再误归因给模型，优化搜索清除按钮、Escape 快捷键、告警边框与检查列换行。

## [1.58.3] - 2026-12-08

### Added
- **管家运行日志单条详情支持受控展开每步真实执行明细与步内关键词搜索（ADR-0413，#1983）**：
  - **详情按需投影有界脱敏 `step_details`**：列表接口保持 31 字段零扩展；单条详情直接从既有 `agent_runs.snapshot_json`（原生 `calls` 优先、Java/历史 `evidence` 回退，零 SQLite DDL、零新增 HTTP 路由）投影声明内工具的调用入参、拒绝码与结构化返回明细；施加单步 `<= 16 KiB` / 总计 `<= 128 KiB` 四级字节压缩上限、camelCase/snake_case 敏感键全量剥离，并保真订单号/站点号/设备号等 19 位雪花业务标识（严禁透出模型答复原文、渲染结果、未声明工具、凭据与手机号等 PII）；旧边缘节点未返回 `step_details` 时前端优雅提示升级。
  - **可搜索、可展开的步骤排障面板**：支持单步展开/收起、「全部展开/全部收起」、以及步内关键词搜索（跨步骤名、摘要、入参、核验项与结构化数据自动过滤、自动展开并 `<mark>` 高亮，同时尊重手动收起与防包装键误命中）；展开面板提供「结构化视图 / 原始 JSON」切换、一键复制 JSON、完整未截断的核验结论与口径限制，以及带 `不一致` 高亮行的核验项明细表，并保留未写入 trace 的工具参数拒单记录。

### Fixed
- **补齐全部 13 项管家工具的运行摘要清洗与历史残缺 JSON 兜底（#1983）**：后端 `cpms_evidence.extract_tool_summary_fields` 统一将 `cpms_order_settlement`（结算状态、结算模式、结算单）、`cpms_device_offline`（按真实 `devices`/`new_events`/`unknown_duration_devices` 字段输出且窗口严格 `<= 32` 字）及 `cpms_order_communications` 转为人类可读标量；前端同步兼容清洗历史已落库的残缺 `cpms_order_settlement` JSON 摘要片段，不再露出半截花括号。

## [1.58.2] - 2026-12-08

### Changed
- **重构独立管理台「管家运行日志与步骤追踪」信息架构与可读性（#1981）**：详情页以结论与业务摘要优先，时间默认按浏览器本地时区展示（悬停及折叠技术区保留完整 RFC 3339 UTC），去重重复 3 次的「归属租户」徽章；新增「耗时构成」阶段分布条（对历史缺失单步耗时记录按累计里程碑诚实展示，不伪造单步估算值）、成对进行中/完成步骤合并、语义化工具摘要标签（订单状态中文翻译、物理单位补齐、不臆造货币符号）与面向周期报告的专属精简视图；64 位版本哈希、节点路由与精确 UTC 等技术字段默认收敛至底部折叠抽屉，仅在存在失败、复核观察、节点漂移或版本未核对一致时自动置顶告警。

### Fixed
- **修复远端原生中继运行日志缺失事件时间与单步耗时及费率模板截断 JSON 问题（#1980）**：`native_turn_relay.EdgeTurn` 为开始、工具完成及成功/失败/取消终态统一补写 RFC 3339 UTC `at` 时间戳并透传实测 `duration_ms`（对非法/非有限值安全兜底、轨迹写异常不阻断终局交付、已撤销运行不被追加失败轨迹），彻底消除日志时间线中的 `undefined` 与 `耗时 未采集`；统一三处工具摘要入口至 `cpms_evidence.extract_tool_summary_fields`，将 `cpms_order_tariff.feeTemplate` 清洗为可读模板名并跳过空值以保留默认回退，同时前端兼容解析历史已落库的残缺 JSON 片段。

## [1.58.1] - 2026-12-08

### Fixed
- **周期可用报告端到端保真查询范围，并按真实观测时长门控闲置 P2 派单与披露未完结周期（ADR-0412，#1978）**：
  - **统一全 11 语种查询范围口径并兼容历史单站报告导出**：在 `overview.meta` 仅落库短枚举 `scope_mode`（`selected` / `all`，不持久化原始请求 ID、零 DDL 迁移、不回显越权 ID），将摘要卡、Markdown、PDF、DOCX 与 XLSX「统计范围」行统一收口至 `_scope_label()` 单一真源（单选场站明确展示站名并保留站名内雪花 ID，空数据/空交集展示中性“选定场站”）；Gateway 读取作业时 fail-closed 解码 `async_jobs.site_ids_json` 并透传至直链与下载中心导出及缓存键，使历史已落盘单站报告导出即自动纠偏；
  - **按真实观测时长（`>= 24h`）门控闲置 P2 派单并显式披露未完结窗口**：周/月报零订单“闲置占位”P2 派单改按 `effective_end - window_start >= 86400s` 判定，避免周一/月初短时未完结周期误发占位排查工单（不压制 P0 故障/失联、P1 假在线与 P2 亚健康预警），并在全部 11 语种第一章综述首段显式披露截止时刻与已观测时长。

## [1.58.0] - 2026-12-07

### Changed
- **完成原生问答运行时统一并彻底退役 Java/Snail 节点与 Dify Chatflow 运行时执行路径（ADR-0410，#1940、#1973、#1976）**：
  - **彻底清退 Java/Snail 执行节点运行时与编排（#1973）**：移除 `services/execution-node`、`deploy/node-runtime` 与执行节点派发/渲染/编排代码及 CLI/运维单元；V2.1 上线向导、候选验收与 Day-2 升级全部统一为原生运行时（`native-inproc` / `native-edge-relay`）加客户机受管 OCI 容器交付，零数据库 Schema 迁移（保持 `VERSION = 4`），历史只读记录保持可查；
  - **清退遗留 Dify Chatflow 问答运行时并保留 Dify 管理编排与知识面（#1976）**：删除 `consumer_chat_service`、`consumer_trial`、`dify_chatflow`、`dify_chat_workflow`、`dify_workflow_trial` 及 `POST /v1/internal/charging-status/dify-read` 遗留回调端点；将发布消费端正式验收与客户边缘机回调统一迁移至 `NativeAgentTrial` 及带 HMAC 签名校验的 `release_consumer_broker` 跨主机三步闭环，并补齐进程异常中断时的原子 `agent_runs` 绑定与启动恢复收尾；完整保留 Dify 作为管理编排层、DSL 控制台与知识检索面的全部受控路由与端口契约。

## [1.57.2] - 2026-12-07

### Fixed
- **周期可用报告未恢复故障去重、历史大报告 PDF 防 OOM 与管家运行日志投影（ADR-0411，#1974）**：
  - **消除重复未闭合故障导致的导出 OOM**：Stage-1 基线引擎按 `(device_id, child_device_id, error_code_or_reason)` 折叠未恢复硬件故障，保留首次/最近发生时间与重复条数 `open_record_count`（11 语种正文及导出表格附带本地化重复条数提示）；导出端兼容既有历史未折叠大报告并自动对齐派单计数，叠加进程内渲染串行锁与有界字节 LRU 缓存（最多 4 项、上限 8 MiB），并将客户边缘受管容器内存上限由 `384m` 提升至 `512m`；
  - **管家运行日志可见周期报告与中断原因**：在零 Schema DDL 迁移前提下，从 `async_jobs`（`kind = 'periodic_availability'`）以物理只读事务白名单投影周期报告元数据至管家运行日志（严禁读取 `result_json`），同步扩展 Gateway、`app_bundle`、`dify-console-bridge` 与 `aiops-console` 支持 `par_` 详情查询与失败/中断原因展示。

### Changed
- **聊天派发锁定原生引擎（ADR-0410，#1972）**：双端聊天派发、发布与恢复仅允许原生引擎（`engine="native"`），退役 `POST /v1/orders/{order_no}/charging-status/delegated`，保留历史绑定只读与 Dify 管理/编排/知识面。

## [1.57.1] - 2026-12-04

### Added
- **周期可用报告支持按请求 `Timezone` 动态展示时区并建单锁定（ADR-0409，#1968）**：
  - **兼容请求头与可选请求体**：`POST /v1/site-ops/availability-reports` 解析标准 IANA 请求头 `Timezone`（如 `Asia/Shanghai`、`Asia/Bangkok`、`Europe/Berlin`、`America/Sao_Paulo`、`UTC`），同时支持可选 JSON body 字段 `timezone`（`body.timezone` 优先于请求头）；请求头缺失、空白或非法时安全回退 `Asia/Shanghai` 不中断业务，显式传入非法 body 字段返回 `422 INVALID_REQUEST`；
  - **计算/展示分离与全输出形态一致**：底层 Stage-1 SQL 取数与不可用枪秒核算继续严格使用 UTC；建单时将锁定展示时区写入报告载荷 `sections.overview.meta.timezone`（零数据库 DDL 迁移、零 Nginx 变更），统计周期、`summary_card`、Markdown 正文、未恢复故障/持续失联时间及 PDF/DOCX/XLSX 导出均按建单锁定时区渲染，历史旧报告自动兼容默认回退 `Asia/Shanghai`。

## [1.57.0] - 2026-12-04

### Added
- **周期可用报告全平台 11 语种国际化与内置多脚本 Noto TTF / HarfBuzz 塑形 PDF 导出（ADR-0409，#1966）**：
  - **覆盖全平台 11 种官方语言**：严格对齐 `SUPPORTED_LANGUAGES`（`zh`、`zh-Hant`、`en`、`de`、`fr`、`es`、`pt`、`vi`、`mn`、`th`、`km`），在保持简体中文 `v1.56.2` 四章运营总监级叙事零回归的基础上，新增完整 11 语种报告文案包与全部 36 条内置设备故障/停机字典及 6 类归因译文；非中文输出零中文正文泄漏，原样保真上游场站名、设备编码、19 位雪花 ID 与停机原文，同时保持 API JSON 契约字段与机器枚举不变；
  - **建单语言全链路锁定**：建单接口解析 `Accept-Language` 并固化到作业与报告元数据中，后续轮询 `summary_card`、直链下载 `/file`、异步及手动下载中心导出均沿用建单语言，同步将控制面 Stage-2 归因提示词升级为按目标语言名输出；
  - **内置开源多脚本 TTF 字体与 OpenType 塑形**：在服务包内随 `src/` 内置 6 个 SIL OFL Noto 字体（`NotoSans`、`NotoSansThai`、`NotoSansKhmer` 常规/粗体，共 1.32 MB），引入 `uharfbuzz` 启用泰语与高棉语 OpenType 塑形、内联混排字体路由与合法音节微空格软断词（彻底消除窄列 `\uffff` 破字与跨语种混排中文站名豆腐块，长文件名保留完整日期区间）；在客户机 Gateway OCI 镜像底层安装 `fonts-wqy-zenhei` 为简/繁中文提供可嵌入 TTF 字形并彻底规避 `MSung-Light` 在 PDFium 下的繁中乱码。

## [1.56.2] - 2026-12-04

### Changed
- **周期可用报告四章运营叙事重构与 PDF/Word/Excel 出版级排版升级（#1963）**：
  - **高管级自然段叙事与零黑话表达**：在不修改底层 Stage-1 统计口径、故障字典、取证工具 schema 与对外 API / `summary_card` JSON 契约的前提下，将报告全四章升级为面向场站老板与一线运维的丰润自然段叙事（两段式运营全景综述、经营指标白话解读与“假在线”陷阱警示、派单引导语、带加粗核心结论的逐站现场诊断卡、完整六大标准归因守恒表与归因点评、亚健康风险原理场景洞察及两段式资产与台账治理建议），彻底清除业务正文中的 `skipped_customer_edge`、`标准故障字典映射：`、`按当前证据归集`、`主型号` 等后台拼接词，并将异常订单状态分布严格对齐至 `ORDER_STATUS` 权威定义，同步升级控制面 Stage-2 AI 归因系统提示词；
  - **单列单责 5 列派单表与视觉升级**：紧急派单清单收口为无 19 位雪花 ID 干扰的 5 列单责表，自动将同类“设备 100% 在线但本期零订单”的 P2 闲置场站合并为 1 条归纳行；PDF 与 Word 同步升级为深海蓝高管横幅、4 卡状态色 KPI 看板、P0/P1/P2 彩色徽章、逐站诊断卡、后置弱化 ID 明细与页码页脚，Excel 保持 4 个冻结工作表与独立 19 位文本 ID 列，并补齐非有限浮点与嵌套空值字段的三格式容错。

## [1.56.1] - 2026-12-04

### Fixed
- **修正周期可用报告摘要卡与导出文件名的北京时间日期区间与截止时刻展示（#1961）**：将 SQLite 落库 UTC 时间窗统一按 `Asia/Shanghai` 换算为闭区间自然日（如 `2026-12-01 至 2026-12-31`、`2026-11-30 至 2026-12-06`，修复原直接截断 UTC 字符串导致的 `-1 天` 偏移），并将未完结周期的 `cutoff_note` 与文件标题截止时刻格式化为易读的 `统计截至 YYYY-MM-DD HH:MM`（不再暴露原始 UTC 微秒串），同时留存 `41` 宿主机 `reportlab` 依赖同步回执并补充 `direct_only` 前端交接说明。

## [1.56.0] - 2026-12-04

### Added
- **充电桩场地运维周期可用报告展示型摘要卡重构与 `.pdf` 导出支持（ADR-0408，#1959）**：
  - **聊天卡片直出展示结构**：重构 `GET /v1/site-ops/availability-reports/{report_id}` 的 `summary_card`，直接交付 `date_range`、`site_name`（全部授权场站 / 单站名 / 已选场站数）、单段大白话 `summary`、4 项拆分指标 `metrics`（枪口时间可用率与无故障订单率保留 2 位小数、空分母保持“—”，独立展示未恢复硬件故障数与持续离线桩数）、配套红/黄/绿/中性状态灯 `metric_statuses`、按 P0→P1→P2 浓缩的至多 3 条 `priority_actions`，以及受鉴权附件入口 `report_file`（`title`/`format`/`url`），同时补齐非有限浮点与历史显式空值字段的 fail-closed 防护；
  - **新增 `.pdf` 导出支持（保留 `.docx` 默认与 `.xlsx`）**：引入纯 Python `reportlab`（使用内置中文 CID 字体与横向跨页重复表头，零系统字体与 Office 依赖，完整锁定 `uv.lock` 与 `m2-live-03` 哈希依赖），同步扩展创建接口 `export_format`、导出接口 `format`、二进制直下端点 `?format=pdf`、快捷指令澄清与公开 `OpenAPI`；卡片与下载接口延续 ADR-0403 边界，仅暴露受鉴权网关相对路径，绝不泄露公网存储直链。

## [1.55.1] - 2026-12-03

### Fixed
- **跨主机管家原生回合资产投影与远程工具出口保真（#1957，Refs #1940）**：
  - **可见设备与站点标识不再误判为订单号**：客户边缘在投射管家跨主机原生回合前，按当前冻结权限核对可见设备 ID/编码、站点 ID 与历史离线选择器，避免将 19 位 Snowflake 设备或站点编号送往 CPMS 订单详情接口触发上游 HTTP 500（`CPMS_UNAVAILABLE`），同时在脱敏后精确保真紧邻标点的合法订单与资产编号；CPMS-only 无 MySQL 凭据部署自动回退至订单授权分支。
  - **远程工具出口与历史失权收口**：跨主机回访工具结果保真设备/站点/流水/模板等驼峰标识字段、`offline_references` 与摘要字段；历史重叠订单或站点失权时 fail-closed 返回 `403 OPERATOR_SCOPE_CHANGED`，空站点范围零 DB/CPMS 查询并整段遮蔽含长数字资产候选；通用脱敏仅在电话类标签放行已保真手机号，继续遮蔽卡号/VIN/车牌标签。

## [1.55.0] - 2026-12-03

### Added
- **远端已发布内容冻结与受限单租户原生前向切换（#1955，Refs #1940）**：
  - **只冻结正式内容，零工作区草稿泄漏**：既有受管发布接口支持 `from_published: true`（直连控制面已鉴权管理 API，不新增 HTTP 路径，不经自助桥透传）；远端客服仅按活动路由 `workflow_id` 导出正式工作流并保留校验既有 Dify 密钥引用，远端管家直接复验并冻结活动版本 `node_manifest`，生成双格式 `AgentSpec` 与 64 位 `spec_fingerprint` 而不切换原引擎。
  - **单租户受管原生前向提升（`app-promote-native`）**：边缘独立通告提升能力位；控制面与客户边缘双向核对本机试点配置、RSA 私钥、独立回调凭据、批准规范指纹、模型白名单及客服回退密钥可恢复性后，单事务切换至 `engine="native"` 并记录 `promoted` 审计；未配置或校验不通过时返回 `NATIVE_RELAY_NOT_IN_PILOT` 且原路由不变。切换应在低峰无在途窗口执行，保留既有 `app-rollback-engine` 单步回退能力。

## [1.54.0] - 2026-12-03

### Added
- **受管版本可以同时服务新旧引擎。** 开通和发布按实际目标制品、应用选库、模型与工具授权冻结原生规范。旧目标不能验证时会先提示升级，不以改写权限或重新冷装解围。升级制品本身不切流，也不启用已停用租户。
- **受限客户环境可以委派原生问答回合。** 控制面按租户排队并运行模型；客户边缘保留个人登录凭据、只读工具、定位与最终答案。试点使用独立身份及逐回合租约。两个方向的 HTTPS 入口需要单独部署；默认关闭，不改变 Dify 管理和知识检索。
- 试点暂不接收附件。边缘已接受的 QA 如遇中心满载，以可重试的失败终态反馈，不会把已发出的 HTTP 202 改成 429。失败、撤权或取消后，不再重放未确认的草稿；客户端已经看到的文字不能追回。

### Changed
- **发布与回退依据实际执行引擎。** 已迁移本地管家不因 Java 心跳离线而无法改稿。选择双格式版本时保留原生引擎；明确回退仍需验证兼容的目标。远端已激活应用可以明确恢复兼容的旧版本和旧引擎，并读回实际结果。普通发布不扩大应用权限，也不能复活已撤回的相同内容。
- **环境管理按租户展示进度。** 开通页按当前租户区分准备、验证、就绪状态；总览的远端版本带探活时间，不把过期回执当作实时状态。

## [1.53.0] - 2026-12-03

### Added
- **原生推理租户级并发配额、公平轮转排队与无状态池接缝（ADR-0405，#1937）**：
  - **独立原生推理仓壁与租户级公平轮转调度**：新增零第三方依赖的 `execution/tenant_scheduler.py`（`TenantQuotaPolicy`、`NativeInferenceDispatcher` 协议、`InProcessTenantFairScheduler`），将 `engine="native"` 问答与试运行推理循环从通用任务池隔离至独立仓壁，按 `tenant_id` 执行每租户并发上限与轮转公平出队（DRR/SFQ），避免单个高负载租户耗尽网关线程导致其余租户级联饥饿；
  - **有界背压与 CoDel 排队驻留超时保护**：默认配置 `native_max_workers=8`、`native_tenant_max_concurrent=4`、`native_tenant_max_queued=8`、`native_max_queue_total=32`、`native_queue_timeout_seconds=30.0`（均支持 `AIOPS_GATEWAY_NATIVE_*` 进程环境变量调优，热重载仅允许静态生效，不污染系统配置持久化）；队列满载时快速拒绝并返回符合 RFC 9110 的 `HTTP 429` + `Retry-After`（区分 `TENANT_CONCURRENCY_LIMITED` 与 `NATIVE_QUEUE_FULL`），排队超时的任务在启动前确定性转失败并支持试运行排队期取消；
  - **无状态推理池演进接缝**：`GatewayRuntime` 仅依赖 `NativeInferenceDispatcher` 协议，后续将原生推理循环从 41 网关剥离至独立无状态工作池时无需重写入口路由与作业编排契约（Schema v4 与 Dify 对外暴露契约零改动）。

### Fixed
- **环境开通目标制品协议对齐、旧安装器嵌套错误透传与一键开通体验重构（ADR-0406，#1938）**：
  - **目标制品只读协议提取与 `cpms-node` 幂等收敛**：按目标客户机实际绑定的应用制品（而非控制面最新版本）只读提取管家工具清单与提示词契约并全链路透传，修复跨版本环境工具协议漂移；仅对带托管印章的 Provider 做安全收敛，不放宽边缘安全校验；
  - **旧安装器嵌套异常捕获与同环境多租户保留**：在不修改磁盘固定安装包与 `SHA256SUMS` 的前提下透传旧安装器嵌套子进程异常并全量脱敏，重试与准备候选时保留同环境其余已启用租户配置；
  - **一键开通页面重构**：在 `aiops-console` 合并重复租户区块为单一「租户管理」列表，开通/重试前自动刷新计划与可用模板，提供可读中文阶段进度与错误说明，消除已投产 V2.1 环境的虚假草稿与未启用租户误导提示。

## [1.52.0] - 2026-12-03

### Added
- **充电桩场地运维周期可用报告内置故障字典、派单分级与双格式大白话升级（ADR-0404，#1935）**：
  - **内置可插拔 36 条双协议故障与停机字典及边缘确定性预归因**：新增纯标准库只读字典模块 `periodic_fault_dictionary.py`（覆盖 15 条云快充 YKC 1.6 十六进制故障码、12 条 OCPP 1.6 标准与常见厂商扩展码及 9 条订单停机原因码，支持未知码安全兜底），在客户边缘或 Stage-2 降级未执行时自动完成确定性预归因（排除 `0x800` 占位码与纯心跳断连，诚实保留 `insufficient_evidence`），并向 Stage-2 仅注入已观测码精简提示 `dictionary_hints`；
  - **P0 / P1 / P2 紧急派单分级与「派单前置、台账后置」双层输出结构**：后端基于硬件恢复状态、离线时长与高频风险确定性生成 `dispatch_priorities`（P0 立即带备件到场、P1 24 小时内现场排查、P2 远程观察与计划巡检）与 `ledger_governance`（设备名称回退设备编号、枪数口径不一致等脏数据治理提示），并将各故障表与离线表统一按业务严重度降序排列；
  - **Markdown 四章结构与 `.docx` / `.xlsx` 大白话同步升级（前端已交付契约零破坏）**：报告重组为「一、本期运营结论与核心指标卡片」「二、今日紧急现场派单清单」「三、充电体验与隐性故障风险复盘」「四、设备台账与基础数据治理建议」，在 `.docx` 新增红/绿/黄状态横幅、核心指标白话释义与 P0/P1 派单高亮表，在 `.xlsx` 升级为 5 张工作表（排首新增「紧急派单清单」，全表追加标准故障名称、备件携带标签、人类可读离线时长与风险模式标签），同时 100% 保持已交付前端的接口路径、入参与 `summary_card` / `export` 顶层契约零改动。

## [1.51.0] - 2026-12-03

### Added
- **充电桩场地运维周期可用报告快捷指令化、双格式导出与双端下载闭环（ADR-0403，#1933）**：
  - **快捷指令契约与双管理端编辑器扩展**：新增第 4 类互斥快捷指令行为 `requires_period`（`周期报告`），预置 11 语国际化草稿种子 `periodic_availability_report`（默认 `draft`，防前端上线前误触；旧客户端误发至 `/v1/assistant/questions` 时返回 `200 CLARIFY_PERIOD_REQUIRED` 引导弹窗，不触发模型推理），并在 `aiops-console` Studio 与 Dify Web「受管发布」抽屉双端同步支持「周期报告」模式创建、编辑、发布与停用；
  - **精简 4 指标摘要小卡片与 `.docx` / `.xlsx` 双格式确定性生成**：`POST /v1/site-ops/availability-reports` 新增可选 `export_format`（`docx` 默认 / `xlsx`），基于冻结的报告结果确定性投影 `summary_card`（运营枪时可用率、无真故障订单率、未恢复硬件故障数、持续离线桩数及未完结周期 `cutoff_note` 截断提示）、专业排版 `.docx` 文档与 4 工作表 `.xlsx` 运维台账（统一递归 PII 脱敏并完整保留设备编号、枪号、场站编号与订单号）；
  - **PC 下载中心异步联动与移动端 H5/App 直下双通道**：新增 `POST /v1/site-ops/availability-reports/{report_id}/export`（手动重试或切换格式并投递公司下载中心 `export_type=10086, direction=-1`，零 `storage_url` 泄露）与 `GET /v1/site-ops/availability-reports/{report_id}/file?format=docx|xlsx`（经实时会话与场站范围复核的受控二进制流下载，`Cache-Control: no-store`），同步更新 `public_openapi.py`、`user_ingress_manifest` 与 Nginx 入口白名单（Schema v4 零迁移）。

## [1.50.1] - 2026-12-02

### Fixed
- **按环境收口管家工具能力真源并补齐 Day-2 升级工具包全链同步（ADR-0402，#1930）**：
  - **控制面与远端环境能力真源对齐**：`app-state` 与 Studio 管理接口按目标环境自身的 `operator-manifest.json`（及远端节点最近心跳的 `node_capabilities`）计算每个工具的 `supported_by_environment` 与 `unavailable_reason`，不再将中心全局工具清单无条件投射给尚未升级工具包的存量客户环境；在 `aiops-console` 管家工作台中锁定未就绪工具的勾选框（仍保留点击「查看接口结构」查阅契约）、新增「全选可用」与升级横幅，并在仅编辑 SOP 或修改已就绪工具时绝不误拦截；
  - **Day-2 升级四端工具包原子同步**：在 `host_release_agent`、`release_worker` 与 `release_governance` 中补齐客户环境升级时的完整工具包同步链——切换客户 Gateway 版本时原子同步客户机 `operator-manifest.json`（并纳入自动/手动回滚保护），同时通过 SHA-256 校验与不可变发布目录同步中心托管的客户环境执行节点 `operator_tools.json` 与对应 `callback.conf` 并在重启失败时自动回滚，根治「客户 Gateway 已升级但工具清单/执行节点停留在首装旧版」导致的发布 `403 (CPMS tool missing from node template)` 问题。

## [1.50.0] - 2026-12-02

### Added
- **管家端商城结算 SOP 补全与只读工具接口契约、官方 SOP 基准透传（ADR-0401，#1928）**：
  - 在不改动 `operator_tools.json`（`aiops-operator-tools/1`）机器契约与节点指纹的前提下，新增伴生文档模块 `operator_tool_docs.py` 与双向防漂移单测，向管理台透传全量 13 个受控只读诊断工具的中文摘要、入参来源（`模型提取` / `系统注入`）、输出字段全路径中文释义（明确区分 `settlement.rateOfPayment` 费率比例与 `items[].rateOfPayment` 通道费金额等同名异义字段）、折叠只读 JSON 结构示例、前置依赖工具与推荐 SOP 要点；
  - 补齐服务端官方 `operator_sop.md` 的场站商城清分模块（清晰分流车主实付账单核算与场站商城清分核算，完整阐述规则 1–6、通道费溢出扣减、电损扣减与逐条「待验证」降级边界），并在 `/v1/dify/management/operator/studio` 增量返回只读 `default_sop`（绝不自动覆盖老租户已发布的定制提示词）；
  - 升级 `aiops-console` 管家工作台：每张工具卡片提供独立「查看接口结构」弹窗（不误触勾选框、内置防提示词膨胀提醒与幂等追加 SOP 要点），支持缺失前置依赖预警与一键补选、已选工具缺失 SOP 指引温和提醒，以及带二次确认门禁的「查看官方 SOP 基准」对照载入草稿。

## [1.49.3] - 2026-12-02

### Fixed
- **修复快捷指令编辑器「选择订单」模式的交互文案、可选校验与意图联动缺陷（#1926）**：在 `aiops-console` Studio 与 Dify Web「受管发布」抽屉双端同步将「选择订单」下的 `提示词（必填）` 更名为 `选单后默认提问（可选）` 并补充操作引导与示例占位符（明确客户端自动附带订单号）；对齐后端 `require_zh=False` 允许全空保存（且填写非中文默认提问但缺少简体中文时 Fail-Closed 拦截）；从其他模式切入「选择订单」且当前为默认「知识问答」意图时自动联动为「订单问题」，重复点击当前选单模式不覆盖用户手动修改的意图。

## [1.49.2] - 2026-12-02

### Fixed
- **修复跨主机只读工具信封解码遇缺键 JSON 未捕获 `KeyError` 的边界缺陷（#1924）**：`remote_tool_protocol.decode_scope_envelope` 收到合法 `base64url` 编码的 `{}` 或缺失字段 JSON 时，统一 fail-closed 转换为 `ValueError("invalid scope envelope")` 并补齐回归单测。
- **修复周期可用报告 Stage-2 归因 JSON 字符串内含反引号被误截断的问题（#1909）**，并完善客户数据批量评估工具的轮询超时停发、订单状态严格校验与回执留存（#1910、#1912、#1915）。

### Changed
- **完成全仓正交五域四波次历史技术债清创与跨层单向依赖永久锁固化（ADR-0400，#1917–#1923）**：拆解 7 处超千行核心/业务/前端/向导巨石模块，切断 `common/`、`data/` 与 `S1b → S1a` 跨层/跨流反向依赖并由 CI AST 门禁永久锁定；同步校准 `llmdoc` 交付文档并无损压实交付状态索引，对外 31 条 Dify 暴露面与 SQLite `VERSION = 4` Schema 零变更。

## [1.49.1] - 2026-11-30

### Fixed
- **修复周期可用报告 Stage-2 在 Responses API 推理模型末轮无工具时输出伪工具标记导致降级的问题（#1907）**：当取证达到步数/轮次上限且停用工具列表时，自动追加显式收敛指令要求直接输出唯一合法 JSON 对象，同时收紧 JSON 提取器（拒绝 `<｜｜DSML｜｜` 伪工具标记与未闭合数组，兼容合法围栏 JSON）。

## [1.49.0] - 2026-11-30

### Added
- **充电桩场地运维周期可用报告 Phase-1b 完整闭环（ADR-0396，#1905）**：在 Phase-1a（ADR-0395）异步接口与确定性枪秒核算基础上，完整落地三阶段流水线：
  - **Stage-1 基线补全**：新增有效运营设备数、分站主型号聚合、无阈值持续失联设备 `spec`/`protocol`、全自愈高频亚健康设备预警名单、固件/协议/型号/品牌 4 维稳定性切片、异常订单脱敏样本、空白归一化停机词匹配及未来窗尾 `as_of` 截断保护；分离跨窗离线时长与窗内新发离线事件（`OE-xxx`）统计口径。
  - **Stage-2 受控多轮 AI 自主取证归因闭环**：复用中心受控 `chat_tool_step`（兼容 `responses` `max_output_tokens >= 8192` 与 `chat` 双协议），以 5 轮 / 18 次工具 / 90 秒墙钟预算调用五大只读原子取证工具（支持单轮并发与严格截止时间控制），强制循证将异常故障簇（`FC-xxx`）、窗内离线事件（`OE-xxx`）与跨窗未恢复故障（`UF-xxx`）收敛至 6 大标准归因分类；提供 5 态诚实降级（`completed` / `skipped_no_anomalies` / `skipped_customer_edge` / `degraded_model_unavailable` / `degraded_timeout_or_budget`），严格遵循 `customer-edge` 零外联模型凭据红线，模型不可用时完整保留 Stage-1 客观指标。
  - **Stage-3 四段式标准报告与确定性 `report_markdown`**：在保持既有顶层 KPI 向后兼容的前提下，输出四段结构化 `sections`（全局概览、六大标准根因分布、分场站未恢复故障与无阈值持续失联盘点、亚健康预警与固件/型号稳定性洞察）与确定性渲染的 `report_markdown`（所有数值与百分比由后端确定性计算，模型绝不可篡改），并透传请求语言及映射 `PERIODIC_REPORT_FAILED` 错误文案。

### Fixed
- **修复五维原子取证工具在 MySQL 8.0 实库下的表结构与排序规则兼容问题（#1905）**：`evidence_physical_specs` 与 `evidence_batch_attributes` 对齐 `ch_device_type` 真实物理列（`pile_brand`/`name`/`pile_type`/`child_device_num`/`pile_power`/`gun_voltage_upper`/`gun_voltage_floor`/`gun_rated_current`/`gun_power`）并按事件发生时刻固件版本分组；`evidence_individual_timeline` 与 `evidence_site_spatial` 在单一 `REPEATABLE READ` 快照内分表有界查询并在 Python 侧归并（窗口并发采用区间扫描真实并发），彻底消除 `iot_device_failure_records`（`utf8mb4_general_ci`）跨表 `UNION ALL` 触发 Error 1267；保留 12–20 位业务雪花标识不被长数字脱敏误抹，同时维持 PII/凭据脱敏与 JSON 报文 4096 字节预读脱敏。

## [1.48.1] - 2026-11-30

### Fixed
- **修复周期可用报告在 MySQL 8.0 现网库下因 `iot_device_failure_records`（`utf8mb4_general_ci`）与 `ch_site`（`utf8mb4_0900_ai_ci`）跨表 JOIN 触发 Error 1267 排序规则冲突的问题（#1903）**：改为在同一 `REPEATABLE READ` 只读事务快照内独立查询 `ch_site` 名称映射再按 `site_id` 装配，同时修正 `tools/verification/batch_customer_eval.py` 本地只读游标调用。

## [1.48.0] - 2026-11-30

### Added
- **发布界面双端补齐快捷指令管理与远端客户节点单点同步（ADR-0394，#1901）**：在统一工作台 `aiops-console` Studio（管家「快捷指令」Tab 与客户端知识库授权下方）及 Dify Web「受管发布」抽屉双端支持编辑 3 类行为（选择订单 `requires_order`、站内导航 `jump_path`、预设提示词 `question_templates`）、全 11 语国际化文案与草稿/发布/退回草稿确认/停用/恢复启用/删除全生命周期；本机直调 `ShortcutManager`，远端独立客户节点沿用 ADR-0380 钉扎 SSH 容器内 `app-shortcuts` 单点写入，旧版客户节点 Fail-Closed 提示升级且严禁回退写控制面数据库；保持 Schema v4 零迁移与客户端 `GET /v1/shortcuts` / `GET /v1/banner` 零破坏。
- **充电桩场地运维周期可用报告 Phase-1a（ADR-0395，#1900）**：新增管家端异步启动与轮询接口 `POST /v1/site-ops/availability-reports`、`GET /v1/site-ops/availability-reports/{report_id}`（复用 Schema v4 `async_jobs`、零迁移，同步 `user_ingress_manifest` 与 Nginx 用户入口白名单），提供单一 `REPEATABLE READ` 事务下的运营枪秒可用率、`status IN (2, 3, 5)` 异常订单去噪漏斗、300 秒故障抖动聚簇与未恢复/持续离线资产清单，以及 5 个只读原子取证工具（结构化 JSON 截断前递归脱敏）；AI 研判显式保持 `pending_phase1b` 关闭边界。
- **C 端经纬度就近场站与站场客服聚合（ADR-0393，#1893/#1897）**：接入 `longitude` / `latitude` 请求头三态 fail-closed 解析，提供 `GET /v1/sites?scope=nearby` 及球面半径严格边界过滤与客服聚合。
- **客户数据只读批量测试集执行器（#1899）**：新增 `tools/verification/batch_customer_eval.py`，支持非测试异常订单（`status IN (2, 3, 5)`）与按场站批量评估，默认 SHA-256 订单脱敏、防 3xx 重定向泄露 Bearer 凭据并强制 `https://`（或回环）传输。

### Fixed
- **修复电池健康报告将 MySQL 朴素本地订单时间误判为 UTC 后二次偏移导致时序窗口错位的缺陷（#1898）**：`health_report.py` 与 `health_job_runner.py` 按配置的 `AIOPS_MYSQL_TIMEZONE` 严格解析朴素时间（DST 异常 Fail-Closed），避免 `tsdata` 查询落入充电结束后的空闲窗口返回零功率/空温度曲线。
- **优化平台超管运行日志租户归属展示（#1895）**：在 `/aiops/studio` 平台超管视角显式标注所属租户与环境，并优化表格列宽与 UTC 时间格式。

## [1.47.1] - 2026-11-30

### Fixed
- **修复未配置 `AIOPS_UPMS_INSIDE_TOKEN` 的客户边缘环境下，非租户主账号管家人员（如 `sys_user.type = "5"` 运营商子账号）误报 `401 INVALID_ACCESS_TOKEN` / `403 OPERATOR_SITE_SCOPE_REQUIRED` 的缺陷（#1890）**：`CompanyTokenCallerResolver`、`EntryCallerResolver` 与 `OperatorCpms` 范围刷新链路（`refresh_scope` / `progress` / `authorize_readback` / `verify_live_stream_access`）在缺少服务侧内部凭据且已配置 `AIOPS_UPMS_BASE_URL` 时，改用通过严格字符安全校验的调用者本人 `Bearer` 查询本环境 `/upms/shopuser/getShops` 并映射 `ch_site` 场站范围；UPMS 拒权严格返回 `401`，上游不可用返回可重试 `503`，已配置服务侧目录时保持既有优先级与行为不变。

## [1.47.0] - 2026-11-30

### Added
- **平台超管跨租户与远端客户节点管家运行日志只读排障打通（ADR-0390，#1881/#1882/#1884）**：在零新增 HTTP 暴露路由、零 SQLite Schema DDL 变更前提下，经实时核验的平台超管（`type == "-1"`）完成环境匹配与目标租户授权后，可在 `/aiops/studio`「管家运行日志」以脱敏排障模式（`scope_mode = "tenant_admin"`）只读查看本机与远端边缘节点（经已钉扎 SSH 容器内 `?mode=ro` 物理只读子命令 `app-run-logs`）下该租户的全部 `java` 与 `native` 管家运行轨迹（严格复用既有 31 字段白名单，不投影模型答复、证据原文、员工身份与权限指纹，零 SQLite 写入，全程 `Cache-Control: no-store`）；普通租户 B 端人员严格保持既有本人场站范围隔离不变（对远端边缘节点 fail-closed 返回 `403 SETUP_PLATFORM_PERMISSION_REQUIRED`）。
- **完成控制台前端主入口反转与智能体工作台统一收口（ADR-0389，#1879）**：登录与 `/aiops` 默认归流独立管理台 `/aiops/studio`（每租户固定双槽位 + 跨租户下钻前置切工作区），拆清服务端 `platform_account` 与环境目录管理双能力门禁，精简 Dify 侧栏并封堵 `/app/<id>/configuration` 管家假发布现场，同时为平台超管保留 `/apps?raw=1` 与宿主机回环 `:10009` 应急入口。

### Fixed
- **修复远端容器受管命令 JSON 解码遇 Unicode 行分隔符（`U+2028`/`U+2029`）被截断及旧客户机升级指引不明确的问题**：`run_remote_app_command` 改为仅按 LF 切分输出末行并将远端旧容器返回的 `UNSUPPORTED_BUNDLE_SUBCMD` 映射为 `ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE`，独立管理台补齐对应中文错误提示。

## [1.46.3] - 2026-11-29

### Fixed
- **修复 41 控制面版本目录同步触发 64 KiB 派发截断上限的问题**：将 `environment-task-dispatch` 与 `/v1/internal/environment-tasks` 对 `save_release_catalog` 的内部载荷上限有界放宽至 256 KiB（其余向导与运维任务保持 64 KiB 严格上限），派发通道改为 UTF-8 透传（不再将中文转义为 `\uXXXX`），并对单版本 `changelog_sections` 的分类数、条目数与单条字符数做确定性封顶；同时在目录同步失败时保留错误可观测日志且不污染内存摘要缓存。

## [1.46.2] - 2026-11-29

### Changed
- **重构独立管理台「版本与发版」信息架构**：移除常驻并列的「一键安全回滚」大卡片，收敛为顶部运行状态卡按需展开的次级「回退至上一版本」确认条；单栏主工作区聚焦于目标版本选择、结构化版本更新说明（Changelog）与精简升级影响预检，并支持跨多版本升级时一键合并查阅区间全部正式版说明。

### Fixed
- **修复正式版本目录更新说明误取 `chore(release)` 提交标题的问题**：`release_governance` 改为优先从 `RELEASE-NOTES.md` 解析面向用户的分类变更条目（`changelog_sections`）与中文摘要，向无章节历史标签平滑回退，并对未变目录跳过重复落盘。
- **修复环境变更与探测记录不同步及 Worker 空闲同步阻塞问题**：补齐 `infra_provision` 与 `publish_environment` 历史记录并提升探测 `health_ok` 字段，前端展示实时探测到的版本号与健康结论、中文化排队/执行中状态并在加载时自动衔接在途任务轮询；`container_registry` 改为批量查询 GitHub Releases 加本地不可变缓存，`wizard_worker` 改为优先认领待执行任务。

## [1.46.1] - 2026-11-29

### Fixed
- **对齐原生运行器 `ScopedAgentRunner` 在 Responses API 下的 `max_output_tokens` 推理预算（ADR-0385）**：OpenAI Responses API（`wire_api="responses"`，如 `41` 中心控制面 `baoyun` `/v1/responses`）将推理 token 与可见输出合并计入 `max_output_tokens`，导致未配 `max_tokens`（原默认 `2048`）或承接 Dify Chat Completions 遗留 `max_tokens=1000` 的 `engine="native"` 复杂订单/结算问答触发 `MODEL_OUTPUT_TRUNCATED`。将 `ScopedAgentRunner` 缺省上限提升至 `8192` 并在 `wire_api="responses"` 路径设置 `8192` 最小下限（更高显式配置与 `wire_api="chat"` 显式 `max_tokens` 保持原样透传）。

## [1.46.0] - 2026-11-29

### Added
- **客户边缘单跳签名只读工具服务端点与载荷级 HMAC 防篡改协议（ADR-0387，#1862）**：新增 `POST /v1/internal/remote-tools/execute`（`Cache-Control: no-store`，不扩大 Dify 31 条管理暴露面），在 `X-Internal-Token` 时间窗令牌之上叠加全载荷 HMAC-SHA256 签名（`X-AI-Ops-Payload-Signature`）与不可变 `ScopeContext` 信封（`X-AI-Ops-Scope-Envelope`）；执行控制面 `404` 硬拒、环境/租户执行前后双复核、双端互斥白名单、出口密值扫描阻断与 `512 KiB` 响应封顶，同时保留已核验客服 `tel:` 热线与允许列表外链视频。
- **客户机工具入口 Nginx 白名单自动同步（ADR-0387 / ADR-0381，#1862）**：`deploy/node-runtime/gateway-callback-locations.conf.template` 新增精确匹配 `location = /v1/internal/remote-tools/execute`（`POST`-only、`64k` 请求体上限、仅透传 9 项签名/绑定头并剥离 `Authorization`/`Cookie`），已有受控工具入口的客户边缘机随 `v1.46.0` OCI 升级自动原子同步并经 `nginx -t` 守卫。

### Changed
- **受管双角色 `systemd` 单元显式固化与完整回滚恢复（ADR-0387 / ADR-0386，#1862）**：
  - 客户边缘 OCI 单元（`render_container_systemd_unit`）与本机安装器（`ops/environments/gateway/install.py`）默认显式声明 `AIOPS_GATEWAY_ROLE=customer-edge` 并移除历史 `AIOPS_CODEX_KEY_DIR`，同时保留对历史无角色/旧单元的平滑升级与回滚还原能力；`host_release_agent.py` 在 `cmd_switch` 独立记录 `unit_backup_path`，使 `cmd_rollback` 即使在 Nginx 未变更时也能完整恢复升级前的旧单元并重载 `systemd`。
  - 控制面 OCI 容器路径（`render_control_plane_container_env`、`render_control_plane_systemd_unit` 与 `deploy/deploy-41.sh --oci-image`）通过 `/opt/aiops-41/container.env` 提供默认 `AIOPS_GATEWAY_ROLE=control-plane`，并以 `--env-file container.env --env-file gateway.env` 顺序注入，使运维在 `gateway.env` 改写 `AIOPS_GATEWAY_ROLE=compat` 并重启即可秒级回退。

### Notes
- **分阶段上线顺序（ADR-0387 / ADR-0188）**：`v1.46.0` 先在客户边缘机随版本原子落地 `POST /v1/internal/remote-tools/execute` 与 `customer-edge` 显式角色；中心控制面 `41` 在 `v1.46.0` 仍保持进程内本机只读执行器直连 `41` 数据源，待目标客户边缘机全部升级核验后再于后续 PR 开启中心跨主机自动派发。客户机升级前 `production.env` 零修改，已接入工具入口的客户机自动同步 `aiops-tool-ingress.conf`；回滚至旧版时一键 `environment_rollback` 会同步恢复上一版镜像、旧 `systemd` 单元与 Nginx 备份。

## [1.45.0] - 2026-11-29

### Added
- **双端统一声明式 `AgentSpec` 与原生受控执行器（P3 · ADR-0385，#1854；回滚说明 #1856）**：在零 DDL 改动与保留现役 31 条 Dify 受控管理/知识暴露面下，新增双端统一声明式版本契约 `AgentSpec`（`aiops-agent-spec/1`）与中心受控工具循环引擎 `ScopedAgentRunner`（`engine="native"`），支持按租户与版本显式启用，并与 `engine="dify"`、`engine="node"` 平行共存。
- **Gateway 双角色配置 Profile（P4 · ADR-0386，#1857）**：新增 `AIOPS_GATEWAY_ROLE`（`compat` / `control-plane` / `customer-edge`）与启动期角色边界校验；默认值 `compat` 保持既有部署零破坏，显式指定中心控制面或客户边缘只读接入面时对越界密钥与管理配置实施 fail-closed 拦截。
- **在飞任务优雅排空守卫、控制面 OCI 模式与版本准备工具（S4 · ADR-0382，#1851）**：上线升级前只读（`?mode=ro`）在飞排空检查、控制面 `41` 受控 OCI 部署路径，以及单命令原子同步 4 处版本号并核验发布说明与用户入口对齐的 `tools/content/prepare_release.py`。
- **Day-2 工具入口自动同步与全量工具 Schema 准入探针（S3 · ADR-0381，#1850）**：隔离回调宿主私有 Lua，实现 Day-2 升级自动同步工具包与网关回调入口，并声明全量只读工具的数据面准入 Schema 探针。

### Changed
- **Dify 暴露面收敛与控制台主客关系反转（Dify P0–P2 · ADR-0375～0377，#1843、#1844、#1845、#1847）**：
  - 退役旧版共享密钥发布/版本路由（`POST /v1/dify/{publish,retract,restore,versions}`、`POST /v1/operator/publish` 与 36 侧边车 6 条旧桥路由）及历史 `operator_setup_jobs` 死队列，受管应用与开场白真源统一收敛至 `chat_route_bindings`（#1843）。
  - 将 `src/aiops_diagnostics/dify/` 收口为单向外部协议适配器，确立 `DifyWorkspacePort` / `DifyStudioPort` / `DifyChatRuntimePort` 三大深模块门面并以 AST 锁消除跨包反向依赖（#1844）。
  - `/aiops/*` 独立控制台会话鉴权解耦 Dify 容器，管家工作台迁入独立管理台，同步下线 `/v1/dify/trial*` 与 `/__aiops/operator-preview*`，并明确混合版本回滚限制（#1845、#1847）。
- **发版链简化与远端应用发布契约收敛（S1–S2 · ADR-0379～0380，#1848、#1849）**：
  - 退役控制面离线制品池与孤立脚本，按职责模块化拆分环境发布控制台并校准运维文档（#1848）。
  - 宿主机执行器 `host_release_agent.py` 彻底去除对客户机 `gateway.db` 的裸 SQLite 写操作，统一经容器内标准 Store 契约（`app_bundle`）执行远端应用包发布、状态核验与版本切换（#1849）。
- **C 端历史回调退役、统一轮次守卫与核心领域隔离（P1–P2 · ADR-0383～0384，#1852、#1853）**：
  - 确立「保留 Dify 31 条受控管理面 + 分阶段简化运行时」总纲，重构模块认知入口与业务 SOP，彻底退役 C 端 `callback_version` 1–5 历史回调及旧意图分类器并在版本切换入口校验最低回调版本（#1852）。
  - 引入 `TurnGuard` 统一轮次能力守卫深模块，10 个核心业务/基础包彻底隔离对 `onboarding`/`admin`/网关路由层的反向依赖并加锁，完成 `GatewayStore` 与 `internal_callbacks` 内部语义正名（#1853）。
- **交付记录与文档维护（#1841、#1842）**：补充管家端商城结算分析 `41` 公网实跑验收回执（ADR-0374）并更新 AFK 交付入口说明。

### Fixed
- **加固 `41` 部署排空探针失败即拒绝策略（ADR-0382，#1855）**：修复 `deploy-41.sh` 常规部署排空探针在数据库缺失、不可读或查询失败时误报 `skipped`/`passed` 继续切换的问题，改为 fail-closed 拒绝常规部署，同时保留可读空库、SQLite busy/locked 退避与显式强制/紧急回滚旁路。

### Notes
- **分步上线与回滚顺序（ADR-0377 / #1847）**：`cd.yml` 发布工作流仅部署 Gateway，不会自动更新 `aiops-dify-edge` 与 `aiops-dify-web`。推荐按「先发新版 Gateway → 紧邻窗口升级 `aiops-dify-edge` 并同步 36 Nginx 移除 `/__aiops/operator-preview*` → 最后滚动升级 `aiops-dify-web`」顺序发布；Gateway 先行期间，原 Dify 旧管家预览入口会因 `/v1/dify/trial*` 退役返回 `404`，待 Edge 升级后由独立工作台 `/aiops/*` 接管。如需恢复旧版管家预览，须协调回退 Gateway、Edge（含 36 Nginx 片段）与 Web 到匹配的旧版组合。
- **C 端现役绑定前置核验（ADR-0383）**：升级 Gateway 前必须确认所有待升级环境中当前处于 `active` 状态的 `consumer_service` 绑定均已升级并正式发布为 `callback_version == 6`（仅升级草稿不会保持现役 `v1–5` 绑定可用）；未迁至 v6 的活跃绑定将在升级后的启动/请求期 fail-closed 被拒，历史 `v1–5` 快照仅保留只读可查且禁止恢复激活。
- **原生引擎绑定回滚条件（ADR-0385 / #1856）**：若已将租户切换为 `engine="native"` 声明式 `AgentSpec` 绑定，回滚至不支持 `native` 引擎的旧制品前须先将对应绑定切回兼容版本。
- **配置平滑过渡与排空门禁（ADR-0386 / ADR-0382 / #1855）**：`AIOPS_GATEWAY_ROLE` 默认保持 `compat`，现役 `41`/`jiejia`/`95` 无需立即改动 `.env` 即可升级，后续可按节点职责显式收紧为 `control-plane` 或 `customer-edge`；`41` 常规部署若遇排空数据库缺失或不可读将按 fail-closed 拒绝切换，紧急恢复场景请使用脚本显式强制或紧急回滚旁路。

## [1.44.1] - 2026-11-28

### Fixed
- 修复管家端商城结算取数（`MySQLSource.operator_settlement_records`）查询 `qumall_mall.shop_level` 时仅过滤 `deleted_at IS NULL` 漏掉未删除有效行（现网 BIGINT `deleted_at = 0`）的问题，改为 `(deleted_at IS NULL OR deleted_at = 0)`，使规则 1/2/5/6 可按真实店铺等级费率完成确定性算术核验。

## [1.44.0] - 2026-11-28

### Added
- 新增管家端「商城结算金额分析与 6 大清分规则核验」能力（ADR-0374）：新增只读工具 `cpms_order_settlement`（`/mall-settlement/{order_no}`）与确定性核验工具 `cpms_order_settlement_check`（`/order-settlement-check/{order_no}`），并同步更新 `operator_tools.json`（13 工具）与 `operator_sop.md`。
- 在单一 `REPEATABLE READ` 只读事务快照内分步读取 `cloud_charging_pile` 与 `qumall_mall`（强制 `tenant_id` 与 `shop_id=site_id` 作用域下推，规避跨库排序规则冲突），按 `Decimal` + `ROUND_HALF_UP` 四舍五入到分识别 3 种清分模式（电费单独结算 `0` / 整笔订单跟随 `1` / 电费跟随服务费结算 `2`）并逐项核验订单结算金额、启动费服务费及通道费溢出扣减、实付款一致性、支付通道费分项与合计、平台总服务费与订单分佣基数。
- 落实诚实边界与只读契约：存在停车费/占枪费/安心充/预约费等附加科目、按电量定额抽成（`settleFeeOfElect > 0`）、非零退款、缺失 `shop_level` 或清分模式冲突时，受影响汇总项明确标为「待验证」而非误报不一致或通过；规则 2 启动费服务费未扣减通道费溢出时明确检出「不一致」并给出原因；核验结果附带限制说明，绝不宣称银行实际打款到账。

### Notes
- 遵循 ADR-0188 升级顺序：上线本版本前须先重渲染节点回调配置（放行新工具名与路径）、更新执行节点 `operator-tools.json` 与 Gateway 侧 `operator-exec-manifest.json`，待节点心跳上报新工具摘要后再部署 Gateway 并迁移 Dify `cpms-node` 提供方及发布管家应用；既有独立客户环境（如 `jiejia`）在未主动升级发布前保持 11 工具冻结快照不受影响。

## [1.43.28] - 2026-11-28

### Changed
- 落地按业务环境独立登录与环境内租户/系统隔离（ADR-0373）：恢复 `/signin` 登录页「业务环境」选择框并支持 `?environment=<id>` 预选中，通过控制面 `41` 自动同步生效环境目录（无需手工拷贝 `36` 目录或凭据文件），不同环境的 Dify 账号与工作区彻底物理隔离、不再混排。
- 任意已启用客户环境（如 `jiejia`）的 `system` 超管可在不写客户业务库的前提下登录该环境、查看本环境全部租户并进入其工作区与知识库编辑/发布/回滚双端提示词；各租户账号独立登录本租户工作区。控制面 `41` 的「环境与租户」工作台对非当前登录环境改提供「切换至此环境登录」入口。

### Fixed
- 修复客户机环境知识库跳转（`/v1/internal/knowledge/hop`）与 Dify 选库同步（`/v1/internal/knowledge/sync`）硬编码控制面环境名导致客户环境 RAGFlow 会话或数据集无法匹配的问题。
- 修复 `/signin` 登录页仅识别 `redirect_url` 未兼容 `/aiops/environments` 307 跳转参数 `redirect` 的问题。

## [1.43.27] - 2026-11-28

### Fixed
- 修复 `remote_app_management.run_remote_app_command()` 通过钉扎 SSH 投递 `host_release_agent.py` 时未对 JSON 参数做 `shlex.quote` 导致远端 `sh` 按空格拆参的问题，并补充回归单测。

## [1.43.26] - 2026-11-28

### Fixed
- 将客户机执行器 `host_release_agent.py` 从 `ops/environments/gateway/` 迁入 `src/aiops_diagnostics/onboarding/` 随主包同步交付，修复 `deploy-41.sh` 仅打包 `src/aiops_diagnostics/` 导致 41 控制面调用 `release_worker` 与 `remote_app_management` 时找不到脚本（`ENVIRONMENT_HOST_UNREACHABLE`）的部署路径断链问题。

## [1.43.25] - 2026-11-28

### Fixed
- 修复控制面启动阶段 `node_publication.all_targets()` 扫描 `operator_apps` 时未跳过远端独立客户环境行（`environment != execution_environment`）导致 `KeyError` 的二阶故障，同时将新环境向导写入控制面目录的远端管家行 `profile_id` 规范为空串。

## [1.43.24] - 2026-11-28

### Changed
- 落地单控制面跨环境 Dify 管理（ADR-0372）：平台管理员只需在 `41` 控制面登录一次，即可在「环境与租户」直接进入任一独立客户环境（如 `jiejia`）的 Dify 工作区与 RAGFlow 知识库，在 Dify 工作室编辑管家端/客户端提示词并直接发布、查看历史或回滚至客户机 `gateway.db`（热生效，无需重启容器）。
- 彻底退役 `/apps` 顶栏旧版「复制并开通客户 AI 服务」（`TenantSetup` 及 `/v1/dify/management/{catalogue,operations*}`），新客户开通统一收敛至 `/aiops/environments` 五步向导；登录页在仅有一个可登录业务环境时自动隐藏冗余的环境选择框。

## [1.43.23] - 2026-11-28

### Changed
- 收敛简化 OCI 发版实现（ADR-0363）：抽取单一发布脚本 `ops/environments/gateway/publish-release-image.sh` 与独立可单测宿主执行器 `ops/environments/gateway/host_release_agent.py`，将 Day-2 升级/回滚拆至 `release_worker.py`。
- 客户机 `systemd` 单元改为 `EnvironmentFile` 直接拉起容器（去掉 `run-container.sh` 壳脚本与 `image-catalog.json` 叠加层），并正式退役历史 `venv` 跨海 24 MiB 整包升级与回滚路径，全面收敛为公司 ACR 单一不可变 `@sha256` 轨道。

## [1.43.22] - 2026-11-28

### Changed
- 客户机 Gateway 版本分发由“美国开发机构建 24 MiB 整包经 SCP 跨海传输 + 隔离 `venv` 全量安装”全面升级为 **公司阿里云企业版 ACR（`qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway`）两层缓存 OCI 容器镜像分发**（锁定不可变 `@sha256:...` 摘要，升级仅拉取轻量化自研代码增量层），并统一覆盖新客户冷装与 Dify「版本与发版」Day-2 滚动升级及双向回滚。
- 容器以 `--network host`、`--read-only` 与项目专属非 root UID/GID 运行，保持既有 `production.env`、业务配置与客户机 `/root/.docker/config.json` 零改动；历史无镜像版本仍平滑兼容原隔离目录回退。

## [1.43.21] - 2026-11-27

### Changed
- 客户环境公网 HTTPS 用户入口（`environment-user-ingress.conf` / `environment-user-ingress-routes.txt`）统一改为以 Gateway 公开 OpenAPI 契约（`public_openapi.OPERATIONS` + `POST /v1/conversations`）为单一真源自动生成，并纳入 CI 双向门禁与 ADR-0361 Day-2 自动同步。
- 一次性打通此前缺失的 18 条用户/管家公开接口（含 `GET /v1/shortcuts`、开场白/横幅/智能体列表、SSE 流式 `/events`、`Last-Event-ID` 透传、25MiB 附件上传/解析/预览/下载任务、订单接入核验、站点清单、时间窗分析等），管理面、内部回调与非公开端点保持严格封堵。

## [1.40.2] - 2026-11-23

### Fixed
- 多环境登记表部署的 Gateway 上，管家端（`X-Business-Entry: operator`）的个人令牌改走本环境 UPMS 验证，不再被会话链误拒；消费者入口与旧单环境部署行为不变。

### Notes
- 未配置登记表或未配置本环境 UPMS 时行为与之前逐字一致；UPMS 或登记目录判拒时不换链重试。

## [1.28.0] - 2026-11-19

### Added
- 运维入口可将已准备双端应用与明确的环境专属节点导出为私有运行接线工件，保留批准模型、SOP、工具与目标单库。
- 资源/配置漂移、取消/撤权或不可读密钥列表拒绝导出；不留下半成品、不覆盖现有工件。

### Notes
- 导出只完成配置准备，不安装、发布或激活；目标运行、消费者回调和业务验证仍需后续受管步骤。

## [1.27.0] - 2026-11-18

### Added
- 环境页可明确选择正式消费者模板，准备本环境租户的候选客服，保留模板模型与业务指令并绑定指定知识库。
- 候选客服首次创建即停用API与站点；重试复用持久操作，不重复开户、不覆盖已编辑内容。

### Notes
- 需自有Dify补丁、Gateway与管理桥/Web配套。准备不发布、不写正式业务路由；真实取数、知识内容和激活仍需后续验收。

## [1.14.1] - 2026-11-16

### Fixed
- 发布身份检查与管理入口共用活动登录绑定；未绑定、跨环境、退出和过期会话均拒绝。
- 原Dify退出按钮同步撤销AI-Ops绑定，再完成Dify退出；上游失败明确标为未确认。

### Notes
- 首次升级或登录代理重启后需正常重新登录。公司权限与成员快照的既有更新窗口不变。

## [1.14.0] - 2026-11-16

### Added
- Dify新增独立「环境与租户」管理页，集中编辑环境连接与租户草稿；可直接打开、刷新和返回。
- 当前生效目录与待预检草稿分别显示。冲突保留输入，切换未保存编辑先确认，授权失效后刷新清除目录。

### Notes
- 需配置管理目录并显式授权；保存草稿不改变现役连接或准入。连接预检、自动安装和激活尚未开放。

## [1.10.3] - 2026-11-14

### Fixed
- 启用环境登记后，知识开户/检索/媒体/凭据操作使用环境与租户的组合身份，避免跨服务器同号租户共用知识账号。既有单环境未启用实例保持原知识标识。

## [1.10.2] - 2026-11-14

### Fixed
- Gateway结构检查兼容SQLite3.26的系统目录名称，修复新环境初始化启动失败；结构与迁移判据不变。

## [1.10.1] - 2026-11-14

### Fixed
- 客服发布面板可直接改选实际使用的知识库，并提示失效引用；租户对客授权单独显示。
- 首次发布失败后可以修正知识库和提示词再发布，避免遗留半成品阻断重试。
- 显示当前正式应用与版本，选库保存失败和发布未确认不再误报生效。

## [1.10.0] - 2026-11-14

### Added
- 平台可通过运维命令维护业务环境与租户登记，按版本发布并记录操作审计。
- 显式启用登记的实例在公司认证后校验租户开通状态；未登记/停用拒绝，环境连接变化需重新绑定。
- 登录、自助开通及后台工具重查登记；既有未启用实例保持原有路径。

### Notes
- 本版本提供跨服务器接入基础，95真实业务验收状态以本轮验收记录为准。
- 各环境保留独立Gateway、登录代理和数据根，共享模型与业务合同；不自动发现公司服务器。

## [1.0.18] - 2026-11-04

### Fixed
- 管家订单答复不再把“未取得充电样本”一类缺证说明直接当成状态反转；仍保留事实校验。
- 结构化答复增加有界重派，并容忍一个完整JSON对象之后的已知尾部装饰；
  多个对象、未完成对象和无证据事实仍拒绝。重派不保证任意模型输出成功。

### Added
- 新客户开通可使用部署预先批准的业务环境清单；运行中仍核对租户授权。
- 开通失败页面给出失败步骤和异常种类，便于定位；异常正文不直接返回客户端。

### Changed
- 完成消费者连接恢复与知识场景的真实页面发布/恢复验证。草稿预览不改变正式版；
  发布后的新会话采用新风格，恢复后回到原版本，已完成结果在有效期内保持不变。
- 发布版本、Python包和运行时标识统一为1.0.18；原1.0.17标签保留。

### Notes
- 原客户端知识、本人状态和账单有真实成功证据；同租户非本人订单仍在建作业前被拒绝。
- 本阶段未完成状态/账单双风格、管家完整生命周期、跨租户与双租户总体验收，
  也未完成结算状态、关联占枪费订单和长期稳定性验收。连接原路径的网络问题仍待定因。

## [0.2.0] - 2026-10-23

### Fixed
- 管家端订单被拒时向公司实时店铺确认一次：令牌里的 `shop_ids` 是登录快照，而公司列表
  接口每次实时查；登录后店铺绑定被改会出现「列表有、判定无」。现在快照命中直接放行，
  仅在判不可见时确认一次（ADR-0088）。
- 隔离栈改绑智能体后同时核对模型、指令、应用与成功信封，避免只改了模型就误报整次改绑成功。
- 工单订单（`ch_order_info.user_id='-1'`）的主人写在 `consumer_id`，`self` 范围此前只认
  `user_id`，于是这类订单对**它的主人自己**也回「这个订单不属于当前账号」。判据改为
  `(CASE WHEN user_id='-1' THEN consumer_id ELSE user_id END) = <会话 C 端 id>`，
  计费模板的存在性检查同步收口。空白/NULL 的 `user_id`（渠道/OCPI 单据）仍不算本人。
- 整轮成功通知的省略/null 原因不再匹配已记录的非空原因；冲突返回 409，既有无原因重试仍返回 200。

### Added
- 消费者委派成功响应包含同 run 充电状态快照，交付前复核本人授权、绑定、状态与期限；不二次读取业务。
- M3 正常登录入口验收工具：私有会话文件、零网络预检、一次派发、同 run 证据核对；补齐 App 接线与验收手册。
- 隔离栈的**预检**不再按 `basename` 判「两侧同一份清单」。判据改为按渲染后的 compose
  把两侧的容器内路径解析成宿主路径，再要求指向同一个真实普通文件；文件缺失、符号链接、
  目录、组/他人可读都各自拒绝，0400 与 0600 都在契约之内。此前「节点开关缺失」与
  「节点路径没有挂载」两种坏态都会印 PASS（实测反例见
  `tests/tooling/test_m2_live03_manifest_preflight.py` 的两条回归）。
- 隔离栈的**复跑材料**入仓：`deploy/m2-live-03/compose.identity.yaml`（只换 Gateway 入口
  进程的覆盖层）、`identity.env.template`（身份三件套键名）、
  `tools/experiments/m2_close/m3live/live_replay.py`（一次派发 / 按 run 采证 / down 后清理与生产面对照）。
  握手令牌只从宿主的 0600 文件读，不接受命令行参数；失败不重试，同一输出目录只允许发一次。
- 95 环境（`api.qumall.qushiyun.com`，主机侧键 `qy-gw-120`）有了事实页 `docs/agents/env-95-facts.md`，并在 `.dev-host.toml` 声明为可只读访问的目标。
  记录内容包含：代号与 41/36 的判别、它的数据面为空这一观测、以及**没有** `env-95.toml`
  这一事实——此前 agent 只能从散落三处的半句拼出这些。
- Gateway 可在签发时固定执行配置身份，并在领取及最终放行事务内核对身份、终态与有效期。
  配置默认关闭；启用后缺失或不匹配的身份被拒绝，已拒绝记录不能通过重试恢复。
  数据库幂等新增三列，历史行保持 NULL；未启用时保留原回执字段。
- 执行节点接入执行配置守卫（M3-NODE-GUARD-01，节点侧）：受控清单
  （`AIOPS_EXEC_MANIFEST`，默认不配置）为期望值的唯一来源，身份＝清单原始字节 sha256；
  启用后在**调用模型之前**按面拒绝配置漂移 —— 派发体的 provider/adapter/模型/endpoint、
  构造出来的模型的标识与有效选项、解析出来的工具集合的 name+description+schema、
  最终 `Prompt` 的完整 system 集合与消息形状（固定无历史模式）。
  清单缺失/权限过宽/非法 JSON/schema 不受支持/`history_policy` 非 `none` 在装配阶段拒绝，
  不降级；未启用时行为与今天逐字一致。
- Gateway 新增整轮终局端点 `POST /v1/internal/charging-status/completions/{run_id}`：
  启用执行配置清单的 run 在领取并缓存快照后保持 `running`，只有节点显式确认（身份逐字相等、
  仍在运行、已有快照、未过期）才转 `succeeded`；失败与成功同一事务、同一 TTL 原语；
  未启用清单时该端点不改任何列。路由总数 65 → 66。
- 执行节点回传本 run 实际验证过的 `X-AI-Ops-Exec-Config`，并在整轮结束时按
  「末轮 `finishReason=STOP` + Gateway 回执校验」确认成功；同 JVM 内相同 run 的重入在本地拒绝。
- 节点侧合成验收工具 `tools/experiments/m2_close/m3node/`（`run.sh` 单命令复跑；缺锁定依赖即非零退出），
  用真实适配器 + 真实工具管理器 + 本机合成上游驱动真实装配的**流式**工具循环。

### Notes
- 本条目为节点侧实现，**未接 Gateway**：签发时固定期望、领取时对照并持久化、
  `agent_version` 回执留到下一片。本地合成结果不证明真实供应商、真实订单或生产装配。

## [0.1.0] - 2026-10-18

项目起点。这一版**没有**逐条发布说明 —— 此处此前放着 509 条（266 条英文 commit 标题 +
243 条中文条目）的混合转载，与本文开头「面向用户、由人撰写」的声明矛盾：它们记的是
「谁提交了什么」，不是「用户会感知到什么」。

详细提交见 git 历史（`git log --oneline v0.1.0` 或该 tag 之前的提交）。从 `0.2.0` 起，
每一版都由人写面向用户的说明。
