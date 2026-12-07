"""``GatewayStore`` 语义正名查询与 ``/v1/internal/runs/{run_id}/*`` 双兼容回调单测（ADR-0384）。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from aiops_diagnostics.gateway.gateway_api import create_gateway_app
from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings
from aiops_diagnostics.gateway.gateway_store import GatewayStore
from aiops_diagnostics.gateway.routers import internal_callbacks


def _app_with_routes(tmp_path: Path) -> tuple[FastAPI, GatewayStore]:
    cfg = tmp_path / "production.env"
    cfg.write_text("# test\n", encoding="utf-8")
    cfg.chmod(0o600)
    settings = GatewayServerSettings(
        data_home=tmp_path,
        database_file=tmp_path / "gateway.db",
        server_config_file=cfg,
        environment="test",
        execution_environment="test",
    )
    store = GatewayStore(settings.database_file)
    app = create_gateway_app(settings=settings, store=store)
    return app, store


def test_gateway_store_semantic_job_getters_enforce_prefix_isolation(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    scope_a = "scope_a_fingerprint"
    scope_b = "scope_b_fingerprint"

    ops_job = store.create_analysis_job(
        scope_a,
        site_ids=("S1",),
        window_start="2026-11-01T00:00:00+00:00",
        window_end="2026-11-02T00:00:00+00:00",
        rule_version="v1",
        language="zh",
        tenant_id="T1",
    )
    trial_job = store.create_trial_job(
        scope_a,
        order_no="ORD-1",
        draft_fingerprint="fp-trial",
        initiator="op-1",
        language="zh",
        tenant_id="T1",
    )

    ops_id = ops_job["diagnosis_id"]
    trial_id = trial_job["diagnosis_id"]
    assert ops_id.startswith("an_")
    assert trial_id.startswith("tr_")

    # 1. 语义正名方法严格隔离各自前缀与作用域指纹
    assert store.get_ops_analysis_job(ops_id, scope_a)["diagnosis_id"] == ops_id
    assert store.get_ops_analysis_job(ops_id, scope_b) is None
    assert store.get_ops_analysis_job(trial_id, scope_a) is None

    assert store.get_studio_trial_job(trial_id, scope_a)["diagnosis_id"] == trial_id
    assert store.get_studio_trial_job(trial_id, scope_b) is None
    assert store.get_studio_trial_job(ops_id, scope_a) is None

    # 2. get_async_job 与兼容别名 get_standard_diagnosis 对合法前缀均返回一致行
    assert store.get_async_job(ops_id, scope_a) == store.get_standard_diagnosis(ops_id, scope_a)
    assert store.get_async_job(trial_id, scope_a) == store.get_standard_diagnosis(trial_id, scope_a)
    assert store.get_async_job("unknown_123", scope_a) is None


def test_internal_callbacks_prefix_dispatchers_route_registered_tokens() -> None:
    app = FastAPI()
    ctx = SimpleNamespace(
        settings=SimpleNamespace(internal_token_secret="secret", environment="test"),
        runtime=SimpleNamespace(),
    )
    internal_callbacks.register(app, ctx, None, SimpleNamespace())  # type: ignore[arg-type]

    internal_callbacks.register_catalogue_token_dispatcher(
        ctx,
        "custom_cat_",
        lambda _ctx, token: {"libraries": [{"knowledge_base_id": "kb-x", "name": token}]},
    )

    async def _cb(_ctx, _req, capability, token):
        return JSONResponse({"capability": capability, "token": token}, headers={"Cache-Control": "no-store"})

    internal_callbacks.register_consumer_callback_dispatcher(ctx, "custom_cb_", _cb)

    with TestClient(app) as client:
        r_cat = client.get(
            "/v1/internal/consumer-knowledge/catalogue",
            headers={"Authorization": "Bearer custom_cat_123"},
        )
        assert r_cat.status_code == 200
        assert r_cat.json() == {"libraries": [{"knowledge_base_id": "kb-x", "name": "custom_cat_123"}]}

        r_cb = client.post(
            "/v1/internal/consumer-data/agent",
            headers={"Authorization": "Bearer custom_cb_456"},
            json={},
        )
        assert r_cb.status_code == 200
        assert r_cb.json() == {"capability": "agent", "token": "custom_cb_456"}
        assert r_cb.headers.get("cache-control") == "no-store"
