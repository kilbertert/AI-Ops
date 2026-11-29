"""Chatflow 本人状态/账务读取（v6 Agent）：同轮取数、跨用户隔离与权限生命周期。"""

import json
import sqlite3
import uuid

import pytest
from execution.test_app_runtime_dify_entry import HEADERS, dify_chat
from execution.test_app_runtime_node_entry import ORDER_A, ORDER_B, ORDER_C

from aiops_diagnostics.consumer.billing import is_billing_question
from aiops_diagnostics.consumer.consumer_knowledge import live_answer
from aiops_diagnostics.consumer.presentation import is_order_status_question
from aiops_diagnostics.dify.dify_chatflow import ChatflowReply
from aiops_diagnostics.identity.order_identity import extract_order_identifier
from consumer.test_consumer_chat_service import Client, done
from consumer.test_consumer_knowledge_flow import setup


class Flow(Client):
    env = None
    after = None
    skip = False
    token = ""

    def run(self, **kwargs):
        self.calls.append(kwargs)
        ids = [str(uuid.uuid4()) for _ in range(4)]
        kwargs["on_started"](*ids)
        Flow.token = kwargs["inputs"]["data_grant"]
        language = kwargs["inputs"]["language"]
        conv = json.loads(kwargs["inputs"]["conversation_context"])
        question = kwargs["query"]
        headers = {"Authorization": "Bearer " + self.token}
        answer_text = "按设备提示启动。"

        if not Flow.skip:
            selected = conv.get("selected_order") or extract_order_identifier(question) or ""
            wants_billing = is_billing_question(question)
            wants_order = (
                bool(selected)
                or wants_billing
                or is_order_status_question(question)
                or "order" in question.lower()
                or "订单" in question
            )
            if wants_order:
                order_no = selected
                if not order_no:
                    listed = self.env["client"].post(
                        "/v1/internal/consumer-data/agent",
                        headers=headers,
                        json={"resource": "orders"},
                    )
                    assert listed.status_code == 200, listed.text
                    order_no = listed.json().get("latest_order_no") or ""
                resource = "billing" if wants_billing else "status"
                r = self.env["client"].post(
                    "/v1/internal/consumer-data/agent",
                    headers=headers,
                    json={"resource": resource, "order_no": order_no},
                )
                if r.status_code != 200:
                    raise RuntimeError(r.text)
                payload = r.json()
                if payload.get("status") == "found":
                    answer_text = live_answer(payload["snapshot"], language)["blocks"][0]["text"]
                else:
                    answer_text = payload.get("message") or "无法读取订单。"
            else:
                r = self.env["client"].post(
                    "/v1/internal/consumer-data/agent",
                    headers=headers,
                    json={"resource": "knowledge", "query": question, "knowledge_base_ids": ["kb-own"]},
                )
                if r.status_code != 200:
                    raise RuntimeError(r.text)
        if Flow.after:
            Flow.after()
        return ChatflowReply(*ids, answer_text, {})


def wire(env, monkeypatch, tmp_path):
    runtime, kb, _ = setup(env, monkeypatch, tmp_path)
    env["orders"].ownership.setdefault(ORDER_C, "USER-A")
    doc = json.loads(env["bindings"].read_text())
    doc["bindings"][0]["live_order_status"] = True
    doc["bindings"][0]["callback_version"] = 6
    env["bindings"].write_text(json.dumps(doc))
    Flow.env, Flow.after, Flow.skip = env, None, False
    monkeypatch.setattr("aiops_diagnostics.consumer.consumer_chat_service.DifyChatflowClient", Flow)
    return runtime, kb


def ask(env, question="check my latest order status", conversation=None, headers=HEADERS, order_no=None):
    payload = {"question": question}
    if conversation:
        payload["conversation_id"] = conversation
    if order_no:
        payload["order_no"] = order_no
    return env["client"].post("/v1/assistant/questions", headers=headers, json=payload)


