"""语义事实一致性只影响交付，不允许改变权限或恢复被取消的任务。"""

from types import SimpleNamespace

import pytest

from aiops_diagnostics.operator import operator_answer_review
from operations.test_operator_cpms import environment, terminal


def test_native_answer_does_not_call_legacy_model_reviewer(tmp_path, monkeypatch):
    from operations.test_operator_cpms import request

    with environment(tmp_path, monkeypatch) as f:

        def unexpected(*args, **kwargs):
            pytest.fail("native execution must not invoke the legacy second model")

        monkeypatch.setattr(operator_answer_review, "review", unexpected)
        submitted = request(f["client"])
        assert submitted.status_code == 202
        qa = terminal(f, submitted.json()["qa_id"]).json()
        assert qa["status"] == "completed" and qa["result"]["citations"]


@pytest.mark.parametrize(
    "response,verdict",
    [
        ({"verdict": "allow", "currencies": [], "station_names": []}, "allow"),
        ({"verdict": "reject", "currencies": [], "station_names": []}, "reject"),
        ({"verdict": "allow", "extra": 1}, "unavailable"),
        ({"verdict": "allow", "currencies": "元", "station_names": []}, "unavailable"),
        ({"verdict": "allow", "currencies": [None], "station_names": []}, "unavailable"),
        ({"verdict": "allow", "currencies": [], "station_names": ["x"] * 33}, "unavailable"),
        ({"verdict": "unknown", "currencies": [], "station_names": []}, "unavailable"),
        ({"verdict": "allow", "currencies": ["元"], "station_names": []}, "allow"),
        ({"verdict": "reject", "currencies": ["元"], "station_names": []}, "reject"),
        ({"verdict": "allow", "currencies": ["元"], "station_names": ["猜测站"]}, "reject"),
        ({"verdict": "allow", "currencies": [], "station_names": ["猜测站"]}, "reject"),
    ],
)
def test_review_uses_evidence_and_actual_reply_without_credentials(monkeypatch, response, verdict):
    seen = []
    monkeypatch.setattr(operator_answer_review, "resolve_provider_api_key", lambda *args, **kwargs: "key")
    monkeypatch.setattr(
        operator_answer_review, "structured_request", lambda **kwargs: seen.append(kwargs) or response
    )
    settings = SimpleNamespace(select_provider=lambda _: SimpleNamespace(model="test"))
    result = operator_answer_review.review("这笔需要复核", {"tool": "evidence"}, [], "为什么", "zh", settings)
    assert result["verdict"] == verdict
    assert "这笔需要复核" in seen[0]["messages"][1]["content"]
    assert "key" not in seen[0]["messages"][1]["content"]
    # 复核输入必须携带本轮被拒工具清单——「查无此单」与「编造」靠它区分。
    assert '"tool_refusals"' in seen[0]["messages"][1]["content"]


@pytest.mark.parametrize("name,expected", [("Original Station", "allow"), ("猜测译名", "reject")])
def test_site_names_must_come_from_delivered_current_or_authorized_history(monkeypatch, name, expected):
    monkeypatch.setattr(operator_answer_review, "resolve_provider_api_key", lambda *a, **kw: "test")
    calls = []

    def model(**kwargs):
        calls.append(kwargs)
        return {"verdict": "allow", "currencies": [], "station_names": [name]}

    monkeypatch.setattr(operator_answer_review, "structured_request", model)
    settings = SimpleNamespace(select_provider=lambda _: SimpleNamespace(model="test"))
    history = [{"cpms_site_search": {"data": {"records": [{"name": "Original Station"}]}}}]
    result = operator_answer_review.review("解释上次站点", {}, [], "问", "zh", settings, history)
    assert result["verdict"] == expected and len(calls) == 1
    unresolved = {"cpms_station_plan": {"data": {"name": "Central"}}}
    assert operator_answer_review.known_facts([unresolved]) == set()
    resolved = {
        "cpms_station_plan": {
            "data": {"name": "Central", "site_id": "SITE-1", "rules": {"name": "Central Charging Station"}}
        }
    }
    assert operator_answer_review.known_facts([resolved]) == {"Central Charging Station"}


@pytest.mark.parametrize("exc", [ValueError("incomplete response"), AttributeError("no provider")])
def test_review_unavailable_does_not_deliver(monkeypatch, exc):
    monkeypatch.setattr(operator_answer_review, "resolve_provider_api_key", lambda *a, **kw: "test")

    def failed(**kwargs):
        raise exc

    monkeypatch.setattr(operator_answer_review, "structured_request", failed)
    settings = SimpleNamespace(select_provider=lambda _: SimpleNamespace(model="test"))
    assert operator_answer_review.review("回答", {}, [], "问", "zh", settings)["verdict"] == "unavailable"


def test_review_settings_without_provider_selection_is_unavailable(monkeypatch):
    """settings/provider 缺属性同样是复核自身不可用（ADR-0252），不穿出异常。"""
    settings = SimpleNamespace()  # 无 select_provider → AttributeError
    assert operator_answer_review.review("回答", {}, [], "问", "zh", settings)["verdict"] == "unavailable"


@pytest.mark.parametrize(
    "reason,expected",
    [
        ("quota_exhausted", "review_quota_exhausted"),
        ("auth_rejected", "review_auth_rejected"),
        ("rate_limited", "review_unavailable"),
    ],
)
def test_review_dependency_failure_keeps_only_a_fixed_reason(monkeypatch, reason, expected):
    from aiops_diagnostics.common.model_request import ModelRequestError

    monkeypatch.setattr(operator_answer_review, "resolve_provider_api_key", lambda *a, **kw: "private-key")

    def failed(**kwargs):
        raise ModelRequestError(reason, 403)

    monkeypatch.setattr(operator_answer_review, "structured_request", failed)
    settings = SimpleNamespace(select_provider=lambda _: SimpleNamespace(model="test"))
    result = operator_answer_review.review("回答", {}, [], "问", "zh", settings)
    assert result["verdict"] == "unavailable" and result["reason"] == expected
    assert "private-key" not in str(result)
