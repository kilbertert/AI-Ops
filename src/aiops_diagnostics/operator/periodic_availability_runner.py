"""在调用者的站点权限内构建周期报告；空交集不建立数据源连接。"""

from datetime import datetime
from pathlib import Path
from typing import Any

from aiops_diagnostics.common.config import Settings
from aiops_diagnostics.common.scalar_rules import DEFAULT_DISPLAY_TIMEZONE, now_utc
from aiops_diagnostics.data.periodic_availability_source import read_baseline
from aiops_diagnostics.data.sources import scoped_mysql_source
from aiops_diagnostics.identity.query_scope import resolve_query_scope
from aiops_diagnostics.identity.scope_context import ScopeContext
from aiops_diagnostics.operator.ops_analysis_runner import intersect_sites
from aiops_diagnostics.operator.periodic_availability import build_report
from aiops_diagnostics.operator.periodic_availability_attribution import (
    AttributionOutcome,
    run_ai_attribution,
)
from aiops_diagnostics.operator.periodic_availability_report import assemble_periodic_report


class InvalidPeriodicWindowError(ValueError):
    pass


def compute_report(
    runtime: Any,
    caller: ScopeContext,
    *,
    period_type: str,
    site_ids: tuple[str, ...] | None,
    window_start: datetime,
    window_end: datetime,
    language="zh",
    display_timezone: str = DEFAULT_DISPLAY_TIMEZONE,
) -> dict[str, Any]:
    scope = resolve_query_scope(caller)
    sites = intersect_sites(site_ids, scope.site_ids) if scope.user_id is None else ()
    current = now_utc()
    if window_start >= current:
        raise InvalidPeriodicWindowError("报告时间窗尚未开始")
    window = dict(period_type=period_type, window_start=window_start, window_end=window_end, as_of=current)
    if sites == ():
        report = build_report(assets=[], orders=[], faults=[], offline=[], **window)
        report["reason_code"] = "SCOPE_EMPTY"
        outcome = AttributionOutcome("skipped_no_anomalies")
    else:
        with scoped_mysql_source(runtime.diagnostic_settings, scope) as mysql:
            rows = read_baseline(mysql, sites, window_start, window_end)
            report = build_report(**rows, **window)
            gateway = getattr(runtime, "gateway_settings", None)
            if not (
                report["effective_abnormal_orders"]
                or report["effective_abnormal_events"]
                or report["sub_health_candidates"]
                or any(
                    s["unrecovered_hardware_faults"] or s["continuously_offline_devices"]
                    for s in report["sites"]
                )
            ):
                outcome = AttributionOutcome("skipped_no_anomalies")
            elif getattr(gateway, "role", "") == "customer-edge":
                outcome = AttributionOutcome("skipped_customer_edge")
            else:
                settings = getattr(runtime.diagnostic_settings, "agent", None)
                config = getattr(gateway, "server_config_file", None)
                if config:
                    try:
                        if Path(config).is_file():
                            settings = Settings.from_config(Path(config)).agent
                    except (ValueError, OSError, RuntimeError, TypeError):
                        pass
                outcome = run_ai_attribution(
                    baseline=report,
                    mysql_source=mysql,
                    site_ids=sites,
                    agent_settings=settings,
                    language=language,
                )
    return assemble_periodic_report(
        report,
        outcome,
        language=language,
        tenant_id=getattr(scope, "tenant_id", None),
        timezone=display_timezone,
        requested_site_ids=site_ids,
    )
