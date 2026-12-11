"""周期可用报告：真实 SQLite 和线程池；仅替换身份目录和业务只读库。"""

import time
from contextlib import nullcontext
from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from aiops_diagnostics.common.scalar_rules import format_stored_time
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
        context = super().resolve("token" if token in ("other", "revoked") else token, **kwargs)
        subject = replace(context.subject, b_user_id="B-2") if token == "other" else context.subject
        return replace(
            context,
            caller=subject,
            subject=subject,
            scope_fingerprint="",
            data_scope=DataScope(type="organ", site_ids=() if token == "revoked" else ("S-1",)),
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
    assert polled["result"]["sections"]["overview"]["meta"]["scope_mode"] == "selected"
    assert polled["summary_card"]["site_name"] == "S-1"
    assert polled["summary_card"]["report_file"]["format"] == "docx"
    preview_url = polled["summary_card"]["preview"]["url"]
    preview = client.get(preview_url, headers=_headers()).json()
    assert preview["view"] == "preview" and preview["schema_version"] == 1 and preview["result"] is None
    assert preview["locale"] == "zh-CN" and preview["ui_i18n"]["nav.overview"]
    assert preview["preview_data"]["overview"]["effective_abnormal_orders"] == 1
    for path, headers in (
        (preview_url, {**_headers(), "Authorization": "Bearer revoked"}),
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
    polled = _poll(client, created.json()["report_id"])
    assert polled["result"]["reason_code"] == "SCOPE_EMPTY"
    assert "选定场站（共 0 个场站" in polled["result"]["report_markdown"]
    assert "not-visible" not in repr((polled["result"], polled["summary_card"]))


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


def test_future_window_rejected_before_start(client, monkeypatch):
    from datetime import UTC, datetime

    start = datetime.now(UTC) + timedelta(days=1)
    runtime = client.app.state.gateway.runtime
    monkeypatch.setattr(
        runtime, "start_periodic_availability_report", lambda *a, **k: pytest.fail("不应建单")
    )
    r = client.post(
        PATH,
        headers=_headers(),
        json={
            **BODY,
            "window_start": format_stored_time(start),
            "window_end": format_stored_time(start + timedelta(days=1)),
        },
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_TIME_WINDOW"


@pytest.mark.parametrize("failure", ["", "compute", "reserve", "upload", "direct_only"])
def test_export_delivery_lifecycle(client, monkeypatch, failure):
    from io import BytesIO
    from unittest.mock import Mock
    from zipfile import ZipFile

    from operations.test_periodic_report_i18n import file_text

    gateway = client.app.state.gateway
    center = Mock(download_export_type=10086)
    monkeypatch.setattr(gateway, "download_center", center)
    center.is_configured.return_value = failure != "direct_only"
    center.save_import_record.return_value = "f-1"
    center.upload_file.return_value = "https://private.example/secret"
    center.upload_and_register_export.return_value = (center.upload_file.return_value, "f-2")
    if failure == "reserve":
        center.save_import_record.side_effect = OSError()
    if failure == "upload":
        center.upload_file.side_effect = OSError()

    def compute(*a, **kw):
        if failure == "compute":
            raise RuntimeError("source unavailable")
        return {"ai_diagnosis_status": "completed", "sites": []}

    monkeypatch.setattr(runner, "compute_report", compute)
    initial_format = "xlsx" if failure else "pdf"
    created = client.post(
        PATH, headers=_headers(), json={**BODY, "export_format": initial_format, "site_ids": ["S-1"]}
    )
    assert created.status_code == 202, created.text
    rid = created.json()["report_id"]
    resource = f"{PATH}/{rid}"
    report = _poll(client, rid)
    until = time.monotonic() + 3
    while report["export"]["status"] == "generating" and time.monotonic() < until:
        time.sleep(0.01)
        report = client.get(resource, headers=_headers()).json()
    assert report["status"] == ("failed" if failure == "compute" else "completed")
    assert report["export"]["status"] == ({"": "ready", "direct_only": "direct_only"}.get(failure, "failed"))
    if failure != "direct_only":
        args = center.save_import_record.call_args.kwargs
        assert (args["state"], args["direction"], args["export_type"]) == (0, -1, 10086)
    if failure in ("upload", "compute"):
        wait_until = time.monotonic() + 3
        while not center.update_import_record.called and time.monotonic() < wait_until:
            time.sleep(0.01)
        assert center.update_import_record.call_args.kwargs["state"] == 3
    if not failure:
        upload = center.upload_file.call_args.kwargs
        assert upload["content_type"] == "application/pdf" and upload["file_bytes"].startswith(b"%PDF-")
        assert (
            center.update_import_record.call_args.kwargs["result_detail"] == center.upload_file.return_value
        )
        assert "选定场站" in file_text(upload["file_bytes"], "pdf")
        assert report["export"]["notify_file_center"] is True
    assert "storage_url" not in repr(report) and center.upload_file.return_value not in repr(report)
    for suffix, method in (("file", "get"), ("export", "post")):
        call = getattr(client, method)
        kwargs = {"json": {}} if method == "post" else {}
        for token in ("other", "revoked"):
            r = call(
                resource + "/" + suffix, headers={**_headers(), "Authorization": f"Bearer {token}"}, **kwargs
            )
            assert r.status_code == 404
        if failure == "compute":
            assert call(resource + "/" + suffix, headers=_headers(), **kwargs).status_code == 409
    if failure == "compute":
        return
    card = report["summary_card"]
    assert card["site_name"] == "选定场站" and card["summary"] and card["priority_actions"] == []
    assert card["report_file"] == {
        "title": f"充电桩场地运维可用报告（{card['date_range']}）",
        "format": initial_format,
        "url": resource + "/file?format=" + initial_format,
    }
    assert (
        set(card["metric_statuses"])
        == set(card["metrics"])
        == {
            "gun_time_availability",
            "fault_free_order_rate",
            "unrecovered_hardware_faults",
            "continuous_offline_piles",
        }
    )
    assert client.post(resource + "/export", headers=_headers(), json={"format": "html"}).status_code == 422
    assert report["export"]["available_formats"] == ["docx", "xlsx", "pdf"]
    assert (
        report["export"]["download_formats"]
        == list(report["export"]["file_download_urls"])
        == ["docx", "xlsx", "pdf", "html"]
    )
    for fmt, url in report["export"]["file_download_urls"].items():
        assert url == resource + "/file?format=" + fmt
        assert client.get(url).status_code == 401
        assert client.get(url, headers={**_headers(), "Authorization": "Bearer revoked"}).status_code == 404
        r = client.get(url, headers=_headers())
        assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
        assert "filename*=UTF-8''" in r.headers["Content-Disposition"]
        if fmt == "html":
            assert r.headers["Content-Type"] == "text/html; charset=utf-8"
            assert (
                r.headers["Content-Security-Policy"]
                == "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:;"
            )
            assert "选定场站" in r.text and r.content.startswith(b"<!DOCTYPE html>")
            continue
        assert "选定场站" in file_text(r.content, fmt)
        if fmt == "pdf":
            assert r.headers["Content-Type"] == "application/pdf" and r.content.startswith(b"%PDF-")
            continue
        with ZipFile(BytesIO(r.content)) as z:
            assert {"docx": "word/document.xml", "xlsx": "xl/workbook.xml"}[fmt] in z.namelist()
    r = client.post(resource + "/export", headers=_headers(), json={"format": "pdf"})
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert r.json()["download_center_record_id"] == "f-2" and r.json()["direction"] == -1
    assert "https://" not in r.text and "storage_url" not in r.text
    assert r.json()["file_download_url"] == resource + "/file?format=pdf"
    args = center.upload_and_register_export.call_args.kwargs
    assert args["content_type"] == "application/pdf" and args["file_bytes"].startswith(b"%PDF-")
    assert "选定场站" in file_text(args["file_bytes"], "pdf")
    assert args["file_name"].endswith(".pdf")
    assert gateway.store.get_periodic_export_meta(rid)["download_center_record_id"] == "f-2"
    updated = client.get(resource, headers=_headers()).json()
    assert updated["summary_card"]["report_file"]["format"] == "pdf"
    assert center.upload_file.return_value not in repr(updated)


def test_periodic_export_recovery_cas_and_terminal_downgrade(client) -> None:
    store = client.app.state.gateway.store
    scope_fp = _Resolver().resolve("token", required_scope="operator").scope_fingerprint
    job = store.create_analysis_job(
        scope_fp,
        kind="periodic_availability",
        card="weekly",
        rule_version="periodic-availability-v1",
        tenant_id="T-1",
        site_ids=None,
        window_start=BODY["window_start"],
        window_end=BODY["window_end"],
    )
    rid = job["diagnosis_id"]
    store.update_periodic_export_meta(
        rid, status="generating", format="docx", download_center_record_id="rec-bg"
    )
    # Manual export supersedes rec-bg with rec-manual; stale background CAS must not clobber it.
    store.update_periodic_export_meta(
        rid, status="ready", format="xlsx", download_center_record_id="rec-manual", file_name="manual.xlsx"
    )
    after_stale = store.update_periodic_export_meta(
        rid,
        status="failed",
        format="docx",
        download_center_record_id="rec-bg",
        expected_record_id="rec-bg",
    )
    assert after_stale["download_center_record_id"] == "rec-manual"
    assert after_stale["status"] == "ready"

    # Restart recovery converges stuck 'generating' export meta even on an already-completed job.
    store.update_standard_diagnosis(rid, status="completed", result={"sites": []})
    store.update_periodic_export_meta(
        rid, status="generating", format="docx", download_center_record_id="rec-stuck"
    )
    store.recover_interrupted_jobs()
    recovered = store.get_periodic_export_meta(rid)
    assert recovered["status"] == "failed"
    assert recovered["notify_file_center"] is False

    # Terminal failed/expired job view fail-closes any leftover generating export state.
    job2 = store.create_analysis_job(
        scope_fp,
        kind="periodic_availability",
        card="weekly",
        rule_version="periodic-availability-v1",
        tenant_id="T-1",
        site_ids=None,
        window_start=BODY["window_start"],
        window_end=BODY["window_end"],
    )
    rid2 = job2["diagnosis_id"]
    store.update_periodic_export_meta(
        rid2, status="generating", format="docx", download_center_record_id="rec-exp"
    )
    store.update_standard_diagnosis(rid2, status="expired", error_code="DIAGNOSIS_EXPIRED")
    polled = client.get(f"{PATH}/{rid2}", headers=_headers())
    assert polled.status_code == 200
    assert polled.json()["status"] == "expired"
    assert polled.json()["export"]["status"] == "failed"
    assert polled.json()["export"]["notify_file_center"] is False


@pytest.mark.parametrize(
    ("header", "tag"), [("en-US", "en"), ("th-TH", "th"), ("km-KH", "km"), ("zh-Hant", "zh-Hant")]
)
def test_created_language_owns_card_and_all_downloads(client, monkeypatch, header, tag):
    from io import BytesIO
    from xml.etree import ElementTree as ET
    from zipfile import ZipFile

    from pypdf import PdfReader

    from aiops_diagnostics.operator.periodic_report_copy import report_copy
    from operations.test_periodic_report_i18n import file_text

    monkeypatch.setattr(runner, "scoped_mysql_source", lambda *args: nullcontext(None))
    monkeypatch.setattr(
        runner, "read_baseline", lambda *args: dict(assets=[], orders=[], faults=[], offline=[])
    )
    created = client.post(PATH, json=BODY, headers={**_headers(), "Accept-Language": header})
    assert created.status_code == 202
    rid = created.json()["report_id"]
    _poll(client, rid)
    alternate = {**_headers(), "Accept-Language": "fr-FR"}
    body = client.get(f"{PATH}/{rid}", headers=alternate).json()
    assert body["language"] == body["result"]["sections"]["overview"]["meta"]["language"] == tag
    c = report_copy(tag)
    assert c["title"] in body["summary_card"]["report_file"]["title"]
    for fmt, url in body["export"]["file_download_urls"].items():
        response = client.get(url, headers=alternate)
        assert response.status_code == 200
        if fmt == "pdf":
            assert PdfReader(BytesIO(response.content)).metadata.title == c["title"]
        elif fmt == "html":
            assert c["title"] in response.text
        elif fmt == "docx":
            assert c["title"] in file_text(response.content, fmt)
        else:
            with ZipFile(BytesIO(response.content)) as z:
                tabs = ET.fromstring(z.read("xl/workbook.xml")).findall(".//{*}sheet")
                assert [s.get("name") for s in tabs] == c["tabs"].split("~")


def test_file_center_records_remain_in_job_language(client, monkeypatch):
    from aiops_diagnostics.operator.download_center import DownloadCenterClient, DownloadCenterError
    from aiops_diagnostics.operator.periodic_report_copy import report_copy

    pending, updates = [], []

    def save(self, **kw):
        pending.append(kw)
        return f"R-{len(pending)}"

    def update(self, **kw):
        updates.append(kw)

    center = DownloadCenterClient("https://storage.example.invalid", "https://center.example.invalid")
    monkeypatch.setattr(client.app.state.gateway, "download_center", center)
    monkeypatch.setattr(DownloadCenterClient, "save_import_record", save)
    monkeypatch.setattr(DownloadCenterClient, "update_import_record", update)
    monkeypatch.setattr(
        DownloadCenterClient, "upload_file", lambda self, **kw: "https://storage.example.invalid/file"
    )
    monkeypatch.setattr(runner, "scoped_mysql_source", lambda *args: nullcontext(None))
    monkeypatch.setattr(
        runner, "read_baseline", lambda *args: dict(assets=[], orders=[], faults=[], offline=[])
    )
    create = client.post(
        PATH, headers={**_headers(), "Accept-Language": "de"}, json=dict(BODY, export_format="xlsx")
    )
    assert create.status_code == 202
    rid = create.json()["report_id"]
    assert _poll(client, rid)["status"] == "completed"
    deadline = time.monotonic() + 3
    while not updates and time.monotonic() < deadline:
        time.sleep(0.01)
    c = report_copy("de")
    assert pending[0]["file_name"] == f"{c['file_prefix']}.xlsx" and pending[0]["result"] == c["pending"]
    assert updates[0]["result"] == c["success"] and updates[0]["state"] == 1

    def fail(self, **kw):
        raise DownloadCenterError("UPLOAD_FAILED", "upstream unavailable")

    monkeypatch.setattr(DownloadCenterClient, "upload_file", fail)
    retry = client.post(
        f"{PATH}/{rid}/export", headers={**_headers(), "Accept-Language": "en"}, json={"format": "docx"}
    )
    assert retry.status_code == 502 and pending[1]["result"] == c["pending"]
    assert updates[1]["result"] == f"{c['failed']}(UPLOAD_FAILED)" and updates[1]["state"] == 3


def test_periodic_report_locks_request_timezone_across_card_markdown_and_exports(client, monkeypatch):
    from operations.test_periodic_report_i18n import file_text

    monkeypatch.setattr(runner, "scoped_mysql_source", lambda *args: nullcontext(None))
    monkeypatch.setattr(
        runner,
        "read_baseline",
        lambda *args: {
            "assets": [
                {
                    "site_id": "S-1",
                    "site_name": "Bangkok Hub",
                    "device_id": "D-1",
                    "device_code": "CHG-BKK-01",
                    "gun_count": 2,
                    "is_operational": 1,
                }
            ],
            "orders": [],
            "faults": [
                {
                    "site_id": "S-1",
                    "device_id": "D-1",
                    "gun_no": "01",
                    "error_code": "0x02",
                    "fault_time": "2026-07-01T02:30:00+00:00",
                    "recover_time": None,
                }
            ],
            "offline": [],
        },
    )
    # 泰国时间 2026-07-01 00:00 (+07:00) 至 2026-07-08 00:00 (+07:00)
    bkk_body = {
        "period_type": "weekly",
        "window_start": "2026-07-01T00:00:00+07:00",
        "window_end": "2026-07-08T00:00:00+07:00",
    }
    created = client.post(
        PATH,
        json=bkk_body,
        headers={**_headers(), "Accept-Language": "en", "Timezone": "Asia/Bangkok"},
    )
    assert created.status_code == 202, created.text
    rid = created.json()["report_id"]
    _poll(client, rid)

    # 即使后续以不同 Timezone 请求头轮询与下载，仍锁定建单时的 Asia/Bangkok
    other_headers = {**_headers(), "Accept-Language": "zh", "Timezone": "America/New_York"}
    body = client.get(f"{PATH}/{rid}", headers=other_headers).json()
    assert body["result"]["sections"]["overview"]["meta"]["timezone"] == "Asia/Bangkok"
    assert body["summary_card"]["date_range"] == "2026-07-01 to 2026-07-07"
    # 02:30 UTC == 09:30 Asia/Bangkok（而不是 10:30 Asia/Shanghai）
    assert "2026-07-01 09:30" in body["result"]["report_markdown"]
    assert "2026-07-01 10:30" not in body["result"]["report_markdown"]
    for fmt, url in body["export"]["file_download_urls"].items():
        resp = client.get(url, headers=other_headers)
        assert resp.status_code == 200
        text = resp.text if fmt == "html" else file_text(resp.content, fmt)
        assert "2026-07-01 09:30" in text
        assert "2026-07-01 10:30" not in text
        assert "2026-07-01" in resp.headers["content-disposition"]
        assert "2026-07-07" in resp.headers["content-disposition"]


def test_periodic_report_timezone_precedence_and_validation(client, monkeypatch):
    monkeypatch.setattr(runner, "scoped_mysql_source", lambda *args: nullcontext(None))
    monkeypatch.setattr(
        runner, "read_baseline", lambda *args: dict(assets=[], orders=[], faults=[], offline=[])
    )
    # 1. 非法 Timezone 请求头安全回退 Asia/Shanghai，不阻断建单
    invalid_header = client.post(PATH, json=BODY, headers={**_headers(), "Timezone": "../etc/passwd"})
    assert invalid_header.status_code == 202
    polled = _poll(client, invalid_header.json()["report_id"])
    assert polled["result"]["sections"]["overview"]["meta"]["timezone"] == "Asia/Shanghai"

    # 2. 请求体显式传入合法 timezone 优先于请求头
    body_override = client.post(
        PATH,
        json={**BODY, "timezone": "America/Sao_Paulo"},
        headers={**_headers(), "Timezone": "Asia/Shanghai"},
    )
    assert body_override.status_code == 202
    polled_override = _poll(client, body_override.json()["report_id"])
    assert polled_override["result"]["sections"]["overview"]["meta"]["timezone"] == "America/Sao_Paulo"

    # 3. 请求体显式传入非法 timezone 触发 422 INVALID_REQUEST
    bad_body = client.post(
        PATH,
        json={**BODY, "timezone": "Mars/Olympus"},
        headers=_headers(),
    )
    assert bad_body.status_code == 422
    assert bad_body.json()["error"]["code"] == "INVALID_REQUEST"


@pytest.mark.parametrize("raw_json", ["{bad", "123", '"2080622942717681665"'])
def test_corrupted_stored_site_ids_json_fails_closed(client, monkeypatch, raw_json):
    monkeypatch.setattr(runner, "scoped_mysql_source", lambda *args: nullcontext(None))
    monkeypatch.setattr(
        runner, "read_baseline", lambda *args: dict(assets=[], orders=[], faults=[], offline=[])
    )
    created = client.post(PATH, json={**BODY, "site_ids": ["1"]}, headers=_headers())
    assert created.status_code == 202
    rid = created.json()["report_id"]
    _poll(client, rid)
    store = client.app.state.gateway.store
    with store._connection(write=True) as conn:
        conn.execute("UPDATE async_jobs SET site_ids_json = ? WHERE diagnosis_id = ?", (raw_json, rid))
    res = client.get(f"{PATH}/{rid}", headers=_headers())
    assert res.status_code == 503 and res.json()["error"]["code"] == "PERIODIC_REPORT_UNAVAILABLE"


def test_preview_while_queued(client, monkeypatch):
    runtime = client.app.state.gateway.runtime
    monkeypatch.setattr(
        runtime,
        "get_periodic_availability_report",
        lambda *a: {
            "diagnosis_id": "queued-report",
            "card": "weekly",
            "status": "queued",
            "language": "fr",
            "result": None,
        },
    )
    response = client.get(PATH + "/queued-report?view=preview", headers=_headers())
    assert response.status_code == 200
    body = response.json()
    assert body["preview_data"] is body["result"] is None and body["locale"] == "fr"
    assert "summary_card" not in body and body["ui_i18n"]["nav.overview"]


def test_preview_pagination_cache_idle_eviction_and_scope_isolation(client, monkeypatch):
    from aiops_diagnostics.gateway import response_views
    from operations.test_periodic_availability import DEVICE, fault, outage
    from operations.test_periodic_report_preview import multi

    def read_multi(mysql, sites, start, end):
        ids = ("emergency", "module", "fake", "idle", "jitter", "jitter_gd")
        return {
            "assets": [
                dict(
                    DEVICE,
                    site_id=k,
                    site_name=k,
                    site_address=(
                        "广东省广州市海珠区"
                        if k in ("module", "jitter_gd")
                        else "广西壮族自治区南宁市"
                        if k == "jitter"
                        else ""
                    ),
                    province_code=(
                        "440000" if k in ("module", "jitter_gd") else "450000" if k == "jitter" else None
                    ),
                    device_code=k,
                    device_id=k,
                    child_device_id="a",
                    pile_brand="YKC1.6",
                )
                for k in ids
            ],
            "orders": [
                dict(
                    DEVICE,
                    site_id="fake",
                    device_id="fake",
                    status=5,
                    order_count=6,
                    stopped_reason_code="187",
                )
            ],
            "faults": [
                dict(fault(10, None), site_id="module", device_id="module", error_code="0x02"),
                dict(fault(0, None), site_id="emergency", device_id="emergency", error_code="0x01"),
                *(
                    dict(
                        fault(0, 1),
                        site_id=sid,
                        site_name=sid,
                        device_id=sid,
                        device_code=sid,
                        child_device_id="a",
                        fault_time=start + timedelta(minutes=m),
                        recover_time=start + timedelta(minutes=m + 1),
                    )
                    for sid in ("jitter", "jitter_gd")
                    for m in (5, 15, 25)
                ),
            ],
            "offline": [dict(outage(45, None), site_id="module", device_id="module")],
        }

    # Allow all 5 sites in scope for this test.
    monkeypatch.setattr(runner, "scoped_mysql_source", lambda *a: nullcontext("mysql"))
    monkeypatch.setattr(runner, "read_baseline", read_multi)
    monkeypatch.setattr(
        runner, "run_ai_attribution", lambda **kw: runner.AttributionOutcome("skipped_customer_edge")
    )
    _ = multi  # keep import symmetry

    created = client.post(PATH, json=BODY, headers=_headers())
    assert created.status_code == 202, created.text
    rid = created.json()["report_id"]
    polled = _poll(client, rid)
    assert polled["status"] == "completed"

    # 1. Backward compatibility: ?view=preview without pagination returns full preview_data
    build_calls = []
    real_build = response_views.build_periodic_preview_data

    def counted_build(**kwargs):
        build_calls.append(kwargs["report_id"])
        return real_build(**kwargs)

    monkeypatch.setattr(response_views, "build_periodic_preview_data", counted_build)
    full_preview_res = client.get(f"{PATH}/{rid}?view=preview", headers=_headers())
    assert full_preview_res.status_code == 200
    full_preview = full_preview_res.json()["preview_data"]
    assert len(build_calls) == 1

    # 2. Paginated section query hits derived cache (no rebuild) and bounds page size
    p1 = client.get(f"{PATH}/{rid}?view=preview&section=p0&page=1&page_size=1", headers=_headers())
    assert p1.status_code == 200
    body1 = p1.json()
    assert body1["preview_data"] is None
    page1 = body1["preview_page"]
    assert page1["section"] == "p0"
    assert page1["total"] == 2
    assert page1["page"] == 1
    assert page1["page_size"] == 1
    assert page1["has_more"] is True
    assert len(page1["items"]) == 1
    assert len(build_calls) == 1  # served from derived cache

    p2 = client.get(f"{PATH}/{rid}?view=preview&section=p0&page=2&page_size=1", headers=_headers())
    assert p2.status_code == 200
    page2 = p2.json()["preview_page"]
    assert page2["has_more"] is False
    assert len(page2["items"]) == 1
    assert [i["name"] for i in page1["items"] + page2["items"]] == [
        s["name"] for g in full_preview["dispatch"]["p0_groups"] for s in g["sites"]
    ]

    # 3. Filtering by group / region / q
    filtered = client.get(
        f"{PATH}/{rid}?view=preview&section=p0&group=rectifier&region=广东&q=module",
        headers=_headers(),
    )
    assert filtered.status_code == 200
    fpage = filtered.json()["preview_page"]
    assert fpage["total"] == 1 and fpage["items"][0]["name"] == "module"

    # 4. Summary mode omits heavy arrays while preserving KPIs and counts
    summary_res = client.get(f"{PATH}/{rid}?view=preview&section=summary", headers=_headers())
    assert summary_res.status_code == 200
    sdata = summary_res.json()["preview_data"]
    assert sdata["overview"] == full_preview["overview"]
    assert all(g["sites"] == [] for g in sdata["dispatch"]["p0_groups"])
    assert sdata["focus"]["fake_online_sites"] == []
    assert sdata["insights"]["subhealthy_devices"] == []
    assert sdata["assets_and_actions"]["batches"] == []

    # 5. Conservation across all other sections
    all_dispatch = [
        s
        for tier in ("p0", "p1", "p2")
        for g in full_preview["dispatch"][f"{tier}_groups"]
        for s in g["sites"]
    ]
    for sec, expected_items in (
        ("dispatch", all_dispatch),
        ("fake_online_sites", full_preview["focus"]["fake_online_sites"]),
        ("subhealthy_devices", full_preview["insights"]["subhealthy_devices"]),
        ("batches", full_preview["assets_and_actions"]["batches"]),
    ):
        collected = []
        page_no = 1
        while True:
            r = client.get(
                f"{PATH}/{rid}?view=preview&section={sec}&page={page_no}&page_size=2",
                headers=_headers(),
            )
            assert r.status_code == 200
            pg = r.json()["preview_page"]
            collected.extend(pg["items"])
            assert pg["total"] == len(expected_items)
            if not pg["has_more"]:
                break
            page_no += 1
        assert len(collected) == len(expected_items)

    # 6. Cross-subject & revoked callers receive 404 on paginated slices
    for bad_token in ("other", "revoked"):
        r = client.get(
            f"{PATH}/{rid}?view=preview&section=p0&page=1&page_size=1",
            headers={**_headers(), "Authorization": f"Bearer {bad_token}"},
        )
        assert r.status_code == 404 and r.json()["error"]["code"] == "PERIODIC_REPORT_NOT_FOUND"

    # Store-level scope_fingerprint isolation: another scope cannot read cached preview
    store = client.app.state.gateway.store
    assert store.get_periodic_preview_cache(rid, "other-scope-fingerprint", "zh") is None

    # 7. Pagination params without section or unsupported region filter fail closed with 422
    bad_q = client.get(f"{PATH}/{rid}?view=preview&page=1&page_size=10", headers=_headers())
    assert bad_q.status_code == 422
    for unsupported_sec in ("single_site_piles", "batches"):
        bad_region = client.get(
            f"{PATH}/{rid}?view=preview&section={unsupported_sec}&region=广东省广州市",
            headers=_headers(),
        )
        assert bad_region.status_code == 422 and bad_region.json()["error"]["code"] == "INVALID_PREVIEW_QUERY"

    # 7b. subhealthy_devices carries resolved site region and filters across two regions
    sub_all = full_preview["insights"]["subhealthy_devices"]
    assert {item["region"] for item in sub_all} == {"广东", "广西"}
    for region_name, expected_site in (("广东", "jitter_gd"), ("广西", "jitter")):
        sub_match = client.get(
            f"{PATH}/{rid}?view=preview&section=subhealthy_devices&region={region_name}&page=1&page_size=10",
            headers=_headers(),
        )
        assert sub_match.status_code == 200
        pg = sub_match.json()["preview_page"]
        assert pg["total"] == 1 and pg["items"][0]["site_name"] == expected_site
    sub_miss = client.get(
        f"{PATH}/{rid}?view=preview&section=subhealthy_devices&region=不存在省&page=1&page_size=10",
        headers=_headers(),
    )
    assert sub_miss.status_code == 200 and sub_miss.json()["preview_page"]["total"] == 0

    # 7c. Switching export format refreshes cached preview_data.report_file without cache rebuild
    builds_before_export = len(build_calls)
    monkeypatch.setattr(
        type(client.app.state.gateway.download_center),
        "upload_and_register_export",
        lambda self, **kw: ("oss-key", "rec-pdf-1"),
    )
    exp = client.post(f"{PATH}/{rid}/export", json={"format": "pdf"}, headers=_headers())
    assert exp.status_code == 200, exp.text
    after_export = client.get(f"{PATH}/{rid}?view=preview", headers=_headers())
    assert after_export.status_code == 200
    after_body = after_export.json()
    assert len(build_calls) == builds_before_export  # still served from derived cache
    assert after_body["summary_card"]["report_file"]["format"] == "pdf"
    assert after_body["preview_data"]["report_file"]["url"].endswith("format=pdf")
    assert after_body["preview_data"]["report_file"]["filename"].endswith(".pdf")
    assert "PDF" in after_body["preview_data"]["report_file"]["label"]

    # 8. Idle 24h (86400s) lazy eviction deletes derived cache and rebuilds on demand from async_jobs
    fake_now = [1_800_000_000.0]
    monkeypatch.setattr("aiops_diagnostics.gateway.gateway_store.time.time", lambda: fake_now[0])
    # Re-populate at controlled timestamp
    store.invalidate_periodic_preview_cache(rid)
    r_fresh = client.get(f"{PATH}/{rid}?view=preview&section=p0&page=1&page_size=2", headers=_headers())
    assert r_fresh.status_code == 200
    builds_after_seed = len(build_calls)

    # Access after 12h refreshes last_accessed_at -> still cached after another 12h + 1s from seed
    fake_now[0] += 43_200.0
    r_mid = client.get(f"{PATH}/{rid}?view=preview&section=p0&page=1&page_size=2", headers=_headers())
    assert r_mid.status_code == 200
    assert len(build_calls) == builds_after_seed

    fake_now[0] += 43_201.0  # 12h+1s since last access (24h+1s since seed) -> still alive
    r_still = client.get(f"{PATH}/{rid}?view=preview&section=p0&page=1&page_size=2", headers=_headers())
    assert r_still.status_code == 200
    assert len(build_calls) == builds_after_seed

    # Silent for full 86400s -> lazily evicted and rebuilt from frozen async_jobs
    fake_now[0] += 86_400.0
    r_rebuilt = client.get(f"{PATH}/{rid}?view=preview&section=p0&page=1&page_size=2", headers=_headers())
    assert r_rebuilt.status_code == 200
    assert r_rebuilt.json()["preview_page"]["total"] == 2
    assert len(build_calls) == builds_after_seed + 1
    # Original async_jobs frozen result remains intact
    still_full = client.get(f"{PATH}/{rid}", headers=_headers())
    assert still_full.status_code == 200 and still_full.json()["result"] is not None


@pytest.mark.parametrize("cache_failure", ["read", "write"])
def test_preview_uses_frozen_report_when_derived_cache_is_unavailable(client, monkeypatch, cache_failure):
    monkeypatch.setattr(runner, "scoped_mysql_source", lambda *args: nullcontext("mysql"))
    monkeypatch.setattr(
        runner,
        "read_baseline",
        lambda *args: {
            "assets": [],
            "orders": [{"site_id": "S-1", "type": 1, "status": 5}],
            "faults": [],
            "offline": [],
        },
    )
    monkeypatch.setattr(
        runner, "run_ai_attribution", lambda **kw: runner.AttributionOutcome("degraded_model_unavailable")
    )
    created = client.post(PATH, json={**BODY, "site_ids": ["S-1"]}, headers=_headers())
    assert created.status_code == 202, created.text
    report_id = created.json()["report_id"]
    frozen = _poll(client, report_id)["result"]
    store = client.app.state.gateway.store
    if cache_failure == "read":
        store._preview_cache_path.write_bytes(b"invalid derived SQLite file")
    else:

        def write_unavailable(*args, **kwargs):
            raise OSError("fixture: cache write unavailable")

        monkeypatch.setattr(store, "put_periodic_preview_cache", write_unavailable)

    for query in ("view=preview", "section=summary", "section=p0"):
        response = client.get(f"{PATH}/{report_id}?{query}", headers=_headers())
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["result"] is None
        if query == "section=p0":
            assert body["preview_page"]["section"] == "p0"
        else:
            assert body["preview_data"]["overview"]["effective_abnormal_orders"] == 1

    assert client.get(f"{PATH}/{report_id}", headers=_headers()).json()["result"] == frozen
    denied = client.get(
        f"{PATH}/{report_id}?view=preview", headers={**_headers(), "Authorization": "Bearer other"}
    )
    assert denied.status_code == 404
    if cache_failure == "read":
        assert store._preview_cache_path.read_bytes() == b"invalid derived SQLite file"
