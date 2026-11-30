"""MySQL 只读就近场站查询与站场客服聚合单测（ZT-66892）。"""

from __future__ import annotations

import pytest

from aiops_diagnostics.common.config import Settings
from aiops_diagnostics.data.sources import MySQLSource, SourceError
from aiops_diagnostics.identity.query_scope import QueryScope


class _ScriptedCursor:
    def __init__(
        self,
        *,
        site_rows: list[dict],
        device_rows: list[dict] | None = None,
        staff_rows: list[dict] | None = None,
        device_error: Exception | None = None,
        staff_error: Exception | None = None,
    ) -> None:
        self.calls: list[tuple[str, object]] = []
        self.site_rows = site_rows
        self.device_rows = device_rows or []
        self.staff_rows = staff_rows or []
        self.device_error = device_error
        self.staff_error = staff_error
        self._last_result: list[dict] = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql: str, params=None) -> None:
        self.calls.append((sql, params))
        if "`ch_site`" in sql:
            self._last_result = list(self.site_rows)
        elif "`iot_charging_device`" in sql:
            if self.device_error is not None:
                raise self.device_error
            self._last_result = list(self.device_rows)
        elif "`sys_user`" in sql:
            if self.staff_error is not None:
                raise self.staff_error
            self._last_result = list(self.staff_rows)
        else:
            self._last_result = []

    def fetchall(self) -> list[dict]:
        return list(self._last_result)


class _ScriptedConnection:
    def __init__(self, cursor: _ScriptedCursor) -> None:
        self.fake_cursor = cursor
        self.rolled_back = False
        self.closed = False

    def cursor(self) -> _ScriptedCursor:
        return self.fake_cursor

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.closed = True


def _settings() -> Settings:
    settings = Settings.from_env()
    settings.mysql.user = "aiops_ro"
    settings.mysql.password = "readonly-secret"
    return settings


