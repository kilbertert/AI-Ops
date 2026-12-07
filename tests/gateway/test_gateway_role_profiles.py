"""Gateway 双角色配置 Profile（``AIOPS_GATEWAY_ROLE``，ADR-0386）启动期边界单测。"""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any

import pytest

from aiops_diagnostics.common.private_files import write_private_text
from aiops_diagnostics.gateway.gateway_config import (
    CONTROL_PLANE_ANCHOR_FIELDS,
    CONTROL_PLANE_FORBIDDEN_FIELDS,
    CUSTOMER_EDGE_FORBIDDEN_FIELDS,
    CUSTOMER_EDGE_FORBIDDEN_MODEL_ENV_KEYS,
    GATEWAY_ROLE_COMPAT,
    GATEWAY_ROLE_CONTROL_PLANE,
    GATEWAY_ROLE_CUSTOMER_EDGE,
    GATEWAY_ROLES,
    SETTING_SOURCES,
    GatewayRoleProfile,
    GatewayServerSettings,
)


def _clean_model_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """隔离宿主机环境变量，避免外部变量干扰角色测试。"""
    for key in (
        *CUSTOMER_EDGE_FORBIDDEN_MODEL_ENV_KEYS,
        "AIOPS_CODEX_API_KEY_ENV",
        "AIOPS_PROVIDERS",
        "AIOPS_PROVIDER_PRIMARY_KEY_ENV",
        "AIOPS_PROVIDER_PRIMARY_API_KEY",
        "CUSTOM_LLM_SECRET",
        "PRIMARY_LLM_KEY",
        "AIOPS_GATEWAY_ROLE",
    ):
        monkeypatch.delenv(key, raising=False)


def _private_env(tmp_path: Path, body: str = "# test\n", name: str = "production.env") -> Path:
    path = tmp_path / name
    write_private_text(path, body)
    return path


def _settings(tmp_path: Path, *, env_body: str = "# test\n", **overrides: Any) -> GatewayServerSettings:
    config = _private_env(tmp_path, env_body)
    return GatewayServerSettings(
        data_home=tmp_path,
        database_file=tmp_path / "gateway.db",
        server_config_file=config,
        **overrides,
    )


def _managed_registry_file(tmp_path: Path, config_path: Path, environment: str = "41") -> str:
    reg = tmp_path / "registry.json"
    write_private_text(
        reg,
        json.dumps(
            {
                "schema": "aiops-environment-registry/2",
                "revision": 1,
                "audit": [{"revision": 1, "actor": "test", "at": "2026-11-29T00:00:00+00:00"}],
                "managers": [],
                "environments": [
                    {
                        "id": environment,
                        "name": f"Env {environment}",
                        "enabled": True,
                        "gateway_url": "https://gw.example",
                        "cpms_base_url": "https://cpms.example/charging-pile",
                        "company_gateway_url": "https://company.example",
                        "config_ref": str(config_path),
                        "tenants": [{"id": "1001", "name": "T1", "enabled": True}],
                    }
                ],
            }
        ),
    )
    return str(reg)


def _business_environments_file(tmp_path: Path) -> str:
    path = tmp_path / "business-envs.json"
    write_private_text(
        path,
        json.dumps(
            {
                "schema": "aiops-business-environments/1",
                "environments": [
                    {
                        "id": "env-t1",
                        "tenant_id": "1001",
                        "name": "T1",
                        "base_url": "https://cpms.example/charging-pile",
                    }
                ],
            }
        ),
    )
    return str(path)


# ---------------------------------------------------------------------------
# 1. 枚举、默认值、来源解析与分组只读视图一致性
# ---------------------------------------------------------------------------


def test_role_constants_and_setting_sources_invariants() -> None:
    assert isinstance(GATEWAY_ROLES, frozenset)
    assert set(GATEWAY_ROLES) == {"compat", "control-plane", "customer-edge"}
    assert SETTING_SOURCES["role"].env == "AIOPS_GATEWAY_ROLE"
    assert SETTING_SOURCES["role"].default == GATEWAY_ROLE_COMPAT
    assert SETTING_SOURCES["role"].file is True

    # 角色常量中引用的所有字段都必须存在于 SETTING_SOURCES，避免拼写漂移
    for field_name in (
        *CONTROL_PLANE_ANCHOR_FIELDS,
        *CONTROL_PLANE_FORBIDDEN_FIELDS,
        *CUSTOMER_EDGE_FORBIDDEN_FIELDS,
    ):
        assert field_name in SETTING_SOURCES, field_name

    # customer-edge 禁配清单中的所有字段默认值必须为空，绝不对合法最小边缘配置产生误拒
    for field_name in CUSTOMER_EDGE_FORBIDDEN_FIELDS:
        assert SETTING_SOURCES[field_name].default == "", field_name


