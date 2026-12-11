"""充电健康报告作业与管家运维分析报告卡路由。"""

from __future__ import annotations

from typing import Any, Literal
from urllib.parse import quote

from fastapi import Depends, FastAPI, Query, Response, status

from aiops_diagnostics.common.scalar_rules import format_stored_time, now_utc
from aiops_diagnostics.conversation.faq import PLATFORM_OPERATOR
from aiops_diagnostics.gateway.dependencies import GatewayDeps, request_language, request_timezone
from aiops_diagnostics.gateway.errors import StandardAPIError
from aiops_diagnostics.gateway.schemas import (
    HealthReportJobRequest,
    OperationsAnalysisRequest,
    PeriodicAvailabilityReportRequest,
    PeriodicReportExportRequest,
)
from aiops_diagnostics.identity.scope_context import ScopeContext
from aiops_diagnostics.operator.download_center import DownloadCenterError
from aiops_diagnostics.operator.periodic_availability_runner import InvalidPeriodicWindowError
from aiops_diagnostics.operator.periodic_report_copy import report_copy, report_language
from aiops_diagnostics.operator.periodic_report_export import (
    periodic_file_url,
    render_periodic_availability_report,
)
from aiops_diagnostics.operator.periodic_report_preview import (
    MAX_PREVIEW_PAGE_SIZE,
    PREVIEW_REGION_FILTER_SECTIONS,
)


