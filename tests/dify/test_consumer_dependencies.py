"""客户端依赖与业务连接（R11）：开通就把实际依赖准备到**可回读**，而不是只复制 DSL。

独立验收的反例：只为租户 A 登记了 CPMS，开通租户 B 仍返回 `completed/published=true`，
而 `ConsumerToolGrants._cpms_base(B)` 报 `TENANT_ENDPOINT_UNRESOLVED` —— 客户第一次查单才会
发现。这里断言：有已批准连接 ⇒ 登记并解析；没有 ⇒ **这一端直接失败**，不谎报就绪。
"""

from types import SimpleNamespace

import pytest

from aiops_diagnostics.consumer.consumer_tool_grants import ConsumerToolGrants, ConsumerToolRefused
from aiops_diagnostics.consumer.knowledge_access import ConsumerEndpoints, approved_endpoint
from aiops_diagnostics.onboarding import self_service_prepare as prepare
from aiops_diagnostics.onboarding.self_service_identity import SetupRefused


def settings(tmp_path, **overrides):
    body = {
        "database_file": str(tmp_path / "gateway.db"),
        "execution_environment": "env-a",
        "charging_status_base_url": "",
    }
    body.update(overrides)
    return SimpleNamespace(**body)


def catalogue(tmp_path, *environments):
    import json
    import os

    path = tmp_path / "business-environments.json"
    path.write_text(
        json.dumps({"schema": "aiops-business-environments/1", "environments": list(environments)})
    )
    os.chmod(path, 0o600)
    return str(path)


def test_a_tenant_with_no_pinned_address_uses_the_approved_catalogue(tmp_path):
    """一键开通的分界：新客户不必改环境变量 —— 清单里已批准的地址直接接住。"""
    s = settings(
        tmp_path,
        business_environments_file=catalogue(
            tmp_path, {"id": "cpms-41", "base_url": "https://cpms.example.test"}
        ),
    )
    assert prepare.consumer_endpoint(SimpleNamespace(settings=s), "TENANT-NEW") == "https://cpms.example.test"
    assert ConsumerEndpoints(s.database_file).get("TENANT-NEW", "env-a") == "https://cpms.example.test"


def test_registry_onboarding_does_not_copy_a_second_connection(tmp_path):
    from aiops_diagnostics.consumer.knowledge_access import consumer_endpoint
    from aiops_diagnostics.onboarding.registry import apply

    path = tmp_path / "registry" / "directory.json"
    row = {
        "id": "env-a",
        "enabled": True,
        "gateway_url": "https://gateway.example.test",
        "cpms_base_url": "https://cpms.example.test/charging-pile",
        "config_ref": str(tmp_path / "production.env"),
        "tenants": [{"id": "TENANT-A", "enabled": True}],
    }
    apply(path, [row], expected_revision=0, actor="operator")
    s = settings(tmp_path, environment="env-a", environment_registry_file=str(path))
    old = ConsumerEndpoints(s.database_file)
    old.register("TENANT-A", "env-a", "https://obsolete.example.test", "legacy")
    expected = row["cpms_base_url"]
    assert prepare.consumer_endpoint(SimpleNamespace(settings=s), "TENANT-A") == expected
    assert consumer_endpoint(s, "TENANT-A") == expected
    assert old.get("TENANT-A", "env-a") == "https://obsolete.example.test"
    row["tenants"][0]["enabled"] = False
    apply(path, [row], expected_revision=1, actor="operator")
    from aiops_diagnostics.onboarding.registry import RegistryError

    with pytest.raises(RegistryError, match="TENANT_ENVIRONMENT_NOT_ENABLED"):
        prepare.consumer_endpoint(SimpleNamespace(settings=s), "TENANT-A")


def test_runtime_registry_rejects_separate_business_catalogue(tmp_path):
    from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings

    s = GatewayServerSettings(
        data_home=tmp_path,
        database_file=tmp_path / "gateway.db",
        environment_registry_file=str(tmp_path / "registry.json"),
        business_environments_file=catalogue(tmp_path, {"id": "old", "base_url": "https://old.example.test"}),
    )
    with pytest.raises(ValueError, match="cannot use a separate business catalogue"):
        s.validate()


