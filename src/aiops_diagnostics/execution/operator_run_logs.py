"""现有运行账本的只读元数据与受控步骤明细投影，不恢复业务结果或推进过期状态。"""

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from aiops_diagnostics.common.async_job_lifecycle import DIAGNOSIS
from aiops_diagnostics.common.redaction import OPENAI_STYLE_KEY, PHONE_NUMBER, redact_text
from aiops_diagnostics.common.scalar_rules import as_datetime, format_stored_time
from aiops_diagnostics.gateway import gateway_db
from aiops_diagnostics.operator import operator_tools
from aiops_diagnostics.operator.periodic_report_copy import _format_display_range

from .agent_runs import _run_from_row

_STEP_DETAIL_MAX_STEPS = 32
_STEP_DETAIL_MAX_DEPTH = 6
_STEP_DETAIL_MAX_KEYS = 40
_STEP_DETAIL_MAX_ITEMS = 30
_STEP_DETAIL_MAX_STR_CHARS = 1024
_STEP_DETAIL_MAX_STEP_BYTES = 16 * 1024
_STEP_DETAIL_MAX_TOTAL_BYTES = 128 * 1024

_KEY_NORM_RE = re.compile(r"[^a-z0-9]")

_SENSITIVE_KEY_SUBSTRINGS = (
    "token",
    "secret",
    "password",
    "passwd",
    "authorization",
    "cookie",
    "credential",
    "apikey",
    "privatekey",
    "accesskey",
    "signaturekey",
    "scopefingerprint",
    "chatbinding",
    "buserid",
    "userid",
    "openid",
    "mobile",
    "phone",
    "idcard",
    "bankcard",
    "certno",
    "email",
    "outtradeno",
    "prepayid",
    "balancecard",
    "paycard",
    "cardid",
    "carno",
    "carid",
    "createdby",
    "updatedby",
)
_SENSITIVE_KEY_EXACT = frozenset({"vin", "plate", "mac", "raw"})

_SAFE_BUSINESS_ID_KEYS = frozenset(
    {
        "orderno",
        "orderid",
        "siteid",
        "stationid",
        "tenantid",
        "device",
        "deviceid",
        "devicecode",
        "childdeviceid",
        "childdevicecode",
        "txserialno",
        "transactionid",
        "mallorderno",
        "mallorderid",
        "settlementid",
        "settlementno",
        "shopid",
        "gunno",
        "gunid",
    }
)


def _normalize_key(key: str) -> str:
    return _KEY_NORM_RE.sub("", key.lower())


def _is_sensitive_key(key: str) -> bool:
    normalized = _normalize_key(key)
    if normalized in _SENSITIVE_KEY_EXACT:
        return True
    return any(tok in normalized for tok in _SENSITIVE_KEY_SUBSTRINGS)


def _is_safe_business_id(key: str | None, value: Any, *, allow_station_id: bool = False) -> str | None:
    if not key or not isinstance(value, str):
        return None
    normalized = _normalize_key(key)
    if normalized not in _SAFE_BUSINESS_ID_KEYS and not (allow_station_id and normalized == "id"):
        return None
    candidate = value.strip()
    if not (1 <= len(candidate) <= 64):
        return None
    if not all(ch.isascii() and (ch.isalnum() or ch in "_-") for ch in candidate):
        return None
    if PHONE_NUMBER.fullmatch(candidate) or OPENAI_STYLE_KEY.search(candidate):
        return None
    return candidate


def _collect_safe_ids(
    mapping: Mapping[str, Any] | None, *, allow_station_id: bool = False
) -> tuple[str, ...]:
    if not isinstance(mapping, Mapping):
        return ()
    collected: list[str] = []
    for raw_key, item in mapping.items():
        key = str(raw_key)
        if _is_sensitive_key(key):
            continue
        safe = _is_safe_business_id(key, item, allow_station_id=allow_station_id)
        if safe and safe not in collected:
            collected.append(safe)
    return tuple(collected)