def register(app: FastAPI, context: Any, deps: GatewayDeps, api: Any) -> None:

    def operator_caller(
        identity: tuple[ScopeContext, Any] = Depends(deps.operator_diagnosis_identity),  # noqa: B008
    ) -> ScopeContext:
        caller, decision = identity
        if str(decision.platform) != PLATFORM_OPERATOR:
            raise StandardAPIError(
                status.HTTP_403_FORBIDDEN,
                "OPERATOR_ENTRY_REQUIRED",
                "operator entry required",
            )
        return caller

    @app.post("/v1/health-report-jobs", status_code=status.HTTP_202_ACCEPTED)
    def create_health_report_job(
        payload: HealthReportJobRequest,
        caller: ScopeContext = Depends(deps.authenticated_caller),  # noqa: B008
        language: str = Depends(request_language),  # noqa: B008
    ) -> dict[str, Any]:
        verdict = api._order_authorization(context, caller, payload.order_no)
        if verdict == api.UNAVAILABLE:
            raise StandardAPIError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "ORDER_AUTHORIZATION_UNAVAILABLE",
                "order authorization unavailable",
                retryable=True,
            )
        if verdict == api.NOT_OWNED:
            raise StandardAPIError(
                status.HTTP_404_NOT_FOUND,
                "ORDER_NOT_FOUND",
                "order not found",
            )
        try:
            job = context.runtime.start_health_report(caller, payload.order_no, language=language)
        except (ValueError, RuntimeError) as exc:
            raise api._runtime_unavailable(
                "REPORT_JOB_UNAVAILABLE", "health report job unavailable", exc
            ) from exc
        return api._health_job_response(job)

    @app.get("/v1/health-report-jobs/{job_id}")
    def get_health_report_job(
        job_id: str,
        caller: ScopeContext = Depends(deps.authenticated_caller),  # noqa: B008
    ) -> dict[str, Any]:
        try:
            job = context.runtime.get_health_report(caller, job_id)
        except (ValueError, RuntimeError) as exc:
            raise api._runtime_unavailable(
                "REPORT_JOB_UNAVAILABLE", "health report job unavailable", exc
            ) from exc
        if job is None:
            raise StandardAPIError(
                status.HTTP_404_NOT_FOUND,
                "REPORT_JOB_NOT_FOUND",
                "health report job not found",
            )
        return api._health_job_response(job)

    @app.post("/v1/standard/analyses", status_code=status.HTTP_202_ACCEPTED)
    def create_operations_analysis(
        payload: OperationsAnalysisRequest,
        caller: ScopeContext = Depends(operator_caller),  # noqa: B008
        language: str = Depends(request_language),  # noqa: B008
    ) -> dict[str, Any]:
        """管家端专用运维分析面：站点集合 + 时间窗 → 一张确定性报告卡。"""
        site_ids = tuple(payload.site_ids) if payload.site_ids is not None else None
        try:
            if payload.card == "failure_rate":
                job = context.runtime.start_operations_analysis(
                    caller,
                    site_ids=site_ids,
                    window_start=format_stored_time(payload.window_start),
                    window_end=format_stored_time(payload.window_end),
                    language=language,
                )
            else:
                job = context.runtime.start_operations_card(
                    caller,
                    card=payload.card,
                    site_ids=site_ids,
                    window_start=format_stored_time(payload.window_start),
                    window_end=format_stored_time(payload.window_end),
                    language=language,
                )
        except (ValueError, RuntimeError) as exc:
            raise api._runtime_unavailable("ANALYSIS_UNAVAILABLE", "analysis unavailable", exc) from exc
        return api._analysis_job_response(job, language)

    @app.get("/v1/standard/analyses/{analysis_id}")
    def get_operations_analysis(
        analysis_id: str,
        caller: ScopeContext = Depends(operator_caller),  # noqa: B008
        language: str = Depends(request_language),  # noqa: B008
    ) -> dict[str, Any]:
        try:
            job = context.runtime.get_operations_analysis(caller, analysis_id)
        except (ValueError, RuntimeError) as exc:
            raise api._runtime_unavailable("ANALYSIS_UNAVAILABLE", "analysis unavailable", exc) from exc
        if job is None:
            raise StandardAPIError(
                status.HTTP_404_NOT_FOUND,
                "ANALYSIS_NOT_FOUND",
                "analysis not found",
            )
        return api._analysis_job_response(job, language)

    @app.post("/v1/site-ops/availability-reports", status_code=status.HTTP_202_ACCEPTED)
    def start_periodic_report(
        payload: PeriodicAvailabilityReportRequest,
        caller: ScopeContext = Depends(operator_caller),  # noqa: B008
        language: str = Depends(request_language),  # noqa: B008
        timezone: str = Depends(request_timezone),  # noqa: B008
    ) -> dict[str, Any]:
        if payload.window_start >= now_utc():
            raise StandardAPIError(422, "INVALID_TIME_WINDOW", "报告时间窗尚未开始")
        display_timezone = payload.timezone or timezone
        try:
            job = context.runtime.start_periodic_availability_report(
                caller,
                period_type=payload.period_type,
                site_ids=tuple(payload.site_ids) if payload.site_ids is not None else None,
                window_start=payload.window_start,
                window_end=payload.window_end,
                language=language,
                display_timezone=display_timezone,
                **(
                    {"export_format": payload.export_format, "download_center": context.download_center}
                    if payload.export_format
                    else {}
                ),
            )
        except InvalidPeriodicWindowError as exc:
            raise StandardAPIError(422, "INVALID_TIME_WINDOW", "报告时间窗尚未开始") from exc
        except (ValueError, RuntimeError) as exc:
            raise api._runtime_unavailable("PERIODIC_REPORT_UNAVAILABLE", "report unavailable", exc) from exc
        return api._periodic_report_response(job, language)

    @app.get("/v1/site-ops/availability-reports/{report_id}")
    def get_periodic_report(
        report_id: str,
        view: Literal["full", "preview"] = "full",
        section: Literal[
            "summary",
            "dispatch",
            "p0",
            "p1",
            "p2",
            "fake_online_sites",
            "single_site_piles",
            "subhealthy_devices",
            "batches",
        ]
        | None = None,
        group: str | None = None,
        region: str | None = None,
        q: str | None = None,
        page: int | None = Query(default=None, ge=1),
        page_size: int | None = Query(default=None, ge=1, le=MAX_PREVIEW_PAGE_SIZE),
        caller: ScopeContext = Depends(operator_caller),  # noqa: B008
        language: str = Depends(request_language),  # noqa: B008
    ) -> dict[str, Any]:
        if section is None and any(v is not None for v in (group, region, q, page, page_size)):
            raise StandardAPIError(
                422,
                "INVALID_PREVIEW_QUERY",
                "section is required when filtering or paginating preview",
            )
        if region is not None and region.strip() and section not in PREVIEW_REGION_FILTER_SECTIONS:
            raise StandardAPIError(
                422,
                "INVALID_PREVIEW_QUERY",
                f"region filter is not supported for section {section}",
            )
        return api._periodic_report_response(
            scoped_report(caller, report_id),
            language,
            view="preview" if section is not None else view,
            store=context.store,
            scope_fingerprint=caller.scope_fingerprint,
            section=section,
            group=group,
            region=region,
            q=q,
            page=page,
            page_size=page_size,
        )

    def scoped_report(caller, report_id):
        try:
            job = context.runtime.get_periodic_availability_report(caller, report_id)
        except (ValueError, RuntimeError) as exc:
            raise api._runtime_unavailable("PERIODIC_REPORT_UNAVAILABLE", "report unavailable", exc) from exc
        if job is None:
            raise StandardAPIError(status.HTTP_404_NOT_FOUND, "PERIODIC_REPORT_NOT_FOUND", "report not found")
        return job

    def report_file(job, report_id, fmt):
        if job["status"] != "completed" or job.get("result") is None:
            raise StandardAPIError(409, "REPORT_NOT_READY", "周期报告尚未完成")
        return render_periodic_availability_report(
            report_id=report_id,
            period_type=job["card"],
            window_start=job["window_start"],
            window_end=job["window_end"],
            result=job["result"],
            site_ids=job.get("site_ids"),
            fmt=fmt,
            language=job.get("language"),
        )

    @app.post("/v1/site-ops/availability-reports/{report_id}/export")
    def export_report(
        report_id: str,
        payload: PeriodicReportExportRequest,
        response: Response,
        caller: ScopeContext = Depends(operator_caller),  # noqa: B008
    ) -> dict[str, Any]:
        job = scoped_report(caller, report_id)
        name, mime, data = report_file(job, report_id, payload.format)
        copy = report_copy(report_language(job["result"], job.get("language")))
        user_id = str(caller.subject.b_user_id or "")
        try:
            _, record_id = context.download_center.upload_and_register_export(
                tenant_id=caller.effective_tenant_id,
                user_id=user_id,
                username=user_id or "operator",
                file_name=name,
                file_bytes=data,
                content_type=mime,
                pending_result=copy["pending"],
                failed_result=copy["failed"],
                success_result=copy["success"],
            )
        except DownloadCenterError as exc:
            raise StandardAPIError(exc.http_status, exc.code, exc.message, retryable=exc.retryable) from exc
        meta = context.store.update_periodic_export_meta(
            report_id,
            status="ready",
            format=payload.format,
            download_center_record_id=record_id,
            file_name=name,
        )
        response.headers["Cache-Control"] = "no-store"
        return {
            "report_id": report_id,
            "direction": -1,
            **meta,
            "file_download_url": periodic_file_url(report_id, payload.format),
        }

    @app.get("/v1/site-ops/availability-reports/{report_id}/file")
    def download_report(
        report_id: str,
        format: Literal["docx", "xlsx", "pdf", "html"] = "docx",
        caller: ScopeContext = Depends(operator_caller),  # noqa: B008
    ) -> Response:
        name, mime, data = report_file(scoped_report(caller, report_id), report_id, format)
        disposition = f"attachment; filename=report.{format}; filename*=UTF-8''{quote(name, safe='')}"
        headers = {"Cache-Control": "no-store", "Content-Disposition": disposition}
        if format == "html":
            headers["Content-Security-Policy"] = (
                "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:;"
            )
        return Response(content=data, media_type=mime, headers=headers)
