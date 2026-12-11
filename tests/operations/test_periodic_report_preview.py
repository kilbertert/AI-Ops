"""预览与冻结报告数字、离线安全边界及旧数据兼容性。"""

import json
import re
import shutil
import sqlite3
import subprocess
from datetime import timedelta

import pytest
from pymysql.err import OperationalError as MySQLOperationalError

from aiops_diagnostics.common.i18n import SUPPORTED_LANGUAGES
from aiops_diagnostics.data.periodic_availability_source import read_baseline
from aiops_diagnostics.operator.periodic_availability import build_report
from aiops_diagnostics.operator.periodic_availability_attribution import AttributionOutcome
from aiops_diagnostics.operator.periodic_availability_report import assemble_periodic_report
from aiops_diagnostics.operator.periodic_report_export import (
    build_periodic_summary_card,
    render_periodic_availability_report,
)
from aiops_diagnostics.operator.periodic_report_html_template import render_periodic_preview_html
from aiops_diagnostics.operator.periodic_report_i18n_packs import (
    all_ui_i18n_packs,
    preview_locale,
    ui_i18n_pack,
)
from aiops_diagnostics.operator.periodic_report_preview import build_periodic_preview_data
from operations.test_periodic_availability import DEVICE, START, fault, outage, report
from operations.test_periodic_availability_evidence import HI, LO, SQL, mysql  # noqa: F401


def args(result, language="zh"):
    return dict(
        report_id="sample",
        period_type=result["period_type"],
        window_start=result["window_start"],
        window_end=result["window_end"],
        result=result,
        language=language,
    )


def full(b, language="zh"):
    return assemble_periodic_report(
        b, AttributionOutcome("skipped_customer_edge"), language=language, generated_at=START, timezone="UTC"
    )


def multi():
    ids = ("emergency", "module", "fake", "idle", "jitter")
    assets = [
        dict(
            DEVICE,
            site_id=k,
            site_name=k,
            site_address="广东省广州市海珠区" if k == "module" else "",
            device_code=k,
            device_id=k,
            child_device_id="a",
            pile_brand="YKC1.6",
        )
        for k in ids
    ]
    return build_report(
        assets=assets,
        orders=[
            dict(DEVICE, site_id="fake", device_id="fake", status=5, order_count=6, stopped_reason_code="187")
        ],
        faults=[
            dict(fault(10, None), site_id="module", device_id="module", error_code="0x02"),
            dict(fault(0, None), site_id="emergency", device_id="emergency", error_code="0x01"),
            *(dict(fault(i, i + 1), site_id="jitter", device_id="jitter") for i in [5, 25, 60]),
        ],
        offline=[dict(outage(45, None), site_id="module", device_id="module")],
        window_start=START,
        window_end=START + timedelta(days=7),
        period_type="weekly",
    )


def test_counts_and_actions_match_frozen_report():
    result = full(multi())
    result["sections"]["site_operations"][0]["unrecovered_hardware_faults"] *= 2
    a = args(result)
    card = build_periodic_summary_card(**a)
    data = build_periodic_preview_data(**a)
    assert set(data) == {
        "meta",
        "overview",
        "dispatch",
        "focus",
        "insights",
        "assets_and_actions",
        "report_file",
    }
    o, dp = data["overview"], data["dispatch"]
    assert data["meta"]["date_end"] == "2026-07-07" and data["meta"]["generated_at"] == "2026-07-01 00:00"
    assert data["meta"]["scope_label"] == card["site_name"]
    assert card["metrics"] == dict(
        gun_time_availability=f"{o['availability_rate']:.2f}%",
        fault_free_order_rate=f"{o['order_success_rate']:.2f}%",
        unrecovered_hardware_faults=o["unrecovered_faults"],
        continuous_offline_piles=o["offline_piles"],
    )
    assert o["denoise"]["new_alerts"] == 5 and o["denoise"]["folded_fault_clusters"] == 3
    for tier, n in (("p0", 2), ("p1", 1), ("p2", 2)):
        groups = dp[tier + "_groups"]
        assert (
            dp[tier + "_count"]
            == sum(g["count"] for g in groups)
            == sum(len(g["sites"]) for g in groups)
            == n
        )
    assert {g["id"] for g in dp["p0_groups"]} == {"emergency_stop", "rectifier"}
    assert dp["idle_count"] == 1
    assert any(s["region"] == "广东省广州市" for g in dp["p0_groups"] for s in g["sites"])
    assert len(data["focus"]["fake_online_sites"]) == 1
    assert len(data["insights"]["subhealthy_devices"]) == 1
    causes = data["insights"]["root_causes"]
    assert len(causes) == 6
    assert sum(r["count"] for r in causes) == result["effective_abnormal_events"]
    assert sum(r["affected_orders"] for r in causes) == result["effective_abnormal_orders"]
    assert data["assets_and_actions"]["missing_brand_piles"] == 5
    assert data["assets_and_actions"]["brand_missing_rate"] == 100
    assert "single_site_detail" not in data["focus"]


