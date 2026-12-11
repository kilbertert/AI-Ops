"""两台隔离的真实 HTTP 网关：客户机签发/保存运行，控制面只做已钉扎的推理。"""

import json
import socket
import sqlite3
import threading
import time
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from execution.test_scoped_agent_runner import _provider

from aiops_diagnostics.common.config import MySQLSettings, Settings
from aiops_diagnostics.common.model_request import ModelTurnResult, ToolCall
from aiops_diagnostics.common.private_files import write_private_text
from aiops_diagnostics.data.sources import MySQLSource, SourceError
from aiops_diagnostics.execution import chat_execution
from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore
from aiops_diagnostics.gateway import native_turn_projection
from aiops_diagnostics.gateway.gateway_api import create_gateway_app
from aiops_diagnostics.identity.caller_auth import ScopedOrderAuthorizer
from aiops_diagnostics.identity.scope_context import DataScope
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
            allowed_tools=("cpms_order_detail", "cpms_site_search", "cpms_device_offline"),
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
        assert {r.path for r in center.routes if r.path.startswith("/v1/internal/native-turns")} == {
            "/v1/internal/native-turns"
        }
        assert {r.path for r in edge.routes if r.path.startswith("/v1/internal/native-turns")} == {
            "/v1/internal/native-turns/callback"
        }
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
    assert run.trace[-1]["phase"] == "completed"
    _assert_utc_at(run.trace[-1])
    assert not pair.center.runtime.store.get_assistant_question(qa["qa_id"], pair.caller.scope_fingerprint)
    events = QAEventStore(runtime.store.path)
    assert events.has_delta_events(qa["qa_id"]) and events.has_terminal_event(qa["qa_id"])


# 合成业务标识；设备编码故意使用纯数字，枪编码含后缀。
_DEVICE, _SITE, _ORDER, _FOREIGN, _DEVICE2, _SITE2, _ORDER2 = (str(7700000000000000000 + i) for i in range(7))
_CODE = "2608251500001234"


def _mysql_settings():
    return Settings(mysql=MySQLSettings(host="127.0.0.1", user="ro", password="ro"))


@pytest.fixture
def asset_tables(tmp_path, monkeypatch):
    db = tmp_path / "assets.sqlite"
    with closing(sqlite3.connect(db)) as conn:
        conn.executescript(
            "CREATE TABLE iot_charging_device (tenant_id TEXT, site_id TEXT, id TEXT, device_code TEXT);"
            "CREATE TABLE ch_site (tenant_id TEXT, id TEXT);"
            "CREATE TABLE ch_order_info (tenant_id TEXT, order_no TEXT, device_id TEXT, site_id TEXT);"
        )
        conn.executemany(
            "INSERT INTO iot_charging_device VALUES (?,?,?,?)",
            [
                ("T-EDGE", _SITE, _DEVICE, _CODE),
                ("T-EDGE", _SITE2, _DEVICE2, _CODE + "-1"),
                ("T-OTHER", _SITE, _FOREIGN, "OTHER"),
            ],
        )
        conn.executemany(
            "INSERT INTO ch_site VALUES (?,?)", [("T-EDGE", _SITE), ("T-EDGE", _SITE2), ("T-OTHER", _FOREIGN)]
        )
        conn.executemany(
            "INSERT INTO ch_order_info VALUES (?,?,?,?)",
            [("T-EDGE", _ORDER, _DEVICE, _SITE), ("T-EDGE", _ORDER2, _DEVICE2, _SITE2)],
        )
        conn.commit()

    @contextmanager
    def cursor(source):
        with closing(sqlite3.connect(db)) as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            yield SimpleNamespace(
                execute=lambda sql, args: cur.execute(sql.replace("%s", "?"), args), fetchall=cur.fetchall
            )

    monkeypatch.setattr(MySQLSource, "_cursor", cursor)

    def get_orders(source, candidate, tenant_id=None):
        sites = source.scope.site_ids
        for order, device, site in ((_ORDER, _DEVICE, _SITE), (_ORDER2, _DEVICE2, _SITE2)):
            if candidate == order and source.scope.tenant_id == "T-EDGE" and (sites is None or site in sites):
                return [{"order_no": order, "device_id": device, "site_id": site}]
        return []

    monkeypatch.setattr(MySQLSource, "get_orders", get_orders)


