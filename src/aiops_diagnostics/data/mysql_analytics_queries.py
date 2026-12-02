"""MySQL 范围内的只读查询；连接、事务与租户边界由传入的数据源管理。"""

from __future__ import annotations

import contextlib
import json
import math
from typing import Any, Protocol

from pymysql.cursors import DictCursor

from aiops_diagnostics.common.caller_location import CallerLocation, haversine_distance_km
from aiops_diagnostics.common.config import Settings
from aiops_diagnostics.identity.order_visibility import (
    TenantVisibility,
    caller_visibility,
    normalize_tenant,
    scope_where_sql,
    visible_orders,
)
from aiops_diagnostics.identity.query_scope import QueryScope


class MySQLReadSession(Protocol):
    """查询使用的已授权数据源；连接和快照事务仍由 MySQLSource 持有。"""

    settings: Settings
    scope: QueryScope | None
    database: str

    def _scope_blocked(self) -> bool: ...
    def _tenant_visibility(self) -> TenantVisibility: ...
    def _scope_where(
        self,
        *,
        site_column: str | None = "site_id",
        user_column: str | None = "user_id",
        claim_column: str | None = None,
    ) -> tuple[str, list[Any]]: ...
    def _bounded_sites(self, site_ids: tuple[str, ...] | None) -> tuple[str, ...] | None: ...
    def _cursor(
        self, *, consistent_snapshot: bool = False
    ) -> contextlib.AbstractContextManager[DictCursor]: ...
    def _validated_mall_database(self) -> str | None: ...


class SourceError(RuntimeError):
    """A bounded read-only data-source operation failed."""

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


#: 故障码排行取前几名：与公司 ``getErrRank`` 的 ``limit 7`` 一致（#698）。
FAULT_CODE_RANK_LIMIT = 7


#: pymysql 的参数占位符（paramstyle=format）；共享规则按此渲染租户谓词。
_SQL_PARAM = "%s"

#: ``ch_order_info.user_id`` 取这个值时，订单的**消费者**是 ``consumer_id`` 那一列
#: （工单场景）。公司侧同一口径：``ChSendOrderMsgServiceImpl.getUserId``
#: ``userId == "-1" ? consumerId : userId``，``ChargingServiceImpl`` 建工单订单时
#: 写的就是 ``-1``。41 生产库实测 771 行，其中 347 行带 ``consumer_id``。
#: 只认 ``-1``：空白或 NULL 是**没有人**认领的行（渠道/OCPI 单据），不是本人。
WORK_ORDER_USER = "-1"

#: 订单表上「认领者」的第二列。只有 ``ch_order_info`` 有它；占位单、设备表没有，
#: 所以它是 ``_scope_where`` 的开关而不是全局行为（见 ``_scope_where``）。
ORDER_CLAIM_COLUMN = "consumer_id"


def _placeholders(count: int) -> str:
    return ", ".join(_SQL_PARAM for _ in range(count))


def _normalize_row(row: dict[str, Any] | None) -> dict[str, Any]:
    if not row:
        return {}
    normalized: dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, (bytes, bytearray)):
            value = value.decode("utf-8", errors="replace")
        if isinstance(value, str) and value[:1] in {"{", "["}:
            with contextlib.suppress(json.JSONDecodeError):
                value = json.loads(value)
        normalized[str(key)] = value
    return normalized