@pytest.mark.parametrize(
    ("codes", "expected"),
    [
        ({"province_code": "450000"}, "广西"),
        ({"province_code": 450000, "city_code": "500100"}, "广西"),
        ({"city_code": "450100"}, "广西"),
        ({"province_code": "", "area_code": 450102}, "广西"),
        ({"province_code": "990000", "city_code": "500100"}, "重庆"),
        ({"province_code": "45oops", "area_code": "520102"}, "贵州"),
    ],
)
def test_region_codes_survive_report_pipeline(codes, expected):
    # 首行没有区划码，后续故障行仍须补齐冻结站点与 site_operations。
    baseline = report(
        assets=[dict(DEVICE, child_device_id="g", site_address="广东省广州市")],
        faults=[dict(fault(1, None), **codes)],
    )
    result = full(baseline)
    data = build_periodic_preview_data(**args(result))
    for key, value in codes.items():
        assert result["sites"][0][key] == value
        assert result["sections"]["site_operations"][0][key] == value
    assert data["dispatch"]["p0_groups"][0]["sites"][0]["region"] == expected


def test_region_code_without_address_and_legacy_fallback():
    result = full(report(faults=[fault(1, None)]))
    station = result["sections"]["site_operations"][0]
    station["province_code"] = "450000"
    assert (
        build_periodic_preview_data(**args(result))["dispatch"]["p0_groups"][0]["sites"][0]["region"]
        == "广西"
    )
    station.pop("province_code")
    station["site_address"] = "广东省广州市海珠区"
    for code in (None, "", "990000", "45bad", "450000.0", "４５００００", True):
        station["province_code"] = code
        assert (
            build_periodic_preview_data(**args(result))["dispatch"]["p0_groups"][0]["sites"][0]["region"]
            == "广东省广州市"
        )
    station["site_address"] = "Overseas"
    assert build_periodic_preview_data(**args(result))["dispatch"]["p0_groups"][0]["sites"][0]["region"] == ""


@pytest.mark.parametrize("legacy", [False, True])
def test_single_station_piles(legacy):
    assets = [
        dict(DEVICE, device_id=d, device_code=d, child_device_id=d, child_device_code="G-" + d)
        for d in ["A", "d", "C"]
    ]
    r = full(report(assets=assets, faults=[fault(1, None)]))
    if legacy:
        for s in (r["sites"][0], r["sections"]["site_operations"][0]):
            s.pop("device_roster")
    d = build_periodic_preview_data(**args(r))["focus"]["single_site_detail"]
    assert d["status"] == "fault"
    assert [p["status_tone"] for p in d["piles"]] == (
        ["red", "green"] if legacy else ["green", "green", "red"]
    )
    if legacy:
        assert "2" in d["piles"][-1]["pile_code"]
    else:
        assert [p["gun_code"] for p in d["piles"]] == ["G-A", "G-C", "G-d"]


