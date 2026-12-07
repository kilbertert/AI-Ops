"""V2.1 自助开通向导真实生产运行器测试（ADR-0358）。

拦截的具体错误：
1. 模式 A 口令通过 stdlib pty 递交失败、哨兵提取损坏或密码遗留在异常/返回中；
2. 已钉扎主机 SSH 指纹漂移未 fail-closed 拒绝，或跳过 known_hosts 校验；
3. ``run_live_discovery`` 未落盘 ``0600`` 模板、将 Redis/MySQL 明文密码返回前端或隧道未关闭；
4. ``run_live_db_remediation`` 缺失二次确认/管理凭据放行，或未以 ``aiops_ro`` 复验；
5. ``upload_to_kb_service`` 未带作用域租户头、multipart 字段非 ``files`` 或未触发解析；
6. ``run_live_self_validation`` 未发送标准问句或未在 ``finally`` 吊销临时管家令牌。
"""

from __future__ import annotations

import json
import subprocess
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from gateway.test_environment_trial import cold_trial_apps, published_consumer_dsl  # noqa: F401

from aiops_diagnostics.dify.self_service_store import SetupConflict
from aiops_diagnostics.onboarding import (
    host_enrollment,
    management,
    registry,
    wizard_dispatch,
    wizard_runtime,
)
from aiops_diagnostics.onboarding import self_service_identity as auth


def _fake_keygen(priv_path: Path, comment: str) -> tuple[str, str]:
    pub = f"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKeyDataForV21Tests123456789012345 {comment}"
    return "-----BEGIN OPENSSH PRIVATE KEY-----\nMOCK\n-----END OPENSSH PRIVATE KEY-----\n", pub


def _setup_registry(tmp_path: Path) -> Path:
    reg_dir = tmp_path / "reg"
    reg_dir.mkdir(mode=0o700)
    reg_path = reg_dir / "registry.json"
    registry.apply(
        reg_path,
        [
            {
                "id": "41",
                "name": "核心41",
                "enabled": True,
                "gateway_url": "https://gw41.example",
                "cpms_base_url": "https://cpms41.example",
                "company_gateway_url": "https://api41.example",
                "config_ref": str(tmp_path / "env41.env"),
                "tenants": [],
            }
        ],
        expected_revision=0,
        actor="test",
        managers=[
            {
                "environment": "41",
                "tenant_id": "t-admin",
                "user_id": "u-admin",
                "environments": ["*"],
            }
        ],
    )
    return reg_path


def _enroll_test_host(
    reg_path: Path, fp: str = "SHA256:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", *, environment="custnew"
) -> None:
    host_enrollment.enroll_via_ephemeral_password(
        reg_path,
        ("41", "t-admin", "u-admin"),
        environment=environment,
        address="8.148.223.139",
        password="ONE_TIME_ROOT_PW_XYZ",
        bootstrap_runner=lambda **_kw: {
            "host_fingerprint_sha256": fp,
            "host_public_key_line": "8.148.223.139 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockHostKey",
            "hostname": "custnew-gw",
            "machine_id_sha256": "a" * 64,
            "python_minor": "3.12",
            "service_user_present": True,
            "venv_ready": True,
            "nginx_flavor": "baota",
        },
        keygen_runner=_fake_keygen,
    )


def _assert_eq(a, b):
    assert a == b
    return None


def test_pty_bootstrap_extracts_sentinel_and_pinned_ssh_rejects_drift(tmp_path: Path, monkeypatch) -> None:
    sample_raw = (
        "Authorized uses only.\r\n"
        + host_enrollment._BOOTSTRAP_JSON_MARKER
        + json.dumps({"hostname": "jiejia-host", "python_minor": "3.12", "nginx_flavor": "baota"})
        + "\r\n"
    )
    facts = host_enrollment._extract_bootstrap_facts(sample_raw)
    assert facts["hostname"] == "jiejia-host"
    assert facts["nginx_flavor"] == "baota"

    with pytest.raises(host_enrollment.EnrollmentRefused, match="ENVIRONMENT_HOST_PASSWORD_AUTH"):
        host_enrollment._extract_bootstrap_facts("Permission denied, please try again.")

    reg_path = _setup_registry(tmp_path)
    _enroll_test_host(reg_path, fp="SHA256:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
    conn_info = host_enrollment.load_enrolled_host_connection(reg_path, "custnew")
    assert conn_info["environment"] == "custnew"
    assert conn_info["host_public_key_line"].startswith("8.148.223.139 ssh-ed25519 ")

    bad_fp = "256 SHA256:BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB no-comment (ED25519)\n"
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, stdout=bad_fp, stderr=""),
    )
    with pytest.raises(host_enrollment.EnrollmentRefused, match="ENVIRONMENT_HOST_FINGERPRINT_MISMATCH"):
        host_enrollment._resolve_pinned_known_hosts_line(conn_info)


