"""D33限定候选运行：本机管理鉴权、错主体/漂移拒绝和原准入保持。"""

import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from operations.test_onboarding_v21_wizard_worker import published_consumer_dsl  # noqa: F401

from aiops_diagnostics.common.http_auth import build_internal_token_headers
from aiops_diagnostics.identity.scope_context import DataScope, ScopeContext, SubjectRecord
from aiops_diagnostics.onboarding import trial as trial_router
from aiops_diagnostics.onboarding import trial_runtime as trial


def scope(tenant="same"):
    subject = SubjectRecord(b_user_id="user", tenant_id=tenant, user_type="1")
    return ScopeContext.build(
        caller=subject,
        subject=subject,
        delegated=False,
        effective_tenant_id=tenant,
        data_scope=DataScope(type="all"),
        roles=frozenset(),
        permissions=frozenset(),
    )


@pytest.fixture
def environment(monkeypatch):
    context = SimpleNamespace(
        settings=SimpleNamespace(environment_task_key="synthetic-key", environment_registry_file="fixture"),
        operator_cpms=SimpleNamespace(),
        runtime=SimpleNamespace(_trial_operator_scope=None),
    )
    target = SimpleNamespace(cpms_base_url="https://cpms.example", proxy_base_url="https://node.example")
    binding = SimpleNamespace(environment="test", app_id="app")
    current = {"scope": scope(), "target": (target, binding, "fixed-manifest", {"tenant_id": "same"})}
    monkeypatch.setattr(trial, "target", lambda *a: current["target"])
    monkeypatch.setattr(trial, "identity", lambda *a: current["scope"])
    attempts = []

    def start(*args, **kw):
        attempts.append(kw)
        assert kw["candidate"] is True and kw["trial_manifest"] == "fixed-manifest"
        assert kw["authorize"]().effective_tenant_id == "same"
        return {"qa_id": "qa-fixture", "status": "running"}

    context.operator_cpms.start = start
    app = FastAPI()
    trial_router.register(app, context)
    return context, current, attempts, app


def test_candidate_request_rechecks_scope_and_manifest_without_publishing(environment):
    context, current, attempts, app = environment
    with TestClient(app, client=("127.0.0.1", 1234)) as client:
        headers = build_internal_token_headers(context.settings.environment_task_key, 300, int(time.time()))
        response = client.post(
            "/v1/internal/environment-trial",
            headers=headers,
            json={
                "action": "start",
                "app_id": "app",
                "runtime_sha256": "a" * 64,
                "company_token": "normal-test-login",
                "question": "查充电问题",
            },
        )
    assert response.status_code == 200 and response.json()["activated"] is False
    assert len(attempts) == 1
    current["scope"] = scope("other")
    with pytest.raises(trial.TrialRefused):
        attempts[0]["authorize"]()


@pytest.mark.parametrize("refusal", ["nonlocal", "missing-key", "wrong-scope", "extra", "duplicate", "array"])
def test_management_refusals_never_issue_a_run(environment, refusal):
    context, current, attempts, app = environment
    address = "203.0.113.10" if refusal == "nonlocal" else "127.0.0.1"
    headers = (
        {}
        if refusal == "missing-key"
        else build_internal_token_headers(context.settings.environment_task_key, 300, int(time.time()))
    )
    payload = dict(
        action="start", app_id="app", runtime_sha256="a" * 64, company_token="normal", question="查故障"
    )
    if refusal == "wrong-scope":
        current["scope"] = scope("other")
    if refusal == "extra":
        payload["tenant_id"] = "same"
    with TestClient(app, client=(address, 1234)) as client:
        if refusal == "duplicate":
            response = client.post(
                "/v1/internal/environment-trial",
                headers=headers,
                content='{"action":"start","action":"read"}',
            )
        elif refusal == "array":
            response = client.post("/v1/internal/environment-trial", headers=headers, json=[])
        else:
            response = client.post("/v1/internal/environment-trial", headers=headers, json=payload)
    assert response.status_code in {401, 403}
    assert attempts == []


def test_window_expires_before_tool_authorization(environment, monkeypatch):
    context, _, attempts, _ = environment
    clock = [10.0]
    monkeypatch.setattr(trial.time, "monotonic", lambda: clock[0])
    trial.start(context, dict(app_id="app", runtime_sha256="a" * 64, company_token="normal", question="查询"))
    clock[0] = 311.0
    with pytest.raises(trial.TrialRefused, match="EXPIRED"):
        attempts[0]["authorize"]()


