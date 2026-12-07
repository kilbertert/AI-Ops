from __future__ import annotations

import time
from functools import partial
from threading import Event, current_thread
from types import SimpleNamespace

import pytest
from consumer.test_consumer_order_chat import HEADERS, provision  # noqa: F401
from fastapi import FastAPI
from fastapi.testclient import TestClient

from aiops_diagnostics.common.config import Settings
from aiops_diagnostics.dify import TrialResult
from aiops_diagnostics.execution import chat_execution
from aiops_diagnostics.execution.tenant_scheduler import (
    InProcessTenantFairScheduler,
    TenantQueueRejected,
    TenantQuotaPolicy,
)
from aiops_diagnostics.gateway import chat_job_runner, gateway_api
from aiops_diagnostics.gateway.dependencies import install_exception_handlers
from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings
from aiops_diagnostics.gateway.gateway_runtime import GatewayRuntime
from aiops_diagnostics.gateway.gateway_store import GatewayStore
from aiops_diagnostics.gateway.native_agent_runtime import NativeAgentTrial
from aiops_diagnostics.operator.qa_events import QAEventStore
from gateway.test_assistant_qa_cancel import _context, _other_context

BINDING = SimpleNamespace(engine="native", entry="consumer", agent_id="agt_00000001", agent_version_no=1)


def _runtime(tmp_path, *, dispatcher=None, **settings):
    cfg = GatewayServerSettings(
        data_home=tmp_path, database_file=tmp_path / "gateway.db", native_max_workers=1, **settings
    )
    return GatewayRuntime(GatewayStore(cfg.database_file), cfg, Settings(), native_dispatcher=dispatcher)


def _start(runtime, caller, **kw):
    return runtime.start_native_agent_qa(caller, "请查询", binding=BINDING, **kw)


@pytest.mark.parametrize("terminal", ["timeout", "cancel", "shutdown"])
def test_queued_question_owns_no_worker_and_releases_claim_before_terminal(tmp_path, monkeypatch, terminal):
    now = 0.0
    scheduler = InProcessTenantFairScheduler(
        TenantQuotaPolicy(max_workers=1, max_queue_total=1), clock=lambda: now
    )
    runtime = _runtime(tmp_path, dispatcher=scheduler)
    caller = _context()
    gate, entered = Event(), Event()
    runs = []

    def infer(rt, qa_id, ctx, language, registration, *args, **kwargs):
        runs.append(qa_id)
        assert rt.store.get_assistant_question(qa_id, ctx.scope_fingerprint)
        assert rt._qa_registrations[qa_id] is registration
        entered.set()
        gate.wait()

    monkeypatch.setattr(chat_job_runner, "execute_native_agent_qa", infer)
    try:
        lead = _start(runtime, caller)
        assert entered.wait(3)
        scope = caller.scope_fingerprint
        cid = runtime.conversation_store.create(
            scope_fingerprint=scope, business_entry="consumer", agent_version_key="agt_00000001#v1"
        )["conversation_id"]
        turn = runtime.conversation_store.begin_turn(
            cid, scope, kind="qa", question="请查询", claim_id="claim"
        )
        qa_id = _start(runtime, caller, conversation_turn=(cid, scope, turn), claim_id="claim")["qa_id"]
        assert runtime.native_scheduler_snapshot()["queued_total"] == 1
        assert runtime.cancel_assistant_qa(_other_context(), qa_id) is None
        handoff = runtime._qa_registrations[qa_id].native_handoff
        writes = []
        update = runtime.store.update_assistant_question

        def observe_update(key, **fields):
            if key == qa_id:
                writes.append(runtime.conversation_store.get(cid, scope)["is_generating"])
            return update(key, **fields)

        monkeypatch.setattr(runtime.store, "update_assistant_question", observe_update)
        if terminal == "timeout":
            now += 30
            scheduler.evict_expired()
        elif terminal == "cancel":
            assert runtime.cancel_assistant_qa(caller, qa_id)["status"] == "cancelled"
        else:
            runtime.shutdown()
        assert handoff.wait(3)
        expected = "failed" if terminal == "timeout" else "cancelled"
        qa = runtime.get_assistant_qa(caller, qa_id)
        assert qa["status"] == expected
        assert qa["error_code"] == ("NATIVE_QUEUE_TIMEOUT" if terminal == "timeout" else None)
        events = QAEventStore(runtime.store.path).list_after(qa_id, after_seq=0)
        assert [e["event"] for e in events] == [f"run_{expected}"]
        assert writes == [False]
        assert qa_id not in runtime._qa_registrations
        assert runtime.native_scheduler_snapshot()["queued_total"] == 0
        assert runs == [lead["qa_id"]]
        if terminal != "shutdown":
            assert _start(runtime, caller)["qa_id"] != qa_id
    finally:
        runtime.shutdown()
        gate.set()
        scheduler.shutdown(wait=True)


