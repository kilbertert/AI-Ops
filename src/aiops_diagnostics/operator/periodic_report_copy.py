"""周期可用报告的业务文案；上游记录不经过文案表。"""

import math
from datetime import timedelta

from aiops_diagnostics.common.i18n import DEFAULT_LANGUAGE, effective_language, localized_pack
from aiops_diagnostics.common.scalar_rules import (
    DEFAULT_DISPLAY_TIMEZONE,
    as_datetime,
    as_integer,
    display_zone,
    resolve_display_timezone,
)
from aiops_diagnostics.health.rules import ORDER_STATUS
from aiops_diagnostics.operator.periodic_fault_dictionary import format_duration_human

REPORT_COPY = {
    "en": {
        "other_healthy": "Other chargers operating normally: {n}",
        "site_ops_owner": "Suggested owner: site operations",
        "archive_desc": (
            "Keep a copy of the full report, including "
            "site details and the evidence behind dispatch priorities."
        ),
        "preview_cta": "Open interactive report preview",
        "download_preview_file": "Download {fmt} report",
        "repeated_open": " ({n:,} repeated unresolved records)",
        "title": "Charging network availability report",
        "daily": "Daily report",
        "weekly": "Weekly report",
        "monthly": "Monthly report",
        "all_sites": "All authorized sites",
        "selected": "Selected sites: {n}",
        "selected_scope": "Selected sites",
        "report_scope": "Report scope",
        "partial_window_note": (
            "This period is still in progress. Data through {time} cover {duration}. For a full "
            "review, select a completed period or the last 7 or 30 days."
        ),
        "cutoff": "Data through {time}",
        "range": "{start} to {end}",
        "page": "Page {n}",
        "readonly": "Read-only report",
        "disclaimer": (
            "This report provides diagnostic guidance only. No orders, equipment settings "
            "or service records have been changed."
        ),
        "pending": "Preparing the availability report",
        "success": "Export complete",
        "failed": "Export failed",
        "ch1": "1. Network performance and field priorities",
        "ch2": "2. Site operations and outstanding incidents",
        "ch3": "3. Root causes and early warnings",
        "ch4": "4. Asset health and fleet reliability",
        "board": "Operating indicators",
        "funnel": "From raw alerts to actionable incidents",
        "dispatch": "Field dispatch priorities",
        "causes": "Distribution across six root causes",
        "warnings": "Equipment to monitor",
        "slices": "Reliability by equipment group",
        "samples": "Abnormal order samples",
        "ledger": "Asset register and maintenance priorities",
        "unrecovered": "Unresolved hardware faults",
        "offline": "Persistently offline chargers",
        "idle": "Sites without orders",
        "none": "No records this period.",
        "site": "Site",
        "device": "Charger",
        "gun": "Connector",
        "priority": "Priority",
        "reason": "Observed problem",
        "parts": "Parts and tools",
        "action": "First action on site",
        "metric": "Indicator",
        "value": "Result",
        "stage": "Filtering stage",
        "count": "Count",
        "category": "Cause",
        "orders": "Affected orders",
        "share": "Share of incidents",
        "diagnosis": "Assessment",
        "time": "Time",
        "duration": "Duration",
        "code": "Fault or stop reason",
        "dimension": "Dimension",
        "attribute": "Group",
        "firmware": "Firmware",
        "protocol": "Protocol",
        "model": "Model",
        "brand": "Brand",
        "unknown": "Not recorded",
        "faults": "Fault events",
        "offline_events": "Offline events",
        "order_no": "Order number",
        "status": "Order status",
        "status2": "Uncontrollable fault",
        "status3": "Manually handled anomaly",
        "status5": "Controllable abnormal stop",
        "devices": "Chargers in service",
        "guns": "Connectors in service",
        "valid": "Valid orders",
        "availability": "Connector time availability",
        "rate": "Fault-free order rate",
        "raw": "Raw abnormal orders",
        "stripped": "Orders excluded as noise",
        "abnormal": "Effective abnormal orders",
        "clusters": "Fault clusters",
        "events": "Effective abnormal events",
        "seconds": "Unavailable connector-seconds",
        "tabs": ("Dashboard~Causes and fleet~Site operations~Open incidents"),
        "raw_faults": "Raw fault records",
        "raw_offline": "Raw offline records",
        "in_window": "Offline incidents in window",
        "evidence": "Supporting evidence",
        "model_version": "Rule version",
        "report_id": "Report ID",
        "generated": "Generated at",
        "stop_raw": "Stop reason as recorded",
        "affected_devices": "Chargers with faults",
        "offline_devices": "Chargers with outages",
        "fault_share": "Share of chargers with faults",
        "fault_count": "Fault occurrences",
        "reconnect_count": "Reconnections",
        "banner_edge": (
            "This report uses local operating records. Standard fault descriptions explain "
            "what to check on site; they do not establish the cause of an incident."
        ),
        "banner_clean": (
            "No incidents called for deeper investigation this period. The figures below "
            "come directly from the operating records."
        ),
        "banner_done": (
            "The operating figures are drawn from site records. Where additional evidence "
            "was available, it was cross-checked to guide the field response."
        ),
        "banner_other": (
            "Additional investigation could not be completed. The measured indicators and "
            "standard checks for known fault codes are still available."
        ),
        "overview1": (
            "For the sites in scope ({sites}), the active connector count was {guns} and "
            "the number of valid charging sessions was {orders}. Connector availability was "
            "{availability}; this measures the time a connector could be used, not how "
            "often a driver chose to use it."
        ),
        "overview2": (
            "The fault-free order rate was {rate}. After routine stops were excluded, the "
            "count of abnormal orders stood at {abnormal}. The dispatch list separates "
            "immediate loss of service from recurring problems that merit a planned visit."
        ),
        "interpret": (
            "Read the two rates together. A connector can stay online while several drivers "
            "fail to charge. The filtering table separates those interruptions from "
            "ordinary stops; a dash means there was no denominator, not that performance "
            "was perfect."
        ),
        "dispatch_intro": (
            "Start with ongoing outages, then visit sites where transactions fail despite "
            "equipment remaining online. For each visit, the list separates the observed "
            "symptom, what to bring and the first check to make."
        ),
        "site_intro": (
            "Sites are ordered by the impact on drivers. Use the equipment identifier and "
            "first recorded incident time below to find the affected unit before replacing "
            "any component."
        ),
        "lead0": "Restore service first.",
        "lead1": "Investigate interrupted charging.",
        "lead2": "Check for repeated faults or idle capacity.",
        "lead_ok": "Continue routine monitoring.",
        "p2": (
            "Repeated warnings warrant a planned visit before an intermittent problem "
            "becomes a sustained outage."
        ),
        "act0": (
            "Verify power and connectivity on site, then check the specific component named "
            "in the fault record."
        ),
        "act1": (
            "Compare the charger log with the stop record and verify the connector with a "
            "supervised test charge."
        ),
        "act2": (
            "Review repeat alerts and reconnections on the same charger before scheduling replacement work."
        ),
        "act_idle": ("Check access, signage and parking occupancy before treating low usage as a fault."),
        "act_ok": ("Compare the next reporting window with this one and investigate any new interruption."),
        "cause_intro": (
            "Each incident is counted once across the six causes below. The order column "
            "measures customer impact separately; it is not another count of incidents."
        ),
        "cause_comment": (
            "The incident total for the period was {events}; the number still awaiting a "
            "diagnosis supported by evidence is {unknown}. Compare the time and location of "
            "related events before deciding whether to work on one charger or on the site's "
            "shared supply."
        ),
        "no_cause": ("No incident was assigned to this cause during the reporting period."),
        "warning_comment": (
            "A device that reconnects on its own may still be deteriorating. Compare "
            "repeated alerts on one charger with activity at neighbouring chargers: a "
            "shared interruption points to a different field check than a fault confined to "
            "one connector."
        ),
        "asset_intro": (
            "Compare firmware, protocol, model and brand separately. A large group may "
            "generate more incidents simply because it contains more chargers, so read the "
            "affected share alongside the event count."
        ),
        "asset_health": (
            "Use recurring faults and unresolved incidents to identify groups that deserve "
            "a closer inspection. Compare similar equipment under similar operating "
            "conditions before treating a version or brand as the cause."
        ),
        "asset_ledger": (
            "Missing model or firmware information limits the comparison. At the next "
            "visit, compare the equipment record with the identification plate and record "
            "the installed version so later incidents can be traced to the correct group."
        ),
        "hardware_fault": (
            "The alert points to a charger or connector component. Identify the affected "
            "part on site before ordering a replacement."
        ),
        "single_device_network": (
            "Communication failures are confined to one charger. Compare its connection "
            "history with other units at the same site."
        ),
        "site_common_cause": (
            "The symptoms point to a shared site condition. Check the common power supply, "
            "grounding and network first."
        ),
        "rated_parameter_mismatch": (
            "Operating conditions may differ from the registered ratings. Compare the "
            "nameplate with the measured output before changing any settings."
        ),
        "firmware_or_protocol_batch": (
            "The incidents appear linked to a firmware or protocol group. Compare other "
            "chargers in that group before planning an update."
        ),
        "insufficient_evidence": (
            "An incident was recorded, but the evidence does not yet distinguish a vehicle "
            "issue from a charger or site issue."
        ),
        "risk_both": "Repeated self-clearing faults and reconnections",
        "risk_fault": "Repeated self-clearing faults",
        "risk_offline": "Frequent disconnections and reconnections",
        "density": (
            "The initial count of abnormal orders was {raw}. Filtering removed routine "
            "stops (total excluded: {stops}). The incident breakdown distinguishes fault "
            "clusters ({clusters}) from losses of connectivity ({outages})."
        ),
        "status_edge": "Local read-only assessment",
        "status_done": "Evidence cross-checked",
        "status_clean": "No anomalies requiring further investigation",
        "status_model": "Additional investigation unavailable",
        "status_budget": "Additional investigation incomplete",
        "case_fault": (
            "At {time}, charger {device} reported {fault}; the fault was still open at the reporting cutoff."
        ),
        "case_p1": (
            "At this site the count of orders ending abnormally was {abnormal} out of a "
            "total of {orders}, even though connectors were available for {availability} of "
            "the reporting window."
        ),
        "batch_finding": (
            "The largest model group is {model}, with an active fleet of {devices}. The "
            "number of chargers in that group reporting a fault was {affected}, or {share} "
            "of its fleet. This is a share of chargers, not of charging sessions."
        ),
        "ledger_clean": (
            "The model, brand, protocol and firmware fields are complete, with no protocol "
            "name entered as a brand. Keep the register aligned with changes made during "
            "service visits so that future comparisons stay meaningful."
        ),
        "no_assets": (
            "No operational connectors were recorded in this window. Without a time "
            "denominator, availability cannot be assessed; first check whether the asset "
            "register covers the requested sites."
        ),
        "no_orders": (
            "There were no valid orders in this period. A fault-free order rate cannot be "
            "calculated without orders; this does not mean customers were able to charge "
            "successfully."
        ),
        "dispatch_counts": (
            "The dispatch plan groups sites by the work needed: urgent repair ({p0}), a "
            "check on the charging experience ({p1}), or follow-up ({p2}). The number of "
            "sites in the follow-up group with no orders was {idle}."
        ),
        "warning_high": (
            "At least 50 incidents were recorded for this device. Prioritize a review of "
            "its timeline before the next field visit."
        ),
        "site_id": "Site ID",
        "device_id": "Charger ID",
        "gun_id": "Connector ID",
        "period_start": "Window start",
        "period_end": "Window end (exclusive)",
        "as_of": "Data through",
        "site_count": "Sites in scope",
        "ai_status": "Investigation status",
        "report_info": "Report information",
        "summary": "Executive summary",
        "note": "Notes",
        "open_items": "Outstanding faults and outages",
        "elapsed": "Unreachable time (seconds)",
        "spec": "Equipment specification",
        "stop_code": "Standard stop reason",
        "indicators": "Reading the indicators",
        "followup": "Next-period priorities",
        "mode": "Assessment method",
        "limitation": "Investigation limitation",
        "interpretation": "Interpretation",
        "card_impact": (
            "The number of unresolved hardware faults stands at {faults}, and the number of "
            "chargers still offline at {offline}. Prioritize the affected sites before "
            "assessing charging success."
        ),
        "budget": (
            "The evidence budget is exhausted. Use only the evidence already collected. "
            "Return one valid JSON object without tool calls or commentary. Classify "
            "unresolved cases as insufficient_evidence."
        ),
        "scope_empty": (
            "There are no authorized sites in the requested scope. Equipment and order "
            "performance cannot be assessed for this report."
        ),
        "file_prefix": "Charging network availability report",
        "offline_fact": (
            "Charger {device} has been offline since {time}; the interruption has lasted {duration}."
        ),
        "warning_fact": (
            "Charger {device} registered repeated alerts (faults: {faults}; reconnections: {resets})."
        ),
        "idle_fact": (
            "The connectors were available throughout the window, but no valid orders were recorded."
        ),
        "tool_meter": "Multimeter and site alarm log",
        "tool_connector": "Connector cleaning kit and spare latch and pins",
        "tool_log": "Inspection log and multimeter",
        "part_rectifier": "Matching rectifier module",
        "part_meter": "Compatible energy meter",
        "part_contactor": "Matching DC contactor",
        "part_cable": "Compatible charging cable assembly",
        "part_lock": "Replacement connector lock or connector assembly",
        "part_switch": "Matching power switch or contactor",
        "check_rectifier": (
            "Have a qualified technician check the incoming AC supply, breaker and module "
            "communications before deciding to replace the module."
        ),
        "check_meter": ("Check the meter connections and communications before replacing the meter."),
        "check_contactor": (
            "Keep the charger out of service until a qualified technician has checked the contactor."
        ),
        "check_cable": (
            "Inspect the connector for heat damage and check the cable cooling before "
            "returning it to service."
        ),
        "check_lock": ("Check whether the locking motor moves freely and whether the latch switch responds."),
        "check_switch": (
            "Isolate the charger safely and have the switching device checked for sticking or damage."
        ),
        "site_quiet": (
            "At {site}, the charger count was {devices} and the valid order count was "
            "{orders}. No unresolved fault or persistent outage was recorded at cutoff. "
            "Continue routine monitoring; the records do not justify ordering spare parts."
        ),
        "site_scope": (
            "At {site}, connector availability was {availability} and the valid order count was {orders}."
        ),
        "site_kit": ("Plan the field visit with the following equipment in mind: {parts}."),
    },
    "zh": {
        "other_healthy": "其余 {n} 台桩运行正常",
        "site_ops_owner": "建议负责人：场站运维",
        "archive_desc": "下载完整报告，留存本期指标、站点明细与派单依据。",
        "preview_cta": "查看交互式预览报告",
        "download_preview_file": "下载 {fmt} 报告",
        "repeated_open": "（重复未闭合 {n:,} 条）",
        "title": "充电桩场地运维周期可用报告",
        "daily": "日报",
        "weekly": "周报",
        "monthly": "月报",
        "all_sites": "全部授权场站",
        "selected": "已选 {n} 个场站",
        "selected_scope": "选定场站",
        "report_scope": "统计范围",
        "partial_window_note": (
            "本周期尚未结束（实际仅统计至 {time}，累计观测{duration}）；"
            "若需复盘完整周期运营，请改选已结束周期或近 7/30 天。"
        ),
        "cutoff": "统计截至 {time}",
        "range": "{start} 至 {end}",
        "page": "第 {n} 页",
        "readonly": "只读报告",
        "disclaimer": (
            "声明：本报告由充电桩后台 AI 只读排查助手汇总生成，"
            "仅包含已授权只读查询证据与分析记录，未对订单、计费、"
            "设备或业务工单执行任何变更操作。"
        ),
        "pending": "正在生成运维周期报告",
        "success": "导出成功",
        "failed": "导出失败",
        "ch1": "一、整体运营大盘与行动分级（运营概览）",
        "ch2": "二、重点异常场站运维实况（场站运营明细）",
        "ch3": "三、深度诊断：技术归因分布与亚健康预警（质量洞察）",
        "ch4": "四、设备资产质量与批次稳定性复盘",
        "board": "指标看板",
        "funnel": "去噪漏斗",
        "dispatch": "本期紧急派单分级清单",
        "causes": "异常事件六大标准归因分布",
        "warnings": "亚健康设备预警榜单",
        "slices": "设备批次稳定性切片",
        "samples": "异常订单样本",
        "ledger": "资产健康度总结与台账治理建议",
        "unrecovered": "未恢复硬件故障清单",
        "offline": "持续失联设备盘点",
        "idle": "零订单闲置场站",
        "none": "本期无记录。",
        "site": "场站名称",
        "device": "桩号",
        "gun": "枪编号",
        "priority": "优先级",
        "reason": "核心问题现象（客观事实）",
        "parts": "备件/工具提示",
        "action": "第一步现场行动",
        "metric": "指标",
        "value": "结果",
        "stage": "去噪环节",
        "count": "数量",
        "category": "类别",
        "orders": "波及异常单",
        "share": "事件占比",
        "diagnosis": "场站一分钟诊断",
        "time": "发生时间",
        "duration": "持续时长",
        "code": "故障或停机原因",
        "dimension": "维度",
        "attribute": "属性",
        "firmware": "固件版本",
        "protocol": "协议",
        "model": "设备型号",
        "brand": "桩品牌",
        "unknown": "待补录",
        "faults": "故障次数",
        "offline_events": "离线次数",
        "order_no": "订单号",
        "status": "订单状态",
        "status2": "不可控异常",
        "status3": "异常已人工处理",
        "status5": "可控异常结束",
        "devices": "运营桩数",
        "guns": "运营枪数",
        "valid": "有效订单数",
        "availability": "运营枪时可用率",
        "rate": "真实无故障订单率",
        "raw": "原始异常单",
        "stripped": "剥离业务停机单",
        "abnormal": "有效异常单",
        "clusters": "折叠故障簇",
        "events": "有效异常事件",
        "seconds": "不可用枪秒",
        "tabs": ("汇总看板~归因分布与批次切片~场站运行排行~待处置故障与离线清单"),
        "raw_faults": "原始故障记录",
        "raw_offline": "原始离线记录",
        "in_window": "窗内离线事件",
        "evidence": "证据链",
        "model_version": "统计规则版本",
        "report_id": "报告编号",
        "generated": "生成时间",
        "stop_raw": "停机原因（原记录）",
        "affected_devices": "故障桩",
        "offline_devices": "离线桩",
        "fault_share": "故障桩占比",
        "fault_count": "故障触发",
        "reconnect_count": "离线重连",
        "banner_edge": (
            "本报告采用本地运营记录核算。已知故障码附有现场排查指引，"
            "帮助工程师确定先查哪里；仅凭代码不能断定故障根因。"
        ),
        "banner_clean": ("本周期未检出需要进一步取证的异常。下列指标均来自实际运营记录。"),
        "banner_done": (
            "本报告依据场站运营记录核算指标。对具备补充证据的异常，已交叉核对相关记录，以便安排现场处置。"
        ),
        "banner_other": ("本次未能完成补充取证。实测指标不受影响，已知故障码仍附有标准排查指引。"),
        "overview1": (
            "本周期覆盖 {sites} 个场站，{guns} 把充电枪共对应 {orders} 笔有效订单。"
            "枪口时间可用率为 {availability}，反映的是车主到站时设备具备服务条件的时间占比，"
            "并不等于实际使用频率。"
        ),
        "overview2": (
            "真实无故障订单率为 {rate}。剔除常规停机后，仍有 {abnormal} 笔有效异常订单。"
            "派单清单把需要马上恢复的服务与适合安排巡检的反复异常分列，便于确定出车顺序。"
        ),
        "interpret": (
            "这两个比率要对照着看。充电枪可能一直在线，但接连有车主未能顺利充电。"
            "去噪漏斗将这些中断与常规停机区分开；横线表示没有可用分母，"
            "并不意味着运行毫无问题。"
        ),
        "dispatch_intro": (
            "先处理仍在中断的服务，再排查设备虽在线、订单却频繁受阻的场站。"
            "每次出车可按表分清现场现象、应带物料和到站后的第一步检查。"
        ),
        "site_intro": ("以下场站按对车主的影响排列。换件前，请先按设备编号及首次异常时间定位受影响的设备。"),
        "lead0": "优先恢复现场服务。",
        "lead1": "核查充电中断原因。",
        "lead2": "排查重复故障或设备闲置。",
        "lead_ok": "保持常规巡检。",
        "p2": ("告警反复出现，应安排现场巡检，避免间歇性问题演变为持续停运。"),
        "act0": ("到站先确认供电和通信状态，再按故障记录核查涉及的部件。"),
        "act1": ("对照充电桩日志和订单停机记录，并由现场人员看护试充，验证枪口是否正常。"),
        "act2": ("先核对同一台桩的重复告警和重连记录，再决定是否安排换件。"),
        "act_idle": ("先看进场通道、引导标识和车位占用情况，不要把低使用量直接当成故障。"),
        "act_ok": "下周期对照本期记录，发现新增中断再进一步排查。",
        "cause_intro": ("每起异常只归入下表六类原因之一。波及订单数另行反映对车主的影响，不应与事件数相加。"),
        "cause_comment": (
            "本期共 {events} 起事件，其中 {unknown} 起尚缺乏证据判断具体原因。"
            "先比较相关事件的时间和位置，再决定查单桩还是查场站共用供电。"
        ),
        "no_cause": "本周期未检出此类异常。",
        "warning_comment": (
            "设备能自行重连，不等于隐患已经消失。将同一台桩的重复告警与邻桩记录对照："
            "多桩同时中断时应查共用设施，只有一把枪反复报错时则应先查该枪。"
        ),
        "asset_intro": (
            "分别按固件、协议、型号和品牌比较设备。设备多的组自然可能记录更多事件，"
            "应同时看受影响设备占比，不宜只按事件总数判断稳定性。"
        ),
        "asset_health": (
            "优先关注反复故障或仍有故障未恢复的设备组。先对照运行条件相近的同类设备，"
            "再判断异常是否与某个版本或品牌有关。"
        ),
        "asset_ledger": (
            "型号或固件信息缺失会限制组间比较。下次到场时请将铭牌与台账逐项核对，"
            "并补录实际安装版本，便于后续准确追溯同批设备。"
        ),
        "hardware_fault": ("告警指向桩体或枪口部件；到场后应先核对具体部位，再决定是否换件。"),
        "single_device_network": ("通信异常集中在单台设备，应与同站其他桩的连接记录对照。"),
        "site_common_cause": ("线索指向场站共用的供电、接地或通信条件，宜先从共用设施查起。"),
        "rated_parameter_mismatch": ("设备的工作条件与登记参数可能不一致，需核对铭牌和实际输出。"),
        "firmware_or_protocol_batch": ("异常与软件版本或通信批次有关，宜比较同批次设备的表现。"),
        "insufficient_evidence": ("已记录异常，但现有记录还不能区分设备、车辆或场站侧的原因。"),
        "risk_both": "频繁报错自愈伴随掉线重连",
        "risk_fault": "频繁报错自愈",
        "risk_offline": "频繁掉线重连",
        "density": (
            "本期从 {raw} 笔原始异常单中剥离了 {stops} 笔业务停机单；事件侧归并后，计入 "
            "{clusters} 个故障簇和 {outages} 起窗内离线事件。"
        ),
        "status_edge": "本地安全核算",
        "status_done": "已完成智能交叉取证",
        "status_clean": "未检出需深度取证的异常",
        "status_model": "智能扩展取证暂不可用",
        "status_budget": "智能扩展取证未完成",
        "case_fault": ("{time}，{device} 号桩上报“{fault}”；截至统计截止时，这项故障仍未恢复。"),
        "case_p1": (
            "本站本期共有 {orders} 笔订单，其中 {abnormal} 笔异常结束，"
            "而充电枪在统计期内的时间可用率为 {availability}。"
        ),
        "batch_finding": (
            "运营桩数最多的型号为 {model}，共有 {devices} 台。其中 {affected} 台曾上报故障，"
            "占 {share}；这里统计的是报错桩占比，不是异常订单占比。"
        ),
        "ledger_clean": (
            "型号、品牌、协议和固件信息均已填写，也没有误把协议名称填作品牌。"
            "每次到场检修后，请同步更新台账，确保不同周期的数据仍能相互比较。"
        ),
        "no_assets": (
            "本期未记录到在营充电枪，缺少计算时间可用率所需的分母。请先确认资产台账是否涵盖所选场站。"
        ),
        "no_orders": ("本期没有有效订单，无法计算无故障订单率。这并不说明车主一定能够顺利充电。"),
        "dispatch_counts": (
            "本期有 {p0} 个场站需要紧急抢修，{p1} 个需要核查充电体验，另有 {p2} 个列入跟踪，"
            "其中 {idle} 个没有订单。"
        ),
        "warning_high": ("该设备已记录至少 50 起事件。下次到场前，请优先按时间顺序梳理其告警和中断记录。"),
        "site_id": "场站 ID",
        "device_id": "桩 ID",
        "gun_id": "枪 ID",
        "period_start": "请求开始",
        "period_end": "请求结束（不含）",
        "as_of": "统计截至",
        "site_count": "场站数",
        "ai_status": "AI 归因状态",
        "report_info": "报告信息",
        "summary": "周期摘要",
        "note": "说明",
        "open_items": "待处置故障与离线项",
        "elapsed": "失联秒数",
        "spec": "规格",
        "stop_code": "停机码译名",
        "indicators": "经营指标解读",
        "followup": "下一周期优先建议",
        "mode": "核算方式",
        "limitation": "取证限制",
        "interpretation": "解读",
        "card_impact": (
            "当前有 {faults} 项硬件故障仍未恢复，{offline} 台桩持续离线。请先处理这些场站，"
            "再评估其余充电过程是否顺利。"
        ),
        "budget": (
            "取证预算已到，当前不再提供工具调用。请直接根据已有证据输出一个合法 JSON 对象，"
            "不加前后说明；证据不足项归类为 insufficient_evidence。"
        ),
        "scope_empty": "本期范围内没有授权场站。",
        "file_prefix": "运维周期报告",
        "offline_fact": ("{device} 号桩从 {time} 起持续离线，至统计截止时已失联 {duration}。"),
        "warning_fact": ("{device} 号桩反复上报告警：故障触发 {faults} 次，掉线重连 {resets} 次。"),
        "idle_fact": "本期枪口全程可用，但未记录到有效订单。",
        "tool_meter": "万用表、场站告警记录",
        "tool_connector": "枪头清洁工具、备用卡扣与针脚",
        "tool_log": "巡检记录、万用表",
        "part_rectifier": "同型号整流模块",
        "part_meter": "兼容的计量电表",
        "part_contactor": "同型号直流接触器",
        "part_cable": "匹配的充电枪线总成",
        "part_lock": "备用枪头电子锁或枪头总成",
        "part_switch": "同型号功率开关或接触器",
        "check_rectifier": ("请专业人员先检查交流输入、前端空开和模块通信，再决定是否更换整流模块。"),
        "check_meter": "先核对电表接线和通信，再决定是否更换电表。",
        "check_contactor": "暂不恢复运行，请专业人员先检查接触器。",
        "check_cable": "恢复运行前，检查枪头有无烧蚀，并核查枪线冷却情况。",
        "check_lock": ("检查枪头锁止电机是否卡滞，以及卡扣微动开关能否正常响应。"),
        "check_switch": ("安全隔离充电桩电源，请专业人员检查开关器件是否粘连或损坏。"),
        "site_quiet": (
            "{site} 本期共有 {devices} 台运营桩，记录到 {orders} 笔有效订单。"
            "截至统计截止时间，未见未恢复故障或持续离线设备。维持常规巡检即可，"
            "现有记录不支持订购备件。"
        ),
        "site_scope": ("{site} 本期枪口时间可用率为 {availability}，有效订单共 {orders} 笔。"),
        "site_kit": "本次到站可按以下清单准备：{parts}。",
    },
    "zh-Hant": {
        "other_healthy": "其餘 {n} 台充電樁運作正常",
        "site_ops_owner": "建議負責人：站點維運",
        "archive_desc": "下載完整報告，保存本期指標、站點明細與派工依據。",
        "preview_cta": "查看互動式報告預覽",
        "download_preview_file": "下載 {fmt} 報告",
        "repeated_open": "（重複未結案 {n:,} 筆）",
        "title": "充電站營運維護與可用率報告",
        "daily": "日報",
        "weekly": "週報",
        "monthly": "月報",
        "all_sites": "所有授權場站",
        "selected": "已選取 {n} 個場站",
        "selected_scope": "已選取場站",
        "report_scope": "統計範圍",
        "partial_window_note": (
            "本期尚未結束，資料僅統計至 {time}，共觀測 {duration}。"
            "如需檢視完整週期，請改選已結束的週期或最近 7 天或 30 天。"
        ),
        "cutoff": "資料截至 {time}",
        "range": "{start} 至 {end}",
        "page": "第 {n} 頁",
        "readonly": "唯讀報告",
        "disclaimer": (
            "本報告由充電站後台的 AI 助理彙整，僅供故障診斷參考。"
            "內容限於已授權查閱的資料與分析結果，未變更訂單、計費、設備設定或維修工單。"
        ),
        "pending": "正在產生營運維護報告",
        "success": "匯出完成",
        "failed": "匯出失敗",
        "ch1": "一、整體營運表現與派工順序",
        "ch2": "二、場站營運與待排除的異常",
        "ch3": "三、異常原因分析與設備預警",
        "ch4": "四、資產健康與設備批次穩定性",
        "board": "營運指標總覽",
        "funnel": "從原始紀錄篩出需處理的異常",
        "dispatch": "現場派工優先順序",
        "causes": "異常事件的六大原因分布",
        "warnings": "需持續觀察的設備",
        "slices": "各設備群組的穩定性",
        "samples": "異常訂單樣本",
        "ledger": "資產清冊與維護重點",
        "unrecovered": "尚未排除的硬體故障",
        "offline": "持續離線的充電樁",
        "idle": "零訂單場站",
        "none": "本期無紀錄。",
        "site": "場站名稱",
        "device": "充電樁",
        "gun": "充電槍",
        "priority": "優先順序",
        "reason": "現場觀察到的問題",
        "parts": "備品與工具",
        "action": "到場後的第一步",
        "metric": "指標",
        "value": "結果",
        "stage": "篩選環節",
        "count": "數量",
        "category": "原因類別",
        "orders": "受影響的異常訂單",
        "share": "事件占比",
        "diagnosis": "診斷摘要",
        "time": "發生時間",
        "duration": "持續時間",
        "code": "故障或停止充電的原因",
        "dimension": "分組維度",
        "attribute": "群組",
        "firmware": "韌體版本",
        "protocol": "通訊協定",
        "model": "設備型號",
        "brand": "充電樁品牌",
        "unknown": "尚未登錄",
        "faults": "故障次數",
        "offline_events": "離線次數",
        "order_no": "訂單編號",
        "status": "訂單狀態",
        "status2": "不可控異常",
        "status3": "異常已由人工處理",
        "status5": "可控異常結束",
        "devices": "營運中的充電樁數",
        "guns": "營運中的充電槍數",
        "valid": "有效訂單數",
        "availability": "充電槍時間可用率",
        "rate": "無故障訂單率",
        "raw": "原始異常訂單",
        "stripped": "已排除的業務性停充訂單",
        "abnormal": "確認的異常訂單",
        "clusters": "合併後的故障事件群",
        "events": "有效異常事件",
        "seconds": "充電槍累計不可用秒數",
        "tabs": ("營運總覽~異常原因與設備批次~場站營運排行~待處理故障與離線設備"),
        "raw_faults": "原始故障紀錄",
        "raw_offline": "原始離線紀錄",
        "in_window": "期間內的離線事件",
        "evidence": "佐證紀錄",
        "model_version": "統計規則版本",
        "report_id": "報告編號",
        "generated": "產生時間",
        "stop_raw": "原始停充原因",
        "affected_devices": "發生故障的充電樁",
        "offline_devices": "曾離線的充電樁",
        "fault_share": "故障充電樁占比",
        "fault_count": "故障次數",
        "reconnect_count": "重新連線次數",
        "banner_edge": (
            "本報告依據本地營運紀錄計算指標。已知故障碼附有現場排查指引，"
            "方便維修人員決定從何查起；單憑代碼尚不足以判定事故原因。"
        ),
        "banner_clean": ("本期未發現需要進一步查證的異常。下列數字均來自實際營運紀錄。"),
        "banner_done": (
            "各項指標均按場站營運紀錄計算。對於有其他資料可佐證的異常，已交叉查核相關紀錄，供現場安排處置。"
        ),
        "banner_other": ("本次未能完成補充查證。實測指標不受影響，已知故障碼仍附有標準檢查指引。"),
        "overview1": (
            "本期涵蓋 {sites} 個場站，{guns} 把充電槍合計對應 {orders} 筆有效訂單。"
            "充電槍時間可用率為 {availability}，反映設備處於可提供服務狀態的時間比例，"
            "而不是車主實際使用的頻率。"
        ),
        "overview2": (
            "無故障訂單率為 {rate}。排除例行停止充電的紀錄後，仍有 {abnormal} 筆異常訂單。"
            "派工清單分列須立即恢復的服務，以及適合排入巡檢的反覆異常，方便安排出勤順序。"
        ),
        "interpret": (
            "這兩項比率應對照來看。充電槍可能始終在線，卻接連有車主未能順利充電。"
            "篩選表將這類中斷與正常停止充電區分開來；橫線代表缺少可計算的分母，"
            "並不表示運作毫無問題。"
        ),
        "dispatch_intro": (
            "先處理持續中斷的服務，再排查設備雖在線、訂單卻受阻的場站。每趟出勤前，"
            "可按表確認現場所見、應備物料，以及抵達後的第一項檢查。"
        ),
        "site_intro": (
            "以下場站依對車主的影響排序。更換零件前，請按設備編號與首次記錄異常的時間，"
            "找出受影響的那一台設備。"
        ),
        "lead0": "優先恢復現場服務。",
        "lead1": "釐清充電中斷原因。",
        "lead2": "排查反覆故障或設備閒置。",
        "lead_ok": "維持例行巡檢。",
        "p2": ("警示反覆出現，宜安排到站巡檢，以免間歇性問題演變成持續停機。"),
        "act0": ("到站後先確認供電及連線狀態，再檢查故障紀錄所指的零組件。"),
        "act1": ("比對充電樁日誌與訂單停止紀錄，再由現場人員監看試充，確認充電槍功能。"),
        "act2": ("先查核同一台樁反覆出現的警示與重新連線紀錄，再決定是否需要安排更換零件。"),
        "act_idle": ("先檢查進場動線、指示標誌和車位占用情況，不宜直接把低使用量視為設備故障。"),
        "act_ok": "下期比對本期紀錄，遇到新增的服務中斷再進一步排查。",
        "cause_intro": (
            "每起事件只計入下列六類原因之一。受影響的訂單數另行衡量對車主的影響，不能與事件數相加。"
        ),
        "cause_comment": (
            "本期共記錄 {events} 起事件，其中 {unknown} 起仍缺乏足夠證據判定原因。"
            "先比對相關事件的時間與位置，再決定查單一充電樁或場站共用電源。"
        ),
        "no_cause": "本期沒有事件歸入這一類。",
        "warning_comment": (
            "設備自行重新連線，不代表隱患已經消失。將單一充電樁反覆出現的警示與鄰樁紀錄比對"
            "：多台同時中斷，與僅一把充電槍反覆報錯，到場檢查的重點並不相同。"
        ),
        "asset_intro": (
            "請分別按韌體、通訊協定、型號和品牌比較設備。設備數較多的群組，"
            "事件數往往也較多，應一併查看受影響設備的比例。"
        ),
        "asset_health": (
            "優先檢查反覆出現故障，或仍有故障未排除的設備群組。"
            "先比較運作條件相近的同類設備，再判斷問題是否與特定版本或品牌有關。"
        ),
        "asset_ledger": (
            "缺少型號或韌體資料會限制比較的準確性。下次到站請將設備銘牌與資產清冊比對，"
            "並補登實際安裝的版本，讓後續事件能追溯至正確的設備群組。"
        ),
        "hardware_fault": ("警報指向充電樁或充電槍的零件。到場後先找出實際故障的部位，再決定是否訂購備品。"),
        "single_device_network": ("通訊異常集中在單一充電樁。請比對同站其他設備的連線紀錄，確認問題範圍。"),
        "site_common_cause": ("現有跡象指向場站共用的設施，宜先檢查共用電源、接地與網路連線。"),
        "rated_parameter_mismatch": (
            "實際運轉條件可能與清冊登錄的額定值不同。調整設定前，請將銘牌資料與現場量得的輸出比對。"
        ),
        "firmware_or_protocol_batch": (
            "異常可能集中在特定韌體版本或通訊協定的設備。先比對同組其他充電樁的表現，再評估是否更新。"
        ),
        "insufficient_evidence": ("已記錄到異常，但現有證據尚無法判斷問題出在車輛、充電樁或場站設施。"),
        "risk_both": "反覆告警後自行恢復，且頻繁斷線重連",
        "risk_fault": "反覆告警後自行恢復",
        "risk_offline": "頻繁斷線重連",
        "density": (
            "本期從 {raw} 筆初步標記的異常訂單中扣除 {stops} 筆正常業務停充；事件統計則計入 "
            "{clusters} 組合併後的故障及 {outages} 起期間內的離線事件。"
        ),
        "status_edge": "本地唯讀評估",
        "status_done": "已完成證據交叉比對",
        "status_clean": "未發現需要進一步調查的異常",
        "status_model": "暫時無法進行補充調查",
        "status_budget": "補充調查尚未完成",
        "case_fault": ("{time}，{device} 號樁回報「{fault}」；截至統計截止時，這項故障仍未排除。"),
        "case_p1": (
            "本站本期共有 {orders} 筆訂單，其中 {abnormal} 筆異常結束，"
            "而充電槍在統計期間的時間可用率為 {availability}。"
        ),
        "batch_finding": (
            "在營充電樁數量最多的型號為 {model}，共有 {devices} 台。其中 {affected} "
            "台曾回報故障，占 {share}；這是充電樁的比例，不是異常充電訂單的比例。"
        ),
        "ledger_clean": (
            "型號、品牌、通訊協定與韌體欄位均已填妥，也沒有把通訊協定名稱誤填為品牌。"
            "每次到站維修後，請同步更新資產清冊，讓往後的比較仍有依據。"
        ),
        "no_assets": (
            "本期沒有在營充電槍的紀錄，缺少計算時間可用率所需的分母。請先確認資產清冊是否涵蓋選定的場站。"
        ),
        "no_orders": ("本期沒有有效訂單，無法計算無故障訂單率。這並不代表車主一定能順利充電。"),
        "dispatch_counts": (
            "本期有 {p0} 個場站需緊急搶修，{p1} 個需查核充電體驗，另有 {p2} 個列入追蹤，"
            "其中 {idle} 個沒有訂單。"
        ),
        "warning_high": ("這台設備已記錄至少 50 起事件。下次到站前，請優先依發生順序檢視該設備的事件紀錄。"),
        "site_id": "場站識別碼",
        "device_id": "充電樁識別碼",
        "gun_id": "充電槍識別碼",
        "period_start": "統計起點",
        "period_end": "統計終點（不含）",
        "as_of": "資料截至",
        "site_count": "納入統計的場站數",
        "ai_status": "調查狀態",
        "report_info": "報告資訊",
        "summary": "營運摘要",
        "note": "說明",
        "open_items": "待處理的故障與離線設備",
        "elapsed": "失聯時間（秒）",
        "spec": "設備規格",
        "stop_code": "標準停充原因",
        "indicators": "營運指標解讀",
        "followup": "下期優先事項",
        "mode": "評估方式",
        "limitation": "調查限制",
        "interpretation": "結果解讀",
        "card_impact": (
            "目前仍有 {faults} 項硬體故障未排除，另有 {offline} 台充電樁持續離線。"
            "請優先處理這些場站，再評估充電是否順利完成。"
        ),
        "budget": (
            "取證額度已用盡，不能再呼叫工具。請根據已取得的證據，直接輸出一個有效的 JSON "
            "物件，不加其他說明；證據不足的項目請歸類為 insufficient_evidence。"
        ),
        "scope_empty": ("本期範圍內沒有已授權的場站，因此無法評估設備或訂單表現。"),
        "file_prefix": "充電站營運維護與可用率報告",
        "offline_fact": ("充電樁 {device} 自 {time} 起持續離線，已失聯 {duration}。"),
        "warning_fact": ("充電樁 {device} 反覆出現異常：故障告警 {faults} 次，斷線後重新連線 {resets} 次。"),
        "idle_fact": "整個統計期間充電槍皆可使用，但未記錄到有效訂單。",
        "tool_meter": "三用電表、場站告警紀錄",
        "tool_connector": "充電槍清潔組、備用卡扣與接腳",
        "tool_log": "巡檢紀錄、三用電表",
        "part_rectifier": "同型號整流模組",
        "part_meter": "相容的計量電表",
        "part_contactor": "同型號直流接觸器",
        "part_cable": "相容的充電槍線總成",
        "part_lock": "替換用充電槍電子鎖或槍頭總成",
        "part_switch": "同型號功率開關或接觸器",
        "check_rectifier": ("請合格技術人員先檢查交流輸入、斷路器及模組通訊，再判斷是否更換整流模組。"),
        "check_meter": "先檢查電表接線與通訊，再判斷是否需要更換電表。",
        "check_contactor": "在合格技術人員檢查接觸器前，請暫停使用該充電樁。",
        "check_cable": ("恢復使用前，請檢查充電槍是否有過熱損傷，並確認槍線冷卻狀況。"),
        "check_lock": ("檢查電子鎖馬達運轉是否順暢，以及卡扣開關是否正常作動。"),
        "check_switch": ("安全隔離充電樁電源後，請技術人員檢查開關元件是否卡住或損壞。"),
        "site_quiet": (
            "{site} 本期有 {devices} 台營運中的充電樁，記錄到 {orders} 筆有效訂單。"
            "截至統計終點，未見尚未排除的故障或持續離線的設備。維持例行巡檢即可，"
            "現有紀錄尚不足以支持訂購備品。"
        ),
        "site_scope": ("{site} 本期充電槍的時間可用率為 {availability}，有效訂單共 {orders} 筆。"),
        "site_kit": "安排到場時，可依下列清單準備：{parts}。",
    },
    "de": {
        "other_healthy": "Weitere störungsfreie Ladepunkte: {n}",
        "site_ops_owner": "Zuständig: Standortbetrieb",
        "archive_desc": (
            "Archivieren Sie den vollständigen Bericht mit "
            "Standortdetails und Belegen für die Einsatzplanung."
        ),
        "preview_cta": "Interaktive Berichtsvorschau öffnen",
        "download_preview_file": "Bericht als {fmt} herunterladen",
        "repeated_open": " ({n:,} wiederholte offene Meldungen)",
        "title": "Verfügbarkeitsbericht für das Ladenetz",
        "daily": "Tagesbericht",
        "weekly": "Wochenbericht",
        "monthly": "Monatsbericht",
        "all_sites": "Alle freigegebenen Standorte",
        "selected": "Ausgewählte Standorte: {n}",
        "selected_scope": "Ausgewählte Standorte",
        "report_scope": "Berichtsumfang",
        "partial_window_note": (
            "Der Zeitraum ist noch nicht abgeschlossen. Bis {time} wurden Daten für {duration} "
            "erfasst. Wählen Sie für einen vollständigen Rückblick einen abgeschlossenen Zeitraum "
            "oder die letzten 7 oder 30 Tage."
        ),
        "cutoff": "Datenstand: {time}",
        "range": "{start} bis {end}",
        "page": "Seite {n}",
        "readonly": "Schreibgeschützter Bericht",
        "disclaimer": (
            "Dieser Bericht dient ausschließlich der Diagnose. Aufträge, "
            "Geräteeinstellungen und Wartungsunterlagen wurden nicht verändert."
        ),
        "pending": "Verfügbarkeitsbericht wird erstellt",
        "success": "Export abgeschlossen",
        "failed": "Export fehlgeschlagen",
        "ch1": "1. Netzbetrieb und Prioritäten für den Außendienst",
        "ch2": "2. Standortbetrieb und offene Störungen",
        "ch3": "3. Störungsursachen und Frühwarnsignale",
        "ch4": "4. Anlagenzustand und Zuverlässigkeit des Ladeparks",
        "board": "Betriebskennzahlen",
        "funnel": "Von Rohmeldungen zu relevanten Störungen",
        "dispatch": "Einsatzplan nach Dringlichkeit",
        "causes": "Verteilung auf sechs Ursachengruppen",
        "warnings": "Ladesäulen zur Nachkontrolle",
        "slices": "Zuverlässigkeit nach Gerätegruppe",
        "samples": "Beispiele für auffällige Ladevorgänge",
        "ledger": "Anlagenverzeichnis und Wartungsschwerpunkte",
        "unrecovered": "Offene Hardwarestörungen",
        "offline": "Anhaltend nicht erreichbare Ladesäulen",
        "idle": "Standorte ohne Ladevorgänge",
        "none": "Für diesen Zeitraum liegen keine Einträge vor.",
        "site": "Standort",
        "device": "Ladesäule",
        "gun": "Ladeanschluss",
        "priority": "Priorität",
        "reason": "Beobachtetes Problem",
        "parts": "Ersatzteile und Werkzeug",
        "action": "Erster Schritt vor Ort",
        "metric": "Kennzahl",
        "value": "Ergebnis",
        "stage": "Filterstufe",
        "count": "Anzahl",
        "category": "Ursache",
        "orders": "Betroffene Ladevorgänge",
        "share": "Anteil der Störungen",
        "diagnosis": "Einschätzung",
        "time": "Zeitpunkt",
        "duration": "Dauer",
        "code": "Störung oder Abbruchgrund",
        "dimension": "Gruppierungsmerkmal",
        "attribute": "Gruppe",
        "firmware": "Firmware",
        "protocol": "Protokoll",
        "model": "Modell",
        "brand": "Marke",
        "unknown": "Nicht erfasst",
        "faults": "Störungen",
        "offline_events": "Verbindungsabbrüche",
        "order_no": "Auftragsnummer",
        "status": "Auftragsstatus",
        "status2": "Nicht beherrschbare Störung",
        "status3": "Störung manuell bearbeitet",
        "status5": "Kontrollierter Abbruch wegen Störung",
        "devices": "Ladesäulen in Betrieb",
        "guns": "Ladeanschlüsse in Betrieb",
        "valid": "Gültige Ladevorgänge",
        "availability": "Zeitliche Verfügbarkeit der Ladeanschlüsse",
        "rate": "Anteil störungsfreier Ladevorgänge",
        "raw": "Zunächst als auffällig erfasste Ladevorgänge",
        "stripped": "Als betriebsbedingt ausgeschlossene Abbrüche",
        "abnormal": "Verbleibende auffällige Ladevorgänge",
        "clusters": "Zusammengefasste Störungen",
        "events": "Bereinigte Störungsereignisse",
        "seconds": "Ausfallzeit aller Ladeanschlüsse in Sekunden",
        "tabs": ("Betriebsübersicht~Ursachen und Geräte~Standortbetrieb~Offene Störungen"),
        "raw_faults": "Ursprüngliche Störungsmeldungen",
        "raw_offline": "Ursprüngliche Offline-Meldungen",
        "in_window": "Verbindungsabbrüche im Zeitraum",
        "evidence": "Belege",
        "model_version": "Version des Regelwerks",
        "report_id": "Berichtsnummer",
        "generated": "Erstellt am",
        "stop_raw": "Erfasster Abbruchgrund",
        "affected_devices": "Ladesäulen mit Störung",
        "offline_devices": "Ladesäulen mit Verbindungsabbruch",
        "fault_share": "Anteil der Ladesäulen mit Störung",
        "fault_count": "Anzahl der Störungen",
        "reconnect_count": "Wiederhergestellte Verbindungen",
        "banner_edge": (
            "Dieser Bericht stützt sich auf die vor Ort erfassten Betriebsdaten. Die "
            "Erläuterungen zu bekannten Fehlercodes helfen bei der Fehlersuche; sie sind "
            "für sich genommen kein Nachweis der Ursache."
        ),
        "banner_clean": (
            "Im Berichtszeitraum gab es keinen Vorfall, der eine vertiefte Untersuchung "
            "erforderte. Die nachstehenden Kennzahlen beruhen auf den "
            "Betriebsaufzeichnungen."
        ),
        "banner_done": (
            "Die Kennzahlen stammen aus den Betriebsaufzeichnungen der Standorte. Soweit "
            "weitere Belege vorlagen, wurden sie mit diesen Aufzeichnungen abgeglichen, um "
            "den Einsatz vor Ort zu planen."
        ),
        "banner_other": (
            "Die ergänzende Untersuchung konnte nicht abgeschlossen werden. Die gemessenen "
            "Kennzahlen und die Prüfhinweise zu bekannten Fehlercodes stehen dennoch zur "
            "Verfügung."
        ),
        "overview1": (
            "Im Berichtszeitraum lag die Zahl gültiger Ladevorgänge bei {orders}. Erfasst "
            "wurden die Standorte und Anschlüsse des betrachteten Netzes (Anzahl der "
            "Standorte: {sites}; Anschlüsse in Betrieb: {guns}). Die zeitliche "
            "Verfügbarkeit lag bei {availability}. Sie gibt an, wie lange ein Anschluss "
            "nutzbar war, nicht wie oft er tatsächlich genutzt wurde."
        ),
        "overview2": (
            "Der Anteil störungsfreier Ladevorgänge betrug {rate}. Nach Abzug regulärer "
            "Stopps lag die Zahl auffälliger Vorgänge bei {abnormal}. Die Einsatzliste "
            "unterscheidet zwischen akuten Ausfällen und wiederkehrenden Problemen, für die "
            "sich ein Wartungstermin planen lässt."
        ),
        "interpret": (
            "Betrachten Sie beide Quoten zusammen. Ein Ladeanschluss kann als online "
            "gemeldet sein, obwohl mehrere Ladeversuche scheitern. Die Tabelle zur "
            "Bereinigung trennt solche Unterbrechungen von regulären Stopps. Ein Strich "
            "steht für eine fehlende Bezugsgröße, nicht für einen fehlerfreien Betrieb."
        ),
        "dispatch_intro": (
            "Beheben Sie zunächst andauernde Ausfälle. Danach kommen Standorte an die "
            "Reihe, an denen Ladevorgänge trotz erreichbarer Geräte scheitern. Für jeden "
            "Einsatz sind die Beobachtung, die benötigte Ausrüstung und der erste "
            "Prüfschritt getrennt aufgeführt."
        ),
        "site_intro": (
            "Die Standorte sind nach den Auswirkungen auf die Nutzer geordnet. Ermitteln "
            "Sie vor einem Teiletausch anhand der Gerätekennung und des ersten erfassten "
            "Störungszeitpunkts, welche Einheit betroffen ist."
        ),
        "lead0": "Zuerst den Betrieb wiederherstellen.",
        "lead1": "Unterbrochene Ladevorgänge prüfen.",
        "lead2": ("Wiederholte Störungen oder ungenutzte Kapazität prüfen."),
        "lead_ok": "Regelmäßige Überwachung fortsetzen.",
        "p2": (
            "Die wiederkehrenden Warnungen rechtfertigen einen geplanten Einsatz, bevor aus "
            "einer zeitweiligen Störung ein längerer Ausfall wird."
        ),
        "act0": (
            "Prüfen Sie vor Ort zunächst Stromversorgung und Verbindung, anschließend das "
            "im Störungsprotokoll genannte Bauteil."
        ),
        "act1": (
            "Gleichen Sie das Säulenprotokoll mit dem Abbruchprotokoll ab und prüfen Sie "
            "den Anschluss bei einer beaufsichtigten Probeladung."
        ),
        "act2": (
            "Prüfen Sie wiederholte Meldungen und Neuverbindungen derselben Säule, bevor "
            "Sie einen Teiletausch einplanen."
        ),
        "act_idle": (
            "Prüfen Sie Zufahrt, Beschilderung und Belegung der Stellplätze, bevor Sie "
            "geringe Nutzung als technischen Defekt einstufen."
        ),
        "act_ok": (
            "Vergleichen Sie den nächsten Berichtszeitraum mit dem aktuellen und "
            "untersuchen Sie neu auftretende Unterbrechungen."
        ),
        "cause_intro": (
            "Jeder Vorfall wird genau einer der sechs Ursachenklassen zugeordnet. Die "
            "Spalte mit betroffenen Ladevorgängen zeigt die Auswirkungen auf Nutzer und "
            "zählt nicht weitere Vorfälle."
        ),
        "cause_comment": (
            "Die Gesamtzahl der Vorfälle beträgt {events}. Für die weitere Untersuchung ist "
            "die Zahl noch ungeklärter Fälle maßgeblich: Sie liegt bei {unknown}. "
            "Vergleichen Sie Zeitpunkt und Ort zusammenhängender Ereignisse, bevor Sie die "
            "einzelne Säule oder die gemeinsame Standortversorgung prüfen."
        ),
        "no_cause": ("Im Berichtszeitraum wurde dieser Ursache kein Vorfall zugeordnet."),
        "warning_comment": (
            "Auch ein Gerät, das die Verbindung selbst wiederherstellt, kann sich in einem "
            "zunehmend schlechten Zustand befinden. Vergleichen Sie wiederkehrende "
            "Warnungen mit den Protokollen benachbarter Säulen: Ein gleichzeitiger Ausfall "
            "mehrerer Geräte verlangt eine andere Prüfung als eine Störung an nur einem "
            "Anschluss."
        ),
        "asset_intro": (
            "Vergleichen Sie Firmware, Protokoll, Modell und Marke jeweils für sich. In "
            "großen Gruppen treten allein aufgrund der höheren Säulenzahl oft mehr Vorfälle "
            "auf. Betrachten Sie deshalb neben der Anzahl auch den Anteil der betroffenen "
            "Geräte."
        ),
        "asset_health": (
            "Richten Sie die Prüfung zuerst auf Gruppen mit wiederkehrenden oder noch "
            "offenen Störungen. Vergleichen Sie gleichartige Geräte unter ähnlichen "
            "Betriebsbedingungen, bevor Sie eine bestimmte Version oder Marke als Ursache "
            "ansehen."
        ),
        "asset_ledger": (
            "Fehlende Modell- oder Firmwareangaben schränken den Vergleich ein. Gleichen "
            "Sie beim nächsten Einsatz das Typenschild mit dem Anlagenverzeichnis ab und "
            "dokumentieren Sie die installierte Version. So lassen sich spätere Vorfälle "
            "der richtigen Gerätegruppe zuordnen."
        ),
        "hardware_fault": (
            "Die Meldung weist auf ein Bauteil der Ladesäule oder des Ladeanschlusses hin. "
            "Erst vor Ort das betroffene Teil bestimmen, dann über Ersatz entscheiden."
        ),
        "single_device_network": (
            "Die Kommunikationsstörungen konzentrieren sich auf eine Ladesäule. Ihr "
            "Verbindungsprotokoll mit denen anderer Geräte am selben Standort vergleichen."
        ),
        "site_common_cause": (
            "Die Symptome deuten auf eine gemeinsame Ursache am Standort hin. Zuerst die "
            "gemeinsame Stromversorgung, die Erdung und das Netz prüfen."
        ),
        "rated_parameter_mismatch": (
            "Die tatsächlichen Betriebsbedingungen weichen möglicherweise von den erfassten "
            "Nennwerten ab. Vor einer Änderung der Einstellungen die Angaben auf dem "
            "Typenschild mit den gemessenen Ausgangswerten vergleichen."
        ),
        "firmware_or_protocol_batch": (
            "Die Störungen scheinen auf eine Firmware- oder Protokollgruppe beschränkt zu "
            "sein. Vor der Planung eines Updates weitere Ladesäulen derselben Gruppe "
            "vergleichen."
        ),
        "insufficient_evidence": (
            "Ein Vorfall wurde erfasst. Aus den vorliegenden Belegen geht noch nicht "
            "hervor, ob die Ursache am Fahrzeug, an der Ladesäule oder am Standort liegt."
        ),
        "risk_both": ("Wiederkehrende, von selbst abklingende Störungen und erneute Verbindungsaufbauten"),
        "risk_fault": "Wiederkehrende, von selbst abklingende Störungen",
        "risk_offline": ("Häufige Verbindungsabbrüche mit anschließendem Neuaufbau"),
        "density": (
            "Die Zahl der zunächst als auffällig eingestuften Ladevorgänge lag bei {raw}. "
            "Betriebsbedingte Stopps wurden ausgefiltert; ihre Zahl betrug {stops}. In der "
            "Ereignisstatistik werden Störungsgruppen ({clusters}) und Verbindungsabbrüche "
            "({outages}) getrennt ausgewiesen."
        ),
        "status_edge": "Lokale Auswertung ohne Änderungen",
        "status_done": "Belege abgeglichen",
        "status_clean": "Keine Auffälligkeiten mit weiterem Prüfbedarf",
        "status_model": "Ergänzende Untersuchung nicht verfügbar",
        "status_budget": "Ergänzende Untersuchung nicht abgeschlossen",
        "case_fault": (
            "Um {time} meldete die Ladesäule {device} den Fehler „{fault}“. Zum Stichtag "
            "war er noch nicht behoben."
        ),
        "case_p1": (
            "Die Zahl der Ladevorgänge mit ungewöhnlichem Ende lag an diesem Standort bei "
            "{abnormal}, die Gesamtzahl der Vorgänge bei {orders}. Dabei waren die "
            "Anschlüsse während {availability} des Berichtszeitraums verfügbar."
        ),
        "batch_finding": (
            "Die größte Modellgruppe entfällt auf {model}; ihr Bestand an aktiven "
            "Ladesäulen beträgt {devices}. Die Zahl der Säulen mit Störungsmeldung lag bei "
            "{affected}, ihr Anteil damit bei {share}. Bezugsgröße ist der Säulenbestand, "
            "nicht die Zahl der Ladevorgänge."
        ),
        "ledger_clean": (
            "Modell, Marke, Protokoll und Firmware sind vollständig erfasst; kein "
            "Protokollname ist als Marke eingetragen. Pflegen Sie Änderungen nach jedem "
            "Serviceeinsatz im Anlagenverzeichnis nach, damit spätere Vergleiche "
            "aussagekräftig bleiben."
        ),
        "no_assets": (
            "Im Berichtszeitraum wurde kein in Betrieb befindlicher Anschluss erfasst. "
            "Damit fehlt die zeitliche Bezugsgröße für die Verfügbarkeit. Prüfen Sie "
            "zuerst, ob die ausgewählten Standorte im Anlagenverzeichnis enthalten sind."
        ),
        "no_orders": (
            "Es wurde im Berichtszeitraum kein gültiger Ladevorgang erfasst. Ohne "
            "Ladevorgänge lässt sich der störungsfreie Anteil nicht ermitteln. Daraus folgt "
            "nicht, dass Kunden erfolgreich laden konnten."
        ),
        "dispatch_counts": (
            "Der Einsatzplan unterscheidet Standorte mit dringendem Reparaturbedarf ({p0}), "
            "mit Prüfbedarf beim Ladeablauf ({p1}) und zur Nachkontrolle vorgesehene "
            "Standorte ({p2}). In der letzten Gruppe lag die Zahl der Standorte ohne "
            "Ladevorgang bei {idle}."
        ),
        "warning_high": (
            "Für dieses Gerät wurden mindestens 50 Vorfälle erfasst. Prüfen Sie vor dem "
            "nächsten Einsatz vorrangig den zeitlichen Verlauf."
        ),
        "site_id": "Standort-ID",
        "device_id": "Ladesäulen-ID",
        "gun_id": "Anschluss-ID",
        "period_start": "Beginn des Berichtszeitraums",
        "period_end": "Ende des Berichtszeitraums (exklusiv)",
        "as_of": "Datenstand",
        "site_count": "Anzahl erfasster Standorte",
        "ai_status": "Stand der Untersuchung",
        "report_info": "Berichtsangaben",
        "summary": "Zusammenfassung für die Betriebsleitung",
        "note": "Anmerkungen",
        "open_items": "Offene Störungen und Verbindungsausfälle",
        "elapsed": "Dauer der Nichterreichbarkeit (Sekunden)",
        "spec": "Gerätespezifikation",
        "stop_code": "Standardisierter Abbruchgrund",
        "indicators": "Einordnung der Kennzahlen",
        "followup": "Prioritäten für den nächsten Zeitraum",
        "mode": "Bewertungsmethode",
        "limitation": "Grenzen der Untersuchung",
        "interpretation": "Einordnung",
        "card_impact": (
            "Die Zahl der noch offenen Hardwarestörungen liegt bei {faults}, die der "
            "weiterhin nicht erreichbaren Ladesäulen bei {offline}. Die betroffenen "
            "Standorte haben Vorrang vor der Analyse des Ladeerfolgs."
        ),
        "budget": (
            "Das Prüfkontingent ist ausgeschöpft. Verwenden Sie nur die bereits "
            "vorliegenden Belege. Geben Sie ohne weitere Werkzeugaufrufe oder Erläuterungen "
            "genau ein gültiges JSON-Objekt aus. Ordnen Sie ungeklärte Fälle als "
            "insufficient_evidence ein."
        ),
        "scope_empty": (
            "Im angeforderten Bereich sind keine Standorte freigegeben. Der Betrieb der "
            "Ladepunkte und die Ladevorgänge lassen sich für diesen Bericht nicht bewerten."
        ),
        "file_prefix": "Verfügbarkeitsbericht für das Ladenetz",
        "offline_fact": (
            "Ladesäule {device} ist seit {time} nicht erreichbar. Die Unterbrechung dauert "
            "bereits {duration}."
        ),
        "warning_fact": (
            "Ladesäule {device} meldete wiederholt Auffälligkeiten: {faults} "
            "Störungsmeldungen und {resets} erneute Verbindungsaufbauten."
        ),
        "idle_fact": (
            "Die Ladeanschlüsse waren im gesamten Berichtszeitraum verfügbar; gültige "
            "Ladevorgänge wurden nicht erfasst."
        ),
        "tool_meter": "Multimeter und Alarmprotokoll des Standorts",
        "tool_connector": ("Reinigungsset für Ladestecker, Ersatzverriegelung und Kontaktstifte"),
        "tool_log": "Inspektionsprotokoll und Multimeter",
        "part_rectifier": "Passendes Gleichrichtermodul",
        "part_meter": "Kompatibler Energiezähler",
        "part_contactor": "Passendes Gleichstromschütz",
        "part_cable": "Kompatibler Ladekabelsatz",
        "part_lock": "Ersatzverriegelung oder kompletter Ladestecker",
        "part_switch": "Passender Leistungsschalter oder passendes Schütz",
        "check_rectifier": (
            "Eine Elektrofachkraft sollte zuerst den Wechselstromeingang, den "
            "Schutzschalter und die Kommunikation mit dem Modul prüfen. Erst danach über "
            "einen Modultausch entscheiden."
        ),
        "check_meter": ("Vor einem Zählertausch die Anschlüsse des Zählers und die Datenverbindung prüfen."),
        "check_contactor": (
            "Die Ladesäule außer Betrieb lassen, bis eine Elektrofachkraft das Schütz geprüft hat."
        ),
        "check_cable": (
            "Vor der Wiederinbetriebnahme den Ladestecker auf Hitzeschäden und die "
            "Kabelkühlung auf Funktion prüfen."
        ),
        "check_lock": (
            "Prüfen, ob der Verriegelungsantrieb frei läuft und der Schalter an der Verriegelung anspricht."
        ),
        "check_switch": (
            "Die Ladesäule fachgerecht freischalten und das Schaltgerät auf klemmende "
            "Kontakte oder Schäden prüfen lassen."
        ),
        "site_quiet": (
            "Am Standort {site} wurden {devices} Ladesäulen und {orders} gültige "
            "Ladevorgänge erfasst. Zum Stichtag lagen weder offene Störungen noch "
            "anhaltende Verbindungsausfälle vor. Die reguläre Überwachung genügt; aus den "
            "Aufzeichnungen ergibt sich kein Ersatzteilbedarf."
        ),
        "site_scope": (
            "Am Standort {site} lag die Verfügbarkeit der Ladeanschlüsse bei "
            "{availability}; erfasst wurden {orders} gültige Ladevorgänge."
        ),
        "site_kit": ("Für den Einsatz vor Ort ist folgende Ausrüstung einzuplanen: {parts}."),
    },
    "fr": {
        "other_healthy": "Autres bornes en fonctionnement normal : {n}",
        "site_ops_owner": "Équipe proposée : exploitation du site",
        "archive_desc": (
            "Archivez le rapport complet avec le détail des "
            "sites et les éléments qui motivent les interventions."
        ),
        "preview_cta": "Ouvrir l’aperçu interactif du rapport",
        "download_preview_file": "Télécharger le rapport au format {fmt}",
        "repeated_open": " ({n:,} signalements répétés non résolus)",
        "title": "Rapport de disponibilité du réseau de recharge",
        "daily": "Rapport quotidien",
        "weekly": "Rapport hebdomadaire",
        "monthly": "Rapport mensuel",
        "all_sites": "Tous les sites autorisés",
        "selected": "Sites sélectionnés : {n}",
        "selected_scope": "Sites sélectionnés",
        "report_scope": "Périmètre du rapport",
        "partial_window_note": (
            "La période est en cours. Les données arrêtées au {time} couvrent {duration}. Pour un "
            "bilan complet, choisissez une période terminée ou les 7 ou 30 derniers jours."
        ),
        "cutoff": "Données arrêtées au {time}",
        "range": "Du {start} au {end}",
        "page": "Page {n}",
        "readonly": "Rapport en lecture seule",
        "disclaimer": (
            "Ce rapport sert uniquement au diagnostic. Aucune commande, aucun réglage "
            "d’équipement ni aucun dossier de maintenance n’a été modifié."
        ),
        "pending": "Préparation du rapport de disponibilité",
        "success": "Exportation terminée",
        "failed": "Échec de l’exportation",
        "ch1": "1. Performance du réseau et priorités d’intervention",
        "ch2": "2. Exploitation des sites et incidents en cours",
        "ch3": "3. Causes des incidents et signaux précurseurs",
        "ch4": "4. État des équipements et fiabilité du parc",
        "board": "Indicateurs d’exploitation",
        "funnel": "Des alertes brutes aux incidents à traiter",
        "dispatch": "Ordre de priorité des interventions",
        "causes": ("Répartition des incidents entre six familles de causes"),
        "warnings": "Équipements à surveiller",
        "slices": "Fiabilité par groupe d’équipements",
        "samples": "Exemples de sessions de recharge anormales",
        "ledger": "Registre des équipements et priorités de maintenance",
        "unrecovered": "Pannes matérielles non résolues",
        "offline": "Bornes toujours hors ligne",
        "idle": "Sites sans session de recharge",
        "none": "Aucun enregistrement sur la période.",
        "site": "Site",
        "device": "Borne",
        "gun": "Connecteur",
        "priority": "Priorité",
        "reason": "Problème constaté",
        "parts": "Pièces et outils",
        "action": "Première action sur site",
        "metric": "Indicateur",
        "value": "Résultat",
        "stage": "Étape de filtrage",
        "count": "Nombre",
        "category": "Cause",
        "orders": "Sessions touchées",
        "share": "Part des incidents",
        "diagnosis": "Diagnostic",
        "time": "Horodatage",
        "duration": "Durée",
        "code": "Défaut ou motif d’arrêt",
        "dimension": "Critère de regroupement",
        "attribute": "Groupe",
        "firmware": "Version du micrologiciel",
        "protocol": "Protocole",
        "model": "Modèle",
        "brand": "Marque",
        "unknown": "Non renseigné",
        "faults": "Défauts constatés",
        "offline_events": "Pertes de connexion",
        "order_no": "Numéro de commande",
        "status": "Statut de la commande",
        "status2": "Défaut non maîtrisable",
        "status3": "Anomalie traitée manuellement",
        "status5": "Arrêt anormal maîtrisé",
        "devices": "Bornes en service",
        "guns": "Connecteurs en service",
        "valid": "Sessions valides",
        "availability": "Taux de disponibilité des connecteurs dans le temps",
        "rate": "Part des sessions sans défaut",
        "raw": "Sessions initialement signalées comme anormales",
        "stripped": "Arrêts d’exploitation écartés",
        "abnormal": "Sessions anormales après filtrage",
        "clusters": "Groupes de défauts corrélés",
        "events": "Incidents retenus après filtrage",
        "seconds": "Indisponibilité cumulée des connecteurs en secondes",
        "tabs": ("Tableau de bord~Causes et parc~Exploitation des sites~Incidents en cours"),
        "raw_faults": "Signalements bruts de défaut",
        "raw_offline": "Signalements bruts de déconnexion",
        "in_window": "Déconnexions sur la période",
        "evidence": "Éléments à l’appui",
        "model_version": "Version des règles de calcul",
        "report_id": "Numéro du rapport",
        "generated": "Date de génération",
        "stop_raw": "Motif d’arrêt enregistré",
        "affected_devices": "Bornes ayant présenté un défaut",
        "offline_devices": "Bornes ayant perdu la connexion",
        "fault_share": "Part des bornes ayant présenté un défaut",
        "fault_count": "Nombre de défauts",
        "reconnect_count": "Reconnexions",
        "banner_edge": (
            "Ce rapport s’appuie sur les relevés d’exploitation locaux. Les explications "
            "associées aux codes de défaut orientent les vérifications sur place ; elles ne "
            "suffisent pas à établir la cause d’un incident."
        ),
        "banner_clean": (
            "Aucun incident n’a nécessité d’enquête approfondie sur la période. Les "
            "chiffres ci-dessous proviennent directement des relevés d’exploitation."
        ),
        "banner_done": (
            "Les indicateurs sont calculés à partir des relevés des stations. Lorsque des "
            "éléments complémentaires étaient disponibles, ils ont été recoupés avec ces "
            "relevés pour orienter les interventions."
        ),
        "banner_other": (
            "L’enquête complémentaire n’a pas pu être menée à son terme. Les indicateurs "
            "mesurés et les consignes de vérification des défauts connus restent "
            "disponibles."
        ),
        "overview1": (
            "Sur la période, le nombre de sessions de recharge valides s’élève à {orders} "
            "sur l’ensemble du parc étudié (stations couvertes : {sites} ; connecteurs en "
            "service : {guns}). La disponibilité des connecteurs a atteint {availability}. "
            "Ce taux mesure le temps pendant lequel ils pouvaient servir, et non la "
            "fréquence à laquelle les automobilistes les ont utilisés."
        ),
        "overview2": (
            "La part des sessions sans défaut s’élève à {rate}. Une fois les arrêts normaux "
            "écartés, le nombre de sessions en anomalie s’établit à {abnormal}. Le tableau "
            "des interventions distingue les interruptions à traiter immédiatement des "
            "incidents récurrents qui justifient une visite programmée."
        ),
        "interpret": (
            "Les deux taux se lisent ensemble. Un connecteur peut rester en ligne alors "
            "même que plusieurs automobilistes ne parviennent pas à recharger. Le tableau "
            "de filtrage distingue ces interruptions des arrêts normaux. Un tiret signale "
            "l’absence de dénominateur, et non un fonctionnement irréprochable."
        ),
        "dispatch_intro": (
            "Traitez d’abord les interruptions toujours en cours, puis les stations où les "
            "recharges échouent malgré des bornes en ligne. Pour chaque visite, le tableau "
            "distingue le symptôme observé, le matériel à emporter et la première "
            "vérification à effectuer."
        ),
        "site_intro": (
            "Les stations sont classées selon les répercussions sur les automobilistes. "
            "Avant tout remplacement, repérez la borne concernée à l’aide de son "
            "identifiant et de l’heure du premier incident consigné ci-dessous."
        ),
        "lead0": "Rétablir le service en priorité.",
        "lead1": "Examiner les interruptions de recharge.",
        "lead2": ("Vérifier les défauts récurrents ou l’absence d’utilisation."),
        "lead_ok": "Poursuivre la surveillance habituelle.",
        "p2": (
            "Les alertes récurrentes justifient une visite programmée pour éviter qu’un "
            "dysfonctionnement intermittent ne se transforme en panne durable."
        ),
        "act0": (
            "Vérifiez sur place l’alimentation et la connexion, puis contrôlez le composant "
            "désigné dans le relevé de défaut."
        ),
        "act1": (
            "Comparez le journal de la borne avec le motif d’arrêt enregistré, puis "
            "contrôlez le connecteur lors d’une recharge d’essai supervisée."
        ),
        "act2": (
            "Examinez les alertes et les reconnexions répétées sur la même borne avant de "
            "prévoir un remplacement."
        ),
        "act_idle": (
            "Vérifiez l’accès, la signalétique et l’occupation des places avant d’attribuer "
            "la faible utilisation à une panne."
        ),
        "act_ok": (
            "Comparez les relevés de la prochaine période à ceux-ci et examinez toute nouvelle interruption."
        ),
        "cause_intro": (
            "Chaque incident n’est compté que dans une seule des six catégories ci-dessous. "
            "Le nombre de sessions touchées mesure séparément les effets sur les usagers ; "
            "il ne s’ajoute pas au total des incidents."
        ),
        "cause_comment": (
            "Le nombre total d’incidents s’élève à {events}. Faute d’éléments suffisants, "
            "le nombre de cas dont la cause reste à établir s’élève à {unknown}. Rapprochez "
            "les heures et les lieux des événements liés avant de décider s’il faut "
            "intervenir sur une borne ou sur l’alimentation commune de la station."
        ),
        "no_cause": ("Aucun incident n’a été attribué à cette cause sur la période."),
        "warning_comment": (
            "Une borne qui se reconnecte seule peut tout de même se dégrader. Comparez ses "
            "alertes récurrentes aux relevés des bornes voisines : une coupure simultanée "
            "sur plusieurs bornes n’appelle pas les mêmes vérifications qu’un défaut limité "
            "à un seul connecteur."
        ),
        "asset_intro": (
            "Comparez séparément les versions du micrologiciel, les protocoles, les modèles "
            "et les marques. Un groupe important peut enregistrer davantage d’incidents "
            "simplement parce qu’il compte plus de bornes ; examinez aussi la proportion de "
            "bornes touchées."
        ),
        "asset_health": (
            "Repérez les groupes où les défauts se répètent ou restent non résolus afin de "
            "cibler les inspections. Avant d’incriminer une marque ou une version, comparez "
            "des équipements semblables exploités dans des conditions comparables."
        ),
        "asset_ledger": (
            "L’absence de référence de modèle ou de version du micrologiciel limite la "
            "comparaison. Lors de la prochaine visite, rapprochez la plaque signalétique du "
            "registre des équipements et consignez la version installée ; les incidents "
            "ultérieurs pourront ainsi être rattachés au bon groupe."
        ),
        "hardware_fault": (
            "L’alerte désigne un composant de la borne ou du connecteur. Identifiez sur "
            "place la pièce en cause avant de commander son remplacement."
        ),
        "single_device_network": (
            "Les pertes de communication se concentrent sur une seule borne. Comparez son "
            "historique de connexion à celui des autres bornes du site."
        ),
        "site_common_cause": (
            "Les symptômes évoquent un problème commun au site. Vérifiez en premier "
            "l’alimentation partagée, la mise à la terre et le réseau."
        ),
        "rated_parameter_mismatch": (
            "Les conditions d’exploitation peuvent différer des caractéristiques nominales "
            "enregistrées. Avant tout réglage, comparez la plaque signalétique aux valeurs "
            "mesurées en sortie."
        ),
        "firmware_or_protocol_batch": (
            "Les incidents semblent associés à une version de micrologiciel ou à un "
            "protocole. Comparez les autres bornes du même groupe avant de programmer une "
            "mise à jour."
        ),
        "insufficient_evidence": (
            "Un incident a été enregistré, mais les éléments disponibles ne permettent pas "
            "encore de l’attribuer au véhicule, à la borne ou au site."
        ),
        "risk_both": ("Défauts répétés qui disparaissent d’eux-mêmes et reconnexions fréquentes"),
        "risk_fault": "Défauts répétés qui disparaissent d’eux-mêmes",
        "risk_offline": "Déconnexions et reconnexions fréquentes",
        "density": (
            "Le nombre de sessions initialement signalées comme anormales s’élevait à "
            "{raw}. Les arrêts courants ont été écartés du calcul ; leur nombre était de "
            "{stops}. Le bilan distingue les groupes de défauts ({clusters}) des pertes de "
            "connexion ({outages})."
        ),
        "status_edge": "Évaluation locale en lecture seule",
        "status_done": "Éléments de diagnostic recoupés",
        "status_clean": "Aucune anomalie nécessitant un examen approfondi",
        "status_model": "Investigation complémentaire indisponible",
        "status_budget": "Investigation complémentaire inachevée",
        "case_fault": (
            "À {time}, la borne {device} a signalé le défaut « {fault} ». À la clôture du "
            "relevé, ce défaut n’était toujours pas résolu."
        ),
        "case_p1": (
            "Dans cette station, le nombre de sessions qui se sont terminées de façon "
            "anormale s’élève à {abnormal} sur un total de {orders}, alors que les "
            "connecteurs étaient disponibles pendant {availability} de la période."
        ),
        "batch_finding": (
            "Le modèle le plus représenté est {model} : le nombre de bornes en service pour "
            "ce modèle s’élève à {devices}. Le nombre de bornes ayant signalé un défaut "
            "atteint {affected}, soit {share} de ce parc. Cette proportion concerne les "
            "bornes, et non les sessions de recharge."
        ),
        "ledger_clean": (
            "Les champs modèle, marque, protocole et micrologiciel sont renseignés, et "
            "aucun nom de protocole ne figure à la place d’une marque. Reportez dans le "
            "registre les modifications apportées à chaque intervention pour que les "
            "comparaisons futures restent pertinentes."
        ),
        "no_assets": (
            "Aucun connecteur en service n’a été recensé sur la période. Faute de durée de "
            "référence, la disponibilité ne peut pas être évaluée ; vérifiez d’abord que le "
            "registre couvre les stations demandées."
        ),
        "no_orders": (
            "Aucune session valide n’a été enregistrée sur la période. Sans session, la "
            "part des recharges sans défaut ne peut pas être calculée ; cela ne signifie "
            "pas que les usagers ont réussi à recharger."
        ),
        "dispatch_counts": (
            "Le plan d’intervention distingue les stations à réparer en urgence ({p0}), "
            "celles où il faut vérifier le déroulement des recharges ({p1}) et celles qui "
            "nécessitent un suivi ({p2}). Dans ce dernier groupe, le nombre de stations "
            "sans aucune session s’élève à {idle}."
        ),
        "warning_high": (
            "Au moins 50 incidents ont été enregistrés pour cet équipement. Examinez leur "
            "chronologie en priorité avant la prochaine visite."
        ),
        "site_id": "Identifiant du site",
        "device_id": "Identifiant de la borne",
        "gun_id": "Identifiant du connecteur",
        "period_start": "Début de la période",
        "period_end": "Fin de la période (exclue)",
        "as_of": "Données arrêtées au",
        "site_count": "Nombre de sites couverts",
        "ai_status": "État de l’investigation",
        "report_info": "Informations sur le rapport",
        "summary": "Synthèse pour la direction",
        "note": "Remarques",
        "open_items": "Pannes et pertes de connexion en cours",
        "elapsed": "Durée d’injoignabilité (secondes)",
        "spec": "Caractéristiques de l’équipement",
        "stop_code": "Motif d’arrêt normalisé",
        "indicators": "Lecture des indicateurs",
        "followup": "Priorités pour la prochaine période",
        "mode": "Méthode d’évaluation",
        "limitation": "Limites de l’investigation",
        "interpretation": "Interprétation",
        "card_impact": (
            "Le nombre de pannes matérielles non résolues s’élève à {faults} et celui des "
            "bornes toujours hors ligne à {offline}. Intervenez en priorité sur les "
            "stations touchées avant d’évaluer le bon déroulement des recharges."
        ),
        "budget": (
            "Le budget de vérification est épuisé. Appuyez-vous uniquement sur les éléments "
            "déjà recueillis et renvoyez un seul objet JSON valide, sans appel d’outil ni "
            "commentaire. Classez les cas non établis dans insufficient_evidence."
        ),
        "scope_empty": (
            "Aucun site autorisé ne figure dans le périmètre demandé. Ce rapport ne permet "
            "donc pas d’évaluer la disponibilité des bornes ni le déroulement des sessions."
        ),
        "file_prefix": "Rapport de disponibilité du réseau de recharge",
        "offline_fact": (
            "La borne {device} est hors ligne depuis {time}. La coupure dure depuis {duration}."
        ),
        "warning_fact": (
            "La borne {device} a signalé des anomalies à répétition : {faults} défauts et "
            "{resets} reconnexions."
        ),
        "idle_fact": (
            "Les connecteurs sont restés disponibles pendant toute la période, mais aucune "
            "session valide n’a été enregistrée."
        ),
        "tool_meter": "Multimètre et journal des alarmes du site",
        "tool_connector": ("Nécessaire de nettoyage des connecteurs, loquet et broches de rechange"),
        "tool_log": "Registre d’inspection et multimètre",
        "part_rectifier": "Module redresseur de même modèle",
        "part_meter": "Compteur d’énergie compatible",
        "part_contactor": "Contacteur de courant continu de même modèle",
        "part_cable": "Ensemble de câble de recharge compatible",
        "part_lock": "Verrou de rechange ou connecteur de recharge complet",
        "part_switch": ("Interrupteur de puissance ou contacteur de modèle adapté"),
        "check_rectifier": (
            "Faites vérifier l’arrivée de courant alternatif, le disjoncteur et la "
            "communication avec le module par un technicien qualifié avant de décider de "
            "remplacer le redresseur."
        ),
        "check_meter": (
            "Contrôlez les connexions du compteur et sa liaison de communication avant de le remplacer."
        ),
        "check_contactor": (
            "Maintenez la borne hors service tant qu’un technicien qualifié n’a pas contrôlé le contacteur."
        ),
        "check_cable": (
            "Avant la remise en service, recherchez des traces de surchauffe sur le "
            "connecteur et contrôlez le refroidissement du câble."
        ),
        "check_lock": (
            "Vérifiez que le moteur de verrouillage tourne librement et que le contact du loquet réagit."
        ),
        "check_switch": (
            "Faites isoler la borne en sécurité, puis faites contrôler l’appareil de "
            "coupure pour détecter un blocage ou une détérioration."
        ),
        "site_quiet": (
            "Sur le site {site}, le relevé compte {devices} bornes et {orders} sessions "
            "valides. À la clôture, il ne reste ni défaut non résolu ni borne durablement "
            "hors ligne. Poursuivez le suivi habituel : les relevés ne justifient pas de "
            "commande de pièces."
        ),
        "site_scope": (
            "Sur le site {site}, la disponibilité des connecteurs s’établit à "
            "{availability}, pour {orders} sessions valides enregistrées."
        ),
        "site_kit": ("Voici le matériel à prévoir pour l’intervention : {parts}."),
    },
    "es": {
        "other_healthy": "Otros cargadores en funcionamiento normal: {n}",
        "site_ops_owner": "Responsable sugerido: operaciones de la estación",
        "archive_desc": (
            "Guarde el informe completo con los datos de cada estación y los motivos de las intervenciones."
        ),
        "preview_cta": "Abrir la vista previa interactiva",
        "download_preview_file": "Descargar el informe en {fmt}",
        "repeated_open": " ({n:,} registros repetidos sin resolver)",
        "title": "Informe de disponibilidad de la red de recarga",
        "daily": "Informe diario",
        "weekly": "Informe semanal",
        "monthly": "Informe mensual",
        "all_sites": "Todos los emplazamientos autorizados",
        "selected": "Emplazamientos seleccionados: {n}",
        "selected_scope": "Emplazamientos seleccionados",
        "report_scope": "Ámbito del informe",
        "partial_window_note": (
            "El período sigue en curso. Los datos hasta {time} abarcan {duration}. Para un análisis "
            "completo, seleccione un período finalizado o los últimos 7 o 30 días."
        ),
        "cutoff": "Datos hasta {time}",
        "range": "Del {start} al {end}",
        "page": "Página {n}",
        "readonly": "Informe de solo lectura",
        "disclaimer": (
            "Este informe sirve únicamente para orientar el diagnóstico. No se ha "
            "modificado ningún pedido, ajuste de equipo ni registro de mantenimiento."
        ),
        "pending": "Preparando el informe de disponibilidad",
        "success": "Exportación completada",
        "failed": "Error al exportar",
        "ch1": ("1. Rendimiento de la red y prioridades de intervención"),
        "ch2": ("2. Operación de los emplazamientos e incidencias pendientes"),
        "ch3": ("3. Causas de las incidencias y señales de alerta temprana"),
        "ch4": ("4. Estado de los activos y fiabilidad del parque de cargadores"),
        "board": "Indicadores operativos",
        "funnel": ("De las alertas iniciales a las incidencias que requieren atención"),
        "dispatch": "Prioridad de las intervenciones en campo",
        "causes": ("Distribución de las incidencias entre seis grupos de causas"),
        "warnings": "Equipos que requieren seguimiento",
        "slices": "Fiabilidad por grupo de equipos",
        "samples": "Muestra de sesiones de recarga anómalas",
        "ledger": "Inventario de activos y prioridades de mantenimiento",
        "unrecovered": "Averías de hardware pendientes",
        "offline": "Cargadores que siguen sin conexión",
        "idle": "Emplazamientos sin sesiones de recarga",
        "none": "No hay registros en este periodo.",
        "site": "Emplazamiento",
        "device": "Cargador",
        "gun": "Conector",
        "priority": "Prioridad",
        "reason": "Problema observado",
        "parts": "Repuestos y herramientas",
        "action": "Primera actuación en campo",
        "metric": "Indicador",
        "value": "Resultado",
        "stage": "Etapa de filtrado",
        "count": "Cantidad",
        "category": "Causa",
        "orders": "Sesiones afectadas",
        "share": "Porcentaje de incidencias",
        "diagnosis": "Diagnóstico",
        "time": "Fecha y hora",
        "duration": "Duración",
        "code": "Fallo o motivo de parada",
        "dimension": "Criterio de agrupación",
        "attribute": "Grupo",
        "firmware": "Versión de firmware",
        "protocol": "Protocolo",
        "model": "Modelo",
        "brand": "Marca",
        "unknown": "Sin registrar",
        "faults": "Fallos registrados",
        "offline_events": "Pérdidas de conexión",
        "order_no": "Número de pedido",
        "status": "Estado del pedido",
        "status2": "Fallo no controlable",
        "status3": "Anomalía atendida manualmente",
        "status5": "Parada anómala controlable",
        "devices": "Cargadores en servicio",
        "guns": "Conectores en servicio",
        "valid": "Sesiones válidas",
        "availability": "Porcentaje de tiempo disponible de los conectores",
        "rate": "Porcentaje de sesiones sin fallos",
        "raw": "Sesiones inicialmente señaladas como anómalas",
        "stripped": "Paradas operativas descartadas",
        "abnormal": "Sesiones anómalas tras el filtrado",
        "clusters": "Fallos agrupados",
        "events": "Incidencias confirmadas tras el filtrado",
        "seconds": ("Segundos acumulados de indisponibilidad de los conectores"),
        "tabs": ("Panel de control~Causas y equipos~Operación por emplazamiento~Incidencias pendientes"),
        "raw_faults": "Registros de fallos sin filtrar",
        "raw_offline": "Registros de desconexión sin filtrar",
        "in_window": "Desconexiones en el periodo",
        "evidence": "Evidencia de respaldo",
        "model_version": "Versión de las reglas de cálculo",
        "report_id": "Número de informe",
        "generated": "Fecha de generación",
        "stop_raw": "Motivo de parada registrado",
        "affected_devices": "Cargadores con fallos",
        "offline_devices": "Cargadores con desconexiones",
        "fault_share": "Porcentaje de cargadores con fallos",
        "fault_count": "Número de fallos",
        "reconnect_count": "Reconexiones",
        "banner_edge": (
            "Este informe se basa en los registros locales de operación. Las descripciones "
            "de los códigos de avería orientan las comprobaciones en la estación, pero no "
            "bastan para establecer la causa de un incidente."
        ),
        "banner_clean": (
            "Ningún incidente del período requirió una investigación adicional. Las cifras "
            "que se presentan a continuación proceden directamente de los registros de "
            "operación."
        ),
        "banner_done": (
            "Los indicadores se han calculado a partir de los registros de las estaciones. "
            "Cuando había información adicional, se contrastó con esos registros para "
            "orientar la intervención en campo."
        ),
        "banner_other": (
            "No se pudo completar la investigación adicional. Siguen disponibles tanto los "
            "indicadores medidos como las pautas de comprobación de los códigos de avería "
            "conocidos."
        ),
        "overview1": (
            "En el período analizado, el número de sesiones de carga válidas ascendió a "
            "{orders} en el conjunto de la red (estaciones cubiertas: {sites}; conectores "
            "en servicio: {guns}). La disponibilidad de los conectores fue del "
            "{availability}. Este valor indica durante cuánto tiempo podían prestar "
            "servicio, no con qué frecuencia los utilizaron los conductores."
        ),
        "overview2": (
            "La proporción de sesiones sin fallos fue del {rate}. Tras excluir las paradas "
            "normales, el número de sesiones con anomalías se situó en {abnormal}. La lista "
            "de intervenciones distingue los cortes que exigen restablecer el servicio de "
            "inmediato de los problemas recurrentes que pueden atenderse en una visita "
            "programada."
        ),
        "interpret": (
            "Conviene leer ambos porcentajes en conjunto. Un conector puede seguir en línea "
            "aunque varios conductores no consigan cargar. La tabla de filtrado separa esas "
            "interrupciones de las paradas normales. Un guion indica que falta el "
            "denominador, no que el servicio haya sido perfecto."
        ),
        "dispatch_intro": (
            "Atienda primero los cortes que persisten y, después, las estaciones en las que "
            "falla la carga pese a que los equipos siguen en línea. Para cada visita se "
            "indican por separado el síntoma observado, el material necesario y la primera "
            "comprobación."
        ),
        "site_intro": (
            "Las estaciones se ordenan por el impacto sobre los conductores. Antes de "
            "sustituir una pieza, localice el equipo afectado mediante su identificador y "
            "la hora del primer incidente registrado."
        ),
        "lead0": "Restablecer primero el servicio.",
        "lead1": "Investigar las interrupciones de carga.",
        "lead2": ("Comprobar si se repiten las averías o hay equipos sin uso."),
        "lead_ok": "Mantener la supervisión habitual.",
        "p2": (
            "Las alertas recurrentes justifican una visita programada antes de que un fallo "
            "intermitente se convierta en un corte prolongado."
        ),
        "act0": (
            "Compruebe en la estación el suministro eléctrico y la conexión, y revise "
            "después el componente señalado en el registro de avería."
        ),
        "act1": (
            "Contraste el registro del cargador con el motivo de parada y compruebe el "
            "conector mediante una carga de prueba supervisada."
        ),
        "act2": (
            "Revise las alertas y reconexiones repetidas del mismo cargador antes de "
            "programar una sustitución."
        ),
        "act_idle": (
            "Compruebe el acceso, la señalización y la ocupación de las plazas antes de "
            "atribuir el bajo uso a una avería."
        ),
        "act_ok": (
            "Compare los registros del próximo período con los actuales e investigue las "
            "interrupciones nuevas."
        ),
        "cause_intro": (
            "Cada incidente se cuenta una sola vez en una de las seis categorías "
            "siguientes. La columna de sesiones afectadas mide por separado el impacto en "
            "los usuarios; no suma más incidentes."
        ),
        "cause_comment": (
            "El total de incidentes registrados asciende a {events}; el número de casos sin "
            "pruebas suficientes para determinar la causa es de {unknown}. Compare la hora "
            "y la ubicación de los sucesos relacionados antes de decidir si interviene en "
            "un cargador o en la alimentación común de la estación."
        ),
        "no_cause": ("Ningún incidente del período se atribuyó a esta causa."),
        "warning_comment": (
            "Que un equipo se reconecte por sí solo no descarta que se esté deteriorando. "
            "Contraste sus alertas repetidas con los registros de los cargadores vecinos: "
            "un corte simultáneo en varios equipos exige comprobaciones distintas de un "
            "fallo limitado a un conector."
        ),
        "asset_intro": (
            "Compare por separado la versión del firmware, el protocolo, el modelo y la "
            "marca. Un grupo numeroso puede acumular más incidentes simplemente porque "
            "incluye más cargadores; considere también qué proporción de sus equipos "
            "resultó afectada."
        ),
        "asset_health": (
            "Centre las inspecciones en los grupos con averías recurrentes o aún no "
            "resueltas. Antes de atribuir el problema a una versión o marca, compare "
            "equipos similares que trabajen en condiciones equivalentes."
        ),
        "asset_ledger": (
            "La falta de datos sobre el modelo o el firmware limita la comparación. En la "
            "próxima visita, coteje la placa de características con el inventario y anote "
            "la versión instalada para poder asociar los incidentes futuros al grupo "
            "correcto."
        ),
        "hardware_fault": (
            "La alerta apunta a un componente del cargador o del conector. Identifique en "
            "el emplazamiento la pieza afectada antes de pedir un repuesto."
        ),
        "single_device_network": (
            "Los fallos de comunicación se concentran en un solo cargador. Compare su "
            "historial de conexión con el de los demás equipos del mismo emplazamiento."
        ),
        "site_common_cause": (
            "Los síntomas apuntan a un problema común del emplazamiento. Revise primero la "
            "alimentación compartida, la puesta a tierra y la red."
        ),
        "rated_parameter_mismatch": (
            "Las condiciones de funcionamiento podrían diferir de las especificaciones "
            "nominales registradas. Antes de modificar ajustes, compare la placa de "
            "características con los valores medidos a la salida."
        ),
        "firmware_or_protocol_batch": (
            "Las incidencias parecen estar relacionadas con una versión de firmware o un "
            "protocolo. Examine otros cargadores del mismo grupo antes de programar una "
            "actualización."
        ),
        "insufficient_evidence": (
            "Se ha registrado una incidencia, pero los datos aún no permiten determinar si "
            "el origen está en el vehículo, el cargador o la instalación."
        ),
        "risk_both": ("Fallos recurrentes que desaparecen solos y reconexiones frecuentes"),
        "risk_fault": "Fallos recurrentes que desaparecen solos",
        "risk_offline": "Desconexiones y reconexiones frecuentes",
        "density": (
            "El número de sesiones señaladas inicialmente como anómalas ascendió a {raw}. "
            "Las paradas normales se excluyeron del cálculo; su número fue de {stops}. En "
            "el balance de incidentes figuran por separado los grupos de fallos "
            "({clusters}) y las pérdidas de conexión ({outages})."
        ),
        "status_edge": "Evaluación local de solo lectura",
        "status_done": "Evidencia contrastada",
        "status_clean": "No hay anomalías que requieran más investigación",
        "status_model": "Investigación adicional no disponible",
        "status_budget": "Investigación adicional incompleta",
        "case_fault": (
            "A las {time}, el cargador {device} notificó el fallo «{fault}». Al cierre del "
            "informe, el fallo seguía sin resolverse."
        ),
        "case_p1": (
            "En esta estación, el número de sesiones que terminaron de forma anómala fue de "
            "{abnormal} sobre un total de {orders}, a pesar de que los conectores "
            "estuvieron disponibles durante el {availability} del período."
        ),
        "batch_finding": (
            "El modelo más numeroso es {model}: el número de cargadores en servicio de este "
            "modelo asciende a {devices}. La cifra de equipos que notificaron un fallo fue "
            "de {affected}, equivalente al {share} del grupo. El porcentaje se refiere a "
            "cargadores, no a sesiones de carga."
        ),
        "ledger_clean": (
            "Los campos de modelo, marca, protocolo y firmware están completos y no hay "
            "nombres de protocolos registrados como marcas. Actualice el inventario con los "
            "cambios de cada visita de mantenimiento para que las comparaciones futuras "
            "sigan siendo útiles."
        ),
        "no_assets": (
            "No se registraron conectores en servicio durante el período. Sin un tiempo de "
            "referencia no se puede calcular la disponibilidad; compruebe primero que las "
            "estaciones solicitadas figuren en el inventario."
        ),
        "no_orders": (
            "No hubo sesiones válidas en el período. Sin sesiones no puede calcularse el "
            "porcentaje de recargas sin fallo; esto no significa que los usuarios pudieran "
            "cargar correctamente."
        ),
        "dispatch_counts": (
            "El plan distingue las estaciones que requieren una reparación urgente ({p0}), "
            "aquellas donde se debe revisar el proceso de carga ({p1}) y las previstas para "
            "seguimiento ({p2}). En este último grupo, el número de estaciones sin sesiones "
            "asciende a {idle}."
        ),
        "warning_high": (
            "Se registraron al menos 50 incidentes en este equipo. Antes de la próxima "
            "visita, dé prioridad al análisis de la secuencia de estos sucesos."
        ),
        "site_id": "Identificador del emplazamiento",
        "device_id": "Identificador del cargador",
        "gun_id": "Identificador del conector",
        "period_start": "Inicio del periodo",
        "period_end": "Fin del periodo (no incluido)",
        "as_of": "Datos hasta",
        "site_count": "Número de emplazamientos incluidos",
        "ai_status": "Estado de la investigación",
        "report_info": "Datos del informe",
        "summary": "Resumen ejecutivo",
        "note": "Notas",
        "open_items": "Averías y desconexiones pendientes",
        "elapsed": "Tiempo sin comunicación (segundos)",
        "spec": "Especificaciones del equipo",
        "stop_code": "Motivo de parada normalizado",
        "indicators": "Lectura de los indicadores",
        "followup": "Prioridades del próximo periodo",
        "mode": "Método de evaluación",
        "limitation": "Limitaciones de la investigación",
        "interpretation": "Interpretación",
        "card_impact": (
            "El número de averías de hardware pendientes asciende a {faults} y el de "
            "cargadores sin conexión, a {offline}. Atienda primero las estaciones afectadas "
            "antes de evaluar si las sesiones de recarga terminan correctamente."
        ),
        "budget": (
            "Se ha agotado el margen de investigación. Utilice solo las pruebas ya reunidas "
            "y devuelva un único objeto JSON válido, sin llamadas a herramientas ni "
            "comentarios. Clasifique los casos sin pruebas suficientes como "
            "insufficient_evidence."
        ),
        "scope_empty": (
            "El ámbito solicitado no contiene estaciones autorizadas. No se puede evaluar "
            "la disponibilidad de los cargadores ni el resultado de las sesiones."
        ),
        "file_prefix": "Informe de disponibilidad de la red de recarga",
        "offline_fact": (
            "El cargador {device} está sin conexión desde {time}; la interrupción dura ya {duration}."
        ),
        "warning_fact": (
            "El cargador {device} registró alertas repetidas: {faults} fallos y {resets} reconexiones."
        ),
        "idle_fact": (
            "Los conectores estuvieron disponibles durante todo el periodo, pero no se "
            "registraron sesiones válidas."
        ),
        "tool_meter": "Multímetro y registro de alarmas del emplazamiento",
        "tool_connector": ("Kit de limpieza del conector, pestillo y pines de repuesto"),
        "tool_log": "Registro de inspección y multímetro",
        "part_rectifier": "Módulo rectificador del mismo modelo",
        "part_meter": "Contador de energía compatible",
        "part_contactor": "Contactor de corriente continua del mismo modelo",
        "part_cable": "Conjunto de cable de recarga compatible",
        "part_lock": "Bloqueo de repuesto o conjunto del conector",
        "part_switch": ("Interruptor de potencia o contactor del modelo adecuado"),
        "check_rectifier": (
            "Antes de decidir si sustituir el módulo, solicite a personal cualificado que "
            "revise la entrada de corriente alterna, el interruptor automático y la "
            "comunicación con el módulo."
        ),
        "check_meter": ("Revise las conexiones y la comunicación del contador antes de sustituirlo."),
        "check_contactor": (
            "Mantenga el cargador fuera de servicio hasta que personal cualificado haya "
            "revisado el contactor."
        ),
        "check_cable": (
            "Antes de volver a poner el equipo en servicio, busque daños por calor en el "
            "conector y compruebe la refrigeración del cable."
        ),
        "check_lock": (
            "Compruebe que el motor de bloqueo se mueve libremente y que responde el "
            "interruptor del pestillo."
        ),
        "check_switch": (
            "Aísle el cargador de forma segura y solicite la revisión del dispositivo de "
            "maniobra para detectar atascos o daños."
        ),
        "site_quiet": (
            "En {site} se contabilizaron {devices} cargadores y {orders} sesiones válidas. "
            "Al cierre no constaban fallos pendientes ni desconexiones persistentes. "
            "Mantenga el seguimiento habitual; los registros no justifican pedir repuestos."
        ),
        "site_scope": (
            "En {site}, la disponibilidad de los conectores fue del {availability} y se "
            "registraron {orders} sesiones válidas."
        ),
        "site_kit": ("Para la visita, tenga en cuenta el siguiente material: {parts}."),
    },
    "pt": {
        "other_healthy": "Outros carregadores em operação normal: {n}",
        "site_ops_owner": "Responsável sugerido: operação da estação",
        "archive_desc": (
            "Guarde o relatório completo com os dados de cada estação e os motivos das intervenções."
        ),
        "preview_cta": "Abrir a prévia interativa do relatório",
        "download_preview_file": "Baixar relatório em {fmt}",
        "repeated_open": " ({n:,} registos repetidos por resolver)",
        "title": "Relatório de disponibilidade da rede de recarga",
        "daily": "Relatório diário",
        "weekly": "Relatório semanal",
        "monthly": "Relatório mensal",
        "all_sites": "Todos os locais autorizados",
        "selected": "Locais selecionados: {n}",
        "selected_scope": "Locais selecionados",
        "report_scope": "Âmbito do relatório",
        "partial_window_note": (
            "O período ainda não terminou. Os dados até {time} abrangem {duration}. Para uma análise "
            "completa, selecione um período encerrado ou os últimos 7 ou 30 dias."
        ),
        "cutoff": "Dados até {time}",
        "range": "De {start} a {end}",
        "page": "Página {n}",
        "readonly": "Relatório somente para leitura",
        "disclaimer": (
            "Este relatório serve apenas para orientar o diagnóstico. Nenhum pedido, ajuste "
            "de equipamento ou registro de manutenção foi alterado."
        ),
        "pending": "Preparando o relatório de disponibilidade",
        "success": "Exportação concluída",
        "failed": "Falha na exportação",
        "ch1": "1. Desempenho da rede e prioridades de campo",
        "ch2": "2. Operação por local e ocorrências em aberto",
        "ch3": "3. Causas das ocorrências e sinais de alerta",
        "ch4": ("4. Condição dos ativos e confiabilidade do parque de carregadores"),
        "board": "Indicadores operacionais",
        "funnel": ("Dos alertas iniciais às ocorrências que exigem atenção"),
        "dispatch": "Prioridade dos atendimentos em campo",
        "causes": ("Distribuição das ocorrências entre seis grupos de causas"),
        "warnings": "Equipamentos que exigem acompanhamento",
        "slices": "Confiabilidade por grupo de equipamentos",
        "samples": "Amostra de sessões de recarga com anomalias",
        "ledger": "Cadastro de ativos e prioridades de manutenção",
        "unrecovered": "Falhas de hardware em aberto",
        "offline": "Carregadores que continuam desconectados",
        "idle": "Locais sem sessões de recarga",
        "none": "Não há registros no período.",
        "site": "Local de recarga",
        "device": "Carregador",
        "gun": "Conector",
        "priority": "Prioridade",
        "reason": "Problema observado",
        "parts": "Peças e ferramentas",
        "action": "Primeira ação no local",
        "metric": "Indicador",
        "value": "Resultado",
        "stage": "Etapa de filtragem",
        "count": "Quantidade",
        "category": "Causa",
        "orders": "Sessões afetadas",
        "share": "Participação no total de ocorrências",
        "diagnosis": "Avaliação",
        "time": "Data e hora",
        "duration": "Duração",
        "code": "Falha ou motivo da interrupção",
        "dimension": "Critério de agrupamento",
        "attribute": "Grupo",
        "firmware": "Versão do firmware",
        "protocol": "Protocolo",
        "model": "Modelo",
        "brand": "Marca",
        "unknown": "Não informado",
        "faults": "Ocorrências de falha",
        "offline_events": "Perdas de conexão",
        "order_no": "Número do pedido",
        "status": "Situação do pedido",
        "status2": "Falha não controlável",
        "status3": "Anomalia tratada manualmente",
        "status5": "Parada anormal controlável",
        "devices": "Carregadores em operação",
        "guns": "Conectores em operação",
        "valid": "Sessões válidas",
        "availability": "Percentual de tempo disponível dos conectores",
        "rate": "Percentual de sessões sem falhas",
        "raw": "Sessões inicialmente sinalizadas como anormais",
        "stripped": "Paradas operacionais excluídas",
        "abnormal": "Sessões com anomalia após a filtragem",
        "clusters": "Grupos de falhas relacionadas",
        "events": "Ocorrências confirmadas após a filtragem",
        "seconds": ("Segundos acumulados de indisponibilidade dos conectores"),
        "tabs": ("Painel operacional~Causas e equipamentos~Operação por local~Ocorrências em aberto"),
        "raw_faults": "Registros brutos de falhas",
        "raw_offline": "Registros brutos de desconexão",
        "in_window": "Desconexões no período",
        "evidence": "Evidências de apoio",
        "model_version": "Versão das regras de cálculo",
        "report_id": "Número do relatório",
        "generated": "Data de geração",
        "stop_raw": "Motivo de parada registrado",
        "affected_devices": "Carregadores com falha",
        "offline_devices": "Carregadores com desconexões",
        "fault_share": "Percentual de carregadores com falha",
        "fault_count": "Número de falhas",
        "reconnect_count": "Reconexões",
        "banner_edge": (
            "Este relatório baseia-se nos registros locais de operação. As descrições dos "
            "códigos de falha orientam as verificações em campo, mas não bastam para "
            "determinar a causa de um incidente."
        ),
        "banner_clean": (
            "Nenhum incidente no período exigiu investigação adicional. Os indicadores a "
            "seguir foram calculados diretamente a partir dos registros de operação."
        ),
        "banner_done": (
            "Os indicadores foram calculados com base nos registros das estações. Quando "
            "havia evidências adicionais, elas foram confrontadas com esses registros para "
            "orientar a atuação da equipe em campo."
        ),
        "banner_other": (
            "Não foi possível concluir a investigação complementar. Os indicadores medidos "
            "e as orientações de inspeção para os códigos de falha conhecidos continuam "
            "disponíveis."
        ),
        "overview1": (
            "No período analisado, o total de sessões válidas de recarga chegou a {orders} "
            "na rede avaliada (estações cobertas: {sites}; conectores em operação: {guns}). "
            "A disponibilidade dos conectores foi de {availability}. Esse percentual "
            "representa o tempo em que podiam atender os motoristas, não a frequência com "
            "que foram utilizados."
        ),
        "overview2": (
            "A proporção de sessões sem falha foi de {rate}. Depois de excluídas as paradas "
            "normais, o número de sessões com anomalias ficou em {abnormal}. A lista de "
            "atendimento separa as interrupções que exigem resposta imediata dos problemas "
            "recorrentes que podem ser tratados em visita programada."
        ),
        "interpret": (
            "Os dois percentuais devem ser lidos em conjunto. Um conector pode permanecer "
            "conectado à rede mesmo quando vários motoristas não conseguem recarregar. A "
            "tabela de filtragem distingue essas interrupções das paradas normais. Um traço "
            "indica que não há denominador para o cálculo, não que a operação foi perfeita."
        ),
        "dispatch_intro": (
            "Atenda primeiro as interrupções em andamento e depois as estações onde as "
            "recargas falham apesar de os equipamentos continuarem conectados. Para cada "
            "visita, a lista discrimina o sintoma observado, o material a levar e a "
            "primeira verificação em campo."
        ),
        "site_intro": (
            "As estações estão ordenadas pelo impacto sobre os motoristas. Antes de "
            "substituir qualquer peça, identifique o equipamento afetado pelo código e pelo "
            "horário do primeiro incidente registrado."
        ),
        "lead0": "Restabelecer o serviço primeiro.",
        "lead1": "Investigar as interrupções de recarga.",
        "lead2": "Verificar falhas recorrentes ou equipamentos ociosos.",
        "lead_ok": "Manter o acompanhamento de rotina.",
        "p2": (
            "Os alertas recorrentes justificam uma visita programada antes que uma falha "
            "intermitente se transforme em uma interrupção prolongada."
        ),
        "act0": (
            "Verifique a alimentação elétrica e a conectividade no local. Em seguida, "
            "inspecione o componente indicado no registro da falha."
        ),
        "act1": (
            "Compare o registro do carregador com o motivo da parada e verifique o conector "
            "por meio de uma recarga de teste supervisionada."
        ),
        "act2": (
            "Revise os alertas e as reconexões que se repetem no mesmo carregador antes de "
            "programar a troca de peças."
        ),
        "act_idle": (
            "Confira o acesso, a sinalização e a ocupação das vagas antes de atribuir a "
            "baixa utilização a uma falha."
        ),
        "act_ok": (
            "Compare os registros do próximo período com os atuais e investigue as novas interrupções."
        ),
        "cause_intro": (
            "Cada incidente é contado uma única vez em uma das seis categorias abaixo. A "
            "coluna de sessões afetadas mede o impacto sobre os usuários separadamente; não "
            "é uma segunda contagem de incidentes."
        ),
        "cause_comment": (
            "O total de incidentes registrados chega a {events}. O número de casos em que "
            "ainda não há evidências suficientes para determinar a causa é de {unknown}. "
            "Compare o horário e o local dos eventos relacionados antes de definir se a "
            "intervenção deve se concentrar em um carregador ou na alimentação comum da "
            "estação."
        ),
        "no_cause": ("Nenhum incidente no período foi atribuído a esta causa."),
        "warning_comment": (
            "O fato de um equipamento se reconectar sozinho não descarta uma deterioração "
            "gradual. Compare seus alertas recorrentes com os registros dos carregadores "
            "vizinhos: uma interrupção simultânea em vários equipamentos exige verificações "
            "diferentes das de uma falha restrita a um único conector."
        ),
        "asset_intro": (
            "Compare separadamente as versões de firmware, os protocolos, os modelos e as "
            "marcas. Grupos maiores podem registrar mais incidentes apenas porque reúnem "
            "mais carregadores; considere também a proporção de equipamentos afetados."
        ),
        "asset_health": (
            "Priorize as inspeções nos grupos com falhas recorrentes ou incidentes ainda em "
            "aberto. Antes de associar o problema a uma versão ou marca, compare "
            "equipamentos semelhantes que operem em condições equivalentes."
        ),
        "asset_ledger": (
            "Lacunas no cadastro de modelos ou de versões de firmware limitam a comparação. "
            "Na próxima visita, confira a placa de identificação com o cadastro de ativos e "
            "registre a versão instalada para associar os próximos incidentes ao grupo "
            "correto."
        ),
        "hardware_fault": (
            "O alerta indica um problema em um componente do carregador ou do conector. "
            "Antes de pedir uma peça de reposição, identifique no local qual componente foi "
            "afetado."
        ),
        "single_device_network": (
            "As falhas de comunicação se concentram em um único carregador. Compare o "
            "histórico de conexão desse equipamento com o dos demais no mesmo local."
        ),
        "site_common_cause": (
            "Os sintomas apontam para uma condição comum ao local. Verifique primeiro a "
            "alimentação elétrica compartilhada, o aterramento e a rede."
        ),
        "rated_parameter_mismatch": (
            "As condições de operação podem não corresponder aos valores nominais "
            "cadastrados. Antes de alterar qualquer ajuste, compare os dados da placa de "
            "identificação com os valores medidos na saída."
        ),
        "firmware_or_protocol_batch": (
            "As ocorrências parecem estar associadas a uma versão de firmware ou a um "
            "protocolo. Compare o desempenho de outros carregadores do mesmo grupo antes de "
            "planejar uma atualização."
        ),
        "insufficient_evidence": (
            "Uma ocorrência foi registrada, mas os dados ainda não permitem determinar se o "
            "problema está no veículo, no carregador ou nas instalações do local."
        ),
        "risk_both": ("Falhas recorrentes que cessam sozinhas e reconexões frequentes"),
        "risk_fault": "Falhas recorrentes que cessam sozinhas",
        "risk_offline": "Desconexões e reconexões frequentes",
        "density": (
            "O número de sessões inicialmente sinalizadas como anormais foi de {raw}. As "
            "paradas de rotina foram excluídas da análise; o total excluído foi de {stops}. "
            "O balanço de incidentes distingue os grupos de falhas ({clusters}) das perdas "
            "de conexão ({outages})."
        ),
        "status_edge": "Avaliação local somente para leitura",
        "status_done": "Evidências confrontadas",
        "status_clean": "Nenhuma anomalia exige investigação adicional",
        "status_model": "Investigação complementar indisponível",
        "status_budget": "Investigação complementar incompleta",
        "case_fault": (
            "Às {time}, o carregador {device} registrou a falha “{fault}”. No encerramento "
            "do período, a falha ainda não tinha sido resolvida."
        ),
        "case_p1": (
            "Nesta estação, o número de sessões que terminaram de forma anormal foi de "
            "{abnormal} em um total de {orders}, embora os conectores tenham ficado "
            "disponíveis durante {availability} do período."
        ),
        "batch_finding": (
            "O modelo mais numeroso é {model}: o total de carregadores desse modelo em "
            "operação chega a {devices}. O número de equipamentos que registraram falha foi "
            "de {affected}, ou {share} desse grupo. O percentual se refere aos "
            "carregadores, não às sessões de recarga."
        ),
        "ledger_clean": (
            "Os campos de modelo, marca, protocolo e firmware estão preenchidos, sem nomes "
            "de protocolos no campo de marca. Atualize o cadastro com as alterações feitas "
            "em cada visita técnica para preservar a qualidade das próximas comparações."
        ),
        "no_assets": (
            "Não foram registrados conectores em operação neste período. Sem uma base de "
            "tempo, não é possível calcular a disponibilidade; verifique primeiro se o "
            "cadastro de ativos abrange as estações selecionadas."
        ),
        "no_orders": (
            "Não houve sessões válidas no período. Sem sessões, não é possível calcular a "
            "proporção de recargas sem falhas; isso não significa que os usuários tenham "
            "conseguido recarregar."
        ),
        "dispatch_counts": (
            "O plano distingue as estações que exigem reparo urgente ({p0}), as que "
            "precisam de uma avaliação da experiência de recarga ({p1}) e as previstas para "
            "acompanhamento ({p2}). Nesse último grupo, o número de estações sem sessões "
            "foi de {idle}."
        ),
        "warning_high": (
            "Foram registrados pelo menos 50 incidentes neste equipamento. Antes da próxima "
            "visita, priorize a análise da sequência desses eventos."
        ),
        "site_id": "Identificador do local",
        "device_id": "Identificador do carregador",
        "gun_id": "Identificador do conector",
        "period_start": "Início do período",
        "period_end": "Fim do período (não incluído)",
        "as_of": "Dados até",
        "site_count": "Número de locais abrangidos",
        "ai_status": "Situação da investigação",
        "report_info": "Dados do relatório",
        "summary": "Resumo executivo",
        "note": "Observações",
        "open_items": "Falhas e desconexões em aberto",
        "elapsed": "Tempo sem comunicação (segundos)",
        "spec": "Especificações do equipamento",
        "stop_code": "Motivo de parada padronizado",
        "indicators": "Leitura dos indicadores",
        "followup": "Prioridades para o próximo período",
        "mode": "Método de avaliação",
        "limitation": "Limitações da investigação",
        "interpretation": "Interpretação",
        "card_impact": (
            "O número de falhas de hardware em aberto é de {faults} e o de carregadores que "
            "continuam sem conexão é de {offline}. Priorize as estações afetadas antes de "
            "avaliar se as sessões de recarga terminam sem falhas."
        ),
        "budget": (
            "O limite da investigação foi atingido. Use apenas as evidências já recolhidas "
            "e devolva um único objeto JSON válido, sem recorrer a ferramentas nem "
            "acrescentar comentários. Classifique os casos inconclusivos como "
            "insufficient_evidence."
        ),
        "scope_empty": (
            "Não há estações autorizadas no âmbito solicitado. Este relatório não permite "
            "avaliar a disponibilidade dos carregadores nem o resultado das sessões."
        ),
        "file_prefix": "Relatório de disponibilidade da rede de recarga",
        "offline_fact": (
            "O carregador {device} está desconectado desde {time}; a interrupção já dura {duration}."
        ),
        "warning_fact": (
            "O carregador {device} registrou alertas repetidos: {faults} falhas e {resets} reconexões."
        ),
        "idle_fact": (
            "Os conectores ficaram disponíveis durante todo o período, mas nenhuma sessão "
            "válida foi registrada."
        ),
        "tool_meter": "Multímetro e registro de alarmes do local",
        "tool_connector": ("Kit de limpeza do conector, trava e pinos de reposição"),
        "tool_log": "Registro de inspeção e multímetro",
        "part_rectifier": "Módulo retificador do mesmo modelo",
        "part_meter": "Medidor de energia compatível",
        "part_contactor": "Contator de corrente contínua do mesmo modelo",
        "part_cable": "Conjunto de cabo de recarga compatível",
        "part_lock": "Trava de reposição ou conjunto do conector",
        "part_switch": "Chave de potência ou contator do modelo adequado",
        "check_rectifier": (
            "Antes de decidir pela troca do módulo, peça a um técnico qualificado que "
            "verifique a entrada de corrente alternada, o disjuntor e a comunicação com o "
            "módulo."
        ),
        "check_meter": ("Confira as conexões e a comunicação do medidor antes de substituí-lo."),
        "check_contactor": (
            "Mantenha o carregador fora de serviço até que um técnico qualificado verifique o contator."
        ),
        "check_cable": (
            "Antes de recolocar o equipamento em serviço, procure sinais de dano térmico no "
            "conector e verifique a refrigeração do cabo."
        ),
        "check_lock": (
            "Verifique se o motor de travamento se move livremente e se o interruptor da trava responde."
        ),
        "check_switch": (
            "Isole o carregador com segurança e solicite a inspeção do dispositivo de "
            "manobra para identificar travamentos ou danos."
        ),
        "site_quiet": (
            "Em {site}, foram contabilizados {devices} carregadores e {orders} sessões "
            "válidas. No fechamento, não havia falhas pendentes nem desconexões "
            "persistentes. Mantenha o acompanhamento de rotina; os registros não justificam "
            "a compra de peças."
        ),
        "site_scope": (
            "Em {site}, a disponibilidade dos conectores foi de {availability}, com "
            "{orders} sessões válidas registradas."
        ),
        "site_kit": ("Para a visita ao local, leve em conta o seguinte material: {parts}."),
    },
    "vi": {
        "other_healthy": "Số trụ sạc còn lại hoạt động bình thường: {n}",
        "site_ops_owner": "Đề xuất phụ trách: đội vận hành trạm",
        "archive_desc": (
            "Lưu báo cáo đầy đủ, gồm dữ liệu từng trạm và căn cứ xác định thứ tự ưu tiên xử lý."
        ),
        "preview_cta": "Xem trước báo cáo tương tác",
        "download_preview_file": "Tải báo cáo {fmt}",
        "repeated_open": " ({n:,} bản ghi lặp lại chưa được xử lý)",
        "title": "Báo cáo mức độ sẵn sàng của mạng lưới trạm sạc",
        "daily": "Báo cáo ngày",
        "weekly": "Báo cáo tuần",
        "monthly": "Báo cáo tháng",
        "all_sites": "Tất cả trạm được phép truy cập",
        "selected": "Số trạm đã chọn: {n}",
        "selected_scope": "Trạm đã chọn",
        "report_scope": "Phạm vi báo cáo",
        "partial_window_note": (
            "Kỳ này chưa kết thúc. Tính đến {time}, thời gian quan sát là {duration}. Để xem trọn kỳ, "
            "hãy chọn một kỳ đã kết thúc hoặc 7 hay 30 ngày gần nhất."
        ),
        "cutoff": "Dữ liệu tính đến {time}",
        "range": "Từ {start} đến {end}",
        "page": "Trang {n}",
        "readonly": "Báo cáo chỉ đọc",
        "disclaimer": (
            "Báo cáo này chỉ phục vụ chẩn đoán. Không có đơn sạc, cấu hình thiết bị hay hồ "
            "sơ bảo trì nào bị thay đổi."
        ),
        "pending": "Đang lập báo cáo mức độ sẵn sàng",
        "success": "Đã xuất báo cáo",
        "failed": "Xuất báo cáo không thành công",
        "ch1": ("1. Tình hình vận hành mạng lưới và thứ tự ưu tiên xử lý"),
        "ch2": "2. Hoạt động tại từng trạm và sự cố chưa xử lý xong",
        "ch3": "3. Nguyên nhân sự cố và dấu hiệu cảnh báo sớm",
        "ch4": ("4. Tình trạng tài sản và độ tin cậy của các nhóm thiết bị"),
        "board": "Chỉ số vận hành",
        "funnel": "Từ cảnh báo ban đầu đến sự cố cần xử lý",
        "dispatch": "Thứ tự ưu tiên điều phối kỹ thuật viên",
        "causes": "Phân bố sự cố theo sáu nhóm nguyên nhân",
        "warnings": "Thiết bị cần theo dõi",
        "slices": "Độ tin cậy theo nhóm thiết bị",
        "samples": "Mẫu đơn sạc có bất thường",
        "ledger": "Sổ theo dõi tài sản và ưu tiên bảo trì",
        "unrecovered": "Lỗi phần cứng chưa khắc phục",
        "offline": "Trụ sạc vẫn mất kết nối",
        "idle": "Trạm không phát sinh đơn sạc",
        "none": "Không có bản ghi trong kỳ.",
        "site": "Trạm sạc",
        "device": "Trụ sạc",
        "gun": "Đầu sạc",
        "priority": "Mức ưu tiên",
        "reason": "Hiện tượng ghi nhận",
        "parts": "Phụ tùng và dụng cụ",
        "action": "Việc đầu tiên tại trạm",
        "metric": "Chỉ số",
        "value": "Kết quả",
        "stage": "Bước sàng lọc",
        "count": "Số lượng",
        "category": "Nguyên nhân",
        "orders": "Đơn sạc bị ảnh hưởng",
        "share": "Tỷ trọng sự cố",
        "diagnosis": "Nhận định",
        "time": "Thời điểm",
        "duration": "Thời lượng",
        "code": "Lỗi hoặc lý do dừng sạc",
        "dimension": "Tiêu chí phân nhóm",
        "attribute": "Nhóm",
        "firmware": "Phiên bản phần sụn",
        "protocol": "Giao thức",
        "model": "Mẫu thiết bị",
        "brand": "Thương hiệu",
        "unknown": "Chưa ghi nhận",
        "faults": "Số lần phát sinh lỗi",
        "offline_events": "Số lần mất kết nối",
        "order_no": "Mã đơn sạc",
        "status": "Trạng thái đơn sạc",
        "status2": "Sự cố ngoài khả năng kiểm soát",
        "status3": "Bất thường đã được xử lý thủ công",
        "status5": "Dừng bất thường trong khả năng kiểm soát",
        "devices": "Trụ sạc đang khai thác",
        "guns": "Đầu sạc đang khai thác",
        "valid": "Đơn sạc hợp lệ",
        "availability": "Tỷ lệ thời gian đầu sạc sẵn sàng",
        "rate": "Tỷ lệ đơn sạc không gặp lỗi",
        "raw": "Đơn sạc ban đầu được ghi nhận là bất thường",
        "stripped": "Đơn bị loại do dừng vì lý do nghiệp vụ",
        "abnormal": "Đơn sạc bất thường sau sàng lọc",
        "clusters": "Nhóm lỗi sau khi gộp",
        "events": "Sự cố còn lại sau sàng lọc",
        "seconds": "Tổng số giây các đầu sạc không sẵn sàng",
        "tabs": ("Tổng quan~Nguyên nhân và lô thiết bị~Vận hành theo trạm~Sự cố chưa khắc phục"),
        "raw_faults": "Bản ghi lỗi ban đầu",
        "raw_offline": "Bản ghi mất kết nối ban đầu",
        "in_window": "Sự cố mất kết nối trong kỳ",
        "evidence": "Dữ liệu đối chứng",
        "model_version": "Phiên bản quy tắc tính",
        "report_id": "Mã báo cáo",
        "generated": "Thời điểm lập báo cáo",
        "stop_raw": "Lý do dừng sạc theo bản ghi gốc",
        "affected_devices": "Trụ sạc phát sinh lỗi",
        "offline_devices": "Trụ sạc từng mất kết nối",
        "fault_share": "Tỷ lệ trụ sạc phát sinh lỗi",
        "fault_count": "Số lần phát sinh lỗi",
        "reconnect_count": "Số lần kết nối lại",
        "banner_edge": (
            "Báo cáo sử dụng nhật ký vận hành tại trạm. Phần diễn giải mã lỗi giúp kỹ thuật "
            "viên biết cần kiểm tra gì tại hiện trường; riêng mã lỗi chưa đủ để kết luận "
            "nguyên nhân sự cố."
        ),
        "banner_clean": (
            "Trong kỳ không ghi nhận sự cố nào cần điều tra chuyên sâu. Các số liệu dưới "
            "đây được tính trực tiếp từ nhật ký vận hành."
        ),
        "banner_done": (
            "Các chỉ số được tính từ nhật ký vận hành của từng trạm. Với những sự cố có "
            "thêm bằng chứng, các nguồn đã được đối chiếu để xác định bước kiểm tra tại "
            "hiện trường."
        ),
        "banner_other": (
            "Việc xác minh bổ sung chưa hoàn tất. Các chỉ số đo được vẫn có giá trị; những "
            "mã lỗi đã biết vẫn có hướng dẫn kiểm tra đi kèm."
        ),
        "overview1": (
            "Trong kỳ, {guns} đầu sạc tại {sites} trạm ghi nhận {orders} phiên sạc hợp lệ. "
            "Tỷ lệ thời gian đầu sạc sẵn sàng phục vụ là {availability}. Chỉ số này cho "
            "biết đầu sạc có thể sử dụng trong bao lâu, chứ không cho biết tài xế sử dụng "
            "thường xuyên đến mức nào."
        ),
        "overview2": (
            "Tỷ lệ phiên sạc không gặp lỗi đạt {rate}. Sau khi loại các trường hợp dừng "
            "bình thường, còn {abnormal} phiên bất thường. Danh sách điều phối tách riêng "
            "sự cố đang làm gián đoạn dịch vụ với những lỗi tái diễn có thể đưa vào lịch "
            "kiểm tra."
        ),
        "interpret": (
            "Cần đọc hai tỷ lệ này cùng nhau. Đầu sạc có thể vẫn kết nối mạng nhưng nhiều "
            "tài xế lại không sạc được. Bảng sàng lọc phân biệt các gián đoạn đó với những "
            "lần dừng bình thường. Dấu gạch ngang nghĩa là không có mẫu số để tính, không "
            "có nghĩa là hệ thống vận hành hoàn hảo."
        ),
        "dispatch_intro": (
            "Ưu tiên khôi phục các điểm đang gián đoạn dịch vụ, sau đó kiểm tra những trạm "
            "mà thiết bị vẫn trực tuyến nhưng phiên sạc không thành công. Với mỗi chuyến "
            "đi, bảng nêu riêng hiện tượng đã ghi nhận, vật tư cần mang và bước kiểm tra "
            "đầu tiên."
        ),
        "site_intro": (
            "Các trạm được xếp theo mức ảnh hưởng đến tài xế. Trước khi thay linh kiện, hãy "
            "đối chiếu mã thiết bị và thời điểm ghi nhận sự cố đầu tiên để xác định đúng "
            "trụ cần kiểm tra."
        ),
        "lead0": "Ưu tiên khôi phục dịch vụ.",
        "lead1": "Kiểm tra nguyên nhân gián đoạn sạc.",
        "lead2": "Rà soát lỗi lặp lại hoặc thiết bị không được sử dụng.",
        "lead_ok": "Tiếp tục theo dõi định kỳ.",
        "p2": (
            "Cảnh báo xuất hiện nhiều lần; nên bố trí kiểm tra trước khi lỗi chập chờn "
            "chuyển thành gián đoạn kéo dài."
        ),
        "act0": (
            "Kiểm tra nguồn điện và kết nối mạng tại trạm, sau đó kiểm tra linh kiện được "
            "nêu trong bản ghi lỗi."
        ),
        "act1": (
            "Đối chiếu nhật ký trụ sạc với bản ghi dừng sạc, sau đó thực hiện một phiên sạc "
            "thử có người giám sát để kiểm tra đầu sạc."
        ),
        "act2": (
            "Rà soát các cảnh báo và lần kết nối lại trên cùng một trụ trước khi lên lịch thay linh kiện."
        ),
        "act_idle": (
            "Kiểm tra lối vào, biển chỉ dẫn và tình trạng chiếm dụng chỗ đỗ trước khi quy "
            "mức sử dụng thấp cho lỗi thiết bị."
        ),
        "act_ok": ("So sánh số liệu kỳ tới với kỳ này và kiểm tra những gián đoạn mới xuất hiện."),
        "cause_intro": (
            "Mỗi sự cố chỉ được tính một lần trong một trong sáu nhóm nguyên nhân dưới đây. "
            "Cột phiên sạc bị ảnh hưởng phản ánh tác động đến người dùng, không phải số sự "
            "cố bổ sung."
        ),
        "cause_comment": (
            "Trong {events} sự cố đã ghi nhận, có {unknown} sự cố chưa đủ bằng chứng để xác "
            "định nguyên nhân cụ thể. Hãy đối chiếu thời điểm và vị trí của các sự kiện "
            "liên quan trước khi quyết định kiểm tra riêng một trụ hay kiểm tra nguồn điện "
            "dùng chung của trạm."
        ),
        "no_cause": ("Không có sự cố nào trong kỳ được xếp vào nhóm nguyên nhân này."),
        "warning_comment": (
            "Thiết bị tự kết nối lại không có nghĩa là tình trạng thiết bị đã ổn định. Hãy "
            "đối chiếu cảnh báo lặp lại trên một trụ với nhật ký của các trụ lân cận: nhiều "
            "trụ gián đoạn đồng thời đòi hỏi cách kiểm tra khác với lỗi chỉ xảy ra ở một "
            "đầu sạc."
        ),
        "asset_intro": (
            "Hãy so sánh riêng theo phiên bản phần sụn, giao thức, mẫu thiết bị và thương "
            "hiệu. Nhóm lớn có thể ghi nhận nhiều sự cố chỉ vì có nhiều trụ hơn; cần xem cả "
            "tỷ lệ thiết bị bị ảnh hưởng thay vì chỉ nhìn vào tổng số sự cố."
        ),
        "asset_health": (
            "Ưu tiên kiểm tra những nhóm có lỗi tái diễn hoặc sự cố còn tồn đọng. Trước khi "
            "quy nguyên nhân cho một phiên bản hay thương hiệu, hãy đối chiếu các thiết bị "
            "tương đương hoạt động trong điều kiện tương tự."
        ),
        "asset_ledger": (
            "Thiếu thông tin về mẫu thiết bị hoặc phiên bản phần sụn sẽ hạn chế việc so "
            "sánh. Trong lần đến trạm tiếp theo, hãy đối chiếu nhãn thiết bị với sổ tài sản "
            "và ghi lại phiên bản đang cài để những sự cố về sau được gắn đúng nhóm thiết "
            "bị."
        ),
        "hardware_fault": (
            "Cảnh báo chỉ đến một bộ phận của trụ sạc hoặc đầu sạc. Hãy xác định đúng bộ "
            "phận bị lỗi tại trạm trước khi đặt phụ tùng thay thế."
        ),
        "single_device_network": (
            "Lỗi liên lạc tập trung ở một trụ sạc. Hãy đối chiếu lịch sử kết nối của trụ đó "
            "với các trụ khác trong cùng trạm."
        ),
        "site_common_cause": (
            "Các dấu hiệu cho thấy sự cố có thể liên quan đến hạ tầng dùng chung của trạm. "
            "Ưu tiên kiểm tra nguồn điện chung, hệ thống tiếp địa và đường truyền mạng."
        ),
        "rated_parameter_mismatch": (
            "Điều kiện vận hành thực tế có thể khác thông số định mức trong hồ sơ. Trước "
            "khi chỉnh cấu hình, hãy đối chiếu thông số trên nhãn máy với giá trị đầu ra đo "
            "được."
        ),
        "firmware_or_protocol_batch": (
            "Các sự cố có vẻ tập trung ở một nhóm trụ dùng cùng phiên bản phần sụn hoặc "
            "giao thức. Hãy so sánh với các trụ khác trong nhóm trước khi lên kế hoạch cập "
            "nhật."
        ),
        "insufficient_evidence": (
            "Đã ghi nhận sự cố, nhưng chứng cứ hiện có chưa đủ để xác định nguyên nhân nằm "
            "ở xe, trụ sạc hay hạ tầng của trạm."
        ),
        "risk_both": ("Lỗi lặp lại rồi tự hết, kèm theo nhiều lần kết nối lại"),
        "risk_fault": "Lỗi lặp lại rồi tự hết",
        "risk_offline": "Thường xuyên mất kết nối rồi kết nối lại",
        "density": (
            "Trong {raw} đơn sạc ban đầu được đánh dấu bất thường, có {stops} trường hợp "
            "dừng theo quy trình thông thường đã được loại ra. Thống kê sự cố ghi nhận "
            "{clusters} nhóm lỗi và {outages} lần mất kết nối."
        ),
        "status_edge": "Đánh giá tại chỗ ở chế độ chỉ đọc",
        "status_done": "Đã đối chiếu các nguồn chứng cứ",
        "status_clean": "Không có bất thường cần điều tra thêm",
        "status_model": "Chưa thể điều tra bổ sung",
        "status_budget": "Chưa hoàn tất điều tra bổ sung",
        "case_fault": (
            "Lúc {time}, trụ sạc {device} báo lỗi “{fault}”. Đến thời điểm chốt số liệu, "
            "lỗi này vẫn chưa được khắc phục."
        ),
        "case_p1": (
            "Trong {orders} phiên sạc của trạm, có {abnormal} phiên kết thúc bất thường dù "
            "đầu sạc sẵn sàng phục vụ trong {availability} thời gian của kỳ báo cáo."
        ),
        "batch_finding": (
            "Mẫu có nhiều trụ nhất là {model}, với {devices} trụ đang hoạt động. Trong đó, "
            "{affected} trụ đã báo lỗi, chiếm {share}; đây là tỷ lệ trên số trụ chứ không "
            "phải trên số phiên sạc."
        ),
        "ledger_clean": (
            "Thông tin về mẫu thiết bị, thương hiệu, giao thức và phần sụn đều đầy đủ; "
            "không có tên giao thức nào bị ghi nhầm vào trường thương hiệu. Sau mỗi lần bảo "
            "dưỡng, cập nhật các thay đổi vào sổ tài sản để những lần so sánh sau vẫn có ý "
            "nghĩa."
        ),
        "no_assets": (
            "Trong kỳ không ghi nhận đầu sạc nào đang vận hành. Do không có thời gian làm "
            "mẫu số nên không thể đánh giá mức độ sẵn sàng; trước tiên hãy kiểm tra xem sổ "
            "tài sản đã bao gồm các trạm được yêu cầu hay chưa."
        ),
        "no_orders": (
            "Trong kỳ không có phiên sạc hợp lệ. Không có phiên sạc thì không thể tính tỷ "
            "lệ phiên không gặp lỗi; điều này không có nghĩa là người dùng đã sạc thành "
            "công."
        ),
        "dispatch_counts": (
            "Có {p0} trạm cần sửa chữa khẩn cấp và {p1} trạm cần kiểm tra trải nghiệm sạc. "
            "Ngoài ra, {p2} trạm được đưa vào diện theo dõi, trong đó {idle} trạm không có "
            "phiên sạc."
        ),
        "warning_high": (
            "Đã ghi nhận ít nhất 50 sự cố ở thiết bị này. Trước chuyến kiểm tra tiếp theo, "
            "hãy ưu tiên rà soát trình tự các sự cố theo thời gian."
        ),
        "site_id": "Mã trạm",
        "device_id": "Mã định danh trụ sạc",
        "gun_id": "Mã định danh đầu sạc",
        "period_start": "Bắt đầu kỳ báo cáo",
        "period_end": "Kết thúc kỳ báo cáo (không tính thời điểm này)",
        "as_of": "Dữ liệu tính đến",
        "site_count": "Số trạm trong phạm vi báo cáo",
        "ai_status": "Trạng thái điều tra",
        "report_info": "Thông tin báo cáo",
        "summary": "Tóm tắt điều hành",
        "note": "Ghi chú",
        "open_items": "Lỗi và sự cố mất kết nối chưa khắc phục",
        "elapsed": "Thời gian mất liên lạc (giây)",
        "spec": "Thông số thiết bị",
        "stop_code": "Lý do dừng sạc theo danh mục chuẩn",
        "indicators": "Cách đọc các chỉ số",
        "followup": "Ưu tiên trong kỳ tới",
        "mode": "Phương pháp đánh giá",
        "limitation": "Giới hạn điều tra",
        "interpretation": "Diễn giải",
        "card_impact": (
            "Còn {faults} lỗi phần cứng chưa khắc phục và {offline} trụ sạc vẫn mất kết "
            "nối. Cần ưu tiên xử lý các trạm này trước khi đánh giá mức độ thành công của "
            "các phiên sạc."
        ),
        "budget": (
            "Đã hết lượt xác minh. Chỉ dùng bằng chứng đã thu thập và trả về một đối tượng "
            "JSON hợp lệ, không gọi công cụ hoặc thêm lời dẫn. Xếp trường hợp chưa đủ căn "
            "cứ vào insufficient_evidence."
        ),
        "scope_empty": (
            "Không có trạm nào thuộc phạm vi được phép xem trong yêu cầu này. Vì vậy, báo "
            "cáo chưa thể đánh giá tình trạng thiết bị hoặc kết quả các lượt sạc."
        ),
        "file_prefix": "Báo cáo mức độ sẵn sàng của mạng lưới trạm sạc",
        "offline_fact": (
            "Trụ sạc {device} mất kết nối từ {time}; đến thời điểm chốt số liệu đã mất liên lạc {duration}."
        ),
        "warning_fact": (
            "Trụ sạc {device} ghi nhận cảnh báo lặp lại: {faults} lần báo lỗi và {resets} lần kết nối lại."
        ),
        "idle_fact": ("Các đầu sạc sẵn sàng phục vụ suốt kỳ nhưng không ghi nhận đơn sạc hợp lệ."),
        "tool_meter": "Đồng hồ vạn năng và nhật ký cảnh báo của trạm",
        "tool_connector": ("Bộ vệ sinh đầu sạc, lẫy khóa và chân tiếp xúc dự phòng"),
        "tool_log": "Nhật ký kiểm tra và đồng hồ vạn năng",
        "part_rectifier": "Mô-đun chỉnh lưu cùng loại",
        "part_meter": "Công tơ điện tương thích",
        "part_contactor": "Công tắc tơ một chiều cùng loại",
        "part_cable": "Bộ cáp sạc tương thích",
        "part_lock": "Khóa đầu sạc thay thế hoặc cụm đầu sạc",
        "part_switch": ("Thiết bị đóng cắt công suất hoặc công tắc tơ cùng loại"),
        "check_rectifier": (
            "Đề nghị kỹ thuật viên có chuyên môn kiểm tra nguồn xoay chiều đầu vào, aptomat "
            "và đường truyền của mô-đun trước khi quyết định thay mô-đun chỉnh lưu."
        ),
        "check_meter": ("Kiểm tra các đầu nối và đường truyền của công tơ trước khi thay."),
        "check_contactor": (
            "Tạm ngừng sử dụng trụ sạc cho đến khi kỹ thuật viên có chuyên môn kiểm tra xong công tắc tơ."
        ),
        "check_cable": (
            "Trước khi đưa thiết bị trở lại hoạt động, kiểm tra dấu vết hư hại do nhiệt ở "
            "đầu sạc và tình trạng làm mát cáp."
        ),
        "check_lock": ("Kiểm tra xem động cơ khóa có bị kẹt không và công tắc lẫy khóa có phản hồi không."),
        "check_switch": (
            "Cách ly trụ sạc khỏi nguồn điện một cách an toàn và nhờ kỹ thuật viên kiểm tra "
            "xem thiết bị đóng cắt có bị kẹt hoặc hư hỏng không."
        ),
        "site_quiet": (
            "Tại {site}, số trụ sạc là {devices} và số đơn sạc hợp lệ là {orders}. Đến thời "
            "điểm chốt số liệu, không ghi nhận lỗi chưa khắc phục hoặc mất kết nối kéo dài. "
            "Tiếp tục theo dõi định kỳ; chưa có căn cứ để đặt phụ tùng."
        ),
        "site_scope": (
            "Tại {site}, tỷ lệ thời gian đầu sạc sẵn sàng là {availability}, với {orders} đơn sạc hợp lệ."
        ),
        "site_kit": ("Để chuẩn bị cho chuyến kiểm tra tại trạm, cần lưu ý danh mục sau: {parts}."),
    },
    "mn": {
        "other_healthy": "Бусад хэвийн ажиллаж буй цэнэглэгч: {n}",
        "site_ops_owner": "Хариуцах баг: станцын ашиглалтын баг",
        "archive_desc": (
            "Станц бүрийн мэдээлэл, засварын ажлыг эрэмбэлсэн үндэслэл "
            "бүхий тайланг бүрэн эхээр нь хадгална уу."
        ),
        "preview_cta": "Тайланг интерактив хэлбэрээр харах",
        "download_preview_file": "Тайланг {fmt} хэлбэрээр татах",
        "repeated_open": " (шийдэгдээгүй давтан бүртгэл: {n:,})",
        "title": "Цэнэглэх сүлжээний бэлэн байдлын тайлан",
        "daily": "Өдрийн тайлан",
        "weekly": "Долоо хоногийн тайлан",
        "monthly": "Сарын тайлан",
        "all_sites": "Үзэх эрхтэй бүх станц",
        "selected": "Сонгосон станцын тоо: {n}",
        "selected_scope": "Сонгосон станцууд",
        "report_scope": "Тайлангийн хамрах хүрээ",
        "partial_window_note": (
            "Энэ тайлант үе дуусаагүй байна. {time} хүртэлх ажиглалтын хугацаа: {duration}. Бүрэн "
            "дүнг харахын тулд дууссан үе эсвэл сүүлийн 7 эсвэл 30 хоногийг сонгоно уу."
        ),
        "cutoff": "Мэдээллийн огноо: {time}",
        "range": "{start} – {end}",
        "page": "{n}-р хуудас",
        "readonly": "Зөвхөн унших тайлан",
        "disclaimer": (
            "Энэ тайланг зөвхөн оношилгоонд ашиглана. Захиалга, төхөөрөмжийн тохиргоо болон "
            "засвар үйлчилгээний бүртгэлд өөрчлөлт оруулаагүй."
        ),
        "pending": "Бэлэн байдлын тайлан бэлтгэж байна",
        "success": "Тайланг амжилттай гаргалаа",
        "failed": "Тайланг гаргаж чадсангүй",
        "ch1": ("1. Сүлжээний ажиллагаа ба газар дээр нь хийх ажлын дараалал"),
        "ch2": "2. Станцын ажиллагаа ба шийдэгдээгүй доголдол",
        "ch3": ("3. Доголдлын шалтгаан ба урьдчилан анхааруулах шинж тэмдэг"),
        "ch4": ("4. Хөрөнгийн төлөв ба цэнэглэгч төхөөрөмжийн найдвартай байдал"),
        "board": "Ашиглалтын үзүүлэлтүүд",
        "funnel": ("Анхны дохионоос арга хэмжээ авах шаардлагатай доголдлыг ялгах нь"),
        "dispatch": "Газар дээрх ажлын эрэмбэ",
        "causes": "Доголдлын зургаан бүлэг шалтгааны эзлэх хувь",
        "warnings": "Хяналтад байлгах төхөөрөмж",
        "slices": "Төхөөрөмжийн бүлэг тус бүрийн найдвартай байдал",
        "samples": "Хэвийн бус цэнэглэлтийн захиалгын жишээ",
        "ledger": ("Хөрөнгийн бүртгэл ба засвар үйлчилгээний тэргүүлэх ажил"),
        "unrecovered": "Засагдаагүй тоног төхөөрөмжийн гэмтэл",
        "offline": "Холболт нь сэргээгүй цэнэглэгч",
        "idle": "Захиалгагүй станц",
        "none": "Тайлант хугацаанд бүртгэл байхгүй.",
        "site": "Станц",
        "device": "Цэнэглэгч",
        "gun": "Цэнэглэх холбогч",
        "priority": "Эрэмбэ",
        "reason": "Ажиглагдсан доголдол",
        "parts": "Сэлбэг ба багаж",
        "action": "Газар дээр нь хийх эхний ажил",
        "metric": "Үзүүлэлт",
        "value": "Үр дүн",
        "stage": "Шүүлтийн шат",
        "count": "Тоо",
        "category": "Шалтгаан",
        "orders": "Нөлөөлөлд өртсөн захиалга",
        "share": "Нийт доголдолд эзлэх хувь",
        "diagnosis": "Дүгнэлт",
        "time": "Огноо, цаг",
        "duration": "Үргэлжилсэн хугацаа",
        "code": "Гэмтэл эсвэл зогссон шалтгаан",
        "dimension": "Бүлэглэх үзүүлэлт",
        "attribute": "Бүлэг",
        "firmware": "Суурилуулсан программын хувилбар",
        "protocol": "Протокол",
        "model": "Загвар",
        "brand": "Брэнд",
        "unknown": "Бүртгээгүй",
        "faults": "Гэмтлийн тоо",
        "offline_events": "Холболт тасарсан тоо",
        "order_no": "Захиалгын дугаар",
        "status": "Захиалгын төлөв",
        "status2": "Хяналтаас гадуурх доголдол",
        "status3": "Ажилтан шийдвэрлэсэн доголдол",
        "status5": "Хянах боломжтой хэвийн бус зогсолт",
        "devices": "Ашиглалтад буй цэнэглэгч",
        "guns": "Ашиглалтад буй холбогч",
        "valid": "Хүчинтэй захиалга",
        "availability": "Холбогч ашиглахад бэлэн байсан хугацааны хувь",
        "rate": "Гэмтэлгүй захиалгын хувь",
        "raw": "Анх хэвийн бус гэж бүртгэсэн захиалга",
        "stripped": "Ашиглалтын хэвийн зогсолт гэж хассан захиалга",
        "abnormal": "Шүүлтийн дараах хэвийн бус захиалга",
        "clusters": "Нэгтгэсэн гэмтлийн бүлэг",
        "events": "Шүүлтийн дараах доголдол",
        "seconds": "Холбогч ашиглах боломжгүй байсан нийт секунд",
        "tabs": ("Үзүүлэлтийн самбар~Шалтгаан ба төхөөрөмж~Станцын ажиллагаа~Шийдэгдээгүй доголдол"),
        "raw_faults": "Гэмтлийн анхны бүртгэл",
        "raw_offline": "Холболт тасарсан анхны бүртгэл",
        "in_window": "Тайлант хугацаанд холболт тасарсан тохиолдол",
        "evidence": "Нотлох баримт",
        "model_version": "Тооцооллын дүрмийн хувилбар",
        "report_id": "Тайлангийн дугаар",
        "generated": "Тайлан гаргасан огноо",
        "stop_raw": "Зогссон шалтгаан анхны бүртгэлээр",
        "affected_devices": "Гэмтэл гарсан цэнэглэгч",
        "offline_devices": "Холболт тасарсан цэнэглэгч",
        "fault_share": "Гэмтэл гарсан цэнэглэгчийн хувь",
        "fault_count": "Гэмтэл гарсан тоо",
        "reconnect_count": "Холболт сэргэсэн тоо",
        "banner_edge": (
            "Тайланг станцын ашиглалтын бүртгэлд үндэслэн гаргав. Гэмтлийн кодын тайлбар нь "
            "газар дээр нь юуг шалгахыг заах боловч дангаараа шалтгааныг тогтоох нотолгоо "
            "болохгүй."
        ),
        "banner_clean": (
            "Тайлант хугацаанд нарийвчлан шалгах шаардлагатай доголдол бүртгэгдээгүй. Доорх "
            "үзүүлэлтүүдийг ашиглалтын бүртгэлээс шууд тооцов."
        ),
        "banner_done": (
            "Үзүүлэлтүүдийг станцуудын ашиглалтын бүртгэлээс тооцсон. Нэмэлт баримттай "
            "тохиолдолд түүнийг бүртгэлтэй тулган нягталж, газар дээр хийх шалгалтын "
            "чиглэлийг тодорхойлов."
        ),
        "banner_other": (
            "Нэмэлт шалгалт бүрэн дуусаагүй. Гэхдээ хэмжсэн үзүүлэлтүүд болон танигдсан "
            "гэмтлийн кодод харгалзах шалгах зааврыг ашиглах боломжтой."
        ),
        "overview1": (
            "Тайлант хугацаанд {sites} станцын {guns} цэнэглэх холбогчид нийт {orders} "
            "хүчинтэй цэнэглэлт бүртгэгджээ. Холбогч ашиглахад бэлэн байсан хугацааны хувь "
            "{availability} байв. Энэ нь жолооч нар хэдэн удаа ашигласныг бус, холбогч хэр "
            "удаан үйлчилгээ үзүүлэх боломжтой байсныг харуулна."
        ),
        "overview2": (
            "Гэмтэлгүй цэнэглэлтийн хувь {rate} байв. Хэвийн зогсолтыг хассаны дараа "
            "{abnormal} хэвийн бус цэнэглэлт үлдсэн. Ажлын жагсаалтад яаралтай сэргээх "
            "шаардлагатай тасалдлыг төлөвлөгөөт үзлэгээр шалгах давтагдсан доголдлоос ялгаж "
            "харуулав."
        ),
        "interpret": (
            "Энэ хоёр хувийг хамтад нь харна. Холбогч сүлжээнд холбогдсон хэвээр байхад ч "
            "хэд хэдэн жолооч цэнэглэж чадаагүй байж болно. Шүүлтийн хүснэгт ийм тасалдлыг "
            "хэвийн зогсолтоос ялгана. Зураас нь үзүүлэлтийг тооцох хуваарь байхгүйг "
            "илтгэхээс бус, ажиллагаа төгс байсныг илэрхийлэхгүй."
        ),
        "dispatch_intro": (
            "Эхлээд үргэлжилж буй тасалдлыг арилгаж, дараа нь төхөөрөмж нь сүлжээнд байгаа "
            "ч цэнэглэлт нь доголдож буй станцыг шалгана. Ажил бүрээр ажиглагдсан шинж "
            "тэмдэг, авч явах хэрэгсэл, газар дээр хамгийн түрүүнд хийх шалгалтыг тусад нь "
            "заав."
        ),
        "site_intro": (
            "Станцуудыг жолооч нарт учруулсан нөлөөгөөр эрэмбэлэв. Эд анги солихоос өмнө "
            "доорх төхөөрөмжийн дугаар болон доголдол анх бүртгэгдсэн цагийг тулгаж, аль "
            "төхөөрөмж өртсөнийг тогтооно."
        ),
        "lead0": "Үйлчилгээг нэн түрүүнд сэргээх.",
        "lead1": "Цэнэглэлт тасарсан шалтгааныг шалгах.",
        "lead2": ("Давтагдсан гэмтэл болон ашиглагдаагүй хүчин чадлыг шалгах."),
        "lead_ok": "Тогтмол хяналтыг үргэлжлүүлэх.",
        "p2": (
            "Давтан гарч буй анхааруулгыг төлөвлөгөөт үзлэгээр шалгаж, үе үе илэрдэг "
            "доголдол удаан үргэлжлэх тасалдал болохоос сэргийлнэ."
        ),
        "act0": (
            "Газар дээр нь цахилгаан тэжээл, сүлжээний холболтыг шалгаад, дараа нь гэмтлийн "
            "бүртгэлд заасан эд ангийг нягтална."
        ),
        "act1": (
            "Цэнэглэгчийн журналыг зогсолтын бүртгэлтэй тулгаж, ажилтны хяналт дор "
            "туршилтын цэнэглэлт хийж холбогчийг шалгана."
        ),
        "act2": (
            "Эд анги солих ажлыг товлохоос өмнө тухайн цэнэглэгчийн давтагдсан анхааруулга "
            "болон дахин холбогдсон бүртгэлийг нягтална."
        ),
        "act_idle": (
            "Ашиглалт бага байгааг гэмтэлтэй холбохоос өмнө станцын орц, чиглүүлэх тэмдэг, "
            "зогсоолын эзлэлт зэргийг шалгана."
        ),
        "act_ok": (
            "Дараагийн тайлант хугацааны бүртгэлийг энэ үетэй харьцуулж, шинээр гарсан тасалдлыг шалгана."
        ),
        "cause_intro": (
            "Доголдол бүрийг доорх зургаан бүлгийн аль нэгэнд зөвхөн нэг удаа тооцсон. "
            "Нөлөөлсөн цэнэглэлтийн тоо нь хэрэглэгчдэд учирсан нөлөөг тусад нь харуулах "
            "бөгөөд доголдлын тоонд нэмж тооцохгүй."
        ),
        "cause_comment": (
            "Бүртгэгдсэн {events} доголдлоос {unknown} тохиолдлын шалтгааныг тогтоох баримт "
            "одоогоор хангалтгүй байна. Нэг цэнэглэгчийг шалгах уу, станцын нийтлэг "
            "тэжээлийг шалгах уу гэдгээ шийдэхийн өмнө холбоотой үйл явдлын цаг, байршлыг "
            "харьцуулна."
        ),
        "no_cause": ("Тайлант хугацаанд энэ шалтгаанд хамаарах доголдол бүртгэгдээгүй."),
        "warning_comment": (
            "Төхөөрөмж өөрөө дахин холбогдсон нь бүрэн хэвийн болсны баталгаа биш. Нэг "
            "цэнэглэгчийн давтагдсан анхааруулгыг зэргэлдээ цэнэглэгчдийн бүртгэлтэй "
            "тулгана. Олон төхөөрөмж зэрэг тасалдахад хийх шалгалт нь ганц холбогч "
            "доголдоход хийх шалгалтаас өөр."
        ),
        "asset_intro": (
            "Суурь программын хувилбар, протокол, загвар, брэндээр нь тус тус харьцуулна. "
            "Олон цэнэглэгчтэй бүлэгт төхөөрөмжийн тооноос шалтгаалан илүү олон доголдол "
            "бүртгэгдэж болно. Иймээс тохиолдлын тооны хажуугаар өртсөн төхөөрөмжийн хувийг "
            "харна."
        ),
        "asset_health": (
            "Давтагдсан эсвэл арилаагүй доголдолтой бүлгийг нарийвчилсан үзлэгт түрүүлж "
            "хамруулна. Аливаа хувилбар эсвэл брэндийг шалтгаан гэж үзэхээс өмнө ижил "
            "нөхцөлд ажиллаж буй ижил төрлийн төхөөрөмжүүдийг харьцуулна."
        ),
        "asset_ledger": (
            "Загвар, суурь программын хувилбарын мэдээлэл дутуу бол бүлгүүдийг харьцуулахад "
            "хүндрэлтэй. Дараагийн үзлэгээр төхөөрөмжийн шошгыг хөрөнгийн бүртгэлтэй "
            "тулгаж, суулгасан хувилбарыг тэмдэглэнэ. Ингэснээр цаашдын доголдлыг зөв "
            "бүлэгт хамааруулж болно."
        ),
        "hardware_fault": (
            "Дохио нь цэнэглэгч эсвэл холбогчийн эд ангийг зааж байна. Сэлбэг захиалахаас "
            "өмнө газар дээр нь яг аль эд анги гэмтсэнийг тогтооно."
        ),
        "single_device_network": (
            "Холбооны доголдол нэг цэнэглэгч дээр төвлөрсөн байна. Холболтын түүхийг нь "
            "тухайн станцын бусад цэнэглэгчийн бүртгэлтэй тулгана."
        ),
        "site_common_cause": (
            "Шинж тэмдгүүд станцын дундын дэд бүтцийг зааж байна. Эхлээд нийтлэг цахилгаан "
            "тэжээл, газардуулга, сүлжээг шалгана."
        ),
        "rated_parameter_mismatch": (
            "Ажиллагааны бодит нөхцөл бүртгэл дэх нэрлэсэн үзүүлэлтээс зөрж болзошгүй. "
            "Тохиргоог өөрчлөхөөс өмнө төхөөрөмжийн шошгон дээрх утгыг гаралтын хэмжилттэй "
            "тулгана."
        ),
        "firmware_or_protocol_batch": (
            "Доголдол тодорхой программын хувилбар эсвэл протоколтой холбоотой байж "
            "болзошгүй. Шинэчлэлт төлөвлөхөөс өмнө тухайн бүлгийн бусад цэнэглэгчийг "
            "харьцуулна."
        ),
        "insufficient_evidence": (
            "Доголдол бүртгэгдсэн ч шалтгаан нь тээврийн хэрэгсэл, цэнэглэгч эсвэл станцын "
            "дэд бүтцийн аль талд байгааг одоогийн баримтаар ялгах боломжгүй байна."
        ),
        "risk_both": ("Өөрөө арилдаг доголдол давтагдахын зэрэгцээ холболт тасарч сэргэх"),
        "risk_fault": "Өөрөө арилдаг доголдол давтагдах",
        "risk_offline": "Холболт ойр ойрхон тасарч сэргэх",
        "density": (
            "Анх хэвийн бус гэж бүртгэсэн {raw} захиалгаас ашиглалтын хэвийн {stops} "
            "зогсолтыг хасав. Доголдлын тоонд {clusters} бүлэг гэмтэл, холболт тасарсан "
            "{outages} тохиолдол багтсан."
        ),
        "status_edge": "Өөрчлөлт оруулаагүй дотоод үнэлгээ",
        "status_done": "Нотлох баримтыг тулгаж шалгасан",
        "status_clean": "Нэмэлт шалгалт шаардсан доголдол илрээгүй",
        "status_model": "Нэмэлт шалгалт хийх боломжгүй",
        "status_budget": "Нэмэлт шалгалт дуусаагүй",
        "case_fault": (
            "{time} цагт {device} цэнэглэгчээс «{fault}» гэмтэл мэдээлсэн. Тайлангийн "
            "хугацаа дуусахад уг гэмтэл арилаагүй хэвээр байв."
        ),
        "case_p1": (
            "Энэ станцын холбогчид тайлант хугацааны {availability}-д ашиглах боломжтой "
            "байсан ч нийт {orders} цэнэглэлтээс {abnormal} нь хэвийн бус байдлаар дуусжээ."
        ),
        "batch_finding": (
            "Хамгийн олон төхөөрөмжтэй загвар нь {model} бөгөөд {devices} цэнэглэгч "
            "ашиглалтад байна. Эдгээрээс {affected} нь гэмтэл мэдээлсэн ({share}). Энэ нь "
            "цэнэглэлтийн бус, төхөөрөмжийн тоонд эзлэх хувь юм."
        ),
        "ledger_clean": (
            "Загвар, брэнд, протокол, суурь программын талбарууд бүрэн бөглөгдсөн бөгөөд "
            "протоколын нэрийг брэндийн оронд бичсэн тохиолдол алга. Цаашдын харьцуулалт "
            "үнэн зөв байхын тулд үйлчилгээ хийхдээ оруулсан өөрчлөлт бүрийг хөрөнгийн "
            "бүртгэлд тусгана."
        ),
        "no_assets": (
            "Тайлант хугацаанд ашиглалтад байгаа холбогч бүртгэгдээгүй. Хугацааны суурь "
            "байхгүй тул бэлэн байдлыг үнэлэх боломжгүй. Эхлээд сонгосон станцууд хөрөнгийн "
            "бүртгэлд багтсан эсэхийг шалгана."
        ),
        "no_orders": (
            "Энэ хугацаанд хүчинтэй цэнэглэлт байгаагүй. Цэнэглэлтгүй үед гэмтэлгүй "
            "цэнэглэлтийн хувийг тооцох боломжгүй бөгөөд энэ нь хэрэглэгчид амжилттай "
            "цэнэглэж чадсан гэсэн үг биш."
        ),
        "dispatch_counts": (
            "Яаралтай засварлах шаардлагатай {p0} станц, цэнэглэлт хэрхэн явагдаж байгааг "
            "шалгах {p1} станц байна. Дахин хянахаар товлосон {p2} станцын {idle} нь "
            "цэнэглэлтгүй байв."
        ),
        "warning_high": (
            "Энэ төхөөрөмжид дор хаяж 50 тохиолдол бүртгэгдсэн. Дараагийн үзлэгээс өмнө "
            "эдгээр тохиолдлын цагийн дарааллыг нэн түрүүнд шалгана."
        ),
        "site_id": "Станцын дугаар",
        "device_id": "Цэнэглэгчийн дугаар",
        "gun_id": "Холбогчийн дугаар",
        "period_start": "Тайлант хугацааны эхлэл",
        "period_end": "Тайлант хугацааны төгсгөл (уг агшныг оруулахгүй)",
        "as_of": "Мэдээллийн огноо",
        "site_count": "Хамрагдсан станцын тоо",
        "ai_status": "Шалгалтын төлөв",
        "report_info": "Тайлангийн мэдээлэл",
        "summary": "Удирдлагад зориулсан хураангуй",
        "note": "Тэмдэглэл",
        "open_items": "Шийдэгдээгүй гэмтэл ба холболтын тасалдал",
        "elapsed": "Холбогдох боломжгүй байсан хугацаа (секунд)",
        "spec": "Төхөөрөмжийн техникийн үзүүлэлт",
        "stop_code": "Зогсолтын шалтгаан ангиллын дагуу",
        "indicators": "Үзүүлэлтийн тайлбар",
        "followup": "Дараагийн тайлант хугацааны тэргүүлэх ажил",
        "mode": "Үнэлгээний арга",
        "limitation": "Шалгалтын хязгаарлалт",
        "interpretation": "Үр дүнгийн тайлбар",
        "card_impact": (
            "Тоног төхөөрөмжийн {faults} гэмтэл шийдэгдээгүй, {offline} цэнэглэгчийн "
            "холболт сэргээгүй байна. Цэнэглэлт амжилттай дуусаж байгаа эсэхийг үнэлэхээс "
            "өмнө эдгээр станцын доголдлыг нэн түрүүнд шийдвэрлэнэ."
        ),
        "budget": (
            "Нотлох баримт цуглуулах хязгаарт хүрлээ. Зөвхөн цуглуулсан баримтад тулгуурлан "
            "хэрэгсэл дахин дуудахгүйгээр тайлбаргүй нэг хүчинтэй JSON объект буцаана уу. "
            "Баримт дутуу тохиолдлыг insufficient_evidence ангилалд оруулна уу."
        ),
        "scope_empty": (
            "Хүссэн хамрах хүрээнд үзэх эрхтэй станц алга. Иймд цэнэглэгчийн бэлэн байдал "
            "болон захиалгын гүйцэтгэлийг үнэлэх боломжгүй."
        ),
        "file_prefix": "Цэнэглэх сүлжээний бэлэн байдлын тайлан",
        "offline_fact": (
            "Цэнэглэгч {device} нь {time} цагаас хойш холболтгүй, тасалдал {duration} үргэлжилж байна."
        ),
        "warning_fact": (
            "Цэнэглэгч {device} дээр анхааруулга давтагдсан: гэмтлийн дохио {faults}, дахин "
            "холболт {resets} удаа бүртгэгджээ."
        ),
        "idle_fact": (
            "Тайлант хугацааны турш холбогчид ашиглахад бэлэн байсан ч хүчинтэй захиалга бүртгэгдээгүй."
        ),
        "tool_meter": "Мультиметр, станцын дохиоллын журнал",
        "tool_connector": ("Холбогч цэвэрлэх иж бүрдэл, нөөц түгжээ ба контакт зүү"),
        "tool_log": "Үзлэгийн журнал, мультиметр",
        "part_rectifier": "Ижил загварын шулуутгагч модуль",
        "part_meter": "Нийцтэй цахилгаан эрчим хүчний тоолуур",
        "part_contactor": "Ижил загварын тогтмол гүйдлийн контактор",
        "part_cable": "Нийцтэй цэнэглэх кабелийн угсраа",
        "part_lock": "Холбогчийн нөөц түгжээ эсвэл холбогчийн угсраа",
        "part_switch": "Тохирох чадлын унтраалга эсвэл контактор",
        "check_rectifier": (
            "Модулийг солих эсэхээ шийдэхээс өмнө мэргэшсэн техникчээр хувьсах гүйдлийн "
            "оролт, автомат таслуур, модулийн холбоог шалгуулна."
        ),
        "check_meter": ("Тоолуур солихоос өмнө түүний холболт болон өгөгдөл дамжуулалтыг шалгана."),
        "check_contactor": (
            "Мэргэшсэн техникч контакторыг шалгаж дуустал цэнэглэгчийг ашиглалтад оруулахгүй."
        ),
        "check_cable": (
            "Ашиглалтыг сэргээхээс өмнө холбогчид халалтын гэмтэл байгаа эсэх, кабелийн "
            "хөргөлт хэвийн эсэхийг шалгана."
        ),
        "check_lock": (
            "Түгжээний хөдөлгүүр чөлөөтэй хөдөлж байгаа эсэх, түгжээний унтраалга хариу "
            "үйлдэл үзүүлж байгаа эсэхийг шалгана."
        ),
        "check_switch": (
            "Цэнэглэгчийг тэжээлээс аюулгүй салгаж, залгах төхөөрөмж гацсан эсвэл гэмтсэн "
            "эсэхийг мэргэжлийн хүнээр шалгуулна."
        ),
        "site_quiet": (
            "{site} станцад {devices} цэнэглэгч, {orders} хүчинтэй захиалга бүртгэгджээ. "
            "Тайлан хаахад засагдаагүй гэмтэл, үргэлжилсэн тасалдал бүртгэгдээгүй. Ердийн "
            "хяналтаа үргэлжлүүлнэ; сэлбэг захиалах үндэслэл одоогоор алга."
        ),
        "site_scope": (
            "{site} станцын холбогчийн бэлэн байдал {availability}, хүчинтэй захиалгын тоо {orders} байна."
        ),
        "site_kit": ("Газар дээрх үзлэгт бэлтгэхдээ дараах жагсаалтыг харгалзана: {parts}."),
    },
    "th": {
        "other_healthy": "เครื่องชาร์จที่เหลือทำงานปกติ {n} เครื่อง",
        "site_ops_owner": "ผู้รับผิดชอบที่แนะนำ: ทีมปฏิบัติการประจำสถานี",
        "archive_desc": "เก็บรายงานฉบับเต็มพร้อมรายละเอียดแต่ละสถานีและข้อมูลที่ใช้จัดลำดับงานซ่อม",
        "preview_cta": "ดูตัวอย่างรายงานแบบโต้ตอบ",
        "download_preview_file": "ดาวน์โหลดรายงาน {fmt}",
        "repeated_open": " (รายการซ้ำที่ยังไม่แก้ไข {n:,} รายการ)",
        "title": "รายงานความพร้อมให้บริการ ของเครือข่ายสถานีชาร์จ",
        "daily": "รายงานประจำวัน",
        "weekly": "รายงานประจำสัปดาห์",
        "monthly": "รายงานประจำเดือน",
        "all_sites": "ทุกสถานีที่ได้รับสิทธิ์เข้าถึง",
        "selected": "สถานีที่เลือก: {n} แห่ง",
        "selected_scope": "สถานีที่เลือก",
        "report_scope": "ขอบเขตรายงาน",
        "partial_window_note": (
            "รอบนี้ยังไม่สิ้นสุด ข้อมูลถึง {time} ครอบคลุมระยะเวลา {duration} หากต้องการดูผลทั้งรอบ "
            "ให้เลือกรอบที่สิ้นสุดแล้ว หรือเลือกย้อนหลัง 7 หรือ 30 วัน"
        ),
        "cutoff": "ข้อมูลถึง {time}",
        "range": "ตั้งแต่ {start} ถึง {end}",
        "page": "หน้า {n}",
        "readonly": "รายงานสำหรับอ่านเท่านั้น",
        "disclaimer": (
            "รายงานนี้ใช้เพื่อประกอบการวินิจฉัยเท่านั้น ไม่มีการแก้ไขรายการชาร์จ การตั้งค่าอุปกรณ์ หรือประวัติการซ่อมบำรุง"
        ),
        "pending": "กำลังจัดทำรายงาน ความพร้อมให้บริการ",
        "success": "ส่งออกรายงานสำเร็จ",
        "failed": "ส่งออกรายงานไม่สำเร็จ",
        "ch1": "1. ผลการดำเนินงานของเครือข่าย และลำดับงานภาคสนาม",
        "ch2": ("2. การให้บริการรายสถานี และเหตุขัดข้องที่ยังไม่คลี่คลาย"),
        "ch3": "3. สาเหตุของเหตุขัดข้อง และสัญญาณเตือนล่วงหน้า",
        "ch4": "4. สภาพสินทรัพย์ และความน่าเชื่อถือของกลุ่มอุปกรณ์",
        "board": "ตัวชี้วัดการให้บริการ",
        "funnel": "จากสัญญาณแจ้งเตือน สู่เหตุขัดข้องที่ต้องแก้ไข",
        "dispatch": "ลำดับความเร่งด่วน ในการส่งทีมเข้าพื้นที่",
        "causes": "สัดส่วนเหตุขัดข้อง จำแนกตามสาเหตุหกกลุ่ม",
        "warnings": "อุปกรณ์ที่ควรเฝ้าระวัง",
        "slices": "ความน่าเชื่อถือ แยกตามกลุ่มอุปกรณ์",
        "samples": "ตัวอย่างรายการชาร์จที่ผิดปกติ",
        "ledger": "ทะเบียนสินทรัพย์ และลำดับงานบำรุงรักษา",
        "unrecovered": "อุปกรณ์ที่ชำรุด และยังไม่ได้แก้ไข",
        "offline": "เครื่องชาร์จที่ยังขาดการเชื่อมต่อ",
        "idle": "สถานีที่ไม่มีรายการชาร์จ",
        "none": "ไม่มีรายการในรอบรายงานนี้",
        "site": "สถานี",
        "device": "เครื่องชาร์จ",
        "gun": "หัวชาร์จ",
        "priority": "ความเร่งด่วน",
        "reason": "อาการที่ตรวจพบ",
        "parts": "อะไหล่และเครื่องมือ",
        "action": "สิ่งที่ควรทำก่อนเมื่อถึงสถานี",
        "metric": "ตัวชี้วัด",
        "value": "ผล",
        "stage": "ขั้นตอนการคัดกรอง",
        "count": "จำนวน",
        "category": "สาเหตุ",
        "orders": "รายการชาร์จที่ได้รับผลกระทบ",
        "share": "สัดส่วนของเหตุขัดข้อง",
        "diagnosis": "ผลการประเมิน",
        "time": "วันและเวลา",
        "duration": "ระยะเวลา",
        "code": "ข้อขัดข้องหรือสาเหตุที่หยุดชาร์จ",
        "dimension": "เกณฑ์จัดกลุ่ม",
        "attribute": "กลุ่ม",
        "firmware": "รุ่นเฟิร์มแวร์",
        "protocol": "โพรโทคอล",
        "model": "รุ่นอุปกรณ์",
        "brand": "ยี่ห้อ",
        "unknown": "ยังไม่มีข้อมูล",
        "faults": "จำนวนครั้งที่เกิดข้อขัดข้อง",
        "offline_events": "จำนวนครั้งที่ขาดการเชื่อมต่อ",
        "order_no": "เลขที่รายการชาร์จ",
        "status": "สถานะรายการชาร์จ",
        "status2": "เหตุขัดข้องที่ควบคุมไม่ได้",
        "status3": "เหตุผิดปกติที่เจ้าหน้าที่จัดการแล้ว",
        "status5": "การหยุดชาร์จผิดปกติที่ควบคุมได้",
        "devices": "เครื่องชาร์จที่เปิดให้บริการ",
        "guns": "หัวชาร์จที่เปิดให้บริการ",
        "valid": "รายการชาร์จที่ใช้คำนวณ",
        "availability": "สัดส่วนเวลาที่หัวชาร์จพร้อมให้บริการ",
        "rate": "สัดส่วนรายการชาร์จที่ไม่มีข้อขัดข้อง",
        "raw": "รายการที่พบความผิดปกติก่อนคัดกรอง",
        "stripped": "รายการที่คัดออก เพราะหยุดตามขั้นตอนปกติ",
        "abnormal": "รายการผิดปกติที่เหลือหลังคัดกรอง",
        "clusters": "กลุ่มเหตุขัดข้องหลังรวมรายการซ้ำ",
        "events": "เหตุผิดปกติที่เหลือหลังคัดกรอง",
        "seconds": "เวลารวมที่หัวชาร์จไม่พร้อมให้บริการ (วินาที)",
        "tabs": ("ภาพรวม~สาเหตุและกลุ่มอุปกรณ์~การให้บริการรายสถานี~เหตุที่รอแก้ไข"),
        "raw_faults": "บันทึกข้อขัดข้องก่อนคัดกรอง",
        "raw_offline": "บันทึกการขาดการเชื่อมต่อก่อนคัดกรอง",
        "in_window": "เหตุขาดการเชื่อมต่อในรอบรายงาน",
        "evidence": "หลักฐานประกอบ",
        "model_version": "รุ่นของเกณฑ์การคำนวณ",
        "report_id": "เลขที่รายงาน",
        "generated": "วันและเวลาที่จัดทำ",
        "stop_raw": "เหตุหยุดชาร์จตามบันทึกต้นทาง",
        "affected_devices": "เครื่องชาร์จที่เกิดข้อขัดข้อง",
        "offline_devices": "เครื่องชาร์จที่เคยขาดการเชื่อมต่อ",
        "fault_share": "สัดส่วนเครื่องชาร์จที่เกิดข้อขัดข้อง",
        "fault_count": "จำนวนครั้งที่เกิดข้อขัดข้อง",
        "reconnect_count": "จำนวนครั้งที่เชื่อมต่อใหม่",
        "banner_edge": (
            "รายงานนี้อ้างอิงบันทึกการเดินระบบของสถานี "
            "คำอธิบายรหัสขัดข้องช่วยชี้ว่าควรตรวจอะไรหน้างาน "
            "แต่ยังใช้ยืนยันสาเหตุของเหตุขัดข้องไม่ได้"
        ),
        "banner_clean": ("รอบนี้ไม่พบเหตุที่ต้องตรวจสอบเชิงลึกเพิ่มเติม ตัวเลขด้านล่างคำนวณจากบันทึกการเดินระบบโดยตรง"),
        "banner_done": (
            "ตัวชี้วัดคำนวณจากบันทึกของแต่ละสถานี สำหรับเหตุที่มีหลักฐานเพิ่มเติม "
            "ได้ตรวจเทียบกับบันทึกดังกล่าว เพื่อนำไปวางแผนตรวจหน้างาน"
        ),
        "banner_other": (
            "การตรวจสอบเพิ่มเติมยังไม่เสร็จสมบูรณ์ อย่างไรก็ตาม "
            "ยังใช้ตัวชี้วัดที่วัดได้จริง และแนวทางตรวจตามรหัสขัดข้องที่ทราบความหมายได้"
        ),
        "overview1": (
            "ในรอบนี้ สถานี {sites} แห่ง มีหัวชาร์จ {guns} หัว "
            "และบันทึกรายการชาร์จที่เข้าเกณฑ์ {orders} รายการ "
            "สัดส่วนเวลาที่หัวชาร์จพร้อมให้บริการอยู่ที่ {availability} "
            "ตัวเลขนี้บอกว่าหัวชาร์จพร้อมใช้งานนานเพียงใด "
            "ไม่ได้บอกว่าผู้ขับขี่เลือกใช้งานบ่อยเพียงใด"
        ),
        "overview2": (
            "สัดส่วนรายการชาร์จที่ไม่พบเหตุขัดข้องอยู่ที่ {rate} "
            "เมื่อตัดการหยุดชาร์จตามปกติออกแล้ว ยังเหลือรายการผิดปกติ {abnormal} รายการ "
            "ตารางจัดคิวงานแยกเหตุที่ต้องกู้บริการทันที "
            "ออกจากปัญหาที่เกิดซ้ำและนัดตรวจล่วงหน้าได้"
        ),
        "interpret": (
            "ควรอ่านอัตราทั้งสองควบคู่กัน หัวชาร์จอาจแสดงว่ายังออนไลน์ "
            "แม้ผู้ขับขี่หลายรายจะชาร์จไม่สำเร็จ "
            "ตารางคัดกรองแยกการหยุดชะงักเหล่านี้ออกจากการจบรายการตามปกติ "
            "เครื่องหมายขีดหมายถึงไม่มีฐานสำหรับคำนวณ "
            "ไม่ได้แปลว่าระบบทำงานได้สมบูรณ์"
        ),
        "dispatch_intro": (
            "ให้จัดการเหตุที่บริการยังไม่กลับมาเป็นลำดับแรก "
            "จากนั้นจึงเข้าตรวจสถานีที่อุปกรณ์ยังออนไลน์ แต่รายการชาร์จไม่สำเร็จ "
            "ตารางระบุแยกสำหรับแต่ละงานว่า พบอาการอะไร ต้องนำอะไรไป และควรตรวจจุดใดก่อน"
        ),
        "site_intro": (
            "สถานีเรียงตามผลกระทบต่อผู้ขับขี่ ก่อนเปลี่ยนอะไหล่ "
            "ให้ตรวจรหัสอุปกรณ์และเวลาที่บันทึกเหตุครั้งแรกด้านล่าง "
            "เพื่อระบุเครื่องที่ได้รับผลกระทบให้ถูกต้อง"
        ),
        "lead0": "กู้บริการกลับมาก่อน",
        "lead1": "ตรวจสาเหตุที่การชาร์จหยุดชะงัก",
        "lead2": "ตรวจปัญหาที่เกิดซ้ำ หรืออุปกรณ์ที่ไม่มีผู้ใช้",
        "lead_ok": "ติดตามตามรอบปกติ",
        "p2": ("มีสัญญาณเตือนเกิดซ้ำ ควรนัดเข้าตรวจก่อนที่ปัญหาเป็นครั้งคราวจะกลายเป็นเหตุหยุดบริการต่อเนื่อง"),
        "act0": ("ตรวจไฟเลี้ยงและการเชื่อมต่อที่สถานีก่อน จากนั้นตรวจชิ้นส่วนที่ระบุในบันทึกเหตุขัดข้อง"),
        "act1": ("เทียบบันทึกของเครื่องชาร์จกับบันทึกการหยุดชาร์จ แล้วทดสอบหัวชาร์จโดยให้เจ้าหน้าที่ดูแลระหว่างการทดลองชาร์จ"),
        "act2": ("ตรวจสัญญาณเตือนซ้ำและประวัติการเชื่อมต่อใหม่ของเครื่องเดิม ก่อนนัดเปลี่ยนอะไหล่"),
        "act_idle": ("ตรวจทางเข้า ป้ายบอกทาง และการจอดรถกีดขวางช่องชาร์จ ก่อนสรุปว่าการใช้งานน้อยเกิดจากอุปกรณ์ขัดข้อง"),
        "act_ok": ("เทียบข้อมูลรอบหน้ากับรอบนี้ และตรวจสอบเหตุหยุดชะงักที่เพิ่งเกิดขึ้น"),
        "cause_intro": (
            "เหตุขัดข้องแต่ละเหตุถูกนับเพียงครั้งเดียว ในหนึ่งในหกกลุ่มสาเหตุด้านล่าง "
            "คอลัมน์รายการชาร์จที่ได้รับผลกระทบใช้วัดผลต่อผู้ใช้แยกต่างหาก "
            "ไม่ใช่จำนวนเหตุที่ต้องนำมาบวกเพิ่ม"
        ),
        "cause_comment": (
            "จากเหตุทั้งหมด {events} เหตุ ยังมี {unknown} เหตุ "
            "ที่หลักฐานไม่พอระบุสาเหตุเฉพาะ ให้เทียบเวลาและตำแหน่งของเหตุที่เกี่ยวข้อง "
            "ก่อนตัดสินใจว่าจะตรวจเครื่องเดียว หรือระบบจ่ายไฟร่วมของสถานี"
        ),
        "no_cause": "ในรอบรายงานนี้ ไม่มีเหตุที่จัดอยู่ในกลุ่มสาเหตุนี้",
        "warning_comment": (
            "แม้เครื่องจะกลับมาเชื่อมต่อได้เอง สภาพอุปกรณ์ก็อาจกำลังเสื่อมลง "
            "ให้เปรียบเทียบสัญญาณเตือนที่เกิดซ้ำในเครื่องหนึ่ง กับบันทึกของเครื่องข้างเคียง "
            "หากหลายเครื่องสะดุดพร้อมกัน จุดที่ควรตรวจย่อมต่างจากกรณีที่มีปัญหาเฉพาะหัวชาร์จเดียว"
        ),
        "asset_intro": (
            "ให้เปรียบเทียบแยกตามเฟิร์มแวร์ โพรโทคอล รุ่น และยี่ห้อ "
            "กลุ่มที่มีเครื่องมากอาจมีจำนวนเหตุสูงกว่าเพียงเพราะขนาดของกลุ่ม "
            "จึงควรดูสัดส่วนเครื่องที่ได้รับผลกระทบควบคู่กับจำนวนเหตุ"
        ),
        "asset_health": (
            "ให้ความสำคัญกับกลุ่มที่มีข้อขัดข้องซ้ำ หรือมีเหตุที่ยังแก้ไขไม่เสร็จ "
            "ก่อนระบุว่าปัญหาเกิดจากเวอร์ชันหรือยี่ห้อใด "
            "ให้เปรียบเทียบอุปกรณ์ลักษณะเดียวกัน ที่ใช้งานในสภาพใกล้เคียงกัน"
        ),
        "asset_ledger": (
            "หากข้อมูลรุ่นหรือเฟิร์มแวร์ไม่ครบ การเปรียบเทียบระหว่างกลุ่มจะมีข้อจำกัด "
            "เมื่อเข้าตรวจครั้งถัดไป ให้เทียบป้ายประจำเครื่องกับทะเบียนอุปกรณ์ "
            "และบันทึกเวอร์ชันที่ติดตั้งจริง เพื่อให้สืบย้อนเหตุในอนาคตไปยังกลุ่มที่ถูกต้องได้"
        ),
        "hardware_fault": (
            "สัญญาณเตือนชี้ไปที่ชิ้นส่วนของเครื่องชาร์จหรือหัวชาร์จ ควรตรวจให้แน่ชัดที่สถานี ว่าชิ้นส่วนใดมีปัญหา ก่อนสั่งอะไหล่"
        ),
        "single_device_network": (
            "การสื่อสารขัดข้องเฉพาะเครื่องชาร์จเครื่องเดียว ควรเทียบประวัติการเชื่อมต่อ กับเครื่องอื่นในสถานีเดียวกัน"
        ),
        "site_common_cause": (
            "อาการบ่งชี้ว่า ปัญหาอาจอยู่ที่ระบบส่วนกลางของสถานี ให้ตรวจแหล่งจ่ายไฟร่วม ระบบสายดิน และเครือข่ายก่อน"
        ),
        "rated_parameter_mismatch": (
            "สภาพการใช้งานจริง อาจต่างจากค่าพิกัดที่ลงทะเบียนไว้ ก่อนเปลี่ยนการตั้งค่า "
            "ให้เทียบข้อมูลบนป้ายประจำเครื่อง กับค่าขาออกที่วัดได้"
        ),
        "firmware_or_protocol_batch": (
            "เหตุขัดข้องดูจะกระจุกอยู่ในกลุ่มที่ใช้เฟิร์มแวร์หรือโพรโทคอลเดียวกัน ควรเทียบกับเครื่องชาร์จอื่นในกลุ่ม ก่อนวางแผนอัปเดต"
        ),
        "insufficient_evidence": ("มีบันทึกเหตุผิดปกติแล้ว แต่หลักฐานยังไม่พอระบุว่า สาเหตุอยู่ที่รถ เครื่องชาร์จ หรือระบบของสถานี"),
        "risk_both": ("เกิดข้อขัดข้องซ้ำแล้วหายเอง พร้อมกับมีการเชื่อมต่อใหม่บ่อยครั้ง"),
        "risk_fault": "เกิดข้อขัดข้องซ้ำแล้วหายเอง",
        "risk_offline": "การเชื่อมต่อหลุด แล้วเชื่อมใหม่บ่อยครั้ง",
        "density": (
            "จากรายการที่พบความผิดปกติเบื้องต้น {raw} รายการ ได้คัดการหยุดชาร์จตามปกติออก "
            "{stops} รายการ เมื่อนับเป็นเหตุการณ์ พบกลุ่มข้อขัดข้อง {clusters} กลุ่ม "
            "และเหตุขาดการเชื่อมต่อ {outages} ครั้ง"
        ),
        "status_edge": "ประเมินจากข้อมูลในพื้นที่ โดยไม่มีการแก้ไขข้อมูล",
        "status_done": "ตรวจเทียบหลักฐานแล้ว",
        "status_clean": "ไม่พบเหตุผิดปกติที่ต้องตรวจสอบเพิ่มเติม",
        "status_model": "ยังไม่สามารถตรวจสอบเพิ่มเติมได้",
        "status_budget": "การตรวจสอบเพิ่มเติมยังไม่เสร็จสิ้น",
        "case_fault": (
            "เมื่อ {time} เครื่องชาร์จ {device} รายงานข้อขัดข้อง “{fault}” และจนถึงเวลาปิดยอดรายงาน ปัญหานี้ยังไม่คลี่คลาย"
        ),
        "case_p1": (
            "จากรายการชาร์จ {orders} รายการที่สถานีนี้ มี {abnormal} "
            "รายการที่สิ้นสุดผิดปกติ แม้หัวชาร์จจะพร้อมให้บริการเป็นสัดส่วน {availability} "
            "ของเวลาทั้งรอบ"
        ),
        "batch_finding": (
            "รุ่นที่มีเครื่องใช้งานมากที่สุดคือ {model} รวม {devices} เครื่อง ในจำนวนนี้มี "
            "{affected} เครื่องที่รายงานข้อขัดข้อง คิดเป็น {share} "
            "ตัวเลขนี้เป็นสัดส่วนของเครื่องชาร์จ ไม่ใช่สัดส่วนของรายการชาร์จ"
        ),
        "ledger_clean": (
            "ข้อมูลรุ่น ยี่ห้อ โพรโทคอล และเฟิร์มแวร์ครบถ้วน "
            "และไม่มีการกรอกชื่อโพรโทคอลแทนยี่ห้อ หากมีการเปลี่ยนแปลงระหว่างเข้าบริการ "
            "ให้ปรับทะเบียนให้ตรงกับสภาพจริง เพื่อให้เปรียบเทียบข้อมูลในรอบต่อไปได้"
        ),
        "no_assets": (
            "รอบนี้ไม่พบหัวชาร์จที่อยู่ระหว่างให้บริการในทะเบียน "
            "จึงไม่มีฐานเวลาสำหรับประเมินความพร้อมใช้งาน "
            "ให้ตรวจสอบก่อนว่าทะเบียนอุปกรณ์ครอบคลุมสถานีที่ขอรายงานหรือไม่"
        ),
        "no_orders": (
            "รอบนี้ไม่มีรายการชาร์จที่เข้าเกณฑ์ จึงคำนวณสัดส่วนรายการที่ไม่พบข้อขัดข้องไม่ได้ ไม่ควรตีความว่าผู้ขับขี่สามารถชาร์จได้สำเร็จ"
        ),
        "dispatch_counts": (
            "มี {p0} สถานีที่ต้องซ่อมเร่งด่วน และ {p1} "
            "สถานีที่ต้องตรวจขั้นตอนการชาร์จจากมุมของผู้ใช้ อีก {p2} สถานีอยู่ในแผนติดตาม "
            "ในกลุ่มนี้มี {idle} สถานีที่ไม่มีรายการชาร์จ"
        ),
        "warning_high": (
            "อุปกรณ์นี้มีเหตุบันทึกไว้อย่างน้อย 50 เหตุ ก่อนเข้าตรวจครั้งต่อไป ให้ทบทวนลำดับเวลาของเหตุเหล่านี้เป็นอันดับแรก"
        ),
        "site_id": "รหัสสถานี",
        "device_id": "รหัสเครื่องชาร์จ",
        "gun_id": "รหัสหัวชาร์จ",
        "period_start": "เวลาเริ่มรอบรายงาน",
        "period_end": "เวลาสิ้นสุดรอบรายงาน (ไม่นับรวมเวลานี้)",
        "as_of": "ข้อมูลถึง",
        "site_count": "จำนวนสถานีในขอบเขตรายงาน",
        "ai_status": "สถานะการตรวจสอบ",
        "report_info": "ข้อมูลรายงาน",
        "summary": "บทสรุปผู้บริหาร",
        "note": "หมายเหตุ",
        "open_items": "ข้อขัดข้องและเหตุขาดการเชื่อมต่อ ที่ยังรอแก้ไข",
        "elapsed": "ระยะเวลาที่ติดต่อไม่ได้ (วินาที)",
        "spec": "ข้อมูลจำเพาะของอุปกรณ์",
        "stop_code": "สาเหตุการหยุดชาร์จตามมาตรฐาน",
        "indicators": "การอ่านตัวชี้วัด",
        "followup": "งานที่ควรทำก่อนในรอบถัดไป",
        "mode": "วิธีประเมิน",
        "limitation": "ข้อจำกัดของการตรวจสอบ",
        "interpretation": "การแปลผล",
        "card_impact": (
            "ยังมีข้อขัดข้องด้านฮาร์ดแวร์ที่รอแก้ไข {faults} รายการ "
            "และเครื่องชาร์จที่ยังขาดการเชื่อมต่อ {offline} เครื่อง "
            "ควรเข้าดูแลสถานีเหล่านี้ก่อน แล้วจึงประเมินว่าการชาร์จสำเร็จเพียงใด"
        ),
        "budget": (
            "ครบกำหนดการตรวจสอบแล้ว ให้ใช้เฉพาะหลักฐานที่รวบรวมไว้ และส่งคืนออบเจ็กต์ JSON "
            "ที่ถูกต้องเพียงรายการเดียว โดยไม่เรียกเครื่องมือหรือเพิ่มคำอธิบาย "
            "หากหลักฐานไม่เพียงพอ ให้จัดเป็น insufficient_evidence"
        ),
        "scope_empty": (
            "ไม่มีสถานีที่ได้รับอนุญาตในขอบเขตที่เลือก จึงไม่สามารถประเมินความพร้อมของเครื่องชาร์จ หรือผลการชาร์จจากรายงานฉบับนี้ได้"
        ),
        "file_prefix": "รายงานความพร้อมให้บริการ ของเครือข่ายสถานีชาร์จ",
        "offline_fact": ("เครื่องชาร์จ {device} ขาดการเชื่อมต่อตั้งแต่ {time} รวมระยะเวลาที่ขาดการเชื่อมต่อ {duration}"),
        "warning_fact": ("เครื่องชาร์จ {device} แจ้งเตือนซ้ำ โดยพบข้อขัดข้อง {faults} ครั้ง และเชื่อมต่อใหม่ {resets} ครั้ง"),
        "idle_fact": ("หัวชาร์จพร้อมให้บริการตลอดรอบรายงาน แต่ไม่พบรายการชาร์จที่ใช้คำนวณได้"),
        "tool_meter": "มัลติมิเตอร์ และบันทึกสัญญาณเตือนของสถานี",
        "tool_connector": "ชุดทำความสะอาดหัวชาร์จ พร้อมสลักและขาสัมผัสสำรอง",
        "tool_log": "บันทึกการตรวจสภาพ และมัลติมิเตอร์",
        "part_rectifier": "โมดูลเรียงกระแสรุ่นเดียวกัน",
        "part_meter": "มิเตอร์วัดพลังงานไฟฟ้าที่รองรับ",
        "part_contactor": "คอนแทคเตอร์กระแสตรงรุ่นเดียวกัน",
        "part_cable": "ชุดสายชาร์จที่รองรับ",
        "part_lock": "ชุดล็อกหัวชาร์จสำรอง หรือชุดหัวชาร์จ",
        "part_switch": "สวิตช์กำลัง หรือคอนแทคเตอร์รุ่นที่ตรงกัน",
        "check_rectifier": (
            "ก่อนตัดสินใจเปลี่ยนโมดูล ให้ช่างผู้มีคุณสมบัติตรวจไฟฟ้ากระแสสลับขาเข้า เบรกเกอร์ และการสื่อสารของโมดูล"
        ),
        "check_meter": ("ตรวจจุดต่อของมิเตอร์ และระบบสื่อสารของมิเตอร์ ก่อนพิจารณาเปลี่ยน"),
        "check_contactor": ("งดให้บริการเครื่องชาร์จ จนกว่าช่างผู้มีคุณสมบัติจะตรวจคอนแทคเตอร์แล้ว"),
        "check_cable": (
            "ก่อนเปิดให้บริการอีกครั้ง ตรวจร่องรอยความเสียหายจากความร้อนที่หัวชาร์จ และตรวจระบบระบายความร้อนของสายชาร์จ"
        ),
        "check_lock": ("ตรวจว่ามอเตอร์ล็อกเคลื่อนที่ได้โดยไม่ติดขัด และสวิตช์ตรวจจับสลักตอบสนองตามปกติ"),
        "check_switch": ("ตัดแยกเครื่องชาร์จจากแหล่งจ่ายไฟอย่างปลอดภัย แล้วให้ช่างตรวจว่าอุปกรณ์ตัดต่อวงจรติดค้างหรือชำรุดหรือไม่"),
        "site_quiet": (
            "ที่ {site} มีเครื่องชาร์จ {devices} เครื่อง และพบรายการชาร์จที่ใช้คำนวณได้ "
            "{orders} รายการ ณ เวลาปิดรอบ ไม่พบข้อขัดข้องค้างแก้ไขหรือเครื่องที่ยังขาดการเชื"
            "่อมต่อ ควรติดตามตามรอบปกติ เพราะข้อมูลยังไม่สนับสนุนให้สั่งอะไหล่"
        ),
        "site_scope": (
            "ที่ {site} สัดส่วนเวลาที่หัวชาร์จพร้อมให้บริการอยู่ที่ {availability} และมีรายการชาร์จที่ใช้คำนวณได้ {orders} รายการ"
        ),
        "site_kit": ("สำหรับการเข้าพื้นที่ครั้งนี้ ควรเตรียมรายการต่อไปนี้ไว้: {parts}"),
    },
    "km": {
        "other_healthy": "ឧបករណ៍សាកដែលនៅសល់ដំណើរការធម្មតា៖ {n}",
        "site_ops_owner": "ក្រុមដែលគួរទទួលបន្ទុក៖ ក្រុមប្រតិបត្តិការស្ថានីយ",
        "archive_desc": "រក្សាទុករបាយការណ៍ពេញលេញ រួមទាំងព័ត៌មានតាមស្ថានីយ និងមូលហេតុនៃការផ្ដល់អាទិភាពដល់ការជួសជុល។",
        "preview_cta": "មើលរបាយការណ៍អន្តរកម្មជាមុន",
        "download_preview_file": "ទាញយករបាយការណ៍ជា {fmt}",
        "repeated_open": " (កំណត់ត្រាដដែលដែលមិនទាន់ដោះស្រាយ៖ {n:,})",
        "title": "របាយការណ៍ស្តីពី ភាពរួចរាល់នៃបណ្តាញសាក",
        "daily": "របាយការណ៍ប្រចាំថ្ងៃ",
        "weekly": "របាយការណ៍ប្រចាំសប្តាហ៍",
        "monthly": "របាយការណ៍ប្រចាំខែ",
        "all_sites": "គ្រប់ស្ថានីយដែលមានសិទ្ធិមើល",
        "selected": "ស្ថានីយដែលបានជ្រើស៖ {n}",
        "selected_scope": "ស្ថានីយដែលបានជ្រើស",
        "report_scope": "វិសាលភាពរបាយការណ៍",
        "partial_window_note": (
            "រយៈពេលនេះមិនទាន់បញ្ចប់ទេ។ គិតត្រឹម {time} រយៈពេលសង្កេតគឺ {duration}។ "
            "ដើម្បីពិនិត្យលទ្ធផលពេញលេញ សូមជ្រើសរយៈពេលដែលបានបញ្ចប់ ឬជ្រើស 7 ឬ 30 ថ្ងៃចុងក្រោយ។"
        ),
        "cutoff": "ទិន្នន័យគិតត្រឹម {time}",
        "range": "ពី {start} ដល់ {end}",
        "page": "ទំព័រ {n}",
        "readonly": "របាយការណ៍សម្រាប់អានប៉ុណ្ណោះ",
        "disclaimer": (
            "របាយការណ៍នេះ ប្រើសម្រាប់ជាជំនួយក្នុងការវិនិច្ឆ័យប៉ុណ្ណោះ។ មិនមានការកែប្រែ "
            "ការបញ្ជាទិញសេវាសាក ការកំណត់ឧបករណ៍ ឬកំណត់ត្រាថែទាំទេ។"
        ),
        "pending": "កំពុងរៀបចំរបាយការណ៍ ស្តីពីភាពរួចរាល់នៃសេវាសាក",
        "success": "បាននាំចេញរបាយការណ៍ដោយជោគជ័យ",
        "failed": "ការនាំចេញរបាយការណ៍បានបរាជ័យ",
        "ch1": "1. លទ្ធផលប្រតិបត្តិការបណ្តាញ និងការងារអាទិភាពនៅទីតាំង",
        "ch2": ("2. ប្រតិបត្តិការតាមស្ថានីយ និងបញ្ហាដែលនៅមិនទាន់ដោះស្រាយ"),
        "ch3": "3. មូលហេតុនៃបញ្ហា និងសញ្ញាព្រមានជាមុន",
        "ch4": "4. ស្ថានភាពទ្រព្យសកម្ម និងភាពជឿទុកចិត្តបាននៃឧបករណ៍សាក",
        "board": "សូចនាករប្រតិបត្តិការ",
        "funnel": "ពីការជូនដំណឹងដំបូង ទៅកាន់បញ្ហាដែលត្រូវដោះស្រាយ",
        "dispatch": "អាទិភាពនៃការបញ្ជូនក្រុមការងារ ទៅកាន់ស្ថានីយ",
        "causes": "ការបែងចែកហេតុការណ៍ តាមមូលហេតុប្រាំមួយក្រុម",
        "warnings": "ឧបករណ៍ដែលត្រូវតាមដាន",
        "slices": "ភាពជឿទុកចិត្តបាន តាមក្រុមឧបករណ៍",
        "samples": "គំរូបញ្ជាទិញសេវាសាក ដែលមានភាពមិនប្រក្រតី",
        "ledger": "បញ្ជីទ្រព្យសកម្ម និងការងារថែទាំជាអាទិភាព",
        "unrecovered": "ការខូចខាតឧបករណ៍ ដែលមិនទាន់ជួសជុល",
        "offline": "ម៉ាស៊ីនសាកដែលនៅតែដាច់ការតភ្ជាប់",
        "idle": "ស្ថានីយដែលគ្មានការបញ្ជាទិញសេវាសាក",
        "none": "គ្មានកំណត់ត្រា ក្នុងអំឡុងពេលរបាយការណ៍នេះទេ។",
        "site": "ស្ថានីយ",
        "device": "ម៉ាស៊ីនសាក",
        "gun": "ក្បាលសាក",
        "priority": "អាទិភាព",
        "reason": "បញ្ហាដែលបានសង្កេតឃើញ",
        "parts": "គ្រឿងបន្លាស់ និងឧបករណ៍ជាង",
        "action": "ការងារដំបូងពេលទៅដល់ស្ថានីយ",
        "metric": "សូចនាករ",
        "value": "លទ្ធផល",
        "stage": "ដំណាក់កាលចម្រាញ់",
        "count": "ចំនួន",
        "category": "មូលហេតុ",
        "orders": "ការបញ្ជាទិញដែលរងផលប៉ះពាល់",
        "share": "ចំណែកនៃហេតុការណ៍",
        "diagnosis": "ការវាយតម្លៃ",
        "time": "ពេលវេលា",
        "duration": "រយៈពេល",
        "code": "កំហូច ឬមូលហេតុនៃការឈប់សាក",
        "dimension": "លក្ខណៈវិនិច្ឆ័យសម្រាប់បែងចែកក្រុម",
        "attribute": "ក្រុម",
        "firmware": "កំណែកម្មវិធីបង្កប់",
        "protocol": "ពិធីសារទំនាក់ទំនង",
        "model": "ម៉ូដែល",
        "brand": "ម៉ាក",
        "unknown": "មិនទាន់បានកត់ត្រា",
        "faults": "ចំនួនលើកដែលមានកំហូច",
        "offline_events": "ចំនួនលើកដែលដាច់ការតភ្ជាប់",
        "order_no": "លេខបញ្ជាទិញ",
        "status": "ស្ថានភាពបញ្ជាទិញ",
        "status2": "កំហូចដែលមិនអាចគ្រប់គ្រងបាន",
        "status3": "ភាពមិនប្រក្រតីដែលបុគ្គលិកបានដោះស្រាយ",
        "status5": "ការឈប់សាកមិនប្រក្រតី ដែលអាចគ្រប់គ្រងបាន",
        "devices": "ម៉ាស៊ីនសាកដែលកំពុងផ្តល់សេវា",
        "guns": "ក្បាលសាកដែលកំពុងផ្តល់សេវា",
        "valid": "ការបញ្ជាទិញដែលមានសុពលភាព",
        "availability": "ភាគរយនៃពេលវេលា ដែលក្បាលសាកអាចផ្តល់សេវា",
        "rate": "ភាគរយនៃការបញ្ជាទិញ ដែលគ្មានកំហូច",
        "raw": "ការបញ្ជាទិញដែលមានភាពមិនប្រក្រតី មុនពេលចម្រាញ់",
        "stripped": "ការបញ្ជាទិញដែលបានដកចេញ ព្រោះជាការឈប់សាកធម្មតា",
        "abnormal": "ការបញ្ជាទិញដែលនៅមានភាពមិនប្រក្រតី ក្រោយពេលចម្រាញ់",
        "clusters": "ក្រុមកំហូចដែលបានបញ្ចូលគ្នា",
        "events": "ហេតុការណ៍មិនប្រក្រតី ដែលនៅសល់ក្រោយពេលចម្រាញ់",
        "seconds": "រយៈពេលសរុបដែលក្បាលសាកមិនអាចផ្តល់សេវា គិតជាវិនាទី",
        "tabs": ("ផ្ទាំងសង្ខេប~មូលហេតុនិងឧបករណ៍~ប្រតិបត្តិការស្ថានីយ~បញ្ហាមិនទាន់ដោះស្រាយ"),
        "raw_faults": "កំណត់ត្រាកំហូច មុនពេលចម្រាញ់",
        "raw_offline": "កំណត់ត្រាដាច់ការតភ្ជាប់ មុនពេលចម្រាញ់",
        "in_window": "ការដាច់ការតភ្ជាប់ ក្នុងអំឡុងពេលរបាយការណ៍",
        "evidence": "ភស្តុតាងគាំទ្រ",
        "model_version": "កំណែច្បាប់គណនា",
        "report_id": "លេខរបាយការណ៍",
        "generated": "ពេលបង្កើតរបាយការណ៍",
        "stop_raw": "មូលហេតុឈប់សាក តាមកំណត់ត្រាដើម",
        "affected_devices": "ម៉ាស៊ីនសាកដែលមានកំហូច",
        "offline_devices": "ម៉ាស៊ីនសាកដែលធ្លាប់ដាច់ការតភ្ជាប់",
        "fault_share": "ភាគរយនៃម៉ាស៊ីនសាក ដែលមានកំហូច",
        "fault_count": "ចំនួនលើកដែលកើតកំហូច",
        "reconnect_count": "ចំនួនលើកដែលភ្ជាប់ឡើងវិញ",
        "banner_edge": (
            "របាយការណ៍នេះផ្អែកលើកំណត់ត្រាប្រតិបត្តិការរបស់ស្ថានីយ។ "
            "សេចក្ដីពន្យល់អំពីកូដកំហូចបង្ហាញថា គួរពិនិត្យអ្វីនៅទីតាំងផ្ទាល់ "
            "ប៉ុន្តែកូដតែមួយមុខមិនអាចបញ្ជាក់មូលហេតុនៃហេតុការណ៍បានទេ។"
        ),
        "banner_clean": (
            "ក្នុងរយៈពេលនេះ គ្មានហេតុការណ៍ណាមួយដែលតម្រូវឱ្យស្រាវជ្រាវស៊ីជម្រៅបន្ថែមទេ។ "
            "តួលេខខាងក្រោមគណនាដោយផ្ទាល់ពីកំណត់ត្រាប្រតិបត្តិការ។"
        ),
        "banner_done": (
            "សូចនាករប្រតិបត្តិការត្រូវបានគណនាពីកំណត់ត្រារបស់ស្ថានីយ។ "
            "ចំពោះករណីដែលមានភស្តុតាងបន្ថែម យើងបានផ្ទៀងផ្ទាត់ភស្តុតាងនោះជាមួយកំណត់ត្រា "
            "ដើម្បីកំណត់ទិសដៅត្រួតពិនិត្យនៅទីតាំងផ្ទាល់។"
        ),
        "banner_other": (
            "ការស្រាវជ្រាវបន្ថែមមិនទាន់បានបញ្ចប់ទេ។ ក្រុមការងារនៅតែអាចប្រើសូចនាករដែលបានវាស់ជ"
            "ាក់ស្ដែង និងការណែនាំសម្រាប់ពិនិត្យកូដកំហូចដែលគេស្គាល់។"
        ),
        "overview1": (
            "ក្នុងរយៈពេលរាយការណ៍ ក្បាលសាកចំនួន {guns} នៅស្ថានីយចំនួន {sites} "
            "បានកត់ត្រាប្រតិបត្តិការសាកដែលត្រូវតាមលក្ខខណ្ឌចំនួន {orders}។ "
            "សមាមាត្រពេលវេលាដែលក្បាលសាកអាចផ្ដល់សេវាបានគឺ {availability}។ តួលេខនេះប្រាប់ថា "
            "ក្បាលសាកអាចប្រើបានយូរប៉ុនណា មិនមែនប្រាប់ថាអ្នកបើកបរបានប្រើវាញឹកញាប់ប៉ុនណាទេ។"
        ),
        "overview2": (
            "សមាមាត្រប្រតិបត្តិការសាកដែលគ្មានកំហូចគឺ {rate}។ "
            "ក្រោយពីដកការបញ្ឈប់ការសាកជាធម្មតាចេញ នៅសល់ប្រតិបត្តិការមិនប្រក្រតីចំនួន "
            "{abnormal}។ បញ្ជីការងារបែងចែកច្បាស់រវាងការដាច់សេវាដែលត្រូវស្ដារភ្លាមៗ "
            "និងបញ្ហាកើតឡើងដដែលៗ ដែលអាចកំណត់ពេលចុះពិនិត្យបាន។"
        ),
        "interpret": (
            "គួរអានអត្រាទាំងពីរផ្ទៀងផ្ទាត់គ្នា។ ក្បាលសាកអាចនៅតែភ្ជាប់បណ្ដាញ "
            "ទោះបីអ្នកបើកបរជាច្រើននាក់ព្យាយាមសាកមិនបានសម្រេចក៏ដោយ។ "
            "តារាងចម្រាញ់ទិន្នន័យបែងចែកការរំខានទាំងនេះពីការឈប់សាកធម្មតា។ "
            "សញ្ញាដកបញ្ជាក់ថាគ្មានភាគបែងសម្រាប់គណនា មិនមែនថាឧបករណ៍ដំណើរការល្អឥតខ្ចោះទេ។"
        ),
        "dispatch_intro": (
            "ដំបូងត្រូវស្ដារសេវានៅកន្លែងដែលនៅតែមានការរំខាន "
            "បន្ទាប់មកចុះពិនិត្យស្ថានីយដែលសាកមិនបានសម្រេច ទោះបីឧបករណ៍នៅភ្ជាប់បណ្ដាញក៏ដោយ។ "
            "សម្រាប់ការចុះពិនិត្យនីមួយៗ តារាងបង្ហាញដាច់ដោយឡែកនូវរោគសញ្ញាដែលបានសង្កេត "
            "សម្ភារៈដែលត្រូវយកទៅ និងចំណុចដែលត្រូវពិនិត្យមុនគេ។"
        ),
        "site_intro": (
            "ស្ថានីយត្រូវបានតម្រៀបតាមកម្រិតផលប៉ះពាល់លើអ្នកបើកបរ។ មុននឹងប្ដូរគ្រឿងបន្លាស់ "
            "សូមផ្ទៀងផ្ទាត់លេខសម្គាល់ឧបករណ៍ និងពេលដែលបានកត់ត្រាហេតុការណ៍លើកដំបូង "
            "ដើម្បីរកឧបករណ៍ដែលរងផលប៉ះពាល់ឱ្យត្រូវ។"
        ),
        "lead0": "ស្ដារសេវាជាអាទិភាព។",
        "lead1": "ពិនិត្យមូលហេតុនៃការរំខានដល់ការសាក។",
        "lead2": "ពិនិត្យកំហូចដែលកើតឡើងដដែលៗ ឬឧបករណ៍ដែលគ្មានអ្នកប្រើ។",
        "lead_ok": "បន្តតាមដានតាមកាលកំណត់។",
        "p2": ("ការជូនដំណឹងកើតឡើងជាបន្តបន្ទាប់ គួរកំណត់ពេលចុះពិនិត្យ មុនពេលបញ្ហាដែលកើតម្ដងម្កាលក្លាយជាការដាច់សេវារយៈពេលយូរ។"),
        "act0": ("ពិនិត្យប្រភពផ្គត់ផ្គង់អគ្គិសនី និងការតភ្ជាប់បណ្ដាញនៅទីតាំងផ្ទាល់ បន្ទាប់មកពិនិត្យគ្រឿងដែលបានបញ្ជាក់ក្នុងកំណត់ត្រាកំហូច។"),
        "act1": ("ផ្ទៀងផ្ទាត់កំណត់ហេតុរបស់ឧបករណ៍សាក ជាមួយកំណត់ត្រាបញ្ឈប់ការសាក រួចសាកល្បងក្បាលសាកក្រោមការត្រួតពិនិត្យរបស់បុគ្គលិក។"),
        "act2": ("ពិនិត្យការជូនដំណឹង និងការភ្ជាប់បណ្ដាញឡើងវិញដែលកើតឡើងដដែលៗលើឧបករណ៍តែមួយ មុននឹងកំណត់ពេលប្ដូរគ្រឿងបន្លាស់។"),
        "act_idle": ("ពិនិត្យផ្លូវចូល ស្លាកសញ្ញាណែនាំ និងការចតយានយន្តលើកន្លែងសាក មុននឹងសន្និដ្ឋានថាការប្រើប្រាស់តិចបណ្ដាលមកពីកំហូច។"),
        "act_ok": ("ប្រៀបធៀបកំណត់ត្រានៃរយៈពេលបន្ទាប់ជាមួយរយៈពេលនេះ ហើយពិនិត្យការរំខានថ្មីដែលកើតឡើង។"),
        "cause_intro": (
            "ហេតុការណ៍នីមួយៗត្រូវបានរាប់តែមួយដង ក្នុងក្រុមមូលហេតុមួយក្នុងចំណោមក្រុមទាំងប្រាំ"
            "មួយខាងក្រោម។ ជួរឈរប្រតិបត្តិការសាកដែលរងផលប៉ះពាល់ "
            "បង្ហាញផលប៉ះពាល់លើអ្នកប្រើដាច់ដោយឡែក មិនមែនជាចំនួនហេតុការណ៍ដែលត្រូវរាប់បន្ថែមទេ។"
        ),
        "cause_comment": (
            "ក្នុងចំណោមហេតុការណ៍ចំនួន {events} មាន {unknown} "
            "ករណីដែលនៅខ្វះភស្តុតាងដើម្បីកំណត់មូលហេតុជាក់លាក់។ សូមប្រៀបធៀបពេលវេលា "
            "និងទីតាំងនៃហេតុការណ៍ដែលពាក់ព័ន្ធ មុននឹងសម្រេចថាត្រូវពិនិត្យឧបករណ៍សាកតែមួយ "
            "ឬប្រព័ន្ធផ្គត់ផ្គង់អគ្គិសនីរួមរបស់ស្ថានីយ។"
        ),
        "no_cause": ("ក្នុងរយៈពេលរាយការណ៍ គ្មានហេតុការណ៍ណាមួយត្រូវបានចាត់ចូលក្នុងក្រុមមូលហេតុនេះទេ។"),
        "warning_comment": (
            "ឧបករណ៍ដែលភ្ជាប់បណ្ដាញឡើងវិញដោយខ្លួនឯង ក៏អាចកំពុងខូចបន្តិចម្ដងៗដែរ។ "
            "ប្រៀបធៀបការជូនដំណឹងដដែលៗរបស់ឧបករណ៍មួយ ជាមួយកំណត់ត្រារបស់ឧបករណ៍នៅជិតខាង។ "
            "ការដាច់ដំណាលគ្នានៅច្រើនឧបករណ៍ តម្រូវឱ្យត្រួតពិនិត្យចំណុចផ្សេងពីកំហូចដែលកើតតែលើក"
            "្បាលសាកមួយ។"
        ),
        "asset_intro": (
            "ប្រៀបធៀបដាច់ដោយឡែកតាមកំណែកម្មវិធីបង្កប់ ពិធីការទំនាក់ទំនង ម៉ូដែល និងម៉ាក។ "
            "ក្រុមធំអាចមានហេតុការណ៍ច្រើនជាង ដោយសារតែមានឧបករណ៍សាកច្រើនជាងប៉ុណ្ណោះ។ "
            "ដូច្នេះគួរមើលសមាមាត្រឧបករណ៍ដែលរងផលប៉ះពាល់ ទន្ទឹមនឹងចំនួនហេតុការណ៍។"
        ),
        "asset_health": (
            "ផ្ដល់អាទិភាពដល់ការពិនិត្យក្រុមដែលមានកំហូចកើតឡើងដដែលៗ "
            "ឬមានហេតុការណ៍ដែលមិនទាន់ដោះស្រាយ។ មុននឹងចាត់ទុកកំណែ ឬម៉ាកណាមួយជាមូលហេតុ "
            "សូមប្រៀបធៀបឧបករណ៍ប្រភេទដូចគ្នា ដែលដំណើរការក្នុងលក្ខខណ្ឌប្រហាក់ប្រហែលគ្នា។"
        ),
        "asset_ledger": (
            "ការខ្វះព័ត៌មានអំពីម៉ូដែល ឬកំណែកម្មវិធីបង្កប់ ធ្វើឱ្យការប្រៀបធៀបមានកម្រិត។ "
            "នៅពេលចុះពិនិត្យលើកក្រោយ សូមផ្ទៀងផ្ទាត់ស្លាកសម្គាល់ឧបករណ៍ជាមួយបញ្ជីទ្រព្យសកម្ម "
            "ហើយកត់ត្រាកំណែដែលដំឡើងជាក់ស្ដែង "
            "ដើម្បីអាចតាមដានហេតុការណ៍នៅពេលក្រោយទៅដល់ក្រុមឧបករណ៍ដែលត្រឹមត្រូវ។"
        ),
        "hardware_fault": (
            "សញ្ញាព្រមានចង្អុលទៅគ្រឿងបង្គុំ របស់ម៉ាស៊ីនសាក ឬក្បាលសាក។ "
            "មុនបញ្ជាទិញគ្រឿងបន្លាស់ ត្រូវពិនិត្យនៅទីតាំង "
            "ដើម្បីកំណត់ថាគ្រឿងណាដែលរងផលប៉ះពាល់។"
        ),
        "single_device_network": (
            "បញ្ហាទំនាក់ទំនង កើតឡើងតែលើម៉ាស៊ីនសាកមួយប៉ុណ្ណោះ។ ត្រូវប្រៀបធៀបប្រវត្តិតភ្ជាប់របស់វា ជាមួយម៉ាស៊ីនផ្សេងទៀត នៅស្ថានីយតែមួយ។"
        ),
        "site_common_cause": (
            "រោគសញ្ញាបង្ហាញថា បញ្ហាអាចកើតពីប្រព័ន្ធរួមរបស់ស្ថានីយ។ ត្រូវពិនិត្យប្រភពផ្គត់ផ្គង់អគ្គិសនីរួម ប្រព័ន្ធតភ្ជាប់ដី និងបណ្តាញជាមុន។"
        ),
        "rated_parameter_mismatch": (
            "លក្ខខណ្ឌប្រតិបត្តិការជាក់ស្តែង អាចខុសពីតម្លៃកំណត់ក្នុងបញ្ជី។ "
            "មុនផ្លាស់ប្តូរការកំណត់ ត្រូវប្រៀបធៀបតម្លៃនៅលើស្លាកម៉ាស៊ីន "
            "ជាមួយតម្លៃទិន្នផលដែលវាស់បាន។"
        ),
        "firmware_or_protocol_batch": (
            "ហេតុការណ៍ទាំងនេះ ហាក់ពាក់ព័ន្ធនឹងក្រុមឧបករណ៍ ដែលប្រើកំណែកម្មវិធីបង្កប់ "
            "ឬពិធីសារដូចគ្នា។ មុនរៀបចំផែនការធ្វើបច្ចុប្បន្នភាព "
            "ត្រូវប្រៀបធៀបជាមួយម៉ាស៊ីនសាកផ្សេងទៀតក្នុងក្រុម។"
        ),
        "insufficient_evidence": (
            "មានកំណត់ត្រាអំពីហេតុការណ៍នេះ ប៉ុន្តែភស្តុតាងនៅមិនទាន់អាចបញ្ជាក់ថា បញ្ហាមកពីរថយន្ត ម៉ាស៊ីនសាក ឬប្រព័ន្ធរបស់ស្ថានីយទេ។"
        ),
        "risk_both": ("កំហូចកើតឡើងញឹកញាប់ ហើយបាត់ទៅវិញដោយខ្លួនឯង រួមជាមួយការភ្ជាប់ឡើងវិញជាញឹកញាប់"),
        "risk_fault": "កំហូចកើតឡើងដដែលៗ ហើយបាត់ទៅវិញដោយខ្លួនឯង",
        "risk_offline": "ដាច់ការតភ្ជាប់ និងភ្ជាប់ឡើងវិញញឹកញាប់",
        "density": (
            "ក្នុងចំណោមការបញ្ជាទិញ {raw} ដែលត្រូវបានសម្គាល់ថាមិនប្រក្រតី "
            "មានការឈប់សាកជាធម្មតា {stops} ដែលត្រូវបានដកចេញ។ ក្នុងស្ថិតិហេតុការណ៍ "
            "មានកំហូចដែលបានបញ្ចូលគ្នាចំនួន {clusters} ក្រុម និងការដាច់ការតភ្ជាប់ចំនួន "
            "{outages} លើក។"
        ),
        "status_edge": ("ការវាយតម្លៃតាមទិន្នន័យក្នុងស្ថានីយ ដោយមិនកែប្រែទិន្នន័យ"),
        "status_done": "បានផ្ទៀងផ្ទាត់ភស្តុតាង ពីប្រភពផ្សេងៗ",
        "status_clean": "គ្មានភាពមិនប្រក្រតី ដែលត្រូវការស្រាវជ្រាវបន្ថែម",
        "status_model": "មិនអាចស្រាវជ្រាវបន្ថែមបានទេ",
        "status_budget": "ការស្រាវជ្រាវបន្ថែម មិនទាន់បានបញ្ចប់",
        "case_fault": (
            "នៅម៉ោង {time} ឧបករណ៍សាក {device} បានរាយការណ៍កំហូច «{fault}»។ "
            "នៅពេលបិទបញ្ជីសម្រាប់របាយការណ៍ កំហូចនេះនៅមិនទាន់បានដោះស្រាយទេ។"
        ),
        "case_p1": (
            "ក្នុងចំណោមប្រតិបត្តិការសាកចំនួន {orders} នៅស្ថានីយនេះ មាន {abnormal} "
            "ប្រតិបត្តិការដែលបានបញ្ចប់ខុសប្រក្រតី ទោះបីក្បាលសាកអាចផ្ដល់សេវាបានក្នុងអំឡុង "
            "{availability} នៃរយៈពេលរាយការណ៍ក៏ដោយ។"
        ),
        "batch_finding": (
            "ម៉ូដែលដែលមានឧបករណ៍កំពុងប្រើច្រើនជាងគេគឺ {model} ដែលមានឧបករណ៍សាកចំនួន "
            "{devices}។ ក្នុងនោះ ឧបករណ៍ចំនួន {affected} បានរាយការណ៍កំហូច ដែលស្មើនឹង "
            "{share}។ នេះជាសមាមាត្រនៃចំនួនឧបករណ៍សាក មិនមែនចំនួនប្រតិបត្តិការសាកទេ។"
        ),
        "ledger_clean": (
            "ព័ត៌មានអំពីម៉ូដែល ម៉ាក ពិធីការទំនាក់ទំនង និងកម្មវិធីបង្កប់ ត្រូវបានបំពេញគ្រប់ "
            "ហើយគ្មានឈ្មោះពិធីការណាដែលត្រូវបានបញ្ចូលជាម៉ាកទេ។ ក្រោយការថែទាំនីមួយៗ "
            "សូមកត់ការផ្លាស់ប្ដូរក្នុងបញ្ជីទ្រព្យសកម្ម "
            "ដើម្បីឱ្យការប្រៀបធៀបនៅពេលក្រោយនៅតែមានន័យ។"
        ),
        "no_assets": (
            "ក្នុងអំឡុងពេលនេះ គ្មានកំណត់ត្រាអំពីក្បាលសាកដែលកំពុងដាក់ឱ្យប្រើប្រាស់ទេ។ "
            "ដោយគ្មានរយៈពេលយោងសម្រាប់ការគណនា យើងមិនអាចវាយតម្លៃភាពត្រៀមផ្ដល់សេវាបានទេ។ "
            "ដំបូងសូមពិនិត្យថាស្ថានីយដែលបានជ្រើសរើស មាននៅក្នុងបញ្ជីទ្រព្យសកម្មដែរឬទេ។"
        ),
        "no_orders": (
            "ក្នុងរយៈពេលនេះ គ្មានប្រតិបត្តិការសាកដែលត្រូវតាមលក្ខខណ្ឌទេ។ "
            "បើគ្មានប្រតិបត្តិការសាក គេមិនអាចគណនាសមាមាត្រនៃការសាកដែលគ្មានកំហូចបានទេ "
            "ហើយក៏មិនមានន័យថាអ្នកប្រើអាចសាកបានជោគជ័យដែរ។"
        ),
        "dispatch_counts": (
            "មានស្ថានីយចំនួន {p0} ដែលត្រូវជួសជុលជាបន្ទាន់ និង {p1} "
            "ស្ថានីយដែលត្រូវពិនិត្យដំណើរការសាករបស់អ្នកប្រើ។ ស្ថានីយចំនួន {p2} "
            "ផ្សេងទៀតស្ថិតក្នុងផែនការតាមដាន ក្នុងនោះមាន {idle} "
            "ស្ថានីយដែលគ្មានប្រតិបត្តិការសាក។"
        ),
        "warning_high": (
            "នៅលើឧបករណ៍នេះ មានហេតុការណ៍ដែលបានកត់ត្រាយ៉ាងតិច 50។ មុនពេលចុះពិនិត្យលើកក្រោយ "
            "គួរពិនិត្យលំដាប់ពេលវេលានៃហេតុការណ៍ទាំងនោះជាអាទិភាព។"
        ),
        "site_id": "លេខសម្គាល់ស្ថានីយ",
        "device_id": "លេខសម្គាល់ម៉ាស៊ីនសាក",
        "gun_id": "លេខសម្គាល់ក្បាលសាក",
        "period_start": "ពេលចាប់ផ្តើមរយៈពេលរបាយការណ៍",
        "period_end": "ពេលបញ្ចប់រយៈពេលរបាយការណ៍ (មិនរាប់បញ្ចូលពេលនេះ)",
        "as_of": "ទិន្នន័យគិតត្រឹម",
        "site_count": "ចំនួនស្ថានីយក្នុងវិសាលភាពរបាយការណ៍",
        "ai_status": "ស្ថានភាពនៃការស្រាវជ្រាវ",
        "report_info": "ព័ត៌មានរបាយការណ៍",
        "summary": "សេចក្តីសង្ខេបសម្រាប់ថ្នាក់ដឹកនាំ",
        "note": "កំណត់សម្គាល់",
        "open_items": "កំហូច និងការដាច់ការតភ្ជាប់ ដែលនៅមិនទាន់ដោះស្រាយ",
        "elapsed": "រយៈពេលដែលមិនអាចទាក់ទងបាន (វិនាទី)",
        "spec": "លក្ខណៈបច្ចេកទេសឧបករណ៍",
        "stop_code": "មូលហេតុឈប់សាកតាមចំណាត់ថ្នាក់ស្តង់ដារ",
        "indicators": "របៀបអានសូចនាករ",
        "followup": "ការងារអាទិភាព សម្រាប់រយៈពេលបន្ទាប់",
        "mode": "វិធីសាស្ត្រវាយតម្លៃ",
        "limitation": "ដែនកំណត់នៃការស្រាវជ្រាវ",
        "interpretation": "ការបកស្រាយលទ្ធផល",
        "card_impact": (
            "នៅមានកំហូចផ្នែករឹង {faults} ករណី ដែលមិនទាន់ជួសជុល និងម៉ាស៊ីនសាក {offline} "
            "គ្រឿង ដែលនៅមិនទាន់ភ្ជាប់ឡើងវិញ។ ត្រូវដោះស្រាយបញ្ហានៅស្ថានីយទាំងនេះជាមុន "
            "សឹមវាយតម្លៃថាការសាកបានបញ្ចប់ដោយជោគជ័យកម្រិតណា។"
        ),
        "budget": (
            "ការប្រមូលភស្តុតាងបានដល់កំណត់ហើយ។ សូមប្រើតែភស្តុតាងដែលមាន រួចផ្តល់វត្ថុ JSON "
            "ត្រឹមត្រូវតែមួយ ដោយមិនហៅឧបករណ៍ ឬបន្ថែមសេចក្ដីពន្យល់។ ករណីដែលខ្វះភស្តុតាង "
            "សូមចាត់ក្នុងក្រុម insufficient_evidence។"
        ),
        "scope_empty": (
            "គ្មានស្ថានីយណាមួយ ដែលអ្នកមានសិទ្ធិមើល ក្នុងវិសាលភាពដែលបានស្នើសុំទេ។ ដូច្នេះ "
            "របាយការណ៍នេះមិនអាចវាយតម្លៃ ភាពរួចរាល់នៃឧបករណ៍ ឬលទ្ធផលនៃការសាកបានទេ។"
        ),
        "file_prefix": "របាយការណ៍ស្តីពី ភាពរួចរាល់នៃបណ្តាញសាក",
        "offline_fact": ("ម៉ាស៊ីនសាក {device} បានដាច់ការតភ្ជាប់តាំងពី {time}។ ការដាច់នេះ មានរយៈពេល {duration}។"),
        "warning_fact": (
            "ម៉ាស៊ីនសាក {device} បានរាយការណ៍សញ្ញាព្រមានម្តងហើយម្តងទៀត៖ កំហូច {faults} លើក និងការភ្ជាប់ឡើងវិញ {resets} លើក។"
        ),
        "idle_fact": ("ក្បាលសាកអាចផ្តល់សេវាពេញមួយរយៈពេលរបាយការណ៍ ប៉ុន្តែមិនមានកំណត់ត្រា នៃការបញ្ជាទិញដែលមានសុពលភាពទេ។"),
        "tool_meter": ("ឧបករណ៍វាស់ពហុមុខងារ និងកំណត់ហេតុសញ្ញាព្រមានរបស់ស្ថានីយ"),
        "tool_connector": ("សំណុំសម្អាតក្បាលសាក រួមទាំងគន្លឹះ និងម្ជុលទំនាក់ទំនងបម្រុង"),
        "tool_log": "កំណត់ហេតុត្រួតពិនិត្យ និងឧបករណ៍វាស់ពហុមុខងារ",
        "part_rectifier": ("ម៉ូឌុលបម្លែងចរន្តឆ្លាស់ទៅចរន្តជាប់ ដែលត្រូវនឹងម៉ូដែលដើម"),
        "part_meter": "កុងទ័រថាមពលអគ្គិសនី ដែលត្រូវនឹងឧបករណ៍",
        "part_contactor": "កុងតាក់ទ័រចរន្តជាប់ ដែលត្រូវនឹងម៉ូដែលដើម",
        "part_cable": "សំណុំខ្សែសាក ដែលត្រូវនឹងឧបករណ៍",
        "part_lock": "សោបម្រុងសម្រាប់ក្បាលសាក ឬសំណុំក្បាលសាក",
        "part_switch": "កុងតាក់កម្លាំង ឬកុងតាក់ទ័រ ដែលត្រូវនឹងម៉ូដែលដើម",
        "check_rectifier": (
            "មុនសម្រេចថាត្រូវប្តូរម៉ូឌុលឬអត់ សូមឱ្យអ្នកបច្ចេកទេសដែលមានជំនាញ ពិនិត្យចរន្តឆ្លាស់ចូល ឧបករណ៍កាត់សៀគ្វី និងការទាក់ទងជាមួយម៉ូឌុល។"
        ),
        "check_meter": ("មុនពេលប្តូរកុងទ័រ សូមពិនិត្យខ្សែតភ្ជាប់ និងទំនាក់ទំនងទិន្នន័យរបស់វា។"),
        "check_contactor": ("សូមផ្អាកការប្រើប្រាស់ម៉ាស៊ីនសាក រហូតដល់អ្នកបច្ចេកទេសដែលមានជំនាញ បានពិនិត្យកុងតាក់ទ័ររួច។"),
        "check_cable": ("មុនបើកឱ្យប្រើវិញ សូមពិនិត្យរកស្នាមខូចខាតដោយកម្ដៅលើក្បាលសាក និងពិនិត្យប្រព័ន្ធបញ្ចុះកម្ដៅខ្សែសាក។"),
        "check_lock": ("សូមពិនិត្យថា ម៉ូទ័រចាក់សោអាចធ្វើចលនាបានដោយមិនជាប់គាំង និងកុងតាក់គន្លឹះសោឆ្លើយតបត្រឹមត្រូវឬអត់។"),
        "check_switch": (
            "សូមផ្តាច់ម៉ាស៊ីនសាកចេញពីប្រភពអគ្គិសនីដោយសុវត្ថិភាព ហើយឱ្យអ្នកជំនាញពិនិត្យឧបករណ៍បិទបើក រកការជាប់គាំង ឬការខូចខាត។"
        ),
        "site_quiet": (
            "នៅ {site} មានម៉ាស៊ីនសាក {devices} គ្រឿង និងការបញ្ជាទិញមានសុពលភាព {orders}។ "
            "នៅពេលបិទរបាយការណ៍ មិនមានកំហូចដែលមិនទាន់ជួសជុល ឬការដាច់ការតភ្ជាប់ជាប់រហូតទេ។ "
            "គួរបន្តតាមដានជាប្រចាំ ព្រោះកំណត់ត្រាមិនបង្ហាញថា "
            "ចាំបាច់ត្រូវបញ្ជាទិញគ្រឿងបន្លាស់ទេ។"
        ),
        "site_scope": (
            "នៅ {site} អត្រាពេលវេលាដែលក្បាលសាកអាចផ្តល់សេវាគឺ {availability} ហើយមានការបញ្ជាទិញដែលមានសុពលភាព {orders}។"
        ),
        "site_kit": ("ពេលរៀបចំការចុះពិនិត្យនៅស្ថានីយ សូមគិតគូរពីសម្ភារៈខាងក្រោម៖ {parts}។"),
    },
}

