"""历史 v1–5 独立回调已按 ADR-0383 退役，现役统一走 /v1/internal/consumer-data/agent。"""

import pytest
from execution.test_app_runtime_dify_entry import dify_chat

from consumer.test_consumer_live_context import wire


@pytest.mark.parametrize(
    "legacy_path",
    [
        "/v1/internal/consumer-knowledge",
        "/v1/internal/consumer-data/knowledge",
        "/v1/internal/consumer-data/status",
        "/v1/internal/consumer-data/billing",
    ],
)
def test_retired_legacy_callbacks_reject_even_with_valid_v6_grant(tmp_path, monkeypatch, legacy_path):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, kb = wire(env, monkeypatch, tmp_path)
        from aiops_diagnostics.execution.chat_data_grant import DataGrantStore

        svc = env["app"].state.gateway
        token, _ = DataGrantStore(svc.store.path).issue(
            scope_fingerprint="a" * 64,
            order_no="",
            environment="env-a",
            tenant_id="TENANT-A",
            qa_id="old-qa",
            workflow_id="historical",
        )
        for headers, status in (
            ({}, 401),
            ({"Authorization": "Bearer unknown-token"}, 401),
            ({"Authorization": "Bearer " + token}, 403),
        ):
            denied = env["client"].post(legacy_path, headers=headers)
            assert denied.status_code == status, denied.text
        assert not kb.calls and env["upstream"].calls == 0
