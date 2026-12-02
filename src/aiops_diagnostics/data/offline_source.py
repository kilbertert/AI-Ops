"""单一只读快照下的离线事实；先范围下推，再核对设备当前归属。"""

from collections import Counter, defaultdict
from zoneinfo import ZoneInfo

from aiops_diagnostics.common.scalar_rules import format_stored_time, parse_stored_time
from aiops_diagnostics.data.order_status import StatusRole, role_of
from aiops_diagnostics.data.sources import SourceError, _placeholders
from aiops_diagnostics.data.time_window import instant, window

SCHEMA = "device-offline/1"
ABNORMAL = {
    StatusRole.UNCONTROLLABLE_EXCEPTION,
    StatusRole.EXCEPTION_ALREADY_HANDLED,
    StatusRole.CONTROLLED_ABNORMAL_END,
}

MAX_ROWS = 5000
MAX_DEVICES = 1000


def read(source, site_ids, start, end, as_of, *, device_id="", include_legacy=False, summary_only=False):
    timezone = source.settings.mysql.timezone
    if not timezone:
        raise SourceError("离线分析尚未声明业务数据时区")
    if summary_only:
        lo, hi, now, zone = parse_stored_time(start), parse_stored_time(end), as_of, ZoneInfo(timezone)
    else:
        lo, hi, now, zone = window(start, end, as_of, timezone)
    if source.scope is None or not source.scope.tenant_id or source.scope.user_id:
        raise SourceError("离线分析需要明确租户与管家站点范围")
    sites = source._bounded_sites(site_ids)
    if source._scope_blocked() or sites == ():
        raise SourceError("离线分析范围为空")
    where, params = "m.tenant_id=%s", [source.scope.tenant_id]
    if sites is not None:
        where += f" AND m.site_id IN ({_placeholders(len(sites))})"
        params.extend(sites)
    if device_id:
        where += " AND m.device_id=%s"
        params.append(device_id)
    bounds = [value.astimezone(zone).replace(tzinfo=None) for value in (lo, hi, now)]
    joins = (
        " LEFT JOIN iot_charging_device d ON d.id=m.device_id"
        " AND d.tenant_id=m.tenant_id AND d.site_id=m.site_id"
        " LEFT JOIN ch_site s ON s.id=m.site_id AND s.tenant_id=m.tenant_id "
    )
    with source._cursor(consistent_snapshot=True) as cur:
        cur.execute("SELECT @@transaction_isolation AS isolation_level")
        if cur.fetchone()["isolation_level"] != "REPEATABLE-READ":
            raise SourceError("离线分析需要一致性读取")
        cur.execute(
            "SELECT m.id,m.site_id,m.device_code FROM iot_charging_device m WHERE "
            + where.replace("m.device_id", "m.id")
            + " ORDER BY m.id LIMIT %s",
            [*params, MAX_DEVICES + 1],
        )
        devices = cur.fetchall()
        if len(devices) > MAX_DEVICES:
            raise SourceError("离线分析设备超过上限，请缩小站点范围")
        if not devices:
            raise SourceError("没有可见设备")
        device_ids = [d["id"] for d in devices]
        cur.execute("SHOW INDEX FROM iot_device_offline_monitor")
        indexes = cur.fetchall()
        if not any(
            r["Key_name"] == "aiops_offline_device_time"
            and r["Column_name"] == "device_id"
            and r["Seq_in_index"] == 1
            for r in indexes
        ):
            raise SourceError("离线分析缺少设备归属查询索引，请联系管理员完成部署")
        events, orders = [], []
        if not summary_only:
            select_events = (
                "SELECT m.id,m.tenant_id,m.device_id,d.device_code,m.site_id,m.offline_time,m.recover_time,"
                "d.id AS verified_device,d.online_status,s.name AS site_name "
                "FROM iot_device_offline_monitor m "
                "FORCE INDEX (aiops_offline_device_time)"
                + joins
                + "WHERE "
                + where
                + f" AND m.device_id IN ({_placeholders(len(device_ids))})"
            )
            cur.execute(
                select_events + " AND (m.offline_time IS NULL OR m.offline_time<%s)"
                " AND (m.recover_time IS NULL OR m.recover_time>=%s OR m.offline_time>=%s)"
                " ORDER BY m.id LIMIT %s",
                [*params, *device_ids, bounds[1], bounds[0], bounds[0], MAX_ROWS + 1],
            )
            events = [dict(r, history_candidate=True) for r in cur.fetchall()]
            cur.execute(
                select_events + " AND (m.offline_time IS NULL OR m.offline_time<=%s)"
                " AND (m.recover_time IS NULL OR m.recover_time>%s) ORDER BY m.id LIMIT %s",
                [*params, *device_ids, bounds[2], bounds[2], MAX_ROWS + 1],
            )
            current = cur.fetchall()
            if len(events) > MAX_ROWS or len(current) > MAX_ROWS:
                raise SourceError("离线分析数据超过单次上限，请缩小站点或设备范围")
            recorded_ids = {r["id"] for r in events}
            events.extend(dict(r, history_candidate=False) for r in current if r["id"] not in recorded_ids)
            cur.execute(
                "SELECT m.order_no,m.tenant_id,m.device_id,m.site_id,m.created_time,m.stop_time,m.status,"
                "d.id AS verified_device FROM ch_order_info m FORCE INDEX (ch_order_info_device_id_index)"
                + joins
                + "WHERE "
                + where
                + f" AND m.device_id IN ({_placeholders(len(device_ids))})"
                + " AND (m.created_time IS NULL OR m.created_time<%s)"
                " AND (m.stop_time IS NULL OR m.stop_time>=%s OR m.stop_time<=m.created_time)"
                " ORDER BY m.order_no LIMIT %s",
                [*params, *device_ids, bounds[1], bounds[0], MAX_ROWS + 1],
            )
            orders = cur.fetchall()
            if len(orders) > MAX_ROWS:
                raise SourceError("离线分析数据超过单次上限，请缩小站点或设备范围")
        legacy = None
        if include_legacy:
            # 兼容卡原有摘要；不能把当前设备过滤后的新统计冒充旧字段。
            legacy_start, legacy_end = lo.replace(tzinfo=None), hi.replace(tzinfo=None)
            cur.execute(
                "SELECT COUNT(*) incidents,COUNT(DISTINCT m.device_id) offline_devices,"
                "SUM(m.recover_time IS NULL) open_incidents,SUM(CASE WHEN m.recover_time IS NULL THEN 0"
                " ELSE GREATEST(TIMESTAMPDIFF(MINUTE,m.offline_time,LEAST(m.recover_time,%s)),0) END)"
                " offline_minutes FROM iot_device_offline_monitor m FORCE INDEX (aiops_offline_device_time) "
                + joins
                + " WHERE "
                + where
                + f" AND m.device_id IN ({_placeholders(len(device_ids))}) AND d.id IS NOT NULL"
                + " AND m.offline_time>=%s AND m.offline_time<%s",
                [legacy_end, *params, *device_ids, legacy_start, legacy_end],
            )
            legacy = {k: int(v or 0) for k, v in cur.fetchone().items()}
            legacy["devices_total"] = len(devices)
    rejected = sum(not row["verified_device"] for row in [*events, *orders])
    result = {"status": "unavailable", "reason": "DETAIL_WINDOW_UNSUPPORTED", "quality": {}}
    if not summary_only:
        result = analyze(
            [r for r in events if r["verified_device"]],
            [r for r in orders if r["verified_device"]],
            start=format_stored_time(lo),
            end=format_stored_time(hi),
            as_of=now,
            timezone=timezone,
        )
    result["quality"]["unverified_device_records"] = rejected
    result["quality"]["coverage"] = "partial" if rejected else "current_devices"
    if result["quality"]["coverage"] == "partial" and not summary_only:
        result["order_overlap"]["share"] = None
    result["limitations"] = (
        result.get("limitations", "") + " 仅覆盖当前可授权设备；已删除设备或历史归属变化可能缺记录。"
    )
    result["scope"] = {"site_count": len(sites) if sites is not None else None, "device_id": device_id}
    result["references"] = {
        "devices": sorted({(r["id"], r["site_id"]) for r in devices}),
        "orders": sorted(
            {
                (r["order_no"], r["device_id"], r["site_id"])
                for r in orders
                if r["verified_device"] and r["order_no"]
            }
        ),
    }
    return legacy, result


