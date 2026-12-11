"""用内存关系库执行取证查询，核对数据而非仅匹配 SQL 字串。"""

import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from aiops_diagnostics.data.periodic_availability_source import TEXT_CHARS, read_baseline
from aiops_diagnostics.data.sources import MySQLSource, SourceError
from aiops_diagnostics.identity.query_scope import QueryScope
from aiops_diagnostics.operator import periodic_availability_evidence as ev
from aiops_diagnostics.operator.periodic_availability import build_report

NOW = datetime(2026, 1, 15, 12, tzinfo=UTC)
LO = NOW - timedelta(days=1)
HI = NOW + timedelta(days=1)


class SQL:
    def __init__(self, db):
        self.db = db

    def execute(self, stmt, args):
        if "iot_device_failure_records" in stmt:
            assert "UNION" not in stmt.upper() and "JOIN" not in stmt.upper()
        self.cur = self.db.execute(stmt.replace("%s", "?").replace("LEFT(", "TEXTLEFT("), args)

    def fetchall(self):
        return [dict(r) for r in self.cur.fetchall()]

    def fetchone(self):
        row = self.cur.fetchone()
        return dict(row) if row else None


@pytest.fixture
def mysql():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.create_function("TEXTLEFT", 2, lambda text, n: text[:n] if text else text)
    db.executescript("""
    CREATE TABLE ch_site(id,name,tenant_id);
    CREATE TABLE iot_charging_device(id,tenant_id,site_id,device_type_id,protocol,enable_status,
      device_code,operation_type,fireware_version,spec,brand);
    CREATE TABLE iot_charging_child_device(id,tenant_id,parent_device_id,device_code,enable_status);
    CREATE TABLE ch_device_type(id,tenant_id,operation_type,type,name,pile_brand,pile_type,child_device_num,
       pile_power,gun_voltage_upper,gun_voltage_floor,gun_rated_current,gun_power);
    CREATE TABLE ch_order_info(id,order_no,tenant_id,site_id,device_id,device_type_id,is_test,
      created_time,stop_time,status,type,balance_insufficient_stop,stopped_reason_content,
      transaction_id,total_amount,tx_data,last_report_message,child_device_id);
    CREATE TABLE iot_device_failure_records(id,tenant_id,site_id,device_id,operation_type,
      device_code,child_device_id,child_device_code,error_code,error_reason,firmware_version,fault_time,recover_time);
    CREATE TABLE iot_device_offline_monitor(id,tenant_id,site_id,device_id,operation_type,
      offline_time,recover_time,spec,device_code);
    INSERT INTO ch_site VALUES('s','北站','t');
    INSERT INTO iot_charging_device VALUES
      ('d','t','s','model','ocpp',1,'D',1,'v','dc','b'),
      ('other','other','s','model','ocpp',1,'D',1,'x','x','x'),
      ('hidden','t','hidden','model','ocpp',1,'D',1,'x','x','x'),
      ('test','t','s','model','ocpp',1,'D',2,'x','x','x'),
      ('off','t','s','model','ocpp',0,'D',1,'x','x','x');
    INSERT INTO iot_charging_child_device VALUES
      ('g','t','d','G',1), ('idle','t','d','G2',1), ('disabled','t','d','G3',0),
      ('outside','other','d','XX',1), ('wrong-parent','t','other','XX',1),
      ('hidden-g','t','hidden','XX',1), ('test-g','t','test','XX',1), ('off-g','t','off','XX',1);
    INSERT INTO ch_device_type VALUES('model','t',1,1,'dc','b',1,2,80,600,200,125,40),
      ('model','other',1,1,'secret','bad',1,1,1,1,1,1,1);
    INSERT INTO iot_device_offline_monitor VALUES(2,'t','s','d',1,'2026-01-15 09:00',NULL,'dc-off','D');
    INSERT INTO iot_device_failure_records VALUES
      (3,'t','s','d',1,'D','g','G','e','r','v','2026-01-15 10:00',NULL),
      (4,'t','s','ignored',2,'D','g','G','e','r','v','2026-01-15 10:00',NULL),
      (5,'other','s','other',1,'D','g','G','e','r','v','2026-01-15 10:00',NULL),
      (6,'t','bad','hidden',1,'D','g','G','e','r','v','2026-01-15 10:00',NULL);
    """)
    db.execute(
        "INSERT INTO ch_order_info VALUES (1,'o','t','s','d','model',0,'2026-01-15 11:00',"
        "NULL,5,0,0,'err','x',2,?,?,'g')",
        ["a" * 700, "b" * 700],
    )
    for field in (
        "error_time",
        "error_info",
        "stopped_reason_code",
        "is_receive_tx_data",
        "meter_start",
        "meter_end",
        "electricity",
        "voltage",
        "device_protocol",
    ):
        db.execute(f"ALTER TABLE ch_order_info ADD {field}")
    for field in ("protocol", "status"):
        db.execute(f"ALTER TABLE iot_device_offline_monitor ADD {field}")
    source = MySQLSource(
        SimpleNamespace(mysql=SimpleNamespace(database="diag", timezone="UTC")), QueryScope("t", ("s",), None)
    )

    @contextmanager
    def cursor(*, consistent_snapshot):
        assert consistent_snapshot
        yield SQL(db)

    source._cursor = cursor
    yield source, db
    db.close()


