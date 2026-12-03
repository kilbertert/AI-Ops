"""核对产品字典的每一行、协议消歧及未知组合的保守语义。"""

from dataclasses import replace

import pytest

from aiops_diagnostics.operator.periodic_fault_dictionary import (
    DEFAULT_FAULT_DICTIONARY,
    FaultDictionary,
    format_duration_human,
    format_fault_label,
    format_order_stop_label,
    lookup_fault,
    lookup_fault_entries,
    lookup_order_stop,
)


def test_builtin_inventory_and_ykc_bit_aliases():
    assert DEFAULT_FAULT_DICTIONARY.version == "1.0.0"
    assert len(DEFAULT_FAULT_DICTIONARY.entries) == 36
    for bit in range(15):
        entry = lookup_fault(f"bIT{bit}")
        assert entry == lookup_fault(1 << bit) == lookup_fault(f" 0X{1 << bit:06X} ")
        assert entry.root_cause_category == (
            "hardware_fault" if bit < 11 else "insufficient_evidence" if bit == 11 else "site_common_cause"
        )
        assert entry.standard_name and entry.spare_parts_tag and entry.ops_action


@pytest.mark.parametrize(
    "codes, category",
    [
        ("ConnectorLockFailure EVCommunicationError HighTemperature InternalError", "hardware_fault"),
        ("PowerMeterFailure MeterFailure PowerSwitchFailure ReaderFailure", "hardware_fault"),
        ("GroundFailure OverVoltage UnderVoltage 404", "site_common_cause"),
        ("LocalListConflict OtherError", "firmware_or_protocol_batch"),
        ("OverCurrentFailure", "rated_parameter_mismatch"),
        ("WeakSignal", "single_device_network"),
    ],
)
def test_ocpp_and_vendor_codes(codes, category):
    for code in codes.split():
        assert lookup_fault(code.swapcase(), protocol="OCPP1.6").root_cause_category == category


@pytest.mark.parametrize(
    "codes, category",
    [
        ("187 0xBB BB EVCommunicationError", "hardware_fault"),
        ("69 0x45 充电无流", "hardware_fault"),
        ("117 0x75", "single_device_network"),
        ("131 0x83", "hardware_fault"),
        ("132 0x84", "hardware_fault"),
        ("144 0x90", "hardware_fault"),
        ("EVDisconnected", "hardware_fault"),
        ("PowerLoss", "site_common_cause"),
        ("Reboot HardReset", "firmware_or_protocol_batch"),
    ],
)
def test_order_code_namespace(codes, category):
    first, *aliases = codes.split()
    entry = lookup_order_stop(first, protocol="OCPP1.6")
    assert entry.event_source == "order_stop" and entry.root_cause_category == category
    assert all(lookup_order_stop(alias) == entry for alias in aliases)


def test_fault_protocol_and_combinations():
    assert not lookup_fault("1", protocol="ocpp 1.6")
    assert lookup_fault("Bit0", protocol="OCPP") == lookup_fault("0x01", protocol="OCPP1.6")
    assert lookup_fault_entries("0x03, Bit0/0x02") == (lookup_fault(1), lookup_fault(2))
    assert lookup_fault("0x03").root_cause_category == "hardware_fault"
    mixed = lookup_fault("0x2001")
    assert mixed.root_cause_category == "insufficient_evidence"
    assert "急停" in mixed.standard_name and "欠压" in mixed.standard_name and "电压" in mixed.ops_action
    assert lookup_fault("0x8001") is None
    assert lookup_fault_entries("0x01/????") == ()
    assert format_fault_label("foo") == "未收录故障码（原代码：foo）"
    assert format_fault_label(None) == "—"
    assert format_fault_label("0x03") == "急停按钮动作故障、无可用整流模块（原代码：0x03）"


def test_order_stop_reason_content_and_precedence():
    for content in ("停机[0X00BB]", "结束（187）", "终止[187]"):
        assert lookup_order_stop("未上报", content=content) == lookup_order_stop(187)
    assert format_order_stop_label(content="桩端充电无流") == "充电异常中止（无电流输出）（原代码：充电无流）"
    assert lookup_order_stop("131", content="[187]") == lookup_order_stop(131)
    assert lookup_order_stop(content="电压 187 V") is None
    assert lookup_order_stop(content="订单202612031876900000") is None


def test_overlay_overrides_only_requested_codes():
    custom = replace(lookup_fault(1), raw_codes=("customer_estop", "0x01"), standard_name="客户急停")
    dictionary = FaultDictionary([custom], version="customer")
    assert format_fault_label("0x1", dictionary=dictionary) == "客户急停（原代码：0x1）"
    assert dictionary.lookup_fault("customer_estop") == custom
    assert dictionary.lookup_fault(404) == lookup_fault(404)
    assert lookup_fault("0x01").standard_name == "急停按钮动作故障"
    with pytest.raises(ValueError):
        replace(custom, root_cause_category="single_pile_network")


@pytest.mark.parametrize(
    "seconds, display",
    [
        (None, "—"),
        (0, "0 秒"),
        (59, "59 秒"),
        (60, "60 秒（约 1.0 分钟）"),
        (450, "450 秒（约 7.5 分钟）"),
        (7200, "7,200 秒（约 2.0 小时）"),
        (2925595, "2,925,595 秒（约 33.9 天）"),
    ],
)
def test_duration_human(seconds, display):
    assert format_duration_human(seconds) == display


def test_bare_bb_is_not_matched_in_free_text_and_composite_spare_parts_precedence():
    assert lookup_order_stop(content="用户BB卡异常") is None
    assert lookup_order_stop(content="型号BB-2停机") is None
    assert lookup_order_stop("BB").standard_name.startswith("启动充电握手超时")
    assert lookup_order_stop(content="停机[BB]").standard_name.startswith("启动充电握手超时")
    assert lookup_order_stop(content="BB").standard_name.startswith("启动充电握手超时")
    combo = lookup_fault("0x03")
    assert combo is not None and combo.spare_parts_tag == "需带备件"
