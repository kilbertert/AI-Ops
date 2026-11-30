"""Phase-1b 可调用的五项只读取证；边界来自已绑定 QueryScope 的数据源。"""

import json
from collections import Counter, defaultdict
from datetime import UTC

from aiops_diagnostics.common.redaction import redact_text, sanitize_data
from aiops_diagnostics.common.scalar_rules import as_integer
from aiops_diagnostics.data.periodic_availability_source import (
    EVIDENCE_ROWS,
    OPERATING_DEVICE,
    REPORT_ROWS,
    TEXT_CHARS,
    db_time,
    db_zone,
    scoped_read,
)
from aiops_diagnostics.operator.device_offline import instant, merged

_ID_FIELDS = frozenset(
    {
        "event_id",
        "device_id",
        "device_code",
        "child_device_id",
        "child_device_code",
        "site_id",
        "order_no",
        "transaction_id",
        "device_type_id",
        "tenant_id",
    }
)
_JSON_PAYLOAD_FIELDS = frozenset({"tx_data", "last_report_message"})


def _limit(limit):
    if type(limit) is not int or not 1 <= limit <= EVIDENCE_ROWS:
        raise ValueError(f"行数必须为 1 至 {EVIDENCE_ROWS}")
    return limit


def _clean(row):
    preserve = tuple(str(v) for k, v in row.items() if k in _ID_FIELDS and v not in (None, ""))
    cleaned = {}
    for k, v in row.items():
        if not isinstance(v, str):
            cleaned[k] = v
        elif k in _ID_FIELDS:
            cleaned[k] = v[:TEXT_CHARS]
        else:
            cleaned[k] = _sanitize_payload_text(v, preserve=preserve, json_payload=k in _JSON_PAYLOAD_FIELDS)
    return cleaned


def _bounded(cur):
    rows = cur.fetchall()
    if len(rows) > REPORT_ROWS:
        raise ValueError("取证超限，请缩小范围")
    return rows


_TABLES = {
    "order": (
        "ch_order_info",
        "created_time",
        "m.is_test=0",
        "child_device_id order_no status error_info stopped_reason_content",
    ),
    "fault": (
        "iot_device_failure_records",
        "fault_time",
        "m.operation_type=1",
        "device_code child_device_id recover_time error_code error_reason firmware_version",
    ),
    "offline": (
        "iot_device_offline_monitor",
        "offline_time",
        "m.operation_type=1",
        "device_code recover_time status",
    ),
}
_EVENT_FIELDS = [
    "child_device_id",
    "recover_time",
    "order_no",
    "status",
    "error_code",
    "error_reason",
    "error_info",
    "stopped_reason_content",
]


def _events(cur, where, params, kind, condition, bounds, order, limit):
    table, time, predicate, fields = _TABLES[kind]
    cols = ",".join("m." + k for k in fields.split())
    cur.execute(
        f"SELECT m.id AS event_id,m.device_id,m.site_id,m.{time} AS event_time,{cols} "
        f"FROM {table} m WHERE {where} AND {predicate} AND {condition} "
        f"ORDER BY m.{time} {order},m.id {order} LIMIT %s",
        [*params, *bounds, limit],
    )
    return [dict(dict.fromkeys(_EVENT_FIELDS), **r, event_kind=kind) for r in _bounded(cur)]


def _window(source, start, end):
    if start is None or end is None or start >= end:
        raise ValueError("需要有效的时间窗")
    zone = db_zone(source)
    return db_time(start, zone), db_time(end, zone)


def evidence_individual_timeline(
    source,
    device_id,
    window_start,
    window_end,
    *,
    child_device_id=None,
    site_ids=None,
    limit=30,
    ascending=False,
):
    limit = _limit(limit)
    with scoped_read(source, site_ids) as read:
        if read is None:
            return []
        lo, hi = _window(source, window_start, window_end)
        events = []
        for kind, (_, time, _, _) in _TABLES.items():
            cond = f"m.device_id=%s AND m.{time}>=%s AND m.{time}<%s"
            args = [device_id, lo, hi]
            if child_device_id is not None and kind != "offline":
                cond += " AND m.child_device_id=%s"
                args.append(child_device_id)
            events.extend(_events(*read, kind, cond, args, "ASC" if ascending else "DESC", limit))
        events.sort(
            key=lambda r: (r["event_time"], r["event_kind"], str(r["event_id"])), reverse=not ascending
        )
        return [_clean(r) for r in events[:limit]]


