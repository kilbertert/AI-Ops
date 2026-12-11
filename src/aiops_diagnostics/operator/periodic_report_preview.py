"""从冻结报告编译五屏预览；不访问模型、业务库或文件渲染器。"""

import re
from collections import defaultdict
from functools import cache
from typing import Any

from aiops_diagnostics.common.i18n import CJK_TEXT, language_spec
from aiops_diagnostics.data.periodic_availability_source import REGION_CODE_FIELDS
from aiops_diagnostics.operator import periodic_report_projection as export
from aiops_diagnostics.operator.periodic_availability import clean_periodic_text
from aiops_diagnostics.operator.periodic_availability_report import _protocol_as_brand
from aiops_diagnostics.operator.periodic_fault_dictionary import (
    DEFAULT_FAULT_DICTIONARY,
    attribution_category_label,
    format_fault_label,
    format_order_stop_label,
)
from aiops_diagnostics.operator.periodic_report_copy import (
    _format_display_datetime,
    report_copy,
    report_language,
    report_timezone,
)
from aiops_diagnostics.operator.periodic_report_i18n_packs import ui_i18n_pack
from aiops_diagnostics.operator.periodic_report_projection import (
    PREVIEW_SCHEMA_VERSION,
    periodic_preview_url,
)

__all__ = [
    "DEFAULT_PREVIEW_PAGE_SIZE",
    "MAX_PREVIEW_PAGE_SIZE",
    "PREVIEW_PAGINATED_SECTIONS",
    "PREVIEW_SCHEMA_VERSION",
    "PREVIEW_SECTIONS",
    "build_periodic_preview_data",
    "build_periodic_preview_summary",
    "periodic_preview_url",
    "slice_periodic_preview_section",
]

DEFAULT_PREVIEW_PAGE_SIZE = 50
MAX_PREVIEW_PAGE_SIZE = 200
PREVIEW_PAGINATED_SECTIONS = (
    "dispatch",
    "p0",
    "p1",
    "p2",
    "fake_online_sites",
    "single_site_piles",
    "subhealthy_devices",
    "batches",
)
PREVIEW_REGION_FILTER_SECTIONS = frozenset(
    {"dispatch", "p0", "p1", "p2", "fake_online_sites", "subhealthy_devices"}
)
PREVIEW_SECTIONS = ("summary", *PREVIEW_PAGINATED_SECTIONS)

_COLORS = {
    "hardware_fault": "#E11D48",
    "single_device_network": "#D97706",
    "site_common_cause": "#7C3AED",
    "rated_parameter_mismatch": "#0284C7",
    "firmware_or_protocol_batch": "#0D9488",
    "insufficient_evidence": "#64748B",
}
# 补充基本汉字以外的兼容表意文字与扩展区（如站名中的 𠮷）。
_HAN_EXTENSIONS = re.compile(r"[\uf900-\ufaff\U00020000-\U0002ffff\U00030000-\U000323af]")
_REGION = re.compile(
    r"^(?:中国|中國)?\s*((?:[\u3400-\u9fff]{2,12}?(?:省|自治区|自治區)\s*)?[\u3400-\u9fff]{2,12}?市|[\u3400-\u9fff]{2,12}?(?:省|自治区|自治區))"
)


# GB/T 2260：前两位表示省级行政区；短名用于区域筛选，不推断城市或海外区域。
_PROVINCE_NAMES = {
    "11": "北京",
    "12": "天津",
    "13": "河北",
    "14": "山西",
    "15": "内蒙古",
    "21": "辽宁",
    "22": "吉林",
    "23": "黑龙江",
    "31": "上海",
    "32": "江苏",
    "33": "浙江",
    "34": "安徽",
    "35": "福建",
    "36": "江西",
    "37": "山东",
    "41": "河南",
    "42": "湖北",
    "43": "湖南",
    "44": "广东",
    "45": "广西",
    "46": "海南",
    "50": "重庆",
    "51": "四川",
    "52": "贵州",
    "53": "云南",
    "54": "西藏",
    "61": "陕西",
    "62": "甘肃",
    "63": "青海",
    "64": "宁夏",
    "65": "新疆",
    "71": "台湾",
    "81": "香港",
    "82": "澳门",
}