def nearby_sites(
    source: MySQLReadSession,
    *,
    longitude: float,
    latitude: float,
    tenant_id: str | None = None,
    limit: int = 5,
    max_distance_km: float = 50.0,
    name: str = "",
    address: str = "",
    upms_database: str | None = None,
) -> list[dict[str, Any]]:
    """查询租户内上架的就近场站；设备数与站场客服独立降级。"""
    CallerLocation("granted", longitude, latitude)
    if type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("invalid nearby site limit")
    if type(max_distance_km) not in (int, float) or not 0 < max_distance_km <= 500:
        raise ValueError("invalid nearby site radius")
    for term in (name, address):
        if not isinstance(term, str) or len(term) > 80 or any(c in term for c in "%_\\\r\n"):
            raise ValueError("invalid nearby site filter")

    if source._scope_blocked():
        return []
    if source.scope is None and tenant_id is None:
        raise ValueError("nearby_sites requires tenant_id or QueryScope")
    visibility = source._tenant_visibility() if source.scope is not None else caller_visibility(tenant_id)
    if visibility.empty:
        return []
    tenant_where, tenant_params = scope_where_sql("tenant_id", visibility, placeholder=_SQL_PARAM)
    where = tenant_where
    params = list(tenant_params)
    if source.scope is not None and source.scope.site_ids is not None:
        where += f" AND id IN ({_placeholders(len(source.scope.site_ids))})"
        params.extend(source.scope.site_ids)
    for column, term in (("name", name), ("address", address)):
        if term:
            where += f" AND {column} LIKE %s"
            params.append(f"%{term}%")

    # 球面半径的保守包围盒；实际结果仍由 Haversine 精确截断。
    angular_radius = max_distance_km / 6371.0088
    lat_delta = math.degrees(angular_radius) + 0.05
    lat_min = max(-90.0, latitude - lat_delta)
    lat_max = min(90.0, latitude + lat_delta)
    where += " AND latitude BETWEEN %s AND %s"
    params.extend([lat_min, lat_max])
    # 覆盖极点或跨越日期变更线时，单一经度区间会漏掉有效结果。
    if abs(latitude) + lat_delta < 90.0:
        sin_lon_delta = math.sin(angular_radius) / math.cos(math.radians(latitude))
        lon_delta = math.degrees(math.asin(min(1.0, sin_lon_delta))) + 0.05
        if longitude - lon_delta >= -180.0 and longitude + lon_delta <= 180.0:
            where += " AND longitude BETWEEN %s AND %s"
            params.extend([longitude - lon_delta, longitude + lon_delta])

    if upms_database is None:
        upms_database = source.settings.mysql.upms_database
    raw_upms_database = str(upms_database or "").strip()
    with source._cursor() as cursor:
        cursor.execute(
            f"""
            SELECT id, tenant_id, shop_id, name, type, address, longitude, latitude,
                   contact_person, contact_phone, service_phone_number, opening_hours,
                   stop_car, stop_car_type, price, station_status, enable_status, show_front,
                   charging_billing_template_id, hlht_id,
                   2 * 6371.0088 * ASIN(SQRT(LEAST(1, GREATEST(0,
                       POW(SIN(RADIANS(latitude - %s) / 2), 2) + COS(RADIANS(%s)) *
                       COS(RADIANS(latitude)) * POW(SIN(RADIANS(longitude - %s) / 2), 2)
                   )))) AS distance_km
            FROM `{source.database}`.`ch_site`
            WHERE {where} AND del_flag='0' AND enable_status=1 AND COALESCE(show_front, 1)=1
              AND (charging_billing_template_id IS NOT NULL OR (hlht_id IS NOT NULL AND hlht_id<>''))
              AND longitude IS NOT NULL AND latitude IS NOT NULL
              AND ABS(latitude)<=90 AND ABS(longitude)<=180 AND NOT (longitude=0 AND latitude=0)
            ORDER BY distance_km ASC, id ASC LIMIT %s
            """,
            [latitude, latitude, longitude, *params, min(max(limit * 3, 20), 50)],
        )
        fetched_visibility = visible_orders(cursor.fetchall(), visibility)
        if fetched_visibility.blocked_tenants:
            raise SourceError("nearby site row is outside the tenant", code="mysql.tenant_mismatch")
        candidates = []
        for row in fetched_visibility.rows:
            try:
                site_lon = float(row.get("longitude"))
                site_lat = float(row.get("latitude"))
                CallerLocation("granted", site_lon, site_lat)
            except (TypeError, ValueError, OverflowError):
                continue
            distance = haversine_distance_km(longitude, latitude, site_lon, site_lat)
            if distance <= max_distance_km:
                candidates.append((distance, row))
        candidates.sort(key=lambda hit: (hit[0], str(hit[1]["id"])))
        hits = candidates[:limit]
        if not hits:
            return []

        site_ids = [row["id"] for _, row in hits]
        try:
            cursor.execute(
                f"SELECT site_id, COUNT(*) AS device_count, "
                f"SUM(CASE WHEN online_status=1 THEN 1 ELSE 0 END) AS online_device_count "
                f"FROM `{source.database}`.`iot_charging_device` "
                f"WHERE {tenant_where} AND site_id IN ({_placeholders(len(site_ids))}) "
                "AND (enable_status IS NULL OR enable_status=1) GROUP BY site_id",
                [*tenant_params, *site_ids],
            )
            devices = {
                str(r["site_id"]): (
                    int(r.get("device_count") or 0),
                    int(r.get("online_device_count") or 0),
                )
                for r in cursor.fetchall()
            }
        except Exception:
            devices = None

        staff_keys = list(dict.fromkeys(str(row.get("shop_id") or row["id"]) for _, row in hits))
        staff: dict[str, list[str]] = {}
        if raw_upms_database:
            try:
                if not (
                    1 <= len(raw_upms_database) <= 64
                    and all(ch.isascii() and (ch.isalnum() or ch == "_") for ch in raw_upms_database)
                ):
                    raise ValueError(f"Unsafe UPMS schema identifier: {raw_upms_database}")
                cursor.execute(
                    f"SELECT shop_id, nick_name FROM `{raw_upms_database}`.`sys_user` "
                    f"WHERE {tenant_where} AND shop_id IN ({_placeholders(len(staff_keys))}) "
                    "AND is_customer=1 AND (del_flag IS NULL OR del_flag='0') "
                    "AND (lock_flag IS NULL OR lock_flag='0') ORDER BY id ASC LIMIT 50",
                    [*tenant_params, *staff_keys],
                )
                for r in cursor.fetchall():
                    nickname = (r.get("nick_name") or "").strip()
                    names = staff.setdefault(str(r["shop_id"]), [])
                    if nickname and nickname not in names:
                        names.append(nickname)
            except Exception:
                staff.clear()

    result = []
    for distance, row in hits:
        site_id = str(row["id"])
        shop_id = str(row["shop_id"]) if row.get("shop_id") else None
        names = staff.get(shop_id or site_id, [])
        counts = devices.get(site_id, (0, 0)) if devices is not None else (None, None)
        result.append(
            {
                "site_id": site_id,
                "id": site_id,
                "tenant_id": normalize_tenant(row.get("tenant_id")) or "",
                "shop_id": shop_id,
                "name": str(row.get("name") or ""),
                "address": str(row.get("address") or ""),
                "longitude": float(row["longitude"]),
                "latitude": float(row["latitude"]),
                "distance_km": round(distance, 3),
                "opening_hours": str(row.get("opening_hours") or ""),
                "station_status": row.get("station_status"),
                "device_count": counts[0],
                "online_device_count": counts[1],
                "customer_service": {
                    "service_phone": str(row.get("service_phone_number") or "").strip(),
                    "contact_person": str(row.get("contact_person") or "").strip(),
                    "contact_phone": str(row.get("contact_phone") or "").strip(),
                    "staff_names": names,
                    "has_configured_staff": bool(names),
                    "online_status": "unknown",
                },
            }
        )
    return result


