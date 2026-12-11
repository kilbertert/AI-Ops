---
status: active
---

# 414. 周期报告交互式快速预览契约（`?view=preview`）与受鉴权离线单文件 HTML 导出

日期：2026-12-09。状态：已采纳。

## 上下文

[ADR-0408](0408-periodic-report-display-summary-card-and-pdf-export.md)、[ADR-0409](0409-periodic-report-11-language-i18n-and-bundled-pdf-fonts.md)、[ADR-0411](0411-periodic-report-open-fault-dedup-and-run-log-projection.md) 与 [ADR-0412](0412-periodic-report-scope-provenance-and-observed-idle-gate.md) 完成后，周期可用报告已具备稳定的聊天摘要卡（`summary_card`）与 11 语种 PDF/DOCX/XLSX 归档导出能力，但在移动端与日常调度场景存在两层断层：

1. **摘要卡偏薄、归档报告偏重**：聊天卡仅含 4 个 KPI 与 3 条截断建议，无法按动作/备件包检索场站或一键复制微信派单；而多站详情 PDF 动辄数十页，每次直接打开均需先渲染重型文档，在移动端和 512 MiB 客户边缘容器上既慢又无谓消耗算力。
2. **原型假设与生产安全边界冲突**：静态原型假设由 LLM 拼装 `window.REPORT_DATA`、且页底以裸 `<a href="..." download>` 直连附件地址。但客户边缘节点无模型 API Key、LLM 无法保证全量数字零篡改；同时 `/file` 接口强制 `Authorization: Bearer` 与 `X-Business-Entry: operator`，裸链接在浏览器新标签页与小程序 `<web-view>` 中必报 401，且不得向 URL 透传个人令牌或向公司 OSS 上传 `.html` 文件。

## 决定

- **三层渐进披露架构与零新增公开路由**：
  - 保留聊天内既有 `summary_card` 结构向后兼容，新增 `summary_card.preview`（`url`、11 语种 `action_label`、`schema_version`）引导用户先进入五屏交互式快速预览页，滑至页底再按需下载完整详情报告。
  - 复用既有 `GET /v1/site-ops/availability-reports/{report_id}` 增加可选查询参数 `view=full|preview`（默认 `full` 保持轮询载荷不变）：`view=preview` 置空重型 `result`，返回精简的 `preview_data`（精确对齐五屏 `window.REPORT_DATA` 契约）、`locale`、`schema_version` 与当前激活语种的 `ui_i18n` 字典。零新增 Nginx 公开路由、零 DDL。
- **100% 确定性 Python 预览编译与单一事实源守恒**：
  - 新增 `periodic_report_preview.py` 直接消费 `periodic_report_export._sections(result)` 冻结且已去重的数据，零 LLM 调用、零预渲染 PDF（禁止在预览阶段计算页数），确保预览页 KPI、P0/P1/P2 站数、动作分组总和、六大归因计数与详情 PDF/DOCX/XLSX 严格守恒。
  - 新增 `periodic_report_i18n_packs.py` 补齐平台全部 11 语种 UI 壳子字典（`zh`/`zh-Hant`/`en`/`de`/`fr`/`es`/`pt`/`vi`/`mn`/`th`/`km`，映射 `zh -> zh-CN`），并与业务文案共同满足非中文语种零中文泄漏约束。
- **Stage-1 轻量字段补齐与历史报告平滑兼容**：
  - `periodic_availability_source.py` 在原有租户与站点范围内读取 `ch_site.address`、`province_code`、`city_code`、`area_code`，三区划码随冻结站点与 `site_operations` 透传（ZT-13272）。预览 `region` 按省、市、区顺序取首个六位数字且省级前缀已知的区划码，以 GB/T 2260 前两位映射省级短名（如 `450000` → `广西`）；不查区域字典库、不做 IP 定位。前两位的含义依据国家统计局《标准和分类(1)：统计上使用的行政区划代码结构及编制规则》（2004-11-01）。
  - 仅当数据库明确报告缺少上述可选列时，移除该列重试并保留其他列；权限等其他错误仍向上抛出。历史报告无有效区划码时保持地址省市正则回退，无匹配返回空串；非中文预览与离线 HTML 仍过滤中文区域名，阅读器隐藏空区域筛选条。
  - `periodic_availability.py` 仅在 `len(sites) <= 5` 且总设备数 `<= 200` 时在站点上保留紧凑 `device_roster`（供单站第 3 页展示全量健康/异常逐桩状态，不膨胀大租户多站报告）；无 `device_roster` 的历史报告自动合并展示其余健康桩数量。
- **受鉴权离线单文件 HTML 导出与下载中心隔离**：
  - 保持 `EXPORT_FORMATS = ("docx", "xlsx", "pdf")` 专供公司下载中心（`POST /export`），严禁向公司 OSS 上传 `.html`；
  - 扩展 `FILE_DOWNLOAD_FORMATS = ("docx", "xlsx", "pdf", "html")`，支持 `GET /v1/site-ops/availability-reports/{report_id}/file?format=html` 返回零外链自包含离线交互式 HTML（`Content-Disposition: attachment`、`Cache-Control: no-store`、`Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:;`）；离线模式下 `report_file.url` 与 `report_file.urls` 置空并改示离线归档提示，避免出现 401 失效链接。
  - 阅读器模板移除 AI Studio 注入脚本，执行 `<script>` 安全转义（闭合标签斜杠、HTML 注释起始串及 `\u2028`/`\u2029`）、`HEX` 色值与 URL 协议白名单、`availability_rate=null` 兜底及 `postMessage` 同源校验。

## 备选方案与权衡

- **由大模型按提示词生成 `window.REPORT_DATA` JSON**：在无模型密钥的客户边缘节点不可用，且增加几十秒延迟、截断与数字幻觉风险。
- **新增独立 `/preview` 公开路径或免鉴权签名 HTML URL**：前者会强制改动全部环境 Nginx 转发白名单，后者会扩大公网免鉴权与外链越权转发攻击面。
- **将 `.html` 纳入公司下载中心 `EXPORT_FORMATS`**：存在公司 OSS 域同源存储型 XSS 与上传扩展名拒收风险。

## 后果与验收

- 运营人员可在小程序/PC 内秒开 5 屏交互式预览（大盘、按动作分桶派单、搜索与复制派单、单站逐桩/高危假在线、六大归因与台账行动），页底再按既有 Bearer 鉴权链路下载 PDF/Word/Excel，PC 端也可导出离线单文件 HTML 归档分享。
- 自动化测试覆盖：多站与单站（含新旧报告兼容）守恒断言、空分母/零订单/NaN/扩展汉字边界、全部 11 语种 UI 包键对齐与零中文泄漏、`ch_site.address` 读取与权限报错不回退、离线 HTML XSS/HEX/URL 护栏、OpenAPI 与鉴权（200/401/404）及 CSP 响应头验证，并通过无外网 Chromium 交互渲染验证。
