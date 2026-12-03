"""控制面从登记边缘认领任务。推理占用既有租户调度器，控制面不写客户 QA 或运行库。"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import threading
import time
from concurrent.futures import Future
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

from cryptography.exceptions import InvalidSignature
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from aiops_diagnostics.common.bounded_http import json_body
from aiops_diagnostics.common.environment_registry import EnvironmentRegistry, EnvironmentRegistryError
from aiops_diagnostics.common.model_request import chat_tool_step
from aiops_diagnostics.common.scalar_rules import unique_json_object
from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
from aiops_diagnostics.execution.remote_tool_protocol import HttpRemoteToolClient, SignedRemoteToolExecutor
from aiops_diagnostics.execution.runner_tool_guards import GuardHeldLocation
from aiops_diagnostics.execution.scoped_agent_runner import ScopedAgentRunner
from aiops_diagnostics.gateway.errors import StandardAPIError
from aiops_diagnostics.gateway.native_turn_projection import restore_scope
from aiops_diagnostics.gateway.native_turn_relay import (
    CALLBACK,
    LIMIT,
    PEER_HEADER,
    EdgeRelay,
    claim_credential,
    pilot_tool_key,
    post,
    read_config,
    refused,
)
from aiops_diagnostics.identity.gateway_admission import AdmissionUnavailable
from aiops_diagnostics.identity.native_edge_admission import HEADER, PATH, NativeEdgeAdmission, NativeTurnRef
from aiops_diagnostics.publication.agent_spec import AgentSpec

_TURN_INPUTS = {
    "qa_id",
    "question",
    "language",
    "selected_order",
    "active_order",
    "history_messages",
    "conversation_context",
    "conversation_id",
    "turn_no",
    "attempt_no",
    "observed_orders",
}


class _PilotTools(HttpRemoteToolClient):
    def __init__(self, base, peer):
        super().__init__(base)
        self.peer = peer

    def invoke_signed(self, *, headers, **kwargs):
        return super().invoke_signed(headers={**headers, PEER_HEADER: self.peer}, **kwargs)


class PeerTurn(GuardHeldLocation):
    is_trial = False

    def __init__(self, control, ref, disconnected, claim_peer):
        self.control, self.ref, self.disconnected = control, ref, disconnected
        self.base = control.registry.require(ref.tenant_id)["gateway_url"]
        self.credential = claim_peer
        self.pending = []
        self.closing = []
        self.deltas = []
        self.last_sent = time.monotonic()
        self.last_cancel = 0.0
        self.cancelled = False
        self.broken = None

    def call(self, op, **value):
        if self.broken is not None:
            raise self.broken
        if self.disconnected.is_set():
            raise refused("NATIVE_RELAY_DISCONNECTED", 503)
        self.control.registry.require(self.ref.tenant_id)
        try:
            return post(
                self.base,
                CALLBACK,
                json_body({"ref": self.ref.model_dump(), "op": op, "value": value}),
                {PEER_HEADER: self.credential},
                timeout=15,
            )
        except ChatRunUnavailable as exc:
            if exc.code == "RUN_CANCELLED":
                self.cancelled = True
            self.broken = exc
            raise

    def cancel_check(self):
        if self.disconnected.is_set() or self.cancelled:
            return True
        now = time.monotonic()
        if now - self.last_cancel >= 1.0:
            self.last_cancel = now
            try:
                self.call("check")
            except ChatRunUnavailable:
                if not self.cancelled:
                    raise
        return self.cancelled

    def nearby_location_status(self):
        return self.call("nearby-location")["status"]

    def verify_active(self, runtime):
        self.call("check")

    def validate_tool_request(self, run, resource, order_no):
        return self.call("request", tool=resource, order=order_no)["refusal"]

    def authorize_order(self, runtime, order_no):
        self.call("order", order=order_no)

    def authorize_knowledge(self, runtime):
        self.call("knowledge")

    def authorize_evidence(self, runtime, context, *, referenced_orders, used_knowledge):
        self.call("evidence", context=context, orders=list(referenced_orders), knowledge=used_knowledge)

    def flush(self):
        if self.pending:
            self.call("events", events=self.pending)
            self.pending = []
            self.last_sent = time.monotonic()

    def append(self, qa, kind, data):
        if kind in {"run_cancelled", "run_failed"}:
            return
        self.pending.append([kind, data])
        if kind == "message_delta":
            self.deltas.append(data["delta"])
        if kind != "message_delta" or len(self.pending) >= 32 or time.monotonic() - self.last_sent > 0.2:
            self.flush()

    def has_terminal_event(self, qa):
        return bool(self.closing)

    def has_delta_events(self, qa):
        return bool(self.deltas)

    def streamed_text(self, qa):
        return "".join(self.deltas)

    def append_many(self, qa, items):
        self.closing = list(items)

    def execute(self):
        from aiops_diagnostics.gateway import native_agent_runtime as native

        payload = self.call("claim")
        if NativeTurnRef.model_validate(payload.get("ref")) != self.ref or not re.fullmatch(
            r"[\w-]{43}", payload.get("lease", ""), flags=re.ASCII
        ):
            raise refused("NATIVE_RELAY_SCOPE_MISMATCH")
        self.credential = self.control.peer + "." + payload["lease"]
        spec = AgentSpec.from_dict(payload["spec"])
        caller = restore_scope(payload["scope"])
        inputs = payload["inputs"]
        if (
            (spec.entry, spec.fingerprint(), caller.effective_tenant_id, caller.scope_fingerprint)
            != (self.ref.entry, self.ref.spec_fingerprint, self.ref.tenant_id, self.ref.scope_fingerprint)
            or not isinstance(inputs, dict)
            or inputs.keys() - _TURN_INPUTS
        ):
            raise refused("NATIVE_RELAY_SCOPE_MISMATCH")
        if spec.model not in self.control.context.agent_manager.allowed_models:
            raise refused("NATIVE_RELAY_MODEL_REFUSED")
        runtime = self.control.context.runtime
        provider, key = native.resolve_native_model_transport(runtime, spec)
        operator = spec.entry == "operator"
        runner = ScopedAgentRunner(
            spec=spec,
            provider=provider,
            api_key=key,
            guard=self,
            tool_executor=SignedRemoteToolExecutor(
                _PilotTools(self.base, self.credential),
                signing_secret=pilot_tool_key(
                    runtime.gateway_settings.internal_token_secret, self.credential
                ),
            ),
            model_step=getattr(runtime, "_native_model_step", None) or chat_tool_step,
            secret_values=(
                self.control.peer,
                payload["lease"],
                runtime.gateway_settings.internal_token_secret,
            ),
            answer_renderer=native.render_operator_native_answer
            if operator
            else native.render_consumer_native_answer,
            step_title_resolver=native.operator_step_title if operator else None,
        )
        if operator:
            from aiops_diagnostics.publication.agent_content import operator_agent_brief

            inputs["agent_brief"] = operator_agent_brief(inputs["language"])
        run = SimpleNamespace(run_id=self.ref.run_id, environment=self.ref.environment)
        result = runner.run(
            runtime=runtime, caller=caller, run=run, qa_events=self, cancel_check=self.cancel_check, **inputs
        )
        if self.cancelled:
            result = replace(result, status="cancelled", error_code="RUN_CANCELLED", answer=None)
        if result.status == "completed":
            self.flush()
            self.verify_active(runtime)
        return {"ref": self.ref.model_dump(), "result": asdict(result), "closing": self.closing}


class ControlRelay:
    def __init__(self, cfg, context):
        settings = context.settings
        if settings.role != "control-plane" or not settings.environment_registry_file:
            raise ValueError("native relay requires explicit control plane and registry")
        self.context = context
        self.registry = EnvironmentRegistry(settings.environment_registry_file, cfg["environment"])
        self.tenant, self.peer = cfg["tenant_id"], cfg["callback_secret"]
        self.specs = {entry: cfg[entry + "_spec"] for entry in ("consumer", "operator")}

        if not all(re.fullmatch(r"[a-f0-9]{64}", v) for v in self.specs.values()):
            raise ValueError("native relay requires both approved spec fingerprints")
        if not settings.internal_token_secret or self.peer == settings.internal_token_secret:
            raise ValueError("native callback credentials must be independent")
        self.admission = NativeEdgeAdmission(
            cfg["trust_file"], cfg["environment"], Path(settings.data_home) / "native-relay" / "admission.db"
        )

    def submit(self, ref, disconnected, claim_peer):
        if ref.spec_fingerprint != self.specs[ref.entry]:
            raise refused("NATIVE_RELAY_SPEC_NOT_APPROVED")
        future = Future()

        def work():
            try:
                future.set_result(PeerTurn(self, ref, disconnected, claim_peer).execute())
            except Exception as exc:
                future.set_exception(exc)

        job_id = "remote:" + ref.environment + ":" + ref.run_id
        try:
            self.context.runtime._native_dispatcher.submit(
                tenant_id=self.tenant,
                job_id=job_id,
                fn=work,
                on_queue_timeout=lambda: future.set_exception(refused("NATIVE_QUEUE_TIMEOUT", 503)),
                on_cancelled_before_start=lambda: future.set_exception(refused("RUN_CANCELLED", 410)),
            )
        except ValueError as exc:
            raise refused("NATIVE_TURN_ALREADY_CLAIMED", 409) from exc
        return future, job_id


async def _body(request, limit):
    async with asyncio.timeout(15):
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > limit:
                raise refused("NATIVE_RELAY_TOO_LARGE", 413)
            data.extend(chunk)
        return bytes(data)


def register(app, context):
    settings = context.settings
    path = getattr(settings, "native_relay_file", "")
    if not path:
        return
    if settings.role == "customer-edge":
        cfg = read_config(path, {"issuer", "kid", "private_key_file", "control_url"})
        relay = EdgeRelay(cfg, settings)
        context.runtime.native_edge_relay = relay

        @app.post(CALLBACK, include_in_schema=False)
        async def callback(request: Request):
            if len(request.headers.getlist(PEER_HEADER)) != 1 or not relay.check_peer(
                request.headers.get(PEER_HEADER, "")
            ):
                raise StandardAPIError(401, "NATIVE_RELAY_PEER_REJECTED", "原生回访身份无效")
            try:
                data = json.loads(await _body(request, LIMIT), object_pairs_hook=unique_json_object)
                if (
                    not isinstance(data, dict)
                    or set(data) != {"ref", "op", "value"}
                    or not isinstance(data["value"], dict)
                ):
                    raise ValueError()
                turn = relay.lookup(
                    request.headers[PEER_HEADER],
                    NativeTurnRef.model_validate(data["ref"]),
                    claim=data["op"] == "claim",
                )
                result = await run_in_threadpool(turn.callback, data["op"], data["value"])
                if len(json_body(result)) > LIMIT:
                    raise refused("NATIVE_RELAY_TOO_LARGE", 413)
                return JSONResponse(result, headers={"Cache-Control": "no-store"})
            except ChatRunUnavailable as exc:
                raise StandardAPIError(exc.http_status, exc.code, str(exc)) from exc
            except (ValueError, TypeError, KeyError, TimeoutError) as exc:
                raise StandardAPIError(400, "NATIVE_RELAY_INVALID", "原生回访请求无效") from exc

        return
    cfg = read_config(path, {"trust_file", "operator_spec", "consumer_spec"})
    relay = ControlRelay(cfg, context)

    @app.post(PATH, include_in_schema=False)
    async def native_turn(request: Request):
        disconnected = threading.Event()
        future = job = None
        try:
            body = await _body(request, 1024)
            ref = await run_in_threadpool(
                relay.admission.admit, request.scope, body, tenant_id=relay.tenant, registry=relay.registry
            )
            future, job = relay.submit(
                ref, disconnected, claim_credential(relay.peer, request.headers[HEADER])
            )
            pending = asyncio.wrap_future(future)
            pending.add_done_callback(lambda f: None if f.cancelled() else f.exception())
            while not pending.done():
                if await request.is_disconnected():
                    raise refused("NATIVE_RELAY_DISCONNECTED", 503)
                await asyncio.wait((pending,), timeout=0.2)
            result = pending.result()
            if len(json_body(result)) > LIMIT:
                raise refused("NATIVE_RELAY_TOO_LARGE", 413)
            return JSONResponse(result, headers={"Cache-Control": "no-store"})
        except (sqlite3.OperationalError, AdmissionUnavailable) as exc:
            raise StandardAPIError(503, "NATIVE_ADMISSION_UNAVAILABLE", "原生准入服务不可用") from exc
        except ChatRunUnavailable as exc:
            raise StandardAPIError(
                exc.http_status,
                exc.code,
                str(exc),
                retryable=exc.retryable,
                retry_after_seconds=getattr(exc, "retry_after_seconds", None),
            ) from exc
        except EnvironmentRegistryError as exc:
            raise StandardAPIError(403, "NATIVE_RELAY_SCOPE_MISMATCH", "试点准入已变更") from exc
        except (
            InvalidSignature,
            ValueError,
            sqlite3.IntegrityError,
            KeyError,
            TypeError,
            TimeoutError,
        ) as exc:
            raise StandardAPIError(401, "NATIVE_ASSERTION_REJECTED", "原生来源请求无效") from exc
        finally:
            disconnected.set()
            if future is not None and not future.done():
                relay.context.runtime._native_dispatcher.cancel(job)
