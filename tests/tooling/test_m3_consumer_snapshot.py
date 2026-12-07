"""ADR-0410：订单直读交付当次 CPMS 快照；退役的委派请求从不创建运行记录。"""

import pytest
from execution.test_m2_close_contract import HEADERS, _app, _runs, _scope, cpms_stub

DIRECT = "/v1/orders/{}/charging-status"


def test_direct_snapshot_has_only_the_gateway_fields_and_no_node_receipt(tmp_path, monkeypatch):
    with cpms_stub() as upstream:
        f = _app(tmp_path, monkeypatch=monkeypatch, upstream_base=upstream["base"])
        result = f["client"].get(DIRECT.format("ORDER-A"), headers=HEADERS)
        assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
        assert set(result.json()) == {
            "order_no",
            "status_code",
            "status_role",
            "observed_at",
            "source",
            "environment",
            "gateway_version",
        }
        assert result.json()["order_no"] == "ORDER-A"
        assert result.json()["source"] == "cpms.chargingInfo"
        assert "DO-NOT-LEAK" not in result.text
        assert upstream["calls"] == 1 and not _runs(tmp_path)


@pytest.mark.parametrize("unavailable,expected", [(False, 404), (True, 503)])
def test_read_authorizes_again_after_an_ownership_change(tmp_path, monkeypatch, unavailable, expected):
    with cpms_stub() as upstream:
        f = _app(tmp_path, monkeypatch=monkeypatch, upstream_base=upstream["base"])
        assert f["client"].get(DIRECT.format("ORDER-A"), headers=HEADERS).status_code == 200
        f["orders"].unavailable = unavailable
        f["orders"].ownership["ORDER-A"] = "OTHER"
        denied = f["client"].get(DIRECT.format("ORDER-A"), headers=HEADERS)
        assert denied.status_code == expected and "charging_status" not in denied.json()
        assert upstream["calls"] == 1 and not _runs(tmp_path)


def test_two_consumers_do_not_share_snapshots(tmp_path, monkeypatch):
    with cpms_stub() as upstream:
        f = _app(tmp_path, monkeypatch=monkeypatch, upstream_base=upstream["base"])
        for owner, own, other in (("USER-A", "ORDER-A", "ORDER-B"), ("USER-B", "ORDER-B", "ORDER-A")):
            f["resolver"].scope = _scope(owner)
            assert f["client"].get(DIRECT.format(other), headers=HEADERS).status_code == 404
            response = f["client"].get(DIRECT.format(own), headers=HEADERS)
            assert response.status_code == 200 and response.json()["order_no"] == own
        assert upstream["calls"] == 2 and not _runs(tmp_path)
