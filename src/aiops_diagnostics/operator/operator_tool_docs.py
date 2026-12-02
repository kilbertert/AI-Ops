"""管家工作台只读工具说明：结构随声明投影，业务释义由领域维护。"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from aiops_diagnostics.operator import operator_tools


@dataclass(frozen=True)
class _Guide:
    title: str
    category: str
    summary: str
    limitation: str
    guidance: str
    requires: tuple[str, ...] = ()


_DETAIL = ("cpms_order_detail",)
_GUIDES = {
    "cpms_order_detail": _Guide(
        "订单基础详情",
        "订单基础",
        "查看授权订单的状态、起止时间和费用快照。",
        "订单状态不能单独证明故障原因。",
        "先确认用户所指订单，再根据停止原因、时间或账单分项选择后续工具。",
    ),
    "cpms_charging_samples": _Guide(
        "充电监测样本",
        "充电过程",
        "查看监测表保留的充电过程样本。",
        "最多返回50条，顺序和完整性不保证。",
        "运营商启动单可先看样本；无行时改查同单枪级遥测。",
        _DETAIL,
    ),
    "cpms_charging_timeline": _Guide(
        "充电枪时序遥测",
        "充电过程",
        "按时间查看订单窗口内充电枪的上报记录。",
        "窗口内可能混入相邻交易，字段覆盖随协议而异。",
        "按交易流水分段，将停机时间与状态、电流和故障码对照。",
        _DETAIL,
    ),
    "cpms_order_process_stats": _Guide(
        "充电过程统计",
        "充电过程",
        "汇总可用样本的指标范围并给出平均功率。",
        "样本范围不是完整过程，平均功率不等于额定功率；运行期还须先启用充电过程样本或充电枪时序遥测之一。",
        "先取同单详情和样本；监测表为空时使用已取遥测，说明统计覆盖范围。",
        _DETAIL,
    ),
    "cpms_order_communications": _Guide(
        "订单通信与事件",
        "充电过程",
        "查找订单时窗内同设备的通信与事件线索。",
        "记录按入库时间筛选，不证明属于本单。",
        "先交付详情，再逐源区分无记录、未取得和截断；不要推断消息方向。",
        _DETAIL,
    ),
    "cpms_order_tariff": _Guide(
        "订单历史费率",
        "计费核验",
        "查看订单发生时的计费模板和分时费用。",
        "缺失历史模板时不能用当前价替代。",
        "确认计费方式、时段与电损，再核对账务记录。",
        _DETAIL,
    ),
    "cpms_order_billing": _Guide(
        "订单账单明细",
        "计费核验",
        "查看车主账单的费用、优惠与实付款。",
        "总减免不等于独立折扣额，支付记录不证明到账。",
        "结合历史模板，区分电损、折扣与抵扣，再读金额核验。",
        (*_DETAIL, "cpms_order_tariff"),
    ),
    "cpms_order_amount_check": _Guide(
        "订单金额核算",
        "计费核验",
        "核对历史费率、订单详情与车主账单的金额关系。",
        "算术相符不证明计量准确或具备优惠资格。",
        "逐项说明计算值、记录值和缺证项；不能用车主账单代替场站清分。",
        (*_DETAIL, "cpms_order_tariff", "cpms_order_billing"),
    ),
    "cpms_order_settlement": _Guide(
        "商城结算明细",
        "结算分析",
        "查看场站商城结算单、分佣子项和当前等级费率。",
        "费率是当前配置，不是结算时快照；金额沿用原账币种。",
        "先确认已支付且结算单就绪，再查有效模式、子项是否截断。",
        _DETAIL,
    ),
    "cpms_order_settlement_check": _Guide(
        "商城结算核算",
        "结算分析",
        "按六类规则核对商城与场站之间的账面清分。",
        "不能据此断言银行到账或点位奖入账。",
        "分规则报告差额与适用条件，区分算术不一致和缺证待验证。",
        (*_DETAIL, "cpms_order_settlement"),
    ),
    "cpms_site_search": _Guide(
        "场站目录检索",
        "场站与设备",
        "按名称或地点查找当前账号可见的场站。",
        "可见不代表营业、空闲或距离最近。",
        "保留完整地点词；没有筛选条件时列出可见站点。",
    ),
    "cpms_station_plan": _Guide(
        "场站充电方案估算",
        "场站与设备",
        "按目标站点规则比较一次连续充电的费用。",
        "估算依赖确认的用电量、持续功率和计费条件，不是最终账单。",
        "确认站点、日期、时区和时间窗；缺条件时先澄清。",
    ),
    "cpms_device_offline": _Guide(
        "设备离线分析",
        "场站与设备",
        "查看离线时长、未闭合离线记录及与订单的时间重叠。",
        "时间重叠不证明离线导致订单异常。",
        "说明统计窗口与截止时间，再分别报告可判定和缺少时间的订单。",
    ),
}

# 共用释义只用于含义相同的字段；同名异义项在对应工具按完整路径覆盖。
_INPUTS = {
    "order_no": "本轮要核查的授权订单号",
    "name": "场站名称",
    "address": "兼容的地址筛选条件",
    "address_terms": "从用户地点拆出的完整关键词，无条件时传空列表",
    "date": "计划充电日期",
    "start": "查询或计划窗口起点",
    "end": "查询或计划窗口终点",
    "energy": "计划充电量（kWh）",
    "power": "预计持续充电功率（kW）",
    "basis": "用户确认的普通按量充电条件",
    "timezone": "用户确认的计费时区",
    "site_id": "授权场站标识",
    "device": "用户指定或已获授权证据中的设备",
}

_FIELDS = {
    "orderNo": "充电订单号",
    "siteId": "场站标识",
    "deviceId": "父设备标识",
    "childDeviceId": "充电枪标识",
    "deviceCode": "父设备编码",
    "childDeviceCode": "充电枪编码",
    "deviceProtocol": "设备通信协议",
    "status": "订单状态码",
    "createdTime": "记录创建时间",
    "stopTime": "充电停止时间",
    "stoppedReasonCode": "停止原因编码",
    "stoppedReasonContent": "停止原因记录原文",
    "electricity": "充电电量（kWh）",
    "time": "记录的充电时长",
    "voltage": "电压（V）",
    "isPrePay": "是否预付",
    "prePayAmount": "预付金额",
    "electricityFee": "电费金额",
    "serviceFee": "服务费金额",
    "dsElectricFee": "电损电费",
    "dsServiceFee": "电损服务费",
    "launchFee": "启动费",
    "marketAmount": "记录的总减免金额",
    "vat": "增值税率（%）",
    "vatFee": "增值税金额",
    "totalAmount": "优惠前费用",
    "payAmount": "订单记录的实付款",
    "payTime": "支付时间",
    "occupyFee": "占位费",
    "refundStatus": "退款状态",
    "refundAmount": "记录的退款金额",
    "startSoc": "开始充电时电量百分比",
    "endSoc": "结束充电时电量百分比",
    "gunPower": "订单记录的枪功率",
    "interfaceType": "充电接口类型",
    "launchType": "订单启动方式",
    "type": "类型编码",
    "packageType": "套餐类型",
    "parkFee": "停车费",
    "tipElectricity": "尖时段电量（kWh）",
    "peakElectricity": "峰时段电量（kWh）",
    "flatElectricity": "平时段电量（kWh）",
    "valleyElectricity": "谷时段电量（kWh）",
    "power": "充电功率",
    "current": "电流（A）",
    "chargingElectricityQuantity": "累计充电量（kWh）",
    "soc": "电池电量百分比",
    "temperature": "设备或枪线温度，依协议解释",
    "batteryMaxTemperature": "电池最高温度",
    "batteryMinTemperature": "电池最低温度",
    "id": "场站标识",
    "name": "名称",
    "address": "场站地址",
    "feeTemplate": "该订单留存的历史计费模板",
    "billingMode": "计费模式",
    "enableJfpg": "是否启用尖峰平谷计费",
    "electricityLoss": "电损配置",
    "enableLaunchFee": "是否收取启动费",
    "enablePackage": "是否启用套餐",
    "freeChargingTime": "免费充电时长",
    "tip": "尖时段电价",
    "tipService": "尖时段服务费单价",
    "peak": "峰时段电价",
    "peakService": "峰时段服务费单价",
    "flat": "平时段电价",
    "flatService": "平时段服务费单价",
    "valley": "谷时段电价",
    "valleyService": "谷时段服务费单价",
    "feeTemplateItems": "分时计费条目",
    "startTime": "时段起点",
    "endTime": "时段终点",
    "price": "电价",
    "feePrice": "服务费单价",
    "enabled": "条目是否启用",
    "customServiceItems": "自定义分时服务费条目",
    "periodFeeDetail": "订单分时段费用明细",
    "electricFee": "时段电费",
    "totalFee": "时段总费用",
    "feeRate": "时段费率",
    "missing": "历史费率取证缺口",
    "text": "方案比较结果或需补充的条件",
    "site_id": "场站标识",
    "date": "计划充电日期",
    "start": "时间窗口起点",
    "end": "时间窗口终点",
    "energy": "计划电量（kWh）",
    "rules": "估算所用的站点计费规则",
    "holiday": "节假日规则标记",
    "timezone": "适用时区",
    "extras": "附加费用模板标识",
    "parkFeeTemplateId": "停车费模板",
    "occupyBillingTemplateId": "占枪费模板",
    "appointmentTemplateId": "预约模板",
    "insuranceTemplateId": "保险模板",
    "template": "适用计费模板",
    "feeTemplatePackages": "模板中登记的套餐",
    "duration": "套餐时长",
    "enablePackageType": "已启用的套餐类型",
    "startLimit": "最低启动金额",
    "basis": "本次估算采用的充电条件",
    "reduceBalance": "余额抵扣金额",
    "insuranceAmount": "保险金额",
    "discounts": "已记录的优惠条款和金额",
    "serviceDiscount": "服务费折数（8表示八折）",
    "couponPrice": "优惠券金额",
    "carRightPrice": "车辆权益优惠金额",
    "checks": "分规则的账面算术对照结果",
    "label": "核验项名称",
    "formula": "本项采用的公式和取值",
    "calculated": "按公式计算的金额",
    "recorded": "对应的账面记录金额",
    "difference": "记录值减计算值的差额",
    "reason": "缺证、降级或差异的原因",
    "limitations": "证据的适用范围与不能据此确认的事项",
    "conclusion": "账面核验结论，须结合各项限制阅读",
    "template_name": "历史计费模板名称",
    "tariff_notes": "历史费率说明",
    "sample_count": "纳入统计的样本数",
    "complete_timeline": "是否覆盖完整过程",
    "metrics": "各项指标的样本量与取值范围",
    "unit": "指标单位",
    "count": "有效数值的样本数",
    "minimum": "样本最小值",
    "maximum": "样本最大值",
    "average_power_kw": "平均功率（kW）",
    "records": "订单窗口内返回的枪级遥测记录",
    "ts": "记录时间",
    "txSerialNo": "设备交易流水号",
    "isReturn": "枪是否归位",
    "isInsert": "枪是否插入",
    "outputVoltage": "输出电压（V）",
    "outputCurrent": "输出电流（A）",
    "chargingTime": "设备上报充电时长",
    "errorCode": "故障码",
    "errorReason": "上报故障原因",
    "meterNow": "当前电表读数（Wh）",
    "total": "符合条件的总条数",
    "sample_limit": "最多返回的样本数",
    "truncated": "是否因返回上限而截断",
    "ordering_guaranteed": "是否保证按时间排序",
    "samples_returned": "实际返回的样本数",
    "absence": "未取得样本的说明",
    "device": "本次查询的设备",
    "window_start": "查询窗口起点",
    "window_end": "查询窗口终点",
    "schema": "分析结果结构版本",
    "as_of": "统计截止时刻",
    "window": "离线分析时间窗口",
    "summary": "离线事件、受影响设备及离线时长汇总",
    "new_events": "窗口内新发生的离线记录数",
    "devices": "涉及设备数",
    "offline_seconds": "窗口内离线时长（秒）",
    "known_offline_seconds": "已能确定的离线时长（秒）",
    "unknown_duration_devices": "时长无法确定的设备数",
    "top_devices": "按离线时长排列的设备",
    "items": "本组明细条目",
    "device_id": "设备标识",
    "device_code": "设备编码",
    "site_name": "场站名称",
    "online_status": "平台记录的在线状态",
    "incidents": "离线事件数",
    "raw_events": "原始离线记录数",
    "offline_time": "离线时间",
    "seconds_open": "未闭合时长（秒）",
    "unclosed_events": "未记录恢复的事件数",
    "platform_state_conflict": "离线记录与平台在线状态是否冲突",
    "duration_complete": "离线时长是否完整",
    "ordering": "排序口径",
    "ranking_complete": "是否可给出完整排名",
    "open_incident_list": "尚未记录恢复的设备清单",
    "order_overlap": "异常订单与离线区间的重叠情况",
    "abnormal_orders": "异常订单数",
    "evaluable": "时间区间可判定的订单数",
    "unknown": "时间区间不可判定的订单数",
    "overlapped": "与离线区间重叠的订单数",
    "share": "与离线区间重叠的异常订单占可判定异常订单的比例",
    "by_status": "按订单状态分组的重叠统计",
    "candidates": "候选订单数",
    "order_no": "充电订单号",
    "overlap_seconds": "订单与离线区间重叠的秒数",
    "record_start": "记录区间起点",
    "record_end": "记录区间终点",
    "quality": "时间、身份与覆盖范围的数据质量说明",
    "invalid_incident_times": "时间无效的离线记录数",
    "duplicate_or_missing_order_ids": "编号重复或缺失的订单数",
    "unverified_device_records": "未能核实设备的记录数",
    "coverage": "统计覆盖说明",
    "scope": "授权分析范围",
    "site_count": "纳入统计的场站数",
    "order_window_end": "订单原始窗口终点",
    "window_truncated": "查询窗口是否因时长上限缩短",
    "sources": "各通信与事件来源的查询状态和候选记录",
    "table": "来源名称",
    "event": "记录的事件名称",
    "association": "仅按设备与窗口关联的证据边界",
    "settlement_state": "商城结算单就绪状态：已支付可核验、未支付或未同步",
    "state_reason": "未就绪的原因",
    "settlement_mode": "本单实际清分模式与配置对照",
    "effective_mode": "有效模式（0电费单结、1整单跟随、2电费随服务费；冲突时可能为空）",
    "site_settlement_type": "场站配置的结算类型编码",
    "order_settlement_type": "充电订单记录的结算类型编码",
    "mode_source": "判定模式的依据：子项分佣标记或订单、场站配置",
    "mode_conflict": "模式证据是否冲突；冲突时不能确认依赖模式的规则",
    "settlement": "商城主单账面金额及有效子项按科目的汇总",
    "mallOrderStatus": "商城订单状态码",
    "settlementStatus": "商城登记的结算状态，不代表银行到账",
    "paymentType": "商城记录的支付方式",
    "orderAmount": "商城订单总金额（扣优惠前）",
    "platformDiscountAmount": "平台优惠与平台余额抵扣之和",
    "shopDiscountAmount": "优惠券、营销优惠与店铺余额抵扣之和",
    "paymentAmount": "商城单记录的实付款",
    "rateOfPayment": "商城主单支付通道费率（小数，乘以科目金额）",
    "feeOfPayChannel": "主单记录的支付通道费总额",
    "orderAmountService": "主单记录的平台总服务费",
    "commissionBaseAmount": "订单记录的分佣基数，不是奖励发放金额",
    "actualCommission": "商城记录的实际佣金金额，不证明已到账",
    "electricLoseAmount": "从分佣基数扣除的电损金额",
    "settlementAmount": "场站直接结算金额",
    "electricChargeAmount": "电费科目实付加回优惠后的合计",
    "electricChargeServiceFee": "电费科目的平台抽成合计",
    "chargingRateOfPayment": "电费科目通道费金额合计（不是费率）",
    "serviceAmount": "服务费科目实付加回优惠后的合计",
    "servicePaymentAmount": "服务费科目实付金额合计",
    "serviceItemServiceFee": "服务费科目的平台抽成合计",
    "serviceRateOfPayment": "服务费科目通道费金额合计（不是费率）",
    "startAmount": "启动费科目实付加回优惠后的合计",
    "startAmountService": "启动费科目记录的平台抽成合计",
    "startRateOfPayment": "启动费科目通道费金额合计（不是费率）",
    "addTaxAmount": "增值税科目实付金额合计",
    "addTaxRateOfPayment": "增值税科目通道费金额合计（不是费率）",
    "parkingFeesAmount": "停车费科目实付加回优惠后的合计",
    "parkingFeesAmountServiceFee": "停车费科目的平台抽成合计",
    "gunAmount": "占枪费科目实付加回优惠后的合计",
    "gunAmountServiceFee": "占枪费科目的平台抽成合计",
    "otherAmount": "其他科目实付加回优惠后的合计",
    "otherAmountService": "其他科目的平台抽成合计",
    "fee_config": "店铺当前等级抽成配置，不是结算时历史快照",
    "levelName": "当前店铺等级名称",
    "settleFee": "等级默认抽成比例（%，服务费未单配时采用）",
    "rateOfSettleFeeForElect": "新能源整单抽成比例（%，为0时按科目抽成）",
    "settleFeeOfElect": "每度电定额抽成（金额/kWh，大于0时不适用百分比核验）",
    "insertGunFee": "插枪启动费抽成比例（%）",
    "anXinFee": "安心费抽成比例（%）",
    "appointmentFee": "预约费抽成比例（%）",
    "placeFee": "店铺等级配置的场地类费率（%，不参与当前四科目核验）",
    "electricityLossRatio": "店铺配置的电损比例，不是本单电损扣款金额",
    "skuCode": "商城子项规格编码",
    "category": "按子项规格或商品名称识别的费用科目",
    "quantity": "计费数量；无有效正数时按1计",
    "isCommission": "该子项是否参与分佣",
    "salesPrice": "子项销售单价",
    "paymentPrice": "子项实付单价",
}

_CHECK_STATUS = "本项结果：通过、不一致或待验证"
_MODE_LABEL = "有效清分模式的中文名称"
_OUTPUT_OVERRIDES = {
    "cpms_order_detail": {"type": "订单类型编码"},
    "cpms_site_search": {"name": "场站名称"},
    "cpms_order_amount_check": {"checks[].status": _CHECK_STATUS},
    "cpms_charging_timeline": {"records[].status": "充电枪遥测状态码，不是订单状态"},
    "cpms_station_plan": {
        "name": "计划充电的场站名称",
        "power": "估算采用的持续充电功率（kW）",
        "rules.template.feeTemplatePackages[].energy": "套餐包含电量（kWh）",
        "rules.template.feeTemplatePackages[].price": "套餐价格",
    },
    "cpms_order_communications": {
        "sources[].status": "该来源是否取得数据、窗口内为空或不可用",
        "sources[].reason": "来源状态的原因",
        "sources[].records": "设备和时间窗口内的候选通信或事件记录",
        "sources[].records[].ts": "记录入库时间",
    },
    "cpms_order_settlement": {
        "settlement_mode.label": _MODE_LABEL,
        "items": "商城结算子项，含非有效项；科目汇总仅计状态0的子项",
        "items[].status": "子项状态码；仅0计入清分汇总",
        "items[].serviceFee": "每件子项的平台服务费金额",
        "items[].rateOfPayment": "每件子项的支付通道费金额，不是主单的支付费率",
        "items[].commissionBaseAmount": "该子项记录的分佣基数",
        "items[].settlementAmount": "该子项记录的结算金额",
        "fee_config.electricityFee": "电费科目抽成比例（%）",
        "fee_config.serviceFee": "服务费科目抽成比例（%，未单配时取默认比例）",
        "fee_config.parkFee": "停车费抽成比例（%）",
        "fee_config.missing": "是否缺少店铺或等级配置，或配置无法解析",
    },
    "cpms_order_settlement_check": {"settlement_mode.label": _MODE_LABEL, "checks[].status": _CHECK_STATUS},
}


def _shape(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _shape(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_shape(item) for item in value]
    return "<value>"


def _paths(value: Any, path: str) -> Iterator[tuple[str, str, str]]:
    """产出声明路径、容器类型及业务词条；对象数组直接展开元素子字段，避免重复 [] 容器行。"""
    key = path.rsplit(".", 1)[-1].removesuffix("[]")
    if isinstance(value, dict):
        if path:
            yield path, "object", key
        for field, item in value.items():
            yield from _paths(item, f"{path}.{field}" if path else field)
    elif isinstance(value, list):
        yield path, "array", key
        if value:
            first = value[0]
            if isinstance(first, dict):
                for field, item in first.items():
                    yield from _paths(item, f"{path}[].{field}")
            else:
                yield from _paths(first, path + "[]")
    else:
        yield path, "scalar", key


def _declared_shape(tool: operator_tools.OperatorTool) -> dict:
    return tool.evidence_shape or dict.fromkeys(tool.evidence_fields)


def _same_fields(context: str, documented: set[str], declared: set[str]) -> None:
    if documented != declared:
        raise ValueError(
            f"{context}: 缺少 {sorted(declared - documented)}，多余 {sorted(documented - declared)}"
        )


def validate_docs_against_declaration() -> None:
    declared = operator_tools.tools()
    names = {tool.name for tool in declared}
    _same_fields("工具说明", set(_GUIDES), names)
    if extra := _OUTPUT_OVERRIDES.keys() - names:
        raise ValueError(f"未声明工具的字段说明：{sorted(extra)}")
    inputs: set[str] = set()
    fields: set[str] = set()
    for tool in declared:
        inputs.update(tool.inputs)
        overrides = _OUTPUT_OVERRIDES.get(tool.name, {})
        paths = list(_paths(_declared_shape(tool), ""))
        if extra := overrides.keys() - {path for path, _, _ in paths}:
            raise ValueError(f"{tool.name}: 未声明的输出路径 {sorted(extra)}")
        fields.update(key for path, _, key in paths if path not in overrides)
        if extra := set(_GUIDES[tool.name].requires) - (names - {tool.name}):
            raise ValueError(f"{tool.name}: 无效前置工具 {sorted(extra)}")
    _same_fields("输入释义", set(_INPUTS), inputs)
    _same_fields("输出释义", set(_FIELDS), fields)


def describe_operator_tools() -> list[dict[str, Any]]:
    result = []
    for tool in operator_tools.tools():
        guide = _GUIDES[tool.name]
        schema = json.loads(tool.input_schema())
        shape = _declared_shape(tool)
        overrides = _OUTPUT_OVERRIDES.get(tool.name, {})
        result.append(
            {
                "name": tool.name,
                "description": tool.description,
                "title": guide.title,
                "category": guide.category,
                "summary": guide.summary,
                "applies_to": list(tool.applies_to),
                "requires_tools": list(guide.requires),
                "inputs": [
                    {
                        "name": name,
                        "description": _INPUTS[name],
                        "type": schema["properties"].get(name, {}).get("type", "string"),
                        "source": "model" if name in tool.model_inputs else "system",
                        "required": name in schema["required"]
                        or (name == "order_no" and name not in tool.model_inputs),
                    }
                    for name in tool.inputs
                ],
                "outputs": [
                    {
                        "path": path,
                        "type": kind,
                        "description": overrides[path] if path in overrides else _FIELDS[key],
                    }
                    for path, kind, key in _paths(shape, "")
                ],
                "output_shape": _shape(shape),
                "limitations": [guide.limitation],
                "sop_guidance": guide.guidance,
            }
        )
    return result