def _site_region(site, raw):
    for field in REGION_CODE_FIELDS:
        code = str(site.get(field) or raw.get(field) or "").strip()
        if re.fullmatch(r"[0-9]{6}", code) and (name := _PROVINCE_NAMES.get(code[:2])):
            return name
    address = (site.get("site_address") or raw.get("site_address") or "").strip()
    match = _REGION.match(address)
    return match[1] if match else ""


def _pct(ratio):
    number = export._finite_ratio(ratio)
    return round(100 * number, 2) if number is not None else None


def _days(seconds):
    number = export._finite_ratio(seconds)
    return round(number / 86400, 2) if number is not None else None


def _pile(row):
    return str(row.get("device_code") or row.get("device_id") or "")


def _single(site, raw, warnings, name, c, ui, text):
    def device_key(row):
        return str(row.get("device_id") or _pile(row))

    faults_by_dev: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in site.get("unrecovered_hardware_faults") or ():
        faults_by_dev[device_key(r)].append(r)
    outages = {device_key(r): r for r in site.get("continuously_offline_devices") or ()}
    risks = {device_key(r): r for r in warnings}
    abnormal_by_dev = {
        str(dev): int(count)
        for dev, count in (raw.get("abnormal_orders_by_device") or {}).items()
        if isinstance(count, (int, float)) and not isinstance(count, bool) and count > 0
    }
    abnormal_rows = {dev: {"device_id": dev, "device_code": dev} for dev in abnormal_by_dev}
    fault_head = {dev: rows[0] for dev, rows in faults_by_dev.items()}
    known = {**abnormal_rows, **risks, **outages, **fault_head}
    roster = site.get("device_roster", raw.get("device_roster"))
    inventory = {**known, **{device_key(r): r for r in roster or ()}}
    piles = []
    for dev, row in sorted(inventory.items(), key=lambda item: _pile(item[1])):
        dev_faults = faults_by_dev.get(dev, [])
        outage, risk = outages.get(dev, {}), risks.get(dev, {})
        abn_count = abnormal_by_dev.get(dev, 0)
        hard = bool(dev_faults or row.get("open_fault"))
        off = bool(outage or row.get("open_offline"))
        label = (
            c["unrecovered"]
            if hard
            else c["offline"]
            if off
            else ui["insights.subhealthyTitle"]
            if risk
            else c["abnormal"]
            if abn_count
            else ui["focus.singleHealthy"]
        )
        action = c["act0" if hard or off else "act2" if risk else "act1" if abn_count else "act_ok"]
        guns = list(row.get("child_device_codes") or ()) or list(
            dict.fromkeys(f["child_device_code"] for f in dev_faults if f.get("child_device_code"))
        )
        fault_displays = list(
            dict.fromkeys(filter(None, (text(f.get("error_code_display")) for f in dev_faults)))
        )
        fault_codes = list(dict.fromkeys(filter(None, (text(f.get("error_code")) for f in dev_faults))))
        fault_actions = list(dict.fromkeys(filter(None, (text(f.get("ops_action")) for f in dev_faults))))
        if fault_displays:
            fault_plain = "; ".join(fault_displays)
        elif risk:
            fault_plain = text(risk.get("risk_pattern_label"), label)
        elif abn_count:
            fault_plain = f"{c['abnormal']}: {abn_count}"
        else:
            fault_plain = label
        first_action = (
            "; ".join(fault_actions)
            if fault_actions
            else text(risk.get("advice"), action)
            if risk
            else action
        )
        piles.append(
            dict(
                pile_code=text(_pile(row), dev),
                gun_code=", ".join(text(g) for g in guns) or "—",
                status_tone="red" if hard or off else "amber" if risk or abn_count else "green",
                status_label=label,
                duration_text=text(outage.get("offline_duration_display"))
                or text(row.get("device_type_name"))
                or "—",
                fault_plain=fault_plain,
                raw_code=", ".join(fault_codes),
                first_action=first_action,
            )
        )
    total = site.get("total_operational_devices") or 0
    if roster is None and total > len(known):
        piles.append(
            dict(
                pile_code=c["other_healthy"].format(n=total - len(known)),
                gun_code="—",
                duration_text="",
                status_tone="green",
                status_label=ui["focus.singleHealthy"],
                fault_plain=ui["focus.singleHealthy"],
                raw_code="",
                first_action=c["act_ok"],
            )
        )
    online = _pct(site.get("device_time_availability"))
    lost = _days(raw.get("unavailable_gun_seconds"))
    has_fault = any(p["status_tone"] != "green" for p in piles) or bool(site.get("effective_abnormal_orders"))
    has_operating_assets = total > 0 or bool(roster)
    return dict(
        site_name=name,
        status="fault" if has_fault else "healthy" if has_operating_assets else "unknown",
        online_rate=online,
        model_summary=", ".join(
            f"{text(m.get('device_type_name'), c['unknown'])} × {m.get('device_count', 0)}"
            for m in (site.get("predominant_models") or raw.get("device_models") or ())
        )
        or c["unknown"],
        valid_orders=site.get("total_valid_orders") or 0,
        abnormal_orders=site.get("effective_abnormal_orders") or 0,
        unavailable_text=c["no_assets"]
        if online is None
        else ui["kpi.availFactLoss"].format(days=lost)
        if lost
        else ui["kpi.availFactZero"]
        if lost is not None
        else "—",
        summary_note=text(site.get("site_summary"), c["interpret"]),
        piles=piles,
    )


