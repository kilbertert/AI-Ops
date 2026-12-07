"""周期报告的固定业务口径，以枪秒、笔数和事件簇交叉核对。"""

from datetime import UTC, datetime, timedelta

import pytest

from aiops_diagnostics.operator.periodic_availability import build_report

START = datetime(2026, 7, 1, tzinfo=UTC)
END = START + timedelta(hours=1)
DEVICE = {"device_id": "d", "device_code": "D", "site_id": "1", "site_name": "北站"}


def fault(lo, hi, gun="a"):
    return {
        **DEVICE,
        "child_device_id": gun,
        "child_device_code": gun.upper(),
        "error_code": "E",
        "error_reason": "过温",
        "firmware_version": "1.0",
        "fault_time": START + timedelta(seconds=lo),
        "recover_time": START + timedelta(seconds=hi) if hi is not None else None,
    }


def outage(lo, hi):
    return {
        **DEVICE,
        "offline_time": START + timedelta(seconds=lo),
        "recover_time": START + timedelta(seconds=hi) if hi is not None else None,
    }


def report(assets=(), orders=(), faults=(), offline=()):
    return build_report(
        assets=assets,
        orders=orders,
        faults=faults,
        offline=offline,
        window_start=START,
        window_end=END,
        period_type="daily",
    )


def test_clip_then_merge_per_operational_gun():
    guns = [{**DEVICE, "child_device_id": g, "type": 1} for g in "ab"]
    r = report(
        assets=guns + [guns[0]],
        faults=[
            fault(-10, 300),
            fault(100, 700),
            fault(3450, 4000),
            fault(800, 2200, "retired"),
            fault(-100, -1),
        ],
        offline=[outage(-30, 600), outage(3200, None), outage(3700, None)],
    )
    # a = [0,700] + [3200,3600]；b = [0,600] + [3200,3600]。
    assert r["total_operational_guns"] == 2
    assert r["unavailable_gun_seconds"] == 2100
    assert r["device_time_availability"] == 0.708333
    assert r["sites"][0]["site_name"] == "北站"
    assert r["sites"][0]["continuously_offline_devices"][0]["offline_seconds"] == 400


def test_incident_fold_is_transitive_and_scoped_to_code_and_gun():
    r = report(
        faults=[
            fault(600, None),
            fault(0, 10),
            fault(300, 310),
            fault(901, 910),
            fault(300, 301, "b"),
            {**fault(300, 301), "error_code": "F"},
            fault(-200, 1),
        ]
    )
    clusters = r["sites"][0]["fault_clusters"]
    assert [c["trigger_count"] for c in clusters] == [3, 1, 1, 1]
    assert clusters[0] == {
        **{k: v for k, v in fault(0, None).items() if k not in ("fault_time", "recover_time", "site_name")},
        "trigger_count": 3,
        "first_fault_time": START.isoformat(),
        "last_fault_time": (START + timedelta(seconds=600)).isoformat(),
        "all_recovered": False,
    }
    assert clusters[1]["all_recovered"] is True


@pytest.mark.parametrize("separate", [{"error_code": "F"}, {"child_device_id": "b"}])
def test_open_inventory_uses_null_recovery_and_actual_duration_without_threshold(separate):
    r = report(
        faults=[
            dict(fault(3600, None), device_code=None),
            fault(-5, None),
            dict(fault(0, None), **separate),
            fault(3601, None),
            fault(150, 3700),
        ],
        offline=[
            outage(-7200, None),
            outage(-30, None),
            {**outage(3599, None), "device_id": "new"},
            outage(3601, None),
        ],
    )
    station = r["sites"][0]
    merged, other = station["unrecovered_hardware_faults"]
    assert merged["fault_time"] == fault(-5, None)["fault_time"].isoformat()
    assert merged["latest_fault_time"] == fault(3600, None)["fault_time"].isoformat()
    assert merged["device_code"] == "D"
    assert merged["open_record_count"] == 2
    assert other["open_record_count"] == 1 and "latest_fault_time" not in other
    assert all(other[key] == value for key, value in separate.items())
    assert [(x["device_id"], x["offline_seconds"]) for x in station["continuously_offline_devices"]] == [
        ("d", 10800),
        ("new", 1),
    ]


