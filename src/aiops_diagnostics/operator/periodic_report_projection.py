"""冻结周期报告的纯数据投影底座：供摘要卡、五屏预览与文件导出共用同一口径。"""

from __future__ import annotations

import math
import re
from functools import partial
from typing import Any

from aiops_diagnostics.common.i18n import DEFAULT_LANGUAGE
from aiops_diagnostics.common.scalar_rules import as_datetime
from aiops_diagnostics.operator.periodic_availability import clean_periodic_text, merge_open_fault
from aiops_diagnostics.operator.periodic_availability_attribution import _collect_preserved_ids
from aiops_diagnostics.operator.periodic_availability_report import (
    _dispatch_rows,
    _format_display_datetime,
    _format_display_range,
    _percent,
    _reader_note,
    _scope_label,
    _warning,
)
from aiops_diagnostics.operator.periodic_report_copy import (
    report_copy,
    report_language,
    report_timezone,
)

EXPORT_FORMATS = ("docx", "xlsx", "pdf")
FILE_DOWNLOAD_FORMATS = (*EXPORT_FORMATS, "html")
HTML_CONTENT_TYPE = "text/html; charset=utf-8"
PDF_CONTENT_TYPE = "application/pdf"
DEFAULT_EXPORT_FORMAT = "docx"
XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PREVIEW_SCHEMA_VERSION = 1

_RATES = ("device_time_availability", "true_fault_free_order_rate")


def _dedupe_open_faults(faults):
    inventory = {}
    for row in faults or ():
        merge_open_fault(inventory, row)
    return list(inventory.values())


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
    folded_sites = []
    shrunk: dict[str, tuple[int, int]] = {}
    for site in sites or ():
        if site and site.get("unrecovered_hardware_faults"):
            raw_faults = site["unrecovered_hardware_faults"]
            deduped = _dedupe_open_faults(raw_faults)
            if len(deduped) < len(raw_faults) and site.get("site_id") is not None:
                shrunk[str(site["site_id"])] = (len(raw_faults), len(deduped))
            folded_sites.append(dict(site, unrecovered_hardware_faults=deduped))
        else:
            folded_sites.append(site)
    if shrunk and isinstance(overview.get("dispatch_priorities"), dict):
        reconciled = {}
        changed = False
        for level, rows in overview["dispatch_priorities"].items():
            updated_rows = []
            for row in rows or ():
                sid = (
                    str(row.get("site_id"))
                    if isinstance(row, dict) and row.get("site_id") is not None
                    else ""
                )
                if sid in shrunk and isinstance(row.get("reason"), str):
                    raw_n, folded_n = shrunk[sid]
                    old_prefix = f"{raw_n} 项故障尚未恢复："
                    if old_prefix in row["reason"]:
                        new_prefix = f"{folded_n} 项故障尚未恢复（含重复未闭合记录 {raw_n:,} 条）："
                        row = dict(row, reason=row["reason"].replace(old_prefix, new_prefix, 1))
                        changed = True
                updated_rows.append(row)
            reconciled[level] = updated_rows
        if changed:
            overview = dict(overview, dispatch_priorities=reconciled)
    return overview, kpi, funnel, folded_sites


def periodic_file_url(report_id: str, fmt: str) -> str:
    return f"/v1/site-ops/availability-reports/{report_id}/file?format={fmt}"


def periodic_preview_url(report_id: str) -> str:
    return f"/v1/site-ops/availability-reports/{report_id}?view=preview"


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


def _preserved_ids(result):
    return _collect_preserved_ids(
        {k: v for k, v in result.items() if k not in ("sections", "ai_diagnosis_trace")}
    )


def _export_quality(result, language=DEFAULT_LANGUAGE):
    quality = dict((result.get("sections") or {}).get("quality_insights") or {})
    if quality.get("sub_health_warnings") is None:
        raw = result.get("full_sub_health_candidates", result.get("sub_health_candidates")) or ()
        protocols = {
            str(s.get("site_id")): s.get("device_protocols") or {} for s in result.get("sites") or ()
        }
        quality["sub_health_warnings"] = [
            _warning(r, protocols.get(str(r.get("site_id")), {}).get(str(r.get("device_id"))), None, language)
            for r in raw
        ]
    if (quality.get("stability_assessment") or {}).get("slices") is None:
        quality["stability_assessment"] = dict(
            quality.get("stability_assessment") or {},
            slices=result.get("full_stability_slices", result.get("stability_slices")) or {},
        )
    return quality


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