def _scrub_value(
    value: Any,
    *,
    depth: int = 0,
    key_hint: str | None = None,
    preserve: tuple[str, ...] = (),
    allow_station_id: bool = False,
) -> tuple[Any, bool]:
    """递归剥离敏感键、脱敏字符串并施加深度/长度/元素数上限（ADR-0413）。"""
    if value is None or isinstance(value, (bool, int, float)):
        return value, False
    if isinstance(value, str):
        safe_id = _is_safe_business_id(key_hint, value, allow_station_id=allow_station_id)
        if safe_id is not None:
            return safe_id, False
        cleaned = redact_text(value, preserve=preserve)
        if len(cleaned) > _STEP_DETAIL_MAX_STR_CHARS:
            return cleaned[: _STEP_DETAIL_MAX_STR_CHARS - 1] + "…", True
        return cleaned, False
    if depth >= _STEP_DETAIL_MAX_DEPTH:
        return "[已折叠深层结构]", True
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        truncated = False
        local_ids = _collect_safe_ids(value, allow_station_id=allow_station_id)
        next_preserve = (*preserve, *(i for i in local_ids if i not in preserve))
        for raw_key, item in value.items():
            key = str(raw_key)
            if _is_sensitive_key(key):
                continue
            if len(out) >= _STEP_DETAIL_MAX_KEYS:
                truncated = True
                break
            scrubbed, child_trunc = _scrub_value(
                item,
                depth=depth + 1,
                key_hint=key,
                preserve=next_preserve,
                allow_station_id=allow_station_id,
            )
            out[key] = scrubbed
            truncated = truncated or child_trunc
        return out, truncated
    if isinstance(value, (list, tuple)):
        out_list: list[Any] = []
        truncated = len(value) > _STEP_DETAIL_MAX_ITEMS
        for item in list(value)[:_STEP_DETAIL_MAX_ITEMS]:
            scrubbed, child_trunc = _scrub_value(
                item,
                depth=depth + 1,
                preserve=preserve,
                allow_station_id=allow_station_id,
            )
            out_list.append(scrubbed)
            truncated = truncated or child_trunc
        return out_list, truncated
    cleaned = redact_text(str(value), preserve=preserve)
    if len(cleaned) > _STEP_DETAIL_MAX_STR_CHARS:
        return cleaned[: _STEP_DETAIL_MAX_STR_CHARS - 1] + "…", True
    return cleaned, False


def _json_bytes(obj: Any) -> int:
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8"))


def _compact_scalar(value: Any, max_chars: int) -> Any:
    if isinstance(value, list):
        return f"[{len(value)}项]"
    if isinstance(value, Mapping):
        return "[对象已折叠]"
    if isinstance(value, str) and len(value) > max_chars:
        return value[: max_chars - 1] + "…"
    return value


def _fit_step_detail(item: dict[str, Any], max_bytes: int) -> dict[str, Any] | None:
    """分级压缩单步明细，确保 UTF-8 JSON 体积严格不超过 max_bytes。"""
    if _json_bytes(item) <= max_bytes:
        return item

    # 第 1 级：保留顶层标量概览（字符串截断到 128 字）。
    compact_data: Any = None
    if isinstance(item.get("data"), Mapping):
        compact_data = {k: _compact_scalar(v, 128) for k, v in list(item["data"].items())[:20]}
    stage1 = {**item, "data": compact_data, "truncated": True}
    if _json_bytes(stage1) <= max_bytes:
        return stage1

    # 第 2 级：卸掉 data，仅保留入参与拒绝信息。
    stage2 = {**stage1, "data": None}
    if _json_bytes(stage2) <= max_bytes:
        return stage2

    # 第 3 级：压缩过长入参与拒绝消息。
    raw_args = stage2.get("arguments")
    compact_args = (
        {k: _compact_scalar(v, 64) for k, v in list(raw_args.items())[:10]}
        if isinstance(raw_args, Mapping)
        else {}
    )
    raw_refusal = stage2.get("refusal")
    compact_refusal = (
        {
            "code": str(raw_refusal.get("code") or "")[:64],
            "message": str(raw_refusal.get("message") or "")[:256],
        }
        if isinstance(raw_refusal, Mapping)
        else None
    )
    stage3 = {**stage2, "arguments": compact_args, "refusal": compact_refusal}
    if _json_bytes(stage3) <= max_bytes:
        return stage3

    # 第 4 级：最小骨架（工具名、状态、拒绝码）。
    min_refusal = {"code": compact_refusal["code"], "message": ""} if compact_refusal else None
    stage4 = {**stage3, "arguments": {}, "refusal": min_refusal}
    if _json_bytes(stage4) <= max_bytes:
        return stage4
    return None


