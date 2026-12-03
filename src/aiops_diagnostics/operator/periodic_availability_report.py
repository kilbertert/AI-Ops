"""周期报告装配：模型提供解释，所有计数、关联与百分比均来自冻结的基线。"""

import re
from collections import Counter, defaultdict
from datetime import datetime
from html import escape

from aiops_diagnostics.common.scalar_rules import format_stored_time, now_utc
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
    format_duration_human,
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
    chains = defaultdict(list)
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
            if chain and len(chains[category]) < 5:
                chains[category].append(f"{cid}：" + "；".join(chain))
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
            dict(row, offline_duration_display=format_duration_human(row["offline_seconds"]))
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
        if v and v[0]["affected_devices"]
    ]
    quality = dict(
        sub_health_warnings=sorted(
            (w for group in warnings.values() for w in group),
            key=lambda r: (-r["trigger_count"], r["site_id"], r["device_id"]),
        ),
        stability_assessment={
            "slices": slices,
            "ledger_governance": governance,
            "insights": [*(insights or ["本期无受影响运营设备。"]), *repairs],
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
    intro = f"运营桩 {devices} 台，主型号：{model}。"
    avail, rate = site["device_time_availability"], site["true_fault_free_order_rate"]
    orders = site["total_valid_orders"]
    gun_issue = any(
        entry.raw_codes[0] in {"187", "69", "EVDisconnected"}
        for code in site.get("abnormal_stop_codes", {})
        if (entry := DEFAULT_FAULT_DICTIONARY.lookup_order_stop(code))
    )
    parts = "现场排查"
    if faults or offline:
        level = "P0"
        duration = format_duration_human(max((r["offline_seconds"] for r in offline), default=0))
        reason = f"未恢复故障 {len(faults)} 条，持续失联 {len(offline)} 台"
        if offline:
            reason += f"，最长失联 {duration}"
        if avail == 0 and offline:
            reason = "全站瘫痪：" + reason
        guidance = list(
            dict.fromkeys(
                f"【{f['spare_parts_tag']}】{f['error_code_display']}：{f['ops_action']}" for f in faults
            )
        )
        if offline:
            guidance.append(f"持续失联 {len(offline)} 台，最长 {duration}；先确认现场供电与通信。")
        parts = " ".join(guidance)
        action = "立即派人上门，按故障逐项核查；恢复后现场试充。"
    elif (
        orders
        and avail is not None
        and avail >= 0.98
        and (gun_issue or (rate is not None and rate < 0.90 and site["effective_abnormal_orders"] >= 2))
    ):
        level = "P1"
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
        intro + reason + "。" + action,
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
            findings.append(f"{_DIMS[dim]}{problem}：{n} 台运营桩，占 {n / total:.1%}。")
    repairs = ["".join(findings) + "请联系设备供应商或实施人员补录台账。"] if findings else []
    governance = list(repairs) or ["未发现固件、品牌或型号缺失及品牌误填协议名。"]
    for dim in ("firmware_version", "device_type_name"):
        rows = slices[dim]
        highest = max((r["fault_device_ratio"] for r in rows), default=0)
        if highest:
            values = "、".join(r["attribute_value"] for r in rows if r["fault_device_ratio"] == highest)
            governance.append(f"{_DIMS[dim]}中故障桩占比最高：{values}（{highest:.1%}）。")
    return governance, repairs


def _overview(b, priorities, attribution):
    status = attribution.status
    banners = {
        "skipped_customer_edge": "注：当前处于本地安全隔离模式（客户边缘不调用模型，"
        "skipped_customer_edge），报告内所有数据均由系统精确核算，"
        "故障原因已结合标准设备字典为您自动翻译整理。",
        "skipped_no_anomalies": "注：本周期全网设备运行平稳，未发现有效异常故障或离线隐患"
        "（没有需模型取证的异常，skipped_no_anomalies）。",
        "completed": "本周期报告已完成后端精确核算、标准故障字典映射与 AI 交叉取证归因。",
    }
    banner = banners.get(
        status,
        f"注：本次未能完成 AI 取证（{_STATUS.get(status, status)}，{status}），"
        "所有客观指标已精确核算，已知故障码已结合标准设备字典自动翻译。",
    )
    cutoff = f"（尚未完结，统计截至 {b['effective_end']}）" if b["window_end"] != b["effective_end"] else ""
    lines = [
        f"{b['window_start']} 至 {b['window_end']}{cutoff}，共 {len(b['sites'])} 个场站、"
        f"{b['total_operational_devices']} 台运营桩、{b['total_operational_guns']} 把运营枪；"
        f"设备时间可用率（设备在线通电时间占比）为 {_percent(b['device_time_availability'])}，"
        f"真实无故障订单率（车主扫码后顺利充上电的比例）为 {_percent(b['true_fault_free_order_rate'])}。",
        f"已自动过滤 {b['noise_funnel']['stripped_business_stops']} 笔"
        "余额不足、充满自停、用户/APP 主动结束等非设备故障停机单，"
        f"共核对 {b['raw_fault_records']} 条原始告警，窗内刷屏告警折叠为 "
        f"{b['folded_fault_clusters']} 个有效故障簇。",
        f"立即派人上门（P0）{len(priorities['P0'])} 站，优先排查枪头与信号（P1）{len(priorities['P1'])} 站，"
        f"关注闲置与隐患（P2）{len(priorities['P2'])} 站。"
        if any(priorities.values())
        else "全网无紧急派单。",
    ]
    duration = format_duration_human(b["unavailable_gun_seconds"])
    return dict(
        status_banner=banner,
        plain_summary_lines=lines,
        global_summary=attribution.global_summary or "".join(lines),
        dispatch_priorities=priorities,
        unavailable_gun_seconds_display=duration,
        kpi_explanations=[
            f"设备时间可用率按枪口计算：从可运营时长中扣除故障、离线时间；本期不可用枪秒累计为 {duration}。",
            "真实无故障订单率是有效订单中未因异常结束的比例；没有有效订单时显示“—”。",
            "有效异常单已排除余额不足和用户主动结束等正常停机，不等于每笔都已确认设备损坏。",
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
    return "—" if ratio is None else f"{ratio * 100:.4f}%"


def _table(headers, rows):
    def line(values):
        return "| " + " | ".join(_cell(v) for v in values) + " |"

    return [line(headers), line(["---"] * len(headers)), *(line(row) for row in rows), ""]


def _markdown(sections):
    o = sections["overview"]
    lines = [
        "# 周期可用报告",
        "",
        "> " + _cell(o["status_banner"]),
        "",
        "## 一、整体运营大盘与行动分级（运营概览）",
        "",
        *map(_cell, o["plain_summary_lines"]),
        "",
    ]
    if o["global_summary"] != "".join(o["plain_summary_lines"]):
        lines += [_cell(o["global_summary"]), ""]
    lines += ["### 指标看板"]
    lines += _table(
        ("指标", "结果"),
        (
            (
                v,
                (
                    _percent(o["kpi_board"][k])
                    if k in ("device_time_availability", "true_fault_free_order_rate")
                    else o["unavailable_gun_seconds_display"]
                    if k == "unavailable_gun_seconds"
                    else o["kpi_board"][k]
                ),
            )
            for k, v in _KPI.items()
        ),
    )
    lines += ["- " + _cell(t) for t in o["kpi_explanations"]]
    lines += ["", "### 去噪漏斗"]
    lines += _table(("环节", "数量"), ((v, o["noise_funnel"][k]) for k, v in _FUNNEL.items()))
    lines += ["### 本期紧急派单分级清单"]
    for level, rows in o["dispatch_priorities"].items():
        lines += ["#### " + level]
        lines += (
            _table(
                ("场站", "原因", "备件提示", "行动"),
                ((r[k] for k in ("site_name", "reason", "spare_parts_guidance", "action")) for r in rows),
            )
            if rows
            else ["本期无此级别派单。", ""]
        )
    lines += ["## 二、重点异常场站运维实况（场站运营明细）"]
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
                "一分钟诊断：" + _cell(s["site_summary"]),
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
            ("桩", "枪", "故障名称与原代码", "备件提示", "故障原因", "发生时间", "分类", "诊断说明"),
            (
                (
                    f["device_code"],
                    f["child_device_code"],
                    f["error_code_display"],
                    f["spare_parts_tag"],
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
            ("桩", "规格", "协议", "离线时间", "失联时长"),
            (
                (
                    r[k]
                    for k in ("device_code", "spec", "protocol", "offline_time", "offline_duration_display")
                )
                for r in s["continuously_offline_devices"]
            ),
        )
    lines += [
        "## 三、深度诊断：根因分布与亚健康预警（质量洞察）",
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
    q = sections["quality_insights"]
    lines += ["### 亚健康设备预警"]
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
    lines += ["## 四、设备资产质量与批次稳定性复盘", "### 固件与型号稳定性"]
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
    lines += [
        "### 台账健康度与治理建议",
        *map(_cell, q["stability_assessment"]["ledger_governance"]),
        "",
    ]
    observations = [
        x
        for x in q["stability_assessment"]["insights"]
        if x not in q["stability_assessment"]["ledger_governance"]
    ]
    if observations:
        lines += ["### 稳定性观察", *map(_cell, observations)]

    lines += ["", "### 下一周期优先建议", *("- " + _cell(x) for x in q["next_period_priorities"])]
    return "\n".join(lines)
