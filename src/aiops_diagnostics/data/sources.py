"""受限只读数据源适配。

注意：``scoped_*_source`` 上下文管理器不止「打开连接」——当
``settings.ssh.enabled`` 为真时，它们经 ``_ssh_tunnel`` 以
``ssh -N -L`` 拉起端口转发子进程，并把 ``Settings`` **副本**中的主机
改写为回环地址，退出时回收；直连模式既不拉子进程也不改写配置。
「数据源」在本模块含进程管理语义。
"""

from __future__ import annotations

import contextlib
import copy
import json
import re
import socket
import subprocess
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import pymysql
from pymysql.cursors import DictCursor

from aiops_diagnostics.common.bounded_http import (
    TEXT_PLAIN_CONTENT_TYPE,
    ErrorMapping,
    RequestSpec,
    basic_auth_header,
    join_url,
    parse_raw_envelope,
    request_json,
)
from aiops_diagnostics.common.caller_location import CallerLocation as CallerLocation
from aiops_diagnostics.common.caller_location import haversine_distance_km as haversine_distance_km
from aiops_diagnostics.common.config import Settings
from aiops_diagnostics.data import mysql_analytics_queries as queries
from aiops_diagnostics.data.mysql_analytics_queries import (
    _SQL_PARAM,
    ORDER_CLAIM_COLUMN,
    WORK_ORDER_USER,
    SourceError,
    _normalize_row,
    _placeholders,
)
from aiops_diagnostics.data.mysql_analytics_queries import (
    FAULT_CODE_RANK_LIMIT as FAULT_CODE_RANK_LIMIT,
)
from aiops_diagnostics.data.order_status import abnormal_end_codes, normal_end_codes
from aiops_diagnostics.identity.order_visibility import (
    TenantVisibility,
    caller_visibility,
    normalize_tenant,
    scope_where_sql,
    visible_orders,
)
from aiops_diagnostics.identity.query_scope import (
    SCOPE_ERROR_SCOPE_TOO_LARGE,
    QueryScope,
    SiteScopeMapper,
)
from aiops_diagnostics.identity.scope_context import ScopeError

(ABNORMAL_STATUS,) = abnormal_end_codes()
(NORMAL_STATUS,) = normal_end_codes()

SAFE_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
#: 传输层注入白名单（SQL 字面量等）：它防护的是「值能不能安全插进查询」,
#: 不定义订单号长什么样 —— 订单标识的语法只有 `identity.order_identity` 一处（#606）。
SAFE_VALUE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


ORDER_COLUMNS = """
id, order_no, tenant_id, status, type, billing_type, launch_type, is_test,
device_id, device_code, child_device_id, child_device_code, site_id,
electricity, electricity_fee, service_fee, ds_electric_fee, ds_service_fee,
tip_electricity, tip_fee, tip_electricity_fee, tip_service_fee,
peak_electricity, peak_fee, peak_electricity_fee, peak_service_fee,
flat_electricity, flat_fee, flat_electricity_fee, flat_service_fee,
valley_electricity, valley_fee, valley_electricity_fee, valley_service_fee,
ds_tip_electricity, ds_tip_fee, ds_peak_electricity, ds_peak_fee,
ds_flat_electricity, ds_flat_fee, ds_valley_electricity, ds_valley_fee,
ds_electricity, ds_fee, has_electricity_loss, fee_template_id,
launch_fee, park_fee, occupy_fee, appointment_fee, insurance_amount,
market_amount, platform_amount, pay_amount, total_amount, reduce_balance,
is_pay, is_receive_tx_data, sync_mall_order, out_trade_no,
stopped_reason_code, stopped_reason_content, error_time, error_info,
last_report_amount, transaction_id, meter_start, meter_end,
white_flag, balance_insufficient_stop, start_soc, end_soc, device_protocol,
created_time, stop_time, draw_gun_time, tx_data
""".replace("\n", " ").strip()

#: 站点归属解析（ch_site）单次返回行数上限。
SITE_SCOPE_MAX_ROWS = 1000