@pytest.mark.parametrize(
    "scope",
    [
        DataScope(type="all"),
        DataScope(type="organ", site_ids=(_SITE,)),
        DataScope(type="organ", site_ids=("OTHER",)),
        DataScope(type="organ"),
    ],
)
def test_claim_checks_assets_in_question_and_history(asset_tables, monkeypatch, scope):
    settings = _mysql_settings()
    authorizer = ScopedOrderAuthorizer(settings)
    monkeypatch.setattr(authorizer, "can_access", lambda *_: pytest.fail("不得刷新冻结的站点范围"))
    checked = []
    caller = _operator_scope()
    turn = SimpleNamespace(
        spec=SimpleNamespace(entry="operator"),
        caller=replace(
            caller, subject=replace(caller.subject, user_type="1"), data_scope=scope, scope_fingerprint=""
        ),
        runtime=SimpleNamespace(diagnostic_settings=settings, _order_authorizer=authorizer),
        guard=SimpleNamespace(authorize_order=lambda rt, oid: checked.append(oid)),
        inputs={
            "question": f"离线 {_DEVICE} {_FOREIGN}，另查 {_ORDER}",
            "history_messages": [{"role": "assistant", "content": f"站点 {_SITE} 设备编码 {_CODE}"}],
        },
    )
    result = native_turn_projection.turn_inputs(turn)
    visible = scope.type == "all" or _SITE in scope.site_ids
    assert checked == ([_ORDER] if visible else [])
    assert (
        result["question"]
        == f"离线 {_DEVICE if visible else 'REDACTED'} REDACTED，另查 {_ORDER if visible else 'REDACTED'}"
    )
    assert result["history_messages"][0]["content"] == (
        f"站点 {_SITE if visible else 'REDACTED'} 设备编码 {_CODE if visible else 'REDACTED'}"
    )


@pytest.mark.parametrize("sites", [(_SITE, _SITE2), (_SITE2,)])
def test_first_claim_preserves_only_whole_visible_gun_code(asset_tables, sites):
    gun = _CODE + "-1"
    turn = SimpleNamespace(
        spec=SimpleNamespace(entry="operator"),
        caller=_operator_scope(site_ids=sites),
        runtime=SimpleNamespace(diagnostic_settings=_mysql_settings()),
        guard=SimpleNamespace(authorize_order=lambda *_: pytest.fail("设备码不应调用 CPMS")),
        inputs={
            "question": (
                f"查设备 {gun} 的离线记录，卡号 {_CODE}，卡号 {gun}，另一设备 {_CODE}-19，父码 {_CODE}"
            )
        },
    )
    assert native_turn_projection.turn_inputs(turn)["question"] == (
        f"查设备 {gun} 的离线记录，卡号=REDACTED，卡号=REDACTED，另一设备 REDACTED，"
        f"父码 {_CODE if _SITE in sites else 'REDACTED'}"
    )


@pytest.mark.parametrize("mysql", [False, True])
def test_empty_operator_scope_masks_bare_ids_without_lookups(monkeypatch, mysql):
    monkeypatch.setattr(native_turn_projection, "scoped_mysql_source", lambda *_: pytest.fail("空范围不查询"))
    monkeypatch.setattr(
        native_turn_projection.offline_tool, "prior_data", lambda *_: pytest.fail("空范围不读历史资产")
    )
    turn = SimpleNamespace(
        spec=SimpleNamespace(entry="operator"),
        caller=_operator_scope(site_ids=()),
        runtime=SimpleNamespace(diagnostic_settings=_mysql_settings() if mysql else None),
        guard=SimpleNamespace(
            service=object(), task=object(), authorize_order=lambda *_: pytest.fail("空范围不查 CPMS")
        ),
        inputs={
            "question": f"查看 {_DEVICE}",
            "history_messages": [{"role": "assistant", "content": f"设备 {_DEVICE2} 站点 {_SITE2}"}],
        },
    )
    result = native_turn_projection.turn_inputs(turn)
    assert result["question"] == "查看 REDACTED"
    assert result["history_messages"][0]["content"] == "设备 REDACTED 站点 REDACTED"
    for inputs in ({"question": "订单 ORDER-A"}, {"question": "继续", "observed_orders": [_ORDER]}):
        turn.inputs = inputs
        with pytest.raises(chat_execution.ChatRunUnavailable) as error:
            native_turn_projection.turn_inputs(turn)
        assert (error.value.http_status, error.value.code) == (403, "OPERATOR_SCOPE_CHANGED")


