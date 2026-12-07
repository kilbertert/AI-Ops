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
    from execution.test_app_runtime_node_entry import _orders_source

    from aiops_diagnostics.common.model_request import ModelTurnResult, ToolCall
    from aiops_diagnostics.publication.agent_spec import default_consumer_tools

    monkeypatch.setattr("aiops_diagnostics.gateway.native_agent_runtime.scoped_mysql_source", _orders_source)
    spec = doc["bindings"][0]["agent_spec"]
    spec["live_order_status"] = True
    spec["allowed_tools"] = list(default_consumer_tools(live_order_status=True, live_billing_record=False))

    env["native_contexts"] = []

    def step(*, messages, **kwargs):
        last = messages[-1]
        if last["role"] == "user":
            q = last["content"].splitlines()[0].split("：", 1)[-1]
            ctx = json.loads(last["content"].splitlines()[-1].split("：", 1)[1])
            env["native_contexts"].append(ctx)
            from aiops_diagnostics.identity.order_identity import extract_order_identifier

            order = ctx.get("selected_order") or extract_order_identifier(q) or ""
            if order:
                name, args = ("billing" if "退款" in q else "status"), {"order_no": order}
            elif any(w in q for w in ("订单", "order")):
                name, args = "orders", {}
            else:
                name, args = "knowledge", {"query": q}
            return ModelTurnResult(
                content="",
                tool_calls=(ToolCall("first", name, json.dumps(args)),),
                finish_reason="tool_calls",
            )
        result = json.loads(last["content"])
        if result.get("latest_order_no"):
            return ModelTurnResult(
                content="",
                tool_calls=(
                    ToolCall(
                        "next",
                        "billing"
                        if any("退款" in m["content"] for m in messages if m["role"] == "user")
                        else "status",
                        json.dumps({"order_no": result["latest_order_no"]}),
                    ),
                ),
                finish_reason="tool_calls",
            )
        snapshot = result.get("snapshot")
        language = (
            next(m["content"] for m in messages if m["role"] == "user")
            .split("回答语言：")[-1]
            .splitlines()[0]
        )
        if Flow.after:
            Flow.after()
        text = live_answer(snapshot, language)["blocks"][0]["text"] if snapshot else "按设备提示启动。"
        return ModelTurnResult(content=text, finish_reason="stop")

    runtime._native_model_step = step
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
        assert env["native_contexts"][-1]["historical_results_are_not_current"]
        after = ask(env, "怎么查看费用？", first["conversation_id"])
        assert after.status_code == 202
        assert done(env, after.json()["qa_id"]).json()["status"] == "completed"
        assert env["native_contexts"][-1]["historical_results_are_not_current"]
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
        import aiops_diagnostics.gateway.native_agent_runtime as api

        original = api._default_consumer_read_snapshot

        def read(settings, caller, order, kind):
            result = original(settings, caller, order, kind)
            if mode == "revoke":
                env["orders"].ownership[order] = "USER-B"
            elif mode == "binding":
                doc = json.loads(env["bindings"].read_text())
                doc["bindings"][0]["agent_version_no"] += 1
                env["bindings"].write_text(json.dumps(doc))
            else:
                with sqlite3.connect(env["db"]) as con:
                    if mode == "cancel":
                        con.execute("UPDATE agent_runs SET state='revoked'")
                    else:
                        con.execute("UPDATE agent_runs SET expires_at='2000-01-01T00:00:00+00:00'")
            return result

        monkeypatch.setattr(api, "_default_consumer_read_snapshot", read)
        first = ask(env).json()
        final = done(env, first["qa_id"]).json()
        assert final["status"] == "failed" and final.get("result") is None
        run = runtime.agent_run_store.by_qa(first["qa_id"])
        assert not run.snapshot
        assert env["upstream"].calls == 1 and not kb.calls


def test_worker_cannot_deliver_after_authorization_is_lost(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, _ = wire(env, monkeypatch, tmp_path)
        Flow.after = lambda: env["orders"].ownership.clear()
        first = ask(env).json()
        final = done(env, first["qa_id"]).json()
        assert final["status"] == "failed" and final["error"]["code"] in {
            "ORDER_NOT_VISIBLE",
            "ORDER_NOT_FOUND",
        }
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
                    con.execute("UPDATE agent_runs SET expires_at='2000-01-01T00:00:00+00:00'")

            env["orders"].mutations_at[env["orders"].allow_count + 1] = expire

        Flow.after = after
        first = ask(env).json()
        result = done(env, first["qa_id"]).json()
        assert result["status"] == "failed" and result.get("result") is None
        assert not runtime.agent_run_store.by_qa(first["qa_id"]).snapshot
        assert env["orders"].mutations
