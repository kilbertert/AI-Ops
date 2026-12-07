"""v6 Agent 多轮追问：本人已验证历史按轮注入、跨用户隔离、过期/损坏历史不透传。"""

import sqlite3

import pytest
from execution.test_app_runtime_dify_entry import HEADERS, dify_chat

from consumer.test_consumer_chat_service import done
from consumer.test_consumer_knowledge_flow import setup, wire


def ask(env, question, conversation=None, headers=HEADERS):
    return env["client"].post(
        "/v1/assistant/questions",
        headers=headers,
        json={"question": question, **({"conversation_id": conversation} if conversation else {})},
    )


@pytest.mark.parametrize("feedback", ["还是不行", "Still not working!"])
def test_followup_turns_pass_verified_history_and_isolate_other_users(tmp_path, monkeypatch, feedback):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime, kb, _ = setup(env, monkeypatch, tmp_path)
        wire(env, monkeypatch)
        first = ask(env, "怎么开始充电？").json()
        assert done(env, first["qa_id"]).json()["status"] == "completed"
        conversation = first["conversation_id"]
        second = ask(env, feedback, conversation)
        assert second.status_code == 202, second.text
        final = done(env, second.json()["qa_id"]).json()
        assert final["status"] == "completed", final
        history = env["native_contexts"][-1]["history"]
        assert len(history) == 1 and history[0]["question"] == "怎么开始充电？"
        # 重新构造存储客户端，证明历史状态落盘不依赖进程内存。
        runtime.agent_run_store = type(runtime.agent_run_store)(runtime.store.path)
        third = ask(env, feedback, conversation)
        assert third.status_code == 202, third.text
        assert done(env, third.json()["qa_id"]).json()["status"] == "completed"
        history2 = env["native_contexts"][-1]["history"]
        assert len(history2) == 2 and history2[1]["question"] == feedback
        # 另一用户不能续接他人会话。
        other = ask(env, feedback, conversation, {**HEADERS, "Authorization": "Bearer token-b"})
        assert other.status_code == 404
        assert len(env["native_contexts"]) == 3


@pytest.mark.parametrize("damage", ["expiry", "answer"])
def test_invalid_previous_answer_is_excluded_or_rejected_on_followup(tmp_path, monkeypatch, damage):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, kb, _ = setup(env, monkeypatch, tmp_path)
        wire(env, monkeypatch)
        first = ask(env, "怎么开始充电？").json()
        assert done(env, first["qa_id"]).json()["status"] == "completed"
        with sqlite3.connect(env["db"]) as con:
            if damage == "expiry":
                con.execute("UPDATE agent_runs SET expires_at='2000-01-01T00:00:00+00:00'")
            else:
                con.execute("UPDATE assistant_questions SET result_json='{}'")
        response = ask(env, "还是不行", first["conversation_id"])
        if damage == "expiry":
            # 过期历史被自动剥离，不注入已过期证据；原 QA 回读仍 410。
            assert response.status_code == 202, response.text
            assert done(env, response.json()["qa_id"]).json()["status"] == "completed"
            assert env["native_contexts"][-1]["history"] == []
            assert done(env, first["qa_id"]).status_code == 410
        else:
            # 历史结果被篡改时，证据快照一致性校验必须拒返 503，绝不注入篡改文本。
            assert done(env, first["qa_id"]).status_code == 503
            assert (
                response.status_code == 202
                and done(env, response.json()["qa_id"]).json()["status"] == "completed"
            )
            assert env["native_contexts"][-1]["history"] == []


