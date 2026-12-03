"""原生推理的进程内并发舱壁。调度锁只保护名额，不执行用户回调。"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal, Protocol, runtime_checkable

from .chat_execution import ChatRunUnavailable


@dataclass(frozen=True, slots=True)
class TenantQuotaPolicy:
    max_workers: int = 8
    tenant_max_concurrent: int = 4
    tenant_max_queued: int = 8
    max_queue_total: int = 32
    queue_timeout_seconds: float = 30.0
    tenant_overrides: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name, low, high in (
            ("max_workers", 1, 64),
            ("tenant_max_concurrent", 1, 64),
            ("tenant_max_queued", 0, 128),
            ("max_queue_total", 0, 512),
        ):
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"{name} must be between {low} and {high}")
        if (
            isinstance(self.queue_timeout_seconds, bool)
            or not isinstance(self.queue_timeout_seconds, (int, float))
            or not 1.0 <= self.queue_timeout_seconds <= 300.0
        ):
            raise ValueError("queue_timeout_seconds must be between 1 and 300")
        overrides = dict(self.tenant_overrides)
        if any(type(v) is not int or not 1 <= v <= 64 for v in overrides.values()):
            raise ValueError("tenant_overrides limits must be between 1 and 64")
        object.__setattr__(self, "tenant_overrides", MappingProxyType(overrides))


class TenantQueueRejected(ChatRunUnavailable):
    def __init__(self, code: str, reason: str, *, tenant_id: str, retry_after_seconds: int) -> None:
        super().__init__(code, reason, http_status=429, retryable=True)
        self.tenant_id = tenant_id
        self.reason = reason
        self.retry_after_seconds = max(1, int(retry_after_seconds))


@dataclass(frozen=True, slots=True)
class DispatchHandle:
    job_id: str
    tenant_id: str
    state: Literal["running", "queued"]
    queue_position: int


@runtime_checkable
class NativeInferenceDispatcher(Protocol):
    """准入失败不取得任务所有权；成功后异步执行三个回调之一，且只执行一次。"""

    def submit(
        self,
        *,
        tenant_id: str,
        job_id: str,
        fn: Callable[[], None],
        on_queue_timeout: Callable[[], None] | None = None,
        on_cancelled_before_start: Callable[[], None] | None = None,
    ) -> DispatchHandle: ...

    def cancel(self, job_id: str) -> bool: ...
    def snapshot(self) -> dict[str, Any]: ...
    def shutdown(self, *, wait: bool = False) -> None: ...


@dataclass(slots=True)
class _QueuedItem:
    tenant_id: str
    job_id: str
    fn: Callable[[], None]
    timeout: Callable[[], None] | None
    cancelled: Callable[[], None] | None
    deadline: float


class InProcessTenantFairScheduler:
    def __init__(self, policy: TenantQuotaPolicy, *, clock: Callable[[], float] = time.monotonic):
        self._policy = policy
        self._clock = clock
        self._executor = ThreadPoolExecutor(
            max_workers=policy.max_workers, thread_name_prefix="aiops-native-run"
        )
        self._changed = threading.Condition(threading.Lock())
        self._active_ids: set[str] = set()
        self._active_by_tenant: dict[str, int] = {}
        self._queues: dict[str, deque[_QueuedItem]] = {}
        self._tenant_ring: deque[str] = deque()
        # 同一驻留上限：按入队顺序的 dict 也就是按过期时间排序的索引。
        self._queued_by_id: dict[str, _QueuedItem] = {}
        self._watcher: threading.Thread | None = None
        self._closed = False

    def _has_slot(self, tenant: str) -> bool:
        cap = self._policy.tenant_overrides.get(tenant, self._policy.tenant_max_concurrent)
        return (
            len(self._active_ids) < self._policy.max_workers and self._active_by_tenant.get(tenant, 0) < cap
        )

    def submit(
        self,
        *,
        tenant_id: str,
        job_id: str,
        fn: Callable[[], None],
        on_queue_timeout: Callable[[], None] | None = None,
        on_cancelled_before_start: Callable[[], None] | None = None,
    ) -> DispatchHandle:
        expired: list[_QueuedItem] = []
        try:
            with self._changed:
                if self._closed:
                    raise RuntimeError("native dispatcher is shut down")
                now = self._clock()
                expired = self._expire(now)
                if job_id in self._active_ids or job_id in self._queued_by_id:
                    raise ValueError("duplicate native job_id")
                item = _QueuedItem(
                    tenant_id,
                    job_id,
                    fn,
                    on_queue_timeout,
                    on_cancelled_before_start,
                    now + self._policy.queue_timeout_seconds,
                )
                if self._has_slot(tenant_id):
                    self._start(item)
                    return DispatchHandle(job_id, tenant_id, "running", 0)
                queue = self._queues.get(tenant_id)
                tenant_cap = min(
                    self._policy.tenant_overrides.get(tenant_id, self._policy.tenant_max_concurrent),
                    self._policy.max_workers,
                )
                tenant_at_cap = self._active_by_tenant.get(tenant_id, 0) >= tenant_cap
                if (len(queue) if queue else 0) >= self._policy.tenant_max_queued and (
                    self._policy.tenant_max_queued > 0 or tenant_at_cap
                ):
                    first = queue[0] if queue else None
                    code, reason = "TENANT_CONCURRENCY_LIMITED", "tenant waiting queue is full"
                elif (
                    len(self._queued_by_id) >= self._policy.max_queue_total
                    or self._policy.tenant_max_queued == 0
                ):
                    first = next(iter(self._queued_by_id.values()), None)
                    code, reason = "NATIVE_QUEUE_FULL", "native waiting queue is full"
                else:
                    if self._watcher is None:
                        watcher = threading.Thread(
                            target=self._watch, name="aiops-native-expiry", daemon=True
                        )
                        watcher.start()
                        self._watcher = watcher
                    if queue is None:
                        self._tenant_ring.append(tenant_id)
                        queue = self._queues[tenant_id] = deque()
                    queue.append(item)
                    self._queued_by_id[job_id] = item
                    return DispatchHandle(job_id, tenant_id, "queued", len(queue))
                raise TenantQueueRejected(
                    code,
                    reason,
                    tenant_id=tenant_id,
                    retry_after_seconds=math.ceil(first.deadline - now) if first else 1,
                )
        finally:
            self._notify(expired, cancelled=False)

    def _remove(self, item: _QueuedItem) -> None:
        queue = self._queues[item.tenant_id]
        queue.remove(item)
        del self._queued_by_id[item.job_id]
        if not queue:
            del self._queues[item.tenant_id]
            self._tenant_ring.remove(item.tenant_id)

    def _expire(self, now: float) -> list[_QueuedItem]:
        expired = []
        while self._queued_by_id:
            first = next(iter(self._queued_by_id.values()))
            if first.deadline > now:
                break
            self._remove(first)
            expired.append(first)
        return expired

    @staticmethod
    def _notify(items: list[_QueuedItem], *, cancelled: bool) -> None:
        for item in items:
            callback = item.cancelled if cancelled else item.timeout
            if callback is not None:
                try:
                    callback()
                except Exception:
                    logging.getLogger(__name__).exception("native queue terminal callback failed")

    def _start(self, item: _QueuedItem) -> None:
        self._executor.submit(self._run, item)
        self._active_ids.add(item.job_id)
        self._active_by_tenant[item.tenant_id] = self._active_by_tenant.get(item.tenant_id, 0) + 1

    def _run(self, item: _QueuedItem) -> None:
        try:
            item.fn()
        finally:
            with self._changed:
                self._active_ids.remove(item.job_id)
                self._active_by_tenant[item.tenant_id] -= 1
                if not self._active_by_tenant[item.tenant_id]:
                    del self._active_by_tenant[item.tenant_id]
                expired = self._expire(self._clock())
                # 一次完成最多释放一个可用名额；已达并发上限的租户不阻塞其余租户。
                for _ in range(len(self._tenant_ring)):
                    tenant = self._tenant_ring[0]
                    self._tenant_ring.rotate(-1)
                    if self._has_slot(tenant):
                        head = self._queues[tenant][0]
                        self._remove(head)
                        self._start(head)
                        break
                self._changed.notify()
            self._notify(expired, cancelled=False)

    def evict_expired(self) -> int:
        with self._changed:
            expired = self._expire(self._clock())
            self._changed.notify()
        self._notify(expired, cancelled=False)
        return len(expired)

    def _watch(self) -> None:
        while True:
            with self._changed:
                if not self._queued_by_id:
                    self._watcher = None
                    return
                now = self._clock()
                delay = next(iter(self._queued_by_id.values())).deadline - now
                if delay > 0:
                    self._changed.wait(delay)
                    continue
                expired = self._expire(now)
            self._notify(expired, cancelled=False)

    def cancel(self, job_id: str) -> bool:
        with self._changed:
            expired = self._expire(self._clock())
            item = self._queued_by_id.get(job_id)
            if item is not None:
                self._remove(item)
            self._changed.notify()
        self._notify(expired, cancelled=False)
        if item is not None:
            self._notify([item], cancelled=True)
        return item is not None

    def snapshot(self) -> dict[str, Any]:
        with self._changed:
            return {
                "active_total": len(self._active_ids),
                "queued_total": len(self._queued_by_id),
                "active_tenants": len(self._active_by_tenant),
                "queued_tenants": len(self._queues),
                "closed": self._closed,
            }

    def shutdown(self, *, wait: bool = False) -> None:
        with self._changed:
            self._closed = True
            cancelled = list(self._queued_by_id.values())
            self._queued_by_id.clear()
            self._queues.clear()
            self._tenant_ring.clear()
            watcher = self._watcher
            self._changed.notify()
        self._notify(cancelled, cancelled=True)
        self._executor.shutdown(wait=wait)
        if wait and watcher is not None and watcher is not threading.current_thread():
            watcher.join()
