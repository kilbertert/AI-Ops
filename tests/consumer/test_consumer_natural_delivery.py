"""用户恢复自然语言交付：正文、引用和原入口一致，授权与敏感信息校验不退回。"""

import pytest

from aiops_diagnostics.consumer.consumer_agent import final_answer
from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable


def test_natural_summary_is_delivered_with_sources_instead_of_raw_excerpts():
    source = {
        "retrieved_reference_id": "r1",
        "title": "操作指南",
        "content": "先打开App，再检查状态。",
        "media": [],
    }
    context = {"calls": [{"tool": "knowledge", "result": {"status": "found", "sources": [source]}}]}
    answer = final_answer("请先打开App查看订单状态，再告诉我当前提示。", context)
    assert answer["blocks"][0]["text"] == "请先打开App查看订单状态，再告诉我当前提示。"
    assert any(b.get("reference_id") == "r1" for b in answer["blocks"])
    assert "原文摘录" not in answer["blocks"][0]["text"]


@pytest.mark.parametrize("raw", ["", " " * 3, "x" * 8001, None])
def test_natural_answer_still_requires_a_valid_bounded_body(raw):
    with pytest.raises(ChatRunUnavailable, match="有效正文"):
        final_answer(raw, {})


def test_pending_tools_and_unverified_links_still_refuse_delivery():
    with pytest.raises(ChatRunUnavailable, match="工具记录尚未完成"):
        final_answer("正在查", {"calls": [{"tool": "billing", "result": None}]})
    with pytest.raises(ChatRunUnavailable, match="link was not"):
        final_answer("点击 https://unverified.example.com 支付", {"calls": []})


def test_preview_keeps_complete_natural_answer():
    import json
    from types import SimpleNamespace

    from dify_console_bridge import bridge, self_service_bridge

    text = "来源记录说明\n" * 700 + "订单费用记录4.62，支付金额记录4.71。"
    assert len(text) > 4000
    expected = {
        "trial_id": "tr_" + "a" * 32,
        "status": "completed",
        "result": {"report": {"callback_version": 6, "summary": text}},
    }
    sent: list[tuple[int, dict]] = []
    app_id = "11111111-2222-4333-8444-555555555555"
    orig_request = bridge._request
    orig_verify = self_service_bridge._verify_browser_session
    try:
        self_service_bridge._verify_browser_session = lambda _h: SimpleNamespace(
            access_token="sess", dify_headers=lambda: {}
        )
        bridge._request = lambda *a, **kw: (200, expected)
        handler = SimpleNamespace(
            settings=SimpleNamespace(
                login_proxy_url="http://login.local",
                gateway_base_url="http://gw.local",
                publish_key="pub",
                trial_key="tri",
            ),
            _verified_login_identity={"allowed": True, "business_admitted": True},
            _read_bounded_json=lambda _lim, _keys: {
                "action": "trial-result",
                "app_id": app_id,
                "trial_id": expected["trial_id"],
            },
            _json=lambda status, body: sent.append((status, body)),
        )
        self_service_bridge.handle(handler)
    finally:
        bridge._request = orig_request
        self_service_bridge._verify_browser_session = orig_verify
    assert len(sent) == 1
    assert sent[0][0] == 200
    assert json.loads(json.dumps(sent[0][1]))["result"]["report"]["summary"] == text


def test_existing_danger_guidance_and_official_contact_remain_available():
    assert "远离设备" in str(final_answer("正常充电", {}, question="充电枪冒烟了"))
    routes = {
        "zh": {"label": "官方客服", "url": "tel:+8612345678901"},
        "en": {"label": "Support", "url": "tel:+441234567890"},
    }
    context = {"calls": [{"tool": "support", "result": {"status": "found", "support": routes}}]}
    result = final_answer("请联系官方客服，我没有代为转接。", context, language="zh")
    assert "tel:+8612345678901" in result["blocks"][-1]["text"]
    assert "+441234567890" not in str(result)


@pytest.mark.parametrize("status", ["unavailable", "limited", "refused"])
def test_natural_answer_keeps_knowledge_outage_distinct_from_empty_search(status):
    ctx = {"calls": [{"tool": "knowledge", "result": {"status": status}}]}
    answer = final_answer("资料暂时不可用，请稍后再试。", ctx)
    assert answer["retrieval_status"] == "unavailable"
    source = {"retrieved_reference_id": "r1", "title": "指南", "content": "查看订单。", "media": []}
    ctx["calls"].append({"tool": "knowledge", "result": {"status": "found", "sources": [source]}})
    assert final_answer("本次查到一份指南。", ctx)["retrieval_status"] == "found"


@pytest.mark.parametrize("url", ["https://help.example.com/contact", "https://help.example.com/contact(en)"])
def test_official_support_https_url_is_allowed_but_invented_url_is_not(url):
    ctx = {
        "calls": [
            {
                "tool": "support",
                "result": {
                    "status": "found",
                    "support": {"zh": {"label": "官方客服", "url": url}},
                },
            }
        ]
    }
    result = final_answer("请使用官方入口 " + url, ctx)
    assert url in result["blocks"][0]["text"]
    assert not any(block.get("kind") == "reference" for block in result["blocks"])
    with pytest.raises(ChatRunUnavailable):
        final_answer("请使用 https://other.example.com/contact", ctx)
