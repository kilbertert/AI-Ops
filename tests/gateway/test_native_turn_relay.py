"""两台隔离的真实 HTTP 网关：客户机签发/保存运行，控制面只做已钉扎的推理。"""

import json
import socket
import threading
import time
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace

import pytest
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from execution.test_scoped_agent_runner import _provider

from aiops_diagnostics.common.model_request import ModelTurnResult, ToolCall
from aiops_diagnostics.common.private_files import write_private_text
from aiops_diagnostics.execution import chat_execution
from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore
from aiops_diagnostics.gateway.gateway_api import create_gateway_app
from aiops_diagnostics.operator.qa_events import QAEventStore
from aiops_diagnostics.publication.agent_lifecycle import AgentConfig, AgentStore
from aiops_diagnostics.publication.agent_spec import AgentSpec
from gateway.test_remote_tool_endpoint import _consumer_scope, _make_edge_app, _operator_scope


@contextmanager
def serving(app, sock):
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.025)
        assert server.started
        yield
    finally:
        server.should_exit = True
        thread.join(5)


@pytest.fixture
def pair(tmp_path):
    with ExitStack() as stack:
        sockets = []
        for _ in range(2):
            sock = stack.enter_context(socket.socket())
            sock.bind(("127.0.0.1", 0))
            sockets.append(sock)
        edge_url, center_url = [f"http://127.0.0.1:{s.getsockname()[1]}" for s in sockets]
        ed, cd = tmp_path / "edge", tmp_path / "center"
        ed.mkdir(mode=0o700)
        cd.mkdir(mode=0o700)
        _, es, store = _make_edge_app(ed, nearby=True)
        _, cs, cstore = _make_edge_app(
            cd,
            role="control-plane",
            dify_publish_api_key="center-test-only",
            environment="center",
            with_consumer_binding=False,
        )
        ccaller = _consumer_scope()
        cb = chat_execution.select_binding(es, ccaller, scenario="consumer_service", entry="consumer")
        consumer = AgentSpec.from_dict(cb.agent_spec)
        operator = AgentSpec(
            entry="operator",
            model=consumer.model,
            system_prompt="只解释能查的项目。",
            allowed_tools=("cpms_order_detail",),
            output_contract="diagnosis-v1",
        )
        agents = AgentStore(es.database_file)
        ag = agents.create(
            "T-EDGE",
            "operator-edge",
            "test",
            AgentConfig("operations", operator.system_prompt, (), operator.model, "diagnosis-v1"),
            "tester",
        )
        v = agents.publish(
            ag.agent_id,
            "T-EDGE",
            ag.revision,
            {"app_id": "op-app", "workspace_id": "ws-op", "agent_spec": operator.to_dict()},
            "tester",
        )
        ChatRouteBindingStore(es.database_file).publish(
            environment="jiejia",
            tenant_id="T-EDGE",
            entry="operator",
            scenario="operator_order_diagnosis",
            engine="native",
            agent_id=ag.agent_id,
            agent_version_no=v.version_no,
            app_id="op-app",
            expected_revision=0,
        )
        reg = json.loads((cd / "environment.json").read_text())
        row = json.loads((ed / "environment.json").read_text())["environments"][0]
        row.update(gateway_url=edge_url, company_gateway_url="")
        reg["environments"].append(row)
        write_private_text(cd / "environment.json", json.dumps(reg))
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        write_private_text(
            ed / "pilot.pem",
            key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            ).decode(),
        )
        write_private_text(
            cd / "trust.json",
            json.dumps(
                {
                    "environment": "jiejia",
                    "issuer": "edge-test",
                    "keys": {
                        "v1": key.public_key()
                        .public_bytes(
                            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
                        )
                        .decode()
                    },
                }
            ),
        )
        common = dict(
            environment="jiejia",
            tenant_id="T-EDGE",
            callback_secret="test-pilot-distinct-from-legacy-0123456789",
        )
        es.native_relay_file = str(ed / "pilot.json")
        cs.native_relay_file = str(cd / "pilot.json")
        write_private_text(
            ed / "pilot.json",
            json.dumps(
                dict(
                    common,
                    issuer="edge-test",
                    kid="v1",
                    private_key_file=str(ed / "pilot.pem"),
                    control_url=center_url,
                )
            ),
        )
        write_private_text(
            cd / "pilot.json",
            json.dumps(
                dict(
                    common,
                    trust_file=str(cd / "trust.json"),
                    operator_spec=operator.fingerprint(),
                    consumer_spec=consumer.fingerprint(),
                )
            ),
        )
        edge = create_gateway_app(settings=es, store=store)
        center = create_gateway_app(settings=cs, store=cstore)
        ct = center.state.gateway
        ec = edge.state.gateway
        ct.agent_manager.allowed_models = frozenset({consumer.model})
        ct.runtime._native_model_transport = lambda spec: (_provider(), "deterministic-center-key")
        stack.enter_context(serving(edge, sockets[0]))
        stack.enter_context(serving(center, sockets[1]))
        yield SimpleNamespace(
            edge=ec,
            center=ct,
            caller=ccaller,
            binding=cb,
            base=center_url,
            edge_url=edge_url,
            peer=common["callback_secret"],
        )