def test_identity_must_come_from_target_user_info(monkeypatch):
    context = SimpleNamespace(
        settings=SimpleNamespace(server_config_file="fixture"),
        runtime=SimpleNamespace(_trial_operator_scope=None),
    )
    monkeypatch.setattr(
        trial.Settings,
        "from_config",
        lambda _: SimpleNamespace(upms=SimpleNamespace(base_url="https://target.example/upms")),
    )
    requests = []

    def request(spec, **kw):
        requests.append(spec)
        return dict(sysUser=dict(id="real-user", tenantId="tenant", type="1"))

    monkeypatch.setattr(trial, "request_json", request)
    caller = trial.identity(context, "normal-login-token")
    assert caller.subject.b_user_id == "real-user" and caller.effective_tenant_id == "tenant"
    assert requests[0].url == "https://target.example/upms/user/info"
    assert requests[0].follow_redirects is False


@pytest.mark.parametrize("changed", ["scope", "artifact", "expired", "upstream"])
def test_candidate_tool_roundtrip_and_completed_readback_keep_normal_admission_closed(
    tmp_path, monkeypatch, changed
):
    from operations.test_operator_cpms import APP, HEADERS, ORDER, drive_native
    from operations.test_operator_cpms import environment as operator_environment

    from aiops_diagnostics.dify.self_service_store import SelfServiceStore
    from aiops_diagnostics.execution import operator_profiles
    from aiops_diagnostics.gateway import gateway_db
    from aiops_diagnostics.onboarding.registry import RegistryError
    from aiops_diagnostics.operator import operator_cpms

    with operator_environment(tmp_path, monkeypatch) as f:
        settings, context = f["settings"], f["ctx"]
        settings.environment_task_key = "synthetic-candidate-management"
        settings.environment_registry_file = "synthetic-disabled-directory"
        settings.operator_profiles_file = "synthetic-profile"
        profile = "operator-env-a"
        monkeypatch.setattr(
            operator_profiles,
            "profiles",
            lambda _: {
                profile: {
                    "target": {
                        k: v for k, v in f["target"].__dict__.items() if k not in {"app_id", "tenant_id"}
                    }
                }
            },
        )
        SelfServiceStore(f["db"]).register(
            app_id=APP,
            tenant_id="TENANT-A",
            workspace_id="workspace",
            agent_name="candidate",
            profile_id=profile,
            actor="environment-runtime",
            environment="env-a",
        )
        with gateway_db.connection(f["db"], write=True) as db:
            db.execute("DELETE FROM chat_route_bindings")
            db.execute("DELETE FROM dify_app_registry")

        def disabled(_):
            raise RegistryError("TENANT_ENVIRONMENT_NOT_ENABLED")

        context.runtime.environment_registry = SimpleNamespace(require=disabled)
        binding = trial.InstalledCandidate.from_target(f["target"], 1)
        current = {
            "scope": f["resolver"].current,
            "snapshot": (
                f["target"],
                binding,
                context.agent_manager.store.version(
                    f["route"].agent_id, "TENANT-A", f["route"].agent_version_no
                ).snapshot["node_manifest"],
                {"tenant_id": "TENANT-A"},
                ("config", "registry"),
            ),
        }
        monkeypatch.setattr(trial, "target", lambda *a: current["snapshot"])

        def identity(*_):
            if current.get("unavailable"):
                raise trial.TrialRefused("ENVIRONMENT_TRIAL_LOGIN_REQUIRED")
            return current["scope"]

        monkeypatch.setattr(trial, "identity", identity)

        def model(messages):
            result = yield "cpms_order_detail", {"order_no": ORDER}
            assert result["status"] == "found"
            return "这笔订单的中止记录为通信中断，仍需核对设备日志。"

        drive_native(f, model)
        headers = build_internal_token_headers(settings.environment_task_key, 300, int(time.time()))
        with TestClient(f["app"], client=("127.0.0.1", 1234)) as client:
            response = client.post(
                "/v1/internal/environment-trial",
                headers=headers,
                json={
                    "action": "start",
                    "app_id": APP,
                    "runtime_sha256": "a" * 64,
                    "company_token": "operator-private",
                    "question": "查一下订单" + ORDER + "为何停止",
                },
            )
            assert response.status_code == 200, response.text
            qa_id = response.json()["trial_id"]
            run = context.agent_run_store.by_qa(qa_id)
            future = context.runtime._futures.get(qa_id)
            if future:
                future.result(timeout=10)
            assert run.run_id not in context.operator_cpms.tasks
            response = client.post(
                "/v1/internal/environment-trial",
                headers=headers,
                json={
                    "action": "read",
                    "app_id": APP,
                    "trial_id": qa_id,
                },
            )
            assert response.status_code == 200, response.text
            assert response.json()["status"] == "completed", response.text
            assert "通信中断" in response.json()["result"]["blocks"][0]["text"]
            for suffix in ("", "/events"):
                public = f["client"].get(f"/v1/assistant/questions/{qa_id}{suffix}", headers=HEADERS)
                assert public.status_code == 403
                assert public.json()["error"]["code"] == "OPERATOR_TRIAL_SCOPE_MISMATCH"
            with pytest.raises(operator_cpms.OperatorRefused):
                context.operator_cpms.authorize_readback(
                    current["scope"], qa_id, "operator-private", candidate_authorize=lambda: current["scope"]
                )
            if changed == "scope":
                current["scope"] = replace(
                    current["scope"], data_scope=DataScope(type="organ", site_ids=()), scope_fingerprint=""
                )
            elif changed == "artifact":
                current["snapshot"] = (*current["snapshot"][:4], ("changed", "registry"))
            elif changed == "upstream":
                current["unavailable"] = True
            else:
                authorize, bearer, _, target = context.operator_cpms.candidate_authorizations[run.run_id]
                context.operator_cpms.candidate_authorizations[run.run_id] = (authorize, bearer, -1, target)
            refused = client.post(
                "/v1/internal/environment-trial",
                headers=headers,
                json={
                    "action": "read",
                    "app_id": APP,
                    "trial_id": qa_id,
                },
            )
            assert refused.status_code == 403 and "result" not in refused.json()
        with gateway_db.connection(f["db"]) as db:
            assert db.execute("SELECT count(*) FROM chat_route_bindings").fetchone()[0] == 0
            assert db.execute("SELECT count(*) FROM dify_app_registry").fetchone()[0] == 0