@pytest.mark.parametrize(
    "reason",
    [
        "余额不足",
        "用户手动停止",
        "用户主动停止",
        "APP 远程停止",
        "APP远程停止",
        "充满自停",
        "充满自动停止",
        "正常停止",
        "正常结束",
        "拔枪停止",
        "达到设定",
    ],
)
def test_noise_funnel_types_and_station_ranking(reason):
    r = report(
        assets=[{**DEVICE, "type": 1, "child_device_id": "a"}, {**DEVICE, "type": 2, "child_device_id": "b"}],
        orders=[
            {**DEVICE, "status": 2, "type": 0, "stopped_reason_content": "记录：" + reason},
            {**DEVICE, "status": 3, "type": 0, "balance_insufficient_stop": 1},
            {**DEVICE, "status": 1, "type": 1},
            {"site_id": "2", "status": 5, "type": 1, "order_count": 2},
        ],
    )
    assert r["total_valid_orders"] == 5
    assert r["effective_abnormal_orders"] == 2
    assert r["true_fault_free_order_rate"] == 0.6
    assert r["noise_funnel"] == {
        "status_breakdown": {"2": 1, "3": 1, "5": 2},
        "raw_abnormal_orders": 4,
        "stripped_business_stops": 2,
    }
    assert [s["site_id"] for s in r["sites"]] == ["2", "1"]
    assert r["sites"][0]["device_time_availability"] is None
    assert r["sites"][1]["orders_by_vehicle_type"] == {"four_wheel": 2, "two_wheel": 1}
    assert r["sites"][1]["guns_by_vehicle_type"] == {"four_wheel": 1, "two_wheel": 1}


def test_empty_denominators_are_unknown():
    r = report()
    assert r["reason_code"] == "NO_OPERATIONAL_GUNS"
    assert r["device_time_availability"] is None
    assert r["true_fault_free_order_rate"] is None
    assert r["phase"] == "phase1a_deterministic_baseline"
    assert r["ai_diagnosis_status"] == "pending_phase1b"


def test_snapshot_cutoff_and_health_slices():
    asset = {
        **DEVICE,
        "child_device_id": "a",
        "device_type_name": "M",
        "pile_brand": "B",
        "firmware_version": "v",
        "protocol": "P",
    }
    start = START + timedelta(seconds=100)
    args = dict(
        window_start=START,
        window_end=END,
        period_type="daily",
        assets=[asset, asset],
        orders=[],
        faults=[fault(n, n + 1) for n in (2, 4, 6)],
        offline=[],
    )
    r = build_report(**args, as_of=start)
    assert r["total_operational_devices"] == 1
    assert r["sub_health_candidates"][0]["trigger_count"] == 3
    assert r["window_seconds"] == 100
    for dim in ("firmware_version", "protocol", "device_type_name", "pile_brand"):
        (sl,) = r["stability_slices"][dim]
        assert (sl["affected_fault_devices"], sl["fault_event_count"], sl["fault_device_ratio"]) == (1, 3, 1)
    args["offline"] = [dict(outage(50, 200), spec="S", protocol="P")]
    r = build_report(**args, as_of=start)
    assert r["unavailable_gun_seconds"] == 53
    assert r["sub_health_candidates"] == []
    outage_row = r["sites"][0]["continuously_offline_devices"][0]
    assert (outage_row["offline_seconds"], outage_row["spec"], outage_row["protocol"]) == (50, "S", "P")
    with pytest.raises(ValueError, match="报告时间窗尚未开始"):
        build_report(**args, as_of=START)


def test_sample_prefers_ambiguous_reason_and_scrubs_embedded_json():
    orders = [
        dict(
            DEVICE,
            status=2,
            order_no=f"o-{i}",
            stopped_reason_content="设备过温",
            error_info='{"password":"private-value"}',
        )
        for i in range(32)
    ]
    orders[-1]["stopped_reason_content"] = None
    r = report(orders=orders)
    assert r["sites"][0]["abnormal_orders_by_device"] == {"d": 32}
    samples = r["abnormal_order_samples"]
    assert len(samples) == 30 and samples[0]["order_no"] == "o-31"
    assert "private-value" not in str(samples)


def test_stop_codes_count_all_effective_orders_not_just_samples():
    orders = [
        dict(DEVICE, status=2, order_no=f"o-{i}", stopped_reason_content="启动失败 [0xBB]") for i in range(33)
    ]
    orders += [
        dict(DEVICE, status=3, stopped_reason_code=187, order_count=2),
        dict(DEVICE, status=2, stopped_reason_code="?", stopped_reason_content="提示：充电无流"),
        dict(DEVICE, status=3, stopped_reason_code="OTHER"),
        dict(DEVICE, status=2, stopped_reason_code=187, stopped_reason_content="余额不足"),
        dict(DEVICE, status=1, stopped_reason_code=187),
    ]
    r = report(
        assets=[dict(DEVICE, child_device_id="g", protocol="OCPP1.6")],
        offline=[dict(outage(12, 30), device_id="other", protocol="YKC1.6")],
        orders=orders,
    )
    site = r["sites"][0]
    assert len(r["abnormal_order_samples"]) == 30
    assert site["abnormal_stop_codes"] == {"187": 35, "69": 1, "OTHER": 1}
    assert site["device_protocols"] == {"d": "OCPP1.6", "other": "YKC1.6"}