def mall_billing_records(source: MySQLReadSession, order_no: str) -> dict[str, Any] | None:
    """同一一致性快照内读出充电订单与已授权商城父/子单、税项、支付记录。

    关联链只从订单本身推出：充电 ``out_trade_no`` → 商城父单 ``order_no`` →
    子单 ``parent_id`` → 明细 ``order_id``；支付记录仅按已核实商城父单号匹配，
    不按充电单号猜商城单号。商城行必须与本单同租户、且 ``user_id`` 等于
    已授权订单消费者（工单用 ``consumer_id``），不满足就
    宁可返回空证据，不为「可能关联」放宽身份谓词。

    返回 ``None`` 表示范围内没有这张订单、scope 缺失或站点范围为空 ——
    调用方按「证据不可得」处理；``{"disabled": True}`` 表示本环境未配商城库。
    各行数上限多取一行判定截断，截断表名记入 ``truncated``。
    """
    if source.scope is None or source._scope_blocked():
        return None
    mall_db = source._validated_mall_database()
    if not mall_db:
        return {"disabled": True}
    scope_where, params = source._scope_where(claim_column=ORDER_CLAIM_COLUMN)
    with source._cursor(consistent_snapshot=True) as cursor:
        cursor.execute(
            "SELECT id, order_no, tenant_id, user_id, consumer_id, out_trade_no, "
            "total_amount, pay_amount, "
            "vat, vat_fee, is_pay, refund_status, sync_mall_order, market_amount, reduce_balance "
            f"FROM `{source.database}`.`ch_order_info` "
            f"WHERE order_no=%s AND {scope_where} LIMIT 2",
            [order_no, *params],
        )
        orders = cursor.fetchall()
        result: dict[str, Any] = {
            "charging": _normalize_row(orders[0]) if len(orders) == 1 else None,
            "charging_rows": len(orders),
            "parents": [],
            "orders": [],
            "items": [],
            "payments": [],
            "truncated": [],
        }
        if len(orders) != 1:
            return result
        charging = result["charging"]
        tenant_id, out_trade_no = charging.get("tenant_id"), charging.get("out_trade_no")
        if not tenant_id or not out_trade_no:
            return result
        claimant = charging.get("user_id")
        if str(claimant) == WORK_ORDER_USER:
            claimant = charging.get("consumer_id")
        if not claimant or str(claimant).strip() in {"", WORK_ORDER_USER}:
            return result
        cursor.execute(
            "SELECT id, order_ids, order_no, sales_price, payment_price, paid_amount, "
            "payment_time, status, create_time "
            f"FROM `{mall_db}`.`order_info_parent` "
            "WHERE tenant_id=%s AND user_id=%s AND order_no=%s LIMIT 2",
            [tenant_id, claimant, out_trade_no],
        )
        parents = [_normalize_row(row) for row in cursor.fetchall()]
        result["parents"] = parents
        if len(parents) != 1:
            return result
        cursor.execute(
            "SELECT id, parent_id, order_no, third_order_sn, order_type, order_tag, status, "
            "sales_price, total_amount, payment_price, paid_amount, refund_amount, "
            "payment_time, create_time "
            f"FROM `{mall_db}`.`order_info` "
            "WHERE tenant_id=%s AND user_id=%s AND parent_id=%s LIMIT 11",
            [tenant_id, claimant, parents[0]["id"]],
        )
        children = [_normalize_row(row) for row in cursor.fetchall()]
        if len(children) > 10:
            result["truncated"].append("orders")
        result["orders"] = children[:10]
        ids = [row["id"] for row in children[:10]]
        if ids:
            cursor.execute(
                "SELECT i.order_id, i.sku_code, i.tax_rate, i.sales_price, i.payment_price, "
                "i.refund_amount, i.status "
                f"FROM `{mall_db}`.`order_item` i "
                f"JOIN `{mall_db}`.`order_info` o ON o.id=i.order_id AND o.tenant_id=i.tenant_id "
                f"WHERE o.tenant_id=%s AND o.user_id=%s AND o.id IN ({_placeholders(len(ids))}) "
                "ORDER BY i.sku_code LIMIT 31",
                [tenant_id, claimant, *ids],
            )
            items = [_normalize_row(row) for row in cursor.fetchall()]
            if len(items) > 30:
                result["truncated"].append("items")
            result["items"] = items[:30]
        cursor.execute(
            "SELECT id, order_no, out_trade_no, scene, state, "
            "payment_type, amount, sub_amount, refund_amount, pay_time, create_time "
            f"FROM `{mall_db}`.`pay_record_info` "
            f"WHERE tenant_id=%s AND user_id=%s AND "
            "(order_no=%s OR out_trade_no=%s) "
            "ORDER BY create_time LIMIT 16",
            [tenant_id, claimant, out_trade_no, out_trade_no],
        )
        payments = [_normalize_row(row) for row in cursor.fetchall()]
        if len(payments) > 15:
            result["truncated"].append("payments")
        result["payments"] = payments[:15]
        return result