def test_claim_retains_prior_assets_without_treating_them_as_orders():
    from aiops_diagnostics.operator import offline_tool

    data = {"top_devices": {"items": [{"device_id": _DEVICE, "device_code": _CODE + "-1", "site_id": _SITE}]}}
    data["order_overlap"] = {
        "items": [{"order_no": _ORDER2, "site_id": _SITE}, {"order_no": _FOREIGN, "site_id": _SITE}]
    }
    snapshot = {"evidence": {offline_tool.NAME: {"data": data}}}
    store = SimpleNamespace(peek=lambda run_id: SimpleNamespace(snapshot=snapshot))
    checked = []
    guard = SimpleNamespace(
        service=SimpleNamespace(context=SimpleNamespace(agent_run_store=store)),
        task=SimpleNamespace(history_runs=["prior"], evidence={}, delivered=set()),
        authorize_order=lambda rt, oid: checked.append(oid),
    )
    turn = SimpleNamespace(
        spec=SimpleNamespace(entry="operator"),
        caller=_operator_scope(site_ids=(_SITE,)),
        runtime=SimpleNamespace(),
        guard=guard,
        inputs={
            "question": f"设备 {_DEVICE}，这笔单 {_ORDER}",
            "observed_orders": [_ORDER2, _FOREIGN],
            "history_messages": [
                {
                    "role": "assistant",
                    "content": f"编码 {_CODE}-1 站点 {_SITE}，卡号 {_CODE}，近似 {_CODE}-19",
                }
            ],
        },
    )
    result = native_turn_projection.turn_inputs(turn)
    assert checked == [_ORDER]
    assert result["question"] == turn.inputs["question"]
    assert (
        result["history_messages"][0]["content"]
        == f"编码 {_CODE}-1 站点 {_SITE}，卡号=REDACTED，近似 REDACTED"
    )

    # 无 MySQL 时，未获历史证据确认的引用仍严格走订单授权。
    checked.clear()
    turn.inputs = {"question": "继续", "observed_orders": [_ORDER]}
    native_turn_projection.turn_inputs(turn)
    assert checked == [_ORDER]


@pytest.mark.parametrize(
    ("observed", "status", "code"),
    [
        (["not an identifier"], 400, "NATIVE_RELAY_ORDER_INVALID"),
        ([f"ORDER-{n}" for n in range(65)], 413, "NATIVE_RELAY_INPUT_LIMIT"),
    ],
)
def test_invalid_observed_orders_rejected_before_lookups(observed, status, code):
    turn = SimpleNamespace(
        inputs={"question": "回顾上轮", "observed_orders": observed},
        spec=SimpleNamespace(entry="operator"),
        caller=_operator_scope(),
        runtime=SimpleNamespace(),
        guard=SimpleNamespace(),
    )
    with pytest.raises(chat_execution.ChatRunUnavailable) as error:
        native_turn_projection.turn_inputs(turn)
    assert (error.value.http_status, error.value.code) == (status, code)


@pytest.mark.parametrize("failure", ["assets", "orders", "limit"])
def test_claim_asset_scope_fails_closed(asset_tables, monkeypatch, failure):
    def unavailable(*_, **kw):
        raise SourceError("test")

    if failure == "assets":
        monkeypatch.setattr(MySQLSource, "_cursor", unavailable)
    monkeypatch.setattr(MySQLSource, "get_orders", unavailable)
    turn = SimpleNamespace(
        spec=SimpleNamespace(entry="operator"),
        caller=_operator_scope(),
        runtime=SimpleNamespace(diagnostic_settings=_mysql_settings()),
        guard=SimpleNamespace(authorize_order=lambda *_: pytest.fail("不应调用 CPMS")),
        inputs={
            "question": _DEVICE,
            "history_messages": [
                {
                    "role": "user",
                    "content": " ".join(str(int(_DEVICE) + i) for i in range(65))
                    if failure == "limit"
                    else "",
                }
            ],
        },
    )
    with pytest.raises(chat_execution.ChatRunUnavailable) as error:
        native_turn_projection.turn_inputs(turn)
    assert (error.value.code, error.value.http_status) == (
        ("NATIVE_RELAY_INPUT_LIMIT", 413) if failure == "limit" else ("OPERATOR_SCOPE_UNAVAILABLE", 503)
    )