def test_complete_health_inventory_keeps_bounded_baseline_views():
    assets = [dict(DEVICE, device_id=str(i), firmware_version=f"fw-{i}") for i in range(32)]
    faults = [dict(fault(t, t + 1), device_id=str(i)) for i in range(32) for t in (2, 4, 6)]
    r = report(assets=assets, faults=faults)
    assert len(r["full_sub_health_candidates"]) == 32
    assert r["sub_health_candidates"] == r["full_sub_health_candidates"][:30]
    assert len(r["full_stability_slices"]["firmware_version"]) == 32
    assert r["stability_slices"]["firmware_version"] == r["full_stability_slices"]["firmware_version"][:20]


def test_hints_include_only_observed_codes_and_respect_device_protocol():
    from aiops_diagnostics.operator.periodic_availability_attribution import build_baseline_packet

    r = report(
        assets=[dict(DEVICE, child_device_id="a", protocol="OCPP1.6")],
        faults=[dict(fault(i, None), error_code=c) for i, c in enumerate(("1", "0x01", "0x01", "X"))],
        orders=[dict(DEVICE, status=2, stopped_reason_content="[187]")],
    )
    r["full_sub_health_candidates"] = [dict(DEVICE, top_error_codes=["WeakSignal"])]
    hints = build_baseline_packet(r)["dictionary_hints"]
    by_code = {h["code"]: h for h in hints}
    assert len(hints) == 3 and by_code.keys() == {"0x01", "187", "WeakSignal"}
    assert by_code["0x01"]["default_category"] == "hardware_fault"
    assert by_code["WeakSignal"]["recommended_tools"] == ["evidence_site_spatial"]
    assert by_code["187"]["event_source"] == "order_stop"

    # 同义码与重复协议应去重，且不同复合掩码仍受 40 条提示上限约束。
    r["sites"][0]["abnormal_stop_codes"] = {"187": 2, "0xBB": 1, "0x0BB": 1}
    dedup_hints = build_baseline_packet(r)["dictionary_hints"]
    assert sum(1 for h in dedup_hints if h["event_source"] == "order_stop") == 1

    many = report(faults=[dict(fault(i, None), error_code=f"0x{i:x}") for i in range(1, 45)])
    assert len(build_baseline_packet(many)["dictionary_hints"]) == 40


def test_clean_periodic_text_preserves_sk_identifiers_and_punctuation_adjacent_ids():
    from aiops_diagnostics.operator.periodic_availability import clean_periodic_text

    assert clean_periodic_text("SK-20260701123456", key="device_code") == "SK-20260701123456"
    assert clean_periodic_text("深圳蛇口SK-01充电站", key="site_name") == "深圳蛇口SK-01充电站"
    assert clean_periodic_text("sk-1234567890abcdef", key="device_code") == "REDACTED"
    oid = "ORD-2026070112345678"
    did = "1823456789012345678"
    assert clean_periodic_text(f"订单:{oid} 失败", preserve=(oid,)) == f"订单:{oid} 失败"
    assert clean_periodic_text(f"Check {oid}.", preserve=(oid,)) == f"Check {oid}."
    assert clean_periodic_text(f"device_id:{did}", preserve=(did,)) == f"device_id:{did}"
    assert clean_periodic_text(f"桩-{did}", preserve=(did,)) == f"桩-{did}"
    assert (
        clean_periodic_text(f"token={oid} Bearer {oid}", preserve=(oid,)) == "token=REDACTED Bearer REDACTED"
    )


def test_named_order_id_survives_sample_and_model_packet_without_whitelisting_its_digits():
    from aiops_diagnostics.operator.periodic_availability_attribution import build_baseline_packet

    order = "ORD-1234567890123456"
    unknown = "1234567890123456"
    phone = "13800138000"
    secret = "ghp_not_an_order"
    url = "https://localhost/hidden"
    r = report(
        orders=[
            dict(
                DEVICE,
                status=2,
                order_no=order,
                child_device_id="SN-" + phone,
                stopped_reason_code=url,
                stopped_reason_content=f"已核对 {order}，账号 {unknown}，电话 {phone}；token={order} {url}",
            ),
            dict(DEVICE, status=2, order_no=secret, stopped_reason_code=phone, child_device_id=phone),
        ]
    )
    assert r["sites"][0]["abnormal_stop_codes"] == {"[URL_REDACTED]": 1, "REDACTED": 1}
    for source in (r, build_baseline_packet(r)):
        rows = {s["order_no"]: s for s in source["abnormal_order_samples"]}
        assert rows.keys() == {order, "REDACTED"}
        assert rows[order]["child_device_id"] == "SN-" + phone
        assert rows["REDACTED"]["child_device_id"] == "REDACTED"
        body = rows[order]["stopped_reason_content"]
        assert body.count(order) == 1
        assert unknown not in body.replace(order, "") and phone not in body
        assert "token=REDACTED" in body and url not in str(rows)