def test_timeline_spatial_and_snapshot(mysql):
    source, _ = mysql
    timeline = ev.evidence_individual_timeline(source, "d", LO, HI)
    assert [r["event_kind"] for r in timeline] == ["order", "fault", "offline"]
    spatial = ev.evidence_site_spatial(source, "s", NOW, limit=1)
    assert (
        spatial["device_count"]
        == spatial["concurrent_fault_devices"]
        == spatial["concurrent_offline_devices"]
        == 1
    )
    assert spatial["devices"] == [{"device_id": "d", "device_code": "D", "fault": True, "offline": True}]
    assert [
        r["event_kind"]
        for r in ev.evidence_site_spatial(source, "s", window_start=LO, window_end=HI)["events"]
    ] == ["offline", "fault"]
    assert [
        r["event_kind"] for r in ev.evidence_individual_timeline(source, "d", LO, HI, ascending=True)
    ] == ["offline", "fault", "order"]
    assert [
        r["event_kind"] for r in ev.evidence_individual_timeline(source, "d", LO, HI, child_device_id="x")
    ] == ["offline"]
    assert all(set(ev._EVENT_FIELDS) <= r.keys() for r in timeline)
    (row,) = ev.evidence_raw_order_snapshot(source, "o")
    assert {
        "error_time",
        "error_info",
        "electricity",
        "voltage",
        "is_receive_tx_data",
        "stopped_reason_code",
        "meter_start",
        "meter_end",
        "device_protocol",
        "device_type_id",
    } <= row.keys()
    assert row["tx_data"] == "a" * TEXT_CHARS and row["last_report_message"] == "b" * TEXT_CHARS
    assert ev.evidence_raw_order_snapshot(source, "o' OR 1=1 --") == []
    with pytest.raises(ValueError):
        ev.evidence_individual_timeline(source, "d", LO, HI, limit=51)


def test_attributes_and_model_fallback(mysql):
    source, db = mysql
    for attr, expected in {"protocol": "ocpp", "firmware_version": "v", "spec": "dc", "brand": "b"}.items():
        assert ev.evidence_batch_attributes(source, attr) == [
            {"attribute_value": expected, "device_count": 1}
        ]
    with pytest.raises(ValueError):
        ev.evidence_batch_attributes(source, "brand;SELECT")
    assert ev.evidence_physical_specs(source, device_type_id="model")[0]["spec"] == "dc"
    for table in ("iot_charging_device", "ch_order_info", "iot_device_offline_monitor"):
        (info,) = ev.evidence_physical_specs(source, device_id="d")
        assert info["source"] == table
        db.execute("DELETE FROM " + table)
    assert ev.evidence_physical_specs(source, device_id="d") == []


@pytest.mark.parametrize("scope", [QueryScope("t", ("hidden",), None), QueryScope("t", None, "self")])
def test_tools_do_not_open_sql_for_invisible_sites(mysql, scope):
    source, _ = mysql
    source.scope = scope
    source._cursor = lambda **kw: pytest.fail("empty scope opened SQL")
    sites = ("s",)
    assert ev.evidence_individual_timeline(source, "d", LO, HI, site_ids=sites) == []
    assert ev.evidence_site_spatial(source, "s", NOW)["devices"] == []
    assert ev.evidence_batch_attributes(source, "spec", site_ids=sites) == []
    assert ev.evidence_physical_specs(source, device_type_id="model", site_ids=sites) == []
    assert ev.evidence_raw_order_snapshot(source, "o", site_ids=sites) == []
    assert not any(read_baseline(source, sites, LO, HI).values())


