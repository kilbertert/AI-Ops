"""周期可用报告的数据边界：调用方只能收窄冻结站点范围。"""

import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from pymysql import MySQLError

from aiops_diagnostics.data.sources import MySQLSource, SourceError, _placeholders
from aiops_diagnostics.identity.query_scope import QueryScope

REPORT_ROWS = 100_000
EVIDENCE_ROWS = 50
TEXT_CHARS = 512
REGION_CODE_FIELDS = ("province_code", "city_code", "area_code")
OPERATING_DEVICE = "m.operation_type = 1 AND m.enable_status = 1"


@contextmanager
def scoped_read(source: MySQLSource, site_ids=None) -> Iterator:
    scope = source.scope
    if not isinstance(scope, QueryScope) or not scope.tenant_id.strip():
        raise SourceError("周期报告需要明确的租户与站点权限")
    sites = source._bounded_sites(site_ids)
    if scope.user_id is not None or sites == ():
        yield None
        return
    where = "m.tenant_id = %s"
    params = [scope.tenant_id]
    if sites is not None:
        where += f" AND m.site_id IN ({_placeholders(len(sites))})"
        params.extend(sites)
    with source._cursor(consistent_snapshot=True) as cur:
        yield cur, where, params


def db_zone(source):
    if not source.settings.mysql.timezone:
        raise SourceError("周期报告需要明确 MySQL 业务时区")
    return ZoneInfo(source.settings.mysql.timezone)


def db_time(value: datetime, zone):
    if value.utcoffset() is None:
        raise ValueError("时间必须包含时区")
    return value.astimezone(zone).replace(tzinfo=None)


def read_baseline(source, site_ids, window_start, window_end):
    """在同一快照读取分母和事实。超限失败而不返回部分 KPI。"""
    result = {key: [] for key in ("assets", "orders", "faults", "offline")}
    with scoped_read(source, site_ids) as read:
        if read is None:
            return result
        cur, where, params = read
        zone = db_zone(source)
        start, end = db_time(window_start, zone), db_time(window_end, zone)
        sites = source._bounded_sites(site_ids)
        allowed = None if sites is None else set(sites)
        # 单独读取同快照 ch_site 名称映射，避免 MySQL 8.0 下 iot_device_failure_records
        # (utf8mb4_general_ci) 与 ch_site (utf8mb4_0900_ai_ci) 跨表 JOIN 触发 1267 排序规则冲突。
        optional_columns = ["address", *REGION_CODE_FIELDS]

        def read_site_metadata(ids, limit):
            where = "tenant_id = %s"
            params = [source.scope.tenant_id]
            if ids is not None:
                where += f" AND id IN ({_placeholders(len(ids))})"
                params.extend(ids)
            while True:
                columns = ", ".join(["id", "name", *optional_columns])
                try:
                    cur.execute(f"SELECT {columns} FROM ch_site WHERE {where} LIMIT %s", [*params, limit])
                    break
                except (sqlite3.OperationalError, MySQLError) as exc:
                    missing = re.search(
                        r"""(?:no such column:\s*|unknown column\s+)[`'"]?"""
                        r"(address|province_code|city_code|area_code)\b",
                        str(exc),
                        re.I,
                    )
                    if not missing or missing[1].lower() not in optional_columns:
                        raise
                    optional_columns.remove(missing[1].lower())
            return cur.fetchall()

        site_metadata = {}

        def remember_sites(rows, wanted):
            for row in rows:
                sid = str(row.get("id") or "")
                if sid and (wanted is None or sid in wanted):
                    site_metadata[sid] = dict(
                        site_name=str(row.get("name") or ""),
                        site_address=str(row.get("address") or ""),
                        **{field: row.get(field) or "" for field in REGION_CODE_FIELDS},
                    )

        site_rows = read_site_metadata(sites, REPORT_ROWS + 1)
        listing_saturated = len(site_rows) > REPORT_ROWS
        remember_sites(site_rows, allowed)
        for key, relation, columns, cond, bounds in (
            (
                "assets",
                "iot_charging_device m JOIN iot_charging_child_device c ON c.parent_device_id=m.id "
                "LEFT JOIN ch_device_type t ON t.id=m.device_type_id AND t.tenant_id=m.tenant_id "
                "AND t.operation_type = 1",
                "c.id AS child_device_id,c.device_code AS child_device_code,c.tenant_id AS child_tenant_id,"
                "m.id AS device_id,m.device_code,m.device_type_id,m.protocol,m.brand,m.spec,"
                "m.fireware_version AS firmware_version,t.type,t.name AS device_type_name,"
                "t.pile_brand,t.pile_type,t.child_device_num",
                OPERATING_DEVICE + " AND c.enable_status = 1 AND c.tenant_id = %s",
                [source.scope.tenant_id],
            ),
            (
                "orders",
                "ch_order_info m",
                "m.order_no,m.device_id,m.child_device_id,m.created_time,m.stopped_reason_code,m.error_info,"
                "m.status,m.type,m.balance_insufficient_stop,m.stopped_reason_content",
                "m.is_test = 0 AND m.created_time >= %s AND m.created_time < %s",
                [start, end],
            ),
            (
                "faults",
                "iot_device_failure_records m",
                "m.device_id,m.device_code,m.child_device_id,m.child_device_code,m.error_code,"
                "m.error_reason,m.firmware_version,m.fault_time,m.recover_time",
                "m.operation_type = 1 AND m.fault_time <= %s "
                "AND (m.recover_time IS NULL OR m.recover_time > %s)",
                [end, start],
            ),
            (
                "offline",
                "iot_device_offline_monitor m",
                "m.device_id,m.device_code,m.spec,m.protocol,m.offline_time,m.recover_time",
                "m.operation_type = 1 AND m.offline_time <= %s "
                "AND (m.recover_time IS NULL OR m.recover_time > %s)",
                [end, start],
            ),
        ):
            cur.execute(
                f"SELECT m.tenant_id,m.site_id,{columns} FROM {relation} WHERE {where} AND {cond} LIMIT %s",
                [*params, *bounds, REPORT_ROWS + 1],
            )
            rows = [dict(row) for row in cur.fetchall()]
            if len(rows) > REPORT_ROWS:
                raise SourceError("周期报告超过单次上限，请缩小时间窗或站点范围")
            for row in rows:
                if (
                    str(row["tenant_id"]) != source.scope.tenant_id
                    or (key == "assets" and str(row["child_tenant_id"]) != source.scope.tenant_id)
                    or (allowed is not None and str(row["site_id"]) not in allowed)
                ):
                    raise SourceError("周期报告数据超出授权范围", code="mysql.scope_mismatch")
                for field in ("created_time", "fault_time", "offline_time", "recover_time"):
                    if isinstance(row.get(field), datetime) and row[field].tzinfo is None:
                        row[field] = row[field].replace(tzinfo=zone)
            result[key] = rows

        if listing_saturated:
            # 只补查已核验的事实行缺失的站点，不扩大授权范围或重读整个租户。
            missing_ids = {
                str(row["site_id"])
                for rows in result.values()
                for row in rows
                if row["site_id"] and str(row["site_id"]) not in site_metadata
            }
            ids = sorted(missing_ids)
            for offset in range(0, len(ids), 500):
                batch = ids[offset : offset + 500]
                remember_sites(read_site_metadata(batch, len(batch) + 1), set(batch))

        for rows in result.values():
            for row in rows:
                metadata = site_metadata.get(str(row["site_id"]), {})
                for field in ("site_name", "site_address", *REGION_CODE_FIELDS):
                    row[field] = metadata.get(field, "")
    return result