_LEDGER_KEYS = {
    "报告编号": "report_id",
    "请求开始": "period_start",
    "请求结束（不含）": "period_end",
    "统计截至": "as_of",
    "统计范围": "report_scope",
    "场站数": "site_count",
    "AI归因状态": "ai_status",
    "统计规则版本": "model_version",
    "生成时间": "generated",
    "状态提示": "mode",
    "降级原因": "limitation",
    "一、整体运营大盘与行动分级（运营概览）": "ch1",
    "报告信息": "report_info",
    "内容": "value",
    "本期运营全景": "ch1",
    "说明": "note",
    "周期摘要": "summary",
    "不可用枪秒": "seconds",
    "待处置故障与离线项": "open_items",
    "指标看板": "board",
    "指标": "metric",
    "结果": "value",
    "去噪漏斗": "funnel",
    "环节": "stage",
    "数量": "count",
    "经营指标解读": "indicators",
    "本期紧急派单分级清单": "dispatch",
    "优先级": "priority",
    "场站": "site",
    "原因": "reason",
    "备件提示": "parts",
    "现场行动": "action",
    "二、重点异常场站运维实况（场站运营明细）": "ch2",
    "派单级别": "priority",
    "有效订单": "valid",
    "有效异常单": "abnormal",
    "时间可用率": "availability",
    "无故障订单率": "rate",
    "运营桩数": "devices",
    "运营枪数": "guns",
    "场站一分钟诊断": "diagnosis",
    "未恢复硬件故障": "unrecovered",
    "桩号": "device",
    "枪号": "gun",
    "故障名称与原代码": "code",
    "发生时间": "time",
    "分类": "category",
    "诊断与实操建议": "action",
    "持续离线设备": "offline",
    "规格": "spec",
    "协议": "protocol",
    "离线时间": "time",
    "失联秒数": "elapsed",
    "失联时长": "duration",
    "三、深度诊断：根因分布与亚健康预警": "ch3",
    "类别": "category",
    "事件数": "count",
    "波及异常单": "orders",
    "事件占比": "share",
    "证据链": "evidence",
    "异常订单样本": "samples",
    "订单号": "order_no",
    "停机原因（原记录）": "stop_raw",
    "停机码译名": "stop_code",
    "亚健康设备预警": "warnings",
    "异常表现": "reason",
    "故障触发": "fault_count",
    "离线重连": "reconnect_count",
    "高频故障": "code",
    "预防建议": "action",
    "四、设备资产质量与批次稳定性复盘": "ch4",
    "维度": "dimension",
    "属性": "attribute",
    "运营桩": "devices",
    "故障桩": "affected_devices",
    "离线桩": "offline_devices",
    "故障次数": "faults",
    "未恢复": "unrecovered",
    "离线次数": "offline_events",
    "故障桩占比": "fault_share",
    "台账健康度与治理建议": "ledger",
    "稳定性观察": "slices",
    "下一周期优先建议": "followup",
    "设备时间可用率": "availability",
    "真实无故障订单率": "rate",
    "有效订单数": "valid",
    "枪口累计不可用时长": "duration",
    "分母状态": "note",
    "原始异常单": "raw",
    "异常订单状态分布": "status",
    "原始故障记录": "raw_faults",
    "原始离线记录": "raw_offline",
    "剥离业务停机单": "stripped",
    "折叠故障簇": "clusters",
    "窗内离线事件": "in_window",
    "有效异常事件": "events",
    "AI 归因状态": "ai_status",
    "场站 ID": "site_id",
    "桩 ID": "device_id",
    "枪 ID": "gun_id",
    "设备 ID": "device_id",
}