def test_nearby_sites_enforces_tenant_filters_sorting_devices_and_station_staff(monkeypatch) -> None:
    """按租户、上架/有效坐标过滤并按距离升序返回，附带设备在线数与仅脱敏昵称的站场客服。"""
    cursor = _ScriptedCursor(
        site_rows=[
            {
                "id": "1900000000000000002",
                "tenant_id": "T-1",
                "shop_id": "2900000000000000002",
                "name": "较远场站",
                "type": "1",
                "address": "广州市海珠区较远路 2 号",
                "longitude": 113.380000,
                "latitude": 23.150000,
                "contact_person": "张站长",
                "contact_phone": "13800138002",
                "service_phone_number": "400-800-0002",
                "opening_hours": "00:00-24:00",
                "station_status": 50,
            },
            {
                "id": "1900000000000000001",
                "tenant_id": "T-1",
                "shop_id": "2900000000000000001",
                "name": "最近场站",
                "type": "1",
                "address": "广州市天河区最近路 1 号",
                "longitude": 113.325000,
                "latitude": 23.107000,
                "contact_person": "李站长",
                "contact_phone": "13800138001",
                "service_phone_number": "400-800-0001",
                "opening_hours": "08:00-22:00",
                "station_status": 50,
            },
        ],
        device_rows=[
            {"site_id": "1900000000000000001", "device_count": 8, "online_device_count": 6},
            {"site_id": "1900000000000000002", "device_count": 4, "online_device_count": 4},
        ],
        staff_rows=[
            {
                "shop_id": "2900000000000000001",
                "nick_name": "小李客服",
                "phone": "13911112222",
                "username": "staff_li",
            },
        ],
    )
    conn = _ScriptedConnection(cursor)
    monkeypatch.setattr("aiops_diagnostics.data.sources.pymysql.connect", lambda **kwargs: conn)

    scope = QueryScope(tenant_id="T-1", site_ids=None, user_id="C-1")
    sites = MySQLSource(_settings(), scope=scope).nearby_sites(
        longitude=113.324520,
        latitude=23.106414,
        limit=5,
        max_distance_km=50.0,
    )

    assert [s["site_id"] for s in sites] == ["1900000000000000001", "1900000000000000002"]
    assert sites[0]["distance_km"] < sites[1]["distance_km"]
    assert sites[0]["device_count"] == 8
    assert sites[0]["online_device_count"] == 6
    cs = sites[0]["customer_service"]
    assert cs["service_phone"] == "400-800-0001"
    assert cs["contact_person"] == "李站长"
    assert cs["contact_phone"] == "13800138001"
    assert cs["staff_names"] == ["小李客服"]
    assert cs["has_configured_staff"] is True
    assert cs["online_status"] == "unknown"
    # 严禁暴露员工个人手机号或登录账号
    serialized = str(sites)
    assert "13911112222" not in serialized
    assert "staff_li" not in serialized

    # 验证 SQL 合同：不用 ST_Distance_Sphere、含球面盒初筛、过滤 del_flag/enable_status/show_front；
    # iot_charging_device 不引用不存在的 del_flag；sys_user 仅查 shop_id, nick_name。
    site_sql, site_params = next((sql, params) for sql, params in cursor.calls if "`ch_site`" in sql)
    assert "ST_Distance_Sphere" not in site_sql
    assert "del_flag='0'" in site_sql or "del_flag = '0'" in site_sql
    assert "enable_status=1" in site_sql or "enable_status = 1" in site_sql
    assert "COALESCE(show_front, 1)" in site_sql
    assert "latitude BETWEEN %s AND %s" in site_sql
    assert "longitude BETWEEN %s AND %s" in site_sql
    assert "ABS(latitude)" in site_sql and "ABS(longitude)" in site_sql
    assert "tenant_id=%s" in site_sql
    assert site_params[0] == pytest.approx(23.106414)
    assert site_params[2] == pytest.approx(113.324520)
    assert "T-1" in site_params
    assert site_params[-1] == 20

    device_sql = next(sql for sql, _ in cursor.calls if "`iot_charging_device`" in sql)
    assert "del_flag" not in device_sql
    assert "tenant_id=%s" in device_sql

    staff_sql = next(sql for sql, _ in cursor.calls if "`sys_user`" in sql)
    assert "is_customer=1" in staff_sql or "is_customer = 1" in staff_sql
    assert "phone" not in staff_sql.lower()
    assert "username" not in staff_sql.lower()
    assert "password" not in staff_sql.lower()
    assert conn.rolled_back and conn.closed


def test_nearby_sites_rejects_cross_tenant_row_and_requires_tenant(monkeypatch) -> None:
    """返回行 tenant_id 漂移必须 fail-closed 抛 SourceError；缺失租户禁止发 SQL。"""
    cursor = _ScriptedCursor(
        site_rows=[
            {
                "id": "SITE-LEAK",
                "tenant_id": "OTHER-TENANT",
                "shop_id": "SHOP-1",
                "name": "跨租户场站",
                "address": "越界地址",
                "longitude": 113.325,
                "latitude": 23.107,
            }
        ]
    )
    conn = _ScriptedConnection(cursor)
    monkeypatch.setattr("aiops_diagnostics.data.sources.pymysql.connect", lambda **kwargs: conn)

    with pytest.raises(SourceError) as exc_info:
        source = MySQLSource(_settings(), scope=QueryScope(tenant_id="T-1", site_ids=None, user_id="C-1"))
        source.nearby_sites(
            longitude=113.324520,
            latitude=23.106414,
        )
    assert exc_info.value.code == "mysql.tenant_mismatch"

    # 无 scope 且无 tenant_id 时拒绝查询，零 SQL
    called = []
    monkeypatch.setattr(
        "aiops_diagnostics.data.sources.pymysql.connect", lambda **kwargs: called.append(kwargs)
    )
    with pytest.raises(ValueError):
        MySQLSource(_settings()).nearby_sites(longitude=113.324520, latitude=23.106414)
    assert called == []