@pytest.fixture
def native_draft():
    return NativeAgentTrial(
        spec=SimpleNamespace(fingerprint=lambda: "test-draft"), route=None, question="预览"
    )


@pytest.mark.parametrize("preview", [False, True], ids=["qa", "draft-preview"])
def test_blocked_native_turn_does_not_starve_health_jobs(tmp_path, monkeypatch, native_draft, preview):
    runtime = _runtime(tmp_path, max_workers=1)
    gate, entered, report_done = Event(), Event(), Event()
    threads = []

    def infer(*args, **kwargs):
        threads.append(current_thread().name)
        entered.set()
        gate.wait()
        return TrialResult("completed", {}, (), (), (), "zh")

    def report(*args):
        threads.append(current_thread().name)
        report_done.set()

    monkeypatch.setattr(chat_job_runner, "execute_native_agent_qa", infer)
    monkeypatch.setattr(runtime, "_execute_health_report", report)
    monkeypatch.setattr(native_draft, "execute", infer)
    try:
        if preview:
            assert runtime.start_trial("tester", "", native_draft, "zh", run_context=_context())
        else:
            _start(runtime, _context())
        assert entered.wait(3)
        assert runtime.native_scheduler_snapshot()["active_total"] == 1
        runtime.start_health_report(_context(), "ORDER-1234")
        assert report_done.wait(3)
        assert threads[0].startswith("aiops-native-run")
        assert threads[1].startswith("aiops-gateway-run")
    finally:
        gate.set()
        runtime.shutdown()
        runtime._native_dispatcher.shutdown(wait=True)


@pytest.mark.parametrize("terminal", ["cancel", "timeout"])
def test_queued_native_preview_releases_trial_gate(tmp_path, monkeypatch, native_draft, terminal):
    now = 0.0
    scheduler = InProcessTenantFairScheduler(TenantQuotaPolicy(max_workers=1), clock=lambda: now)
    runtime = _runtime(tmp_path, dispatcher=scheduler)
    caller = _context()
    preview = partial(runtime.start_trial, "tester", "", native_draft, "zh", run_context=caller)
    release_qa, preview_ran = Event(), Event()
    monkeypatch.setattr(chat_job_runner, "execute_native_agent_qa", lambda *a, **kw: release_qa.wait())

    def infer(*args):
        preview_ran.set()
        return TrialResult("completed", {}, (), (), (), "zh")

    monkeypatch.setattr(native_draft, "execute", infer)
    try:
        _start(runtime, caller)
        tid = preview()["diagnosis_id"]
        assert preview() is None  # 排队的草稿也占用原有试运行闸。
        assert runtime.native_scheduler_snapshot()["queued_total"] == 1
        assert runtime.cancel_trial(_other_context(), tid) is None
        if terminal == "cancel":
            assert runtime.cancel_trial(caller, tid)["status"] == "cancelled"
        else:
            now += 30
            scheduler.evict_expired()
            # 守护线程也可赢得摘除，轮询等同一个终态落库。
            deadline = time.monotonic() + 3
            while (row := runtime.get_trial(caller, tid))[
                "status"
            ] == "queued" and time.monotonic() < deadline:
                time.sleep(0.01)
            assert (row["status"], row["error_code"]) == ("failed", "NATIVE_QUEUE_TIMEOUT")
        assert not preview_ran.is_set()
        assert runtime.native_scheduler_snapshot()["queued_total"] == 0
        assert preview()["diagnosis_id"] != tid  # 第一条 QA 仍堵塞，新的试运行现在就能接收。
        release_qa.set()
        assert preview_ran.wait(3)
    finally:
        release_qa.set()
        scheduler.shutdown(wait=True)
        runtime.shutdown()