def test_live_discovery_and_db_remediation_write_0600_template_without_secret_echo(
    tmp_path: Path, monkeypatch
) -> None:
    reg_path = _setup_registry(tmp_path)
    _enroll_test_host(reg_path)
    mysql_secret = "MYSQL_RO_SECRET_9911"
    admin_secret = "MYSQL_ADMIN_SECRET_8822"
    redis_secret = "REDIS_LOCAL_SECRET_7733"
    tunnel_closed = {"closed": False}

    def fake_run_ssh(_conn, _args, *, stdin_text="", timeout=45.0):
        if "AIOPS_DATA_CLUES_JSON" in stdin_text:
            payload = {"redis_host": "127.0.0.1", "redis_port": 6379, "redis_password": redis_secret}
            return subprocess.CompletedProcess(
                [], 0, stdout="AIOPS_DATA_CLUES_JSON:" + json.dumps(payload), stderr=""
            )
        return subprocess.CompletedProcess(
            [],
            0,
            stdout=json.dumps(
                {
                    "environment": "custnew",
                    "hostname": "custnew-gw",
                    "python_minor": "3.12",
                    "timezone": "Asia/Shanghai",
                    "nginx_flavor": "baota",
                    "nginx_extension_dir": "/www/server/panel/vhost/nginx/extension/api.example.cn",
                    "tsdata_loopback_candidates": ["http://127.0.0.1:30888"],
                    "tenants": [{"id": "1990990768688599040", "name": "捷佳"}],
                }
            ),
            stderr="",
        )

    @contextmanager
    def fake_tunnel(_conn, targets, **_kw):
        ports = {name: 39000 + i for i, name in enumerate(targets)}
        try:
            yield ports
        finally:
            tunnel_closed["closed"] = True

    monkeypatch.setattr(host_enrollment, "run_pinned_ssh", fake_run_ssh)
    monkeypatch.setattr(host_enrollment, "open_pinned_ssh_tunnel", fake_tunnel)

    idx_map = {
        "iot_device_offline_monitor": [
            {"Key_name": "k1", "Column_name": "device_id", "Seq_in_index": 1},
            {"Key_name": "k1", "Column_name": "offline_time", "Seq_in_index": 2},
        ],
        "ch_order_info": [{"Key_name": "k2", "Column_name": "device_id", "Seq_in_index": 1}],
    }
    sample_data = {
        "orders": [{"order_no": "CD20261126001"}],
        "offline_devices": [{"device_id": "D1"}],
        "consumer_orders": [{"order_no": "CD20261126002"}],
    }
    grant_sql = "GRANT SELECT ON `qumall_upms`.`sys_user` TO 'aiops_ro'@'%';"
    monkeypatch.setattr(
        wizard_runtime.data_preflight,
        "_default_mysql_probe",
        lambda cfg, _dbs, discover_samples=False: (
            _assert_eq(cfg["password"], mysql_secret)
            or {
                "connected": True,
                "client_host": "%",
                "table_grants": {
                    "charging": {
                        "ch_order_info": True,
                        "iot_charging_device": True,
                        "iot_device_offline_monitor": True,
                        "iot_device_failure_records": True,
                        "ch_site": True,
                    },
                    "mall": {
                        "order_info": True,
                        "order_info_parent": True,
                        "order_item": True,
                        "pay_record_info": True,
                    },
                    "upms": {"sys_user": False, "sys_user_role": True, "sys_role": True},
                },
                "indexes": idx_map,
                "samples": sample_data,
            }
        ),
    )
    monkeypatch.setattr(
        wizard_runtime.data_preflight,
        "_default_redis_probe",
        lambda cfg: {"reachable": cfg["password"] == redis_secret},
    )
    monkeypatch.setattr(
        wizard_runtime.data_preflight,
        "_default_tsdata_probe",
        lambda url: {"url": url, "reachable": True, "status": 401},
    )
    monkeypatch.setattr(
        wizard_runtime.data_preflight,
        "_default_upms_tenants_probe",
        lambda _url: {
            "reachable": True,
            "status": 200,
            "tenants": [{"id": "1990990768688599040", "name": "捷佳"}],
        },
    )

    report = wizard_runtime.run_live_discovery(
        reg_path,
        environment="custnew",
        api_domain="api.example.cn",
        internal_gateway_addr="10.0.0.31:30899",
        mysql_host="10.0.0.32",
        mysql_password=mysql_secret,
    )
    assert tunnel_closed["closed"] is True
    assert report["ready"] is False
    assert report["db_remediation_plan"]["sql_statements"] == [grant_sql]
    serialized = json.dumps(report, ensure_ascii=False)
    assert mysql_secret not in serialized
    assert redis_secret not in serialized

    tpl = reg_path.parent / "wizard-templates" / "custnew.env"
    assert tpl.is_file()
    assert (tpl.stat().st_mode & 0o777) == 0o600
    assert f'AIOPS_MYSQL_PASSWORD="{mysql_secret}"' in tpl.read_text(encoding="utf-8")
    assert f'AIOPS_REDIS_PASSWORD="{redis_secret}"' in tpl.read_text(encoding="utf-8")

    exec_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        wizard_runtime,
        "_execute_allowlisted_mysql_over_tunnel",
        lambda host, port, user, pwd, stmts: (_assert_eq(pwd, admin_secret), exec_calls.append(stmts)),
    )
    monkeypatch.setattr(
        wizard_runtime.data_preflight,
        "_default_mysql_probe",
        lambda _cfg, _dbs, discover_samples=False: {
            "connected": True,
            "client_host": "%",
            "table_grants": {
                "charging": {
                    "ch_order_info": True,
                    "iot_charging_device": True,
                    "iot_device_offline_monitor": True,
                    "iot_device_failure_records": True,
                    "ch_site": True,
                },
                "mall": {
                    "order_info": True,
                    "order_info_parent": True,
                    "order_item": True,
                    "pay_record_info": True,
                },
                "upms": {"sys_user": True, "sys_user_role": True, "sys_role": True},
            },
            "indexes": idx_map,
            "samples": {"orders": [], "offline_devices": [], "consumer_orders": []},
        },
    )
    fix_res = wizard_runtime.run_live_db_remediation(
        reg_path,
        environment="custnew",
        actor="41:t-admin:u-admin",
        remediation_ids=report["db_remediation_plan"]["remediation_ids"],
        sql_statements=report["db_remediation_plan"]["sql_statements"],
        confirmed_by_operator=True,
        confirmation_digest=report["db_remediation_plan"]["confirmation_digest"],
        admin_mysql_user="root",
        admin_mysql_password=admin_secret,
    )
    assert fix_res["verified_after_fix"] is True
    assert exec_calls == [(grant_sql,)]
    assert admin_secret not in json.dumps(fix_res)