def ledger_label(label, language):
    return label if language == DEFAULT_LANGUAGE else report_copy(language)[_LEDGER_KEYS[label]]


def report_copy(language=DEFAULT_LANGUAGE):
    tag = effective_language(language)
    if tag not in REPORT_COPY:
        raise KeyError(tag)
    return localized_pack(REPORT_COPY, tag)


def open_fault_suffix(row, language=DEFAULT_LANGUAGE):
    count = as_integer(row.get("open_record_count")) or 1
    return report_copy(language)["repeated_open"].format(n=count) if count > 1 else ""


def report_language(result, language, *, fallback=DEFAULT_LANGUAGE):
    meta = ((result.get("sections") or {}).get("overview") or {}).get("meta") or {}
    return effective_language(language or meta.get("language") or result.get("language") or fallback)


def report_timezone(result, timezone=None) -> str:
    meta = ((result or {}).get("sections") or {}).get("overview") or {}
    meta = meta.get("meta") or {}
    return resolve_display_timezone(timezone or meta.get("timezone") or (result or {}).get("timezone"))


def _display_datetime(value, timezone=DEFAULT_DISPLAY_TIMEZONE):
    dt = as_datetime(value)
    return dt.astimezone(display_zone(timezone)) if dt is not None else None


def _format_display_range(
    window_start, window_end, language=DEFAULT_LANGUAGE, timezone=DEFAULT_DISPLAY_TIMEZONE
) -> str:
    start_dt, end_dt = _display_datetime(window_start, timezone), _display_datetime(window_end, timezone)
    if start_dt is None or end_dt is None:
        return "—"
    start_date, end_date = start_dt.date(), end_dt.date()
    if (
        end_dt > start_dt
        and (end_dt.hour, end_dt.minute, end_dt.second, end_dt.microsecond) == (0, 0, 0, 0)
        and end_date > start_date
    ):
        end_date = end_date - timedelta(days=1)
    if language == DEFAULT_LANGUAGE:
        return f"{start_date:%Y-%m-%d} 至 {end_date:%Y-%m-%d}"
    return report_copy(language)["range"].format(start=f"{start_date:%Y-%m-%d}", end=f"{end_date:%Y-%m-%d}")


