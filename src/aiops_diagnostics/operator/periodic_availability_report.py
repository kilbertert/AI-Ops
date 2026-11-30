"""周期报告装配：模型提供解释，所有计数、关联与百分比均来自冻结的基线。"""

from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import datetime
from html import escape
from operator import itemgetter

from aiops_diagnostics.common.scalar_rules import format_stored_time, now_utc
from aiops_diagnostics.operator.periodic_availability_attribution import (
    ATTRIBUTION_CATEGORIES,
    indexed_clusters,
    indexed_offline_events,
    indexed_unrecovered_faults,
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
_STATUS = {
    "degraded_model_unavailable": "模型不可用",
    "degraded_timeout_or_budget": "取证预算耗尽或模型结果无效",
    "skipped_customer_edge": "客户边缘不调用模型",
    "skipped_no_anomalies": "没有需模型取证的异常",
}


def assemble_periodic_report(baseline, attribution, *, language="zh", generated_at=None, tenant_id=None):
    del language
    stamp = generated_at or now_utc()
    if isinstance(stamp, datetime):
        stamp = format_stored_time(stamp)
    summary = attribution.global_summary or (
        f"本周期共 {baseline['total_valid_orders']} 笔有效订单，"
        f"其中 {baseline['effective_abnormal_orders']} 笔为有效异常单。"
    )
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
        global_summary=summary,
    )
    ais = {r["cluster_id"]: r for r in attribution.cluster_attributions}
    events = Counter()
    affected = Counter()
    by_device = defaultdict(set)
    chains = defaultdict(list)
    lookup = defaultdict(list)
    clusters = []
    for c in indexed_clusters(baseline):
        ai = ais.get(c["cluster_id"], {})
        category = ai.get("category", _UNKNOWN)
        events[category] += 1
        by_device[str(c["site_id"]), str(c["device_id"])].add(category)
        note = attribution.unrecovered_fault_notes.get(c["cluster_id"]) or ai.get("summary", "")
        lookup[tuple(str(c[k]) for k in ("site_id", "device_id", "child_device_id", "error_code"))].append(
            (c["first_fault_time"], c["last_fault_time"], category, note)
        )
        chain = ai.get("evidence_chain", [])
        if chain and len(chains[category]) < 5:
            chains[category].append(f"{c['cluster_id']}：" + "；".join(chain))
        clusters.append(dict(c, category=category, summary=ai.get("summary", ""), evidence_chain=chain))
    for oe in indexed_offline_events(baseline):
        ai = ais.get(oe["event_id"], {})
        category = ai.get("category", _UNKNOWN)
        events[category] += 1
        by_device[str(oe["site_id"]), str(oe["device_id"])].add(category)
        chain = ai.get("evidence_chain", [])
        if chain and len(chains[category]) < 5:
            chains[category].append(f"{oe['event_id']}：" + "；".join(chain))
        clusters.append(
            dict(
                oe,
                cluster_id=oe["event_id"],
                category=category,
                summary=ai.get("summary", ""),
                evidence_chain=chain,
            )
        )
    for spans in lookup.values():
        spans.sort()
    unrecovered_ids = {
        (
            str(f["site_id"]),
            str(f["device_id"]),
            str(f["child_device_id"]),
            str(f["error_code"]),
            f["fault_time"],
        ): f["fault_id"]
        for f in indexed_unrecovered_faults(baseline)
    }
    fault_cats = getattr(attribution, "unrecovered_fault_categories", {}) or {}
    stations = []
    for site in baseline["sites"]:
        sid = site["site_id"]
        for dev, n in site["abnormal_orders_by_device"].items():
            cats = by_device.get((sid, dev), set()) - {_UNKNOWN}
            affected[next(iter(cats)) if len(cats) == 1 else _UNKNOWN] += n
        faults = []
        for f in site["unrecovered_hardware_faults"]:
            category, note = _UNKNOWN, ""
            spans = lookup.get(
                tuple(str(f[k]) for k in ("site_id", "device_id", "child_device_id", "error_code")), ()
            )
            idx = bisect_right(spans, f["fault_time"], key=itemgetter(0)) - 1
            if idx >= 0 and f["fault_time"] <= spans[idx][1]:
                category, note = spans[idx][2:]
            fid = unrecovered_ids.get(
                (
                    str(sid),
                    str(f["device_id"]),
                    str(f["child_device_id"]),
                    str(f["error_code"]),
                    f["fault_time"],
                )
            )
            if fid:
                if fid in fault_cats:
                    category = fault_cats[fid]
                if fid in attribution.unrecovered_fault_notes:
                    note = attribution.unrecovered_fault_notes[fid]
            faults.append(
                dict(
                    f,
                    fault_id=fid,
                    category=category,
                    category_label=ATTRIBUTION_CATEGORIES[category],
                    diagnosis_note=note or "核对现场告警与恢复记录。",
                )
            )
        stations.append(
            {
                **{
                    k: site[k]
                    for k in (
                        "site_id",
                        "site_name",
                        "total_valid_orders",
                        "effective_abnormal_orders",
                        "device_time_availability",
                        "true_fault_free_order_rate",
                        "continuously_offline_devices",
                    )
                },
                "predominant_models": site["device_models"],
                "unrecovered_hardware_faults": faults,
                "site_summary": attribution.site_narratives.get(sid)
                or f"本期有 {len(faults)} 条未恢复故障。",
            }
        )
    total = baseline["effective_abnormal_events"]
    categories = [
        dict(
            category=k,
            label=label,
            event_count=events[k],
            affected_abnormal_orders=affected[k],
            percentage=round(100 * events[k] / total, 2) if total else 0,
            summary=attribution.category_summaries.get(k)
            or ("暂无已归入的事件。" if not events[k] else "按当前证据归集。"),
            evidence_chain=chains[k],
        )
        for k, label in ATTRIBUTION_CATEGORIES.items()
    ]
    slices = baseline["stability_slices"]
    insights = attribution.stability_insights or [
        f"{_DIMS[k]}：受影响设备最多的组为 {v[0]['attribute_value']}（{v[0]['affected_devices']} 台）。"
        for k, v in slices.items()
        if v and v[0]["affected_devices"]
    ]
    quality = dict(
        sub_health_warnings=[
            dict(
                r,
                advice=attribution.sub_health_advice.get(str(r["device_id"]))
                or "对照单枪告警与整桩重连时序，核实重复触发原因。",
            )
            for r in baseline["sub_health_candidates"]
        ],
        stability_assessment={"slices": slices, "insights": insights or ["本期无受影响运营设备。"]},
        next_period_priorities=attribution.next_period_priorities
        or ["复核未恢复故障及持续失联设备，再跟踪高频自恢复事件。"],
    )
    sections = dict(
        overview=overview,
        root_cause_distribution={"categories": categories, "cluster_attributions": clusters},
        site_operations=stations,
        quality_insights=quality,
    )
    return dict(
        baseline,
        phase="phase1_full_report",
        ai_diagnosis_status=attribution.status,
        ai_diagnosis_trace={**attribution.trace, "degradation_reason": attribution.degradation_reason},
        generated_at=stamp,
        sections=sections,
        report_markdown=_markdown(sections, attribution.status),
    )


