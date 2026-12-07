"""管家 API 工具：真 Gateway/存储/HTTP，合成身份、CPMS及派发节点。"""

import json
import re
import threading
import time
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from execution.test_app_runtime_dify_entry import dify_chat
from execution.test_m2_close_contract import NODE_A_TOKEN, _write_config
from execution.test_m3_gateway_exec_config import _write_manifest

from aiops_diagnostics.conversation.faq import PlatformIdentityResolver, PlatformRoleRecord
from aiops_diagnostics.dify.dify_app_registry import DifyAppBinding
from aiops_diagnostics.execution import chat_execution, node_publication
from aiops_diagnostics.identity.scope_context import DataScope, ScopeContext, SubjectRecord
from aiops_diagnostics.operator import operator_cpms, operator_tools
from aiops_diagnostics.publication.agent_lifecycle import AgentConfig, AgentManager, AgentStore

HEADERS = {"Authorization": "Bearer operator-private", "X-Business-Entry": "operator"}
APP = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
ORDER = "ORDER-1001"


def scope(site="SITE-1", user="OPERATOR-A", tenant="TENANT-A"):
    subject = SubjectRecord(b_user_id=user, c_user_id="C-" + user, tenant_id=tenant, user_type="5")
    return ScopeContext.build(
        caller=subject,
        subject=subject,
        delegated=False,
        effective_tenant_id=tenant,
        data_scope=DataScope(type="organ", site_ids=(site,)),
        roles=frozenset({"ROLE_OPERATOR"}),
        permissions=frozenset({"aiops:diagnoses:write", "aiops:orders:read"}),
    )


class Resolver:
    current = None
    hook = None

    def resolve(self, token, **kwargs):
        if token != "operator-private":
            from aiops_diagnostics.identity.caller_auth import CallerAuthError

            raise CallerAuthError("invalid", code="caller_auth.invalid")
        if self.hook:
            self.hook()
        return self.current


class Directory:
    def roles_for_b_user(self, user, tenant):
        return (PlatformRoleRecord(user, "C-" + user, tenant, "admin"),)

    def roles_for_c_user(self, user, tenant):
        return (PlatformRoleRecord("OPERATOR-A", user, tenant, "admin"),)