def require_references(source, references):
    """历史数字也依赖当前对象范围；仅核归属，不重新计算历史结果。"""
    if source.scope is None or not source.scope.tenant_id or source.scope.user_id or source._scope_blocked():
        raise SourceError("离线分析范围已改变")
    allowed = source.scope.site_ids
    with source._cursor() as cur:
        for kind, table, fields in (
            ("devices", "iot_charging_device", "id,site_id"),
            ("orders", "ch_order_info", "order_no,device_id,site_id"),
        ):
            rows = references.get(kind, [])
            if len(rows) > MAX_ROWS or any(allowed is not None and r[-1] not in allowed for r in rows):
                raise SourceError("离线分析范围已改变")
            if not rows:
                continue
            ids = sorted({row[0] for row in rows})
            cur.execute(
                f"SELECT {fields} FROM {table} WHERE tenant_id=%s AND {fields.split(',')[0]}"
                f" IN ({_placeholders(len(ids))}) LIMIT %s",
                [source.scope.tenant_id, *ids, MAX_ROWS + 1],
            )
            actual = {tuple(row[f] for f in fields.split(",")) for row in cur.fetchall()}
            if {tuple(row) for row in rows} != actual:
                raise SourceError("离线分析对象归属已改变")


def resolve_device(source, value, site_ids):
    sites = source._bounded_sites(site_ids)
    if (
        source.scope is None
        or not source.scope.tenant_id
        or source.scope.user_id
        or source._scope_blocked()
        or sites == ()
    ):
        raise SourceError("离线分析范围为空")
    where, params = "tenant_id=%s AND (id=%s OR device_code=%s)", [source.scope.tenant_id, value, value]
    if sites is not None:
        where += f" AND site_id IN ({_placeholders(len(sites))})"
        params.extend(sites)
    with source._cursor() as cur:
        cur.execute("SELECT id FROM iot_charging_device WHERE " + where + " LIMIT 2", params)
        rows = cur.fetchall()
    if len(rows) != 1:
        raise SourceError("请提供唯一可见设备的编号")
    return rows[0]["id"]


