"""知识回调与答案必须同一轮，安全指导与取数凭据按 v6 Agent 合同执行。"""

import json
import uuid
from threading import Event

import pytest
from execution.test_app_runtime_dify_entry import HEADERS, dify_chat

from aiops_diagnostics.consumer.consumer_agent import final_answer
from aiops_diagnostics.dify.dify_chatflow import ChatflowReply
from aiops_diagnostics.execution.chat_data_grant import DataGrantStore
from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable
from aiops_diagnostics.knowledge.knowledge_retrieval import KnowledgeSearchUnavailable, MediaResourceSigner
from consumer.test_consumer_chat_service import Client, configure, done


class Knowledge:
    def __init__(self):
        self.calls = []
        self.fail = False
        self.empty = False
        self.after = None

    def for_tenant(self, tenant):
        assert tenant == "TENANT-A"
        return self

    def list_knowledge_bases(self):
        return [{"knowledge_base_id": "kb-own", "name": "对客知识"}]

    def search(self, ids, query, top_k):
        self.calls.append((ids, query, top_k))
        if self.after:
            self.after()
        if self.fail:
            raise KnowledgeSearchUnavailable("unavailable")
        if self.empty:
            return []
        return [
            {
                "kb_id": "kb-own",
                "doc_id": "doc-1",
                "chunk_id": "chunk-1",
                "docnm_kwd": "KB-C-007.md",
                "content_with_weight": "# KB-C-007\n按设备提示启动。",
                "score": 0.9,
            }
        ]


def setup(env, monkeypatch, tmp_path):
    configure(env, monkeypatch)
    body = {
        "schema": "aiops-consumer-live/1",
        "state": "published",
        "tenant_id": "TENANT-A",
        "environment": "env-a",
        "entries": {},
        "support": {"zh": {"label": "官方客服", "url": "https://support.example.test/"}},
    }
    path = tmp_path / "reviewed.json"
    path.write_text(json.dumps(body))
    path.chmod(0o600)
    d = json.loads(env["bindings"].read_text())
    d["bindings"][0].update(content_file=str(path), knowledge_base_ids=["kb-own"])
    from execution.test_scoped_agent_runner import _consumer_spec

    spec = _consumer_spec(
        tenant_id="TENANT-A", environment="env-a", kb_ids=("kb-own",), live_status=False, live_billing=False
    ).to_dict()
    spec["content_snapshot"] = body
    d["bindings"][0]["agent_spec"] = spec
    env["bindings"].write_text(json.dumps(d))
    runtime = env["app"].state.gateway.runtime
    kb = Knowledge()
    runtime.kb_search_client = kb
    runtime.media_signer = MediaResourceSigner("s" * 32)
    # 必须显式授予对客知识库分发授权（tests/consumer/test_consumer_knowledge_grants.py 覆盖内部库拒访）。
    from aiops_diagnostics.consumer.knowledge_access import KnowledgeGrants

    settings = env["app"].state.gateway.settings
    KnowledgeGrants(settings.database_file).grant(
        "TENANT-A", settings.execution_environment, "kb-own", "fixture"
    )
    return runtime, kb, path


class Workflow(Client):
    token = ""
    result = None
    extra = {}
    after = None
    env = None
    reply_text = "按设备提示启动。"

    def run(self, **kwargs):
        self.calls.append(kwargs)
        ids = [str(uuid.uuid4()) for _ in range(4)]
        kwargs["on_started"](*ids)
        Workflow.token = kwargs["inputs"]["data_grant"]
        r = self.env["client"].post(
            "/v1/internal/consumer-data/agent",
            headers={"Authorization": "Bearer " + self.token},
            json={
                "resource": "knowledge",
                "query": kwargs["query"],
                "knowledge_base_ids": ["kb-own"],
            },
        )
        if r.status_code == 200:
            self.result = r.json()
        else:
            self.result = {"status": "error", "http_status": r.status_code}
        if Workflow.after:
            Workflow.after()
        text = self.reply_text if self.result.get("status") == "found" else "暂无适用资料。"
        return ChatflowReply(*ids, text, {})


