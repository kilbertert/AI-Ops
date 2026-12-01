"""客户数据只读批量测试集执行器（ZT-13265）。

面向真实客户环境（如 41 优链充、jiejia 捷佳等）执行两类零写入、脱敏回放评估：
1. **问题订单批量查询（``problem-orders``）**：严格只筛选非测试且处于异常状态（``status IN (2, 3, 5)``）
   的订单，逐单核验只读订单取数、停止原因分类与可选 HTTP 网关接口（默认
   ``GET /v1/orders/{order_no}/access``），严禁回放正常单、测试单或缺失 ``is_test`` 标记的订单。
2. **按场地批量场地运维接口（``site-ops``）**：按租户下运营场站逐站运行既有 ``/v1/standard/analyses``
   四卡（``failure_rate`` / ``offline`` / ``fault_code`` / ``payment``）或新周期可用报告接口
   ``/v1/site-ops/availability-reports``（HTTP 模式），亦支持离线/边缘主机本地只读直算模式。

安全与隐私红线：
- 纯只读，不修改任何订单、设备、配置或生产数据库；
- 凭据仅从环境变量读取（``--bearer-env``），禁止出现在 CLI 参数或日志中；
- 输出 JSON/Markdown 报告中所有订单号一律以 ``sha256:<10位十六进制>`` 脱敏，
  不输出场站明文名称、手机号、车牌、VIN 或正文凭据。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

PROBLEM_ORDER_STATUSES: frozenset[int] = frozenset({2, 3, 5})
STANDARD_ANALYSIS_CARDS: tuple[str, ...] = ("failure_rate", "offline", "fault_code", "payment")
SITE_OPS_TARGETS: frozenset[str] = frozenset({"standard-analyses", "periodic-availability"})
VALID_MODES: frozenset[str] = frozenset({"problem-orders", "site-ops", "all"})
VALID_PERIOD_TYPES: frozenset[str] = frozenset({"daily", "weekly", "monthly"})
TERMINAL_JOB_STATUSES: frozenset[str] = frozenset(
    {"completed", "inconclusive", "failed", "cancelled", "expired"}
)
SUCCESS_JOB_STATUSES: frozenset[str] = frozenset({"completed", "inconclusive"})
PERIODIC_AI_DIAGNOSIS_STATUSES: frozenset[str] = frozenset(
    {
        "completed",
        "skipped_no_anomalies",
        "skipped_customer_edge",
        "degraded_model_unavailable",
        "degraded_timeout_or_budget",
    }
)

_NORMAL_BUSINESS_STOP_MARKERS: tuple[str, ...] = (
    "余额不足",
    "用户手动停止",
    "用户主动停止",
    "APP 远程停止",
    "充满自停",
    "充满自动停止",
    "正常停止",
    "正常结束",
)


def hash_order_no(order_no: str) -> str:
    """将订单号不可逆脱敏为短 SHA-256 标识，确保批量回执不含明文客户单号。"""
    digest = hashlib.sha256(order_no.strip().encode("utf-8")).hexdigest()[:10]
    return f"sha256:{digest}"


def is_problem_order(row: Mapping[str, Any], *, exclude_business_stops: bool = False) -> bool:
    """判定单条订单记录是否属于允许进入批量测试集的问题订单（Fail-Closed）。

    严格规则：
    - 必须存在非空 ``order_no``；
    - 必须显式声明为非测试订单（``is_test`` 严格为 ``0`` / ``"0"`` / ``False``，
      缺失或 ``None`` 一律拒收）；
    - ``status`` 必须是 ``PROBLEM_ORDER_STATUSES``（2/3/5）中的整数或其字符串形式；
    - 当 ``exclude_business_stops=True`` 时，额外剔除余额不足与正常业务停机。
    """
    order_no = str(row.get("order_no") or "").strip()
    if not order_no:
        return False
    is_test_raw = row.get("is_test")
    if isinstance(is_test_raw, bool):
        if is_test_raw:
            return False
    elif not isinstance(is_test_raw, (int, str)) or is_test_raw not in (0, "0"):
        return False
    status_raw = row.get("status")
    if isinstance(status_raw, bool) or not isinstance(status_raw, (int, str)):
        return False
    try:
        status = int(status_raw)
    except (TypeError, ValueError):
        return False
    if status not in PROBLEM_ORDER_STATUSES:
        return False
    if exclude_business_stops:
        if row.get("balance_insufficient_stop") in (1, "1", True):
            return False
        stopped_text = str(row.get("stopped_reason_content") or "")
        if any(marker in stopped_text for marker in _NORMAL_BUSINESS_STOP_MARKERS):
            return False
    return True


def filter_problem_orders(
    rows: Iterable[Mapping[str, Any]],
    *,
    max_orders: int = 50,
    exclude_business_stops: bool = False,
) -> list[dict[str, Any]]:
    """按严格问题单口径过滤并去重，受 ``max_orders`` 上限约束。"""
    if isinstance(max_orders, bool) or max_orders <= 0:
        raise ValueError("max_orders must be a positive integer")
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        if not is_problem_order(row, exclude_business_stops=exclude_business_stops):
            continue
        order_no = str(row["order_no"]).strip()
        if order_no in seen:
            continue
        seen.add(order_no)
        selected.append(dict(row))
        if len(selected) >= max_orders:
            break
    return selected


def _validate_positive_int(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _validate_non_negative_int(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


def _percentile(values: Sequence[float], ratio: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(len(ordered) * ratio + 0.999999) - 1))
    return round(ordered[idx], 2)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """拒绝 3xx 重定向，防止 Authorization Bearer 凭据被转发到非预期主机。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())
