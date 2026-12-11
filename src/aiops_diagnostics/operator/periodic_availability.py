"""周期可用报告：在已授权资产集合上核算枪秒、订单和未恢复事件。"""

import json
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from aiops_diagnostics.common.redaction import (
    CREDENTIAL_ASSIGNMENT,
    OPENAI_STYLE_KEY,
    PHONE_NUMBER,
    SENSITIVE_KEY,
    redact_text,
)
from aiops_diagnostics.common.scalar_rules import as_datetime, as_integer, format_stored_time
from aiops_diagnostics.data.periodic_availability_source import REGION_CODE_FIELDS, TEXT_CHARS
from aiops_diagnostics.identity.order_identity import is_order_identifier
from aiops_diagnostics.operator.device_offline import instant, merged
from aiops_diagnostics.operator.periodic_fault_dictionary import DEFAULT_FAULT_DICTIONARY

RULE_VERSION = "periodic-availability-v1"
_BUSINESS_STOPS = (
    "余额不足",
    "用户手动停止",
    "用户主动停止",
    "APP远程停止",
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


_DIMS = ("firmware_version", "protocol", "device_type_name", "pile_brand")
_MODEL = ("device_type_name", "pile_brand", "pile_type", "child_device_num")
_SAMPLE = (
    "order_no",
    "site_id",
    "device_id",
    "child_device_id",
    "status",
    "created_time",
    "stopped_reason_code",
    "stopped_reason_content",
    "error_info",
)


PERIODIC_ID_FIELDS = frozenset(
    {
        "site_id",
        "device_id",
        "device_code",
        "child_device_id",
        "child_device_code",
        "order_no",
        "transaction_id",
        "device_type_id",
        "event_id",
        "tenant_id",
        "cluster_id",
        "fault_id",
    }
)
_SECRET = re.compile(
    r"(?<!\w)"
    r"(?:gh[pousr]_\w{8,}|github_pat_\w{8,}|AKIA[A-Z\d]{16}|AIza[\w-]{20,}|eyJ[\w-]{4,}\.[\w.-]+)"
    r"(?!\w)",
    re.ASCII,
)
_URL = re.compile(r"""https?://[^\s<>"']+""", re.I)


def clean_periodic_text(value: str, *, key="", preserve=()) -> str:
    """只保真具名标识或正文中完整出现的已知标识；赋值、网址及手机号仍须脱敏。"""
    text = OPENAI_STYLE_KEY.sub("REDACTED", _SECRET.sub("REDACTED", _URL.sub("[URL_REDACTED]", value)))
    if (
        key in PERIODIC_ID_FIELDS
        and is_order_identifier(text)
        and not (PHONE_NUMBER.fullmatch(text) or CREDENTIAL_ASSIGNMENT.search(text))
    ):
        return text
    if not preserve:
        return redact_text(text)
    candidates = sorted(
        {
            token
            for raw in preserve
            if isinstance(raw, str)
            and (token := raw)
            and token in text
            and not (PHONE_NUMBER.fullmatch(token) or CREDENTIAL_ASSIGNMENT.search(token))
            and redact_text(token) != token
        },
        key=len,
        reverse=True,
    )
    if not candidates:
        return redact_text(text)
    # 仅按 ASCII 字母数字边界遮住已知编号再跑整段脱敏，token=订单号 或 Bearer 订单号 仍由上层凭据规则抹去。
    prefix = "PERIODICIDPLACEHOLDER"
    while prefix in text:
        prefix += "X"
    saved = {}
    pattern = re.compile(
        r"(?<![^\W_])(?:" + "|".join(re.escape(token) for token in candidates) + r")(?![^\W_])",
        re.ASCII,
    )

    def mask(match):
        token = match[0]
        placeholder = f"{prefix}{len(saved)}END"
        saved[placeholder] = token
        return placeholder

    clean = redact_text(pattern.sub(mask, text))
    if not saved:
        return clean
    return re.sub(prefix + r"\d+END", lambda m: saved[m[0]], clean)


def clean_periodic_data(value, *, preserve=(), max_string_length=TEXT_CHARS, key=""):
    if isinstance(value, dict):
        return {
            k: "REDACTED"
            if SENSITIVE_KEY.search(str(k))
            else clean_periodic_data(v, key=k, preserve=preserve, max_string_length=max_string_length)
            for k, v in value.items()
        }
    if isinstance(value, (tuple, list)):
        item_key = "child_device_code" if key == "child_device_codes" else ""
        return [
            clean_periodic_data(v, key=item_key, preserve=preserve, max_string_length=max_string_length)
            for v in value
        ]
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8", errors="replace")
    if isinstance(value, str) or (key in PERIODIC_ID_FIELDS and PHONE_NUMBER.fullmatch(str(value))):
        return clean_periodic_text(str(value), key=key, preserve=preserve)[:max_string_length]
    return value


def _sample_key(row):
    reason = str(row.get("stopped_reason_content") or "").strip()
    return (reason not in ("", "未知", "其他", "异常", "未知原因"), str(row.get("order_no")))


def _sample(row):
    preserve = tuple(
        str(row[k])
        for k in ("order_no", "site_id", "device_id", "child_device_id")
        if row.get(k) not in (None, "")
    )
    result = {}
    for key in _SAMPLE:
        value = row.get(key)
        if isinstance(value, datetime):
            value = format_stored_time(value)
        if (
            key in ("error_info", "stopped_reason_content")
            and isinstance(value, str)
            and value.lstrip().startswith(('{"', "[{"))
        ):
            try:
                payload = json.loads(value)
            except (ValueError, RecursionError):
                pass
            else:
                value = json.dumps(clean_periodic_data(payload, preserve=preserve), ensure_ascii=False)
        result[key] = value
    return clean_periodic_data(result, preserve=preserve)


def merge_open_fault(inventory, row):
    """按物理故障键累加未闭合行；已聚合的冻结报告可再次投影，不改变原记录。"""
    device_id = "" if row.get("device_id") is None else str(row.get("device_id"))
    child_id = "" if row.get("child_device_id") is None else str(row.get("child_device_id"))
    code = "" if row.get("error_code") is None else str(row.get("error_code")).strip()
    reason = "" if row.get("error_reason") is None else str(row.get("error_reason")).strip()
    key = (device_id, child_id, code or reason)
    count = max(1, as_integer(row.get("open_record_count")) or 1)
    if key not in inventory:
        inventory[key] = dict(row, open_record_count=count)
        return
    current = inventory[key]
    current["open_record_count"] += count
    for field, choose in (("latest_fault_time", max), ("fault_time", min)):
        times = [as_datetime(r.get(field) or r.get("fault_time")) for r in (current, row)]
        if valid := [t for t in times if t is not None]:
            current[field] = format_stored_time(choose(valid))
    for field in ("device_code", "child_device_code", "error_reason", "firmware_version", "site_name"):
        if not current.get(field) and row.get(field):
            current[field] = row[field]


def _site(site_id, inputs, start, end, historical_cutoff):
    assets, orders, faults, offline = inputs
    name = next((r["site_name"] for rows in inputs for r in rows if r.get("site_name")), None)
    guns = defaultdict(set)
    asset_types = {}
    for row in assets:
        if row.get("child_device_id") is not None:
            device, child = str(row["device_id"]), str(row["child_device_id"])
            guns[device].add(child)
            asset_types[(device, child)] = _ASSET_TYPE.get(as_integer(row.get("type")), "unknown")

    # 离线记录补齐未纳入运营资产的设备；同设备优先采用当前资产台账。
    device_protocols = {
        str(row["device_id"]): str(row["protocol"])
        for rows in (offline, assets)
        for row in rows
        if row.get("protocol")
    }
    stop_codes = Counter()
    order_types = Counter()
    breakdown = Counter({"2": 0, "3": 0, "5": 0})
    stripped = 0
    samples = []
    by_device = Counter()
    for row in orders:
        if row.get("created_time") and not start <= instant(row["created_time"], UTC) < end:
            continue
        n = int(row.get("order_count", 1))
        order_types[_ORDER_TYPE.get(as_integer(row.get("type")), "unknown")] += n
        status = as_integer(row.get("status"))
        if status in (2, 3, 5):
            breakdown[str(status)] += n
            reason = "".join((row.get("stopped_reason_content") or "").split())
            if as_integer(row.get("balance_insufficient_stop")) == 1 or any(
                stop in reason for stop in _BUSINESS_STOPS
            ):
                stripped += n
            else:
                by_device[str(row.get("device_id") or "")] += n
                samples.append(row)
                raw_code = row.get("stopped_reason_code")
                code = "" if raw_code is None else str(raw_code).strip()
                protocol = device_protocols.get(str(row.get("device_id")))
                if not DEFAULT_FAULT_DICTIONARY.lookup_order_stop(code, protocol=protocol):
                    entry = DEFAULT_FAULT_DICTIONARY.lookup_order_stop(
                        content=row.get("stopped_reason_content"), protocol=protocol
                    )
                    if entry:
                        code = entry.raw_codes[0]
                if code:
                    stop_codes[clean_periodic_text(code)[:TEXT_CHARS]] += n

    intervals = defaultdict(list)
    open_devices = {}
    open_faults = {}
    triggers = []
    offline_starts = []
    stats = defaultdict(Counter)
    gun_triggers = defaultdict(Counter)
    codes = defaultdict(Counter)
    device_codes = {}
    for is_fault, rows in ((True, faults), (False, offline)):
        for row in rows:
            device = str(row["device_id"])
            began = instant(row["fault_time" if is_fault else "offline_time"], UTC)
            recovered = instant(row["recover_time"], UTC)
            if began is None:
                raise ValueError("缺少故障或离线起始时间")
            if (began >= end if historical_cutoff else began > end) or (
                recovered is not None and recovered <= start
            ):
                continue
            low, high = max(start, began), min(end, recovered or end)
            closed = recovered is not None and recovered <= end
            if began < end:
                st = stats[device]
                st["fault" if is_fault else "offline"] += 1
                st["open_fault" if is_fault else "open_offline"] += int(not closed)
                if row.get("device_code") or device not in device_codes:
                    device_codes[device] = row.get("device_code")
                if is_fault and began >= start:
                    st["fault_triggers"] += 1
                    if row.get("child_device_id") is not None:
                        gun_triggers[device][str(row["child_device_id"])] += 1
                    if row.get("error_code"):
                        codes[device][str(row["error_code"])] += 1
                if not is_fault and closed:
                    st["reconnect"] += 1
            if low < high:
                child = str(row.get("child_device_id"))
                affected = ({child} & guns[device]) if is_fault else guns[device]
                for gun in affected:
                    intervals[(device, gun)].append((low, high))
            if is_fault:
                if start <= began < end:
                    triggers.append((row, began, recovered is not None and recovered <= end))
                if recovered is None or (historical_cutoff and not closed):
                    merge_open_fault(
                        open_faults,
                        {
                            **{k: row.get(k) for k in _FAULT_FIELDS},
                            "site_name": row.get("site_name"),
                            "fault_time": format_stored_time(began),
                        },
                    )
            else:
                if start <= began < end:
                    offline_starts.append(
                        {
                            "device_id": device,
                            "device_code": row.get("device_code"),
                            "site_id": site_id,
                            "spec": row.get("spec"),
                            "protocol": row.get("protocol"),
                            "offline_time": format_stored_time(began),
                            "recover_time": format_stored_time(recovered) if recovered is not None else None,
                            "all_recovered": closed,
                        }
                    )
                if (recovered is None or (historical_cutoff and not closed)) and (
                    device not in open_devices or began < open_devices[device][0]
                ):
                    # 同桩多条未闭合记录共享截止时刻，累计失联从最早起点计算。
                    open_devices[device] = (began, row)
    unavailable = sum((b - a).total_seconds() for spans in intervals.values() for a, b in merged(spans))
    raw = sum(breakdown.values())
    devices = {str(r["device_id"]): r for r in assets}
    models = Counter(tuple(r.get(k) for k in _MODEL) for r in devices.values())
    candidates = []
    for dev, st in stats.items():
        jitter = max(gun_triggers[dev].values(), default=0) >= 3
        reconnect = st["reconnect"] >= 3
        if st["open_fault"] or st["open_offline"] or not (jitter or reconnect):
            continue
        ft = st["fault_triggers"]
        candidates.append(
            dict(
                device_id=dev,
                device_code=device_codes[dev],
                site_id=site_id,
                site_name=name,
                risk_pattern="both"
                if jitter and reconnect
                else "high_frequency_self_healing_jitter"
                if jitter
                else "frequent_offline_reconnect",
                fault_trigger_count=ft,
                offline_reconnect_count=st["reconnect"],
                trigger_count=ft + st["reconnect"],
                top_error_codes=[
                    code for code, _ in sorted(codes[dev].items(), key=lambda x: (-x[1], x[0]))[:5]
                ],
            )
        )
    return {
        "_candidates": candidates,
        "_stats": stats,
        "_devices": devices,
        "_samples": sorted(samples, key=_sample_key)[:30],
        "abnormal_stop_codes": dict(stop_codes),
        "device_protocols": device_protocols,
        "abnormal_orders_by_device": dict(by_device),
        "total_operational_devices": len(devices),
        "device_models": [
            dict(zip(_MODEL, key, strict=True), device_count=count)
            for key, count in sorted(models.items(), key=lambda x: (-x[1], str(x[0])))
        ],
        "raw_fault_records": sum(st["fault"] for st in stats.values()),
        "raw_offline_records": sum(st["offline"] for st in stats.values()),
        "site_id": site_id,
        "site_name": name,
        "site_address": next(
            (r["site_address"] for rows in inputs for r in rows if r.get("site_address")), ""
        ),
        **{
            field: next((r[field] for rows in inputs for r in rows if r.get(field)), "")
            for field in REGION_CODE_FIELDS
        },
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
        "offline_events": sorted(offline_starts, key=lambda r: (r["offline_time"], str(r["device_id"]))),
        "unrecovered_hardware_faults": sorted(
            open_faults.values(), key=lambda r: (str(r["device_id"]), r["fault_time"], str(r["error_code"]))
        ),
        "continuously_offline_devices": [
            {
                "device_id": device,
                "device_code": record.get("device_code"),
                "spec": record.get("spec"),
                "protocol": record.get("protocol"),
                "offline_time": format_stored_time(began),
                "offline_seconds": (end - began).total_seconds(),
            }
            for device, (began, record) in sorted(open_devices.items())
        ],
    }


def build_report(
    *, assets, orders, faults, offline, window_start, window_end, period_type, as_of: datetime | None = None
):
    """订单由读面按半开窗选取；跨窗故障和离线可计枪秒，但不冒充本期新触发。"""
    start, end = window_start.astimezone(UTC), window_end.astimezone(UTC)
    requested_end = end
    if as_of is not None:
        if start >= as_of.astimezone(UTC):
            raise ValueError("报告时间窗尚未开始")
        end = min(end, as_of.astimezone(UTC))
    seconds = (end - start).total_seconds()
    if seconds <= 0:
        raise ValueError("时间窗必须为正")
    grouped = defaultdict(lambda: ([], [], [], []))
    for index, rows in enumerate((assets, orders, faults, offline)):
        for row in rows:
            grouped[str(row["site_id"])][index].append(row)
    sites = [_site(site_id, inputs, start, end, as_of is not None) for site_id, inputs in grouped.items()]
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
    slices = {dim: defaultdict(Counter) for dim in _DIMS}
    samples, candidates, devices = [], [], set()
    include_roster = len(sites) <= 5 and sum(len(s["_devices"]) for s in sites) <= 200
    for site in sites:
        samples.extend(site.pop("_samples"))
        candidates.extend(site.pop("_candidates"))
        stats = site.pop("_stats")
        if include_roster:
            guns = defaultdict(set)
            for asset in grouped[site["site_id"]][0]:
                if asset.get("child_device_code"):
                    guns[str(asset["device_id"])].add(str(asset["child_device_code"]))
            open_faults = {str(row["device_id"]) for row in site["unrecovered_hardware_faults"]}
            offline_devices = {str(row["device_id"]) for row in site["continuously_offline_devices"]}
            site["device_roster"] = [
                {
                    **{k: row.get(k) for k in ("device_code", "protocol", "device_type_name", "spec")},
                    "device_id": dev,
                    "child_device_codes": sorted(guns[dev]),
                    "fault_triggers": stats[dev]["fault_triggers"],
                    "reconnect_count": stats[dev]["reconnect"],
                    "open_fault": dev in open_faults,
                    "open_offline": dev in offline_devices,
                }
                for dev, row in sorted(
                    site["_devices"].items(),
                    key=lambda item: (str(item[1].get("device_code") or ""), item[0]),
                )
            ]
        for dev, row in site.pop("_devices").items():
            devices.add(dev)
            st = stats[dev]
            for dim in _DIMS:
                raw_dim = row.get(dim)
                if dim == "pile_brand" and not raw_dim:
                    raw_dim = row.get("brand")
                bucket = slices[dim][str(raw_dim or "未知")]
                bucket.update(
                    total_operational_devices=1,
                    affected_fault_devices=int(st["fault"] > 0),
                    affected_offline_devices=int(st["offline"] > 0),
                    fault_event_count=st["fault"],
                    unrecovered_fault_count=st["open_fault"],
                    offline_event_count=st["offline"],
                    affected_devices=int(bool(st["offline"] or st["fault"])),
                )
    stability = {
        dim: [
            dict(
                attribute_value=value,
                **bucket,
                fault_device_ratio=round(
                    bucket["affected_fault_devices"] / bucket["total_operational_devices"], 6
                ),
            )
            for value, bucket in sorted(
                groups.items(),
                key=lambda x: (
                    -x[1]["affected_devices"],
                    -x[1]["fault_event_count"] - x[1]["offline_event_count"],
                    x[0],
                ),
            )
        ]
        for dim, groups in slices.items()
    }
    candidates.sort(key=lambda r: (-r["trigger_count"], r["site_id"], r["device_id"]))
    folded = sum(len(s["fault_clusters"]) for s in sites)
    raw_offline = sum(s["raw_offline_records"] for s in sites)
    in_window_offline = sum(len(s["offline_events"]) for s in sites)
    return {
        "phase": "phase1a_deterministic_baseline",
        "ai_diagnosis_status": "pending_phase1b",
        "rule_version": RULE_VERSION,
        "period_type": period_type,
        "window_seconds": seconds,
        "window_start": format_stored_time(start),
        "window_end": format_stored_time(requested_end),
        "effective_end": format_stored_time(end),
        "total_operational_devices": len(devices),
        "raw_fault_records": sum(s["raw_fault_records"] for s in sites),
        "raw_offline_records": raw_offline,
        "folded_fault_clusters": folded,
        "in_window_offline_events": in_window_offline,
        "effective_abnormal_events": folded + in_window_offline,
        "sub_health_candidates": candidates[:30],
        "stability_slices": {dim: groups[:20] for dim, groups in stability.items()},
        "full_sub_health_candidates": candidates,
        "full_stability_slices": stability,
        "abnormal_order_samples": [_sample(r) for r in sorted(samples, key=_sample_key)[:30]],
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
