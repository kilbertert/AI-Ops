"""登记应用试运行的配置、回读与失败文案。

本地检查使用运行时替身；真实执行由对应Consumer/Workflow/Java路线负责。
旧Python草稿字段和工具集合已退役，拒绝契约见test_runtime_retirement。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aiops_diagnostics.conversation.faq import FAQCatalog, PlatformIdentityResolver, PlatformRoleRecord
from aiops_diagnostics.gateway.gateway_api import create_gateway_app
from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings
from aiops_diagnostics.gateway.gateway_store import GatewayStore
from aiops_diagnostics.identity.scope_context import DataScope, ScopeContext, SubjectRecord
from dify.conftest import seed_default_workspace

TRIAL_KEY = "dify-trial-key-0123456789"
KNOWLEDGE_KEY = "dify-knowledge-key-0123456789"
PUBLISH_KEY = "dify-publish-key-0123456789"
TOOLS_KEY = "dify-tools-key-0123456789"
CONSOLE_KEY = "dify-console-key-0123456789"
DEBUG_TENANT = "T-DEBUG"
ORDER = "O-123456"


class _Runtime:
    """Records what the route asked for; the run itself is stubbed out."""

    def __init__(self, store: GatewayStore) -> None:
        self.store = store
        self.started: list[dict[str, Any]] = []
        self.busy = False

    class _EmptyRegistry:
        def all(self) -> list[Any]:
            return []

    #: ``app_id`` 那条路要按**绑定表**查（与发布路径同一张）。本文件不测拉草稿的
    #: 成功路径（那要真连 Dify），只测"未登记 ⇒ 不进入执行器"，所以给一张空表。
    dify_app_registry = _EmptyRegistry()

    def trial_run_context(self) -> ScopeContext:
        subject = SubjectRecord(b_user_id="aiops-admin", tenant_id=DEBUG_TENANT)
        return ScopeContext.build(
            caller=subject,
            subject=subject,
            delegated=False,
            effective_tenant_id=DEBUG_TENANT,
            data_scope=DataScope(type="all"),
            roles=frozenset({"ROLE_AGENT_ADMIN"}),
            permissions=frozenset({"aiops:agents:manage"}),
        )

    def trial_context_for(self, initiator: Any) -> ScopeContext:
        # #782 的桩：**故意与 trial_run_context 不同范围**（站点集合 + 主体类型都不同），
        # 因为两个 context 相等恰好是"GET 用错 context 读不回来"那个缺陷的藏身处 ——
        # 相等时它不会红，而线上按人范围一启用就 404。范围规则本身由
        # tests/dify/test_dify_trial_scope.py 覆盖，这里只保证两个指纹**可区分**。
        subject = SubjectRecord(
            b_user_id=initiator.b_user_id,
            tenant_id=initiator.tenant_id,
            user_type=initiator.user_type,
        )
        return ScopeContext.build(
            caller=subject,
            subject=subject,
            delegated=False,
            effective_tenant_id=initiator.tenant_id,
            data_scope=DataScope(type="organ", site_ids=("S-1", "S-2")),
            roles=frozenset(),
            permissions=frozenset(),
        )

    def start_trial(self, *args, **kwargs):
        self.started.append((args, kwargs))
        raise AssertionError("unbound trial must never execute")

    def get_trial(self, context: ScopeContext, trial_id: str) -> dict[str, Any] | None:
        return self.store.get_standard_diagnosis(trial_id, context.scope_fingerprint)

    def shutdown(self) -> None:  # pragma: no cover - not exercised
        pass


class _Directory:
    def roles_for_c_user(self, c_user_id: str, tenant_id: str):
        return (PlatformRoleRecord("B-1", "C-1", "T-1", "admin"),)

    def roles_for_b_user(self, b_user_id: str, tenant_id: str):
        return ()


class _Orders:
    """Authorizes only ``O-1``; everything else looks like 'not found'."""

    def can_access(self, context: ScopeContext, order_no: str) -> bool:
        return order_no == ORDER


def _client(tmp_path: Path, **overrides: Any) -> tuple[TestClient, _Runtime]:
    settings = GatewayServerSettings(
        data_home=tmp_path,
        database_file=tmp_path / "gateway.db",
        server_config_file=tmp_path / "production.env",
        dify_trial_api_key=overrides.pop("dify_trial_api_key", TRIAL_KEY),
        dify_trial_debug_tenant=overrides.pop("dify_trial_debug_tenant", DEBUG_TENANT),
        # 部署身份（#885）：试运行的草稿按 (绑定租户, 环境) 解析。
        environment=overrides.pop("environment", "41"),
        **overrides,
    )
    settings.server_config_file.write_text("# test\n", encoding="utf-8")
    store = GatewayStore(settings.database_file)
    seed_default_workspace(settings.database_file)
    runtime = _Runtime(store)
    app = create_gateway_app(
        settings=settings,
        store=store,
        runtime=runtime,  # type: ignore[arg-type]
        caller_resolver=None,  # type: ignore[arg-type]
        order_authorizer=_Orders(),
        platform_resolver=PlatformIdentityResolver(_Directory()),
        faq_catalog=FAQCatalog.bundled(),
    )
    return TestClient(app), runtime


def _post(client: TestClient, **body: Any) -> Any:
    payload = {"order_no": ORDER, "app_id": "11111111-2222-3333-4444-555555555555"}
    payload.update(body)
    return client.post("/v1/dify/trial", json=payload, headers={"Authorization": f"Bearer {TRIAL_KEY}"})


def test_the_trial_pair_must_be_configured_together(tmp_path: Path) -> None:
    """只给钥匙不给调试租户 ⇒ 启动错误 —— 保留旧 `.env` 配置项的向后兼容校验（ADR-0377）。"""
    settings = GatewayServerSettings(
        data_home=tmp_path,
        database_file=tmp_path / "gateway.db",
        server_config_file=tmp_path / "production.env",
        dify_trial_api_key=TRIAL_KEY,
    )
    with pytest.raises(ValueError, match="AIOPS_GATEWAY_DIFY_TRIAL_DEBUG_TENANT is required"):
        settings.validate()


def test_legacy_dify_trial_routes_are_retired_even_when_configured(tmp_path: Path) -> None:
    """ADR-0377：旧 `/v1/dify/trial*` 路由全部退役返回 404，保留配置宽容度不阻塞旧部署启动。"""
    client, _ = _client(tmp_path)
    headers = {"Authorization": f"Bearer {TRIAL_KEY}"}
    app_id = "11111111-2222-3333-4444-555555555555"
    assert (
        client.post("/v1/dify/trial", json={"order_no": ORDER, "app_id": app_id}, headers=headers).status_code
        == 404
    )
    assert client.get("/v1/dify/trial/tr_nope", headers=headers).status_code == 404
    assert (
        client.post("/v1/dify/trial/qa_nope/cancel", json={"app_id": app_id}, headers=headers).status_code
        == 404
    )


def test_a_failed_trial_reads_back_with_a_human_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """受管客户端失败试运行回读带可行动中文原因，与诊断面共用同一多语言表。"""
    from aiops_diagnostics.common.i18n import diagnosis_error_message
    from aiops_diagnostics.gateway import gateway_api as api
    from aiops_diagnostics.onboarding import self_service_identity as auth

    app_id = "11111111-2222-3333-4444-555555555555"
    client, runtime = _client(tmp_path, execution_environment="41")
    context = client.app.state.gateway
    context.self_service.store.register(
        app_id=app_id,
        tenant_id=DEBUG_TENANT,
        workspace_id="ws-debug",
        agent_name="consumer-debug",
        profile_id="",
        actor="manager",
        entry="consumer",
        environment="41",
    )
    caller = runtime.trial_run_context()
    monkeypatch.setattr(
        auth, "identity", lambda *_: auth.ManagerIdentity("aiops-admin", DEBUG_TENANT, False, "tok", "41")
    )
    monkeypatch.setattr(api, "authenticated_operator_console", lambda *_: (caller, "tok"))

    row = runtime.store.create_trial_job(
        caller.scope_fingerprint, order_no=ORDER, draft_fingerprint="d", initiator="t"
    )
    trial_id = str(row["diagnosis_id"])
    runtime.store.update_standard_diagnosis(
        trial_id, status="failed", error_code="TRIAL_FAILED", error_message="ProviderOutage: quota"
    )
    with runtime.store._connection(write=True) as conn:
        conn.execute(
            "UPDATE async_jobs SET trial_source_app_id=? WHERE diagnosis_id=?",
            (app_id, trial_id),
        )
    read = client.post(
        "/v1/dify/management/trial/result",
        json={"app_id": app_id, "trial_id": trial_id},
        headers={"Authorization": f"Bearer {TRIAL_KEY}", "X-AIOps-Console-Session": "sess"},
    )
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["status"] == "failed"
    assert body["error_code"] == "TRIAL_FAILED"
    assert body["error_message"] == diagnosis_error_message("zh", "TRIAL_FAILED")
    assert body["error_message"] != diagnosis_error_message("zh", "SOMETHING_UNMAPPED")