def _group_kind(level, fault, protocol, idle):
    if level == "P1":
        return "connector"
    if level == "P2":
        return "idle" if idle else "preventive"
    if not fault:
        return "offline"
    entries = DEFAULT_FAULT_DICTIONARY.lookup_fault_entries(fault.get("error_code"), protocol=protocol)
    for entry in entries:
        code = entry.raw_codes[0]
        if code in ("0x01", "0x04", "0x100"):
            return "emergency_stop"
        if code == "0x02":
            return "rectifier"
        if entry.root_cause_category == "site_common_cause":
            return "power"
    return "hardware"


def _dispatch(priorities, sites, raw_sites, warnings, language, c, ui, text):
    by_id = {str(s.get("site_id")): s for s in sites}
    dispatch = {"idle_count": 0}
    severe, fake = [], []
    for level in ("P0", "P1", "P2"):
        groups = {}
        for record in priorities.get(level) or ():
            sid = str(record.get("site_id"))
            site, raw = by_id.get(sid, {}), raw_sites.get(sid, {})
            name = text(site.get("site_name") or record.get("site_name"), sid)
            region = text(_site_region(site, raw))
            faults = site.get("unrecovered_hardware_faults") or []
            fault = faults[0] if faults else {}
            outages = site.get("continuously_offline_devices") or []
            outage = max(
                outages, key=lambda r: export._finite_ratio(r.get("offline_seconds")) or 0, default={}
            )
            protocol = (raw.get("device_protocols") or {}).get(str(fault.get("device_id")))
            idle = bool(record.get("idle_only", site.get("idle_only")))
            kind = _group_kind(level, fault, protocol, idle)
            risk = next(iter(warnings.get(sid, ())), {})
            code = text(fault.get("error_code"))
            label = (
                format_fault_label(code, protocol=protocol, language=language) if code else c["unrecovered"]
            )
            stop_codes = raw.get("abnormal_stop_codes") or {}
            stop = max(stop_codes, key=stop_codes.get, default="")
            if level == "P1":
                code = text(stop)
                label = (
                    format_order_stop_label(code, language=language) if code else ui["focus.fakeOnlineTitle"]
                )
            title = {
                "emergency_stop": label,
                "rectifier": c["part_rectifier"],
                "power": attribution_category_label("site_common_cause", language),
                "hardware": ui["kpi.fault"],
                "offline": ui["kpi.offline"],
                "connector": ui["focus.fakeOnlineTitle"],
                "preventive": ui["insights.subhealthyTitle"],
                "idle": c["idle"],
            }[kind]
            spare = text(
                record.get("spare_parts_guidance"),
                c["tool_connector" if kind == "connector" else "tool_meter"] if not idle else "—",
            )
            action = text(record.get("action"), c["act_idle" if idle else "act" + level[-1]])
            issue = text(record.get("reason"), label if fault else title)
            if fault:
                metric, value = c["unrecovered"], len(faults)
            elif outage:
                metric, value = c["offline_devices"], len(outages)
            elif level == "P1":
                metric, value = c["abnormal"], site.get("effective_abnormal_orders", 0)
            elif idle:
                metric, value = c["valid"], site.get("total_valid_orders", 0)
            else:
                metric, value = c["events"], risk.get("trigger_count", 0)
            item = dict(
                name=name,
                region=region,
                pile_code=text(_pile(fault or outage or risk)),
                metric_label=metric,
                metric_value=f"{metric}: {value}",
                short_action=c["act_idle"] if idle else c["lead" + level[-1]],
                issue_plain=issue,
                raw_code=code,
                spare_parts=spare,
                first_action=action,
            )
            group = groups.setdefault(
                kind,
                dict(
                    id=kind,
                    title=title,
                    badge_hint=title,
                    spare_parts=spare,
                    action_summary=action,
                    count=0,
                    sites=[],
                ),
            )
            group["sites"].append(item)
            group["count"] += 1
            dispatch["idle_count"] += int(idle and level == "P2")
            if level == "P0":
                severe.append(
                    dict(
                        name=name,
                        region=region,
                        pile_code=text(
                            " / ".join(dict.fromkeys(filter(None, (_pile(fault), _pile(outage)))))
                        ),
                        offline_days=_days(outage.get("offline_seconds")) if outage else 0,
                        short_label=title,
                        fault_label=issue,
                        raw_code=code,
                        is_test_or_closed=bool(site.get("is_test_or_closed")),
                        action_hint=action,
                    )
                )
            if level == "P1":
                fake.append(
                    dict(
                        name=name,
                        region=region,
                        online_rate=_pct(site.get("device_time_availability")),
                        total_orders=site.get("total_valid_orders") or 0,
                        abnormal_orders=site.get("effective_abnormal_orders") or 0,
                        short_reason=label,
                        top_stop_reason=label if stop else issue,
                        raw_code=code,
                        action_hint=action,
                    )
                )
        for group in groups.values():
            group["spare_parts"] = "; ".join(dict.fromkeys(s["spare_parts"] for s in group["sites"]))
            if any(s["first_action"] != group["action_summary"] for s in group["sites"]):
                group["action_summary"] = c["act" + level[-1]]
        dispatch[level.lower() + "_groups"] = list(groups.values())
        dispatch[level.lower() + "_count"] = sum(g["count"] for g in groups.values())
    severe.sort(key=lambda s: -(s["offline_days"] or 0))
    return dispatch, dict(
        severe_sites=severe[:12],
        fake_online_banner=c["act1"] if fake else ui["focus.noFake"],
        fake_online_sites=fake,
    )


