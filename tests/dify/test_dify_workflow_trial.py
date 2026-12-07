"""受管预览拒绝旧 Workflow，不创建临时应用或取数凭据。"""

from types import SimpleNamespace

import pytest

from aiops_diagnostics.execution.chat_route_bindings import RouteBinding
from aiops_diagnostics.gateway import dify_publish_ops
from aiops_diagnostics.gateway.errors import StandardAPIError


@pytest.mark.parametrize(
    "engine,scenario,entry,code",
    [
        ("dify", "consumer_service", "consumer", "ROUTE_ENGINE_RETIRED"),
        ("node", "operator_order_diagnosis", "operator", "ROUTE_ENGINE_RETIRED"),
        ("native", "consumer_own_order_status", "consumer", "TRIAL_TARGET_INVALID"),
        ("native", "operator_order_diagnosis", "operator", "TRIAL_TARGET_INVALID"),
    ],
)
def test_unsupported_managed_draft_is_refused_before_dsl_or_dispatch(
    monkeypatch, engine, scenario, entry, code
):
    row = RouteBinding("test", "T1", entry, scenario, engine, "agent", 1, app_id="app")
    monkeypatch.setattr(
        dify_publish_ops, "_managed_app_route", lambda *_: (SimpleNamespace(tenant_id="T1"), row, "ws")
    )
    monkeypatch.setattr(
        dify_publish_ops, "DifyDslClient", lambda *_: pytest.fail("unsupported draft accessed console")
    )
    context = SimpleNamespace(
        settings=SimpleNamespace(dify_console_base_url="https://example.invalid", dify_console_api_key="unit")
    )
    with pytest.raises(StandardAPIError) as refused:
        dify_publish_ops._workflow_trial_draft(context, "app", SimpleNamespace(effective_tenant_id="T1"))
    assert (refused.value.status_code, refused.value.code) == (409, code)
