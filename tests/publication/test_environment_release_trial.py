"""正式应用停用试跑由原生运行器复核工具证据，不要求目标拥有Console管理凭据。"""

# ruff: noqa: F811 - 原合成真实Gateway夹具复用。
import json
import time
from types import SimpleNamespace

import pytest
from execution.test_app_runtime_node_entry import _Resolver

from aiops_diagnostics.common.private_files import write_private_text
from aiops_diagnostics.knowledge import delegated_knowledge_client
from aiops_diagnostics.knowledge.knowledge_retrieval import (
    KnowledgeSearchResult,
    MediaResourceSigner,
    RetrievalStatus,
    RetrievedChunk,
)
from aiops_diagnostics.onboarding import registry as environment_registry
from aiops_diagnostics.onboarding import release
from aiops_diagnostics.onboarding import release_trial as trial
from aiops_diagnostics.onboarding.business import load_case as REAL_LOAD_CASE
from publication.test_environment_release import dual, operator, prepared  # noqa: F401


@pytest.fixture
def target(prepared, dual, monkeypatch):
    ctx, doc = prepared
    doc.update(case_ref="synthetic-case", installed={}, expires_at=time.time() + 900)
    spec = {
        "id": doc["id"],
        "environment": doc["environment"],
        "tenant_id": doc["tenant_id"],
        "case_ref": doc["case_ref"],
        "installed": {},
        "capabilities": ["consumer", "offline", "order"],
        "operator_app": doc["apps"]["operator"]["app_id"],
        "consumer": {"workspace_id": doc["workspace_id"], "app_id": doc["apps"]["consumer"]["app_id"]},
    }
    case = {
        "consumer_session": "normal-synthetic-session",
        "cases": {
            "consumer": {
                "order_no": "ORDER-B-2",
                "reference_id": "ref-real",
                "question": "查询ORDER-B-2，如何启动充电",
            }
        },
    }
    ctx.runtime._order_authorizer.ownership["ORDER-B-2"] = "USER-B"
    caller = [_Resolver().resolve("token-b", required_scope="aiops:orders:read")]
    monkeypatch.setattr(trial, "consumer_identity", lambda *a: caller[0])
    monkeypatch.setattr(trial.business, "load_case", lambda *a: (case, "b" * 64))
    knowledge = SimpleNamespace(
        list_knowledge_bases=lambda: [{"knowledge_base_id": "kb-own", "audience": "customer"}],
        search=lambda *a, **kw: KnowledgeSearchResult(
            RetrievalStatus.FOUND, (RetrievedChunk("ref-real", "按设备提示启动。", "启动帮助", 1.0, ()),), 1
        ),
    )
    monkeypatch.setattr(delegated_knowledge_client, "for_application", lambda *a: knowledge)
    monkeypatch.setattr(
        "aiops_diagnostics.data.charging_status.read_charging_status",
        lambda *a, **kw: {"order_no": "ORDER-B-2", "state": "ended", "source": "cpms.chargingInfo"},
    )
    release.operation(ctx, doc, "prepare")
    write_private_text(
        ctx.settings.data_home / "environment-publications" / (doc["id"] + ".release.json"), json.dumps(doc)
    )
    requests = []

    from execution.test_scoped_agent_runner import _provider

    ctx.runtime._native_model_transport = lambda _: (_provider(), "fixture")
    _wire_published_consumer(ctx, requests, monkeypatch)
    return ctx, doc, spec, case, caller, requests


def finish(target):
    ctx, doc, spec, _, _, _ = target
    result = trial.start(ctx, {"operation": doc["id"], "spec": spec})
    until = time.monotonic() + 5
    while time.monotonic() < until:
        observed = trial.read(
            ctx,
            {
                "operation": doc["id"],
                "trial_id": result["trial_id"],
                "expected_reference": result["expected_reference"],
            },
        )
        if observed["state"] not in {"running", "queued"}:
            return result, observed
        time.sleep(0.01)
    raise AssertionError("trial unfinished")


def test_formal_application_trial_uses_native_tools_without_opening_admission(target):
    ctx, doc, spec, case, caller, requests = target
    started, result = finish(target)
    assert result["state"] == "passed", result
    assert len(requests) == 1 and ctx.agent_run_store.by_qa(started["trial_id"]).exec_config_confirmed
    assert trial.start(ctx, {"operation": doc["id"], "spec": spec}) == started
    assert len(requests) == 1
    body = environment_registry.load(ctx.settings.environment_registry_file)
    assert not next(t for t in body["environments"][0]["tenants"] if t["id"] == "TENANT-B")["enabled"]
    assert release.read_record(ctx.settings, doc["id"])["routes"] == {}
    # 已关闭数据能力仍可正常回读；真实身份撤销后不得沿用旧scope。
    caller[0] = _Resolver().resolve("token-a", required_scope="aiops:orders:read")
    with pytest.raises(ValueError, match="identity changed"):
        trial.read(
            ctx, {"operation": doc["id"], "trial_id": started["trial_id"], "expected_reference": "ref-real"}
        )


def _wire_published_consumer(ctx, observed, monkeypatch):
    from aiops_diagnostics.common.model_request import ModelTurnResult, ToolCall
    from aiops_diagnostics.gateway import native_agent_runtime

    monkeypatch.setattr(
        native_agent_runtime,
        "_default_consumer_read_snapshot",
        lambda settings, caller, order, kind: {
            "order_no": order,
            "source": "cpms.chargingInfo",
            "state": "ended",
        },
    )
    ctx.runtime.media_signer = MediaResourceSigner("s" * 32)

    def step(*, messages, **kwargs):
        last = messages[-1]
        if last["role"] == "user":
            history = json.loads(last["content"].splitlines()[-1].split("：", 1)[1])
            observed.append(history)
            return ModelTurnResult(
                content="",
                tool_calls=(
                    ToolCall("s", "status", json.dumps({"order_no": "ORDER-B-2"})),
                    ToolCall("k", "knowledge", json.dumps({"query": "充电帮助"})),
                ),
                finish_reason="tool_calls",
            )
        return ModelTurnResult(content="按设备提示启动。", finish_reason="stop")

    ctx.runtime._native_model_step = step


