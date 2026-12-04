"""把冻结的周期报告投影为摘要卡、Word、Excel 与 PDF 文件，不重新计算归因。"""

from __future__ import annotations

import math
import re
from functools import partial
from io import BytesIO
from itertools import chain
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from reportlab import rl_config
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFError, TTFont
from reportlab.platypus import CondPageBreak, LongTable, Paragraph, SimpleDocTemplate, Table

from aiops_diagnostics.common.scalar_rules import as_datetime
from aiops_diagnostics.operator.periodic_availability import (
    PERIODIC_ID_FIELDS,
    clean_periodic_data,
    clean_periodic_text,
)
from aiops_diagnostics.operator.periodic_availability_attribution import _collect_preserved_ids
from aiops_diagnostics.operator.periodic_availability_report import (
    _BANNERS,
    _DEGRADED,
    _DIMS,
    _FUNNEL,
    _KPI,
    _PERIOD,
    _STATUS,
    _TITLE,
    _board_rows,
    _dispatch_rows,
    _format_compact_duration,
    _format_display_datetime,
    _format_display_range,
    _funnel_rows,
    _percent,
    _percent_points,
    _reader_note,
    _reading_blocks,
    _subtitle,
    _warning,
)
from aiops_diagnostics.operator.periodic_fault_dictionary import (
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
        text = " ".join(clean(_reader_note(brief)).split())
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
            notes.append(f"枪口时间可用率为{_percent(rates[0])}，无故障订单率为{_percent(rates[1])}。")
        else:
            notes.append("本期暂无足够数据评估运行情况。")
    if cutoff:
        notes.append(cutoff + "。")
    return clean("".join(notes))


def _priority_actions(priorities, fallback, has_anomalies, clean):
    priorities = priorities or {}
    actions = []
    for level, row in _dispatch_rows(priorities):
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
        text = f"{level} {label}{clean(_reader_note(advice))}"
        if text not in actions:
            actions.append(text)
        if len(actions) == 3:
            return actions
    if has_anomalies or any(bool(rows) for rows in priorities.values()):
        for line in fallback or ():
            if line is None:
                continue
            text = clean(_reader_note(str(line))).strip()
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
    cutoff = f"统计截至 {_format_display_datetime(end)}" if partial_window else None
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
            "gun_time_availability": _percent(availability),
            "fault_free_order_rate": _percent(order_rate),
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
    if key in ("fault_time", "offline_time", "generated_at"):
        return _format_display_datetime(value)
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return "—"
    if key == "percentage":
        return _percent_points(value)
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
    return _xml_text(text)


def _xml_text(value):
    return re.sub(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", str(value))


def _preserved_ids(result):
    return _collect_preserved_ids(
        {k: v for k, v in result.items() if k not in ("sections", "ai_diagnosis_trace")}
    )


def _export_quality(result):
    quality = dict((result.get("sections") or {}).get("quality_insights") or {})
    if quality.get("sub_health_warnings") is None:
        raw = result.get("full_sub_health_candidates", result.get("sub_health_candidates")) or ()
        protocols = {
            str(s.get("site_id")): s.get("device_protocols") or {} for s in result.get("sites") or ()
        }
        quality["sub_health_warnings"] = [
            _warning(r, protocols.get(str(r.get("site_id")), {}).get(str(r.get("device_id"))), None)
            for r in raw
        ]
    if (quality.get("stability_assessment") or {}).get("slices") is None:
        quality["stability_assessment"] = dict(
            quality.get("stability_assessment") or {},
            slices=result.get("full_stability_slices", result.get("stability_slices")) or {},
        )
    return quality


def _ledger_tables(result, card):
    """按阅读顺序组织表；工作表编号决定同一份数据在 Excel 中的位置。"""
    cell = partial(_cell, preserve=_preserved_ids(result))

    def rows_for(records, keys):
        fields = keys.split()
        return [tuple(cell(record.get(key), key) for key in fields) for record in records]

    overview, kpi, funnel, sites = _sections(result)
    sections = result.get("sections") or {}
    status = result.get("ai_diagnosis_status") or (result.get("ai_diagnosis_trace") or {}).get("status")
    meta = [
        ("报告编号", cell(card["report_id"])),
        ("请求开始", _format_display_datetime(card["window_start"])),
        ("请求结束（不含）", _format_display_datetime(card["window_end"])),
        ("统计截至", _format_display_datetime(card["effective_end"])),
        ("场站数", card["site_count"]),
        ("AI 归因状态", cell(f"{_STATUS.get(status, '状态未知')}（{status}）" if status else None)),
    ]
    overview_meta = overview.get("meta") or {}
    for key, label in (("rule_version", "统计规则版本"), ("generated_at", "生成时间")):
        value = overview_meta.get(key, result.get(key))
        if value is not None:
            meta.append((label, cell(value, key)))
    meta.append(("状态提示", _BANNERS.get(status, _DEGRADED)))
    if reason := (result.get("ai_diagnosis_trace") or {}).get("degradation_reason"):
        meta.append(("降级原因", cell(reason)))
    chapter = "一、整体运营大盘与行动分级（运营概览）"
    yield 0, chapter, ("报告信息", "内容"), meta
    summary = overview.get("plain_summary_lines", [])
    if summary:
        yield 0, "本期运营全景", ("说明",), [(cell(line),) for line in summary]
    if (brief := overview.get("global_summary")) and not (
        summary and brief in ("".join(summary), "\n".join(summary))
    ):
        yield 0, "周期摘要", ("说明",), [(cell(brief),)]
    board = [(label, cell(value)) for label, value in _board_rows(kpi)]
    board.append(("不可用枪秒", cell(kpi.get("unavailable_gun_seconds"))))
    board.append(
        (
            "待处置故障与离线项",
            card["metrics"]["unrecovered_hardware_faults"] + card["metrics"]["continuous_offline_piles"],
        )
    )
    stages = [(label, cell(value)) for label, value in _funnel_rows(funnel)]
    yield 0, "指标看板", ("指标", "结果"), board
    yield 0, "去噪漏斗", ("环节", "数量"), stages
    if notes := overview.get("kpi_explanations"):
        yield 0, "经营指标解读", ("说明",), [(cell(line),) for line in notes]
    if "dispatch_priorities" in overview:
        dispatch_map = overview.get("dispatch_priorities") or {}
        dispatch = []
        for level in ("P0", "P1", "P2"):
            rows = rows_for(
                dispatch_map.get(level) or (),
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
            "运营桩数",
            "运营枪数",
            "场站一分钟诊断",
        ),
        rows_for(
            sites,
            "site_id site_name dispatch_level total_valid_orders effective_abnormal_orders "
            "device_time_availability true_fault_free_order_rate total_operational_devices "
            "total_operational_guns site_summary",
        ),
    )

    faults, offline = [], []
    for site in sites:
        site = site or {}
        loc = {"site_id": site.get("site_id"), "site_name": site.get("site_name")}
        for row in site.get("unrecovered_hardware_faults") or ():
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
        for row in site.get("continuously_offline_devices") or ():
            offline.append(
                {
                    **row,
                    **loc,
                    "offline_duration_display": _format_compact_duration(row.get("offline_seconds")),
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

    causes = (sections.get("root_cause_distribution") or {}).get("categories") or []
    cause_title = "三、深度诊断：根因分布与亚健康预警"
    yield (
        1,
        cause_title,
        ("类别", "事件数", "波及异常单", "事件占比", "说明", "证据链"),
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

    quality = _export_quality(result)
    warnings = quality["sub_health_warnings"]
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
    stability = quality["stability_assessment"]
    slices = stability["slices"]
    yield (
        1,
        "四、设备资产质量与批次稳定性复盘",
        ("维度", "属性", "运营桩", "故障桩", "离线桩", "故障次数", "未恢复", "离线次数", "故障桩占比"),
        rows_for(
            (dict(r, dimension=_DIMS[k]) for k in _DIMS for r in (slices.get(k) or ())),
            "dimension attribute_value total_operational_devices affected_fault_devices "
            "affected_offline_devices "
            "fault_event_count unrecovered_fault_count offline_event_count fault_device_ratio",
        ),
    )

    governance = list(stability.get("ledger_governance") or ())
    priorities = quality.get("next_period_priorities") or []
    seen = set(governance) | set(priorities)
    observations = [line for line in (stability.get("insights") or ()) if line not in seen]
    for name, lines in (
        ("台账健康度与治理建议", governance),
        ("稳定性观察", observations),
        ("下一周期优先建议", [line for line in priorities if line not in governance] or priorities),
    ):
        if lines:
            yield 1, name, ("说明",), [(cell(line),) for line in lines]


_KPI_CARDS = (
    ("gun_time_availability", "运营枪时可用率"),
    ("fault_free_order_rate", "真实无故障订单率"),
    ("unrecovered_hardware_faults", "未恢复硬件故障"),
    ("continuous_offline_piles", "持续离线桩数"),
)
_STATUS_COLOR = {"normal": "16A34A", "warning": "D97706", "critical": "DC2626", "unknown": "64748B"}
_BADGES = {"P0": ("FEE2E2", "991B1B"), "P1": ("FEF3C7", "92400E"), "P2": ("DBEAFE", "1E40AF")}
_NAVY, _HEAD, _INK, _STRIPE = "0F2942", "1E3A5F", "1E293B", "F8FAFC"


def _print_grid(headers, rows):
    # 编号列留足一行的宽度；说明与行动列承担长文本。
    weights = {
        "优先级": 42,
        "排名": 48,
        "场站一分钟诊断": 210,
        "场站名称": 120,
        "核心问题现象（客观事实）": 170,
        "备件/工具提示": 110,
        "第一步现场行动": 200,
        "桩编码": 128,
        "枪编号": 128,
        "故障原因（含原码）": 128,
        "首次发生时间": 94,
        "一线实操建议": 185,
        "设备桩编码": 145,
        "预防性排查建议": 170,
        "高频故障原因（已翻译）": 145,
        "归因分类": 120,
        "事件数": 52,
        "波及异常单": 70,
        "说明": 160,
        "证据链": 200,
        "故障触发": 62,
        "离线重连": 62,
        "订单号": 170,
        "停机原因": 170,
        "关联场站": 145,
        "关联设备": 145,
        "关联枪口": 145,
        "数量": 200,
    }
    widths = [weights.get(h, 85) for h in headers]
    total = sum(widths)
    data = [[_xml_text(v) if v is not None else "—" for v in row] for row in rows]
    return headers, data, [w / total for w in widths]


def _word_element(parent, tag, **attrs):
    child = OxmlElement("w:" + tag)
    for name, value in attrs.items():
        child.set(qn("w:" + name), value)
    order_before = {
        "tblBorders": ("w:tblLayout", "w:tblCellMar", "w:tblLook"),
        "tblCellMar": ("w:tblLook",),
        "tcBorders": ("w:shd",),
        "pBdr": ("w:shd", "w:ind"),
        "shd": ("w:ind",),
    }
    if tag in order_before:
        parent.insert_element_before(child, *order_before[tag])
    else:
        parent.append(child)
    return child


def _docx(title, subtitle, card, tables):
    doc = Document()
    page = doc.sections[0]
    page.orientation = WD_ORIENT.LANDSCAPE
    page.page_width, page.page_height = Cm(29.7), Cm(21)
    page.left_margin = page.right_margin = Cm(1.5)
    page.top_margin = page.bottom_margin = Cm(1.35)
    for name, size, color in (
        ("Normal", 10, _INK),
        ("Title", 25, _NAVY),
        ("Heading 1", 17, _NAVY),
        ("Heading 2", 12, _HEAD),
    ):
        style = doc.styles[name]
        style.font.name, style.font.size = "Microsoft YaHei", Pt(size)
        fonts = style.element.get_or_add_rPr().rFonts
        for attr in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme"):
            fonts.attrib.pop(qn("w:" + attr), None)
        for attr in ("ascii", "hAnsi", "eastAsia"):
            fonts.set(qn("w:" + attr), "Microsoft YaHei")
        style.font.color.rgb = RGBColor.from_string(color)
    for value, style_name in ((title, "Title"), (subtitle, "Normal")):
        p = doc.add_paragraph(style=style_name)
        _word_element(p._p.get_or_add_pPr(), "shd", fill=_NAVY)
        p.paragraph_format.left_indent = Cm(0.25)
        p.paragraph_format.space_after = Pt(0)
        p.paragraph_format.keep_with_next = True
        p.add_run(value).font.color.rgb = RGBColor.from_string("FFFFFF")

    def grid(widths):
        table = doc.add_table(rows=0, cols=len(widths))
        table.autofit = False
        for column, fraction in zip(table.columns, widths, strict=True):
            column.width = int((page.page_width - page.left_margin - page.right_margin) * fraction)
        props = table._tbl.tblPr
        margins = _word_element(props, "tblCellMar")
        for edge in ("top", "left", "bottom", "right"):
            _word_element(margins, edge, w="65" if edge in ("top", "bottom") else "115", type="dxa")
        borders = _word_element(props, "tblBorders")
        for edge in ("bottom", "insideH"):
            _word_element(borders, edge, val="single", color="CBD5E1", sz="4")
        return table

    def fill(cell, value, bg, fg, size=9, bold=False):
        _word_element(cell._tc.get_or_add_tcPr(), "shd", fill=bg, val="clear")
        p = cell.paragraphs[0]
        p.paragraph_format.space_after = Pt(0)
        first, sep, identifier = str(value).partition("\nID: ")
        r = p.add_run(first)
        if sep:
            trace = p.add_run("\nID: " + identifier)
            trace.font.size, trace.font.color.rgb = Pt(8), RGBColor.from_string("64748B")
        r.font.color.rgb, r.font.size, r.bold = RGBColor.from_string(fg), Pt(size), bold
        return p

    kpis = grid([0.25] * 4)
    for cell, (key, label) in zip(kpis.add_row().cells, _KPI_CARDS, strict=True):
        p = fill(cell, card["metrics"][key], _STRIPE, _NAVY, 20, True)
        p.add_run("\n" + label).font.size = Pt(10)
        border = _word_element(cell._tc.get_or_add_tcPr(), "tcBorders")
        _word_element(border, "top", val="single", sz="24", color=_STATUS_COLOR[card["metric_statuses"][key]])
    for heading, headers, rows in tables:
        heading = _xml_text(heading)
        if heading:
            h = doc.add_heading(heading, 1 if "、" in heading[:2] else 2)
            if heading.startswith("【"):
                _word_element(h._p.get_or_add_pPr(), "shd", fill="DCEAF5")
        if not headers:
            for line in rows:
                line = _xml_text(line)
                p = doc.add_paragraph()
                lead, separator, body = line.partition("】") if line.startswith("【") else ("", "", line)
                if separator:
                    p.add_run(lead + separator).bold = True
                p.add_run(body)
                p.paragraph_format.line_spacing = 1.4
                p.paragraph_format.space_after = Pt(5)
                if not heading or heading.startswith("一、"):
                    p.paragraph_format.left_indent = Cm(0.3)
                    border = _word_element(p._p.get_or_add_pPr(), "pBdr")
                    _word_element(border, "left", val="single", sz="15", space="6", color="CBD5E1")
            continue
        labels, data, widths = _print_grid(headers, rows)
        table = grid(widths)
        for i, values in enumerate([labels, *data]):
            row = table.add_row()
            if not i:
                _word_element(row._tr.get_or_add_trPr(), "tblHeader", val="true")
            for label, cell, value in zip(labels, row.cells, values, strict=True):
                bg, fg = (_HEAD, "FFFFFF") if not i else (_STRIPE if i % 2 == 0 else "FFFFFF", _INK)
                if i and label in ("优先级", "派单级别") and value in _BADGES:
                    bg, fg = _BADGES[value]
                p = fill(cell, value, bg, fg, bold=not i)
                if not i:
                    p.paragraph_format.keep_with_next = True
    footer = page.footer.paragraphs[0]
    footer.text = title + "  |  只读报告  |  第 "
    _word_element(footer._p, "fldSimple", instr="PAGE")
    footer.add_run(" 页")
    doc.add_paragraph(_READONLY_DISCLAIMER)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _pdf_font():
    # 优先使用宿主已授权嵌入的微软雅黑；无字体的边缘节点仍可独立生成中文 PDF。
    name = "MicrosoftYaHei"
    if name in pdfmetrics.getRegisteredFontNames():
        return name
    for directory in rl_config.TTFSearchPath:
        regular = Path(directory) / "msyh.ttc"
        if regular.is_file():
            try:
                pdfmetrics.registerFont(TTFont(name, str(regular)))
            except TTFError:
                continue
            bold = regular.with_name("msyhbd.ttc")
            bold_name = name
            if bold.is_file():
                try:
                    pdfmetrics.registerFont(TTFont(name + "-Bold", str(bold)))
                    bold_name = name + "-Bold"
                except TTFError:
                    pass
            pdfmetrics.registerFontFamily(name, normal=name, bold=bold_name)
            return name
    fallback = "STSong-Light"
    if fallback not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(UnicodeCIDFont(fallback))
    return fallback


def _pdf(title, subtitle, card, tables):
    font = _pdf_font()
    buf = BytesIO()
    page_width, page_height = landscape(A4)
    margin = 1.3 * cm
    doc = SimpleDocTemplate(
        buf,
        pagesize=(page_width, page_height),
        title=title,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=margin,
        bottomMargin=margin,
    )
    width = doc.width - 12  # Platypus 默认正文框左右各有 6pt 留白。

    def color(hexcode):
        return colors.HexColor("#" + hexcode)

    body = ParagraphStyle(
        "正文", fontName=font, fontSize=9, leading=13, textColor=color(_INK), wordWrap="CJK"
    )

    def style(name, **kwargs):
        return ParagraphStyle(name, parent=body, **kwargs)

    header = style("表头", textColor=colors.white)
    heading = style(
        "小节",
        fontSize=12.5,
        leading=16,
        textColor=color(_HEAD),
        spaceBefore=5,
        spaceAfter=3,
        keepWithNext=True,
    )
    chapter = ParagraphStyle("章", parent=heading, fontSize=15, leading=19, spaceBefore=8)

    def para(value, s=body):
        return Paragraph(escape(str(value)).replace("\n", "<br/>"), s)

    banner = Table(
        [
            [
                [
                    para(title, style("标题", fontSize=21, leading=26, textColor=colors.white)),
                    para(subtitle, style("副标题", textColor=color("D6E5F3"), fontSize=10, leading=14)),
                ]
            ]
        ],
        colWidths=[width],
        style=[
            ("BACKGROUND", (0, 0), (-1, -1), color(_NAVY)),
            ("LEFTPADDING", (0, 0), (-1, -1), 12),
            ("TOPPADDING", (0, 0), (-1, -1), 7),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ],
    )
    kpi_style = style("指标值", fontSize=20, leading=25, textColor=color(_NAVY))
    strip = Table(
        [[[para(card["metrics"][key], kpi_style), para(label)] for key, label in _KPI_CARDS]],
        colWidths=[width / 4] * 4,
        spaceBefore=4,
        style=[
            ("BACKGROUND", (0, 0), (-1, -1), color(_STRIPE)),
            ("INNERGRID", (0, 0), (-1, -1), 3, colors.white),
            ("LEFTPADDING", (0, 0), (-1, -1), 10),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            *(
                ("LINEABOVE", (i, 0), (i, 0), 3, color(_STATUS_COLOR[card["metric_statuses"][k]]))
                for i, (k, _) in enumerate(_KPI_CARDS)
            ),
        ],
    )

    class SummaryParagraph(Paragraph):
        def draw(self):
            self.canv.saveState()
            self.canv.setStrokeColor(color("CBD5E1"))
            self.canv.setLineWidth(2)
            self.canv.line(1, 0, 1, self.height)
            self.canv.restoreState()
            super().draw()

    story = [banner, strip]
    prose = style("段落", fontSize=10, leading=16, spaceAfter=6)
    summary = ParagraphStyle("摘要", parent=prose, leftIndent=9, spaceBefore=3)
    station_header = ParagraphStyle(
        "站名", parent=heading, backColor=color("DCEAF5"), borderPadding=4, spaceBefore=9, spaceAfter=7
    )
    for name, headers, rows in tables:
        caption = para(
            name, station_header if name.startswith("【") else chapter if "、" in name[:2] else heading
        )
        if not headers:
            if name:
                story.append(caption)
            for line in rows:
                lead, sep, content = line.partition("】") if line.startswith("【") else ("", "", line)
                markup = (
                    f'<b><font color="#0F2942">{escape(lead + sep)}</font></b>' if sep else ""
                ) + escape(content)
                if not name or name.startswith("一、"):
                    story.append(SummaryParagraph(markup, summary))
                else:
                    story.append(Paragraph(markup, prose))
            continue
        labels, data, widths = _print_grid(headers, rows)
        styles = [
            ("BACKGROUND", (0, 0), (-1, 0), color(_HEAD)),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, color(_STRIPE)]),
            ("LINEBELOW", (0, 0), (-1, -1), 0.4, color("E2E8F0")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 3.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ]
        cells = [[para(h, header) for h in labels]]
        for n, row in enumerate(data, 1):
            line = []
            for i, (label, value) in enumerate(zip(labels, row, strict=True)):
                s = body
                if label in ("优先级", "派单级别") and value in _BADGES:
                    bg, fg = _BADGES[value]
                    styles.append(("BACKGROUND", (i, n), (i, n), color(bg)))
                    s = style(value, textColor=color(fg))
                first, sep, identifier = value.partition("\nID: ")
                if sep:
                    line.append(
                        Paragraph(
                            escape(first)
                            + '<br/><font size="7.5" color="#64748B">ID: '
                            + escape(identifier)
                            + "</font>",
                            s,
                        )
                    )
                else:
                    line.append(para(value, s))
            cells.append(line)
        col_widths = [w * width for w in widths]
        if name:
            # 标题跟随表头与第一行，而非整表；特别长的第一行仍可跨页。
            first_rows = Table(cells[:2], colWidths=col_widths, style=styles[:8])
            start_height = min(145, first_rows.wrap(width, doc.height)[1])
            story.append(
                CondPageBreak(
                    caption.style.leading + caption.getSpaceBefore() + caption.getSpaceAfter() + start_height
                )
            )
            caption.keepWithNext = False
            story.append(caption)
        story.append(LongTable(cells, colWidths=col_widths, repeatRows=1, splitInRow=1, style=styles))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(color("CBD5E1"))
        canvas.line(margin, 28, page_width - margin, 28)
        canvas.setFont(font, 8)
        canvas.setFillColor(color("475569"))
        canvas.drawString(margin, 16, title + "  |  只读报告")
        canvas.drawRightString(page_width - margin, 16, f"第 {doc.page} 页")
        canvas.restoreState()

    story.append(para(_READONLY_DISCLAIMER))
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


_XML = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006"
_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml."
_STYLES = f"""<styleSheet xmlns="{_XML}">
<fonts count="3"><font><sz val="11"/><name val="Calibri"/></font>
<font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Calibri"/></font>
<font><b/><color rgb="FF0F2942"/><sz val="14"/><name val="Microsoft YaHei"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill>
<fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FF183652"/>
<bgColor indexed="64"/></patternFill></fill></fills>
<borders count="2"><border/><border><left style="thin"/><right style="thin"/><top style="thin"/>
<bottom style="thin"/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0"
 applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
<xf numFmtId="49" fontId="0" fillId="0" borderId="1" xfId="0"
 applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
<xf numFmtId="49" fontId="1" fillId="2" borderId="1" xfId="0"
 applyFont="1" applyFill="1" applyBorder="1" applyNumberFormat="1" applyAlignment="1">
<alignment vertical="center" wrapText="1"/></xf>
<xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>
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
    for n, (style, values) in enumerate(rows, 1):
        row = ET.SubElement(data, "row", r=str(n))
        for i, value in enumerate(values):
            ref = f"{chr(65 + i)}{n}"
            if not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value):
                ET.SubElement(ET.SubElement(row, "c", r=ref, s="0"), "v").text = str(value)
            else:
                cell = ET.SubElement(row, "c", r=ref, t="inlineStr", s=str(style))
                ET.SubElement(ET.SubElement(cell, "is"), "t", {"xml:space": "preserve"}).text = str(value)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _xlsx(title, tables):
    tabs = [[] for _ in _TABS]
    for i, heading, headers, rows in tables:
        if i == 0 or tabs[i] or i == 3:
            tabs[i].append((3, (title if not tabs[i] and i == 0 else heading,)))
        tabs[i].append((2, headers))
        tabs[i].extend((1, row) for row in rows or [("本期无记录。",)])
    tabs[0].append((1, (_READONLY_DISCLAIMER,)))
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
    label = _PERIOD.get(period_type, "周期报告")
    title = f"运维可用{label} {card['date_range']}"
    if card["cutoff_note"]:
        title += f"（{card['cutoff_note']}）"
    title = _cell(title)
    safe = re.sub(r"[^\w.（）+ -]", "-", title)[:174]
    if fmt == "xlsx":
        return f"{safe}.xlsx", XLSX_CONTENT_TYPE, _xlsx(title, _ledger_tables(result, card))
    overview, kpi, funnel, sites = _sections(result)
    meta = dict(
        overview.get("meta") or {},
        window_start=window_start,
        window_end=window_end,
        effective_end=card["effective_end"],
    )
    # 持久化的报告可能只有基线；只投影已有实测值，不补造批次或分类结果。
    quality = _export_quality(result)
    categories = ((result.get("sections") or {}).get("root_cause_distribution") or {}).get("categories")
    sections = dict(
        root_cause_distribution={"categories": categories},
        overview=dict(
            overview,
            meta=meta,
            status_banner=_BANNERS.get(result.get("ai_diagnosis_status"), _DEGRADED),
            kpi_board={k: kpi.get(k) for k in _KPI},
            noise_funnel={k: funnel.get(k) for k in _FUNNEL},
        ),
        site_operations=sites,
        quality_insights=quality,
    )
    clean = partial(clean_periodic_data, preserve=_preserved_ids(result), max_string_length=None)
    tables = _reading_blocks(clean(sections), clean(result.get("abnormal_order_samples") or []))
    record = [("报告编号", _cell(report_id)), ("统计截至", _format_display_datetime(card["effective_end"]))]
    for key, label in (("rule_version", "统计规则版本"), ("generated_at", "生成时间")):
        if value := meta.get(key, result.get(key)):
            record.append((label, _cell(value, key)))
    tables = chain(tables, [("报告信息", ("核算记录", "内容"), record)])
    subtitle = _subtitle(meta, sites, kpi)
    print_title = _TITLE
    if fmt == "pdf":
        return f"{safe}.pdf", PDF_CONTENT_TYPE, _pdf(print_title, subtitle, card, tables)
    return f"{safe}.docx", DOCX_CONTENT_TYPE, _docx(print_title, subtitle, card, tables)