_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})


def _validate_gateway_url(gateway_url: str) -> str:
    base = gateway_url.strip().rstrip("/")
    if not base:
        raise ValueError("gateway_url is required for HTTP mode")
    parsed = urllib.parse.urlsplit(base)
    if parsed.scheme == "https" and parsed.hostname:
        return base
    if parsed.scheme == "http" and (parsed.hostname or "").lower() in _LOOPBACK_HOSTS:
        return base
    raise ValueError("gateway_url must use https:// (or http:// on loopback only) to protect bearer tokens")


def _http_json(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str],
    body: Mapping[str, Any] | None = None,
    timeout: float = 20.0,
) -> tuple[int, dict[str, Any]]:
    encoded = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req_headers = dict(headers)
    if encoded is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=encoded, headers=req_headers, method=method)
    try:
        with _NO_REDIRECT_OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if not raw.strip():
                return resp.status, {}
            try:
                parsed = json.loads(raw)
            except ValueError:
                return 0, {"error": {"code": "INVALID_JSON_RESPONSE"}}
            return resp.status, parsed if isinstance(parsed, dict) else {"raw_type": type(parsed).__name__}
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            return exc.code, {"error": {"code": "REDIRECT_REFUSED"}}
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except ValueError:
            parsed = {"error": {"code": f"HTTP_{exc.code}"}}
        return exc.code, parsed if isinstance(parsed, dict) else {"error": {"code": f"HTTP_{exc.code}"}}
    except TimeoutError:
        return 0, {"error": {"code": "TRANSPORT_TIMEOUT"}}
    except urllib.error.URLError as exc:
        code = "TRANSPORT_TIMEOUT" if isinstance(exc.reason, TimeoutError) else "TRANSPORT_ERROR"
        return 0, {"error": {"code": code}}


def _poll_until_terminal(
    poll_url: str,
    *,
    headers: Mapping[str, str],
    timeout_seconds: float,
    poll_interval_seconds: float = 0.5,
) -> tuple[int, dict[str, Any]]:
    deadline = time.monotonic() + max(1.0, timeout_seconds)
    last_status = 0
    last_body: dict[str, Any] = {}
    while (remaining := deadline - time.monotonic()) > 0:
        last_status, last_body = _http_json("GET", poll_url, headers=headers, timeout=min(15.0, remaining))
        remaining = deadline - time.monotonic()
        if last_status == 0 and last_body.get("error") == {"code": "TRANSPORT_TIMEOUT"} and remaining <= 0:
            return last_status, {"status": "poll_timeout"}
        job_status = str(last_body.get("status") or "").lower()
        if last_status != 200 or job_status in TERMINAL_JOB_STATUSES:
            return last_status, last_body
        if remaining <= 0:
            break
        time.sleep(min(max(0.05, poll_interval_seconds), remaining))
    return last_status, {**last_body, "status": "poll_timeout"}


