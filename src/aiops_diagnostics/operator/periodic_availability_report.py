"""周期报告装配：模型提供解释，所有计数、关联与百分比均来自冻结的基线。"""

import math
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from html import escape
from itertools import zip_longest
from zoneinfo import ZoneInfo

from aiops_diagnostics.common.scalar_rules import as_datetime, format_stored_time, now_utc
from aiops_diagnostics.operator.periodic_availability import clean_periodic_data
from aiops_diagnostics.operator.periodic_availability_attribution import (
    ATTRIBUTION_CATEGORIES,
    _collect_preserved_ids,
    indexed_clusters,
    indexed_offline_events,
    indexed_unrecovered_faults,
)
from aiops_diagnostics.operator.periodic_fault_dictionary import (
    DEFAULT_FAULT_DICTIONARY,
    format_fault_label,
)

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
    "completed": "模型取证已完成",
    "degraded_model_unavailable": "模型不可用",
    "degraded_timeout_or_budget": "取证预算耗尽或模型结果无效",
    "skipped_customer_edge": "客户边缘不调用模型",
    "skipped_no_anomalies": "没有需模型取证的异常",
}


_DISPLAY_TZ = ZoneInfo("Asia/Shanghai")


def _display_datetime(value):
    dt = as_datetime(value)
    return dt.astimezone(_DISPLAY_TZ) if dt is not None else None


def _format_display_range(window_start, window_end) -> str:
    start_dt, end_dt = _display_datetime(window_start), _display_datetime(window_end)
    if start_dt is None or end_dt is None:
        return "—"
    start_date, end_date = start_dt.date(), end_dt.date()
    if (
        end_dt > start_dt
        and (end_dt.hour, end_dt.minute, end_dt.second, end_dt.microsecond) == (0, 0, 0, 0)
        and end_date > start_date
    ):
        end_date = end_date - timedelta(days=1)
    return f"{start_date:%Y-%m-%d} 至 {end_date:%Y-%m-%d}"


def _format_display_datetime(value):
    dt = _display_datetime(value)
    return f"{dt:%Y-%m-%d %H:%M}" if dt else "—"


def _finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _format_compact_duration(seconds):
    value = _finite_number(seconds)
    if value is None or value < 0:
        return "—"
    if value >= 86400:
        return f"约 {value / 86400:.1f} 天"
    if value >= 3600:
        return f"约 {value / 3600:.1f} 小时"
    if value >= 60:
        return f"约 {value / 60:.0f} 分钟"
    return f"{int(value)} 秒"


def _format_status_breakdown(counts):
    if not counts:
        return "—"
    labels = {"2": "启动失败", "3": "充电中断", "5": "异常结束"}
    counts = {str(k): v for k, v in counts.items()}
    return " / ".join(
        f"{labels.get(k, f'状态{k}')} {counts[k]}" for k in dict.fromkeys([*labels, *counts]) if k in counts
    )


def _board_rows(kpi):
    for key, label in _KPI.items():
        value = kpi.get(key)
        if key == "reason_code":
            if not value:
                continue
            if value == "NO_OPERATIONAL_GUNS":
                value = "无运营枪口（分母为 0）"
        elif key in ("device_time_availability", "true_fault_free_order_rate"):
            value = _percent(value)
        elif key == "unavailable_gun_seconds":
            label, value = "不可用枪秒（直观换算）", _format_compact_duration(value)
        yield label, value


def _funnel_rows(funnel):
    for key, label in _FUNNEL.items():
        value = funnel.get(key)
        yield label, _format_status_breakdown(value) if key == "status_breakdown" else value


