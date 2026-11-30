"""周期可用报告：在已授权资产集合上核算枪秒、订单和未恢复事件。"""

from collections import Counter, defaultdict
from datetime import UTC, timedelta

from aiops_diagnostics.common.scalar_rules import as_integer, format_stored_time
from aiops_diagnostics.operator.device_offline import instant, merged

RULE_VERSION = "periodic-availability-v1"
_BUSINESS_STOPS = (
    "余额不足",
    "用户手动停止",
    "用户主动停止",
    "APP 远程停止",
    "充满自停",
    "充满自动停止",
    "正常停止",
    "正常结束",
    "拔枪停止",
    "达到设定",
)
_FAULT_FIELDS = (
    "device_id",
    "device_code",
    "child_device_id",
    "child_device_code",
    "site_id",
    "error_code",
    "error_reason",
    "firmware_version",
)
_ORDER_TYPE = {0: "four_wheel", 1: "two_wheel"}
_ASSET_TYPE = {1: "four_wheel", 2: "two_wheel"}
_JITTER_GAP_SECONDS = 300


def _clusters(rows):
    groups = defaultdict(list)
    for row, began, recovered in rows:
        key = tuple(str(row.get(k)) for k in ("device_id", "child_device_id", "error_code"))
        groups[key].append((began, row, recovered))
    result = []
    for key in sorted(groups):
        last = None
        for began, row, recovered in sorted(groups[key], key=lambda item: (item[0], str(item[1].get("id")))):
            if last is None or began - last > timedelta(seconds=_JITTER_GAP_SECONDS):
                cluster = {k: row.get(k) for k in _FAULT_FIELDS}
                cluster.update(
                    first_fault_time=format_stored_time(began), trigger_count=0, all_recovered=True
                )
                result.append(cluster)
            cluster["last_fault_time"] = format_stored_time(began)
            cluster["trigger_count"] += 1
            cluster["all_recovered"] &= recovered
            last = began
    return result


def _rates(guns, seconds, unavailable, orders, abnormal):
    return {
        "total_operational_guns": guns,
        "unavailable_gun_seconds": unavailable,
        "device_time_availability": round(1 - unavailable / (guns * seconds), 6) if guns else None,
        "reason_code": None if guns else "NO_OPERATIONAL_GUNS",
        "total_valid_orders": orders,
        "effective_abnormal_orders": abnormal,
        "true_fault_free_order_rate": round(1 - abnormal / orders, 6) if orders else None,
    }


