"""离线事实读取与分析共用的时间窗口。"""

from datetime import UTC, timedelta
from zoneinfo import ZoneInfo

from aiops_diagnostics.common.scalar_rules import as_datetime, declared_timezone


def instant(value, zone):
    if value is None or value == "":
        return None
    parsed = as_datetime(value)
    if parsed is None:
        raise ValueError("invalid source time")
    if declared_timezone(value) is None:
        parsed = parsed.replace(tzinfo=None)
        # DST重叠或不存在的本地时刻没有唯一解释，不能任选一个offset。
        a, b = parsed.replace(tzinfo=zone, fold=0), parsed.replace(tzinfo=zone, fold=1)
        if (
            a.utcoffset() != b.utcoffset()
            or a.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != parsed
        ):
            raise ValueError("ambiguous source time")
        parsed = a
    return parsed.astimezone(UTC)


def window(start, end, as_of, timezone):
    zone = ZoneInfo(timezone)
    now = instant(as_of, zone)
    if now is None:
        raise ValueError("query time required")
    if bool(start) != bool(end):
        raise ValueError("请同时提供开始和结束时间")
    if start:
        for value in (start, end):
            if declared_timezone(value) is None:
                raise ValueError("查询时间必须包含时区偏移")
        lo, hi = instant(start, zone), instant(end, zone)
    else:
        lo, hi = now - timedelta(days=7), now
    if not lo < hi <= now or hi - lo > timedelta(days=31):
        raise ValueError("查询窗口须为过去31天以内的递增区间")
    return lo, hi, now, zone