def _insights(distribution, warnings, language, c, ui, text, event_total, abnormal, sites=(), raw_sites=None):
    by_id = {str(s.get("site_id")): s for s in sites}
    raw_by_id = raw_sites or {}
    categories = defaultdict(list)
    for row in distribution.get("categories") or ():
        key = row.get("category")
        categories[key if key in _COLORS else "insufficient_evidence"].append(row)
    if not categories and (event_total or abnormal):
        categories["insufficient_evidence"].append(
            {"event_count": event_total, "affected_abnormal_orders": abnormal}
        )
    total = sum(row.get("event_count") or 0 for rows in categories.values() for row in rows)
    codes = defaultdict(dict)
    for cluster in distribution.get("cluster_attributions") or ():
        if code := cluster.get("error_code"):
            cat = cluster.get("category")
            codes[cat if cat in _COLORS else "insufficient_evidence"][text(code)] = None
    causes = []
    for key, color in _COLORS.items():
        rows = categories[key]
        count = sum(r.get("event_count") or 0 for r in rows)
        row = rows[0] if rows else {}
        ratio = export._finite_ratio(row.get("percentage")) if len(rows) == 1 else None
        affected_orders = sum(r.get("affected_abnormal_orders") or 0 for r in rows)
        causes.append(
            dict(
                category=key,
                name=attribution_category_label(key, language),
                count=count,
                affected_orders=affected_orders,
                ratio=ratio if ratio is not None else round(100 * count / total, 2) if total else 0,
                color=color,
                plain_explanation=text(
                    row.get("summary"), c[key] if (count or affected_orders) else c["no_cause"]
                ),
                evidence_plain="; ".join(
                    filter(None, (text(line) for line in row.get("evidence_chain") or ()))
                )
                or "—",
                raw_codes=", ".join(filter(None, codes[key])),
            )
        )
    sub = []
    for row in warnings:
        sid = str(row.get("site_id") or "")
        n = row.get("trigger_count") or 0
        pattern = text(
            row.get("risk_pattern_label"),
            c[
                {"both": "risk_both", "frequent_offline_reconnect": "risk_offline"}.get(
                    row.get("risk_pattern"), "risk_fault"
                )
            ],
        )
        action = text(row.get("advice"), c["act2"])
        fault, reset = row.get("fault_trigger_count") or 0, row.get("offline_reconnect_count") or 0
        pile = text(_pile(row))
        sub.append(
            dict(
                site_name=text(row.get("site_name"), sid),
                region=text(_site_region(by_id.get(sid, {}), raw_by_id.get(sid, {}))),
                pile_code=pile,
                pattern=pattern,
                trigger_count=n,
                fault_count=fault,
                reconnect_count=reset,
                short_action=action,
                reason_plain=c["warning_fact"].format(device=pile, faults=fault, resets=reset),
                raw_code=", ".join(text(code) for code in row.get("top_error_codes") or ()),
                preventive_action=action,
                severity="high" if n >= 50 else "medium",
            )
        )
    affected_total = sum(r["affected_orders"] for r in causes)
    return dict(
        root_cause_short=ui["insights.eventsOrdersImpact"].format(count=total, orders=affected_total)
        if total and affected_total
        else ui["insights.eventsImpact"].format(count=total)
        if total
        else ui["insights.eventsOrdersImpact"].format(count=0, orders=affected_total)
        if affected_total
        else ui["insights.noRootCause"],
        root_cause_summary=c["cause_comment"].format(events=total, unknown=causes[-1]["count"])
        if total
        else c["insufficient_evidence"]
        if affected_total
        else ui["insights.noRootCause"],
        root_causes=causes,
        subhealthy_devices=sub,
    )


