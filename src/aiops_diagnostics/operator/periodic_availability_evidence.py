"""Phase-1b 可调用的五项只读取证；边界来自已绑定 QueryScope 的数据源。"""

import json

from aiops_diagnostics.common.redaction import redact_text, sanitize_data
from aiops_diagnostics.data.periodic_availability_source import (
    EVIDENCE_ROWS,
    OPERATING_DEVICE,
    TEXT_CHARS,
    db_time,
    db_zone,
    scoped_read,
)


def _limit(limit):
    if type(limit) is not int or not 1 <= limit <= EVIDENCE_ROWS:
        raise ValueError(f"行数必须为 1 至 {EVIDENCE_ROWS}")
    return limit


def _rows(cur):
    return [
        {k: v[:TEXT_CHARS] if isinstance(v, str) else v for k, v in row.items()} for row in cur.fetchall()
    ]


def evidence_individual_timeline(source, device_id, window_start, window_end, *, site_ids=None, limit=30):
    """按发生时间倒序混排一台桩的订单、故障及离线事件。"""
    with scoped_read(source, site_ids) as read:
        if read is None:
            return []
        cur, where, scope = read
        zone = db_zone(source)
        lo, hi = db_time(window_start, zone), db_time(window_end, zone)
        selects, params = [], []
        for kind, table, column, predicate in (
            ("order", "ch_order_info", "created_time", "m.is_test = 0"),
            ("fault", "iot_device_failure_records", "fault_time", "m.operation_type = 1"),
            ("offline", "iot_device_offline_monitor", "offline_time", "m.operation_type = 1"),
        ):
            selects.append(
                f"SELECT '{kind}' AS event_kind,m.id AS event_id,m.site_id,m.device_id,"
                f"m.{column} AS event_time "
                f"FROM {table} m WHERE {where} AND {predicate} AND m.device_id=%s "
                f"AND m.{column}>=%s AND m.{column}<%s"
            )
            params.extend([*scope, device_id, lo, hi])
        cur.execute(
            " UNION ALL ".join(selects) + " ORDER BY event_time DESC,event_kind,event_id LIMIT %s",
            [*params, _limit(limit)],
        )
        return _rows(cur)


def evidence_site_spatial(source, site_id, as_of, *, limit=30):
    """同一时点仍处于故障/离线区间的设备，并列出该站去重总数。"""
    with scoped_read(source, (site_id,)) as read:
        if read is None:
            return {"device_count": 0, "devices": []}
        cur, where, scope = read
        at = db_time(as_of, db_zone(source))
        selects = [
            f"SELECT m.device_id,'{kind}' AS kind FROM {table} m WHERE {where} AND m.operation_type = 1 "
            f"AND m.device_id IS NOT NULL AND m.{column}<=%s "
            "AND (m.recover_time IS NULL OR m.recover_time>%s)"
            for kind, table, column in (
                ("fault", "iot_device_failure_records", "fault_time"),
                ("offline", "iot_device_offline_monitor", "offline_time"),
            )
        ]
        cur.execute(
            "SELECT device_id,MAX(kind='offline') AS offline,MAX(kind='fault') AS fault,"
            "COUNT(*) OVER() AS device_count FROM ("
            + " UNION ALL ".join(selects)
            + ") events GROUP BY device_id ORDER BY device_id LIMIT %s",
            [*scope, at, at, *scope, at, at, _limit(limit)],
        )
        rows = _rows(cur)
        return {
            "device_count": rows[0]["device_count"] if rows else 0,
            "devices": [{k: v for k, v in r.items() if k != "device_count"} for r in rows],
        }


def evidence_batch_attributes(source, attribute, *, site_ids=None, limit=30):
    """按启用运营桩的台账属性聚合，含从未上报故障的设备。"""
    attr = {"firmware_version": "fireware_version", "protocol": "protocol", "spec": "spec", "brand": "brand"}
    if attribute not in attr:
        raise ValueError("不支持的设备批次属性")
    with scoped_read(source, site_ids) as read:
        if read is None:
            return []
        cur, where, scope = read
        col = "m." + attr[attribute]
        cur.execute(
            f"SELECT LEFT({col},%s) AS attribute_value,COUNT(DISTINCT m.id) AS device_count "
            f"FROM iot_charging_device m WHERE {where} AND {OPERATING_DEVICE} GROUP BY {col} "
            f"ORDER BY device_count DESC,{col} LIMIT %s",
            [TEXT_CHARS, *scope, _limit(limit)],
        )
        return _rows(cur)


