"""合成计费快照；断言真实取证边界与金额核对，不使用生产记录。"""

from copy import deepcopy

import pytest

from aiops_diagnostics.operator import operator_tools
from aiops_diagnostics.operator.operator_conversation import OperatorRefused
from operations.test_operator_cpms import drive_native, scope


def snapshot():
    return {
        "code": 0,
        "data": {
            "orderNo": "ORDER-1",
            "tenantId": "TENANT-A",
            "phone": "PRIVATE",
            "feeTemplate": {
                "billingMode": 2,
                "type": 0,
                "name": "合成时段",
                "feeTemplateItems": [
                    {"startTime": "00:00", "endTime": "08:00", "price": "1.20", "feePrice": "0.30"},
                    {"startTime": "08:00", "endTime": "23:59", "price": "2.00", "feePrice": "0.50"},
                ],
            },
            "periodFeeDetail": [
                {
                    "startTime": "00:00",
                    "endTime": "08:00",
                    "electricity": "2.00",
                    "electricFee": "2.40",
                    "serviceFee": "0.60",
                    "totalFee": "3.00",
                    "feeRate": "1.50",
                },
            ],
        },
    }


def test_historical_snapshot_is_a_declared_order_only_tool():
    tool = operator_tools.tool("cpms_order_tariff")
    assert tool.applies_to == ("order",) and tool.model_inputs == ("order_no",)
    assert tool.request({"order_no": "ORDER-1"})["path"] == "/chFeeTemplateRecord/ORDER-1"


def test_snapshot_projection_strips_private_unknown_fields():
    from aiops_diagnostics.operator.order_pricing import read_snapshot

    body = snapshot()
    body["data"]["feeTemplate"]["contact"] = "PRIVATE"
    result = read_snapshot(body, scope(), "ORDER-1")
    assert "PRIVATE" not in str(result)
    assert result["feeTemplate"]["feeTemplateItems"][0]["price"] == "1.20"


@pytest.mark.parametrize("fault", ["tenant", "order", "array", "nested", "oversize"])
def test_snapshot_rejects_mismatch_or_unbounded_shape(fault):
    from aiops_diagnostics.operator.order_pricing import read_snapshot

    body = snapshot()
    if fault == "tenant":
        body["data"]["tenantId"] = "OTHER"
    if fault == "order":
        body["data"]["orderNo"] = "OTHER"
    if fault == "array":
        body["data"]["feeTemplate"]["feeTemplateItems"] = "invalid"
    if fault == "nested":
        body["data"]["feeTemplate"]["name"] = {"secret": "PRIVATE"}
    if fault == "oversize":
        body["data"]["periodFeeDetail"] *= 65
    with pytest.raises(OperatorRefused):
        read_snapshot(body, scope(), "ORDER-1")


def test_missing_snapshot_is_explicit_not_current_tariff_fallback():
    from aiops_diagnostics.operator.order_pricing import read_snapshot

    assert read_snapshot({"code": 0, "data": None}, scope(), "ORDER-1") == {"missing": True}


def test_historical_arithmetic_does_not_call_derived_energy_independent():
    from aiops_diagnostics.operator.order_pricing import historical_report

    body = snapshot()["data"]
    detail = {"electricityFee": "2.40", "serviceFee": "0.60", "electricity": "2.001"}
    text = historical_report(body, detail, "zh")
    assert "2.40 + 0.60 = 3.00" in text
    assert "独立电表读数" in text and "不能证明" in text
    assert "1.20" in text and "0.30" in text
    changed = deepcopy(body)
    changed["periodFeeDetail"][0]["totalFee"] = "3.50"
    assert "差额 0.50" in historical_report(changed, detail, "zh")