def _assets(quality, total, c, text):
    stability = quality.get("stability_assessment") or {}
    batches = []
    missing = defaultdict(int)
    for dim, label in (
        ("firmware_version", "firmware"),
        ("pile_brand", "brand"),
        ("protocol", "protocol"),
        ("device_type_name", "model"),
    ):
        for row in (stability.get("slices") or {}).get(dim) or ():
            attr = str(row.get("attribute_value") or "").strip()
            n = row.get("total_operational_devices") or 0
            absent = attr.casefold() in ("", "未知", "未知品牌", "unknown", "n/a", "—")
            if absent or (dim == "pile_brand" and _protocol_as_brand(attr)):
                missing[label] += n
            affected = row.get("affected_fault_devices") or 0
            batches.append(
                dict(
                    dimension=c[label],
                    attribute=c["unknown"] if absent else text(attr, c["unknown"]),
                    pile_count=n,
                    fault_piles=affected,
                    offline_piles=row.get("affected_offline_devices") or 0,
                    fault_pile_rate=round(100 * affected / n, 2) if n else 0,
                )
            )
    actions = []
    for line in (quality.get("next_period_priorities") or ())[:3]:
        detail = text(line, c["act_ok"])
        actions.append(
            dict(
                step=f"{len(actions) + 1:02}",
                title=detail.split(". ")[0].split("。")[0],
                detail=detail,
                owner_hint=c["site_ops_owner"],
            )
        )
    return dict(
        firmware_missing_rate=round(100 * missing["firmware"] / total, 2) if total else 0,
        brand_missing_rate=round(100 * missing["brand"] / total, 2) if total else 0,
        total_piles=total,
        missing_firmware_piles=missing["firmware"],
        missing_brand_piles=missing["brand"],
        governance_headline=c["ledger"],
        governance_detail=" ".join(
            filter(None, (text(line) for line in stability.get("ledger_governance") or ()))
        )
        or c["asset_intro"],
        batches=batches,
        priority_actions=actions,
    )