def test_ordinary_chat_cancel_refuses_live_candidate_without_mutating_state(tmp_path, monkeypatch):
    import threading

    from operations.test_operator_cpms import APP, HEADERS, ORDER, drive_native
    from operations.test_operator_cpms import environment as operator_environment

    from aiops_diagnostics.dify.self_service_store import SelfServiceStore
    from aiops_diagnostics.execution import operator_profiles
    from aiops_diagnostics.gateway import gateway_db
    from aiops_diagnostics.onboarding.registry import RegistryError

    with operator_environment(tmp_path, monkeypatch) as f:
        settings, context = f["settings"], f["ctx"]
        settings.environment_task_key = "synthetic-candidate-management"
        settings.environment_registry_file = "synthetic-disabled-directory"
        settings.operator_profiles_file = "synthetic-profile"
        profile = "operator-env-a"
        monkeypatch.setattr(
            operator_profiles,
            "profiles",
            lambda _: {
                profile: {
                    "target": {
                        k: v for k, v in f["target"].__dict__.items() if k not in {"app_id", "tenant_id"}
                    }
                }
            },
        )
        SelfServiceStore(f["db"]).register(
            app_id=APP,
            tenant_id="TENANT-A",
            workspace_id="workspace",
            agent_name="candidate",
            profile_id=profile,
            actor="environment-runtime",
            environment="env-a",
        )
        with gateway_db.connection(f["db"], write=True) as db:
            db.execute("DELETE FROM chat_route_bindings")
            db.execute("DELETE FROM dify_app_registry")

        def disabled(_):
            raise RegistryError("TENANT_ENVIRONMENT_NOT_ENABLED")

        context.runtime.environment_registry = SimpleNamespace(require=disabled)
        binding = trial.InstalledCandidate.from_target(f["target"], 1)
        snapshot = (
            f["target"],
            binding,
            context.agent_manager.store.version(
                f["route"].agent_id, "TENANT-A", f["route"].agent_version_no
            ).snapshot["node_manifest"],
            {"tenant_id": "TENANT-A"},
            ("config", "registry"),
        )
        monkeypatch.setattr(trial, "target", lambda *a: snapshot)
        monkeypatch.setattr(trial, "identity", lambda *_: f["resolver"].current)

        ordinary = context.store.create_assistant_question(
            f["resolver"].current.scope_fingerprint, "ordinary"
        )
        entered = threading.Event()
        release = threading.Event()

        def model(messages):
            entered.set()
            assert release.wait(timeout=10)
            result = yield "cpms_order_detail", {"order_no": ORDER}
            assert result["status"] == "found"
            return "候选验证在普通取消拒绝后仍正常完成。"

        drive_native(f, model)
        headers = build_internal_token_headers(settings.environment_task_key, 300, int(time.time()))
        with TestClient(f["app"], client=("127.0.0.1", 1234)) as client:
            start_resp = client.post(
                "/v1/internal/environment-trial",
                headers=headers,
                json={
                    "action": "start",
                    "app_id": APP,
                    "runtime_sha256": "a" * 64,
                    "company_token": "operator-private",
                    "question": "查一下订单" + ORDER + "为何停止",
                },
            )
            assert start_resp.status_code == 200, start_resp.text
            qa_id = start_resp.json()["trial_id"]
            assert entered.wait(timeout=5)

            def assert_history():
                for params in ({}, {"limit": 1}):
                    history = f["client"].get("/v1/assistant/questions", params=params, headers=HEADERS)
                    assert history.status_code == 200
                    assert [row["qa_id"] for row in history.json()["questions"]] == [ordinary["qa_id"]]

            assert_history()

            # Ordinary chat cancel MUST return 403 WITHOUT cancelling the QA or revoking its run!
            cancel_resp = f["client"].post(f"/v1/assistant/questions/{qa_id}/cancel", headers=HEADERS)
            assert cancel_resp.status_code == 403, cancel_resp.text
            assert cancel_resp.json()["error"]["code"] == "OPERATOR_TRIAL_SCOPE_MISMATCH"
            qa_row = context.runtime.store.get_assistant_question(
                qa_id, f["resolver"].current.scope_fingerprint
            )
            assert qa_row is not None and qa_row["status"] != "cancelled"
            run_row = context.agent_run_store.by_qa(qa_id)
            assert run_row is not None and run_row.state != "revoked"

            release.set()
            future = context.runtime._futures.get(qa_id)
            if future:
                future.result(timeout=10)
            read_resp = client.post(
                "/v1/internal/environment-trial",
                headers=headers,
                json={"action": "read", "app_id": APP, "trial_id": qa_id},
            )
            assert read_resp.status_code == 200, read_resp.text
            assert read_resp.json()["status"] == "completed", read_resp.text
            context.operator_cpms._expire_candidate(run_row.run_id)
            assert_history()