def assemble_periodic_report(baseline, attribution, *, language="zh", generated_at=None, tenant_id=None):
    del language
    stamp = generated_at or now_utc()
    if isinstance(stamp, datetime):
        stamp = format_stored_time(stamp)
    meta = {
        **{k: baseline[k] for k in ("window_start", "window_end", "period_type", "rule_version")},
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
                category, chain, summary = ai["category"], ai["evidence_chain"], ai.get("summary", "")
            elif id_key == "cluster_id":
                info = _fault_info(row["error_code"], protocols.get(sid, {}).get(dev))
                category, chain, summary = info["category"], info["evidence_chain"], info["ops_action"]
            else:
                category, chain, summary = _UNKNOWN, [], ""
            events[category] += 1
            by_device[sid, dev].add(category)
            if chain:
                text = "；".join(chain)
                if (category, text) not in chain_first and len(chain_counts[category]) < 5:
                    chain_first[category, text] = cid
                if (category, text) in chain_first:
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
            note_text = explicit_note or c.get("summary") or "；".join(c.get("evidence_chain", ()))
            cluster_cat = c["category"] if verified_ai else None
            annotated[_fault_key(c)].append((c, note_text, cluster_cat, tuple(c.get("evidence_chain", ()))))
    faults_by_site = defaultdict(list)
    for f in indexed_unrecovered_faults(baseline):
        sid, fid = str(f["site_id"]), f["fault_id"]
        info = _fault_info(f["error_code"], protocols.get(sid, {}).get(str(f["device_id"])))
        note = attribution.unrecovered_fault_notes.get(fid)
        category = attribution.unrecovered_fault_categories.get(fid)
        matched_chain = None
        if not note or category not in ATTRIBUTION_CATEGORIES:
            for c, cluster_note, cluster_cat, cluster_chain in annotated.get(_fault_key(f), ()):
                if c["first_fault_time"] <= f["fault_time"] <= c["last_fault_time"]:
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
                category_label=ATTRIBUTION_CATEGORIES[info["category"]],
                diagnosis_note=note or info["ops_action"],
            )
        )

    warnings = defaultdict(list)
    for r in baseline.get("full_sub_health_candidates", baseline["sub_health_candidates"]):
        sid, dev = str(r["site_id"]), str(r["device_id"])
        warnings[sid].append(
            _warning(r, protocols.get(sid, {}).get(dev), attribution.sub_health_advice.get(dev))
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
            dict(row, offline_duration_display=_format_compact_duration(row["offline_seconds"]))
            for row in site["continuously_offline_devices"]
        ]
        record, rank, diagnosis = _dispatch_site(
            site, faults, offline, warnings[sid], baseline["period_type"]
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
                dispatch_level=rank,
                predominant_models=site["device_models"],
                unrecovered_hardware_faults=faults,
                continuously_offline_devices=offline,
                site_summary=attribution.site_narratives.get(sid) or diagnosis,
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
    overview.update(_overview(baseline, priorities, attribution))
    total = baseline["effective_abnormal_events"]
    chains = {
        cat: [
            f"{chain_first[cat, text]} 等 {count} 项：{text}"
            if count > 1
            else f"{chain_first[cat, text]}：{text}"
            for text, count in counts.items()
        ]
        for cat, counts in chain_counts.items()
    }
    categories = [
        dict(
            category=k,
            label=label,
            event_count=events[k],
            affected_abnormal_orders=affected[k],
            percentage=round(100 * events[k] / total, 2) if total else 0,
            summary=attribution.category_summaries.get(k)
            or ("暂无已归入的事件。" if not events[k] else "按当前证据归集。"),
            evidence_chain=chains.get(k, []),
        )
        for k, label in ATTRIBUTION_CATEGORIES.items()
    ]
    if (
        sum(r["event_count"] for r in categories) != total
        or sum(r["affected_abnormal_orders"] for r in categories) != baseline["effective_abnormal_orders"]
    ):
        raise ValueError("六类归因分布与基线不守恒")
    slices = baseline.get("full_stability_slices", baseline["stability_slices"])
    governance, repairs = _ledger(slices)
    insights = attribution.stability_insights or [
        f"{_DIMS[k]}：受影响设备最多的组为 {v[0]['attribute_value']}（{v[0]['affected_devices']} 台）。"
        for k, v in slices.items()
        if len({row["affected_devices"] for row in v}) > 1
    ]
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
            *(attribution.next_period_priorities or ["复核未恢复故障及持续失联设备，再跟踪高频自恢复事件。"]),
            *repairs,
        ],
    )
    sections = dict(
        overview=overview,
        root_cause_distribution={"categories": categories, "cluster_attributions": clusters},
        site_operations=stations,
        quality_insights=quality,
    )
    sections = clean_periodic_data(
        sections, preserve=_collect_preserved_ids(baseline), max_string_length=None
    )
    return dict(
        baseline,
        phase="phase1_full_report",
        ai_diagnosis_status=attribution.status,
        ai_diagnosis_trace={**attribution.trace, "degradation_reason": attribution.degradation_reason},
        generated_at=stamp,
        sections=sections,
        report_markdown=_markdown(sections),
    )


def _fault_key(fault):
    return tuple(str(fault[k]) for k in ("site_id", "device_id", "child_device_id", "error_code"))