def build_periodic_preview_data(
    *,
    report_id,
    period_type,
    window_start,
    window_end,
    result,
    site_ids=None,
    export_format=None,
    language=None,
    timezone=None,
    offline_mode=False,
) -> dict[str, Any]:
    result = result or {}
    language = report_language(result, language)
    tz = report_timezone(result, timezone)
    c = report_copy(language)
    ui = ui_i18n_pack(language)
    chinese = language_spec(language).is_chinese

    def text(value, fallback=""):
        value = str(value) if value is not None else ""
        return (
            value
            if value and (chinese or not (CJK_TEXT.search(value) or _HAN_EXTENSIONS.search(value)))
            else fallback
        )

    overview, kpi, funnel, sites = export._sections(result)
    meta = overview.get("meta") or {}
    raw_sites = {str(r.get("site_id")): r for r in result.get("sites") or ()}
    card = export.build_periodic_summary_card(
        report_id=report_id,
        period_type=period_type,
        window_start=window_start,
        window_end=window_end,
        result=result,
        site_ids=site_ids,
        export_format=export_format,
        language=language,
        timezone=tz,
    )
    dates = re.findall(r"\d{4}-\d{2}-\d{2}", card["date_range"])
    valid = kpi.get("total_valid_orders") or 0
    abnormal = funnel.get("effective_abnormal_orders") or 0
    folded = funnel.get("folded_fault_clusters") or 0
    new_alerts = (
        sum((r.get("trigger_count") or 1) for s in raw_sites.values() for r in s.get("fault_clusters") or ())
        if raw_sites and all("fault_clusters" in s for s in raw_sites.values())
        else folded
    )
    quality = export._export_quality(result, language)
    warning_rows = quality.get("sub_health_warnings") or []
    warnings = defaultdict(list)
    for r in warning_rows:
        warnings[str(r.get("site_id"))].append(r)
    dispatch, focus = _dispatch(
        overview.get("dispatch_priorities") or {}, sites, raw_sites, warnings, language, c, ui, text
    )
    if len(sites) == 1:
        site = sites[0]
        sid = str(site.get("site_id"))
        focus["single_site_detail"] = _single(
            site, raw_sites.get(sid, {}), warnings[sid], text(site.get("site_name"), sid), c, ui, text
        )
    total = kpi.get("total_operational_devices") or 0
    fmt = card["report_file"]["format"]
    title = "充电桩运维可用性报告" if language == "zh" else c["title"]
    active_url = export.periodic_file_url(report_id, fmt)
    summary = text(
        card["summary"],
        c["card_impact"].format(
            faults=card["metrics"]["unrecovered_hardware_faults"],
            offline=card["metrics"]["continuous_offline_piles"],
        ),
    )
    data = dict(
        meta=dict(
            title=title,
            date_start=dates[0] if dates else "—",
            date_end=dates[-1] if dates else "—",
            data_cutoff=_format_display_datetime(
                meta.get("effective_end") or result.get("effective_end") or window_end, tz
            ),
            generated_at=_format_display_datetime(meta.get("generated_at") or result.get("generated_at"), tz),
            report_id=report_id,
            scope_label=text(
                card["site_name"], str(sites[0].get("site_id")) if len(sites) == 1 else c["selected_scope"]
            ),
            site_count=len(sites),
            pile_count=total,
            gun_count=kpi.get("total_operational_guns") or 0,
        ),
        overview=dict(
            headline=re.split(r"(?<=[。！？។])|(?<=[.!?])\s+", summary, maxsplit=1)[0],
            subtext=" ".join(
                dict.fromkeys((summary, text(overview.get("kpi_interpretation"), c["interpret"])))
            ),
            availability_rate=_pct(kpi.get("device_time_availability")),
            order_success_rate=_pct(kpi.get("true_fault_free_order_rate")) if valid else None,
            unrecovered_faults=card["metrics"]["unrecovered_hardware_faults"],
            offline_piles=card["metrics"]["continuous_offline_piles"],
            valid_orders=valid,
            completed_orders=max(0, valid - abnormal),
            effective_abnormal_orders=abnormal,
            unavailable_days=_days(kpi.get("unavailable_gun_seconds", 0)),
            denoise=dict(
                raw_abnormal_orders=funnel.get("raw_abnormal_orders") or 0,
                filtered_business_stops=funnel.get("stripped_business_stops") or 0,
                raw_fault_records=funnel.get("raw_fault_records") or 0,
                new_alerts=new_alerts,
                folded_fault_clusters=folded,
                offline_events=funnel.get("in_window_offline_events") or 0,
                effective_events=funnel.get("effective_abnormal_events") or 0,
            ),
        ),
        dispatch=dispatch,
        focus=focus,
        insights=_insights(
            (result.get("sections") or {}).get("root_cause_distribution") or {},
            warning_rows,
            language,
            c,
            ui,
            text,
            funnel.get("effective_abnormal_events") or 0,
            abnormal,
            sites=sites,
            raw_sites=raw_sites,
        ),
        assets_and_actions=_assets(quality, total, c, text),
        report_file=dict(
            url="" if offline_mode else active_url,
            filename=f"{title} {card['date_range']}.{fmt}",
            label=c["download_preview_file"].format(fmt=fmt.upper()),
            desc=ui["actions.offlineArchiveHint"] if offline_mode else c["archive_desc"],
            available_formats=list(export.EXPORT_FORMATS),
            urls={}
            if offline_mode
            else {f: export.periodic_file_url(report_id, f) for f in export.EXPORT_FORMATS},
        ),
    )
    preserve = (
        export._preserved_ids(result)
        | {str(report_id)}
        | {
            str(code)
            for site in sites
            for row in site.get("device_roster") or ()
            for code in row.get("child_device_codes") or ()
        }
    )

    @cache
    def clean_string(value):
        return clean_periodic_text(text(value), preserve=preserve)

    def clean(value):
        if isinstance(value, dict):
            return {key: clean(v) for key, v in value.items()}
        if isinstance(value, list):
            return [clean(v) for v in value]
        if isinstance(value, str):
            return clean_string(value)
        return value

    return clean(data)