def evidence_physical_specs(source, *, device_id=None, device_type_id=None, site_ids=None):
    """型号需能在可见设备/订单上定位；离线记录仅返回当时上报的规格。"""
    if not device_id and not device_type_id:
        raise ValueError("需要设备或型号标识")
    with scoped_read(source, site_ids) as read:
        if read is None:
            return []
        cur, where, scope = read
        for table, key, predicate, ordering in (
            ("iot_charging_device", "id", OPERATING_DEVICE, "m.id"),
            ("ch_order_info", "device_id", "m.is_test = 0", "m.created_time DESC,m.id DESC"),
        ):
            params = list(scope)
            filters = [where, predicate]
            if device_id:
                filters.append(f"m.{key}=%s")
                params.append(device_id)
            if device_type_id:
                filters.append("m.device_type_id=%s")
                params.append(device_type_id)
            # 先取最近的可见型号，再关联规格；不能悄悄跳到更早的订单。
            cur.execute(
                "SELECT t.id AS device_type_id,t.type,LEFT(t.spec,512) AS spec,LEFT(t.brand,512) AS brand "
                f"FROM (SELECT m.tenant_id,m.device_type_id FROM {table} m WHERE "
                + " AND ".join(filters)
                + f" AND m.device_type_id IS NOT NULL ORDER BY {ordering} LIMIT 1) d "
                "JOIN ch_device_type t ON t.tenant_id=d.tenant_id AND t.id=d.device_type_id "
                "AND t.operation_type = 1 LIMIT 1",
                params,
            )
            if rows := _rows(cur):
                return [dict(rows[0], source=table)]
        if device_id and not device_type_id:
            cur.execute(
                "SELECT LEFT(m.spec,512) AS spec FROM iot_device_offline_monitor m "
                f"WHERE {where} AND m.operation_type = 1 AND m.device_id=%s AND m.spec IS NOT NULL "
                "ORDER BY m.offline_time DESC,m.id DESC LIMIT 1",
                [*scope, device_id],
            )
            return [dict(row, source="iot_device_offline_monitor") for row in _rows(cur)]
        return []


_RAW_JSON_READ_CHARS = 4096


def _sanitize_payload_text(raw: str) -> str:
    stripped = raw.strip()
    if stripped.startswith(("{", "[")):
        try:
            parsed = json.loads(stripped)
        except ValueError:
            pass
        else:
            return redact_text(json.dumps(sanitize_data(parsed), ensure_ascii=False))[:TEXT_CHARS]
    return redact_text(raw)[:TEXT_CHARS]


def evidence_raw_order_snapshot(source, order_no, *, site_ids=None):
    with scoped_read(source, site_ids) as read:
        if read is None:
            return []
        cur, where, scope = read
        cur.execute(
            "SELECT m.order_no,m.site_id,m.status,m.transaction_id,m.total_amount,"
            "m.created_time,m.stop_time,LEFT(m.tx_data,%s) AS tx_data,"
            f"LEFT(m.last_report_message,%s) AS last_report_message FROM ch_order_info m WHERE {where} "
            "AND m.is_test = 0 AND m.order_no=%s LIMIT 1",
            [_RAW_JSON_READ_CHARS, _RAW_JSON_READ_CHARS, *scope, order_no],
        )
        rows = [dict(row) for row in cur.fetchall()]
        for row in rows:
            for key, value in list(row.items()):
                if not isinstance(value, str):
                    continue
                if key in ("tx_data", "last_report_message"):
                    row[key] = _sanitize_payload_text(value)
                else:
                    row[key] = value[:TEXT_CHARS]
        return rows
