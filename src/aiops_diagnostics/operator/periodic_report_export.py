"""把冻结的周期报告投影为摘要卡、Word 报告和 Excel 台账，不重新计算归因。"""

from __future__ import annotations

import math
import re
from io import BytesIO
from typing import Any
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.shared import Cm

from aiops_diagnostics.common.redaction import redact_text
from aiops_diagnostics.common.scalar_rules import as_datetime
from aiops_diagnostics.identity.order_identity import is_order_identifier
from aiops_diagnostics.operator.periodic_availability_report import _DIMS, _FUNNEL, _KPI, _STATUS, _percent
from aiops_diagnostics.operator.report_export import _READONLY_DISCLAIMER, DOCX_CONTENT_TYPE

EXPORT_FORMATS = ("docx", "xlsx")
DEFAULT_EXPORT_FORMAT = "docx"
XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_RATES = ("device_time_availability", "true_fault_free_order_rate")
_IDS = {"site_id", "device_id", "child_device_id", "device_code", "child_device_code", "order_no"}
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


_SECRET_ID_PREFIX = re.compile(r"^(?:sk-|ghp_|gho_|ghu_|ghs_|AIza|AKIA)", re.I)


def _cell(value, key=""):
    if key in _RATES or key == "fault_device_ratio":
        return _percent(value)
    if value is None:
        return "—"
    if (
        key not in _IDS
        and not isinstance(value, bool)
        and isinstance(value, (float, int))
        and math.isfinite(value)
    ):
        return value
    if isinstance(value, dict):
        value = "；".join(f"{k}：{v}" for k, v in value.items())
    elif isinstance(value, list):
        value = "；".join(map(str, value))
    text = str(value)
    # 具名资产/订单标识（含字母/符号前缀编号如 CD2026...、ORD-2026...、PILE.001-...）按原值保真，
    # 避免 redact_text 将内部数字段误伤为 *REDACTED；叙述/凭据/URL 仍走全量脱敏。
    if key in _IDS and is_order_identifier(text) and not _SECRET_ID_PREFIX.match(text):
        return re.sub(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", text)
    text = redact_text(re.sub(r"""https?://[^\s<>"']+""", "[URL_REDACTED]", text, flags=re.I))
    return re.sub(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", text)


def _rows(records, keys):
    fields = keys.split()
    return [tuple(_cell(record.get(key), key) for key in fields) for record in records]


def _tables(result, card):
    """按 Word 阅读顺序组织表；工作表编号决定同一份数据在 Excel 中的位置。"""
    overview, kpi, funnel, sites = _sections(result)
    sections = result.get("sections", {})
    status = card["ai_diagnosis_status"]
    meta = [
        ("报告编号", _cell(card["report_id"])),
        ("请求开始", _cell(card["window_start"])),
        ("请求结束（不含）", _cell(card["window_end"])),
        ("统计截至", _cell(card["effective_end"])),
        ("场站数", card["site_count"]),
        ("AI 归因状态", _cell(status)),
    ]
    for key, label in (("rule_version", "统计规则版本"), ("generated_at", "生成时间")):
        value = overview.get("meta", {}).get(key, result.get(key))
        if value is not None:
            meta.append((label, _cell(value)))
    if status != "completed":
        meta.append(
            (
                "基线报告",
                _cell(f"AI 归因未执行或未完成：{_STATUS.get(status, status or '状态未知')}；展示只读基线。"),
            )
        )
        reason = result.get("ai_diagnosis_trace", {}).get("degradation_reason")
        if reason:
            meta.append(("降级原因", _cell(reason)))
    if overview.get("global_summary"):
        meta.append(("周期摘要", _cell(overview["global_summary"])))
    yield 0, "一、运营概览", ("报告信息", "内容"), meta
    yield (
        0,
        "KPI 指标",
        ("指标", "结果"),
        [
            *((label, _cell(kpi.get(k), k)) for k, label in _KPI.items()),
            ("待处置故障与离线项", card["metrics"]["pending_action_assets"]["value"]),
        ],
    )
    yield 0, "去噪漏斗", ("环节", "数量"), [(label, _cell(funnel.get(k))) for k, label in _FUNNEL.items()]

    causes = sections.get("root_cause_distribution", {}).get("categories", [])
    yield (
        1,
        "二、根因分布与证据摘要",
        ("类别", "事件数", "波及异常单", "事件占比（%）", "说明", "证据链"),
        _rows(causes, "label event_count affected_abnormal_orders percentage summary evidence_chain"),
    )
    if result.get("abnormal_order_samples"):
        yield (
            1,
            "异常订单样本",
            ("订单号", "场站 ID", "设备 ID", "枪 ID", "停机原因"),
            _rows(
                result["abnormal_order_samples"],
                "order_no site_id device_id child_device_id stopped_reason_content",
            ),
        )

    yield (
        2,
        "三、分站运行",
        ("场站 ID", "场站", "有效订单", "有效异常单", "时间可用率", "无故障订单率", "站点摘要"),
        _rows(
            sites,
            "site_id site_name total_valid_orders effective_abnormal_orders device_time_availability "
            "true_fault_free_order_rate site_summary",
        ),
    )

    for key, title, headers, fields in (
        (
            "unrecovered_hardware_faults",
            "未恢复硬件故障",
            ("场站 ID", "桩 ID", "桩号", "枪 ID", "枪号", "故障码", "发生时间", "分类", "原因", "诊断说明"),
            "site_id device_id device_code child_device_id child_device_code error_code fault_time "
            "category_label error_reason diagnosis_note",
        ),
        (
            "continuously_offline_devices",
            "持续离线设备",
            ("场站 ID", "桩 ID", "桩号", "规格", "协议", "离线时间", "失联秒数"),
            "site_id device_id device_code spec protocol offline_time offline_seconds",
        ),
    ):
        records = (dict(row, site_id=s.get("site_id")) for s in sites for row in s.get(key, []))
        yield 3, title, headers, _rows(records, fields)

    quality = sections.get("quality_insights", {})
    yield (
        1,
        "四、亚健康设备",
        ("场站 ID", "设备 ID", "桩号", "风险模式", "故障触发", "离线重连", "建议"),
        _rows(
            quality.get("sub_health_warnings", result.get("sub_health_candidates", [])),
            "site_id device_id device_code risk_pattern fault_trigger_count offline_reconnect_count advice",
        ),
    )
    stability = quality.get("stability_assessment", {})
    slices = stability.get("slices", result.get("stability_slices", {}))
    yield (
        1,
        "固件、协议、型号与品牌稳定性",
        ("维度", "属性", "运营桩", "故障桩", "离线桩", "故障次数", "未恢复", "离线次数", "故障桩占比"),
        _rows(
            (dict(r, dimension=_DIMS[k]) for k in _DIMS for r in slices.get(k, [])),
            "dimension attribute_value total_operational_devices affected_fault_devices "
            "affected_offline_devices "
            "fault_event_count unrecovered_fault_count offline_event_count fault_device_ratio",
        ),
    )

    for name, lines in (
        ("稳定性观察", stability.get("insights")),
        ("下一周期优先建议", quality.get("next_period_priorities")),
    ):
        if lines:
            yield 1, name, ("说明",), [(_cell(line),) for line in lines]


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
