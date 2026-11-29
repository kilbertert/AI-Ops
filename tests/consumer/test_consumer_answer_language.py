"""非中文语种不得直接泄露中文正文，同时保留被引用中文资料标题。"""

import json
import runpy
from pathlib import Path

import pytest
import yaml

from aiops_diagnostics.common.answer_language import AnswerSurface, answer_chinese_leak
from aiops_diagnostics.consumer.consumer_documents import answer_selection
from aiops_diagnostics.consumer.consumer_knowledge import notice
from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable


def test_chinese_notice_is_not_delivered_as_mongolian():
    with pytest.raises(ChatRunUnavailable, match="notice language differs"):
        notice("clarify", "请按设备提示启动。", "mn", {})


def test_live_prompt_names_languages_and_repeats_preference_after_context():
    module = runpy.run_path("tools/content/upgrade_consumer_flow.py")
    source = yaml.safe_load(Path("deploy/dify-chat/consumer-service.dsl.yml").read_text())
    source = module["select_knowledge"](source, ["a" * 32], "trendpower/consumer_knowledge:0.0.1@" + "a" * 64)
    nodes = {
        n["id"]: n["data"]
        for n in module["live_documents"](source, replace_system=True)["workflow"]["graph"]["nodes"]
    }
    prompt = "\n".join(p["text"] for p in nodes["answer"]["prompt_template"] if p["role"] == "system")
    assert "mn=Mongolian" in prompt and "th=Thai" in prompt and "km=Khmer" in prompt
    assert "{{#start.language#}}" in nodes["answer"]["memory"]["query_prompt_template"]


@pytest.mark.parametrize(
    "language,text",
    [
        ("mn", "Цэнэглэгчийн зааврыг дагана уу."),
        ("th", "โปรดทำตามคำแนะนำของเครื่องชาร์จ"),
        ("km", "សូមធ្វើតាមការណែនាំរបស់ឆ្នាំងសាក"),
    ],
)
def test_translated_answer_keeps_original_chinese_reference_name(language, text):
    context = {
        "mode": "documents",
        "status": "found",
        "sources": [
            {
                "reference_id": "source-1",
                "retrieved_reference_id": "ref",
                "title": "充电操作.md",
                "content": "操作",
            }
        ],
    }
    _, result = answer_selection(
        json.dumps({"kind": "knowledge", "answer": text, "reference_ids": ["source-1"]}),
        context,
    )
    surface = AnswerSurface.from_public_blocks(result["blocks"], retrieved_titles=["充电操作.md"])
    assert not answer_chinese_leak(surface, language)
    assert result["blocks"][0]["text"] == text
    assert result["blocks"][1]["title"] == "充电操作.md"


def test_only_cited_resource_name_is_exempt_on_reference_blocks():
    context = {
        "mode": "documents",
        "status": "found",
        "sources": [
            {
                "reference_id": "source-1",
                "retrieved_reference_id": "ref",
                "title": "充电操作.md",
                "content": "操作",
            },
            {
                "reference_id": "source-2",
                "retrieved_reference_id": "ref2",
                "title": "退款说明.md",
                "content": "退款",
            },
        ],
    }
    translated = "Цэнэглэгчийн зааврыг дагана уу."
    raw = {"kind": "knowledge", "answer": translated, "reference_ids": ["source-1"]}
    _, result = answer_selection(json.dumps(raw), context)
    surface = AnswerSurface.from_public_blocks(result["blocks"], retrieved_titles=["充电操作.md"])
    assert not answer_chinese_leak(surface, "mn")
    # 未被检索/引用的中文资源名或正文里的中文片段必须被检出。
    unretrieved_surface = AnswerSurface.from_public_blocks(result["blocks"], retrieved_titles=["退款说明.md"])
    assert answer_chinese_leak(unretrieved_surface, "mn")
    for bad in (
        translated + " 未引用的中文。",
        "Дэлгэрэнгүйг 退款说明.md файлаас үзнэ үү.",
        "充电操作.md",
        "《充电操作.md》",
    ):
        _, bad_result = answer_selection(json.dumps({**raw, "answer": bad}), context)
        bad_surface = AnswerSurface.from_public_blocks(bad_result["blocks"], retrieved_titles=["充电操作.md"])
        assert answer_chinese_leak(bad_surface, "mn"), bad
