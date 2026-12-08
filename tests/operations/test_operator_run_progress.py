"""用户等待时可见真实取证和复核阶段，阶段记录不交付答案。"""

import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from operations.test_operator_cpms import HEADERS, operator, request, terminal  # noqa: F401


def test_progress_during_review_and_after_completion(operator, monkeypatch):  # noqa: F811
    entered, release = threading.Event(), threading.Event()

    original = operator["ctx"].runtime._native_model_step

    def pause_after_tools(*, messages, **kwargs):
        if messages[-1]["role"] == "tool":
            entered.set()
            assert release.wait(5)
        return original(messages=messages, **kwargs)

    operator["ctx"].runtime._native_model_step = pause_after_tools
    qa_id = request(operator["client"]).json()["qa_id"]
    try:
        assert entered.wait(5)
        response = operator["client"].get("/v1/assistant/questions/" + qa_id, headers=HEADERS)
        body = response.json()
        assert body["status"] == "running"
        assert body["result"] is None
        assert body["progress"]["phase"] in {"generating", "tool"}
        assert body["progress"]["tool_count"] == 2
        assert body["progress"]["elapsed_ms"] >= 0
    finally:
        release.set()
    assert terminal(operator, qa_id).json()["status"] == "completed"
    run = operator["ctx"].agent_run_store.by_qa(qa_id)
    assert [
        item["tool"] for item in run.trace if item["phase"] == "tool" and item["status"] == "succeeded"
    ] == ["cpms_order_detail", "cpms_charging_samples"]
    assert not any(item["phase"] == "review" for item in run.trace)
    assert run.trace[-1]["phase"] == "completed"
    assert all(
        set(item) <= {"phase", "status", "at", "elapsed_ms", "duration_ms", "tool", "detail"}
        for item in run.trace
    )


def test_trace_write_failure_does_not_leave_question_running(operator, monkeypatch):  # noqa: F811
    def locked(*args):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(operator["ctx"].agent_run_store, "record_trace", locked)
    qa = request(operator["client"]).json()["qa_id"]
    assert terminal(operator, qa).json()["status"] == "completed"


def test_trace_is_bounded_and_survives_snapshot_updates(operator, monkeypatch):  # noqa: F811
    qa = request(operator["client"]).json()["qa_id"]
    assert terminal(operator, qa).json()["status"] == "completed"
    store = operator["ctx"].agent_run_store
    run = store.by_qa(qa)
    first = run.trace[0]
    for elapsed in range(150):
        store.record_trace(
            run.run_id,
            {"phase": "tool", "status": "succeeded", "at": "2026-11-10T00:00:00Z", "elapsed_ms": elapsed},
        )
    store.absorb(run.run_id, {"evidence": {}})
    saved = store.by_qa(qa)
    assert saved.state == run.state and saved.snapshot == run.snapshot
    assert len(saved.trace) == 128 and saved.trace[0] == first
    assert saved.trace[-1]["elapsed_ms"] == 149


def test_cancel_does_not_wait_for_tool_lock(operator, monkeypatch):  # noqa: F811
    entered, release = threading.Event(), threading.Event()

    original = operator["ctx"].runtime._native_model_step

    def pause(**kwargs):
        task = next(iter(operator["ctx"].operator_cpms.tasks.values()))
        with task.lock:
            entered.set()
            assert release.wait(5)
        return original(**kwargs)

    operator["ctx"].runtime._native_model_step = pause
    qa = request(operator["client"]).json()["qa_id"]
    assert entered.wait(5)
    with ThreadPoolExecutor() as pool:
        stopped = pool.submit(
            operator["client"].post, "/v1/assistant/questions/" + qa + "/cancel", headers=HEADERS
        )
        try:
            assert stopped.result(timeout=1).json()["status"] == "cancelled"
        finally:
            release.set()


def test_failed_readback_is_not_recorded_as_completed(operator, monkeypatch):  # noqa: F811
    from operations.test_operator_cpms import use_tools

    def withdraw():
        operator["candidate"]["enabled"] = []
        operator["publish"](operator["route"].route_revision)

    use_tools(operator, "cpms_order_detail", after=withdraw)
    qa = request(operator["client"]).json()["qa_id"]
    assert terminal(operator, qa).json()["status"] == "failed"
    trace = operator["ctx"].agent_run_store.by_qa(qa).trace
    assert trace[-1]["phase"] == "failed"
    assert not any(event["phase"] == "completed" for event in trace)