def wait_qa(runtime, qa_id, caller):
    for _ in range(300):
        qa = runtime.store.get_assistant_question(qa_id, caller.scope_fingerprint)
        if qa and qa["status"] in {"completed", "failed", "cancelled"}:
            return qa
        time.sleep(0.025)
    pytest.fail("edge QA remained in progress")


def test_native_consumer_turn_uses_center_and_commits_on_edge(pair):
    calls = []

    def step(**kw):
        # 模型密钥只出现在中心输送层；能看到原来的工具结果，不能读取边缘身份。
        assert kw["api_key"] == "deterministic-center-key"
        calls.append(kw["messages"][-1]["role"])
        if len(calls) == 1:
            return ModelTurnResult(content="", tool_calls=(ToolCall("c1", "support", "{}"),))
        kw["on_delta"]("完成")
        return ModelTurnResult(content="完成")

    pair.center.runtime._native_model_step = step
    runtime = pair.edge.runtime
    qa = runtime.start_native_agent_qa(pair.caller, "如何联系官方客服？", binding=pair.binding)
    observed = wait_qa(runtime, qa["qa_id"], pair.caller)
    assert observed["status"] == "completed", observed.get("error_code")
    assert calls == ["user", "tool"]
    run = runtime.agent_run_store.by_qa(qa["qa_id"])
    assert run.state == "succeeded" and run.snapshot["calls"][0]["tool"] == "support"
    assert not pair.center.runtime.store.get_assistant_question(qa["qa_id"], pair.caller.scope_fingerprint)
    events = QAEventStore(runtime.store.path)
    assert events.has_delta_events(qa["qa_id"]) and events.has_terminal_event(qa["qa_id"])


def test_operator_credentials_and_order_data_remain_on_edge(pair, monkeypatch):
    from aiops_diagnostics.operator import operator_cpms

    caller = _operator_scope()
    service = pair.edge.operator_cpms
    runtime = pair.edge.runtime
    order = "ORDER-1234"
    bearer = "edge-only-secret-12345678"
    cpms_calls = []

    def get(url, token, tenant, **kwargs):
        assert (token, tenant) == (bearer, caller.effective_tenant_id)
        cpms_calls.append(url)
        row = {"orderNo": order, "tenantId": tenant, "siteId": "SITE-1", "status": 2}
        return {"code": 0, "data": {"orderNo": order, "siteId": "SITE-1", "chOrderInfoModel": row}}

    monkeypatch.setattr(operator_cpms, "cpms_get", get)
    calls = []

    def step(**kw):
        assert bearer not in repr(kw["messages"])
        calls.append(kw["messages"][-1]["role"])
        if len(calls) == 1:
            return ModelTurnResult(
                content="", tool_calls=(ToolCall("o1", "cpms_order_detail", json.dumps({"order_no": order})),)
            )
        return ModelTurnResult(content="已核对该订单。")

    pair.center.runtime._native_model_step = step
    binding = chat_execution.select_binding(
        pair.edge.settings, caller, scenario="operator_order_diagnosis", entry="operator"
    )
    assert binding.engine == "native"
    qa = runtime.start_native_agent_qa(
        caller,
        "核对订单 " + order,
        binding=binding,
        operator_service=service,
        bearer=bearer,
        authorize=lambda: caller,
        cpms_base_url="https://cpms.example",
        order_no=order,
    )
    observed = wait_qa(runtime, qa["qa_id"], caller)
    assert observed["status"] == "completed", observed.get("error_code")
    run = runtime.agent_run_store.by_qa(qa["qa_id"])
    assert calls == ["user", "tool"] and cpms_calls
    assert run.snapshot["evidence"]["cpms_order_detail"]["data"]["orderNo"] == order
    assert bearer not in str(run.snapshot) and run.run_id not in service.tasks