def operator_settlement_records(
    source: MySQLReadSession, order_no: str, *, expected_site_id: str | None = None
) -> dict[str, Any] | None:
    """在单一一致性只读快照内读取管家侧充电订单与商城结算清分及费率配置。

    安全边界（Fail-Closed）：
    - 仅接受无 ``user_id`` 绑定的管家/租户范围（拒绝 C 端 ``self`` 范围、空范围或无租户范围）；
    - 先按调用者 ``QueryScope``（租户 + 可见站点，及可选 ``expected_site_id``）锚定
      ``ch_order_info``，未唯一命中时直接返回空结果，绝不触碰商城库；
    - 商城查询全部限定 ``tenant_id`` 与已核实的 ``shop_id=site_id``，仅取清分与费率所需字段，
      不读取商户联系人、手机号或地址等敏感信息。

    返回 ``None`` 表示范围无效或受阻；``{"disabled": True}`` 表示当前环境未配置商城库。
    """
    if source.scope is None or not source.scope.tenant_id or source.scope.user_id or source._scope_blocked():
        return None
    mall_db = source._validated_mall_database()
    if not mall_db:
        return {"disabled": True}
    scope_where, scope_params = source._scope_where(user_column=None)
    where = f"order_no=%s AND {scope_where}"
    params: list[Any] = [order_no, *scope_params]
    if expected_site_id:
        where += " AND site_id=%s"
        params.append(expected_site_id)
    with source._cursor(consistent_snapshot=True) as cursor:
        cursor.execute(
            "SELECT id, order_no, tenant_id, site_id, status, type, launch_type, "
            "electricity, electricity_fee, service_fee, ds_electric_fee, ds_service_fee, "
            "launch_fee, park_fee, occupy_fee, insurance_amount, "
            "vat, vat_fee, total_amount, market_amount, pay_amount, "
            "refund_amount, refund_status, reduce_balance, "
            "is_pay, pay_type, sync_mall_order, settlement_type "
            f"FROM `{source.database}`.`ch_order_info` "
            f"WHERE {where} LIMIT 2",
            params,
        )
        orders = cursor.fetchall()
        result: dict[str, Any] = {
            "charging": _normalize_row(orders[0]) if len(orders) == 1 else None,
            "charging_rows": len(orders),
            "site": None,
            "mall_orders": [],
            "mall_order_rows": 0,
            "mall_items": [],
            "shop": None,
            "shop_level": None,
            "truncated": [],
        }
        if len(orders) != 1:
            return result
        charging = result["charging"]
        tenant_id, site_id = charging.get("tenant_id"), charging.get("site_id")
        if not tenant_id or not site_id:
            return result
        cursor.execute(
            "SELECT id, tenant_id, settlement_type "
            f"FROM `{source.database}`.`ch_site` "
            "WHERE tenant_id=%s AND id=%s LIMIT 2",
            [tenant_id, site_id],
        )
        sites = cursor.fetchall()
        if len(sites) == 1:
            result["site"] = _normalize_row(sites[0])
        cursor.execute(
            "SELECT id, tenant_id, shop_id, parent_id, order_no, order_type, order_tag, "
            "is_pay, status, settlement_status, payment_type, "
            "total_amount, sales_price, payment_price, paid_amount, refund_amount, "
            "platform_discount_amount, platform_balance_reduce, "
            "payment_coupon_price, market_price, shop_balance_reduce, "
            "sliver_deduct_amount, service_fee, rate_of_payment, fee_of_pay_channel, "
            "commission_base_amount, actual_commission, settlement_amount, goods_cost_amount, "
            "payment_time, create_time "
            f"FROM `{mall_db}`.`order_info` "
            "WHERE tenant_id=%s AND shop_id=%s AND order_type='11' AND order_no=%s "
            "AND del_flag='0' ORDER BY create_time DESC, id DESC LIMIT 3",
            [tenant_id, site_id, order_no],
        )
        mall_orders = [_normalize_row(row) for row in cursor.fetchall()]
        result["mall_order_rows"] = len(mall_orders)
        result["mall_orders"] = mall_orders[:2]
        if len(mall_orders) == 1:
            cursor.execute(
                "SELECT id, order_id, sku_code, spu_name, quantity, status, commission_flag, "
                "tax_rate, sales_price, payment_price, refund_amount, "
                "payment_coupon_price, platform_discount_amount, platform_balance_reduce, "
                "shop_balance_reduce, market_price, "
                "service_fee, rate_of_payment, commission_base_amount, settlement_amount, "
                "goods_cost_price "
                f"FROM `{mall_db}`.`order_item` "
                "WHERE tenant_id=%s AND order_id=%s AND del_flag='0' "
                "ORDER BY sku_code ASC, id ASC LIMIT 31",
                [tenant_id, mall_orders[0]["id"]],
            )
            items = [_normalize_row(row) for row in cursor.fetchall()]
            if len(items) > 30:
                result["truncated"].append("mall_items")
            result["mall_items"] = items[:30]
        cursor.execute(
            "SELECT id, tenant_id, level_id, configs "
            f"FROM `{mall_db}`.`shop_info` "
            "WHERE tenant_id=%s AND id=%s AND del_flag='0' LIMIT 2",
            [tenant_id, site_id],
        )
        shops = cursor.fetchall()
        if len(shops) == 1:
            shop = _normalize_row(shops[0])
            result["shop"] = shop
            level_id = shop.get("level_id")
            if level_id:
                cursor.execute(
                    "SELECT id, tenant_id, level_name, settle_fee, "
                    "rate_of_settle_fee_for_elect, settle_fee_of_elect, config "
                    f"FROM `{mall_db}`.`shop_level` "
                    "WHERE tenant_id=%s AND id=%s AND (deleted_at IS NULL OR deleted_at = 0) LIMIT 2",
                    [tenant_id, level_id],
                )
                levels = cursor.fetchall()
                if len(levels) == 1:
                    result["shop_level"] = _normalize_row(levels[0])
        return result