def _fault_info(code, protocol):
    entry = DEFAULT_FAULT_DICTIONARY.lookup_fault(code, protocol=protocol)
    category = entry.root_cause_category if entry else _UNKNOWN
    label = format_fault_label(code, protocol=protocol)
    return {
        "category": category,
        "standard_error_name": entry.standard_name if entry else "未收录故障码",
        "error_code_display": label,
        "evidence_chain": [f"标准故障字典映射：{label} → {ATTRIBUTION_CATEGORIES[category]}"]
        if category != _UNKNOWN
        else [],
        "spare_parts_tag": entry.spare_parts_tag if entry else "现场排查",
        "ops_action": entry.ops_action if entry else "核对现场告警与恢复记录。",
    }


def _warning(row, protocol, ai_advice):
    codes = row["top_error_codes"]
    entries = dict.fromkeys(
        e for code in codes for e in DEFAULT_FAULT_DICTIONARY.lookup_fault_entries(code, protocol=protocol)
    )
    advice = [ai_advice] if ai_advice else []
    if row["trigger_count"] >= 50:
        advice.append("高危抽风：本周期累计触发至少 50 次，请优先跟踪。")
    advice.extend(e.ops_action for e in entries)
    if not row["site_name"]:
        advice.append("核查是否为测试桩，并确认设备所属场站。")
    return dict(
        row,
        site_name=row["site_name"] or "未归属场站（建议核查是否为测试桩）",
        risk_pattern_label={
            "both": "频繁报错自愈伴随掉线重连",
            "high_frequency_self_healing_jitter": "频繁报错自愈",
            "frequent_offline_reconnect": "频繁掉线重连",
        }[row["risk_pattern"]],
        top_error_codes_display="；".join(format_fault_label(c, protocol=protocol) for c in codes) or "—",
        advice=" ".join(advice) or "核对单枪告警与整桩重连的时间，找出反复触发的原因。",
    )


def _dispatch_site(site, faults, offline, warnings, period):
    devices = site["total_operational_devices"]
    model = next((m["device_type_name"] for m in site["device_models"] if m["device_type_name"]), "未知")
    intro = f"运营桩 {devices} 台（主型号 {model}）："
    avail, rate = site["device_time_availability"], site["true_fault_free_order_rate"]
    orders = site["total_valid_orders"]
    gun_issue = any(
        entry.raw_codes[0] in {"187", "69", "EVDisconnected"}
        for code in site.get("abnormal_stop_codes", {})
        if (entry := DEFAULT_FAULT_DICTIONARY.lookup_order_stop(code))
    )
    if faults or offline:
        level = "P0"
        facts, guidance, actions = [], [], list(dict.fromkeys(f["ops_action"] for f in faults))
        if faults:
            names = "、".join(dict.fromkeys(f["standard_error_name"] for f in faults))
            facts.append(f"未恢复故障 {len(faults)} 项（{names}）")
            guidance.extend(
                dict.fromkeys(
                    f"【{f['spare_parts_tag']}】{f['standard_error_name']}（{f['error_code']}）"
                    for f in faults
                )
            )
        if offline:
            duration = _format_compact_duration(max(r["offline_seconds"] for r in offline))
            facts.append(f"持续失联 {len(offline)} 台（最长{duration}）")
            prep = "同步核查失联设备供电与通信" if faults else "【现场排查】携带测电笔/万用表核查供电与通信"
            guidance.append(f"{prep}（最长{duration}）")
            actions.append(f"优先核查失联 {len(offline)} 台设备的现场空开供电与 4G/网络通信。")
        reason = ("全站瘫痪：" if avail == 0 and offline else "") + "，".join(facts)
        parts = "；".join(guidance)
        action = "".join(actions) + "处置完成后现场试充验证。"
    elif (
        orders
        and avail is not None
        and avail >= 0.98
        and (gun_issue or (rate is not None and rate < 0.90 and site["effective_abnormal_orders"] >= 2))
    ):
        level = "P1"
        parts = "【现场排查】枪头清洁工具与锁扣/针脚备件"
        reason = "假在线、真难用：设备大多在线，但有充电启动或异常停机问题"
        action = (
            "不要盲目修主板或换流量卡，优先安排现场清理/更换充电枪头、"
            "检查锁扣与 CP/CC 针脚氧化并测试现场信号。"
        )
    else:
        idle = (
            period in ("weekly", "monthly")
            and site["total_operational_guns"] > 0
            and avail == 1.0
            and orders == 0
        )
        if not idle and not warnings:
            state = (
                "本期未触发派单条件。"
                if avail != 1.0 or site["effective_abnormal_orders"]
                else "设备运行平稳。"
            )
            return None, None, intro + state
        level = "P2"
        parts = "【重点跟踪】无需备件，结合历史告警核查" if warnings else "【巡检确认】无需备件"
        reasons, actions = [], []
        if idle:
            reasons.append("设备可用但本期零订单")
            actions.append("查看是否被燃油车占位、地锁未开或有施工围挡。")
        if warnings:
            peak = max(r["trigger_count"] for r in warnings)
            reasons.append(
                f"{len(warnings)} 台设备反复报错或掉线，单桩最多 {peak} 次"
                + ("（高危抽风）" if peak >= 50 else "")
            )
            actions.extend(dict.fromkeys(r["advice"] for r in warnings))
        reason, action = "；".join(reasons), " ".join(actions)
    return (
        dict(
            site_id=site["site_id"],
            site_name=site["site_name"] or site["site_id"],
            reason=reason,
            spare_parts_guidance=parts,
            action=action,
        ),
        level,
        intro + reason + "，" + action.split("。")[0] + "。",
    )