def test_operator_relay_settles_authorized_tool_evidence(pair, asset_tables, monkeypatch):
    from aiops_diagnostics.data import offline_source
    from aiops_diagnostics.execution.scoped_agent_runner import SignedRemoteToolExecutor
    from aiops_diagnostics.gateway import native_turn_relay
    from aiops_diagnostics.operator import offline_tool, operator_cpms

    caller = _operator_scope(site_ids=(_SITE, _SITE2))
    service, runtime = pair.edge.operator_cpms, pair.edge.runtime
    monkeypatch.setattr(runtime.diagnostic_settings.mysql, "user", "ro")
    runtime.set_order_authorizer(ScopedOrderAuthorizer(runtime.diagnostic_settings))
    bearer = "edge-only-secret-12345678"
    detail = {"deviceId": _DEVICE, "deviceCode": _CODE, "childDeviceCode": _CODE + "-1"}
    refs = {
        "devices": [(_DEVICE, _SITE), (_DEVICE2, _SITE2)],
        "orders": [(_ORDER, _DEVICE, _SITE), (_ORDER2, _DEVICE2, _SITE2)],
    }

    def get(url, token, tenant, **kwargs):
        assert (token, tenant) == (bearer, caller.effective_tenant_id)
        if "/chSite/page?" in url:
            row = {"id": _SITE, "name": "测试站", "tenantId": tenant}
            return {"code": 0, "data": {"records": [row], "current": 1, "size": 50, "total": 1}}
        if url.endswith("/chSite/" + _SITE):
            return {"code": 0, "data": {"id": _SITE, "tenantId": tenant}}
        order = url.rsplit("/", 1)[1]
        site = {_ORDER: _SITE, _ORDER2: _SITE2}[order]
        row = {"orderNo": order, "tenantId": tenant, "siteId": site, "status": 2, **detail}
        return {"code": 0, "data": {"orderNo": order, "siteId": site, "chOrderInfoModel": row}}

    def read(source, sites, start, end, now, *, device_id):
        assert device_id == "" and sites is None
        return None, {
            "top_devices": {"items": [{"device_id": _DEVICE, "site_id": _SITE}]},
            "open_incident_list": {"items": [{"device_id": _DEVICE2, "site_id": _SITE2}]},
            "order_overlap": {"items": [{"order_no": _ORDER}, {"order_no": _ORDER2}]},
            "summary": {"devices": 2},
            "references": refs,
        }

    monkeypatch.setattr(operator_cpms, "cpms_get", get)
    monkeypatch.setattr(offline_source, "read", read)
    current_checks = []
    require_current = offline_tool.require_current

    def check_current(owner, task, received):
        require_current(owner, task, received)
        current_checks.append(received)

    monkeypatch.setattr(offline_tool, "require_current", check_current)
    received = {}
    execute = SignedRemoteToolExecutor.execute

    def capture(self, name, args, *, context):
        result = execute(self, name, args, context=context)
        received[name] = result
        return result

    monkeypatch.setattr(SignedRemoteToolExecutor, "execute", capture)
    results = []
    calls = iter(
        [
            (offline_tool.NAME, {}),
            ("cpms_site_search", {}),
            ("cpms_order_detail", {"order_no": _ORDER}),
        ]
    )

    def step(**kw):
        assert bearer not in repr(kw["messages"])
        last = kw["messages"][-1]
        if last["role"] == "tool":
            results.append(json.loads(last["content"]))
        else:
            assert _DEVICE in last["content"] and _FOREIGN not in last["content"]
        call = next(calls, None)
        if call:
            tool, args = call
            return ModelTurnResult(content="", tool_calls=(ToolCall(tool, tool, json.dumps(args)),))
        return ModelTurnResult(content="已核对设备和关联订单。")

    pair.center.runtime._native_model_step = step
    binding = chat_execution.select_binding(
        pair.edge.settings, caller, scenario="operator_order_diagnosis", entry="operator"
    )
    scope = caller.scope_fingerprint
    conversations = runtime.conversation_store
    cid = conversations.create(
        scope_fingerprint=scope, business_entry="operator", agent_version_key="agt_00000001#v1"
    )["conversation_id"]

    def ask(question):
        turn_no = conversations.begin_turn(cid, scope, kind="qa", question=question)
        return runtime.start_native_agent_qa(
            caller,
            question,
            binding=binding,
            operator_service=service,
            bearer=bearer,
            authorize=lambda: caller,
            cpms_base_url="https://localhost:9443",
            conversation_turn=(cid, scope, turn_no),
        )

    qa = ask(f"汇总各站离线情况，关注设备 {_DEVICE} 及订单 {_ORDER}，另一个编号 {_FOREIGN}")
    observed = wait_qa(runtime, qa["qa_id"], caller)
    assert observed["status"] == "completed", observed.get("error_code")
    assert [r.get("status") for r in results] == ["found"] * 3, [
        (r.get("tool"), r.get("code"), r.get("message")) for r in results
    ]
    offline, site, order = [r["data"] for r in results]
    assert offline["top_devices"]["items"][0]["device_id"] == _DEVICE
    assert [row["order_no"] for row in offline["order_overlap"]["items"]] == [_ORDER, _ORDER2]
    assert site["records"][0]["id"] == _SITE
    assert {k: order[k] for k in detail} == detail
    assert received[offline_tool.NAME].order_ids == ()
    assert received[offline_tool.NAME].station_ids == (_SITE, _SITE2)
    assert received["cpms_order_detail"].order_ids == (_ORDER,)
    assert received["cpms_site_search"].station_ids == received["cpms_order_detail"].station_ids == (_SITE,)
    assert received[offline_tool.NAME].summary_fields == {"摘要": "设备2"}
    assert received["cpms_site_search"].summary_fields == {"站点数": 1}
    assert received["cpms_order_detail"].summary_fields == {"状态": 2}
    wire_refs = json.loads(json.dumps(refs))
    assert current_checks and all(check == wire_refs for check in current_checks)
    run = runtime.agent_run_store.by_qa(qa["qa_id"])
    assert (
        run.state == "succeeded"
        and run.snapshot["evidence"][offline_tool.NAME]["offline_references"] == wire_refs
    )
    assert bearer not in str(run.snapshot) and run.run_id not in service.tasks

    # 真正从首轮快照生成 observed_orders；核验两站，但不把第二站绑定成本轮订单。
    claims = []
    project = native_turn_projection.turn_inputs

    def project_followup(turn):
        inputs = project(turn)
        claims.append(inputs["observed_orders"])
        return inputs

    monkeypatch.setattr(native_turn_relay, "turn_inputs", project_followup)
    pair.center.runtime._native_model_step = lambda **_: ModelTurnResult(content="已核对上轮记录。")
    followup = wait_qa(runtime, ask("回顾这两个站点的离线记录")["qa_id"], caller)
    assert followup["status"] == "completed", followup.get("error_code")
    assert claims == [(_ORDER, _ORDER2)]

    # 同一份历史引用交给已撤掉第二站的调用方，不能出现在 claim 响应里。
    narrowed = SimpleNamespace(
        spec=SimpleNamespace(entry="operator"),
        caller=_operator_scope(site_ids=(_SITE,)),
        guard=SimpleNamespace(authorize_order=lambda *_: pytest.fail("历史重叠单不走 CPMS 单单绑定")),
        runtime=runtime,
        inputs={"question": "继续", "observed_orders": claims[0]},
    )
    with pytest.raises(chat_execution.ChatRunUnavailable) as error:
        project(narrowed)
    assert (error.value.http_status, error.value.code) == (403, "OPERATOR_SCOPE_CHANGED")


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


