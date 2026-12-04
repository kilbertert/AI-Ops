"""把冻结的周期报告投影为摘要卡、Word、Excel 与 PDF 文件，不重新计算归因。"""

from __future__ import annotations

import math
import re
from datetime import timedelta
from functools import partial
from io import BytesIO
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile
from zoneinfo import ZoneInfo

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.shared import Cm
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate

from aiops_diagnostics.common.scalar_rules import as_datetime
from aiops_diagnostics.operator.periodic_availability import PERIODIC_ID_FIELDS, clean_periodic_text
from aiops_diagnostics.operator.periodic_availability_attribution import _collect_preserved_ids
from aiops_diagnostics.operator.periodic_availability_report import _DIMS, _FUNNEL, _KPI, _STATUS, _percent
from aiops_diagnostics.operator.periodic_fault_dictionary import (
    format_duration_human,
    format_fault_label,
    format_order_stop_label,
)
from aiops_diagnostics.operator.report_export import _READONLY_DISCLAIMER, DOCX_CONTENT_TYPE

EXPORT_FORMATS = ("docx", "xlsx", "pdf")
PDF_CONTENT_TYPE = "application/pdf"
DEFAULT_EXPORT_FORMAT = "docx"
XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_RATES = ("device_time_availability", "true_fault_free_order_rate")
_TABS = ("汇总看板", "归因分布与批次切片", "场站运行排行", "待处置故障与离线清单")
_DISPLAY_TZ = ZoneInfo("Asia/Shanghai")


def _display_datetime(value):
    dt = as_datetime(value)
    return dt.astimezone(_DISPLAY_TZ) if dt is not None else None


def _format_display_range(window_start, window_end) -> str:
    start_dt, end_dt = _display_datetime(window_start), _display_datetime(window_end)
    if start_dt is None or end_dt is None:
        return f"{str(window_start)[:10]} 至 {str(window_end)[:10]}"
    start_date, end_date = start_dt.date(), end_dt.date()
    if (
        end_dt > start_dt
        and (end_dt.hour, end_dt.minute, end_dt.second, end_dt.microsecond) == (0, 0, 0, 0)
        and end_date > start_date
    ):
        end_date = end_date - timedelta(days=1)
    return f"{start_date:%Y-%m-%d} 至 {end_date:%Y-%m-%d}"


def _format_cutoff_note(effective_end) -> str:
    end_dt = _display_datetime(effective_end)
    return f"统计截至 {end_dt:%Y-%m-%d %H:%M}" if end_dt is not None else f"统计截至 {effective_end}"


def _sections(result):
    sections = result.get("sections") or {}
    overview = sections.get("overview") or {}
    kpi = {**result, **(overview.get("kpi_board") or {})}
    funnel = {
        **result,
        **(result.get("noise_funnel") or {}),
        **(overview.get("noise_funnel") or {}),
    }
    sites = sections.get("site_operations")
    if sites is None:
        sites = result.get("sites")
    return overview, kpi, funnel, list(sites or ())


def periodic_file_url(report_id: str, fmt: str) -> str:
    return f"/v1/site-ops/availability-reports/{report_id}/file?format={fmt}"