def test_rejected_native_preview_leaves_no_job_or_trial_gate(tmp_path, monkeypatch, native_draft):
    rt = _runtime(tmp_path, native_max_queue_total=0)
    gate = Event()
    monkeypatch.setattr(chat_job_runner, "execute_native_agent_qa", lambda *a, **kw: gate.wait())
    try:
        _start(rt, _context())
        for _ in range(2):
            with pytest.raises(TenantQueueRejected) as exc:
                rt.start_trial("tester", "", native_draft, "zh", run_context=_other_context())
            assert exc.value.code == "NATIVE_QUEUE_FULL"
        with rt.store._connection() as connection:
            assert (
                connection.execute("SELECT count(*) FROM async_jobs WHERE kind = 'trial'").fetchone()[0] == 0
            )
    finally:
        gate.set()
        rt.shutdown()


def _assert_refused(response, code):
    assert response.status_code == 429, response.text
    assert response.headers["cache-control"] == "no-store"
    assert int(response.headers["retry-after"]) >= 1
    error = response.json()["error"]
    assert error == {"code": code, "message": error["message"], "retryable": True}


def test_429_on_consumer_route_rolls_back_question_and_releases_conversation(provision, monkeypatch):  # noqa: F811
    p = provision
    p.settings.consumer_chatflow_enabled = True
    p.settings.native_max_workers = 1
    p.settings.native_tenant_max_queued = 0
    rt = GatewayRuntime(p.store, p.settings, Settings())
    p.app.state.gateway.runtime = rt
    gate = Event()
    monkeypatch.setattr(chat_execution, "select_binding", lambda *args, **kwargs: BINDING)
    monkeypatch.setattr(chat_job_runner, "execute_native_agent_qa", lambda *a, **kw: gate.wait())
    try:
        with TestClient(p.app) as client:
            route = "/v1/assistant/questions"
            assert client.post(route, json={"question": "请查询"}, headers=HEADERS).status_code == 202
            caller = p.app.state.gateway.caller_resolver.resolve(
                "verified", required_scope="aiops:orders:read"
            )
            conv = rt.conversation_store.create(
                scope_fingerprint=caller.scope_fingerprint,
                business_entry="consumer",
                agent_version_key="agt_00000001#v1",
            )
            cid = conv["conversation_id"]
            reply = client.post(route, json={"question": "重试", "conversation_id": cid}, headers=HEADERS)
            _assert_refused(reply, "TENANT_CONCURRENCY_LIMITED")
            assert rt.store.count_assistant_questions() == 1
            assert rt.conversation_store.get(cid, caller.scope_fingerprint)["is_generating"] is False
            assert len(rt._qa_registrations) == 1
    finally:
        gate.set()
        rt.shutdown()


def test_uncaught_global_rejection_uses_same_http_contract(tmp_path, monkeypatch):
    rt = _runtime(tmp_path, native_max_queue_total=0)
    gate = Event()
    monkeypatch.setattr(chat_job_runner, "execute_native_agent_qa", lambda *a, **kw: gate.wait())
    app = FastAPI()
    install_exception_handlers(app, gateway_api)

    @app.post("/preview")
    def preview():
        return _start(rt, _other_context())

    try:
        _start(rt, _context())
        with TestClient(app) as client:
            _assert_refused(client.post("/preview"), "NATIVE_QUEUE_FULL")
        assert rt.store.count_assistant_questions() == 1
    finally:
        gate.set()
        rt.shutdown()