def _site(site_id, inputs, start, end):
    assets, orders, faults, offline = inputs
    name = next((r["site_name"] for rows in inputs for r in rows if r.get("site_name")), None)
    guns = defaultdict(set)
    asset_types = {}
    for row in assets:
        if row.get("child_device_id") is not None:
            device, child = str(row["device_id"]), str(row["child_device_id"])
            guns[device].add(child)
            asset_types[(device, child)] = _ASSET_TYPE.get(as_integer(row.get("type")), "unknown")

    order_types = Counter()
    breakdown = Counter({"2": 0, "3": 0, "5": 0})
    stripped = 0
    for row in orders:
        n = int(row.get("order_count", 1))
        order_types[_ORDER_TYPE.get(as_integer(row.get("type")), "unknown")] += n
        status = as_integer(row.get("status"))
        if status in (2, 3, 5):
            breakdown[str(status)] += n
            if as_integer(row.get("balance_insufficient_stop")) == 1 or any(
                stop in (row.get("stopped_reason_content") or "") for stop in _BUSINESS_STOPS
            ):
                stripped += n

    intervals = defaultdict(list)
    open_devices = {}
    open_faults = []
    triggers = []
    for is_fault, rows in ((True, faults), (False, offline)):
        for row in rows:
            device = str(row["device_id"])
            began = instant(row["fault_time" if is_fault else "offline_time"], UTC)
            recovered = instant(row["recover_time"], UTC)
            if began is None:
                raise ValueError("缺少故障或离线起始时间")
            if began > end or (recovered is not None and recovered <= start):
                continue
            low, high = max(start, began), min(end, recovered or end)
            if low < high:
                child = str(row.get("child_device_id"))
                affected = ({child} & guns[device]) if is_fault else guns[device]
                for gun in affected:
                    intervals[(device, gun)].append((low, high))
            if is_fault:
                if start <= began < end:
                    triggers.append((row, began, recovered is not None and recovered <= end))
                if recovered is None:
                    open_faults.append(
                        {
                            **{k: row.get(k) for k in _FAULT_FIELDS},
                            "fault_time": format_stored_time(began),
                        }
                    )
            elif recovered is None:
                # 同桩多条未闭合记录共享截止时刻，累计失联从最早起点计算。
                if device not in open_devices or began < open_devices[device][0]:
                    open_devices[device] = (began, row.get("device_code"))
    unavailable = sum((b - a).total_seconds() for spans in intervals.values() for a, b in merged(spans))
    raw = sum(breakdown.values())
    return {
        "site_id": site_id,
        "site_name": name,
        **_rates(
            len(asset_types),
            (end - start).total_seconds(),
            unavailable,
            sum(order_types.values()),
            raw - stripped,
        ),
        "noise_funnel": {
            "status_breakdown": dict(breakdown),
            "raw_abnormal_orders": raw,
            "stripped_business_stops": stripped,
        },
        "orders_by_vehicle_type": dict(order_types),
        "guns_by_vehicle_type": dict(Counter(asset_types.values())),
        "fault_clusters": _clusters(triggers),
        "unrecovered_hardware_faults": sorted(
            open_faults, key=lambda r: (str(r["device_id"]), r["fault_time"], str(r["error_code"]))
        ),
        "continuously_offline_devices": [
            {
                "device_id": device,
                "device_code": code,
                "offline_time": format_stored_time(began),
                "offline_seconds": (end - began).total_seconds(),
            }
            for device, (began, code) in sorted(open_devices.items())
        ],
    }


def build_report(*, assets, orders, faults, offline, window_start, window_end, period_type):
    """订单由读面按半开窗选取；跨窗故障和离线可计枪秒，但不冒充本期新触发。"""
    start, end = window_start.astimezone(UTC), window_end.astimezone(UTC)
    seconds = (end - start).total_seconds()
    if seconds <= 0:
        raise ValueError("时间窗必须为正")
    grouped = defaultdict(lambda: ([], [], [], []))
    for index, rows in enumerate((assets, orders, faults, offline)):
        for row in rows:
            grouped[str(row["site_id"])][index].append(row)
    sites = [_site(site_id, inputs, start, end) for site_id, inputs in grouped.items()]
    sites.sort(key=lambda s: (-s["effective_abnormal_orders"], s["site_id"]))
    totals = Counter()
    breakdown = Counter({"2": 0, "3": 0, "5": 0})
    for site in sites:
        for k in (
            "total_operational_guns",
            "unavailable_gun_seconds",
            "total_valid_orders",
            "effective_abnormal_orders",
        ):
            totals[k] += site[k]
        breakdown.update(site["noise_funnel"]["status_breakdown"])
    raw = sum(breakdown.values())
    return {
        "phase": "phase1a_deterministic_baseline",
        "ai_diagnosis_status": "pending_phase1b",
        "rule_version": RULE_VERSION,
        "period_type": period_type,
        "window_seconds": seconds,
        "window_start": format_stored_time(start),
        "window_end": format_stored_time(end),
        **_rates(
            totals["total_operational_guns"],
            seconds,
            totals["unavailable_gun_seconds"],
            totals["total_valid_orders"],
            totals["effective_abnormal_orders"],
        ),
        "noise_funnel": {
            "status_breakdown": dict(breakdown),
            "raw_abnormal_orders": raw,
            "stripped_business_stops": raw - totals["effective_abnormal_orders"],
        },
        "sites": sites,
    }