def test_claim_scope_replay_cancel_and_expired_capability(pair):
    from aiops_diagnostics.common.bounded_http import json_body
    from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
    from aiops_diagnostics.gateway.native_turn_relay import CALLBACK, PEER_HEADER, pilot_tool_key, post
    from aiops_diagnostics.identity.native_edge_admission import PATH, signed_request
    from gateway.test_remote_tool_endpoint import _signed_request

    entered, release = threading.Event(), threading.Event()
    counts = []

    def step(**kw):
        counts.append(1)
        entered.set()
        assert release.wait(8)
        return ModelTurnResult(content="不能交付的旧结果")

    pair.center.runtime._native_model_step = step
    rt = pair.edge.runtime
    edge = rt.native_edge_relay
    qa = rt.start_native_agent_qa(pair.caller, "一次提问", binding=pair.binding)
    try:
        assert entered.wait(5)
        run = rt.agent_run_store.by_qa(qa["qa_id"])
        ref = edge.turns[run.run_id].ref
        leased = pair.peer + "." + edge.turns[run.run_id].lease

        def callback(reference, key, op):
            return post(
                pair.edge_url,
                CALLBACK,
                json_body({"ref": reference.model_dump(), "op": op, "value": {}}),
                {PEER_HEADER: key},
            )

        for changed in (
            {"run_id": "run_" + "z" * 43},
            {"environment": "other"},
            {"tenant_id": "other"},
            {"entry": "operator"},
        ):
            with pytest.raises(ChatRunUnavailable, match="原生") as err:
                callback(ref.model_copy(update=changed), pair.peer, "check")
            assert err.value.http_status == 403
        with pytest.raises(ChatRunUnavailable) as bad_peer:
            callback(ref, "not-the-control-peer", "check")
        assert bad_peer.value.http_status == 401
        with pytest.raises(ChatRunUnavailable) as claimed:
            callback(ref, edge.turns[run.run_id].claim_credential, "claim")
        assert claimed.value.http_status == 409
        # 第二份新鲜有效 JWT 通过来源核验，但不能启动第二轮推理。
        body, headers = signed_request(ref, issuer=edge.issuer, kid=edge.kid, private_key=edge.key)
        with pytest.raises(ChatRunUnavailable) as repeat:
            post(pair.base, PATH, body, headers)
        assert repeat.value.http_status == 409 and len(counts) == 1
        assert rt.cancel_assistant_qa(pair.caller, qa["qa_id"])["status"] == "cancelled"
    finally:
        release.set()
    for _ in range(150):
        if not edge.turns:
            break
        time.sleep(0.025)
    assert not edge.turns
    assert (
        rt.store.get_assistant_question(qa["qa_id"], pair.caller.scope_fingerprint)["status"] == "cancelled"
    )
    assert rt.agent_run_store.get(run.run_id).snapshot is None
    with pytest.raises(ChatRunUnavailable):
        callback(ref, pair.peer, "check")
    # 携带专用回访身份而目标 run 不存在，绝不进入旧无本机 run 分支。
    unknown = "run_" + "u" * 43
    h, b = _signed_request(
        caller=pair.caller,
        run_id=unknown,
        secret=pilot_tool_key(rt.gateway_settings.internal_token_secret, leased),
    )
    with pytest.raises(ChatRunUnavailable) as no_fallback:
        post(pair.edge_url, "/v1/internal/remote-tools/execute", json_body(b), {**h, PEER_HEADER: leased})
    assert no_fallback.value.http_status == 403
    with pytest.raises(ChatRunUnavailable) as stripped:
        post(pair.edge_url, "/v1/internal/remote-tools/execute", json_body(b), h)
    assert stripped.value.http_status == 401