def test_kb_service_live_upload_and_self_validation_via_fastapi(tmp_path: Path, monkeypatch) -> None:
    reg_path = _setup_registry(tmp_path)
    _enroll_test_host(reg_path)

    kb_calls: list[tuple[str, str, dict]] = []
    monkeypatch.setattr(
        wizard_runtime,
        "_http_json",
        lambda method, url, headers, body=None, timeout=20.0: (
            kb_calls.append((method, url, headers))
            or (
                (200, {"data": {"biz_tenant_id": "t"}})
                if method == "GET" and url.endswith("/kb/tenants/current")
                else (200, [])
                if method == "GET" and url.endswith("/kb/knowledge-bases")
                else (201, {"data": {"id": "abcdef1234567890abcdef1234567890"}})
                if method == "POST" and url.endswith("/kb/knowledge-bases")
                else (200, {})
                if method == "POST" and url.endswith("/documents/parse")
                else (200, {"data": {"chunk_count": 7, "run": "DONE"}})
            )
        ),
    )
    monkeypatch.setattr(
        wizard_runtime,
        "_http_multipart_upload",
        lambda url, headers, field_name, filename, content_bytes, timeout=45.0: (
            _assert_eq(field_name, "files") or (201, {"data": [{"id": "doc_real_1"}]})
        ),
    )

    revoked_tokens: list[str] = []

    def fake_http(method: str, url: str, headers: dict[str, str], body):
        if method == "POST" and url.endswith("/mallapi/userinfo/phone/login"):
            return 200, json.dumps({"code": 0, "data": {"thirdSession": "ts-live-session-01"}})
        if method == "DELETE" and url.endswith("/auth/token/logout"):
            revoked_tokens.append(headers.get("Authorization", ""))
            return 200, "{}"
        return 404, "{}"

    def validator(payload):
        assert payload["consumer_session"] == "ts-live-session-01"
        return {"capabilities": {cap: {"state": "passed"} for cap in payload["cases"]}}

    context = SimpleNamespace(
        settings=SimpleNamespace(
            environment_registry_file=str(reg_path),
            environment="41",
            execution_environment="41",
            kb_service_base_url="http://127.0.0.1:29380",
            ragflow_tenant_domain="aiops.local",
        ),
        wizard_hooks=wizard_dispatch.WizardRuntimeHooks(http_caller=fake_http, validator_runner=validator),
    )
    monkeypatch.setattr(
        auth,
        "identity",
        lambda _ctx, _s, **_kw: SimpleNamespace(tenant_id="t-admin", user_id="u-admin"),
    )

    app = FastAPI()

    @app.exception_handler(auth.SetupRefused)
    def _refused(_r, exc):
        return JSONResponse(status_code=400, content={"error": {"code": str(exc)}})

    @app.exception_handler(SetupConflict)
    def _conflict(_r, exc):
        return JSONResponse(status_code=409, content={"error": {"code": str(exc)}})

    management.register(app, context, lambda: {"user": "u-admin"})
    client = TestClient(app)

    r_kb = client.post(
        "/v1/dify/management/environment-wizard",
        json={
            "wizard_action": "kb_install_starter_faq",
            "wizard_payload": {
                "environment": "custnew",
                "kb_id": "kb-consumer-custnew",
                "tenant_id": "1990990768688599040",
            },
        },
    )
    assert r_kb.status_code == 200
    assert r_kb.json()["kb_id"] == "abcdef1234567890abcdef1234567890"
    assert r_kb.json()["document_id"] == "doc_real_1"
    assert r_kb.json()["chunk_count"] == 7
    assert any(c[0] == "POST" and c[1].endswith("/documents/parse") for c in kb_calls)

    r_val = client.post(
        "/v1/dify/management/environment-wizard",
        json={
            "wizard_action": "self_validate",
            "wizard_payload": {
                "environment": "custnew",
                "tenant_id": "1990990768688599040",
                "company_gateway_url": "https://api.example.cn",
                "order_no": "CD202611260001",
                "device_id": "DEV001",
                "offline_start": "2026-11-20T00:00:00+08:00",
                "offline_end": "2026-11-26T23:59:59+08:00",
                "consumer_order_no": "CD202611260002",
                "consumer_reference_id": "starter-faq",
                "consumer_phone": "13900001111",
                "consumer_code": "8888",
                "operator_token": "ephemeral-op-jwt-777",
            },
        },
    )
    assert r_val.status_code == 200
    body = r_val.json()
    assert body["passed"] is True
    assert body["operator_session_revoked"] is True
    assert revoked_tokens == ["Bearer ephemeral-op-jwt-777"]
    assert "ephemeral-op-jwt-777" not in r_val.text
    assert "13900001111" not in r_val.text


