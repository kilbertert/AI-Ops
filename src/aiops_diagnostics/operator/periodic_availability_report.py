"""周期报告装配：模型提供解释，所有计数、关联与百分比均来自冻结的基线。"""

import re
from collections import Counter, defaultdict
from datetime import datetime
from html import escape
from itertools import zip_longest

from aiops_diagnostics.common.i18n import DEFAULT_LANGUAGE, effective_language
from aiops_diagnostics.common.scalar_rules import (
    DEFAULT_DISPLAY_TIMEZONE,
    as_datetime,
    format_stored_time,
    now_utc,
    resolve_display_timezone,
)
from aiops_diagnostics.data.periodic_availability_source import REGION_CODE_FIELDS
from aiops_diagnostics.operator.periodic_availability import clean_periodic_data, clean_periodic_text
from aiops_diagnostics.operator.periodic_availability_attribution import (
    ATTRIBUTION_CATEGORIES,
    _collect_preserved_ids,
    indexed_clusters,
    indexed_offline_events,
    indexed_unrecovered_faults,
)
from aiops_diagnostics.operator.periodic_fault_dictionary import (
    DEFAULT_FAULT_DICTIONARY,
    attribution_category_label,
    format_duration_human,
    format_fault_label,
    format_order_stop_label,
    localize_entry,
    spare_parts_tag_label,
)
from aiops_diagnostics.operator.periodic_report_copy import (
    _finite_number,
    _format_compact_duration,
    _format_display_datetime,
    _format_display_range,
    _format_status_breakdown,
    ledger_label,
    open_fault_suffix,
    report_copy,
    report_timezone,
)

MIN_IDLE_OBSERVATION_SECONDS = 86_400

_UNKNOWN = "insufficient_evidence"
_KPI = {
    "device_time_availability": "设备时间可用率",
    "true_fault_free_order_rate": "真实无故障订单率",
    "total_operational_devices": "运营桩数",
    "total_operational_guns": "运营枪数",
    "total_valid_orders": "有效订单数",
    "unavailable_gun_seconds": "不可用枪秒",
    "reason_code": "分母状态",
}
_FUNNEL = {
    "raw_abnormal_orders": "原始异常单",
    "status_breakdown": "异常订单状态分布",
    "raw_fault_records": "原始故障记录",
    "raw_offline_records": "原始离线记录",
    "stripped_business_stops": "剥离业务停机单",
    "effective_abnormal_orders": "有效异常单",
    "folded_fault_clusters": "折叠故障簇",
    "in_window_offline_events": "窗内离线事件",
    "effective_abnormal_events": "有效异常事件",
}
_DIMS = {
    "firmware_version": "固件版本",
    "protocol": "协议",
    "device_type_name": "设备型号",
    "pile_brand": "桩品牌",
}
_PERIOD = {"daily": "日报", "weekly": "周报", "monthly": "月报"}
_STATUS = {
    "completed": "已完成智能交叉取证",
    "skipped_customer_edge": "本地安全核算",
    "skipped_no_anomalies": "未检出需深度取证的异常",
    "degraded_model_unavailable": "智能扩展取证暂不可用",
    "degraded_timeout_or_budget": "智能扩展取证未完成",
}
_BANNERS = {
    "skipped_customer_edge": (
        "当前处于本地安全核算模式，报告内所有指标均由系统精确统计；"
        "底层设备告警已结合标准协议字典为您翻译为通俗业务原因与现场排查指引。"
    ),
    "skipped_no_anomalies": (
        "本周期全网设备运行平稳，未检出需要深度取证的异常故障或离线隐患，报告内所有指标均由系统精确统计。"
    ),
    "completed": (
        "本周期报告已完成系统精确核算、标准协议字典翻译与智能交叉取证，为您呈现全网运行实况与现场处置指引。"
    ),
}
_DEGRADED = (
    "本次暂未完成智能扩展取证，但报告内所有客观指标均已精确核算，"
    "已知设备故障码均已结合标准协议字典翻译为现场排查指引。"
)
_CAUSE_MEANINGS = {
    "hardware_fault": "告警指向桩体或枪口部件；到场后应先核对具体部位，再决定是否换件。",
    "single_device_network": "通信异常集中在单台设备，应与同站其他桩的连接记录对照。",
    "site_common_cause": "线索指向场站共用的供电、接地或通信条件，宜先从共用设施查起。",
    "rated_parameter_mismatch": "设备的工作条件与登记参数可能不一致，需核对铭牌和实际输出。",
    "firmware_or_protocol_batch": "异常与软件版本或通信批次有关，宜比较同批次设备的表现。",
    "insufficient_evidence": "已记录异常，但现有记录还不能区分设备、车辆或场站侧的原因。",
}
_TITLE = "充电桩场地运维周期可用报告"
_DISPATCH_HEADERS = ("优先级", "场站名称", "核心问题现象（客观事实）", "备件/工具提示", "第一步现场行动")


def _board_rows(kpi, language=DEFAULT_LANGUAGE):
    for key, label in _KPI.items():
        value = kpi.get(key)
        if key == "reason_code":
            if not value:
                continue
            if language != DEFAULT_LANGUAGE:
                value = report_copy(language)["scope_empty" if value == "SCOPE_EMPTY" else "no_assets"]
            elif value == "NO_OPERATIONAL_GUNS":
                value = "无运营枪口（分母为 0）"
            elif value == "SCOPE_EMPTY":
                value = "本期范围内没有授权场站"
        elif key in ("device_time_availability", "true_fault_free_order_rate"):
            value = _percent(value)
        elif key == "unavailable_gun_seconds":
            label = "枪口累计不可用时长"
            n = _finite_number(value)
            if language != DEFAULT_LANGUAGE:
                yield label, format_duration_human(n, language=language) if n is not None and n >= 0 else "—"
                continue
            value = (
                f"{_format_compact_duration(n)}（{int(round(n)):,} 秒）"
                if n is not None and n >= 60
                else _format_compact_duration(n)
            )
        yield label, value


def _funnel_rows(funnel, language=DEFAULT_LANGUAGE):
    for key, label in _FUNNEL.items():
        value = funnel.get(key)
        yield label, _format_status_breakdown(value, language) if key == "status_breakdown" else value