def run_problem_order_http_batch(
    orders: Sequence[Mapping[str, Any]],
    *,
    gateway_url: str,
    headers: Mapping[str, str],
    endpoint: str = "/v1/orders/{order_no}/access",
    delay_ms: int = 100,
    timeout_seconds: float = 20.0,
) -> dict[str, Any]:
    """经只读 HTTP 网关端点批量执行问题订单查询并返回脱敏聚合回执。"""
    base = gateway_url.strip().rstrip("/")
    if not base:
        raise ValueError("gateway_url is required for HTTP mode")
    _validate_non_negative_int(delay_ms, "delay_ms")
    latencies_ms: list[float] = []
    status_counts: Counter[str] = Counter()
    error_codes: Counter[str] = Counter()
    order_status_breakdown: Counter[str] = Counter()
    results: list[dict[str, Any]] = []

    for index, row in enumerate(orders):
        order_no = str(row["order_no"]).strip()
        encoded_order_no = urllib.parse.quote(order_no, safe="")
        order_status_breakdown[str(row.get("status"))] += 1
        started = time.perf_counter()
        url = f"{base}{endpoint.format(order_no=encoded_order_no)}"
        http_status, body = _http_json("GET", url, headers=headers, timeout=timeout_seconds)
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        latencies_ms.append(elapsed_ms)
        status_counts[str(http_status)] += 1
        ok = 200 <= http_status < 300
        err_code = None
        if not ok:
            err_obj = body.get("error") if isinstance(body.get("error"), dict) else {}
            err_code = str(err_obj.get("code") or f"HTTP_{http_status}")
            error_codes[err_code] += 1
        results.append(
            {
                "order_hash": hash_order_no(order_no),
                "order_status": int(row["status"]),
                "site_id": str(row.get("site_id") or ""),
                "http_status": http_status,
                "ok": ok,
                "error_code": err_code,
                "latency_ms": elapsed_ms,
            }
        )
        if delay_ms > 0 and index + 1 < len(orders):
            time.sleep(delay_ms / 1000.0)

    passed = sum(1 for item in results if item["ok"])
    return {
        "mode": "problem-orders",
        "transport": "http",
        "endpoint": endpoint,
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "order_status_breakdown": dict(order_status_breakdown),
        "http_status_counts": dict(status_counts),
        "error_codes": dict(error_codes),
        "latency_ms": {
            "p50": round(statistics.median(latencies_ms), 2) if latencies_ms else None,
            "p95": _percentile(latencies_ms, 0.95),
            "max": max(latencies_ms) if latencies_ms else None,
        },
        "samples": results,
    }


