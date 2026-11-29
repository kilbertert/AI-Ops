"""v6 Agent 多轮追问：本人已验证历史按轮注入、跨用户隔离、过期/损坏历史不透传。"""

import json
import sqlite3

import pytest
from execution.test_app_runtime_dify_entry import HEADERS, dify_chat

from consumer.test_consumer_chat_service import Client, done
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
        history = json.loads(Client.calls[-1]["inputs"]["conversation_context"])["history"]
        assert len(history) == 1 and history[0]["question"] == "怎么开始充电？"
        # 重新构造存储客户端，证明历史状态落盘不依赖进程内存。
        runtime.dify_run_store = type(runtime.dify_run_store)(runtime.store.path)
        third = ask(env, feedback, conversation)
        assert third.status_code == 202, third.text
        assert done(env, third.json()["qa_id"]).json()["status"] == "completed"
        history2 = json.loads(Client.calls[-1]["inputs"]["conversation_context"])["history"]
        assert len(history2) == 2 and history2[1]["question"] == feedback
        # 另一用户不能续接他人会话。
        other = ask(env, feedback, conversation, {**HEADERS, "Authorization": "Bearer token-b"})
        assert other.status_code == 404
        assert len(Client.calls) == 3


@pytest.mark.parametrize("damage", ["expiry", "answer"])
def test_invalid_previous_answer_is_excluded_or_rejected_on_followup(tmp_path, monkeypatch, damage):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, kb, _ = setup(env, monkeypatch, tmp_path)
        wire(env, monkeypatch)
        first = ask(env, "怎么开始充电？").json()
        assert done(env, first["qa_id"]).json()["status"] == "completed"
        with sqlite3.connect(env["db"]) as con:
            if damage == "expiry":
                con.execute("UPDATE chat_dify_runs SET expires_at='2000-01-01T00:00:00+00:00'")
            else:
                con.execute("UPDATE assistant_questions SET result_json='{}'")
        response = ask(env, "还是不行", first["conversation_id"])
        if damage == "expiry":
            # 过期历史被自动剥离，不注入已过期证据；原 QA 回读仍 410。
            assert response.status_code == 202, response.text
            assert done(env, response.json()["qa_id"]).json()["status"] == "completed"
            assert json.loads(Client.calls[-1]["inputs"]["conversation_context"])["history"] == []
            assert done(env, first["qa_id"]).status_code == 410
        else:
            # 历史结果被篡改时，证据快照一致性校验必须拒返 503，绝不注入篡改文本。
            assert response.status_code == 503
            assert len(Client.calls) == 1 and len(kb.calls) == 1


def test_feedback_without_history_stays_a_normal_question(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, kb, _ = setup(env, monkeypatch, tmp_path)
        wire(env, monkeypatch)
        first = ask(env, "还是不行")
        assert first.status_code == 202
        assert done(env, first.json()["qa_id"]).json()["status"] == "completed"
        assert kb.calls[0][1] == "还是不行"