def assemble_periodic_report(
    baseline,
    attribution,
    *,
    language=DEFAULT_LANGUAGE,
    requested_site_ids=None,
    generated_at=None,
    tenant_id=None,
    timezone=DEFAULT_DISPLAY_TIMEZONE,
):
    language = effective_language(language)
    display_tz = resolve_display_timezone(timezone)
    copy = report_copy(language) if language != DEFAULT_LANGUAGE else None
    stamp = generated_at or now_utc()
    if isinstance(stamp, datetime):
        stamp = format_stored_time(stamp)
    start_dt = as_datetime(baseline["window_start"])
    end_dt = as_datetime(baseline["window_end"])
    cutoff_dt = as_datetime(baseline["effective_end"])
    observed_seconds = max(0.0, (cutoff_dt - start_dt).total_seconds()) if start_dt and cutoff_dt else None
    is_partial_window = end_dt is not None and cutoff_dt is not None and cutoff_dt < end_dt
    partial_note = ""
    if is_partial_window:
        partial_note = report_copy(language)["partial_window_note"].format(
            time=_format_display_datetime(cutoff_dt, display_tz),
            duration=_format_compact_duration(observed_seconds, language),
        )
    meta = {
        **{k: baseline[k] for k in ("window_start", "window_end", "period_type", "rule_version")},
        "language": language,
        "scope_mode": "selected" if requested_site_ids is not None else "all",
        "timezone": display_tz,
        "generated_at": stamp,
        "effective_end": baseline["effective_end"],
    }
    if tenant_id is not None:
        meta["tenant_id"] = str(tenant_id)
    overview = dict(
        meta=meta,
        kpi_board={k: baseline[k] for k in _KPI},
        noise_funnel={k: baseline.get(k, baseline["noise_funnel"].get(k)) for k in _FUNNEL},
    )
    ais = {r["cluster_id"]: r for r in attribution.cluster_attributions}
    events = Counter()
    affected = Counter()
    by_device = defaultdict(set)
    chain_counts = defaultdict(Counter)
    chain_first = {}
    protocols = {s["site_id"]: s.get("device_protocols", {}) for s in baseline["sites"]}
    clusters = []
    for rows, id_key in (
        (indexed_clusters(baseline), "cluster_id"),
        (indexed_offline_events(baseline), "event_id"),
    ):
        for row in rows:
            cid = row[id_key]
            ai = ais.get(cid, {})
            sid, dev = str(row["site_id"]), str(row["device_id"])
            if ai.get("category") in ATTRIBUTION_CATEGORIES and ai.get("evidence_chain"):
                category, chain, summary = (
                    ai["category"],
                    [_reader_note(t, language) for t in ai["evidence_chain"]],
                    _reader_note(ai.get("summary", ""), language),
                )
            elif id_key == "cluster_id":
                info = _fault_info(row["error_code"], protocols.get(sid, {}).get(dev), language)
                category, chain, summary = info["category"], info["evidence_chain"], info["ops_action"]
            else:
                category, chain, summary = _UNKNOWN, [], ""
            events[category] += 1
            by_device[sid, dev].add(category)
            if chain:
                text = ("; " if copy else "；").join(chain)
                chain_first.setdefault((category, text), cid)
                chain_counts[category][text] += 1
            clusters.append(
                dict(row, cluster_id=cid, category=category, summary=summary, evidence_chain=chain)
            )

    # 旧模型可用 FC 而非 UF 编号注明未恢复故障，也允许直接沿用已循证归因的故障簇分类与证据链。
    annotated = defaultdict(list)
    for c in clusters:
        if "error_code" not in c:
            continue
        cid = c["cluster_id"]
        ai = ais.get(cid, {})
        verified_ai = ai.get("category") in ATTRIBUTION_CATEGORIES and bool(ai.get("evidence_chain"))
        explicit_note = attribution.unrecovered_fault_notes.get(cid)
        if verified_ai or explicit_note:
            note_text = (
                explicit_note
                or c.get("summary")
                or ("; " if copy else "；").join(c.get("evidence_chain", ()))
            )
            cluster_cat = c["category"] if verified_ai else None
            annotated[_fault_key(c)].append((c, note_text, cluster_cat, tuple(c.get("evidence_chain", ()))))
    faults_by_site = defaultdict(list)
    for f in indexed_unrecovered_faults(baseline):
        sid, fid = str(f["site_id"]), f["fault_id"]
        info = _fault_info(f["error_code"], protocols.get(sid, {}).get(str(f["device_id"])), language)
        note = attribution.unrecovered_fault_notes.get(fid)
        category = attribution.unrecovered_fault_categories.get(fid)
        matched_chain = None
        if not note or category not in ATTRIBUTION_CATEGORIES:
            fault_times = tuple(t for t in (f.get("fault_time"), f.get("latest_fault_time")) if t)
            for c, cluster_note, cluster_cat, cluster_chain in annotated.get(_fault_key(f), ()):
                if any(c["first_fault_time"] <= t <= c["last_fault_time"] for t in fault_times):
                    if not note and cluster_note:
                        note = cluster_note
                    if category not in ATTRIBUTION_CATEGORIES and cluster_cat in ATTRIBUTION_CATEGORIES:
                        category = cluster_cat
                        matched_chain = list(cluster_chain) if cluster_chain else None
                    break
        if category in ATTRIBUTION_CATEGORIES and (note or matched_chain):
            info.update(category=category, evidence_chain=matched_chain or [note])
        faults_by_site[sid].append(
            dict(
                f,
                **info,
                category_label=attribution_category_label(info["category"], language),
                diagnosis_note=_reader_note(note, language) or info["ops_action"],
            )
        )

    warnings = defaultdict(list)
    for r in baseline.get("full_sub_health_candidates", baseline["sub_health_candidates"]):
        sid, dev = str(r["site_id"]), str(r["device_id"])
        warnings[sid].append(
            _warning(r, protocols.get(sid, {}).get(dev), attribution.sub_health_advice.get(dev), language)
        )
    dispatch_by_site = {}
    stations = []
    for site in baseline["sites"]:
        sid = str(site["site_id"])
        for dev, n in site["abnormal_orders_by_device"].items():
            cats = by_device.get((sid, dev), set()) - {_UNKNOWN}
            affected[next(iter(cats)) if len(cats) == 1 else _UNKNOWN] += n
        faults = faults_by_site[sid]
        offline = [
            dict(
                row,
                offline_duration_display=_format_compact_duration(row["offline_seconds"])
                if not copy
                else format_duration_human(row["offline_seconds"], language=language),
            )
            for row in site["continuously_offline_devices"]
        ]
        record, rank, diagnosis = _dispatch_site(
            site,
            faults,
            offline,
            warnings[sid],
            baseline["period_type"],
            baseline["effective_end"],
            observed_seconds,
            language,
            display_tz,
        )
        if record and rank:
            dispatch_by_site[sid] = (rank, record)
        stations.append(
            dict(
                **{
                    k: site[k]
                    for k in (
                        "site_id",
                        "site_name",
                        "total_operational_devices",
                        "total_operational_guns",
                        "total_valid_orders",
                        "effective_abnormal_orders",
                        "device_time_availability",
                        "true_fault_free_order_rate",
                    )
                },
                **{k: site[k] for k in ("site_address", "device_roster", *REGION_CODE_FIELDS) if k in site},
                dispatch_level=rank,
                predominant_models=site["device_models"],
                unrecovered_hardware_faults=faults,
                continuously_offline_devices=offline,
                site_summary=(" " if copy else "").join(
                    filter(None, (diagnosis, _reader_note(attribution.site_narratives.get(sid), language)))
                ),
                diagnosis_lead=record["diagnosis_lead"]
                if record
                else (copy["act1"] if copy else "核对异常订单的停机记录")
                if site["effective_abnormal_orders"]
                else "",
                idle_only=bool(record and record.get("idle_only")),
            )
        )
    stations.sort(
        key=lambda s: (
            s["dispatch_level"] or "P3",
            -int(bool(s["unrecovered_hardware_faults"] and s["continuously_offline_devices"])),
            -max((r["offline_seconds"] for r in s["continuously_offline_devices"]), default=0),
            -len(s["unrecovered_hardware_faults"]),
            -s["effective_abnormal_orders"],
            s["site_id"],
        )
    )
    priorities = {level: [] for level in ("P0", "P1", "P2")}
    for station in stations:
        entry = dispatch_by_site.get(str(station["site_id"]))
        if entry:
            rank, record = entry
            priorities[rank].append(record)
    overview.update(
        _overview(baseline, priorities, attribution, partial_note)
        if not copy
        else _local_overview(baseline, priorities, attribution, language, partial_note)
    )
    total = baseline["effective_abnormal_events"]
    chains = {
        cat: [
            (
                f"{text} ({chain_first[cat, text]}; ×{count})"
                if count > 1
                else f"{text} ({chain_first[cat, text]})"
            )
            if copy
            else (
                f"{text}（{chain_first[cat, text]} 等 {count} 起）"
                if count > 1
                else f"{text}（{chain_first[cat, text]}）"
            )
            for text, count in counts.items()
        ]
        for cat, counts in chain_counts.items()
    }
    categories = [
        dict(
            category=k,
            label=attribution_category_label(k, language),
            event_count=events[k],
            affected_abnormal_orders=affected[k],
            percentage=round(100 * events[k] / total, 2) if total else 0,
            summary=(
                _reader_note(attribution.category_summaries.get(k), language)
                or (copy[k] if copy else _CAUSE_MEANINGS[k])
            )
            if events[k]
            else (copy["no_cause"] if copy else "本周期未检出此类异常。"),
            evidence_chain=chains.get(k, []),
        )
        for k in ATTRIBUTION_CATEGORIES
    ]
    if (
        sum(r["event_count"] for r in categories) != total
        or sum(r["affected_abnormal_orders"] for r in categories) != baseline["effective_abnormal_orders"]
    ):
        raise ValueError("六类归因分布与基线不守恒")
    slices = baseline.get("full_stability_slices", baseline["stability_slices"])
    governance, repairs = _localized_ledger(slices, copy) if copy else _ledger(slices)
    insights = [_reader_note(t, language) for t in attribution.stability_insights]
    quality = dict(
        sub_health_warnings=sorted(
            (w for group in warnings.values() for w in group),
            key=lambda r: (-r["trigger_count"], r["site_id"], r["device_id"]),
        ),
        stability_assessment={
            "slices": slices,
            "ledger_governance": governance,
            "insights": [*insights, *repairs],
        },
        next_period_priorities=[
            *(
                [_reader_note(t, language) for t in attribution.next_period_priorities]
                or [
                    (copy["act0"] if any(priorities.values()) else copy["act_ok"])
                    if copy
                    else "优先复核本期派单，核对故障是否已恢复，再比较反复报错的设备是否好转。"
                    if any(priorities.values())
                    else "下期沿用相同口径比较设备可用时间和充电表现。"
                ]
            ),
            *repairs,
        ],
    )
    sections = dict(
        overview=overview,
        root_cause_distribution={"categories": categories, "cluster_attributions": clusters},
        site_operations=stations,
        quality_insights=quality,
    )
    preserved = _collect_preserved_ids(baseline)
    sections = clean_periodic_data(sections, preserve=preserved, max_string_length=None)
    return dict(
        baseline,
        phase="phase1_full_report",
        ai_diagnosis_status=attribution.status,
        ai_diagnosis_trace={**attribution.trace, "degradation_reason": attribution.degradation_reason},
        generated_at=stamp,
        sections=sections,
        report_markdown=_markdown(
            sections,
            clean_periodic_data(
                baseline.get("abnormal_order_samples") or (),
                preserve=preserved,
                max_string_length=None,
            ),
            language=language,
            preserve=preserved,
        ),
    )