def run_site_ops_http_batch(
    sites: Sequence[Mapping[str, Any]],
    *,
    gateway_url: str,
    headers: Mapping[str, str],
    target: str = "standard-analyses",
    cards: Sequence[str] = STANDARD_ANALYSIS_CARDS,
    period_type: str = "weekly",
    window_start: str,
    window_end: str,
    delay_ms: int = 100,
    timeout_seconds: float = 30.0,
) -> dict[str, Any]:
    """按场地批量调用既有 ``/v1/standard/analyses`` 或新 ``/v1/site-ops/availability-reports``。"""
    if target not in SITE_OPS_TARGETS:
        raise ValueError(f"unsupported site-ops target: {target!r}")
    if period_type not in VALID_PERIOD_TYPES:
        raise ValueError(f"unsupported period_type: {period_type!r}")
    _validate_non_negative_int(delay_ms, "delay_ms")
    if target == "standard-analyses" and (
        not cards or any(card not in STANDARD_ANALYSIS_CARDS for card in cards)
    ):
        raise ValueError(f"cards must be a non-empty subset of {STANDARD_ANALYSIS_CARDS!r}")
    base = gateway_url.strip().rstrip("/")
    if not base:
        raise ValueError("gateway_url is required for HTTP mode")

    validated_sites: list[str] = []
    for idx, site in enumerate(sites):
        site_id = str(site.get("site_id") or site.get("id") or "").strip()
        if not site_id:
            raise ValueError(f"site row at index {idx} is missing non-empty site_id/id")
        validated_sites.append(site_id)

    latencies_ms: list[float] = []
    error_codes: Counter[str] = Counter()
    results: list[dict[str, Any]] = []

    work_units: list[tuple[str, str]] = (
        [(site_id, card) for site_id in validated_sites for card in cards]
        if target == "standard-analyses"
        else [(site_id, period_type) for site_id in validated_sites]
    )

    for index, (site_id, unit) in enumerate(work_units):
        started = time.perf_counter()
        if target == "standard-analyses":
            post_url = f"{base}/v1/standard/analyses"
            payload: dict[str, Any] = {
                "card": unit,
                "site_ids": [site_id],
                "window_start": window_start,
                "window_end": window_end,
            }
            id_key = "analysis_id"
            poll_prefix = f"{base}/v1/standard/analyses"
        else:
            post_url = f"{base}/v1/site-ops/availability-reports"
            payload = {
                "period_type": unit,
                "site_ids": [site_id],
                "window_start": window_start,
                "window_end": window_end,
            }
            id_key = "report_id"
            poll_prefix = f"{base}/v1/site-ops/availability-reports"

        post_status, post_body = _http_json("POST", post_url, headers=headers, body=payload, timeout=15.0)
        job_id = str(post_body.get(id_key) or "").strip()
        final_status = str(post_body.get("status") or "").lower()
        poll_http_status = post_status
        final_body = post_body
        if post_status in (200, 202) and job_id and final_status not in TERMINAL_JOB_STATUSES:
            poll_http_status, final_body = _poll_until_terminal(
                f"{poll_prefix}/{urllib.parse.quote(job_id, safe='')}",
                headers=headers,
                timeout_seconds=timeout_seconds,
            )
            final_status = str(final_body.get("status") or "").lower()

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        latencies_ms.append(elapsed_ms)
        ok = post_status in (200, 202) and poll_http_status == 200 and final_status in SUCCESS_JOB_STATUSES
        err_code = None
        if not ok:
            err_obj = final_body.get("error") if isinstance(final_body.get("error"), dict) else {}
            err_code = str(
                err_obj.get("code")
                or final_body.get("error_code")
                or final_status
                or f"HTTP_{poll_http_status}"
            )
            error_codes[err_code] += 1
        sample = {
            "site_id": site_id,
            "target": target,
            "unit": unit,
            "post_http_status": post_status,
            "poll_http_status": poll_http_status,
            "job_status": final_status or "unknown",
            "ok": ok,
            "error_code": err_code,
            "latency_ms": elapsed_ms,
        }
        if target == "periodic-availability":
            # Use the accepted POST's ID even when polling times out or fails.
            sample["report_id"] = (
                job_id
                if post_status in (200, 202) and isinstance(post_body.get(id_key), str) and job_id
                else None
            )
            report = final_body.get("result")
            diagnosis_status = (
                report.get("ai_diagnosis_status")
                if poll_http_status == 200 and final_status == "completed" and isinstance(report, dict)
                else None
            )
            sample["ai_diagnosis_status"] = (
                diagnosis_status
                if isinstance(diagnosis_status, str) and diagnosis_status in PERIODIC_AI_DIAGNOSIS_STATUSES
                else None
            )
        results.append(sample)
        if delay_ms > 0 and index + 1 < len(work_units):
            time.sleep(delay_ms / 1000.0)

    passed = sum(1 for item in results if item["ok"])
    return {
        "mode": "site-ops",
        "transport": "http",
        "target": target,
        "window_start": window_start,
        "window_end": window_end,
        "sites_evaluated": len({item["site_id"] for item in results}),
        "total_calls": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "error_codes": dict(error_codes),
        "latency_ms": {
            "p50": round(statistics.median(latencies_ms), 2) if latencies_ms else None,
            "p95": _percentile(latencies_ms, 0.95),
            "max": max(latencies_ms) if latencies_ms else None,
        },
        "samples": results,
    }


