"""在调用者的站点权限内构建周期报告；空交集不建立数据源连接。"""

from datetime import datetime
from typing import Any

from aiops_diagnostics.data.periodic_availability_source import read_baseline
from aiops_diagnostics.data.sources import scoped_mysql_source
from aiops_diagnostics.identity.query_scope import resolve_query_scope
from aiops_diagnostics.identity.scope_context import ScopeContext
from aiops_diagnostics.operator.ops_analysis_runner import intersect_sites
from aiops_diagnostics.operator.periodic_availability import build_report


def compute_report(
    runtime: Any,
    caller: ScopeContext,
    *,
    period_type: str,
    site_ids: tuple[str, ...] | None,
    window_start: datetime,
    window_end: datetime,
) -> dict[str, Any]:
    scope = resolve_query_scope(caller)
    sites = intersect_sites(site_ids, scope.site_ids) if scope.user_id is None else ()
    if sites == ():
        rows = {"assets": [], "orders": [], "faults": [], "offline": []}
    else:
        with scoped_mysql_source(runtime.diagnostic_settings, scope) as mysql:
            rows = read_baseline(mysql, sites, window_start, window_end)
    report = build_report(**rows, period_type=period_type, window_start=window_start, window_end=window_end)
    if sites == ():
        report["reason_code"] = "SCOPE_EMPTY"
    return report