def _priority_actions(priorities, fallback, has_anomalies, clean, language=DEFAULT_LANGUAGE):
    priorities = priorities or {}
    actions = []
    for level, row in _dispatch_rows(priorities, language):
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
        if language != DEFAULT_LANGUAGE and label:
            label = f"[{label[1:-1]}] "
        text = f"{level} {label}{clean(_reader_note(advice, language))}"
        if text not in actions:
            actions.append(text)
        if len(actions) == 3:
            return actions
    if has_anomalies or any(bool(rows) for rows in priorities.values()):
        for line in fallback or ():
            if line is None:
                continue
            text = clean(_reader_note(str(line), language)).strip()
            if text and text not in actions:
                actions.append(text)
            if len(actions) == 3:
                break
    return actions


def build_periodic_summary_card(
    *,
    report_id,
    period_type,
    window_start,
    window_end,
    result,
    site_ids=None,
    export_format=None,
    language: str | None = None,
    timezone: str | None = None,
) -> dict[str, Any]:
    result = result or {}
    language = report_language(result, language)
    display_tz = report_timezone(result, timezone)
    copy = report_copy(language)
    overview, kpi, funnel, sites = _sections(result)
    end = (overview.get("meta") or {}).get("effective_end", result.get("effective_end"))
    actual, requested = as_datetime(end), as_datetime(window_end)
    partial_window = actual is not None and requested is not None and actual < requested
    faults = sum(len((site or {}).get("unrecovered_hardware_faults") or ()) for site in sites)
    offline = sum(len((site or {}).get("continuously_offline_devices") or ()) for site in sites)
    clean = partial(clean_periodic_text, preserve=_preserved_ids(result))

    date_range = _format_display_range(window_start, window_end, language, display_tz)
    cutoff = copy["cutoff"].format(time=_format_display_datetime(end, display_tz)) if partial_window else None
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
    if language == DEFAULT_LANGUAGE:
        summary = _card_summary(overview, kpi, funnel, faults, offline, cutoff, clean)
    else:
        lines = overview.get("plain_summary_lines") or []
        brief = overview.get("global_summary")
        if kpi.get("reason_code") == "SCOPE_EMPTY":
            brief = copy["scope_empty"]
        if (not brief or brief == " ".join(lines)) and not kpi.get("total_valid_orders"):
            brief = copy["no_orders"]
        elif not brief or brief == " ".join(lines):
            brief = copy["overview2"].format(
                rate=_percent(order_rate), abnormal=funnel.get("effective_abnormal_orders", "—")
            )
        if (faults or offline) and (
            not overview.get("global_summary") or overview["global_summary"] == " ".join(lines)
        ):
            brief = copy["card_impact"].format(faults=faults, offline=offline) + " " + brief
        brief = clean(" ".join(brief.split()))
        suffix = " " + cutoff if cutoff and cutoff not in brief else ""
        limit = max(1, 200 - len(suffix))
        if len(brief) > limit:
            sentences = list(re.finditer(r"[.!?。！？។](?:\s|$)", brief[:limit]))
            brief = brief[: sentences[-1].end()].rstrip() if sentences else brief[: limit - 1].rstrip() + "…"
        summary = brief + suffix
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
        "site_name": _scope_label(
            overview.get("meta"), sites, language, site_ids, compact=True, preserve=_preserved_ids(result)
        ),
        "summary": summary,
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
            language,
        ),
        "preview": {
            "url": periodic_preview_url(report_id),
            "action_label": copy["preview_cta"],
            "schema_version": PREVIEW_SCHEMA_VERSION,
        },
        "report_file": {
            "title": f"充电桩场地运维可用报告（{date_range}）"
            if language == DEFAULT_LANGUAGE
            else f"{copy['title']} ({date_range})",
            "format": active_format,
            "url": periodic_file_url(report_id, active_format),
        },
    }
