"""正式客服试跑：中心领取一次推理权，身份、取数凭据、工具事实与运行账本留在边缘。"""

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from concurrent.futures import Future
from types import SimpleNamespace

from aiops_diagnostics import __version__
from aiops_diagnostics.common.bounded_http import ErrorMapping, RequestSpec, request_json
from aiops_diagnostics.common.private_files import write_private_text
from aiops_diagnostics.common.redaction import contains_secret
from aiops_diagnostics.execution.agent_runs import (
    OPERATION_CONSUMER_NATIVE,
    RUN_TTL_SECONDS,
)
from aiops_diagnostics.execution.chat_execution import ChatBinding
from aiops_diagnostics.gateway.native_agent_runtime import (
    run_consumer_native_turn,
)
from aiops_diagnostics.gateway.native_turn_projection import restore_scope, scope_packet
from aiops_diagnostics.gateway.remote_tool_endpoint import _filter_cross_host_source_media
from aiops_diagnostics.onboarding.consumer_trial import CandidateTurnGuard
from aiops_diagnostics.onboarding.operator_trial_broker import CenterGuard
from aiops_diagnostics.publication.agent_spec import AgentSpec

SIGNATURE_HEADER = "X-AIOps-Candidate-Signature"
TIMESTAMP_HEADER = "X-Request-Timestamp"
_EDGE_TOOLS = frozenset({"knowledge", "status", "billing"})


