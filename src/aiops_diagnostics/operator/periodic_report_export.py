"""把冻结的周期报告投影为摘要卡、Word 报告和 Excel 台账，不重新计算归因。"""

from __future__ import annotations

import math
import re
from functools import partial
from io import BytesIO
from typing import Any
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.shared import Cm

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

EXPORT_FORMATS = ("docx", "xlsx")
DEFAULT_EXPORT_FORMAT = "docx"
XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_RATES = ("device_time_availability", "true_fault_free_order_rate")
_TABS = ("汇总看板", "归因分布与批次切片", "场站运行排行", "待处置故障与离线清单")


def _sections(result):
    sections = result.get("sections", {})
    overview = sections.get("overview", {})
    kpi = {**result, **overview.get("kpi_board", {})}
    funnel = {**result, **result.get("noise_funnel", {}), **overview.get("noise_funnel", {})}
    return overview, kpi, funnel, sections.get("site_operations", result.get("sites", []))


def build_periodic_summary_card(
    *, report_id, period_type, window_start, window_end, result
) -> dict[str, Any]:
    overview, kpi, funnel, sites = _sections(result)
    end = overview.get("meta", {}).get("effective_end", result.get("effective_end"))
    actual, requested = as_datetime(end), as_datetime(window_end)
    partial = actual is not None and requested is not None and actual < requested
    faults = sum(len(site.get("unrecovered_hardware_faults", [])) for site in sites)
    offline = sum(len(site.get("continuously_offline_devices", [])) for site in sites)
    return {
        "report_id": report_id,
        "period_type": period_type,
        "window_start": window_start,
        "window_end": window_end,
        "effective_end": end,
        "is_partial_window": partial,
        "cutoff_note": f"统计截至 {end}" if partial else None,
        "site_count": len(sites),
        "ai_diagnosis_status": result.get(
            "ai_diagnosis_status", result.get("ai_diagnosis_trace", {}).get("status")
        ),
        "metrics": {
            **{k: {"value": kpi.get(k), "display": _percent(kpi.get(k))} for k in _RATES},
            "effective_abnormal_orders": {
                "value": funnel.get("effective_abnormal_orders"),
                "total_valid_orders": kpi.get("total_valid_orders"),
            },
            "pending_action_assets": {
                "value": faults + offline,
                "unrecovered_fault_count": faults,
                "continuous_offline_count": offline,
            },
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


def _tables(result, card):
    """按 Word 阅读顺序组织表；工作表编号决定同一份数据在 Excel 中的位置。"""
    preserved = _collect_preserved_ids(
        {k: v for k, v in result.items() if k not in ("sections", "ai_diagnosis_trace")}
    )
    cell = partial(_cell, preserve=preserved)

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
    board.append(("待处置故障与离线项", card["metrics"]["pending_action_assets"]["value"]))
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
    title = f"运维可用{label} {str(window_start)[:10]} 至 {str(window_end)[:10]}"
    if card["cutoff_note"]:
        title += f"（{card['cutoff_note']}）"
    title = _cell(title)
    safe = re.sub(r"[^\w.（）+ -]", "-", title)[:174]
    tables = _tables(result, card)
    if fmt == "xlsx":
        return f"{safe}.xlsx", XLSX_CONTENT_TYPE, _xlsx(title, tables)
    return f"{safe}.docx", DOCX_CONTENT_TYPE, _docx(title, tables)