def test_dropped_request_never_commits_a_late_model_answer(pair, monkeypatch):
    import http.client
    from urllib.parse import urlsplit

    from aiops_diagnostics.gateway import native_turn_relay as transport
    from aiops_diagnostics.identity.native_edge_admission import PATH

    entered, release = threading.Event(), threading.Event()
    calls = []

    def step(**kw):
        calls.append(1)
        entered.set()
        assert release.wait(5)
        return ModelTurnResult(content="过期回答")

    pair.center.runtime._native_model_step = step
    real = transport.post

    def drop(base, path, body, headers, **kw):
        if path != PATH:
            return real(base, path, body, headers, **kw)
        u = urlsplit(base)
        conn = http.client.HTTPConnection(u.hostname, u.port, timeout=5)
        try:
            conn.request("POST", PATH, body=body, headers=headers)
            assert entered.wait(4)
        finally:
            conn.close()
        raise transport.refused("NATIVE_RELAY_DISCONNECTED", 503)

    monkeypatch.setattr(transport, "post", drop)
    rt = pair.edge.runtime
    try:
        qa = rt.start_native_agent_qa(pair.caller, "只问一次", binding=pair.binding)
        result = wait_qa(rt, qa["qa_id"], pair.caller)
        assert result["status"] == "failed" and result["error_code"] == "NATIVE_RELAY_DISCONNECTED"
    finally:
        release.set()
    for _ in range(150):
        if not pair.center.runtime.native_scheduler_snapshot()["active_total"]:
            break
        time.sleep(0.025)
    assert calls == [1] and not pair.center.runtime.native_scheduler_snapshot()["active_total"]
    assert rt.agent_run_store.by_qa(qa["qa_id"]).snapshot is None


@pytest.mark.parametrize("failure", ["revoked", "secret", "mismatched-result"])
def test_no_release_after_revocation_secret_or_wrong_receipt(pair, monkeypatch, failure):
    from aiops_diagnostics.gateway import native_turn_relay as transport
    from aiops_diagnostics.identity.native_edge_admission import PATH

    rt = pair.edge.runtime
    routes = ChatRouteBindingStore(pair.edge.settings.database_file)
    if failure == "mismatched-result":
        send = transport.post

        def wrong_result(base, path, body, headers, **kwargs):
            result = send(base, path, body, headers, **kwargs)
            if path == PATH:
                result["ref"]["run_id"] = "run_" + "x" * 43
            return result

        monkeypatch.setattr(transport, "post", wrong_result)

    def step(**kw):
        if failure == "revoked":
            b = pair.binding
            routes.retract(
                environment=b.environment,
                tenant_id=b.tenant_id,
                entry=b.entry,
                scenario=b.scenario,
                expected_revision=b.route_revision,
                updated_by="fixture",
            )
        if failure == "secret":
            # 边缘数据库密值故意出现在合成结果。中心无此密值，边缘拒绝落库/交付。
            from gateway.test_remote_tool_endpoint import _DB_SECRET

            kw["on_delta"](_DB_SECRET)
            return ModelTurnResult(content=_DB_SECRET)
        return ModelTurnResult(content="本轮结果")

    pair.center.runtime._native_model_step = step
    qa = rt.start_native_agent_qa(pair.caller, "查询", binding=pair.binding)
    observed = wait_qa(rt, qa["qa_id"], pair.caller)
    assert observed["status"] == "failed"
    assert rt.agent_run_store.by_qa(qa["qa_id"]).snapshot is None
    if failure == "secret":
        assert not QAEventStore(rt.store.path).has_delta_events(qa["qa_id"])


