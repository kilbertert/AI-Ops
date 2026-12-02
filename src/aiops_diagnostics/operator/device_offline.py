"""设备离线区间与订单关联的兼容入口。"""

from aiops_diagnostics.data.offline_source import ABNORMAL, SCHEMA, analyze, merged, seconds
from aiops_diagnostics.data.time_window import instant, window

__all__ = ["ABNORMAL", "SCHEMA", "analyze", "instant", "merged", "seconds", "window"]