def _ledger(slices):
    if not slices["firmware_version"]:
        return ["本期无运营桩台账可供核对。"], []
    findings = []
    for dim in ("firmware_version", "pile_brand", "device_type_name"):
        rows = slices[dim]
        n = sum(
            r["total_operational_devices"]
            for r in rows
            if r["attribute_value"] == "未知"
            or (
                dim == "pile_brand"
                and re.fullmatch(
                    r"(?:YKC|OCPP)(?:[ /_-]*v?\d[\d.]*[a-z]?)?", r["attribute_value"].strip(), re.I
                )
            )
        )
        if n:
            total = sum(r["total_operational_devices"] for r in rows)
            problem = "未知或误填为协议名" if dim == "pile_brand" else "未知"
            findings.append(f"{_DIMS[dim]}{problem}：{n} 台运营桩，占 {_percent(n / total)}。")
    repairs = ["".join(findings) + "请联系设备供应商或实施人员补录台账。"] if findings else []
    governance = list(repairs) or ["未发现固件、品牌或型号缺失及品牌误填协议名。"]
    for dim in ("firmware_version", "device_type_name"):
        rows = slices[dim]
        highest = max((r["fault_device_ratio"] for r in rows), default=0)
        if highest:
            values = "、".join(r["attribute_value"] for r in rows if r["fault_device_ratio"] == highest)
            governance.append(f"{_DIMS[dim]}中故障桩占比最高：{values}（{_percent(highest)}）。")
    return governance, repairs