def aggregate_order_statuses(
    source: MySQLReadSession,
    site_ids: tuple[str, ...] | None,
    window_start: str,
    window_end: str,
    abnormal_status: int,
    normal_status: int,
) -> dict[str, Any] | None:
    """按站点集合 + 时间窗统计订单状态（#697 的运维分析第一刀）。

    这是本仓**第一条聚合 SQL**，所以它的形状值得写下来：

    * **交集在本函数内计算，不交给调用方。** 租户谓词永远下推（``_scope_where``
      渲染的那一段），而请求的站点集合先与调用者可见站点取交集，**取完再**成为
      ``site_id IN (...)``。把「调用方已经窄过了」当前提是本条最容易写错的地方：
      一旦有一个调用方传进未经收窄的集合，超出范围的站点就会被如实统计出来，
      而查询本身成功、数字本身"合理"。
    * **``None`` 与 ``()`` 是两件事**（``_bounded_sites`` 的同一套三值约定，本函数
      在 #721 才补上 —— 它是最早写的一条，另外三条卡同族函数一开始就有）。
      ``None`` = **调用方没要求收窄**，此时若调用者自己的可见范围本来就是
      「租户内不限站点」（``scope.site_ids is None``）就**不加站点条件**，租户谓词
      照下推；``()`` = **交集为空**，短路不发 SQL。把它俩一起读成「空」会让
      **范围最宽的账号——整租户账号——恒得空结果**，而那正是这个面为之存在的账号。
    * **``_scope_blocked()``（可见范围本身为空的短路口）同样不发 SQL。** 与 ``()``
      一样返回 ``None``，由上层说成 ``unavailable``（「没人查过的范围」不是「没有异常」）。
    * **时间窗是半开的** ``[window_start, window_end)``：闭开区间让相邻两窗既不复算
      也不漏算，而这一点写进对外契约的 ``definition``，不靠读代码才知道。
    * 时间列 ``created_time``、状态列 ``status``、站点列 ``site_id`` 都在
      ``ORDER_COLUMNS`` 里——列名来自固定表结构常量，不是客户端输入。

    异常与正常结束状态来自 data.order_status 的角色定义。

    只回四样东西：总数、异常结束数、正常结束数，以及异常最多的一台站点。
    **成因分类不在这里做**：它住在 ``rules.classify_stop_reason`` 里，是 Python
    不是列，按成因聚合需要把窗口内的行全拉回来——那会破掉「不下推就不查」这条房规
    （见 ``ops_analysis._secondary``）。
    """
    if source._scope_blocked():
        return None
    # The intersection happens HERE, not in the caller: this is the layer
    # that must not exceed the scope, so it cannot rely on the caller having
    # narrowed the set correctly.
    requested = source._bounded_sites(site_ids)
    if requested == ():
        return None
    scope_where, params = source._scope_where(site_column=None, user_column=None)
    fragments = [fragment for fragment in (scope_where,) if fragment]
    if requested is not None:
        fragments.append(f"site_id IN ({_placeholders(len(requested))})")
        params.extend(requested)
    fragments.append("created_time >= %s")
    params.append(window_start)
    fragments.append("created_time < %s")
    params.append(window_end)
    where = " AND ".join(fragments)
    hint = f"/*+ MAX_EXECUTION_TIME({int(source.settings.safety.mysql_max_execution_ms)}) */"
    # The two role codes are BOUND, not interpolated (#732). They come from the
    # authority module today and are integers, so the f-string form was not an
    # injection — but "a constant that will never be a string" is a property of
    # today's value, not of the seam, and `sources` is where the failure_rate
    # numerator is decided.
    #
    # ⚠️ **Order is the SQL's, not the statement's.** In this summary the two
    # status placeholders sit in the SELECT list, which is emitted BEFORE the
    # WHERE — so they bind first and the scope/window values follow. The
    # `top_sql` below has its placeholder AFTER the WHERE and therefore binds
    # last. Getting this backwards does not raise: it silently counts the wrong
    # rows (a tenant id bound as a status). Caught in the #735 review — and the
    # tests could not see it, because their cursor records parameters instead of
    # executing, so nothing ever compared a placeholder to its value.
    sql = (
        f"SELECT {hint} COUNT(*) AS total, "
        "SUM(CASE WHEN status = %s THEN 1 ELSE 0 END) AS abnormal_ended, "
        "SUM(CASE WHEN status = %s THEN 1 ELSE 0 END) AS normal_ended "
        f"FROM `{source.database}`.`ch_order_info` WHERE {where}"
    )
    top_sql = (
        f"SELECT {hint} site_id, COUNT(*) AS abnormal_ended "
        f"FROM `{source.database}`.`ch_order_info` "
        f"WHERE {where} AND status = %s "
        "GROUP BY site_id ORDER BY abnormal_ended DESC, site_id ASC LIMIT 1"
    )
    role_params = [abnormal_status, normal_status]  # SELECT-list order
    with source._cursor() as cursor:
        cursor.execute(sql, [*role_params, *params])
        row = cursor.fetchone() or {}
        cursor.execute(top_sql, [*params, abnormal_status])
        top = cursor.fetchone()
    return {
        "total": _count_or_zero(row.get("total")),
        "abnormal_ended": _count_or_zero(row.get("abnormal_ended")),
        "normal_ended": _count_or_zero(row.get("normal_ended")),
        "top_sites": ((str(top["site_id"]), _count_or_zero(top["abnormal_ended"])),) if top else (),
    }


