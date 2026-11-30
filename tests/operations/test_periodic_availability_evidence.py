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
    CREATE TABLE ch_device_type(id,tenant_id,operation_type,type,spec,brand);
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
    INSERT INTO ch_device_type VALUES('model','t',1,1,'dc','b'),('model','other',1,1,'secret','bad');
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
    assert ev.evidence_site_spatial(source, "s", NOW, limit=1) == {
        "device_count": 1,
        "devices": [{"device_id": "d", "fault": 1, "offline": 1}],
    }
    (row,) = ev.evidence_raw_order_snapshot(source, "o")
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
