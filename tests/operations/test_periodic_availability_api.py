"""周期可用报告：真实 SQLite 和线程池；仅替换身份目录和业务只读库。"""

import time
from contextlib import nullcontext
from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from aiops_diagnostics.conversation.faq import PlatformIdentityResolver
from aiops_diagnostics.gateway.gateway_api import create_gateway_app
from aiops_diagnostics.identity.scope_context import DataScope
from aiops_diagnostics.operator import periodic_availability_runner as runner
from operations.test_ops_analysis_api import WINDOW, _Directory, _headers
from operations.test_ops_analysis_api import _Resolver as BaseResolver
from operations.test_ops_analysis_runtime import _runtime

PATH = "/v1/site-ops/availability-reports"
BODY = {"period_type": "weekly", **WINDOW}


class _Resolver(BaseResolver):
    def resolve(self, token, **kwargs):
        context = super().resolve("token" if token == "other" else token, **kwargs)
        subject = replace(context.subject, b_user_id="B-2") if token == "other" else context.subject
        return replace(
            context,
            caller=subject,
            subject=subject,
            scope_fingerprint="",
            data_scope=DataScope(type="organ", site_ids=("S-1",)),
        )


@pytest.fixture
def client(tmp_path, monkeypatch):
    runtime, store = _runtime(tmp_path, monkeypatch)
    app = create_gateway_app(
        settings=runtime.gateway_settings,
        store=store,
        runtime=runtime,
        caller_resolver=_Resolver(),
        platform_resolver=PlatformIdentityResolver(_Directory()),
    )
    with TestClient(app) as c:
        yield c


def _poll(client, report_id):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        response = client.get(f"{PATH}/{report_id}", headers=_headers())
        assert response.status_code == 200
        body = response.json()
        if body["status"] not in ("queued", "running"):
            return body
        time.sleep(0.01)
    pytest.fail("报告未返终态")


def test_scoped_report_lifecycle(client, monkeypatch):
    def source(settings, scope):
        assert scope.tenant_id == "T-1"
        return nullcontext("mysql")

    def read(mysql, sites, start, end):
        assert mysql == "mysql" and sites == ("S-1",)
        assert end - start == timedelta(days=1)
        return {
            "assets": [],
            "orders": [{"site_id": "S-1", "type": 1, "status": 5}],
            "faults": [],
            "offline": [],
        }

    monkeypatch.setattr(runner, "scoped_mysql_source", source)
    monkeypatch.setattr(runner, "read_baseline", read)
    monkeypatch.setattr(
        runner, "run_ai_attribution", lambda **kw: runner.AttributionOutcome("degraded_model_unavailable")
    )
    created = client.post(PATH, json={**BODY, "site_ids": ["S-1", "other"]}, headers=_headers())
    assert created.status_code == 202, created.text
    body = created.json()
    assert (body["kind"], body["period_type"], body["rule_version"]) == (
        "periodic_availability",
        "weekly",
        "periodic-availability-v1",
    )
    report_id = body["report_id"]
    polled = _poll(client, report_id)
    assert polled["status"] == "completed"
    assert polled["result"]["ai_diagnosis_status"] == "degraded_model_unavailable"
    assert "质量洞察" in polled["result"]["report_markdown"]
    assert polled["result"]["effective_abnormal_orders"] == 1
    for path, headers in (
        (f"{PATH}/{report_id}", {**_headers(), "Authorization": "Bearer other"}),
        (f"{PATH}/missing", _headers()),
    ):
        hidden = client.get(path, headers=headers)
        assert hidden.status_code == 404 and hidden.json()["error"]["code"] == "PERIODIC_REPORT_NOT_FOUND"
    assert client.get(f"/v1/standard/analyses/{report_id}", headers=_headers()).status_code == 404


def test_empty_scope_never_opens_database(client, monkeypatch):
    def no_connection(*args):
        raise AssertionError("空交集不得建连")

    monkeypatch.setattr(runner, "scoped_mysql_source", no_connection)
    created = client.post(PATH, json={**BODY, "site_ids": ["not-visible"]}, headers=_headers())
    assert created.status_code == 202
    assert _poll(client, created.json()["report_id"])["result"]["reason_code"] == "SCOPE_EMPTY"


def test_worker_failure_is_terminal(client, monkeypatch):
    def offline(*args):
        raise OSError("upstream unavailable")

    monkeypatch.setattr(runner, "scoped_mysql_source", offline)
    created = client.post(PATH, json=BODY, headers=_headers())
    body = _poll(client, created.json()["report_id"])
    assert body["status"] == "failed" and body["error"]["code"] == "PERIODIC_REPORT_FAILED"
    assert "未能完成" in body["error"]["message"]
    assert body["result"] is None and body["retry_after_ms"] is None


def test_request_language_is_forwarded_to_runner(client, monkeypatch):
    seen = {}

    def fake_compute(runtime, caller, **kwargs):
        seen["language"] = kwargs["language"]
        return {"phase": "phase1_full_report", "ai_diagnosis_status": "skipped_no_anomalies"}

    monkeypatch.setattr(runner, "compute_report", fake_compute)
    created = client.post(PATH, json=BODY, headers={**_headers(), "Accept-Language": "en"})
    assert created.status_code == 202
    assert _poll(client, created.json()["report_id"])["status"] == "completed"
    assert seen["language"] == "en"


def test_consumer_denied_and_only_operator_bearer_documented(client):
    assert client.post(PATH, json=BODY, headers=_headers("consumer")).status_code == 403
    assert client.get(f"{PATH}/missing", headers=_headers("consumer")).status_code == 403
    spec = client.get("/v1/openapi.json").json()
    for path, method, code in ((PATH, "post", "202"), (PATH + "/{report_id}", "get", "200")):
        op = spec["paths"][path][method]
        assert op["security"] == [{"OperatorBearer": []}]
        assert code in op["responses"]


@pytest.mark.parametrize(
    "invalid",
    [
        {"window_start": "2026-10-01T01:00:00"},
        {"window_end": "2026-10-02T01:00:00"},
        {"window_start": 0},
        {"window_end": WINDOW["window_start"]},
        {"window_end": "2027-01-02T00:00:01Z"},
        {"period_type": "annually"},
        {"site_ids": [""]},
        {"tenant_id": "T-2"},
    ],
)
def test_invalid_request_is_rejected(client, invalid):
    assert client.post(PATH, json={**BODY, **invalid}, headers=_headers()).status_code == 422