def test_from_env_defaults_to_compat_and_respects_file_and_env_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clean_model_env(monkeypatch)
    config = _private_env(tmp_path, "# no AIOPS_GATEWAY_ROLE\n")
    monkeypatch.setenv("AIOPS_GATEWAY_SERVER_CONFIG_FILE", str(config))

    assert GatewayServerSettings.from_env().role == GATEWAY_ROLE_COMPAT

    write_private_text(config, "AIOPS_GATEWAY_ROLE=customer-edge\n")
    assert GatewayServerSettings.from_env().role == GATEWAY_ROLE_CUSTOMER_EDGE

    monkeypatch.setenv("AIOPS_GATEWAY_ROLE", GATEWAY_ROLE_CONTROL_PLANE)
    assert GatewayServerSettings.from_env().role == GATEWAY_ROLE_CONTROL_PLANE


@pytest.mark.parametrize("bad_role", ["", "   ", "edge", "control", "CONTROL-PLANE", "admin"])
def test_unknown_or_blank_role_fails_closed_before_creating_route_bindings_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_role: str
) -> None:
    _clean_model_env(monkeypatch)
    routes_db = tmp_path / "missing-routes.db"
    settings = _settings(
        tmp_path,
        role=bad_role,
        environment="41",
        chat_route_bindings_file=str(routes_db),
    )

    with pytest.raises(ValueError, match="AIOPS_GATEWAY_ROLE"):
        settings.validate()
    with pytest.raises(ValueError, match="AIOPS_GATEWAY_ROLE"):
        settings.http.validate(require_server_config_file=False)
    with pytest.raises(ValueError, match="AIOPS_GATEWAY_ROLE"):
        _ = settings.role_profile
    assert not routes_db.exists()


def test_role_profile_view_is_frozen_and_consistent_with_grouped_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clean_model_env(monkeypatch)
    compat = _settings(tmp_path, role=GATEWAY_ROLE_COMPAT, environment="41")
    control = _settings(tmp_path, role=GATEWAY_ROLE_CONTROL_PLANE, environment="41")
    edge = _settings(tmp_path, role=GATEWAY_ROLE_CUSTOMER_EDGE, environment="jiejia")

    for item in (compat, control, edge):
        profile = item.role_profile
        assert isinstance(profile, GatewayRoleProfile)
        assert item.http.role == item.role == profile.role
        assert profile.environment == item.environment
        with pytest.raises(FrozenInstanceError):
            profile.role = "mutated"  # type: ignore[misc]

    assert compat.role_profile.is_compat is True
    assert compat.role_profile.requires_explicit_environment is False
    assert compat.role_profile.allows_dify_management is True
    assert compat.role_profile.allows_central_model_keys is True
    assert compat.role_profile.forbidden_setting_fields == ()

    assert control.role_profile.is_control_plane is True
    assert control.role_profile.requires_explicit_environment is True
    assert control.role_profile.allows_dify_management is True
    assert control.role_profile.allows_central_model_keys is True
    assert control.role_profile.forbidden_setting_fields == CONTROL_PLANE_FORBIDDEN_FIELDS
    assert control.role_profile.control_plane_anchor_fields == CONTROL_PLANE_ANCHOR_FIELDS

    assert edge.role_profile.is_customer_edge is True
    assert edge.role_profile.requires_explicit_environment is True
    assert edge.role_profile.allows_dify_management is False
    assert edge.role_profile.allows_central_model_keys is False
    assert edge.role_profile.forbidden_setting_fields == CUSTOMER_EDGE_FORBIDDEN_FIELDS
    assert edge.role_profile.forbidden_model_env_keys == CUSTOMER_EDGE_FORBIDDEN_MODEL_ENV_KEYS