def test_a_pinned_tenant_keeps_its_own_address_even_when_a_catalogue_exists(tmp_path):
    """环境变量是权威覆盖：运维按租户钉死的地址优先于清单。"""
    s = settings(
        tmp_path,
        charging_status_base_url="TENANT-A:https://a.example.test",
        business_environments_file=catalogue(
            tmp_path, {"id": "cpms-41", "base_url": "https://cpms.example.test"}
        ),
    )
    assert prepare.consumer_endpoint(SimpleNamespace(settings=s), "TENANT-A") == "https://a.example.test"
    assert prepare.consumer_endpoint(SimpleNamespace(settings=s), "TENANT-B") == "https://cpms.example.test"


def test_two_catalogued_environments_without_a_default_refuse_instead_of_guessing(tmp_path):
    """多项且无默认 ⇒ 拒绝。按文件顺序取第一个会把"顺序"变成语义，接错客户却显示成功。"""
    s = settings(
        tmp_path,
        business_environments_file=catalogue(
            tmp_path,
            {"id": "a", "base_url": "https://a.example.test"},
            {"id": "b", "base_url": "https://b.example.test"},
        ),
    )
    with pytest.raises(SetupRefused, match="SETUP_BUSINESS_ENVIRONMENT_AMBIGUOUS"):
        prepare.consumer_endpoint(SimpleNamespace(settings=s), "TENANT-NEW")


def test_a_declared_default_resolves_an_otherwise_ambiguous_catalogue(tmp_path):
    s = settings(
        tmp_path,
        business_environments_file=catalogue(
            tmp_path,
            {"id": "a", "base_url": "https://a.example.test"},
            {"id": "b", "base_url": "https://b.example.test", "default": True},
        ),
    )
    assert prepare.consumer_endpoint(SimpleNamespace(settings=s), "TENANT-NEW") == "https://b.example.test"


def test_an_unusable_catalogue_fails_at_startup_not_at_first_onboarding(tmp_path):
    """坏清单在启动时就被拒：活到开通才失败，页面会显示成"这一端失败"。"""
    from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings

    bad = tmp_path / "bad.json"
    bad.write_text('{"schema": "aiops-business-environments/1", "environments": [{"id": "a"}]}')
    bad.chmod(0o600)
    base = GatewayServerSettings(
        data_home=tmp_path, database_file=tmp_path / "gw.db", business_environments_file=str(bad)
    )
    with pytest.raises(ValueError, match="business environment catalogue is unusable"):
        base.validate()


def test_an_invalid_url_in_the_catalogue_fails_at_startup(tmp_path):
    """地址规则只有 `canonical_gateway_url` 一份；清单里的 HTTP 远端地址在启动时就被拒。"""
    from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings

    base = GatewayServerSettings(
        data_home=tmp_path,
        database_file=tmp_path / "gw.db",
        business_environments_file=catalogue(tmp_path, {"id": "a", "base_url": "http://cpms.example.test"}),
    )
    with pytest.raises(ValueError, match="business environment catalogue is unusable"):
        base.validate()


def test_approved_environment_connection_registers_the_target_tenant(tmp_path):
    """裸 URL = 本环境已批准的统一连接：登记到目标租户，解析得到同一个地址。"""
    s = settings(tmp_path, charging_status_base_url="https://cpms.example.test")
    assert prepare.consumer_endpoint(SimpleNamespace(settings=s), "TENANT-B") == ("https://cpms.example.test")
    grants = ConsumerToolGrants(SimpleNamespace(), s)
    assert grants._cpms_base("TENANT-B") == "https://cpms.example.test"


def test_per_tenant_map_only_authorizes_the_listed_tenant(tmp_path):
    s = settings(tmp_path, charging_status_base_url="TENANT-A:https://a.example.test")
    assert approved_endpoint(s.charging_status_base_url, "TENANT-A") == "https://a.example.test"
    assert approved_endpoint(s.charging_status_base_url, "TENANT-B") == ""
    with pytest.raises(SetupRefused, match="SETUP_BUSINESS_CONNECTION_REQUIRED"):
        prepare.consumer_endpoint(SimpleNamespace(settings=s), "TENANT-B")
    # 没有登记 ⇒ 运行时也拒绝，不回退到"某个全局 URL"
    with pytest.raises(ConsumerToolRefused) as refused:
        ConsumerToolGrants(SimpleNamespace(), s)._cpms_base("TENANT-B")
    assert refused.value.code == "TENANT_ENDPOINT_UNRESOLVED"


def test_registration_is_idempotent_and_overwrites_with_the_approved_connection(tmp_path):
    s = settings(tmp_path, charging_status_base_url="https://cpms.example.test")
    context = SimpleNamespace(settings=s)
    prepare.consumer_endpoint(context, "TENANT-B")
    prepare.consumer_endpoint(context, "TENANT-B")
    assert ConsumerEndpoints(s.database_file).get("TENANT-B", "env-a") == "https://cpms.example.test"