@pytest.mark.parametrize(
    ("field", "low", "high"),
    [
        ("max_workers", 1, 64),
        ("tenant_max_concurrent", 1, 64),
        ("tenant_max_queued", 0, 128),
        ("max_queue_total", 0, 512),
        ("queue_timeout_seconds", 1.0, 300.0),
    ],
)
def test_process_only_config_bounds_and_partial_overrides(tmp_path, monkeypatch, field, low, high):
    key = f"AIOPS_GATEWAY_NATIVE_{field.upper()}"
    file = tmp_path / "production.env"
    file.write_text(f"{key}={high}\n")
    file.chmod(0o600)
    monkeypatch.setenv("AIOPS_GATEWAY_SERVER_CONFIG_FILE", str(file))
    monkeypatch.delenv(key, raising=False)
    assert getattr(GatewayServerSettings.from_env(), "native_" + field) == getattr(TenantQuotaPolicy(), field)
    for value in (low, high, low - 1, high + 1):
        monkeypatch.setenv(key, str(value))
        http = GatewayServerSettings.from_env().http
        if low <= value <= high:
            http.validate()
            assert getattr(http, "native_" + field) == value
        else:
            with pytest.raises(ValueError, match=key):
                http.validate()


def test_native_operator_trial_preissues_bound_run_for_queued_cancel_and_timeout(tmp_path, monkeypatch):
    from aiops_diagnostics.execution.agent_runs import AgentRunStore
    from aiops_diagnostics.publication.agent_spec import ENTRY_OPERATOR, AgentSpec

    now = 200.0
    scheduler = InProcessTenantFairScheduler(
        TenantQuotaPolicy(
            max_workers=1, tenant_max_concurrent=1, tenant_max_queued=2, queue_timeout_seconds=10.0
        ),
        clock=lambda: now,
    )
    rt = _runtime(tmp_path, dispatcher=scheduler)
    rt.agent_run_store = AgentRunStore(rt.store.path)
    gate = Event()
    monkeypatch.setattr(chat_job_runner, "execute_native_agent_qa", lambda *a, **kw: gate.wait())
    from execution.test_scoped_agent_runner import _operator_scope

    caller = _operator_scope("T1", "S1")
    op_spec = AgentSpec(
        entry=ENTRY_OPERATOR,
        system_prompt="诊断助手",
        model="deepseek-v4-flash",
        allowed_tools=("cpms_order_detail",),
    )
    op_binding = chat_execution.ChatBinding(
        environment="41",
        tenant_id=caller.effective_tenant_id,
        entry="operator",
        scenario="operator_order_diagnosis",
        engine=chat_execution.ENGINE_NATIVE,
        agent_id="agt_op_01",
        agent_version_no=1,
        app_id="app-op-1",
        route_revision=1,
        agent_spec=op_spec.to_dict(),
    )
    try:
        # 1. Occupy the single worker slot
        rt.start_native_agent_qa(caller, "busy", authorize=lambda: caller, binding=op_binding)
        # 2. Enqueue a native operator preview: agent_runs row must exist immediately with trial=True
        queued = rt.start_native_agent_qa(
            caller,
            "preview-cancel",
            authorize=lambda: caller,
            binding=op_binding,
            is_trial=True,
            trial_spec=op_spec,
        )
        run_c = rt.agent_run_store.by_qa(queued["qa_id"])
        assert run_c is not None
        assert (run_c.snapshot or {}).get("trial") is True
        assert run_c.app_id == "app-op-1"
        # Cancel while queued revokes the preissued run and preserves trial snapshot
        cancelled = rt.cancel_assistant_qa(caller, queued["qa_id"])
        assert cancelled["status"] == "cancelled"
        run_c_after = rt.agent_run_store.by_qa(queued["qa_id"])
        assert run_c_after is not None and run_c_after.state == "revoked"
        assert (run_c_after.snapshot or {}).get("trial") is True

        # 3. Enqueue a second native operator preview and let it hit queue timeout
        timed_out = rt.start_native_agent_qa(
            caller,
            "preview-timeout",
            authorize=lambda: caller,
            binding=op_binding,
            is_trial=True,
            trial_spec=op_spec,
        )
        run_t = rt.agent_run_store.by_qa(timed_out["qa_id"])
        assert run_t is not None and (run_t.snapshot or {}).get("trial") is True
        now += 10.0
        assert scheduler.evict_expired() == 1
        qa_after = rt.get_assistant_qa(caller, timed_out["qa_id"])
        assert qa_after["status"] == "failed"
        assert qa_after["error_code"] == "NATIVE_QUEUE_TIMEOUT"
        run_t_after = rt.agent_run_store.by_qa(timed_out["qa_id"])
        assert run_t_after is not None and run_t_after.state == "failed"
        assert (run_t_after.snapshot or {}).get("trial") is True

        # 4. Fill queue to cap and verify 429 leaves zero orphan agent_runs rows
        rt.start_native_agent_qa(caller, "q1", authorize=lambda: caller, binding=op_binding)
        rt.start_native_agent_qa(caller, "q2", authorize=lambda: caller, binding=op_binding)
        with rt.agent_run_store._connection() as conn:
            before_runs = conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0]
        with pytest.raises(TenantQueueRejected):
            rt.start_native_agent_qa(
                caller,
                "rejected",
                authorize=lambda: caller,
                binding=op_binding,
                is_trial=True,
                trial_spec=op_spec,
            )
        assert isinstance(AgentSpec.from_dict(op_spec.to_dict()), AgentSpec)
        with rt.agent_run_store._connection() as conn:
            assert conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0] == before_runs
    finally:
        gate.set()
        rt.shutdown()