def aggregate_payment_split(
    source: MySQLReadSession,
    site_ids: tuple[str, ...] | None,
    window_start: str,
    window_end: str,
) -> dict[str, Any] | None:
    """支付卡（#699）：窗内订单**按支付 / 退款状态**的四类计数。

    **这不是「支付失败率」，这是能算出来的那一部分。** 公司的订单表上只有结果态，
    没有「支付尝试失败」这个事实：``is_pay`` 是布尔（是否支付完成，见
    ``V1.0.93`` 对 occupy 表同名列的 ``comment '是否支付'``），``refund_status``
    是 0/1/2（未退款 / 全额 / 部分，见 ``V1.0.44__add_order.sql``）。一次被支付
    渠道拒绝、随后重试成功的支付**在这两列上不留痕迹**——它是「已支付」。因此
    本函数回的是四个**互斥且可复核**的桶，而不是一个带成因的比率：

    * ``paid``：``is_pay`` 为真；
    * ``paid_refunded``：已支付且 ``refund_status`` 非 0（全额或部分已退款）；
    * ``paid_net``：已支付且未退款；
    * ``unpaid``：``is_pay`` 不是真（含 NULL）。

    ``is_pay`` 可空，所以判据写成 ``IS TRUE`` 前的显式三态：NULL **计入未支付**，
    并在 ``definition`` 里写明。把它当"未知"丢掉会让两个桶的数量对不上总数，
    而读者无从知道差额来自哪里。

    接线（``gateway_runtime``）据此把卡的 ``failure_rate`` 判成 ``unavailable``
    并给 ``reason_code=NO_PAYMENT_FAILURE_SOURCE`` —— 诚实标缺口是本票的验收项，
    不是退让。
    """
    if source._scope_blocked():
        return None
    requested = source._bounded_sites(site_ids)
    if requested is not None and not requested:
        return None
    scope_where, params = source._scope_where(site_column=None, user_column=None)
    fragments = [fragment for fragment in (scope_where,) if fragment]
    if requested is not None:
        fragments.append(f"site_id IN ({_placeholders(len(requested))})")
        params.extend(requested)
    fragments.append("created_time >= %s")
    params.append(window_start)
    fragments.append("created_time < %s")
    params.append(window_end)
    where = " AND ".join(fragments)
    hint = f"/*+ MAX_EXECUTION_TIME({int(source.settings.safety.mysql_max_execution_ms)}) */"
    sql = (
        f"SELECT {hint} COUNT(*) AS total, "
        "SUM(CASE WHEN is_pay IS TRUE THEN 1 ELSE 0 END) AS paid, "
        "SUM(CASE WHEN is_pay IS TRUE AND refund_status IS NOT NULL "
        "AND refund_status <> 0 THEN 1 ELSE 0 END) AS paid_refunded, "
        "SUM(CASE WHEN is_pay IS TRUE AND (refund_status IS NULL OR refund_status = 0) "
        "THEN 1 ELSE 0 END) AS paid_net, "
        "SUM(CASE WHEN is_pay IS NOT TRUE THEN 1 ELSE 0 END) AS unpaid "
        f"FROM `{source.database}`.`ch_order_info` WHERE {where}"
    )
    with source._cursor() as cursor:
        cursor.execute(sql, list(params))
        row = cursor.fetchone() or {}
    return {
        "total": _count_or_zero(row.get("total")),
        "paid": _count_or_zero(row.get("paid")),
        "paid_refunded": _count_or_zero(row.get("paid_refunded")),
        "paid_net": _count_or_zero(row.get("paid_net")),
        "unpaid": _count_or_zero(row.get("unpaid")),
    }