def run_local_readonly_batch(
    *,
    tenant_id: str,
    mode: str = "all",
    max_orders: int = 30,
    max_sites: int = 20,
    window_days: int = 7,
    delay_ms: int = 0,
    exclude_business_stops: bool = False,
) -> dict[str, Any]:
    """在目标只读主机/容器内直接调用本仓只读数据层与确定性分类/聚合引擎执行批量评估。"""
    cleaned_tenant = tenant_id.strip()
    if not cleaned_tenant:
        raise ValueError("tenant_id must be non-empty")
    if mode not in VALID_MODES:
        raise ValueError(f"unsupported mode: {mode!r}")
    _validate_positive_int(max_orders, "max_orders")
    _validate_positive_int(max_sites, "max_sites")
    _validate_positive_int(window_days, "window_days")
    _validate_non_negative_int(delay_ms, "delay_ms")

    from aiops_diagnostics.data.sources import scoped_mysql_source
    from aiops_diagnostics.gateway.gateway_config import GatewayServerSettings
    from aiops_diagnostics.health.rules import classify_stop_reason
    from aiops_diagnostics.identity.query_scope import QueryScope
    from aiops_diagnostics.operator.ops_analysis import (
        REASON_SCOPE_EMPTY,
        AnalysisAggregate,
        FaultCodeAggregate,
        OfflineAggregate,
        PaymentAggregate,
        build_failure_rate_contract,
        build_fault_code_contract,
        build_offline_contract,
        build_payment_contract,
    )

    gs = GatewayServerSettings.from_env()
    ds = gs.load_data_sources()
    tz_name = (ds.mysql.timezone or "Asia/Shanghai").strip() or "Asia/Shanghai"
    db_tz = ZoneInfo(tz_name)
    now_dt = datetime.now(UTC)
    window_end = now_dt
    window_start = now_dt - timedelta(days=window_days)
    window_start_sql = window_start.astimezone(db_tz).strftime("%Y-%m-%d %H:%M:%S")
    window_end_sql = window_end.astimezone(db_tz).strftime("%Y-%m-%d %H:%M:%S")

    report: dict[str, Any] = {
        "environment": gs.execution_environment or "unknown",
        "tenant_id": cleaned_tenant,
        "generated_at": now_dt.isoformat(),
        "window": {"start": window_start.isoformat(), "end": window_end.isoformat()},
        "readonly_verified": True,
    }

    discovery_scope = QueryScope(tenant_id=cleaned_tenant, site_ids=None, user_id=None)
    if mode in ("problem-orders", "all"):
        with scoped_mysql_source(ds, discovery_scope) as scoped:
            with scoped._cursor() as cur:
                cur.execute(
                    "SELECT order_no, status, site_id, device_code, child_device_code, device_protocol, "
                    "stopped_reason_code, stopped_reason_content, balance_insufficient_stop, is_test, "
                    "created_time, stop_time, electricity "
                    "FROM ch_order_info "
                    "WHERE tenant_id = %s AND is_test = 0 AND status IN (2, 3, 5) "
                    "AND created_time >= %s AND created_time < %s "
                    "ORDER BY created_time DESC LIMIT %s",
                    (cleaned_tenant, window_start_sql, window_end_sql, max_orders * 3),
                )
                raw_rows = list(cur.fetchall())
            selected = filter_problem_orders(
                raw_rows,
                max_orders=max_orders,
                exclude_business_stops=exclude_business_stops,
            )
            latencies_ms: list[float] = []
            status_breakdown: Counter[str] = Counter()
            classification_counts: Counter[str] = Counter()
            po_error_codes: Counter[str] = Counter()
            samples: list[dict[str, Any]] = []
            for index, row in enumerate(selected):
                order_no = str(row["order_no"]).strip()
                started = time.perf_counter()
                found = False
                err_code = None
                cls_label = "error"
                try:
                    fetched = scoped.get_orders(order_no)
                    found = len(fetched) == 1
                    if not found:
                        err_code = "ORDER_NOT_FOUND"
                        po_error_codes[err_code] += 1
                    stop = classify_stop_reason(
                        str(row.get("device_protocol") or ""),
                        row.get("stopped_reason_code"),
                        str(row.get("stopped_reason_content") or ""),
                        language="zh",
                    )
                    cls_label = (
                        "abnormal"
                        if stop.abnormal is True
                        else "normal_business_stop"
                        if stop.abnormal is False
                        else "attention_or_unknown"
                    )
                except Exception as exc:  # noqa: BLE001
                    err_code = exc.__class__.__name__
                    po_error_codes[err_code] += 1
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
                latencies_ms.append(elapsed_ms)
                status_breakdown[str(row.get("status"))] += 1
                classification_counts[cls_label] += 1
                samples.append(
                    {
                        "order_hash": hash_order_no(order_no),
                        "order_status": int(row["status"]),
                        "site_id": str(row.get("site_id") or ""),
                        "ok": found,
                        "error_code": err_code,
                        "stop_classification": cls_label,
                        "latency_ms": elapsed_ms,
                    }
                )
                if delay_ms > 0 and index + 1 < len(selected):
                    time.sleep(delay_ms / 1000.0)
        passed = sum(1 for item in samples if item["ok"])
        report["problem_orders"] = {
            "mode": "problem-orders",
            "transport": "local-readonly",
            "candidate_rows_scanned": len(raw_rows),
            "total": len(samples),
            "passed": passed,
            "failed": len(samples) - passed,
            "error_codes": dict(po_error_codes),
            "order_status_breakdown": dict(status_breakdown),
            "stop_classification_breakdown": dict(classification_counts),
            "latency_ms": {
                "p50": round(statistics.median(latencies_ms), 2) if latencies_ms else None,
                "p95": _percentile(latencies_ms, 0.95),
                "max": max(latencies_ms) if latencies_ms else None,
            },
            "samples": samples,
        }

    if mode in ("site-ops", "all"):
        with scoped_mysql_source(ds, discovery_scope) as scoped_sites, scoped_sites._cursor() as cur:
            cur.execute(
                "SELECT id FROM ch_site WHERE tenant_id = %s ORDER BY id ASC LIMIT %s",
                (cleaned_tenant, max_sites),
            )
            sites = list(cur.fetchall())

        latencies_ms = []
        site_results: list[dict[str, Any]] = []
        error_codes: Counter[str] = Counter()
        for index, site in enumerate(sites):
            site_id = str(site.get("id") or "").strip()
            if not site_id:
                continue
            scope = QueryScope(tenant_id=cleaned_tenant, site_ids=(site_id,), user_id=None)
            started = time.perf_counter()
            card_outcomes: dict[str, str] = {}
            ok = True
            err_code = None
            try:
                with scoped_mysql_source(ds, scope) as scoped:
                    devices_total = scoped.count_devices((site_id,))

                    order_agg_raw = scoped.aggregate_order_statuses(
                        (site_id,), window_start_sql, window_end_sql
                    )
                    if order_agg_raw is None:
                        fr = build_failure_rate_contract(
                            AnalysisAggregate(0, 0, 0, ()),
                            None,
                            language="zh",
                            site_ids=(site_id,),
                            window_start=window_start,
                            window_end=window_end,
                            reason_code=REASON_SCOPE_EMPTY,
                        )
                    else:
                        order_agg = AnalysisAggregate(
                            total=int(order_agg_raw.get("total") or 0),
                            abnormal_ended=int(order_agg_raw.get("abnormal_ended") or 0),
                            normal_ended=int(order_agg_raw.get("normal_ended") or 0),
                            top_sites=tuple(order_agg_raw.get("top_sites") or ()),
                        )
                        fr = build_failure_rate_contract(
                            order_agg,
                            None,
                            language="zh",
                            site_ids=(site_id,),
                            window_start=window_start,
                            window_end=window_end,
                        )
                    card_outcomes["failure_rate"] = str(fr.get("risk") or "unavailable")

                    off_raw = scoped.aggregate_offline_incidents((site_id,), window_start_sql, window_end_sql)
                    if off_raw is None:
                        off_card = build_offline_contract(
                            OfflineAggregate(0, 0, 0, 0, devices_total=devices_total),
                            None,
                            language="zh",
                            site_ids=(site_id,),
                            window_start=window_start,
                            window_end=window_end,
                            reason_code=REASON_SCOPE_EMPTY,
                        )
                    else:
                        off_agg = OfflineAggregate(
                            incidents=int(off_raw.get("incidents") or 0),
                            offline_devices=int(off_raw.get("offline_devices") or 0),
                            open_incidents=int(off_raw.get("open_incidents") or 0),
                            offline_minutes=int(off_raw.get("offline_minutes") or 0),
                            devices_total=devices_total,
                        )
                        off_card = build_offline_contract(
                            off_agg,
                            None,
                            language="zh",
                            site_ids=(site_id,),
                            window_start=window_start,
                            window_end=window_end,
                        )
                    card_outcomes["offline"] = str(off_card.get("risk") or "unavailable")

                    fault_raw = scoped.aggregate_fault_codes((site_id,), window_start_sql, window_end_sql)
                    if fault_raw is None:
                        fault_card = build_fault_code_contract(
                            FaultCodeAggregate(0, 0, (), devices_total=devices_total),
                            None,
                            language="zh",
                            site_ids=(site_id,),
                            window_start=window_start,
                            window_end=window_end,
                            reason_code=REASON_SCOPE_EMPTY,
                        )
                    else:
                        fault_agg = FaultCodeAggregate(
                            total_faults=int(fault_raw.get("total_faults") or 0),
                            faulty_devices=int(fault_raw.get("faulty_devices") or 0),
                            top_codes=tuple(fault_raw.get("top_codes") or ()),
                            devices_total=devices_total,
                        )
                        fault_card = build_fault_code_contract(
                            fault_agg,
                            None,
                            language="zh",
                            site_ids=(site_id,),
                            window_start=window_start,
                            window_end=window_end,
                        )
                    card_outcomes["fault_code"] = str(fault_card.get("risk") or "unavailable")

                    pay_raw = scoped.aggregate_payment_split((site_id,), window_start_sql, window_end_sql)
                    if pay_raw is None:
                        pay_card = build_payment_contract(
                            PaymentAggregate(0, 0, 0, 0, 0),
                            None,
                            language="zh",
                            site_ids=(site_id,),
                            window_start=window_start,
                            window_end=window_end,
                            reason_code=REASON_SCOPE_EMPTY,
                        )
                    else:
                        pay_agg = PaymentAggregate(
                            total=int(pay_raw.get("total") or 0),
                            paid=int(pay_raw.get("paid") or 0),
                            paid_refunded=int(pay_raw.get("paid_refunded") or 0),
                            paid_net=int(pay_raw.get("paid_net") or 0),
                            unpaid=int(pay_raw.get("unpaid") or 0),
                        )
                        pay_card = build_payment_contract(
                            pay_agg,
                            None,
                            language="zh",
                            site_ids=(site_id,),
                            window_start=window_start,
                            window_end=window_end,
                        )
                    card_outcomes["payment"] = str(pay_card.get("risk") or "unavailable")
            except Exception as exc:  # noqa: BLE001
                ok = False
                err_code = exc.__class__.__name__
                error_codes[err_code] += 1
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            latencies_ms.append(elapsed_ms)
            site_results.append(
                {
                    "site_id": site_id,
                    "ok": ok,
                    "error_code": err_code,
                    "cards": card_outcomes,
                    "latency_ms": elapsed_ms,
                }
            )
            if delay_ms > 0 and index + 1 < len(sites):
                time.sleep(delay_ms / 1000.0)
        passed = sum(1 for item in site_results if item["ok"])
        report["site_ops"] = {
            "mode": "site-ops",
            "transport": "local-readonly",
            "target": "standard-analyses",
            "sites_evaluated": len(site_results),
            "passed": passed,
            "failed": len(site_results) - passed,
            "error_codes": dict(error_codes),
            "latency_ms": {
                "p50": round(statistics.median(latencies_ms), 2) if latencies_ms else None,
                "p95": _percentile(latencies_ms, 0.95),
                "max": max(latencies_ms) if latencies_ms else None,
            },
            "samples": site_results,
        }

    return report