def _finite_ratio(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _card_percent(ratio):
    value = _finite_ratio(ratio)
    return "—" if value is None else f"{value * 100:.2f}%"


def _rate_status(ratio):
    value = _finite_ratio(ratio)
    if value is None:
        return "unknown"
    if value >= 0.90:
        return "normal"
    return "warning" if value >= 0.80 else "critical"


def _site_label(site_ids, sites, clean):
    if site_ids is None:
        return "全部授权场站"
    if len(site_ids) != 1:
        return f"已选 {len(site_ids)} 个场站"
    selected = str(site_ids[0])
    fallback = sites[0] if len(sites) == 1 and sites[0].get("site_id") is None else {}
    site = next((s for s in sites if str(s.get("site_id")) == selected), fallback)
    return clean(site["site_name"]) if site.get("site_name") else clean(selected, key="site_id")


def _card_summary(overview, kpi, funnel, faults, offline, cutoff, clean):
    brief = overview.get("global_summary")
    plain_lines = [str(line) for line in (overview.get("plain_summary_lines") or ()) if line is not None]
    if (
        isinstance(brief, str)
        and brief.strip()
        and brief not in ("".join(plain_lines), "\n".join(plain_lines))
    ):
        text = " ".join(clean(brief).split())
        if text:
            suffix = f" {cutoff}。" if cutoff and cutoff not in text else ""
            limit = max(2, 200 - len(suffix))
            if len(text) > limit:
                stop = text.rfind("。", 0, limit)
                text = text[: stop + 1] if stop >= 0 else text[: limit - 1] + "…"
            return text + suffix

    notes = []
    if kpi.get("total_operational_devices") == 0:
        notes.append("本期没有运营桩，无法统计枪口可用率。")
    if kpi.get("total_valid_orders") == 0:
        notes.append("本期没有有效订单，无法评估充电是否顺利。")
    if faults or offline:
        issues = [
            label
            for n, label in ((faults, f"{faults} 项硬件故障仍未恢复"), (offline, f"{offline} 台桩持续离线"))
            if n
        ]
        notes.append("、".join(issues) + "，请优先到站检查供电和设备状态。")
    priorities = overview.get("dispatch_priorities") or {}
    abnormal = funnel.get("effective_abnormal_orders")
    if priorities.get("P1"):
        notes.append(f"{len(priorities['P1'])} 个场站看似在线，充电却不顺利，优先排查枪头与信号。")
    elif abnormal:
        notes.append(f"有 {abnormal} 笔有效异常订单，需核对停机原因。")
    if priorities.get("P2"):
        notes.append(f"{len(priorities['P2'])} 个场站需跟踪反复报错、重连或闲置情况。")
    rates = tuple(_finite_ratio(kpi.get(k)) for k in _RATES)
    if not notes:
        if all(r == 1 for r in rates):
            notes.append("本期设备运行平稳，有效订单均未因故障中断。")
        elif any(r is not None for r in rates):
            notes.append(
                f"枪口时间可用率为{_card_percent(rates[0])}，无故障订单率为{_card_percent(rates[1])}。"
            )
        else:
            notes.append("本期暂无足够数据评估运行情况。")
    if cutoff:
        notes.append(cutoff + "。")
    return clean("".join(notes))


def _priority_actions(priorities, fallback, has_anomalies, clean):
    priorities = priorities or {}
    actions = []
    for level in ("P0", "P1", "P2"):
        for row in priorities.get(level) or ():
            if not isinstance(row, dict):
                continue
            parts = [
                str(part).strip()
                for part in (row.get("spare_parts_guidance"), row.get("action"))
                if part is not None and str(part).strip()
            ]
            advice = " ".join(parts)
            if not advice:
                continue
            site_name = row.get("site_name")
            site_id = row.get("site_id")
            if site_name:
                label = f"【{clean(str(site_name))}】"
            elif site_id is not None and str(site_id).strip():
                label = f"【{clean(str(site_id), key='site_id')}】"
            else:
                label = ""
            text = f"{level} {label}{clean(advice)}"
            if text not in actions:
                actions.append(text)
            if len(actions) == 3:
                return actions
    if has_anomalies or any(bool(rows) for rows in priorities.values()):
        for line in fallback or ():
            if line is None:
                continue
            text = clean(str(line)).strip()
            if text and text not in actions:
                actions.append(text)
            if len(actions) == 3:
                break
    return actions


def build_periodic_summary_card(
    *, report_id, period_type, window_start, window_end, result, site_ids=None, export_format=None
) -> dict[str, Any]:
    result = result or {}
    overview, kpi, funnel, sites = _sections(result)
    end = (overview.get("meta") or {}).get("effective_end", result.get("effective_end"))
    actual, requested = as_datetime(end), as_datetime(window_end)
    partial_window = actual is not None and requested is not None and actual < requested
    faults = sum(len((site or {}).get("unrecovered_hardware_faults") or ()) for site in sites)
    offline = sum(len((site or {}).get("continuously_offline_devices") or ()) for site in sites)
    clean = partial(clean_periodic_text, preserve=_preserved_ids(result))

    date_range = _format_display_range(window_start, window_end)
    cutoff = _format_cutoff_note(end) if partial_window else None
    active_format = export_format if export_format in EXPORT_FORMATS else DEFAULT_EXPORT_FORMAT
    availability, order_rate = (_finite_ratio(kpi.get(k)) for k in _RATES)
    has_anomalies = (
        faults
        or offline
        or funnel.get("effective_abnormal_orders")
        or funnel.get("effective_abnormal_events")
        or any(r is not None and r < 1 for r in (availability, order_rate))
    )
    sections = result.get("sections") or {}
    quality = sections.get("quality_insights") or {}
    return {
        "report_id": report_id,
        "period_type": period_type,
        "window_start": window_start,
        "window_end": window_end,
        "effective_end": end,
        "is_partial_window": partial_window,
        "cutoff_note": cutoff,
        "site_count": len(sites),
        "ai_diagnosis_status": result.get(
            "ai_diagnosis_status", (result.get("ai_diagnosis_trace") or {}).get("status")
        ),
        "date_range": date_range,
        "site_name": _site_label(site_ids, sites, clean),
        "summary": _card_summary(overview, kpi, funnel, faults, offline, cutoff, clean),
        "metrics": {
            "gun_time_availability": _card_percent(availability),
            "fault_free_order_rate": _card_percent(order_rate),
            "unrecovered_hardware_faults": faults,
            "continuous_offline_piles": offline,
        },
        "metric_statuses": {
            "gun_time_availability": _rate_status(availability),
            "fault_free_order_rate": _rate_status(order_rate),
            "unrecovered_hardware_faults": "critical" if faults else "normal",
            "continuous_offline_piles": "critical" if offline else "normal",
        },
        "priority_actions": _priority_actions(
            overview.get("dispatch_priorities") or {},
            quality.get("next_period_priorities") or (),
            has_anomalies,
            clean,
        ),
        "report_file": {
            "title": f"充电桩场地运维可用报告（{date_range}）",
            "format": active_format,
            "url": periodic_file_url(report_id, active_format),
        },
    }


def _cell(value, key="", *, preserve=()):
    if key in _RATES or key == "fault_device_ratio":
        return _percent(value)
    if value is None:
        return "—"
    if (
        key not in PERIODIC_ID_FIELDS
        and not isinstance(value, bool)
        and isinstance(value, (float, int))
        and math.isfinite(value)
    ):
        return value
    if isinstance(value, dict):
        value = "；".join(f"{k}：{v}" for k, v in value.items())
    elif isinstance(value, list):
        value = "；".join(map(str, value))
    text = clean_periodic_text(str(value), key=key, preserve=preserve)
    return re.sub(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", text)


def _preserved_ids(result):
    return _collect_preserved_ids(
        {k: v for k, v in result.items() if k not in ("sections", "ai_diagnosis_trace")}
    )


def _tables(result, card):
    """按阅读顺序组织表；工作表编号决定同一份数据在 Excel 中的位置。"""
    cell = partial(_cell, preserve=_preserved_ids(result))

    def rows_for(records, keys):
        fields = keys.split()
        return [tuple(cell(record.get(key), key) for key in fields) for record in records]

    overview, kpi, funnel, sites = _sections(result)
    sections = result.get("sections", {})
    status = card["ai_diagnosis_status"]
    meta = [
        ("报告编号", cell(card["report_id"])),
        ("请求开始", cell(card["window_start"])),
        ("请求结束（不含）", cell(card["window_end"])),
        ("统计截至", cell(card["effective_end"])),
        ("场站数", card["site_count"]),
        ("AI 归因状态", cell(status)),
    ]
    for key, label in (("rule_version", "统计规则版本"), ("generated_at", "生成时间")):
        value = overview.get("meta", {}).get(key, result.get(key))
        if value is not None:
            meta.append((label, cell(value)))
    banner = overview.get("status_banner")
    if not banner and status != "completed":
        banner = f"AI 归因未执行或未完成：{_STATUS.get(status, status or '状态未知')}；展示只读基线。"
    if banner:
        meta.append(("状态提示", cell(banner)))
    if reason := result.get("ai_diagnosis_trace", {}).get("degradation_reason"):
        meta.append(("降级原因", cell(reason)))
    yield 0, "一、整体运营大盘与行动分级（运营概览）", ("报告信息", "内容"), meta
    summary = overview.get("plain_summary_lines", [])
    if summary:
        yield 0, "三句话看本期运营", ("说明",), [(cell(line),) for line in summary]
    if (brief := overview.get("global_summary")) and not (
        summary and brief in ("".join(summary), "\n".join(summary))
    ):
        yield 0, "周期摘要", ("说明",), [(cell(brief),)]
    board = [(label, cell(kpi.get(k), k)) for k, label in _KPI.items()]
    board.append(
        (
            "不可用枪秒（直观换算）",
            cell(
                overview.get("unavailable_gun_seconds_display")
                or format_duration_human(kpi.get("unavailable_gun_seconds"))
            ),
        )
    )
    board.append(
        (
            "待处置故障与离线项",
            card["metrics"]["unrecovered_hardware_faults"] + card["metrics"]["continuous_offline_piles"],
        )
    )
    yield 0, "指标看板", ("指标", "结果"), board
    if notes := overview.get("kpi_explanations"):
        yield 0, "怎么看这些指标", ("说明",), [(cell(line),) for line in notes]
    yield 0, "去噪漏斗", ("环节", "数量"), [(label, cell(funnel.get(k))) for k, label in _FUNNEL.items()]
    if "dispatch_priorities" in overview:
        dispatch = []
        for level in ("P0", "P1", "P2"):
            rows = rows_for(
                overview["dispatch_priorities"].get(level, []),
                "site_id site_name reason spare_parts_guidance action",
            )
            dispatch.extend((level, *row) for row in rows or [("—", "—", "本期无此级别派单。", "—", "—")])
        yield (
            0,
            "本期紧急派单分级清单",
            ("优先级", "场站 ID", "场站", "原因", "备件提示", "现场行动"),
            dispatch,
        )

    yield (
        2,
        "二、重点异常场站运维实况（场站运营明细）",
        (
            "场站 ID",
            "场站",
            "派单级别",
            "有效订单",
            "有效异常单",
            "时间可用率",
            "无故障订单率",
            "场站一分钟诊断",
        ),
        rows_for(
            sites,
            "site_id site_name dispatch_level total_valid_orders effective_abnormal_orders "
            "device_time_availability true_fault_free_order_rate site_summary",
        ),
    )

    faults, offline = [], []
    for site in sites:
        loc = {"site_id": site.get("site_id"), "site_name": site.get("site_name")}
        for row in site.get("unrecovered_hardware_faults", []):
            faults.append(
                {
                    **row,
                    **loc,
                    "diagnosis_note": "；".join(
                        dict.fromkeys(
                            part for part in (row.get("diagnosis_note"), row.get("ops_action")) if part
                        )
                    )
                    or None,
                    "error_code_display": row.get("error_code_display")
                    or format_fault_label(row.get("error_code"), protocol=row.get("protocol")),
                }
            )
        for row in site.get("continuously_offline_devices", []):
            offline.append(
                {
                    **row,
                    **loc,
                    "offline_duration_display": row.get("offline_duration_display")
                    or format_duration_human(row.get("offline_seconds")),
                }
            )
    yield (
        3,
        "未恢复硬件故障",
        (
            "场站 ID",
            "场站",
            "桩 ID",
            "桩号",
            "枪 ID",
            "枪号",
            "故障名称与原代码",
            "发生时间",
            "分类",
            "原因",
            "备件提示",
            "诊断与实操建议",
        ),
        rows_for(
            faults,
            "site_id site_name device_id device_code child_device_id child_device_code error_code_display "
            "fault_time category_label error_reason spare_parts_tag diagnosis_note",
        ),
    )
    yield (
        3,
        "持续离线设备",
        ("场站 ID", "场站", "桩 ID", "桩号", "规格", "协议", "离线时间", "失联秒数", "失联时长"),
        rows_for(
            offline,
            "site_id site_name device_id device_code spec protocol offline_time "
            "offline_seconds offline_duration_display",
        ),
    )

    causes = sections.get("root_cause_distribution", {}).get("categories", [])
    yield (
        1,
        "三、深度诊断：根因分布与亚健康预警",
        ("类别", "事件数", "波及异常单", "事件占比（%）", "说明", "证据链"),
        rows_for(causes, "label event_count affected_abnormal_orders percentage summary evidence_chain"),
    )
    if samples := result.get("abnormal_order_samples"):
        rows = []
        for record in samples:
            label = format_order_stop_label(
                record.get("stopped_reason_code"),
                content=record.get("stopped_reason_content"),
                protocol=record.get("protocol"),
            )
            rows.append({**record, "stop_label": label})
        yield (
            1,
            "异常订单样本",
            ("订单号", "场站 ID", "设备 ID", "枪 ID", "停机原因（原记录）", "停机码译名"),
            rows_for(rows, "order_no site_id device_id child_device_id stopped_reason_content stop_label"),
        )

    quality = sections.get("quality_insights", {})
    warnings = (
        {
            **row,
            "risk_pattern_label": row.get("risk_pattern_label") or row.get("risk_pattern"),
            "top_error_codes_display": row.get("top_error_codes_display") or row.get("top_error_codes"),
        }
        for row in quality.get("sub_health_warnings", result.get("sub_health_candidates", []))
    )
    yield (
        1,
        "亚健康设备预警",
        ("场站 ID", "场站", "设备 ID", "桩号", "异常表现", "故障触发", "离线重连", "高频故障", "预防建议"),
        rows_for(
            warnings,
            "site_id site_name device_id device_code risk_pattern_label fault_trigger_count "
            "offline_reconnect_count top_error_codes_display advice",
        ),
    )
    stability = quality.get("stability_assessment", {})
    slices = stability.get("slices", result.get("stability_slices", {}))
    yield (
        1,
        "四、设备资产质量与批次稳定性复盘",
        ("维度", "属性", "运营桩", "故障桩", "离线桩", "故障次数", "未恢复", "离线次数", "故障桩占比"),
        rows_for(
            (dict(r, dimension=_DIMS[k]) for k in _DIMS for r in slices.get(k, [])),
            "dimension attribute_value total_operational_devices affected_fault_devices "
            "affected_offline_devices "
            "fault_event_count unrecovered_fault_count offline_event_count fault_device_ratio",
        ),
    )

    governance = list(stability.get("ledger_governance") or ())
    governance_seen = set(governance)
    observations = [line for line in (stability.get("insights") or ()) if line not in governance_seen]
    for name, lines in (
        ("台账健康度与治理建议", governance),
        ("稳定性观察", observations),
        ("下一周期优先建议", quality.get("next_period_priorities")),
    ):
        if lines:
            yield 1, name, ("说明",), [(cell(line),) for line in lines]


def _docx(title, tables):
    doc = Document()
    page = doc.sections[0]
    page.orientation = WD_ORIENT.LANDSCAPE
    page.page_width, page.page_height = Cm(29.7), Cm(21)
    page.left_margin = page.right_margin = Cm(1.8)
    doc.add_heading(title, 0)
    for _, heading, headers, rows in tables:
        doc.add_heading(heading, 1 if "、" in heading[:2] else 2)
        if not rows:
            doc.add_paragraph("本期无记录。")
            continue
        if headers == ("说明",):
            for (line,) in rows:
                doc.add_paragraph(str(line))
            continue
        table = doc.add_table(rows=0, cols=len(headers))
        table.style = "Light Shading Accent 1"
        for values in (headers, *rows):
            for cell, value in zip(table.add_row().cells, values, strict=True):
                cell.text = str(value)
    doc.add_paragraph(_READONLY_DISCLAIMER)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _pdf(title, tables):
    font = "STSong-Light"
    if font not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(UnicodeCIDFont(font))
    buf = BytesIO()
    margin = 1.4 * cm
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        title=title,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=margin,
        bottomMargin=margin,
    )
    ink = colors.HexColor("#183652")
    body = ParagraphStyle("正文", fontName=font, fontSize=9, leading=13, wordWrap="CJK")
    header = ParagraphStyle("表头", parent=body, textColor=colors.white)
    heading = ParagraphStyle(
        "节",
        parent=body,
        fontSize=13,
        leading=18,
        spaceBefore=10,
        spaceAfter=4,
        textColor=ink,
        keepWithNext=True,
    )
    chapter = ParagraphStyle("章", parent=heading, fontSize=16, leading=21)
    cover = ParagraphStyle("标题", parent=chapter, fontSize=21, leading=27, spaceAfter=6)
    note = ParagraphStyle("附注", parent=body, spaceBefore=10)

    def paragraph(value, style):
        return Paragraph(escape(str(value)), style)

    story = [paragraph(title, cover)]
    for _, name, headers, rows in tables:
        story.append(paragraph(name, chapter if "、" in name[:2] else heading))
        if not rows:
            story.append(paragraph("本期无记录。", body))
            continue
        values = [headers, *rows]
        # 给编号和叙述列更多空间，但不让一条长诊断挤掉其余列。
        weights = [
            max(30, min(110, max(pdfmetrics.stringWidth(str(v)[:60], font, 9) for v in col) + 8))
            for col in zip(*values, strict=True)
        ]
        total = sum(weights)
        story.append(
            LongTable(
                [[paragraph(v, header if i == 0 else body) for v in row] for i, row in enumerate(values)],
                colWidths=[f"{100 * w / total}%" for w in weights],
                repeatRows=1,
                splitInRow=1,
                style=[
                    ("BACKGROUND", (0, 0), (-1, 0), ink),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#EEF3F7")]),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ],
            )
        )
    story.append(paragraph(_READONLY_DISCLAIMER, note))
    doc.build(story)
    return buf.getvalue()


_XML = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006"
_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml."
_STYLES = f"""<styleSheet xmlns="{_XML}">
<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>
<font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Calibri"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill>
<fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FF183652"/>
<bgColor indexed="64"/></patternFill></fill></fills>
<borders count="2"><border/><border><left style="thin"/><right style="thin"/><top style="thin"/>
<bottom style="thin"/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0"
 applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
<xf numFmtId="49" fontId="0" fillId="0" borderId="1" xfId="0"
 applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
<xf numFmtId="49" fontId="1" fillId="2" borderId="1" xfId="0"
 applyFont="1" applyFill="1" applyBorder="1" applyNumberFormat="1" applyAlignment="1">
<alignment vertical="center" wrapText="1"/></xf></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>"""


def _sheet(rows):
    root = ET.Element("worksheet", xmlns=_XML)
    view = ET.SubElement(ET.SubElement(root, "sheetViews"), "sheetView", workbookViewId="0")
    ET.SubElement(view, "pane", ySplit="1", topLeftCell="A2", activePane="bottomLeft", state="frozen")
    cols = ET.SubElement(root, "cols")
    for i in range(max(len(row) for _, row in rows)):
        width = min(72, max(16, max((len(str(row[i])) * 2 + 3 for _, row in rows if len(row) > i))))
        ET.SubElement(cols, "col", min=str(i + 1), max=str(i + 1), width=str(width), customWidth="1")
    data = ET.SubElement(root, "sheetData")
    for n, (header, values) in enumerate(rows, 1):
        row = ET.SubElement(data, "row", r=str(n))
        for i, value in enumerate(values):
            ref = f"{chr(65 + i)}{n}"
            if not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value):
                ET.SubElement(ET.SubElement(row, "c", r=ref, s="0"), "v").text = str(value)
            else:
                cell = ET.SubElement(row, "c", r=ref, t="inlineStr", s="2" if header else "1")
                ET.SubElement(ET.SubElement(cell, "is"), "t", {"xml:space": "preserve"}).text = str(value)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _xlsx(title, tables):
    tabs = [[] for _ in _TABS]
    for i, heading, headers, rows in tables:
        if i == 0 or tabs[i] or i == 3:
            tabs[i].append((True, (title if not tabs[i] and i == 0 else heading,)))
        tabs[i].append((True, headers))
        tabs[i].extend((False, row) for row in rows or [("本期无记录。",)])
    tabs[0].append((False, (_READONLY_DISCLAIMER,)))
    wb = ET.Element("workbook", {"xmlns": _XML, "xmlns:r": _REL})
    ET.SubElement(ET.SubElement(wb, "bookViews"), "workbookView")
    sheets = ET.SubElement(wb, "sheets")
    types = ET.Element("Types", xmlns=f"{_PACKAGE}/content-types")
    ET.SubElement(
        types,
        "Default",
        Extension="rels",
        ContentType="application/vnd.openxmlformats-package.relationships+xml",
    )
    rels = ET.Element("Relationships", xmlns=f"{_PACKAGE}/relationships")
    buf = BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as z:

        def part(path, suffix, data):
            ET.SubElement(types, "Override", PartName="/xl/" + path, ContentType=_TYPE + suffix + "+xml")
            z.writestr("xl/" + path, data)

        for i, (name, rows) in enumerate(zip(_TABS, tabs, strict=True), 1):
            path, rid = f"worksheets/sheet{i}.xml", f"rId{i}"
            ET.SubElement(sheets, "sheet", {"name": name, "sheetId": str(i), "r:id": rid})
            ET.SubElement(rels, "Relationship", Id=rid, Target=path, Type=f"{_REL}/worksheet")
            part(path, "worksheet", _sheet(rows))
        ET.SubElement(rels, "Relationship", Id="styles", Target="styles.xml", Type=f"{_REL}/styles")
        part("styles.xml", "styles", _STYLES)
        part("workbook.xml", "sheet.main", ET.tostring(wb, encoding="utf-8"))
        z.writestr("xl/_rels/workbook.xml.rels", ET.tostring(rels))
        z.writestr("[Content_Types].xml", ET.tostring(types))
        root = ET.Element("Relationships", xmlns=f"{_PACKAGE}/relationships")
        ET.SubElement(
            root, "Relationship", Id="rId1", Target="xl/workbook.xml", Type=f"{_REL}/officeDocument"
        )
        z.writestr("_rels/.rels", ET.tostring(root))
    return buf.getvalue()


def render_periodic_availability_report(
    *, report_id, period_type, window_start, window_end, result, fmt="docx"
) -> tuple[str, str, bytes]:
    if fmt not in EXPORT_FORMATS:
        raise ValueError("unsupported export format")
    card = build_periodic_summary_card(
        report_id=report_id,
        period_type=period_type,
        window_start=window_start,
        window_end=window_end,
        result=result,
    )
    label = {"weekly": "周报", "monthly": "月报", "daily": "日报"}.get(period_type, "周期报告")
    title = f"运维可用{label} {card['date_range']}"
    if card["cutoff_note"]:
        title += f"（{card['cutoff_note']}）"
    title = _cell(title)
    safe = re.sub(r"[^\w.（）+ -]", "-", title)[:174]
    tables = _tables(result, card)
    if fmt == "pdf":
        return f"{safe}.pdf", PDF_CONTENT_TYPE, _pdf(title, tables)
    if fmt == "xlsx":
        return f"{safe}.xlsx", XLSX_CONTENT_TYPE, _xlsx(title, tables)
    return f"{safe}.docx", DOCX_CONTENT_TYPE, _docx(title, tables)