@pytest.mark.parametrize("language", SUPPORTED_LANGUAGES)
def test_language_pack_and_offline_archive(language):
    packs = all_ui_i18n_packs()
    assert len(packs) == 11
    pack = ui_i18n_pack(language)
    assert pack == packs[preview_locale(language)] and pack.keys() == packs["en"].keys()
    assert len(pack) >= 130
    for key, label in pack.items():
        assert label and sorted(re.findall(r"{\w+}", label)) == sorted(re.findall(r"{\w+}", packs["en"][key]))
    pack.clear()
    assert ui_i18n_pack(language)
    r = full(multi(), language)
    for station in (*r["sites"], *r["sections"]["site_operations"]):
        station["province_code"] = "450000"
    a = args(r, language)
    d = build_periodic_preview_data(**a)
    regions = [s["region"] for g in d["dispatch"]["p0_groups"] for s in g["sites"]]
    regions.extend(s["region"] for s in d["focus"]["severe_sites"] + d["focus"]["fake_online_sites"])
    assert regions and set(regions) == ({"广西"} if language.startswith("zh") else {""})
    _, _, html = render_periodic_availability_report(**a, fmt="html")
    if not language.startswith("zh"):
        assert not re.search(r"[\u3400-\u9fff]", json.dumps(d, ensure_ascii=False) + html.decode())
    assert d["report_file"]["url"].endswith("format=docx")
    assert d["report_file"]["available_formats"] == ["docx", "xlsx", "pdf"]
    assert b"_aistudio-iframe" not in html and b"<script src=" not in html
    assert "actions.offlineArchiveHint" in html.decode()


@pytest.mark.parametrize("assets", [[], [dict(DEVICE, child_device_id="g")], [DEVICE]])
def test_missing_denominators_and_archive_encoding(assets):
    d = build_periodic_preview_data(**args(full(report(assets=assets))), offline_mode=True)
    assert d["overview"]["availability_rate"] == (
        100.0 if assets and "child_device_id" in assets[0] else None
    )
    assert d["overview"]["order_success_rate"] is None
    assert d["report_file"]["url"] == ""
    assert d["report_file"]["urls"] == {}
    if assets:
        assert d["focus"]["single_site_detail"]["status"] == "healthy"
        if "child_device_id" in assets[0]:
            assert (
                d["focus"]["single_site_detail"]["unavailable_text"]
                == ui_i18n_pack("zh")["kpi.availFactZero"]
            )
    d["meta"]["title"] = "</script><img onerror=1>\u2028\u2029"
    html = render_periodic_preview_html(d, "en").decode()
    assert "</script><img" not in html and r"<\/script><img onerror=1>\u2028\u2029" in html
    assert "/v1/site-ops/" not in html


@pytest.mark.parametrize("has_address", [True, False])
def test_scoped_address_in_every_row(mysql, has_address):  # noqa: F811
    source, db = mysql
    if has_address:
        db.execute("ALTER TABLE ch_site ADD address TEXT")
        db.execute("UPDATE ch_site SET address='City Square'")
    rows = read_baseline(source, ("s",), LO, HI)
    assert all(
        data and all(r["site_address"] == ("City Square" if has_address else "") for r in data)
        for data in rows.values()
    )


@pytest.mark.parametrize("missing", [None, "address", "province_code", "city_code", "area_code", "all"])
@pytest.mark.parametrize("mysql_errors", [False, True])
def test_scoped_region_columns_and_missing_column_compatibility(request, missing, mysql_errors, monkeypatch):
    source, db = request.getfixturevalue("mysql")
    execute = SQL.execute

    def mysql_execute(self, stmt, params):
        try:
            return execute(self, stmt, params)
        except sqlite3.OperationalError as exc:
            field = str(exc).removeprefix("no such column: ")
            raise MySQLOperationalError(1054, f"Unknown column '{field}' in 'field list'") from exc

    if mysql_errors:
        monkeypatch.setattr(SQL, "execute", mysql_execute)
    values = dict(address="广东省广州市", province_code="450000", city_code="450100", area_code="450102")
    for field, value in values.items():
        if missing not in (field, "all"):
            db.execute(f"ALTER TABLE ch_site ADD {field} TEXT")
            db.execute(f"UPDATE ch_site SET {field}=?", [value])
    # 同 id 的其他租户不能覆盖当前站点的元数据。
    db.execute("INSERT INTO ch_site(id,name,tenant_id) VALUES('s','Other','other')")
    rows = read_baseline(source, ("s",), LO, HI)
    for data in rows.values():
        assert data
        for row in data:
            assert row["site_name"] == "北站"
            for field, value in values.items():
                key = "site_address" if field == "address" else field
                assert row[key] == ("" if missing in (field, "all") else value)