def _project_step_details(
    snapshot: Mapping[str, Any],
    trace: list[dict[str, Any]],
    declared: set[str],
) -> list[dict[str, Any]]:
    """按 ADR-0413 仅在单条详情中投影声明内工具的脱敏有界执行明细。"""
    raw_calls = snapshot.get("calls")
    raw_evidence = snapshot.get("evidence")
    evidence_map = raw_evidence if isinstance(raw_evidence, Mapping) else {}
    root_preserve = _collect_safe_ids(snapshot)

    candidates: list[dict[str, Any]] = []
    if isinstance(raw_calls, list) and raw_calls:
        last_non_refused_idx: dict[str, int] = {}
        for idx, rec in enumerate(raw_calls):
            if not isinstance(rec, Mapping):
                continue
            tool = str(rec.get("tool") or "").strip()
            if tool not in declared:
                continue
            res = rec.get("result") if isinstance(rec.get("result"), Mapping) else {}
            if str(res.get("status") or "") not in {"refused", "failed"}:
                last_non_refused_idx[tool] = idx

        step_index = 0
        for idx, rec in enumerate(raw_calls):
            if step_index >= _STEP_DETAIL_MAX_STEPS:
                break
            if not isinstance(rec, Mapping):
                continue
            tool = str(rec.get("tool") or "").strip()
            if tool not in declared:
                continue
            step_index += 1
            raw_args = rec.get("arguments")
            arg_ids = _collect_safe_ids(raw_args if isinstance(raw_args, Mapping) else None)
            step_preserve = (*root_preserve, *(i for i in arg_ids if i not in root_preserve))
            args, args_trunc = _scrub_value(
                raw_args if isinstance(raw_args, Mapping) else {},
                preserve=step_preserve,
            )
            res = rec.get("result") if isinstance(rec.get("result"), Mapping) else {}
            status = str(res.get("status") or "succeeded")
            refusal: dict[str, str] | None = None
            raw_data: Any = None
            if status == "refused":
                code = str(res.get("code") or "refused")[:64]
                msg, msg_trunc = _scrub_value(str(res.get("message") or ""), preserve=step_preserve)
                refusal = {"code": code, "message": str(msg)}
                data_trunc = msg_trunc
            else:
                if "data" in res and res["data"] is not None:
                    raw_data = res["data"]
                elif last_non_refused_idx.get(tool) == idx:
                    ev_entry = evidence_map.get(tool)
                    if isinstance(ev_entry, Mapping) and ev_entry.get("data") is not None:
                        raw_data = ev_entry["data"]
                if raw_data is None:
                    extra = {k: v for k, v in res.items() if k not in {"status", "tool", "response", "data"}}
                    if extra:
                        raw_data = extra
                if isinstance(raw_data, (Mapping, list)):
                    raw_data, data_trunc = _scrub_value(
                        raw_data,
                        preserve=step_preserve,
                        allow_station_id=(tool == "cpms_site_search"),
                    )
                else:
                    raw_data, data_trunc = None, False
            candidates.append(
                {
                    "index": step_index,
                    "tool": tool,
                    "status": "succeeded" if status in {"found", "not_found", "limited"} else status,
                    "arguments": args if isinstance(args, dict) else {},
                    "refusal": refusal,
                    "data": raw_data,
                    "truncated": bool(args_trunc or data_trunc),
                }
            )
    elif evidence_map:
        # 兼容未写 snapshot.calls 的历史运行：按 trace 中已完成工具顺序关联声明内证据，保留拒绝/失败状态。
        tool_events: list[tuple[str, str, str]] = []
        for ev in trace:
            if ev.get("phase") == "tool" and ev.get("status") not in (None, "running"):
                tool = str(ev.get("tool") or "").strip()
                if tool in declared:
                    ev_status = str(ev.get("status") or "succeeded")
                    ev_detail = str(ev.get("detail") or "")
                    tool_events.append((tool, ev_status, ev_detail))
        if not tool_events:
            tool_events = [(k, "succeeded", "") for k in sorted(k for k in evidence_map if k in declared)]
        last_ok_pos: dict[str, int] = {}
        for pos, (tool, ev_status, _ev_detail) in enumerate(tool_events[:_STEP_DETAIL_MAX_STEPS]):
            if ev_status not in {"refused", "failed"}:
                last_ok_pos[tool] = pos
        for pos, (tool, ev_status, ev_detail) in enumerate(tool_events[:_STEP_DETAIL_MAX_STEPS]):
            raw_data: Any = None
            args: dict[str, Any] = {}
            args_trunc = False
            data_trunc = False
            refusal: dict[str, str] | None = None
            if ev_status == "refused":
                refusal = {"code": (ev_detail or "refused")[:64], "message": ""}
            elif last_ok_pos.get(tool) == pos:
                ev_entry = evidence_map.get(tool)
                if isinstance(ev_entry, Mapping):
                    raw_inputs = ev_entry.get("inputs")
                    if not isinstance(raw_inputs, Mapping):
                        raw_inputs = ev_entry.get("arguments")
                    input_ids = _collect_safe_ids(raw_inputs if isinstance(raw_inputs, Mapping) else None)
                    step_preserve = (*root_preserve, *(i for i in input_ids if i not in root_preserve))
                    if isinstance(raw_inputs, Mapping):
                        scrubbed_args, args_trunc = _scrub_value(raw_inputs, preserve=step_preserve)
                        if isinstance(scrubbed_args, dict):
                            args = scrubbed_args
                    ev_data = ev_entry.get("data")
                    if isinstance(ev_data, (Mapping, list)):
                        raw_data, data_trunc = _scrub_value(
                            ev_data,
                            preserve=step_preserve,
                            allow_station_id=(tool == "cpms_site_search"),
                        )
            candidates.append(
                {
                    "index": pos + 1,
                    "tool": tool,
                    "status": ev_status,
                    "arguments": args,
                    "refusal": refusal,
                    "data": raw_data,
                    "truncated": bool(args_trunc or data_trunc),
                }
            )

    projected: list[dict[str, Any]] = []
    total_bytes = 2
    for item in candidates:
        fitted = _fit_step_detail(item, _STEP_DETAIL_MAX_STEP_BYTES)
        if fitted is None:
            continue
        item_bytes = _json_bytes(fitted)
        remaining = _STEP_DETAIL_MAX_TOTAL_BYTES - total_bytes - 1
        if item_bytes > remaining:
            slim = _fit_step_detail(
                {**fitted, "data": None, "truncated": True},
                min(_STEP_DETAIL_MAX_STEP_BYTES, remaining),
            )
            if slim is not None:
                projected.append(slim)
                total_bytes += _json_bytes(slim) + 1
            break
        projected.append(fitted)
        total_bytes += item_bytes + 1
    return projected