def test_baseline_counts_the_idle_gun_and_merges_overlapping_fault(mysql):
    source, db = mysql
    start = NOW - timedelta(hours=1)
    db.execute("UPDATE iot_device_offline_monitor SET offline_time='2026-01-15 11:00:00'")
    db.execute("UPDATE iot_device_failure_records SET fault_time='2026-01-15 11:15:00'")
    db.execute("UPDATE ch_order_info SET created_time='2026-01-15 11:10:00'")
    rows = read_baseline(source, ("s", "hidden"), start, NOW)
    assert {row["child_device_id"] for row in rows["assets"]} == {"g", "idle"}
    report = build_report(**rows, window_start=start, window_end=NOW, period_type="daily")
    assert report["total_operational_guns"] == 2
    assert report["total_valid_orders"] == 1
    assert report["unavailable_gun_seconds"] == 7200
    assert report["device_time_availability"] == 0
    (site,) = report["sites"]
    assert site["guns_by_vehicle_type"] == {"four_wheel": 2}
    assert site["site_name"] == "北站"
    assert len(site["fault_clusters"]) == len(site["continuously_offline_devices"]) == 1


@pytest.mark.parametrize("field", ["tenant_id", "child_tenant_id", "site_id"])
def test_asset_scope_drift_rejects_entire_report(mysql, monkeypatch, field):
    source, _ = mysql
    fetch = SQL.fetchall

    def drift(cursor):
        rows = fetch(cursor)
        rows[0][field] = "outside"
        return rows

    monkeypatch.setattr(SQL, "fetchall", drift)
    with pytest.raises(SourceError, match="超出授权范围"):
        read_baseline(source, ("s",), LO, HI)


def test_batch_events_and_physical_and_sensitive_fields(mysql):
    source, db = mysql
    for target in ("fault", "offline"):
        (r,) = ev.evidence_batch_attributes(source, "spec", target=target, window_start=LO, window_end=HI)
        assert r == dict(
            attribute_value="dc",
            total_operational_devices=1,
            affected_devices=1,
            event_count=1,
            unrecovered_count=1,
            top_error_codes=["e"] if target == "fault" else [],
        )
    (model,) = ev.evidence_physical_specs(source, spec="dc")
    assert (model["vehicle_type"], model["gun_voltage_floor"], model["gun_rated_current"]) == (
        "four_wheel",
        200,
        125,
    )
    assert ev.evidence_physical_specs(source, spec="secret") == []
    db.execute(
        "UPDATE ch_order_info SET tx_data=?,error_info=?",
        (
            '{"password":"internal-value","note":"' + ("x" * 700) + '","status":"ok"}',
            "[E001] 枪头过温 token=internal-value",
        ),
    )
    (snapshot,) = ev.evidence_raw_order_snapshot(source, "o")
    assert "internal-value" not in str(snapshot)
    assert snapshot["tx_data"] != "[报文不完整，已隐藏]" and len(snapshot["tx_data"]) == TEXT_CHARS
    assert snapshot["error_info"].startswith("[E001] 枪头过温")


