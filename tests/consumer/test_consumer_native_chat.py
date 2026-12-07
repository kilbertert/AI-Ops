"""原生客服会话、版本与终局读回。"""

import json

from execution.test_app_runtime_dify_entry import HEADERS, dify_chat

from consumer.consumer_test_helpers import Client, ask, configure, done


def test_original_api_creates_and_reuses_a_scope_bound_conversation(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        configure(env, monkeypatch)
        first = ask(env)
        assert first.status_code == 202, first.text
        a = first.json()
        final = done(env, a["qa_id"])
        assert final.status_code == 200, final.text
        assert final.json()["status"] == "completed"
        second = ask(env, conversation=a["conversation_id"])
        assert second.status_code == 202, second.text
        assert done(env, second.json()["qa_id"]).json()["status"] == "completed"
        assert '"history": []' in Client.calls[0][-1]["content"]
        assert '"question": "怎么开始充电？"' in Client.calls[1][-1]["content"]
        assert "token-a" not in json.dumps(Client.calls)
        other = {**HEADERS, "Authorization": "Bearer token-b"}
        response = ask(env, conversation=a["conversation_id"], headers=other)
        assert response.status_code == 404
        assert len(Client.calls) == 2
        history = env["client"].get("/v1/conversations/" + a["conversation_id"], headers=HEADERS)
        assert history.status_code == 200 and len(history.json()["turns"]) == 2
        assert env["upstream"].calls == 0


def test_removed_binding_hides_qa_and_history_and_does_not_fall_back(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        configure(env, monkeypatch)
        a = ask(env).json()
        assert done(env, a["qa_id"]).json()["status"] == "completed"
        env["settings"].consumer_chatflow_enabled = False
        assert done(env, a["qa_id"]).status_code == 404
        history = env["client"].get("/v1/conversations/" + a["conversation_id"], headers=HEADERS)
        assert history.status_code == 404


def test_binding_changes_during_the_run_fail_without_an_answer(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        configure(env, monkeypatch)

        def change():
            document = json.loads(env["bindings"].read_text())
            document["bindings"][0]["agent_version_no"] = 2
            env["bindings"].write_text(json.dumps(document))

        Client.before = change
        a = ask(env).json()
        final = done(env, a["qa_id"])
        assert final.json()["status"] == "failed"
        assert final.json().get("result") is None


def test_cancel_during_generation_stays_terminal_and_stops_its_task(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        configure(env, monkeypatch)
        import threading

        entered = threading.Event()
        release = threading.Event()
        Client.before = lambda: (entered.set(), release.wait(5))
        a = ask(env).json()
        assert entered.wait(5)
        result = env["client"].post("/v1/assistant/questions/" + a["qa_id"] + "/cancel", headers=HEADERS)
        release.set()
        assert result.status_code == 200 and result.json()["status"] == "cancelled"
        assert env["app"].state.gateway.agent_run_store.by_qa(a["qa_id"]).state == "revoked"
        assert done(env, a["qa_id"]).json()["status"] == "cancelled"


def test_corrupted_answer_is_not_returned(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        configure(env, monkeypatch)
        a = ask(env).json()
        assert done(env, a["qa_id"]).json()["status"] == "completed"
        import sqlite3

        with sqlite3.connect(env["db"]) as connection:
            connection.execute("update assistant_questions set result_json='{}' where qa_id=?", (a["qa_id"],))
        assert done(env, a["qa_id"]).status_code == 503


def test_same_version_rebound_to_different_app_refuses_old_results(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        configure(env, monkeypatch)
        first = ask(env).json()
        assert done(env, first["qa_id"]).json()["status"] == "completed"
        data = json.loads(env["bindings"].read_text())
        data["bindings"][0]["app_id"] = "another-app"
        env["bindings"].write_text(json.dumps(data))
        assert done(env, first["qa_id"]).status_code == 410
        next_turn = ask(env, conversation=first["conversation_id"])
        assert next_turn.status_code == 202
        assert done(env, next_turn.json()["qa_id"]).json()["status"] == "completed"
        assert '"history": []' in Client.calls[-1][-1]["content"]


def test_expired_result_is_not_delivered_from_qa_or_conversation(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        configure(env, monkeypatch)
        first = ask(env).json()
        assert done(env, first["qa_id"]).json()["status"] == "completed"
        import sqlite3

        with sqlite3.connect(env["db"]) as connection:
            connection.execute("UPDATE agent_runs SET expires_at='2000-01-01T00:00:00+00:00'")
        assert done(env, first["qa_id"]).status_code == 410
        # 快照过期仍拒绝回读；独立新问题在同一会话重新执行，不传递失效记忆。
        next_turn = ask(env, conversation=first["conversation_id"])
        assert next_turn.status_code == 202
        assert done(env, next_turn.json()["qa_id"]).json()["status"] == "completed"
        assert len(Client.calls) == 2
        assert (
            env["client"].get("/v1/conversations/" + first["conversation_id"], headers=HEADERS).status_code
            == 410
        )


def test_failed_upstream_never_falls_back_or_reuses_failed_conversation(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        configure(env, monkeypatch)

        def failure():
            raise RuntimeError("unavailable")

        Client.before = failure
        first = ask(env).json()
        assert done(env, first["qa_id"]).json()["status"] == "failed"
        assert env["upstream"].calls == 0
        # v6 失败轮次不会写入已验证历史，续问时上游上下文为空且不回落直连上游。
        Client.before = None
        second = ask(env, conversation=first["conversation_id"])
        assert second.status_code == 202
        assert done(env, second.json()["qa_id"]).json()["status"] == "completed"
        assert '"history": []' in Client.calls[-1][-1]["content"]
        assert len(Client.calls) == 2 and env["upstream"].calls == 0


def test_thai_and_khmer_start_a_native_turn(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        configure(env, monkeypatch)
        for language in ["th", "km"]:
            response = ask(env, headers={**HEADERS, "Accept-Language": language})
            assert response.status_code == 202
            assert done(env, response.json()["qa_id"]).json()["status"] == "completed"
        assert len(Client.calls) == 2
        assert env["app"].state.gateway.store.count_assistant_questions() == 2


def test_native_failure_records_stable_reason(tmp_path, monkeypatch):
    """失败行的 `reason` 要能事后分辨成因，而不只是一个稳定错误码。

    2026-11-01 排查订单链路时踩到：`CHATFLOW_ANSWER_INVALID` 同时覆盖
    "片段外复述状态""片段缺失""字段不符"等多种情形，只留码无法判断
    是提示词没写清楚、还是守卫过严。`ChatRunUnavailable` 自身带具体判据
    （`str(exc)`），把它一并记进 `reason` 就能事后区分。
    """
    from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable

    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        configure(env, monkeypatch)

        def failure():
            raise ChatRunUnavailable("CHATFLOW_ANSWER_INVALID", "required evidence segment missing")

        Client.before = failure
        first = ask(env).json()
        assert done(env, first["qa_id"]).json()["status"] == "failed"
        import sqlite3

        with sqlite3.connect(env["db"]) as db:
            reason, state = db.execute(
                "SELECT reason,state FROM agent_runs WHERE qa_id=?", (first["qa_id"],)
            ).fetchone()
        assert state == "failed" and reason == "CHATFLOW_ANSWER_INVALID"
