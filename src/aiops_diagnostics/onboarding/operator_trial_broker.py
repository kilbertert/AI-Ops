"""安装候选的 SSH 经纪：中心只推理，边缘保管公司身份、工具证据和终局。"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from concurrent.futures import Future
from types import SimpleNamespace

from aiops_diagnostics.common import environment_registry
from aiops_diagnostics.common.model_request import chat_tool_step
from aiops_diagnostics.common.order_reference import explicit_orders
from aiops_diagnostics.common.redaction import contains_secret
from aiops_diagnostics.execution.agent_runs import NATIVE_NODE_BUILD, NATIVE_NODE_ID
from aiops_diagnostics.execution.remote_tool_protocol import (
    CANDIDATE_CLAIM,
    CANDIDATE_HEADER,
    CANDIDATE_TOKEN_PATTERN,
    HttpRemoteToolClient,
    SignedRemoteToolExecutor,
    candidate_tool_key,
    signed_tool_call,
)
from aiops_diagnostics.execution.run_deliverability import expired
from aiops_diagnostics.execution.scoped_agent_runner import ScopedAgentRunner
from aiops_diagnostics.gateway import native_agent_runtime as native
from aiops_diagnostics.gateway.native_turn_projection import restore_scope, scope_packet, turn_inputs
from aiops_diagnostics.operator import cpms_task_store, operator_tools
from aiops_diagnostics.operator.cpms_task_store import ActiveTask
from aiops_diagnostics.operator.operator_conversation import OperatorRefused
from aiops_diagnostics.publication.agent_spec import AgentSpec


def descriptor_sha256(candidate):
    # 凭据单独做常量时间校验；摘要绑定两端可见的其余描述字段。
    descriptor = {k: v for k, v in candidate.items() if k != "candidate_token"}
    raw = json.dumps(
        descriptor, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    return hashlib.sha256(raw).hexdigest()


def open_candidate(service, run, qa, binding, spec, caller, authorize, bearer, base, question, language):
    context = service.context
    task = ActiveTask(
        caller,
        binding,
        authorize,
        bearer,
        base,
        "",
        "",
        trial=True,
        candidate=True,
        question=question,
        language=language,
        qa_id=qa["qa_id"],
        skip_proxy_trace=True,
        candidate_token="oct_" + secrets.token_urlsafe(32),
    )
    guard = native.InstalledOperatorTrialGuard(caller, binding, authorize, service, task, run, True)
    guard.verify_active(context.runtime)
    inputs = turn_inputs(
        SimpleNamespace(
            runtime=context.runtime,
            spec=spec,
            caller=caller,
            guard=guard,
            inputs={"qa_id": task.qa_id, "question": question, "language": language, "attempt_no": 1},
        )
    )
    descriptor = {
        "environment": binding.environment,
        "tenant_id": binding.tenant_id,
        "app_id": binding.app_id,
        "trial_id": task.qa_id,
        "run_id": run.run_id,
        "scope_packet": scope_packet(caller),
        "spec": spec.to_dict(),
        "inputs": inputs,
    }
    if contains_secret(json.dumps(descriptor, ensure_ascii=False), (bearer, task.grant)):
        raise OperatorRefused("OPERATOR_TRIAL_SCOPE_MISMATCH")
    guard.verify_active(context.runtime)
    with service.lock:
        cpms_task_store._candidate_lease(service, run)
        task.descriptor_sha256 = descriptor_sha256(descriptor)
        service.tasks[run.run_id] = task
        if not context.store.update_assistant_question(task.qa_id, status="running"):
            raise OperatorRefused("OPERATOR_RUN_INACTIVE")
    return {
        "status": "awaiting_control",
        "qa_id": task.qa_id,
        "candidate": {**descriptor, "candidate_token": task.candidate_token},
    }


class CandidateTools(HttpRemoteToolClient):
    def __init__(self, base, token):
        super().__init__(base)
        self.token = token

    def invoke_signed(self, *, headers, **kwargs):
        return super().invoke_signed(headers={**headers, CANDIDATE_HEADER: self.token}, **kwargs)


class CenterGuard:
    """中心核停用目录；对象取数和交付权限由持有本次租约的边缘分别复核。"""

    is_trial = True

    def __init__(self, context, environment, tenant):
        self.registry = (
            context.settings.environment_management_registry_file
            or context.settings.environment_registry_file
        )
        self.environment, self.tenant = environment, tenant
        self.base = self.destination()

    def destination(self):
        (row,) = (
            r for r in environment_registry.load(self.registry)["environments"] if r["id"] == self.environment
        )
        if row["enabled"] is not False or not any(
            t["id"] == self.tenant and t["enabled"] is False for t in row["tenants"]
        ):
            raise OperatorRefused("OPERATOR_TRIAL_SCOPE_MISMATCH")
        return row["gateway_url"]

    def verify_active(self, runtime):
        if self.destination() != self.base:
            raise OperatorRefused("OPERATOR_TRIAL_SCOPE_MISMATCH")

    def authorize_order(self, runtime, order):
        self.verify_active(runtime)

    def authorize_knowledge(self, runtime):
        raise OperatorRefused("OPERATOR_TOOL_DISABLED")

    def authorize_evidence(self, runtime, context, *, referenced_orders, used_knowledge):
        if used_knowledge:
            self.authorize_knowledge(runtime)
        self.verify_active(runtime)


def control_run(context, candidate):
    if (
        context.settings.role == "customer-edge"
        or not context.settings.internal_token_secret
        or set(candidate)
        != {
            "environment",
            "tenant_id",
            "app_id",
            "run_id",
            "trial_id",
            "candidate_token",
            "scope_packet",
            "spec",
            "inputs",
        }
    ):
        raise OperatorRefused("OPERATOR_TRIAL_SCOPE_MISMATCH")
    env, tenant, token = (candidate[k] for k in ("environment", "tenant_id", "candidate_token"))
    guard = CenterGuard(context, env, tenant)
    spec = AgentSpec.from_dict(candidate["spec"])
    scope = restore_scope(candidate["scope_packet"])
    inputs = candidate["inputs"]
    if (
        spec.entry != "operator"
        or spec.model not in context.agent_manager.allowed_models
        or not set(spec.allowed_tools) <= set(operator_tools.names())
        or scope.effective_tenant_id != tenant
        or scope.delegated
        or json.loads(json.dumps(scope_packet(scope))) != candidate["scope_packet"]
        or not CANDIDATE_TOKEN_PATTERN.fullmatch(token)
        or not re.fullmatch(r"run_[A-Za-z0-9_-]{43}", candidate["run_id"])
        or not re.fullmatch(r"qa_[0-9a-f]{32}", candidate["trial_id"])
        or set(inputs) != {"qa_id", "question", "language", "attempt_no"}
        or inputs["qa_id"] != candidate["trial_id"]
        or type(inputs["attempt_no"]) is not int
        or inputs["attempt_no"] != 1
        or not isinstance(inputs["question"], str)
        or not 0 < len(inputs["question"]) <= 4000
    ):
        raise OperatorRefused("OPERATOR_TRIAL_SCOPE_MISMATCH")
    runtime = context.runtime
    future = Future()
    claim_deadline = Future()
    cancelled = threading.Event()
    limit = time.monotonic() + 200
    tools = CandidateTools(guard.base, token)
    signing_key = candidate_tool_key(context.settings.internal_token_secret, token)

    def work():
        try:
            guard.verify_active(runtime)
            sent = time.monotonic()
            if cancelled.is_set() or sent >= limit:
                raise OperatorRefused("ENVIRONMENT_TRIAL_EXPIRED")
            claim = signed_tool_call(
                tools,
                signing_key,
                caller=scope,
                environment=env,
                run_id=candidate["run_id"],
                entry="operator",
                tool_name=CANDIDATE_CLAIM,
                arguments={"descriptor_sha256": descriptor_sha256(candidate)},
            )
            seconds = claim.get("remaining_seconds")
            if type(seconds) not in (int, float) or not 0 < seconds <= 300:
                raise OperatorRefused("OPERATOR_TRIAL_SCOPE_MISMATCH")
            deadline = min(limit, sent + seconds)
        except Exception:
            claim_deadline.set_exception(OperatorRefused("OPERATOR_TRIAL_CLAIM_REFUSED"))
            return
        claim_deadline.set_result(deadline)

        def ended():
            return cancelled.is_set() or time.monotonic() >= deadline

        try:
            if ended():
                raise OperatorRefused("ENVIRONMENT_TRIAL_EXPIRED")
            step = getattr(runtime, "_native_model_step", None)
            if step is None:
                provider, key = native.resolve_native_model_transport(runtime, spec)
            else:
                from aiops_diagnostics.common.config import ProviderConfig

                provider, key = (
                    ProviderConfig(name="injected", base_url="", wire_api="chat", model=spec.model),
                    "",
                )

            runner = ScopedAgentRunner(
                spec=spec,
                provider=provider,
                api_key=key,
                guard=guard,
                tool_executor=SignedRemoteToolExecutor(tools, signing_secret=signing_key),
                model_step=step or chat_tool_step,
                secret_values=(token, key, context.settings.internal_token_secret),
                answer_renderer=native.render_operator_native_answer,
            )
            run = SimpleNamespace(run_id=candidate["run_id"], environment=env)
            result = runner.run(runtime=runtime, caller=scope, run=run, cancel_check=ended, **inputs)
            guard.verify_active(runtime)
            if (
                ended()
                or result.status != "completed"
                or not result.raw_answer
                or len(result.raw_answer) > 10000
            ):
                raise OperatorRefused("OPERATOR_TRIAL_FAILED")
            future.set_result({"status": "succeeded", "raw_answer": result.raw_answer})
        except Exception:
            future.set_result({"status": "failed", "error_code": "OPERATOR_TRIAL_FAILED"})

    def refused():
        claim_deadline.set_exception(OperatorRefused("OPERATOR_TRIAL_UNAVAILABLE"))

    job_id = f"candidate:{env}:{candidate['run_id']}"
    runtime._native_dispatcher.submit(
        tenant_id=tenant,
        job_id=job_id,
        fn=work,
        on_queue_timeout=refused,
        on_cancelled_before_start=refused,
    )
    try:
        deadline = claim_deadline.result(timeout=max(0, limit - time.monotonic()))
        outcome = future.result(timeout=max(0, deadline - time.monotonic()))
    except TimeoutError:
        cancelled.set()
        runtime._native_dispatcher.cancel(job_id)
        if not claim_deadline.done() or claim_deadline.exception() is not None:
            raise OperatorRefused("ENVIRONMENT_TRIAL_EXPIRED") from None
        outcome = {"status": "failed", "error_code": "ENVIRONMENT_TRIAL_EXPIRED"}
    return {"trial_id": candidate["trial_id"], "run_id": candidate["run_id"], **outcome}


def complete(context, payload):
    if context.settings.role != "customer-edge" or set(payload) != {
        "candidate_token",
        "status",
        "app_id",
        "run_id",
        "trial_id",
    } | ({"raw_answer"} if payload.get("status") == "succeeded" else set()):
        raise OperatorRefused("OPERATOR_TRIAL_SCOPE_MISMATCH")
    service, store = context.operator_cpms, context.agent_run_store
    run_id = payload["run_id"]
    token = payload["candidate_token"]
    if not isinstance(token, str) or not CANDIDATE_TOKEN_PATTERN.fullmatch(token):
        raise OperatorRefused("OPERATOR_TRIAL_SCOPE_MISMATCH")
    with service.lock:
        task = service.tasks.get(run_id)
    if not task or not task.candidate or not hmac.compare_digest(task.candidate_token, token):
        raise OperatorRefused("OPERATOR_TRIAL_SCOPE_MISMATCH")
    with task.completion_lock:
        with service.lock:
            if (
                not task.claimed
                or service.tasks.get(run_id) is not task
                or task.qa_id != payload["trial_id"]
                or task.binding.app_id != payload["app_id"]
            ):
                raise OperatorRefused("OPERATOR_TRIAL_SCOPE_MISMATCH")
        try:
            run = store.get(run_id)
            if not run or run.state != "running" or expired(run):
                raise OperatorRefused("OPERATOR_RUN_INACTIVE")
            guard = native.InstalledOperatorTrialGuard(
                task.caller, task.binding, task.authorize, service, task, run, True
            )
            guard.verify_active(context.runtime)
            if payload["status"] == "failed":
                store.fail(run_id, "candidate_inference_failed")
                context.store.update_assistant_question(
                    task.qa_id, status="failed", error_code="OPERATOR_TRIAL_FAILED"
                )
                return {"status": "failed", "trial_id": task.qa_id}
            if payload["status"] != "succeeded":
                raise OperatorRefused("OPERATOR_TRIAL_FAILED")
            answer = payload["raw_answer"]
            if (
                not isinstance(answer, str)
                or not 0 < len(answer) <= 10000
                or contains_secret(answer, (task.bearer, task.grant, token))
            ):
                raise OperatorRefused("OPERATOR_TRIAL_INVALID")
            evidence = {
                k: {field: v for field, v in entry.items() if field != "response"}
                for k, entry in task.evidence.items()
                if k in task.delivered
            }
            orders = set(explicit_orders(answer))
            if run.order_no:
                orders.add(run.order_no)
            ec = {"evidence": evidence, "attachments": []}
            guard.authorize_evidence(context.runtime, ec, referenced_orders=orders, used_knowledge=False)
            native.operator_deterministic_verifier(service, task)(
                answer, ec, SimpleNamespace(caller=task.caller, bound_order=run.order_no)
            )
            rendered = native.render_operator_native_answer(
                answer, ec, language=task.language, question=task.question
            )
            guard.verify_active(context.runtime)
            snap = {
                "trial": True,
                "entry": "operator",
                "evidence": evidence,
                "answer": answer,
                "evidence_index": [{"tool": k} for k in evidence],
                "referenced_orders": sorted(orders),
                "rendered_result": rendered,
                "history_runs": [],
                "agent_spec_fingerprint": run.expected_agent_version,
            }
            if (
                not store.complete(
                    run_id, snapshot=snap, actual_node_id=NATIVE_NODE_ID, node_build=NATIVE_NODE_BUILD
                )
                or store.complete_loop(
                    run_id, observed_agent_version=run.expected_agent_version, actual_node_id=NATIVE_NODE_ID
                )[0]
                != "completed"
                or not context.store.update_assistant_question(
                    task.qa_id, status="completed", result=rendered
                )
            ):
                raise OperatorRefused("OPERATOR_TRIAL_FAILED")
            return {"status": "completed", "trial_id": task.qa_id}
        except Exception:
            if not store.fail(run_id, "candidate_failed"):
                store.refuse(run_id, "candidate_failed")
            context.store.update_assistant_question(
                task.qa_id, status="failed", error_code="OPERATOR_TRIAL_FAILED"
            )
            raise
        finally:
            with service.lock:
                service.tasks.pop(run_id, None)