def read_runs(store, caller, app_id, *, page=1, limit=20, run_id=None):
    # 指纹包含本人、租户、角色与场站范围；权限改变后不沿用签发时的可见性。
    with gateway_db.connection(store.path, readonly=True) as conn:
        return _read_page(conn, caller.effective_tenant_id, app_id, page, limit, run_id, caller=caller)


def read_tenant_runs(store, tenant_id: str, app_id: str, *, page: int = 1, limit: int = 20, run_id=None):
    """经平台授权后，按租户读周期作业，按租户和受管应用读智能体运行。"""
    with gateway_db.connection(store.path, readonly=True) as conn:
        return read_tenant_page(conn, tenant_id, app_id, page=page, limit=limit, run_id=run_id)


def read_tenant_page(conn, tenant_id, app_id, *, page, limit, run_id, include_periodic=True):
    tenant = tenant_id.strip() if isinstance(tenant_id, str) else ""
    app = app_id.strip() if isinstance(app_id, str) else ""
    if not tenant or tenant == "-1" or not app:
        raise ValueError("tenant_id and app_id are required")
    return _read_page(conn, tenant, app, page, limit, run_id, include_periodic=include_periodic)


def _read_page(conn, tenant, app, page, limit, run_id, *, caller=None, include_periodic=True):
    # 同一快照中先只对索引键分页，再读取本页的白名单；两类详情只走各自的表。
    if not conn.in_transaction:
        conn.execute("BEGIN")
    queries, params = [], []
    if run_id is None or run_id.startswith("run_"):
        query = """SELECT created_at, run_id FROM agent_runs WHERE publication_app_id = ?
            AND operation = 'operator_agent' AND json_extract(scope_json, '$.effective_tenant_id') = ?"""
        params.extend((app, tenant))
        if caller is not None:
            query += " AND scope_fingerprint = ? AND json_extract(scope_json, '$.caller.b_user_id') = ?"
            params.extend((caller.scope_fingerprint, caller.caller.b_user_id))
        if run_id is not None:
            query += " AND run_id = ?"
            params.append(run_id)
        queries.append(query)
    if (
        include_periodic
        and (run_id is None or run_id.startswith("par_"))
        and conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='async_jobs'").fetchone()
    ):
        query = """SELECT created_at, diagnosis_id AS run_id FROM async_jobs
            WHERE kind = 'periodic_availability' AND tenant_id = ?"""
        params.append(tenant)
        if caller is not None:
            query += " AND scope_fingerprint = ?"
            params.append(caller.scope_fingerprint)
        if run_id is not None:
            query += " AND diagnosis_id = ?"
            params.append(run_id)
        queries.append(query)
    if not queries:
        return [], False
    rows = conn.execute(
        " UNION ALL ".join(queries) + " ORDER BY created_at DESC, run_id DESC LIMIT ? OFFSET ?",
        (*params, limit + 1, (page - 1) * limit),
    ).fetchall()
    ids = [row["run_id"] for row in rows[:limit]]
    items = {}
    if agent_ids := [i for i in ids if i.startswith("run_")]:
        marks = ",".join("?" for _ in agent_ids)
        runs = [
            _run_from_row(r)
            for r in conn.execute(f"SELECT * FROM agent_runs WHERE run_id IN ({marks})", agent_ids)
        ]
        pairs = [(r.qa_id, r.scope_fingerprint) for r in runs if r.qa_id]
        questions = {}
        if pairs:
            marks = ",".join("(?, ?)" for _ in pairs)
            questions = {
                (row["qa_id"], row["scope_fingerprint"]): row["question"]
                for row in conn.execute(
                    "SELECT qa_id, scope_fingerprint, question FROM assistant_questions "
                    f"WHERE (qa_id, scope_fingerprint) IN ({marks}) "
                    "AND (tenant_id IS NULL OR tenant_id = '' OR tenant_id = ?)",
                    (*[v for pair in pairs for v in pair], tenant),
                )
            }
        items.update(
            (
                r.run_id,
                metadata(
                    r,
                    question=questions.get((r.qa_id, r.scope_fingerprint)),
                    include_step_details=run_id is not None,
                ),
            )
            for r in runs
        )
    if periodic_ids := [i for i in ids if i.startswith("par_")]:
        marks = ",".join("?" for _ in periodic_ids)
        for row in conn.execute(
            "SELECT diagnosis_id, language, status, error_code, "
            "created_at, started_at, completed_at, expires_at, card, window_start, window_end "
            f"FROM async_jobs WHERE diagnosis_id IN ({marks})",
            periodic_ids,
        ):
            items[row["diagnosis_id"]] = _periodic_metadata(row, include_step_details=run_id is not None)
    return [items[i] for i in ids], len(rows) > limit


