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
from aiops_diagnostics.gateway.response_views import NO_STORE_PATH_PREFIXES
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


def test_internal_runs_renamed_routes_and_legacy_routes_both_mounted_and_equivalent(tmp_path: Path) -> None:
    app, _store = _app_with_routes(tmp_path)
    mounted = {
        (method, getattr(route, "path", ""))
        for route in app.routes
        for method in (getattr(route, "methods", None) or ())
    }

    # 全部 9 对新旧内部回调路径必须同时存在（零破坏混合版本兼容）
    route_pairs = [
        ("POST", "/v1/internal/runs/{run_id}/claims", "/v1/internal/charging-status/claims/{run_id}"),
        (
            "POST",
            "/v1/internal/runs/{run_id}/execution-config",
            "/v1/internal/charging-status/execution-config/{run_id}",
        ),
        (
            "POST",
            "/v1/internal/runs/{run_id}/tools/{tool}/authorization",
            "/v1/internal/operator-runs/{run_id}/tools/{tool}/authorization",
        ),
        (
            "POST",
            "/v1/internal/runs/{run_id}/tools/{tool}/evidence",
            "/v1/internal/operator-runs/{run_id}/tools/{tool}/evidence",
        ),
        (
            "GET",
            "/v1/internal/runs/{run_id}/consumer-tools/{path:path}",
            "/v1/internal/consumer-tools/{run_id}/{path:path}",
        ),
        (
            "GET",
            "/v1/internal/runs/{run_id}/cpms/{path:path}",
            "/v1/internal/operator-runs/{run_id}/cpms/{path:path}",
        ),
        (
            "POST",
            "/v1/internal/runs/{run_id}/stream-chunks",
            "/v1/internal/operator-runs/{run_id}/stream-chunks",
        ),
        (
            "POST",
            "/v1/internal/runs/{run_id}/completions",
            "/v1/internal/operator-runs/{run_id}/completions",
        ),
        (
            "POST",
            "/v1/internal/runs/{run_id}/loop-completions",
            "/v1/internal/charging-status/completions/{run_id}",
        ),
    ]
    for method, renamed_path, legacy_path in route_pairs:
        assert (method, renamed_path) in mounted, f"缺少正名内部路由: {method} {renamed_path}"
        assert (method, legacy_path) in mounted, (
            f"旧内部路由被破坏（违反混合版本兼容）: {method} {legacy_path}"
        )

    assert "/v1/internal/runs/" in NO_STORE_PATH_PREFIXES

    # 实测 4 条核心正名路径与旧路径在错误语义、状态码与 Cache-Control: no-store 上完全等价
    with TestClient(app) as client:
        for new_url, old_url, body in (
            (
                "/v1/internal/runs/run_missing/execution-config",
                "/v1/internal/charging-status/execution-config/run_missing",
                None,
            ),
            (
                "/v1/internal/runs/run_missing/tools/cpms_order_detail/authorization",
                "/v1/internal/operator-runs/run_missing/tools/cpms_order_detail/authorization",
                {"arguments": {}},
            ),
            (
                "/v1/internal/runs/run_missing/tools/cpms_order_detail/evidence",
                "/v1/internal/operator-runs/run_missing/tools/cpms_order_detail/evidence",
                {},
            ),
            (
                "/v1/internal/runs/run_missing/completions",
                "/v1/internal/operator-runs/run_missing/completions",
                {"status": "completed", "answer": "ok"},
            ),
        ):
            r_new = client.post(new_url, json=body) if body is not None else client.post(new_url)
            r_old = client.post(old_url, json=body) if body is not None else client.post(old_url)
            assert r_new.status_code == r_old.status_code, f"{new_url} vs {old_url}"
            assert r_new.json() == r_old.json(), f"{new_url} vs {old_url}"
            assert r_new.headers.get("cache-control") == "no-store", f"{new_url} 缺少 no-store"
            assert r_old.headers.get("cache-control") == "no-store", f"{old_url} 缺少 no-store"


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


def test_internal_runs_renamed_routes_match_legacy_routes_on_happy_path() -> None:
    """正名路径与旧路径共享同一处理器，成功路径返回相同体与 ``Cache-Control: no-store``。"""
    calls: list[tuple[str, str, str]] = []

    class _FakeOperatorCpms:
        def publication(self, run_id: str, token: str) -> dict:
            calls.append(("publication", run_id, token))
            return {"run_id": run_id, "manifest": "{}", "sha256": "abc"}

        def grant(
            self, run_id: str, token: str, exec_config: str, tool: str, contract: str, args: dict
        ) -> dict:
            calls.append(("grant", run_id, f"{tool}:{token}:{exec_config}:{contract}"))
            return {"granted": True, "tool": tool, "arguments": args}

        def record(self, run_id: str, token: str, exec_config: str, tool: str, body: dict) -> dict:
            calls.append(("record", run_id, f"{tool}:{token}:{exec_config}"))
            return {"recorded": True, "tool": tool, "body": body}

        def complete(self, run_id: str, token: str, exec_config: str, body: dict) -> dict:
            calls.append(("complete", run_id, f"{token}:{exec_config}"))
            return {"run_id": run_id, "state": "succeeded", "body": body}

    app = FastAPI()
    run_row = SimpleNamespace(operation="operator_agent")
    ctx = SimpleNamespace(
        settings=SimpleNamespace(internal_token_secret="secret", environment="test"),
        runtime=SimpleNamespace(),
        agent_run_store=SimpleNamespace(get=lambda _rid: run_row),
        operator_cpms=_FakeOperatorCpms(),
    )

    async def _read_json(request):
        return await request.json()

    api = SimpleNamespace(
        _is_consumer_run=lambda _ctx, _rid: False,
        _operator_json=_read_json,
    )
    internal_callbacks.register(app, ctx, None, api)  # type: ignore[arg-type]

    headers = {
        "Authorization": "Bearer node-tok",
        "X-AI-Ops-Exec-Config": "sha-1",
        "X-AI-Ops-Tool-Contract": "v1",
    }
    with TestClient(app) as client:
        for new_url, old_url, payload in (
            (
                "/v1/internal/runs/run_1/execution-config",
                "/v1/internal/charging-status/execution-config/run_1",
                None,
            ),
            (
                "/v1/internal/runs/run_1/tools/cpms_order_detail/authorization",
                "/v1/internal/operator-runs/run_1/tools/cpms_order_detail/authorization",
                {"arguments": {"order_no": "ORD-1"}},
            ),
            (
                "/v1/internal/runs/run_1/tools/cpms_order_detail/evidence",
                "/v1/internal/operator-runs/run_1/tools/cpms_order_detail/evidence",
                {"status": "ok"},
            ),
            (
                "/v1/internal/runs/run_1/completions",
                "/v1/internal/operator-runs/run_1/completions",
                {"status": "completed", "answer": "done"},
            ),
        ):
            r_new = (
                client.post(new_url, headers=headers, json=payload)
                if payload is not None
                else client.post(new_url, headers=headers)
            )
            r_old = (
                client.post(old_url, headers=headers, json=payload)
                if payload is not None
                else client.post(old_url, headers=headers)
            )
            assert r_new.status_code == 200 and r_old.status_code == 200
            assert r_new.json() == r_old.json()
            assert r_new.headers.get("cache-control") == "no-store"
            assert r_old.headers.get("cache-control") == "no-store"

    assert len(calls) == 8