def test_nearby_sites_degrades_gracefully_when_device_or_upms_query_unavailable(monkeypatch) -> None:
    """环境缺少 qumall_upms.sys_user 权限或设备汇总失败时降级为空客服/空设备数，不阻塞场站返回。"""
    cursor = _ScriptedCursor(
        site_rows=[
            {
                "id": "SITE-1",
                "tenant_id": "T-1",
                "shop_id": "SHOP-1",
                "name": "可用场站",
                "address": "测试路 1 号",
                "longitude": 113.325,
                "latitude": 23.107,
                "service_phone_number": "400-800-1111",
                "contact_person": "王站长",
                "contact_phone": "",
            }
        ],
        device_error=RuntimeError("permission denied on iot_charging_device"),
        staff_error=RuntimeError("SELECT command denied for table sys_user"),
    )
    conn = _ScriptedConnection(cursor)
    monkeypatch.setattr("aiops_diagnostics.data.sources.pymysql.connect", lambda **kwargs: conn)

    source = MySQLSource(_settings(), scope=QueryScope(tenant_id="T-1", site_ids=None, user_id="C-1"))
    sites = source.nearby_sites(
        longitude=113.324520,
        latitude=23.106414,
    )
    assert len(sites) == 1
    assert sites[0]["site_id"] == "SITE-1"
    assert sites[0]["device_count"] is None
    assert sites[0]["online_device_count"] is None
    assert sites[0]["customer_service"]["service_phone"] == "400-800-1111"
    assert sites[0]["customer_service"]["staff_names"] == []
    assert sites[0]["customer_service"]["has_configured_staff"] is False
    assert sites[0]["customer_service"]["online_status"] == "unknown"


def test_nearby_sites_honors_configured_upms_database_from_env(monkeypatch) -> None:
    """AIOPS_MYSQL_UPMS_DATABASE 从环境配置透传到 sys_user 查询库名。"""
    cursor = _ScriptedCursor(
        site_rows=[
            {
                "id": "SITE-UPMS",
                "tenant_id": "T-1",
                "shop_id": "SHOP-UPMS",
                "name": "自定义身份库场站",
                "address": "测试路 9 号",
                "longitude": 113.325,
                "latitude": 23.107,
            }
        ],
        staff_rows=[{"shop_id": "SHOP-UPMS", "nick_name": "专属客服"}],
    )
    conn = _ScriptedConnection(cursor)
    monkeypatch.setattr("aiops_diagnostics.data.sources.pymysql.connect", lambda **kwargs: conn)

    monkeypatch.setenv("AIOPS_MYSQL_USER", "aiops_ro")
    monkeypatch.setenv("AIOPS_MYSQL_PASSWORD", "readonly-secret")
    monkeypatch.setenv("AIOPS_MYSQL_UPMS_DATABASE", "customer_upms")
    settings = Settings.from_env()
    assert settings.mysql.upms_database == "customer_upms"

    sites = MySQLSource(
        settings, scope=QueryScope(tenant_id="T-1", site_ids=None, user_id="C-1")
    ).nearby_sites(
        longitude=113.324520,
        latitude=23.106414,
    )
    staff_sql, staff_params = next((sql, params) for sql, params in cursor.calls if "`sys_user`" in sql)
    assert "FROM `customer_upms`.`sys_user`" in staff_sql
    assert staff_params == ["T-1", "SHOP-UPMS"]
    assert sites[0]["customer_service"]["staff_names"] == ["专属客服"]
    assert sites[0]["customer_service"]["has_configured_staff"] is True
    assert sites[0]["customer_service"]["online_status"] == "unknown"