def test_center_quota_rejects_without_claim_or_model(pair, monkeypatch):
    from aiops_diagnostics.execution.tenant_scheduler import InProcessTenantFairScheduler, TenantQuotaPolicy
    from aiops_diagnostics.gateway.native_turn_relay import EdgeTurn

    scheduler = InProcessTenantFairScheduler(
        TenantQuotaPolicy(max_workers=1, tenant_max_concurrent=1, tenant_max_queued=0, max_queue_total=0)
    )
    release = threading.Event()
    monkeypatch.setattr(pair.center.runtime, "_native_dispatcher", scheduler)
    scheduler.submit(tenant_id="T-EDGE", job_id="in-flight", fn=lambda: release.wait(5))
    calls = []
    monkeypatch.setattr(EdgeTurn, "callback", lambda *a, **kw: calls.append("claim"))
    pair.center.runtime._native_model_step = lambda **kw: calls.append("model")
    rt = pair.edge.runtime
    try:
        qa = rt.start_native_agent_qa(pair.caller, "配额测试", binding=pair.binding)
        result = wait_qa(rt, qa["qa_id"], pair.caller)
        assert result["status"] == "failed" and result["error_code"] == "TENANT_CONCURRENCY_LIMITED"
        events = QAEventStore(rt.store.path).list_after(qa["qa_id"])
        last = events[-1]
        assert last["event"] == "run_failed" and last["data"]["error"]["retryable"] is True, last
        assert last["data"]["error"]["retry_after_seconds"] >= 1
        assert not calls and not rt.native_edge_relay.turns
    finally:
        release.set()
        scheduler.shutdown()


def test_edge_egress_checks_literal_credentials_before_json_escaping():
    from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
    from aiops_diagnostics.gateway.native_turn_relay import EdgeTurn

    sentinel = 'edge-"quoted"-\\credential'
    turn = SimpleNamespace(guard=object(), secrets=(sentinel,), lease="unique-lease-credential")
    with pytest.raises(ChatRunUnavailable):
        EdgeTurn.safe(turn, {"inputs": {"history_messages": [{"content": sentinel}]}})


def test_claim_projects_verified_history_and_keeps_location_on_edge(pair, monkeypatch):
    from dataclasses import replace

    from aiops_diagnostics.common.caller_location import CallerLocation
    from aiops_diagnostics.gateway import native_turn_control, native_turn_projection, remote_tool_endpoint

    caller = replace(pair.caller, subject=replace(pair.caller.subject, username="PrivateCustomerName"))
    order = "2111234567890123456"
    location = CallerLocation("granted", longitude=113.123456, latitude=22.123456)
    seen, locations, orders, model_inputs = [], [], [], []

    def permit(scope, oid):
        assert scope.effective_tenant_id == caller.effective_tenant_id and oid == order
        orders.append(oid)

    rt = pair.edge.runtime
    monkeypatch.setattr(rt, "_require_chat_order_visible", permit)
    original = native_turn_control.PeerTurn.call

    def inspect(self, op, **kw):
        data = original(self, op, **kw)
        if op == "claim":
            seen.append(data)
        return data

    monkeypatch.setattr(native_turn_control.PeerTurn, "call", inspect)
    execute = remote_tool_endpoint._execute_consumer_remote_tool

    def with_local_location(*args, caller_location, **kwargs):
        locations.append(caller_location)
        return execute(*args, caller_location=caller_location, **kwargs)

    monkeypatch.setattr(remote_tool_endpoint, "_execute_consumer_remote_tool", with_local_location)

    def step(**kw):
        model_inputs.append(json.dumps(kw["messages"], ensure_ascii=False))
        if len(model_inputs) == 1:
            return ModelTurnResult(content="", tool_calls=(ToolCall("c1", "support", "{}"),))
        return ModelTurnResult(content="已收到追问")

    pair.center.runtime._native_model_step = step
    pii = "PrivateCustomerName 手机号13800138000 abc@example.test"
    history = {
        "history": [
            {
                "question": "上一轮 " + pii,
                "answer": "旧观察 " + order,
                "order_ids": [order],
                "used_knowledge": False,
                "unused_private_note": "private-note-only",
            }
        ],
        "selected_order": order,
    }
    qa = rt.start_native_agent_qa(
        caller,
        "查订单 " + order + " " + pii,
        binding=pair.binding,
        order_no=order,
        caller_location=location,
        conversation_context=history,
    )
    obs = wait_qa(rt, qa["qa_id"], caller)
    assert obs["status"] == "completed", obs.get("error_code")
    assert len(seen) == 1 and locations == [location] and order in orders
    projected = seen[0]
    center_text = json.dumps(projected, ensure_ascii=False)
    assert all(
        text not in center_text
        for text in (
            "PrivateCustomerName",
            "13800138000",
            "abc@example.test",
            "caller_location",
            "113.123456",
            "private-note-only",
            '"permissions"',
            '"username"',
        )
    )
    assert (
        order in projected["inputs"]["question"] and "上一轮" in model_inputs[0] and order in model_inputs[0]
    )
    assert (
        native_turn_projection.restore_scope(projected["scope"]).scope_fingerprint == caller.scope_fingerprint
    )
    changed = dict(projected["scope"], tenant="different")
    assert native_turn_projection.restore_scope(changed).scope_fingerprint != caller.scope_fingerprint