def render_markdown_summary(report: Mapping[str, Any]) -> str:
    """将脱敏 JSON 结果渲染为简洁可读的中文验收摘要。"""
    lines = [
        f"# 客户数据批量测试集回执（{report.get('environment', 'unknown')}）",
        "",
        f"- 租户：`{report.get('tenant_id', '')}`",
        f"- 生成时间（UTC）：`{report.get('generated_at', '')}`",
        "",
    ]
    po = report.get("problem_orders")
    if isinstance(po, Mapping):
        po_line = (
            f"- 传输模式：`{po.get('transport')}`，样本数：`{po.get('total')}`，"
            f"通过：`{po.get('passed')}`，失败：`{po.get('failed')}`"
        )
        lines.extend(
            [
                "## 一、问题订单批量查询",
                po_line,
                f"- 状态分布：`{po.get('order_status_breakdown')}`",
                f"- 耗时（ms）：`{po.get('latency_ms')}`",
                "",
            ]
        )
    so = report.get("site_ops")
    if isinstance(so, Mapping):
        so_line = (
            f"- 目标接口：`{so.get('target')}`（`{so.get('transport')}`），"
            f"覆盖场站：`{so.get('sites_evaluated')}`，通过：`{so.get('passed')}`，"
            f"失败：`{so.get('failed')}`"
        )
        lines.extend(
            [
                "## 二、按场地批量场地运维接口",
                so_line,
                f"- 耗时（ms）：`{so.get('latency_ms')}`",
                "",
            ]
        )
    return "\n".join(lines)