def test_cancel_native_trial_waits_for_timeout_handoff_before_returning(tmp_path, monkeypatch):
    from threading import Thread

    from aiops_diagnostics.execution.tenant_scheduler import DispatchHandle

    entered_timeout = Event()
    allow_timeout_finish = Event()

    class RacingTimeoutDispatcher:
        def __init__(self) -> None:
            self.on_timeout = None

        def submit(self, *, tenant_id, job_id, fn, on_queue_timeout=None, on_cancelled_before_start=None):
            self.on_timeout = on_queue_timeout
            return DispatchHandle(job_id, tenant_id, "queued", 1)

        def cancel(self, job_id: str) -> bool:
            # Simulate _watch already popping the item right before cancel() arrived
            return False

        def snapshot(self) -> dict[str, int]:
            return {"active_total": 0, "queued_total": 0}

        def shutdown(self, *, wait: bool = False) -> None:
            return None

    dispatcher = RacingTimeoutDispatcher()
    rt = _runtime(tmp_path, dispatcher=dispatcher)
    caller = _context()

    closed = Event()

    class StubNativeDraft:
        engine = chat_execution.ENGINE_NATIVE

        guard = SimpleNamespace(close=closed.set)

        def fingerprint(self) -> str:
            return "fp-race"

        def execute(self, *args, **kwargs):
            raise AssertionError("should not execute after timeout")

    orig_update = rt.store.update_standard_diagnosis

    def slow_update(trial_id, *, status, error_code=None, **kwargs):
        if status == "failed" and error_code == "NATIVE_QUEUE_TIMEOUT":
            entered_timeout.set()
            allow_timeout_finish.wait(3)
        return orig_update(trial_id, status=status, error_code=error_code, **kwargs)

    monkeypatch.setattr(rt.store, "update_standard_diagnosis", slow_update)
    try:
        trial = rt.start_trial("tester", "ORD-1", StubNativeDraft(), "zh", run_context=caller)
        assert trial is not None
        timeout_thread = Thread(target=dispatcher.on_timeout)
        timeout_thread.start()
        assert entered_timeout.wait(3)

        cancel_result: list[dict | None] = []
        cancel_thread = Thread(
            target=lambda: cancel_result.append(rt.cancel_trial(caller, trial["diagnosis_id"]))
        )
        cancel_thread.start()
        cancel_thread.join(0.15)
        # cancel_trial MUST still be waiting on handoff until finish_before_start completes
        assert cancel_thread.is_alive()
        allow_timeout_finish.set()
        timeout_thread.join(3)
        cancel_thread.join(3)
        assert not cancel_thread.is_alive()
        assert closed.is_set()
        assert cancel_result[0]["status"] == "failed"
        assert cancel_result[0]["error_code"] == "NATIVE_QUEUE_TIMEOUT"
        # Trial gate is already released; immediate retry succeeds (no TRIAL_BUSY)
        retried = rt.start_trial("tester", "ORD-2", StubNativeDraft(), "zh", run_context=caller)
        assert retried is not None
    finally:
        allow_timeout_finish.set()
        rt.shutdown()