@pytest.mark.parametrize(
    "message",
    ["permission denied for address", "permission denied for province_code", "no such column: name"],
)
def test_unrelated_database_error_does_not_fall_back(request, monkeypatch, message):
    source, _ = request.getfixturevalue("mysql")
    statements = []

    def denied(self, stmt, args):
        statements.append(stmt)
        raise sqlite3.OperationalError(message)

    monkeypatch.setattr(SQL, "execute", denied)
    with pytest.raises(sqlite3.OperationalError, match=re.escape(message)):
        read_baseline(source, ("s",), LO, HI)
    assert len(statements) == 1


def test_historical_partial_rows_and_supplementary_han_name():
    r = full(report(assets=[dict(DEVICE, child_device_id="g")]))
    station = r["sections"]["site_operations"][0]
    station.update(
        site_name="Port-𠮷",
        continuously_offline_devices=[{"device_code": "ABC", "offline_seconds": float("nan")}],
    )
    r["sections"]["overview"]["dispatch_priorities"] = {"P0": [{"site_id": "1", "action": "Inspect"}]}
    r["sections"]["root_cause_distribution"]["categories"] = [
        {"label": "Pending", "event_count": 1, "affected_abnormal_orders": 2, "percentage": float("nan")}
    ]
    r["sites"][0]["fault_clusters"] = [{"error_code": "0x99", "trigger_count": None}]
    r["sections"]["root_cause_distribution"]["cluster_attributions"] = [
        {"category": "legacy_unknown", "error_code": "0x99"}
    ]
    a = args(r, "en")
    d = build_periodic_preview_data(**a)
    assert d["overview"]["denoise"]["new_alerts"] == 1
    assert d["insights"]["root_causes"][-1]["raw_codes"] == "0x99"
    assert d["focus"]["single_site_detail"]["site_name"] == "1"
    assert d["focus"]["severe_sites"][0]["offline_days"] is None
    assert (
        d["insights"]["root_causes"][-1]["count"],
        d["insights"]["root_causes"][-1]["affected_orders"],
    ) == (1, 2)
    assert "𠮷" not in json.dumps(d, ensure_ascii=False, allow_nan=False)
    assert "𠮷" not in render_periodic_availability_report(**a, fmt="html")[2].decode()