def test_live_order_has_one_snapshot_and_never_carries_it_to_next_model_turn(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime, kb = wire(env, monkeypatch, tmp_path)
        intro = ask(env, "怎么开始充电？").json()
        assert done(env, intro["qa_id"]).json()["status"] == "completed"
        first = ask(env, conversation=intro["conversation_id"])
        assert first.status_code == 202, first.text
        first = first.json()
        final = done(env, first["qa_id"]).json()
        assert final["status"] == "completed", final
        text = final["result"]["blocks"][0]["text"]
        assert ORDER_A in text and "充电状态记录" in text and "UTC" in text
        assert "cpms.chargingInfo" not in text
        assert env["upstream"].calls == 1 and len(kb.calls) == 1
        assert Client.calls[-1]["conversation_id"] == ""
        after = ask(env, "怎么查看费用？", first["conversation_id"])
        assert after.status_code == 202
        assert done(env, after.json()["qa_id"]).json()["status"] == "completed"
        assert Client.calls[-1]["conversation_id"] == ""
        explicit = ask(env, f"check order {ORDER_B} status", order_no=ORDER_B).json()
        final = done(env, explicit["qa_id"]).json()
        assert final["status"] == "completed" and ORDER_B in final["result"]["blocks"][0]["text"]
        assert env["upstream"].calls == 2
        from execution.test_app_runtime_node_entry import TOKENS

        monkeypatch.setitem(TOKENS, "token-b", ("USER-B", "TENANT-A"))
        other = {**HEADERS, "Authorization": "Bearer token-b"}
        # 显式传入他人订单号入口直接 404，不触发工作流或上游读数。
        assert ask(env, f"check order {ORDER_A} status", headers=other, order_no=ORDER_A).status_code == 404
        # 即使对话里提到他人订单号，工具侧也必须按本人归属拒访，不读上游。
        import time

        other_qa = ask(env, f"check order {ORDER_A} status", headers=other).json()
        other_final = None
        for _ in range(100):
            resp = env["client"].get("/v1/assistant/questions/" + other_qa["qa_id"], headers=other)
            if resp.status_code != 200 or resp.json()["status"] not in ("queued", "running"):
                other_final = resp.json()
                break
            time.sleep(0.01)
        assert other_final and other_final["status"] == "completed"
        assert ORDER_A not in other_final["result"]["blocks"][0]["text"]
        assert env["upstream"].calls == 2
        env["orders"].ownership[ORDER_A] = "USER-B"
        assert done(env, first["qa_id"]).status_code == 404
        assert env["upstream"].calls == 2


@pytest.mark.parametrize("mode", ["revoke", "cancel", "expire", "binding"])
def test_no_live_data_escapes_changes_during_business_read(tmp_path, monkeypatch, mode):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime, kb = wire(env, monkeypatch, tmp_path)
        import aiops_diagnostics.gateway.gateway_api as api

        original = api._authorized_charging_snapshot

        def read(settings, caller, order):
            result = original(settings, caller, order)
            if mode == "revoke":
                env["orders"].ownership[order] = "USER-B"
            elif mode == "binding":
                doc = json.loads(env["bindings"].read_text())
                doc["bindings"][0]["agent_version_no"] += 1
                env["bindings"].write_text(json.dumps(doc))
            else:
                with sqlite3.connect(env["db"]) as con:
                    if mode == "cancel":
                        con.execute("UPDATE chat_dify_runs SET state='cancelled'")
                    else:
                        con.execute("UPDATE chat_dify_runs SET expires_at='2000-01-01T00:00:00+00:00'")
            return result

        monkeypatch.setattr(api, "_authorized_charging_snapshot", read)
        first = ask(env).json()
        final = done(env, first["qa_id"]).json()
        assert final["status"] == "failed" and final.get("result") is None
        run = runtime.dify_run_store.by_qa(first["qa_id"])
        assert runtime.dify_run_store.snapshot(run.run_id) is None
        status_calls = [
            c
            for c in (runtime.dify_run_store.context(run.run_id) or {}).get("calls", [])
            if c["tool"] == "status"
        ]
        assert status_calls and all(c.get("result") is None for c in status_calls)
        assert env["upstream"].calls == 1 and not kb.calls


def test_worker_cannot_deliver_after_authorization_is_lost(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, _ = wire(env, monkeypatch, tmp_path)
        Flow.after = lambda: env["orders"].ownership.clear()
        first = ask(env).json()
        final = done(env, first["qa_id"]).json()
        assert final["status"] == "failed" and final["error"]["code"] == "ORDER_NOT_VISIBLE"
        assert final.get("result") is None


def test_order_read_scope_failure_prevents_any_workflow_or_business_read(tmp_path, monkeypatch):
    from aiops_diagnostics.identity.caller_auth import CallerAuthError

    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, kb = wire(env, monkeypatch, tmp_path)
        resolver = env["app"].state.gateway.caller_resolver
        original = resolver.resolve

        def resolve(token, *, required_scope, **kwargs):
            if required_scope == "aiops:orders:read":
                raise CallerAuthError("expired", code="caller_auth.invalid")
            return original(token, required_scope=required_scope, **kwargs)

        monkeypatch.setattr(resolver, "resolve", resolve)
        result = ask(env)
        assert result.status_code == 401
        assert Client.calls == [] and env["upstream"].calls == 0 and not kb.calls


def test_worker_rechecks_expiry_after_final_authorization(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime, _ = wire(env, monkeypatch, tmp_path)

        def after():
            def expire():
                with sqlite3.connect(env["db"]) as con:
                    con.execute("UPDATE chat_dify_runs SET expires_at='2000-01-01T00:00:00+00:00'")

            env["orders"].mutations_at[env["orders"].allow_count + 1] = expire

        Flow.after = after
        first = ask(env).json()
        result = done(env, first["qa_id"]).json()
        assert result["status"] == "failed" and result.get("result") is None
        assert runtime.dify_run_store.snapshot(runtime.dify_run_store.by_qa(first["qa_id"]).run_id) is None
        assert env["orders"].mutations