@pytest.mark.parametrize("outcome", ["persisted", "ledger_unavailable", "cancelled"])
def test_center_quota_rejects_without_claim_or_model(pair, monkeypatch, outcome):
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
    original_append = QAEventStore.append_many
    before_write = []
    called = threading.Event()

    def observe_append(events, qa_id, rows, **kwargs):
        if not any(
            name == "run_failed" and data.get("error_code") == "TENANT_CONCURRENCY_LIMITED"
            for name, data in rows
        ):
            return original_append(events, qa_id, rows, **kwargs)
        before_write.append(rt.store.get_assistant_question(qa_id, pair.caller.scope_fingerprint)["status"])
        try:
            if outcome == "ledger_unavailable":

                def write_unavailable(*args, **kwargs):
                    raise sqlite3.OperationalError("fixture: ledger write unavailable")

                # append_many 已在同一事务中尝试更新 QA 后才进入此处。
                monkeypatch.setattr(events, "_maybe_expire", write_unavailable)
            if outcome == "cancelled":
                rt.cancel_assistant_qa(pair.caller, qa_id)
            return original_append(events, qa_id, rows, **kwargs)
        finally:
            called.set()

    monkeypatch.setattr(QAEventStore, "append_many", observe_append)
    try:
        qa = rt.start_native_agent_qa(pair.caller, "配额测试", binding=pair.binding)
        result = wait_qa(rt, qa["qa_id"], pair.caller)
        assert called.wait(5)
        assert before_write == ["running"]
        events = QAEventStore(rt.store.path).list_after(qa["qa_id"])
        if outcome == "cancelled":
            assert result["status"] == "cancelled"
            assert [event["event"] for event in events] == ["run_cancelled"]
        else:
            assert result["status"] == "failed" and result["error_code"] == "TENANT_CONCURRENCY_LIMITED"
            if outcome == "persisted":
                (last,) = events
                assert last["event"] == "run_failed" and last["data"]["error"]["retryable"] is True, last
                assert last["data"]["error"]["retry_after_seconds"] >= 1
            else:
                assert not events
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