@pytest.mark.parametrize(
    ("language", "neutral"),
    [("zh", "没有可用于评估派单的场站数据"), ("en", "No site data to assess dispatch needs")],
)
def test_offline_dispatch_requires_observation_before_showing_healthy(language, neutral):
    node = shutil.which("node")
    if not node:
        pytest.skip("需要 Node.js 执行离线派单渲染")
    empty = dict(p0_count=0, p1_count=0, p2_count=0)
    healthy = dict(site_count=1, pile_count=1, gun_count=1)
    unknown = dict(availability_rate=None)
    observed = dict(availability_rate=100)
    site = dict(name="Test Station", short_action="Check charger", first_action="Check charger")
    actionable = dict(empty, p0_count=1, p0_groups=[dict(sites=[site], count=1)])
    cases = [
        (dict(site_count=0, pile_count=0, gun_count=0), unknown, empty, "neutral"),
        (dict(site_count=1, pile_count=0, gun_count=0), unknown, empty, "neutral"),
        (healthy, unknown, empty, "neutral"),
        (healthy, observed, empty, "healthy"),
        (healthy, observed, actionable, "action"),
    ]
    for meta, overview, dispatch, expected in cases:
        data = dict(meta=meta, overview=overview, dispatch=dispatch)
        html = render_periodic_preview_html(data, language).decode()
        start = html.index("window.REPORT_DATA=")
        end = html.index("\n", html.index("window.REPORT_LOCALE="))
        payload = html[start:end] + "\n"
        renderer = html[html.index("function renderSlide1(") : html.index("/* ---------- Slide 2:")]
        subprocess.run(
            [
                node,
                "-e",
                "const window = {};\n"
                + payload
                + renderer
                + r"""
        const assert = require("node:assert/strict");
        const pack = window.REPORT_I18N[window.REPORT_LOCALE];
        const slides = [{}, {}], state = {activeTier: "p0"};
        const CHECK_SVG = "check-icon", CHEVRON_SVG = "", SEARCH_SVG = "";
        const esc = String, t = (key) => pack[key], joinMeta = (parts) => parts.join(" ");
        renderSlide1(window.REPORT_DATA);
        const rendered = slides[1].innerHTML;
        const [stateExpected, neutral] = process.argv.slice(1);
        assert.equal(rendered.includes(neutral), stateExpected === "neutral");
        assert.equal(rendered.includes(pack["dispatch.healthyTitle"]), stateExpected === "healthy");
        assert.equal(rendered.includes("check-icon"), stateExpected === "healthy");
        assert.equal(rendered.includes("Check charger"), stateExpected === "action");
        """,
                expected,
                neutral,
            ],
            check=True,
            timeout=5,
        )


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize(
    ("case", "fault_badge", "offline_badge"),
    [
        ("empty", "tone-muted", "tone-muted"),
        ("order_only", "tone-muted", "tone-muted"),
        ("observed", "tone-green", "tone-green"),
        ("fault_only", "tone-amber", "tone-muted"),
        ("offline_only", "tone-muted", "tone-amber"),
    ],
)
def test_offline_overview_does_not_call_zero_assets_healthy(language, case, fault_badge, offline_badge):
    node = shutil.which("node")
    if not node:
        pytest.skip("需要 Node.js 执行离线概览渲染")
    assets = [dict(DEVICE, child_device_id="g")] if case == "observed" else []
    orders = [dict(DEVICE, status=4)] if case == "order_only" else []
    faults = [fault(10, None)] if case == "fault_only" else []
    offline = [outage(20, None)] if case == "offline_only" else []
    result = full(report(assets=assets, orders=orders, faults=faults, offline=offline), language)
    data = build_periodic_preview_data(**args(result, language), offline_mode=True)
    assert data["meta"]["site_count"] == (0 if case == "empty" else 1)
    assert data["meta"]["pile_count"] == int(case == "observed")
    assert data["overview"]["unrecovered_faults"] == int(case == "fault_only")
    assert data["overview"]["offline_piles"] == int(case == "offline_only")

    html = render_periodic_preview_html(data, language).decode()
    start = html.index("window.REPORT_DATA=")
    end = html.index("\n", html.index("window.REPORT_LOCALE="))
    tone_helpers = html[html.index("function rateTone(") : html.index("function countTone(")]
    count_start = html.index("function countTone(")
    count_end = html.index("\n      }", count_start) + len("\n      }")
    renderer = html[html.index("function renderSlide0(") : html.index("/* ---------- Slide 1:")]
    rendered = subprocess.run(
        [node, "-", fault_badge, offline_badge],
        input="const window = {};\n"
        + html[start:end]
        + "\n"
        + tone_helpers
        + html[count_start:count_end]
        + "\n"
        + renderer
        + r"""
        const assert = require("node:assert/strict");
        const pack = window.REPORT_I18N[window.REPORT_LOCALE];
        const slides = [{}], CHEVRON_SVG = "", state = { locale: window.REPORT_LOCALE };
        const esc = String, t = (key) => pack[key];
        renderSlide0(window.REPORT_DATA);
        const cards = [...slides[0].innerHTML.matchAll(/<article class="kpi-card">([\s\S]*?)<\/article>/g)];
        const [faultTone, offlineTone] = process.argv.slice(2);
        for (const [index, tone, healthyFact] of [
          [2, faultTone, "kpi.faultFactZero"],
          [3, offlineTone, "kpi.offlineFactZero"],
        ]) {
          const card = cards[index][1];
          const badge = card.match(/class="kpi-status ([^"]+)">([^<]*)/);
          const fact = card.match(/class="kpi-fact tabular">([^<]*)/);
          assert.equal(badge[1], tone);
          assert.equal(badge[2], tone === "tone-muted" ? "—"
            : pack[tone === "tone-green" ? "kpi.toneHealthy" : "kpi.tonePending"]);
          if (tone === "tone-muted") assert.equal(fact[1], "—");
          assert.equal(fact[1] === pack[healthyFact], tone === "tone-green");
        }
        """,
        text=True,
        capture_output=True,
        check=False,
        timeout=5,
    )
    assert rendered.returncode == 0, rendered.stderr


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize(
    ("assets", "order_status", "expected", "tone"),
    [
        ([], 4, "unknown", "tone-muted"),
        ([dict(DEVICE, child_device_id="g")], 4, "healthy", "tone-green"),
        ([DEVICE], 4, "healthy", "tone-green"),
        ([], 5, "fault", "tone-red"),
    ],
)
def test_single_site_health_distinguishes_absent_assets_from_faults_and_observed_data(
    language, assets, order_status, expected, tone
):
    result = full(report(assets=assets, orders=[dict(DEVICE, status=order_status)]), language)
    data = build_periodic_preview_data(**args(result, language), offline_mode=True)
    detail = data["focus"]["single_site_detail"]
    pack = ui_i18n_pack(language)
    assert data["meta"]["site_count"] == 1
    assert detail["valid_orders"] == 1
    assert detail["status"] == expected
    assert (detail["online_rate"] is None) == (not assets or "child_device_id" not in assets[0])
    assert (detail["unavailable_text"] == pack["kpi.availFactZero"]) == (detail["online_rate"] == 100)

    node = shutil.which("node")
    if not node:
        return
    html = render_periodic_preview_html(data, language).decode()
    start = html.index("window.REPORT_DATA=")
    end = html.index("\n", html.index("window.REPORT_LOCALE="))
    renderer = html[html.index("function renderSlide2(") : html.index("const activeSevere")]
    subprocess.run(
        [
            node,
            "-e",
            "const window = {};\n"
            + html[start:end]
            + "\n"
            + renderer
            + "}\n"
            + r"""
        const assert = require("node:assert/strict");
        const pack = window.REPORT_I18N[window.REPORT_LOCALE];
        const slides = [{}, {}, {}], CHEVRON_SVG = "";
        const esc = String, t = (key) => pack[key], joinMeta = (parts) => parts.join(" ");
        renderSlide2(window.REPORT_DATA);
        const [tone, key] = process.argv.slice(1);
        const badge = slides[2].innerHTML.match(/class="kpi-status ([^"]+)"[^>]*>([^<]*)/);
        assert.deepEqual(badge.slice(1), [tone, pack[key]]);
        """,
            tone,
            {
                "unknown": "focus.singleUnknown",
                "healthy": "focus.singleHealthy",
                "fault": "focus.singleFault",
            }[expected],
        ],
        check=True,
        timeout=5,
    )


