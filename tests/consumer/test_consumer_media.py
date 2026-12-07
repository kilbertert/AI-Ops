"""WF01 动态文档素材用原媒体端点真正交付，随 QA/绑定撤销与失效（v6 Agent）。"""

import json
import sqlite3

import pytest
from execution.test_app_runtime_dify_entry import dify_chat

from aiops_diagnostics.consumer.consumer_knowledge import load_content
from consumer.test_consumer_chat_service import done
from consumer.test_consumer_knowledge_flow import ask, setup, wire

PNG = b"\x89PNG\r\n\x1a\n" + b"test-image"
VIDEO = b"0000ftypisom" + b"test-video"


def prepare(env, monkeypatch, tmp_path):
    runtime, kb, path = setup(env, monkeypatch, tmp_path)
    kb.fetches = []
    kb.after_fetch = None

    def search(ids, query, top_k):
        kb.calls.append((ids, query, top_k))
        return [
            {
                "knowledge_base_id": "kb-own",
                "doc_id": "img-doc",
                "chunk_id": "chunk-1",
                "docnm_kwd": "操作指引.md",
                "content": "按设备提示启动。",
                "score": 0.95,
                "image_id": "img-1",
                "mime_type": "image/png",
            },
            {
                "knowledge_base_id": "kb-own",
                "doc_id": "video-doc",
                "chunk_id": "chunk-2",
                "docnm_kwd": "操作视频.mp4",
                "content": "操作演示。",
                "score": 0.9,
                "mime_type": "video/mp4",
            },
        ]

    def fetch(grant, **kwargs):
        kb.fetches.append((grant.knowledge_base_id, grant.document_id, grant.backend_id))
        if kb.after_fetch:
            kb.after_fetch()
        return PNG if grant.kind == "image" else VIDEO

    kb.search = search
    kb.fetch_media = fetch
    wire(env, monkeypatch)
    return runtime, kb, path


def test_approved_media_is_fetchable_and_ranges_work(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, kb, _ = prepare(env, monkeypatch, tmp_path)
        qa = ask(env).json()["qa_id"]
        result = done(env, qa).json()
        assert result["status"] == "completed", result
        media = [b["media"] for b in result["result"]["blocks"] if b["kind"] in {"image", "video"}]
        assert len(media) == 2
        image = env["client"].get(media[0]["url"])
        assert image.status_code == 200 and image.content == PNG
        assert image.headers["content-type"] == "image/png"
        video = env["client"].get(media[1]["url"], headers={"Range": "bytes=0-3"})
        assert video.status_code == 206 and video.content == VIDEO[:4]
        assert "no-store" in video.headers["cache-control"]
        from dataclasses import asdict

        signer = env["app"].state.gateway.runtime.media_signer
        grant = signer.verify_signed(media[0]["url"].rsplit("/", 1)[1])
        other = {k: v for k, v in asdict(grant).items() if k not in {"expires_at", "resource_id"}}
        other["tenant_id"] = "OTHER"
        denied = env["client"].get(signer.issue(**other).url)
        assert denied.status_code == 403 and not denied.content
        forged = env["client"].get(media[0]["url"] + "f")
        assert forged.status_code == 403 and len(kb.fetches) == 2


@pytest.mark.parametrize(
    "change", ["expiry", "content", "disabled", "during_fetch", "invalidate_url_during_fetch"]
)
def test_media_is_refused_when_answer_is_no_longer_deliverable(tmp_path, monkeypatch, change):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, kb, _ = prepare(env, monkeypatch, tmp_path)
        qa = ask(env).json()["qa_id"]
        blocks = done(env, qa).json()["result"]["blocks"]
        url = next(b["media"]["url"] for b in blocks if b["kind"] == "image")

        def change_content():
            cfg = json.loads(env["bindings"].read_text())
            cfg["bindings"][0]["agent_spec"]["system_prompt"] += " revised"
            env["bindings"].write_text(json.dumps(cfg))

        if change == "expiry":
            with sqlite3.connect(env["db"]) as con:
                con.execute("UPDATE agent_runs SET expires_at='2000-01-01T00:00:00+00:00'")
        elif change == "content":
            change_content()
        elif change == "disabled":
            env["settings"].consumer_chatflow_enabled = False
        elif change == "invalidate_url_during_fetch":
            kb.after_fetch = lambda: env["app"].state.gateway.runtime.media_signer.invalidate(url)
        else:
            kb.after_fetch = change_content
        response = env["client"].get(url)
        assert response.status_code == 403 and response.content == b""
        assert len(kb.fetches) == int(change in {"during_fetch", "invalidate_url_during_fetch"})


def test_draft_unknown_or_unsafe_media_is_not_accepted(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, _, path = prepare(env, monkeypatch, tmp_path)
        base = {
            "schema": "aiops-consumer-reviewed/1",
            "state": "published",
            "tenant_id": "TENANT-A",
            "environment": "env-a",
            "entries": {
                "KB-C-007": {
                    "state": "approved",
                    "answers": {"zh": "ok", "en": "ok"},
                    "media_ids": ["IMG-001"],
                }
            },
            "media": {
                "IMG-001": {
                    "state": "approved",
                    "kind": "image",
                    "mime_type": "image/png",
                    "knowledge_base_id": "kb-own",
                    "document_id": "img-doc",
                    "backend_id": "img-1",
                    "title": "操作图",
                }
            },
        }
        for field, value in [("state", "draft"), ("mime_type", "text/html"), ("backend_id", "")]:
            doc = json.loads(json.dumps(base))
            doc["media"]["IMG-001"][field] = value
            path.write_text(json.dumps(doc))
            with pytest.raises(ValueError):
                load_content(str(path), tenant="TENANT-A", environment="env-a")


def test_foreign_library_media_is_not_signed(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, kb, _ = prepare(env, monkeypatch, tmp_path)

        def foreign_search(ids, query, top_k):
            return [
                {
                    "knowledge_base_id": "kb-foreign",
                    "doc_id": "img-doc",
                    "chunk_id": "chunk-1",
                    "docnm_kwd": "他库.md",
                    "content": "外部内容",
                    "score": 0.9,
                    "image_id": "img-1",
                    "mime_type": "image/png",
                }
            ]

        kb.search = foreign_search
        result = done(env, ask(env).json()["qa_id"]).json()["result"]
        assert [b["kind"] for b in result["blocks"]] == ["text"]


def test_deleted_run_refuses_signed_media_fail_closed(tmp_path, monkeypatch):
    with dify_chat(tmp_path, monkeypatch, stub_base="http://127.0.0.1:1") as env:
        _, kb, _ = prepare(env, monkeypatch, tmp_path)
        qa = ask(env).json()["qa_id"]
        result = done(env, qa).json()["result"]
        media = [b for b in result["blocks"] if b["kind"] in {"image", "video"}]
        assert media
        with sqlite3.connect(env["db"]) as con:
            con.execute("DELETE FROM agent_runs")
        response = env["client"].get(media[0]["media"]["url"])
        assert response.status_code == 403 and not kb.fetches