class Console:
    def __init__(self, installed=None, credentials=None, model_credentials=None):
        self.installed = list(installed or [])
        self.credentials: dict[str, list[dict]] = credentials or {}
        self.model_credentials = model_credentials or {}
        self.calls = []
        #: `default-credential` 被调用了几次 —— Dify 那里这是**翻转**，调多了会把默认关掉。
        self.default_credential_calls = 0

    def install_plugins(self, workspace_id, identifiers):
        self.calls.append(("install", identifiers))
        for item in identifiers:
            if item not in self.installed:
                self.installed.append(item)

    def _call(self, workspace_id, path, *, method="GET", body=None, follow_redirects=True):
        self.calls.append((method, path))
        head = "/console/api/workspaces/current/tool-provider/builtin/"
        if path.startswith(head):
            provider, action = path[len(head) :].rsplit("/", 1)
            assert provider == "trendpower/consumer_knowledge/consumer_knowledge"
            rows = self.credentials.setdefault(provider, [])
            if action == "credentials":
                return [
                    {**r, "credentials": {**r["credentials"], "catalogue_token": "[__MASKED__]"}}
                    for r in rows
                ]
            if action == "add":
                assert body["type"] == "api-key"
                assert body["visibility"] == "all_team_members"
                assert not any(r["name"] == body["name"] for r in rows)
                rows.append({"id": f"c{len(rows) + 1}", "is_default": False, **body})
                return {"result": "success"}
            if action == "update":
                row = next(r for r in rows if r["id"] == body["credential_id"])
                row.update(name=body["name"], credentials=body["credentials"])
                return {"result": "success"}
            if action == "default-credential":
                self.default_credential_calls += 1
                # Dify 1.17.1 实测语义：**翻转**。传当前默认项会把它关掉（2026-10-31，41：
                # 连调三次，默认项在两条凭据之间来回切换）。替身必须照抄这个行为，
                # 否则"凭据已是默认时不要调用"这条修复在测试里永远看不见。
                target = next(r for r in rows if r["id"] == body["id"])
                target["is_default"] = not target["is_default"]
                if target["is_default"]:
                    for row in rows:
                        if row is not target:
                            row["is_default"] = False
                return {"result": "success"}
        if path.startswith("/console/api/workspaces/current/model-providers/"):
            # .../model-providers/<provider 可含斜杠>/models/credentials
            head = "/console/api/workspaces/current/model-providers/"
            name = path[len(head) :].split("/models/credentials")[0]
            return {"current_credential_id": self.model_credentials.get(name, "")}
        raise AssertionError(f"unexpected call {method} {path}")


def plugin_document():
    return {
        "workflow": {
            "graph": {
                "nodes": [
                    {
                        "data": {
                            "type": "tool",
                            "provider_name": "trendpower/consumer_knowledge/consumer_knowledge",
                            "tool_name": "consumer_knowledge",
                            "plugin_unique_identifier": "trendpower/consumer_knowledge:0.0.1@" + "a" * 64,
                        }
                    }
                ]
            }
        }
    }


def plugin_settings():
    return SimpleNamespace(
        public_base_url="https://api.example.test",
    )


def test_plugin_installation_writes_the_workspace_catalogue_credential_once():
    console = Console()
    provider = prepare.consumer_plugin(
        console, "workspace-target", plugin_settings(), "ckc_token", plugin_document()
    )
    assert provider == "trendpower/consumer_knowledge/consumer_knowledge"
    assert console.installed == ["trendpower/consumer_knowledge:0.0.1@" + "a" * 64]
    added = [c for c in console.calls if c[0] == "POST" and c[1].endswith("/add")]
    assert len(added) == 1
    # 脱敏回读后再次更新校验，仍只保留同一枚受管凭据
    prepare.consumer_plugin(console, "workspace-target", plugin_settings(), "ckc_token", plugin_document())
    added = [c for c in console.calls if c[0] == "POST" and c[1].endswith("/add")]
    assert len(added) == 1


def test_plugin_without_configuration_refuses_instead_of_publishing():
    console = Console()
    with pytest.raises(SetupRefused, match="SETUP_CONSUMER_PLUGIN_REQUIRED"):
        prepare.consumer_plugin(
            console,
            "workspace-target",
            SimpleNamespace(public_base_url="https://api.example.test"),
            "ckc_token",
            {"workflow": {"graph": {"nodes": []}}},
        )