def _peak_concurrent(by_device_intervals):
    points = []
    for spans in by_device_intervals.values():
        for a, b in merged(spans):
            if a < b:
                points.append((a, 1))
                points.append((b, -1))
    # 同一时刻先结束(-1)再开始(+1)，避免首尾相接的非重叠事件误计为同时并发。
    points.sort(key=lambda item: (item[0], item[1]))
    active = peak = 0
    for _, delta in points:
        active += delta
        if active > peak:
            peak = active
    return peak


def evidence_site_spatial(source, site_id, as_of=None, *, window_start=None, window_end=None, limit=30):
    limit = _limit(limit)
    devices = {}
    events = []
    intervals = {"fault": defaultdict(list), "offline": defaultdict(list)}
    with scoped_read(source, (site_id,)) as read:
        if read is not None:
            zone = db_zone(source)
            if as_of is None:
                lo, hi = _window(source, window_start, window_end)
                lo_utc, hi_utc = window_start.astimezone(UTC), window_end.astimezone(UTC)
            else:
                lo = hi = db_time(as_of, zone)
                lo_utc = hi_utc = as_of.astimezone(UTC)
            for kind in ("fault", "offline"):
                time = _TABLES[kind][1]
                cond = (
                    f"m.device_id IS NOT NULL AND m.{time}{'<=' if as_of else '<'}%s "
                    "AND (m.recover_time IS NULL OR m.recover_time>%s)"
                )
                for row in _events(*read, kind, cond, [hi, lo], "ASC", REPORT_ROWS + 1):
                    dev_key = str(row["device_id"])
                    device = devices.setdefault(
                        dev_key,
                        dict(
                            device_id=dev_key,
                            device_code=row["device_code"],
                            fault=False,
                            offline=False,
                        ),
                    )
                    if row.get("device_code") and not device.get("device_code"):
                        device["device_code"] = row["device_code"]
                    device[kind] = True
                    events.append(row)
                    if as_of is None:
                        try:
                            began = instant(row["event_time"], zone)
                            rec = instant(row["recover_time"], zone)
                        except (ValueError, TypeError):
                            began, rec = None, None
                        if began is not None:
                            a = max(lo_utc, began)
                            b = min(hi_utc, rec or hi_utc)
                            if a < b:
                                intervals[kind][dev_key].append((a, b))
    events.sort(key=lambda r: (r["event_time"], r["event_kind"], str(r["event_id"])))
    if as_of is None:
        concurrent_offline = _peak_concurrent(intervals["offline"])
        concurrent_fault = _peak_concurrent(intervals["fault"])
    else:
        concurrent_offline = sum(r["offline"] for r in devices.values())
        concurrent_fault = sum(r["fault"] for r in devices.values())
    return dict(
        device_count=len(devices),
        concurrent_offline_devices=concurrent_offline,
        concurrent_fault_devices=concurrent_fault,
        devices=[_clean(devices[k]) for k in sorted(devices)[:limit]],
        events=[_clean(r) for r in events[:limit]],
    )


