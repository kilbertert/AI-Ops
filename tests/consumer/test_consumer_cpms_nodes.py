"""历史 v1–5 独立回调已按 ADR-0383 退役，现役统一走 /v1/internal/consumer-data/agent。"""

import uuid

import pytest
from execution.test_app_runtime_dify_entry import dify_chat

from aiops_diagnostics.dify.dify_chatflow import ChatflowReply
from consumer.test_consumer_chat_service import Client, done
from consumer.test_consumer_live_context import ask, wire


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
        observed = []

        class AgentFlow(Client):
            def run(self, **kwargs):
                ids = [str(uuid.uuid4()) for _ in range(4)]
                kwargs["on_started"](*ids)
                headers = {"Authorization": "Bearer " + kwargs["inputs"]["data_grant"]}
                # 缺失/无效凭据返回 401，有效 v6 凭据访问旧回调一律拒返 403 GRANT_CAPABILITY_MISMATCH。
                assert env["client"].post(legacy_path).status_code == 401
                assert (
                    env["client"]
                    .post(legacy_path, headers={"Authorization": "Bearer unknown-token"})
                    .status_code
                    == 401
                )
                r = env["client"].post(legacy_path, headers=headers)
                observed.append((r.status_code, r.json()["error"]["code"]))
                assert not kb.calls and env["upstream"].calls == 0
                ok = env["client"].post(
                    "/v1/internal/consumer-data/agent",
                    headers=headers,
                    json={"resource": "knowledge", "query": "怎么充电", "knowledge_base_ids": ["kb-own"]},
                )
                assert ok.status_code == 200, ok.text
                return ChatflowReply(*ids, "按设备提示启动。", {})

        monkeypatch.setattr("aiops_diagnostics.consumer.consumer_chat_service.DifyChatflowClient", AgentFlow)
        response = ask(env, "怎么开始充电？")
        assert response.status_code == 202, response.text
        final = done(env, response.json()["qa_id"]).json()
        assert final["status"] == "completed", final
        assert observed == [(403, "GRANT_CAPABILITY_MISMATCH")]
        assert len(kb.calls) == 1 and env["upstream"].calls == 0