def _fault_key(fault):
    return tuple(str(fault[k]) for k in ("site_id", "device_id", "child_device_id", "error_code"))


def _fault_info(code, protocol, language=DEFAULT_LANGUAGE):
    entry = DEFAULT_FAULT_DICTIONARY.lookup_fault(code, protocol=protocol, language=language)
    category = entry.root_cause_category if entry else _UNKNOWN
    label = format_fault_label(code, protocol=protocol, language=language)
    if language != DEFAULT_LANGUAGE:
        return dict(
            category=category,
            standard_error_name=entry.standard_name if entry else label,
            error_code_display=label,
            evidence_chain=[label] if category != _UNKNOWN else [],
            spare_parts_tag=entry.spare_parts_tag if entry else spare_parts_tag_label("现场排查", language),
            ops_action=entry.ops_action if entry else report_copy(language)["act0"],
        )
    return {
        "category": category,
        "standard_error_name": entry.standard_name if entry else "未收录故障码",
        "error_code_display": label,
        "evidence_chain": [f"{label}符合协议字典中此类告警的定义"] if category != _UNKNOWN else [],
        "spare_parts_tag": entry.spare_parts_tag if entry else "现场排查",
        "ops_action": entry.ops_action if entry else "核对现场告警与恢复记录。",
    }


def _warning(row, protocol, ai_advice, language=DEFAULT_LANGUAGE):
    codes = row.get("top_error_codes") or ()
    entries = dict.fromkeys(
        e for code in codes for e in DEFAULT_FAULT_DICTIONARY.lookup_fault_entries(code, protocol=protocol)
    )
    if language != DEFAULT_LANGUAGE:
        c = report_copy(language)
        actions = ([_reader_note(ai_advice, language)] if ai_advice else []) + [
            localize_entry(e, language).ops_action for e in entries
        ]
        if (_finite_number(row.get("trigger_count")) or 0) >= 50:
            actions.insert(0, c["warning_high"])
        return dict(
            row,
            site_name=row.get("site_name") or c["unknown"],
            risk_pattern_label=c[
                {
                    "both": "risk_both",
                    "high_frequency_self_healing_jitter": "risk_fault",
                    "frequent_offline_reconnect": "risk_offline",
                }.get(row.get("risk_pattern"), "p2")
            ],
            top_error_codes_display="; ".join(
                format_fault_label(code, protocol=protocol, language=language) for code in codes
            )
            or "—",
            advice=" ".join(actions) or c["act2"],
        )
    advice = [_reader_note(ai_advice)] if ai_advice else []
    if (_finite_number(row.get("trigger_count")) or 0) >= 50:
        advice.append("高危抽风：本周期累计触发至少 50 次，请优先跟踪。")
    advice.extend(e.ops_action for e in entries)
    if not row.get("site_name"):
        advice.append("核查是否为测试桩，并确认设备所属场站。")
    return dict(
        row,
        site_name=row.get("site_name") or "未归属场站（建议核查是否为测试桩）",
        risk_pattern_label={
            "both": "频繁报错自愈伴随掉线重连",
            "high_frequency_self_healing_jitter": "频繁报错自愈",
            "frequent_offline_reconnect": "频繁掉线重连",
        }.get(row.get("risk_pattern"), "待核查的反复异常"),
        top_error_codes_display="；".join(format_fault_label(c, protocol=protocol) for c in codes) or "—",
        advice=" ".join(advice) or "核对单枪告警与整桩重连的时间，找出反复触发的原因。",
    )


# 以字典的标准码（不是译后的名称）选择备件；别名与组合位仍由协议字典解析。
_PART_KITS = {
    "0x02": "rectifier",
    "0x08": "meter",
    "0x40": "contactor",
    "0x200": "cable",
    "ConnectorLockFailure": "lock",
    "PowerMeterFailure": "meter",
    "PowerSwitchFailure": "switch",
}


def _local_dispatch(site, faults, offline, warnings, level, language, timezone=DEFAULT_DISPLAY_TIMEZONE):
    c = report_copy(language)
    name = site.get("site_name") or site["site_id"]
    orders = site["total_valid_orders"]
    availability = _percent(site["device_time_availability"])
    if not level:
        text = c["site_quiet"].format(site=name, devices=site["total_operational_devices"], orders=orders)
        if site["effective_abnormal_orders"]:
            text += " " + c["act1"]
        return None, None, text
    idle = level == "P2" and not warnings
    action = c["act_idle" if idle else "act" + level[-1]]
    facts = []
    tools = []
    if faults:
        kits = {}
        for f in faults:
            protocol = (site.get("device_protocols") or {}).get(str(f.get("device_id")))
            for entry in DEFAULT_FAULT_DICTIONARY.lookup_fault_entries(
                f.get("error_code"), protocol=protocol
            ):
                if kit := _PART_KITS.get(entry.raw_codes[0]):
                    kits.setdefault(kit, f)
        first_kit = next(iter(kits), None)
        first = kits[first_kit] if first_kit else faults[0]
        facts.append(
            c["case_fault"].format(
                time=_format_display_datetime(first.get("fault_time"), timezone),
                device=first.get("device_code") or first["device_id"],
                fault=first["error_code_display"],
            )
        )
        action = c["check_" + first_kit] if first_kit else first["ops_action"]
        tools.extend(c["part_" + kit] for kit in kits)
        if not tools and any(
            f["spare_parts_tag"] != spare_parts_tag_label("无需备件", language) for f in faults
        ):
            tools.append(c["tool_meter"])
    if offline:
        first = max(offline, key=lambda row: row.get("offline_seconds") or 0)
        facts.append(
            c["offline_fact"].format(
                device=first.get("device_code") or first["device_id"],
                time=_format_display_datetime(first.get("offline_time"), timezone),
                duration=first["offline_duration_display"],
            )
        )
        tools.append(c["tool_meter"])
    elif level == "P1":
        facts.append(
            c["case_p1"].format(
                orders=orders, abnormal=site["effective_abnormal_orders"], availability=availability
            )
        )
        tools.append(c["tool_connector"])
    elif warnings and level == "P2":
        worst = max(warnings, key=lambda row: row["trigger_count"])
        facts.append(
            c["warning_fact"].format(
                device=worst.get("device_code") or worst["device_id"],
                faults=worst["fault_trigger_count"],
                resets=worst["offline_reconnect_count"],
            )
        )
        tools.append(c["tool_log"])
    elif idle:
        facts.append(c["idle_fact"])
    parts = "; ".join(dict.fromkeys(tools)) or spare_parts_tag_label("无需备件", language)
    reason = " ".join(facts)
    text = " ".join(
        (
            c["site_scope"].format(site=name, availability=availability, orders=orders),
            reason,
            action,
            c["site_kit"].format(parts=parts),
        )
    )
    return (
        dict(
            site_id=site["site_id"],
            site_name=name,
            reason=reason,
            spare_parts_guidance=parts,
            action=action,
            diagnosis_lead=c["lead" + level[-1]],
            idle_only=idle,
        ),
        level,
        text,
    )