def _format_display_datetime(value, timezone=DEFAULT_DISPLAY_TIMEZONE):
    dt = _display_datetime(value, timezone)
    return f"{dt:%Y-%m-%d %H:%M}" if dt else "—"


def _finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _format_compact_duration(seconds, language=DEFAULT_LANGUAGE):
    value = _finite_number(seconds)
    if value is None or value < 0:
        return "—"
    if language != DEFAULT_LANGUAGE:
        return format_duration_human(value, language=language)
    if value >= 86400:
        return f"约 {value / 86400:.1f} 天"
    if value >= 3600:
        return f"约 {value / 3600:.1f} 小时"
    if value >= 60:
        return f"约 {value / 60:.0f} 分钟"
    return f"{int(value)} 秒"


def _format_status_breakdown(counts, language=DEFAULT_LANGUAGE):
    if not counts:
        return "—"
    labels = {str(code): ORDER_STATUS[code] for code in (2, 3, 5)}
    if language != DEFAULT_LANGUAGE:
        c = report_copy(language)
        return " / ".join(
            f"{c.get('status' + str(k), c['status'] + ' ' + str(k))} {v}" for k, v in counts.items()
        )
    counts = {str(k): v for k, v in counts.items()}
    return " / ".join(
        f"{labels.get(k, f'状态{k}')} {counts[k]}" for k in dict.fromkeys([*labels, *counts]) if k in counts
    )
