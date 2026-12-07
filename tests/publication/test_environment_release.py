"""受管发布包复用原版本/route事务，恢复不写回历史revision。"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from consumer.test_consumer_agent_flow import candidate
from dify.test_dual_entry import dual  # noqa: F401
from operations.test_operator_cpms import operator  # noqa: F401

from aiops_diagnostics.common.private_files import write_private_text
from aiops_diagnostics.consumer.agent_contract import agent_publication_settings as publication_settings
from aiops_diagnostics.consumer.consumer_publication import frozen_settings
from aiops_diagnostics.consumer.knowledge_access import KnowledgeGrants
from aiops_diagnostics.dify.self_service_store import SelfServiceStore
from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore
from aiops_diagnostics.onboarding import release
from aiops_diagnostics.onboarding.registry import apply


@pytest.fixture
def prepared(dual, tmp_path, monkeypatch):  # noqa: F811
    ctx = dual.context
    ctx.settings.environment = "env-a"
    ctx.agent_manager.allowed_models |= {"synthetic-model"}
    workspace = "workspace-tenant-b"
    operator_app = "aaaaaaaa-1111-2222-3333-111111111111"
    consumer_app = "bbbbbbbb-1111-2222-3333-111111111111"
    store = SelfServiceStore(ctx.settings.database_file)
    store.register(
        app_id=operator_app,
        tenant_id="TENANT-B",
        workspace_id=workspace,
        agent_name="new-operator",
        profile_id="default",
        actor="environment-runtime",
        environment="env-a",
    )
    store.register(
        app_id=consumer_app,
        tenant_id="TENANT-B",
        workspace_id=workspace,
        agent_name="new-consumer",
        profile_id="",
        actor="environment-runtime",
        environment="env-a",
        entry="consumer",
        targets={"knowledge_base_ids": ["kb-own"], "live_order_status": True, "live_billing_record": True},
    )
    directory = tmp_path / "registry/environment.json"
    apply(
        directory,
        [
            {
                "id": "env-a",
                "name": "test",
                "enabled": True,
                "gateway_url": "https://target.example",
                "company_gateway_url": "https://cpms.example",
                "cpms_base_url": "https://cpms.example/cpms",
                "config_ref": str(ctx.settings.server_config_file),
                "tenants": [
                    {"id": "TENANT-A", "name": "old", "enabled": True},
                    {"id": "TENANT-B", "name": "new", "enabled": False},
                ],
            }
        ],
        expected_revision=0,
        actor="fixture",
        managers=[],
    )
    ctx.settings.environment_registry_file = str(directory)
    ctx.settings._environment_registry = None
    key = Path(ctx.settings.chat_dify_key_dir) / (consumer_app + ".key")
    write_private_text(key, "synthetic-app-key")
    flow = json.loads(json.dumps(candidate()).replace("__MODEL__", "aiops-api"))
    ceiling = frozen_settings(
        {
            "tenant_id": "TENANT-B",
            "environment": "env-a",
            "source": "managed",
            "app_id": consumer_app,
            "knowledge_base_ids": ["kb-own"],
            "live_order_status": True,
            "live_billing_record": True,
        }
    )
    frozen = publication_settings(flow, ceiling, [{"knowledge_base_id": "kb-own", "audience": "customer"}])
    manifest = dual.f["route"]
    previous = ctx.agent_manager.store.version(
        manifest.agent_id, "TENANT-A", manifest.agent_version_no
    ).snapshot
    doc = {
        "schema": "aiops-environment-release/1",
        "id": "task_" + "d" * 32,
        "environment": "env-a",
        "tenant_id": "TENANT-B",
        "workspace_id": workspace,
        "actor": "admin",
        "apps": {
            "operator": {
                "app_id": operator_app,
                "manifest": previous["node_manifest"],
                "prompt": "frozen operator prompt",
            },
            "consumer": {
                "app_id": consumer_app,
                "workflow": flow,
                "workflow_id": "cccccccc-1111-2222-3333-111111111111",
                "settings": frozen,
                "key": "synthetic-app-key",
            },
        },
    }
    monkeypatch.setattr(
        release,
        "for_application",
        lambda *a: SimpleNamespace(
            list_knowledge_bases=lambda: [{"knowledge_base_id": "kb-own", "audience": "customer"}]
        ),
    )
    KnowledgeGrants(ctx.settings.database_file).grant("TENANT-B", "env-a", "kb-own", "operator")
    return ctx, doc


def test_frozen_import_route_cas_and_restore_preserve_existing_tenant(prepared):
    ctx, doc = prepared
    routes = ChatRouteBindingStore(ctx.settings.chat_route_bindings_file)
    before = [r for r in routes.all() if r.tenant_id == "TENANT-A"]
    first = release.operation(ctx, doc, "prepare")
    assert set(first["versions"]) == {"operator", "consumer"}
    version = first["versions"]["consumer"]
    snapshot = ctx.agent_manager.store.version(
        version["agent_id"], doc["tenant_id"], version["version_no"]
    ).snapshot
    assert snapshot["agent_spec"]["entry"] == "consumer"
    assert (
        snapshot["agent_spec"]["knowledge_base_ids"]
        == doc["apps"]["consumer"]["settings"]["knowledge_base_ids"]
    )
    assert snapshot["agent_spec"]["model"] == snapshot["model"]
    assert release.operation(ctx, doc, "prepare")["versions"] == first["versions"]
    assert routes.get("env-a", "TENANT-B", "consumer", "consumer_service") is None
    published = release.operation(ctx, doc, "publish")
    assert published["routes"] == {"operator": 1, "consumer": 1}
    assert release.operation(ctx, doc, "publish")["routes"] == published["routes"]
    restored = release.operation(ctx, doc, "restore")
    assert restored["phase"] == "restored" and restored["restored_routes"] == {"operator": 2, "consumer": 2}
    assert [r for r in routes.all() if r.tenant_id == "TENANT-A"] == before
    assert not routes.get("env-a", "TENANT-B", "consumer", "consumer_service").active


@pytest.mark.parametrize("tighten", ["status", "app-library", "revoked"])
def test_import_rechecks_target_after_remote_knowledge_read(prepared, monkeypatch, tighten):
    ctx, doc = prepared
    app = doc["apps"]["consumer"]["app_id"]
    db = ctx.settings.database_file
    store = SelfServiceStore(db)

    def list_owned():
        if tighten == "revoked":
            KnowledgeGrants(db).revoke("TENANT-B", "env-a", "kb-own")
        else:
            limits = json.loads(store.app(app)["targets_json"])
            if tighten == "status":
                limits["live_order_status"] = False
            else:
                limits["knowledge_base_ids"] = []
            store.set_targets(app, limits)
        return [{"knowledge_base_id": "kb-own", "audience": "customer"}]

    monkeypatch.setattr(
        release, "for_application", lambda *a: SimpleNamespace(list_knowledge_bases=list_owned)
    )
    with pytest.raises(ValueError, match="no longer"):
        release.operation(ctx, doc, "prepare")
    with store.connection(write=False) as conn:
        assert not conn.execute(
            "SELECT 1 FROM agent_versions WHERE json_extract(snapshot_json,'$.app_id')=?", (app,)
        ).fetchone()


def test_import_keeps_legacy_operator_description_without_inheriting_native_spec(prepared):
    ctx, doc = prepared

    def snapshot():
        version = release.import_versions(ctx, doc)["operator"]
        return ctx.agent_manager.store.version(
            version["agent_id"], doc["tenant_id"], version["version_no"]
        ).snapshot

    first = snapshot()
    assert first["agent_spec"]["entry"] == "operator"
    changed = json.loads(first["node_manifest"])
    changed["tools"][0]["description"] = "此前发布的节点说明"
    doc["apps"]["operator"]["manifest"] = json.dumps(changed)
    current = snapshot()
    assert current["node_manifest"] == doc["apps"]["operator"]["manifest"] and "agent_spec" not in current


def test_import_refuses_truthy_non_boolean_capability(prepared):
    ctx, doc = prepared
    doc["apps"]["consumer"]["settings"]["live_order_status"] = "false"
    with pytest.raises(ValueError, match="invalid consumer capability"):
        release.import_versions(ctx, doc)


def test_import_rejects_operator_tool_removed_from_target_template(prepared):
    from aiops_diagnostics.execution import node_publication

    ctx, doc = prepared
    app = doc["apps"]["operator"]
    row = SelfServiceStore(ctx.settings.database_file).app(app["app_id"])
    target = node_publication.managed_target(ctx.settings, row["profile_id"], app["app_id"], doc["tenant_id"])
    data = json.loads(Path(target.manifest_file).read_text())
    assert set(t["name"] for t in json.loads(app["manifest"])["tools"])
    data["tools"] = []
    write_private_text(Path(target.manifest_file), json.dumps(data))
    with pytest.raises(ValueError, match="tools exceed"):
        release.import_versions(ctx, doc)


def test_delegation_only_import_cannot_activate_native_without_local_grant(prepared):
    ctx, doc = prepared
    # 此模拟旧目标从未有本地授权行，原远端委派仍有效。
    with SelfServiceStore(ctx.settings.database_file).connection(write=True) as conn:
        conn.execute(
            "DELETE FROM consumer_knowledge_grants WHERE environment=? AND tenant_id=? "
            "AND knowledge_base_id=?",
            ("env-a", "TENANT-B", "kb-own"),
        )
    version = release.operation(ctx, doc, "prepare")["versions"]["consumer"]
    snapshot = ctx.agent_manager.store.version(
        version["agent_id"], "TENANT-B", version["version_no"]
    ).snapshot
    assert "agent_spec" not in snapshot
    with pytest.raises(ValueError, match="native publication requires agent_spec"):
        release.operation(ctx, doc, "publish")
    assert not any(
        r.active and r.tenant_id == doc["tenant_id"]
        for r in ChatRouteBindingStore(ctx.settings.chat_route_bindings_file).all()
    )


def test_import_never_reuses_native_spec_from_an_older_snapshot(prepared):
    from aiops_diagnostics.execution import execution_manifest

    ctx, doc = prepared
    first = release.import_versions(ctx, doc)

    def snapshot(versions, entry):
        v = versions[entry]
        return ctx.agent_manager.store.version(v["agent_id"], doc["tenant_id"], v["version_no"]).snapshot

    operator_spec = snapshot(first, "operator")["agent_spec"]
    assert operator_spec["entry"] == "operator"
    assert operator_spec["allowed_tools"] == [
        t["name"] for t in json.loads(doc["apps"]["operator"]["manifest"])["tools"]
    ]
    # 下一版仍可在旧引擎执行，但旧规范不能冒充新版本的 native 能力。
    op = json.loads(doc["apps"]["operator"]["manifest"])
    op.update(
        schema=execution_manifest.OPERATOR_SCHEMA, history_policy=execution_manifest.FIXED_HISTORY_POLICY
    )
    doc["apps"]["operator"]["manifest"] = json.dumps(op)
    answer = doc["apps"]["consumer"]["workflow"]["graph"]["nodes"][1]["data"]
    answer["retry_config"] = {"retry_enabled": True}
    second = release.import_versions(ctx, doc)
    for entry in ("operator", "consumer"):
        assert second[entry]["version_no"] > first[entry]["version_no"]
        assert "agent_spec" not in snapshot(second, entry)
        assert "agent_spec" in snapshot(first, entry)
    assert release.import_versions(ctx, doc) == second


def test_route_concurrent_change_is_not_overwritten(prepared):
    ctx, doc = prepared
    state = release.operation(ctx, doc, "prepare")
    routes = ChatRouteBindingStore(ctx.settings.chat_route_bindings_file)
    v = state["versions"]["consumer"]
    routes.publish(
        environment="env-a",
        tenant_id="TENANT-B",
        entry="consumer",
        scenario="consumer_service",
        engine="native",
        agent_id=v["agent_id"],
        agent_version_no=v["version_no"],
        app_id="different-app",
        workflow_id=v["workflow_id"],
        workflow_key_ref="different-key",
        expected_revision=0,
    )
    with pytest.raises(ValueError, match="route changed"):
        release.operation(ctx, doc, "publish")
    assert routes.get("env-a", "TENANT-B", "consumer", "consumer_service").app_id == "different-app"


def test_partial_publish_and_partial_restore_reconcile_without_repeating_cas(prepared, monkeypatch):
    ctx, doc = prepared
    release.operation(ctx, doc, "prepare")
    advance = release.advance

    def fail_consumer(context, document, versions, expected):
        if "consumer" in versions:
            raise ValueError("simulated second endpoint unavailable")
        return advance(context, document, versions, expected)

    monkeypatch.setattr(release, "advance", fail_consumer)
    with pytest.raises(ValueError, match="second endpoint"):
        release.operation(ctx, doc, "publish")
    assert release.read_record(ctx.settings, doc["id"])["routes"] == {"operator": 1}
    monkeypatch.setattr(release, "advance", advance)
    published = release.operation(ctx, doc, "publish")
    assert published["routes"] == {"operator": 1, "consumer": 1}
    restore = release.restore

    def fail_restore(context, document, previous, expected):
        if "consumer" in previous:
            raise ValueError("simulated restore unavailable")
        return restore(context, document, previous, expected)

    monkeypatch.setattr(release, "restore", fail_restore)
    with pytest.raises(ValueError, match="restore unavailable"):
        release.operation(ctx, doc, "restore")
    assert release.read_record(ctx.settings, doc["id"])["restored_routes"] == {"operator": 2}
    monkeypatch.setattr(release, "restore", restore)
    recovered = release.operation(ctx, doc, "restore")
    assert recovered["restored_routes"] == {"operator": 2, "consumer": 2}
    assert release.operation(ctx, doc, "restore") == recovered


def test_same_content_later_revision_is_not_owned_by_this_operation(prepared):
    ctx, doc = prepared
    release.operation(ctx, doc, "prepare")
    release.operation(ctx, doc, "publish")
    routes = ChatRouteBindingStore(ctx.settings.chat_route_bindings_file)
    row = routes.get("env-a", "TENANT-B", "operator", "operator_order_diagnosis")
    from dataclasses import asdict

    other = asdict(row)
    for key in ("state", "revision", "updated_at"):
        other.pop(key)
    routes.publish(**other, expected_revision=1)
    with pytest.raises(ValueError, match="route changed"):
        release.operation(ctx, doc, "publish")
    with pytest.raises(ValueError, match="route changed"):
        release.operation(ctx, doc, "restore")
    assert routes.get("env-a", "TENANT-B", "operator", "operator_order_diagnosis").revision == 2


@pytest.mark.parametrize(
    "field,value",
    [("workflow_id", "different-workflow"), ("workflow_key_ref", "/other.key"), ("engine", "node")],
)
def test_foreign_route_with_same_version_is_not_adopted_or_restored(prepared, field, value):
    ctx, doc = prepared
    state = release.operation(ctx, doc, "prepare")
    routes = ChatRouteBindingStore(ctx.settings.chat_route_bindings_file)
    wanted = dict(state["versions"]["consumer"]["binding"])
    wanted.pop("state")
    if field != "engine":
        wanted[field] = value
    foreign = routes.publish(**wanted, expected_revision=0)
    if field == "engine":
        # 已存在的旧库才会有这样的行；不能经过现役发布器新建。
        with routes._connection(write=True) as conn:
            conn.execute(
                "UPDATE chat_route_bindings SET engine=? WHERE tenant_id=? AND entry=?",
                (value, foreign.tenant_id, foreign.entry),
            )
        foreign = routes.by_key(foreign.key)
    with pytest.raises(ValueError, match="route changed"):
        release.operation(ctx, doc, "publish")
    with pytest.raises(ValueError, match="route changed"):
        release.operation(ctx, doc, "restore")
    assert routes.get(doc["environment"], doc["tenant_id"], "consumer", "consumer_service") == foreign


@pytest.mark.parametrize("health_failure", [False, True])
def test_day2_manifest_is_part_of_switch_and_rollback(tmp_path, monkeypatch, health_failure):
    import os

    from aiops_diagnostics.onboarding import host_release_agent as agent

    env = "sample"
    for attr in ("ETC_BASE", "OPT_BASE", "VAR_BASE", "SYSTEMD_DIR"):
        monkeypatch.setattr(agent, attr, tmp_path / attr)
    monkeypatch.setattr(agent.subprocess, "run", lambda *_a, **_kw: SimpleNamespace(returncode=0))
    uid, gid = os.getuid(), os.getgid()
    monkeypatch.setattr(agent.pwd, "getpwnam", lambda _: SimpleNamespace(pw_uid=uid, pw_gid=gid))
    stage, bak = tmp_path / "stage", tmp_path / "backup"
    stage.mkdir()
    agent.SYSTEMD_DIR.mkdir()
    svc = f"aiops-access-{env}.service"
    (stage / svc).write_text("unit")
    root = agent._opt_root(env)
    root.mkdir(parents=True)
    (root / "installed.json").write_text(
        json.dumps({"runtime_mode": "docker", "version": "old", "image_ref": "old-image"})
    )
    manifest = agent._etc_root(env) / "runtime/operator-manifest.json"
    manifest.parent.mkdir(parents=True)
    original = b'{"tenant":"preserved", "tools":[]}'
    manifest.write_bytes(original)
    defs = [{"name": "cpms_order_settlement", "description": "read", "input_schema": "{}"}]
    (stage / "operator-tools-defs.json").write_text(json.dumps(defs))

    def health(_port, target_ver):
        if target_ver == "new":
            assert json.loads(manifest.read_bytes()) == {"tenant": "preserved", "tools": defs}
            assert manifest.stat().st_mode & 0o777 == 0o600
            if health_failure:
                raise RuntimeError("health failed")
        return {}

    monkeypatch.setattr(agent, "_poll_health", health)
    payload = dict(
        env=env,
        port=8888,
        bak_dir=str(bak),
        stage_dir=str(stage),
        target_ver="new",
        target_rev="rev",
        target_tag="tag",
        image_ref="ref",
        image_digest="digest",
        run_uid=uid,
        run_gid=gid,
        force_drain=True,
    )
    if health_failure:
        with pytest.raises(SystemExit, match="AUTO_ROLLED_BACK:health failed"):
            agent.cmd_switch(payload)
    else:
        assert agent.cmd_switch(payload)["operator_manifest_changed"]
        record = json.loads((root / "installed.json").read_text())["previous_release"]
        assert Path(record["manifest_backup_path"]).read_bytes() == original
        assert agent.cmd_rollback({"env": env, "port": 8888})["manifest_restored"]
    assert manifest.read_bytes() == original
    assert manifest.stat().st_mode & 0o777 == 0o600