def test_attachments_do_not_cross_or_start_model(pair):
    called = []
    pair.center.runtime._native_model_step = lambda **_: called.append("model")
    rt = pair.edge.runtime
    op = _operator_scope()
    binding = chat_execution.select_binding(
        pair.edge.settings, op, scenario="operator_order_diagnosis", entry="operator"
    )
    qa = rt.start_native_agent_qa(
        op,
        "核对附件",
        binding=binding,
        operator_service=pair.edge.operator_cpms,
        bearer="private-edge-test-token",
        authorize=lambda: op,
        cpms_base_url="https://cpms.example",
        attachments=[{"file_id": "file-test", "file_name": "private", "extracted_text": "private-doc-only"}],
    )
    obs = wait_qa(rt, qa["qa_id"], op)
    assert (
        obs["status"] == "failed"
        and obs["error_code"] == "NATIVE_RELAY_ATTACHMENTS_UNSUPPORTED"
        and not called
    )


def test_two_active_runs_reject_each_others_leases(pair):
    from aiops_diagnostics.common.bounded_http import json_body
    from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
    from aiops_diagnostics.gateway.native_turn_relay import CALLBACK, PEER_HEADER, pilot_tool_key, post
    from gateway.test_remote_tool_endpoint import _signed_request

    rt = pair.edge.runtime
    pending = threading.Barrier(3)
    unblock = threading.Event()

    def step(**kwargs):
        pending.wait(timeout=6)
        assert unblock.wait(7)
        return ModelTurnResult(content="原始回合")

    pair.center.runtime._native_model_step = step
    qa = [rt.start_native_agent_qa(pair.caller, "试点问答", binding=pair.binding)["qa_id"] for _ in range(2)]
    try:
        pending.wait(timeout=6)
        a, b = [rt.native_edge_relay.turns[rt.agent_run_store.by_qa(q).run_id] for q in qa]
        assert a.claimed and b.claimed and a.lease != b.lease
        with pytest.raises(ChatRunUnavailable) as wrong_claim:
            post(
                pair.edge_url,
                CALLBACK,
                json_body({"ref": b.ref.model_dump(), "op": "claim", "value": {}}),
                {PEER_HEADER: a.claim_credential},
            )
        assert wrong_claim.value.code == "NATIVE_RELAY_LEASE_REJECTED"
        other = pair.peer + "." + a.lease
        ev = QAEventStore(rt.store.path)
        before = ev.list_after(qa[1])
        with pytest.raises(ChatRunUnavailable) as err:
            post(
                pair.edge_url,
                CALLBACK,
                json_body(
                    {
                        "ref": b.ref.model_dump(),
                        "op": "events",
                        "value": {"events": [["message_delta", {"delta": "错位消息"}]]},
                    }
                ),
                {PEER_HEADER: other},
            )
        assert err.value.code == "NATIVE_RELAY_LEASE_REJECTED" and before == ev.list_after(qa[1])
        h, body = _signed_request(
            caller=pair.caller,
            run_id=b.ref.run_id,
            secret=pilot_tool_key(rt.gateway_settings.internal_token_secret, other),
        )
        with pytest.raises(ChatRunUnavailable) as bad_tool:
            post(
                pair.edge_url, "/v1/internal/remote-tools/execute", json_body(body), {**h, PEER_HEADER: other}
            )
        assert bad_tool.value.code == "NATIVE_RELAY_LEASE_REJECTED"
    finally:
        unblock.set()
    assert all(wait_qa(rt, q, pair.caller)["status"] == "completed" for q in qa)