def _dispatch_site(
    site,
    faults,
    offline,
    warnings,
    period,
    cutoff,
    observed_seconds,
    language=DEFAULT_LANGUAGE,
    timezone=DEFAULT_DISPLAY_TIMEZONE,
):
    devices = site["total_operational_devices"]
    model = next((m["device_type_name"] for m in site["device_models"] if m["device_type_name"]), None)
    avail, rate = site["device_time_availability"], site["true_fault_free_order_rate"]
    orders, abnormal = site["total_valid_orders"], site["effective_abnormal_orders"]
    gun_issue = any(
        entry.raw_codes[0] in {"187", "69", "EVDisconnected"}
        for code in site.get("abnormal_stop_codes", {})
        if (entry := DEFAULT_FAULT_DICTIONARY.lookup_order_stop(code))
    )
    idle = (
        period in ("weekly", "monthly")
        and (observed_seconds is None or observed_seconds >= MIN_IDLE_OBSERVATION_SECONDS)
        and site["total_operational_guns"] > 0
        and avail == 1
        and not orders
    )
    hard_to_charge = (
        orders
        and avail is not None
        and avail >= 0.98
        and (gun_issue or (rate is not None and rate < 0.90 and abnormal >= 2))
    )
    if language != DEFAULT_LANGUAGE:
        level = "P0" if faults or offline else "P1" if hard_to_charge else "P2" if warnings or idle else None
        return _local_dispatch(site, faults, offline, warnings, level, language, timezone)
    intro = f"站内共有 {devices} 台运营桩" + (f"，以 {model} 型号为主" if model else "，型号尚待补录")
    intro += (
        f"，本期设备在线通电时间占比为 {_percent(avail)}"
        if avail is not None
        else "，本期没有可计算在线通电时间的运营枪口"
    )
    intro += (
        f"；共记录 {orders} 笔有效订单，其中 {abnormal} 笔出现异常。"
        if orders
        else "；本周期尚无有效充电订单。"
    )
    details = []
    if faults or offline:
        level = "P0"
        facts, tools, steps = [], [], []
        if faults:
            # 优先提示需携带的备件，其余故障逐项保留在本站明细。
            f = next((f for f in faults if "需带备件" in f["spare_parts_tag"]), faults[0])
            names = "、".join(dict.fromkeys(x["standard_error_name"] for x in faults))
            facts.append(f"{len(faults)} 项故障尚未恢复：{names}")
            since, until = as_datetime(f["fault_time"]), as_datetime(cutoff)
            elapsed = _format_compact_duration((until - since).total_seconds()) if since and until else None
            dev_label = f"{f['device_code']} 号桩" if f.get("device_code") else "现场设备"
            details.append(
                f"{_format_display_datetime(f['fault_time'], timezone)}，"
                f"{dev_label}报出{f['error_code_display']}，"
                + (f"已持续{elapsed}仍未恢复" if elapsed else "截至统计时仍未恢复")
            )
            for x in faults:
                if "需带备件" in x["spare_parts_tag"]:
                    tools.append(
                        "同型号整流模块"
                        if "整流模块" in x["standard_error_name"]
                        else f"{x['standard_error_name']}对应的同型号备件"
                    )
            if not tools and all(x["spare_parts_tag"] == "无需备件" for x in faults):
                tools.append("无需备件")
            if not tools:
                tools.append("万用表与现场告警记录")
            steps.append(f["ops_action"].removeprefix("携带同型号整流模块，").rstrip("。"))
        if offline:
            r = max(offline, key=lambda row: row["offline_seconds"])
            duration = _format_compact_duration(r["offline_seconds"])
            facts.append(f"{len(offline)} 台桩持续失联，最长{duration}")
            off_label = f"{r['device_code']} 号桩" if r.get("device_code") else "失联设备"
            details.append(
                f"{off_label}自 {_format_display_datetime(r['offline_time'], timezone)} 起已失联{duration}"
            )
            if not any("万用表" in t for t in tools):
                tools.append("万用表")
            steps.append("请现场电工先核对失联桩的空开供电，再查看通信指示灯")
        reason = "；".join(facts)
        if avail == 0 and offline:
            reason = "全站枪口本期无可用时长；" + reason
        parts = "、".join(dict.fromkeys(tools))
        action = "；".join(steps) + "。"
        lead = "备好" + parts if parts != "无需备件" else "无需备件，先确认现场安全"
        lead += "，先查失联桩供电" if offline else "，核对未恢复告警"
        if any("整流模块" in x["standard_error_name"] for x in faults):
            lead = "备好同型号整流模块" + ("，同时排查失联桩供电" if offline else "，先查输入供电再决定更换")
        elif any("过压/欠压" in x["standard_error_name"] for x in faults) and not any(
            "需带备件" in x["spare_parts_tag"] for x in faults
        ):
            lead = "暂不拆机换件，先在晚间高峰测压" + ("并核查失联供电" if offline else "")
        elif faults and all("急停按钮动作" in x["standard_error_name"] for x in faults) and not offline:
            lead = "无需备件，确认安全后联系现场复位急停按钮"
    elif hard_to_charge:
        level, parts = "P1", "枪头清洁工具、锁扣与针脚备件"
        reason = f"设备在线通电时间占 {_percent(avail)}，但 {orders} 笔有效订单中有 {abnormal} 笔异常"
        lead = "警惕假在线，先查枪头与针脚，不盲目换主板"
        details.append("从后台看设备仍在线，但车主插枪后并不一定能顺利充电")
        action = "先查看枪头是否进水、锁扣是否卡滞，再检查信号针脚有无氧化或缩针。"
    elif warnings:
        level, parts = "P2", "巡检记录、万用表"
        w = max(warnings, key=lambda row: row["trigger_count"])
        reason = f"{len(warnings)} 台设备反复报错或重连，单桩最多 {w['trigger_count']} 次"
        if idle:
            reason += "，设备在线但本期没有有效订单"
        lead = "设备反复自行恢复，安排预防性巡检"
        warn_label = f"{w['device_code']} 号桩" if w.get("device_code") else "重点设备"
        details.append(
            f"{warn_label}本期触发 {w['fault_trigger_count']} 次故障，"
            f"并有 {w['offline_reconnect_count']} 次离线重连"
        )
        action = (
            "对照告警发生时段安排巡检。"
            + w["advice"].removeprefix("高危抽风：本周期累计触发至少 50 次，请优先跟踪。").strip()
        )
    elif idle:
        level, parts, lead = "P2", "无需备件", "先看车位是否能正常驶入"
        reason = "设备 100% 在线通电，但本周期无有效充电订单"
        action = "逐站核查是否存在燃油车占位、地锁未开或施工围挡。"
    else:
        return (
            None,
            None,
            intro
            + (
                "请从异常订单的停机记录入手，核对车主是在启动时失败，还是充电中途停止。"
                if abnormal
                else "本期未触发维修或巡检条件。"
            ),
        )
    impact = _format_compact_duration(site["unavailable_gun_seconds"])
    diagnosis = intro + ("；".join(details) + "。" if details else "")
    if faults or offline:
        diagnosis += f"把各枪口不能服务的时间加在一起，本站本期损失了{impact}的可用时间。"
    diagnosis += f"进场准备：{parts}；{action}"
    return (
        dict(
            site_id=site["site_id"],
            site_name=site["site_name"] or "未命名场站",
            reason=reason,
            spare_parts_guidance=parts,
            action=action,
            diagnosis_lead=lead,
            idle_only=bool(level == "P2" and idle and not warnings),
        ),
        level,
        diagnosis,
    )


def _protocol_as_brand(value):
    return re.fullmatch(r"(?:YKC|OCPP)(?:[ /_-]*v?\d[\d.]*[a-z]?)?", value.strip(), re.I)


def _ledger(slices):
    if not slices["firmware_version"]:
        return [
            "本期没有运营桩可供比较，无法判断哪一批设备更稳定。",
            "目前没有可核对的运营资产资料。后续接入设备时，可在首次巡检中一并登记厂商、型号、通信协议和固件版本。",
        ], []
    findings = []
    for dim in ("firmware_version", "pile_brand", "device_type_name"):
        rows = slices[dim]
        n = sum(
            r["total_operational_devices"]
            for r in rows
            if r["attribute_value"] == "未知"
            or (dim == "pile_brand" and _protocol_as_brand(r["attribute_value"]))
        )
        if n:
            total = sum(r["total_operational_devices"] for r in rows)
            problem = "缺少可核实的" + _DIMS[dim]
            findings.append(f"{n} 台运营桩{problem}，占 {_percent(n / total)}。")
            if dim == "pile_brand":
                misplaced = [r["attribute_value"] for r in rows if _protocol_as_brand(r["attribute_value"])]
                if misplaced:
                    findings.append(f"品牌栏里出现了通信协议名（{'、'.join(misplaced)}），不能把它当作厂商。")
    repair = (
        (
            "".join(findings) + "这些空缺会让不同厂商或固件批次的故障率难以比较，也不容易选准需要升级的设备。"
            "建议在日常巡检时，请实施和维保同事对照铭牌和设备页面，逐台补录真实厂商、型号与固件版本。"
        )
        if findings
        else ""
    )
    models = slices["device_type_name"]
    batch = max(models, key=lambda r: r["total_operational_devices"], default=None)
    performance = (
        (
            f"按在营数量看，{batch['attribute_value']} 这一型号分组覆盖 "
            f"{batch['total_operational_devices']} 台桩，"
            f"其中 {batch['affected_fault_devices']} 台有过故障，"
            f"占 {_percent(batch['fault_device_ratio'])}。"
            "这个比例衡量的是有多少台设备受过影响，并不是每次充电出错的概率；比较批次时也要看各组有多少台在营桩。"
        )
        if batch
        else "本期没有型号分组可供比较，暂不评价批次表现。"
    )
    if batch and batch["affected_fault_devices"] == 0:
        performance += "本期这个分组未见故障记录，可继续作为下期比较的参照。"
    return [
        performance,
        repair
        or "台账中的厂商、型号与固件版本均有登记，未发现将协议名当作品牌的情况。"
        "采购比较和升级排期可以从这些分组入手，后续换件或升级时记得同步更新记录。",
    ], ["巡检时补录缺失或误填的资产资料。"] if repair else []