def test_published_consumer_original_http_path_and_restore_keep_old_operator(target, dual, monkeypatch):
    import httpx
    from operations.test_operator_cpms import request, terminal

    from aiops_diagnostics.onboarding.registry import EnvironmentRegistry

    ctx, doc, _, _, caller, requests_seen = target
    original_resolver = ctx.caller_resolver

    class Resolver:
        def resolve(self, token, **kwargs):
            return (
                _Resolver().resolve(token, **kwargs)
                if token.startswith("token-")
                else original_resolver.resolve(token, **kwargs)
            )

    from aiops_diagnostics.identity.caller_auth import RegisteredCallerResolver

    ctx.runtime.environment_registry = EnvironmentRegistry(ctx.settings.environment_registry_file, "env-a")
    ctx.caller_resolver = RegisteredCallerResolver(Resolver(), ctx.runtime.environment_registry)
    # dual-entry模板夹具的旧客服source仅供复制，没有运行content；撤回该无运行row，旧管家仍在用。
    from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore

    routes = ChatRouteBindingStore(ctx.settings.chat_route_bindings_file)
    routes.retract(
        environment="env-a",
        tenant_id="TENANT-A",
        entry="consumer",
        scenario="consumer_service",
        expected_revision=1,
    )
    ctx.settings.consumer_chatflow_enabled = True
    ctx.settings.knowledge_delegation_file = "configured-private-file"
    ctx.settings.charging_status_base_url = dual.f["target"].cpms_base_url
    _wire_published_consumer(ctx, requests_seen, monkeypatch)
    # 准入未开时普通消费者仍被原网关拒绝。
    url = dual.f["gateway_base"] + "/v1/assistant/questions"
    headers = {"Authorization": "Bearer token-b", "X-Business-Entry": "consumer"}
    denied = httpx.post(url, headers=headers, json={"question": "查询ORDER-B-2，启动帮助"}, timeout=5)
    assert denied.status_code in {403, 404}, denied.text
    release.operation(ctx, doc, "publish")
    directory = environment_registry.load(ctx.settings.environment_registry_file)
    directory["environments"][0]["tenants"][1]["enabled"] = True
    environment_registry.apply(
        __import__("pathlib").Path(ctx.settings.environment_registry_file),
        directory["environments"],
        expected_revision=directory["revision"],
        actor="synthetic-approved-installer",
        managers=[],
    )
    response = httpx.post(url, headers=headers, json={"question": "查询ORDER-B-2，启动帮助"}, timeout=5)
    assert response.status_code == 202, response.text
    qa = response.json()["qa_id"]
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        read = httpx.get(url + "/" + qa, headers=headers, timeout=5)
        if read.json().get("status") not in {"queued", "running"}:
            break
        time.sleep(0.01)
    assert read.status_code == 200 and read.json()["status"] == "completed", read.text
    assert "按设备提示启动" in str(read.json()["result"])
    run = ctx.agent_run_store.by_qa(qa)
    assert (
        run.publication_app_id == doc["apps"]["consumer"]["app_id"]
        and run.expected_node_id == "native-inproc"
    )
    assert "knowledge" in [c["tool"] for c in run.snapshot["calls"]]

    release.operation(ctx, doc, "restore")
    assert httpx.post(url, headers=headers, json={"question": "继续"}, timeout=5).status_code == 410
    # 原租户仍由自己的模型和路由交付。
    from operations.test_operator_cpms import use_tools

    use_tools(dual.f, "cpms_order_detail")
    old = request(dual.f["client"])
    assert old.status_code == 202, old.text
    assert terminal(dual.f, old.json()["qa_id"]).json()["status"] == "completed"