def test_operator_projection_no_mysql_rejects_revoked_prior_observed_order(monkeypatch):
    from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
    from aiops_diagnostics.gateway import native_turn_projection
    from aiops_diagnostics.operator import offline_tool

    vis_dev, rev_dev = "2990000000000000001", "2990000000000000002"
    vis_ord, rev_ord = "2990000000000000011", "2990000000000000012"
    prior = [
        {
            "top_devices": {
                "items": [
                    {"device_id": vis_dev, "device_code": "EVSE-A1", "site_id": "SITE-A"},
                    {"device_id": rev_dev, "device_code": "EVSE-B1", "site_id": "SITE-B"},
                ]
            },
            "order_overlap": {
                "items": [
                    {"order_no": vis_ord, "device_id": vis_dev, "site_id": "SITE-A"},
                    {"order_no": rev_ord, "device_id": rev_dev, "site_id": "SITE-B"},
                ]
            },
        }
    ]
    monkeypatch.setattr(offline_tool, "prior_data", lambda *_: prior)
    rt = SimpleNamespace(diagnostic_settings=SimpleNamespace(mysql=SimpleNamespace(host="")))
    caller = _operator_scope(site_ids=("SITE-A",))

    def _deny_order(_rt, _oid):
        raise ChatRunUnavailable("ORDER_NOT_VISIBLE", "不可见", http_status=404)

    guard = SimpleNamespace(service=object(), task=object(), authorize_order=_deny_order)

    revoked_turn = SimpleNamespace(
        spec=SimpleNamespace(entry="operator"),
        caller=caller,
        guard=guard,
        runtime=rt,
        inputs={"question": "继续核对", "observed_orders": [rev_ord]},
    )
    with pytest.raises(ChatRunUnavailable) as exc:
        native_turn_projection.turn_inputs(revoked_turn)
    assert (exc.value.http_status, exc.value.code) == (403, "OPERATOR_SCOPE_CHANGED")

    ok_turn = SimpleNamespace(
        spec=SimpleNamespace(entry="operator"),
        caller=caller,
        guard=guard,
        runtime=rt,
        inputs={"question": f"对比设备 {vis_dev} 和 {rev_dev}", "observed_orders": [vis_ord]},
    )
    projected = native_turn_projection.turn_inputs(ok_turn)
    assert vis_dev in projected["question"] and rev_dev not in projected["question"]


def test_operator_projection_empty_site_scope_masks_alphanumeric_assets_in_history():
    from aiops_diagnostics.gateway import native_turn_projection

    caller = _operator_scope(site_ids=())
    gun = _CODE + "-1"
    turn = SimpleNamespace(
        spec=SimpleNamespace(entry="operator"),
        caller=caller,
        guard=SimpleNamespace(authorize_order=lambda *_: pytest.fail("空站点范围不应触发订单授权")),
        runtime=SimpleNamespace(diagnostic_settings=SimpleNamespace(mysql=SimpleNamespace(host="127.0.0.1"))),
        inputs={
            "question": f"查询 {gun}",
            "history_messages": [{"role": "assistant", "content": f"站点 {_SITE} 枪号 {gun}"}],
        },
    )
    projected = native_turn_projection.turn_inputs(turn)
    assert projected["question"] == "查询 REDACTED"
    assert projected["history_messages"] == [{"role": "assistant", "content": "站点 REDACTED 枪号 REDACTED"}]


def test_redact_relay_text_redacts_non_phone_labeled_pii_even_when_phone_preserved():
    from aiops_diagnostics.gateway.native_turn_projection import redact_relay_text

    result = redact_relay_text(
        "客服电话 13800138111，卡号 13800138111，VIN 13800138111",
        set(),
        preserve_phones=("13800138111",),
    )
    assert "电话 13800138111" in result
    assert "卡号=REDACTED" in result
    assert "VIN=REDACTED" in result


def test_operator_projection_default_empty_mysql_credentials_falls_back_to_cpms():
    checked = []
    turn = SimpleNamespace(
        spec=SimpleNamespace(entry="operator"),
        caller=_operator_scope(site_ids=(_SITE,)),
        runtime=SimpleNamespace(diagnostic_settings=Settings()),
        guard=SimpleNamespace(authorize_order=lambda _rt, oid: checked.append(oid)),
        inputs={"question": f"请查订单:{_ORDER}."},
    )
    projected = native_turn_projection.turn_inputs(turn)
    assert checked == [_ORDER]
    assert projected["question"] == f"请查订单:{_ORDER}."


def test_redact_relay_text_preserves_authorized_ids_adjacent_to_colon_and_period():
    from aiops_diagnostics.gateway.native_turn_projection import redact_relay_text

    text = f"订单:{_ORDER}，另一处 {_ORDER}.，含标点单号:ORD-2026.10:01.，卡号:{_ORDER}，近似:{_ORDER}-9."
    result = redact_relay_text(text, {_ORDER, "ORD-2026.10:01"}, masked={f"{_ORDER}-9"})
    assert result == (
        f"订单:{_ORDER}，另一处 {_ORDER}.，含标点单号:ORD-2026.10:01.，卡号=REDACTED，近似:REDACTED."
    )


def _assert_utc_at(event):
    at = event["at"]
    assert "T" in at and at.endswith("+00:00") and datetime.fromisoformat(at).isoformat() == at