def _caller_visible(rows: Sequence[Mapping[str, Any]], tenant_id: str | None) -> list[Mapping[str, Any]]:
    """Apply the shared row-level rule to the rows one source holds in memory.

    Two different inputs, two different meanings, and the difference is the
    whole point:

    - a caller that names *no* tenant at all imposes no constraint and sees
      every row — the fixture source's discovery mode, kept as a deliberate
      no-filter bypass;
    - a caller that names one is judged by the shared rule, which normalizes the
      row tenant before comparing: a padded identifier matches instead of
      silently missing, and a tenant that cannot be normalized sees *nothing*
      rather than binding a blank value to match.

    "Named but unusable" must not collapse into "not named": a blank or
    whitespace tenant that fell through to the no-filter branch would show
    every row, which is the fail-open direction in the one filter this module
    converges. It goes to :func:`caller_visibility` instead, whose empty scope
    renders as ``1=0`` in SQL — the same conclusion the row-level rule reaches,
    because both are renderings of one definition.
    """
    if tenant_id is None:
        return list(rows)
    return list(visible_orders(rows, caller_visibility(tenant_id)).rows)


class MySQLSource:
    """直连 MySQL 诊断查询；可选携带单次运行冻结的 ``QueryScope``。

    携带 ``scope`` 时，租户/站点/用户范围以 SQL 过滤条件下推（参数绑定），
    调用方传入的 ``tenant_id`` 被忽略，不信任前端裸传的权限字段；最终可见
    站点为空时所有范围查询短路返回空结果，不发起 SQL。
    """

    def __init__(self, settings: Settings, scope: QueryScope | None = None) -> None:
        self.settings = settings
        self.scope = scope
        self.database = _safe_identifier(settings.mysql.database)

    def _tenant_visibility(self) -> TenantVisibility:
        """把冻结 scope 表达成共享租户可见性规则的输入。"""
        scope = self.scope
        assert scope is not None
        return caller_visibility(scope.tenant_id)

    def _scope_where(
        self,
        *,
        site_column: str | None = "site_id",
        user_column: str | None = "user_id",
        claim_column: str | None = None,
    ) -> tuple[str, list[Any]]:
        """构造 scope 下推的 WHERE 片段（不含前导 AND，调用方自行拼接）。

        租户谓词由共享租户可见性规则渲染（参数绑定），与行级过滤是同一处定义
        的两种渲染；站点/用户列名来自固定表结构常量，不是客户端输入，值一律
        参数绑定。

        ``claim_column`` 是「这张表的认领者还有第二列」的渲染开关，只有订单表
        打开它（见 :data:`ORDER_CLAIM_COLUMN`）：自带该列的表按同一规则多认一个
        认领者，没有该列的表（占位单、设备）保持单列语义不变。
        """
        scope = self.scope
        if scope is None:
            return "", []
        tenant_where, params = scope_where_sql("tenant_id", self._tenant_visibility(), placeholder=_SQL_PARAM)
        fragments: list[str] = [tenant_where]
        if scope.site_ids is not None and site_column:
            fragments.append(f"{site_column} IN ({_placeholders(len(scope.site_ids))})")
            params.extend(scope.site_ids)
        if scope.user_id and user_column:
            if claim_column:
                # 认领者 = `user_id`，但工单订单把它写成哨兵值、真人在 `consumer_id`。
                # 写成一个片段（而不是 `a OR (b AND c)`）：片段以 ` AND ` 连接、调用方
                # 自行拼接，带 ` AND ` 的片段会让每一个 SQL 镜像与解析器都要重新学一遍
                # 括号；`CASE` 版本仍是「一个片段、两个参数」。
                fragments.append(
                    f"(CASE WHEN {user_column}={_SQL_PARAM} THEN {claim_column} ELSE {user_column} END"
                    f"={_SQL_PARAM})"
                )
                params.extend([WORK_ORDER_USER, scope.user_id])
            else:
                fragments.append(f"{user_column}={_SQL_PARAM}")
                params.append(scope.user_id)
        return " AND ".join(fragments), params

    def _scope_blocked(self) -> bool:
        """最终可见站点为空：短路返回空结果，不发起 SQL。"""
        return self.scope is not None and self.scope.empty_site_scope

    @contextlib.contextmanager
    def _cursor(self, *, consistent_snapshot: bool = False) -> Iterator[DictCursor]:
        cfg = self.settings.mysql
        if not cfg.user or not cfg.password:
            raise SourceError("MySQL 只读账号未配置")
        try:
            connection = pymysql.connect(
                host=cfg.host,
                port=cfg.port,
                user=cfg.user,
                password=cfg.password,
                database=cfg.database,
                charset="utf8mb4",
                connect_timeout=self.settings.safety.query_timeout_seconds,
                read_timeout=self.settings.safety.query_timeout_seconds,
                write_timeout=self.settings.safety.query_timeout_seconds,
                cursorclass=DictCursor,
                autocommit=False,
                server_public_key=True,
            )
        except Exception as exc:
            raise SourceError(f"MySQL 连接失败: {exc.__class__.__name__}") from exc
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SET SESSION MAX_EXECUTION_TIME={int(self.settings.safety.mysql_max_execution_ms)}"
                )
                if consistent_snapshot:
                    cursor.execute("SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                cursor.execute(
                    "START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY"
                    if consistent_snapshot
                    else "START TRANSACTION READ ONLY"
                )
                yield cursor
        except SourceError:
            raise
        except Exception as exc:
            raise SourceError(f"MySQL 只读查询失败: {exc.__class__.__name__}") from exc
        finally:
            with contextlib.suppress(Exception):
                connection.rollback()
            with contextlib.suppress(Exception):
                connection.close()

    def _validated_mall_database(self) -> str | None:
        name = self.settings.mysql.mall_database
        return _safe_identifier(name) if name else None

    def nearby_sites(
        self,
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
        return queries.nearby_sites(
            self,
            longitude=longitude,
            latitude=latitude,
            tenant_id=tenant_id,
            limit=limit,
            max_distance_km=max_distance_km,
            name=name,
            address=address,
            upms_database=upms_database,
        )

    def get_orders(self, order_no: str, tenant_id: str | None = None) -> list[dict[str, Any]]:
        if self._scope_blocked():
            return []
        where = "order_no=%s"
        params: list[Any] = [order_no]
        # 订单表打开第二列认领者：``self`` 范围下「本人下的单」与「本人是工单消费者的单」
        # 是同一件事，只认 ``user_id`` 会让后者的主人自己被判成「这个订单不属于当前账号」。
        scope_where, scope_params = self._scope_where(claim_column=ORDER_CLAIM_COLUMN)
        if scope_where:
            where += f" AND {scope_where}"
            params.extend(scope_params)
        elif tenant_id:
            where += " AND tenant_id=%s"
            params.append(tenant_id)
        sql = (
            f"SELECT /*+ MAX_EXECUTION_TIME({int(self.settings.safety.mysql_max_execution_ms)}) */ "
            f"{ORDER_COLUMNS} FROM `{self.database}`.`ch_order_info` WHERE {where} "
            "ORDER BY created_time DESC LIMIT 3"
        )
        with self._cursor() as cursor:
            cursor.execute(sql, params)
            return [_normalize_row(row) for row in cursor.fetchall()]

    def list_orders(self, *, page: int, page_size: int) -> list[dict[str, Any]]:
        """只输出选单需要的字段；无冻结范围时不开放列表。"""
        if self.scope is None:
            raise SourceError("order list requires a query scope")
        if not 1 <= page <= 1000 or not 1 <= page_size <= 50:
            raise SourceError("order list pagination is out of bounds")
        if self._scope_blocked():
            return []
        where, params = self._scope_where(claim_column=ORDER_CLAIM_COLUMN)
        sql = (
            f"SELECT order_no, status, site_id, created_time FROM `{self.database}`.`ch_order_info` "
            f"WHERE {where} ORDER BY created_time DESC, id DESC LIMIT %s OFFSET %s"
        )
        with self._cursor() as cursor:
            cursor.execute(sql, [*params, page_size + 1, (page - 1) * page_size])
            return [_normalize_row(row) for row in cursor.fetchall()]

    def mall_billing_records(self, order_no: str) -> dict[str, Any] | None:
        return queries.mall_billing_records(self, order_no)

    def operator_settlement_records(
        self, order_no: str, *, expected_site_id: str | None = None
    ) -> dict[str, Any] | None:
        return queries.operator_settlement_records(self, order_no, expected_site_id=expected_site_id)

    def aggregate_order_statuses(
        self,
        site_ids: tuple[str, ...] | None,
        window_start: str,
        window_end: str,
    ) -> dict[str, Any] | None:
        return queries.aggregate_order_statuses(
            self, site_ids, window_start, window_end, ABNORMAL_STATUS, NORMAL_STATUS
        )

    def aggregate_payment_split(
        self,
        site_ids: tuple[str, ...] | None,
        window_start: str,
        window_end: str,
    ) -> dict[str, Any] | None:
        return queries.aggregate_payment_split(self, site_ids, window_start, window_end)

    def count_devices(self, site_ids: tuple[str, ...] | None) -> int | None:
        return queries.count_devices(self, site_ids)

    def aggregate_offline_incidents(
        self,
        site_ids: tuple[str, ...] | None,
        window_start: str,
        window_end: str,
    ) -> dict[str, Any] | None:
        return queries.aggregate_offline_incidents(self, site_ids, window_start, window_end)

    def aggregate_fault_codes(
        self,
        site_ids: tuple[str, ...] | None,
        window_start: str,
        window_end: str,
    ) -> dict[str, Any] | None:
        return queries.aggregate_fault_codes(self, site_ids, window_start, window_end)

    def _bounded_sites(self, site_ids: tuple[str, ...] | None) -> tuple[str, ...] | None:
        return queries.bounded_sites(self.scope, site_ids)

    def get_device(
        self,
        device_id: str | None,
        device_code: str | None,
        tenant_id: str | None = None,
    ) -> dict[str, Any] | None:
        return queries.get_device(self, device_id, device_code, tenant_id)

    def site_ids_by_shops(self, shop_ids: tuple[str, ...], tenant_id: str) -> tuple[str, ...]:
        """站点归属解析：``ch_site.shop_id`` → 站点 ID（只读、参数绑定、有界）。"""
        if not shop_ids:
            return ()
        return self._site_ids_by_column("shop_id", shop_ids, tenant_id)

    def _site_ids_by_column(self, column: str, values: tuple[str, ...], tenant_id: str) -> tuple[str, ...]:
        if not all(SAFE_VALUE.fullmatch(value) for value in values):
            raise ValueError("范围 ID 包含不允许的字符")
        # 多取一行：LIMIT 恰好等于上限时无法区分「正好这么多」与「被截断」，而上游
        # 把截断当完整集合用（MAX_SCOPE_IDS 与 SITE_SCOPE_MAX_ROWS 恰好相等）会
        # 静默漏掉超出的站点。因此以「是否取到第 MAX+1 行」判定超界并 fail closed。
        sql = (
            f"SELECT id FROM `{self.database}`.`ch_site` "
            f"WHERE tenant_id=%s AND {column} IN ({_placeholders(len(values))}) "
            f"ORDER BY id LIMIT {SITE_SCOPE_MAX_ROWS + 1}"
        )
        params: list[Any] = [tenant_id, *values]
        with self._cursor() as cursor:
            cursor.execute(sql, params)
            rows = cursor.fetchall()
        ids = tuple(str(row["id"]) for row in rows if row.get("id") is not None)
        if len(ids) > SITE_SCOPE_MAX_ROWS:
            raise ScopeError(f"站点归属数量超过上限 {SITE_SCOPE_MAX_ROWS}", code=SCOPE_ERROR_SCOPE_TOO_LARGE)
        return ids


# charging-gun_property 查询列的唯一权威清单：
# TDengineSource.get_gun_samples 的 SELECT、
# tdengine_proxy 只读白名单全部从这里派生，防止三处各自维护漂移。
# 注意：41 生产库 charging-gun_property 无 batteryMinTemperature 列（ADR-0090 /
# ADR-0353 2026-11-26 实测），电池最低温由 charging-pile_comm 0x25 帧提供。
GUN_COLUMN_NAMES: tuple[str, ...] = (
    "txSerialNo",
    "status",
    "isReturn",
    "isInsert",
    "outputVoltage",
    "outputCurrent",
    "power",
    "chargingTime",
    "chargingElectricityQuantity",
    "soc",
    "temperature",
    "batteryMaxTemperature",
    "errorCode",
    "errorReason",
    "meterNow",
)

#: charging-pile_comm 只读协议帧白名单（ADR-0353）：
#: 仅允许电池健康报告所需的五类 YKC 报文（0x15 握手、0x17 参数、0x19 结束、
#: 0x23 需求、0x25 BMS 信息），TDengineSource 与 tdengine_proxy 共用本定义。
#: 拆出低频关键帧（15/17/19）与周期流帧（23/25）两个固定子集，避免长充电会话中
#: 高频 0x23/0x25 占满 LIMIT 2000 挤掉末段 0x19 结算帧。
COMM_SUMMARY_CODES: tuple[str, ...] = ("15", "17", "19")
COMM_STREAM_CODES: tuple[str, ...] = ("23", "25")
COMM_FRAME_CODES: tuple[str, ...] = (*COMM_SUMMARY_CODES, *COMM_STREAM_CODES)
ALLOWED_COMM_CODE_SETS: tuple[tuple[str, ...], ...] = (
    COMM_FRAME_CODES,
    COMM_SUMMARY_CODES,
    COMM_STREAM_CODES,
)
COMM_COLUMNS_SQL = "_ts, `code`, `direction`, `raw`"
COMM_CODES_SQL = ", ".join(f"'{code}'" for code in COMM_FRAME_CODES)
COMM_ALLOWED_CODES_SQL: tuple[str, ...] = tuple(
    ", ".join(f"'{code}'" for code in code_set) for code_set in ALLOWED_COMM_CODE_SETS
)


def _gun_columns_sql() -> str:
    """与现网 SQL 逐字节一致的 SELECT 列串：仅含大写的 camelCase 列加反引号
    （TDengine 大小写敏感标识符），全小写列裸写。tdengine_proxy 白名单正则
    与 get_gun_samples 共用本函数，代理是独立部署的 root 服务——SQL 形状
    漂移会在滚动窗口内被生产代理拒绝，所以这里必须保持字节级稳定。"""

    def quote(column: str) -> str:
        return f"`{column}`" if column != column.lower() else column

    return "_ts, " + ", ".join(quote(column) for column in GUN_COLUMN_NAMES)


GUN_COLUMNS_SQL = _gun_columns_sql()


class TDengineSource:
    """TDengine 只读查询；可选携带单次运行冻结的允许设备集合。

    携带 ``allowed_devices``（非空）时，每个查询的 ``device`` 必须在集合内，
    否则拒绝且不发起 TDengine 请求。``None`` 表示由上游订单 scope 已约束
    设备（订单本身来自受信任的 MySQL scope 查询），但仍走固定的超表/字段/
    时间窗/LIMIT 构造，不接受客户端透传表名、字段或 SQL。
    """

    # get_gun_samples 的完整 SELECT 列表（41 环境曾缺 batteryMinTemperature，
    # 与只读代理的列白名单保持一致）。
    # 清单唯一来源是模块级 GUN_COLUMN_NAMES；tdengine_proxy 白名单也从它派生。
    GUN_COLUMNS: tuple[str, ...] = GUN_COLUMN_NAMES

    def __init__(
        self,
        settings: Settings,
        *,
        allowed_devices: frozenset[str] | None = None,
    ) -> None:
        self.settings = settings
        self.allowed_devices = allowed_devices
        self.database = _safe_identifier(settings.tdengine.database)

    def _check_device_allowed(self, device: str) -> None:
        """请求设备不在允许集合内时 fail closed：拒绝且不发起 TDengine 请求。"""
        if self.allowed_devices is not None and device not in self.allowed_devices:
            raise SourceError(
                f"设备不在当前权限范围: {device}",
                code="tdengine.device_forbidden",
            )

    def _query(self, sql: str) -> list[dict[str, Any]]:
        cfg = self.settings.tdengine
        if not cfg.user or not cfg.password:
            raise SourceError("TDengine 只读账号未配置")
        payload = request_json(
            RequestSpec(
                url=join_url(cfg.url, f"/rest/sql/{self.database}"),
                method="POST",
                headers={
                    "Authorization": basic_auth_header(cfg.user, cfg.password),
                    "Content-Type": TEXT_PLAIN_CONTENT_TYPE,
                },
                body=sql.encode("utf-8"),
                timeout=self.settings.safety.query_timeout_seconds,
            ),
            mapping=ErrorMapping(
                auth_rejected=lambda f: SourceError(f"TDengine 查询失败: {f.detail}"),
                http_error=lambda f: SourceError(f"TDengine 查询失败: HTTP {f.status}"),
                unavailable=lambda f: SourceError(f"TDengine 查询失败: {f.detail}"),
                invalid_body=lambda f: SourceError(f"TDengine 查询失败: {f.detail}"),
                invalid_envelope=lambda f: SourceError(f"TDengine 查询失败: {f.detail}"),
            ),
            envelope=parse_raw_envelope,
        )
        if not isinstance(payload, dict):
            raise SourceError("TDengine 查询失败: invalid response")
        if payload.get("code") not in (None, 0):
            raise SourceError(f"TDengine 拒绝查询: {payload.get('desc', 'unknown error')}")
        columns = [item[0] if isinstance(item, list) else item for item in payload.get("column_meta", [])]
        return [dict(zip(columns, row, strict=False)) for row in payload.get("data") or []]

    def get_gun_samples(
        self,
        device: str,
        start_time: datetime,
        end_time: datetime,
        tx_serial_no: str | None,
    ) -> list[dict[str, Any]]:
        self._check_device_allowed(device)
        device_literal = _safe_literal(device)
        tx_filter = f" AND `txSerialNo`='{_safe_literal(tx_serial_no)}'" if tx_serial_no else ""
        limit = int(self.settings.safety.tdengine_max_rows)
        sql = (
            f"SELECT {GUN_COLUMNS_SQL} "
            "FROM `charging-gun_property` "
            f"WHERE device='{device_literal}' AND _ts>='{_format_time(start_time)}' "
            f"AND _ts<='{_format_time(end_time)}'{tx_filter} ORDER BY _ts ASC LIMIT {limit}"
        )
        return self._query(sql)

    def get_pile_comm_frames(
        self,
        device: str,
        start_time: datetime,
        end_time: datetime,
        *,
        codes: tuple[str, ...] = COMM_FRAME_CODES,
    ) -> list[dict[str, Any]]:
        """按桩编码与订单时间窗只读拉取允许集合内的 YKC BMS 协议帧（受 DeviceGate 约束）。"""
        self._check_device_allowed(device)
        if codes not in ALLOWED_COMM_CODE_SETS:
            raise ValueError(f"不允许的协议帧类型集合: {codes!r}")
        device_literal = _safe_literal(device)
        codes_sql = ", ".join(f"'{code}'" for code in codes)
        limit = int(self.settings.safety.tdengine_max_rows)
        sql = (
            f"SELECT {COMM_COLUMNS_SQL} "
            "FROM `charging-pile_comm` "
            f"WHERE device='{device_literal}' AND _ts>='{_format_time(start_time)}' "
            f"AND _ts<='{_format_time(end_time)}' AND `code` IN ({codes_sql}) "
            f"ORDER BY _ts ASC LIMIT {limit}"
        )
        return self._query(sql)


class DeviceGate:
    """收集订单设备集合，供 TDengine 查询按权限范围校验。

    单次诊断运行内，先由受限 MySQL 订单查询把允许设备（``device_code`` /
    ``child_device_code``）写入本门；``TDengineSource`` 的 ``allowed_devices``
    在 seed 后生效。未 seed 任何设备时返回空集合，TDengine 查询保持拒绝
    （fail closed），不会退化为无范围直连。
    """

    def __init__(self) -> None:
        self._devices: set[str] = set()

    def seed_from_orders(self, orders: list[dict[str, Any]]) -> None:
        for order in orders:
            for key in ("device_code", "child_device_code"):
                code = str(order.get(key) or "").strip()
                if code:
                    self._devices.add(code)

    def allowed_devices(self) -> frozenset[str]:
        return frozenset(self._devices)


class ScopedSources:
    """受限直连诊断源：MySQL/TDengine 受同一 ``QueryScope`` 约束。

    ``device_gate`` 由订单元数据 seed，TDengine 只允许该设备集合内的设备；
    未授权设备拒绝读取，不退回无范围直连。
    """

    def __init__(
        self,
        settings: Settings,
        *,
        mysql: MySQLSource,
        tdengine: TDengineSource,
        device_gate: DeviceGate | None = None,
    ) -> None:
        self.settings = settings
        self.mysql = mysql
        self.tdengine = tdengine
        self.device_gate = device_gate

    def get_orders(self, order_no: str, tenant_id: str | None = None) -> list[dict[str, Any]]:
        orders = self.mysql.get_orders(order_no, tenant_id)
        if self.device_gate is not None:
            self.device_gate.seed_from_orders(orders)
            self.tdengine.allowed_devices = self.device_gate.allowed_devices()
        return orders

    def get_device(
        self,
        device_id: str | None,
        device_code: str | None,
        tenant_id: str | None = None,
    ) -> dict[str, Any] | None:
        return self.mysql.get_device(device_id, device_code, tenant_id)

    def get_gun_samples(
        self,
        device: str,
        start_time: datetime,
        end_time: datetime,
        tx_serial_no: str | None,
    ) -> list[dict[str, Any]]:
        return self.tdengine.get_gun_samples(device, start_time, end_time, tx_serial_no)

    def get_pile_comm_frames(
        self,
        device: str,
        start_time: datetime,
        end_time: datetime,
        *,
        codes: tuple[str, ...] = COMM_FRAME_CODES,
    ) -> list[dict[str, Any]]:
        return self.tdengine.get_pile_comm_frames(device, start_time, end_time, codes=codes)


class FixtureSources:
    def __init__(self, path: Path) -> None:
        self.payload = json.loads(path.read_text(encoding="utf-8"))

    def get_orders(self, order_no: str, tenant_id: str | None = None) -> list[dict[str, Any]]:
        orders = [row for row in self.payload.get("orders", []) if row.get("order_no") == order_no]
        # Tenant visibility is one shared rule (#325); this source no longer
        # carries its own comparison.
        return copy.deepcopy(_caller_visible(orders, tenant_id))

    def get_device(
        self,
        device_id: str | None,
        device_code: str | None,
        tenant_id: str | None = None,
    ) -> dict[str, Any] | None:
        for device in self.payload.get("devices", []):
            if not (
                (device_id and device.get("id") == device_id)
                or (device_code and device.get("device_code") == device_code)
            ):
                continue
            # A device row that states no tenant is not hidden by a tenant filter:
            # the device catalog is looked up by the order's tenant, and the
            # ``/diag/device`` contract binds a tenant only when one is supplied.
            # This is not the order-visibility rule — a row that *does* state a
            # tenant is judged by the shared rule like every other row.
            if not normalize_tenant(device.get("tenant_id")) or _caller_visible([device], tenant_id):
                return copy.deepcopy(device)
        return None

    def get_gun_samples(
        self,
        device: str,
        start_time: datetime,
        end_time: datetime,
        tx_serial_no: str | None,
    ) -> list[dict[str, Any]]:
        return copy.deepcopy(self.payload.get("gun_samples", []))

    def get_pile_comm_frames(
        self,
        device: str,
        start_time: datetime,
        end_time: datetime,
        *,
        codes: tuple[str, ...] = COMM_FRAME_CODES,
    ) -> list[dict[str, Any]]:
        allowed = {code.lower() for code in codes}
        rows = [
            row
            for row in self.payload.get("pile_comm_frames", [])
            if not row.get("code") or str(row.get("code")).strip().lower() in allowed
        ]
        return copy.deepcopy(rows)


@contextlib.contextmanager
def scoped_live_sources(
    settings: Settings,
    *,
    scope: QueryScope,
) -> Iterator[ScopedSources]:
    """Return a fully scope-constrained direct source set for one run.

    MySQL 按 ``scope`` 下推租户/站点/用户；TDengine 只允许订单元数据里的设备
    （经 ``DeviceGate`` seed，未 seed 时拒绝）；Redis 只统计租户归属可验证的
    消息。SSH 隧道按直连回退路径建立三条转发（与 ``direct_sources`` 一致）。
    """
    device_gate = DeviceGate()
    with _ssh_tunnel(settings, forwards=("mysql", "tdengine")) as effective:
        yield ScopedSources(
            effective,
            mysql=MySQLSource(effective, scope=scope),
            tdengine=TDengineSource(effective, allowed_devices=frozenset()),
            device_gate=device_gate,
        )


@contextlib.contextmanager
def scoped_mysql_source(settings: Settings, scope: QueryScope) -> Iterator[MySQLSource]:
    with _ssh_tunnel(settings, forwards=("mysql",)) as effective:
        yield MySQLSource(effective, scope=scope)


@contextlib.contextmanager
def mysql_site_mapper(settings: Settings) -> Iterator[SiteScopeMapper]:
    """Return the charging-library site-ownership mapper for one operation.

    站点归属映射（``ch_site.shop_id → ch_site.id``）在授权范围解析里用（运营商站点
    集合，#426）。它必须与受限直连在同一条跳板隧道内构造 ``MySQLSource``：在隧道外
    构造会绕开 ``_ssh_tunnel`` 的端口转发，直连一个 SSH 部署下不可达的数据库地址。

    只请求 ``mysql`` 一条转发：这里只需要 MySQL。按 ``permitopen`` 收紧后的 SSH
    策略多要 TDengine/Redis 转发，会让 ``ExitOnForwardFailure=yes`` 直接杀掉 ssh
    进程——于是整个管家端授权链因为一个与它无关的拒绝而 fail closed。

    ``MySQLSource`` 不带 ``scope``：归属映射自己带租户条件，与单次运行冻结的
    查询范围无关。
    """
    with _ssh_tunnel(settings, forwards=("mysql",)) as effective:
        yield MySQLSource(effective)


@contextlib.contextmanager
def _ssh_tunnel(
    settings: Settings,
    *,
    forwards: tuple[str, ...] = ("mysql", "tdengine", "redis"),
) -> Iterator[Settings]:
    """Open only the SSH forwards required by the selected source set.

    The Phase 3a production path uses ``HybridSources`` and only needs the
    TDengine forward, so it must not request MySQL / Redis forwards that the
    tightened SSH ``permitopen`` policy no longer allows. The explicit
    rollback path keeps all three direct backends available. An authorization
    helper asks for the one forward it really uses — with
    ``ExitOnForwardFailure=yes`` a forward the policy rejects kills the ssh
    process and takes the whole operation down with it.
    """
    if not settings.ssh.enabled:
        yield settings
        return

    settings.ssh.validate()
    ssh = settings.ssh
    remote_by_name = {
        "mysql": (ssh.mysql_host, ssh.mysql_port),
        "tdengine": (ssh.tdengine_host, ssh.tdengine_port),
        "redis": (ssh.redis_host, ssh.redis_port),
    }
    selected = [(name, *remote_by_name[name]) for name in forwards]

    local_ports = [_available_port() for _ in selected]
    command = [
        ssh.ssh_bin,
        "-N",
        "-o",
        "BatchMode=yes",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ServerAliveInterval=30",
        "-p",
        str(ssh.port),
        "-i",
        str(Path(ssh.key_file).expanduser()),
    ]
    for (_name, remote_host, remote_port), local_port in zip(selected, local_ports, strict=True):
        command.extend(["-L", f"127.0.0.1:{local_port}:{remote_host}:{remote_port}"])
    command.append(f"{ssh.user}@{ssh.host}")

    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    try:
        for port in local_ports:
            _wait_for_port(port, process, settings.safety.query_timeout_seconds)
        effective = copy.deepcopy(settings)
        for (name, _remote_host, _remote_port), local_port in zip(selected, local_ports, strict=True):
            if name == "mysql":
                effective.mysql = replace(effective.mysql, host="127.0.0.1", port=local_port)
            elif name == "tdengine":
                effective.tdengine = replace(effective.tdengine, url=f"http://127.0.0.1:{local_port}")
            elif name == "redis":
                effective.redis = replace(effective.redis, host="127.0.0.1", port=local_port)
        yield effective
    finally:
        process.terminate()
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=3)
        if process.poll() is None:
            process.kill()


def _wait_for_port(port: int, process: subprocess.Popen[str], timeout_seconds: int) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            stderr = process.stderr.read().strip() if process.stderr else ""
            raise SourceError(f"SSH 隧道启动失败: {stderr or 'ssh exited'}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.1)
    raise SourceError("SSH 隧道启动超时")


def _available_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _safe_identifier(value: str) -> str:
    if not SAFE_IDENTIFIER.fullmatch(value):
        raise ValueError(f"非法数据库标识符: {value!r}")
    return value


def _safe_literal(value: str | None) -> str:
    if value is None or not SAFE_VALUE.fullmatch(value) or "--" in value:
        raise ValueError("查询值包含不允许的字符")
    return value


#: URL 插值的传输层白名单（比 ``SAFE_VALUE`` 多一个 ``+``)：同样是注入防护,
#: 不是标识符语法（#606）。
SAFE_HTTP_PARAM = re.compile(r"^[A-Za-z0-9_.:+-]{1,128}$")


_ROLE_ACCOUNT = re.compile(r"`(?P<name>[A-Za-z0-9_.:-]{1,128})`@`(?P<host>[A-Za-z0-9_.:%*-]{1,255})`")


def _format_time(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
