"""锁死 ``operator_sop.md`` 与订单状态/计费/清分领域代码的一致性（ADR-0383）。

防止三份 SOP（根层人工排障 ``SOP.md``、现役 AI 智能体契约 ``operator/operator_sop.md``、
领域规则代码 ``data/order_status.py`` / ``operator/order_billing.py`` /
``operator/order_settlement.py``）各自漂移。
"""

from __future__ import annotations

import re
from pathlib import Path

from aiops_diagnostics.data.order_status import KNOWN_STATUS_CODES, StatusRole, role_of
from aiops_diagnostics.health.rules import ORDER_STATUS
from aiops_diagnostics.operator import operator_tools, order_billing, order_settlement

ROOT = Path(__file__).resolve().parents[2]
OPERATOR_SOP_PATH = ROOT / "src/aiops_diagnostics/operator/operator_sop.md"
ROOT_SOP_PATH = ROOT / "SOP.md"


def _operator_sop() -> str:
    return OPERATOR_SOP_PATH.read_text(encoding="utf-8")


def test_root_sop_carries_positioning_notice_pointing_to_operator_sop() -> None:
    text = ROOT_SOP_PATH.read_text(encoding="utf-8")
    head = "\n".join(text.splitlines()[:20])
    assert "src/aiops_diagnostics/operator/operator_sop.md" in head
    assert "tx_data" in head
    assert "人工" in head


def test_order_status_codes_align_between_domain_code_and_operator_sop() -> None:
    sop = _operator_sop()
    assert set(KNOWN_STATUS_CODES) == {0, 1, 2, 3, 5}
    assert set(ORDER_STATUS) == set(KNOWN_STATUS_CODES)
    assert role_of(0) is StatusRole.CHARGING
    assert role_of(1) is StatusRole.FINISHED
    assert role_of(2) is StatusRole.UNCONTROLLABLE_EXCEPTION
    assert role_of(3) is StatusRole.EXCEPTION_ALREADY_HANDLED
    assert role_of(5) is StatusRole.CONTROLLED_ABNORMAL_END
    assert role_of(4) is StatusRole.UNKNOWN

    match = re.search(r"状态只能按公司定义解释：([^\n]+(?:\n[^\n]+)?)", sop)
    assert match is not None, "operator_sop.md 缺少订单状态码定义段落"
    clause = match.group(1)
    # 逐项核对公司定义的 5 个状态码与未定义码 4 不越界出现。
    for token in ("0充电中", "1结束", "2异常", "3异常已处理", "5设备上报异常结束"):
        assert token in clause, f"operator_sop.md 缺少状态定义：{token}"
    assert "4" not in clause.split("。")[0]


def test_billing_four_rules_and_invariants_align_with_operator_sop() -> None:
    sop = _operator_sop()
    for term in (
        "cpms_order_tariff",
        "cpms_order_billing",
        "cpms_order_amount_check",
        "dsElectricFee",
        "dsServiceFee",
        "marketAmount",
        "totalAmount",
        "payAmount",
        "缺独立折扣额不能拿总优惠代替",
        "缺历史模板不能用当前价",
        "支付记录不证明银行到账",
    ):
        assert term in sop, f"operator_sop.md 缺少计费契约项：{term}"

    snapshot = {
        "feeTemplate": {"name": "历史模板", "vat": "10", "enableLaunchFee": True, "launchFee": "2.00"},
    }
    detail = {
        "type": 0,
        "launchType": "app",
        "status": 1,
        "electricity": "10.00",
        "electricityFee": "10.00",
        "serviceFee": "5.00",
        "launchFee": "2.00",
        "dsElectricFee": "0.00",
        "dsServiceFee": "0.00",
        "parkFee": "0.00",
        "totalAmount": "17.00",
        "marketAmount": "2.00",
        "vat": "10",
        "vatFee": "1.50",
        "payAmount": "16.50",
    }
    billing = {
        **{
            k: detail[k]
            for k in (
                "electricityFee",
                "serviceFee",
                "launchFee",
                "dsElectricFee",
                "dsServiceFee",
                "parkFee",
                "totalAmount",
                "marketAmount",
                "vat",
                "vatFee",
                "payAmount",
            )
        },
        "reduceBalance": "0.00",
        "insuranceAmount": "0.00",
        "discounts": {"serviceDiscount": "8"},
    }
    result = order_billing.verify(snapshot, detail, billing)
    numbered = [c["label"] for c in result["checks"] if c["label"].startswith("规则")]
    assert numbered == [
        "规则1 服务费折扣优惠",
        "规则2 充电费用",
        "规则3 增值税费用",
        "规则4 实付款",
    ]
    rule1 = next(c for c in result["checks"] if c["label"] == "规则1 服务费折扣优惠")
    assert rule1["status"] == "待验证"
    assert "不能把总优惠当此项" in rule1["reason"]

    rendered = order_billing.report(snapshot, detail, billing, "zh")
    assert "不证明原始计量、最终结算或银行到账" in rendered


def test_settlement_modes_and_six_rules_align_with_operator_sop() -> None:
    sop = _operator_sop()
    assert order_settlement.SETTLEMENT_TOOL == "cpms_order_settlement"
    assert order_settlement.SETTLEMENT_CHECK_TOOL == "cpms_order_settlement_check"
    for term in (
        order_settlement.SETTLEMENT_TOOL,
        order_settlement.SETTLEMENT_CHECK_TOOL,
        "6 类清分规则",
        "shop_level",
        "rateOfSettleFeeForElect",
        "settleFeeOfElect",
        "未保存结算时刻的等级费率历史快照",
        "不证明银行实际打款到账",
    ):
        assert term in sop, f"operator_sop.md 缺少商城清分契约项：{term}"

    # 3 种有效结算模式编码与中文口径必须一致。
    assert set(k for k in order_settlement._MODE_LABELS if k is not None) == {0, 1, 2}
    for code, label in ((0, "电费单独结算"), (1, "整笔订单跟随"), (2, "电费跟随服务费结算")):
        assert order_settlement._MODE_LABELS[code] == label
        assert f"`{code}` {label}" in sop

    # 未支付最小输入也必须产出全部 6 类清分规则槽位。
    result = order_settlement.verify(
        {"orderNo": "ORD-1", "payAmount": "10.00", "electricity": "5.00"},
        {"found": True, "order": {"isPay": 0}, "items": [], "shopLevel": {}},
    )
    labels = [c["label"] for c in result["checks"]]
    for prefix in ("规则1 ", "规则2 ", "规则3-1 ", "规则3-2 ", "规则4 ", "规则5 ", "规则6 "):
        assert any(label.startswith(prefix) for label in labels), f"缺少结算核验项：{prefix}"


def test_all_cpms_tools_referenced_by_operator_sop_are_registered() -> None:
    sop = _operator_sop()
    referenced = set(re.findall(r"\bcpms_[a-z_]+\b", sop))
    assert referenced, "operator_sop.md 应引用现役 cpms_* 工具"
    missing = [name for name in sorted(referenced) if operator_tools.tool(name) is None]
    assert not missing, f"operator_sop.md 引用了未注册工具：{missing}"