def test_feedback_without_history_stays_a_normal_question(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, kb, _ = setup(env, monkeypatch, tmp_path)
        wire(env, monkeypatch)
        first = ask(env, "还是不行")
        assert first.status_code == 202
        assert done(env, first.json()["qa_id"]).json()["status"] == "completed"
        assert kb.calls[0][1] == "还是不行"


def test_followup_rechecks_inherited_knowledge_and_order_authorization_on_readback(tmp_path, monkeypatch):
    from execution.test_app_runtime_node_entry import ORDER_A

    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, kb, _ = setup(env, monkeypatch, tmp_path)
        wire(env, monkeypatch)
        # Turn 1 uses knowledge tool; Turn 2 quotes prior answer without calling any tool.
        first = ask(env, "怎么开始充电？").json()
        assert done(env, first["qa_id"]).json()["status"] == "completed"
        assert len(kb.calls) == 1

        # Patch model step so Turn 2 replies directly without tool calls (quoting prior evidence only).
        import json

        from aiops_diagnostics.common.model_request import ModelTurnResult

        def no_tool_model_step(*, messages, **kwargs):
            last = messages[-1]
            if last["role"] == "user":
                env["native_contexts"].append(json.loads(last["content"].splitlines()[-1].split("：", 1)[1]))
            return ModelTurnResult(
                content="按上一轮的设备指引操作即可。", tool_calls=(), finish_reason="stop"
            )

        env["app"].state.gateway.runtime._native_model_step = no_tool_model_step
        second = ask(env, "再帮我总结一下刚才的说明", first["conversation_id"])
        assert second.status_code == 202, second.text
        second_qa = second.json()["qa_id"]
        assert done(env, second_qa).json()["status"] == "completed"
        assert len(kb.calls) == 1
        assert env["native_contexts"][-1]["history"][0]["used_knowledge"] is True

        # Revoke knowledge base access -> Turn 2 readback MUST fail closed!
        orig_list_kbs = kb.list_knowledge_bases
        monkeypatch.setattr(kb, "list_knowledge_bases", lambda: [])
        revoked = env["client"].get(f"/v1/assistant/questions/{second_qa}", headers=HEADERS)
        assert revoked.status_code in (403, 410, 503) and "result" not in revoked.json(), revoked.text

        # Restore knowledge access and verify inherited order_ids revocation on a follow-up.
        monkeypatch.setattr(kb, "list_knowledge_bases", orig_list_kbs)
        third = env["client"].post(
            "/v1/assistant/questions",
            headers=HEADERS,
            json={"question": f"看看订单 {ORDER_A}", "order_no": ORDER_A},
        )
        assert third.status_code == 202, third.text
        third_body = third.json()
        assert done(env, third_body["qa_id"]).json()["status"] == "completed"

        fourth = ask(env, "把刚才那笔单再复述一下", third_body["conversation_id"])
        assert fourth.status_code == 202, fourth.text
        fourth_qa = fourth.json()["qa_id"]
        assert done(env, fourth_qa).json()["status"] == "completed"
        env["orders"].ownership[ORDER_A] = "USER-OTHER"
        denied = env["client"].get(f"/v1/assistant/questions/{fourth_qa}", headers=HEADERS)
        assert denied.status_code in (403, 404) and "result" not in denied.json(), denied.text

        # If a running QA completes concurrently during /cancel after access revocation,
        # /cancel MUST reauthorize the returned completed QA and refuse disclosure.
        rt = env["app"].state.gateway.runtime
        orig_get = rt.get_assistant_qa
        orig_cancel = rt.cancel_assistant_qa

        def fake_get(caller, qa_id):
            row = orig_get(caller, qa_id)
            if row and qa_id == fourth_qa:
                return {**row, "status": "running"}
            return row

        def fake_cancel(caller, qa_id):
            if qa_id == fourth_qa:
                return orig_get(caller, qa_id)
            return orig_cancel(caller, qa_id)

        monkeypatch.setattr(rt, "get_assistant_qa", fake_get)
        monkeypatch.setattr(rt, "cancel_assistant_qa", fake_cancel)
        raced = env["client"].post(f"/v1/assistant/questions/{fourth_qa}/cancel", headers=HEADERS)
        assert raced.status_code in (403, 404) and "result" not in raced.json(), raced.text