def ask(env):
    return env["client"].post("/v1/assistant/questions", headers=HEADERS, json={"question": "怎么开始充电？"})


def wire(env, monkeypatch):
    from aiops_diagnostics.common.model_request import ModelTurnResult, ToolCall

    env["native_contexts"] = []

    def model_step(*, messages, **kwargs):
        last = messages[-1]
        if last["role"] == "user":
            env["native_contexts"].append(json.loads(last["content"].splitlines()[-1].split("：", 1)[1]))
            q = last["content"].splitlines()[0].split("：", 1)[-1]
            return ModelTurnResult(
                content="",
                tool_calls=(ToolCall("kb", "knowledge", json.dumps({"query": q})),),
                finish_reason="tool_calls",
            )
        result = json.loads(last["content"])
        text = Workflow.reply_text if result.get("status") == "found" else "暂无适用资料。"
        if Workflow.after:
            Workflow.after()
        return ModelTurnResult(content=text, finish_reason="stop")

    env["app"].state.gateway.runtime._native_model_step = model_step
    Workflow.env = env
    Workflow.after = None
    Workflow.extra = {}
    Workflow.token = ""
    Workflow.reply_text = "按设备提示启动。"
    monkeypatch.setattr("aiops_diagnostics.consumer.consumer_chat_service.DifyChatflowClient", Workflow)