def _cell(value):
    if value is None:
        return "—"
    if isinstance(value, dict):
        value = "；".join(f"{k}：{v}" for k, v in value.items())
    return escape(str(value)).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def _percent(ratio):
    return "—" if ratio is None else f"{ratio * 100:.4f}%"


def _table(headers, rows):
    def line(values):
        return "| " + " | ".join(_cell(v) for v in values) + " |"

    return [line(headers), line(["---"] * len(headers)), *(line(row) for row in rows), ""]


def _markdown(sections, status):
    o = sections["overview"]
    meta = o["meta"]
    lines = ["# 周期可用报告", ""]
    if status != "completed":
        lines.extend(
            [f"> AI 归因未执行或未完成：{_STATUS.get(status, status)}（{status}）。指标由后端核算。", ""]
        )
    lines += [
        "## 一、运营概览",
        f"{meta['period_type']} · {meta['window_start']} 至 {meta['window_end']}；"
        f"统计截至 {meta['effective_end']}。",
        "",
        _cell(o["global_summary"]),
        "",
        "### 指标看板",
    ]
    lines += _table(
        ("指标", "结果"),
        (
            (
                v,
                (
                    _percent(o["kpi_board"][k])
                    if k in ("device_time_availability", "true_fault_free_order_rate")
                    else o["kpi_board"][k]
                ),
            )
            for k, v in _KPI.items()
        ),
    )
    lines += ["### 去噪漏斗"]
    lines += _table(("环节", "数量"), ((v, o["noise_funnel"][k]) for k, v in _FUNNEL.items()))
    lines += [
        "## 二、根因分布",
        "按折叠故障簇与离线事件计数。离线本身不能证明网络故障，未获归因的事件列入证据不足。",
        "波及异常单按同站同桩关联，并非逐单确认根因；无唯一分类的订单列入证据不足。",
        "",
    ]
    lines += _table(
        ("归因分类", "事件数", "波及异常单", "事件占比", "说明", "证据链"),
        (
            (
                r["label"],
                r["event_count"],
                r["affected_abnormal_orders"],
                f"{r['percentage']}%",
                r["summary"],
                "；".join(r["evidence_chain"]),
            )
            for r in sections["root_cause_distribution"]["categories"]
        ),
    )
    lines += ["## 三、场站运营明细"]
    for s in sections["site_operations"]:
        models = (
            "、".join(
                f"{_cell(m['device_type_name'] or '未知型号')}（{m['device_count']} 台）"
                for m in s["predominant_models"][:3]
            )
            or "无运营设备"
        )
        lines.extend(
            [
                "### " + _cell(s["site_name"] or s["site_id"]),
                _cell(s["site_summary"]),
                f"有效订单 {s['total_valid_orders']}，有效异常单 {s['effective_abnormal_orders']}。",
                "",
                f"时间可用率：{_percent(s['device_time_availability'])}；"
                f"无故障订单率：{_percent(s['true_fault_free_order_rate'])}。",
                f"主要型号：{models}。",
                "",
                "未恢复故障",
            ]
        )
        lines += _table(
            ("桩", "枪", "故障码", "故障原因", "发生时间", "分类", "诊断说明"),
            (
                (
                    f["device_code"],
                    f["child_device_code"],
                    f["error_code"],
                    f.get("error_reason"),
                    f["fault_time"],
                    f["category_label"],
                    f["diagnosis_note"],
                )
                for f in s["unrecovered_hardware_faults"]
            ),
        )
        lines += ["持续失联（不设时长阈值）"]
        lines += _table(
            ("桩", "规格", "协议", "离线时间", "失联秒数"),
            (
                (r[k] for k in ("device_code", "spec", "protocol", "offline_time", "offline_seconds"))
                for r in s["continuously_offline_devices"]
            ),
        )
    q = sections["quality_insights"]
    lines += ["## 四、质量洞察", "### 亚健康设备预警"]
    lines += _table(
        ("场站", "设备", "风险模式", "故障触发", "离线重连", "排查建议"),
        (
            (
                r[k]
                for k in (
                    "site_id",
                    "device_code",
                    "risk_pattern",
                    "fault_trigger_count",
                    "offline_reconnect_count",
                    "advice",
                )
            )
            for r in q["sub_health_warnings"]
        ),
    )
    lines += ["### 固件与型号稳定性"]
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
    lines += [_cell(x) for x in q["stability_assessment"]["insights"]]
    lines += ["", "### 下一周期优先建议", *("- " + _cell(x) for x in q["next_period_priorities"])]
    return "\n".join(lines)
