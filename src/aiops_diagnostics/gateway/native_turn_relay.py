"""跨主机原生回合的边缘所有者：登记活动任务、逐次核权、接收中心事件并提交终局。"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import math
import secrets as secure_random
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from aiops_diagnostics.common.bounded_http import ErrorMapping, RequestSpec, request_json
from aiops_diagnostics.common.caller_location import STATUS_PERMISSION_NOT_GRANTED
from aiops_diagnostics.common.endpoint_policy import canonical_gateway_url
from aiops_diagnostics.common.private_files import validate_private_file
from aiops_diagnostics.common.redaction import contains_secret
from aiops_diagnostics.common.scalar_rules import format_stored_time, now_utc, unique_json_object
from aiops_diagnostics.execution.agent_runs import NATIVE_NODE_BUILD, NATIVE_NODE_ID
from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
from aiops_diagnostics.execution.run_deliverability import expired
from aiops_diagnostics.execution.scoped_agent_runner import RunnerResult
from aiops_diagnostics.gateway.native_turn_projection import scope_packet, turn_inputs
from aiops_diagnostics.identity.native_edge_admission import HEADER, PATH, NativeTurnRef, signed_request

CALLBACK = PATH + "/callback"
PEER_HEADER = "X-AIOps-Native-Peer"
LIMIT = 1024 * 1024


def _non_negative_ms(value: Any) -> int | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return max(0, int(value))
    return None


def claim_credential(peer: str, assertion: str) -> str:
    # 只有收到这一份签名委派的中心才能发起首次回访；不同 run 的请求不能互换。
    return peer + "." + hashlib.sha256(assertion.encode("ascii")).hexdigest()


def pilot_tool_key(tool_secret: str, peer_secret: str) -> str:
    """用途隔离：代理剥掉试点身份头时，原时间令牌与载荷签名均不可能降级成旧签名。"""
    return hmac.digest(tool_secret.encode(), b"aiops-native-tool/v1:" + peer_secret.encode(), "sha256").hex()


def refused(code: str, http_status: int = 403) -> ChatRunUnavailable:
    return ChatRunUnavailable(
        code,
        "原生回合委派不可用",
        http_status=http_status,
        retryable=(http_status == 429 or http_status >= 500),
    )


def post(base: str, path: str, body: bytes, headers: dict, *, timeout: int = 30) -> dict:
    if len(body) > LIMIT:
        raise refused("NATIVE_RELAY_TOO_LARGE", 413)

    def failure(error):
        exc = refused(error.code or "NATIVE_RELAY_UNAVAILABLE", error.status or 503)
        if error.status == 429:
            headers = getattr(error.cause, "headers", {})
            retry_after = headers.get("Retry-After", "")
            if retry_after.isascii() and retry_after.isdecimal() and len(retry_after) <= 6:
                exc.retry_after_seconds = int(retry_after)
        return exc

    data = request_json(
        RequestSpec(
            url=base + path,
            method="POST",
            headers={"Content-Type": "application/json", **headers},
            body=body,
            timeout=timeout,
            max_read_bytes=LIMIT,
            follow_redirects=False,
        ),
        mapping=ErrorMapping(failure, failure, failure, failure, failure),
    )
    if not isinstance(data, dict):
        raise refused("NATIVE_RELAY_RESPONSE_INVALID", 502)
    return data


def read_config(path: str, fields: set[str]) -> dict:
    p = Path(path)
    validate_private_file(p)
    if p.stat().st_size > 65536:
        raise ValueError("native relay config too large")
    cfg = json.loads(p.read_bytes(), object_pairs_hook=unique_json_object)
    if not isinstance(cfg, dict) or set(cfg) != fields | {"environment", "tenant_id", "callback_secret"}:
        raise ValueError("invalid native relay configuration")
    if any(not isinstance(v, str) or not v.strip() for v in cfg.values()) or len(cfg["callback_secret"]) < 32:
        raise ValueError("native relay credentials or scope missing")
    if not cfg["callback_secret"].isascii() or not all(
        c.isalnum() or c in "_-" for c in cfg["callback_secret"]
    ):
        raise ValueError("native callback credential must be a URL-safe token")
    return cfg


class EdgeTurn:
    def __init__(self, runtime, run, spec, caller, guard, inputs, *, events, cancelled, verifier, secrets):
        self.runtime, self.run, self.spec, self.guard = runtime, run, spec, guard
        self.inputs, self.caller, self.events, self.cancelled = inputs, caller, events, cancelled
        self.verifier, self.secrets = verifier, secrets
        self.ref = NativeTurnRef(
            environment=run.environment,
            tenant_id=caller.effective_tenant_id,
            entry=spec.entry,
            run_id=run.run_id,
            scope_fingerprint=caller.scope_fingerprint,
            spec_fingerprint=spec.fingerprint(),
        )
        self.lease = secure_random.token_urlsafe(32)
        self.claimed = False
        self.lock = threading.Lock()
        self.evidence_check = None
        self.delta_tail = ""

    def check(self):
        if self.cancelled and self.cancelled():
            raise refused("RUN_CANCELLED", 410)
        latest = self.runtime.agent_run_store.get(self.run.run_id)
        if latest is None or latest.state != "running" or expired(latest):
            raise refused("AGENT_RUN_NOT_ACTIVE", 410)
        if (latest.environment, latest.scope_fingerprint, latest.expected_agent_version) != (
            self.ref.environment,
            self.ref.scope_fingerprint,
            self.ref.spec_fingerprint,
        ):
            raise refused("NATIVE_RELAY_SCOPE_MISMATCH")
        self.guard.verify_active(self.runtime)

    def safe(self, data):
        task = getattr(self.guard, "task", None)
        protected = (*self.secrets, self.lease, getattr(task, "bearer", ""), getattr(task, "grant", ""))
        pending = [data]
        while pending:
            item = pending.pop()
            if isinstance(item, dict):
                pending.extend(item.keys())
                pending.extend(item.values())
            elif isinstance(item, (list, tuple)):
                pending.extend(item)
            elif isinstance(item, str) and contains_secret(item, protected):
                raise refused("NATIVE_RELAY_SECRET_REJECTED")
        return data

    def callback(self, op: str, value: dict):
        with self.lock:
            self.check()
            if op == "claim":
                if self.claimed:
                    raise refused("NATIVE_TURN_ALREADY_CLAIMED", 409)
                self.claimed = True
                claim = self.safe(
                    {
                        "ref": self.ref.model_dump(),
                        "spec": self.spec.to_dict(),
                        "scope": scope_packet(self.caller),
                        "inputs": turn_inputs(self),
                    }
                )
                return {**claim, "lease": self.lease}
            if not self.claimed:
                raise refused("NATIVE_TURN_NOT_CLAIMED", 409)
            if op == "check":
                return {}
            if op == "nearby-location":
                if self.spec.entry != "consumer" or "nearby_sites" not in self.spec.allowed_tools:
                    raise refused("TOOL_NOT_ALLOWED")
                loc = self.inputs.get("caller_location")
                return {"status": loc.status if loc is not None else STATUS_PERMISSION_NOT_GRANTED}
            if op == "request":
                return {"refusal": self.guard.validate_tool_request(self.run, value["tool"], value["order"])}
            if op == "order":
                self.guard.authorize_order(self.runtime, value["order"])
            elif op == "knowledge":
                self.guard.authorize_knowledge(self.runtime)
            elif op == "evidence":
                self.guard.authorize_evidence(
                    self.runtime,
                    value["context"],
                    referenced_orders=value["orders"],
                    used_knowledge=value["knowledge"],
                )
                self.evidence_check = value
            elif op == "events":
                if self.events is not None:
                    for kind, data in self.safe(value["events"]):
                        if (
                            not isinstance(data, dict)
                            or data.get("qa_id", self.inputs["qa_id"]) != self.inputs["qa_id"]
                        ):
                            raise refused("NATIVE_RELAY_EVENT_INVALID")
                        if kind not in {"run_started", "step_started", "step_finished", "message_delta"}:
                            raise refused("NATIVE_RELAY_EVENT_INVALID")
                        if kind == "message_delta":
                            joined = self.delta_tail + data["delta"]
                            self.safe(joined)
                            longest = max(map(len, self.secrets), default=0)
                            self.delta_tail = joined[-max(1, longest) :]
                        self.events.append(self.inputs["qa_id"], kind, data)
                        if kind in {"run_started", "step_finished"}:
                            event = {
                                "phase": "issued" if kind == "run_started" else "tool",
                                "status": "running"
                                if kind == "run_started"
                                else data.get("status", "finished"),
                                "at": format_stored_time(now_utc()),
                                "elapsed_ms": _non_negative_ms(data.get("elapsed_ms")) or 0,
                            }
                            if kind == "step_finished":
                                event["tool"] = data["node_code"]
                                duration = _non_negative_ms(data.get("duration_ms"))
                                if duration is not None:
                                    event["duration_ms"] = duration
                            with contextlib.suppress(Exception):
                                self.runtime.agent_run_store.record_trace(self.run.run_id, event)
            else:
                raise refused("NATIVE_RELAY_OPERATION_INVALID")
            return {}

    def settle(self, raw: dict):
        if NativeTurnRef.model_validate(raw.get("ref")) != self.ref or not self.claimed:
            raise refused("NATIVE_RELAY_SCOPE_MISMATCH")
        result = RunnerResult(**raw["result"])
        store = self.runtime.agent_run_store
        qa_id = self.inputs["qa_id"]
        if result.status == "completed":
            self.check()
            if self.evidence_check is None:
                raise refused("NATIVE_TURN_UNVERIFIED", 409)
            checked = self.evidence_check
            self.safe(raw)
            if (
                result.evidence != checked["context"]["evidence"]
                or list(result.tool_records) != checked["context"]["calls"]
            ):
                raise refused("NATIVE_TURN_UNVERIFIED", 409)
            effective_orders = {str(o) for o in (checked.get("orders") or ()) if o}
            effective_knowledge = bool(checked.get("knowledge"))
            conv_ctx = self.inputs.get("conversation_context")
            if isinstance(conv_ctx, dict):
                sel = conv_ctx.get("selected_order")
                if isinstance(sel, str) and sel:
                    effective_orders.add(sel)
                for turn in conv_ctx.get("history") or ():
                    if isinstance(turn, dict):
                        for oid in turn.get("order_ids") or ():
                            if isinstance(oid, str) and oid:
                                effective_orders.add(oid)
                        if turn.get("used_knowledge"):
                            effective_knowledge = True
            sorted_orders = sorted(effective_orders)
            self.guard.authorize_evidence(
                self.runtime,
                checked["context"],
                referenced_orders=sorted_orders,
                used_knowledge=effective_knowledge,
            )
            if self.verifier:
                self.verifier(
                    result.raw_answer,
                    checked["context"],
                    SimpleNamespace(caller=self.caller, bound_order=result.bound_order_no),
                )
            closing = raw["closing"]
            if (
                not closing
                or closing[-1][0] != "message_done"
                or closing[-1][1].get("result") != result.answer
                or any(kind not in {"message_replace", "citations"} for kind, _ in closing[:-1])
            ):
                raise refused("NATIVE_TURN_UNVERIFIED", 409)
            self.check()
            snap = {
                "answer": result.raw_answer,
                "native_transport": "edge-relay/1",
                "entry": self.ref.entry,
                "trial": False,
                "evidence": result.evidence,
                "evidence_index": [{"tool": k} for k in result.evidence],
                "attachments": self.inputs.get("attachments", []),
                "calls": list(result.tool_records),
                "referenced_orders": sorted_orders,
                "used_knowledge": effective_knowledge,
                "language": self.inputs["language"],
                "delivery_mode": result.delivery_mode,
                "budget_exhausted": result.budget_exhausted,
                "rendered_result": result.answer,
                "agent_spec_fingerprint": self.ref.spec_fingerprint,
                "history_runs": self.inputs.get("history_runs", []),
            }
            if not store.complete(
                self.run.run_id, snapshot=snap, actual_node_id=NATIVE_NODE_ID, node_build=NATIVE_NODE_BUILD
            ):
                raise refused("AGENT_RUN_NOT_ACTIVE", 410)
            verdict, _ = store.complete_loop(
                self.run.run_id,
                observed_agent_version=self.ref.spec_fingerprint,
                actual_node_id=NATIVE_NODE_ID,
            )
            if verdict not in {"completed", "already_completed"}:
                raise refused("AGENT_RUN_NOT_ACTIVE", 410)
            with contextlib.suppress(Exception):
                store.record_trace(
                    self.run.run_id,
                    {
                        "phase": "completed",
                        "status": "succeeded",
                        "at": format_stored_time(now_utc()),
                        "elapsed_ms": _non_negative_ms(result.elapsed_ms) or 0,
                        "detail": "native-edge-relay",
                    },
                )
            if self.events is not None:
                self.events.append_many(qa_id, closing)
        else:
            code = result.error_code or "NATIVE_RELAY_FAILED"
            if result.status == "cancelled":
                transitioned = store.revoke(self.run.run_id, code)
                phase = "cancelled"
            else:
                transitioned = store.fail(self.run.run_id, code)
                phase = "failed"
            should_record = transitioned
            if not transitioned:
                with contextlib.suppress(Exception):
                    persisted = store.get(self.run.run_id)
                    if persisted is not None and persisted.state == "revoked":
                        phase = "cancelled"
                        should_record = not any(e.get("phase") == "cancelled" for e in persisted.trace)
            if should_record:
                with contextlib.suppress(Exception):
                    store.record_trace(
                        self.run.run_id,
                        {
                            "phase": phase,
                            "status": phase,
                            "at": format_stored_time(now_utc()),
                            "elapsed_ms": _non_negative_ms(result.elapsed_ms) or 0,
                            **({"detail": code[:64]} if phase == "failed" else {}),
                        },
                    )
            if self.events is not None and not self.events.has_terminal_event(qa_id):
                self.events.append(
                    qa_id,
                    "run_cancelled" if result.status == "cancelled" else "run_failed",
                    {"status": result.status, "error_code": code, "elapsed_ms": result.elapsed_ms},
                )
        return result


class EdgeRelay:
    def __init__(self, cfg, settings):
        if settings.role != "customer-edge" or cfg["environment"] != settings.execution_environment:
            raise ValueError("native relay requires registered customer edge")
        self.env, self.tenant, self.peer = cfg["environment"], cfg["tenant_id"], cfg["callback_secret"]
        if not settings.internal_token_secret or self.peer == settings.internal_token_secret:
            raise ValueError("native callback credentials must be independent")
        self.base = canonical_gateway_url(cfg["control_url"])
        p = Path(cfg["private_key_file"])
        validate_private_file(p)
        self.key = serialization.load_pem_private_key(p.read_bytes(), password=None)
        if not isinstance(self.key, rsa.RSAPrivateKey) or self.key.key_size < 2048:
            raise ValueError("native relay requires RSA >= 2048")
        self.issuer, self.kid = cfg["issuer"], cfg["kid"]
        self.lock = threading.Lock()
        self.turns: dict[str, EdgeTurn] = {}

    def check_peer(self, presented):
        return hmac.compare_digest(presented.partition(".")[0].encode(), self.peer.encode())

    def signing_secret(self, presented, tool_secret):
        if not self.check_peer(presented) or not presented.partition(".")[2]:
            raise refused("NATIVE_RELAY_PEER_REJECTED", 401)
        return pilot_tool_key(tool_secret, presented)

    def lookup(self, peer, ref, *, claim=False):
        if not self.check_peer(peer):
            raise refused("NATIVE_RELAY_PEER_REJECTED", 401)
        with self.lock:
            turn = self.turns.get(ref.run_id)
        if turn is None or turn.ref != ref:
            raise refused("NATIVE_RELAY_SCOPE_MISMATCH")
        expected = turn.claim_credential if claim else self.peer + "." + turn.lease
        if not hmac.compare_digest(expected.encode(), peer.encode()):
            raise refused("NATIVE_RELAY_LEASE_REJECTED", 403)
        return turn

    def dispatch(
        self, runtime, run, spec, caller, guard, inputs, *, events, cancelled, verifier=None, secrets=()
    ):
        if (run.environment, caller.effective_tenant_id) != (self.env, self.tenant) or guard.is_trial:
            raise refused("NATIVE_RELAY_NOT_IN_PILOT")
        if inputs.get("attachments"):
            raise refused("NATIVE_RELAY_ATTACHMENTS_UNSUPPORTED", 422)
        from aiops_diagnostics.gateway.remote_tool_endpoint import _configured_secret_values

        turn = EdgeTurn(
            runtime,
            run,
            spec,
            caller,
            guard,
            inputs,
            events=events,
            cancelled=cancelled,
            verifier=verifier,
            secrets=tuple(secrets)
            + (self.peer,)
            + _configured_secret_values(SimpleNamespace(settings=runtime.gateway_settings, runtime=runtime)),
        )
        turn.check()
        body, headers = signed_request(turn.ref, issuer=self.issuer, kid=self.kid, private_key=self.key)
        turn.claim_credential = claim_credential(self.peer, headers[HEADER])
        with self.lock:
            if run.run_id in self.turns:
                raise refused("NATIVE_TURN_ALREADY_CLAIMED", 409)
            self.turns[run.run_id] = turn
        try:
            result = post(self.base, PATH, body, headers, timeout=300)
            return turn.settle(result)
        finally:
            with self.lock:
                self.turns.pop(run.run_id, None)