def test_wizard_nginx_timeout_180s():
    repo_root = Path(__file__).resolve().parents[2]
    conf = (repo_root / "ops/dify-console-bridge/dify-console-publish.conf").read_text(encoding="utf-8")
    manage_block = conf.split("location = /__aiops/manage {", 1)[1].split("}", 1)[0]
    assert "proxy_read_timeout 180s;" in manage_block


def _enable_test_relay(tmp_path, edge_app, control_app, seed, reg_path):
    """正式问答使用独立签名的试点通道，不给客户边缘注入模型。"""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from aiops_diagnostics.common.private_files import write_private_text
    from aiops_diagnostics.execution.node_publication import operator_snapshot
    from aiops_diagnostics.gateway import native_turn_control
    from aiops_diagnostics.publication.agent_spec import AgentSpec

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = write_private_text(
        tmp_path / "edge.pem",
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ).decode(),
    )
    public = (
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    trust = write_private_text(
        tmp_path / "trust.json",
        json.dumps({"environment": seed["environment"], "issuer": "test-edge", "keys": {"v1": public}}),
    )
    common = {k: seed[k] for k in ("environment", "tenant_id")} | {
        "callback_secret": "test-pilot-distinct-from-legacy-0123456789"
    }
    control_app.state.gateway.settings.environment_registry_file = str(reg_path)
    for app, cfg in (
        (
            edge_app,
            {
                "issuer": "test-edge",
                "kid": "v1",
                "private_key_file": str(private),
                "control_url": "https://control.example",
            },
        ),
        (
            control_app,
            {
                "trust_file": str(trust),
                "consumer_spec": AgentSpec.from_dict(seed["consumer_agent_spec"]).fingerprint(),
                "operator_spec": AgentSpec.from_dict(
                    operator_snapshot(seed["operator_manifest_text"], (seed["native_operator_model"],))[
                        "agent_spec"
                    ]
                ).fingerprint(),
            },
        ),
    ):
        ctx = app.state.gateway
        ctx.settings.native_relay_file = str(
            write_private_text(tmp_path / (ctx.settings.role + ".json"), json.dumps(common | cfg))
        )
        native_turn_control.register(app, ctx)


def test_steps_3_to_5_keep_public_admission_closed_until_publish(tmp_path, monkeypatch, cold_trial_apps):  # noqa: F811
    import sqlite3
    import threading
    import time
    from urllib.parse import urlsplit

    from gateway.test_remote_tool_endpoint import _consumer_scope

    from aiops_diagnostics.common.http_auth import build_internal_token_headers
    from aiops_diagnostics.common.local_trial_dispatch import local_proof
    from aiops_diagnostics.common.model_request import ModelTurnResult, ToolCall
    from aiops_diagnostics.common.private_files import write_private_text
    from aiops_diagnostics.conversation.faq import PlatformIdentityResolver
    from aiops_diagnostics.execution import remote_tool_protocol
    from aiops_diagnostics.gateway import native_turn_control, native_turn_relay
    from aiops_diagnostics.knowledge import knowledge_retrieval
    from aiops_diagnostics.knowledge.tenant_scope import knowledge_tenant
    from aiops_diagnostics.onboarding import candidate_trial, public_smoke, trial_runtime, wizard_target_seed
    from aiops_diagnostics.operator import offline_tool, operator_cpms
    from operations.test_operator_cpms import Directory, Resolver

    bundle, root, edge_app, control_app = cold_trial_apps
    edge, control = edge_app.state.gateway, control_app.state.gateway
    seed = json.loads((root / "runtime/gateway-seed.json").read_bytes())
    env, tid = seed["environment"], seed["tenant_id"]
    base = seed["registrations"]["gateway_url"]
    reg_path = tmp_path / "producer/var-lib/environment-registry/registry.json"
    directory = registry.load(reg_path)
    registry.apply(
        reg_path,
        directory["environments"],
        expected_revision=directory["revision"],
        actor="test",
        managers=[{"environment": "41", "tenant_id": "t-admin", "user_id": "u-admin", "environments": ["*"]}],
    )
    _enroll_test_host(reg_path, environment=env)
    _enable_test_relay(tmp_path, edge_app, control_app, seed, reg_path)
    control.agent_manager.allowed_models = {
        seed["native_operator_model"],
        seed["consumer_agent_spec"]["model"],
    }
    control.settings.kb_service_base_url = "http://127.0.0.1:29380"
    order, device = "CD202611260001", "DEV001"
    start, end = "2026-11-20T00:00:00+08:00", "2026-11-26T23:59:59+08:00"
    consumer = _consumer_scope(tid)
    monkeypatch.setattr(
        candidate_trial,
        "consumer_identity",
        lambda _, session: consumer if session == "test-consumer-session" else None,
    )
    edge.runtime._order_authorizer = SimpleNamespace(
        can_access=lambda caller, n: caller == consumer and n == order
    )
    monkeypatch.setattr(
        "aiops_diagnostics.data.charging_status.read_charging_status",
        lambda *a, **kw: {"orderNo": order, "status": 2},
    )

    def kb_search(self, ids, question, top_k):
        assert self.tenant_id == knowledge_tenant(tid, env) and ids == (seed["consumer_kb_id"],)
        return [{"content": "请联系站点人员。", "doc_id": "doc1", "chunk_id": "faq1"}]

    monkeypatch.setattr(knowledge_retrieval.KbServiceClient, "search", kb_search)
    monkeypatch.setattr(
        trial_runtime,
        "request_json",
        lambda req, **kw: {"sysUser": {"id": "operator", "tenantId": tid, "type": "1"}},
    )
    edge.caller_resolver.resolver = Resolver()
    edge.caller_resolver.resolver.current = trial_runtime.identity(edge, "operator-private")
    edge.platform_resolver = PlatformIdentityResolver(Directory())
    row = {
        "orderNo": order,
        "tenantId": tid,
        "siteId": "S1",
        "status": 2,
        "voltage": 220,
        "current": 10,
        "power": 2.2,
    }

    def cpms(url, bearer, tenant, **kw):
        assert bearer == "operator-private" and tenant == tid
        if "/getChargingMonitor/" in url:
            return {"code": 0, "data": {"records": [row], "total": 1, "size": 50, "current": 1}}
        assert url.endswith("/chOrderInfo/getOrderInfoDetail/" + order)
        return {"code": 0, "data": {**row, "chOrderInfoModel": row}}

    monkeypatch.setattr(operator_cpms, "cpms_get", cpms)

    def offline(owner, task, run):
        args = task.arguments[offline_tool.NAME]
        assert args == {"device": device, "start": start, "end": end}
        return {
            "scope": {"device_id": device},
            "window": {"start": start, "end": end},
            "top_devices": {"items": [{"device_id": device, "site_id": "S1", "raw_events": 1}]},
        }, []

    monkeypatch.setattr(offline_tool, "query", offline)
    monkeypatch.setattr(offline_tool, "require_current", lambda owner, task, refs: task.authorize())

    def model(*, messages, **kw):
        prompt = next(m["content"] for m in messages if m["role"] == "user")
        if messages[-1]["role"] == "tool":
            return ModelTurnResult(content="已核对本轮记录。")
        if "枪拔不出来" in prompt:
            calls = [("status", {"order_no": order}), ("knowledge", {"query": "拔枪"})]
        elif device in prompt:
            calls = [(offline_tool.NAME, {"device": device, "start": start, "end": end})]
        elif order in prompt:
            calls = [
                ("cpms_order_detail", {"order_no": order}),
                ("cpms_charging_samples", {"order_no": order}),
                ("cpms_order_process_stats", {}),
            ]
        else:
            return ModelTurnResult(content="可以查询订单和设备。")
        return ModelTurnResult(
            content="", tool_calls=tuple(ToolCall(name, name, json.dumps(args)) for name, args in calls)
        )

    control.runtime._native_model_step = model
    with TestClient(edge_app, client=("127.0.0.1", 3201)) as ec, TestClient(control_app) as cc:

        def signed(req, **kw):
            assert req.url == base + "/v1/internal/remote-tools/execute"
            response = ec.post(urlsplit(req.url).path, content=req.body, headers=req.headers)
            assert response.status_code == 200, response.text
            return response.json()

        monkeypatch.setattr(remote_tool_protocol, "request_json", signed)

        def relay(target, path, body, headers, **kw):
            response = (ec if target == base else cc).post(
                path, content=body, headers={"Content-Type": "application/json", **headers}
            )
            assert response.status_code == 200, response.text
            return response.json()

        monkeypatch.setattr(native_turn_relay, "post", relay)
        monkeypatch.setattr(native_turn_control, "post", relay)
        public_headers = {
            "Authorization": "Bearer operator-private",
            "X-Business-Entry": "operator",
            "tenant-id": tid,
        }
        denied = ec.post("/v1/assistant/questions", headers=public_headers, json={"question": "能力说明"})
        assert denied.status_code == 403, denied.text
        barrier = threading.Barrier(3, timeout=5)
        actions = []

        def ssh(connection, args, *, stdin_text):
            assert args == [
                "docker",
                "exec",
                "-i",
                "aiops-access-" + env,
                "/opt/aiops/venv/bin/aiops-admin",
                "--config",
                f"/etc/aiops-access-{env}/production.env",
                "environment-trial-dispatch",
            ]
            action = json.loads(stdin_text)["action"]
            actions.append(action)
            if action in {"start", "consumer-open"}:
                barrier.wait()
            raw = stdin_text.encode()
            headers = build_internal_token_headers(edge.settings.environment_task_key, 300, int(time.time()))
            with local_proof(edge.settings, raw) as proof:
                r = ec.post(
                    "/v1/internal/environment-trial",
                    content=raw,
                    headers={**headers, "X-AIOps-Local-Dispatch": proof},
                )
            assert r.status_code == 200, (action, r.text)
            return SimpleNamespace(returncode=0, stdout=r.text)

        monkeypatch.setattr(host_enrollment, "run_pinned_ssh", ssh)
        callbacks = []

        def trial_http(method, url, headers, body):
            if method == "DELETE" and url == base + "/auth/token/logout":
                return 200, "{}"
            assert url == base + "/v1/internal/consumer-data/agent"
            callbacks.append(body["action"])
            r = ec.post(urlsplit(url).path, headers=headers, json=body)
            assert r.status_code == 200, r.text
            return r.status_code, r.text

        payload = {
            "environment": env,
            "tenant_id": tid,
            "company_gateway_url": base,
            "order_no": order,
            "consumer_order_no": order,
            "consumer_reference_id": "faq1",
            "device_id": device,
            "offline_start": start,
            "offline_end": end,
            "operator_token": "operator-private",
            "consumer_session": "test-consumer-session",
        }
        report = wizard_dispatch._dispatch_self_validate(
            payload,
            control,
            reg_path,
            ("41", "t-admin", "u-admin"),
            wizard_dispatch.WizardRuntimeHooks(http_caller=trial_http),
        )
        assert report["passed"], report
        assert set(report["capabilities"]) == {"order", "consumer", "offline"}
        assert actions.count("operator-validation-evidence") == 2
        assert {"check", "claim", "read", "close"} == set(callbacks) and callbacks[-1] == "close"
        assert len(edge.consumer_candidate_leases.leases) == 0
        assert (
            ec.post(
                "/v1/assistant/questions", headers=public_headers, json={"question": "能力说明"}
            ).status_code
            == 403
        )

        # OCI consumer-open 必须校验本机一次性证明：缺证明与重放均须拒绝；非容器 V1 边缘维持双端一致。
        from aiops_diagnostics.common.local_trial_dispatch import requires_local_proof
        from aiops_diagnostics.publication.agent_spec import AgentSpec as _Spec

        oci_scope = {
            "environment": env,
            "tenant_id": tid,
            "workspace_id": seed["workspace_id"],
            "app_id": seed["consumer_app_id"],
            "knowledge_base_id": seed["consumer_kb_id"],
            "spec_fingerprint": _Spec.from_dict(seed["consumer_agent_spec"]).fingerprint(),
            "order_no": order,
            "runtime_sha256": bundle["runtime_bundle_sha256"],
        }
        legacy_payload = {"action": "consumer-open", "candidate": {"task_id": "task_" + "0" * 32}}
        oci_payload = {"action": "consumer-open", "candidate": oci_scope}
        assert requires_local_proof("consumer-open", role=None, payload=legacy_payload) is False
        assert requires_local_proof("consumer-open", role="customer-edge", payload=legacy_payload) is False
        assert requires_local_proof("consumer-open", role=None, payload=oci_payload) is True
        assert requires_local_proof("consumer-open", role="customer-edge", payload=oci_payload) is True
        open_raw = json.dumps(
            {
                "action": "consumer-open",
                "candidate": oci_scope,
                "third_session": payload["consumer_session"],
            }
        ).encode()
        open_headers = build_internal_token_headers(edge.settings.environment_task_key, 300, int(time.time()))
        assert (
            ec.post("/v1/internal/environment-trial", content=open_raw, headers=open_headers).status_code
            == 403
        )
        with local_proof(edge.settings, open_raw) as proof:
            first_open = ec.post(
                "/v1/internal/environment-trial",
                content=open_raw,
                headers={**open_headers, "X-AIOps-Local-Dispatch": proof},
            )
            assert first_open.status_code == 200, first_open.text
            replay_open = ec.post(
                "/v1/internal/environment-trial",
                content=open_raw,
                headers={**open_headers, "X-AIOps-Local-Dispatch": proof},
            )
            assert replay_open.status_code == 403
        close_res = ec.post(
            "/v1/internal/consumer-data/agent",
            headers={"Authorization": "Bearer " + first_open.json()["token"]},
            json={"action": "close", "candidate": oci_scope},
        )
        assert close_res.status_code == 200 and len(edge.consumer_candidate_leases.leases) == 0

        # 中心签发后模型不可用 / 原子签发异常 / starter-faq 命中无关文档：均须拒绝且不留阻塞排空的在飞运行。
        def unavailable(_):
            raise ValueError("fixture model unavailable")

        def open_consumer(command):
            assert command["action"] == "consumer-open"
            return edge.consumer_candidate_leases.open({k: v for k, v in command.items() if k != "action"})

        for case_ref, fault_mode, error in (
            ("not-the-retrieved-chunk", "none", "evidence required"),
            ("starter-faq", "none", "evidence required"),
            ("faq1", "provider", "model unavailable"),
            ("faq1", "issue_native", "issue boom"),
        ):
            case = {"order_no": order, "reference_id": case_ref, "question": "充电枪拔不出来"}
            callbacks.clear()
            with monkeypatch.context() as patch, pytest.raises((ValueError, RuntimeError), match=error):
                if fault_mode == "provider":
                    patch.setattr(control.runtime, "_native_model_transport", unavailable)
                elif fault_mode == "issue_native":
                    patch.setattr(
                        control.runtime.agent_run_store,
                        "issue_native",
                        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("issue boom")),
                    )
                wizard_runtime._consumer_validation(
                    control,
                    open_consumer,
                    base,
                    bundle["runtime_bundle_sha256"],
                    seed,
                    case,
                    payload["consumer_session"],
                    trial_http,
                )
            assert callbacks[-1] == "close"
            assert len(edge.consumer_candidate_leases.leases) == 0
            assert not control.runtime._qa_registrations
            with sqlite3.connect(control.settings.database_file) as db:
                assert (
                    db.execute(
                        "SELECT COUNT(*) FROM agent_runs WHERE state IN ('issued', 'running')"
                    ).fetchone()[0]
                    == 0
                )

        active = wizard_target_seed.activate_environment_registry(
            control, reg_path, {"environment": env, "tenant_id": tid, "gateway_url": base}
        )
        write_private_text(
            root / "registry/environment.json", Path(active["environment_json_path"]).read_text()
        )

        def smoke_http(method, url, headers, body):
            if url == base + "/upms/tenant/list":
                return 200, "{}"
            response = ec.request(method, urlsplit(url).path, headers=headers, json=body)
            return response.status_code, response.text

        smoke = public_smoke.run_post_publish_https_smoke(
            base,
            tid,
            operator_token="operator-private",
            http_caller=smoke_http,
            poll_interval_seconds=0.02,
            timeout_seconds=5,
        )
        assert smoke["passed"], smoke