def _overview(b, priorities, attribution, partial_note):
    avail, rate = b["device_time_availability"], b["true_fault_free_order_rate"]
    valid, abnormal = b["total_valid_orders"], b["effective_abnormal_orders"]
    if avail is None:
        tone = "本期缺少可用于衡量设备在线时间的运营枪口"
    elif rate is None:
        tone = "本期可以观察设备状态，但还没有订单印证车主的实际体验"
    elif min(avail, rate) >= 0.98:
        tone = "设备大部分时间可用，车主充电也大多顺利"
    elif avail < 0.90 and rate < 0.90:
        tone = "本期设备可用时间和车主充电体验同时承压"
    elif avail < rate:
        tone = "车主完成充电的比例高于设备时间可用率，运营上应先关注哪些枪口长时间不能服务"
    elif rate == avail:
        tone = "设备可用时间和车主充电体验均有改善空间，应对照告警与订单逐站排查"
    else:
        tone = "车主顺利充上电的比例没有跟上设备的在线表现，值得从异常订单倒查现场"
    experience = (
        f"车主扫码后顺利充上电的比例为 {_percent(rate)}：{valid} 笔有效订单中，"
        f"{valid - abnormal} 笔顺利完成，另有 {abnormal} 笔出现有效异常。"
        if valid
        else "本期有效订单为 0 笔，顺利完成与有效异常的订单也均为 0 笔，不能据此判断车主充电成功率。"
    )
    availability = (
        f"设备在线通电时间占比为 {_percent(avail)}"
        if avail is not None
        else "没有运营枪口可计算设备在线通电时间占比"
    )
    lines = [
        f"{tone}。本期覆盖 {len(b['sites'])} 个场站、"
        f"{b['total_operational_devices']} 台运营桩和 "
        f"{b['total_operational_guns']} 把运营枪，{availability}；{experience}{partial_note}"
    ]
    alarms = sum(c["trigger_count"] for s in b["sites"] for c in s["fault_clusters"])
    idle = sum(row["idle_only"] for row in priorities["P2"])
    lines.append(
        "为避免把正常停机当作故障，系统先从 "
        f"{b['noise_funnel']['raw_abnormal_orders']} 笔原始异常单中剔除了 "
        f"{b['noise_funnel']['stripped_business_stops']} 笔"
        "余额不足、充满自停或车主主动结束等业务停机单。"
        "随后按枪口、告警原因和发生时间，"
        f"将本期新发的 {alarms} 条告警合并为 {b['folded_fault_clusters']} 起故障事件，"
        "避免同一次故障反复派人。"
        f"按站分级后，P0 紧急抢修有 {len(priorities['P0'])} 站，"
        f"P1 充电体验排查有 {len(priorities['P1'])} 站，"
        f"P2 隐患与闲置跟踪有 {len(priorities['P2'])} 站，"
        f"其中 {idle} 站仅因设备可用却没有订单而列入。"
    )
    duration = _format_compact_duration(b["unavailable_gun_seconds"])
    explanation = (
        f"设备在线通电率看的是枪口有多少时间可以提供服务，本期各枪口因故障或离线累计不可用{duration}。"
        "车主充电成功率则从有效订单出发，看有多少笔没有因异常受阻。"
        "两者要放在一起读：如果设备长时间在线，车主却频繁充不上电，就要警惕“假在线”，"
        "先查枪头连接和启动记录，而不是只看后台绿灯。"
    )
    return dict(
        status_banner=_BANNERS.get(attribution.status, _DEGRADED),
        plain_summary_lines=lines,
        global_summary=_reader_note(attribution.global_summary) or "".join(lines),
        dispatch_priorities=priorities,
        unavailable_gun_seconds_display=duration,
        kpi_explanations=[explanation],
        kpi_interpretation=explanation,
        dispatch_intro="下表按问题对场站营收和车主口碑的影响排序，先抢修，再查充电体验，最后跟踪隐患与闲置。运营主管可直接截图转发区域维保群，请负责人按顺序核查、记录结果并逐项销项。",
    )


def _cell(value):
    if value is None:
        return "—"
    if isinstance(value, dict):
        value = "；".join(f"{k}：{v}" for k, v in value.items())
    return escape(str(value)).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def _percent(ratio):
    value = _finite_number(ratio)
    return "—" if value is None else f"{value * 100:.2f}%"


def _percent_points(points):
    value = _finite_number(points)
    return "—" if value is None else f"{value:.2f}%"


def _table(headers, rows):
    def line(values):
        return "| " + " | ".join(_cell(v) for v in values) + " |"

    return [line(headers), line(["---"] * len(headers)), *(line(row) for row in rows), ""]


def _duration_detail(seconds):
    n = _finite_number(seconds)
    if n is None or n < 0:
        return "—"
    return f"约 {n / 86400:.1f} 天（{int(n) if n.is_integer() else n:,} 秒）"


def _scope_label(meta, sites, language, site_ids=None, *, compact=False, preserve=()):
    c = report_copy(language)
    if site_ids is None and (meta or {}).get("scope_mode") != "selected":
        return (
            c["all_sites"] if compact or language == DEFAULT_LANGUAGE else f"{c['all_sites']} ({len(sites)})"
        )
    if not sites:
        return c["selected_scope"]
    label = (
        c["selected"].format(n=len(sites)) if compact or language != DEFAULT_LANGUAGE else c["selected_scope"]
    )
    site = sites[0] if len(sites) == 1 else {}
    if site.get("site_name"):
        name = clean_periodic_text(str(site["site_name"]), preserve=preserve)
        name = " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f|]", " ", name).split())
        if name:
            return name if compact else label + ("：" if language == DEFAULT_LANGUAGE else ": ") + name
    if compact and site.get("site_id") is not None:
        return clean_periodic_text(str(site["site_id"]), key="site_id", preserve=preserve)
    return label


def _subtitle(meta, sites, kpi, language=DEFAULT_LANGUAGE, timezone=None, site_ids=None, preserve=()):
    tz = resolve_display_timezone(timezone or (meta or {}).get("timezone"))
    end = as_datetime(meta.get("window_end"))
    cutoff = as_datetime(meta.get("effective_end"))
    dates = _format_display_range(meta.get("window_start"), meta.get("window_end"), language, tz)
    scope = _scope_label(meta, sites, language, site_ids, preserve=preserve)
    if language != DEFAULT_LANGUAGE:
        c = report_copy(language)
        parts = [
            dates,
            scope,
            f"{c['devices']}: {kpi.get('total_operational_devices', '—')}",
            f"{c['guns']}: {kpi.get('total_operational_guns', '—')}",
        ]
        if end and cutoff and cutoff < end:
            parts.append(c["cutoff"].format(time=_format_display_datetime(cutoff, tz)))
        return " | ".join(parts)
    if end and cutoff and cutoff < end:
        dates += f"（统计截至 {_format_display_datetime(cutoff, tz)}）"
    return (
        f"统计周期：{dates}｜ 运营范围：{scope}（共 {len(sites)} 个场站 / "
        f"{kpi.get('total_operational_devices', '—')} 台运营桩 / "
        f"{kpi.get('total_operational_guns', '—')} 把运营枪）"
    )


def _dispatch_rows(priorities, language=DEFAULT_LANGUAGE):
    idle = []
    for level in ("P0", "P1", "P2"):
        for row in priorities.get(level) or ():
            if not isinstance(row, dict):
                continue
            if row.get("idle_only") and level == "P2":
                idle.append(row)
            else:
                yield (level, row)
    if idle:
        if language != DEFAULT_LANGUAGE:
            names = ", ".join(str(r.get("site_name") or r.get("site_id") or "—") for r in idle)
            yield (
                "P2",
                dict(
                    idle[0],
                    site_name=f"{report_copy(language)['idle']} ({len(idle)}): {names}"
                    if len(idle) > 1
                    else names,
                ),
            )
            return
        names = "、".join(r["site_name"] for r in idle)
        yield (
            "P2",
            dict(idle[0], site_name=f"{len(idle)} 个零订单闲置场站（{names}）" if len(idle) > 1 else names),
        )


def _dispatch_text(value):
    return re.sub(r"(?<!\d)\d{19}(?!\d)", "（编号见明细）", _reader_note(str(value or "—")))


def _with_id(code, identifier):
    return str(code or "—") + (f"\nID: {identifier}" if identifier is not None and identifier != "" else "")


def _cause_comment(categories, sites, start):
    start = as_datetime(start)
    cross = start and any(
        (first := as_datetime(f.get("fault_time"))) and first < start
        for s in sites
        for f in (s.get("unrecovered_hardware_faults") or ())
    )
    scope = (
        "仍有跨窗未恢复故障，已在第二章逐站列出，不重复计入本期新发事件。"
        if cross
        else "表内按本期新发的故障事件和离线事件计数，同一次故障反复报警不会被算作多起。"
    )
    unknown = next((r for r in categories if r.get("category") == _UNKNOWN), {})
    why = (
        "有些记录只说明设备一度离线，或只能将异常订单关联到同一台桩，无法据此判定是网络还是硬件出了问题。"
        if unknown.get("event_count") or unknown.get("affected_abnormal_orders")
        else "发生异常的订单按同站同桩关联，因此波及订单数和故障事件数不能相加。"
    )
    if not any(r.get("event_count") or r.get("affected_abnormal_orders") for r in categories):
        return scope + "本期六类归因中新发事件和波及异常订单均为零，无须为凑齐分类另作推断。"
    return scope + why + "排班时优先处理已经锁定的故障，反复抖动的设备安排复查，证据不足的记录留待现场核实。"


