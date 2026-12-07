"""现有运行账本的只读元数据投影，不恢复业务结果或推进过期状态。"""

from datetime import UTC, datetime

from aiops_diagnostics.common.async_job_lifecycle import DIAGNOSIS
from aiops_diagnostics.common.scalar_rules import as_datetime, format_stored_time
from aiops_diagnostics.gateway import gateway_db
from aiops_diagnostics.operator import operator_tools
from aiops_diagnostics.operator.periodic_report_copy import _format_display_range

from .agent_runs import _run_from_row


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
            (r.run_id, metadata(r, question=questions.get((r.qa_id, r.scope_fingerprint)))) for r in runs
        )
    if periodic_ids := [i for i in ids if i.startswith("par_")]:
        marks = ",".join("?" for _ in periodic_ids)
        for row in conn.execute(
            "SELECT diagnosis_id, language, status, error_code, "
            "created_at, started_at, completed_at, expires_at, card, window_start, window_end "
            f"FROM async_jobs WHERE diagnosis_id IN ({marks})",
            periodic_ids,
        ):
            items[row["diagnosis_id"]] = _periodic_metadata(row)
    return [items[i] for i in ids], len(rows) > limit


def _periodic_metadata(row):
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
    }


def metadata(run, *, question=None):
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
    }