def test_reader_only_uses_hex_colors_and_web_download_urls():
    node = shutil.which("node")
    if not node:
        pytest.skip("需要 Node.js 执行离线阅读器的边界检查")
    html = render_periodic_preview_html({}, "en").decode()
    guards = html[html.index("const safeColor =") : html.index("function buildDonutSvg")]
    subprocess.run(
        [
            node,
            "-e",
            guards
            + r"""
        const assert = require("node:assert/strict");
        assert.equal(safeColor("#01aBef"), "#01aBef");
        for (const value of ["red", "#abc", "#01234567", "var(--color)"]) {
          assert.equal(safeColor(value), "#64748B");
        }
        for (const value of ["", "//localhost/file", "file:report.pdf", "data:text/plain,abc"]) {
          assert.equal(safeUrl(value), false);
        }
        for (const value of ["/file", "http://localhost/file", "https://localhost/file"]) {
          assert.equal(safeUrl(value), true);
        }
    """,
        ],
        check=True,
        timeout=5,
    )
    total_expr = re.search(r"const totalIssues = ([^;]+);", html)
    assert total_expr is not None
    subprocess.run(
        [
            node,
            "-e",
            f"""
        const assert = require("node:assert/strict");
        const calc = (dp) => {total_expr.group(1)};
        assert.strictEqual(calc({{p0_count: 2, p1_count: 1, p2_count: 2}}), 5);
        assert.strictEqual(calc({{p0_count: 0, p1_count: 0, p2_count: 0}}), 0);
    """,
        ],
        check=True,
        timeout=5,
    )