def _warning_comment(warnings):
    if not warnings:
        return (
            "本期未检出高频反复报错自愈或频繁掉线重连的设备。一次短暂掉线并不等于设备老化。"
            "巡检时可以留意同一枪口是否总在相近时段报错。若下期出现反复，再把告警与现场用电情况对照。"
        )
    sentences = [
        "有些桩报错后很快恢复，下次巡查时看起来仍能充电。"
        "若保护动作让继电器或接触器反复分合，触点可能加快磨损；仅有通信重连则不能判定部件已经老化。"
    ]
    labels = " ".join(str(r.get("top_error_codes_display") or "") for r in warnings)
    if "过压/欠压" in labels:
        sentences.append("对触发电压保护的设备，尤其在民宿或景区站，请电工在晚间用电高峰测量输入电压。")
    if "接地" in labels or "导引" in labels:
        sentences.append("出现接地或导引异常时，请电工断电后核查配电箱地线是否松动，同时查看枪口是否受潮。")
    if any(not r.get("site_name") or r["site_name"].startswith("未归属场站") for r in warnings):
        sentences.append("未绑定场站的设备请先核实归属，避免测试桩的重复告警持续挤占巡检时间。")
    defaults = [
        "先把发生时间与充电记录对齐，区分同一枪反复保护和整桩短暂失联。",
        "下次到站时优先复查触发次数最多的设备，并记录处理前后的变化。",
    ]
    sentences.extend(defaults[: max(0, 3 - len(sentences))])
    return "".join(sentences)


def _reading_blocks(sections, samples=(), language=DEFAULT_LANGUAGE, timezone=None):
    """三个阅读版本共用正文顺序与行集合；没有表头的块直接排自然段。"""
    tz = report_timezone({"sections": sections}, timezone)
    if language != DEFAULT_LANGUAGE:
        yield from _local_blocks(sections, samples, language, tz)
        return
    o = sections["overview"]
    sites = sections.get("site_operations") or []
    kpi, funnel = o.get("kpi_board") or {}, o.get("noise_funnel") or {}
    lines = list(o.get("plain_summary_lines") or ())
    if o.get("status_banner"):
        yield "", (), [o["status_banner"]]
    yield "一、整体运营大盘与行动分级（运营概览）", (), lines
    if (brief := o.get("global_summary")) and brief not in ("".join(lines), "\n".join(lines)):
        yield "交叉取证补充", (), [brief]
    yield (
        "1.1 核心经营指标与去噪漏斗",
        ("指标", "结果", "去噪环节", "数量"),
        [a + b for a, b in zip_longest(_board_rows(kpi), _funnel_rows(funnel), fillvalue=("", ""))],
    )
    yield (
        "",
        (),
        [o["kpi_interpretation"]] if o.get("kpi_interpretation") else o.get("kpi_explanations") or [],
    )
    yield "1.2 本期紧急派单分级清单", (), [o["dispatch_intro"]] if o.get("dispatch_intro") else []
    dispatch = [
        (
            level,
            *(_dispatch_text(r.get(k)) for k in ("site_name", "reason", "spare_parts_guidance", "action")),
        )
        for level, r in _dispatch_rows(o.get("dispatch_priorities") or {})
    ]
    if dispatch:
        yield "", _DISPATCH_HEADERS, dispatch
    else:
        yield "", (), ["本期无触发派单的场站。"]
    yield (
        "二、重点异常场站运维实况（场站运营明细）",
        (),
        [
            "下面按问题严重程度逐站梳理，先看影响营业的故障，再看充电体验和反复报错的设备。每张诊断卡都列出到场第一步，并把未恢复故障、持续失联设备和发生时间放在一起，便于工程师按桩号找到现场。"
        ],
    )
    yield "2.1 逐站现场诊断", (), []
    idle, quiet = [], []
    for s in sites:
        name = s.get("site_name") or "未命名场站"
        faults, offline = (
            s.get("unrecovered_hardware_faults") or [],
            s.get("continuously_offline_devices") or [],
        )
        if s.get("idle_only"):
            idle.append(name)
            continue
        level = s.get("dispatch_level")
        if not (level or faults or offline or s.get("effective_abnormal_orders")):
            quiet.append(name)
            continue
        models = (
            "、".join(
                dict.fromkeys(
                    m.get("device_type_name") or "待补录" for m in s.get("predominant_models") or []
                )
            )
            or "待补录"
        )
        title = (
            f"【{level or ('P0' if faults or offline else '订单复核')}】{name}（共 "
            f"{s.get('total_operational_devices', '—')} 台桩 / "
            f"{s.get('total_operational_guns', '—')} 把枪 ｜ 型号：{models}）"
        )
        lead = s.get("diagnosis_lead")
        yield (
            title,
            (),
            [(f"【{lead}】" if lead else "") + (s.get("site_summary") or "现场排查请核对下列设备记录。")],
        )
        if faults:
            yield (
                "未恢复硬件故障清单",
                ("桩编码", "枪编号", "故障原因（含原码）", "首次发生时间", "问题归类", "一线实操建议"),
                [
                    (
                        _with_id(f.get("device_code"), f.get("device_id")),
                        _with_id(f.get("child_device_code"), f.get("child_device_id")),
                        _fault_description(f),
                        _format_display_datetime(f.get("fault_time"), tz),
                        f.get("category_label"),
                        " ".join(
                            dict.fromkeys(t for t in (f.get("diagnosis_note"), f.get("ops_action")) if t)
                        ),
                    )
                    for f in faults
                ],
            )
        if offline:
            yield (
                "持续失联设备盘点",
                ("桩编码", "设备规格", "通信协议", "开始离线时间", "累计失联时长"),
                [
                    (
                        _with_id(r.get("device_code"), r.get("device_id")),
                        r.get("spec"),
                        r.get("protocol"),
                        _format_display_datetime(r.get("offline_time"), tz),
                        _duration_detail(r.get("offline_seconds")),
                    )
                    for r in offline
                ],
            )
    note = []
    if idle:
        note.append(f"{len(idle)} 个场站设备全程可用却没有有效订单，请按第一章的合并派单核实车位和入口。")
    if quiet:
        note.append(f"另有 {len(quiet)} 个场站未触发重点排查条件，可在下表查看各站的真实订单和设备表现。")
    yield "场站运行总览排行", (), ["".join(note)] if note else []
    if sites:
        legacy_notes = any(
            not s.get("dispatch_level")
            and not s.get("effective_abnormal_orders")
            and not s.get("unrecovered_hardware_faults")
            and not s.get("continuously_offline_devices")
            and s.get("site_summary")
            and "idle_only" not in s
            for s in sites
        )
        yield (
            "",
            (
                "排名",
                "场站名称",
                "派单级别",
                "运营桩/枪",
                "设备时间可用率",
                "有效订单",
                "有效异常单",
                "无故障订单率",
                "未恢复故障",
                "持续失联",
                *(("场站一分钟诊断",) if legacy_notes else ()),
            ),
            [
                (
                    n,
                    _with_id(s.get("site_name"), s.get("site_id")),
                    s.get("dispatch_level"),
                    f"{s.get('total_operational_devices', '—')}/{s.get('total_operational_guns', '—')}",
                    _percent(s.get("device_time_availability")),
                    s.get("total_valid_orders"),
                    s.get("effective_abnormal_orders"),
                    _percent(s.get("true_fault_free_order_rate")),
                    len(s.get("unrecovered_hardware_faults") or ()),
                    len(s.get("continuously_offline_devices") or ()),
                    *((s.get("site_summary") or "—",) if legacy_notes else ()),
                )
                for n, s in enumerate(sites, 1)
            ],
        )
    else:
        yield "", (), ["本期无场站记录。"]
    yield (
        "三、深度诊断：技术归因分布与亚健康预警（质量洞察）",
        (),
        [
            "前两章看的是已经影响营业的明面故障，这里把全网异常按原因放在一起，看哪些问题值得集中处理。随后再看那些表面还能用、却反复报错或重连的设备，尽量在下次停机前安排巡检。"
        ],
    )
    categories = (sections.get("root_cause_distribution") or {}).get("categories") or []
    if categories:
        yield (
            "异常事件六大标准归因分布",
            ("归因分类", "事件数", "波及异常单", "事件占比", "说明", "证据链"),
            [
                (
                    r.get("label"),
                    r.get("event_count"),
                    r.get("affected_abnormal_orders"),
                    _percent_points(r.get("percentage")),
                    r.get("summary"),
                    "；".join(r.get("evidence_chain") or ()) or "—",
                )
                for r in categories
            ],
        )
        yield "", (), [_cause_comment(categories, sites, (o.get("meta") or {}).get("window_start"))]
    quality = sections.get("quality_insights") or {}
    warnings = quality.get("sub_health_warnings") or []
    yield "亚健康设备预警榜单", (), [_warning_comment(warnings)]
    if warnings:
        yield (
            "",
            (
                "场站名称",
                "设备桩编码",
                "异常形态",
                "故障触发",
                "离线重连",
                "高频故障原因（已翻译）",
                "预防性排查建议",
            ),
            [
                (
                    r.get("site_name"),
                    _with_id(r.get("device_code"), r.get("device_id")),
                    r.get("risk_pattern_label"),
                    r.get("fault_trigger_count"),
                    r.get("offline_reconnect_count"),
                    r.get("top_error_codes_display"),
                    r.get("advice"),
                )
                for r in warnings
            ],
        )
    if samples:
        names = {str(s.get("site_id")): s.get("site_name") for s in sites}
        yield (
            "异常订单样本",
            ("订单号", "关联场站", "关联设备", "关联枪口", "停机原因"),
            [
                (
                    r.get("order_no"),
                    _with_id(names.get(str(r.get("site_id"))), r.get("site_id")),
                    _with_id(r.get("device_code") or "桩", r.get("device_id")),
                    _with_id(r.get("child_device_code") or "枪", r.get("child_device_id")),
                    _stop_description(r),
                )
                for r in samples
            ],
        )
    yield (
        "四、设备资产质量与批次稳定性复盘",
        (),
        [
            "把运营桩按固件版本、通信协议、硬件型号和桩品牌分组，可以看出哪些批次的故障更集中。采购选型和固件升级前，宜同时比较故障桩占比与在营规模，避免由一两台设备的表现推断整个批次。"
        ],
    )
    stability = quality.get("stability_assessment") or {}
    slices = stability.get("slices") or {}
    if any(slices.values()):
        yield (
            "四维资产稳定性对照",
            ("维度", "属性", "运营桩", "故障桩", "离线桩", "故障次数", "未恢复", "离线次数", "故障桩占比"),
            [
                (
                    _DIMS[dim],
                    *(
                        r.get(k)
                        for k in (
                            "attribute_value",
                            "total_operational_devices",
                            "affected_fault_devices",
                            "affected_offline_devices",
                            "fault_event_count",
                            "unrecovered_fault_count",
                            "offline_event_count",
                        )
                    ),
                    _percent(r.get("fault_device_ratio")),
                )
                for dim in _DIMS
                for r in slices.get(dim) or ()
            ],
        )
    yield "资产健康度总结与台账治理建议", (), stability.get("ledger_governance") or []
    priorities = quality.get("next_period_priorities") or []
    observations = [x for x in stability.get("insights") or () if x not in priorities]
    if observations:
        yield "批次观察", (), observations
    yield "下一周期优先建议", (), list(dict.fromkeys(priorities))


