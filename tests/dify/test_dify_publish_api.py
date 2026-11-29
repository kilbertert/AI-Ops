"""旧发布路由退役（ADR-0375）与 Dify 发布/控制台配置启动校验测试。

旧 ``POST /v1/dify/{publish,retract,restore,versions}`` 与 ``POST /v1/operator/publish``
已于 ADR-0375 正式退役，由受控管理路由 ``/v1/dify/management/*`` 承接。
本文件钉住两类契约：
1. 即使配置了 ``dify_publish_api_key`` 与绑定记录，上述 5 条旧路由仍一律返回 404 且不写任何账本；
2. 供 ``/v1/dify/management/*`` 继续使用的发布密钥隔离与控制台端点安全校验仍在启动期 fail-closed。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aiops_diagnostics.conversation.faq import FAQCatalog, PlatformIdentityResolver, PlatformRoleRecord
from aiops_diagnostics.gateway.gateway_api import create_gateway_app
from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings
from aiops_diagnostics.gateway.gateway_store import GatewayStore
from dify.conftest import seed_default_workspace

PUBLISH_KEY = "dify-publish-key-0123456789"
KNOWLEDGE_KEY = "dify-knowledge-key-0123456789"
CONSOLE_KEY = "dify-console-key-0123456789"
APP_ID = "a975c8e5-ad9e-425c-84c9-77581a0a2bed"


class _Runtime:
    def __init__(self, db: Path | None = None) -> None:
        from aiops_diagnostics.dify.dify_app_registry import DifyAppRegistry

        if db is None:
            self.dify_app_registry = DifyAppRegistry.__new__(DifyAppRegistry)
        else:
            self.dify_app_registry = DifyAppRegistry(db)

    def shutdown(self) -> None:  # pragma: no cover - not exercised
        pass


class _Directory:
    def roles_for_c_user(self, c_user_id: str, tenant_id: str):
        return (PlatformRoleRecord("B-1", "C-1", "T-1", "admin"),)

    def roles_for_b_user(self, b_user_id: str, tenant_id: str):
        return ()


def _client(tmp_path: Path, runtime: _Runtime, **overrides: Any) -> TestClient:
    settings = GatewayServerSettings(
        data_home=tmp_path,
        database_file=tmp_path / "gateway.db",
        server_config_file=tmp_path / "production.env",
        dify_console_base_url=overrides.pop("dify_console_base_url", "https://dify.invalid"),
        dify_console_api_key=overrides.pop("dify_console_api_key", CONSOLE_KEY),
        environment=overrides.pop("environment", "41"),
        **overrides,
    )
    settings.server_config_file.write_text("# test\n", encoding="utf-8")
    seed_default_workspace(settings.database_file)
    app = create_gateway_app(
        settings=settings,
        store=GatewayStore(settings.database_file),
        runtime=runtime,  # type: ignore[arg-type]
        caller_resolver=None,  # type: ignore[arg-type]
        order_authorizer=None,  # type: ignore[arg-type]
        platform_resolver=PlatformIdentityResolver(_Directory()),
        faq_catalog=FAQCatalog.bundled(),
    )
    return TestClient(app)


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/v1/dify/publish", {"app_id": APP_ID}),
        ("/v1/dify/retract", {"app_id": APP_ID}),
        ("/v1/dify/restore", {"app_id": APP_ID, "version_no": 1}),
        ("/v1/dify/versions", {"app_id": APP_ID}),
        ("/v1/operator/publish", {"app_id": APP_ID}),
    ],
)
def test_retired_legacy_publish_routes_return_404_even_when_publish_key_configured(
    tmp_path: Path, path: str, body: dict[str, Any]
) -> None:
    """即使配齐发布密钥与工作区，5 条旧发布/版本路由也一律 404 且不写任何审计账本（ADR-0375）。"""
    from aiops_diagnostics.dify.dify_app_registry import DifyAppBinding

    db = tmp_path / "gateway.db"
    runtime = _Runtime(db)
    runtime.dify_app_registry.put(DifyAppBinding("T-1", "operator", APP_ID, "小趋-管家"))
    client = _client(tmp_path, runtime, dify_publish_api_key=PUBLISH_KEY)

    resp = client.post(
        path,
        json=body,
        headers={
            "Authorization": f"Bearer {PUBLISH_KEY}",
            "X-Business-Entry": "operator",
        },
    )
    assert resp.status_code == 404
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM publish_audit_ledger").fetchone()[0] == 0


def test_enabling_publish_without_a_console_credential_is_a_startup_error(tmp_path: Path) -> None:
    """「配了发布密钥、却没配控制台凭据」仍是启动错误（服务 ``/v1/dify/management/*``）。"""
    (tmp_path / "production.env").write_text("# test\n", encoding="utf-8")
    settings = GatewayServerSettings(
        data_home=tmp_path,
        database_file=tmp_path / "gateway.db",
        server_config_file=tmp_path / "production.env",
        dify_publish_api_key=PUBLISH_KEY,
        dify_console_base_url="https://dify.invalid",
        dify_console_api_key="",
    )
    with pytest.raises(ValueError, match="DIFY_CONSOLE_API_KEY"):
        settings.validate()


def test_the_publish_key_must_differ_from_the_other_dify_keys(tmp_path: Path) -> None:
    """发布/管理密钥与知识检索/调试密钥同值 ⇒ 启动错误。"""
    (tmp_path / "production.env").write_text("# test\n", encoding="utf-8")
    base: dict[str, object] = dict(
        data_home=tmp_path,
        database_file=tmp_path / "gateway.db",
        server_config_file=tmp_path / "production.env",
        dify_publish_api_key="same-key-value",
        dify_console_base_url="https://dify.invalid",
        dify_console_api_key=CONSOLE_KEY,
    )
    with pytest.raises(ValueError, match="must differ"):
        GatewayServerSettings(
            **base,  # type: ignore[arg-type]
            dify_knowledge_api_key="same-key-value",
            dify_knowledge_bindings="kb:T:KB",
        ).validate()
    with pytest.raises(ValueError, match="must differ"):
        GatewayServerSettings(
            **base,
            dify_debug_api_key="same-key-value",
            dify_debug_tenant="T",  # type: ignore[arg-type]
        ).validate()


def test_insecure_console_endpoint_prevents_gateway_startup(tmp_path: Path) -> None:
    """非法部署配置必须在数据库和请求路径初始化前拒绝。"""
    config = tmp_path / "production.env"
    config.write_text("# synthetic\n", encoding="utf-8")
    settings = GatewayServerSettings(
        data_home=tmp_path,
        database_file=tmp_path / "gateway.db",
        server_config_file=config,
        dify_console_base_url="http://dify.invalid:10008",
        dify_console_api_key=CONSOLE_KEY,
    )
    with pytest.raises(ValueError, match="AIOPS_GATEWAY_DIFY_CONSOLE_BASE_URL"):
        create_gateway_app(settings=settings)
    assert not settings.database_file.exists()


def test_console_endpoint_accepts_existing_loopback_tunnel(tmp_path: Path) -> None:
    with _client(tmp_path, _Runtime(), dify_console_base_url="http://127.0.0.1:15001") as client:
        assert client.get("/health").json()["ok"] is True