def test_installed_trial_uses_private_model_only_for_an_authorized_unconfigured_runner(tmp_path, monkeypatch):
    import json
    import threading

    from aiops_diagnostics.common.config import AgentSettings, ProviderConfig
    from aiops_diagnostics.common.private_files import write_private_text
    from aiops_diagnostics.execution import operator_profiles
    from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
    from aiops_diagnostics.gateway import native_agent_runtime
    from aiops_diagnostics.operator.cpms_task_store import CANDIDATE_PREFIX
    from aiops_diagnostics.operator.operator_cpms import OperatorRefused

    binding = SimpleNamespace(key=CANDIDATE_PREFIX + "app", environment="test")
    run = SimpleNamespace(run_id="run_candidate", chat_binding=binding.key, scope_fingerprint="scope")

    def authorize():
        return SimpleNamespace(scope_fingerprint="scope")

    service = SimpleNamespace(
        lock=threading.RLock(),
        candidate_authorizations={run.run_id: (authorize, "fixture", time.monotonic() + 30, binding)},
    )
    credential = write_private_text(
        tmp_path / "operator-model.json",
        json.dumps(
            {
                "endpoint_url": "https://model.example/v1",
                "api_key": "fixture",
            }
        ),
    )
    runtime = SimpleNamespace(
        gateway_settings=SimpleNamespace(role="control-plane"),
        diagnostic_settings=SimpleNamespace(agent=AgentSettings()),
    )
    spec = SimpleNamespace(model="approved-model", model_options={})
    calls = []

    def installed(_):
        calls.append(True)
        return {
            "operator-test": {
                "model": {"name": spec.model, "provider": "test", "credential_file": str(credential)}
            }
        }

    monkeypatch.setattr(operator_profiles, "profiles", installed)

    def unavailable(*args, **kwargs):
        raise ValueError("unconfigured")

    monkeypatch.setattr(native_agent_runtime, "resolve_provider_api_key", unavailable)
    resolve = native_agent_runtime._installed_trial_transport
    provider, key = resolve(runtime, spec, service, run, binding, authorize)
    assert (provider.model, provider.base_url, provider.wire_api, key) == (
        spec.model,
        "https://model.example/v1/",
        "chat",
        "fixture",
    )
    with pytest.raises(OperatorRefused, match="OPERATOR_TRIAL_SCOPE_MISMATCH"):
        resolve(runtime, spec, service, run, binding, lambda: authorize())
    runtime.gateway_settings.role = "customer-edge"
    with pytest.raises(ChatRunUnavailable, match="客户边缘"):
        resolve(runtime, spec, service, run, binding, authorize)
    runtime.gateway_settings.role = "control-plane"
    runtime.diagnostic_settings.agent.providers = (
        ProviderConfig(name="other", base_url="https://model.example"),
    )
    with pytest.raises(ChatRunUnavailable, match="模型服务"):
        resolve(runtime, spec, service, run, binding, authorize)
    assert calls == [True]