def _without_code(detail, code):
    token = re.escape(code)
    # 只移除明确的码位，不把正文中的数量或带前缀的编号一起删掉。
    detail = re.sub(rf"(?:\[{token}\]|（{token}）|\({token}\))", "", detail)
    return "" if detail.strip() == code else detail.strip(" ：:")


def _fault_description(f):
    code = f.get("error_code")
    label = f.get("error_code_display") or format_fault_label(code, protocol=f.get("protocol"))
    detail = str(f.get("error_reason") or "")
    if code:
        detail = _without_code(detail, str(code))
    reason = f"{label}；{_reader_note(detail)}" if detail and detail not in label else label
    return reason + open_fault_suffix(f)


def _stop_description(r):
    detail = str(r.get("stopped_reason_content") or "")
    label = format_order_stop_label(r.get("stopped_reason_code"), content=detail, protocol=r.get("protocol"))
    if label == "—":
        return _reader_note(detail) or label
    match = re.search(r"（原代码：(.*?)）$", label)
    if match:
        code = match[1]
        detail = _without_code(detail, code)
    return f"{label}；{_reader_note(detail)}" if detail and detail not in label else label


def _reader_note(text, language=DEFAULT_LANGUAGE):
    if not isinstance(text, str):
        return text
    if language != DEFAULT_LANGUAGE:
        for token in _STATUS:
            if token == "completed" and text.strip() != token:
                continue
            text = re.sub(
                rf"(?<![A-Za-z0-9_-]){token}(?![A-Za-z0-9_-])",
                report_copy(language)[_STATUS_KEYS[token]],
                text,
            )
        for marker in ("标准故障字典映射：", "按当前证据归集", "主型号 "):
            text = text.replace(marker, "")
        return text
    for token, label in _STATUS.items():
        text = re.sub(rf"(?<![A-Za-z0-9_-]){token}(?![A-Za-z0-9_-])", label, text)
    for old, new in (
        ("标准故障字典映射：", ""),
        ("按当前证据归集", "现有记录支持这一分类"),
        ("暂无已归入的事件", "本周期未检出此类异常"),
        ("主型号 ", "设备型号为 "),
        ("三句话看本期运营", "本期运营全景"),
        ("怎么看这些指标", "经营指标解读"),
    ):
        text = text.replace(old, new)
    # 数字也可能是订单笔数、日期或设备编号；仅在明确的码位或十六进制告警中翻译。
    code_token = r"0[xX][A-Fa-f0-9]+|404|187"
    pattern = (
        rf"(?<![A-Za-z0-9_.-])(?:(?:故障码|停机码|告警码)[：: ]*|\[)({code_token})(?![A-Za-z0-9_.-])\]?"
        r"|(?<!原代码：)(?<![A-Za-z0-9_.-])(0[xX][A-Fa-f0-9]+)(?![A-Za-z0-9_.-])"
    )

    def translate(match):
        code = match[1] or match[2]
        return format_order_stop_label(code) if code == "187" else format_fault_label(code)

    return re.sub(pattern, translate, text)


def _markdown(sections, samples=(), language=DEFAULT_LANGUAGE, preserve=()):
    o = sections["overview"]
    lines = [
        f"# {_TITLE if language == DEFAULT_LANGUAGE else report_copy(language)['title']}",
        "",
        escape(
            _subtitle(o["meta"], sections["site_operations"], o["kpi_board"], language, preserve=preserve)
        ),
        "",
    ]
    for title, headers, rows in _reading_blocks(sections, samples, language):
        if title:
            depth = "##" if block_kind(title, language) == "chapter" else "###"
            if block_kind(title, language) == "station":
                depth = "####"
            elif title in (report_copy(language)["unrecovered"], report_copy(language)["offline"]):
                depth = "#####"
            lines += [f"{depth} {_cell(title)}", ""]
        if headers:
            lines.extend(_table(headers, rows))
        else:
            for paragraph in rows:
                text = _cell(paragraph)
                if block_kind(title, language) == "station":
                    lead, body = split_station_lead(text, language)
                    text = f"**{lead}** {body}" if lead else body
                lines += [text, ""]
    return "\n".join(lines)


_STATUS_KEYS = {
    "completed": "status_done",
    "skipped_no_anomalies": "status_clean",
    "skipped_customer_edge": "status_edge",
    "degraded_model_unavailable": "status_model",
    "degraded_timeout_or_budget": "status_budget",
}


def _local_banner(status, copy):
    key = {
        "completed": "banner_done",
        "skipped_no_anomalies": "banner_clean",
        "skipped_customer_edge": "banner_edge",
    }.get(status, "banner_other")
    return copy[key]


def _local_overview(b, priorities, attribution, language, partial_note):
    c = report_copy(language)
    lines = [
        c["overview1"].format(
            sites=len(b["sites"]),
            guns=b["total_operational_guns"],
            orders=b["total_valid_orders"],
            availability=_percent(b["device_time_availability"]),
        ),
        c["overview2"].format(
            rate=_percent(b["true_fault_free_order_rate"]), abnormal=b["effective_abnormal_orders"]
        ),
    ]
    if not b["total_operational_guns"]:
        lines[0] = c["scope_empty" if b.get("reason_code") == "SCOPE_EMPTY" else "no_assets"]
    if not b["total_valid_orders"]:
        lines[1] = c["no_orders"]
    lines[0] += " " + c["density"].format(
        raw=b["noise_funnel"]["raw_abnormal_orders"],
        stops=b["noise_funnel"]["stripped_business_stops"],
        clusters=b["folded_fault_clusters"],
        outages=b["in_window_offline_events"],
    )
    if partial_note:
        lines[0] += " " + partial_note
    lines[1] += " " + c["dispatch_counts"].format(
        p0=len(priorities["P0"]),
        p1=len(priorities["P1"]),
        p2=len(priorities["P2"]),
        idle=sum(row["idle_only"] for row in priorities["P2"]),
    )
    return dict(
        status_banner=_local_banner(attribution.status, c),
        plain_summary_lines=lines,
        global_summary=_reader_note(attribution.global_summary, language) or " ".join(lines),
        dispatch_priorities=priorities,
        unavailable_gun_seconds_display=format_duration_human(
            b["unavailable_gun_seconds"], language=language
        ),
        kpi_explanations=[c["interpret"]],
        kpi_interpretation=c["interpret"],
        dispatch_intro=c["dispatch_intro"],
    )