def test_nearby_sites_supports_numeric_leading_upms_schema_and_degrades_malformed_schema(monkeypatch) -> None:
    """数字开头的合法库名（如 2026_upms）可正常查询；非法身份库名在降级块内安全跳过而不中断主查询。"""
    site_row = {
        "id": "SITE-NUM",
        "tenant_id": "T-1",
        "shop_id": "SHOP-NUM",
        "name": "数字库名场站",
        "address": "测试路 10 号",
        "longitude": 113.325,
        "latitude": 23.107,
        "service_phone_number": "400-800-2026",
    }
    numeric_cursor = _ScriptedCursor(
        site_rows=[site_row],
        staff_rows=[{"shop_id": "SHOP-NUM", "nick_name": "2026客服"}],
    )
    monkeypatch.setattr(
        "aiops_diagnostics.data.sources.pymysql.connect",
        lambda **kwargs: _ScriptedConnection(numeric_cursor),
    )
    monkeypatch.setenv("AIOPS_MYSQL_USER", "aiops_ro")
    monkeypatch.setenv("AIOPS_MYSQL_PASSWORD", "readonly-secret")
    monkeypatch.setenv("AIOPS_MYSQL_UPMS_DATABASE", "2026_upms")
    settings = Settings.from_env()
    scope = QueryScope(tenant_id="T-1", site_ids=None, user_id="C-1")
    sites = MySQLSource(settings, scope=scope).nearby_sites(longitude=113.324520, latitude=23.106414)
    staff_sql, _ = next((sql, params) for sql, params in numeric_cursor.calls if "`sys_user`" in sql)
    assert "FROM `2026_upms`.`sys_user`" in staff_sql
    assert sites[0]["customer_service"]["staff_names"] == ["2026客服"]

    # 非法库名不得阻断主站场查询，且绝不向数据库下发 sys_user SQL
    bad_cursor = _ScriptedCursor(site_rows=[site_row])
    monkeypatch.setattr(
        "aiops_diagnostics.data.sources.pymysql.connect",
        lambda **kwargs: _ScriptedConnection(bad_cursor),
    )
    monkeypatch.setenv("AIOPS_MYSQL_UPMS_DATABASE", "bad-schema; DROP")
    bad_settings = Settings.from_env()
    degraded = MySQLSource(bad_settings, scope=scope).nearby_sites(longitude=113.324520, latitude=23.106414)
    assert len(degraded) == 1
    assert degraded[0]["site_id"] == "SITE-NUM"
    assert degraded[0]["customer_service"]["service_phone"] == "400-800-2026"
    assert degraded[0]["customer_service"]["staff_names"] == []
    assert not any("`sys_user`" in sql for sql, _ in bad_cursor.calls)


@pytest.mark.parametrize(
    ("origin", "station", "expect_longitude_filter"),
    [
        ((0.0, 85.0), (21.0, 85.3305775), True),
        ((179.0, 0.0), (-179.8, 0.0), False),
        ((0.0, 89.0), (150.0, 89.5), False),
    ],
    ids=["high-latitude-edge", "antimeridian", "polar-cap"],
)
def test_nearby_sites_prefilter_keeps_stations_inside_spherical_radius(
    monkeypatch, origin, station, expect_longitude_filter
) -> None:
    """经纬度初筛不得排除仍在 200 km 球面半径内的场站。"""
    site_lon, site_lat = station

    class BoundingBoxCursor(_ScriptedCursor):
        def execute(self, sql: str, params=None) -> None:
            super().execute(sql, params)
            if "`ch_site`" not in sql:
                return
            has_lon = "longitude BETWEEN %s AND %s" in sql
            assert has_lon is expect_longitude_filter
            bounds = params[-(5 if has_lon else 3) : -1]
            if not bounds[0] <= site_lat <= bounds[1] or (has_lon and not bounds[2] <= site_lon <= bounds[3]):
                self._last_result = []

    cursor = BoundingBoxCursor(
        site_rows=[
            {"id": "SITE-1", "tenant_id": "T-1", "longitude": site_lon, "latitude": site_lat},
        ],
    )
    conn = _ScriptedConnection(cursor)
    monkeypatch.setattr("aiops_diagnostics.data.sources.pymysql.connect", lambda **kwargs: conn)
    scope = QueryScope(tenant_id="T-1", site_ids=None, user_id="C-1")
    result = MySQLSource(_settings(), scope=scope).nearby_sites(
        longitude=origin[0], latitude=origin[1], max_distance_km=200.0
    )
    assert [item["site_id"] for item in result] == ["SITE-1"]
    assert 0 < result[0]["distance_km"] < 200.0
