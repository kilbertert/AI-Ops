from __future__ import annotations

from threading import Event

import pytest

from aiops_diagnostics.execution.tenant_scheduler import (
    InProcessTenantFairScheduler,
    NativeInferenceDispatcher,
    TenantQueueRejected,
    TenantQuotaPolicy,
)


def test_round_robin_preserves_fifo_without_starving_late_tenants():
    scheduler = InProcessTenantFairScheduler(TenantQuotaPolicy(max_workers=1))
    gate, done = Event(), Event()
    order = []

    def record(job):
        order.append(job)
        if len(order) == 6:
            done.set()

    try:
        assert isinstance(scheduler, NativeInferenceDispatcher)
        first = scheduler.submit(tenant_id="a", job_id="0", fn=gate.wait)
        assert (first.state, first.queue_position) == ("running", 0)
        for job in ("a1", "a2", "a3", "b1", "b2", "c1"):
            handle = scheduler.submit(tenant_id=job[0], job_id=job, fn=lambda j=job: record(j))
            assert (handle.state, handle.queue_position) == ("queued", int(job[1]))
        gate.set()
        assert done.wait(3)
        assert order == ["a1", "b1", "c1", "a2", "b2", "a3"]
    finally:
        gate.set()
        scheduler.shutdown(wait=True)
    assert scheduler.snapshot() == {
        "closed": True,
        "active_total": 0,
        "active_tenants": 0,
        "queued_total": 0,
        "queued_tenants": 0,
    }


def test_only_eligible_tenants_run_and_worker_exception_releases_slot():
    caps = {"a": 1}
    scheduler = InProcessTenantFairScheduler(TenantQuotaPolicy(max_workers=2, tenant_overrides=caps))
    caps["a"] = 2
    gate_a, gate_b, ran_b, ran_a = Event(), Event(), Event(), Event()

    def fail():
        gate_b.wait()
        raise ValueError("synthetic inference failure")

    try:
        for tenant, job, fn, state in (
            ("a", "a1", gate_a.wait, "running"),
            ("a", "a2", ran_a.set, "queued"),
            ("b", "b1", fail, "running"),
            ("b", "b2", ran_b.set, "queued"),
        ):
            assert scheduler.submit(tenant_id=tenant, job_id=job, fn=fn).state == state
        gate_b.set()
        assert ran_b.wait(3)
        assert not ran_a.is_set()
        gate_a.set()
        assert ran_a.wait(3)
    finally:
        gate_a.set()
        gate_b.set()
        scheduler.shutdown(wait=True)


def test_queue_limits_cancel_immediately_and_callbacks_can_reenter_scheduler():
    policy = TenantQuotaPolicy(max_workers=1, tenant_max_queued=1, max_queue_total=2)
    scheduler = InProcessTenantFairScheduler(policy)
    gate = Event()
    unexpected_run = Event()
    counts = []
    try:
        scheduler.submit(tenant_id="a", job_id="running", fn=gate.wait)
        scheduler.submit(
            tenant_id="a",
            job_id="queued",
            fn=unexpected_run.set,
            on_cancelled_before_start=lambda: counts.append(scheduler.snapshot()["queued_total"]),
        )
        scheduler.submit(tenant_id="b", job_id="other", fn=unexpected_run.set)
        for tenant, reason in (("a", "TENANT_CONCURRENCY_LIMITED"), ("c", "NATIVE_QUEUE_FULL")):
            with pytest.raises(TenantQueueRejected) as exc:
                scheduler.submit(tenant_id=tenant, job_id="refused", fn=unexpected_run.set)
            assert (exc.value.tenant_id, exc.value.code, exc.value.http_status) == (tenant, reason, 429)
            assert exc.value.retryable and exc.value.retry_after_seconds >= 1
        for job in ("running", "queued"):
            with pytest.raises(ValueError, match="duplicate"):
                scheduler.submit(tenant_id="fresh", job_id=job, fn=unexpected_run.set)
        assert not scheduler.cancel("running")
        assert scheduler.cancel("queued")
        assert not scheduler.cancel("queued")
        assert counts == [1]
        assert scheduler.submit(tenant_id="c", job_id="new", fn=unexpected_run.set).state == "queued"
        scheduler.shutdown()
        assert scheduler.snapshot()["queued_total"] == 0
        with pytest.raises(RuntimeError, match="shut down"):
            scheduler.submit(tenant_id="b", job_id="after-shutdown", fn=unexpected_run.set)
    finally:
        scheduler.shutdown()
        gate.set()
        scheduler.shutdown(wait=True)

    assert not unexpected_run.is_set()