# ---------------------------------------------------------------------------
# 2. compat 默认模式：100% 向后兼容现役 41 / jiejia / 95
# ---------------------------------------------------------------------------


def test_compat_default_matches_legacy_validation_for_minimal_central_and_edge_configs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clean_model_env(monkeypatch)
    # 1) 极简裸配置（无 environment、无 role）仍保持兼容
    bare = _settings(tmp_path)
    bare.validate()
    assert bare.role == GATEWAY_ROLE_COMPAT

    # 2) 现役 41 风格（含模型 key + Dify 控制台/发布密钥，未设 AIOPS_GATEWAY_ROLE）
    central_legacy = _settings(
        tmp_path,
        env_body="AIOPS_CODEX_API_KEY=sk-central-legacy\n",
        environment="41",
        dify_console_base_url="https://dify.example",
        dify_console_api_key="console-key-41",
        dify_publish_api_key="publish-key-41",
        ragflow_credential_key="0123456789abcdef",
    )
    central_legacy.validate()

    # 3) 现役客户机风格（含受限知识委派 + 公司来源密钥 + 3rd_session，未设 AIOPS_GATEWAY_ROLE）
    edge_legacy = _settings(
        tmp_path,
        environment="jiejia",
        company_jwt_key="jwt-key-edge",
        company_source_key="S" * 24,
        third_session_service_token="session-token-edge",
        knowledge_delegation_file=str(tmp_path / "delegation.json"),
    )
    edge_legacy.validate()


# ---------------------------------------------------------------------------
# 3. control-plane 模式：显式部署身份、中心管理面自洽与纯边缘限制互斥
# ---------------------------------------------------------------------------


def test_control_plane_accepts_valid_central_configurations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clean_model_env(monkeypatch)
    monkeypatch.setenv("AIOPS_CODEX_API_KEY", "sk-central-allowed")

    # 形态 A：Dify 控制台 + 发布密钥 + RAGFlow 管理密钥（如 41）
    s_dify = _settings(
        tmp_path,
        env_body="AIOPS_CODEX_API_KEY=sk-central-file-allowed\n",
        role=" control-plane ",
        environment="41",
        dify_console_base_url="https://dify.example",
        dify_console_api_key="console-key",
        dify_publish_api_key="publish-key",
        dify_inner_api_base_url="http://127.0.0.1:15001",
        dify_inner_api_key="inner-key",
        ragflow_credential_key="0123456789abcdef",
        ragflow_embedding_base_url="https://embed.example/v1",
        ragflow_embedding_api_key="embed-key",
        kb_service_base_url="http://127.0.0.1:29380",
    )
    s_dify.validate()
    assert s_dify.role == GATEWAY_ROLE_CONTROL_PLANE

    # 形态 B：仅由多环境开通清单作为中心管理锚点
    s_onboarding = _settings(
        tmp_path,
        role=GATEWAY_ROLE_CONTROL_PLANE,
        environment="41",
        environment_onboarding_file=str(tmp_path / "onboarding.json"),
    )
    s_onboarding.validate()


def test_control_plane_rejects_missing_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clean_model_env(monkeypatch)
    settings = _settings(
        tmp_path,
        role=GATEWAY_ROLE_CONTROL_PLANE,
        environment="",
        dify_console_base_url="https://dify.example",
        dify_console_api_key="console-key",
        dify_publish_api_key="publish-key",
    )
    with pytest.raises(ValueError, match="AIOPS_GATEWAY_ENVIRONMENT"):
        settings.validate()


def test_control_plane_rejects_missing_central_management_anchors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clean_model_env(monkeypatch)
    settings = _settings(
        tmp_path,
        role=GATEWAY_ROLE_CONTROL_PLANE,
        environment="41",
        company_jwt_key="jwt-key",
        company_source_key="S" * 24,
    )
    with pytest.raises(ValueError, match="control-plane"):
        settings.validate()


