"""容器内跨环境受管应用标准 Store 批处理（app_bundle）与 CLI / SSH 契约测试（ADR-0380）。"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from aiops_diagnostics.admin_cli import admin_app
from aiops_diagnostics.dify import DifyRunSpec, DifyRunStore, SelfServiceStore
from aiops_diagnostics.execution.agent_runs import AgentRunConfig, AgentRunStore
from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore
from aiops_diagnostics.gateway import gateway_schema
from aiops_diagnostics.identity.scope_context import DataScope, ScopeContext, SubjectRecord
from aiops_diagnostics.onboarding import app_bundle, remote_app_management, self_service_identity
from aiops_diagnostics.publication.agent_lifecycle import AgentStore
from aiops_diagnostics.publication.agent_spec import AgentSpec


def _prepare_target_host(tmp_path: Path, env: str = "jiejia") -> dict[str, Any]:
    etc_root = tmp_path / "etc"
    var_root = tmp_path / "var"
    runtime_dir = etc_root / f"aiops-access-{env}" / "runtime"
    gw_dir = var_root / f"aiops-access-{env}" / "gateway"
    runtime_dir.mkdir(parents=True)
    gw_dir.mkdir(parents=True)
    db_path = gw_dir / "gateway.db"
    gateway_schema.ensure(db_path)

    manifest_tpl = {
        "schema": "aiops-node-agent/2",
        "history_policy": "recent-12",
        "model": {
            "provider_key": "deepseek",
            "adapter_key": "openai",
            "model_key": "deepseek-v4-1-flash-261017",
            "endpoint": "https://api.example/v1",
        },
        "model_options": {"temperature": 0.1, "max_tokens": 4096},
        "system_messages": ["默认管家提示词"],
        "tools": [],
    }
    (runtime_dir / "operator-manifest.json").write_text(
        json.dumps(manifest_tpl, ensure_ascii=False), encoding="utf-8"
    )
    (runtime_dir / "consumer-targets.json").write_text(
        json.dumps({"live_order_status": True, "live_billing_record": False}, ensure_ascii=False),
        encoding="utf-8",
    )
    return {
        "etc_root": etc_root,
        "var_root": var_root,
        "db_path": db_path,
        "env": env,
        "tenant_id": "1990990768688599040",
        "workspace_id": "c8c0a12f-7e0c-4564-8f40-cb1bc212bca0",
        "op_uuid": "71a466cc-7298-58ef-bad2-7f6031239e8e",
        "con_uuid": "47e64e25-1588-5f4f-b350-97e37963fcc1",
        "native_op": "native-operator-jiejia-1990990768688599040",
        "native_con": "native-consumer-jiejia-1990990768688599040",
        "kb_id": "fe180a36e97b11f1a026f1f706dc4043",
    }


def _call(env_dirs: dict[str, Any], subcmd: str, payload: dict[str, Any]) -> dict[str, Any]:
    return app_bundle.execute_app_bundle(
        {"schema": app_bundle.APP_BUNDLE_SCHEMA, "subcmd": subcmd, "payload": payload},
        etc_root=env_dirs["etc_root"],
        var_root=env_dirs["var_root"],
    )


@pytest.mark.parametrize("include_spec", [True, False], ids=["native-capable", "legacy"])
@pytest.mark.parametrize(
    "revocation", ["live-order", "tenant-kb", "app-kb", "missing-app-kbs", "invalid-app-kbs"]
)
def test_publish_refuses_capability_removed_after_app_state(tmp_path, include_spec, revocation):
    from aiops_diagnostics.publication.agent_spec import default_consumer_tools

    d = _prepare_target_host(tmp_path)
    store = SelfServiceStore(d["db_path"])
    ids = dict(environment=d["env"], tenant_id=d["tenant_id"], app_id=d["con_uuid"], entry="consumer")
    flags = dict(live_order_status=True, live_billing_record=False)
    targets = {**flags, "knowledge_base_ids": [d["kb_id"], "other-kb"]}
    store.register(
        **ids, workspace_id=d["workspace_id"], agent_name="con", profile_id="", actor="grant", targets=targets
    )
    grant = dict(environment=d["env"], tenant_id=d["tenant_id"], knowledge_base_id=d["kb_id"], actor="grant")
    _call(d, "app-knowledge-grant", {**grant, "allowed": True})
    content = dict(tenant_id=d["tenant_id"], environment=d["env"])
    spec = AgentSpec(
        entry="consumer",
        system_prompt="SOP",
        model="test",
        content_snapshot=content,
        knowledge_base_ids=(d["kb_id"],),
        allowed_tools=default_consumer_tools(**flags),
        **flags,
    )
    payload = {
        **ids,
        "workspace_id": d["workspace_id"],
        "agent_name": "con",
        "workflow_id": "wf",
        "expected_revision": 0,
        "actor": "test",
        "snapshot": {
            "consumer_service": {**flags, "content": content, "knowledge_base_ids": [d["kb_id"]]},
            **({"agent_spec": spec.to_dict()} if include_spec else {}),
        },
        "targets_json": {**flags, "knowledge_base_ids": [d["kb_id"]]},
    }
    assert _call(d, "app-publish", {**payload, "key_content": "fixture-app-key"})["version_no"] == 1
    before = _call(d, "app-state", ids)
    assert before["checks_native_consumer_publish"] is True
    expected_targets = targets
    if revocation == "tenant-kb":
        _call(d, "app-knowledge-grant", {**grant, "allowed": False})
    else:
        if revocation == "missing-app-kbs":
            expected_targets = flags
        elif revocation == "invalid-app-kbs":
            expected_targets = {**flags, "knowledge_base_ids": {"invalid": d["kb_id"]}}
        elif revocation == "app-kb":
            expected_targets = {**flags, "knowledge_base_ids": ["other-kb"]}
        else:
            expected_targets = {**targets, "live_order_status": False}
        store.set_targets(d["con_uuid"], expected_targets)
    result = _call(d, "app-publish", {**payload, "expected_revision": before["route"]["revision"]})
    after = _call(d, "app-state", ids)
    assert json.loads(after["app"]["targets_json"]) == expected_targets
    if revocation in ("app-kb", "missing-app-kbs", "invalid-app-kbs"):
        assert d["kb_id"] in after["granted_knowledge_base_ids"]
        if not include_spec:
            assert result["ok"] and result["version_no"] == 2
            return
    assert result == (
        {"ok": False, "conflict": "SETUP_ROUTE_CHANGED"}
        if revocation == "live-order"
        else {"ok": False, "refused": "CONSUMER_FLOW_INVALID"}
    )
    assert after["route"] == before["route"] and after["snapshot"] == before["snapshot"]
    assert _call(d, "app-versions", {**ids, "agent_name": "con"})["versions"] == [1]
    assert (
        type(before["native_consumer_publish_contract"]) is int
        and before["native_consumer_publish_contract"] == 2
    )


def test_legacy_publish_preserves_existing_registration_twice(tmp_path):
    d = _prepare_target_host(tmp_path)
    store = SelfServiceStore(d["db_path"])
    ids = dict(environment=d["env"], tenant_id=d["tenant_id"], app_id=d["con_uuid"], entry="consumer")
    targets = {"live_order_status": True, "live_billing_record": False, "knowledge_base_ids": [d["kb_id"]]}
    store.register(
        **ids, workspace_id=d["workspace_id"], agent_name="con", profile_id="", actor="grant", targets=targets
    )
    for revision in (0, 1):
        result = _call(
            d,
            "app-publish",
            {
                **ids,
                "workspace_id": d["workspace_id"],
                "agent_name": "con",
                "key_content": "" if revision else "fixture-app-key",
                "workflow_id": "wf",
                "expected_revision": revision,
                "actor": "test",
                "snapshot": {"consumer_service": {"live_order_status": False, "live_billing_record": False}},
                "targets_json": {"live_order_status": False, "live_billing_record": False},
            },
        )
        assert result["ok"] and result["revision"] == revision + 1
        assert json.loads(store.app(d["con_uuid"])["targets_json"]) == targets


@pytest.mark.parametrize(
    "case", ["model-changed", "tool-removed", "forged-spec", "native-route", "retracted"]
)
def test_operator_target_checks_actual_manifest_and_route_on_publish(tmp_path, case):
    from aiops_diagnostics.execution import execution_manifest, node_publication
    from aiops_diagnostics.operator import operator_tools

    d = _prepare_target_host(tmp_path)
    ids = dict(environment=d["env"], tenant_id=d["tenant_id"], app_id=d["op_uuid"], entry="operator")
    store = SelfServiceStore(d["db_path"])
    store.register(**ids, workspace_id=d["workspace_id"], agent_name="op", profile_id="edge", actor="fixture")
    path = d["etc_root"] / f"aiops-access-{d['env']}/runtime/operator-manifest.json"
    tool = operator_tools.tools()[0]
    template = json.loads(path.read_text()) | {
        "name": "operator",
        "schema": execution_manifest.OPERATOR_SCHEMA,
        "history_policy": execution_manifest.FIXED_HISTORY_POLICY,
        "tools": [dict(name=tool.name, description=tool.description, input_schema=tool.input_schema())],
    }
    path.write_text(json.dumps(template))
    path.chmod(0o600)
    st = _call(d, "app-state", ids)
    assert st["native_operator_publish_contract"] == 1
    target = node_publication.NodeTarget(
        entry="operator",
        app_id=d["op_uuid"],
        environment=d["env"],
        tenant_id=d["tenant_id"],
        manifest_file=str(path),
        config_file="",
    )
    text = node_publication.compile_native_operator_manifest(target, "新管家提示", [tool.name])
    snapshot = node_publication.operator_snapshot(text, {template["model"]["model_key"]})
    payload = dict(
        **ids,
        workspace_id=d["workspace_id"],
        agent_name="op",
        expected_revision=0,
        actor="test",
        snapshot=snapshot,
    )
    assert _call(d, "app-publish", payload)["ok"]
    if case == "model-changed":
        template["model"]["model_key"] = "another-model"
        path.write_text(json.dumps(template))
    elif case == "tool-removed":
        template["tools"] = []
        path.write_text(json.dumps(template))
    elif case == "forged-spec":
        snapshot["agent_spec"]["model"] = "another-model"
    else:
        routes = ChatRouteBindingStore(d["db_path"])
        route = routes.get(d["env"], d["tenant_id"], "operator", "operator_order_diagnosis")
        key = {k: getattr(route, k) for k in ("environment", "tenant_id", "entry", "scenario")}
        if case == "native-route":
            routes.publish(
                **key,
                engine="native",
                app_id=route.app_id,
                agent_id=route.agent_id,
                agent_version_no=route.agent_version_no,
                expected_revision=route.revision,
            )
        else:
            routes.retract(**key, expected_revision=route.revision)
        payload["snapshot"] = {"node_manifest": text}  # 旧控制面只会发送此字段
    before = _call(d, "app-state", ids)
    result = _call(d, "app-publish", dict(payload, expected_revision=before["route"]["revision"]))
    if case in ("native-route", "retracted"):
        assert result == {"ok": False, "conflict": "SETUP_ROUTE_CHANGED"}
    else:
        assert result == {"ok": False, "refused": "SETUP_EXECUTOR_INCOMPATIBLE"}
    assert _call(d, "app-state", ids) == before
    with store.connection(write=False) as conn:
        assert conn.execute("SELECT COUNT(*) FROM agent_versions").fetchone()[0] == 1


@pytest.fixture(params=["consumer", "operator"])
def migrated_route(tmp_path, request, monkeypatch):
    from execution.test_node_capabilities import record_ready

    from aiops_diagnostics.common.private_files import write_private_text
    from aiops_diagnostics.execution import execution_manifest, node_publication
    from aiops_diagnostics.publication.agent_spec import default_consumer_tools

    photo = request.param == "photo"
    entry = "consumer" if photo else request.param
    d = _prepare_target_host(tmp_path)
    (d["etc_root"] / f"aiops-access-{d['env']}" / "runtime/consumer-targets.json").chmod(0o600)
    ids = dict(
        environment=d["env"],
        tenant_id=d["tenant_id"],
        app_id=d["con_uuid"] if entry == "consumer" else d["op_uuid"],
        entry=entry,
    )
    scenario = "consumer_service" if entry == "consumer" else "operator_order_diagnosis"
    flags = {"live_order_status": True, "live_billing_record": False}
    targets = {**flags, "knowledge_base_ids": [], "photo_enabled": photo}
    store = SelfServiceStore(d["db_path"])
    store.register(
        **ids,
        workspace_id=d["workspace_id"],
        agent_name="trial",
        profile_id="edge",
        actor="fixture",
        targets=targets,
    )
    runtime = d["etc_root"] / f"aiops-access-{d['env']}" / "runtime"
    node_cfg = runtime / "agent-runs.json"
    write_private_text(
        node_cfg,
        json.dumps(
            {
                "environment": d["env"],
                "expected_node_id": "n",
                "nodes": [{"node_id": "n", "environment": d["env"], "token_sha256": "a" * 64}],
                "snail_base_url": "https://snail.example",
                "snail_app_id": "app",
                "snail_app_token": "fixture",
                "snail_agent_id": 1,
                "snail_open_id": "user",
            }
        ),
    )
    record_ready(d["db_path"], node_cfg)
    credential = runtime / "node-editor-model.json"
    write_private_text(
        credential,
        json.dumps(
            {"api_key": "fixture", "function_calling_type": "tool_call", "max_tokens_to_sample": 2048}
        ),
    )
    write_private_text(
        runtime / "operator-profiles.json",
        json.dumps(
            {
                "schema": "operator-profiles/1",
                "profiles": [
                    {
                        "id": "operator-" + d["env"],
                        "model": {
                            "name": "fixture",
                            "provider": "fixture",
                            "plugin": "fixture",
                            "credential_file": str(credential),
                            "completion_params": {"max_tokens": 128},
                        },
                        "target": {
                            "entry": "operator",
                            "environment": d["env"],
                            "config_file": str(node_cfg),
                            "manifest_file": str(runtime / "operator-manifest.json"),
                            "cpms_base_url": "https://cpms.example",
                            "proxy_base_url": "https://proxy.example",
                        },
                    }
                ],
            }
        ),
    )

    key = d["var_root"] / f"aiops-access-{d['env']}" / "keys" / (ids["app_id"] + ".key")
    write_private_text(key, "synthetic-app-key")
    for opt, value in {
        "EXECUTION_ENVIRONMENT": d["env"],
        "DATABASE_FILE": str(d["db_path"]),
        "DATA_HOME": str(d["db_path"].parent),
        "CHAT_ROUTE_BINDINGS_FILE": str(d["db_path"]),
        "DIFY_CHAT_BASE_URL": "https://dify.example",
        "CHAT_DIFY_KEY_DIR": str(key.parent),
        "OPERATOR_PROFILES_FILE": str(runtime / "operator-profiles.json"),
    }.items():
        monkeypatch.setenv("AIOPS_GATEWAY_" + opt, value)
    workflow_id = d["con_uuid"] if entry == "consumer" else ""
    if entry == "consumer":
        content = dict(
            environment=d["env"],
            tenant_id=d["tenant_id"],
            state="published",
            mode="documents",
            schema="aiops-consumer-live/1",
        )
        snapshot = {
            "consumer_service": {
                **flags,
                "photo_enabled": photo,
                "callback_version": 6,
                "content": content,
                "knowledge_base_ids": [],
            }
        }
        spec = AgentSpec(
            entry=entry,
            system_prompt="确认授权",
            model="test",
            content_snapshot=content,
            allowed_tools=default_consumer_tools(**flags),
            **flags,
        ).to_dict()
    else:
        template_path = runtime / "operator-manifest.json"
        template = json.loads(template_path.read_text()) | {
            "name": "operator",
            "schema": execution_manifest.OPERATOR_SCHEMA,
            "history_policy": execution_manifest.FIXED_HISTORY_POLICY,
        }
        write_private_text(template_path, json.dumps(template))
        target = node_publication.NodeTarget(
            app_id=ids["app_id"],
            tenant_id=d["tenant_id"],
            environment=d["env"],
            entry=entry,
            manifest_file=str(template_path),
            config_file=str(node_cfg),
        )
        text = node_publication.compile_native_operator_manifest(target, "新版提示", [])
        snapshot = {"node_manifest": text}
        spec = node_publication.operator_snapshot(text, None)["agent_spec"]
    payload = {
        **ids,
        "workspace_id": d["workspace_id"],
        "actor": "fixture",
        "agent_name": "trial",
        "workflow_id": workflow_id,
        "targets_json": targets,
    }
    assert _call(d, "app-publish", {**payload, "expected_revision": 0, "snapshot": snapshot})["ok"]
    dual = {**snapshot, "agent_spec": spec}
    assert _call(d, "app-publish", {**payload, "expected_revision": 1, "snapshot": dual})["ok"]
    routes = ChatRouteBindingStore(d["db_path"])
    route_key = (d["env"], d["tenant_id"], entry, scenario)
    old = routes.get(*route_key)
    routes.publish(
        **{
            k: getattr(old, k)
            for k in (
                "environment",
                "entry",
                "scenario",
                "tenant_id",
                "agent_id",
                "agent_version_no",
                "app_id",
            )
        },
        engine="native",
        expected_revision=2,
        updated_by="fixture",
    )
    return SimpleNamespace(
        d=d,
        ids=ids,
        entry=entry,
        payload=payload,
        dual=dual,
        legacy=snapshot,
        routes=routes,
        key=key,
        config=node_cfg,
        route_key=route_key,
        engine="dify" if entry == "consumer" else "node",
    )


@pytest.fixture
def pilot_route(migrated_route, tmp_path, monkeypatch):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from aiops_diagnostics.common.private_files import write_private_text

    f = migrated_route
    assert _call(
        f.d, "app-rollback-engine", dict(f.payload, expected_revision=3, version_no=1, engine=f.engine)
    )["ok"]
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_file = write_private_text(
        tmp_path / "relay.pem",
        private_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ).decode(),
    )
    cfg = dict(
        environment=f.d["env"],
        tenant_id=f.d["tenant_id"],
        issuer="pilot",
        kid="test",
        control_url="https://localhost:9443",
        private_key_file=str(key_file),
        callback_secret="c" * 40,
    )
    cfg_file = write_private_text(tmp_path / "relay.json", json.dumps(cfg))
    monkeypatch.setenv("AIOPS_GATEWAY_NATIVE_RELAY_FILE", str(cfg_file))
    monkeypatch.setenv("AIOPS_GATEWAY_ROLE", "customer-edge")
    monkeypatch.setenv("AIOPS_GATEWAY_INTERNAL_TOKEN_SECRET", "i" * 40)
    return f, cfg_file, cfg


@pytest.fixture
def managed_pilot(pilot_route, tmp_path):
    from contextlib import nullcontext

    from aiops_diagnostics.common.private_files import write_private_text

    f, _, edge = pilot_route
    cfg = {
        "environment": f.d["env"],
        "tenant_id": f.d["tenant_id"],
        "trust_file": "pilot-trust",
        "callback_secret": edge["callback_secret"],
        "operator_spec": "0" * 64,
        "consumer_spec": "0" * 64,
        f.entry + "_spec": AgentSpec.from_dict(f.dual["agent_spec"]).fingerprint(),
    }
    config = write_private_text(tmp_path / "control.json", json.dumps(cfg))
    commands, audits = [], []

    def send(env, cmd, payload):
        commands.append(cmd)
        result = _call(f.d, cmd, payload)
        # 维护旧端没有前向提升合同，仍可回退和恢复。
        if cmd == "app-state" and result["route"]["engine"] == "native":
            result.pop("native_route_promotion_contract")
        return result

    svc = SimpleNamespace(
        settings=SimpleNamespace(role="control-plane", native_relay_file=str(config)),
        lock=nullcontext(),
        authorize_app=lambda *a: f.payload,
        is_remote_app=lambda row: True,
        context=SimpleNamespace(
            remote_app_runner=send,
            agent_manager=SimpleNamespace(allowed_models={f.dual["agent_spec"]["model"]}),
            store=SimpleNamespace(record_publish_audit=lambda **kw: audits.append(kw)),
        ),
    )
    return f, svc, commands, audits


def test_remote_promote_rollback_and_repromote(managed_pilot):
    from aiops_diagnostics.onboarding.managed_apps import SelfService

    f, svc, commands, audits = managed_pilot
    for rev, engine, version, command in [
        (4, "native", 2, "app-promote-native"),
        (5, f.engine, 1, "app-rollback-engine"),
        (6, "native", 2, "app-promote-native"),
        (7, "native", 2, "app-restore-native"),
    ]:
        commands.clear()
        result = SelfService.change_version(
            svc, SimpleNamespace(user_id="tester"), f.ids["app_id"], rev, version, engine=engine
        )
        route = f.routes.get(*f.route_key)
        assert commands == ["app-state", command, "app-state"]
        assert audits[-1]["action"] == ("promoted" if command == "app-promote-native" else "restored")
        assert result["engine"] == route.engine == engine
        assert result["version_no"] == route.agent_version_no == audits[-1]["version_no"] == version
        assert result["revision"] == route.revision == rev + 1 and route.active
        if engine == "native":
            assert (route.node_config_file, route.workflow_key_ref) == ("", "")
    assert len(audits) == 4
    assert _call(f.d, "app-versions", f.ids)["versions"] == [2, 1]


@pytest.mark.parametrize("migrated_route", ["consumer"], indirect=True)
def test_promotion_matches_approved_spec_not_just_approved_model(managed_pilot):
    f, svc, commands, audits = managed_pilot
    changed = {**f.dual["agent_spec"], "system_prompt": "另一份合法提示词"}
    assert (
        _call(
            f.d,
            "app-publish",
            dict(f.payload, snapshot={**f.dual, "agent_spec": changed}, expected_revision=4),
        )["version_no"]
        == 3
    )
    before = _call(f.d, "app-state", f.ids)
    args = svc, SimpleNamespace(user_id="tester"), f.payload, before["route"]["revision"]
    with pytest.raises(self_service_identity.SetupRefused, match="AGENT_SPEC_INVALID"):
        remote_app_management.remote_change_version(*args, 3, engine="native")
    assert commands == ["app-state", "app-promote-native"] and not audits
    assert _call(f.d, "app-state", f.ids) == before
    outcome = remote_app_management.remote_change_version(*args, 2, engine="native")
    assert outcome["engine"] == "native" and audits[0]["version_no"] == 2


@pytest.mark.parametrize("migrated_route", ["operator"], indirect=True)
@pytest.mark.parametrize("bad", ["role", "missing", "tenant", "environment", "old-edge", "boolean-contract"])
def test_promotion_preflight_refusal_before_edge_write(managed_pilot, bad):
    f, svc, commands, audits = managed_pilot
    cfg_file = Path(svc.settings.native_relay_file)
    before = _call(f.d, "app-state", f.ids)
    if bad in ("old-edge", "boolean-contract"):

        def old_edge(env, cmd, payload):
            commands.append(cmd)
            assert cmd == "app-state" and before["native_route_maintenance_contract"] == 2
            state = dict(before)
            state.pop("native_route_promotion_contract")
            if bad == "boolean-contract":
                state["native_route_promotion_contract"] = True
            return state

        svc.context.remote_app_runner = old_edge
        code = "ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE"
    else:
        code = "NATIVE_RELAY_NOT_IN_PILOT"
        if bad == "role":
            svc.settings.role = "customer-edge"
        elif bad == "missing":
            svc.settings.native_relay_file = ""
        else:
            cfg = json.loads(cfg_file.read_text())
            cfg["tenant_id" if bad == "tenant" else "environment"] = "other"
            cfg_file.write_text(json.dumps(cfg))
    with pytest.raises(self_service_identity.SetupRefused, match=code):
        remote_app_management.remote_change_version(
            svc, SimpleNamespace(user_id="tester"), f.payload, 4, 2, engine="native"
        )
    assert commands == ["app-state"] and not audits
    assert _call(f.d, "app-state", f.ids) == before


@pytest.mark.parametrize("migrated_route", ["consumer"], indirect=True)
@pytest.mark.parametrize(
    "bad",
    [
        "missing-file",
        "tenant",
        "environment",
        "role",
        "key",
        "shared-secret",
        "no-fingerprint",
        "bad-fingerprint",
        "no-spec",
        "model",
        "missing-rollback-key",
        "wrong-engine",
        "no-version",
    ],
)
def test_promotion_refuses_without_changing_legacy_route(pilot_route, monkeypatch, bad):
    f, cfg_file, cfg = pilot_route
    before = _call(f.d, "app-state", f.ids)
    payload = dict(
        f.payload,
        expected_revision=4,
        engine="native",
        version_no=2,
        allowed_models=[f.dual["agent_spec"]["model"]],
        approved_spec_fingerprint=AgentSpec.from_dict(f.dual["agent_spec"]).fingerprint(),
    )
    expected = {"refused": "NATIVE_RELAY_NOT_IN_PILOT"}
    if bad == "missing-file":
        cfg_file.unlink()
    elif bad in ("tenant", "environment"):
        cfg["tenant_id" if bad == "tenant" else "environment"] = "different"
        cfg_file.write_text(json.dumps(cfg))
    elif bad == "role":
        monkeypatch.setenv("AIOPS_GATEWAY_ROLE", "control-plane")
    elif bad == "key":
        Path(cfg["private_key_file"]).write_text("not a signing key")
    elif bad == "shared-secret":
        monkeypatch.setenv("AIOPS_GATEWAY_INTERNAL_TOKEN_SECRET", cfg["callback_secret"])
    elif bad in ("no-fingerprint", "bad-fingerprint"):
        if bad == "no-fingerprint":
            payload.pop("approved_spec_fingerprint")
        else:
            payload["approved_spec_fingerprint"] = "Z" * 64
        expected = {"refused": "AGENT_SPEC_INVALID"}
    elif bad in ("no-spec", "model"):
        if bad == "no-spec":
            payload["version_no"] = 1
        else:
            payload["allowed_models"] = ["other"]
        expected = {"refused": "AGENT_SPEC_INVALID"}
    elif bad == "missing-rollback-key":
        (Path(os.environ["AIOPS_GATEWAY_CHAT_DIFY_KEY_DIR"]) / f"{f.ids['app_id']}.key").unlink()
        expected = {"refused": "SETUP_EXECUTOR_UNAVAILABLE"}
    else:
        if bad == "wrong-engine":
            payload["engine"] = f.engine
        else:
            payload["version_no"] = None
        expected = {"conflict": "INVALID_ROUTE_ENGINE"}
    assert _call(f.d, "app-promote-native", payload) == {"ok": False, **expected}
    assert _call(f.d, "app-state", f.ids) == before


def test_native_republish_and_explicit_rollback_managed_roundtrip(migrated_route):
    from contextlib import nullcontext

    from aiops_diagnostics.onboarding.managed_apps import SelfService

    f = migrated_route
    calls = []
    audits = []

    def run(_env, cmd, payload):
        calls.append(cmd)
        return _call(f.d, cmd, payload)

    ctx = SimpleNamespace(
        remote_app_runner=run, store=SimpleNamespace(record_publish_audit=lambda **kw: audits.append(kw))
    )
    row = {**f.ids, "agent_name": "trial", "workspace_id": f.d["workspace_id"]}
    service = SimpleNamespace(
        context=ctx, lock=nullcontext(), authorize_app=lambda *a: row, is_remote_app=lambda r: True
    )
    state = _call(f.d, "app-state", f.ids)
    out = remote_app_management._submit_publication(
        ctx, f.d["env"], state, {**f.payload, "expected_revision": 3, "snapshot": f.dual}
    )
    assert (out["engine"], out["revision"], out["version_no"]) == ("native", 4, 3)
    first = _call(f.d, "app-state", f.ids)
    assert first["route"]["engine"] == "native" and first["route"]["agent_version_no"] == 3
    assert not first["route"]["workflow_key_ref"] and not first["route"]["node_config_file"]
    result = SelfService.change_version(
        service, SimpleNamespace(user_id="user"), row["app_id"], 4, 1, engine=f.engine
    )
    assert (result["engine"], result["revision"], result["version_no"]) == (f.engine, 5, 1)
    r = f.routes.get(*f.route_key)
    assert (r.active, r.engine, r.agent_version_no, r.revision) == (True, f.engine, 1, 5)
    assert (r.workflow_key_ref, r.node_config_file) == (
        (str(f.key), "") if f.entry == "consumer" else ("", str(f.config))
    )
    assert calls == ["app-publish-native", "app-state", "app-state", "app-rollback-engine", "app-state"]
    assert audits[0]["action"] == "restored" and audits[0]["version_no"] == 1
    assert _call(f.d, "app-versions", f.ids)["versions"] == [3, 2, 1]
    assert "agent_spec" not in _call(f.d, "app-state", f.ids)["snapshot"]


@pytest.mark.parametrize(
    "bad",
    ["wrong-engine", "stale", "foreign-workspace", "not-ready", "legacy-publish", "no-spec", "retracted"],
)
def test_remote_transition_refusal_preserves_state(migrated_route, bad):
    f = migrated_route
    payload = {**f.payload, "expected_revision": 3, "engine": f.engine, "version_no": 1}
    cmd = "app-rollback-engine"
    if bad == "wrong-engine":
        payload["engine"] = "native"
    elif bad == "stale":
        payload["expected_revision"] = 2
    elif bad == "foreign-workspace":
        payload["workspace_id"] = "different"
    elif bad == "not-ready":
        if f.entry == "consumer":
            f.key.unlink()
        else:
            with SelfServiceStore(f.d["db_path"]).connection() as conn:
                conn.execute("DELETE FROM execution_node_capabilities")
    elif bad == "legacy-publish":
        cmd = "app-publish"
        payload["snapshot"] = f.legacy
    elif bad == "no-spec":
        cmd = "app-publish-native"
        payload["snapshot"] = f.legacy
    else:
        env, tid, entry, scenario = f.route_key
        f.routes.retract(environment=env, tenant_id=tid, entry=entry, scenario=scenario, expected_revision=3)
        payload["expected_revision"] = 4
    before = f.routes.get(*f.route_key)
    assert _call(f.d, cmd, payload)["ok"] is False
    assert f.routes.get(*f.route_key) == before
    assert _call(f.d, "app-versions", f.ids)["versions"] == [2, 1]


def test_emergency_rollback_fences_only_matching_active_native_run(migrated_route):

    f = migrated_route
    current = f.routes.get(*f.route_key)
    runs = AgentRunStore(f.d["db_path"])
    identity = AgentSpec.from_dict(f.dual["agent_spec"]).fingerprint()
    tenant = f.d["tenant_id"]
    subject = SubjectRecord(b_user_id="test-user", c_user_id="test-user", tenant_id=tenant)
    scope = ScopeContext.build(
        caller=subject,
        subject=subject,
        delegated=False,
        effective_tenant_id=tenant,
        data_scope=DataScope(type="self"),
        roles=frozenset(),
        permissions=frozenset(),
        resolved_at=datetime.now(UTC),
    )
    args = dict(
        scope=scope,
        order_no="",
        environment=current.environment,
        app_id=current.app_id,
        agent_id=current.agent_id,
        gateway_version="test",
        expected_agent_version=identity,
        chat_binding=current.key,
        route_revision=current.revision,
        publication_app_id=current.app_id,
    )
    live = runs.issue_native(**args)
    runs.bind_qa(live.run_id, "qa-rollback")
    foreign = runs.issue_native(**{**args, "publication_app_id": "another-app"})
    old_rev = runs.issue_native(**{**args, "route_revision": current.revision - 1})
    wrong_spec = runs.issue_native(**{**args, "expected_agent_version": "unrelated"})
    expired = runs.issue_native(**args, ttl_seconds=-1)
    finished = runs.issue_native(**args)
    assert runs.complete(
        finished.run_id, snapshot={"kept": True}, actual_node_id="native-inproc", node_build="native"
    )
    runs.complete_loop(finished.run_id, observed_agent_version=identity, actual_node_id="native-inproc")
    success = runs.get(finished.run_id)
    assert success.state == "succeeded"
    result = _call(
        f.d, "app-rollback-engine", {**f.payload, "engine": f.engine, "version_no": 1, "expected_revision": 3}
    )
    assert result["ok"]
    assert runs.get(live.run_id).state == "revoked"
    assert not runs.complete(
        live.run_id, snapshot={"late": True}, actual_node_id="native-inproc", node_build="native"
    )
    assert runs.get(expired.run_id).state == "expired" and runs.get(finished.run_id) == success
    assert all(runs.get(r.run_id).state == "running" for r in (foreign, old_rev, wrong_spec))
    if f.entry == "consumer":
        from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
        from aiops_diagnostics.gateway.native_agent_runtime import native_run_readback_allowed

        runtime = SimpleNamespace(
            agent_run_store=runs, gateway_settings=SimpleNamespace(chat_route_bindings_file=f.d["db_path"])
        )
        with pytest.raises(ChatRunUnavailable) as rejected:
            native_run_readback_allowed(runtime, scope, {"qa_id": "qa-rollback"})
        assert rejected.value.http_status == 410


@pytest.mark.parametrize("fail", ["receipt", "readback", "lost"])
def test_native_rollback_uncertain_without_blind_replay(migrated_route, fail):
    f = migrated_route
    commands = []
    audits = []

    def transport(_env, cmd, payload):
        commands.append(cmd)
        result = _call(f.d, cmd, payload)
        if cmd == "app-rollback-engine":
            if fail == "lost":
                raise OSError("closed after commit")
            if fail == "receipt":
                result["engine"] = "native"
        if cmd == "app-state" and commands.count("app-state") == 2 and fail == "readback":
            result["route"]["revision"] += 1
        return result

    service = SimpleNamespace(
        context=SimpleNamespace(
            remote_app_runner=transport,
            store=SimpleNamespace(record_publish_audit=lambda **k: audits.append(k)),
        )
    )
    with pytest.raises(remote_app_management.SetupConflict, match="REMOTE_CHANGE_UNCONFIRMED"):
        remote_app_management.remote_change_version(
            service,
            SimpleNamespace(user_id="operator"),
            {**f.ids, "workspace_id": f.d["workspace_id"], "agent_name": "trial"},
            3,
            1,
            engine=f.engine,
        )
    assert commands.count("app-rollback-engine") == 1 and not audits
    assert f.routes.get(*f.route_key).engine == f.engine and f.routes.get(*f.route_key).revision == 4


@pytest.mark.parametrize("migrated_route", ["photo"], indirect=True)
@pytest.mark.parametrize("deny", ["none", "app-photo", "installed-photo", "configured-status"])
def test_dify_historical_capabilities_are_intersection(migrated_route, monkeypatch, deny):
    from aiops_diagnostics.common.private_files import write_private_text

    f = migrated_route
    store = SelfServiceStore(f.d["db_path"])
    if deny == "app-photo":
        store.set_targets(f.ids["app_id"], dict(f.payload["targets_json"], photo_enabled=False))
    runtime = f.d["etc_root"] / f"aiops-access-{f.d['env']}" / "runtime"
    write_private_text(
        runtime / "consumer-targets.json",
        json.dumps({"live_order_status": True, "photo_enabled": deny != "installed-photo"}),
    )
    if deny == "configured-status":
        secondary = runtime / "configured-targets.json"
        write_private_text(
            secondary,
            json.dumps(
                dict(
                    schema="aiops-consumer-targets/1",
                    targets=[
                        {
                            "app_id": f.ids["app_id"],
                            "tenant_id": f.ids["tenant_id"],
                            "environment": f.ids["environment"],
                            "live_order_status": False,
                            "live_billing_record": False,
                            "photo_enabled": True,
                            "knowledge_base_ids": ["library"],
                        }
                    ],
                )
            ),
        )
        monkeypatch.setenv("AIOPS_GATEWAY_CONSUMER_PUBLICATION_TARGETS_FILE", str(secondary))
    before = f.routes.get(*f.route_key)
    result = _call(
        f.d, "app-rollback-engine", {**f.payload, "expected_revision": 3, "engine": "dify", "version_no": 1}
    )
    if deny == "none":
        from aiops_diagnostics.execution import chat_execution
        from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings

        assert (
            result["ok"]
            and chat_execution.binding_for_key(GatewayServerSettings.from_env(), before.key).photo_enabled
        )
    else:
        assert not result["ok"] and f.routes.get(*f.route_key) == before


@pytest.mark.parametrize("case", ["ok", "retired-model", "no-spec", "old-edge", "retracted-old-edge"])
def test_native_implicit_version_uses_checked_restore(migrated_route, case):
    from contextlib import nullcontext

    from aiops_diagnostics.onboarding.managed_apps import SelfService

    f = migrated_route
    if case == "retracted-old-edge":
        env, tenant, entry, scenario = f.route_key
        f.routes.retract(
            environment=env, tenant_id=tenant, entry=entry, scenario=scenario, expected_revision=3
        )
    before = f.routes.get(*f.route_key)
    audit = []
    cmd = []

    def send(env, command, payload):
        cmd.append(command)
        if case in {"old-edge", "retracted-old-edge"}:
            assert command == "app-state"
            return {
                "ok": True,
                "route": {
                    "app_id": before.app_id,
                    "engine": "native",
                    "revision": before.revision,
                    "state": before.state,
                },
            }
        return _call(f.d, command, payload)

    row = {**f.ids, "workspace_id": f.d["workspace_id"], "agent_name": "trial"}
    service = SimpleNamespace(
        lock=nullcontext(),
        authorize_app=lambda *a: row,
        is_remote_app=lambda r: True,
        context=SimpleNamespace(
            agent_manager=SimpleNamespace(
                allowed_models={"retired" if case == "retired-model" else f.dual["agent_spec"]["model"]}
            ),
            store=SimpleNamespace(record_publish_audit=lambda **k: audit.append(k)),
            remote_app_runner=send,
        ),
    )

    def select():
        return SelfService.change_version(
            service,
            SimpleNamespace(user_id="test"),
            before.app_id,
            before.revision,
            1 if case == "no-spec" else 2,
        )

    if case == "ok":
        out = select()
        assert cmd == ["app-state", "app-restore-native", "app-state"] and len(audit) == 1
        assert (out["engine"], out["version_no"], out["revision"]) == ("native", 2, 4)
    else:
        with pytest.raises(
            (
                remote_app_management.SetupConflict,
                self_service_identity.SetupRefused,
                app_bundle.AppBundleError,
            )
        ):
            select()
        assert not audit and f.routes.get(*f.route_key) == before
        if case in {"old-edge", "retracted-old-edge"}:
            assert cmd == ["app-state"]


def test_app_bundle_full_lifecycle_uuid_native_keys_and_channel_evidence(tmp_path: Path) -> None:
    """5 条子命令全链路：UUID 与 native-* app_id、消费端 0600 密钥、撤回/恢复、知识授权与渠道观测。"""
    d = _prepare_target_host(tmp_path)

    # 1. 初始读态：未发布路由，模板与目标清单正确返回
    st0 = _call(
        d,
        "app-state",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["op_uuid"],
            "entry": "operator",
        },
    )
    assert st0["ok"] is True
    assert st0["route"] is None
    assert st0["snapshot"] is None
    assert st0["granted_knowledge_base_ids"] == []
    assert st0["operator_manifest_template"]["model"]["model_key"] == "deepseek-v4-1-flash-261017"
    assert st0["channel_observed"] is False
    assert "native_consumer_publish_contract" not in st0

    # 2. UUID 管家首次发布 V1 + 迭代 V2
    pub1 = _call(
        d,
        "app-publish",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["op_uuid"],
            "workspace_id": d["workspace_id"],
            "entry": "operator",
            "agent_name": "operator-jiejia",
            "expected_revision": 0,
            "actor": "mgr-1",
            "snapshot": {"node_manifest": json.dumps({"system_messages": ["v1"], "tools": []})},
            "agent_config": {
                "agent_type": "operations",
                "prompt": "v1",
                "knowledge_base_ids": [],
                "model": "deepseek-v4-1-flash-261017",
                "output_contract": "diagnosis-v1",
            },
        },
    )
    assert pub1["ok"] is True
    assert pub1["version_no"] == 1
    assert pub1["revision"] == 1
    assert pub1["action"] == "published"

    pub2 = _call(
        d,
        "app-publish",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["op_uuid"],
            "workspace_id": d["workspace_id"],
            "entry": "operator",
            "agent_name": "operator-jiejia",
            "expected_revision": 1,
            "actor": "mgr-1",
            "snapshot": {"node_manifest": json.dumps({"system_messages": ["v2"], "tools": []})},
        },
    )
    assert pub2["ok"] is True
    assert pub2["version_no"] == 2
    assert pub2["revision"] == 2
    assert pub2["agent_id"] == pub1["agent_id"]

    # 核对通过标准 Store 写入的数据可被标准 Store 完整读回
    agent_rec = AgentStore(d["db_path"]).get(pub1["agent_id"], d["tenant_id"])
    assert agent_rec.status == "published"
    assert agent_rec.published_version == 2
    route_rec = ChatRouteBindingStore(d["db_path"]).get(
        d["env"], d["tenant_id"], "operator", "operator_order_diagnosis"
    )
    assert route_rec is not None and route_rec.revision == 2 and route_rec.agent_version_no == 2
    assert SelfServiceStore(d["db_path"]).app(d["op_uuid"]) is not None

    vers = _call(
        d,
        "app-versions",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["op_uuid"],
            "entry": "operator",
        },
    )
    assert vers == {"ok": True, "versions": [2, 1]}

    # 3. 撤回 + 恢复 V1
    retracted = _call(
        d,
        "app-change-version",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["op_uuid"],
            "workspace_id": d["workspace_id"],
            "entry": "operator",
            "expected_revision": 2,
            "version_no": None,
            "actor": "mgr-1",
        },
    )
    assert retracted == {
        "ok": True,
        "app_id": d["op_uuid"],
        "entry": "operator",
        "revision": 3,
        "state": "retracted",
        "action": "retracted",
        "version_no": 2,
    }

    restored = _call(
        d,
        "app-change-version",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["op_uuid"],
            "workspace_id": d["workspace_id"],
            "entry": "operator",
            "expected_revision": 3,
            "version_no": 1,
            "actor": "mgr-1",
        },
    )
    assert restored == {
        "ok": True,
        "app_id": d["op_uuid"],
        "entry": "operator",
        "revision": 4,
        "state": "active",
        "action": "restored",
        "version_no": 1,
    }

    # 4. 零 Dify native-operator-* 接管同一环境管家路由（ADR-0377 兼容）
    pub_native = _call(
        d,
        "app-publish",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["native_op"],
            "workspace_id": "",
            "entry": "operator",
            "agent_name": f"operator-{d['native_op']}",
            "expected_revision": 4,
            "actor": "sys-1",
            "snapshot": {"node_manifest": json.dumps({"system_messages": ["native-v1"], "tools": []})},
        },
    )
    assert pub_native["ok"] is True
    assert pub_native["version_no"] == 1
    assert pub_native["revision"] == 5
    assert pub_native["agent_id"] != pub1["agent_id"]
    native_vers = _call(
        d,
        "app-versions",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["native_op"],
            "entry": "operator",
        },
    )
    assert native_vers == {"ok": True, "versions": [1]}

    # 5. 消费端 UUID 与 native-consumer-* 发布 + 0600 密钥原子写入
    con_pub = _call(
        d,
        "app-publish",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["con_uuid"],
            "workspace_id": d["workspace_id"],
            "entry": "consumer",
            "agent_name": f"consumer-{d['con_uuid']}",
            "expected_revision": 0,
            "actor": "mgr-1",
            "snapshot": {"consumer_service": {"callback_version": 6}},
            "workflow_id": "wf-100",
            "key_content": "  app-secret-key-xyz  ",
            "targets_json": json.dumps({"knowledge_base_ids": [d["kb_id"]], "live_order_status": True}),
        },
    )
    assert con_pub["ok"] is True and con_pub["revision"] == 1
    key_file = d["var_root"] / f"aiops-access-{d['env']}" / "keys" / f"{d['con_uuid']}.key"
    assert key_file.is_file()
    assert key_file.read_text(encoding="utf-8") == "app-secret-key-xyz\n"
    assert (os.stat(key_file).st_mode & 0o777) == 0o600

    replacement = {
        "environment": d["env"],
        "tenant_id": d["tenant_id"],
        "app_id": d["native_con"],
        "workspace_id": "",
        "entry": "consumer",
        "agent_name": f"consumer-{d['native_con']}",
        "expected_revision": 1,
        "actor": "mgr-1",
        "snapshot": {"consumer_service": {"callback_version": 6}},
        "workflow_id": "wf-101",
    }
    assert _call(d, "app-publish", replacement) == {"ok": False, "refused": "SETUP_EXECUTOR_UNAVAILABLE"}
    con_native_pub = _call(d, "app-publish", {**replacement, "key_content": "replacement-app-key"})
    assert con_native_pub["ok"] is True and con_native_pub["revision"] == 2

    # 6. 知识库授权与撤销
    g1 = _call(
        d,
        "app-knowledge-grant",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "knowledge_base_id": d["kb_id"],
            "allowed": True,
            "actor": "mgr-1",
        },
    )
    assert g1 == {"ok": True, "id": d["kb_id"], "allowed": True}
    st_con = _call(
        d,
        "app-state",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["con_uuid"],
            "entry": "consumer",
        },
    )
    assert st_con["granted_knowledge_base_ids"] == [d["kb_id"]]
    assert st_con["consumer_targets"] == {"live_order_status": True, "live_billing_record": False}

    g2 = _call(
        d,
        "app-knowledge-grant",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "knowledge_base_id": d["kb_id"],
            "allowed": False,
            "actor": "mgr-1",
        },
    )
    assert g2 == {"ok": True, "id": d["kb_id"], "allowed": False}
    st_con2 = _call(
        d,
        "app-state",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["con_uuid"],
            "entry": "consumer",
        },
    )
    assert st_con2["granted_knowledge_base_ids"] == []

    # 7. 渠道成功运行观测：复用标准 AgentRunStore / DifyRunStore（修正旧裸 SQL 错列名）
    run_cfg_path = tmp_path / "agent-runs.json"
    run_cfg_path.write_text(
        json.dumps(
            {
                "environment": d["env"],
                "snail_base_url": "http://127.0.0.1:1",
                "snail_app_id": "aiops-jiejia",
                "snail_app_token": "tok-jiejia",
                "snail_agent_id": 7,
                "snail_open_id": "open-id-jiejia",
                "expected_node_id": "node-1",
                "nodes": [
                    {
                        "node_id": "node-1",
                        "environment": d["env"],
                        "active": True,
                        "token_sha256": hashlib.sha256(b"node-token-0123456789").hexdigest(),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    run_cfg_path.chmod(0o600)
    subject = SubjectRecord(b_user_id="op-1", c_user_id="", tenant_id=d["tenant_id"])
    scope = ScopeContext.build(
        caller=subject,
        subject=subject,
        delegated=False,
        effective_tenant_id=d["tenant_id"],
        data_scope=DataScope(type="self"),
        roles=frozenset(),
        permissions=frozenset({"aiops:orders:read"}),
        resolved_at=datetime(2026, 11, 1, tzinfo=UTC),
    )
    run_store = AgentRunStore(d["db_path"])
    run = run_store.issue(
        scope=scope,
        order_no="ORD-1",
        config=AgentRunConfig.load(run_cfg_path),
        gateway_version="1.45.0",
    )
    assert run_store.claim(run.run_id) is True
    assert run_store.complete(run.run_id, snapshot={"ok": True}, actual_node_id="node-1", node_build="b1")
    st_op_obs = _call(
        d,
        "app-state",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["native_op"],
            "entry": "operator",
        },
    )
    assert st_op_obs["channel_observed"] is True

    dify_runs = DifyRunStore(d["db_path"])
    dify_runs.issue_spec(
        DifyRunSpec(
            run_id="run-con-1",
            qa_id="qa-1",
            scope_fingerprint="fp-con",
            scope_json="{}",
            binding_key=f"consumer_service:{d['env']}:{d['tenant_id']}",
            order_no="ORD-2",
            environment=d["env"],
            tenant_id=d["tenant_id"],
            app_id=d["con_uuid"],
            workflow_id="wf-100",
            grant_id="grant-1",
        )
    )
    assert dify_runs.bind_workflow("run-con-1", workflow_run_id="wfr-1", task_id="task-1") is True
    assert dify_runs.succeed("run-con-1") is True
    st_con_obs = _call(
        d,
        "app-state",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["con_uuid"],
            "entry": "consumer",
        },
    )
    assert st_con_obs["channel_observed"] is True


def test_app_bundle_cas_conflict_and_version_mismatch_refusal(tmp_path: Path) -> None:
    """CAS 冲突（SETUP_ROUTE_CHANGED）与版本不匹配拒绝（SETUP_VERSION_MISMATCH）保持 fail-closed。"""
    d = _prepare_target_host(tmp_path)
    pub = _call(
        d,
        "app-publish",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["op_uuid"],
            "workspace_id": d["workspace_id"],
            "entry": "operator",
            "agent_name": "operator-jiejia",
            "expected_revision": 0,
            "actor": "mgr-1",
            "snapshot": {"node_manifest": json.dumps({"system_messages": ["v1"], "tools": []})},
        },
    )
    assert pub["ok"] is True

    # 过期 revision 发布被 CAS 拒绝且不产生多余版本
    stale = _call(
        d,
        "app-publish",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["op_uuid"],
            "workspace_id": d["workspace_id"],
            "entry": "operator",
            "agent_name": "operator-jiejia",
            "expected_revision": 0,
            "actor": "mgr-1",
            "snapshot": {"node_manifest": json.dumps({"system_messages": ["stale"], "tools": []})},
        },
    )
    assert stale == {"ok": False, "conflict": "SETUP_ROUTE_CHANGED", "current_revision": 1}
    assert _call(
        d,
        "app-versions",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["op_uuid"],
            "entry": "operator",
        },
    ) == {"ok": True, "versions": [1]}

    # 跨租户/跨端占用同一 app_id 返回 SETUP_APP_CONFLICT
    app_conflict = _call(
        d,
        "app-publish",
        {
            "environment": d["env"],
            "tenant_id": "other-tenant",
            "app_id": d["op_uuid"],
            "workspace_id": d["workspace_id"],
            "entry": "operator",
            "agent_name": "operator-other",
            "expected_revision": 0,
            "actor": "mgr-1",
            "snapshot": {"node_manifest": "{}"},
        },
    )
    assert app_conflict == {"ok": False, "conflict": "SETUP_APP_CONFLICT"}

    # 撤回/恢复时 revision 过期返回 SETUP_ROUTE_CHANGED
    stale_change = _call(
        d,
        "app-change-version",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["op_uuid"],
            "workspace_id": d["workspace_id"],
            "entry": "operator",
            "expected_revision": 99,
            "version_no": None,
            "actor": "mgr-1",
        },
    )
    assert stale_change == {"ok": False, "conflict": "SETUP_ROUTE_CHANGED"}

    # 恢复不存在的版本号返回 SETUP_VERSION_MISMATCH
    missing_ver = _call(
        d,
        "app-change-version",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["op_uuid"],
            "workspace_id": d["workspace_id"],
            "entry": "operator",
            "expected_revision": 1,
            "version_no": 42,
            "actor": "mgr-1",
        },
    )
    assert missing_ver == {"ok": False, "refused": "SETUP_VERSION_MISMATCH"}

    # workspace_id 不匹配拒绝恢复
    wrong_ws = _call(
        d,
        "app-change-version",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["op_uuid"],
            "workspace_id": "00000000-0000-0000-0000-000000000000",
            "entry": "operator",
            "expected_revision": 1,
            "version_no": 1,
            "actor": "mgr-1",
        },
    )
    assert wrong_ws == {"ok": False, "refused": "SETUP_VERSION_MISMATCH"}


def test_app_bundle_rejects_invalid_schema_subcmd_env_app_id_and_missing_db(tmp_path: Path) -> None:
    """非法 schema、未登记子命令、非法环境/app_id 与缺失 gateway.db 均 fail-closed 拒绝。"""
    d = _prepare_target_host(tmp_path)

    with pytest.raises(app_bundle.AppBundleError, match="UNSUPPORTED_BUNDLE_SCHEMA"):
        app_bundle.execute_app_bundle(
            {"schema": "aiops-app-bundle/99", "subcmd": "app-state", "payload": {}},
            etc_root=d["etc_root"],
            var_root=d["var_root"],
        )

    with pytest.raises(app_bundle.AppBundleError, match="UNSUPPORTED_BUNDLE_SUBCMD"):
        app_bundle.execute_app_bundle(
            {"schema": app_bundle.APP_BUNDLE_SCHEMA, "subcmd": "probe", "payload": {}},
            etc_root=d["etc_root"],
            var_root=d["var_root"],
        )

    with pytest.raises(app_bundle.AppBundleError, match="INVALID_ENVIRONMENT"):
        _call(
            d,
            "app-state",
            {"environment": "../bad", "tenant_id": "t1", "app_id": d["op_uuid"], "entry": "operator"},
        )

    with pytest.raises(app_bundle.AppBundleError, match="INVALID_APP_QUERY"):
        _call(
            d,
            "app-state",
            {"environment": d["env"], "tenant_id": "t1", "app_id": "native-admin-bad", "entry": "operator"},
        )

    missing_env_db = d["var_root"] / "aiops-access-otherenv" / "gateway" / "gateway.db"
    with pytest.raises(app_bundle.AppBundleError, match="GATEWAY_DB_MISSING"):
        _call(
            d,
            "app-state",
            {
                "environment": "otherenv",
                "tenant_id": "t1",
                "app_id": d["op_uuid"],
                "entry": "operator",
            },
        )
    assert not missing_env_db.exists()


def test_admin_cli_environment_app_bundle_roundtrip_and_guards(tmp_path: Path) -> None:
    """aiops-admin environment-app-bundle Typer CLI 往返：合法执行、非法 schema 与超限 stdin 拒绝。"""
    d = _prepare_target_host(tmp_path)
    runner = CliRunner()
    base_args = [
        "environment-app-bundle",
        "--etc-root",
        str(d["etc_root"]),
        "--var-root",
        str(d["var_root"]),
    ]

    # 正常 app-publish 往返
    pub_bundle = {
        "schema": app_bundle.APP_BUNDLE_SCHEMA,
        "subcmd": "app-publish",
        "payload": {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["native_op"],
            "workspace_id": "",
            "entry": "operator",
            "agent_name": f"operator-{d['native_op']}",
            "expected_revision": 0,
            "actor": "cli-test",
            "snapshot": {"node_manifest": json.dumps({"system_messages": ["CLI 发版"], "tools": []})},
        },
    }
    ok_res = runner.invoke(admin_app, base_args, input=json.dumps(pub_bundle, ensure_ascii=False))
    assert ok_res.exit_code == 0, ok_res.output
    parsed = json.loads(ok_res.stdout)
    assert parsed["ok"] is True
    assert parsed["version_no"] == 1
    assert parsed["revision"] == 1

    # 非法 schema 返回非零并在 stderr/output 输出 UNSUPPORTED_BUNDLE_SCHEMA
    bad_schema = runner.invoke(
        admin_app,
        base_args,
        input=json.dumps({"schema": "aiops-app-bundle/2", "subcmd": "app-state", "payload": {}}),
    )
    assert bad_schema.exit_code == 1
    assert "UNSUPPORTED_BUNDLE_SCHEMA" in bad_schema.output

    # 超出 512 KiB stdin 上限立即拒绝
    oversized = "x" * (app_bundle.MAX_BUNDLE_BYTES + 16)
    too_big = runner.invoke(admin_app, base_args, input=oversized)
    assert too_big.exit_code == 1
    assert "BUNDLE_TOO_LARGE" in too_big.output


def test_remote_app_command_docker_exec_stdin_and_upgrade_required_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run_remote_app_command 经 docker exec -i 传 stdin JSON bundle，旧容器明确提示需先升级。"""
    captured: dict[str, Any] = {}
    monkeypatch.setattr(
        remote_app_management.host_enrollment,
        "load_enrolled_host_connection",
        lambda reg_path, env: {"environment": env, "address": "127.0.0.1"},
    )
    ctx = SimpleNamespace(
        settings=SimpleNamespace(environment_management_registry_file="/tmp/reg.json", environment="41")
    )

    def _ok_ssh(_conn, remote_args, *, stdin_text="", timeout=45.0):
        captured["remote_args"] = remote_args
        captured["stdin_text"] = stdin_text
        captured["timeout"] = timeout
        return subprocess.CompletedProcess(args=["ssh"], returncode=0, stdout='{"ok": true}\n', stderr="")

    monkeypatch.setattr(remote_app_management.host_enrollment, "run_pinned_ssh", _ok_ssh)
    payload = {"environment": "jiejia", "prompt": "含 空格、换行\n与 '单引号' \"双引号\""}
    out = remote_app_management.run_remote_app_command(ctx, "jiejia", "app-state", payload)
    assert out == {"ok": True}
    assert captured["remote_args"] == [
        "docker exec -i aiops-access-jiejia /opt/aiops/venv/bin/aiops-admin environment-app-bundle"
    ]
    assert shlex.split(captured["remote_args"][0]) == [
        "docker",
        "exec",
        "-i",
        "aiops-access-jiejia",
        "/opt/aiops/venv/bin/aiops-admin",
        "environment-app-bundle",
    ]
    assert json.loads(captured["stdin_text"]) == {
        "schema": app_bundle.APP_BUNDLE_SCHEMA,
        "subcmd": "app-state",
        "payload": payload,
    }

    # 非法环境名在触发 SSH 前就被白名单拦截
    with pytest.raises(self_service_identity.SetupRefused, match="INVALID_ENVIRONMENT"):
        remote_app_management.run_remote_app_command(ctx, "jiejia;rm -rf /", "app-state", payload)

    # 旧容器无 environment-app-bundle 子命令 -> 明确要求先走 OCI 升级
    monkeypatch.setattr(
        remote_app_management.host_enrollment,
        "run_pinned_ssh",
        lambda *_a, **_k: subprocess.CompletedProcess(
            args=["ssh"],
            returncode=2,
            stdout="",
            stderr="Error: No such command 'environment-app-bundle'.\n",
        ),
    )
    with pytest.raises(
        self_service_identity.SetupRefused, match="ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE"
    ):
        remote_app_management.run_remote_app_command(ctx, "jiejia", "app-state", payload)

    # schema 版本不兼容 -> 同样提示需升级
    monkeypatch.setattr(
        remote_app_management.host_enrollment,
        "run_pinned_ssh",
        lambda *_a, **_k: subprocess.CompletedProcess(
            args=["ssh"],
            returncode=1,
            stdout="",
            stderr='{"ok": false, "error": "UNSUPPORTED_BUNDLE_SCHEMA"}\n',
        ),
    )
    with pytest.raises(
        self_service_identity.SetupRefused, match="ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE"
    ):
        remote_app_management.run_remote_app_command(ctx, "jiejia", "app-state", payload)

    # 容器未运行等非版本兼容错误维持 SETUP_UNAVAILABLE
    monkeypatch.setattr(
        remote_app_management.host_enrollment,
        "run_pinned_ssh",
        lambda *_a, **_k: subprocess.CompletedProcess(
            args=["ssh"],
            returncode=1,
            stdout="",
            stderr="Error response from daemon: No such container: aiops-access-jiejia\n",
        ),
    )
    with pytest.raises(self_service_identity.SetupRefused, match="SETUP_UNAVAILABLE"):
        remote_app_management.run_remote_app_command(ctx, "jiejia", "app-state", payload)