def _overview(b, priorities, attribution):
    status = attribution.status
    banners = {
        "skipped_customer_edge": "本地精确核算模式（客户边缘不调用模型，skipped_customer_edge）："
        "指标由系统确定性核算，已知故障码已通过内置设备字典翻译并匹配现场处置建议。",
        "skipped_no_anomalies": "本期无须模型取证的异常（skipped_no_anomalies），指标由系统确定性核算。",
        "completed": "模型取证已完成（completed）：分类依据见证据链，指标由系统确定性核算。",
    }
    banner = banners.get(
        status,
        f"模型取证未完成（{_STATUS.get(status, '状态未知')}，{status}）；指标与已知故障码解释仍可查看。",
    )
    dates = _format_display_range(b["window_start"], b["window_end"])
    lines = [
        f"{dates}，统计截至 {_format_display_datetime(b['effective_end'])}（北京时间）；"
        f"共 {len(b['sites'])} 站、{b['total_operational_devices']} 台运营桩、"
        f"{b['total_operational_guns']} 把运营枪。",
        f"设备时间可用率 {_percent(b['device_time_availability'])}，"
        f"真实无故障订单率 {_percent(b['true_fault_free_order_rate'])}；"
        f"剥离业务停机单 {b['noise_funnel']['stripped_business_stops']} 笔，"
        f"剩余有效异常单 {b['effective_abnormal_orders']} 笔。",
        f"窗内告警折叠为 {b['folded_fault_clusters']} 个故障簇；"
        f"P0 现场处置 {len(priorities['P0'])} 站，P1 优先排查 {len(priorities['P1'])} 站，"
        f"P2 巡检跟踪 {len(priorities['P2'])} 站。",
    ]
    duration = _format_compact_duration(b["unavailable_gun_seconds"])
    return dict(
        status_banner=banner,
        plain_summary_lines=lines,
        global_summary=attribution.global_summary or "".join(lines),
        dispatch_priorities=priorities,
        unavailable_gun_seconds_display=duration,
        kpi_explanations=[
            f"设备时间可用率按枪口计算：从可运营时长中扣除故障、离线时间；本期累计不可用时长：{duration}。",
            "真实无故障订单率按有效订单核算，剔除正常业务停机后统计异常单；没有有效订单时显示“—”。",
            "同一枪口同一故障码连续刷屏，相邻告警间隔不超过五分钟就折叠为一个故障簇。",
        ],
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


def _cause_notes(funnel, sites, categories, start):
    note = "统计窗内折叠故障簇与窗内新发离线事件；跨窗未恢复故障见第二章。离线不等于网络故障。"
    start = as_datetime(start)
    if (
        funnel.get("folded_fault_clusters") == 0
        and start
        and any(
            dt < start
            for site in sites
            for fault in site.get("unrecovered_hardware_faults") or ()
            if (dt := as_datetime(fault.get("fault_time")))
        )
    ):
        note += "本期无新发故障簇，仍有跨窗未恢复故障。"
    zero = "、".join(
        r["label"] for r in categories if not (r.get("event_count") or r.get("affected_abnormal_orders"))
    )
    return note + "波及异常单按同站同桩关联，不能唯一归因时列入证据不足。", (
        f"本期事件数与波及异常单均为 0 的分类：{zero}。" if zero else ""
    )


def _markdown(sections):
    o = sections["overview"]
    meta = o["meta"]
    dates = _format_display_range(meta["window_start"], meta["window_end"])
    period = _PERIOD.get(meta["period_type"], "周期报告")
    sites = sections["site_operations"]
    priorities = o["dispatch_priorities"]
    lines = [
        f"# 充电桩场地运维可用{period}（{dates}）",
        "",
        "> " + _cell(o["status_banner"]),
        "",
        "## 一、整体运营大盘与行动分级（运营概览）",
        "",
        *("- " + _cell(line) for line in o["plain_summary_lines"]),
    ]
    if o["global_summary"] != "".join(o["plain_summary_lines"]):
        lines.append("- " + _cell(o["global_summary"]))
    lines += ["", "### 1.1 全局指标看板与去噪漏斗", ""]
    lines += _table(
        ("指标看板项", "实测值", "去噪漏斗环节", "数量"),
        (
            a + b
            for a, b in zip_longest(
                _board_rows(o["kpi_board"]), _funnel_rows(o["noise_funnel"]), fillvalue=("", "")
            )
        ),
    )
    lines += ["- " + _cell(t) for t in o["kpi_explanations"]]
    lines += ["", "### 1.2 本期紧急派单分级清单", ""]
    if any(priorities.values()):
        lines += _table(
            ("优先级", "场站名称", "异常原因", "备件与准备", "现场处置建议"),
            (
                (level, r["site_name"], r["reason"], r["spare_parts_guidance"], r["action"])
                for level, rows in priorities.items()
                for r in rows
            ),
        )
    if empty := "、".join(level for level, rows in priorities.items() if not rows):
        lines += [f"注：{empty} 级别本期无触发场站。", ""]
    lines += ["## 二、重点异常场站运维实况（场站运营明细）", "", "### 2.1 场站运行总览排行", ""]
    if sites:
        lines += _table(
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
                "一分钟诊断",
            ),
            (
                (
                    n,
                    s["site_name"] or s["site_id"],
                    s["dispatch_level"],
                    f"{s['total_operational_devices']}/{s['total_operational_guns']}",
                    _percent(s["device_time_availability"]),
                    s["total_valid_orders"],
                    s["effective_abnormal_orders"],
                    _percent(s["true_fault_free_order_rate"]),
                    len(s["unrecovered_hardware_faults"]),
                    len(s["continuously_offline_devices"]),
                    s["site_summary"],
                )
                for n, s in enumerate(sites, 1)
            ),
        )
    else:
        lines += ["本期无场站记录。", ""]
    lines += ["### 2.2 重点异常场站故障与离线明细", ""]
    focused = [
        s
        for s in sites
        if s["unrecovered_hardware_faults"]
        or s["continuously_offline_devices"]
        or s["effective_abnormal_orders"]
        or s["dispatch_level"] in ("P0", "P1")
    ]
    if not focused:
        lines += ["本期无重点异常场站。", ""]
    for s in focused:
        lines += ["#### " + _cell(s["site_name"] or s["site_id"]), ""]
        if not s["unrecovered_hardware_faults"] and not s["continuously_offline_devices"]:
            lines += [f"有效异常单 {s['effective_abnormal_orders']} 笔，无未恢复故障或持续失联设备。", ""]
        if s["unrecovered_hardware_faults"]:
            lines += ["未恢复故障", ""]
            lines += _table(
                ("桩", "枪", "故障名称与原代码", "备件提示", "故障原因", "发生时间", "分类", "诊断说明"),
                (
                    (
                        f["device_code"],
                        f["child_device_code"],
                        f["error_code_display"],
                        f["spare_parts_tag"],
                        f.get("error_reason"),
                        _format_display_datetime(f["fault_time"]),
                        f["category_label"],
                        f["diagnosis_note"],
                    )
                    for f in s["unrecovered_hardware_faults"]
                ),
            )
        if s["continuously_offline_devices"]:
            lines += ["持续失联（不设时长阈值）", ""]
            lines += _table(
                ("桩", "规格", "协议", "离线时间", "失联时长"),
                (
                    (
                        r["device_code"],
                        r["spec"],
                        r["protocol"],
                        _format_display_datetime(r["offline_time"]),
                        r["offline_duration_display"],
                    )
                    for r in s["continuously_offline_devices"]
                ),
            )
    categories = sections["root_cause_distribution"]["categories"]
    note, zero = _cause_notes(o["noise_funnel"], sites, categories, meta["window_start"])
    lines += [
        "## 三、深度诊断：根因分布与亚健康预警（质量洞察）",
        "",
        "### 3.1 异常事件根因分布",
        "",
        note,
        "",
    ]
    if any(r.get("event_count") or r.get("affected_abnormal_orders") for r in categories):
        lines += _table(
            ("归因分类", "事件数", "波及异常单", "事件占比", "说明", "证据链"),
            (
                (
                    r["label"],
                    r.get("event_count"),
                    r.get("affected_abnormal_orders"),
                    _percent_points(r.get("percentage")),
                    r.get("summary"),
                    "；".join(r.get("evidence_chain") or ()),
                )
                for r in categories
                if r.get("event_count") or r.get("affected_abnormal_orders")
            ),
        )
    if zero:
        lines += [_cell(zero), ""]
    q = sections["quality_insights"]
    lines += ["### 3.2 亚健康设备预警", ""]
    if q["sub_health_warnings"]:
        lines += _table(
            ("场站", "设备", "异常表现", "高频故障", "故障触发", "离线重连", "排查建议"),
            (
                (
                    r[k]
                    for k in (
                        "site_name",
                        "device_code",
                        "risk_pattern_label",
                        "top_error_codes_display",
                        "fault_trigger_count",
                        "offline_reconnect_count",
                        "advice",
                    )
                )
                for r in q["sub_health_warnings"]
            ),
        )
    else:
        lines += ["本期未检出高频反复报错自愈或频繁掉线重连的亚健康设备。", ""]
    lines += [
        "## 四、设备资产质量与批次稳定性复盘",
        "",
        "### 4.1 固件 / 协议 / 型号 / 品牌四维稳定性切片",
        "",
    ]
    if any(q["stability_assessment"]["slices"].values()):
        lines += _table(
            ("维度", "属性", "运营桩", "故障桩", "离线桩", "故障次数", "未恢复", "离线次数", "故障桩占比"),
            (
                (
                    _DIMS[dim],
                    r["attribute_value"],
                    r["total_operational_devices"],
                    r["affected_fault_devices"],
                    r["affected_offline_devices"],
                    r["fault_event_count"],
                    r["unrecovered_fault_count"],
                    r["offline_event_count"],
                    _percent(r["fault_device_ratio"]),
                )
                for dim, rows in q["stability_assessment"]["slices"].items()
                for r in rows
            ),
        )
    else:
        lines += ["本期无运营桩可供比较。", ""]
    governance = q["stability_assessment"]["ledger_governance"]
    lines += ["### 4.2 台账健康度与治理建议", "", *("- " + _cell(x) for x in governance), ""]
    lines += ["### 4.3 下一周期优先建议", ""]
    priorities = dict.fromkeys([*q["next_period_priorities"], *q["stability_assessment"]["insights"]])
    remaining = [x for x in priorities if x not in governance] or list(priorities)
    lines += ["- " + _cell(x) for x in remaining]
    return "\n".join(lines)