def evidence_batch_attributes(
    source,
    attribute,
    *,
    site_ids=None,
    target="inventory",
    window_start=None,
    window_end=None,
    error_code=None,
    limit=30,
):
    limit = _limit(limit)
    if (
        attribute not in ("firmware_version", "protocol", "spec", "brand")
        or target not in ("inventory", "fault", "offline")
        or (error_code and target != "fault")
    ):
        raise ValueError("不支持的批次查询")
    with scoped_read(source, site_ids) as read:
        if read is None:
            return []
        cur, where, scope = read
        # 分列读取 ch_device_type.name/pile_brand 与 iot_charging_device 字段，避免 MySQL 8.0
        # 下 COALESCE(varchar, json) 混合类型转换风险。
        if attribute == "spec":
            select_cols = "LEFT(t.name,%s) AS primary_val,LEFT(m.spec,%s) AS fallback_val"
            select_params = [TEXT_CHARS, TEXT_CHARS]
        elif attribute == "brand":
            select_cols = "LEFT(m.brand,%s) AS primary_val,LEFT(t.pile_brand,%s) AS fallback_val"
            select_params = [TEXT_CHARS, TEXT_CHARS]
        else:
            col = "m.fireware_version" if attribute == "firmware_version" else "m.protocol"
            select_cols = f"LEFT({col},%s) AS primary_val,NULL AS fallback_val"
            select_params = [TEXT_CHARS]
        cur.execute(
            f"SELECT m.id,{select_cols} FROM iot_charging_device m "
            "LEFT JOIN ch_device_type t ON t.id=m.device_type_id AND t.tenant_id=m.tenant_id "
            "AND t.operation_type=1 "
            f"WHERE {where} AND {OPERATING_DEVICE} LIMIT %s",
            [*select_params, *scope, REPORT_ROWS + 1],
        )
        inventory = {
            str(r["id"]): (r["primary_val"] if r["primary_val"] not in (None, "") else r["fallback_val"])
            for r in _bounded(cur)
        }
        counts = Counter(inventory.values())
        if target == "inventory":
            return [
                _clean(dict(attribute_value=v, device_count=n))
                for v, n in sorted(counts.items(), key=lambda x: (-x[1], str(x[0])))[:limit]
            ]
        zone = db_zone(source)
        lo, hi = _window(source, window_start, window_end)
        hi_utc = window_end.astimezone(UTC)
        time = _TABLES[target][1]
        cond = f"m.{time}<%s AND (m.recover_time IS NULL OR m.recover_time>%s)"
        args = [hi, lo]
        if error_code is not None:
            cond += " AND m.error_code=%s"
            args.append(error_code)
        affected = defaultdict(set)
        codes = defaultdict(Counter)
        events, opened = Counter(), Counter()
        for row in _events(*read, target, cond, args, "ASC", REPORT_ROWS + 1):
            dev = str(row["device_id"])
            if dev not in inventory:
                continue
            # 故障记录自带事件发生时刻的 firmware_version 时按事件时版本分组，避免升级后错怪新版本。
            if attribute == "firmware_version" and target == "fault" and row.get("firmware_version"):
                v = str(row["firmware_version"])[:TEXT_CHARS]
            else:
                v = inventory[dev]
            affected[v].add(dev)
            events[v] += 1
            raw_recovered = row["recover_time"]
            try:
                recovered = instant(raw_recovered, zone)
            except (ValueError, TypeError):
                recovered = None
            opened[v] += recovered is None or recovered > hi_utc
            if row["error_code"]:
                codes[v][row["error_code"]] += 1
        all_values = set(counts) | set(events)
        return [
            _clean(
                dict(
                    attribute_value=v,
                    total_operational_devices=counts.get(v, 0),
                    affected_devices=len(affected[v]),
                    event_count=events[v],
                    unrecovered_count=opened[v],
                    top_error_codes=[redact_text(str(c))[:TEXT_CHARS] for c, _ in codes[v].most_common(5)],
                )
            )
            for v in sorted(all_values, key=lambda v: (-len(affected[v]), -events[v], str(v)))[:limit]
        ]


