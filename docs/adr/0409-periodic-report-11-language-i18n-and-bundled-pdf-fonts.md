---
status: active
---

# 409. 周期报告覆盖全平台 11 语种，内置多脚本 TTF 与 HarfBuzz 塑形导出

日期：2026-12-04。状态：已采纳。

## 上下文

[ADR-0408](0408-periodic-report-display-summary-card-and-pdf-export.md) 确立了展示卡与 DOCX/XLSX/PDF 同源导出，但周期报告文案、故障字典、导出表头和 PDF 字形全部硬编码为简体中文，导致非中文运营端收到中文正文、繁体中文在 `MSung-Light` 下出现 PDFium 乱码、泰语/高棉语出现缺字或合字错位。

## 决定

- **11 语种统一受 `i18n.py` 权威清单约束**：周期报告正文（`periodic_report_copy.py`）、36 条内置设备故障/停机字典与 6 类归因（`periodic_fault_dictionary_i18n.py`）、Stage-2 提示词、摘要卡、DOCX/XLSX/PDF 及下载中心状态均覆盖全部 11 种 `SUPPORTED_LANGUAGES`（`zh`、`zh-Hant`、`en`、`de`、`fr`、`es`、`pt`、`vi`、`mn`、`th`、`km`）。`zh` 保持零回归；非中文输出保持零中文正文泄漏，上游原始站名、设备编码、长编号与停机原文原样保真。
- **建单语言与展示时区全链路锁定**：建单时从 `Accept-Language` 解析并固化至 `async_jobs.language` 与 `overview.meta.language`；同时支持 HTTP 请求头 `Timezone`（及可选请求体 `timezone`，标准 IANA 时区名，留空或非法请求头回退 `Asia/Shanghai`，非法请求体返 422）并固化至 `overview.meta.timezone`（零 DDL 迁移）。底层统计仍严格按 UTC 瞬时值计算，后续轮询展示卡、直链下载与下载中心导出均沿用建单语言与建单展示时区，不随后续请求头漂移，旧数据无该字段时自动回退 `Asia/Shanghai`。
- **分层内置多脚本 TTF + `uharfbuzz` 塑形**：在 `src/aiops_diagnostics/operator/fonts/` 随包内置 6 个开源 SIL OFL Noto TTF（`NotoSans`、`NotoSansThai`、`NotoSansKhmer` 常规/粗体，共 1.32 MB），引入 `uharfbuzz` 启用泰语/高棉语 OpenType GSUB/GPOS 塑形，按字符集内联切换字体并在超长泰/高棉词串合法音节边界插入极微隐形断词点以避免 `splitLongWords` 破坏私用区字形；客户机 Gateway OCI 镜像底层安装 `fonts-wqy-zenhei`（保持增量应用 wheel 精简），CJK 按 `msyh -> NotoCJK -> wqy-zenhei -> STSong-Light` 解析，禁用会导致 PDFium 繁中乱码的 `MSung-Light`。

## 被否掉的替代形态

- 将 20+ MB CJK 字体直接打进应用 wheel：会导致常规小版本升级增量包膨胀 10 倍以上，破坏 [ADR-0363](0363-customer-gateway-oci-container-distribution.md) 双层缓存。
- 继续依赖客户端 CID 字体包或不启用 HarfBuzz：繁体中文在 PDFium 乱码，高棉语下加辅音与前置元音无法成型，且泰/高棉单语字体会丢失混排数字与中文站点名。

## 后果与验收

引入 `uharfbuzz` 变更了 `pyproject.toml`/`uv.lock` 与 `deploy/m2-live-03/gateway-requirements.txt`；`41` 控制面下次部署前须按 `docs/agents/env-41-dependency-update.md` 同步虚拟环境依赖。自动化测试覆盖 11 语种字典与文案完整性、9 种非中文语种零中文泄漏、PDF 零 `\uffff`/`\ufffd` 字形损毁、长文件名保留结束日期及 Gateway 建单语言锁定；多语种真实 PDF 渲染图已逐页目视验收。