def _localized_ledger(slices, c):
    groups = slices.get("device_type_name") or []
    largest = max(groups, key=lambda row: row["total_operational_devices"], default=None)
    profile = ""
    if largest:
        name = largest["attribute_value"]
        profile = (
            c["batch_finding"].format(
                model=c["unknown"] if name == "未知" else name,
                devices=largest["total_operational_devices"],
                affected=largest["affected_fault_devices"],
                share=_percent(largest["fault_device_ratio"]),
            )
            + " "
        )
    missing = []
    for dim, label in _LOCAL_DIMS.items():
        count = sum(
            r["total_operational_devices"]
            for r in slices.get(dim, ())
            if r["attribute_value"] == "未知"
            or dim == "pile_brand"
            and _protocol_as_brand(r["attribute_value"])
        )
        if count:
            missing.append(f"{c[label]}: {count}")
    gaps = f"{c['unknown']} ({', '.join(missing)}). " if missing else ""
    return [
        profile + c["asset_health"],
        (gaps + c["asset_ledger"] if gaps or not groups else c["ledger_clean"]),
    ], []


_LOCAL_DIMS = {
    "firmware_version": "firmware",
    "protocol": "protocol",
    "device_type_name": "model",
    "pile_brand": "brand",
}


def block_kind(title, language):
    c = report_copy(language)
    if title in (c["ch1"], c["ch2"], c["ch3"], c["ch4"]):
        return "chapter"
    if title.startswith("【" if language == DEFAULT_LANGUAGE else "["):
        return "station"
    return "section"


def split_station_lead(text, language):
    left, right = ("【", "】") if language == DEFAULT_LANGUAGE else ("[", "]")
    if text.startswith(left):
        lead, sep, body = text.partition(right)
        if sep:
            return lead + sep, body.lstrip()
    return "", text


def _local_blocks(sections, samples, language, timezone=DEFAULT_DISPLAY_TIMEZONE):
    c = report_copy(language)

    def headers(*keys):
        return tuple(c[key] for key in keys)

    o = sections["overview"]
    sites = sections.get("site_operations") or []
    k = o.get("kpi_board") or {}
    f = o.get("noise_funnel") or {}
    q = sections.get("quality_insights") or {}
    if banner := o.get("status_banner"):
        yield "", (), [banner]
    lines = o.get("plain_summary_lines") or []
    yield c["ch1"], (), lines
    if (brief := o.get("global_summary")) and brief != " ".join(lines):
        yield "", (), [brief]
    yield (
        c["board"],
        headers("metric", "value"),
        [(ledger_label(label, language), value) for label, value in _board_rows(k, language)],
    )
    yield (
        c["funnel"],
        headers("stage", "count"),
        [(ledger_label(label, language), value) for label, value in _funnel_rows(f, language)],
    )
    yield "", (), [c["interpret"]]
    yield c["dispatch"], (), [c["dispatch_intro"]]
    dispatch = [
        (
            level,
            r.get("site_name") or r.get("site_id"),
            r.get("reason"),
            r.get("spare_parts_guidance"),
            r.get("action"),
        )
        for level, r in _dispatch_rows(o.get("dispatch_priorities") or {}, language)
    ]
    yield (
        "",
        headers("priority", "site", "reason", "parts", "action"),
        dispatch or [("—", "—", c["none"], "—", "—")],
    )
    yield c["ch2"], (), [c["site_intro"]]
    for s in sites:
        name = s.get("site_name") or s.get("site_id") or c["unknown"]
        if s.get("idle_only"):
            continue
        level = s.get("dispatch_level") or c["site"]
        lead = s.get("diagnosis_lead") or c["lead_ok"]
        yield f"[{level}] {name}", (), [f"[{lead}] {s.get('site_summary') or c['act_ok']}"]
        if faults := s.get("unrecovered_hardware_faults"):
            yield (
                c["unrecovered"],
                headers("device", "gun", "code", "time", "category", "action"),
                [
                    (
                        _with_id(r.get("device_code"), r.get("device_id")),
                        _with_id(r.get("child_device_code"), r.get("child_device_id")),
                        " / ".join(
                            str(v)
                            for v in (
                                r.get("error_code_display")
                                or format_fault_label(
                                    r.get("error_code"), protocol=r.get("protocol"), language=language
                                ),
                                r.get("error_reason"),
                            )
                            if v
                        )
                        + open_fault_suffix(r, language),
                        _format_display_datetime(r.get("fault_time"), timezone),
                        r.get("category_label"),
                        r.get("diagnosis_note") or r.get("ops_action"),
                    )
                    for r in faults
                ],
            )
        if offline := s.get("continuously_offline_devices"):
            yield (
                c["offline"],
                headers("device", "model", "protocol", "time", "duration"),
                [
                    (
                        _with_id(r.get("device_code"), r.get("device_id")),
                        r.get("spec"),
                        r.get("protocol"),
                        _format_display_datetime(r.get("offline_time"), timezone),
                        format_duration_human(r.get("offline_seconds"), language=language),
                    )
                    for r in offline
                ],
            )
    yield (
        c["tabs"].split("~")[2],
        headers(
            "site", "priority", "devices", "guns", "valid", "availability", "rate", "unrecovered", "offline"
        ),
        [
            (
                _with_id(s.get("site_name"), s.get("site_id")),
                s.get("dispatch_level") or "—",
                s.get("total_operational_devices"),
                s.get("total_operational_guns"),
                s.get("total_valid_orders"),
                _percent(s.get("device_time_availability")),
                _percent(s.get("true_fault_free_order_rate")),
                len(s.get("unrecovered_hardware_faults") or ()),
                len(s.get("continuously_offline_devices") or ()),
            )
            for s in sites
        ],
    )
    yield c["ch3"], (), [c["cause_intro"]]
    causes = (sections.get("root_cause_distribution") or {}).get("categories") or []
    yield (
        c["causes"],
        headers("category", "count", "orders", "share", "diagnosis", "evidence"),
        [
            (
                r["label"],
                r["event_count"],
                r["affected_abnormal_orders"],
                _percent_points(r["percentage"]),
                r["summary"],
                "; ".join(r.get("evidence_chain") or ()),
            )
            for r in causes
        ],
    )
    yield (
        "",
        (),
        [
            c["cause_comment"].format(
                events=f.get("effective_abnormal_events", "—"),
                unknown=next((r["event_count"] for r in causes if r.get("category") == _UNKNOWN), "—"),
            ),
            c["warning_comment"],
        ],
    )
    yield (
        c["warnings"],
        headers("site", "device", "reason", "fault_count", "reconnect_count", "code", "action"),
        [
            (
                _with_id(r.get("site_name"), r.get("site_id")),
                _with_id(r.get("device_code"), r.get("device_id")),
                r.get("risk_pattern_label"),
                r.get("fault_trigger_count"),
                r.get("offline_reconnect_count"),
                r.get("top_error_codes_display"),
                r.get("advice"),
            )
            for r in q.get("sub_health_warnings") or ()
        ],
    )
    if samples:
        yield (
            c["samples"],
            headers("order_no", "site", "device", "gun", "stop_raw", "code"),
            [
                (
                    r.get("order_no"),
                    r.get("site_id"),
                    _with_id(r.get("device_code"), r.get("device_id")),
                    _with_id(r.get("child_device_code"), r.get("child_device_id")),
                    r.get("stopped_reason_content"),
                    format_order_stop_label(
                        r.get("stopped_reason_code"),
                        content=r.get("stopped_reason_content"),
                        protocol=r.get("protocol"),
                        language=language,
                    ),
                )
                for r in samples
            ],
        )
    yield c["ch4"], (), [c["asset_intro"]]
    st = q.get("stability_assessment") or {}
    slices = st.get("slices") or {}
    yield (
        c["slices"],
        headers(
            "dimension",
            "attribute",
            "devices",
            "affected_devices",
            "offline_devices",
            "faults",
            "unrecovered",
            "offline_events",
            "fault_share",
        ),
        [
            (
                c[label],
                c["unknown"] if r["attribute_value"] == "未知" else r["attribute_value"],
                *(
                    r.get(k)
                    for k in (
                        "total_operational_devices",
                        "affected_fault_devices",
                        "affected_offline_devices",
                        "fault_event_count",
                        "unrecovered_fault_count",
                        "offline_event_count",
                    )
                ),
                _percent(r.get("fault_device_ratio")),
            )
            for dim, label in _LOCAL_DIMS.items()
            for r in slices.get(dim) or ()
        ],
    )
    yield c["ledger"], (), st.get("ledger_governance") or [c["asset_health"], c["asset_ledger"]]
    if notes := list(dict.fromkeys([*(st.get("insights") or []), *(q.get("next_period_priorities") or [])])):
        yield c["action"], (), notes