@pytest.fixture
def cold_trial_apps(tmp_path, monkeypatch, published_consumer_dsl):  # noqa: F811
    import json
    import os
    import shutil
    import subprocess

    from execution.test_scoped_agent_runner import _provider
    from operations.test_onboarding_v21_wizard_worker import prepare_trial_bundle

    from aiops_diagnostics import __version__
    from aiops_diagnostics.gateway.gateway_api import create_gateway_app
    from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings
    from aiops_diagnostics.onboarding import host_release_agent as host
    from aiops_diagnostics.onboarding import wizard_target_seed
    from gateway.test_remote_tool_endpoint import _make_edge_app

    env, tenant = "edge-test", "tenant-test"
    for key in ("OPT_BASE", "ETC_BASE", "VAR_BASE", "SYSTEMD_DIR"):
        d = tmp_path / key
        d.mkdir()
        monkeypatch.setattr(host, key, d)
    monkeypatch.setattr(wizard_target_seed, "config_root", host._etc_root)
    out, _, _ = prepare_trial_bundle(tmp_path / "producer", monkeypatch)
    root = host._etc_root(env)
    var = host._var_root(env)
    cfg = root / "production.env"
    receipt = root / "runtime/installed-receipt.json"
    db = var / "gateway/gateway.db"
    stage = tmp_path / "stage"
    stage.mkdir()
    for label, name in (
        ("runtime_bundle_path", "runtime-bundle.tar"),
        ("config_path", "template.env"),
        ("nginx_auth_path", "nginx-user-ingress-auth.conf"),
    ):
        shutil.copy(out[label], stage / name)
    (stage / f"aiops-access-{env}.service").write_text("fixture")
    original_run = subprocess.run

    def installed(args, **kwargs):
        if args[0] == "tar":
            return original_run(args, **kwargs)
        if args[:2] == ["docker", "run"]:
            wizard_target_seed.seed_target_gateway_db(
                db, json.loads((root / "runtime/gateway-seed.json").read_text())
            )
        return SimpleNamespace(returncode=0)

    with monkeypatch.context() as patch:
        patch.setattr(host.pwd, "getpwnam", lambda _: SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid()))
        patch.setattr(host.subprocess, "run", installed)
        patch.setattr(host.subprocess, "check_output", lambda *a, **k: __version__)
        patch.setattr(host, "_poll_health", lambda *a, **k: {"ok": True})
        host.cmd_cold_install(
            {
                "env": env,
                "port": 8788,
                "image_digest": "sha256:" + "f" * 64,
                "image_ref": "fixture",
                "revision": "a" * 40,
                "stage_dir": str(stage),
                "tag": "v1.0.0",
                "native_seed_contract": 3,
            }
        )
    assert receipt.stat().st_mode & 0o777 == 0o600
    assert not list((root / "runtime").glob("*-model.json"))
    with monkeypatch.context() as patch:
        for k, v in {
            "ENVIRONMENT": env,
            "ROLE": "customer-edge",
            "CHAT_ROUTE_BINDINGS_FILE": db,
            "DATABASE_FILE": db,
            "SERVER_CONFIG_FILE": cfg,
            "DATA_HOME": var,
        }.items():
            patch.setenv("AIOPS_GATEWAY_" + k, str(v))
        es = GatewayServerSettings.from_env()
    edge_app = create_gateway_app(settings=es)
    cd = tmp_path / "control"
    cd.mkdir()
    center_app, cs, _ = _make_edge_app(
        cd,
        role="control-plane",
        environment="center",
        tenant_id=tenant,
        dify_publish_api_key="fixture-control-only",
        with_consumer_binding=False,
    )
    ct = center_app.state.gateway
    cs.environment_task_key = "local-task-fixture"
    cs.internal_token_secret = es.internal_token_secret
    ct.agent_manager.allowed_models = {"deepseek-v4-1-flash-261017"}
    ct.runtime._native_model_transport = lambda _: (_provider(), "fixture-control-key")
    return out, root, edge_app, center_app


