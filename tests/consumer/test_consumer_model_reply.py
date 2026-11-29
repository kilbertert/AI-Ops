"""编排页的提示词可以写正文：`reply` 字段的接受、校验与回读。

产品诉求：**在 Dify 编排页改提示词就能调整客户端的说话方式**。此前做不到，因为
`answer` 节点按 `{kind, faq_id}` 严格解析，模型写的字只用于分类，正文由代码按快照渲染。

取舍见 ADR-0187；契约见 `docs/acceptance/consumer-model-reply/acceptance.feature`。
"""

from __future__ import annotations

import json

import pytest

from aiops_diagnostics.consumer.consumer_facts import MAX_REPLY_CHARS, validate_reply
from aiops_diagnostics.execution.chat_execution import ChatRunUnavailable

SNAPSHOT = {
    "order_no": "2107546575906942977",
    "source": "cpms.orderDetail",
    "observed_at": "2026-10-30T09:08:26+00:00",
    "order_amount": "2.4",
    "recorded_payment_amount": "2.40",
    "recorded_refund_amount": "0",
    "refund_status": "0",
    "status_code": "1",
    "status_role": "finished",
}

GOOD = "这单账单合计 2.4，账上记的付款 2.40，没有退款（已退 0）。订单号 2107546575906942977。"


def test_a_reply_that_carries_the_evidence_is_accepted():
    assert validate_reply(GOOD, SNAPSHOT, language="zh") == GOOD


@pytest.mark.parametrize(
    "text,reason",
    [
        # 漏一个金额：读者会以为那项不存在。
        ("这单合计 2.4，付款 2.40。订单号 2107546575906942977。", "recorded_refund_amount"),
        # 编一个金额：即使该有的都在，多出来的数也是编的。
        # 这里的理由从 `not in the evidence` 换成了标签绑定 —— 数字 2.5 挂在「合计」上，
        # 而快照的合计是 2.4。这是**更具体**的判据，不是更松的判据：旧判据只能说出
        # 「这个数没出处」，新判据能说出「你把哪个值说成了什么」。
        (
            "这单合计 2.5，账上记的付款 2.40，已退 0。订单号 2107546575906942977。",
            "CHATFLOW_ANSWER_INVALID",
        ),
        # 数据里没有的时长。
        ("约 47 分钟充满，合计 2.4 / 2.40 / 0。订单号 2107546575906942977。", "not in the evidence"),
        # 内部标识。
        ("合计 2.4 / 2.40 / 0，来源 cpms.orderDetail，订单号 2107546575906942977。", "internal identifiers"),
        ("合计 2.4 / 2.40 / 0，status_code=1。订单号 2107546575906942977。", "internal identifiers"),
        # 缺订单号：读者无法核对是哪一单。
        ("合计 2.4 / 2.40 / 0，没有退款。", "order number"),
        ("   ", "empty"),
        (None, "empty"),
    ],
)
def test_replies_that_break_the_evidence_are_refused(text, reason):
    with pytest.raises(ChatRunUnavailable) as excinfo:
        validate_reply(text, SNAPSHOT, language="zh")
    if reason.startswith("CHATFLOW_"):
        assert excinfo.value.code == reason
    else:
        assert reason in str(excinfo.value)


def test_overlong_reply_is_refused():
    text = GOOD + "补" * MAX_REPLY_CHARS
    with pytest.raises(ChatRunUnavailable) as excinfo:
        validate_reply(text, SNAPSHOT, language="zh")
    assert "too long" in str(excinfo.value)


def test_small_counts_are_allowed_but_money_is_not():
    """「第 2 条」「3 步」这类计数不构成对金额的断言；金额必须逐字来自快照。"""
    assert validate_reply(
        "这单合计 2.4，付款 2.40，已退 0，共 3 项。订单号 2107546575906942977。",
        SNAPSHOT,
        language="zh",
    )
    with pytest.raises(ChatRunUnavailable):
        validate_reply(
            "这单合计 2.4，付款 2.40，已退 0，另有 47 元优惠。订单号 2107546575906942977。",
            SNAPSHOT,
            language="zh",
        )


# ── documents 契约（线上应用那一版）：realtime 分支同样可以写 reply ──────────


def test_documents_contract_accepts_a_realtime_reply():
    from aiops_diagnostics.consumer.consumer_documents import answer_selection

    raw = json.dumps({"kind": "realtime", "answer": "", "reference_ids": [], "reply": GOOD})
    kind, answer = answer_selection(raw, {"status": "live", "live_snapshot": SNAPSHOT})
    assert kind == "realtime"
    assert answer["blocks"][0]["text"] == GOOD


def test_documents_contract_still_refuses_reply_on_other_kinds():
    """`knowledge` 与 `unavailable` 仍然不许带 reply。

    clarify/not_found/human 在 2026-10-30 的复核后改为**允许**（它们本来就没有证据可引，
    判据换成"一个数字都不许出现"）；这里保留的是另外两类 —— 知识正文必须来自被引用资料，
    服务故障的文案必须来自系统。
    """
    from aiops_diagnostics.consumer.consumer_documents import answer_selection

    for kind in ("knowledge", "unavailable"):
        raw = json.dumps({"kind": kind, "answer": "", "reference_ids": [], "reply": "随便说"})
        with pytest.raises(ChatRunUnavailable):
            answer_selection(raw, {"status": "live", "live_snapshot": SNAPSHOT})


def test_documents_contract_without_reply_still_renders_deterministically():
    from aiops_diagnostics.consumer.consumer_documents import answer_selection

    raw = json.dumps({"kind": "realtime", "answer": "", "reference_ids": []})
    kind, answer = answer_selection(raw, {"status": "live", "live_snapshot": SNAPSHOT})
    assert kind == "realtime" and answer is None


@pytest.mark.parametrize("observed", ["2026-10-31T01:47:12+00:00", "2026-10-31T01:12:47+00:00"])
def test_observation_time_cannot_authorize_an_invented_amount(observed):
    evidence = {"order_no": "ORDER-A-1", "observed_at": observed, "status_code": "1"}
    with pytest.raises(ChatRunUnavailable, match="not in the evidence"):
        validate_reply("这单多收了 47 元。订单号 ORDER-A-1。", evidence, language="zh")


def test_exact_observation_timestamp_can_be_quoted_without_authorizing_its_digits():
    from aiops_diagnostics.consumer.presentation import readable_time

    text = GOOD + " 查询时间 " + readable_time(SNAPSHOT["observed_at"])
    assert validate_reply(text, SNAPSHOT, language="zh") == text