@pytest.mark.parametrize("ending,trace_locked", [("failed", False), ("cancelled", False), ("failed", True)])
def test_relay_records_measured_steps_and_terminal_trace(tmp_path, ending, trace_locked, monkeypatch):
    from aiops_diagnostics.execution.agent_runs import AgentRunStore
    from aiops_diagnostics.gateway.native_turn_relay import EdgeTurn

    caller = _consumer_scope()
    store = AgentRunStore(tmp_path / "runs.db")
    run = store.issue_native(
        scope=caller,
        order_no="",
        environment="env-a",
        app_id="app",
        agent_id="agent",
        expected_agent_version="a" * 64,
        gateway_version="1",
    )
    turn = EdgeTurn(
        SimpleNamespace(agent_run_store=store),
        run,
        SimpleNamespace(entry="consumer", fingerprint=lambda: run.expected_agent_version),
        caller,
        Mock(task=None),
        {"qa_id": "qa_relay"},
        events=Mock(),
        cancelled=None,
        verifier=None,
        secrets=(),
    )
    turn.claimed = True
    events = [("run_started", {"elapsed_ms": None, "duration_ms": 10})]
    for timing in (
        {"duration_ms": 13.8},
        {},
        {"duration_ms": True},
        {"duration_ms": -1},
        {"duration_ms": float("nan"), "elapsed_ms": float("inf")},
    ):
        events.append(
            ("step_finished", {"node_code": "support", "status": "succeeded", "elapsed_ms": 50, **timing})
        )
    turn.callback("events", {"events": events})
    turn.events.has_terminal_event.return_value = False
    if trace_locked:
        monkeypatch.setattr(store, "record_trace", Mock(side_effect=sqlite3.OperationalError("locked")))
    code = "RELAY_" + "X" * 64
    turn.settle(
        {
            "ref": turn.ref.model_dump(),
            "result": dict(
                status=ending,
                error_code=code,
                elapsed_ms=-5 if trace_locked else 52,
                answer=None,
                raw_answer="",
                iterations=1,
                tool_calls_made=0,
            ),
        }
    )
    saved = store.get(run.run_id)
    assert saved.state == ("revoked" if ending == "cancelled" else "failed")
    assert turn.events.append.call_args.args[1] == (
        "run_cancelled" if ending == "cancelled" else "run_failed"
    )
    if trace_locked:
        store.record_trace.assert_called_once()
        assert len(saved.trace) == len(events)
        return
    issued, measured, missing, boolean, negative, nonfinite, terminal = saved.trace
    for event in saved.trace:
        _assert_utc_at(event)
        assert set(event) <= {"phase", "status", "at", "elapsed_ms", "duration_ms", "tool", "detail"}
    assert (issued["phase"], issued["elapsed_ms"]) == ("issued", 0)
    assert all("duration_ms" not in event for event in (issued, missing, boolean, nonfinite, terminal))
    assert (measured["phase"], measured["elapsed_ms"], measured["duration_ms"]) == ("tool", 50, 13)
    assert negative["duration_ms"] == 0
    assert nonfinite["elapsed_ms"] == 0
    assert (terminal["phase"], terminal["status"], terminal["elapsed_ms"]) == (ending, ending, 52)
    if ending == "failed":
        assert terminal["detail"] == code[:64]
    else:
        assert "detail" not in terminal


def test_relay_completed_settlement_clamps_elapsed_and_survives_trace_lock(tmp_path, monkeypatch):
    from aiops_diagnostics.execution.agent_runs import AgentRunStore
    from aiops_diagnostics.gateway.native_turn_relay import EdgeTurn

    caller = _consumer_scope()
    store = AgentRunStore(tmp_path / "runs-complete.db")
    run = store.issue_native(
        scope=caller,
        order_no="",
        environment="env-a",
        app_id="app",
        agent_id="agent",
        expected_agent_version="a" * 64,
        gateway_version="1",
    )
    events = Mock()
    turn = EdgeTurn(
        SimpleNamespace(agent_run_store=store),
        run,
        SimpleNamespace(entry="consumer", fingerprint=lambda: run.expected_agent_version),
        caller,
        Mock(task=None, authorize_evidence=lambda *a, **k: None),
        {"qa_id": "qa_relay_ok", "language": "zh"},
        events=events,
        cancelled=None,
        verifier=None,
        secrets=(),
    )
    turn.check = lambda: None
    turn.claimed = True
    turn.evidence_check = {"context": {"evidence": {}, "calls": []}, "orders": [], "knowledge": False}
    monkeypatch.setattr(store, "record_trace", Mock(side_effect=sqlite3.OperationalError("locked")))
    turn.callback("events", {"events": [("run_started", {"elapsed_ms": -3})]})
    answer = {"blocks": [{"kind": "text", "text": "ok"}]}
    turn.settle(
        {
            "ref": turn.ref.model_dump(),
            "result": dict(
                status="completed",
                answer=answer,
                raw_answer="ok",
                elapsed_ms=-9,
                iterations=1,
                tool_calls_made=0,
            ),
            "closing": [("message_done", {"result": answer})],
        }
    )
    assert store.get(run.run_id).state == "succeeded"
    events.append_many.assert_called_once()
    completed_event = store.record_trace.call_args_list[-1].args[1]
    assert completed_event["phase"] == "completed"
    assert completed_event["elapsed_ms"] == 0
    _assert_utc_at(completed_event)