def test_single_site_multi_fault_p1_abnormal_and_data_cutoff():
    assets = [
        dict(DEVICE, device_id="A", device_code="A", child_device_id="ga", child_device_code="G-A"),
        dict(DEVICE, device_id="B", device_code="B", child_device_id="gb", child_device_code="G-B"),
    ]
    r = assemble_periodic_report(
        report(
            assets=assets,
            orders=[dict(DEVICE, device_id="B", status=5, order_count=4, stopped_reason_code="187")],
            faults=[
                dict(fault(0, None), device_id="A", child_device_id="ga", error_code="0x01"),
                dict(fault(1, None), device_id="A", child_device_id="ga", error_code="0x02"),
            ],
        ),
        AttributionOutcome("skipped_customer_edge"),
        language="zh",
        generated_at=START + timedelta(days=30),
        timezone="UTC",
    )
    d = build_periodic_preview_data(**args(r))
    assert d["meta"]["data_cutoff"] == "2026-07-01 01:00"
    assert d["meta"]["generated_at"] == "2026-07-31 00:00"
    piles = {p["pile_code"]: p for p in d["focus"]["single_site_detail"]["piles"]}
    assert piles["A"]["status_tone"] == "red"
    assert "0x01" in piles["A"]["raw_code"] and "0x02" in piles["A"]["raw_code"]
    assert piles["B"]["status_tone"] == "amber"
    assert "4" in piles["B"]["fault_plain"]


def test_zero_event_abnormal_orders_stays_visible_in_root_causes():
    r = full(
        report(
            assets=[dict(DEVICE, child_device_id="g")],
            orders=[dict(DEVICE, status=5, order_count=3, stopped_reason_code="187")],
        )
    )
    d = build_periodic_preview_data(**args(r))
    assert d["insights"]["root_causes"][-1]["affected_orders"] == 3
    assert "3" in d["insights"]["root_cause_short"]
    html = render_periodic_preview_html(d, "zh").decode()
    assert "c.count > 0 || c.affected_orders > 0" in html


def test_single_site_piles_pagination_summary_and_html_drawer_batching():
    from aiops_diagnostics.operator.periodic_report_preview import (
        build_periodic_preview_summary,
        slice_periodic_preview_section,
    )

    assets = [
        dict(
            DEVICE,
            device_id=f"P-{i:03d}",
            device_code=f"P-{i:03d}",
            child_device_id=f"g-{i:03d}",
            child_device_code=f"G-{i:03d}",
        )
        for i in range(120)
    ]
    r = full(report(assets=assets, faults=[dict(fault(1, None), device_id="P-005", child_device_id="g-005")]))
    full_data = build_periodic_preview_data(**args(r))
    assert len(full_data["focus"]["single_site_detail"]["piles"]) == 120

    summary = build_periodic_preview_summary(full_data)
    assert summary["focus"]["single_site_detail"]["piles"] == []
    assert summary["focus"]["single_site_detail"]["piles_total"] == 120
    assert summary["overview"] == full_data["overview"]

    collected = []
    for page in (1, 2, 3):
        sl = slice_periodic_preview_section(full_data, section="single_site_piles", page=page, page_size=50)
        assert sl["total"] == 120
        assert sl["has_more"] is (page < 3)
        collected.extend(sl["items"])
    assert collected == full_data["focus"]["single_site_detail"]["piles"]

    q_hit = slice_periodic_preview_section(
        full_data, section="single_site_piles", q="P-005", page=1, page_size=10
    )
    assert q_hit["total"] == 1 and q_hit["items"][0]["pile_code"] == "P-005"

    for unsupported in ("single_site_piles", "batches"):
        with pytest.raises(ValueError, match="region filter is not supported"):
            slice_periodic_preview_section(full_data, section=unsupported, region="广东")

    html = render_periodic_preview_html(full_data, "zh").decode()
    assert "DRAWER_BATCH_SIZE = 50" in html
    assert "appendDrawerBatch" in html
    assert "data-drawer-load-more" in html