@contextmanager
def environment(tmp_path, monkeypatch):
    from aiops_diagnostics.operator import operator_answer_review

    monkeypatch.setattr(
        operator_answer_review,
        "review",
        lambda *args, **kwargs: {"verdict": "allow", "version": "synthetic"},
    )
    state = {
        "calls": [],
        "tsdata_calls": [],
        "site": "SITE-1",
        "tenant": "TENANT-A",
        "hook": None,
        "order": ORDER,
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802
            state["calls"].append((self.path, self.headers.get("Authorization")))
            # `state["order"]`：断言「查的是**哪一张**单」时用，默认就是 ORDER。
            row = {
                "orderNo": state["order"],
                "tenantId": state["tenant"],
                "siteId": state["site"],
                "status": 2,
                "stoppedReasonContent": "Communication interrupted",
                "deviceCode": state.get("device_code", "PILE-1"),
                "childDeviceCode": state.get("child_device_code", "PILE-1-1"),
                "createdTime": state.get("created_time", "2026-11-05 14:25:00"),
                "stopTime": state.get("stop_time", "2026-11-05 14:32:00"),
                "electricity": 4.5598,
                "time": 3,
                "electricityFee": "13.68",
                "serviceFee": "13.68",
                "totalAmount": "27.36",
                "payAmount": "0.00",
                "gunPower": 23,
                "phone": "PRIVATE-PHONE",
            }
            if self.path == "/shopuser/getShops?userId=OPERATOR-A":
                if state.get("upms_error"):
                    self.send_error(503)
                    return
                data = state["shops"]
            elif self.path.startswith("/chOrderInfo/getOrderUserPage?"):
                assert self.headers.get("user-id") == "USER-A"
                rows = [] if state.get("empty_orders") else [row]
                data = {"records": rows, "total": len(rows), "size": 50, "current": 1}
            elif self.path.startswith("/chFeeTemplateRecord/"):
                data = {
                    "orderNo": state["order"],
                    "tenantId": state["tenant"],
                    "feeTemplate": {
                        "billingMode": 2,
                        "type": 0,
                        "feeTemplateItems": [
                            {"startTime": "00:00", "endTime": "23:59", "price": "3", "feePrice": "3"}
                        ],
                    },
                    "periodFeeDetail": [],
                    "contact": "PRIVATE-PHONE",
                }
            elif self.path == "/chOrderInfo/" + state["order"]:
                data = {
                    **row,
                    "discountDetails": '{"serviceDiscount":8}',
                    "reduceBalance": 0,
                    "insuranceAmount": 0,
                }
            elif "/getChargingMonitor/" in self.path:
                data = {
                    "records": state.get("monitor_rows", []),
                    "total": len(state.get("monitor_rows", [])),
                    "size": 50,
                    "current": 1,
                }
            elif self.path.startswith("/chSite/") and not self.path.startswith("/chSite/page?"):
                data = {
                    "id": state["site"],
                    "tenantId": state.get("site_tenant", state["tenant"]),
                    "name": "天河测试站",
                }
            elif self.path.startswith("/chSite/page?"):
                from urllib.parse import parse_qs, urlsplit

                params = parse_qs(urlsplit(self.path).query)
                assert self.headers.get("tenant-id") == state["tenant"]
                site_rows = [
                    {
                        "id": state["site"],
                        "tenantId": state.get("site_tenant", state["tenant"]),
                        "name": "天河测试站",
                        "address": state.get("site_address", "广州市天河区测试路"),
                        "contactPhone": "PRIVATE-PHONE",
                    }
                ]
                if not state.get("site_ignore_filter"):
                    site_rows = [
                        row
                        for row in site_rows
                        if params.get("address", [""])[0] in row["address"]
                        and params.get("name", [""])[0] in row["name"]
                    ]
                data = {
                    "records": site_rows,
                    "total": len(site_rows),
                    "size": 50,
                    "current": int(params["current"][0]),
                }
            else:
                data = {"orderNo": state["order"], "siteId": state["site"], "chOrderInfoModel": row}
            if state["hook"]:
                state["hook"]()
            body = json.dumps({"code": 0, "data": data}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):  # noqa: N802
            status = 200
            envelope = None
            if self.path == "/tdadmin/data/query" and not state.get("tsdata_error"):
                length = int(self.headers.get("Content-Length") or 0)
                request = json.loads(self.rfile.read(length) or b"{}")
                state["tsdata_calls"].append(request)
                missing = set(state.get("tsdata_missing_columns", ()))
                bad = next((col for col in (request.get("fields") or ()) if col in missing), None)
                if bad is not None:
                    envelope = {"code": 500, "message": f"TDengine error: Invalid column name: {bad}"}
                elif state.get("tsdata_envelope_error"):
                    envelope = {"code": 500, "message": state["tsdata_envelope_error"]}
                else:
                    rows = state.get("tsdata_rows", [])
                    data = {
                        "count": state.get("tsdata_count", len(rows)),
                        "current": 1,
                        "size": request.get("pageSize", 64),
                        "pages": 1,
                        "records": rows,
                    }
                    envelope = {"code": 0, "data": data}
            elif self.path == "/tdadmin/data/query":
                status = 500
            else:
                status = 404
            body = json.dumps(envelope).encode() if status == 200 else b"{}"
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as f:
            settings = f["settings"]
            settings.chat_execution_bindings_file = ""
            settings.chat_route_bindings_file = str(f["db"])
            config = _write_config(tmp_path)
            manifest = _write_manifest(tmp_path)
            raw = json.loads(manifest.read_text())
            raw["schema"] = "operator-exec-config/1"
            # 每个工具的 schema 来自声明：参数集合**恰好等于**声明登记的那几个。
            raw["tools"] = [
                {
                    "name": name,
                    "description": "d",
                    "input_schema": operator_tools.tool(name).input_schema(),
                }
                for name in operator_cpms.TOOL_NAMES
            ]
            manifest.write_text(json.dumps(raw))
            target = node_publication.NodeTarget(
                APP,
                "TENANT-A",
                "env-a",
                str(config),
                str(manifest),
                entry="operator",
                cpms_base_url=f"http://127.0.0.1:{server.server_port}",
                proxy_base_url=f["gateway_base"],
            )
            target_file = tmp_path / "node-targets.json"
            target_file.write_text(
                json.dumps({"schema": "aiops-node-targets/1", "targets": [target.__dict__]})
            )
            target_file.chmod(0o600)
            settings.chat_node_targets_file = str(target_file)
            settings.operator_tsdata_url = f"http://127.0.0.1:{server.server_port}"
            ctx = f["app"].state.gateway
            resolver = Resolver()
            resolver.current = scope()
            ctx.caller_resolver = resolver
            from aiops_diagnostics.identity.query_scope import resolve_query_scope

            ctx.runtime._trial_operator_scope = SimpleNamespace(
                site_scope_by_b_user_id=lambda *_: resolve_query_scope(resolver.current)
            )
            ctx.platform_resolver = PlatformIdentityResolver(Directory())
            manager = AgentManager(AgentStore(f["db"]))
            admin = SimpleNamespace(effective_tenant_id="TENANT-A", roles={"ROLE_PLATFORM_ADMIN"})
            agent = manager.create(
                admin,
                name="operator-node",
                description="test",
                config=AgentConfig(
                    agent_type="operations",
                    prompt="baseline",
                    knowledge_base_ids=(),
                    model="aiops-api",
                    output_contract="diagnosis-v1",
                ),
            )
            manager.publish(admin, agent.agent_id, expected_revision=agent.revision)
            ctx.agent_manager = manager
            binding = DifyAppBinding("TENANT-A", "operator", APP, "operator-node")
            ctx.runtime.dify_app_registry.put(binding)
            candidate = {
                "prompt": "SOP_ONE",
                "enabled": [
                    t.name for t in operator_tools.tools() if "operator_conversation" not in t.applies_to
                ],
            }  # 管家专属会话工具不勾进订单诊断清单。
            monkeypatch.setattr(
                node_publication,
                "DifyDslClient",
                lambda _: SimpleNamespace(
                    tool_provider_ids=lambda: {"cpms-node": "provider-id"},
                    export_dsl=lambda: json.dumps(
                        {
                            "app": {"mode": "agent-chat"},
                            "model_config": {
                                "pre_prompt": candidate["prompt"],
                                "agent_mode": {
                                    "tools": [
                                        {
                                            "tool_name": name,
                                            "provider_id": "provider-id",
                                            "provider_type": "api",
                                            "enabled": name in candidate["enabled"],
                                        }
                                        for name in operator_cpms.TOOL_NAMES
                                    ]
                                },
                            },
                        }
                    ),
                ),
            )
            source = SimpleNamespace(workspace_id="workspace")

            def publish(revision):
                outcome = node_publication.publish(manager, admin, binding, source, target)
                node_publication.advance(ctx, outcome, binding, target, revision)
                return chat_execution.select_binding(
                    settings, resolver.current, scenario=operator_cpms.SCENARIO, entry="operator"
                )

            # 真正的原生循环、CPMS 和放行守卫；仅替换模型传输。
            from execution.test_scoped_agent_runner import _provider

            from aiops_diagnostics.common.model_request import ModelTurnResult, ToolCall

            ctx.runtime._native_model_transport = lambda _spec: (_provider(), "fixture")

            def model_step(*, messages, tools, **kwargs):
                if messages[-1]["role"] != "tool" and state["order"] in str(messages[-1]):
                    allowed = {t["function"]["name"] for t in tools or []}
                    calls = tuple(
                        ToolCall(name, name, json.dumps({"order_no": state["order"]}))
                        for name in ORDER_TOOLS
                        if name in allowed
                    )
                    if calls:
                        return ModelTurnResult(content="", tool_calls=calls, finish_reason="tool_calls")
                return ModelTurnResult(content="请结合本轮充电记录核对。", finish_reason="stop")

            ctx.runtime._native_model_step = model_step
            route = publish(0)
            yield {
                **f,
                "ctx": ctx,
                "state": state,
                "resolver": resolver,
                "target": target,
                "candidate": candidate,
                "route": route,
                "binding": binding,
                "manager": manager,
                "admin": admin,
                "source": source,
                "publish": publish,
                "manifest": manifest,
            }
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def operator(tmp_path, monkeypatch):
    with environment(tmp_path, monkeypatch) as f:
        yield f


def request(client):
    return client.post(
        "/v1/assistant/questions",
        headers=HEADERS,
        json={"question": "请检查这张订单为什么中断", "order_no": ORDER},
    )


#: 合成节点声明的工具契约版本。真实节点从 `CpmsReadTool` 侧的常量发出同一个值。
CONTRACT = {"X-AI-Ops-Tool-Contract": operator_cpms.TOOL_CONTRACT}
#: 订单诊断用的两个工具。`TOOL_NAMES` 现在是全量声明，站点工具属于无订单回合。
ORDER_TOOLS = ("cpms_order_detail", "cpms_charging_samples")


def node(f, run_id, *, tools=ORDER_TOOLS, before_complete=None, answer=None, contract=True):
    client = f["client"]
    head = {"Authorization": "Bearer " + NODE_A_TOKEN}
    publication = client.post("/v1/internal/charging-status/execution-config/" + run_id, headers=head)
    assert publication.status_code == 200, publication.text
    head["X-AI-Ops-Exec-Config"] = publication.json()["sha256"]
    if contract:
        head.update(CONTRACT)
    for tool in tools:
        path = f"/v1/internal/operator-runs/{run_id}/tools/{tool}"
        expected_contract = (
            operator_cpms.OBJECT_CONTRACT
            if operator_tools.tool(tool).kind == "object"
            else operator_cpms.TOOL_CONTRACT
        )
        tool_head = {**head, "X-AI-Ops-Tool-Contract": expected_contract} if contract else head
        response = client.post(
            path + "/authorization",
            headers=tool_head,
            json={"arguments": {"order_no": f["state"]["order"]}},
        )
        if not contract:
            # 旧节点不声明契约：挡在领授权这一步，而不是等完成回调里缺字段。
            assert response.status_code == 403, response.text
            assert response.json()["error"]["code"] == "OPERATOR_TOOL_CONTRACT_OUTDATED"
            return response
        assert response.status_code == 200, response.text
        grant = response.json()
        assert grant["site_ids"] == ["SITE-1"]
        assert grant["contract"] == expected_contract
        assert grant["inputs"] == operator_cpms.tool_inputs(
            tool, operator_cpms.run_values(tool, f["state"]["order"])
        )
        request = grant["request"]
        assert request == operator_cpms.tool_request(
            tool, operator_cpms.run_values(tool, f["state"]["order"])
        )
        url = grant["base_url"] + request["path"]
        if request["query"]:
            url += "?" + request["query"]
        response = client.get(url, headers={"Authorization": "Bearer " + grant["bearer"]})
        assert response.status_code == 200, response.text
        assert "PRIVATE-PHONE" not in response.text
        if operator_tools.tool(tool).kind == "object":
            # object 工具的节点证据 = 响应 `value` 经声明形状逐字投影。
            evidence = {
                "tool": tool,
                "inputs": grant["inputs"],
                "source": operator_tools.tool(tool).source,
                "observed_at": datetime.now(UTC).isoformat(),
                "data": response.json()["data"]["value"],
            }
        else:
            evidence = operator_cpms.project_evidence(response.json(), f["state"]["order"], tool)
            assert set(evidence) == {"tool", "order_no", "source", "observed_at", "data"}
            evidence.pop("order_no")
            evidence["inputs"] = grant["inputs"]
        response = client.post(
            path + "/evidence",
            headers=tool_head,
            json={"authorization_id": grant["authorization_id"], "evidence": evidence},
        )
        assert response.status_code == 200, response.text
    if before_complete:
        before_complete()
    if answer is None:
        answer = {
            "reply": "本轮记录："
            + str(
                f["ctx"]
                .operator_cpms.tasks[run_id]
                .evidence["cpms_order_detail"]["data"]
                .get("stoppedReasonContent")
                or "未提供停止原因"
            )
            + "。请结合现场情况核对。",
            "evidence_tools": list(tools),
        }
    return client.post(
        f"/v1/internal/operator-runs/{run_id}/completions",
        headers=head,
        json={
            "status": "completed",
            "answer": answer["reply"]
            if isinstance(answer, dict) and set(answer) == {"reply", "evidence_tools"}
            else json.dumps(answer, ensure_ascii=False),
        },
    )


def drive_native(f, script):
    """用生成器扮演模型：yield (工具名, 参数)，收取真实工具返回，return 最终回答。"""
    from aiops_diagnostics.common.model_request import ModelTurnResult, ToolCall

    local = threading.local()

    def step(*, messages, **kwargs):
        try:
            if messages[-1]["role"] == "user":
                local.script = script(messages.copy())
                local.index = 0
                call = next(local.script)
            else:
                call = local.script.send(json.loads(messages[-1]["content"]))
            name, args = call
            local.index += 1
            return ModelTurnResult(
                content="",
                tool_calls=(ToolCall(str(local.index), name, json.dumps(args, ensure_ascii=False)),),
                finish_reason="tool_calls",
            )
        except StopIteration as done:
            return ModelTurnResult(content=done.value, finish_reason="stop")
        except AssertionError as exc:
            f["model_assertion"] = exc
            raise

    f["ctx"].runtime._native_model_step = step


def use_tools(f, *names, answer="已核对本轮证据。", after=None):
    def model(messages):
        for name in names:
            result = yield name, {"order_no": f["state"]["order"]}
            assert result["status"] == "found", result
        if after:
            after()
        return answer

    drive_native(f, model)


def terminal(f, qa):
    for _ in range(200):
        response = f["client"].get("/v1/assistant/questions/" + qa, headers=HEADERS)
        if response.status_code != 200 or response.json()["status"] not in {"queued", "running"}:
            if error := f.pop("model_assertion", None):
                raise error
            return response
        time.sleep(0.01)
    raise AssertionError("no terminal")


def use_caller_scope_directory(f, monkeypatch):
    from aiops_diagnostics.common.config import Settings, UpmsSettings
    from aiops_diagnostics.identity import third_session_auth
    from aiops_diagnostics.identity.query_scope import static_site_mapper

    runtime = f["ctx"].runtime
    runtime._trial_operator_scope = None
    runtime.diagnostic_settings = Settings(upms=UpmsSettings(base_url=f["target"].cpms_base_url))
    f["state"]["shops"] = ["SHOP-A"]
    mapper = static_site_mapper(sites_by_shop={"SHOP-A": ("SITE-1",)})
    monkeypatch.setattr(third_session_auth, "mysql_site_mapper", lambda _: nullcontext(mapper))
    return f["ctx"].operator_cpms


def test_caller_bearer_refreshes_operator_scope_at_each_read(operator, monkeypatch):
    f = operator
    monkeypatch.setattr(operator_cpms.SnailDispatcher, "dispatch", lambda _, cfg, run: node(f, run))
    qa = request(f["client"]).json()["qa_id"]
    assert terminal(f, qa).json()["status"] == "completed"

    service = use_caller_scope_directory(f, monkeypatch)
    caller = f["resolver"].current
    token = "operator-private"
    refreshed = service.refresh_scope(caller, bearer=token)
    assert refreshed.data_scope.site_ids == ("SITE-1",)
    assert refreshed.scope_fingerprint == caller.scope_fingerprint
    for read in (
        lambda: service.progress(caller, qa, bearer=token),
        lambda: service.authorize_readback(caller, qa, token),
        lambda: service.verify_live_stream_access(caller, qa, token),
    ):
        f["state"]["calls"].clear()
        read()
        shops = [auth for path, auth in f["state"]["calls"] if path == "/shopuser/getShops?userId=OPERATOR-A"]
        assert shops and all(auth == "Bearer " + token for auth in shops)

    f["state"]["shops"] = []
    assert service.progress(caller, qa, bearer=token) is None
    with pytest.raises(operator_cpms.OperatorRefused, match="^OPERATOR_SCOPE_CHANGED$"):
        service.verify_live_stream_access(caller, qa, token)


def test_missing_or_unsafe_scope_bearer_makes_no_request(operator, monkeypatch):
    service = use_caller_scope_directory(operator, monkeypatch)
    for bearer in (
        "",
        "aops_internal",
        "invalid\r\nheader",
        "token\r\n",
        " token",
        "token ",
        "token\t",
        "token\x0b",
        "token\u00a0",
        "tokené",
    ):
        with pytest.raises(operator_cpms.OperatorRefused, match="^OPERATOR_SITE_SCOPE_REQUIRED$"):
            service.refresh_scope(scope(), bearer=bearer)
    assert not operator["state"]["calls"]


def test_http_operator_qa_and_poll_work_without_inside_token(operator, monkeypatch):
    """端到端 HTTP 路由验证：_trial_operator_scope=None 时 POST/GET/cancel 透传个人 Bearer。"""
    f = operator
    use_caller_scope_directory(f, monkeypatch)
    monkeypatch.setattr(operator_cpms.SnailDispatcher, "dispatch", lambda _, cfg, run: node(f, run))

    headers = {"Authorization": "Bearer operator-private", "X-Business-Entry": "operator"}
    order_no = f["state"]["order"]
    started = f["client"].post(
        "/v1/assistant/questions",
        headers=headers,
        json={"question": f"请分析订单 {order_no} 的异常原因", "order_no": order_no},
    )
    assert started.status_code == 202, started.text
    qa_id = started.json()["qa_id"]

    polled = None
    for _ in range(40):
        polled = f["client"].get(f"/v1/assistant/questions/{qa_id}", headers=headers)
        assert polled.status_code == 200, polled.text
        if polled.json()["status"] in {"completed", "failed", "expired", "cancelled"}:
            break
        time.sleep(0.05)
    assert polled is not None and polled.json()["status"] == "completed", polled.text
    shops = [auth for path, auth in f["state"]["calls"] if path == "/shopuser/getShops?userId=OPERATOR-A"]
    assert shops and all(auth == "Bearer operator-private" for auth in shops)

    cancelled = f["client"].post(f"/v1/assistant/questions/{qa_id}/cancel", headers=headers)
    assert cancelled.status_code == 200, cancelled.text


def test_caller_scope_upms_error_fails_closed(operator, monkeypatch):
    service = use_caller_scope_directory(operator, monkeypatch)
    operator["state"]["upms_error"] = True
    with pytest.raises(operator_cpms.OperatorRefused, match="^OPERATOR_SCOPE_UNAVAILABLE$"):
        service.refresh_scope(scope(), bearer="operator-private")
    assert operator["state"]["calls"] == [("/shopuser/getShops?userId=OPERATOR-A", "Bearer operator-private")]


def test_operator_dispatch_waits_for_a_valid_run_after_the_old_timeout(operator, monkeypatch):
    from aiops_diagnostics.execution import agent_runs

    def platform(spec, **kwargs):
        # 模拟82秒完成：旧75秒运输期限会在回调之前退出，测试无需真的等待。
        if spec.timeout < 82:
            raise agent_runs.AgentRunDispatchError("agent platform unavailable")
        payload = json.loads(spec.body)
        assert 82 <= spec.timeout <= agent_runs.RUN_TTL_SECONDS
        assert payload["timeout"] == 60  # 既有平台字段不变；当前Snail内部固定等300秒。
        assert node(operator, payload["sid"]).status_code == 200
        return {"content": ""}

    monkeypatch.setattr(agent_runs, "request_json", platform)
    response = request(operator["client"])
    assert response.status_code == 202
    final = terminal(operator, response.json()["qa_id"])
    assert final.json()["status"] == "completed", final.text


def test_dispatch_refuses_an_expired_deadline_before_platform_access(monkeypatch):
    from datetime import UTC, datetime, timedelta

    from aiops_diagnostics.execution import agent_runs

    called = []
    monkeypatch.setattr(agent_runs, "request_json", lambda *a, **kw: called.append(True))
    dispatcher = agent_runs.SnailDispatcher()
    dispatcher.deadline_at = datetime.now(UTC) - timedelta(seconds=1)
    with pytest.raises(agent_runs.AgentRunDispatchError):
        dispatcher.dispatch(None, "run-expired")
    assert called == []


def test_operator_runs_two_cpms_tools_and_original_readback(operator, monkeypatch):
    f = operator
    monkeypatch.setattr(operator_cpms.SnailDispatcher, "dispatch", lambda _, cfg, run: node(f, run))
    response = request(f["client"])
    assert response.status_code == 202, response.text
    final = terminal(f, response.json()["qa_id"])
    assert final.status_code == 200 and final.json()["status"] == "completed", final.text
    # 报告末尾给读的人看的是**来源名**与可核对时刻，不是内部接口标识。
    assert "订单详情" in final.text and "充电监测样本" in final.text
    assert "cpms.orderDetail" not in final.text, "内部接口标识不该摆在用户可见正文里"
    assert [p for p, _ in f["state"]["calls"]].count("/chOrderInfo/getOrderInfoDetail/" + ORDER) >= 4
    assert len(f["state"]["calls"]) >= 5  # 节点取证2次，签发/完成/回读授权各1次。
    assert all(token == "Bearer operator-private" for _, token in f["state"]["calls"])
    f["candidate"]["enabled"] = []
    f["publish"](f["route"].route_revision)
    denied = request(f["client"])
    assert denied.status_code == 202
    assert not terminal(f, denied.json()["qa_id"]).json()["result"].get("citations")
    assert (
        f["client"].get("/v1/assistant/questions/" + response.json()["qa_id"], headers=HEADERS).status_code
        == 410
    )
    assert all(
        q.get("result") is None or q["qa_id"] == denied.json()["qa_id"]
        for q in f["client"].get("/v1/assistant/questions", headers=HEADERS).json()["questions"]
    )


@pytest.mark.parametrize("fault", ["wrong-site", "revoked-during-read", "cancel"])
def test_refused_data_or_completion_cannot_succeed(operator, monkeypatch, fault):
    f = operator
    if fault == "wrong-site":
        f["state"]["site"] = "SITE-OTHER"
    if fault == "revoked-during-read":
        f["state"]["hook"] = lambda: setattr(f["resolver"], "current", scope("SITE-OTHER"))

    def model(messages):
        yield "cpms_order_detail", {"order_no": ORDER}
        if fault == "cancel":
            run_id = next(iter(f["ctx"].operator_cpms.tasks))
            qa = f["ctx"].agent_run_store.get(run_id).qa_id
            f["client"].post("/v1/assistant/questions/" + qa + "/cancel", headers=HEADERS)
        return "未获授权，不得交付。"

    drive_native(f, model)
    response = request(f["client"])
    assert response.status_code == 202, response.text
    final = terminal(f, response.json()["qa_id"])
    assert final.status_code != 200 or final.json()["status"] != "completed", final.text
    assert not final.json().get("result")


def _authorized(f, run_id):
    """替身节点领一次授权，返回 (headers, grant)。"""
    head = {"Authorization": "Bearer " + NODE_A_TOKEN, **CONTRACT}
    publication = f["client"].post("/v1/internal/charging-status/execution-config/" + run_id, headers=head)
    head["X-AI-Ops-Exec-Config"] = publication.json()["sha256"]
    tool = operator_cpms.TOOL_NAMES[0]
    response = f["client"].post(
        f"/v1/internal/operator-runs/{run_id}/tools/{tool}/authorization", headers=head, json={}
    )
    assert response.status_code == 200, response.text
    return head, response.json()


def _refusal(response):
    assert response.status_code == 403, response.text
    return response.json()["error"]["code"]


def test_draft_toggle_does_not_publish_and_disabled_tool_cannot_be_called(operator, monkeypatch):
    f = operator
    f["candidate"]["enabled"] = [operator_cpms.TOOL_NAMES[0]]
    assert set(f["route"].agent_spec["allowed_tools"]) == {
        "cpms_order_detail",
        "cpms_charging_samples",
        "cpms_order_tariff",
        "cpms_site_search",
        "cpms_order_billing",
        "cpms_order_amount_check",
        "cpms_order_process_stats",
        "cpms_charging_timeline",
        "cpms_order_communications",
        "cpms_order_settlement",
        "cpms_order_settlement_check",
    }
    current = f["publish"](f["route"].route_revision)
    assert current.agent_spec["allowed_tools"] == [operator_cpms.TOOL_NAMES[0]]

    def model(messages):
        refused = yield "cpms_charging_samples", {"order_no": ORDER}
        assert refused["code"] == "TOOL_NOT_ALLOWED"
        return "本工具未启用。"

    drive_native(f, model)
    response = request(f["client"])
    final = terminal(f, response.json()["qa_id"])
    assert final.json()["status"] == "completed", final.text
    assert not any("getChargingMonitor" in path for path, _ in f["state"]["calls"])


@pytest.mark.parametrize(
    "fault",
    ["wrong-node", "wrong-manifest", "unknown-tool", "expired", "retracted", "old-completion", "payload"],
)
def test_refusals_happen_before_business_reads(operator, monkeypatch, fault):
    f = operator
    entered, release = threading.Event(), threading.Event()
    runs = []

    def dispatch(**kwargs):
        from aiops_diagnostics.common.model_request import ModelTurnResult

        runs.append(next(iter(f["ctx"].operator_cpms.tasks)))
        entered.set()
        assert release.wait(5)
        return ModelTurnResult(content="ok", finish_reason="stop")

    monkeypatch.setattr(f["ctx"].runtime, "_native_model_step", dispatch)
    response = request(f["client"])
    assert response.status_code == 202, response.text
    assert entered.wait(5)
    try:
        run = f["ctx"].agent_run_store.get(runs[0])
        head = {"Authorization": "Bearer " + NODE_A_TOKEN, "X-AI-Ops-Exec-Config": run.expected_agent_version}
        path = f"/v1/internal/operator-runs/{run.run_id}/tools/{operator_cpms.TOOL_NAMES[0]}/authorization"
        body = {}
        if fault == "wrong-node":
            head["Authorization"] = "Bearer wrong-node"
        elif fault == "wrong-manifest":
            head["X-AI-Ops-Exec-Config"] = "0" * 64
        elif fault == "unknown-tool":
            path = path.replace(operator_cpms.TOOL_NAMES[0], "shell")
        elif fault == "expired":
            with f["ctx"].agent_run_store._connection(write=True) as c:
                c.execute(
                    "UPDATE agent_runs SET expires_at=? WHERE run_id=?",
                    ("2000-01-01T00:00:00+00:00", run.run_id),
                )
        elif fault == "retracted":
            f["candidate"]["enabled"] = []
            f["publish"](f["route"].route_revision)
        elif fault == "old-completion":
            path = "/v1/internal/charging-status/completions/" + run.run_id
            body = {"status": "completed"}
        elif fault == "payload":
            body = {"order_no": "OTHER"}
        denied = f["client"].post(path, headers=head, json=body)
        assert denied.status_code in {403, 422}, denied.text
        assert len(f["state"]["calls"]) == 0  # 模型调用前不读订单；错误节点/授权仍不能取数。
        assert not f["ctx"].operator_cpms.tasks[run.run_id].evidence
    finally:
        release.set()


def test_readback_checks_current_order_scope_without_replacing_evidence(operator, monkeypatch):
    f = operator
    monkeypatch.setattr(operator_cpms.SnailDispatcher, "dispatch", lambda _, cfg, run: node(f, run))
    response = request(f["client"])
    qa = response.json()["qa_id"]
    assert terminal(f, qa).json()["status"] == "completed"
    before = f["ctx"].agent_run_store.by_qa(qa).snapshot
    f["state"]["site"] = "SITE-OTHER"
    denied = f["client"].get("/v1/assistant/questions/" + qa, headers=HEADERS)
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "CPMS_SCOPE_MISMATCH"
    assert f["ctx"].agent_run_store.by_qa(qa).snapshot == before


def test_scope_revoke_during_node_read_is_not_only_checked_at_start(operator, monkeypatch):
    f = operator

    def hook():
        if len(f["state"]["calls"]) == 2:
            f["resolver"].current = scope("SITE-OTHER")

    f["state"]["hook"] = hook
    monkeypatch.setattr(operator_cpms.SnailDispatcher, "dispatch", lambda _, cfg, run: node(f, run))
    response = request(f["client"])
    assert response.status_code == 202
    final = terminal(f, response.json()["qa_id"])
    assert final.status_code != 200 or final.json()["status"] == "failed"
    future = f["ctx"].runtime._futures.get(response.json()["qa_id"])
    if future is not None:
        future.result(timeout=5)
    assert f["ctx"].agent_run_store.by_qa(response.json()["qa_id"]).state == "failed"


def test_runtime_tools_are_not_used_for_operator_trial(operator):
    from aiops_diagnostics.gateway.gateway_api import StandardAPIError, _workflow_trial_draft

    f = operator
    from aiops_diagnostics.dify.dify_workspaces import DifyWorkspaces

    f["settings"].environment = "env-a"
    with DifyWorkspaces(f["db"])._connection(write=True) as c:
        c.execute(
            "INSERT INTO dify_workspaces "
            "(tenant_id,environment,workspace_id,setup_state,created_at,updated_at) "
            "VALUES (?,?,?,'ready',?,?)",
            ("TENANT-A", "env-a", "workspace", "2026-10-26", "2026-10-26"),
        )
    with pytest.raises(StandardAPIError) as failure:
        _workflow_trial_draft(f["ctx"], APP, scope())
    assert failure.value.code == "TRIAL_TARGET_INVALID"
    assert f["state"]["calls"] == []


def test_publish_retract_restore_use_operator_route_via_http(operator, monkeypatch, tmp_path):
    """通过现役受控管理路由 `/v1/dify/management/{publish,version}` 完成管家发布、撤回与恢复。"""
    from dataclasses import asdict

    from execution.test_node_capabilities import record_ready

    from aiops_diagnostics.dify import DifyWorkspaces, SelfServiceStore
    from aiops_diagnostics.onboarding import self_service_identity as auth
    from aiops_diagnostics.onboarding.managed_apps import draft_fingerprint

    f = operator
    f["settings"].environment = "env-a"
    f["settings"].dify_publish_api_key = "publish-only-key"
    f["settings"].dify_console_base_url = "http://127.0.0.1:1"
    f["settings"].dify_console_api_key = "console-only-key"
    secret = tmp_path / "model.json"
    secret.write_text(
        json.dumps(
            {
                "api_key": "fixture",
                "endpoint_url": "https://model.example/v1",
                "max_tokens_to_sample": "4096",
                "function_calling_type": "tool_call",
                "stream_function_calling": "supported",
            }
        )
    )
    secret.chmod(0o600)
    profile = {
        "id": "default",
        "name": "标准管家",
        "target": {k: v for k, v in asdict(f["target"]).items() if k not in {"app_id", "tenant_id"}},
        "model": {
            "plugin": "model@fixture",
            "provider": "model/provider",
            "name": "aiops-api",
            "credential_file": str(secret),
            "completion_params": {"max_tokens": 4096},
        },
    }
    profiles_path = tmp_path / "profiles.json"
    profiles_path.write_text(json.dumps({"schema": "operator-profiles/1", "profiles": [profile]}))
    profiles_path.chmod(0o600)
    f["settings"].operator_profiles_file = str(profiles_path)
    record_ready(f["db"], f["target"].config_file)
    with DifyWorkspaces(f["db"])._connection(write=True) as c:
        c.execute(
            "INSERT INTO dify_workspaces "
            "(tenant_id,environment,workspace_id,setup_state,created_at,updated_at) "
            "VALUES (?,?,?,'ready',?,?)",
            ("TENANT-A", "env-a", "workspace", "2026-10-26", "2026-10-26"),
        )
    SelfServiceStore(f["db"]).register(
        app_id=APP,
        tenant_id="TENANT-A",
        workspace_id="workspace",
        agent_name="operator-node",
        profile_id="default",
        actor="fixture",
        entry="operator",
        environment="env-a",
    )
    caller = auth.ManagerIdentity("admin", "TENANT-A", False, "private")
    monkeypatch.setattr(auth, "identity", lambda *_: caller)
    head = {"Authorization": "Bearer publish-only-key", "X-AIOps-Console-Session": "session"}
    f["candidate"]["prompt"] = "SOP_TWO"
    mc = {
        "pre_prompt": f["candidate"]["prompt"],
        "model": {"name": "aiops-api"},
        "agent_mode": {
            "tools": [
                {
                    "tool_name": name,
                    "provider_id": "provider-id",
                    "provider_type": "api",
                    "enabled": name in f["candidate"]["enabled"],
                }
                for name in operator_cpms.TOOL_NAMES
            ]
        },
    }
    f["ctx"].self_service.console = SimpleNamespace(_call=lambda *_: {"model_config": mc})
    published = f["client"].post(
        "/v1/dify/management/publish",
        headers=head,
        json={"app_id": APP, "revision": f["route"].route_revision, "draft": draft_fingerprint(mc)},
    )
    assert published.status_code == 200, published.text
    current = chat_execution.select_binding(
        f["settings"], scope(), entry="operator", scenario=operator_cpms.SCENARIO
    )
    assert "SOP_TWO" in current.agent_spec["system_prompt"]
    retracted = f["client"].post(
        "/v1/dify/management/version",
        headers=head,
        json={"app_id": APP, "revision": current.route_revision, "version_no": None},
    )
    assert retracted.status_code == 200, retracted.text
    assert request(f["client"]).status_code == 410
    restored = f["client"].post(
        "/v1/dify/management/version",
        headers=head,
        json={
            "app_id": APP,
            "revision": retracted.json()["revision"],
            "version_no": f["route"].agent_version_no,
        },
    )
    assert restored.status_code == 200, restored.text
    current = chat_execution.select_binding(
        f["settings"], scope(), entry="operator", scenario=operator_cpms.SCENARIO
    )
    assert (
        "SOP_ONE" in current.agent_spec["system_prompt"]
        and "SOP_TWO" not in current.agent_spec["system_prompt"]
    )
    assert f["state"]["calls"] == []


def enable_operator_studio(f, monkeypatch, tmp_path, *, app_id=APP):
    """启用原生管家工作台测试环境（零 Dify 工作区、零 Dify DSL 导出，ADR-0377）。"""
    from dataclasses import asdict

    from aiops_diagnostics.onboarding import self_service_identity as auth

    f["settings"].environment = "env-a"
    f["settings"].dify_publish_api_key = "publish-only"
    secret = tmp_path / "studio-model.json"
    secret.write_text(
        json.dumps(
            {
                "api_key": "fixture",
                "endpoint_url": "https://model.example/v1",
                "max_tokens_to_sample": "4096",
                "function_calling_type": "tool_call",
                "stream_function_calling": "supported",
            }
        )
    )
    secret.chmod(0o600)
    profile = {
        "id": "default",
        "name": "标准管家",
        "target": {k: v for k, v in asdict(f["target"]).items() if k not in {"app_id", "tenant_id"}},
        "model": {
            "plugin": "model@fixture",
            "provider": "model/provider",
            "name": "aiops-api",
            "credential_file": str(secret),
            "completion_params": {"max_tokens": 4096},
        },
    }
    profiles_file = tmp_path / "studio-profiles.json"
    profiles_file.write_text(json.dumps({"schema": "operator-profiles/1", "profiles": [profile]}))
    profiles_file.chmod(0o600)
    f["settings"].operator_profiles_file = str(profiles_file)
    f["ctx"].self_service.store.register(
        app_id=app_id,
        tenant_id="TENANT-A",
        workspace_id="",
        agent_name="operator-" + app_id,
        profile_id="default",
        actor="OPERATOR-A",
        entry="operator",
        environment="env-a",
    )

    def _fake_identity(_ctx, session, **_kw):
        if session != "valid-session":
            raise auth.SetupRefused("SETUP_IDENTITY_MISMATCH")
        return auth.ManagerIdentity("OPERATOR-A", "TENANT-A", False, "operator-private", "env-a")

    monkeypatch.setattr(auth, "identity", _fake_identity)
    monkeypatch.setattr(
        f["ctx"].operator_cpms,
        "console_identity",
        lambda session: (
            {"token": "operator-private", "user_id": "OPERATOR-A", "tenant_id": "TENANT-A"}
            if session == "valid-session"
            else {}
        ),
    )
    return {"Authorization": "Bearer publish-only", "X-AIOps-Console-Session": "valid-session"}


@pytest.mark.parametrize("app_id", [APP, "native-operator-env-a-tenant-a"])
def test_operator_trial_uses_draft_without_changing_publication(operator, monkeypatch, tmp_path, app_id):
    f = operator
    head = enable_operator_studio(f, monkeypatch, tmp_path, app_id=app_id)
    # 断言零 Dify 调用：即便 DifyDslClient 抛异常也不影响原生管家预览。
    monkeypatch.setattr(
        node_publication,
        "DifyDslClient",
        lambda *_: (_ for _ in ()).throw(AssertionError("native operator preview must not call Dify")),
    )
    use_tools(f, *ORDER_TOOLS, answer="Communication interrupted。")
    payload = {
        "app_id": app_id,
        "prompt": "UNSAVED_NATIVE_DRAFT",
        "tools": list(ORDER_TOOLS),
        "question": "请分析本次订单异常原因",
        "order_no": ORDER,
    }
    response = f["client"].post("/v1/dify/management/operator/preview", headers=head, json=payload)
    assert response.status_code == 202, response.text
    trial = response.json()["trial_id"]
    for _ in range(200):
        result = f["client"].post(
            "/v1/dify/management/operator/preview/result",
            headers=head,
            json={"app_id": app_id, "trial_id": trial},
        )
        assert result.status_code == 200, result.text
        if result.json()["status"] not in {"queued", "running"}:
            break
        time.sleep(0.01)
    assert result.json()["status"] == "completed", result.text
    panel = result.json()["result"]["report"]["summary"]
    snapshot = f["ctx"].agent_run_store.by_qa(trial).snapshot
    # 完成时按运行语言渲染并**冻结**；面板就是那份冻结文本。
    assert snapshot.get("rendered_result"), "完成的 run 没有冻结正文，历史回读会随渲染器漂移"
    assert panel == snapshot["rendered_result"]["blocks"][0]["text"]
    assert "Communication interrupted" in panel
    assert "订单详情" in panel and "充电监测样本" in panel
    assert "UNSAVED_NATIVE_DRAFT" in f["ctx"].agent_run_store.by_qa(trial).execution_manifest
    current = chat_execution.select_binding(
        f["settings"], scope(), entry="operator", scenario=operator_cpms.SCENARIO
    )
    assert current == f["route"] and "UNSAVED_NATIVE_DRAFT" not in current.agent_spec["system_prompt"]


def test_operator_preview_allows_newly_enabled_environment_tool_and_rejects_unsupported_tool(
    operator, tmp_path, monkeypatch
):
    import sqlite3

    f = operator
    head = enable_operator_studio(f, monkeypatch, tmp_path, app_id=APP)
    # Narrow the published version's allowed_tools to only cpms_order_detail while the environment template
    # still supports cpms_order_billing.
    with sqlite3.connect(f["db"]) as conn:
        row = conn.execute(
            "SELECT snapshot_json FROM agent_versions WHERE agent_id=? AND version_no=?",
            (f["route"].agent_id, f["route"].agent_version_no),
        ).fetchone()
        snap = json.loads(row[0])
        snap["agent_spec"]["allowed_tools"] = ["cpms_order_detail"]
        conn.execute(
            "UPDATE agent_versions SET snapshot_json=? WHERE agent_id=? AND version_no=?",
            (json.dumps(snap, ensure_ascii=False), f["route"].agent_id, f["route"].agent_version_no),
        )
    use_tools(f, "cpms_order_detail", "cpms_order_billing", answer="新增账单工具预览正常。")
    # Preview enables cpms_order_billing before publishing -> MUST succeed (202).
    ok = f["client"].post(
        "/v1/dify/management/operator/preview",
        headers=head,
        json={
            "app_id": APP,
            "prompt": "DRAFT_WITH_NEW_TOOL",
            "tools": ["cpms_order_detail", "cpms_order_billing"],
            "question": "请检查账单",
            "order_no": ORDER,
        },
    )
    assert ok.status_code == 202, ok.text
    # Preview with an unsupported/unknown tool -> MUST still reject (400).
    bad = f["client"].post(
        "/v1/dify/management/operator/preview",
        headers=head,
        json={
            "app_id": APP,
            "prompt": "DRAFT_WITH_BAD_TOOL",
            "tools": ["cpms_order_detail", "cpms_nonexistent_tool"],
            "question": "请检查账单",
            "order_no": ORDER,
        },
    )
    assert bad.status_code in (400, 422), bad.text


def test_node_provider_has_real_paths_and_no_shared_credentials():
    from aiops_diagnostics.operator.ops_provider import ensure_node_provider

    calls = []

    class Console:
        def _call(self, workspace, path, **kwargs):
            calls.append((workspace, path, kwargs))
            return [] if kwargs.get("method", "GET") == "GET" else {"result": "success"}

    tools = [
        {"name": name, "description": name, "input_schema": operator_tools.tool(name).input_schema()}
        for name in operator_cpms.TOOL_NAMES
    ]
    result = ensure_node_provider(Console(), "workspace", "https://gateway.example", {"tools": tools})
    assert result["action"] == "created"
    payload = calls[-1][2]["body"]
    assert payload["credentials"] == {"auth_type": "none"}
    assert set(json.loads(payload["schema"])["paths"]) == {
        "/v1/operator-tools/" + name for name in operator_cpms.TOOL_NAMES
    }


@pytest.mark.parametrize("fault", ["no-login", "foreign-tool", "injected-field", "prompt-too-long"])
def test_native_preview_rejects_before_business(operator, monkeypatch, tmp_path, fault):
    f = operator
    head = enable_operator_studio(f, monkeypatch, tmp_path)
    payload = {
        "app_id": APP,
        "prompt": "preview",
        "tools": ["cpms_order_detail"],
        "question": "请分析订单",
        "order_no": ORDER,
    }
    headers = dict(head)
    if fault == "no-login":
        headers.pop("X-AIOps-Console-Session")
    if fault == "foreign-tool":
        payload["tools"] = ["refund"]
    if fault == "injected-field":
        payload["bearer"] = "supplied"
    if fault == "prompt-too-long":
        payload["prompt"] = "x" * 16001
    before = len(f["state"]["calls"])
    response = f["client"].post("/v1/dify/management/operator/preview", headers=headers, json=payload)
    assert response.status_code in {403, 422}
    assert len(f["state"]["calls"]) == before


def test_native_cancel_only_owns_trial_and_revokes_grants(operator, monkeypatch, tmp_path):
    f = operator
    head = enable_operator_studio(f, monkeypatch, tmp_path)
    pending = threading.Event()
    entered = threading.Event()

    step = f["ctx"].runtime._native_model_step

    def pause(**kw):
        entered.set()
        pending.wait(4)
        return step(**kw)

    f["ctx"].runtime._native_model_step = pause
    monkeypatch.setattr(
        f["ctx"],
        "self_service_operator_identity",
        lambda session: (f["resolver"].current, "operator-private"),
    )
    try:
        response = request(f["client"])
        qa = response.json()["qa_id"]
        assert entered.wait(2)
        run = f["ctx"].agent_run_store.by_qa(qa)
        cancel = "/v1/dify/management/operator/preview/cancel"
        body = {"app_id": APP, "trial_id": qa}
        assert f["client"].post(cancel, headers=head, json=body).status_code == 404  # 正式任务不是试用。
        f["ctx"].operator_cpms.tasks[run.run_id].trial = True
        original = f["resolver"].current
        f["resolver"].current = scope(user="OTHER")
        assert f["client"].post(cancel, headers=head, json=body).status_code == 404
        f["resolver"].current = original
        foreign_app = "bbbbbbbb-cccc-dddd-eeee-ffffffffffff"
        assert f["client"].post(
            cancel, headers=head, json={"app_id": foreign_app, "trial_id": qa}
        ).status_code in {403, 404}
        response = f["client"].post(cancel, headers=head, json=body)
        assert response.status_code == 200 and response.json()["status"] == "cancelled"
        assert f["ctx"].agent_run_store.get(run.run_id).state == "revoked"
    finally:
        pending.set()


def test_native_draft_cannot_borrow_another_provider(operator):
    f = operator
    source = SimpleNamespace(workspace_id="workspace")
    draft = {
        "pre_prompt": "native",
        "tools": [
            {
                "provider_id": "foreign-provider",
                "provider_type": "api",
                "tool_name": "cpms_order_detail",
                "enabled": True,
            }
        ],
    }
    before = len(f["state"]["calls"])
    with pytest.raises(ValueError, match="unimplemented tool"):
        node_publication.candidate(source, f["target"], operator_preview=draft)
    assert len(f["state"]["calls"]) == before


def test_node_provider_without_task_cannot_read_any_business(operator):
    for name in operator_cpms.TOOL_NAMES:
        response = operator["client"].post("/v1/operator-tools/" + name, json={})
        assert response.status_code == 403 and response.headers["cache-control"] == "no-store"
    assert operator["state"]["calls"] == []


@pytest.mark.parametrize("header", ["X-Third-Session", "third-session"])
def test_operator_session_mode_is_refused_before_cpms_or_run(operator, header):
    f = operator
    response = f["client"].post(
        "/v1/assistant/questions",
        headers={**HEADERS, header: "legacy-session"},
        json={"question": "诊断订单", "order_no": ORDER},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "OPERATOR_COMPANY_TOKEN_REQUIRED"
    assert f["state"]["calls"] == [] and f["ctx"].operator_cpms.tasks == {}


def test_readback_reauthenticates_diagnosis_scope(operator, monkeypatch):
    from aiops_diagnostics.identity.caller_auth import CALLER_AUTH_FORBIDDEN, CallerAuthError

    f = operator
    monkeypatch.setattr(operator_cpms.SnailDispatcher, "dispatch", lambda _, cfg, run: node(f, run))
    response = request(f["client"])
    qa = response.json()["qa_id"]
    assert terminal(f, qa).json()["status"] == "completed"
    normal = f["resolver"].resolve
    checked = []

    def revoked(token, *, required_scope, **kwargs):
        checked.append(required_scope)
        if required_scope == "aiops:diagnoses:write":
            raise CallerAuthError("revoked", code=CALLER_AUTH_FORBIDDEN)
        return normal(token, required_scope=required_scope, **kwargs)

    monkeypatch.setattr(f["resolver"], "resolve", revoked)
    before = len(f["state"]["calls"])
    response = f["client"].get("/v1/assistant/questions/" + qa, headers=HEADERS)
    assert response.status_code == 403 and response.json()["error"]["code"] == "INSUFFICIENT_SCOPE"
    assert "aiops:diagnoses:write" in checked and len(f["state"]["calls"]) == before


@pytest.mark.parametrize("header", ["X-Third-Session", "third-session"])
def test_readback_refuses_shared_session_before_cpms(operator, monkeypatch, header):
    f = operator
    monkeypatch.setattr(operator_cpms.SnailDispatcher, "dispatch", lambda _, cfg, run: node(f, run))
    qa = request(f["client"]).json()["qa_id"]
    assert terminal(f, qa).json()["status"] == "completed"
    before = len(f["state"]["calls"])
    response = f["client"].get("/v1/assistant/questions/" + qa, headers={**HEADERS, header: "legacy-session"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "OPERATOR_COMPANY_TOKEN_REQUIRED"
    assert len(f["state"]["calls"]) == before


def tenant_owner():
    original = scope()
    owner = replace(original.subject, user_type="1")
    return replace(
        original, caller=owner, subject=owner, data_scope=DataScope(type="all"), scope_fingerprint=""
    )


def test_tenant_owner_uses_only_selected_orders_site(operator, monkeypatch):
    f = operator
    f["resolver"].current = tenant_owner()
    monkeypatch.setattr(operator_cpms.SnailDispatcher, "dispatch", lambda _, cfg, run: node(f, run))
    submitted = request(f["client"])
    assert submitted.status_code == 202, submitted.text
    final = terminal(f, submitted.json()["qa_id"])
    assert final.status_code == 200 and final.json()["status"] == "completed", final.text
    assert len(f["state"]["calls"]) >= 5
    f["resolver"].current = replace(
        tenant_owner(), subject=scope().subject, caller=scope().caller, scope_fingerprint=""
    )
    refused = f["client"].get("/v1/assistant/questions/" + submitted.json()["qa_id"], headers=HEADERS)
    assert refused.status_code == 404


def test_owner_readback_refuses_changed_order_site(operator, monkeypatch):
    f = operator
    f["resolver"].current = tenant_owner()
    monkeypatch.setattr(operator_cpms.SnailDispatcher, "dispatch", lambda _, cfg, run: node(f, run))
    qa = request(f["client"]).json()["qa_id"]
    assert terminal(f, qa).json()["status"] == "completed"
    snapshot = f["ctx"].agent_run_store.by_qa(qa).snapshot
    f["state"]["site"] = "SITE-OTHER"
    refused = f["client"].get("/v1/assistant/questions/" + qa, headers=HEADERS)
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "OPERATOR_SCOPE_CHANGED"
    assert f["ctx"].agent_run_store.by_qa(qa).snapshot == snapshot


def test_employee_with_several_sites_gets_one_site_in_task_grant(operator, monkeypatch):
    f = operator
    f["resolver"].current = replace(
        scope(), data_scope=DataScope(type="organ", site_ids=("SITE-1", "SITE-OTHER")), scope_fingerprint=""
    )
    monkeypatch.setattr(operator_cpms.SnailDispatcher, "dispatch", lambda _, cfg, run: node(f, run))
    submitted = request(f["client"])
    assert submitted.status_code == 202
    assert terminal(f, submitted.json()["qa_id"]).json()["status"] == "completed"


@pytest.mark.parametrize("fault", ["other-tenant", "site-changed", "owner-demoted"])
def test_tenant_owner_does_not_relax_task_scope(operator, monkeypatch, fault):
    f = operator
    f["resolver"].current = tenant_owner()
    if fault == "other-tenant":
        f["state"]["tenant"] = "TENANT-B"

    def model(messages):
        yield "cpms_order_detail", {"order_no": ORDER}
        if fault == "site-changed":
            f["state"]["site"] = "SITE-OTHER"
        elif fault == "owner-demoted":
            f["resolver"].current = scope("SITE-OTHER")
        return "不应释放先前授权下的结果。"

    drive_native(f, model)
    submitted = request(f["client"])
    assert submitted.status_code == 202, submitted.text
    qa = submitted.json()["qa_id"]
    from time import monotonic

    end = monotonic() + 5
    while monotonic() < end and f["ctx"].store.get_assistant_question(qa, tenant_owner().scope_fingerprint)[
        "status"
    ] in {"queued", "running"}:
        time.sleep(0.01)
    row = f["ctx"].store.get_assistant_question(qa, tenant_owner().scope_fingerprint)
    assert row["status"] == "failed" and row["result"] is None


@pytest.mark.parametrize(
    "data_scope", [DataScope(type="all"), DataScope(type="organ"), DataScope(type="self")]
)
def test_non_owner_cannot_use_empty_or_all_scope(operator, data_scope):
    f = operator
    f["resolver"].current = replace(scope(), data_scope=data_scope, scope_fingerprint="")
    submitted = request(f["client"])
    assert submitted.status_code == 403, submitted.text
    assert not f["state"]["calls"] and not f["ctx"].operator_cpms.tasks


def test_different_questions_must_produce_different_answers(operator, monkeypatch):
    """回归 2026-10-29：同一张单问电费与问电压，两轮报告几乎逐句相同。

    根因不是模型——协议里没有任何位置属于「用户问了什么」，且工具把金额字段全丢了。
    这条测试同时钉住两件事：报告的第一个 block 是**直接回答**，且取回的订单证据里
    真的有金额字段。少了任一半，问题都会退回「两个问题同一个答案」。
    """
    f = operator
    answers = {}
    for question, direct in (
        ("帮我分析这笔订单的电费", "先看这次查询的电费记录。"),
        ("帮我分析这个订单的充电电压", "先核对电压监测，再判断现场供电。"),
    ):
        use_tools(f, *ORDER_TOOLS, answer=direct)
        submitted = f["client"].post(
            "/v1/assistant/questions",
            headers=HEADERS,
            json={"question": question, "order_no": ORDER},
        )
        assert submitted.status_code == 202, submitted.text
        final = terminal(f, submitted.json()["qa_id"])
        assert final.status_code == 200 and final.json()["status"] == "completed", final.text
        answers[question] = final.json()["result"]["blocks"][0]["text"]
        # 直接回答必须在最前：读的人第一眼看到的要是他问的那一点。
        assert answers[question].startswith(direct), answers[question]
    assert answers["帮我分析这笔订单的电费"] != answers["帮我分析这个订单的充电电压"]
    # 金额字段必须真的进证据，否则模型的直接回答只能是无据的猜测。
    run = f["ctx"].agent_run_store.by_qa(submitted.json()["qa_id"])
    detail = run.snapshot["evidence"][operator_cpms.TOOL_NAMES[0]]["data"]
    assert detail["electricityFee"] == "13.68" and detail["totalAmount"] == "27.36"


def test_order_written_without_the_word_order_still_reaches_the_order_turn(operator, monkeypatch):
    """「这笔单」不是订单门槛（2026-11-02 反馈的第 2 条）。

    截图原话：「帮我分析这笔单的电费2116050516255272961」。当时的判据要求消息里出现
    「订单/order」，于是这句落进**无订单回合**：模型只能回来请用户先选一张订单，
    一个 19 位单号就在句子里却没人去查。真实入口修好后，这一句必须签发订单诊断，
    并且真的去 CPMS 读了那张单。
    """
    f = operator
    monkeypatch.setattr(operator_cpms.SnailDispatcher, "dispatch", lambda _, cfg, run: node(f, run))
    response = f["client"].post(
        "/v1/assistant/questions",
        headers=HEADERS,
        json={"question": f"帮我分析这笔单的电费{ORDER}"},
    )
    assert response.status_code == 202, response.text
    assert terminal(f, response.json()["qa_id"]).json()["status"] == "completed"
    # 无订单回合不会去 CPMS 读订单详情；有它说明这一句被当成订单诊断签发了。
    assert any(path == "/chOrderInfo/getOrderInfoDetail/" + ORDER for path, _ in f["state"]["calls"])
    final = terminal(f, response.json()["qa_id"])
    assert final.status_code == 200 and final.json()["status"] == "completed", final.text


# ------------------------------------------------- 2026-11-02 交接：两个入口一起验


def _asked(f, monkeypatch, question):
    monkeypatch.setattr(operator_cpms.SnailDispatcher, "dispatch", lambda _, cfg, run: node(f, run))
    return f["client"].post("/v1/assistant/questions", headers=HEADERS, json={"question": question})


def test_a_letter_prefixed_order_reads_that_exact_identifier(operator, monkeypatch):
    """`订单 A2116050516255272961` 必须去查**带 A 的那张单**。

    交接实测：预览把前缀截掉，只拿数字段去查。查不到时系统的说法是「订单不存在」，
    看起来像用户写错了号 —— 而真正错的是提取。
    """
    f = operator
    f["state"]["order"] = "A2116050516255272961"
    response = _asked(f, monkeypatch, "订单 A2116050516255272961")
    assert response.status_code == 202, response.text
    assert terminal(f, response.json()["qa_id"]).json()["status"] == "completed"
    assert any(
        path == "/chOrderInfo/getOrderInfoDetail/A2116050516255272961" for path, _ in f["state"]["calls"]
    ), f["state"]["calls"]


def test_two_different_orders_are_asked_back_not_silently_reduced_to_one(operator, monkeypatch):
    """一句话点两张**不同**的单：不擅自选一张（2026-11-02 交接）。

    交接实测的旧行为是「预览直接选中后者」—— 用户以为问了 A 和 B，系统只答了 B，
    而且没有任何地方说它挑过。这里断言的是**不问 CPMS**：多单必须在签发前澄清。
    """
    f = operator
    use_tools(f, answer="请先选择一笔订单。")
    response = f["client"].post(
        "/v1/assistant/questions",
        headers=HEADERS,
        json={"question": f"订单 {ORDER} 和订单2116050516255272961"},
    )
    assert response.status_code == 202, response.text
    assert terminal(f, response.json()["qa_id"]).json()["status"] == "completed"
    body = terminal(f, response.json()["qa_id"]).json()
    assert "请先选择一笔订单" in body["result"]["blocks"][0]["text"]
    assert not f["state"]["calls"]


def test_the_same_order_written_twice_is_still_one_order(operator, monkeypatch):
    """同一张单重复出现不是「多单」：显式写法与裸写法指同一个人。"""
    f = operator
    response = _asked(f, monkeypatch, f"订单{ORDER} 这张单{ORDER}")
    assert response.status_code == 202, response.text
    assert terminal(f, response.json()["qa_id"]).json()["status"] == "completed"
    assert any(path == "/chOrderInfo/getOrderInfoDetail/" + ORDER for path, _ in f["state"]["calls"])


def test_business_refusals_are_marked_for_model_feedback_and_recorded(operator):
    f = operator

    def model(messages):
        wrong = yield "cpms_order_detail", {"order_no": "FORGED-ORDER"}
        assert wrong["code"] in {"OPERATOR_ORDER_NOT_REFERENCED", "OPERATOR_ORDER_CONFLICT"}
        missing = yield "cpms_order_billing", {"order_no": ORDER}
        assert missing["code"] == "OPERATOR_DETAIL_REQUIRED"
        yield "cpms_order_detail", {"order_no": ORDER}
        return "已取得详情，先前步骤无法核验。"

    drive_native(f, model)
    qa = request(f["client"]).json()["qa_id"]
    result = terminal(f, qa)
    assert result.status_code == 200 and result.json()["status"] == "completed", result.text
    calls = f["ctx"].agent_run_store.by_qa(qa).snapshot["calls"]
    assert [c["result"]["status"] for c in calls] == ["refused", "refused", "found"]


TIMELINE_ROW = {
    "_ts": "2026-11-05T06:26:41.000Z",
    "txSerialNo": "509",
    "status": 3,
    "isReturn": 0,
    "isInsert": 1,
    "outputVoltage": 600,
    "outputCurrent": 120,
    "power": 72.0,
    "chargingTime": 61,
    "chargingElectricityQuantity": 1.2,
    "soc": 41,
    "temperature": 31,
    "batteryMaxTemperature": 35,
    "batteryMinTemperature": 28,
    "errorCode": 0,
    "errorReason": "",
    "meterNow": 1234.5,
    "extra": "DROPPED-BY-PROJECTION",
}


def _timeline_grant(f, run_id, head):
    """替身节点领时序工具授权（object 契约版本），返回 (headers, grant)。"""
    tool_head = {**head, "X-AI-Ops-Tool-Contract": operator_cpms.OBJECT_CONTRACT}
    response = f["client"].post(
        f"/v1/internal/operator-runs/{run_id}/tools/cpms_charging_timeline/authorization",
        headers=tool_head,
        json={"arguments": {"order_no": f["state"]["order"]}},
    )
    assert response.status_code == 200, response.text
    return tool_head, response.json()


def _deliver_detail(f, run_id):
    """走完详情工具的授权+代理+证据上报，使 detail 进入 delivered。"""
    head, grant = _authorized(f, run_id)
    request = grant["request"]
    body = f["client"].get(
        grant["base_url"] + request["path"],
        headers={"Authorization": "Bearer " + grant["bearer"]},
    )
    assert body.status_code == 200, body.text
    evidence = operator_cpms.project_evidence(body.json(), f["state"]["order"], "cpms_order_detail")
    evidence.pop("order_no")
    evidence["inputs"] = grant["inputs"]
    recorded = f["client"].post(
        f"/v1/internal/operator-runs/{run_id}/tools/cpms_order_detail/evidence",
        headers=head,
        json={"authorization_id": grant["authorization_id"], "evidence": evidence},
    )
    assert recorded.status_code == 200, recorded.text
    return head


def _timeline_get(f, grant):
    return f["client"].get(
        grant["base_url"] + grant["request"]["path"],
        headers={"Authorization": "Bearer " + grant["bearer"]},
    )


def test_charging_timeline_reads_tsdata_rows_in_the_order_window(operator, monkeypatch):
    """SOP §2.2 第二条数据腿：设备与窗口由已交付详情证据裁出，tsdata 行按声明形状进证据。"""
    f = operator
    f["state"]["tsdata_rows"] = [dict(TIMELINE_ROW)]

    use_tools(f, "cpms_order_detail", "cpms_charging_timeline")
    submitted = request(f["client"])
    assert submitted.status_code == 202
    final = terminal(f, submitted.json()["qa_id"])
    assert final.json()["status"] == "completed", final.text

    call = f["state"]["tsdata_calls"][0]
    assert call["table"] == "charging-gun_property"
    assert call["deviceId"] == "PILE-1-1"
    assert call["start"] == "2026-11-05 14:25:00"
    assert call["end"] == "2026-11-05 14:32:00"
    assert call["orderBy"] == "_ts" and call["order"] == "ASC"
    assert call["pageSize"] == operator_cpms.TIMELINE_LIMIT
    assert call["fields"] == list(operator_cpms.TIMELINE_FIELDS)
    # tsdata 门面表没有 batteryMinTemperature 列，整表原样发会被门面拒。
    assert "batteryMinTemperature" not in call["fields"]

    snapshot = f["ctx"].agent_run_store.by_qa(submitted.json()["qa_id"]).snapshot
    evidence = snapshot["evidence"]["cpms_charging_timeline"]
    assert evidence["source"] == "tsdata.gun_property"
    data = evidence["data"]
    row = data["records"][0]
    assert row["ts"] == "2026-11-05T06:26:41.000Z" and row["txSerialNo"] == "509"
    assert "_ts" not in row and "extra" not in row
    assert (
        data["total"],
        data["samples_returned"],
        data["truncated"],
        data["ordering_guaranteed"],
        data["complete_timeline"],
        data["absence"],
    ) == (1, 1, False, True, True, None)
    assert (data["device"], data["window_start"], data["window_end"]) == (
        "PILE-1-1",
        "2026-11-05 14:25:00",
        "2026-11-05 14:32:00",
    )


def test_charging_timeline_running_order_uses_now_as_window_end(operator, monkeypatch):
    """仍在充电的订单没有 stopTime：窗口上界取网关本地现在，不捏造停时。"""
    f = operator
    f["state"]["stop_time"] = ""

    use_tools(f, "cpms_order_detail", "cpms_charging_timeline")
    submitted = request(f["client"])
    assert submitted.status_code == 202
    final = terminal(f, submitted.json()["qa_id"])
    assert final.json()["status"] == "completed", final.text

    call = f["state"]["tsdata_calls"][0]
    assert call["start"] == "2026-11-05 14:25:00"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", call["end"])
    data = (
        f["ctx"]
        .agent_run_store.by_qa(submitted.json()["qa_id"])
        .snapshot["evidence"]["cpms_charging_timeline"]["data"]
    )
    assert (data["samples_returned"], data["absence"], data["complete_timeline"]) == (
        0,
        "no_samples",
        True,
    )


def test_charging_timeline_refuses_until_detail_is_delivered(operator, monkeypatch):
    """详情未交付前调用时序工具：DETAIL_REQUIRED，不能拿别的单子的设备去查。"""
    f = operator

    def model(messages):
        result = yield "cpms_charging_timeline", {"order_no": ORDER}
        assert result["status"] == "refused"
        return "缺少可交付的时序证据。"

    drive_native(f, model)
    qa = request(f["client"]).json()["qa_id"]
    terminal(f, qa)
    run = f["ctx"].agent_run_store.by_qa(qa)
    assert not (run.snapshot or {}).get("evidence", {}).get("cpms_charging_timeline")
    assert not f["state"]["tsdata_calls"]


def test_charging_timeline_refuses_when_order_has_no_device(operator, monkeypatch):
    """详情里没有可用设备绑定：拒绝取证，不发 tsdata 请求。"""
    f = operator
    f["state"]["device_code"] = ""
    f["state"]["child_device_code"] = ""

    def model(messages):
        yield "cpms_order_detail", {"order_no": ORDER}
        result = yield "cpms_charging_timeline", {"order_no": ORDER}
        assert result["status"] == "refused"
        return "缺少可交付的时序证据。"

    drive_native(f, model)
    qa = request(f["client"]).json()["qa_id"]
    terminal(f, qa)
    run = f["ctx"].agent_run_store.by_qa(qa)
    assert not (run.snapshot or {}).get("evidence", {}).get("cpms_charging_timeline")
    assert not f["state"]["tsdata_calls"]


def test_charging_timeline_tsdata_failure_is_a_refusal_not_an_empty_page(operator, monkeypatch):
    """tsdata 5xx：以依赖不可用拒绝收场，绝不落成 records:[]。"""
    f = operator
    f["state"]["tsdata_error"] = True

    def model(messages):
        yield "cpms_order_detail", {"order_no": ORDER}
        result = yield "cpms_charging_timeline", {"order_no": ORDER}
        assert result["status"] == "refused"
        return "缺少可交付的时序证据。"

    drive_native(f, model)
    qa = request(f["client"]).json()["qa_id"]
    terminal(f, qa)
    run = f["ctx"].agent_run_store.by_qa(qa)
    assert not (run.snapshot or {}).get("evidence", {}).get("cpms_charging_timeline")
    assert run.state == "failed" and run.reason == "TSDATA_UNAVAILABLE"


def test_charging_timeline_retries_without_fields_on_invalid_column_name(operator, monkeypatch):
    """客户 TDengine 缺少可选列（如 errorCode）时单次回退无 fields 全列查询，仍严格白名单投影。"""
    f = operator
    partial_row = {k: v for k, v in TIMELINE_ROW.items() if k not in {"errorCode", "errorReason", "meterNow"}}
    f["state"]["tsdata_missing_columns"] = ("errorCode", "errorReason", "meterNow")
    f["state"]["tsdata_rows"] = [partial_row]

    use_tools(f, "cpms_order_detail", "cpms_charging_timeline")
    submitted = request(f["client"])
    assert submitted.status_code == 202
    final = terminal(f, submitted.json()["qa_id"])
    assert final.json()["status"] == "completed", final.text

    calls = f["state"]["tsdata_calls"]
    assert len(calls) == 2
    assert calls[0]["fields"] == list(operator_cpms.TIMELINE_FIELDS)
    assert "fields" not in calls[1]
    assert calls[1]["table"] == "charging-gun_property" and calls[1]["deviceId"] == "PILE-1-1"

    evidence = (
        f["ctx"]
        .agent_run_store.by_qa(submitted.json()["qa_id"])
        .snapshot["evidence"]["cpms_charging_timeline"]
    )
    row = evidence["data"]["records"][0]
    assert row["outputVoltage"] == TIMELINE_ROW["outputVoltage"]
    assert "errorCode" not in row and "extra" not in row


def test_charging_timeline_does_not_retry_non_column_tsdata_envelope_error(operator, monkeypatch):
    """非缺列 TDengine 业务错误不回退重试，直接拒绝为 TSDATA_UNAVAILABLE。"""
    f = operator
    f["state"]["tsdata_envelope_error"] = "TDengine error: syntax error"

    def model(messages):
        yield "cpms_order_detail", {"order_no": ORDER}
        result = yield "cpms_charging_timeline", {"order_no": ORDER}
        assert result["status"] == "refused"
        return "缺少可交付的时序证据。"

    drive_native(f, model)
    qa = request(f["client"]).json()["qa_id"]
    terminal(f, qa)
    run = f["ctx"].agent_run_store.by_qa(qa)
    assert not (run.snapshot or {}).get("evidence", {}).get("cpms_charging_timeline")
    assert len(f["state"]["tsdata_calls"]) == 1
