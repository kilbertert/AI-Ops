"""少量场站附带完整桩枪名册，大范围不复制资产行。"""

import pytest

from aiops_diagnostics.operator.periodic_availability_attribution import AttributionOutcome
from aiops_diagnostics.operator.periodic_availability_report import assemble_periodic_report
from operations.test_periodic_availability import DEVICE, fault, report


@pytest.mark.parametrize(
    ("n_sites", "n_piles", "included"), [(1, 200, True), (1, 201, False), (5, 5, True), (6, 6, False)]
)
def test_bounded_roster(n_sites, n_piles, included):
    assets = [
        dict(
            DEVICE,
            site_id=str(i % n_sites),
            device_id=str(i),
            device_code=f"P-{i:03}",
            child_device_id=str(i),
        )
        for i in range(n_piles)
    ]
    assert all(("device_roster" in s) == included for s in report(assets=assets)["sites"])


def test_site_operation_passes_through_fields_when_present():
    assets = [
        dict(
            DEVICE,
            child_device_id=g,
            child_device_code=g,
            site_address=a,
            protocol="OCPP",
            device_type_name="A",
            spec="DC",
        )
        for g, a in (("G2", ""), ("G1", "City Square"))
    ]
    b = report(assets=assets, faults=[fault(5, None)])

    def station():
        return assemble_periodic_report(b, AttributionOutcome("skipped_customer_edge"))["sections"][
            "site_operations"
        ][0]

    s = station()
    assert s["site_address"] == "City Square"
    assert s["device_roster"] == [
        dict(
            device_code="D",
            device_id="d",
            child_device_codes=["G1", "G2"],
            protocol="OCPP",
            device_type_name="A",
            spec="DC",
            fault_triggers=1,
            reconnect_count=0,
            open_fault=True,
            open_offline=False,
        )
    ]
    for key in ("device_roster", "site_address"):
        b["sites"][0].pop(key)
    assert "device_roster" not in station()