def test_cold_installed_edge_brokers_candidate_without_model_keys(tmp_path, monkeypatch, cold_trial_apps):
    import json
    import os
    import socket
    import sqlite3
    from pathlib import Path

    from aiops_diagnostics.common.local_trial_dispatch import local_proof
    from aiops_diagnostics.common.model_request import ModelTurnResult, ToolCall
    from aiops_diagnostics.common.private_files import write_private_text
    from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
    from aiops_diagnostics.execution.remote_tool_protocol import CANDIDATE_HEADER, candidate_tool_key
    from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings
    from aiops_diagnostics.gateway.native_agent_runtime import resolve_native_model_transport
    from aiops_diagnostics.onboarding.validation_ssh_runner import broker_operator
    from aiops_diagnostics.operator import operator_cpms
    from gateway.test_native_turn_relay import serving
    from gateway.test_remote_tool_endpoint import _signed_request

    out, root, edge_app, center_app = cold_trial_apps
    edge, ct = edge_app.state.gateway, center_app.state.gateway
    es, cs = edge.settings, ct.settings
    env, tenant = es.environment, "tenant-test"
    cfg, receipt, db = root / "production.env", root / "runtime/installed-receipt.json", es.database_file
    company_token = "fixture-exclusive-company-token"
    subject = ["operator"]

    def user_info(req, **kw):
        assert req.headers["Authorization"] == "Bearer " + company_token and req.url.endswith(
            "/upms/user/info"
        )
        return {"sysUser": {"id": subject[0], "tenantId": tenant, "type": "1"}}

    monkeypatch.setattr(trial, "request_json", user_info)
    cpms_calls = []

    def cpms(url, bearer, tenant_id, **kwargs):
        assert bearer == company_token and tenant_id == tenant
        cpms_calls.append(url)
        if "/chSite/page" in url:
            return {
                "code": 0,
                "data": {
                    "size": 50,
                    "current": 1,
                    "total": 1,
                    "records": [{"id": "S1", "name": "测试站", "tenantId": tenant, "address": "测试路"}],
                },
            }
        return {"code": 0, "data": {"id": "S1", "name": "测试站", "tenantId": tenant}}

    monkeypatch.setattr(operator_cpms, "cpms_get", cpms)
    calls = []

    def model_step(*, messages, **kwargs):
        assert company_token not in json.dumps(messages)
        calls.append(True)
        if messages[-1]["role"] != "tool":
            return ModelTurnResult(
                content="", tool_calls=(ToolCall("c", "cpms_site_search", "{}"),), finish_reason="tool_calls"
            )
        assert "测试站" in messages[-1]["content"]
        return ModelTurnResult(content="已核对测试站。", finish_reason="stop")

    ct.runtime._native_model_step = model_step

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        regpath = Path(cs.environment_registry_file)
        registry_doc = json.loads(regpath.read_text())
        row = registry_doc["environments"][0]
        row.update(id=env, enabled=False, gateway_url=f"http://127.0.0.1:{sock.getsockname()[1]}")
        row["tenants"][0]["enabled"] = False

        def registry():
            write_private_text(regpath, json.dumps(registry_doc))

        registry()
        with (
            serving(edge_app, sock),
            TestClient(edge_app, client=("127.0.0.1", 3200)) as ec,
            TestClient(center_app, client=("127.0.0.1", 3201)) as cc,
        ):

            def post(client, settings, payload):
                raw = json.dumps(payload).encode()
                headers = build_internal_token_headers(settings.environment_task_key, 300, int(time.time()))
                with local_proof(settings, raw) as proof:
                    return client.post(
                        "/v1/internal/environment-trial",
                        content=raw,
                        headers={**headers, "X-AIOps-Local-Dispatch": proof},
                    )

            start = {
                "action": "start",
                "runtime_sha256": out["runtime_bundle_sha256"],
                "app_id": out["operator_app_id"],
                "company_token": company_token,
                "question": "查找可见站点",
            }
            checked = trial.target(edge, start["app_id"], start["runtime_sha256"])
            assert checked[0].tenant_id == tenant
            # venv 启动器不继承 systemd 固定的 customer-edge 角色；其证明仍须被真实边缘接收。
            from unittest.mock import patch as mock_patch

            from typer.testing import CliRunner

            from aiops_diagnostics.admin_cli import admin_app

            with mock_patch.dict(os.environ), monkeypatch.context() as launcher:
                from_env = GatewayServerSettings.from_env

                def launcher_settings():
                    launcher.setenv("AIOPS_GATEWAY_DATABASE_FILE", str(db))
                    settings = from_env()
                    assert settings.role == "compat" and es.role == "customer-edge"
                    return settings

                launcher.delenv("AIOPS_GATEWAY_ROLE", raising=False)
                launcher.setattr(GatewayServerSettings, "from_env", launcher_settings)
                # 服务端口在 systemd 单元中，不属于模板；测试使用真实监听的临时端口。
                import http.client

                connection = http.client.HTTPConnection
                launcher.setattr(
                    http.client,
                    "HTTPConnection",
                    lambda host, port, **kw: connection(host, sock.getsockname()[1], **kw),
                )
                opened_cli = CliRunner().invoke(
                    admin_app, ["--config", str(cfg), "environment-trial-dispatch"], input=json.dumps(start)
                )
                assert opened_cli.exit_code == 0, opened_cli.output
            opened = json.loads(opened_cli.output)
            assert company_token not in opened_cli.output
            cap = opened["candidate"]
            run = cap["run_id"]
            caller = trial.identity(edge, company_token)
            assert cap["scope_packet"]["tenant"] == tenant and opened["status"] == "awaiting_control"
            with pytest.raises(ChatRunUnavailable, match="客户边缘"):
                resolve_native_model_transport(edge.runtime, SimpleNamespace())
            cmd = {"action": "operator-candidate-run", **cap}
            assert post(ec, es, cmd).status_code == 403
            for fault in ("enabled", "unregistered"):
                row["enabled"] = fault == "enabled"
                row["tenants"][0]["id"] = "absent" if fault == "unregistered" else tenant
                registry()
                assert post(cc, cs, cmd).status_code == 403
            row["enabled"] = False
            row["tenants"][0]["id"] = tenant
            registry()
            assert not calls
            h, b = _signed_request(
                caller=caller,
                secret=es.internal_token_secret,
                environment=env,
                run_id=run,
                entry="operator",
                tool_name="cpms_site_search",
            )
            for headers in (h, {**h, CANDIDATE_HEADER: "oct_" + "a" * 43}):
                assert ec.post("/v1/internal/remote-tools/execute", headers=headers, json=b).status_code in (
                    401,
                    403,
                )
            assert not cpms_calls
            without_proof = cc.post(
                "/v1/internal/environment-trial",
                json=cmd,
                headers=build_internal_token_headers(cs.environment_task_key, 300, int(time.time())),
            )
            assert without_proof.status_code == 403 and not calls

            # 持有真实能力但篡改问题，不得认领或触达模型；同一合法描述仍可随后认领。
            drifted = {**cmd, "inputs": {**cmd["inputs"], "question": "其他问题"}}
            assert post(cc, cs, drifted).status_code == 403 and not calls
            for reason in ("expired", "revoked"):
                extra = post(ec, es, start).json()["candidate"]
                extra_run = extra["run_id"]
                if reason == "expired":
                    auth, bearer, _, target = edge.operator_cpms.candidate_authorizations[extra_run]
                    edge.operator_cpms.candidate_authorizations[extra_run] = (auth, bearer, -1, target)
                else:
                    edge.agent_run_store.revoke(extra_run, "fixture-revoked")
                assert post(cc, cs, {"action": "operator-candidate-run", **extra}).status_code == 403
                assert not calls
                edge.operator_cpms._expire_candidate(extra_run)
            forwards = []

            def local_call(root, target, env_name, payload, *, control=False):
                assert company_token not in json.dumps(payload)
                client, settings = (cc, cs) if control else (ec, es)
                response = post(client, settings, payload)
                assert response.status_code == 200, response.text
                if control:
                    before = len(calls)
                    assert post(cc, cs, cmd).status_code == 403 and len(calls) == before
                forwards.append((control, payload, response.json()))
                return response.json()

            staged = {"environment": env, "tenant_id": tenant, "operator_app": cap["app_id"]}
            with pytest.raises(ValueError, match="does not match staged"):
                broker_operator(tmp_path, {}, dict(staged, tenant_id="different"), opened, call=local_call)
            with pytest.raises(ValueError, match="invalid candidate descriptor"):
                broker_operator(
                    tmp_path,
                    {},
                    staged,
                    {**opened, "candidate": {**cap, "action": "other"}},
                    call=local_call,
                )
            assert not forwards and not calls
            broker_operator(tmp_path, {}, staged, opened, call=local_call)
            assert [hop[0] for hop in forwards] == [True, False] and forwards[0][2]["status"] == "succeeded"
            assert cpms_calls and company_token not in json.dumps(forwards)
            assert post(ec, es, forwards[-1][1]).status_code == 403
            signed, body = _signed_request(
                caller=caller,
                secret=candidate_tool_key(es.internal_token_secret, cap["candidate_token"]),
                environment=env,
                run_id=run,
                entry="operator",
                tool_name="cpms_site_search",
                override_headers={CANDIDATE_HEADER: cap["candidate_token"]},
            )
            assert ec.post("/v1/internal/remote-tools/execute", headers=signed, json=body).status_code in (
                401,
                403,
            )
            read = {"action": "read", "trial_id": cap["trial_id"], "app_id": cap["app_id"]}
            result = post(ec, es, read)
            assert result.status_code == 200 and "测试站" in result.text, result.text
            from operations.test_operator_cpms import Directory

            from aiops_diagnostics.conversation.faq import PlatformIdentityResolver

            edge.caller_resolver = SimpleNamespace(resolve=lambda value, **kw: trial.identity(edge, value))
            edge.platform_resolver = PlatformIdentityResolver(Directory())
            public_headers = {"Authorization": "Bearer " + company_token, "X-Business-Entry": "operator"}
            for suffix in ("", "/events"):
                public = ec.get("/v1/assistant/questions/" + cap["trial_id"] + suffix, headers=public_headers)
                assert public.status_code == 403, public.text
            assert (
                ec.post(
                    "/v1/assistant/questions/" + cap["trial_id"] + "/cancel", headers=public_headers
                ).status_code
                == 403
            )
            history = ec.get("/v1/assistant/questions", headers=public_headers)
            assert history.status_code == 200 and history.json()["questions"] == []
            for asset in (
                receipt,
                cfg,
                root / "registry/environment.json",
                root / "runtime/consumer-targets.json",
            ):
                before = asset.read_bytes()
                asset.write_bytes(before + b"\n")
                assert post(ec, es, read).status_code == 403
                asset.write_bytes(before)
            subject[0] = "other-operator"
            assert post(ec, es, read).status_code == 403
            subject[0] = "operator"
            edge.operator_cpms._expire_candidate(run)
            assert post(ec, es, read).status_code == 403

            def active_runs():
                with sqlite3.connect(db) as conn:
                    runs = conn.execute(
                        "SELECT COUNT(*) FROM agent_runs WHERE state IN ('issued', 'running')"
                    ).fetchone()[0]
                    qas = conn.execute(
                        "SELECT COUNT(*) FROM assistant_questions WHERE status IN ('queued', 'running')"
                    ).fetchone()[0]
                    return runs + qas

            abandoned = post(ec, es, start).json()["candidate"]
            assert active_runs() == 2
            edge.operator_cpms._expire_candidate(abandoned["run_id"])
            assert active_runs() == 0

            # 180s TTL 到期早于 300s 候选定时器触发：_prune 先清理任务时也必须把问答表收敛到终态。
            pruned = post(ec, es, start).json()["candidate"]
            assert active_runs() == 2
            with sqlite3.connect(db) as conn:
                conn.execute(
                    "UPDATE agent_runs SET expires_at = '2000-01-01T00:00:00Z' WHERE run_id = ?",
                    (pruned["run_id"],),
                )
            with edge.operator_cpms.lock:
                edge.operator_cpms._prune()
            edge.operator_cpms._expire_candidate(pruned["run_id"])
            assert active_runs() == 0

            for after_success in (False, True):
                candidate = post(ec, es, start).json()["candidate"]
                inferred = post(cc, cs, {"action": "operator-candidate-run", **candidate}).json()
                assert inferred["status"] == "succeeded" and active_runs() == 2
                with monkeypatch.context() as patch:
                    if after_success:
                        update = edge.store.update_assistant_question

                        def reject_delivery(qa_id, update=update, run_id=candidate["run_id"], **kw):
                            if kw["status"] == "completed":
                                assert edge.agent_run_store.get(run_id).state == "succeeded"
                                return False
                            return update(qa_id, **kw)

                        patch.setattr(edge.store, "update_assistant_question", reject_delivery)
                    else:
                        subject[0] = "revoked"
                    assert (
                        post(
                            ec,
                            es,
                            {
                                "action": "operator-complete",
                                **inferred,
                                "app_id": candidate["app_id"],
                                "candidate_token": candidate["candidate_token"],
                            },
                        ).status_code
                        == 403
                    )
                subject[0] = "operator"
                assert edge.agent_run_store.get(candidate["run_id"]).state == "failed"
                assert active_runs() == 0
            # 取数期间撤权：即使 CPMS 已返回，也不向控制面发送证据。
            second = post(ec, es, start).json()["candidate"]
            signed2, body2 = _signed_request(
                caller=caller,
                secret=candidate_tool_key(es.internal_token_secret, second["candidate_token"]),
                environment=env,
                run_id=second["run_id"],
                entry="operator",
                tool_name="cpms_site_search",
                override_headers={CANDIDATE_HEADER: second["candidate_token"]},
            )
            assert (
                ec.post(
                    "/v1/internal/remote-tools/execute",
                    headers={**signed2, "X-AIOps-Native-Peer": "fixture"},
                    json=body2,
                ).status_code
                == 401
            )
            assert (
                ec.post("/v1/internal/remote-tools/execute", headers=signed2, json=body2).status_code == 403
            )
            from aiops_diagnostics.onboarding.operator_trial_broker import descriptor_sha256

            claim_headers, claim_body = _signed_request(
                caller=caller,
                secret=candidate_tool_key(es.internal_token_secret, second["candidate_token"]),
                environment=env,
                run_id=second["run_id"],
                entry="operator",
                tool_name="cpms_candidate_claim",
                arguments={"descriptor_sha256": descriptor_sha256(second)},
                override_headers={CANDIDATE_HEADER: second["candidate_token"]},
            )
            from concurrent.futures import ThreadPoolExecutor

            def try_claim(_):
                return ec.post(
                    "/v1/internal/remote-tools/execute", headers=claim_headers, json=claim_body
                ).status_code

            with ThreadPoolExecutor(max_workers=2) as pool:
                assert sorted(pool.map(try_claim, range(2))) == [200, 403]
            original_tool = operator_cpms.execute_operator_tool

            def revoke_during_tool(*args, **kwargs):
                response = original_tool(*args, **kwargs)
                subject[0] = "retired"
                return response

            monkeypatch.setattr(operator_cpms, "execute_operator_tool", revoke_during_tool)
            denied = ec.post("/v1/internal/remote-tools/execute", headers=signed2, json=body2)
            assert denied.status_code == 403 and "测试站" not in denied.text
            edge.operator_cpms._expire_candidate(second["run_id"])
            assert second["run_id"] not in edge.operator_cpms.tasks
            with TestClient(center_app, client=("192.0.2.12", 8080)) as remote:
                assert post(remote, cs, cmd).status_code == 401