def test_snowflake_ids_and_aware_recover_time_preserved(mysql):
    source, db = mysql
    sid = "1900000000000000101"
    did = "1823456789012345678"
    cid = "1823456789012345679"
    dcode = "20260611010121"
    ono = "2026113012345678901"
    tid = "1700000000000000099"
    source.scope = QueryScope("t", (sid,), None)
    db.execute("INSERT INTO ch_site VALUES(?,'南站','t')", (sid,))
    db.execute(
        "INSERT INTO iot_charging_device VALUES(?,'t',?,?,'ocpp',1,?,1,'v2','dc','br')",
        (did, sid, tid, dcode),
    )
    db.execute("INSERT INTO ch_device_type VALUES(?,'t',1,1,'br','FastDC',2,1,120,1000,200,250,60)", (tid,))
    db.execute(
        "INSERT INTO iot_device_failure_records VALUES(1823456789012345601,'t',?,?,1,?,?, 'G1','E1',"
        "'[OCPP] GroundFault','v2','2026-01-15 10:00:00','2026-01-15T10:30:00+00:00')",
        (sid, did, dcode, cid),
    )
    db.execute(
        "INSERT INTO ch_order_info VALUES(1823456789012345602,?,'t',?,?,?,0,'2026-01-15 11:00:00',"
        "NULL,5,0,0,'[E9] 停止','1823456789012345603',12.5,'{}','{}',?,NULL,"
        "'[E9] 过流','E9',1,0,1,1,400,'ocpp')",
        (ono, sid, did, tid, cid),
    )
    timeline = ev.evidence_individual_timeline(source, did, LO, HI, ascending=True)
    assert timeline[0]["device_id"] == did and timeline[0]["site_id"] == sid
    assert timeline[0]["error_reason"] == "[OCPP] GroundFault"
    assert timeline[1]["order_no"] == ono and timeline[1]["error_info"] == "[E9] 过流"
    (snap,) = ev.evidence_raw_order_snapshot(source, ono)
    assert (snap["order_no"], snap["site_id"], snap["device_id"], snap["device_type_id"]) == (
        ono,
        sid,
        did,
        tid,
    )
    (batch,) = ev.evidence_batch_attributes(source, "spec", target="fault", window_start=LO, window_end=HI)
    assert batch["affected_devices"] == 1 and batch["unrecovered_count"] == 0

    # 窗口空间并发：两台桩非重叠离线时 concurrent_offline_devices 为 1，重叠时为 2。
    d2 = "1823456789012345680"
    db.execute(
        "INSERT INTO iot_device_offline_monitor VALUES"
        "(1001,'t',?,?,1,'2026-01-15 01:00:00','2026-01-15 01:05:00','dc','D1','ocpp',1),"
        "(1002,'t',?,?,1,'2026-01-15 02:00:00','2026-01-15 02:05:00','dc','D2','ocpp',1)",
        (sid, did, sid, d2),
    )
    non_overlap = ev.evidence_site_spatial(
        source,
        sid,
        window_start=datetime(2026, 1, 15, 0, tzinfo=UTC),
        window_end=datetime(2026, 1, 15, 3, tzinfo=UTC),
    )
    assert non_overlap["device_count"] == 2 and non_overlap["concurrent_offline_devices"] == 1
    db.execute(
        "INSERT INTO iot_device_offline_monitor VALUES"
        "(1003,'t',?,?,1,'2026-01-15 02:02:00','2026-01-15 02:04:00','dc','D1','ocpp',1)",
        (sid, did),
    )
    overlap = ev.evidence_site_spatial(
        source,
        sid,
        window_start=datetime(2026, 1, 15, 0, tzinfo=UTC),
        window_end=datetime(2026, 1, 15, 3, tzinfo=UTC),
    )
    assert overlap["concurrent_offline_devices"] == 2

    # 故障固件批次按事件发生时 firmware_version 分组，设备后续升级不改写历史告警版本归属。
    db.execute("UPDATE iot_charging_device SET fireware_version='v3' WHERE id=?", (did,))
    fw_rows = {
        r["attribute_value"]: r
        for r in ev.evidence_batch_attributes(
            source, "firmware_version", target="fault", window_start=LO, window_end=HI
        )
    }
    assert fw_rows["v2"]["event_count"] == 1 and fw_rows["v3"]["event_count"] == 0


@pytest.mark.parametrize("scoped", [True, False])
def test_baseline_keeps_metadata_for_a_fact_site_beyond_the_site_listing_limit(mysql, monkeypatch, scoped):
    from aiops_diagnostics.data import periodic_availability_source

    source, db = mysql
    monkeypatch.setattr(periodic_availability_source, "REPORT_ROWS", 5)
    source.scope = QueryScope("t", ("s",) if scoped else None, None)
    db.execute("ALTER TABLE ch_site ADD address")
    db.execute("ALTER TABLE ch_site ADD province_code")
    db.execute("DELETE FROM ch_site")
    db.executemany(
        "INSERT INTO ch_site(id,name,tenant_id) VALUES(?, '旧站', 't')", [(f"retired-{i}",) for i in range(6)]
    )
    db.execute(
        "INSERT INTO ch_site(id,name,tenant_id,address,province_code) VALUES (?,?,?,?,?)",
        ("s", "北站", "t", "广西南宁", 450000),
    )
    baseline = read_baseline(source, None, LO, HI)
    for key in ("assets", "orders", "faults", "offline"):
        rows = [row for row in baseline[key] if row["site_id"] == "s"]
        assert rows
        assert {(r["site_name"], r["site_address"], r["province_code"]) for r in rows} == {
            ("北站", "广西南宁", 450000)
        }