@pytest.mark.parametrize(
    "overrides,match",
    [
        (
            {
                "dify_console_base_url": "https://dify.example",
                "dify_console_api_key": "console-key",
                "dify_inner_api_base_url": "http://127.0.0.1:15001",
            },
            "AIOPS_GATEWAY_DIFY_INNER_API",
        ),
        (
            {
                "dify_console_base_url": "https://dify.example",
                "dify_console_api_key": "console-key",
                "dify_inner_api_key": "inner-only",
            },
            "AIOPS_GATEWAY_DIFY_INNER_API",
        ),
        (
            {
                "dify_console_base_url": "https://dify.example",
                "dify_console_api_key": "console-key",
                "ragflow_embedding_base_url": "https://embed.example/v1",
            },
            "AIOPS_GATEWAY_RAGFLOW_EMBEDDING",
        ),
        (
            {
                "dify_console_base_url": "https://dify.example",
                "dify_console_api_key": "console-key",
                "ragflow_embedding_api_key": "embed-key-only",
            },
            "AIOPS_GATEWAY_RAGFLOW_EMBEDDING",
        ),
        (
            {
                "dify_console_base_url": "https://dify.example",
                "dify_console_api_key": "console-key",
                "dify_publish_api_key": "publish-key",
                "knowledge_delegation_file": "/etc/aiops/knowledge-delegation.json",
            },
            "AIOPS_GATEWAY_KNOWLEDGE_DELEGATION_FILE",
        ),
    ],
)
def test_control_plane_rejects_inconsistent_or_pure_edge_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, overrides: dict[str, Any], match: str
) -> None:
    _clean_model_env(monkeypatch)
    settings = _settings(
        tmp_path,
        role=GATEWAY_ROLE_CONTROL_PLANE,
        environment="41",
        **overrides,
    )
    with pytest.raises(ValueError, match=match):
        settings.validate()


# ---------------------------------------------------------------------------
# 4. customer-edge 模式：合法最小配置放行 + 逐项中心管理凭据与模型密钥 fail-closed 拒绝
# ---------------------------------------------------------------------------


def test_customer_edge_accepts_legitimate_minimal_edge_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clean_model_env(monkeypatch)
    # 包含合法客户边缘鉴权/只读委派配置，以及 .env.example 中不含真实密钥的非敏感默认行
    env_body = (
        "AIOPS_GATEWAY_ROLE=customer-edge\n"
        "AIOPS_CODEX_BASE_URL=https://api.psydo.top/\n"
        "AIOPS_CODEX_API_KEY_ENV=AIOPS_CODEX_API_KEY\n"
        "AIOPS_CODEX_API_KEY_FILE=\n"
        "AIOPS_CODEX_KEY_DIR=\n"
        "AIOPS_CODEX_KEY_SLOT=default\n"
    )
    settings = _settings(
        tmp_path,
        env_body=env_body,
        role=GATEWAY_ROLE_CUSTOMER_EDGE,
        environment="jiejia",
        execution_environment="jiejia",
        charging_status_base_url="https://cpms.jiejia.example/charging-pile",
        dify_chat_base_url="https://dify.ranlei.work:10443",
        company_jwt_key="jiejia-jwt-key",
        company_source_key="J" * 24,
        third_session_service_token="jiejia-third-session-token",
        knowledge_delegation_file=str(tmp_path / "knowledge-delegation.json"),
        environment_task_key="T" * 40,
        internal_token_secret="I" * 40,
        media_signing_secret="M" * 32,
        consumer_order_chat_enabled=True,
        consumer_chatflow_enabled=True,
    )
    settings.validate()
    assert settings.role == GATEWAY_ROLE_CUSTOMER_EDGE


def test_customer_edge_rejects_missing_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clean_model_env(monkeypatch)
    settings = _settings(
        tmp_path,
        role=GATEWAY_ROLE_CUSTOMER_EDGE,
        environment="",
        company_jwt_key="jwt-key",
        company_source_key="S" * 24,
    )
    with pytest.raises(ValueError, match="AIOPS_GATEWAY_ENVIRONMENT"):
        settings.validate()