@pytest.mark.parametrize("granted,expected", [(True, "found"), (False, "LOCATION_PERMISSION_REQUIRED")])
def test_nearby_sites_checks_location_at_owning_edge(pair, monkeypatch, granted, expected):
    from aiops_diagnostics.common.caller_location import CallerLocation
    from aiops_diagnostics.consumer import consumer_sites
    from aiops_diagnostics.gateway import native_turn_control

    location = CallerLocation("granted", longitude=113.123456, latitude=22.123456) if granted else None
    reads, wire, model_results = [], [], []

    def nearby(caller, settings, loc, **args):
        reads.append(loc)
        return {
            "sites": [{"site_id": "SITE-1", "name": "东站"}],
            "source": "fixture",
            "observed_at": "now",
            "empty": False,
        }

    monkeypatch.setattr(consumer_sites, "nearby_sites_for_consumer", nearby)
    original = native_turn_control.PeerTurn.call

    def inspect(self, op, **value):
        data = original(self, op, **value)
        wire.append(json.dumps([value, data], ensure_ascii=False))
        return data

    monkeypatch.setattr(native_turn_control.PeerTurn, "call", inspect)

    def step(**kw):
        msg = kw["messages"][-1]
        if msg["role"] != "tool":
            return ModelTurnResult(content="", tool_calls=(ToolCall("c1", "nearby_sites", '{"limit":2}'),))
        data = json.loads(msg["content"])
        model_results.append(data.get("code") or data["status"])
        return ModelTurnResult(content="已查附近站点" if granted else "请先授权定位")

    pair.center.runtime._native_model_step = step
    rt = pair.edge.runtime
    qa = rt.start_native_agent_qa(
        pair.caller, "附近哪里能充电？", binding=pair.binding, caller_location=location
    )
    result = wait_qa(rt, qa["qa_id"], pair.caller)
    assert result["status"] == "completed", result.get("error_code")
    assert model_results == [expected] and reads == ([location] if granted else [])
    assert all("113.123456" not in x and "22.123456" not in x for x in wire)


def test_bare_order_is_preserved_only_after_authorization(pair, monkeypatch):
    from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
    from aiops_diagnostics.gateway import native_turn_control

    order, other, phone = "2111234567890123456", "2111234567890123457", "13800138000"
    rt = pair.edge.runtime
    checked, claims = [], []

    def permit(caller, candidate):
        checked.append(candidate)
        if candidate != order:
            raise ChatRunUnavailable("ORDER_NOT_VISIBLE", "不可见", http_status=404)

    monkeypatch.setattr(rt, "_require_chat_order_visible", permit)
    original = native_turn_control.PeerTurn.call

    def inspect(self, op, **value):
        data = original(self, op, **value)
        if op == "claim":
            claims.append(data["inputs"]["question"])
        return data

    monkeypatch.setattr(native_turn_control.PeerTurn, "call", inspect)
    pair.center.runtime._native_model_step = lambda **_: ModelTurnResult(content="ok")
    question = f"帮我看这笔单{order}的电费，另一串{other}，电话{phone}。"
    qa = rt.start_native_agent_qa(pair.caller, question, binding=pair.binding)
    result = wait_qa(rt, qa["qa_id"], pair.caller)
    assert result["status"] == "completed", result.get("error_code")
    assert order in checked and other in checked and phone not in checked
    assert len(claims) == 1 and order in claims[0] and other not in claims[0] and phone not in claims[0]