def test_app_publish_rolls_back_agent_version_on_route_or_register_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """当路由 CAS 或应用登记失败时，单事务回滚不得遗留孤儿 agent_versions、已推进版本号或覆盖密钥文件。"""
    from aiops_diagnostics.dify import SetupConflict
    from aiops_diagnostics.execution.chat_route_bindings import RouteBindingError

    d = _prepare_target_host(tmp_path)
    # 1. 先正常发布 v1（消费端，含初始密钥）
    pub1 = _call(
        d,
        "app-publish",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["con_uuid"],
            "workspace_id": d["workspace_id"],
            "entry": "consumer",
            "agent_name": f"consumer-{d['con_uuid']}",
            "expected_revision": 0,
            "actor": "mgr-1",
            "snapshot": {"consumer_service": {"callback_version": 6}},
            "workflow_id": "wf-v1",
            "key_content": "secret-v1",
        },
    )
    assert pub1["ok"] is True and pub1["version_no"] == 1 and pub1["revision"] == 1
    key_file = d["var_root"] / f"aiops-access-{d['env']}" / "keys" / f"{d['con_uuid']}.key"
    assert key_file.read_text(encoding="utf-8") == "secret-v1\n"

    # 2. 模拟 agents.publish() 之后 routes.publish() 发生 ROUTE_BINDING_CONFLICT
    orig_route_publish = app_bundle.ChatRouteBindingStore.publish

    def _boom_route_conflict(self, *args, **kwargs):
        raise RouteBindingError("ROUTE_BINDING_CONFLICT", "concurrently moved")

    monkeypatch.setattr(app_bundle.ChatRouteBindingStore, "publish", _boom_route_conflict)
    res_conflict = _call(
        d,
        "app-publish",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["con_uuid"],
            "workspace_id": d["workspace_id"],
            "entry": "consumer",
            "agent_name": f"consumer-{d['con_uuid']}",
            "expected_revision": 1,
            "actor": "mgr-2",
            "snapshot": {"consumer_service": {"callback_version": 7}},
            "workflow_id": "wf-v2-rejected",
            "key_content": "secret-v2-must-not-write",
        },
    )
    assert res_conflict == {"ok": False, "conflict": "SETUP_ROUTE_CHANGED", "current_revision": 1}

    # 断言：没有残留孤儿 v2，published_version 仍为 1，密钥文件未被覆盖
    versions_after_route = _call(
        d,
        "app-versions",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["con_uuid"],
            "entry": "consumer",
        },
    )
    assert versions_after_route == {"ok": True, "versions": [1]}
    agent_after_route = AgentStore(d["db_path"]).get(pub1["agent_id"], d["tenant_id"])
    assert agent_after_route.published_version == 1
    assert agent_after_route.status == "published"
    assert key_file.read_text(encoding="utf-8") == "secret-v1\n"

    # 3. 恢复 routes.publish，模拟 self_service.register() 抛 SetupConflict -> 同样整事务回滚
    monkeypatch.setattr(app_bundle.ChatRouteBindingStore, "publish", orig_route_publish)

    def _boom_register(self, *args, **kwargs):
        raise SetupConflict("SETUP_APP_CONFLICT")

    monkeypatch.setattr(app_bundle.SelfServiceStore, "register", _boom_register)
    res_reg = _call(
        d,
        "app-publish",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["con_uuid"],
            "workspace_id": d["workspace_id"],
            "entry": "consumer",
            "agent_name": f"consumer-{d['con_uuid']}",
            "expected_revision": 1,
            "actor": "mgr-3",
            "snapshot": {"consumer_service": {"callback_version": 8}},
            "workflow_id": "wf-v3-rejected",
            "key_content": "secret-v3-must-not-write",
        },
    )
    assert res_reg == {"ok": False, "conflict": "SETUP_APP_CONFLICT"}
    assert _call(
        d,
        "app-versions",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["con_uuid"],
            "entry": "consumer",
        },
    ) == {"ok": True, "versions": [1]}
    assert AgentStore(d["db_path"]).get(pub1["agent_id"], d["tenant_id"]).published_version == 1
    assert key_file.read_text(encoding="utf-8") == "secret-v1\n"

    # 4. 首次发布消费端应用时若 write_private_text 抛 OSError -> DB 整事务回滚，不暴露缺密钥路由
    d_disk = _prepare_target_host(tmp_path / "disk_fail", env="diskfail")

    def _boom_disk(*_args, **_kwargs):
        raise OSError("ENOSPC")

    monkeypatch.undo()
    monkeypatch.setattr(app_bundle, "write_private_text", _boom_disk)
    with pytest.raises(OSError, match="ENOSPC"):
        _call(
            d_disk,
            "app-publish",
            {
                "environment": d_disk["env"],
                "tenant_id": d_disk["tenant_id"],
                "app_id": d_disk["con_uuid"],
                "workspace_id": d_disk["workspace_id"],
                "entry": "consumer",
                "agent_name": f"consumer-{d_disk['con_uuid']}",
                "expected_revision": 0,
                "actor": "mgr-disk",
                "snapshot": {"consumer_service": {"callback_version": 6}},
                "workflow_id": "wf-disk-fail",
                "key_content": "secret-disk-fail",
            },
        )
    assert (
        ChatRouteBindingStore(d_disk["db_path"]).get(
            d_disk["env"], d_disk["tenant_id"], "consumer", "consumer_order_diagnosis"
        )
        is None
    )
    assert _call(
        d_disk,
        "app-versions",
        {
            "environment": d_disk["env"],
            "tenant_id": d_disk["tenant_id"],
            "app_id": d_disk["con_uuid"],
            "entry": "consumer",
        },
    ) == {"ok": True, "versions": []}