@pytest.mark.parametrize("forbidden_field", CUSTOMER_EDGE_FORBIDDEN_FIELDS)
def test_customer_edge_rejects_every_forbidden_central_setting_field(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, forbidden_field: str
) -> None:
    """对 CUSTOMER_EDGE_FORBIDDEN_FIELDS 中全部 25 个中心字段逐一验证 fail-closed 拒绝且不泄漏密钥。"""
    _clean_model_env(monkeypatch)
    config = _private_env(tmp_path)
    secret_marker = "TOP-SECRET-DO-NOT-LEAK-987654"
    overrides: dict[str, Any] = {}

    # 满足前置分组校验的成对约束，确保命中点确实落在 customer-edge 角色校验而非半配置错误
    if forbidden_field in {"dify_console_base_url", "dify_console_api_key"}:
        overrides["dify_console_base_url"] = "https://dify.example"
        overrides["dify_console_api_key"] = secret_marker
    elif forbidden_field == "dify_publish_api_key":
        overrides["dify_console_base_url"] = "https://dify.example"
        overrides["dify_console_api_key"] = "console-pair-secret"
        overrides["dify_publish_api_key"] = secret_marker
    elif forbidden_field in {"dify_knowledge_api_key", "dify_knowledge_bindings"}:
        overrides["dify_knowledge_api_key"] = secret_marker
        overrides["dify_knowledge_bindings"] = "kb1:1001:lib1"
    elif forbidden_field in {"dify_debug_api_key", "dify_debug_tenant", "dify_debug_knowledge_ids"}:
        overrides["dify_knowledge_api_key"] = "prod-kb-secret"
        overrides["dify_knowledge_bindings"] = "kb1:1001:lib1"
        overrides["dify_debug_api_key"] = secret_marker
        overrides["dify_debug_tenant"] = "1001"
        overrides["dify_debug_knowledge_ids"] = "kb1"
    elif forbidden_field in {"dify_trial_api_key", "dify_trial_debug_tenant"}:
        overrides["dify_trial_api_key"] = secret_marker
        overrides["dify_trial_debug_tenant"] = "1001"
    elif forbidden_field == "environment_management_registry_file":
        overrides[forbidden_field] = _managed_registry_file(tmp_path, config, environment="jiejia")
    elif forbidden_field == "business_environments_file":
        overrides[forbidden_field] = _business_environments_file(tmp_path)
    else:
        overrides[forbidden_field] = secret_marker

    settings = GatewayServerSettings(
        data_home=tmp_path,
        database_file=tmp_path / "gateway.db",
        server_config_file=config,
        role=GATEWAY_ROLE_CUSTOMER_EDGE,
        environment="jiejia",
        **overrides,
    )

    with pytest.raises(ValueError) as exc_info:
        settings.validate()
    message = str(exc_info.value)
    assert "customer-edge" in message
    assert SETTING_SOURCES[forbidden_field].env in message
    assert secret_marker not in message


@pytest.mark.parametrize(
    "source,env_vars,file_body,expected_key,secret_marker",
    [
        (
            "process_env",
            {"AIOPS_CODEX_API_KEY": "sk-env-secret-111"},
            "# clean file\n",
            "AIOPS_CODEX_API_KEY",
            "sk-env-secret-111",
        ),
        (
            "config_file",
            {},
            "AIOPS_CODEX_API_KEY=sk-file-secret-222\n",
            "AIOPS_CODEX_API_KEY",
            "sk-file-secret-222",
        ),
        (
            "key_file_in_config",
            {},
            "AIOPS_CODEX_API_KEY_FILE=/etc/aiops/keys/default.key\n",
            "AIOPS_CODEX_API_KEY_FILE",
            "/etc/aiops/keys/default.key",
        ),
        (
            "key_dir_in_env",
            {"AIOPS_CODEX_KEY_DIR": "/etc/aiops/keys"},
            "# clean file\n",
            "AIOPS_CODEX_KEY_DIR",
            "/etc/aiops/keys",
        ),
        (
            "aiops_model_key",
            {"AIOPS_MODEL_KEY": "sk-model-secret-333"},
            "# clean file\n",
            "AIOPS_MODEL_KEY",
            "sk-model-secret-333",
        ),
        (
            "custom_codex_key_env",
            {"CUSTOM_LLM_SECRET": "sk-custom-secret-444"},
            "AIOPS_CODEX_API_KEY_ENV=CUSTOM_LLM_SECRET\n",
            "CUSTOM_LLM_SECRET",
            "sk-custom-secret-444",
        ),
        (
            "multi_provider_key_env",
            {"PRIMARY_LLM_KEY": "sk-provider-secret-555"},
            (
                "AIOPS_PROVIDERS=primary\n"
                "AIOPS_PROVIDER_PRIMARY_BASE_URL=https://model.example/v1/\n"
                "AIOPS_PROVIDER_PRIMARY_KEY_ENV=PRIMARY_LLM_KEY\n"
            ),
            "PRIMARY_LLM_KEY",
            "sk-provider-secret-555",
        ),
        (
            "multi_provider_direct_api_key",
            {},
            (
                "AIOPS_PROVIDERS=primary\n"
                "AIOPS_PROVIDER_PRIMARY_BASE_URL=https://model.example/v1/\n"
                "AIOPS_PROVIDER_PRIMARY_API_KEY=sk-direct-secret-666\n"
            ),
            "AIOPS_PROVIDER_PRIMARY_API_KEY",
            "sk-direct-secret-666",
        ),
    ],
)
def test_customer_edge_rejects_model_api_keys_in_env_or_server_config_without_leaking_secret(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    source: str,
    env_vars: dict[str, str],
    file_body: str,
    expected_key: str,
    secret_marker: str,
) -> None:
    _clean_model_env(monkeypatch)
    for k, v in env_vars.items():
        monkeypatch.setenv(k, v)
    settings = _settings(
        tmp_path,
        env_body=file_body,
        role=GATEWAY_ROLE_CUSTOMER_EDGE,
        environment="jiejia",
        company_jwt_key="jiejia-jwt-key",
        company_source_key="J" * 24,
    )

    with pytest.raises(ValueError) as exc_info:
        settings.validate()
    message = str(exc_info.value)
    assert "customer-edge" in message, source
    assert expected_key in message, source
    assert secret_marker not in message, source