@pytest.mark.parametrize("ending", ["failed", "retracted", "cancelled", "connection-error", "unexpected"])
def test_interrupted_relay_purges_already_streamed_text(pair, monkeypatch, ending):
    from aiops_diagnostics.gateway import native_turn_relay as transport
    from aiops_diagnostics.identity.native_edge_admission import PATH

    written, release = threading.Event(), threading.Event()

    def stream_then_finish(**kw):
        for _ in range(32):
            kw["on_delta"]("unverified-edge-draft ")
        written.set()
        assert release.wait(8)
        if ending == "failed":
            raise RuntimeError("fixture-model-failure")
        return ModelTurnResult(content="answer after preview")

    if ending in {"connection-error", "unexpected"}:
        original = transport.post

        def lose_response(base, path, body, headers, **kwargs):
            response = original(base, path, body, headers, **kwargs)
            if path == PATH:
                if ending == "unexpected":
                    raise RuntimeError("fixture-response-processing-error")
                raise transport.refused("NATIVE_RELAY_DISCONNECTED", 503)
            return response

        monkeypatch.setattr(transport, "post", lose_response)

    pair.center.runtime._native_model_step = stream_then_finish
    runtime = pair.edge.runtime
    events = QAEventStore(runtime.store.path)
    qa = runtime.start_native_agent_qa(pair.caller, "先生成草稿，然后注入中止", binding=pair.binding)
    qid = qa["qa_id"]
    try:
        assert written.wait(5)
        prior = events.list_after(qid)
        assert "unverified-edge-draft " in events.streamed_text(qid)
        last_delta = max(e["seq"] for e in prior if e["event"] == "message_delta")
        if ending == "cancelled":
            assert runtime.cancel_assistant_qa(pair.caller, qid)["status"] == "cancelled"
        elif ending == "retracted":
            b = pair.binding
            routes = ChatRouteBindingStore(runtime.gateway_settings.database_file)
            row = routes.get(b.environment, b.tenant_id, b.entry, b.scenario)
            routes.retract(
                environment=b.environment,
                tenant_id=b.tenant_id,
                entry=b.entry,
                scenario=b.scenario,
                expected_revision=row.revision,
                updated_by="fixture",
            )
            runtime.settle_retracted_runs(route=row)
        if ending in {"cancelled", "retracted"}:
            assert not events.has_delta_events(qid)
    finally:
        release.set()

    for _ in range(180):
        if not runtime.native_edge_relay.turns and events.has_terminal_event(qid):
            break
        time.sleep(0.025)
    final = events.list_after(qid)
    assert not events.has_delta_events(qid) and not events.streamed_text(qid)
    assert "unverified-edge-draft" not in str(final)
    assert final[0]["event"] == "run_started"
    replay = events.list_after(qid, last_delta)
    assert len(replay) == 1 and replay[0]["event"] == (
        "run_cancelled" if ending in {"cancelled", "retracted"} else "run_failed"
    )
    with pytest.raises(ValueError):
        events.append(qid, "message_delta", {"delta": "late callback"})
    assert replay == events.list_after(qid, last_delta)


def test_gateway_restart_closes_native_preview_without_rewinding_sse_cursor(tmp_path):
    from aiops_diagnostics.execution.chat_execution import NATIVE_RUN_PREFIX
    from aiops_diagnostics.gateway.gateway_store import ASSISTANT_QUESTION_RESTART_ERROR_CODE

    _, settings, store = _make_edge_app(tmp_path)
    caller = _consumer_scope()
    qa = store.create_assistant_question(
        caller.scope_fingerprint, "未交付", internal_run_id=NATIVE_RUN_PREFIX + "consumer"
    )
    qid = qa["qa_id"]
    events = QAEventStore(store.path)
    events.append(qid, "run_started", {"qa_id": qid})
    for kind in ("message_delta", "message_replace", "citations"):
        last = events.append(qid, kind, {"delta": "draft-only"})
    restarted = create_gateway_app(settings=settings, store=store)
    ledger = restarted.state.gateway.qa_events
    assert store.get_assistant_question(qid, caller.scope_fingerprint)["status"] == "failed"
    assert [e["event"] for e in ledger.list_after(qid)] == ["run_started", "run_failed"]
    (terminal,) = ledger.list_after(qid, last["seq"])
    assert terminal["data"]["error_code"] == ASSISTANT_QUESTION_RESTART_ERROR_CODE