def test_app_run_logs_readonly_projection_isolation_and_upgrade_mapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-0390：`app-run-logs` 使用 `?mode=ro` 物理只读查询、强制归属隔离并兼容旧节点升级提示。"""
    import sqlite3
    import subprocess
    from contextlib import contextmanager
    from types import SimpleNamespace

    from aiops_diagnostics.gateway import gateway_db
    from aiops_diagnostics.gateway.gateway_store import GatewayStore
    from aiops_diagnostics.onboarding import host_enrollment, remote_app_management
    from aiops_diagnostics.onboarding import self_service_identity as auth

    d = _prepare_target_host(tmp_path, env="jiejia")
    # 发布一个 operator 应用和一个 consumer 应用，用于检验归属拒绝
    pub_op = _call(
        d,
        "app-publish",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["native_op"],
            "workspace_id": d["workspace_id"],
            "entry": "operator",
            "agent_name": "operator-jiejia",
            "expected_revision": 0,
            "actor": "mgr-1",
            "snapshot": {"node_manifest": "{}"},
        },
    )
    assert pub_op["ok"] is True
    pub_con = _call(
        d,
        "app-publish",
        {
            "environment": d["env"],
            "tenant_id": d["tenant_id"],
            "app_id": d["con_uuid"],
            "workspace_id": d["workspace_id"],
            "entry": "consumer",
            "agent_name": f"consumer-{d['con_uuid']}",
            "expected_revision": 0,
            "actor": "mgr-1",
            "snapshot": {"consumer_service": {"callback_version": 6}},
            "workflow_id": "wf-con-1",
            "key_content": "secret-con-key",
        },
    )
    assert pub_con["ok"] is True

    gw_store = GatewayStore(d["db_path"])
    run_store = AgentRunStore(d["db_path"])
    subject_a = SubjectRecord(b_user_id="emp-jiejia-1", c_user_id="", tenant_id=d["tenant_id"])
    scope_a = ScopeContext.build(
        caller=subject_a,
        subject=subject_a,
        delegated=False,
        effective_tenant_id=d["tenant_id"],
        data_scope=DataScope(type="organ", site_ids=("SITE-1",)),
        roles=frozenset({"operator"}),
        permissions=frozenset(),
        resolved_at=datetime(2026, 11, 30, tzinfo=UTC),
    )
    subject_b = SubjectRecord(b_user_id="emp-other", c_user_id="", tenant_id="other-tenant")
    scope_b = ScopeContext.build(
        caller=subject_b,
        subject=subject_b,
        delegated=False,
        effective_tenant_id="other-tenant",
        data_scope=DataScope(type="organ", site_ids=("SITE-9",)),
        roles=frozenset({"operator"}),
        permissions=frozenset(),
        resolved_at=datetime(2026, 11, 30, tzinfo=UTC),
    )

    run_ok = run_store.issue_native(
        scope=scope_a,
        order_no="ORD-JJ-001",
        environment=d["env"],
        app_id=d["native_op"],
        agent_id="operator_main",
        gateway_version="1.47.0",
        expected_agent_version="spec-1",
        chat_binding=f"jiejia:{d['tenant_id']}:operator:operator_order_diagnosis",
        execution_manifest="{}",
        route_revision=1,
        publication_app_id=d["native_op"],
        operation="operator_agent",
        language="zh",
    )
    qa_ok = gw_store.create_assistant_question(
        scope_a.scope_fingerprint, "排查捷佳订单异常", tenant_id=d["tenant_id"]
    )
    run_store.bind_qa(run_ok.run_id, qa_ok["qa_id"])
    with run_store._connection(write=True) as conn:
        conn.execute(
            "UPDATE agent_runs SET state='succeeded', snapshot_json=? WHERE run_id=?",
            (json.dumps({"answer": "PRIVATE-EDGE-ANSWER", "delivery_mode": "diagnosis"}), run_ok.run_id),
        )
    run_foreign = run_store.issue_native(
        scope=scope_b,
        order_no="ORD-FOREIGN",
        environment=d["env"],
        app_id=d["native_op"],
        agent_id="operator_main",
        gateway_version="1.47.0",
        expected_agent_version="spec-1",
        chat_binding="jiejia:other-tenant:operator:operator_order_diagnosis",
        execution_manifest="{}",
        route_revision=1,
        publication_app_id=d["native_op"],
        operation="operator_agent",
        language="zh",
    )

    # 1. 物理只读（0444 权限 + SQLite authorizer 拒绝写 SQL + 禁止调用 gateway_schema.ensure）
    monkeypatch.setattr(
        app_bundle.gateway_schema,
        "ensure",
        lambda *_args, **_kwargs: pytest.fail("app-run-logs must never run gateway_schema.ensure"),
    )
    orig_conn = gateway_db.connection
    forbidden: list[tuple[int, str | None]] = []

    def _ro_authorizer(action, arg1, _arg2, _db, _trigger):
        if action in {
            sqlite3.SQLITE_SELECT,
            sqlite3.SQLITE_READ,
            sqlite3.SQLITE_FUNCTION,
            sqlite3.SQLITE_TRANSACTION,
        }:
            return sqlite3.SQLITE_OK
        forbidden.append((action, arg1))
        return sqlite3.SQLITE_DENY

    @contextmanager
    def _observed_ro_conn(*args, **kwargs):
        assert kwargs.get("readonly") is True
        with orig_conn(*args, **kwargs) as conn:
            conn.set_authorizer(_ro_authorizer)
            yield conn

    monkeypatch.setattr(gateway_db, "connection", _observed_ro_conn)
    d["db_path"].chmod(0o444)
    try:
        listed = _call(
            d,
            "app-run-logs",
            {
                "environment": d["env"],
                "tenant_id": d["tenant_id"],
                "app_id": d["native_op"],
                "page": 1,
                "limit": 20,
            },
        )
        assert listed["ok"] is True
        assert listed["page"] == 1
        assert listed["has_more"] is False
        assert [item["run_id"] for item in listed["items"]] == [run_ok.run_id]
        assert listed["items"][0]["question"] == "排查捷佳订单异常"
        assert "PRIVATE" not in json.dumps(listed, ensure_ascii=False)
        assert "emp-jiejia-1" not in json.dumps(listed, ensure_ascii=False)
        assert forbidden == []

        detail = _call(
            d,
            "app-run-logs",
            {
                "environment": d["env"],
                "tenant_id": d["tenant_id"],
                "app_id": d["native_op"],
                "run_id": run_ok.run_id,
            },
        )
        assert detail["ok"] is True
        assert detail["item"] == listed["items"][0]

        # 2. 跨租户 run_id 不可查，返回 OPERATOR_RUN_NOT_FOUND
        missing = _call(
            d,
            "app-run-logs",
            {
                "environment": d["env"],
                "tenant_id": d["tenant_id"],
                "app_id": d["native_op"],
                "run_id": run_foreign.run_id,
            },
        )
        assert missing == {"ok": False, "refused": "OPERATOR_RUN_NOT_FOUND"}

        # 3. 纵深归属拒绝：传入 consumer app 或错误租户的已登记 operator app -> SETUP_APP_FORBIDDEN
        assert _call(
            d,
            "app-run-logs",
            {"environment": d["env"], "tenant_id": d["tenant_id"], "app_id": d["con_uuid"]},
        ) == {"ok": False, "refused": "SETUP_APP_FORBIDDEN"}
        assert _call(
            d,
            "app-run-logs",
            {"environment": d["env"], "tenant_id": "other-tenant", "app_id": d["native_op"]},
        ) == {"ok": False, "refused": "SETUP_APP_FORBIDDEN"}

        # 4. 非法参数 fail-closed
        for bad_payload in (
            {"environment": d["env"], "tenant_id": "-1", "app_id": d["native_op"]},
            {"environment": d["env"], "tenant_id": d["tenant_id"], "app_id": d["native_op"], "page": 0},
            {"environment": d["env"], "tenant_id": d["tenant_id"], "app_id": d["native_op"], "limit": 51},
            {
                "environment": d["env"],
                "tenant_id": d["tenant_id"],
                "app_id": d["native_op"],
                "run_id": "bad-run-id",
            },
        ):
            with pytest.raises(app_bundle.AppBundleError, match="INVALID_APP_RUN_LOGS"):
                _call(d, "app-run-logs", bad_payload)
    finally:
        d["db_path"].chmod(0o600)

    # 5. remote_operator_run_logs 拒绝非平台账号，且旧容器返回 UNSUPPORTED_BUNDLE_SUBCMD 映射升级码
    monkeypatch.undo()
    fake_service = SimpleNamespace(
        context=SimpleNamespace(
            remote_app_runner=lambda env, subcmd, payload: {
                "ok": True,
                "items": [{"run_id": run_ok.run_id}],
                "page": payload.get("page", 1),
                "has_more": False,
            }
        )
    )
    row = {"environment": d["env"], "tenant_id": d["tenant_id"], "app_id": d["native_op"]}
    with pytest.raises(auth.SetupRefused, match="SETUP_PLATFORM_PERMISSION_REQUIRED"):
        remote_app_management.remote_operator_run_logs(fake_service, SimpleNamespace(platform=False), row)
    ok_res = remote_app_management.remote_operator_run_logs(
        fake_service, SimpleNamespace(platform=True), row, page=2, limit=10
    )
    assert ok_res == {"items": [{"run_id": run_ok.run_id}], "page": 2, "has_more": False}

    # 模拟旧客户机容器（v1.46.0）不认识 app-run-logs 子命令
    monkeypatch.setattr(auth, "management_registry_path", lambda _ctx: "/tmp/reg.json")
    monkeypatch.setattr(host_enrollment, "load_enrolled_host_connection", lambda *_a: SimpleNamespace())
    monkeypatch.setattr(
        host_enrollment,
        "run_pinned_ssh",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            args=["ssh"],
            returncode=1,
            stdout="",
            stderr='{"ok": false, "error": "UNSUPPORTED_BUNDLE_SUBCMD"}\n',
        ),
    )
    with pytest.raises(auth.SetupRefused, match="ENVIRONMENT_UPGRADE_REQUIRED_FOR_APP_BUNDLE"):
        remote_app_management.run_remote_app_command(
            SimpleNamespace(), d["env"], "app-run-logs", {"environment": d["env"]}
        )

    # 6. 返回 JSON 含 U+2028 / U+2029 Unicode 行分隔符时不被 splitlines() 误截断
    unicode_payload = {
        "ok": True,
        "items": [{"run_id": run_ok.run_id, "question": "排查订单\u2028分账异常\u2029核对"}],
        "page": 1,
        "has_more": False,
    }
    monkeypatch.setattr(
        host_enrollment,
        "run_pinned_ssh",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            args=["ssh"],
            returncode=0,
            stdout=json.dumps(unicode_payload, ensure_ascii=False) + "\n",
            stderr="",
        ),
    )
    decoded = remote_app_management.run_remote_app_command(
        SimpleNamespace(), d["env"], "app-run-logs", {"environment": d["env"]}
    )
    assert decoded == unicode_payload


def test_shortcut_bundle_rechecks_registered_app_and_entry(tmp_path):
    d = _prepare_target_host(tmp_path)
    SelfServiceStore(d["db_path"]).register(
        app_id=d["op_uuid"],
        tenant_id=d["tenant_id"],
        workspace_id=d["workspace_id"],
        agent_name="op",
        profile_id="p",
        actor="fixture",
        environment=d["env"],
        entry="operator",
    )
    scope = {
        "environment": d["env"],
        "tenant_id": d["tenant_id"],
        "business_entry": "operator",
        "app_id": d["op_uuid"],
        "actor": "editor",
    }

    def call(op, **fields):
        return _call(d, "app-shortcuts", {**scope, "operation": op, **fields})

    draft = call("save", code="test", intent="knowledge", labels={"zh": "帮助"})["shortcut"]
    assert draft in call("list")["shortcuts"]
    period = call("save", code="period", intent="knowledge", labels={"zh": "周期报告"}, requires_period=True)
    assert period["shortcut"]["requires_period"] is True
    assert period["shortcut"] in call("list")["shortcuts"]
    for bad in (
        {"business_entry": "consumer"},
        {"tenant_id": "other"},
        {"tenant_id": "__platform__"},
        {"app_id": d["con_uuid"]},
    ):
        assert call(
            "action", action="delete", shortcut_id=draft["shortcut_id"], expected_revision=1, **bad
        ) == {"ok": False, "refused": "SHORTCUT_FORBIDDEN"}
    assert call("action", action="publish", shortcut_id=draft["shortcut_id"], expected_revision=2) == {
        "ok": False,
        "conflict": "SHORTCUT_REVISION_CONFLICT",
    }
    assert (
        call("action", action="publish", shortcut_id=draft["shortcut_id"], expected_revision=1)["version"][
            "published_by"
        ]
        == "editor"
    )


def test_operator_state_projects_latest_capability_from_target_environment(tmp_path):
    from aiops_diagnostics.gateway import gateway_db

    d = _prepare_target_host(tmp_path)
    query = dict(environment=d["env"], tenant_id=d["tenant_id"], app_id=d["op_uuid"], entry="operator")
    assert _call(d, "app-state", query)["node_capabilities"] is None
    body = {"tools_sha256": "observed", "tool_contract": "cpms", "schemas": ["operator-agent/1"]}
    with gateway_db.connection(d["db_path"], write=True) as conn:
        for env, node, timestamp in [(d["env"], "old", 1), (d["env"], "new", 2), ("other", "foreign", 3)]:
            conn.execute(
                "INSERT INTO execution_node_capabilities(environment,node_id,body,observed_at) "
                "VALUES(?,?,?,?)",
                (env, node, json.dumps({**body, "private": "ignored"}), timestamp),
            )
    assert _call(d, "app-state", query)["node_capabilities"] == {**body, "node_id": "new", "observed_at": 2}
    # 当 runtime/agent-runs.json 声明了 expected_node_id 时，仅采信该预期执行节点的能力上报
    runtime_dir = d["etc_root"] / f"aiops-access-{d['env']}" / "runtime"
    (runtime_dir / "agent-runs.json").write_text(json.dumps({"expected_node_id": "old"}), encoding="utf-8")
    assert _call(d, "app-state", query)["node_capabilities"] == {**body, "node_id": "old", "observed_at": 1}