def count_devices(source: MySQLReadSession, site_ids: tuple[str, ...] | None) -> int | None:
    """范围内的设备总数——两张设备卡的**分母**（#698）。

    没有分母就没有比率：一张只说「12 台离线」的卡无法回答「这算多吗」。
    ``site_ids`` 为 ``None`` 表示用调用者范围内的全部站点；交集为空返回 ``None``
    （与别处同形：没查过的范围不是「0 台设备」）。
    """
    if source._scope_blocked():
        return None
    requested = source._bounded_sites(site_ids)
    if requested is not None and not requested:
        return None
    scope_where, params = source._scope_where(site_column=None, user_column=None)
    fragments = [fragment for fragment in (scope_where,) if fragment]
    if requested is not None:
        fragments.append(f"site_id IN ({_placeholders(len(requested))})")
        params.extend(requested)
    where = " AND ".join(fragments) if fragments else "1=1"
    hint = f"/*+ MAX_EXECUTION_TIME({int(source.settings.safety.mysql_max_execution_ms)}) */"
    sql = (
        f"SELECT {hint} COUNT(DISTINCT id) AS devices_total "
        f"FROM `{source.database}`.`iot_charging_device` WHERE {where}"
    )
    with source._cursor() as cursor:
        cursor.execute(sql, list(params))
        row = cursor.fetchone() or {}
    return _count_or_zero(row.get("devices_total"))


def aggregate_offline_incidents(
    source: MySQLReadSession,
    site_ids: tuple[str, ...] | None,
    window_start: str,
    window_end: str,
) -> dict[str, Any] | None:
    """离线桩卡（#698）：台数、时长量级、仍在离线中的条数。

    表与列的证据：``iot_device_offline_monitor`` 是公司自己的离线监控表，
    建表语句在 ``cloud-charging-pile-core/src/main/resources/db/migration/
    V1.0.110__iot_offline_monitor.sql``（列 ``device_id`` / ``site_id`` /
    ``offline_time`` / ``recover_time`` / ``tenant_id``），加上
    ``V1.1.37__add_vol.sql``（``status``）与 ``V1.1.92__add_field_device_type.sql``
    （``operation_type``）。**列名是抄 DDL 的，不是猜的**——
    ``offline_time`` 与 ``recover_time`` 都可空，所以下面两个 CASE 都要处理 NULL。

    ⚠️ **该表的 ``tenant_id`` 可空**（DDL 如此），因此租户谓词会漏掉
    ``tenant_id IS NULL`` 的行。本函数**仍然下推租户**：范围边界不能因为某张表
    恰好写得不严就放宽；漏掉的行是**数据缺口**，其量级未在 41 上测过，
    如实记在这里而不是靠放宽范围去"补上"。

    **时长只累计已恢复的那些，并被窗口末端截断。** 仍在离线中的记录其结束时间
    在查询时刻还不存在，用「现在」去算会让同一个窗口两次查询给出不同的数字——
    那正是这张卡承诺要避免的事。因此未恢复的**只计数、不计时长**，并作为
    ``open_incidents`` 单独交付：读的人据此知道时长是**下界**而不是全貌。
    """
    if source._scope_blocked():
        return None
    requested = source._bounded_sites(site_ids)
    if requested is not None and not requested:
        return None
    scope_where, params = source._scope_where(site_column=None, user_column=None)
    fragments = [fragment for fragment in (scope_where,) if fragment]
    if requested is not None:
        fragments.append(f"site_id IN ({_placeholders(len(requested))})")
        params.extend(requested)
    fragments.append("offline_time >= %s")
    params.append(window_start)
    fragments.append("offline_time < %s")
    params.append(window_end)
    where = " AND ".join(fragments)
    hint = f"/*+ MAX_EXECUTION_TIME({int(source.settings.safety.mysql_max_execution_ms)}) */"
    # The clamp is a SELECT-list parameter, so it precedes every WHERE
    # parameter: the SQL is built top to bottom and the order must follow it.
    sql = (
        f"SELECT {hint} COUNT(*) AS incidents, "
        "COUNT(DISTINCT device_id) AS offline_devices, "
        "SUM(CASE WHEN recover_time IS NULL THEN 1 ELSE 0 END) AS open_incidents, "
        "SUM(CASE WHEN recover_time IS NULL THEN 0 ELSE GREATEST("
        "TIMESTAMPDIFF(MINUTE, offline_time, LEAST(recover_time, %s)), 0) END) AS offline_minutes "
        f"FROM `{source.database}`.`iot_device_offline_monitor` WHERE {where}"
    )
    with source._cursor() as cursor:
        cursor.execute(sql, [window_end, *params])
        row = cursor.fetchone() or {}
    return {
        "incidents": _count_or_zero(row.get("incidents")),
        "offline_devices": _count_or_zero(row.get("offline_devices")),
        "open_incidents": _count_or_zero(row.get("open_incidents")),
        "offline_minutes": _count_or_zero(row.get("offline_minutes")),
    }