def refresh_periodic_preview_report_file(
    preview_data: dict[str, Any],
    *,
    report_id: str,
    date_range: str,
    export_format: str,
    language: str,
) -> dict[str, Any]:
    """在派生缓存命中时同步刷新可变的导出格式下载元信息，不原地修改缓存对象。"""
    fmt = export_format if export_format in export.EXPORT_FORMATS else export.DEFAULT_EXPORT_FORMAT
    c = export.report_copy(language)
    title = "充电桩运维可用性报告" if language == "zh" else c["title"]
    existing = dict(preview_data.get("report_file") or {})
    offline_mode = not existing.get("url") and not existing.get("urls")
    if not offline_mode:
        existing["url"] = export.periodic_file_url(report_id, fmt)
    existing["filename"] = clean_periodic_text(f"{title} {date_range}.{fmt}", preserve={str(report_id)})
    existing["label"] = clean_periodic_text(
        c["download_preview_file"].format(fmt=fmt.upper()), preserve={str(report_id)}
    )
    return {**preview_data, "report_file": existing}


def build_periodic_preview_summary(preview_data: dict[str, Any]) -> dict[str, Any]:
    """返回不含大数组明细的五屏摘要视图，保留所有 KPI 与计数守恒。"""
    dispatch = dict(preview_data.get("dispatch") or {})
    for tier in ("p0", "p1", "p2"):
        key = f"{tier}_groups"
        groups = dispatch.get(key) or []
        dispatch[key] = [{**group, "sites": []} for group in groups]

    focus = dict(preview_data.get("focus") or {})
    fake_sites = focus.get("fake_online_sites") or []
    focus["fake_online_total"] = len(fake_sites)
    focus["fake_online_sites"] = []
    if "single_site_detail" in focus and isinstance(focus["single_site_detail"], dict):
        single = dict(focus["single_site_detail"])
        piles = single.get("piles") or []
        single["piles_total"] = len(piles)
        single["piles"] = []
        focus["single_site_detail"] = single

    insights = dict(preview_data.get("insights") or {})
    subhealthy = insights.get("subhealthy_devices") or []
    insights["subhealthy_total"] = len(subhealthy)
    insights["subhealthy_devices"] = []

    assets = dict(preview_data.get("assets_and_actions") or {})
    batches = assets.get("batches") or []
    assets["batches_total"] = len(batches)
    assets["batches"] = []

    return {
        **preview_data,
        "dispatch": dispatch,
        "focus": focus,
        "insights": insights,
        "assets_and_actions": assets,
    }