def _periodic_metadata(row, *, include_step_details: bool = False):
    created, started, completed, expiry = (
        as_datetime(row[k]) for k in ("created_at", "started_at", "completed_at", "expires_at")
    )
    expired = expiry is not None and expiry <= datetime.now(UTC)
    status = row["status"]
    state = (
        "expired"
        if expired and status in DIAGNOSIS.active
        else {
            "completed": "succeeded",
            "queued": "issued",
        }.get(status, status)
    )

    def milliseconds(end, start):
        return max(0, int((end - start).total_seconds() * 1000))

    trace = []
    for phase, detail, stamp in (
        ("dispatch", "queued", created),
        ("dispatch", "running", started),
        (
            "completed" if state == "succeeded" else state,
            None,
            completed or (expiry if state == "expired" else None),
        ),
    ):
        if stamp is not None:
            trace.append(
                {
                    "phase": phase,
                    **({"detail": detail} if detail else {}),
                    "at": format_stored_time(stamp),
                    "elapsed_ms": milliseconds(stamp, created),
                }
            )
    period = {"daily": "日报", "weekly": "周报", "monthly": "月报"}.get(row["card"], "周期报告")
    dates = _format_display_range(row["window_start"], row["window_end"])
    return {
        "run_id": row["diagnosis_id"],
        "qa_id": None,
        "source": "periodic_report",
        "state": state,
        "created_at": format_stored_time(created),
        "claimed_at": format_stored_time(started) if started else None,
        "completed_at": format_stored_time(completed) if completed else None,
        "expires_at": format_stored_time(expiry) if expiry else None,
        "result_expired": state == "expired" or (expired and status not in DIAGNOSIS.completed),
        "trace": trace,
        "elapsed_ms": milliseconds(completed, started or created) if completed else None,
        "elapsed_source": "recorded_timestamps",
        "delivery_mode": "diagnosis" if state == "succeeded" else None,
        "reason": row["error_code"][:128] if row["error_code"] else None,
        "question": f"运维周期可用报告（{period} {dates}）",
        "language": row["language"],
        "order_no": None,
        "gateway_version": None,
        "node_build": None,
        "agent_version": None,
        "environment": None,
        "expected_node_id": None,
        "actual_node_id": None,
        "agent_version_observed": None,
        "agent_version_gap": None,
        "result_sha256": None,
        "trial": False,
        "history_run_count": 0,
        "evidence_tools": [],
        "tool_summaries": None,
        "review_reason": None,
        **({"step_details": []} if include_step_details else {}),
    }