@pytest.mark.parametrize(
    "template, expected",
    [
        (json.dumps([{"name": "峰谷费率", "items": [1, 2]}]), {"费率模板": "峰谷费率", "分时": [1, 2]}),
        ({"name": "标准费率"}, {"费率模板": "标准费率", "分时": [1, 2]}),
        ('[{"name":"截断', {"分时": [1, 2]}),
        ("独立模板名", {"费率模板": "独立模板名", "分时": [1, 2]}),
        ([{}, {"name": " "}, {"name": "夜间费率"}], {"费率模板": "夜间费率", "分时": [1, 2]}),
        ('[{"type":1}]', {"费率模板": [{"type": 1}], "分时": [1, 2]}),
    ],
)
def test_tariff_summary_fields(template, expected):
    from aiops_diagnostics.operator.cpms_evidence import extract_tool_summary_fields

    assert (
        extract_tool_summary_fields(
            "cpms_order_tariff", {"feeTemplate": template, "periodFeeDetail": [1, 2], "unlisted": "hidden"}
        )
        == expected
    )
    assert extract_tool_summary_fields("cpms_order_tariff", {"feeTemplate": '[{"name":"截断'}) == {}
    assert extract_tool_summary_fields("cpms_charging_samples", {"total": 5, "count": None}) == {"样本数": 5}
    assert extract_tool_summary_fields(
        "cpms_order_settlement",
        {
            "settlement_state": "ready",
            "settlement_mode": {"effective_mode": 0, "label": "电费单独结算"},
            "settlement": {"mallOrderStatus": "3", "settlementAmount": "3.12", "actualCommission": "0.34"},
        },
    ) == {"状态": "ready", "模式": "电费单独结算", "结算单": "结算 3.12 / 抽成 0.34"}
    assert extract_tool_summary_fields(
        "cpms_order_settlement",
        {"settlement_state": "ready", "settlement": {"mallOrderStatus": "3"}},
    ) == {"状态": "ready", "结算单": "商城状态 3"}
    offline_fields = extract_tool_summary_fields(
        "cpms_device_offline",
        {
            "window": {"start": "2026-12-01T00:00:00+00:00", "end": "2026-12-07T00:00:00+00:00"},
            "summary": {
                "new_events": 12,
                "devices": 3,
                "offline_seconds": None,
                "known_offline_seconds": 3600,
                "unknown_duration_devices": 1,
            },
        },
    )
    assert offline_fields == {"窗口": "2026-12-01~2026-12-07", "摘要": "设备3 事件12 时长未知1"}
    assert all(len(str(v)) <= 32 for v in offline_fields.values())
    same_day_offline = extract_tool_summary_fields(
        "cpms_device_offline",
        {"window": {"start": "2026-12-07T08:00:00+00:00", "end": "2026-12-07T18:30:00+00:00"}},
    )
    assert same_day_offline == {"窗口": "12-07 08:00~18:30"}
    assert len(same_day_offline["窗口"]) <= 32
    assert extract_tool_summary_fields(
        "cpms_order_communications",
        {"association": "device_window_candidate", "sources": [{"name": "a"}, {"name": "b"}]},
    ) == {"关联": "device_window_candidate", "来源": "2个来源"}


def test_tariff_summary_stores_name_or_count(operator):  # noqa: F811
    from aiops_diagnostics.operator.cpms_task_store import summarize_tool

    qa = request(operator["client"]).json()["qa_id"]
    assert terminal(operator, qa).json()["status"] == "completed"
    ctx = operator["ctx"]
    run_id = ctx.agent_run_store.by_qa(qa).run_id
    tool = "cpms_order_tariff"
    for template, expected in [('[{"name":"标准费率","items":[1,2,3,4]}]', "标准费率"), ("[{},{}]", "2项")]:
        task = SimpleNamespace(arguments={}, evidence={tool: {"data": {"feeTemplate": template}}})
        summarize_tool(ctx.operator_cpms, run_id, task, tool)
        assert ctx.agent_run_store.get(run_id).tool_summaries[tool] == {"费率模板": expected}
