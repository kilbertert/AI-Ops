"""正常公司身份驱动受管草稿的提交、回读、停止，不以builder通过代替执行。"""

import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from execution.test_app_runtime_dify_entry import dify_chat
from execution.test_app_runtime_node_entry import _Resolver

from aiops_diagnostics.gateway import gateway_api as api
from aiops_diagnostics.onboarding import self_service_identity as auth
from consumer.test_consumer_publication import APP, prepare

HEADERS = {"Authorization": "Bearer trial-key", "X-AIOps-Console-Session": "company-session"}
PATH = "/v1/dify/management/trial"


@pytest.fixture
def managed_trial(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime, kb, content, routes = prepare(env, monkeypatch, tmp_path)
        context = env["app"].state.gateway
        settings = env["settings"]
        settings.dify_trial_api_key = "trial-key"
        subject = replace(
            _Resolver().resolve("token-a", required_scope="aiops:orders:read").subject, b_user_id="manager"
        )
        from datetime import UTC, datetime

        from aiops_diagnostics.identity.scope_context import DataScope, ScopeContext

        caller = ScopeContext.build(
            caller=subject,
            subject=subject,
            delegated=False,
            effective_tenant_id="TENANT-A",
            data_scope=DataScope(type="self"),
            roles=frozenset(),
            permissions=frozenset(),
            resolved_at=datetime.now(UTC),
        )
        current = [caller]
        monkeypatch.setattr(
            auth, "identity", lambda *a: auth.ManagerIdentity("manager", "TENANT-A", False, "token")
        )
        monkeypatch.setattr(api, "authenticated_operator_console", lambda *a: (current[0], "token"))
        context.self_service.store.register(
            app_id=APP,
            tenant_id="TENANT-A",
            workspace_id="workspace-a",
            agent_name="WF01",
            profile_id="",
            actor="manager",
            entry="consumer",
            environment="env-a",
            targets={
                "knowledge_base_ids": ["kb-own"],
                "live_order_status": True,
                "live_billing_record": True,
            },
        )
        from execution.test_scoped_agent_runner import _provider

        from aiops_diagnostics.common.model_request import ModelTurnResult

        runtime._native_model_transport = lambda _spec: (_provider(), "fixture")
        runtime._native_model_step = lambda **kwargs: ModelTurnResult(
            content="客服草稿答复。", finish_reason="stop"
        )
        yield SimpleNamespace(env=env, runtime=runtime, caller=caller, current=current, routes=routes, kb=kb)


def submit(f):
    result = f.env["client"].post(PATH, headers=HEADERS, json={"app_id": APP, "question": "怎么开始充电？"})
    assert result.status_code == 202, result.text
    return result.json()["trial_id"]


def finish(f, trial_id):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        row = f.runtime.get_trial(f.caller, trial_id)
        if row["status"] not in {"queued", "running"}:
            break
        time.sleep(0.01)
    future = f.runtime._futures.get(trial_id)
    if future:
        future.result(timeout=5)
    return row


def test_unpublished_managed_trial_executes_and_reads_without_formal_route(managed_trial):
    f = managed_trial
    before = f.routes.all()
    tid = submit(f)
    row = finish(f, tid)
    assert row["status"] == "completed", row
    response = f.env["client"].post(PATH + "/result", headers=HEADERS, json={"app_id": APP, "trial_id": tid})
    assert response.status_code == 200, response.text
    assert response.json()["result"]["report"]["summary"]
    assert f.runtime.dify_run_store.by_qa(tid) is None
    assert f.routes.all() == before == ()
    assert row["trial_source_app_id"] == APP


def test_cancel_revokes_grant_and_late_reply_cannot_win(managed_trial):
    f = managed_trial
    from threading import Event

    completed_cancel = Event()
    original = f.runtime._native_model_step
    outcomes = []

    def cancel(**kwargs):
        tid = next(iter(f.runtime._trial_contexts))
        outcomes.append(
            f.env["client"]
            .post(PATH + "/cancel", headers=HEADERS, json={"app_id": APP, "trial_id": tid})
            .status_code
        )
        completed_cancel.set()
        return original(**kwargs)

    f.runtime._native_model_step = cancel
    tid = submit(f)
    row = finish(f, tid)
    assert completed_cancel.wait(5) and outcomes == [200]
    assert row["status"] == "cancelled" and row["result"] is None
    assert f.runtime.agent_run_store.by_qa(tid).state == "revoked"


def test_other_account_and_application_cannot_read_or_cancel(managed_trial):
    f = managed_trial
    tid = submit(f)
    finish(f, tid)
    other = "bbbbbbbb-2222-3333-4444-555555555555"
    f.env["app"].state.gateway.self_service.store.register(
        app_id=other,
        tenant_id="TENANT-A",
        workspace_id="workspace-a",
        agent_name="other",
        profile_id="",
        actor="manager",
        entry="consumer",
        environment="env-a",
    )
    for suffix in ("/result", "/cancel"):
        response = f.env["client"].post(
            PATH + suffix, headers=HEADERS, json={"app_id": other, "trial_id": tid}
        )
        assert response.status_code == 404, response.text
    from datetime import UTC, datetime

    from aiops_diagnostics.identity.scope_context import ScopeContext

    subject = replace(f.caller.subject, b_user_id="another-manager")
    f.current[0] = ScopeContext.build(
        caller=subject,
        subject=subject,
        delegated=False,
        effective_tenant_id="TENANT-A",
        data_scope=f.caller.data_scope,
        roles=frozenset(),
        permissions=frozenset(),
        resolved_at=datetime.now(UTC),
    )
    response = f.env["client"].post(PATH + "/result", headers=HEADERS, json={"app_id": APP, "trial_id": tid})
    assert response.status_code == 404, response.text


def test_trial_rechecks_company_scope_before_delivering_reply(managed_trial):
    f = managed_trial
    original = f.runtime._native_model_step

    def changed(**kwargs):
        f.current[0] = _Resolver().resolve("token-b", required_scope="aiops:orders:read")
        return original(**kwargs)

    f.runtime._native_model_step = changed
    tid = submit(f)
    row = finish(f, tid)
    assert row["status"] == "failed" and row["result"] is None
    assert f.runtime.dify_run_store.by_qa(tid) is None


def test_management_publish_key_cannot_run_trial(managed_trial):
    f = managed_trial
    response = f.env["client"].post(
        PATH,
        headers={**HEADERS, "Authorization": "Bearer publication-key"},
        json={"app_id": APP, "question": "怎么开始充电？"},
    )
    assert response.status_code == 403
    assert not f.runtime._trial_contexts


def test_trial_bridge_preserves_session_uses_trial_key_and_rejects_injected_scope(monkeypatch):
    import threading

    import httpx
    from dify_console_bridge import bridge

    seen = []

    def upstream(url, **kwargs):
        seen.append((url, kwargs))
        if url.endswith("/summary"):
            return 200, {"role": "editor"}
        if "/apps/" in url:
            return 200, {"id": APP}
        return 200, {"trial_id": "tr_" + "a" * 32, "status": "queued"}

    monkeypatch.setattr(bridge, "_request", upstream)
    settings = bridge.BridgeSettings(
        "127.0.0.1",
        0,
        "http://dify",
        "http://gateway",
        "publish-key",
        "http://console.example",
        "workspace",
        trial_key="trial-key",
    )
    server = bridge.make_server(settings)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    headers = {
        "Origin": "http://console.example",
        "Referer": f"http://console.example/app/{APP}/workflow",
        "Cookie": "access_token=session; csrf_token=csrf",
        "X-CSRF-Token": "csrf",
    }
    body = {"action": "trial", "app_id": APP, "question": "怎么充电？"}
    try:
        url = f"http://127.0.0.1:{server.server_port}/__aiops/manage"
        response = httpx.post(url, headers=headers, json=body)
        assert response.status_code == 200, response.text
        assert seen[-1][0].endswith("/v1/dify/management/trial")
        assert seen[-1][1]["headers"]["Authorization"] == "Bearer trial-key"
        assert seen[-1][1]["headers"]["X-AIOps-Console-Session"] == "session"
        forwarded = len([x for x in seen if "/management/trial" in x[0]])
        for extra in ({"tenant_id": "other"}, {"question": []}, {"order_no": "/"}, {"trial_id": "wrong"}):
            assert httpx.post(url, headers=headers, json={**body, **extra}).status_code == 400
        assert len([x for x in seen if "/management/trial" in x[0]]) == forwarded
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_preview_readback_refuses_revoked_knowledge(managed_trial, monkeypatch):
    f = managed_trial
    tid = submit(f)
    finish(f, tid)
    # 将旧FAQ测试图的取证元数据标为选库版本；回读必须查询当前授权目录。
    with f.runtime.store._connection(write=True) as db:
        import json

        result = json.loads(
            db.execute("SELECT result_json FROM async_jobs WHERE diagnosis_id=?", (tid,)).fetchone()[0]
        )
        result["report"].update(callback_version=6, knowledge_base_ids=["revoked-library"])
        db.execute("UPDATE async_jobs SET result_json=? WHERE diagnosis_id=?", (json.dumps(result), tid))
    monkeypatch.setattr(
        api.consumer_knowledge,
        "owned_libraries",
        lambda *a: [{"knowledge_base_id": "revoked-library", "audience": "internal"}],
    )
    response = f.env["client"].post(PATH + "/result", headers=HEADERS, json={"app_id": APP, "trial_id": tid})
    assert response.status_code == 410, response.text


def test_trial_uses_native_evidence_not_dify_grants(managed_trial):
    f = managed_trial
    tid = submit(f)
    row = finish(f, tid)
    run = f.runtime.agent_run_store.by_qa(tid)
    assert row["result"]["report"]["native_run_id"] == run.run_id
    assert run.state == "succeeded" and f.runtime.dify_run_store.by_qa(tid) is None


def test_trial_failure_exposes_a_readable_reason(managed_trial, monkeypatch):
    """试运行失败时，结果面必须给出可读原因，而不是笼统的"未完成"或内部堆栈。"""
    from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable

    f = managed_trial

    def fail_order_required(*args, **kwargs):
        raise ChatRunUnavailable("TRIAL_ORDER_REQUIRED", "请先在预览页面选定订单")

    monkeypatch.setattr(f.runtime, "_native_model_transport", fail_order_required)
    result = f.env["client"].post(
        PATH,
        headers=HEADERS,
        json={"app_id": APP, "question": "我上一个订单现在什么情况"},
    )
    assert result.status_code == 202, result.text
    trial_id = result.json()["trial_id"]
    assert finish(f, trial_id)["status"] == "failed"
    payload = (
        f.env["client"]
        .post(PATH + "/result", headers=HEADERS, json={"app_id": APP, "trial_id": trial_id})
        .json()
    )
    assert payload["error_code"] == "TRIAL_ORDER_REQUIRED"
    assert "选定的订单" in payload["error_message"]
    assert "Traceback" not in payload["error_message"]
    assert "aiops_diagnostics" not in payload["error_message"]


def test_trial_preserves_model_quota_error_without_echoing_provider(managed_trial, monkeypatch):
    from aiops_diagnostics.common.model_request import ModelRequestError

    f = managed_trial

    def fail_quota(*args, **kwargs):
        raise ModelRequestError("quota_exhausted", 429)

    monkeypatch.setattr(f.runtime, "_native_model_transport", fail_quota)
    tid = submit(f)
    row = finish(f, tid)
    assert row["status"] == "failed"
    result = f.env["client"].post(PATH + "/result", headers=HEADERS, json={"app_id": APP, "trial_id": tid})
    assert result.json()["error_code"] == "CONSUMER_MODEL_QUOTA_EXHAUSTED"
    assert "额度不足" in result.json()["error_message"]
    assert "private-provider-body" not in result.text
    assert f.runtime.dify_run_store.by_qa(tid) is None
