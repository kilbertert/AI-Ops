"""C 端定位请求头解析、距离计算与跨主机签名信封单测（ZT-66892）。"""

from __future__ import annotations

import base64
import json

import pytest

from aiops_diagnostics.common.caller_location import (
    CALLER_LOCATION_HEADER,
    LATITUDE_HEADER,
    LONGITUDE_HEADER,
    STATUS_GRANTED,
    STATUS_INVALID,
    STATUS_PERMISSION_NOT_GRANTED,
    CallerLocation,
    decode_caller_location_envelope,
    encode_caller_location_envelope,
    extract_caller_location,
    haversine_distance_km,
    parse_caller_location_headers,
)


def test_empty_headers_mean_location_permission_not_granted() -> None:
    """小程序端未授权定位时传空字符串或省略请求头，必须识别为未授权而非脏坐标。"""
    for lon, lat in ((None, None), ("", ""), ("   ", "\t")):
        loc = parse_caller_location_headers(lon, lat)
        assert loc.status == STATUS_PERMISSION_NOT_GRANTED
        assert loc.granted is False
        assert loc.longitude is None
        assert loc.latitude is None


def test_valid_wgs84_headers_are_granted_and_distance_is_accurate() -> None:
    loc = extract_caller_location({LONGITUDE_HEADER: "113.324520", LATITUDE_HEADER: "23.106414"})
    assert loc.status == STATUS_GRANTED
    assert loc.granted is True
    assert loc.longitude == pytest.approx(113.324520)
    assert loc.latitude == pytest.approx(23.106414)

    # 大小写不敏感提取（模拟 FastAPI/HTTP 头规范化）
    loc_ci = extract_caller_location({"Longitude": " 113.324520 ", "Latitude": " 23.106414 "})
    assert loc_ci == loc

    # 广州塔到珠江新城约 1.5~2.5 km；同点距离恒为 0
    assert haversine_distance_km(113.324520, 23.106414, 113.324520, 23.106414) == pytest.approx(0.0)
    dist = haversine_distance_km(113.324520, 23.106414, 113.321206, 23.119293)
    assert 1.2 < dist < 1.8


@pytest.mark.parametrize(
    ("lon", "lat", "expected_reason"),
    [
        ("113.324520", "", "partial_coordinates"),
        ("", "23.106414", "partial_coordinates"),
        ("abc", "23.106414", "non_numeric"),
        ("113_32", "23.106414", "non_numeric"),
        ("١١٣.٣٢", "23.106414", "non_numeric"),
        ("NaN", "23.106414", "non_finite"),
        ("inf", "23.106414", "non_finite"),
        ("113.324520", "-Infinity", "non_finite"),
        ("0", "0", "null_island"),
        ("0.0", "0.0", "null_island"),
        ("181.0", "23.106414", "out_of_range"),
        ("-180.1", "23.106414", "out_of_range"),
        ("113.324520", "90.1", "out_of_range"),
        ("113.324520", "-91", "out_of_range"),
        ("1" * 33, "23.106414", "too_long"),
        (" " * 70, "", "too_long"),
    ],
)
def test_dirty_partial_and_out_of_range_headers_are_invalid(lon: str, lat: str, expected_reason: str) -> None:
    """半残坐标、非数字、NaN/Inf、(0,0) 哨兵、越界及超长值必须 fail-closed 判 invalid。"""
    loc = parse_caller_location_headers(lon, lat)
    assert loc.status == STATUS_INVALID
    assert loc.granted is False
    assert loc.longitude is None
    assert loc.latitude is None
    assert loc.reason == expected_reason


def test_caller_location_envelope_roundtrip_and_tamper_fail_closed() -> None:
    assert CALLER_LOCATION_HEADER == "X-AI-Ops-Caller-Location"
    granted = parse_caller_location_headers("113.324520", "23.106414")
    encoded = encode_caller_location_envelope(granted)
    assert decode_caller_location_envelope(encoded) == granted

    denied = parse_caller_location_headers("", "")
    assert decode_caller_location_envelope(encode_caller_location_envelope(denied)) == denied

    # 篡改/非法版本/坐标状态不一致均 fail-closed 抛 ValueError
    for bad in (
        None,
        "",
        "not-valid-base64!!!",
        "A" * 600,
        base64.urlsafe_b64encode(b"{not-json").decode("ascii"),
        base64.urlsafe_b64encode(json.dumps({"v": 2, "status": "granted"}).encode()).decode("ascii"),
        base64.urlsafe_b64encode(
            json.dumps({"v": 1, "status": "granted", "longitude": 0.0, "latitude": 0.0}).encode()
        ).decode("ascii"),
        base64.urlsafe_b64encode(
            json.dumps({"v": 1, "status": "granted", "longitude": 999.0, "latitude": 23.0}).encode()
        ).decode("ascii"),
        base64.urlsafe_b64encode(json.dumps({"v": 1, "status": "unknown_status"}).encode()).decode("ascii"),
    ):
        with pytest.raises(ValueError):
            decode_caller_location_envelope(bad)


def test_caller_location_from_dict_rejects_inconsistent_state() -> None:
    with pytest.raises(ValueError):
        CallerLocation.from_dict({"status": STATUS_GRANTED})
    with pytest.raises(ValueError):
        CallerLocation.from_dict(
            {"status": STATUS_PERMISSION_NOT_GRANTED, "longitude": 113.3, "latitude": 23.1}
        )