def merged(intervals):
    result = []
    for lo, hi in sorted(intervals):
        if result and lo <= result[-1][1]:
            result[-1] = (result[-1][0], max(hi, result[-1][1]))
        else:
            result.append((lo, hi))
    return result


def seconds(intervals):
    return int(sum((hi - lo).total_seconds() for lo, hi in merged(intervals)))


def analyze(events, orders, *, start, end, as_of, timezone):
    lo, hi, now, zone = window(start, end, as_of, timezone)
    intervals, by_device, opens = defaultdict(list), {}, defaultdict(list)
    quality = Counter()
    invalid_devices = set()
    unknown_open = Counter()
    raw_count, new_count = Counter(), Counter()
    # 身份由读面校验；事件与订单仍必须是同一租户/设备/站点才能关联。
    for row in events:
        key = (row["tenant_id"], row["device_id"], row["site_id"])
        by_device[key] = {
            k: row.get(k) for k in ("device_id", "device_code", "site_id", "site_name", "online_status")
        }
        began, ended = None, None
        try:
            began = instant(row.get("offline_time"), zone)
            ended = instant(row.get("recover_time"), zone)
            if began is None or began > now or (ended is not None and ended <= began):
                raise ValueError("invalid incident time")
        except (ValueError, TypeError):
            quality["invalid_incident_times"] += 1
            outside = began is not None and ended is not None and max(began, ended) < lo
            if row.get("history_candidate", True) and not outside:
                invalid_devices.add(key)
            if row.get("recover_time") is None:
                unknown_open[key] += 1
            continue
        if ended is None or ended > now:
            opens[key].append((began, now))
        if lo <= began < hi:
            new_count[key] += 1
        a, b = max(lo, began), min(hi, ended or now)
        if a < b:
            intervals[key].append((a, b))
            raw_count[key] += 1
    top = [
        {
            **by_device[key],
            "incidents": len(merged(spans)),
            "raw_events": raw_count[key],
            "new_events": new_count[key],
            "offline_seconds": None if key in invalid_devices else seconds(spans),
            "known_offline_seconds": seconds(spans),
            "duration_complete": key not in invalid_devices,
        }
        for key in sorted(set(intervals) | invalid_devices)
        for spans in [intervals.get(key, [])]
    ]
    top.sort(key=lambda row: (-row["known_offline_seconds"], -row["incidents"], row["device_id"]))
    current = [
        {
            **by_device[key],
            "offline_time": format_stored_time(min(a for a, _ in spans)),
            "seconds_open": seconds(spans),
            "unclosed_events": len(spans),
            "platform_state_conflict": by_device[key]["online_status"] == 1,
        }
        for key, spans in opens.items()
    ]
    for key, count in unknown_open.items():
        existing = next(
            (row for row in current if row["device_id"] == key[1] and row["site_id"] == key[2]), None
        )
        if existing is not None:
            existing.update(
                seconds_open=None, offline_time=None, unclosed_events=existing["unclosed_events"] + count
            )
        else:
            current.append(
                {
                    **by_device[key],
                    "offline_time": None,
                    "seconds_open": None,
                    "unclosed_events": count,
                    "platform_state_conflict": by_device[key]["online_status"] == 1,
                }
            )
    current.sort(key=lambda row: (row["seconds_open"] is None, -(row["seconds_open"] or 0), row["device_id"]))
    counts = {
        str(code): {"status": code, "candidates": 0, "evaluable": 0, "overlapped": 0, "unknown": 0}
        for code in (0, 1, 2, 3, 5)
    }
    overlap_items, seen = [], set()
    for row in orders:
        identity = (row["tenant_id"], row.get("order_no"))
        if not identity[1] or identity in seen:
            quality["duplicate_or_missing_order_ids"] += 1
            continue
        seen.add(identity)
        key = (row["tenant_id"], row["device_id"], row["site_id"])
        status = row.get("status")
        bucket = counts.setdefault(
            str(status), {"status": status, "candidates": 0, "evaluable": 0, "overlapped": 0, "unknown": 0}
        )
        role = role_of(status)
        try:
            began = instant(row.get("created_time"), zone)
            ended = instant(row.get("stop_time"), zone)
            if ended is None and role == StatusRole.CHARGING:
                ended = now
            if began is None or ended is None or ended <= began or role == StatusRole.UNKNOWN:
                raise ValueError("unknown order interval")
            if not max(began, lo) < min(ended, hi):
                continue
        except (ValueError, TypeError):
            bucket["candidates"] += 1
            bucket["unknown"] += 1
            continue
        bucket["candidates"] += 1
        spans = [
            (max(a, began), min(b, ended)) for a, b in intervals.get(key, []) if max(a, began) < min(b, ended)
        ]
        if key in invalid_devices:
            bucket["unknown"] += 1
            continue
        bucket["evaluable"] += 1
        if not spans:
            continue
        bucket["overlapped"] += 1
        overlap_items.append(
            {
                "order_no": row["order_no"],
                "device_id": row["device_id"],
                "site_id": row["site_id"],
                "status": status,
                "overlap_seconds": seconds(spans),
                "record_start": format_stored_time(began),
                "record_end": format_stored_time(ended),
            }
        )
    abnormal = [value for value in counts.values() if role_of(value["status"]) in ABNORMAL]
    evaluable = sum(row["evaluable"] for row in abnormal)
    overlapping = sum(row["overlapped"] for row in abnormal)
    overlap_items.sort(key=lambda row: (row["record_start"], row["order_no"]), reverse=True)
    return {
        "schema": SCHEMA,
        "as_of": format_stored_time(now),
        "window": {"start": format_stored_time(lo), "end": format_stored_time(hi), "timezone": timezone},
        "summary": {
            "new_events": sum(new_count.values()),
            "devices": len(top),
            "offline_seconds": None if invalid_devices else sum(r["known_offline_seconds"] for r in top),
            "known_offline_seconds": sum(r["known_offline_seconds"] for r in top),
            "unknown_duration_devices": len(invalid_devices),
        },
        "top_devices": {
            "total": len(top),
            "truncated": len(top) > 10,
            "items": top[:10],
            "ordering": "known_duration_desc",
            "ranking_complete": not bool(invalid_devices),
        },
        "open_incident_list": {
            "as_of": format_stored_time(now),
            "total": len(current),
            "unknown_duration_devices": len(unknown_open),
            "truncated": len(current) > 50,
            "items": current[:50],
        },
        "order_overlap": {
            "abnormal_orders": sum(r["candidates"] for r in abnormal),
            "evaluable": evaluable,
            "unknown": sum(r["unknown"] for r in abnormal),
            "overlapped": overlapping,
            "share": round(overlapping / evaluable, 4) if evaluable else None,
            "by_status": list(counts.values())[:16],
            "total": len(overlap_items),
            "truncated": len(overlap_items) > 50,
            "items": overlap_items[:50],
        },
        "quality": dict(quality),
        "limitations": (
            "平台记录窗口，不代表物理断网或充电起止；未记录恢复不等于实时离线；"
            "时间重叠不能证明故障原因；终态缺结束时间不可判定。"
        ),
    }
