"""通讯候选接线：真实本地Gateway与HTTP，合成身份和节点。"""

import pytest

from aiops_diagnostics.operator import communication, operator_cpms
from operations.test_operator_cpms import (
    ORDER,
    drive_native,
    environment,
    request,
    terminal,
    use_tools,
)


@pytest.fixture
def operator(tmp_path, monkeypatch):
    with environment(tmp_path, monkeypatch) as f:
        f["ctx"].runtime.diagnostic_settings.mysql.timezone = "Asia/Shanghai"
        yield f


def grant(f, run_id, head, **extra):
    return f["client"].post(
        f"/v1/internal/operator-runs/{run_id}/tools/{communication.NAME}/authorization",
        headers={**head, "X-AI-Ops-Tool-Contract": operator_cpms.OBJECT_CONTRACT},
        json={"arguments": {"order_no": f["state"]["order"], **extra}},
    )


def test_empty_sources_are_delivered_as_independent_results(operator, monkeypatch):
    f = operator
    use_tools(f, "cpms_order_detail", communication.NAME)
    response = request(f["client"])
    final = terminal(f, response.json()["qa_id"])
    assert final.json()["status"] == "completed", final.text
    snapshot = f["ctx"].agent_run_store.by_qa(response.json()["qa_id"]).snapshot
    data = snapshot["evidence"][communication.NAME]["data"]
    assert all(s["status"] == "empty" and s["total"] == 0 for s in data["sources"])
    calls = sorted(
        f["state"]["tsdata_calls"], key=lambda p: [s[0] for s in communication.SOURCES].index(p["table"])
    )
    assert [p["deviceId"] for p in calls] == [
        "PILE-1",
        "PILE-1",
        "PILE-1-1",
        "PILE-1",
        "PILE-1-1",
    ]
    assert data["association"] == "device_window_candidate"


def test_http_500_is_not_delivered_as_zero_records(operator, monkeypatch):
    f = operator
    f["state"]["tsdata_error"] = True
    use_tools(f, "cpms_order_detail", communication.NAME)
    response = request(f["client"])
    final = terminal(f, response.json()["qa_id"])
    assert final.json()["status"] == "completed", final.text
    data = (
        f["ctx"]
        .agent_run_store.by_qa(response.json()["qa_id"])
        .snapshot["evidence"][communication.NAME]["data"]
    )
    assert all(s["status"] == "unavailable" and s["total"] is None for s in data["sources"])


def test_undelivered_detail_and_model_device_are_refused(operator, monkeypatch):
    f = operator
    seen = []

    def model(messages):
        for args in ({"device": "OTHER", "order_no": ORDER}, {"order_no": ORDER}):
            result = yield communication.NAME, args
            seen.append(result.get("code"))
        yield "cpms_order_detail", {"order_no": ORDER}
        return "无可交付的通信数据。"

    drive_native(f, model)
    response = request(f["client"])
    final = terminal(f, response.json()["qa_id"])
    assert final.json()["status"] == "completed", final.text
    assert seen == ["OPERATOR_TOOL_ARGUMENTS_INVALID", "OPERATOR_DETAIL_REQUIRED"]


def test_cached_communications_recheck_order_scope(operator, monkeypatch):
    f = operator

    def changed():
        f["state"]["site"] = "OTHER-SITE"

    use_tools(f, "cpms_order_detail", communication.NAME, after=changed)
    response = request(f["client"])
    final = terminal(f, response.json()["qa_id"])
    assert final.status_code != 200 or final.json()["status"] == "failed"