def test_three_formal_runs_complete_from_real_tool_evidence(target, dual, monkeypatch):
    from operations.test_device_offline import END, START, event, order
    from operations.test_device_offline import run as analyze
    from operations.test_operator_cpms import ORDER, drive_native, scope

    from aiops_diagnostics.common.private_files import write_private_text
    from aiops_diagnostics.dify.self_service_store import SelfServiceStore
    from aiops_diagnostics.execution import node_publication
    from aiops_diagnostics.onboarding import trial_runtime as environment_trial
    from aiops_diagnostics.operator import offline_tool

    ctx, doc, spec, case, _, requests = target
    doc["installed"]["runtime_sha256"] = "a" * 64
    spec["installed"] = dict(doc["installed"])
    manifest = json.loads(doc["apps"]["operator"]["manifest"])
    from aiops_diagnostics.operator import operator_tools

    declared = operator_tools.tool(offline_tool.NAME)
    manifest["tools"].append(
        {"name": declared.name, "description": declared.description, "input_schema": declared.input_schema()}
    )
    doc["apps"]["operator"]["manifest"] = json.dumps(manifest)
    # 原prepare尚未正式publish，重新fixture本次冻结内容；不直接改版本/run证据。
    from aiops_diagnostics.onboarding.release import record_path

    record_path(ctx.settings, doc["id"]).unlink()
    release.operation(ctx, doc, "prepare")
    write_private_text(
        ctx.settings.data_home / "environment-publications" / (doc["id"] + ".release.json"), json.dumps(doc)
    )
    case["operator_token"] = "normal-synthetic-operator"
    case["cases"].update(
        order={"order_no": ORDER, "question": "查询异常订单" + ORDER},
        offline={
            "device_id": "D",
            "start": START,
            "end": END,
            "question": "设备 D 在" + START + "到" + END + "的离线情况",
        },
    )
    app = doc["apps"]["operator"]["app_id"]
    row = SelfServiceStore(ctx.settings.database_file).app(app)
    expected = node_publication.managed_target(ctx.settings, row["profile_id"], app, doc["tenant_id"])
    binding = environment_trial.InstalledCandidate.from_target(expected, row["revision"])
    targets = []
    identities = []

    def target_stub(*a):
        targets.append(time.time())
        return (expected, binding, doc["apps"]["operator"]["manifest"], row)

    def identity_stub(*a):
        identities.append(time.time())
        return scope(tenant="TENANT-B")

    monkeypatch.setattr(environment_trial, "target", target_stub)
    monkeypatch.setattr(environment_trial, "identity", identity_stub)
    dual.f["state"].update(
        tenant="TENANT-B",
        monitor_rows=[
            {
                "orderNo": ORDER,
                "tenantId": "TENANT-B",
                "siteId": "SITE-1",
                "createdTime": "2026-11-05 14:26:00",
                "power": 5,
                "current": 10,
                "voltage": 230,
            }
        ],
    )
    # SQL服务替身返回由原离线算法演算的事件；原工具授权、投影、run和最终proof不替换。
    data = analyze(
        [event("2026-11-01T01:00:00Z", "2026-11-01T02:00:00Z", tenant_id="TENANT-B", site_id="SITE-1")],
        [order(ORDER, tenant_id="TENANT-B", site_id="SITE-1")],
    )
    data["scope"] = {"site_count": 1, "device_id": "D"}
    data["quality"]["unverified_device_records"] = 0
    monkeypatch.setattr(
        offline_tool, "query", lambda *a: (data, {"devices": [["D", "SITE-1"]], "orders": []})
    )
    monkeypatch.setattr(offline_tool, "require_current", lambda *a: None)
    dispatches = []

    def model(messages):
        run_id, task = next(iter(ctx.operator_cpms.tasks.items()))
        if "设备 D " in task.question:
            result = yield offline_tool.NAME, {"device": "D", "start": START, "end": END}
        else:
            yield "cpms_order_detail", {"order_no": ORDER}
            yield "cpms_charging_samples", {"order_no": ORDER}
            result = yield "cpms_order_process_stats", {}
        assert result["status"] == "found", result
        dispatches.append(run_id)
        return "已有本轮记录，请结合现场核对。"

    consumer, proof = finish(target)
    drive_native(dual.f, model)
    assert proof["state"] == "passed"
    trials = {}
    for capability in ("order", "offline"):
        result = trial.start_operator(ctx, {"operation": doc["id"], "spec": spec, "capability": capability})
        trials[capability] = result["trial_id"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            read = environment_trial.read(ctx, {"app_id": app, "trial_id": result["trial_id"]})
            if read["status"] not in {"queued", "running", "pending"}:
                break
            time.sleep(0.01)
        assert read["status"] == "completed", read
    checks = len(identities)
    verified = trial.complete(ctx, {"operation": doc["id"], "spec": spec, "trials": trials})
    assert verified["state"] == "passed" and len(verified["operator_runs"]) == 2
    assert set(verified["operator_runs"]) == set(dispatches)
    assert verified["run_id"] == ctx.agent_run_store.by_qa(consumer["trial_id"]).run_id
    # complete对每个operator能力重核现行公司身份与发布目标：同一case token再解、
    # 同一runtime sha再比对，而非沿用start时的一次授权或租约。
    assert len(identities) == checks + 2 and len(targets) == checks + 2
    # 确认时刻=最后一次全部核对完成的墙钟：不得早于任何一次operator重核，
    # 也不得沿用消费者read的确认时刻。
    stored = json.loads(
        (
            ctx.settings.data_home / "environment-publications" / (doc["id"] + ".consumer-verification.json")
        ).read_text()
    )
    assert verified["observed_at"] >= max(identities + targets) >= stored["observed_at"] - 1
    # 交付窗（run.expires_at 180s）已过而300s数据能力租约仍活：complete是复证
    # 不是交付，显式经持久锚点重核「同一成功run曾完成」的历史事实；普通read
    # 仍受交付窗约束。场景等价于receipt 170s已过、190s交付期尽、lease 300s
    # 仍在、case 260s闭合——租约存活本身不许把交付TTL借进复证。
    import sqlite3

    with sqlite3.connect(ctx.agent_run_store.path) as db:
        db.execute(
            "UPDATE agent_runs SET expires_at='2000-01-01T00:00:00+00:00' WHERE qa_id=?",
            (consumer["trial_id"],),
        )
    with pytest.raises(ValueError, match="run identity mismatch"):
        trial.read(
            ctx,
            {
                "operation": doc["id"],
                "trial_id": consumer["trial_id"],
                "expected_reference": "ref-real",
            },
        )
    checks = len(identities)
    assert ctx.agent_run_store.get(verified["run_id"]).state == "expired"
    proven = trial.complete(ctx, {"operation": doc["id"], "spec": spec, "trials": trials})
    assert proven["state"] == "passed" and proven["observed_at"] >= verified["observed_at"]
    assert (proven["run_id"], proven["scope_fingerprint"], proven["operator_runs"]) == (
        verified["run_id"],
        verified["scope_fingerprint"],
        verified["operator_runs"],
    )
    assert len(identities) == checks + 2 and len(dispatches) == 2 and len(requests) == 1
    # 进程租约失活（重启或300s数据能力窗关闭）后，complete按持久锚点重核同一
    # 证据面并写回新的observed_at；run/operator_runs不变，模型不重放。
    first = verified["observed_at"]
    checks = len(identities)
    ctx.consumer_candidate_trials.leases.clear()
    ctx.operator_cpms.candidate_authorizations.clear()
    time.sleep(0.01)
    again = trial.complete(ctx, {"operation": doc["id"], "spec": spec, "trials": trials})
    assert again["state"] == "passed" and again["observed_at"] > first
    assert (again["run_id"], again["operator_runs"]) == (
        verified["run_id"],
        verified["operator_runs"],
    )
    assert len(dispatches) == 2 and len(requests) == 1 and len(identities) == checks + 2
    # 撤权的公司token在原run仍completed时也不得激活；身份/案例漂移是拒绝不是过期。
    monkeypatch.setattr(
        environment_trial,
        "identity",
        lambda *a: (_ for _ in ()).throw(environment_trial.TrialRefused("REVOKED")),
    )
    with pytest.raises(RuntimeError):
        trial.complete(ctx, {"operation": doc["id"], "spec": spec, "trials": trials})
    monkeypatch.setattr(environment_trial, "identity", lambda *a: scope(tenant="TENANT-A"))
    with pytest.raises(ValueError, match="identity changed"):
        trial.complete(ctx, {"operation": doc["id"], "spec": spec, "trials": trials})
    monkeypatch.setattr(environment_trial, "identity", identity_stub)
    file = ctx.settings.data_home / "environment-publications" / (doc["id"] + ".order.trial.json")
    intent = json.loads(file.read_text())
    intent["case_sha256"] = "0" * 64
    write_private_text(file, json.dumps(intent))
    with pytest.raises(ValueError, match="another operation"):
        trial.complete(ctx, {"operation": doc["id"], "spec": spec, "trials": trials})


def test_reconfirm_uses_persisted_anchors_after_lease_loss_without_replay(target):
    ctx, doc, _, _, caller, requests = target
    started, result = finish(target)
    assert result["state"] == "passed" and result["anchors"]["doc"]
    first = result["observed_at"]
    ctx.consumer_candidate_trials.leases.clear()
    time.sleep(0.01)
    again = trial.read(
        ctx,
        {
            "operation": doc["id"],
            "trial_id": started["trial_id"],
            "expected_reference": "ref-real",
        },
    )
    assert again["state"] == "passed" and again["observed_at"] > first
    assert again["run_id"] == result["run_id"] and again["anchors"] == result["anchors"]
    assert len(requests) == 1
    # 撤权身份与锚点缺失各自拒绝；复验不把「查不到证据」当通过。
    caller[0] = _Resolver().resolve("token-a", required_scope="aiops:orders:read")
    with pytest.raises(ValueError, match="identity changed"):
        trial.read(
            ctx,
            {
                "operation": doc["id"],
                "trial_id": started["trial_id"],
                "expected_reference": "ref-real",
            },
        )
    caller[0] = _Resolver().resolve("token-b", required_scope="aiops:orders:read")
    receipt = (
        ctx.settings.data_home / "environment-publications" / (doc["id"] + ".consumer-verification.json")
    )
    receipt.unlink()
    with pytest.raises(ValueError, match="unavailable"):
        trial.read(
            ctx,
            {
                "operation": doc["id"],
                "trial_id": started["trial_id"],
                "expected_reference": "ref-real",
            },
        )


def test_complete_returns_expired_verdict_when_release_or_case_window_closed(target, monkeypatch, tmp_path):
    ctx, doc, spec, case, _, _ = target
    finish(target)
    payload = {"operation": doc["id"], "spec": spec, "trials": {}}
    release_file = ctx.settings.data_home / "environment-publications" / (doc["id"] + ".release.json")
    original = release_file.read_text()
    doc["expires_at"] = time.time() - 1
    write_private_text(release_file, json.dumps(doc))
    assert trial.complete(ctx, payload) == {
        "operation": doc["id"],
        "state": "expired",
        "error_code": "ENVIRONMENT_PUBLICATION_VERIFICATION_EXPIRED",
    }
    # 写回原字节：doc指纹是锚点一部分，重算时间会把它变成另一份发行物。
    write_private_text(release_file, original)
    # 真实load_case按窗口判定分终态：expires_at越过只有CaseExpired入verdict；
    # 形状无效/篡改（同一公开error_code）仍是拒绝，不吞成时间过期。
    file = tmp_path / "validation-cases" / (spec["case_ref"] + ".json")
    file.parent.mkdir(mode=0o700)
    monkeypatch.setattr(trial.business, "case_file", lambda *a: file)
    monkeypatch.setattr(trial.business, "load_case", REAL_LOAD_CASE)
    body = {
        "environment": spec["environment"],
        "tenant_id": spec["tenant_id"],
        "expires_at": time.time() - 1,
        "operator_token": case.get("operator_token", "synthetic"),
        "consumer_session": case["consumer_session"],
        "cases": case["cases"],
    }
    write_private_text(file, json.dumps(body))
    assert trial.complete(ctx, payload)["state"] == "expired"
    # 超出允许上限的未来期限属无效输入而非已过期：拒绝以便修正输入后重核，
    # 不落不可逆终态。
    body["expires_at"] = time.time() + 7200
    write_private_text(file, json.dumps(body))
    with pytest.raises(trial.business.ValidationRefused):
        trial.complete(ctx, payload)
    body["expires_at"] = time.time() + 600
    del body["consumer_session"]
    write_private_text(file, json.dumps(body))
    with pytest.raises(trial.business.ValidationRefused):
        trial.complete(ctx, payload)
    body["consumer_session"] = case["consumer_session"]
    body["cases"] = {"consumer": dict(case["cases"]["consumer"], reference_id="ref-other")}
    write_private_text(file, json.dumps(body))
    with pytest.raises(ValueError):
        trial.complete(ctx, payload)


def test_legacy_live_path_without_anchors_still_reads_and_upgrades_receipt(target):
    ctx, doc, _, _, _, _ = target
    started, result = finish(target)
    assert result["state"] == "passed"
    receipt = (
        ctx.settings.data_home / "environment-publications" / (doc["id"] + ".consumer-verification.json")
    )
    legacy = json.loads(receipt.read_text())
    del legacy["anchors"]
    write_private_text(receipt, json.dumps(legacy))
    # 活租约内的旧格式回执照常沿live路径读回；通过即升级写入真实锚点。
    again = trial.read(
        ctx,
        {
            "operation": doc["id"],
            "trial_id": started["trial_id"],
            "expected_reference": "ref-real",
        },
    )
    assert again["state"] == "passed" and again["anchors"]["doc"]
    # 租约失活后无首证锚点一律拒绝：旧任务走页面恢复，不迁移伪锚点。
    ctx.consumer_candidate_trials.leases.clear()
    write_private_text(receipt, json.dumps(legacy))
    with pytest.raises(ValueError, match="unavailable"):
        trial.read(
            ctx,
            {
                "operation": doc["id"],
                "trial_id": started["trial_id"],
                "expected_reference": "ref-real",
            },
        )


def test_same_conversation_followup_after_publication_uses_original_scope(target, dual, monkeypatch):
    # 原TCP完整用例的同会话需求独立于页面状态；复用同一运行入口，不制造第二聊天实现。
    import httpx

    from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore
    from aiops_diagnostics.identity.caller_auth import RegisteredCallerResolver
    from aiops_diagnostics.onboarding.registry import EnvironmentRegistry

    ctx, doc, _, _, _, observed = target
    registry = EnvironmentRegistry(ctx.settings.environment_registry_file, "env-a")
    ctx.runtime.environment_registry = registry
    ctx.caller_resolver = RegisteredCallerResolver(_Resolver(), registry)
    routes = ChatRouteBindingStore(ctx.settings.chat_route_bindings_file)
    routes.retract(
        environment="env-a",
        tenant_id="TENANT-A",
        entry="consumer",
        scenario="consumer_service",
        expected_revision=1,
    )
    ctx.settings.consumer_chatflow_enabled = True
    ctx.settings.knowledge_delegation_file = "configured-private-file"
    _wire_published_consumer(ctx, observed, monkeypatch)
    release.operation(ctx, doc, "publish")
    body = environment_registry.load(ctx.settings.environment_registry_file)
    body["environments"][0]["tenants"][1]["enabled"] = True
    environment_registry.apply(
        __import__("pathlib").Path(ctx.settings.environment_registry_file),
        body["environments"],
        expected_revision=body["revision"],
        actor="fixture",
        managers=[],
    )
    url, headers = (
        dual.f["gateway_base"] + "/v1/assistant/questions",
        {"Authorization": "Bearer token-b", "X-Business-Entry": "consumer"},
    )
    conversation = None
    for question in ("查询 ORDER-B-2 以及充电方法", "刚才的订单继续解释一下"):
        response = httpx.post(
            url,
            headers=headers,
            json={"question": question, **({"conversation_id": conversation} if conversation else {})},
        )
        assert response.status_code == 202, response.text
        value = response.json()
        conversation = value["conversation_id"]
        for _ in range(100):
            final = httpx.get(url + "/" + value["qa_id"], headers=headers)
            if final.json().get("status") not in {"queued", "running"}:
                break
            time.sleep(0.01)
        assert final.json()["status"] == "completed", final.text
    assert len(observed) == 2
    history = observed[-1]["history"]
    assert history and history[0]["order_ids"] == ["ORDER-B-2"]
    assert (
        httpx.post(
            url,
            headers={**headers, "Authorization": "Bearer token-a"},
            json={"question": "继续", "conversation_id": conversation},
        ).status_code
        == 404
    )


def test_installer_invokes_real_cli_subprocess_without_recovering_running_jobs(
    prepared, tmp_path, monkeypatch
):
    import os
    import subprocess
    import sys
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from pathlib import Path

    from tooling.test_environment_publication_install import publication as installer

    from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore
    from aiops_diagnostics.knowledge.knowledge_delegation import credential, identifier

    ctx, doc = prepared
    doc["expires_at"] = time.time() + 900
    routes = ChatRouteBindingStore(ctx.settings.chat_route_bindings_file)
    routes.retract(
        environment="env-a",
        tenant_id="TENANT-A",
        entry="consumer",
        scenario="consumer_service",
        expected_revision=1,
    )
    # 模拟中央只读目录HTTP；目标子进程使用真实委派客户端，不带Console key。
    scope = ("env-a", "TENANT-B", doc["workspace_id"], doc["apps"]["consumer"]["app_id"], "kb-own", 1.0)
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            calls.append(self.path)
            assert self.path == "/v1/dify/knowledge"
            assert self.headers["Authorization"] == "Bearer " + credential("synthetic-central", scope)
            body = json.dumps(
                {"knowledge_items": [{"knowledge_id": identifier(scope), "knowledge_base_ids": ["kb-own"]}]}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    knowledge = tmp_path / "private-knowledge/read.json"
    write_private_text(
        knowledge,
        json.dumps(
            {
                "schema": "aiops-knowledge-delegation/1",
                "base_url": f"http://127.0.0.1:{server.server_port}",
                "capabilities": [
                    {"knowledge_id": identifier(scope), "token": credential("synthetic-central", scope)}
                ],
            }
        ),
    )
    profiles = json.loads(Path(ctx.settings.operator_profiles_file).read_text())
    profiles["profiles"][0]["model"]["name"] = "synthetic-model"
    profiles["profiles"][0]["consumer_models"] = [{**profiles["profiles"][0]["model"], "name": "aiops-api"}]
    Path(ctx.settings.operator_profiles_file).write_text(json.dumps(profiles))
    qa = ctx.store.create_assistant_question("scope-existing", "existing in-flight", tenant_id="TENANT-A")
    state, app_root = tmp_path / "installer-state", tmp_path / "installer-root"
    (state / "gateway").mkdir(mode=0o700, parents=True)
    # 保留同一真实数据库，但按原安装器形状放到state/gateway；不可手工对齐data_home。
    import sqlite3

    db_target = state / "gateway/gateway.db"
    with sqlite3.connect(ctx.settings.database_file) as source, sqlite3.connect(db_target) as destination:
        source.backup(destination)
    db_target.chmod(0o600)
    (state / "keys").mkdir(mode=0o700)
    write_private_text(state / "keys" / (doc["apps"]["consumer"]["app_id"] + ".key"), "synthetic-app-key")
    app_root.mkdir(mode=0o700)
    (app_root / "publication-tasks" / doc["id"]).mkdir(mode=0o700, parents=True)
    installed = app_root / "installed.json"
    write_private_text(installed, json.dumps({"environment": "env-a"}))
    # 真实CLI里只有root fd/固定路径的宿主所有权断言用合成边界；版本/route/授权/Gateway合同不替换。
    harness = tmp_path / "cli-host-fixture.py"
    harness.write_text("""import os,sys
from pathlib import Path as ActualPath
from types import SimpleNamespace
from aiops_diagnostics import admin_cli
from typer.main import get_command
command=get_command(admin_cli.admin_app)
original_stat=os.fstat
original_path_stat=ActualPath.stat
original_symlink=ActualPath.is_symlink
def path_stat(self,*args,**kwargs):
 if str(self)=="/opt/aiops-access-env-a/installed.json":
  return original_path_stat(ActualPath(os.environ["SYNTHETIC_INSTALLED"]),*args,**kwargs)
 return original_path_stat(self,*args,**kwargs)
ActualPath.stat=path_stat
def is_symlink(self):
 if str(self)=="/opt/aiops-access-env-a/installed.json":return False
 return original_symlink(self)
ActualPath.is_symlink=is_symlink
fds={int(sys.argv[sys.argv.index(key)+1]) for key in ("--receipt-fd","--release-fd")}
def simulated_root_fd(fd):
 value=original_stat(fd)
 if fd not in fds:return value
 return SimpleNamespace(st_uid=0,st_mode=value.st_mode,st_nlink=value.st_nlink,
                        st_dev=value.st_dev,st_ino=value.st_ino)
os.fstat=simulated_root_fd
command()
""")
    env = {key: value for key, value in os.environ.items() if not key.startswith("AIOPS_")}
    env.update(
        PYTHONPATH=str(Path.cwd() / "src"),
        SYNTHETIC_INSTALLED=str(installed),
        AIOPS_GATEWAY_ENVIRONMENT="env-a",
        AIOPS_GATEWAY_EXECUTION_ENVIRONMENT="env-a",
        AIOPS_GATEWAY_SERVER_CONFIG_FILE=str(ctx.settings.server_config_file),
        AIOPS_GATEWAY_ENVIRONMENT_REGISTRY_FILE=ctx.settings.environment_registry_file,
        AIOPS_GATEWAY_OPERATOR_PROFILES_FILE=ctx.settings.operator_profiles_file,
        AIOPS_GATEWAY_DIFY_CHAT_BASE_URL=ctx.settings.dify_chat_base_url,
        AIOPS_GATEWAY_KNOWLEDGE_DELEGATION_FILE=str(knowledge),
    )

    def command(*args, **kwargs):
        start = args.index("environment-release")
        # 原environment_args中的env -i与路径派生被实际执行；仅runuser和root fd断言为宿主替身。
        environment_start = args.index("/usr/bin/env")
        cli = args.index(str(app_root / "current/venv/bin/aiops-admin"))
        original_env = list(args[environment_start:cli])
        result = subprocess.run(
            [
                *original_env,
                *[
                    key + "=" + value
                    for key, value in env.items()
                    if key.startswith("AIOPS_") or key in {"PYTHONPATH", "SYNTHETIC_INSTALLED"}
                ],
                sys.executable,
                str(harness),
                *args[start:],
            ],
            env={"PATH": os.environ["PATH"]},
            text=True,
            stderr=subprocess.STDOUT,
            timeout=30,
            stdout=subprocess.PIPE,
            **kwargs,
        )
        assert result.returncode == 0, result.stdout
        return result.stdout

    inst = SimpleNamespace(
        state=state,
        root=app_root,
        user="synthetic-service",
        environment="env-a",
        config=Path(ctx.settings.server_config_file).parent,
        environment_args=lambda root: installer.install.Installer.environment_args(inst, root),
        account=SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid()),
        command=command,
        config_snapshot_bytes=lambda raw, path: write_private_text(path, raw.decode()),
    )
    monkeypatch.setattr(installer.install, "trusted", lambda path, **kw: None)
    monkeypatch.setattr(installer.os, "chown", lambda *a: None)
    # 旧已受理作业的存储生命周期不可被短命CLI当重启恢复掉。
    try:
        prepared = installer.invoke(inst, doc, "prepare")
        derived = subprocess.check_output(
            [
                *installer.install.Installer.environment_args(inst, state),
                "PYTHONPATH=" + str(Path.cwd() / "src"),
                sys.executable,
                "-c",
                "import json;from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings;"
                "from aiops_diagnostics.onboarding.release_trial import document;"
                "from types import SimpleNamespace;s=GatewayServerSettings.from_env();"
                f"d=document(SimpleNamespace(settings=s),{doc['id']!r});"
                "print(json.dumps({'id':d['id'],'data_home':str(s.data_home)}))",
            ],
            text=True,
        )
        assert json.loads(derived)["data_home"] == str(state / "gateway")
        assert json.loads(derived)["id"] == doc["id"]
        verification = state / "gateway/environment-publications" / (doc["id"] + ".verification.json")
        write_private_text(verification, json.dumps({"operation": doc["id"]}))
        assert (
            verification.parent
            == release.record_path(SimpleNamespace(data_home=state / "gateway"), doc["id"]).parent
        )
        published = installer.invoke(inst, doc, "publish")
        assert published["routes"] == {"operator": 1, "consumer": 1}
        assert installer.invoke(inst, doc, "observe")["phase"] == "published"
        restored = installer.invoke(inst, doc, "restore")
        assert restored["restored_routes"] == {"operator": 2, "consumer": 2}
        from aiops_diagnostics.gateway.gateway_store import GatewayStore

        assert (
            GatewayStore(db_target).get_assistant_question(qa["qa_id"], "scope-existing")["status"]
            == qa["status"]
        )
        assert prepared["versions"] == restored["versions"] and calls
    finally:
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()


@pytest.mark.parametrize("observed", ["completed", "running", "failed"])
def test_operator_handoff_resume_reads_edge_without_replaying(target, monkeypatch, observed):
    from aiops_diagnostics.onboarding import trial_runtime

    ctx, doc, spec, case, *_ = target
    doc["installed"]["runtime_sha256"] = "a" * 64
    spec["installed"] = dict(doc["installed"])
    case["cases"]["order"] = {"question": "test"}
    case["operator_token"] = "fixture"
    payload = {"operation": doc["id"], "spec": spec, "capability": "order"}
    # 安装身份与案例在此用固定输入；真实受权回读由 edge trial 测试覆盖。
    monkeypatch.setattr(trial, "document", lambda *_: doc)
    starts = []

    def open_once(*_):
        starts.append(True)
        return {
            "trial_id": "qa-fixture",
            "status": "awaiting_control",
            "candidate": {"candidate_token": "oct_fixture"},
        }

    monkeypatch.setattr(trial_runtime, "start", open_once)
    opened = trial.start_operator(ctx, payload)
    path = trial.trial_path(ctx, doc["id"], "order")
    assert opened["candidate"] and "oct_fixture" not in path.read_text()
    reads = []

    def read(_, value):
        reads.append(value)
        return {"status": observed}

    monkeypatch.setattr(trial_runtime, "read", read)
    if observed == "completed":
        result = trial.start_operator(ctx, payload)
        assert result == {"trial_id": "qa-fixture", "status": "completed"}
        assert json.loads(path.read_text())["result"] == result
    else:
        with pytest.raises(ValueError, match="formal operator start unconfirmed or changed"):
            trial.start_operator(ctx, payload)
        assert json.loads(path.read_text())["result"]["status"] == "awaiting_control"
    assert starts == [True] and reads == [
        {"app_id": doc["apps"]["operator"]["app_id"], "trial_id": "qa-fixture"}
    ]


@pytest.mark.parametrize("outcome", ["completed", "identity", "evidence", "expiry"])
def test_formal_consumer_edge_handoff(target, tmp_path, monkeypatch, outcome):
    import shutil
    import socket
    from pathlib import Path

    from execution.test_scoped_agent_runner import _provider
    from fastapi.testclient import TestClient
    from gateway.test_native_turn_relay import serving
    from gateway.test_remote_tool_endpoint import _make_edge_app

    from aiops_diagnostics.common.http_auth import build_internal_token_headers
    from aiops_diagnostics.common.local_trial_dispatch import local_proof

    old, doc, spec, case, caller, calls = target
    env, tenant = doc["environment"], doc["tenant_id"]
    edge_app, es, store = _make_edge_app(
        tmp_path / "edge",
        environment=env,
        tenant_id=tenant,
        tenant_enabled=False,
        with_consumer_binding=False,
    )
    center_app, cs, _ = _make_edge_app(
        tmp_path / "center",
        role="control-plane",
        environment="41",
        tenant_id=tenant,
        dify_publish_api_key="test-control-key",
        with_consumer_binding=False,
    )
    edge, center = edge_app.state.gateway, center_app.state.gateway
    es.environment_task_key = cs.environment_task_key = "task-key"
    es.internal_token_secret = cs.internal_token_secret = "shared-internal-secret"
    shutil.copytree(
        old.settings.data_home / "environment-publications", es.data_home / "environment-publications"
    )
    es.chat_dify_key_dir = old.settings.chat_dify_key_dir
    monkeypatch.setattr(edge.runtime, "_require_chat_order_visible", old.runtime._require_chat_order_visible)
    center.agent_manager.allowed_models = {"aiops-api"}
    center.runtime._native_model_transport = lambda _: (_provider(), "test-model-key")
    _wire_published_consumer(center, calls, monkeypatch)
    assert not getattr(edge.runtime, "_native_model_transport", None) and not getattr(
        edge.runtime, "_native_model_step", None
    )

    def post(client, settings, body, *, proof=True):
        raw = json.dumps(body).encode()
        headers = build_internal_token_headers(settings.environment_task_key, 300, int(time.time()))
        with local_proof(settings, raw) as nonce:
            if proof:
                headers["X-AIOps-Local-Dispatch"] = nonce
            return client.post("/v1/internal/environment-trial", content=raw, headers=headers)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        path = Path(cs.environment_registry_file)
        registry = json.loads(path.read_text())
        row = registry["environments"][0]
        row.update(id=env, enabled=False, gateway_url=f"http://127.0.0.1:{sock.getsockname()[1]}")
        row["tenants"][0]["enabled"] = False
        write_private_text(path, json.dumps(registry))
        if outcome == "expiry":
            case["expires_at"] = time.time() + 0.5
        with (
            serving(edge_app, sock),
            TestClient(edge_app, client=("127.0.0.1", 3200)) as ec,
            TestClient(center_app, client=("127.0.0.1", 3201)) as cc,
        ):
            start = {"action": "publication-trial-start", "operation": doc["id"], "spec": spec}
            assert post(ec, es, start, proof=False).status_code == 403
            response = post(ec, es, start)
            assert response.status_code == 200, response.text
            opened = response.json()
            trial_id = opened["trial_id"]
            candidate = opened["candidate"]
            assert case["consumer_session"] not in response.text
            assert "candidate" not in trial.trial_path(edge, doc["id"], "consumer").read_text()
            assert edge.agent_run_store.by_qa(trial_id).run_id == opened["run_id"]
            assert edge.runtime.get_trial(caller[0], trial_id)["status"] == "running"
            if outcome == "expiry":
                deadline = time.monotonic() + 3
                while trial_id in edge.release_consumer_leases and time.monotonic() < deadline:
                    time.sleep(0.02)
            else:
                from aiops_diagnostics.onboarding import release_consumer_broker as broker

                descriptor = {k: v for k, v in candidate.items() if k != "candidate_token"}
                # 仅持有效租约令牌但缺签名或签名被篡改，不得认领或取数。
                unsigned = ec.post(
                    "/v1/internal/consumer-data/agent",
                    headers={"Authorization": "Bearer " + candidate["candidate_token"]},
                    json={
                        "action": "claim",
                        "candidate": descriptor,
                        "descriptor_sha256": broker.descriptor_sha256(descriptor),
                    },
                )
                assert unsigned.status_code == 403 and edge.release_consumer_leases[trial_id].state == "open"
                bad_sig = ec.post(
                    "/v1/internal/consumer-data/agent",
                    headers={
                        "Authorization": "Bearer " + candidate["candidate_token"],
                        broker.TIMESTAMP_HEADER: str(int(time.time())),
                        broker.SIGNATURE_HEADER: "0" * 64,
                    },
                    json={
                        "action": "claim",
                        "candidate": descriptor,
                        "descriptor_sha256": broker.descriptor_sha256(descriptor),
                    },
                )
                assert bad_sig.status_code == 403 and edge.release_consumer_leases[trial_id].state == "open"
                # 混合拒答记录后仍成功读取 status + knowledge 时，规范化证据摘要保持一致。
                assert broker.evidence_digest(
                    [
                        {"tool": "orders", "arguments": {}, "result": {"status": "refused"}},
                        {"tool": "status", "arguments": {"order_no": "O1"}, "result": {"status": "found"}},
                    ],
                    {"blocks": []},
                ) == broker.evidence_digest(
                    [{"tool": "status", "arguments": {"order_no": "O1"}, "result": {"status": "found"}}],
                    {"blocks": []},
                )
                run = {"action": "publication-consumer-run", **candidate}
                assert post(cc, cs, run, proof=False).status_code == 403 and not calls
                result = post(cc, cs, run).json()
                assert result["status"] == "succeeded", result
                assert len(calls) == 1 and post(cc, cs, run).json()["status"] == "failed" and len(calls) == 1
                if outcome == "identity":
                    caller[0] = _Resolver().resolve("token-a", required_scope="aiops:orders:read")
                if outcome == "evidence":
                    result["evidence_sha256"] = "0" * 64
                complete = {
                    "action": "publication-consumer-complete",
                    "candidate": {k: v for k, v in candidate.items() if k != "candidate_token"},
                    "candidate_token": candidate["candidate_token"],
                    **{k: v for k, v in result.items() if k not in {"trial_id", "run_id"}},
                }
                assert post(ec, es, complete, proof=False).status_code == 403
                response = post(ec, es, complete)
                if outcome == "completed":
                    assert response.status_code == 200, response.text
                    resumed = post(ec, es, start).json()
                    assert resumed["status"] == "completed" and "candidate" not in resumed
                    assert trial.read(edge, {"operation": doc["id"], **resumed})["state"] == "passed"
                else:
                    assert response.status_code == 403
            assert not edge.release_consumer_leases
            with store._connection() as db:
                assert (
                    db.execute(
                        "SELECT COUNT(*) FROM agent_runs WHERE state IN ('issued','running')"
                    ).fetchone()[0]
                    == 0
                )
                assert (
                    db.execute(
                        "SELECT COUNT(*) FROM async_jobs WHERE status IN ('queued','running')"
                    ).fetchone()[0]
                    == 0
                )
                assert db.execute(
                    "SELECT status FROM async_jobs WHERE diagnosis_id=?", (trial_id,)
                ).fetchone()[0] == ("completed" if outcome == "completed" else "failed")


def test_release_consumer_read_rechecks_order_ownership_after_cpms(target, monkeypatch):
    from aiops_diagnostics.data import charging_status

    ctx, doc, spec, case, _, _ = target
    adapter = trial.LocalConsumer(ctx, doc, spec, case)
    order = adapter.scope["order_no"]
    visible = [True]

    def check_visible(_caller, candidate_order):
        if not visible[0] or candidate_order != order:
            raise ValueError("order ownership revoked")

    def read_and_revoke(*_a, **_kw):
        visible[0] = False
        return {"orderNo": order, "status": 1, "secret_marker": "never-cross-host"}

    monkeypatch.setattr(ctx.runtime, "_require_chat_order_visible", check_visible)
    monkeypatch.setattr(charging_status, "read_charging_status", read_and_revoke)
    with pytest.raises(ValueError, match="order ownership revoked"):
        adapter.read("status", order)