def _load_json_rows(path: Path) -> list[dict[str, Any]]:
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return []
    if raw.startswith("["):
        data = json.loads(raw)
        if not isinstance(data, list):
            raise ValueError(f"Expected JSON list in {path}")
        return [dict(item) for item in data if isinstance(item, Mapping)]
    rows: list[dict[str, Any]] = []
    for line in raw.splitlines():
        text = line.strip()
        if not text:
            continue
        item = json.loads(text)
        if isinstance(item, Mapping):
            rows.append(dict(item))
    return rows


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only batch evaluation runner for problem orders and per-site ops APIs (ZT-13265)."
    )
    parser.add_argument("--mode", choices=sorted(VALID_MODES), default="all")
    parser.add_argument("--transport", choices=("local-readonly", "http"), default="local-readonly")
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--gateway-url", default="")
    parser.add_argument("--bearer-env", default="AIOPS_EVAL_BEARER")
    parser.add_argument("--site-ops-target", choices=sorted(SITE_OPS_TARGETS), default="standard-analyses")
    parser.add_argument("--period-type", choices=sorted(VALID_PERIOD_TYPES), default="weekly")
    parser.add_argument("--orders-file", type=Path, default=None)
    parser.add_argument("--sites-file", type=Path, default=None)
    parser.add_argument("--max-orders", type=int, default=30)
    parser.add_argument("--max-sites", type=int, default=20)
    parser.add_argument("--window-days", type=int, default=7)
    parser.add_argument("--delay-ms", type=int, default=100)
    parser.add_argument("--exclude-business-stops", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        if not args.tenant_id.strip():
            raise ValueError("--tenant-id must be non-empty")
        _validate_positive_int(args.max_orders, "--max-orders")
        _validate_positive_int(args.max_sites, "--max-sites")
        _validate_positive_int(args.window_days, "--window-days")
        _validate_non_negative_int(args.delay_ms, "--delay-ms")
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    if args.transport == "local-readonly":
        if args.mode in ("site-ops", "all") and args.site_ops_target != "standard-analyses":
            raise SystemExit(
                "local-readonly transport only supports --site-ops-target standard-analyses; "
                "use --transport http for periodic-availability"
            )
        result = run_local_readonly_batch(
            tenant_id=args.tenant_id,
            mode=args.mode,
            max_orders=args.max_orders,
            max_sites=args.max_sites,
            window_days=args.window_days,
            delay_ms=args.delay_ms,
            exclude_business_stops=args.exclude_business_stops,
        )
    else:
        try:
            gateway_url = _validate_gateway_url(args.gateway_url)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        token = (os.environ.get(args.bearer_env) or "").strip()
        if not token:
            raise SystemExit(f"Missing required bearer token in env var {args.bearer_env}")
        headers = {
            "Authorization": f"Bearer {token}",
            "X-Business-Entry": "operator",
            "Accept-Language": "zh",
        }
        now_dt = datetime.now(UTC)
        window_end = now_dt.isoformat()
        window_start = (now_dt - timedelta(days=args.window_days)).isoformat()
        result = {
            "environment": gateway_url,
            "tenant_id": args.tenant_id.strip(),
            "generated_at": now_dt.isoformat(),
            "window": {"start": window_start, "end": window_end},
            "readonly_verified": True,
        }
        if args.mode in ("problem-orders", "all"):
            if args.orders_file is None:
                raise SystemExit("--orders-file is required for http problem-orders mode")
            selected = filter_problem_orders(
                _load_json_rows(args.orders_file),
                max_orders=args.max_orders,
                exclude_business_stops=args.exclude_business_stops,
            )
            result["problem_orders"] = run_problem_order_http_batch(
                selected,
                gateway_url=gateway_url,
                headers=headers,
                delay_ms=args.delay_ms,
            )
        if args.mode in ("site-ops", "all"):
            if args.sites_file is None:
                raise SystemExit("--sites-file is required for http site-ops mode")
            sites = _load_json_rows(args.sites_file)[: args.max_sites]
            result["site_ops"] = run_site_ops_http_batch(
                sites,
                gateway_url=gateway_url,
                headers=headers,
                target=args.site_ops_target,
                period_type=args.period_type,
                window_start=window_start,
                window_end=window_end,
                delay_ms=args.delay_ms,
            )

    payload_text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload_text + "\n", encoding="utf-8")
        md_path = (
            args.out.with_name(args.out.name + ".md")
            if args.out.suffix.lower() == ".md"
            else args.out.with_suffix(".md")
        )
        md_path.write_text(render_markdown_summary(result) + "\n", encoding="utf-8")
    else:
        print(payload_text)

    total_failed = 0
    for section in ("problem_orders", "site_ops"):
        part = result.get(section)
        if isinstance(part, Mapping):
            total_failed += int(part.get("failed") or 0)
    return 1 if total_failed > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
