"""原生客服试验用模型、路由配置与问答驱动。"""

import json
import time

from execution.test_app_runtime_dify_entry import HEADERS


class Client:
    calls = []
    before = None


def configure(env, monkeypatch):
    Client.calls = []
    Client.before = None
    from execution.test_scoped_agent_runner import _consumer_spec, _provider

    from aiops_diagnostics.common.model_request import ModelTurnResult

    env["settings"].consumer_chatflow_enabled = True
    env["settings"].chat_execution_bindings_file = str(env["bindings"])
    spec = _consumer_spec(
        tenant_id="TENANT-A", environment="env-a", kb_ids=(), live_status=False, live_billing=False
    )
    document = {
        "schema": "aiops-chat-execution/1",
        "bindings": [
            {
                "environment": "env-a",
                "tenant_id": "TENANT-A",
                "entry": "consumer",
                "scenario": "consumer_service",
                "agent_id": "agt_12345678",
                "agent_version_no": 1,
                "app_id": "11111111-2222-3333-4444-555555555555",
                "engine": "native",
                "agent_spec": spec.to_dict(),
            }
        ],
    }
    env["bindings"].write_text(json.dumps(document))
    runtime = env["app"].state.gateway.runtime
    runtime._native_model_transport = lambda _spec: (_provider(), "fixture")

    def step(*, messages, **kwargs):
        Client.calls.append(messages.copy())
        if Client.before:
            Client.before()
        return ModelTurnResult(content="请先核对设备提示。", finish_reason="stop")

    runtime._native_model_step = step


def ask(env, *, conversation=None, headers=HEADERS):
    payload = {"question": "怎么开始充电？"}
    if conversation:
        payload["conversation_id"] = conversation
    return env["client"].post("/v1/assistant/questions", headers=headers, json=payload)


def done(env, qa):
    for _ in range(100):
        response = env["client"].get("/v1/assistant/questions/" + qa, headers=HEADERS)
        if response.status_code != 200 or response.json()["status"] not in ["queued", "running"]:
            return response
        time.sleep(0.01)
    raise AssertionError("job did not settle")