def document(provider="langgenius/openai_api_compatible/openai_api_compatible", model="deepseek-v4-flash"):
    return {
        "workflow": {
            "graph": {
                "nodes": [
                    {"id": "answer", "data": {"type": "llm", "model": {"provider": provider, "name": model}}}
                ]
            }
        }
    }


def test_all_models_of_the_source_graph_must_have_a_credential():
    """源编排用到的每个模型都要在本工作区有凭据；缺一个就不说"资源就绪"。"""
    profile = {"model": {"provider": "langgenius/openai_api_compatible/openai_api_compatible"}}
    console = Console(model_credentials={"langgenius/openai_api_compatible/openai_api_compatible": "mc-1"})
    assert prepare.consumer_models(console, "workspace-target", document(), profile) == [
        "langgenius/openai_api_compatible/openai_api_compatible/deepseek-v4-flash"
    ]
    console.model_credentials.pop("langgenius/openai_api_compatible/openai_api_compatible")
    with pytest.raises(SetupRefused, match="SETUP_MODEL_CONNECTION_REQUIRED"):
        prepare.consumer_models(console, "workspace-target", document(), profile)


def test_model_of_an_unapproved_provider_is_refused_not_silently_copied():
    profile = {"model": {"provider": "langgenius/openai_api_compatible/openai_api_compatible"}}
    console = Console(model_credentials={})
    with pytest.raises(SetupRefused, match="SETUP_MODEL_CONNECTION_REQUIRED"):
        prepare.consumer_models(
            console, "workspace-target", document(provider="someone/else/provider"), profile
        )


def test_no_llm_node_is_refused():
    with pytest.raises(SetupRefused, match="SETUP_MODEL_CONNECTION_REQUIRED"):
        prepare.consumer_models(
            Console(), "workspace-target", {"workflow": {"graph": {"nodes": []}}}, {"model": {}}
        )


def test_new_workspace_installs_and_activates_the_approved_model(tmp_path):
    import json
    from urllib.parse import parse_qs, urlsplit

    credential = tmp_path / "model.json"
    values = {"api_key": "fixture-secret", "endpoint_url": "https://model.example/v1"}
    credential.write_text(json.dumps(values))
    credential.chmod(0o600)
    profile = {
        "model": {
            "provider": "langgenius/openai_api_compatible/openai_api_compatible",
            "name": "deepseek-v4-flash",
            "plugin": "langgenius/openai_api_compatible:1@sha",
            "credential_file": str(credential),
        }
    }

    class ModelConsole(Console):
        active = ""
        added = False
        installed_model = False

        def install_plugins(self, workspace_id, identifiers):
            self.installed_model = True
            return super().install_plugins(workspace_id, identifiers)

        def _call(self, workspace_id, path, *, method="GET", body=None, **kwargs):
            assert workspace_id == "new-workspace"
            if method == "POST":
                assert self.installed_model
                assert body["model"] == "deepseek-v4-flash"
                if path.endswith("/switch"):
                    assert self.added and body["credential_id"] == "managed-model"
                    self.active = body["credential_id"]
                else:
                    assert not self.added
                    assert body["credentials"] == values
                    self.added = True
                return {"result": "success"}
            assert parse_qs(urlsplit(path).query) == {"model": ["deepseek-v4-flash"], "model_type": ["llm"]}
            return {
                "current_credential_id": self.active,
                "available_credentials": [
                    {"credential_name": "aiops-managed", "credential_id": "managed-model"}
                ]
                if self.added
                else [],
                "credentials": {**values, "api_key": "***"} if self.active else {},
            }

    # 管家与客户端可用同一 provider 的不同获批模型；不覆盖管家选择。
    model = profile["model"]
    profile = {"model": {**model, "name": "operator-model"}, "consumer_models": [model]}
    console = ModelConsole()
    assert prepare.consumer_models(console, "new-workspace", document(), profile)
    assert console.active == "managed-model"
    assert prepare.consumer_models(console, "new-workspace", document(), profile)


def test_same_provider_does_not_authorize_a_different_model(tmp_path):
    profile = {
        "model": {"provider": "langgenius/openai_api_compatible/openai_api_compatible", "name": "approved"}
    }
    with pytest.raises(SetupRefused, match="SETUP_MODEL_CONNECTION_REQUIRED"):
        prepare.consumer_models(Console(), "new-workspace", document(model="not-approved"), profile)