def descriptor_sha256(descriptor):
    return hashlib.sha256(json.dumps(descriptor, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def callback_signature(secret, token, timestamp, raw_body):
    if not secret or not token or not timestamp:
        raise ValueError("release callback signature inputs required")
    derived = hmac.digest(secret.encode(), b"aiops-release-consumer/v1:" + token.encode(), "sha256")
    digest = hashlib.sha256(raw_body).digest()
    return hmac.digest(derived, timestamp.encode("ascii") + b"." + digest, "sha256").hex()


def verify_callback_signature(secret, token, timestamp, signature, raw_body):
    if (
        not isinstance(timestamp, str)
        or not timestamp.isascii()
        or not timestamp.isdigit()
        or not isinstance(signature, str)
        or len(signature) != 64
        or abs(time.time() - int(timestamp)) > 300
    ):
        raise ValueError("invalid release callback signature")
    expected = callback_signature(secret, token, timestamp, raw_body)
    if not hmac.compare_digest(signature, expected):
        raise ValueError("invalid release callback signature")


def evidence_digest(calls, rendered):
    edge_calls = [
        c
        for c in calls
        if isinstance(c, dict)
        and c.get("tool") in _EDGE_TOOLS
        and (c.get("result") or {}).get("status") != "refused"
    ]
    return hashlib.sha256(
        json.dumps([edge_calls, rendered], sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def _fail(ctx, lease):
    if not ctx.agent_run_store.fail(lease.run.run_id, "candidate_failed"):
        ctx.agent_run_store.refuse(lease.run.run_id, "candidate_failed")
    ctx.store.update_standard_diagnosis(lease.run.qa_id, status="failed", error_code="TRIAL_FAILED")


def _forget(ctx, lease):
    lease.timer.cancel()
    lease.adapter.close()
    ctx.release_consumer_leases.pop(lease.run.qa_id, None)
    ctx.consumer_candidate_trials.leases.pop(lease.run.qa_id, None)


def open_candidate(ctx, adapter, trial, path, intent):
    caller, order, spec = adapter.caller, adapter.scope["order_no"], trial.spec
    adapter.require_order(order)
    if len(ctx.release_consumer_leases) >= ctx.runtime._trial_max_concurrent:
        raise ValueError("release trial busy")
    with ctx.store._connection(write=True) as db:
        job = ctx.store.create_trial_job(
            caller.scope_fingerprint,
            order_no=order,
            draft_fingerprint=spec.fingerprint(),
            initiator=caller.subject.c_user_id,
            question=trial.question,
            tenant_id=trial.route.tenant_id,
            workflow_trial=True,
            managed_draft=True,
            source_app_id=trial.route.app_id,
            running=True,
            connection=db,
        )
        trial_id = job["diagnosis_id"]
        run = ctx.agent_run_store.issue_native(
            scope=caller,
            order_no=order,
            environment=trial.route.environment,
            app_id=trial.route.app_id,
            agent_id=trial.route.agent_id,
            expected_agent_version=spec.fingerprint(),
            gateway_version=__version__,
            execution_manifest=spec.canonical_json(),
            operation=OPERATION_CONSUMER_NATIVE,
            language="zh",
            qa_id=trial_id,
            connection=db,
        )
    descriptor = {
        "environment": run.environment,
        "tenant_id": caller.effective_tenant_id,
        "app_id": run.app_id,
        "trial_id": trial_id,
        "run_id": run.run_id,
        "operation": adapter.doc["id"],
    }
    lease = SimpleNamespace(
        adapter=adapter,
        run=run,
        spec=spec,
        descriptor=descriptor,
        token="rct_" + secrets.token_urlsafe(32),
        state="open",
        calls=[],
    )

    def expire():
        with ctx.consumer_candidate_trials.lock:
            if ctx.release_consumer_leases.get(trial_id) is lease:
                try:
                    _fail(ctx, lease)
                finally:
                    _forget(ctx, lease)

    lease.timer = threading.Timer(
        min(
            RUN_TTL_SECONDS,
            adapter.doc["expires_at"] - time.time(),
            adapter.case.get("expires_at", float("inf")) - time.time(),
        ),
        expire,
    )
    lease.timer.daemon = True
    ctx.release_consumer_leases[trial_id] = lease
    ctx.consumer_candidate_trials.leases[trial_id] = adapter
    outcome = {
        "status": "awaiting_control",
        "trial_id": trial_id,
        "run_id": run.run_id,
        "case_sha256": intent["case_sha256"],
        "expected_reference": adapter.case["cases"]["consumer"]["reference_id"],
        "scope_fingerprint": caller.scope_fingerprint,
    }
    try:
        lease.timer.start()
        write_private_text(path, json.dumps({**intent, "result": outcome}))
        return {**outcome, "candidate": {**descriptor, "candidate_token": lease.token}}
    except Exception:
        expire()
        raise


def _lease(ctx, descriptor, token):
    lease = ctx.release_consumer_leases.get(descriptor["trial_id"])
    if (
        ctx.settings.role != "customer-edge"
        or not lease
        or descriptor != lease.descriptor
        or not isinstance(token, str)
        or not secrets.compare_digest(token, lease.token)
    ):
        raise ValueError("release candidate mismatch")
    return lease


def callback(ctx, token, body):
    with ctx.consumer_candidate_trials.lock:
        lease = _lease(ctx, body["candidate"], token)
        adapter, action = lease.adapter, body["action"]
        if action == "close" and lease.state == "claimed":
            lease.state = "closed"
            return {"state": "closed"}
        if (
            ctx.agent_run_store.get(lease.run.run_id).state != "running"
            or ctx.runtime.get_trial(adapter.caller, lease.run.qa_id)["status"] != "running"
        ):
            raise ValueError("release trial inactive")
        caller = adapter.authorize()
        adapter.require_order(lease.run.order_no)
        if action == "claim" and lease.state == "open":
            if body.get("descriptor_sha256") != descriptor_sha256(lease.descriptor):
                raise ValueError("release candidate descriptor mismatch")
            claim = {
                "scope_packet": scope_packet(caller),
                "scope_fingerprint": caller.scope_fingerprint,
                "spec": lease.spec.to_dict(),
                "order_no": lease.run.order_no,
                "question": adapter.case["cases"]["consumer"]["question"],
            }
            if contains_secret(
                json.dumps(claim, ensure_ascii=False),
                (adapter.case["consumer_session"], adapter.case.get("operator_token"), lease.token),
            ):
                raise ValueError("protected release input")
            lease.state = "claimed"
            return claim
        if lease.state != "claimed":
            raise ValueError("release candidate not claimed")
        if action == "check":
            return {"scope_fingerprint": caller.scope_fingerprint}
        if len(lease.calls) >= lease.spec.max_steps:
            raise ValueError("release tool budget exhausted")
        if action == "knowledge" and "knowledge" in lease.spec.allowed_tools:
            query = body["query"]
            if not isinstance(query, str) or not 0 < len(query.strip()) <= 2000:
                raise ValueError("invalid knowledge query")
            result = adapter.knowledge(query, lease.run.qa_id)
            result["sources"] = [_filter_cross_host_source_media(s) for s in result["sources"]]
            tool, arguments = "knowledge", {"query": query}
        elif action == "read" and body["resource"] in {"status", "billing"}:
            tool, order = body["resource"], body["order_no"]
            if tool not in lease.spec.allowed_tools or not (
                lease.spec.live_order_status if tool == "status" else lease.spec.live_billing_record
            ):
                raise ValueError("release tool disabled")
            result, arguments = adapter.read(tool, order), {"order_no": order}
        else:
            raise ValueError("invalid release callback")
        lease.calls.append({"tool": tool, "arguments": arguments, "result": result})
        return result


class _RemoteConsumer:
    def __init__(self, destination, descriptor, token, secret):
        self.destination, self.descriptor, self.token, self.secret = destination, descriptor, token, secret

    def call(self, action, **kwargs):
        self.destination.verify_active(None)
        raw = json.dumps(
            {"action": action, "candidate": self.descriptor, **kwargs},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        ts = str(int(time.time()))
        sig = callback_signature(self.secret, self.token, ts, raw)

        def refused(_):
            return ValueError("candidate target refused or unavailable")

        return request_json(
            RequestSpec(
                self.destination.base + "/v1/internal/consumer-data/agent",
                method="POST",
                headers={
                    "Authorization": "Bearer " + self.token,
                    "Content-Type": "application/json",
                    TIMESTAMP_HEADER: ts,
                    SIGNATURE_HEADER: sig,
                },
                body=raw,
                timeout=25,
                max_read_bytes=131072,
                follow_redirects=False,
            ),
            mapping=ErrorMapping(
                **dict.fromkeys(
                    ("auth_rejected", "http_error", "unavailable", "invalid_body", "invalid_envelope"),
                    refused,
                )
            ),
        )

    def authorize(self):
        if self.call("check")["scope_fingerprint"] != self.fingerprint:
            raise ValueError("release identity changed")
        return self.caller

    require_knowledge = authorize

    def require_order(self, order):
        if order != self.order:
            raise ValueError("release order mismatch")
        self.authorize()

    def knowledge(self, query, trial_id):
        return self.call("knowledge", query=query)

    def read(self, resource, order):
        return self.call("read", resource=resource, order_no=order)


def control_run(ctx, candidate):
    if (
        ctx.settings.role != "control-plane"
        or not ctx.settings.internal_token_secret
        or set(candidate)
        != {"environment", "tenant_id", "app_id", "trial_id", "run_id", "operation", "candidate_token"}
        or not re.fullmatch(r"rct_[A-Za-z0-9_-]{43}", candidate["candidate_token"])
    ):
        raise ValueError("invalid release candidate")
    descriptor = {k: v for k, v in candidate.items() if k != "candidate_token"}
    remote = _RemoteConsumer(
        CenterGuard(ctx, candidate["environment"], candidate["tenant_id"]),
        descriptor,
        candidate["candidate_token"],
        ctx.settings.internal_token_secret,
    )
    outcome = {"trial_id": candidate["trial_id"], "run_id": candidate["run_id"], "status": "failed"}
    future = Future()

    def work():
        try:
            claimed = remote.call("claim", descriptor_sha256=descriptor_sha256(descriptor))
            remote.fingerprint = claimed["scope_fingerprint"]
            caller = remote.caller = restore_scope(claimed["scope_packet"])
            spec = AgentSpec.from_dict(claimed["spec"])
            if (
                caller.effective_tenant_id != candidate["tenant_id"]
                or caller.delegated
                or caller.data_scope.type != "self"
                or not caller.subject.c_user_id
                or spec.entry != "consumer"
                or spec.model not in ctx.agent_manager.allowed_models
            ):
                raise ValueError("invalid release identity")
            order = remote.order = claimed["order_no"]
            binding = ChatBinding(
                environment=candidate["environment"],
                tenant_id=candidate["tenant_id"],
                entry="consumer",
                scenario="consumer_service",
                app_id=candidate["app_id"],
                agent_spec=spec.to_dict(),
                knowledge_base_ids=spec.knowledge_base_ids,
                live_order_status=spec.live_order_status,
                live_billing_record=spec.live_billing_record,
            )
            result = run_consumer_native_turn(
                ctx.runtime,
                caller=caller,
                binding=binding,
                edge_owned_run=True,
                run=SimpleNamespace(
                    run_id=candidate["run_id"], environment=candidate["environment"], order_no=order
                ),
                qa_id=candidate["trial_id"],
                question=claimed["question"],
                language="zh",
                selected_order=order,
                guard=CandidateTurnGuard(remote, binding=binding),
                conversation_context={
                    "history": [],
                    "selected_order": order,
                    "historical_results_are_not_current": True,
                },
            )
            if result.status != "completed" or not result.answer:
                raise ValueError("consumer inference failed")
            remote.authorize()
            remote.call("close")
            future.set_result(
                {
                    **outcome,
                    "status": "succeeded",
                    "raw_answer": result.raw_answer,
                    "evidence_sha256": evidence_digest(result.tool_records, result.answer),
                }
            )
        except Exception:
            future.set_result(outcome)

    ctx.runtime._native_dispatcher.submit(
        tenant_id=candidate["tenant_id"],
        job_id="release:" + candidate["run_id"],
        fn=work,
        on_queue_timeout=lambda: future.set_result(outcome),
        on_cancelled_before_start=lambda: future.set_result(outcome),
    )
    return future.result(timeout=200)