@pytest.mark.parametrize("trigger", ["finish", "submit", "cancel", "evict"])
def test_deadline_boundary_is_checked_on_every_transition(trigger):
    now = 100.0
    gate, expired, fresh = Event(), Event(), Event()
    ran = []
    scheduler = InProcessTenantFairScheduler(
        TenantQuotaPolicy(max_workers=1, queue_timeout_seconds=10.0, max_queue_total=1), clock=lambda: now
    )
    try:
        scheduler.submit(tenant_id="a", job_id="running", fn=gate.wait)
        scheduler.submit(
            tenant_id="b",
            job_id="old",
            fn=lambda: ran.append("old"),
            on_queue_timeout=expired.set,
            on_cancelled_before_start=lambda: ran.append("cancel"),
        )
        now += 10
        if trigger == "finish":
            gate.set()
        elif trigger == "submit":
            assert scheduler.submit(tenant_id="b", job_id="fresh", fn=fresh.set).state == "queued"
        elif trigger == "cancel":
            assert not scheduler.cancel("old")
        else:
            scheduler.evict_expired()
        assert expired.wait(3)
        gate.set()
        if trigger == "submit":
            assert fresh.wait(3)
    finally:
        gate.set()
        scheduler.shutdown(wait=True)
    assert ran == []


def test_watchdog_expires_without_traffic_or_a_free_worker():
    gate, expired, unexpected_run = Event(), Event(), Event()
    scheduler = InProcessTenantFairScheduler(TenantQuotaPolicy(max_workers=1, queue_timeout_seconds=1))
    try:
        scheduler.submit(tenant_id="a", job_id="running", fn=gate.wait)
        scheduler.submit(tenant_id="b", job_id="old", fn=unexpected_run.set, on_queue_timeout=expired.set)
        assert expired.wait(3)
        assert scheduler.snapshot()["active_total"] == 1
        assert scheduler.snapshot()["queued_tenants"] == 0
    finally:
        gate.set()
        scheduler.shutdown(wait=True)
    assert not unexpected_run.is_set()


def test_zero_tenant_queue_distinguishes_global_saturation_from_tenant_cap():
    gate = Event()
    scheduler = InProcessTenantFairScheduler(
        TenantQuotaPolicy(max_workers=1, tenant_max_concurrent=1, tenant_max_queued=0, max_queue_total=4)
    )
    try:
        scheduler.submit(tenant_id="a", job_id="a1", fn=gate.wait)
        with pytest.raises(TenantQueueRejected) as same_tenant:
            scheduler.submit(tenant_id="a", job_id="a2", fn=lambda: None)
        assert same_tenant.value.code == "TENANT_CONCURRENCY_LIMITED"
        with pytest.raises(TenantQueueRejected) as quiet_tenant:
            scheduler.submit(tenant_id="b", job_id="b1", fn=lambda: None)
        assert quiet_tenant.value.code == "NATIVE_QUEUE_FULL"
    finally:
        gate.set()
        scheduler.shutdown(wait=True)


def test_policy_rejects_bool_queue_timeout():
    with pytest.raises(ValueError, match="queue_timeout_seconds"):
        TenantQuotaPolicy(queue_timeout_seconds=True)  # type: ignore[arg-type]