def test_relay_failed_settlement_does_not_mark_revoked_run_as_failed(tmp_path):
    from aiops_diagnostics.execution.agent_runs import AgentRunStore
    from aiops_diagnostics.gateway.native_turn_relay import EdgeTurn

    caller = _consumer_scope()
    store = AgentRunStore(tmp_path / "runs-revoked.db")
    run = store.issue_native(
        scope=caller,
        order_no="",
        environment="env-a",
        app_id="app",
        agent_id="agent",
        expected_agent_version="a" * 64,
        gateway_version="1",
    )
    assert store.revoke(run.run_id, "cancelled_by_caller")
    turn = EdgeTurn(
        SimpleNamespace(agent_run_store=store),
        run,
        SimpleNamespace(entry="consumer", fingerprint=lambda: run.expected_agent_version),
        caller,
        Mock(task=None),
        {"qa_id": "qa_revoked"},
        events=Mock(has_terminal_event=Mock(return_value=True)),
        cancelled=None,
        verifier=None,
        secrets=(),
    )
    turn.claimed = True
    turn.settle(
        {
            "ref": turn.ref.model_dump(),
            "result": dict(
                status="failed",
                error_code="REMOTE_TOOL_UNAVAILABLE",
                elapsed_ms=88,
                answer=None,
                raw_answer="",
                iterations=1,
                tool_calls_made=1,
            ),
        }
    )
    saved = store.get(run.run_id)
    assert saved.state == "revoked"
    assert saved.trace[-1]["phase"] == "cancelled"
    assert "detail" not in saved.trace[-1]
    assert not any(e.get("phase") == "failed" for e in saved.trace)


def test_relay_settle_persists_inherited_conversation_dependencies():
    from aiops_diagnostics.execution.scoped_agent_runner import RunnerResult
    from aiops_diagnostics.gateway.native_turn_relay import EdgeTurn

    captured = {}

    class Store:
        def complete(self, run_id, *, snapshot, actual_node_id, node_build):
            captured["snapshot"] = snapshot
            return True

        def complete_loop(self, run_id, *, observed_agent_version, actual_node_id):
            return ("completed", None)

        def record_trace(self, run_id, entry):
            return None

    def authorize_evidence(runtime, ctx, *, referenced_orders, used_knowledge):
        captured["authorized"] = (list(referenced_orders), bool(used_knowledge))

    run_id = "run_" + "a" * 43
    spec_fp = "c" * 64
    turn = EdgeTurn(
        SimpleNamespace(agent_run_store=Store()),
        SimpleNamespace(run_id=run_id, environment="env-a"),
        SimpleNamespace(entry="consumer", allowed_tools=(), fingerprint=lambda: spec_fp),
        SimpleNamespace(effective_tenant_id="TENANT-A", scope_fingerprint="b" * 64),
        SimpleNamespace(authorize_evidence=authorize_evidence),
        {
            "qa_id": "qa_relay_1",
            "language": "zh",
            "conversation_context": {
                "selected_order": "ORDER-INHERITED-1",
                "history": [{"order_ids": ["ORDER-INHERITED-2"], "used_knowledge": True}],
            },
        },
        events=None,
        cancelled=None,
        verifier=None,
        secrets=(),
    )
    turn.check = lambda: None
    turn.claimed = True
    turn.evidence_check = {
        "context": {"evidence": {}, "calls": []},
        "orders": [],
        "knowledge": False,
    }
    answer_payload = {"blocks": [{"kind": "text", "text": "根据上一轮信息整理。"}]}
    result = RunnerResult(
        status="completed",
        answer=answer_payload,
        raw_answer="根据上一轮信息整理。",
        tool_calls_made=0,
        iterations=1,
        evidence={},
        tool_records=(),
    )
    from dataclasses import asdict

    turn.settle(
        {
            "ref": turn.ref.model_dump(),
            "result": asdict(result),
            "closing": [("message_done", {"result": answer_payload})],
        }
    )
    assert captured["authorized"] == (["ORDER-INHERITED-1", "ORDER-INHERITED-2"], True)
    assert captured["snapshot"]["referenced_orders"] == ["ORDER-INHERITED-1", "ORDER-INHERITED-2"]
    assert captured["snapshot"]["used_knowledge"] is True