def _matches_preview_query(item: dict[str, Any], needle: str) -> bool:
    haystack = " ".join(str(v) for v in item.values() if isinstance(v, str) and v).casefold()
    return needle in haystack


def slice_periodic_preview_section(
    preview_data: dict[str, Any],
    *,
    section: str,
    group: str | None = None,
    region: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = DEFAULT_PREVIEW_PAGE_SIZE,
) -> dict[str, Any]:
    """从完整预览对象按 section/筛选/分页切出受限单页。"""
    if section not in PREVIEW_PAGINATED_SECTIONS:
        raise ValueError(f"unsupported preview section: {section!r}")
    if page < 1:
        raise ValueError("page must be >= 1")
    if page_size < 1 or page_size > MAX_PREVIEW_PAGE_SIZE:
        raise ValueError(f"page_size must be between 1 and {MAX_PREVIEW_PAGE_SIZE}")

    group_filter = group.strip() if isinstance(group, str) and group.strip() else None
    region_filter = region.strip() if isinstance(region, str) and region.strip() else None
    query_filter = q.strip() if isinstance(q, str) and q.strip() else None

    rows: list[dict[str, Any]]
    if section in ("p0", "p1", "p2", "dispatch"):
        dispatch = preview_data.get("dispatch") or {}
        tiers = ("p0", "p1", "p2") if section == "dispatch" else (section,)
        rows = []
        for tier in tiers:
            for grp in dispatch.get(f"{tier}_groups") or ():
                if group_filter is not None and str(grp.get("id") or "") != group_filter:
                    continue
                rows.extend(grp.get("sites") or ())
    elif section == "fake_online_sites":
        rows = list((preview_data.get("focus") or {}).get("fake_online_sites") or ())
    elif section == "single_site_piles":
        single = (preview_data.get("focus") or {}).get("single_site_detail") or {}
        rows = list(single.get("piles") or ())
    elif section == "subhealthy_devices":
        rows = list((preview_data.get("insights") or {}).get("subhealthy_devices") or ())
    else:  # batches
        rows = list((preview_data.get("assets_and_actions") or {}).get("batches") or ())
        if group_filter is not None:
            rows = [row for row in rows if str(row.get("dimension") or "") == group_filter]

    if region_filter is not None:
        if section not in PREVIEW_REGION_FILTER_SECTIONS:
            raise ValueError(f"region filter is not supported for section: {section!r}")
        rows = [row for row in rows if str(row.get("region") or "") == region_filter]
    if query_filter is not None:
        needle = query_filter.casefold()
        rows = [row for row in rows if _matches_preview_query(row, needle)]

    total = len(rows)
    start = (page - 1) * page_size
    end = start + page_size
    items = rows[start:end]
    return {
        "section": section,
        "group": group_filter,
        "region": region_filter,
        "q": query_filter,
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_more": end < total,
    }