def aggregate_fault_codes(
    source: MySQLReadSession,
    site_ids: tuple[str, ...] | None,
    window_start: str,
    window_end: str,
) -> dict[str, Any] | None:
    """故障码排行卡（#698）。

    公式参考公司自己的 ``IotDeviceFailureRecordsMapper.getErrRank``
    （``group by error_code order by errCount desc limit 7``）——**只参考公式**：
    那一条**既没有租户条件也没有时间窗**，直接用会把全库排行当成某个租户某个区间
    的排行。执行落在这里的只读 SQL 上，范围与时间窗都由 ``QueryScope`` 收。

    表与列的证据：``V1.0.89__iot_failure_recore.sql``（表与 ``device_id`` /
    ``error_code`` / ``error_reason`` / ``tenant_id``）、
    ``V1.0.109__iot_failure_add.sql``（``site_id``）、
    ``V1.0.104__iot_device_failure.sql``（``fault_time``）、
    ``V1.1.28__add_colum_failure.sql``（``order_no``）。``fault_time`` 可空，
    而窗口条件会把 NULL 排除——这是**有意的**：没有故障时间的记录无法归入任何
    一个区间，硬塞进某一个会让这张卡的时间语义失真。
    """
    if source._scope_blocked():
        return None
    requested = source._bounded_sites(site_ids)
    if requested is not None and not requested:
        return None
    scope_where, params = source._scope_where(site_column=None, user_column=None)
    fragments = [fragment for fragment in (scope_where,) if fragment]
    if requested is not None:
        fragments.append(f"site_id IN ({_placeholders(len(requested))})")
        params.extend(requested)
    fragments.append("fault_time >= %s")
    params.append(window_start)
    fragments.append("fault_time < %s")
    params.append(window_end)
    where = " AND ".join(fragments)
    hint = f"/*+ MAX_EXECUTION_TIME({int(source.settings.safety.mysql_max_execution_ms)}) */"
    sql = (
        f"SELECT {hint} COUNT(*) AS total_faults, "
        "COUNT(DISTINCT device_id) AS faulty_devices "
        f"FROM `{source.database}`.`iot_device_failure_records` WHERE {where}"
    )
    rank_sql = (
        f"SELECT {hint} error_code, COUNT(*) AS fault_count "
        f"FROM `{source.database}`.`iot_device_failure_records` WHERE {where} "
        "AND error_code IS NOT NULL GROUP BY error_code "
        f"ORDER BY fault_count DESC, error_code ASC LIMIT {FAULT_CODE_RANK_LIMIT}"
    )
    with source._cursor() as cursor:
        cursor.execute(sql, list(params))
        row = cursor.fetchone() or {}
        cursor.execute(rank_sql, list(params))
        ranked = cursor.fetchall() or []
    return {
        "total_faults": _count_or_zero(row.get("total_faults")),
        "faulty_devices": _count_or_zero(row.get("faulty_devices")),
        "top_codes": tuple((str(item["error_code"]), _count_or_zero(item["fault_count"])) for item in ranked),
    }


def get_device(
    source: MySQLReadSession,
    device_id: str | None,
    device_code: str | None,
    tenant_id: str | None = None,
) -> dict[str, Any] | None:
    if device_id:
        where = "id=%s"
        value = device_id
    elif device_code:
        where = "device_code=%s"
        value = device_code
    else:
        return None
    if source._scope_blocked():
        return None
    params: list[Any] = [value]
    scope_where, scope_params = source._scope_where(user_column=None)
    if scope_where:
        where += f" AND {scope_where}"
        params.extend(scope_params)
    elif tenant_id:
        where += " AND tenant_id=%s"
        params.append(tenant_id)
    sql = (
        f"SELECT id, tenant_id, site_id, device_code, protocol, online_status, status, work_status, "
        f"error_reason, fee_template_id FROM `{source.database}`.`iot_charging_device` "
        f"WHERE {where} LIMIT 1"
    )
    with source._cursor() as cursor:
        cursor.execute(sql, params)
        row = cursor.fetchone()
        return _normalize_row(row) if row else None


def _count_or_zero(value: Any) -> int:
    """把聚合结果里可能为 NULL 的计数收敛成整数。

    ``SUM(CASE ...)`` 在**没有行**时返回 NULL 而不是 0，而「0 行」与「SQL 说不清」
    在契约里是两个结论。这里把 NULL 判成 0 是安全的：行数由同一次查询的 ``COUNT(*)``
    给出，因此「NULL 的 SUM」只可能意味着那一类计数确实是 0。
    """
    try:
        return int(value or 0)
    except (TypeError, ValueError):  # pragma: no cover - defensive
        return 0


def bounded_sites(scope: QueryScope | None, site_ids: tuple[str, ...] | None) -> tuple[str, ...] | None:
    """本次查询**实际**要筛的站点集合，三种结果各不相同。

    * ``None`` —— **不加站点条件**：调用方没指定，而它自己的可见范围本来就是
      「租户内不限站点」（``scope.site_ids is None``）。此时租户谓词仍由
      ``_scope_where`` 下推。
    * ``()`` —— **筛出来是空的**：请求的集合与可见站点没有交集。调用方据此短路，
      **不发 SQL**；把它当成「不收窄」会让一次越界的请求变成一次全租户扫描。
    * 非空元组 —— 请求集合与可见站点的交集（去重后）。

    交集放在本层而不是调用方，理由与 ``aggregate_order_statuses`` 相同：这一层
    才是「不得超出范围」的守卫边界，把「调用方已经窄过了」当前提意味着任何一次
    调用方疏忽都会如实统计出无权看到的站点，而查询成功、数字合理。
    """
    scope_sites = None if scope is None else scope.site_ids
    if site_ids is None:
        # No request-level narrowing: the caller's own range decides, and a
        # range of `None` needs no site predicate at all.
        return None if scope_sites is None else tuple(scope_sites)
    requested = tuple(dict.fromkeys(site_ids))
    if scope_sites is not None:
        allowed = set(scope_sites)
        requested = tuple(site for site in requested if site in allowed)
    return requested