def test_workflow_retrieves_once_and_returns_only_the_approved_answer(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime, kb, _ = setup(env, monkeypatch, tmp_path)
        wire(env, monkeypatch)
        post = ask(env)
        assert post.status_code == 202, post.text
        result = done(env, post.json()["qa_id"])
        assert result.status_code == 200, result.text
        assert result.json()["status"] == "completed", result.text
        assert result.json()["result"]["blocks"][0]["text"] == "按设备提示启动。"
        assert len(kb.calls) == 1 and kb.calls[0][0] == ("kb-own",)
        assert runtime.dify_run_store.by_qa(post.json()["qa_id"]) is None
        assert runtime.agent_run_store.by_qa(post.json()["qa_id"]).state == "succeeded"
        for path in ("/v1/internal/consumer-data/agent", "/v1/internal/consumer-knowledge"):
            response = env["client"].post(
                path,
                headers={"Authorization": "Bearer " + Workflow.token},
                json={"resource": "knowledge", "query": "test", "knowledge_base_ids": ["kb-own"]},
            )
            assert response.status_code == 401


@pytest.mark.parametrize("mode", ["empty", "fail"])
def test_missing_knowledge_and_unavailable_knowledge_are_distinct(tmp_path, monkeypatch, mode):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, kb, _ = setup(env, monkeypatch, tmp_path)
        wire(env, monkeypatch)
        setattr(kb, mode, True)
        result = done(env, ask(env).json()["qa_id"]).json()["result"]
        assert result["retrieval_status"] == ("unavailable" if mode == "fail" else "not_found")


def test_read_cancelled_inside_search_is_not_released(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime, kb, _ = setup(env, monkeypatch, tmp_path)
        wire(env, monkeypatch)
        finished = Event()

        def cancel():
            from execution.test_app_runtime_node_entry import _Resolver

            qa_id = next(iter(runtime._qa_registrations))
            runtime.cancel_assistant_qa(
                _Resolver().resolve("token-a", required_scope="aiops:orders:read"), qa_id
            )
            finished.set()

        kb.after = cancel
        qa = ask(env).json()["qa_id"]
        assert finished.wait(5) and done(env, qa).json()["status"] == "cancelled"
        run = runtime.agent_run_store.by_qa(qa)
        assert run.state == "revoked" and not run.snapshot


def test_content_change_after_retrieval_refuses_answer(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, kb, path = setup(env, monkeypatch, tmp_path)
        wire(env, monkeypatch)

        def change():
            cfg = json.loads(env["bindings"].read_text())
            cfg["bindings"][0]["agent_spec"]["system_prompt"] += " changed"
            env["bindings"].write_text(json.dumps(cfg))

        kb.after = change
        result = done(env, ask(env).json()["qa_id"]).json()
        assert result["status"] == "failed" and result.get("result") is None


def test_safety_overrides_model_text_and_support_tool_provides_official_link(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, kb, _ = setup(env, monkeypatch, tmp_path)

        from aiops_diagnostics.common.model_request import ModelTurnResult, ToolCall

        def step(*, messages, **kwargs):
            last = messages[-1]
            if last["role"] == "user" and "人工" in last["content"]:
                return ModelTurnResult(
                    content="", tool_calls=(ToolCall("s", "support", "{}"),), finish_reason="tool_calls"
                )
            return ModelTurnResult(
                content="请核对客服入口。" if last["role"] == "tool" else "正常操作即可。",
                finish_reason="stop",
            )

        env["app"].state.gateway.runtime._native_model_step = step
        danger = env["client"].post(
            "/v1/assistant/questions", headers=HEADERS, json={"question": "充电桩冒烟了"}
        )
        assert danger.status_code == 202, danger.text
        danger_result = done(env, danger.json()["qa_id"]).json()["result"]["blocks"][0]["text"]
        assert "远离设备" in danger_result and "正常操作" not in danger_result

        human = env["client"].post(
            "/v1/assistant/questions", headers=HEADERS, json={"question": "我要转人工客服"}
        )
        assert human.status_code == 202, human.text
        human_blocks = "\n".join(
            b["text"] for b in done(env, human.json()["qa_id"]).json()["result"]["blocks"]
        )
        assert "https://support.example.test/" in human_blocks
        assert "已转接" not in human_blocks
        assert not kb.calls


def test_unverified_links_and_incomplete_tools_are_rejected():
    for raw, context in [
        ("请点击 https://invented.example.test/refund", {"calls": []}),
        ("已为您查询", {"calls": [{"tool": "knowledge", "result": None}]}),
        ("", {"calls": []}),
    ]:
        with pytest.raises(ChatRunUnavailable):
            final_answer(raw, context, language="zh")


def test_other_grant_kind_cannot_read_knowledge_and_no_grant_is_rejected(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime, kb, _ = setup(env, monkeypatch, tmp_path)
        token, _ = DataGrantStore(runtime.store.path).issue(
            scope_fingerprint="fake",
            order_no="ORDER-OTHER",
            environment="env-a",
            tenant_id="TENANT-A",
            qa_id="qa_other",
            workflow_id="11111111-2222-3333-4444-555555555555",
        )
        for path in ("/v1/internal/consumer-knowledge", "/v1/internal/consumer-data/agent"):
            assert env["client"].post(path).status_code == 401
            response = env["client"].post(
                path,
                headers={"Authorization": "Bearer " + token},
                json={"resource": "knowledge", "query": "test", "knowledge_base_ids": ["kb-own"]},
            )
            assert response.status_code == 403 and kb.calls == []


def test_invalid_spec_refuses_normal_qa_before_any_knowledge_read(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, kb, _ = setup(env, monkeypatch, tmp_path)
        cfg = json.loads(env["bindings"].read_text())
        cfg["bindings"][0]["agent_spec"]["entry"] = "operator"
        env["bindings"].write_text(json.dumps(cfg))
        assert ask(env).status_code == 503 and not kb.calls


def test_same_path_changed_content_invalidates_completed_qa(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, _, path = setup(env, monkeypatch, tmp_path)
        wire(env, monkeypatch)
        qa = ask(env).json()["qa_id"]
        assert done(env, qa).json()["status"] == "completed"
        cfg = json.loads(env["bindings"].read_text())
        cfg["bindings"][0]["agent_spec"]["system_prompt"] += " changed"
        env["bindings"].write_text(json.dumps(cfg))
        assert done(env, qa).status_code == 410


def test_native_answer_never_creates_a_callback_grant(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        runtime, _, _ = setup(env, monkeypatch, tmp_path)
        wire(env, monkeypatch)
        qa = ask(env).json()["qa_id"]
        assert done(env, qa).json()["status"] == "completed"
        with runtime.store._connection() as db:
            assert db.execute("SELECT COUNT(*) FROM chat_data_grants WHERE qa_id=?", (qa,)).fetchone()[0] == 0