def test_live_gateway_tariff_lifecycle(tmp_path, monkeypatch):

    from aiops_diagnostics.operator import operator_cpms
    from operations.test_operator_cpms import environment, request, terminal

    with environment(tmp_path, monkeypatch) as f:
        original = operator_cpms.cpms_get
        reads = []

        def upstream(url, bearer, tenant, **kwargs):
            if "/chOrderInfo/ORDER-1001" in url:
                from operations.test_order_billing import example

                _, _, billing = example()
                return {
                    "code": 0,
                    "data": {
                        **billing,
                        "orderNo": "ORDER-1001",
                        "tenantId": "TENANT-A",
                        "siteId": "SITE-1",
                        "discountDetails": '{"serviceDiscount":8}',
                    },
                }
            if "/chFeeTemplateRecord/" in url:
                reads.append(url)
                data = snapshot()
                data["data"]["orderNo"] = "ORDER-1001"
                return data
            return original(url, bearer, tenant, **kwargs)

        monkeypatch.setattr(operator_cpms, "cpms_get", upstream)

        def model(messages):
            for name in ("cpms_order_detail", "cpms_order_tariff", "cpms_order_billing"):
                ev = yield name, {"order_no": "ORDER-1001"}
                assert ev["status"] == "found" and "PRIVATE" not in str(ev)
            calc = yield "cpms_order_amount_check", {}
            return "历史规则：" + "\n".join(calc["data"]["tariff_notes"])

        drive_native(f, model)
        created = request(f["client"])
        final = terminal(f, created.json()["qa_id"])
        assert final.json()["status"] == "completed", final.text
        assert "历史规则" in final.text and "1.20" in final.text
        run = f["ctx"].agent_run_store.by_qa(created.json()["qa_id"])
        checks = run.snapshot["evidence"]["cpms_order_amount_check"]["data"]["checks"]
        assert any(c["label"] == "规则1 服务费折扣优惠" for c in checks)
        assert any("同轮订单与账务记录不一致" in str(c) for c in checks)
        assert len(reads) == 1


@pytest.mark.parametrize("failure", ["transfer", "revoked"])
@pytest.mark.parametrize("tool_name", ["cpms_order_tariff", "cpms_order_billing"])
def test_tariff_refusal_precedes_business_read(tmp_path, monkeypatch, failure, tool_name):
    from threading import Event

    from operations.test_operator_cpms import environment, request, terminal

    with environment(tmp_path, monkeypatch) as f:
        verified = Event()

        def model(messages):
            yield "cpms_order_detail", {}
            if failure == "revoked":
                f["resolver"].current = scope(site="SITE-OTHER")
            else:
                f["state"]["site"] = "SITE-OTHER"
            verified.set()
            yield tool_name, {"order_no": "ORDER-1001"}
            return "不应交付。"

        drive_native(f, model)
        created = request(f["client"])
        final = terminal(f, created.json()["qa_id"])
        assert not final.json().get("result")
        assert verified.is_set()
        assert not any("chFeeTemplateRecord" in path for path, _ in f["state"]["calls"])


def test_independent_order_period_energy_detects_rate_mismatch():
    from aiops_diagnostics.operator.order_pricing import historical_report

    body = snapshot()["data"]
    body["feeTemplate"]["feeTemplateItems"][0]["type"] = 3
    body["feeTemplate"]["feeTemplateItems"][1]["type"] = 1
    detail = {
        "type": 0,
        "deviceProtocol": "OCPP1.6",
        "launchType": "app",
        "packageType": None,
        "electricity": "2",
        "tipElectricity": "0",
        "peakElectricity": "0",
        "flatElectricity": "0",
        "valleyElectricity": "2",
        "electricityFee": "2.50",
        "serviceFee": "0.60",
    }
    text = historical_report(body, detail, "zh")
    assert "2 kWh × 1.20 = 2.40" in text
    assert "差额 0.10" in text
    # 同类多个不同时段价格不能拿总分时电量武断分配。
    body["feeTemplate"]["feeTemplateItems"][1]["type"] = 3
    assert "2 kWh ×" not in historical_report(body, detail, "zh")


def test_upstream_default_false_does_not_disable_a_tariff_item():
    from aiops_diagnostics.operator.order_pricing import historical_report

    body = snapshot()["data"]
    body["feeTemplate"]["feeTemplateItems"][0]["enabled"] = False
    assert "电价 1.20/kWh" in historical_report(body, {}, "zh")


def test_time_service_uses_custom_periods_with_verified_minute_unit():
    from aiops_diagnostics.operator.order_pricing import historical_report

    body = snapshot()["data"]
    body["feeTemplate"].update(
        {
            "billingMode": 1,
            "flat": "1.20",
            "flatService": "99.99",
            "customServiceItems": [{"startTime": "00:00", "endTime": "23:59", "price": "0.05"}],
        }
    )
    body["feeTemplate"]["feeTemplateItems"] = [{"startTime": "00:00", "endTime": "23:59", "type": 2}]
    text = historical_report(body, {}, "zh")
    assert "服务费 0.05/分钟" in text
    assert "99.99" not in text


@pytest.mark.parametrize("rate", [None, "bad", "NaN"])
def test_unusable_time_rate_is_reported_as_missing(rate):
    from aiops_diagnostics.operator.order_pricing import historical_report

    body = snapshot()["data"]
    body["feeTemplate"].update(
        {"billingMode": 1, "customServiceItems": [{"startTime": "00:00", "endTime": "23:59", "price": rate}]}
    )
    assert "服务费费率缺失或无效" in historical_report(body, {}, "zh")