def test_customer_edge_rejects_world_readable_server_config_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clean_model_env(monkeypatch)
    config = _private_env(tmp_path, "# edge\n")
    config.chmod(0o644)
    settings = GatewayServerSettings(
        data_home=tmp_path,
        database_file=tmp_path / "gateway.db",
        server_config_file=config,
        role=GATEWAY_ROLE_CUSTOMER_EDGE,
        environment="jiejia",
    )

    with pytest.raises(ValueError, match="644"):
        settings.validate()


def test_customer_edge_rejects_empty_env_override_masking_center_secret_in_production_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """进程环境用空串覆盖中心密钥时，只要 production.env 磁盘原文仍含该密钥，边缘启动必须 fail-closed。"""
    _clean_model_env(monkeypatch)
    monkeypatch.setenv("AIOPS_CONFIG_HOME", str(tmp_path / "cfg"))
    env_file = _private_env(
        tmp_path,
        "AIOPS_GATEWAY_ROLE=customer-edge\n"
        "AIOPS_GATEWAY_ENVIRONMENT=jiejia\n"
        "AIOPS_GATEWAY_COMPANY_JWT_KEY=jiejia-jwt\n"
        "AIOPS_GATEWAY_COMPANY_SOURCE_KEY=" + ("J" * 24) + "\n"
        "AIOPS_GATEWAY_DIFY_CONSOLE_API_KEY=center-secret-on-disk\n",
    )
    monkeypatch.setenv("AIOPS_GATEWAY_SERVER_CONFIG_FILE", str(env_file))
    monkeypatch.setenv("AIOPS_GATEWAY_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("AIOPS_GATEWAY_DATABASE_FILE", str(tmp_path / "gateway.db"))
    monkeypatch.setenv("AIOPS_GATEWAY_DIFY_CONSOLE_API_KEY", "")

    loaded = GatewayServerSettings.from_env()
    assert loaded.dify_console_api_key == ""
    with pytest.raises(ValueError) as exc_info:
        loaded.validate()
    msg = str(exc_info.value)
    assert "AIOPS_GATEWAY_DIFY_CONSOLE_API_KEY" in msg
    assert "center-secret-on-disk" not in msg


def test_customer_edge_rejects_implicit_default_model_key_file_under_config_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """未设 AIOPS_CODEX_KEY_DIR 但 <AIOPS_CONFIG_HOME>/keys/default.key 残留时必须启动拒绝。"""
    _clean_model_env(monkeypatch)
    cfg_home = tmp_path / "cfg"
    key_dir = cfg_home / "keys"
    key_dir.mkdir(parents=True, mode=0o700)
    default_key = key_dir / "default.key"
    default_key.write_text("sk-implicit-secret-999\n", encoding="utf-8")
    default_key.chmod(0o600)
    monkeypatch.setenv("AIOPS_CONFIG_HOME", str(cfg_home))

    settings = _settings(
        tmp_path,
        env_body="# edge\n",
        role=GATEWAY_ROLE_CUSTOMER_EDGE,
        environment="jiejia",
        company_jwt_key="jiejia-jwt-key",
        company_source_key="J" * 24,
    )
    with pytest.raises(ValueError) as exc_info:
        settings.validate()
    msg = str(exc_info.value)
    assert "AIOPS_CODEX_KEY_DIR(default.key)" in msg
    assert "sk-implicit-secret-999" not in msg


def test_managed_customer_units_omit_codex_key_dir_and_legacy_shared_key_dir_migrates_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """新客户机单元不再声明 AIOPS_CODEX_KEY_DIR；旧单元共享 Dify 目录无模型键时可切边缘角色。"""
    from aiops_diagnostics.onboarding.container_registry import (
        render_container_systemd_unit,
        render_control_plane_container_env,
        render_control_plane_systemd_unit,
    )

    edge_unit = render_container_systemd_unit("jiejia")
    assert "AIOPS_CODEX_KEY_DIR" not in edge_unit
    assert "AIOPS_GATEWAY_CHAT_DIFY_KEY_DIR=/var/lib/aiops-access-jiejia/keys" in edge_unit
    assert "-e AIOPS_GATEWAY_ROLE=customer-edge" in edge_unit
    cp_unit = render_control_plane_systemd_unit("41")
    assert "AIOPS_CODEX_KEY_DIR=/var/lib/aiops-41/keys" in cp_unit
    assert "--env-file /opt/aiops-41/container.env --env-file /etc/aiops-41/gateway.env" in cp_unit
    assert "-e AIOPS_GATEWAY_ROLE=" not in cp_unit
    cp_env = render_control_plane_container_env(
        "41",
        "qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@sha256:" + "ab" * 32,
        8788,
        998,
        996,
    )
    assert "AIOPS_GATEWAY_ROLE=control-plane\n" in cp_env

    # 模拟既有已部署客户机旧单元：同时注入 AIOPS_CODEX_KEY_DIR 与 AIOPS_GATEWAY_CHAT_DIFY_KEY_DIR 指向同一目录
    _clean_model_env(monkeypatch)
    shared_keys = tmp_path / "keys"
    shared_keys.mkdir(mode=0o700)
    app_key = shared_keys / "11111111-2222-3333-4444-555555555555.key"
    app_key.write_text("app-dify-key\n", encoding="utf-8")
    app_key.chmod(0o600)
    monkeypatch.setenv("AIOPS_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("AIOPS_CODEX_KEY_DIR", str(shared_keys))

    settings = _settings(
        tmp_path,
        env_body="# legacy customer unit\n",
        role=GATEWAY_ROLE_CUSTOMER_EDGE,
        environment="jiejia",
        company_jwt_key="jiejia-jwt-key",
        company_source_key="J" * 24,
        chat_dify_key_dir=str(shared_keys),
    )
    settings.validate()

    # 若共享目录内残留模型槽位文件（default.key），仍必须 fail-closed 拦截
    leaked = shared_keys / "default.key"
    leaked.write_text("sk-leaked-in-shared\n", encoding="utf-8")
    leaked.chmod(0o600)
    with pytest.raises(ValueError, match=r"AIOPS_CODEX_KEY_DIR\(default\.key\)"):
        settings.validate()


def test_customer_edge_blocks_runtime_outbound_model_resolution_defense_in_depth(tmp_path: Path) -> None:
    """运行时兜底：customer-edge 角色禁止解析原生模型凭据且运维分析跳过外联模型叙述轮。"""
    from types import SimpleNamespace

    from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
    from aiops_diagnostics.gateway.native_agent_runtime import resolve_native_model_transport
    from aiops_diagnostics.operator import ops_analysis_runner
    from aiops_diagnostics.operator.ops_analysis import AnalysisAggregate
    from aiops_diagnostics.publication.agent_spec import ENTRY_CONSUMER, AgentSpec

    edge_runtime = SimpleNamespace(
        gateway_settings=GatewayServerSettings(
            data_home=tmp_path,
            database_file=tmp_path / "gateway.db",
            role=GATEWAY_ROLE_CUSTOMER_EDGE,
            environment="jiejia",
        ),
        diagnostic_settings=SimpleNamespace(),
    )
    spec = AgentSpec(entry=ENTRY_CONSUMER, system_prompt="p", model="m", allowed_tools=("support",))
    with pytest.raises(ChatRunUnavailable) as exc_info:
        resolve_native_model_transport(edge_runtime, spec)
    assert exc_info.value.code == "CUSTOMER_EDGE_MODEL_FORBIDDEN"
    assert exc_info.value.http_status == 403

    assert (
        ops_analysis_runner.narrative_for(
            edge_runtime,
            "offline",
            SimpleNamespace(),
            {"language": "zh"},
            runtime_mod=SimpleNamespace(),
        )
        is None
    )
    failure_result = ops_analysis_runner.analyze_with_narrative(
        edge_runtime,
        AnalysisAggregate(
            total=10,
            abnormal_ended=2,
            normal_ended=8,
            top_sites=(("站点1", 2),),
        ),
        SimpleNamespace(),
        None,
        "2026-11-01T00:00:00+08:00",
        "2026-11-02T00:00:00+08:00",
        "zh",
        runtime_mod=SimpleNamespace(),
    )
    assert failure_result["counts"] == {"total": 10, "abnormal_ended": 2, "normal_ended": 8}
    assert failure_result["failure_rate"] == 0.2
    assert failure_result["main_cause"] is None
    assert failure_result["recommendation"] is None


def test_positional_constructor_compatibility_preserved_for_settings_and_http_group(tmp_path: Path) -> None:
    """role 字段置于末尾，保持 GatewayServerSettings 与 HttpServerConfig 历史位置参数完全兼容。"""
    from aiops_diagnostics.gateway.gateway_config_groups import HttpServerConfig

    gw = GatewayServerSettings(tmp_path, tmp_path / "gateway.db", "127.0.0.1", 8787)
    assert gw.bind_host == "127.0.0.1"
    assert gw.port == 8787
    assert gw.role == GATEWAY_ROLE_COMPAT

    http = HttpServerConfig(tmp_path, tmp_path / "gateway.db", None, "0.0.0.0", 9000)
    assert http.bind_host == "0.0.0.0"
    assert http.port == 9000
    assert http.role == GATEWAY_ROLE_COMPAT


def test_model_profile_requires_credentials_except_on_customer_edge(tmp_path):
    import json
    from types import SimpleNamespace

    from execution.test_m3_gateway_exec_config import _write_manifest

    from aiops_diagnostics.common.private_files import write_private_text
    from aiops_diagnostics.execution import operator_profiles

    model = {
        "plugin": "test",
        "name": "model",
        "provider": "fixture",
        "completion_params": {"max_tokens": 256},
        "capabilities": {"function_calling_type": "tool_call", "max_tokens_to_sample": 256},
    }
    row = {
        "id": "operator-test",
        "target": {
            "environment": "test",
            "entry": "operator",
            "manifest_file": str(_write_manifest(tmp_path)),
        },
        "model": model,
    }
    path = tmp_path / "profiles.json"
    settings = SimpleNamespace(
        role="customer-edge", execution_environment="test", operator_profiles_file=str(path)
    )

    def load():
        write_private_text(path, json.dumps({"schema": "operator-profiles/1", "profiles": [row]}))
        return operator_profiles.profiles(settings)

    assert load()["operator-test"]["model"] == model
    settings.role = "control-plane"
    with pytest.raises(ValueError, match="missing credentials"):
        load()
    settings.role = "customer-edge"
    model["capabilities"]["max_tokens_to_sample"] = 128
    with pytest.raises(ValueError, match="budget"):
        load()
    model["capabilities"]["max_tokens_to_sample"] = 256
    row["extra"] = [{"api_key": "fixture"}]
    with pytest.raises(ValueError, match="inline model key"):
        load()
    del row["extra"]
    del model["capabilities"]
    model["credential_file"] = str(
        write_private_text(
            tmp_path / "legacy.json",
            json.dumps(
                {"api_key": "synthetic", "function_calling_type": "tool_call", "max_tokens_to_sample": 512}
            ),
        )
    )
    assert load()["operator-test"]["model"] == model
