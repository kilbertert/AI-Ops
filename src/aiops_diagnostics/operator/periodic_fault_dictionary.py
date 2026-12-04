"""周期报告设备字典：保留告警/停机两个码空间，查表只提供默认归因与现场建议。"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Literal

from aiops_diagnostics.common.i18n import DEFAULT_LANGUAGE, effective_language, language_spec
from aiops_diagnostics.operator.periodic_fault_dictionary_i18n import FAULT_COPY

HARDWARE = "hardware_fault"
NETWORK = "single_device_network"
SITE = "site_common_cause"
RATED = "rated_parameter_mismatch"
BATCH = "firmware_or_protocol_batch"
UNKNOWN = "insufficient_evidence"
ATTRIBUTION_CATEGORIES = {
    HARDWARE: "硬件本体故障",
    NETWORK: "单桩网络通信异常",
    SITE: "场站级共因异常",
    RATED: "额定参数配置偏差",
    BATCH: "固件版本或协议批次异常",
    UNKNOWN: "证据不足/未知原因",
}


@dataclass(frozen=True)
class FaultDictEntry:
    event_source: Literal["fault", "order_stop"]
    protocol: str
    raw_codes: tuple[str, ...]
    standard_name: str
    root_cause_category: str
    is_self_healing_indicator: bool
    recommended_tools: tuple[str, ...]
    spare_parts_tag: str
    ops_action: str

    def __post_init__(self):
        if self.root_cause_category not in ATTRIBUTION_CATEGORIES:
            raise ValueError(f"未定义归因分类：{self.root_cause_category}")


TIMELINE = "evidence_individual_timeline"
SPATIAL = "evidence_site_spatial"
BATCH_ATTRIBUTES = "evidence_batch_attributes"
PHYSICAL = "evidence_physical_specs"
ORDER_SNAPSHOT = "evidence_raw_order_snapshot"
FIELD, PART, NONE = "现场排查", "需带备件", "无需备件"


def _bit(bit, name, category, tools, tag, action, healing=False, aliases=()):
    mask = 1 << bit
    codes = (f"0x{mask:02X}", str(mask), f"Bit{bit}", *aliases)
    return FaultDictEntry("fault", "YKC1.6", codes, name, category, healing, tools, tag, action)


def _ocpp(codes, name, category, tools, tag, action, healing=False, protocol="OCPP1.6"):
    return FaultDictEntry("fault", protocol, codes, name, category, healing, tools, tag, action)


def _stop(codes, name, category, tools, tag, action, protocol="YKC1.6"):
    return FaultDictEntry("order_stop", protocol, codes, name, category, False, tools, tag, action)


_BUILTINS = (
    _bit(
        0,
        "急停按钮动作故障",
        HARDWARE,
        (),
        NONE,
        "联系现场人员先确认急停原因与现场安全，再按设备说明旋转复位急停按钮。",
        aliases=("EmergencyStop",),
    ),
    _bit(
        1,
        "无可用整流模块",
        HARDWARE,
        (SPATIAL,),
        PART,
        "携带同型号整流模块，请专业人员检查交流输入、前端空开和模块通信后再更换。",
    ),
    _bit(
        2,
        "急停按钮故障（备用/回路异常）",
        HARDWARE,
        (TIMELINE,),
        FIELD,
        "请专业人员检查急停开关及内部控制回路接线是否松动。",
    ),
    _bit(
        3,
        "电表通信故障",
        HARDWARE,
        (BATCH_ATTRIBUTES,),
        PART,
        "请检修人员检查计量电表与主控板之间的 RS485 接线，必要时更换电表。",
    ),
    _bit(
        4,
        "读卡器通信故障",
        HARDWARE,
        (TIMELINE,),
        FIELD,
        "先确认扫码充电是否可用；需要刷卡时检查读卡器排线或更换刷卡板。",
        aliases=("ReaderFailure",),
    ),
    _bit(5, "屏幕通信故障", HARDWARE, (TIMELINE,), FIELD, "请检修人员排查屏幕排线，必要时更换屏幕总成。"),
    _bit(
        6,
        "直流接触器故障（粘连/拒动）",
        HARDWARE,
        (ORDER_SNAPSHOT,),
        PART,
        "严禁强行带病运行，请专业人员检查并更换烧蚀或粘连的直流接触器。",
    ),
    _bit(
        7,
        "绝缘检测故障/告警",
        HARDWARE,
        (TIMELINE,),
        FIELD,
        "区分单车与多车报错；多车均报错时，请检查枪线是否破损受潮及绝缘检测模块。",
    ),
    _bit(
        8,
        "急停/门禁开关打开",
        HARDWARE,
        (TIMELINE,),
        NONE,
        "联系现场人员确认安全并锁紧柜门，仍报错时检查门磁开关。",
    ),
    _bit(
        9,
        "充电枪温度过高告警",
        HARDWARE,
        (PHYSICAL,),
        PART,
        "请检修人员检查枪头是否烧灼发黑、针脚老化及枪线冷却情况，必要时更换枪线。",
    ),
    _bit(
        10,
        "桩体内部过温告警",
        HARDWARE,
        (SPATIAL,),
        FIELD,
        "检查散热风扇是否停转，清理堵塞防尘网的灰尘和柳絮。",
    ),
    _bit(
        11,
        "电池反接/BMS通信异常",
        UNKNOWN,
        (ORDER_SNAPSHOT,),
        FIELD,
        "结合车辆记录核查车桩握手和辅助电源，请检查枪头 CC1/S+/S- 通信针脚是否缩针或氧化。",
    ),
    _bit(
        12,
        "接地故障/PE线异常",
        SITE,
        (SPATIAL,),
        FIELD,
        "请持证电工检查配电箱 PE 接地线是否虚接、接地电阻是否超标。",
    ),
    _bit(
        13,
        "交流输入过压/欠压保护",
        SITE,
        (SPATIAL, PHYSICAL),
        FIELD,
        "暂不拆机，请电工测量晚间用电高峰配电箱输入电压，检查电压波动并联系供电部门。",
        True,
    ),
    _bit(
        14,
        "交流输入缺相/内部总线异常",
        SITE,
        (SPATIAL,),
        FIELD,
        "请电工排查场站总配电箱三相输入是否缺相、零线是否松动。",
        True,
    ),
    _ocpp(
        ("ConnectorLockFailure",),
        "充电枪电子锁故障",
        HARDWARE,
        (TIMELINE,),
        PART,
        "检查枪头电子锁电机是否卡滞、微动开关是否损坏，必要时更换枪头总成。",
    ),
    _ocpp(
        ("EVCommunicationError",),
        "车桩通信握手失败",
        HARDWARE,
        (ORDER_SNAPSHOT,),
        FIELD,
        "检查枪头 CP/CC 信号针脚是否磨损或进水、机械卡扣是否断裂。",
    ),
    _ocpp(
        ("GroundFailure",),
        "接地/漏电保护异常",
        SITE,
        (SPATIAL,),
        FIELD,
        "请电工检查场站配电系统接地是否可靠、枪线绝缘层是否完好。",
    ),
    _ocpp(
        ("HighTemperature",),
        "设备过温保护",
        HARDWARE,
        (TIMELINE,),
        FIELD,
        "清理散热风道，检查风扇是否运转、枪头温感探头是否异常。",
    ),
    _ocpp(
        ("InternalError",),
        "桩端内部控制/硬件异常",
        HARDWARE,
        (BATCH_ATTRIBUTES,),
        FIELD,
        "先比对固件版本；单桩持续报错时，检修主控板和功率模块。",
    ),
    _ocpp(
        ("LocalListConflict", "OtherError"),
        "本地白名单/其他协议告警",
        BATCH,
        (BATCH_ATTRIBUTES,),
        NONE,
        "核查后台下发的鉴权配置与当前固件版本是否兼容。",
    ),
    _ocpp(
        ("OverCurrentFailure",),
        "输出过流保护",
        RATED,
        (PHYSICAL, ORDER_SNAPSHOT),
        FIELD,
        "比对台账额定电流与实际输出电流，排查配置偏差或功率模块失控。",
    ),
    _ocpp(
        ("OverVoltage", "UnderVoltage"),
        "输入/输出电压异常",
        SITE,
        (SPATIAL,),
        FIELD,
        "请电工核查场站供电质量，关注高峰期电压跌落或过压。",
        True,
    ),
    _ocpp(
        ("PowerMeterFailure", "MeterFailure"),
        "计量电表故障",
        HARDWARE,
        (TIMELINE,),
        PART,
        "检查电表通信和计量是否正常，必要时检修或更换电表。",
    ),
    _ocpp(
        ("PowerSwitchFailure",),
        "功率开关/接触器故障",
        HARDWARE,
        (TIMELINE,),
        PART,
        "请专业人员检查主回路继电器或接触器是否粘连或拒动，携带对应开关器件。",
    ),
    _ocpp(
        ("WeakSignal",),
        "物联网无线信号弱",
        NETWORK,
        (SPATIAL,),
        FIELD,
        "与同站设备比对信号，检查 4G 天线连接和物联网卡流量，必要时加装外置天线。",
    ),
    _ocpp(
        ("404",),
        "CP 控制导引异常/交流接地自检告警",
        SITE,
        (SPATIAL, PHYSICAL),
        FIELD,
        "请电工优先检查配电箱 PE 接地线是否松动虚接，再检查枪头是否受潮氧化。",
        True,
        "VENDOR_CUSTOM",
    ),
    _stop(
        ("187", "0xBB", "BB", "EVCommunicationError"),
        "启动充电握手超时（插枪未到位/车端未响应）",
        HARDWARE,
        (ORDER_SNAPSHOT, TIMELINE),
        FIELD,
        "优先检查枪头机械锁扣、插针是否磨损或脏污，提醒车主插紧枪头。",
    ),
    _stop(
        ("69", "0x45", "充电无流"),
        "充电异常中止（无电流输出）",
        HARDWARE,
        (TIMELINE,),
        FIELD,
        "先排除车辆拒绝受电；同一枪口反复无流时，检查接触器触点是否烧蚀。",
    ),
    _stop(
        ("117", "0x75"),
        "后台通信中断/平台主动心跳超时停机",
        NETWORK,
        (SPATIAL, TIMELINE),
        FIELD,
        "核对掉线时段与停机时刻，检查物联网卡信号与天线连接。",
    ),
    _stop(
        ("131", "0x83"),
        "急停按钮按下导致订单中止",
        HARDWARE,
        (ORDER_SNAPSHOT, TIMELINE),
        NONE,
        "核实急停原因，确认安全后请现场人员复位急停开关。",
    ),
    _stop(
        ("132", "0x84"),
        "绝缘异常导致订单中止",
        HARDWARE,
        (ORDER_SNAPSHOT, TIMELINE),
        FIELD,
        "检查枪线绝缘是否破损，并排除特定车辆的绝缘故障。",
    ),
    _stop(
        ("144", "0x90"),
        "桩端内部故障（模块/接触器/过温）中止",
        HARDWARE,
        (ORDER_SNAPSHOT, TIMELINE),
        FIELD,
        "结合同一时刻的设备告警确定异常部件，再准备备件。",
    ),
    _stop(
        ("EVDisconnected",),
        "充电中车辆端意外断开（拔枪/导引丢失）",
        HARDWARE,
        (ORDER_SNAPSHOT,),
        FIELD,
        "确认是否主动拔枪，检查枪头锁止卡扣是否因松动、断裂而失去导引信号。",
        "OCPP1.6",
    ),
    _stop(
        ("PowerLoss",),
        "场站突发停电导致订单中止",
        SITE,
        (SPATIAL,),
        FIELD,
        "核对同站是否同时掉电，联系物业或供电部门确认供电恢复情况。",
        "OCPP1.6",
    ),
    _stop(
        ("Reboot", "HardReset"),
        "设备异常重启导致订单中止",
        BATCH,
        (BATCH_ATTRIBUTES, TIMELINE),
        FIELD,
        "排查该批固件是否异常重启，并检查内部辅助电源是否稳定。",
        "OCPP1.6",
    ),
)


def attribution_category_label(category, language=DEFAULT_LANGUAGE):
    label = ATTRIBUTION_CATEGORIES[category]
    tag = effective_language(language)
    return label if tag == DEFAULT_LANGUAGE else FAULT_COPY[tag]["labels"][label]


def spare_parts_tag_label(tag, language=DEFAULT_LANGUAGE):
    language = effective_language(language)
    return tag if language == DEFAULT_LANGUAGE else FAULT_COPY[language]["labels"].get(tag, tag)


def localize_entry(entry, language=DEFAULT_LANGUAGE):
    language = effective_language(language)
    if entry is None or language == DEFAULT_LANGUAGE or entry not in _BUILTINS:
        return entry
    name, action = FAULT_COPY[language]["entries"][entry.standard_name]
    return replace(
        entry,
        standard_name=name,
        ops_action=action,
        spare_parts_tag=spare_parts_tag_label(entry.spare_parts_tag, language),
    )


def _text(value):
    return "" if value is None else str(value).strip()


def _key(code):
    key = _text(code).casefold()
    if re.fullmatch(r"0x[0-9a-f]+", key):
        return "0x" + (key[2:].lstrip("0") or "0")
    return key


class FaultDictionary:
    """后提供的条目覆盖相同来源与码值；不同字典实例互不影响。"""

    def __init__(self, entries: Iterable[FaultDictEntry] = (), *, version: str = "1.0.0"):
        self.version = version
        self.entries = (*_BUILTINS, *entries)
        self._index = {
            (entry.event_source, _key(code)): entry for entry in self.entries for code in entry.raw_codes
        }

        # 正文只查字典列出的停机关键词，不把通用标识符或极短裸字母别名（如 BB）当作自由文本停机码。
        keywords = [
            rf"(?<!\w){re.escape(key)}(?!\w)" if key.isascii() else re.escape(key)
            for source, key in self._index
            if source == "order_stop"
            and key
            and not key.isdecimal()
            and not (key.isascii() and len(key) < 4 and not key.startswith("0x"))
        ]
        self._stop_keywords = re.compile("|".join(keywords), re.IGNORECASE | re.ASCII)

    def lookup_fault_entries(self, code, *, protocol=None) -> tuple[FaultDictEntry, ...]:
        entries = []
        for part in re.split(r"[,，/]", _text(code)):
            key = _key(part)
            entry = self._index.get(("fault", key))
            if entry:
                if (
                    key.isdecimal()
                    and _text(protocol).upper().startswith("OCPP")
                    and entry.protocol == "YKC1.6"
                ):
                    return ()
                entries.append(entry)
            elif re.fullmatch(r"0x[0-9a-f]{1,4}", key) and 0 < (mask := int(key, 16)) < 0x8000:
                entries.extend(self._index["fault", hex(1 << b)] for b in range(15) if mask & (1 << b))
            else:
                # 部分未知时不把已知分量当成整条告警的原因。
                return ()
        return tuple(dict.fromkeys(entries))

    def lookup_fault(self, code, *, protocol=None, language: str = DEFAULT_LANGUAGE) -> FaultDictEntry | None:
        entries = self.lookup_fault_entries(code, protocol=protocol)
        if len(entries) < 2:
            return localize_entry(next(iter(entries), None), language)
        first = entries[0]
        spare_priority = {"需带备件": 0, "现场排查": 1, "无需备件": 2}
        spare_tags = sorted(
            dict.fromkeys(e.spare_parts_tag for e in entries),
            key=lambda tag: (spare_priority.get(tag, 1), tag),
        )
        if len(spare_tags) > 1 and "无需备件" in spare_tags:
            spare_tags = [tag for tag in spare_tags if tag != "无需备件"]
        entries = [localize_entry(e, language) for e in entries]
        sep = "、" if language_spec(effective_language(language)).is_chinese else ", "
        return replace(
            first,
            raw_codes=(_text(code),),
            standard_name=sep.join(e.standard_name for e in entries),
            root_cause_category=first.root_cause_category
            if all(e.root_cause_category == first.root_cause_category for e in entries)
            else UNKNOWN,
            recommended_tools=tuple(dict.fromkeys(t for e in entries for t in e.recommended_tools)),
            is_self_healing_indicator=all(e.is_self_healing_indicator for e in entries),
            spare_parts_tag=sep.join(spare_parts_tag_label(tag, language) for tag in spare_tags),
            ops_action=" ".join(e.ops_action for e in entries),
        )

    def _order_match(self, code, content):
        key = _key(code)
        if ("order_stop", key) in self._index:
            return self._index["order_stop", key], _text(code)
        description = _text(content)
        if entry := self._index.get(("order_stop", _key(description))):
            return entry, description
        # 裸数字也可能是电压、订单号等；仅在明确码位中解释它们。
        for token in re.findall(r"[（(\[]([^）)\]]+)[）)\]]", description):
            if entry := self._index.get(("order_stop", _key(token))):
                return entry, token
        if match := self._stop_keywords.search(description):
            token = match.group()
            return self._index["order_stop", _key(token)], token
        return None, _text(code)

    def lookup_order_stop(
        self, code=None, *, content=None, protocol=None, language: str = DEFAULT_LANGUAGE
    ) -> FaultDictEntry | None:
        return localize_entry(self._order_match(code, content)[0], language)


DEFAULT_FAULT_DICTIONARY = FaultDictionary()
lookup_fault = DEFAULT_FAULT_DICTIONARY.lookup_fault
lookup_fault_entries = DEFAULT_FAULT_DICTIONARY.lookup_fault_entries
lookup_order_stop = DEFAULT_FAULT_DICTIONARY.lookup_order_stop


def _code_label(entry, raw, kind, language):
    tag = effective_language(language)
    if tag == DEFAULT_LANGUAGE:
        unknown = "未收录故障码" if kind == "fault" else "未收录停机码"
        return f"{entry.standard_name if entry else unknown}（原代码：{raw}）"
    pack = FAULT_COPY[tag]
    name = entry.standard_name if entry else pack["unknown_" + kind]
    return f"{name} ({pack['code']}: {raw})"


def format_fault_label(
    code, *, protocol=None, dictionary=DEFAULT_FAULT_DICTIONARY, language: str = DEFAULT_LANGUAGE
) -> str:
    if not _text(code):
        return "—"
    entry = dictionary.lookup_fault(code, protocol=protocol, language=language)
    return _code_label(entry, _text(code), "fault", language)


def format_order_stop_label(
    code=None,
    *,
    content=None,
    protocol=None,
    dictionary=DEFAULT_FAULT_DICTIONARY,
    language: str = DEFAULT_LANGUAGE,
) -> str:
    entry, matched = dictionary._order_match(code, content)
    if not matched:
        return "—"
    return _code_label(localize_entry(entry, language), matched, "stop", language)


def format_duration_human(seconds, *, language: str = DEFAULT_LANGUAGE) -> str:
    if seconds is None or isinstance(seconds, bool):
        return "—"
    try:
        value = int(seconds)
    except (ValueError, TypeError, OverflowError):
        return "—"
    tag = effective_language(language)
    if tag != DEFAULT_LANGUAGE:
        pack = FAULT_COPY[tag]
        sec, minute, hour, day = pack["units"]
        base = f"{value:,} {sec}"
        for threshold, unit in ((86400, day), (3600, hour), (60, minute)):
            if value >= threshold:
                return f"{base} ({pack['approx']} {value / threshold:.1f} {unit})"
        return base
    base = f"{value:,} 秒"
    for threshold, unit in ((86400, "天"), (3600, "小时"), (60, "分钟")):
        if value >= threshold:
            return f"{base}（约 {value / threshold:.1f} {unit}）"
    return base
