"""ADR-0390：L0 租户级只读管家运行日志投影单元测试。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from aiops_diagnostics.execution.agent_runs import AgentRunConfig, AgentRunStore, ExecutionNode
from aiops_diagnostics.execution.operator_run_logs import read_tenant_runs
from aiops_diagnostics.gateway import gateway_db
from aiops_diagnostics.gateway.gateway_store import GatewayStore
from aiops_diagnostics.identity.scope_context import DataScope, ScopeContext, SubjectRecord

APP_A = "aaaaaaaa-1111-2222-3333-444444444444"
APP_B = "bbbbbbbb-1111-2222-3333-444444444444"
TENANT_A = "1990990768688599040"
TENANT_B = "1942105476598861824"


def _make_scope(*, user: str = "emp-1", tenant: str = TENANT_A, site: str = "SITE-1") -> ScopeContext:
    subject = SubjectRecord(b_user_id=user, tenant_id=tenant, user_type="5")
    return ScopeContext(
        caller=subject,
        subject=subject,
        delegated=False,
        effective_tenant_id=tenant,
        data_scope=DataScope(type="organ", site_ids=(site,)),
        roles=frozenset({"operator"}),
        permissions=frozenset(),
    )


def _make_config() -> AgentRunConfig:
    return AgentRunConfig(
        environment="jiejia",
        snail_base_url="https://snail.example.invalid",
        snail_app_id="snail-app-1",
        snail_app_token="node-secret-token",
        snail_agent_id=101,
        snail_open_id="open-1",
        expected_node_id="java-node-1",
        node_token_hashes={"hash-1": ExecutionNode("java-node-1", "jiejia", True)},
    )


def _issue_operator_run(
    run_store: AgentRunStore,
    gw_store: GatewayStore,
    config: AgentRunConfig,
    *,
    scope: ScopeContext,
    app_id: str = APP_A,
    question: str | None = "排查这笔订单结算差异",
    question_scope_override: str | None = None,
    question_tenant_override: str | None = None,
    native: bool = False,
    state: str = "succeeded",
    expired: bool = False,
    operation: str = "operator_agent",
) -> str:
    if native:
        run = run_store.issue_native(
            scope=scope,
            order_no="ORD-2026-0001",
            environment="jiejia",
            app_id=app_id,
            agent_id="operator_main",
            gateway_version="1.47.0",
            expected_agent_version="spec-v1",
            chat_binding=f"operator-trial:{app_id}",
            execution_manifest="{}",
            route_revision=2,
            publication_app_id=app_id,
            operation=operation,
            language="zh",
        )
    else:
        run = run_store.issue(
            scope=scope,
            order_no="ORD-2026-0001",
            config=config,
            gateway_version="1.47.0",
            publication_app_id=app_id,
            operation=operation,
            chat_binding=f"jiejia:{scope.effective_tenant_id}:operator:operator_order_diagnosis",
        )
    if question is not None:
        resolved_tenant = (
            question_tenant_override if question_tenant_override is not None else scope.effective_tenant_id
        )
        qa = gw_store.create_assistant_question(
            question_scope_override or scope.scope_fingerprint,
            question,
            tenant_id=resolved_tenant,
        )
        run_store.bind_qa(run.run_id, qa["qa_id"])
    with run_store._connection(write=True) as conn:
        conn.execute(
            "UPDATE agent_runs SET state=?, snapshot_json=?, reason=?, completed_at=?, expires_at=? "
            "WHERE run_id=?",
            (
                state,
                json.dumps(
                    {
                        "answer": "PRIVATE-MODEL-ANSWER",
                        "evidence": {
                            "cpms_order_detail": {"data": "PRIVATE-EVIDENCE-BODY"},
                            "UNDECLARED_INJECTED": {"data": "PRIVATE-INJECTED"},
                        },
                        "delivery_mode": "diagnosis",
                    }
                ),
                "ok_reason_code",
                None if state in {"issued", "running"} else datetime.now(UTC).isoformat(),
                (datetime.now(UTC) + timedelta(days=-1 if expired else 1)).isoformat(),
                run.run_id,
            ),
        )
    return run.run_id


def test_read_tenant_runs_aggregates_tenant_employees_and_sources_while_isolating_foreign(tmp_path: Path):
    db_path = tmp_path / "gateway.db"
    gw_store = GatewayStore(db_path)
    run_store = AgentRunStore(db_path)
    cfg = _make_config()

    s_emp1 = _make_scope(user="emp-1", tenant=TENANT_A, site="SITE-1")
    s_emp2 = _make_scope(user="emp-2", tenant=TENANT_A, site="SITE-2")
    s_other_tenant = _make_scope(user="emp-other", tenant=TENANT_B, site="SITE-9")

    r_java = _issue_operator_run(
        run_store, gw_store, cfg, scope=s_emp1, app_id=APP_A, question="员工1的Java排查", native=False
    )
    r_native = _issue_operator_run(
        run_store,
        gw_store,
        cfg,
        scope=s_emp2,
        app_id=APP_A,
        question="员工2的原生排查",
        native=True,
        state="running",
        expired=True,
    )
    # 干扰数据：其他应用、其他租户、非 operator_agent 操作
    _issue_operator_run(run_store, gw_store, cfg, scope=s_emp1, app_id=APP_B, question="PRIVATE-OTHER-APP")
    _issue_operator_run(
        run_store, gw_store, cfg, scope=s_other_tenant, app_id=APP_A, question="PRIVATE-OTHER-TENANT"
    )
    _issue_operator_run(
        run_store,
        gw_store,
        cfg,
        scope=s_emp1,
        app_id=APP_A,
        question="PRIVATE-CONSUMER-OP",
        operation="consumer_native",
    )

    first, more_first = read_tenant_runs(run_store, TENANT_A, APP_A, page=1, limit=1)
    assert more_first is True
    assert len(first) == 1
    second, more_second = read_tenant_runs(run_store, TENANT_A, APP_A, page=2, limit=1)
    assert more_second is False
    assert len(second) == 1

    combined = {item["run_id"]: item for item in first + second}
    assert set(combined) == {r_java, r_native}
    assert combined[r_java]["source"] == "java"
    assert combined[r_java]["question"] == "员工1的Java排查"
    assert combined[r_native]["source"] == "native"
    assert combined[r_native]["state"] == "expired"
    assert combined[r_native]["result_expired"] is True
    assert combined[r_native]["question"] == "员工2的原生排查"
    assert combined[r_native]["trial"] is True

    dumped = json.dumps(list(combined.values()), ensure_ascii=False)
    for forbidden in ("PRIVATE", "emp-1", "emp-2", "scope_fingerprint", "chat_binding", "node-secret-token"):
        assert forbidden not in dumped

    detail_items, detail_more = read_tenant_runs(run_store, TENANT_A, APP_A, run_id=r_native)
    assert detail_more is False
    assert len(detail_items) == 1
    assert {k: v for k, v in detail_items[0].items() if k != "step_details"} == combined[r_native]
    assert isinstance(detail_items[0]["step_details"], list)
    assert "PRIVATE" not in json.dumps(detail_items, ensure_ascii=False)


def test_detail_projects_scrubbed_bounded_step_details_only_on_detail(tmp_path: Path):
    """ADR-0413：列表保持 31 字段轻量，详情投影脱敏有界 step_details 且严禁透出答复/凭据/未声明工具。"""
    db_path = tmp_path / "gateway-steps.db"
    gw_store = GatewayStore(db_path)
    run_store = AgentRunStore(db_path)
    cfg = _make_config()
    scope = _make_scope(user="emp-1", tenant=TENANT_A, site="SITE-1")
    run_id = _issue_operator_run(
        run_store, gw_store, cfg, scope=scope, app_id=APP_A, question="核对商城结算清分", native=True
    )
    checks = [
        {
            "label": f"核验项{i}",
            "formula": "a - b",
            "calculated": "10.00",
            "recorded": "10.00" if i != 3 else "9.50",
            "difference": "0.00" if i != 3 else "-0.50",
            "status": "通过" if i != 3 else "不一致",
            "reason": "" if i != 3 else "电费清分差额 -0.50",
        }
        for i in range(10)
    ]
    snapshot = {
        "answer": "PRIVATE-MODEL-ANSWER-NEVER-EXPOSE",
        "rendered_result": {"blocks": [{"kind": "text", "text": "PRIVATE-RENDERED-ANSWER"}]},
        "delivery_mode": "diagnosis",
        "calls": [
            {
                "tool": "cpms_order_settlement",
                "arguments": {
                    "orderNo": "2130017878100213761",
                    "siteId": "1990990768688599040",
                    "deviceCode": "CP202612080001234",
                    "access_token": "secret-tok-123",
                    "bUserId": "PRIVATE-B-USER",
                },
                "result": {
                    "status": "found",
                    "data": {
                        "settlement_state": "ready",
                        "settlement_mode": {"effective_mode": 0, "label": "电费单独结算"},
                        "settlement": {
                            "orderNo": "2130017878100213761",
                            "settlementAmount": "3.12",
                            "actualCommission": "0.34",
                            "mobile": "13800138000",
                            "bankCard": "6222021234567890",
                            "certNo": "310101199001011234",
                            "privateKey": "PRIVATE-PEM-KEY",
                            "accessKey": "AK-PRIVATE-999",
                            "scopeFingerprint": "FP-PRIVATE",
                            "chatBinding": "BIND-PRIVATE",
                            "userId": "U-PRIVATE-1",
                            "user_id": "U-PRIVATE-2",
                            "vin": "LBV5S3108ESH00001",
                            "plate": "沪A12345",
                            "outTradeNo": "OUT-PRIVATE-9",
                        },
                        "note": "订单 2130017878100213761 核对 Authorization: Bearer super-secret-jwt-value",
                    },
                },
            },
            {
                "tool": "cpms_order_settlement_check",
                "arguments": {},
                "result": {
                    "status": "found",
                    "data": {
                        "conclusion": "发现商城结算单账面清分不一致，不能判整单结算通过",
                        "checks": checks,
                        "limitations": ["平台抽成比例取自当前店铺等级配置（shop_level），商城未保存历史快照"],
                        "records": [{"seq": i} for i in range(45)],
                    },
                },
            },
            {
                "tool": "UNDECLARED_INJECTED",
                "arguments": {"evil": "yes"},
                "result": {"status": "found", "data": {"leak": "PRIVATE-INJECTED"}},
            },
        ],
        "evidence": {
            "cpms_order_settlement": {"data": {"settlement_state": "ready"}},
            "UNDECLARED_INJECTED": {"data": {"leak": "PRIVATE-INJECTED"}},
        },
    }
    with run_store._connection(write=True) as conn:
        conn.execute(
            "UPDATE agent_runs SET snapshot_json=? WHERE run_id=?",
            (json.dumps(snapshot, ensure_ascii=False), run_id),
        )

    listed, _ = read_tenant_runs(run_store, TENANT_A, APP_A, page=1, limit=10)
    assert len(listed) == 1
    assert "step_details" not in listed[0]

    detailed, _ = read_tenant_runs(run_store, TENANT_A, APP_A, run_id=run_id)
    assert len(detailed) == 1
    steps = detailed[0]["step_details"]
    assert [s["tool"] for s in steps] == ["cpms_order_settlement", "cpms_order_settlement_check"]
    assert steps[0]["arguments"] == {
        "orderNo": "2130017878100213761",
        "siteId": "1990990768688599040",
        "deviceCode": "CP202612080001234",
    }
    assert steps[0]["data"]["settlement"]["orderNo"] == "2130017878100213761"
    assert "2130017878100213761" in steps[0]["data"]["note"]
    assert "mobile" not in steps[0]["data"]["settlement"]
    assert steps[0]["data"]["settlement"]["settlementAmount"] == "3.12"
    assert "super-secret-jwt-value" not in steps[0]["data"]["note"]
    assert len(steps[1]["data"]["checks"]) == 10
    assert steps[1]["data"]["checks"][3]["status"] == "不一致"
    assert len(steps[1]["data"]["records"]) == 30
    assert steps[1]["truncated"] is True

    serialized = json.dumps(detailed[0], ensure_ascii=False)
    for forbidden in (
        "PRIVATE-MODEL-ANSWER",
        "PRIVATE-RENDERED-ANSWER",
        "PRIVATE-INJECTED",
        "PRIVATE-B-USER",
        "PRIVATE-PEM-KEY",
        "AK-PRIVATE-999",
        "FP-PRIVATE",
        "BIND-PRIVATE",
        "U-PRIVATE-1",
        "U-PRIVATE-2",
        "OUT-PRIVATE-9",
        "6222021234567890",
        "310101199001011234",
        "LBV5S3108ESH00001",
        "沪A12345",
        "UNDECLARED_INJECTED",
        "secret-tok-123",
        "13800138000",
        "super-secret-jwt-value",
    ):
        assert forbidden not in serialized


def test_step_details_enforces_hard_byte_caps_and_evidence_refusal_fallback(tmp_path: Path):
    """ADR-0413：最坏 CJK 负载严守 16 KiB/128 KiB 上限，且 evidence 回退不污染 refused 步。"""
    from aiops_diagnostics.execution.operator_run_logs import (
        _STEP_DETAIL_MAX_STEP_BYTES,
        _STEP_DETAIL_MAX_TOTAL_BYTES,
        _json_bytes,
        _project_step_details,
    )

    declared = {"cpms_order_detail", "cpms_order_settlement"}
    huge_cjk_data = {f"field_{i}": "汉" * 1000 for i in range(20)}
    huge_cjk_args = {f"arg_{i}": "字" * 1000 for i in range(20)}
    projected = _project_step_details(
        {
            "calls": [
                {
                    "tool": "cpms_order_detail",
                    "arguments": {"order_no": "13800138000"},
                    "result": {"status": "found", "data": huge_cjk_data},
                },
                {
                    "tool": "cpms_order_settlement",
                    "arguments": huge_cjk_args,
                    "result": {"status": "found", "data": huge_cjk_data},
                },
            ]
        },
        [],
        declared,
    )
    assert len(projected) == 2
    assert projected[0]["arguments"]["order_no"] == "REDACTED"
    for step in projected:
        assert step["truncated"] is True
        assert _json_bytes(step) <= _STEP_DETAIL_MAX_STEP_BYTES
    assert _json_bytes(projected) <= _STEP_DETAIL_MAX_TOTAL_BYTES

    fallback = _project_step_details(
        {
            "evidence": {
                "cpms_order_detail": {
                    "inputs": {"order_no": "2130017878100213761", "access_token": "SECRET-INPUT-TOK"},
                    "data": {"orderNo": "2130017878100213761", "id": "999999999999999999"},
                },
                "cpms_site_search": {
                    "inputs": {"keyword": "江高百货"},
                    "data": {"records": [{"id": "1950545576277942273", "name": "江高百货充电站"}]},
                },
            }
        },
        [
            {"phase": "tool", "tool": "cpms_order_detail", "status": "succeeded", "elapsed_ms": 100},
            {
                "phase": "tool",
                "tool": "cpms_order_detail",
                "status": "refused",
                "detail": "OPERATOR_SCOPE_CHANGED",
                "elapsed_ms": 200,
            },
            {"phase": "tool", "tool": "cpms_site_search", "status": "succeeded", "elapsed_ms": 300},
        ],
        declared | {"cpms_site_search"},
    )
    assert len(fallback) == 3
    assert fallback[0]["status"] == "succeeded"
    assert fallback[0]["arguments"] == {"order_no": "2130017878100213761"}
    assert fallback[0]["data"]["orderNo"] == "2130017878100213761"
    # 非 cpms_site_search 工具的通用长数字 id 仍按账号脱敏，不放宽全局白名单
    assert fallback[0]["data"]["id"] == "REDACTED"
    assert fallback[1]["status"] == "refused"
    assert fallback[1]["arguments"] == {}
    assert fallback[1]["refusal"] == {"code": "OPERATOR_SCOPE_CHANGED", "message": ""}
    assert fallback[1]["data"] is None
    assert fallback[2]["tool"] == "cpms_site_search"
    assert fallback[2]["arguments"] == {"keyword": "江高百货"}
    assert fallback[2]["data"]["records"][0]["id"] == "1950545576277942273"
    assert "SECRET-INPUT-TOK" not in json.dumps(fallback, ensure_ascii=False)


def test_read_tenant_runs_blocks_mismatched_qa_scope_or_tenant(tmp_path: Path):
    db_path = tmp_path / "gateway.db"
    gw_store = GatewayStore(db_path)
    run_store = AgentRunStore(db_path)
    cfg = _make_config()

    s_emp1 = _make_scope(user="emp-1", tenant=TENANT_A, site="SITE-1")
    s_emp2 = _make_scope(user="emp-2", tenant=TENANT_A, site="SITE-2")

    # 错绑其他指纹下的问题
    r_bad_fp = _issue_operator_run(
        run_store,
        gw_store,
        cfg,
        scope=s_emp1,
        app_id=APP_A,
        question="PRIVATE-WRONG-FP-QUESTION",
        question_scope_override=s_emp2.scope_fingerprint,
    )
    # 错绑其他租户标记的问题
    r_bad_tenant = _issue_operator_run(
        run_store,
        gw_store,
        cfg,
        scope=s_emp1,
        app_id=APP_A,
        question="PRIVATE-WRONG-TENANT-QUESTION",
        question_tenant_override=TENANT_B,
    )
    # 历史遗留 tenant_id 为空但 scope_fingerprint 严格匹配的问题允许读取
    r_legacy_null_tenant = _issue_operator_run(
        run_store,
        gw_store,
        cfg,
        scope=s_emp1,
        app_id=APP_A,
        question="历史兼容问题",
        question_tenant_override="",
    )

    items, _ = read_tenant_runs(run_store, TENANT_A, APP_A, limit=10)
    by_id = {item["run_id"]: item for item in items}
    assert by_id[r_bad_fp]["question"] is None
    assert by_id[r_bad_tenant]["question"] is None
    assert by_id[r_legacy_null_tenant]["question"] == "历史兼容问题"
    assert "PRIVATE" not in json.dumps(items, ensure_ascii=False)


@pytest.mark.parametrize(
    ("tenant_id", "app_id"),
    [
        ("", APP_A),
        ("   ", APP_A),
        ("-1", APP_A),
        (" -1 ", APP_A),
        (TENANT_A, ""),
        (TENANT_A, "  "),
    ],
)
def test_read_tenant_runs_rejects_empty_or_platform_sentinel_tenant(
    tmp_path: Path, tenant_id: str, app_id: str
):
    db_path = tmp_path / "gateway.db"
    run_store = AgentRunStore(db_path)
    with pytest.raises(ValueError, match="tenant_id and app_id are required"):
        read_tenant_runs(run_store, tenant_id, app_id)


def test_read_tenant_runs_executes_zero_sqlite_writes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "gateway.db"
    gw_store = GatewayStore(db_path)
    run_store = AgentRunStore(db_path)
    cfg = _make_config()

    run_id = _issue_operator_run(
        run_store, gw_store, cfg, scope=_make_scope(), app_id=APP_A, state="running", expired=True
    )
    before = run_store.peek(run_id)
    original_connection = gateway_db.connection
    forbidden: list[tuple[int, str | None]] = []

    def read_only(action, arg1, _arg2, _database, _trigger):
        allowed = {
            sqlite3.SQLITE_SELECT,
            sqlite3.SQLITE_READ,
            sqlite3.SQLITE_FUNCTION,
            sqlite3.SQLITE_TRANSACTION,
        }
        if action in allowed:
            return sqlite3.SQLITE_OK
        forbidden.append((action, arg1))
        return sqlite3.SQLITE_DENY

    @contextmanager
    def observed_connection(*args, **kwargs):
        with original_connection(*args, **kwargs) as conn:
            conn.set_authorizer(read_only)
            changes = conn.total_changes
            yield conn
            assert conn.total_changes == changes

    monkeypatch.setattr(gateway_db, "connection", observed_connection)
    items, more = read_tenant_runs(run_store, TENANT_A, APP_A, run_id=run_id)
    assert more is False
    assert len(items) == 1
    assert items[0]["state"] == "expired"
    assert forbidden == []
    assert run_store.peek(run_id) == before


def test_periodic_page_is_globally_ordered_and_reads_only_metadata(tmp_path, monkeypatch):
    db = tmp_path / "gateway.db"
    gw = GatewayStore(db)
    runs = AgentRunStore(db)
    scope = _make_scope()
    agent = _issue_operator_run(runs, gw, _make_config(), scope=scope)
    states = ("queued", "running", "completed", "failed", "expired", "running", "queued")
    jobs = []
    for _ in states:
        job = gw.create_analysis_job(
            scope.scope_fingerprint,
            tenant_id=TENANT_A,
            kind="periodic_availability",
            card="weekly",
            rule_version="v1",
            site_ids=("PRIVATE",),
            window_start="2026-11-30T00:00:00+08:00",
            window_end="2026-12-07T00:00:00+08:00",
        )
        jobs.append(job["diagnosis_id"])
    stamp = "2026-11-30T00:00:00+00:00"
    with runs._connection(write=True) as conn:
        conn.execute("UPDATE agent_runs SET created_at=?", (stamp,))
        for idx, (rid, status) in enumerate(zip(jobs, states, strict=True)):
            conn.execute(
                "UPDATE async_jobs SET created_at=?,status=?,started_at=?,completed_at=?,expires_at=?,"
                "error_code=?, error_message='PRIVATE',result_json='PRIVATE' WHERE diagnosis_id=?",
                (
                    stamp,
                    status,
                    None if status == "queued" else "2026-11-30T00:00:01+00:00",
                    "2026-11-30T00:00:03+00:00" if status in {"completed", "failed", "expired"} else None,
                    stamp if idx >= 2 else None,
                    "X" * 130 if status == "failed" else None,
                    rid,
                ),
            )
    original = gateway_db.connection

    @contextmanager
    def guarded(path, *, readonly):
        assert readonly
        with original(path, readonly=True) as conn:
            conn.set_authorizer(
                lambda op, table, col, *_: (
                    sqlite3.SQLITE_DENY
                    if op == sqlite3.SQLITE_READ
                    and table == "async_jobs"
                    and col in {"result_json", "error_message", "site_ids_json", "question"}
                    else sqlite3.SQLITE_OK
                )
            )
            yield conn

    monkeypatch.setattr(gateway_db, "connection", guarded)
    items = []
    for page in range(1, 5):
        rows, more = read_tenant_runs(runs, TENANT_A, APP_A, page=page, limit=2)
        assert more is (page < 4)
        items.extend(rows)
    assert [r["run_id"] for r in items] == sorted([agent, *jobs], reverse=True)
    by_id = {r["run_id"]: r for r in items}
    for rid in jobs:
        r = by_id[rid]
        assert set(r) == set(by_id[agent])
        assert r["question"] == "运维周期可用报告（周报 2026-11-30 至 2026-12-06）"
        assert r["source"] == "periodic_report" and "PRIVATE" not in str(r)
    assert [by_id[i]["state"] for i in jobs] == [
        "issued",
        "running",
        "succeeded",
        "failed",
        "expired",
        "expired",
        "expired",
    ]
    success = by_id[jobs[2]]
    assert success["elapsed_ms"] == 2000 and success["delivery_mode"] == "diagnosis"
    assert success["result_expired"] is False
    assert [e["phase"] for e in success["trace"]] == ["dispatch", "dispatch", "completed"]
    assert by_id[jobs[3]]["reason"] == "X" * 128 and by_id[jobs[3]]["delivery_mode"] is None
    assert by_id[jobs[3]]["result_expired"] is True
    assert by_id[jobs[5]]["result_expired"] is True
    assert by_id[jobs[5]]["trace"][-1]["phase"] == "expired"
    assert read_tenant_runs(runs, TENANT_B, APP_B, run_id=jobs[0]) == ([], False)


def test_periodic_projection_allows_legacy_database_without_async_jobs(tmp_path):
    db = tmp_path / "legacy.db"
    store = AgentRunStore(db)
    with store._connection(write=True) as conn:
        conn.execute("DROP TABLE async_jobs")
    assert read_tenant_runs(store, TENANT_A, APP_A) == ([], False)
    assert read_tenant_runs(store, TENANT_A, APP_A, run_id="par_" + "a" * 32) == ([], False)