@pytest.mark.parametrize("kind", ["billing", "status"])
def test_chatflow_and_node_use_the_managed_tenant_endpoint(tmp_path, monkeypatch, kind):
    from aiops_diagnostics.consumer import billing as consumer_billing
    from aiops_diagnostics.gateway import gateway_api as api

    s = settings(tmp_path, server_config_file=tmp_path / "missing.env")
    ConsumerEndpoints(s.database_file).register("TENANT-B", "env-a", "https://b.example.test", "platform")
    caller = SimpleNamespace(
        effective_tenant_id="TENANT-B",
        subject=SimpleNamespace(c_user_id="USER-B"),
        data_scope=SimpleNamespace(type="self", site_ids=(), shop_ids=()),
        delegated=False,
    )
    seen = []

    def read(base, order, *, tenant_id, user_id, include_composition=False):
        seen.append((base, order, tenant_id, user_id))
        return {"order_no": order}

    monkeypatch.setattr(api, "read_charging_status", read)
    monkeypatch.setattr(consumer_billing, "read_billing_record", read)
    snapshot = api._authorized_consumer_snapshot(s, caller, "ORDER-B", kind, include_composition=True)
    assert snapshot["order_no"] == "ORDER-B"
    if kind == "billing":
        # 商城证据读不到只降级为标注，不打断账务读取。
        assert snapshot["mall_payment"]["status"] == "unavailable"
    else:
        assert "mall_payment" not in snapshot
    assert seen == [("https://b.example.test", "ORDER-B", "TENANT-B", "USER-B")]
    assert ConsumerToolGrants(SimpleNamespace(), s)._cpms_base("TENANT-B") == "https://b.example.test"
    s.execution_environment = "other-env"
    with pytest.raises((ValueError, api.StandardAPIError)):
        api._authorized_consumer_snapshot(s, caller, "ORDER-B", kind)
    assert len(seen) == 1


def test_plugin_retry_after_lost_add_receipt_reuses_masked_credentials():
    class LostReceipt(Console):
        def _call(self, *args, **kwargs):
            result = super()._call(*args, **kwargs)
            if args[1].endswith("/add"):
                raise TimeoutError("synthetic lost add response")
            return result

    console = LostReceipt()
    with pytest.raises(TimeoutError):
        prepare.consumer_plugin(
            console, "workspace-target", plugin_settings(), "ckc_token", plugin_document()
        )
    prepare.consumer_plugin(console, "workspace-target", plugin_settings(), "ckc_rotated", plugin_document())
    rows = console.credentials["trendpower/consumer_knowledge/consumer_knowledge"]
    assert len(rows) == 1 and rows[0]["is_default"]
    assert rows[0]["credentials"]["catalogue_token"] == "ckc_rotated"


def test_copy_removes_source_workspace_credential_reference():
    from dify.test_dual_entry import source_document

    doc = source_document()
    agent_node = next(
        n["data"] for n in doc["workflow"]["graph"]["nodes"] if n["data"].get("type") == "agent"
    )
    tool = next(
        t
        for t in agent_node["agent_parameters"]["tools"]["value"]
        if t.get("tool_name") == "consumer_knowledge"
    )
    tool["credential_id"] = "source-workspace-private-credential"
    prepare.rebind_knowledge(doc, ["customer-library"])
    assert "credential_id" not in tool


def test_already_default_credential_is_not_toggled_off():
    """凭据已经是默认时不能再调 `default-credential` —— 它是翻转语义。

    2026-10-31 在 41 上实测：同一 id 连调三次，默认项在两条凭据之间来回切换。
    旧代码把"调用"当成"设为默认"，于是在凭据已默认的情况下恰好把它关掉，
    紧接着的回读失败，页面看到 `SETUP_CONSUMER_PLUGIN_FAILED`（客户开通在
    consumer:dependencies 步反复失败，而凭据其实一直是对的）。
    """
    console = Console()
    prepare.consumer_plugin(console, "workspace-target", plugin_settings(), "ckc_first", plugin_document())
    calls = console.default_credential_calls
    prepare.consumer_plugin(console, "workspace-target", plugin_settings(), "ckc_second", plugin_document())
    rows = console.credentials["trendpower/consumer_knowledge/consumer_knowledge"]
    assert rows[0]["is_default"], "已是默认的凭据被翻转关掉了"
    assert console.default_credential_calls == calls, "已是默认时又调了一次 default-credential"