def evidence_physical_specs(source, *, device_id=None, device_type_id=None, spec=None, site_ids=None):
    if not (device_id or device_type_id or spec):
        raise ValueError("需要设备或型号标识")
    with scoped_read(source, site_ids) as read:
        if read is None:
            return []
        cur, where, scope = read
        for table, key, predicate, ordering in (
            ("iot_charging_device", "id", OPERATING_DEVICE, "m.id"),
            ("ch_order_info", "device_id", "m.is_test=0", "m.created_time DESC,m.id DESC"),
        ):
            if table == "ch_order_info" and spec:
                break
            args = list(scope)
            filters = [where, predicate]
            if device_id:
                filters.append(f"m.{key}=%s")
                args.append(device_id)
            if device_type_id:
                filters.append("m.device_type_id=%s")
                args.append(device_type_id)
            if spec:
                filters.append(
                    "EXISTS (SELECT 1 FROM ch_device_type t WHERE t.id=m.device_type_id "
                    "AND t.tenant_id=m.tenant_id AND t.operation_type=1 AND t.name=%s)"
                )
                args.append(spec)
            cur.execute(
                "SELECT t.id AS device_type_id,t.type,t.name,t.pile_brand,t.pile_type,t.child_device_num,"
                "t.pile_power,t.gun_voltage_upper,t.gun_voltage_floor,t.gun_rated_current,t.gun_power "
                f"FROM (SELECT m.tenant_id,m.device_type_id FROM {table} m WHERE "
                + " AND ".join(filters)
                + f" AND m.device_type_id IS NOT NULL ORDER BY {ordering} LIMIT 1) d JOIN ch_device_type t "
                "ON t.tenant_id=d.tenant_id AND t.id=d.device_type_id AND t.operation_type=1 LIMIT 1",
                args,
            )
            if rows := cur.fetchall():
                row = _clean(rows[0])
                return [
                    dict(
                        row,
                        source=table,
                        spec=row["name"],
                        brand=row["pile_brand"],
                        vehicle_type={1: "four_wheel", 2: "two_wheel"}.get(
                            as_integer(row["type"]), "unknown"
                        ),
                    )
                ]
        if device_id and not device_type_id and not spec:
            cur.execute(
                f"SELECT LEFT(m.spec,%s) AS spec FROM iot_device_offline_monitor m WHERE {where} "
                "AND m.operation_type=1 AND m.device_id=%s AND m.spec IS NOT NULL "
                "ORDER BY m.offline_time DESC,m.id DESC LIMIT 1",
                [TEXT_CHARS, *scope, device_id],
            )
            return [dict(_clean(r), source="iot_device_offline_monitor") for r in cur.fetchall()]
        return []


_RAW_JSON_READ_CHARS = 4096


def _sanitize_payload_text(raw, *, preserve=(), json_payload=False):
    stripped = raw.lstrip()
    looks_json = json_payload and stripped.startswith(("{", "["))
    if not looks_json and stripped.startswith(('{"', "[{")):
        looks_json = True
    if looks_json:
        try:
            parsed = json.loads(raw)
        except (ValueError, RecursionError):
            if json_payload:
                return "[报文不完整，已隐藏]"
            return redact_text(raw, preserve=preserve)[:TEXT_CHARS]
        return json.dumps(sanitize_data(parsed, preserve=preserve), ensure_ascii=False)[:TEXT_CHARS]
    return redact_text(raw, preserve=preserve)[:TEXT_CHARS]


def evidence_raw_order_snapshot(source, order_no, *, site_ids=None):
    with scoped_read(source, site_ids) as read:
        if read is None:
            return []
        cur, where, scope = read
        cur.execute(
            "SELECT m.order_no,m.site_id,m.device_id,m.child_device_id,m.status,m.transaction_id,"
            "m.total_amount,"
            "m.created_time,m.stop_time,m.error_time,m.error_info,m.stopped_reason_code,"
            "m.stopped_reason_content,"
            "m.is_receive_tx_data,m.meter_start,m.meter_end,m.electricity,m.voltage,"
            "m.device_protocol,m.device_type_id,"
            "LEFT(m.tx_data,%s) AS tx_data,LEFT(m.last_report_message,%s) AS last_report_message "
            f"FROM ch_order_info m WHERE {where} AND m.is_test=0 AND m.order_no=%s LIMIT 1",
            [_RAW_JSON_READ_CHARS, _RAW_JSON_READ_CHARS, *scope, order_no],
        )
        return [_clean(row) for row in cur.fetchall()]