def metadata(run, *, question=None, include_step_details: bool = False):
    # 投影运行事实与已批准的业务标识（问题、订单号）；答案、证据 data、工具
    # 参数、凭据与权限指纹仍不投影，过期记录不通过这里回读业务结果。
    trace = [
        {
            key: event[key]
            for key in ("phase", "elapsed_ms", "duration_ms", "at", "tool", "status", "detail")
            if key in event
        }
        for event in getattr(run, "trace", ())[-128:]
    ]
    elapsed = trace[-1]["elapsed_ms"] if trace else None
    if elapsed is None and run.completed_at is not None:
        elapsed = max(0, int((run.completed_at - run.created_at).total_seconds() * 1000))
    expired = run.expires_at <= datetime.now(UTC)
    snapshot = run.snapshot if isinstance(run.snapshot, dict) else {}
    mode = snapshot.get("delivery_mode")
    review_reason = (snapshot.get("answer_review") or {}).get("reason")
    if review_reason not in {
        "allowed",
        "unsupported_currency",
        "unsupported_station",
        "unsupported_claim",
        "review_uncertain",
        "review_unavailable",
        "review_quota_exhausted",
        "review_auth_rejected",
        "model_failed",
        "model_quota_exhausted",
        "model_stream_incomplete",
    }:
        review_reason = (
            "review_not_accepted"
            if run.state == "failed"
            and any(event.get("phase") == "review" and event.get("status") == "refused" for event in trace)
            else None
        )
    receipt = run.receipt()
    evidence = snapshot.get("evidence")
    history = snapshot.get("history_runs")
    # 死 run 取证路径里证据键名来自节点回调（operator_cpms 终局吸收），不是
    # 本进程校验过的常量——只投影仍在声明集里的工具名，注入文本按键滤掉。
    declared = set(operator_tools.names())
    return {
        "run_id": run.run_id,
        "qa_id": run.qa_id,
        "state": "expired" if expired and run.state in {"issued", "running"} else run.state,
        "created_at": format_stored_time(run.created_at),
        "elapsed_ms": elapsed,
        "elapsed_source": "trace" if trace else "recorded_timestamps",
        "result_expired": expired,
        "delivery_mode": mode
        if run.state == "succeeded" and mode in {"diagnosis", "evidence_only"}
        else None,
        "review_reason": review_reason,
        "trace": trace,
        "source": "native" if run.node_build == "native" else "java",
        "gateway_version": run.gateway_version,
        "node_build": run.node_build,
        "agent_version": run.expected_agent_version if run.exec_config_confirmed else None,
        # ADR-0249 扩入：终止原因只投影账本里的机器码（拒绝/失败/撤销码），
        # 不投影自由文本的失败原文——账本这一列本来就是码。上限按最长合法
        # 组合 `operator_node_failed: tool_refused:<80>`（115 字符）留足。
        "reason": str(run.reason)[:128] if run.reason else None,
        "question": question,
        "order_no": run.order_no or None,
        # ADR-0251：行级展示摘要（入参 + 白名单结果字段），仍走同一 scope 闸。
        "tool_summaries": run.tool_summaries or None,
        "language": run.language,
        "environment": receipt["expected_environment"],
        "expected_node_id": receipt["expected_node_id"],
        "actual_node_id": receipt["actual_node_id"],
        "agent_version_observed": receipt.get("agent_version_observed"),
        "agent_version_gap": receipt["agent_version_gap"],
        "claimed_at": receipt["claimed_at"],
        "completed_at": receipt["completed_at"],
        "expires_at": receipt["expires_at"],
        # 结果指纹用来对照「交付的是不是这条快照」，不还原结果本身。
        "result_sha256": receipt["result_sha256"],
        # 失败与部分快照不写 trial 键；权威判据与 operator_cpms:294 一致——
        # 试用会话的 chat_binding 恒为 `operator-trial:` 前缀。绑定本身不投影：
        # 试用形态的绑定串内部标识（operator-trial:<app uuid>），不是排障信号。
        "trial": bool(snapshot.get("trial")) or str(run.chat_binding or "").startswith("operator-trial:"),
        "history_run_count": len(history) if isinstance(history, list) else 0,
        # 只投影产生了证据的声明内工具名，不投影证据 data。
        "evidence_tools": sorted(key for key in evidence if key in declared)[:16]
        if isinstance(evidence, dict)
        else [],
        **(
            {"step_details": _project_step_details(snapshot, trace, declared)} if include_step_details else {}
        ),
    }
