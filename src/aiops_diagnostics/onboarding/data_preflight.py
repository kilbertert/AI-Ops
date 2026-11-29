"""目标业务环境数据面全量预检与受限修复规划器（ADR-0358 P0-1）。

集中负责在部署与正式发布前一次性暴露客户数据面缺口，避免直到公网 HTTPS 阶段才触发
``503 PLATFORM_UNAVAILABLE`` 或 ``OPERATOR_OFFLINE_UNAVAILABLE``：
1. MySQL 最小只读权限矩阵（``cloud_charging_pile``、``qumall_mall``、``qumall_upms`` 三张平台表）；
2. MySQL 必选复合索引检查（``iot_device_offline_monitor``、``ch_order_info``）；
3. 时序服务（``tsdata``）主地址与本机直连回环候选自动探测；
4. Redis 连通性与公司 UPMS 活跃租户发现；
5. 脱敏候选验收样本采样（零手机号/令牌/密码回显）。

本模块仅执行只读检查与白名单 SQL 生成，不执行任何 DDL/GRANT 写操作，也不输出任何凭据。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from dotenv import dotenv_values

#: 严格标识符白名单：用于库名、表名、索引名与只读用户名校验，阻断 SQL 注入。
_SAFE_IDENT = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_SAFE_MYSQL_HOST = re.compile(r"^[A-Za-z0-9._:%-]{1,128}$")

#: AI-Ops 运行期必需的最小只读库表集合（键为逻辑库键，值为表名元组）。
REQUIRED_MYSQL_TABLES: dict[str, tuple[str, ...]] = {
    "charging": (
        "ch_order_info",
        "iot_charging_device",
        "iot_device_offline_monitor",
        "iot_device_failure_records",
        "ch_site",
    ),
    "mall": (
        "order_info",
        "order_info_parent",
        "order_item",
        "pay_record_info",
    ),
    "upms": (
        "sys_user",
        "sys_user_role",
        "sys_role",
    ),
}

#: 运行期必选 MySQL 索引定义：(逻辑库键, 表名, 规范索引名, 前缀列元组)。
REQUIRED_MYSQL_INDEXES: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    (
        "charging",
        "iot_device_offline_monitor",
        "aiops_offline_device_time",
        ("device_id", "offline_time"),
    ),
    (
        "charging",
        "ch_order_info",
        "ch_order_info_device_id_index",
        ("device_id",),
    ),
)

#: 受限白名单允许自动生成的修复动作种类。
ALLOWED_REMEDIATION_KINDS = frozenset({"mysql_grant", "mysql_index", "tsdata_url"})

#: 常见本机回环时序服务候选（应对客户网关 ``/tsdata/**`` 路由指向失效端口的场景）。
DEFAULT_TSDATA_LOOPBACK_CANDIDATES: tuple[str, ...] = ("http://127.0.0.1:30888",)

#: 工具包数据面表/列准入预检返回契约版本（ADR-0381）。
TOOLPACK_PREFLIGHT_SCHEMA = "aiops-toolpack-preflight/1"

#: 物理库名与 data_preflight 逻辑库键之间的只读别名映射。
_TOOL_PROBE_DB_ALIASES: dict[str, tuple[str, ...]] = {
    "cloud_charging_pile": ("cloud_charging_pile", "charging"),
    "qumall_mall": ("qumall_mall", "mall"),
    "qumall_upms": ("qumall_upms", "upms"),
    "tsdata": ("tsdata",),
}

_CHECK_ID_TO_CANONICAL_DB: dict[str, str] = {
    "mysql-grants-charging": "cloud_charging_pile",
    "mysql-grants-mall": "qumall_mall",
    "mysql-grants-upms": "qumall_upms",
}

#: 商城结算取证（MySQLSource.operator_settlement_records）与结算核验共用的真实库表与列探针。
#: 列清单严格对齐 src/aiops_diagnostics/data/sources.py 实际 SELECT / WHERE SQL。
_SETTLEMENT_SCHEMA_PROBES: tuple[dict[str, Any], ...] = (
    {
        "database": "cloud_charging_pile",
        "table": "ch_order_info",
        "required_columns": (
            "id",
            "order_no",
            "tenant_id",
            "site_id",
            "status",
            "type",
            "launch_type",
            "electricity",
            "electricity_fee",
            "service_fee",
            "ds_electric_fee",
            "ds_service_fee",
            "launch_fee",
            "park_fee",
            "occupy_fee",
            "insurance_amount",
            "vat",
            "vat_fee",
            "total_amount",
            "market_amount",
            "pay_amount",
            "refund_amount",
            "refund_status",
            "reduce_balance",
            "is_pay",
            "pay_type",
            "sync_mall_order",
            "settlement_type",
        ),
        "note": "充电订单主表：锚定租户/站点范围并读取支付状态与结算模式字段",
    },
    {
        "database": "cloud_charging_pile",
        "table": "ch_site",
        "required_columns": ("id", "tenant_id", "settlement_type"),
        "note": "充电场站表：读取场站默认结算模式（settlement_type）",
    },
    {
        "database": "qumall_mall",
        "table": "order_info",
        "required_columns": (
            "id",
            "tenant_id",
            "shop_id",
            "parent_id",
            "order_no",
            "order_type",
            "order_tag",
            "is_pay",
            "status",
            "settlement_status",
            "payment_type",
            "total_amount",
            "sales_price",
            "payment_price",
            "paid_amount",
            "refund_amount",
            "platform_discount_amount",
            "platform_balance_reduce",
            "payment_coupon_price",
            "market_price",
            "shop_balance_reduce",
            "sliver_deduct_amount",
            "service_fee",
            "rate_of_payment",
            "fee_of_pay_channel",
            "commission_base_amount",
            "actual_commission",
            "settlement_amount",
            "goods_cost_amount",
            "payment_time",
            "create_time",
            "del_flag",
        ),
        "note": "商城新能源结算单（order_type='11'）：读取清分汇总、通道费、服务费与分佣基数",
    },
    {
        "database": "qumall_mall",
        "table": "order_item",
        "required_columns": (
            "id",
            "tenant_id",
            "order_id",
            "sku_code",
            "spu_name",
            "quantity",
            "status",
            "commission_flag",
            "tax_rate",
            "sales_price",
            "payment_price",
            "refund_amount",
            "payment_coupon_price",
            "platform_discount_amount",
            "platform_balance_reduce",
            "shop_balance_reduce",
            "market_price",
            "service_fee",
            "rate_of_payment",
            "commission_base_amount",
            "settlement_amount",
            "goods_cost_price",
            "del_flag",
        ),
        "note": "商城结算单明细表：读取分科目金额、commission_flag 与 goods_cost_price",
    },
    {
        "database": "qumall_mall",
        "table": "shop_info",
        "required_columns": ("id", "tenant_id", "level_id", "configs", "del_flag"),
        "note": "商城商户表：关联店铺等级（level_id）与电损比例配置（configs）",
    },
    {
        "database": "qumall_mall",
        "table": "shop_level",
        "required_columns": (
            "id",
            "tenant_id",
            "level_name",
            "settle_fee",
            "rate_of_settle_fee_for_elect",
            "settle_fee_of_elect",
            "config",
            "deleted_at",
        ),
        "note": "商城店铺等级费率表：核验等级抽成费率列及 BIGINT 软删列 deleted_at（IS NULL OR = 0）",
    },
)

#: 全量管家只读工具的数据面表/列准入探针清单（ADR-0381）。
#: 键集合由 tests/operations/test_operator_tools.py 静态锁死必须与 operator_tools.names() 完全一致；
#: 仅经 CPMS HTTP API 或纯内存基于前置证据计算的工具显式声明为 ()。
TOOL_SCHEMA_PROBES: dict[str, tuple[dict[str, Any], ...]] = {
    "cpms_order_detail": (),
    "cpms_charging_samples": (),
    "cpms_site_search": (),
    "cpms_order_tariff": (),
    "cpms_station_plan": (),
    "cpms_order_billing": (),
    "cpms_order_amount_check": (),
    "cpms_order_process_stats": (),
    "cpms_charging_timeline": (
        {
            "database": "tsdata",
            "table": "charging-gun_property",
            "required_columns": (
                "_ts",
                "device",
                "status",
                "outputVoltage",
                "outputCurrent",
                "power",
                "chargingTime",
                "chargingElectricityQuantity",
                "soc",
                "temperature",
            ),
            "note": "时序库充电枪遥测超表：核心电压/电流/功率/SOC/温度列（可选扩展列按方言自动降级）",
        },
    ),
    "cpms_device_offline": (
        {
            "database": "cloud_charging_pile",
            "table": "iot_charging_device",
            "required_columns": ("id", "tenant_id", "site_id", "device_code", "online_status"),
            "note": "充电设备台账表：校验设备当前归属与平台在线状态",
        },
        {
            "database": "cloud_charging_pile",
            "table": "iot_device_offline_monitor",
            "required_columns": ("id", "tenant_id", "device_id", "site_id", "offline_time", "recover_time"),
            "note": "设备离线监测表：读取离线/恢复时段与未闭环离线记录",
        },
        {
            "database": "cloud_charging_pile",
            "table": "ch_site",
            "required_columns": ("id", "tenant_id", "name"),
            "note": "充电场站表：关联展示场站名称",
        },
        {
            "database": "cloud_charging_pile",
            "table": "ch_order_info",
            "required_columns": (
                "order_no",
                "tenant_id",
                "device_id",
                "site_id",
                "created_time",
                "stop_time",
                "status",
            ),
            "note": "充电订单表：核算离线窗口内的异常重叠订单",
        },
    ),
    "cpms_order_communications": (
        {
            "database": "tsdata",
            "table": "charging-pile_comm",
            "required_columns": ("_ts", "device"),
            "note": "时序库桩级通讯记录表：按设备与时间窗检索通讯元数据",
        },
        {
            "database": "tsdata",
            "table": "charging-pile_event",
            "required_columns": ("_ts", "device", "event"),
            "note": "时序库桩级事件表：按设备与时间窗检索事件名",
        },
        {
            "database": "tsdata",
            "table": "charging-gun_event",
            "required_columns": ("_ts", "device", "event"),
            "note": "时序库枪级事件表：按枪编码与时间窗检索事件名",
        },
        {
            "database": "tsdata",
            "table": "charging-pile_fi",
            "required_columns": ("_ts", "device", "functionId"),
            "note": "时序库桩级指令表：按设备与时间窗检索功能标识",
        },
        {
            "database": "tsdata",
            "table": "charging-gun_fi",
            "required_columns": ("_ts", "device", "functionId"),
            "note": "时序库枪级指令表：按枪编码与时间窗检索功能标识",
        },
    ),
    "cpms_order_settlement": _SETTLEMENT_SCHEMA_PROBES,
    "cpms_order_settlement_check": _SETTLEMENT_SCHEMA_PROBES,
}


@dataclass(frozen=True, slots=True)
class PreflightCheck:
    id: str
    category: str
    state: str  # "passed" | "blocked" | "warning"
    summary: str
    detail: dict[str, Any] = field(default_factory=dict)
    remediation_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "category": self.category,
            "state": self.state,
            "summary": self.summary,
            "detail": dict(self.detail),
        }
        if self.remediation_id:
            out["remediation_id"] = self.remediation_id
        return out


@dataclass(frozen=True, slots=True)
class RemediationAction:
    id: str
    kind: str  # "mysql_grant" | "mysql_index" | "tsdata_url"
    title: str
    description: str
    auto_fixable: bool
    risk_level: str  # "low" | "medium"
    sql_statements: tuple[str, ...] = ()
    suggested_config: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "description": self.description,
            "auto_fixable": self.auto_fixable,
            "risk_level": self.risk_level,
        }
        if self.sql_statements:
            out["sql_statements"] = list(self.sql_statements)
        if self.suggested_config:
            out["suggested_config"] = dict(self.suggested_config)
        return out


def _validate_ident(value: str, label: str) -> str:
    if not isinstance(value, str) or not _SAFE_IDENT.fullmatch(value):
        raise ValueError(f"invalid {label}")
    return value


def _validate_mysql_host(value: str) -> str:
    if not isinstance(value, str) or not _SAFE_MYSQL_HOST.fullmatch(value):
        raise ValueError("invalid mysql client host")
    return value


def build_upms_grant_sql(
    mysql_user: str,
    mysql_client_host: str,
    missing_tables: list[str] | tuple[str, ...],
    *,
    upms_database: str = "qumall_upms",
) -> tuple[str, ...]:
    """仅允许为 ``qumall_upms.{sys_user,sys_user_role,sys_role}`` 生成最小 ``GRANT SELECT``。"""
    user = _validate_ident(mysql_user, "mysql_user")
    host = _validate_mysql_host(mysql_client_host)
    db = _validate_ident(upms_database, "upms_database")
    allowed = set(REQUIRED_MYSQL_TABLES["upms"])
    statements: list[str] = []
    for table in missing_tables:
        if table not in allowed:
            raise ValueError(f"table {table!r} is not in UPMS grant allowlist")
        statements.append(f"GRANT SELECT ON `{db}`.`{table}` TO '{user}'@'{host}';")
    return tuple(statements)


def build_missing_index_sql(
    missing_indexes: list[tuple[str, str, str, tuple[str, ...]]],
    *,
    charging_database: str = "cloud_charging_pile",
) -> tuple[str, ...]:
    """仅允许为白名单内离线/订单表生成在线无锁 DDL（``ALGORITHM=INPLACE, LOCK=NONE``）。"""
    db = _validate_ident(charging_database, "charging_database")
    allowed_map = {(table, index_name): cols for _, table, index_name, cols in REQUIRED_MYSQL_INDEXES}
    statements: list[str] = []
    for _, table, index_name, cols in missing_indexes:
        expected_cols = allowed_map.get((table, index_name))
        if expected_cols is None or tuple(cols) != expected_cols:
            raise ValueError(f"index {table}.{index_name} is not in index allowlist")
        cols_sql = ", ".join(f"`{col}`" for col in expected_cols)
        statements.append(
            f"ALTER TABLE `{db}`.`{table}` ADD INDEX `{index_name}` ({cols_sql}), "
            "ALGORITHM=INPLACE, LOCK=NONE;"
        )
    return tuple(statements)


def has_leading_index(index_rows: list[dict[str, Any]], leading_columns: tuple[str, ...]) -> str | None:
    """检查 ``SHOW INDEX`` 结果中是否存在前缀列匹配的索引，命中返回索引名。"""
    by_name: dict[str, dict[int, str]] = {}
    for row in index_rows:
        key_name = str(row.get("Key_name") or row.get("key_name") or "")
        col_name = str(row.get("Column_name") or row.get("column_name") or "").lower()
        seq = int(row.get("Seq_in_index") or row.get("seq_in_index") or 0)
        if key_name and col_name and seq >= 1:
            by_name.setdefault(key_name, {})[seq] = col_name
    expected = tuple(c.lower() for c in leading_columns)
    for key_name, seq_map in by_name.items():
        ordered = tuple(seq_map.get(i + 1, "") for i in range(len(expected)))
        if ordered == expected:
            return key_name
    return None


def _default_mysql_probe(
    mysql_cfg: dict[str, Any],
    databases: dict[str, str],
    *,
    discover_samples: bool,
) -> dict[str, Any]:
    import pymysql

    host = str(mysql_cfg.get("host") or "").strip()
    port = int(mysql_cfg.get("port") or 3306)
    user = str(mysql_cfg.get("user") or "").strip()
    password = str(mysql_cfg.get("password") or "")
    if not host or not user or not password:
        return {"connected": False, "error": "MYSQL_CREDENTIALS_MISSING"}
    try:
        conn = pymysql.connect(
            host=host,
            port=port,
            user=user,
            password=password,
            charset="utf8mb4",
            connect_timeout=5,
            read_timeout=10,
            write_timeout=5,
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=False,
        )
    except Exception as exc:
        return {"connected": False, "error": type(exc).__name__}

    client_host = "%"
    table_grants: dict[str, dict[str, bool]] = {}
    table_errors: dict[str, dict[str, int | str]] = {}
    indexes: dict[str, list[dict[str, Any]]] = {}
    samples: dict[str, list[dict[str, Any]]] = {
        "orders": [],
        "offline_devices": [],
        "consumer_orders": [],
    }
    try:
        with conn.cursor() as cur:
            try:
                cur.execute("SELECT CURRENT_USER() AS cu")
                cu_row = cur.fetchone() or {}
                cu_val = str(cu_row.get("cu") or "")
                if "@" in cu_val:
                    client_host = cu_val.rsplit("@", 1)[1].strip() or "%"
            except Exception:
                pass

            for db_key, tables in REQUIRED_MYSQL_TABLES.items():
                db_name = _validate_ident(databases[db_key], f"database[{db_key}]")
                table_grants[db_key] = {}
                table_errors[db_key] = {}
                for tbl in tables:
                    _validate_ident(tbl, "table")
                    try:
                        cur.execute(f"SELECT 1 FROM `{db_name}`.`{tbl}` LIMIT 0")
                        cur.fetchall()
                        table_grants[db_key][tbl] = True
                    except Exception as exc:
                        table_grants[db_key][tbl] = False
                        code = exc.args[0] if getattr(exc, "args", None) else type(exc).__name__
                        table_errors[db_key][tbl] = code

            charging_db = _validate_ident(databases["charging"], "charging_database")
            for _, tbl, _, _ in REQUIRED_MYSQL_INDEXES:
                if table_grants.get("charging", {}).get(tbl):
                    try:
                        cur.execute(f"SHOW INDEX FROM `{charging_db}`.`{tbl}`")
                        indexes[tbl] = list(cur.fetchall())
                    except Exception:
                        indexes[tbl] = []

            if discover_samples and table_grants.get("charging", {}).get("ch_order_info"):
                try:
                    cur.execute(
                        f"SELECT order_no, device_id, status, created_time "
                        f"FROM `{charging_db}`.`ch_order_info` "
                        "WHERE order_no IS NOT NULL AND order_no != '' "
                        "ORDER BY created_time DESC LIMIT 3"
                    )
                    samples["orders"] = [
                        {
                            "order_no": str(r.get("order_no") or ""),
                            "device_id": str(r.get("device_id") or ""),
                            "status": r.get("status"),
                            "created_time": str(r.get("created_time") or ""),
                        }
                        for r in cur.fetchall()
                    ]
                except Exception:
                    pass
            if discover_samples and table_grants.get("charging", {}).get("iot_device_offline_monitor"):
                try:
                    cur.execute(
                        f"SELECT device_id, MAX(offline_time) AS latest_offline_time, "
                        "COUNT(*) AS event_count "
                        f"FROM `{charging_db}`.`iot_device_offline_monitor` "
                        "WHERE device_id IS NOT NULL AND device_id != '' "
                        "GROUP BY device_id ORDER BY latest_offline_time DESC LIMIT 3"
                    )
                    samples["offline_devices"] = [
                        {
                            "device_id": str(r.get("device_id") or ""),
                            "latest_offline_time": str(r.get("latest_offline_time") or ""),
                            "event_count": int(r.get("event_count") or 0),
                        }
                        for r in cur.fetchall()
                    ]
                except Exception:
                    pass
            if discover_samples and table_grants.get("charging", {}).get("ch_order_info"):
                try:
                    cur.execute(
                        f"SELECT order_no, user_id, status, created_time "
                        f"FROM `{charging_db}`.`ch_order_info` "
                        "WHERE user_id IS NOT NULL AND user_id != '' AND order_no IS NOT NULL "
                        "ORDER BY created_time DESC LIMIT 3"
                    )
                    samples["consumer_orders"] = [
                        {
                            "order_no": str(r.get("order_no") or ""),
                            "user_id_suffix": str(r.get("user_id") or "")[-4:],
                            "status": r.get("status"),
                            "created_time": str(r.get("created_time") or ""),
                        }
                        for r in cur.fetchall()
                    ]
                except Exception:
                    pass
    finally:
        try:
            conn.rollback()
        finally:
            conn.close()

    return {
        "connected": True,
        "client_host": client_host,
        "table_grants": table_grants,
        "table_errors": table_errors,
        "indexes": indexes,
        "samples": samples,
    }


def _default_tsdata_probe(url: str) -> dict[str, Any]:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return {"url": url, "reachable": False, "status": 0, "reason": "INVALID_URL"}
    probe_url = url.rstrip("/") + "/api/v1/health"
    req = Request(probe_url, method="GET")
    try:
        with urlopen(req, timeout=4) as resp:
            return {"url": url, "reachable": True, "status": int(resp.status)}
    except HTTPError as exc:
        # 任何非 502/503/504 的 HTTP 响应（含 401/404/405）均证明端口与服务进程存活。
        alive = exc.code not in {502, 503, 504}
        return {"url": url, "reachable": alive, "status": int(exc.code)}
    except (URLError, TimeoutError, OSError) as exc:
        return {"url": url, "reachable": False, "status": 0, "reason": type(exc).__name__}


def _default_redis_probe(redis_cfg: dict[str, Any]) -> dict[str, Any]:
    host = str(redis_cfg.get("host") or "").strip()
    port = int(redis_cfg.get("port") or 6379)
    password = str(redis_cfg.get("password") or "") or None
    db = int(redis_cfg.get("db") or 0)
    if not host:
        return {"reachable": False, "reason": "REDIS_HOST_MISSING"}
    try:
        import redis

        client = redis.Redis(
            host=host,
            port=port,
            password=password,
            db=db,
            socket_connect_timeout=4,
            socket_timeout=4,
        )
        ok = bool(client.ping())
        client.close()
        return {"reachable": ok}
    except Exception as exc:
        return {"reachable": False, "reason": type(exc).__name__}


def _default_upms_tenants_probe(company_gateway_url: str) -> dict[str, Any]:
    parsed = urlsplit(company_gateway_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return {"reachable": False, "tenants": [], "reason": "INVALID_URL"}
    target = company_gateway_url.rstrip("/") + "/upms/tenant/list"
    req = Request(target, method="GET", headers={"Accept": "application/json"})
    try:
        with urlopen(req, timeout=6) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
            raw_list = body.get("data") if isinstance(body, dict) else None
            tenants = []
            if isinstance(raw_list, list):
                for item in raw_list:
                    if not isinstance(item, dict):
                        continue
                    tid = str(item.get("id") or item.get("tenantId") or "").strip()
                    name = str(item.get("name") or "").strip()
                    if tid:
                        tenants.append(
                            {
                                "id": tid,
                                "name": name or tid,
                                "code": str(item.get("code") or ""),
                                "status": str(item.get("status") or ""),
                            }
                        )
            return {"reachable": True, "status": int(resp.status), "tenants": tenants}
    except HTTPError as exc:
        return {"reachable": False, "status": int(exc.code), "tenants": []}
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        return {"reachable": False, "status": 0, "tenants": [], "reason": type(exc).__name__}


def run_data_preflight(
    env_values: dict[str, str | None],
    *,
    company_gateway_url: str = "",
    tsdata_fallback_urls: tuple[str, ...] = DEFAULT_TSDATA_LOOPBACK_CANDIDATES,
    discover_samples: bool = False,
    mysql_probe: Callable[..., dict[str, Any]] | None = None,
    tsdata_probe: Callable[[str], dict[str, Any]] | None = None,
    redis_probe: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    upms_tenants_probe: Callable[[str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """执行全量只读数据面预检，返回零秘密的结构化体检单与受限修复计划。"""

    def val(key: str, default: str = "") -> str:
        return str(env_values.get(key) or default).strip()

    mysql_user = val("AIOPS_MYSQL_USER", "aiops_ro")
    databases = {
        "charging": val("AIOPS_MYSQL_DATABASE", "cloud_charging_pile"),
        "mall": val("AIOPS_MYSQL_MALL_DATABASE", "qumall_mall"),
        "upms": val("AIOPS_MYSQL_UPMS_DATABASE", "qumall_upms"),
    }
    mysql_cfg = {
        "host": val("AIOPS_MYSQL_HOST"),
        "port": int(val("AIOPS_MYSQL_PORT", "3306") or "3306"),
        "user": mysql_user,
        "password": val("AIOPS_MYSQL_PASSWORD"),
    }
    redis_cfg = {
        "host": val("AIOPS_REDIS_HOST"),
        "port": int(val("AIOPS_REDIS_PORT", "6379") or "6379"),
        "password": val("AIOPS_REDIS_PASSWORD"),
        "db": int(val("AIOPS_REDIS_DB", "0") or "0"),
    }
    configured_tsdata = val("AIOPS_GATEWAY_OPERATOR_TSDATA_URL")
    effective_gateway_url = company_gateway_url.strip() or val("AIOPS_UPMS_BASE_URL")
    if effective_gateway_url.endswith("/upms"):
        effective_gateway_url = effective_gateway_url[:-5]

    checks: list[PreflightCheck] = []
    remediations: list[RemediationAction] = []
    discovered: dict[str, Any] = {
        "tenants": [],
        "healthy_tsdata_url": None,
        "sample_candidates": {"orders": [], "offline_devices": [], "consumer_orders": []},
    }

    # 1. MySQL 连通性、最小只读权限矩阵与必选索引
    m_res = (mysql_probe or _default_mysql_probe)(mysql_cfg, databases, discover_samples=discover_samples)
    if not m_res.get("connected"):
        checks.append(
            PreflightCheck(
                id="mysql-connectivity",
                category="mysql",
                state="blocked",
                summary="MySQL 只读连接失败，请核对内网地址、端口与 aiops_ro 凭据。",
                detail={"error": str(m_res.get("error") or "CONNECT_FAILED")},
            )
        )
    else:
        checks.append(
            PreflightCheck(
                id="mysql-connectivity",
                category="mysql",
                state="passed",
                summary="MySQL 只读连接正常。",
                detail={"client_host": str(m_res.get("client_host") or "%")},
            )
        )
        client_host = str(m_res.get("client_host") or "%")
        table_grants = m_res.get("table_grants") or {}
        for db_key, label in (
            ("charging", "充电业务库（cloud_charging_pile）"),
            ("mall", "商城订单库（qumall_mall）"),
            ("upms", "UPMS 平台身份库（qumall_upms）"),
        ):
            grants_map = table_grants.get(db_key) or {}
            missing = [t for t in REQUIRED_MYSQL_TABLES[db_key] if not grants_map.get(t)]
            if not missing:
                checks.append(
                    PreflightCheck(
                        id=f"mysql-grants-{db_key}",
                        category="mysql",
                        state="passed",
                        summary=f"{label}最小只读权限齐全。",
                        detail={"database": databases[db_key], "tables": list(REQUIRED_MYSQL_TABLES[db_key])},
                    )
                )
            else:
                rem_id: str | None = None
                if db_key == "upms":
                    rem_id = "mysql_upms_select_grants"
                    sqls = build_upms_grant_sql(
                        mysql_user, client_host, missing, upms_database=databases["upms"]
                    )
                    remediations.append(
                        RemediationAction(
                            id=rem_id,
                            kind="mysql_grant",
                            title="补齐 UPMS 三张身份表的最小只读 SELECT 权限",
                            description=(
                                "正式公网 /v1/assistant/questions 需通过 aiops_ro 只读解析平台角色，"
                                "缺失将导致公网接口返回 503 PLATFORM_UNAVAILABLE。"
                            ),
                            auto_fixable=True,
                            risk_level="low",
                            sql_statements=sqls,
                        )
                    )
                checks.append(
                    PreflightCheck(
                        id=f"mysql-grants-{db_key}",
                        category="mysql",
                        state="blocked",
                        summary=f"{label}缺少只读表权限：{', '.join(missing)}。",
                        detail={"database": databases[db_key], "missing_tables": missing},
                        remediation_id=rem_id,
                    )
                )

        indexes_map = m_res.get("indexes") or {}
        missing_idx_specs: list[tuple[str, str, str, tuple[str, ...]]] = []
        for db_key, tbl, idx_name, cols in REQUIRED_MYSQL_INDEXES:
            if not (table_grants.get(db_key) or {}).get(tbl):
                continue
            matched = has_leading_index(indexes_map.get(tbl) or [], cols)
            if matched:
                checks.append(
                    PreflightCheck(
                        id=f"mysql-index-{tbl}",
                        category="mysql",
                        state="passed",
                        summary=f"表 {tbl} 必选查询索引已就绪（命中 {matched}）。",
                        detail={"table": tbl, "matched_index": matched, "columns": list(cols)},
                    )
                )
            else:
                missing_idx_specs.append((db_key, tbl, idx_name, cols))
                checks.append(
                    PreflightCheck(
                        id=f"mysql-index-{tbl}",
                        category="mysql",
                        state="blocked",
                        summary=f"表 {tbl} 缺少复合索引 ({', '.join(cols)})，设备离线/订单诊断将被安全拦截。",
                        detail={"table": tbl, "expected_index": idx_name, "columns": list(cols)},
                        remediation_id="mysql_required_indexes",
                    )
                )
        if missing_idx_specs:
            remediations.append(
                RemediationAction(
                    id="mysql_required_indexes",
                    kind="mysql_index",
                    title="在线无锁补建离线/订单查询索引",
                    description="使用 ALGORITHM=INPLACE, LOCK=NONE 在线建索引，不锁业务表。",
                    auto_fixable=True,
                    risk_level="low",
                    sql_statements=build_missing_index_sql(
                        missing_idx_specs, charging_database=databases["charging"]
                    ),
                )
            )
        if discover_samples and isinstance(m_res.get("samples"), dict):
            discovered["sample_candidates"] = m_res["samples"]

    # 2. TSData 主备通路探测（自动发现本机直连回环端口）
    ts_probe = tsdata_probe or _default_tsdata_probe
    ts_candidates: list[str] = []
    if configured_tsdata:
        ts_candidates.append(configured_tsdata)
    for fb in tsdata_fallback_urls:
        if fb and fb not in ts_candidates:
            ts_candidates.append(fb)

    if not ts_candidates:
        checks.append(
            PreflightCheck(
                id="tsdata-connectivity",
                category="tsdata",
                state="blocked",
                summary="未配置时序服务地址（AIOPS_GATEWAY_OPERATOR_TSDATA_URL）。",
            )
        )
    else:
        primary_res = ts_probe(ts_candidates[0])
        if primary_res.get("reachable"):
            discovered["healthy_tsdata_url"] = ts_candidates[0]
            checks.append(
                PreflightCheck(
                    id="tsdata-connectivity",
                    category="tsdata",
                    state="passed",
                    summary="时序服务（tsdata）主地址可达。",
                    detail={"url": ts_candidates[0], "status": primary_res.get("status", 0)},
                )
            )
        else:
            healthy_fb: dict[str, Any] | None = None
            for fb_url in ts_candidates[1:]:
                fb_res = ts_probe(fb_url)
                if fb_res.get("reachable"):
                    healthy_fb = fb_res
                    break
            if healthy_fb is not None:
                fb_url = str(healthy_fb["url"])
                discovered["healthy_tsdata_url"] = fb_url
                remediations.append(
                    RemediationAction(
                        id="tsdata_switch_loopback",
                        kind="tsdata_url",
                        title="切换时序服务至本机直连回环端口",
                        description=(f"配置的主地址不可达，但自动探测到本机回环时序服务 {fb_url} 可用。"),
                        auto_fixable=True,
                        risk_level="low",
                        suggested_config={"AIOPS_GATEWAY_OPERATOR_TSDATA_URL": fb_url},
                    )
                )
                checks.append(
                    PreflightCheck(
                        id="tsdata-connectivity",
                        category="tsdata",
                        state="blocked",
                        summary=f"时序服务主地址不可达，已发现可用本机回环地址 {fb_url}。",
                        detail={
                            "configured_url": ts_candidates[0],
                            "healthy_fallback_url": fb_url,
                        },
                        remediation_id="tsdata_switch_loopback",
                    )
                )
            else:
                checks.append(
                    PreflightCheck(
                        id="tsdata-connectivity",
                        category="tsdata",
                        state="blocked",
                        summary="时序服务主地址与本机回环候选均不可达。",
                        detail={"probed_urls": ts_candidates},
                    )
                )

    # 3. Redis 连通性
    r_res = (redis_probe or _default_redis_probe)(redis_cfg)
    checks.append(
        PreflightCheck(
            id="redis-connectivity",
            category="redis",
            state="passed" if r_res.get("reachable") else "blocked",
            summary="Redis 连通正常。" if r_res.get("reachable") else "Redis 连接失败。",
            detail={} if r_res.get("reachable") else {"reason": str(r_res.get("reason") or "FAILED")},
        )
    )

    # 4. 公司 UPMS 租户清单发现（仅当提供 company_gateway_url 时检查）
    if effective_gateway_url:
        u_res = (upms_tenants_probe or _default_upms_tenants_probe)(effective_gateway_url)
        tenants = u_res.get("tenants") or []
        discovered["tenants"] = tenants
        if u_res.get("reachable"):
            checks.append(
                PreflightCheck(
                    id="upms-tenant-discovery",
                    category="upms",
                    state="passed" if tenants else "warning",
                    summary=f"已自动发现 {len(tenants)} 个客户租户。"
                    if tenants
                    else "UPMS 可达但租户列表为空。",
                    detail={"tenant_count": len(tenants)},
                )
            )
        else:
            checks.append(
                PreflightCheck(
                    id="upms-tenant-discovery",
                    category="upms",
                    state="warning",
                    summary="未能通过公司网关拉取租户列表，请确认 API 域名或网络可达。",
                    detail={"status": int(u_res.get("status") or 0)},
                )
            )

    overall = "blocked" if any(c.state == "blocked" for c in checks) else "passed"
    return {
        "schema": "aiops-data-preflight/1",
        "state": overall,
        "ready": overall == "passed",
        "checks": [c.to_dict() for c in checks],
        "remediations": [r.to_dict() for r in remediations],
        "discovered": discovered,
    }


def run_data_preflight_from_file(
    config_file: Path,
    *,
    company_gateway_url: str = "",
    tsdata_fallback_urls: tuple[str, ...] = DEFAULT_TSDATA_LOOPBACK_CANDIDATES,
    discover_samples: bool = False,
) -> dict[str, Any]:
    """从受控 ``0600`` 环境文件加载配置并执行数据面预检；绝不回显文件内容或凭据。"""
    from aiops_diagnostics.common.private_files import validate_private_file

    validate_private_file(config_file)
    values = dotenv_values(config_file, interpolate=False)
    return run_data_preflight(
        dict(values),
        company_gateway_url=company_gateway_url,
        tsdata_fallback_urls=tsdata_fallback_urls,
        discover_samples=discover_samples,
    )


def _extract_preflight_db_aliases(preflight_report: Mapping[str, Any] | None) -> dict[str, tuple[str, ...]]:
    """从既有 data_preflight 体检单提取客户自定义物理库名与规范库名的只读映射。"""
    if not isinstance(preflight_report, Mapping):
        return {}
    raw_checks = preflight_report.get("checks")
    if not isinstance(raw_checks, list):
        return {}
    aliases: dict[str, list[str]] = {}
    for check in raw_checks:
        if not isinstance(check, Mapping):
            continue
        canonical = _CHECK_ID_TO_CANONICAL_DB.get(str(check.get("id") or ""))
        if not canonical:
            continue
        detail = check.get("detail")
        if not isinstance(detail, Mapping):
            continue
        db_name = detail.get("database")
        if isinstance(db_name, str) and db_name.strip():
            bucket = aliases.setdefault(canonical, [])
            if db_name.strip() not in bucket:
                bucket.append(db_name.strip())
    return {k: tuple(v) for k, v in aliases.items()}


def _resolve_observed_tables(
    observed_tables: Mapping[str, Mapping[str, Iterable[str]]] | None,
    preflight_report: Mapping[str, Any] | None,
) -> Mapping[str, Any]:
    if isinstance(observed_tables, Mapping):
        return observed_tables
    if isinstance(preflight_report, Mapping):
        direct = preflight_report.get("observed_tables")
        if isinstance(direct, Mapping):
            return direct
        discovered = preflight_report.get("discovered")
        if isinstance(discovered, Mapping):
            nested = discovered.get("observed_tables")
            if isinstance(nested, Mapping):
                return nested
    return {}


def _lookup_observed_db_tables(
    effective_observed: Mapping[str, Any],
    database: str,
    extra_aliases: Mapping[str, tuple[str, ...]],
) -> dict[str, Any] | None:
    candidates = (*_TOOL_PROBE_DB_ALIASES.get(database, (database,)), *extra_aliases.get(database, ()))
    candidate_lowers = {name.lower() for name in candidates}
    matched_any = False
    merged: dict[str, Any] = {}
    for key, tables in effective_observed.items():
        if not isinstance(key, str) or not isinstance(tables, Mapping):
            continue
        if key in candidates or key.lower() in candidate_lowers:
            matched_any = True
            for tbl_name, cols in tables.items():
                if isinstance(tbl_name, str):
                    merged[tbl_name] = cols
    return merged if matched_any else None


def _lookup_table_columns(db_tables: Mapping[str, Any], database: str, table: str) -> Any:
    if table in db_tables:
        return db_tables[table]
    if database != "tsdata":
        target = table.lower()
        for key, cols in db_tables.items():
            if key.lower() == target:
                return cols
    return None


def evaluate_toolpack_readiness(
    observed_tables: Mapping[str, Mapping[str, Iterable[str]]] | None = None,
    *,
    preflight_report: Mapping[str, Any] | None = None,
    tools: Iterable[str] | None = None,
) -> dict[str, Any]:
    """纯只读、零秘密地评估全量（或指定子集）管家工具的数据面表/列就绪度（ADR-0381）。

    输出中的所有字符串严格取自静态 ``TOOL_SCHEMA_PROBES`` 声明与固定原因码，
    绝不回显任何来自 ``observed_tables`` 或 ``preflight_report`` 的未知键、主机地址、
    凭据或业务行数据。
    """
    if tools is None:
        selected_tools = tuple(sorted(TOOL_SCHEMA_PROBES))
    else:
        chosen: set[str] = set()
        for name in tools:
            if not isinstance(name, str) or name not in TOOL_SCHEMA_PROBES:
                raise ValueError(f"unknown operator tool: {name!r}")
            chosen.add(name)
        selected_tools = tuple(sorted(chosen))

    effective_observed = _resolve_observed_tables(observed_tables, preflight_report)
    extra_aliases = _extract_preflight_db_aliases(preflight_report)

    ready_tools: list[str] = []
    blocked_tools: list[dict[str, Any]] = []

    for tool_name in selected_tools:
        probes = TOOL_SCHEMA_PROBES[tool_name]
        if not probes:
            ready_tools.append(tool_name)
            continue

        missing_entries: list[dict[str, Any]] = []
        for probe in probes:
            db = str(probe["database"])
            table = str(probe["table"])
            required_columns: tuple[str, ...] = tuple(probe["required_columns"])

            db_tables = _lookup_observed_db_tables(effective_observed, db, extra_aliases)
            if db_tables is None:
                missing_entries.append(
                    {
                        "database": db,
                        "table": table,
                        "missing_columns": list(required_columns),
                        "reason": "missing_database",
                    }
                )
                continue

            raw_cols = _lookup_table_columns(db_tables, db, table)
            if raw_cols is None or isinstance(raw_cols, (str, bytes)) or not isinstance(raw_cols, Iterable):
                missing_entries.append(
                    {
                        "database": db,
                        "table": table,
                        "missing_columns": list(required_columns),
                        "reason": "missing_table",
                    }
                )
                continue

            if db == "tsdata":
                present = {col for col in raw_cols if isinstance(col, str)}
                missing_cols = [col for col in required_columns if col not in present]
            else:
                present = {col.lower() for col in raw_cols if isinstance(col, str)}
                missing_cols = [col for col in required_columns if col.lower() not in present]

            if missing_cols:
                missing_entries.append(
                    {
                        "database": db,
                        "table": table,
                        "missing_columns": missing_cols,
                        "reason": "missing_columns",
                    }
                )

        if missing_entries:
            blocked_tools.append({"tool": tool_name, "missing": missing_entries})
        else:
            ready_tools.append(tool_name)

    return {
        "schema": TOOLPACK_PREFLIGHT_SCHEMA,
        "total_tools": len(selected_tools),
        "ready_tools": ready_tools,
        "blocked_tools": blocked_tools,
        "all_ready": not blocked_tools,
    }
