"""以注入的模型回合检验工具交互、预算、归因守恒和退化交付。"""

import json
import re
from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace

import pytest

from aiops_diagnostics.common.model_request import ModelRequestError, ModelTurnResult, ToolCall
from aiops_diagnostics.operator import periodic_availability_attribution as ai
from aiops_diagnostics.operator import periodic_availability_runner as runner
from aiops_diagnostics.operator.periodic_availability import build_report
from aiops_diagnostics.operator.periodic_availability_report import (
    _format_compact_duration,
    _format_display_datetime,
    _format_status_breakdown,
    _percent,
    assemble_periodic_report,
)
from operations.test_periodic_availability import DEVICE, END, START, fault, outage, report


def run(step, **kwargs):
    r = report(faults=[fault(1, None)], offline=[outage(2, None)], orders=[dict(DEVICE, status=2)])
    out = ai.run_ai_attribution(
        baseline=r,
        mysql_source=None,
        site_ids=("1",),
        agent_settings=None,
        provider=SimpleNamespace(wire_api="responses"),
        model_step=step,
        api_key_resolver=kwargs.pop("api_key_resolver", lambda *a, **k: "fake"),
        **kwargs,
    )
    return r, out


def test_multi_call_and_conservation(monkeypatch):
    monkeypatch.setattr(ai.evidence, "evidence_individual_timeline", lambda src, **kw: [kw["ascending"]])

    def step(**kw):
        assert "资深运营总监与智能运维管家" in kw["messages"][0]["content"]
        assert kw["max_output_tokens"] >= 8192
        if kw["tools"]:
            assert len(kw["tools"]) == 5
            return ModelTurnResult(
                "",
                (
                    ToolCall("a", "evidence_individual_timeline", '{"device_id":"d"}'),
                    ToolCall("b", "evidence_site_spatial", '{"site_id":"other"}'),
                ),
            )
        tool_msgs = [m["content"] for m in kw["messages"] if m.get("role") == "tool"]
        assert tool_msgs == ["[true]", tool_msgs[1]] and "error" in tool_msgs[1]
        assert kw["messages"][-1]["role"] == "user" and "不再提供工具调用" in kw["messages"][-1]["content"]
        data = {
            "device_time_availability": 99,
            "cluster_attributions": [
                {
                    "cluster_id": "FC-001",
                    "category": "hardware_fault",
                    "evidence_chain": ["个体时序确认枪头持续过温"],
                    "event_count": 888,
                },
                {"cluster_id": "FAKE", "category": "hardware_fault", "evidence_chain": ["伪造"]},
            ],
            "site_narratives": {"outside": "bad", "1": "核对设备"},
        }
        return ModelTurnResult("```json\n" + json.dumps(data) + "\n```")

    baseline, out = run(step, max_rounds=2)
    assert out.status == "completed" and out.trace["tool_calls"] == 2
    assert len(out.cluster_attributions) == 1 and out.site_narratives == {"1": "核对设备"}
    r = assemble_periodic_report(baseline, out)
    for k in baseline.keys() - {"phase", "ai_diagnosis_status"}:
        assert r[k] == baseline[k]
    cats = r["sections"]["root_cause_distribution"]["categories"]
    assert len(cats) == 6 and sum(c["event_count"] for c in cats) == 2
    assert sum(c["affected_abnormal_orders"] for c in cats) == cats[0]["affected_abnormal_orders"] == 1
    for title in ("运营概览", "技术归因分布", "场站运营明细", "质量洞察", "下一周期优先建议"):
        assert title in r["report_markdown"]


def test_invalid_category_and_status():
    _, out = run(
        lambda **kw: ModelTurnResult('{"cluster_attributions":[{"cluster_id":"FC-001","category":"other"}]}')
    )
    assert out.cluster_attributions[0]["category"] == "insufficient_evidence"
    for content in ("not json", "{}", "[]"):
        baseline, out = run(lambda value=content, **kw: ModelTurnResult(value))
        assert out.status == "degraded_timeout_or_budget"
        assert out.status not in assemble_periodic_report(baseline, out)["report_markdown"]
    _, out = run(lambda **kw: ModelTurnResult("", (ToolCall("a", "tool", "{}"),)), max_rounds=1)
    assert out.status == "degraded_timeout_or_budget"

    def reject(**kw):
        raise ModelRequestError("quota_exhausted")

    for _, out in (run(reject), run(None, api_key_resolver=lambda *a, **kw: "")):
        assert out.status == "degraded_model_unavailable"


@pytest.mark.parametrize(
    ("role", "faults", "expected"),
    [
        ("customer-edge", [fault(1, None)], "skipped_customer_edge"),
        ("control-plane", [], "skipped_no_anomalies"),
    ],
)
def test_no_model_branches(monkeypatch, role, faults, expected):
    monkeypatch.setattr(
        runner, "resolve_query_scope", lambda _: SimpleNamespace(site_ids=("1",), user_id=None)
    )
    monkeypatch.setattr(runner, "scoped_mysql_source", lambda *args: nullcontext(None))
    monkeypatch.setattr(
        runner, "read_baseline", lambda *args: dict(assets=[], orders=[], faults=faults, offline=[])
    )
    monkeypatch.setattr(runner, "run_ai_attribution", lambda **kw: pytest.fail("不应调用模型"))
    runtime = SimpleNamespace(gateway_settings=SimpleNamespace(role=role), diagnostic_settings=None)
    assert (
        runner.compute_report(
            runtime, None, period_type="daily", site_ids=None, window_start=START, window_end=END
        )["ai_diagnosis_status"]
        == expected
    )


def test_wall_clock_and_per_round_limits():
    _, out = run(lambda **kw: pytest.fail("预算已耗尽"), max_seconds=0)
    assert out.status == "degraded_timeout_or_budget" and out.trace["rounds"] == 0
    call = ToolCall("a", "evidence_physical_specs", '{"spec":"test"}')
    _, out = run(lambda **kw: ModelTurnResult("", (call, call)), max_tool_calls_per_round=1)
    assert out.status == "degraded_timeout_or_budget" and out.trace["tool_calls"] == 0


def test_packet_caps_and_fallback_for_unseen_clusters():
    baseline = report(faults=[dict(fault(0, None), error_code=f"UNMAPPED_{i}") for i in range(35)])
    packet = ai.build_baseline_packet(baseline)
    assert len(packet["fault_clusters"]) == len(packet["unrecovered_hardware_faults"]) == 30
    assert "abnormal_orders_by_device" not in packet["sites"][0]
    r = assemble_periodic_report(baseline, ai.AttributionOutcome("degraded_model_unavailable"))
    distribution = r["sections"]["root_cause_distribution"]
    assert len(distribution["cluster_attributions"]) == distribution["categories"][-1]["event_count"] == 35


@pytest.mark.parametrize("load_success", [True, False])
def test_reloads_settings_only_for_attribution(monkeypatch, tmp_path, load_success):
    path = tmp_path / "settings.env"
    path.touch()
    old, new = object(), object()

    def load(selected):
        assert selected == path
        if not load_success:
            raise ValueError
        return SimpleNamespace(agent=new)

    monkeypatch.setattr(runner.Settings, "from_config", load)
    monkeypatch.setattr(
        runner, "resolve_query_scope", lambda _: SimpleNamespace(site_ids=("1",), user_id=None)
    )
    monkeypatch.setattr(runner, "scoped_mysql_source", lambda *args: nullcontext("scoped"))
    monkeypatch.setattr(
        runner, "read_baseline", lambda *args: dict(assets=[], orders=[], faults=[fault(1, None)], offline=[])
    )

    def stage2(**kw):
        assert kw["mysql_source"] == "scoped" and kw["site_ids"] == ("1",)
        assert kw["agent_settings"] is (new if load_success else old)
        return ai.AttributionOutcome("completed", global_summary="复核")

    monkeypatch.setattr(runner, "run_ai_attribution", stage2)
    runtime = SimpleNamespace(
        gateway_settings=SimpleNamespace(server_config_file=path),
        diagnostic_settings=SimpleNamespace(agent=old),
    )
    r = runner.compute_report(
        runtime, None, period_type="daily", site_ids=None, window_start=START, window_end=END
    )
    assert r["sections"]["overview"]["meta"]["scope_mode"] == "all"
    assert r["sections"]["overview"]["global_summary"] == "复核"


def test_snowflake_ids_cross_window_unrecovered_and_null_tool_args(monkeypatch):
    sid = "1900000000000000101"
    did = "1823456789012345678"
    cid = "1823456789012345679"
    dcode = "20260611010121"
    ono = "2026113012345678901"
    dev = {"device_id": did, "device_code": dcode, "site_id": sid, "site_name": "南站"}
    baseline = report(
        assets=[{**dev, "child_device_id": cid, "type": 1, "device_type_name": "FastDC"}],
        orders=[
            {
                **dev,
                "order_no": ono,
                "child_device_id": cid,
                "status": 5,
                "type": 0,
                "stopped_reason_content": "[E001] 枪头过温",
            }
        ],
        faults=[
            {
                **dev,
                "child_device_id": cid,
                "child_device_code": "G1",
                "error_code": "E001",
                "error_reason": "[E001] 枪头过温",
                "firmware_version": "v2",
                "fault_time": START - timedelta(seconds=600),
                "recover_time": None,
            }
        ],
    )
    packet = ai.build_baseline_packet(baseline)
    assert packet["sites"][0]["site_id"] == sid
    assert packet["abnormal_order_samples"][0]["site_id"] == sid
    assert packet["abnormal_order_samples"][0]["order_no"] == ono
    assert packet["unrecovered_hardware_faults"][0]["fault_id"] == "UF-001"

    seen = {}

    def fake_timeline(source, device_id, window_start, window_end, **kw):
        seen["device_id"] = device_id
        seen["child_device_id"] = kw.get("child_device_id")
        return [
            {
                "event_id": 1823456789012345601,
                "site_id": sid,
                "device_id": did,
                "device_code": dcode,
                "order_no": ono,
                "error_reason": "[E001] 枪头过温",
            }
        ]

    monkeypatch.setattr(ai.evidence, "evidence_individual_timeline", fake_timeline)
    turns = iter(
        [
            ModelTurnResult(
                "",
                (
                    ToolCall(
                        "t1",
                        "evidence_individual_timeline",
                        json.dumps({"device_id": did, "child_device_id": None}),
                    ),
                ),
            ),
            ModelTurnResult(
                json.dumps(
                    {
                        "global_summary": f"桩 {dcode} 关联订单 {ono} 持续过温",
                        "site_narratives": {sid: f"站点 {sid} 需排查桩 {dcode}"},
                        "unrecovered_fault_categories": {"UF-001": "hardware_fault"},
                        "unrecovered_fault_notes": {"UF-001": f"跨窗未恢复，涉及单号 {ono}"},
                    },
                    ensure_ascii=False,
                )
            ),
        ]
    )
    seen_tool_payload = {}

    def step(**kw):
        for msg in kw["messages"]:
            if msg.get("role") == "tool":
                seen_tool_payload["body"] = json.loads(msg["content"])
        return next(turns)

    outcome = ai.run_ai_attribution(
        baseline=baseline,
        mysql_source="mysql",
        site_ids=(sid,),
        agent_settings=SimpleNamespace(select_provider=lambda _: SimpleNamespace(wire_api="responses")),
        model_step=step,
        api_key_resolver=lambda *a, **k: "k",
    )
    assert outcome.status == "completed"
    assert seen["device_id"] == did and seen["child_device_id"] is None
    assert seen_tool_payload["body"][0]["site_id"] == sid
    assert seen_tool_payload["body"][0]["order_no"] == ono
    assembled = assemble_periodic_report(baseline, outcome, tenant_id="1900000000000000001")
    assert assembled["sections"]["overview"]["meta"]["tenant_id"] == "1900000000000000001"
    assert dcode in assembled["sections"]["overview"]["global_summary"]
    assert ono in assembled["sections"]["overview"]["global_summary"]
    station = assembled["sections"]["site_operations"][0]
    assert sid in station["site_summary"]
    uf = station["unrecovered_hardware_faults"][0]
    assert uf["fault_id"] == "UF-001"
    assert uf["category"] == "hardware_fault"
    assert ono in uf["diagnosis_note"]
    assert "[E001] 枪头过温" in assembled["report_markdown"]


def test_evidence_required_offline_attribution_carryover_and_tool_deadline(monkeypatch):
    import time

    # 1. 跨窗离线仅计枪秒，不冒充本期新发离线事件；窗内新发离线 OE-001 可获归因。
    baseline = report(
        assets=[{**DEVICE, "child_device_id": "a", "type": 1}],
        offline=[outage(-600, 300), outage(600, 900)],
    )
    assert baseline["raw_offline_records"] == 2
    assert baseline["in_window_offline_events"] == 1
    assert baseline["effective_abnormal_events"] == 1
    packet = ai.build_baseline_packet(baseline)
    assert packet["in_window_offline_events"][0]["event_id"] == "OE-001"

    # 2. 无 evidence_chain 的具体分类被降级为 insufficient_evidence；有证据的 OE-001 正确计入分类。
    out_unverified = ai.run_ai_attribution(
        baseline=baseline,
        mysql_source="mysql",
        site_ids=("1",),
        agent_settings=SimpleNamespace(select_provider=lambda _: SimpleNamespace(wire_api="responses")),
        model_step=lambda **kw: ModelTurnResult(
            json.dumps(
                {
                    "cluster_attributions": [
                        {"cluster_id": "OE-001", "category": "site_common_cause", "evidence_chain": []}
                    ]
                }
            )
        ),
        api_key_resolver=lambda *a, **k: "k",
    )
    assert out_unverified.cluster_attributions[0]["category"] == "insufficient_evidence"

    out_verified = ai.run_ai_attribution(
        baseline=baseline,
        mysql_source="mysql",
        site_ids=("1",),
        agent_settings=SimpleNamespace(select_provider=lambda _: SimpleNamespace(wire_api="responses")),
        model_step=lambda **kw: ModelTurnResult(
            json.dumps(
                {
                    "cluster_attributions": [
                        {
                            "cluster_id": "OE-001",
                            "category": "site_common_cause",
                            "evidence_chain": ["同站多桩同期离线"],
                        }
                    ]
                }
            )
        ),
        api_key_resolver=lambda *a, **k: "k",
    )
    assembled = assemble_periodic_report(baseline, out_verified)
    cats = {c["category"]: c for c in assembled["sections"]["root_cause_distribution"]["categories"]}
    assert cats["site_common_cause"]["event_count"] == 1
    assert cats["insufficient_evidence"]["event_count"] == 0

    # 3. 仅有已恢复的窗内离线事件时，runner 仍会触发 Stage-2 归因而不是 skipped_no_anomalies。
    called = []
    monkeypatch.setattr(
        runner, "resolve_query_scope", lambda _: SimpleNamespace(tenant_id="t", site_ids=("1",), user_id=None)
    )
    monkeypatch.setattr(runner, "scoped_mysql_source", lambda *a: nullcontext("mysql"))
    monkeypatch.setattr(
        runner,
        "read_baseline",
        lambda *a: dict(assets=[], orders=[], faults=[], offline=[outage(600, 900)]),
    )
    monkeypatch.setattr(
        runner,
        "run_ai_attribution",
        lambda **kw: (called.append(True), ai.AttributionOutcome("completed", global_summary="ok"))[1],
    )
    runtime = SimpleNamespace(
        gateway_settings=SimpleNamespace(role="control-plane"), diagnostic_settings=None
    )
    res = runner.compute_report(
        runtime, None, period_type="daily", site_ids=None, window_start=START, window_end=END
    )
    assert called == [True] and res["ai_diagnosis_status"] == "completed"

    # 4. 慢取证调用遵守 max_seconds 截止时间，不在等待中长期阻塞；超长取证仍返回合法 JSON。
    monkeypatch.setattr(ai.evidence, "evidence_physical_specs", lambda *a, **kw: time.sleep(0.25))
    t0 = time.monotonic()
    _, out_timeout = run(
        lambda **kw: ModelTurnResult("", (ToolCall("t", "evidence_physical_specs", '{"spec":"x"}'),)),
        max_seconds=0.05,
    )
    assert out_timeout.status == "degraded_timeout_or_budget"
    assert time.monotonic() - t0 < 0.2
    monkeypatch.setattr(
        ai.evidence, "evidence_physical_specs", lambda *a, **kw: [{"blob": "z" * 500} for _ in range(25)]
    )
    ok, payload = ai._tool_result(
        ToolCall("t", "evidence_physical_specs", '{"spec":"x"}'), "mysql", ("1",), START, END
    )
    assert ok and json.loads(payload)["truncated"] is True

    # 5. 末轮无工具时追加收敛指令；DSML 伪工具标记 fail-closed 降级，简短前言+合法 JSON 可正常解析。
    _, out_dsml = run(
        lambda **kw: ModelTurnResult(
            '<｜｜DSML｜｜ calls><｜｜DSML｜｜ invoke name="x"/></｜｜DSML｜｜ calls>'
        ),
        max_rounds=1,
    )
    assert out_dsml.status == "degraded_timeout_or_budget"
    _, out_prefixed = run(
        lambda **kw: ModelTurnResult(
            '按 { 格式分析完成：\n```json\n{"global_summary":"DSML模块已收敛"}\n```'
        ),
        max_rounds=1,
    )
    assert out_prefixed.status == "completed" and out_prefixed.global_summary == "DSML模块已收敛"
    _, out_unclosed = run(
        lambda **kw: ModelTurnResult('[{"global_summary":"不应接受"}'),
        max_rounds=1,
    )
    assert out_unclosed.status == "degraded_timeout_or_budget"


@pytest.mark.parametrize("fenced", [False, True])
def test_attribution_accepts_backticks_in_json_string(fenced):
    summary = "采集日志使用三个反引号（```）作为分隔符"
    payload = json.dumps({"global_summary": summary}, ensure_ascii=False)
    if fenced:
        payload = f"分析完成：\n```json\n{payload}\n```"
    _, out = run(lambda **kw: ModelTurnResult(payload), max_rounds=1)
    assert out.status == "completed"
    assert out.global_summary == summary


@pytest.mark.parametrize("status", ["skipped_customer_edge", "degraded_model_unavailable"])
def test_dictionary_evidence_and_conservation_without_model(status):
    from copy import deepcopy

    codes = ("0x01", "0x02", "0x2000", "404", "0x800", "0x2001")
    baseline = report(
        faults=[dict(fault(i, None), error_code=code) for i, code in enumerate(codes)],
        offline=[outage(0, None)],
        orders=[dict(DEVICE, status=2, order_count=4)],
    )
    frozen = deepcopy(baseline)
    result = assemble_periodic_report(baseline, ai.AttributionOutcome(status))
    sections = result["sections"]
    assert frozen == baseline
    for k in frozen.keys() - {"phase", "ai_diagnosis_status"}:
        assert result[k] == frozen[k]
    by_code = {f["error_code"]: f for f in sections["site_operations"][0]["unrecovered_hardware_faults"]}
    for code, cat in zip(
        codes, ["hardware_fault"] * 2 + ["site_common_cause"] * 2 + ["insufficient_evidence"] * 2, strict=True
    ):
        assert by_code[code]["category"] == cat and code in by_code[code]["error_code_display"]
    records = sections["root_cause_distribution"]["cluster_attributions"]
    for item in records:
        if "error_code" in item:
            assert item["category"] == by_code[item["error_code"]]["category"]
            if item["category"] != "insufficient_evidence":
                assert by_code[item["error_code"]]["error_code_display"] in item["evidence_chain"][0]
        else:
            assert item["category"] == "insufficient_evidence" and not item["evidence_chain"]
    rows = sections["root_cause_distribution"]["categories"]
    assert sum(r["event_count"] for r in rows) == baseline["effective_abnormal_events"] == 7
    assert sum(r["affected_abnormal_orders"] for r in rows) == baseline["effective_abnormal_orders"] == 4
    assert status not in sections["overview"]["status_banner"] and result["ai_diagnosis_status"] == status
    guidance = sections["overview"]["dispatch_priorities"]["P0"][0]["spare_parts_guidance"]
    assert "同型号整流模块" in guidance and "万用表" in guidance and "最长" not in guidance


def period_report(*, period="weekly", observed_hours=24, assets=(), orders=(), faults=(), offline=()):
    return build_report(
        period_type=period,
        window_start=START,
        window_end=START + timedelta(days={"daily": 1, "weekly": 7, "monthly": 31}[period]),
        as_of=START + timedelta(hours=observed_hours),
        assets=assets,
        orders=orders,
        faults=faults,
        offline=offline,
    )


@pytest.mark.parametrize(("period", "idle_flag"), [("daily", False), ("weekly", True), ("monthly", True)])
def test_dispatch_zero_order_dead_site_first_and_idle_only_in_long_windows(period, idle_flag):
    sites = [
        dict(DEVICE, site_id=str(i), site_name=name, device_id=f"d{i}", child_device_id="a", type=1)
        for i, name in enumerate(("平稳站", "难充站", "全站失联", "抽风站"))
    ]
    baseline = period_report(
        period=period,
        assets=[dict(d, pile_brand="oCpp1.6") for d in sites],
        orders=[
            dict(sites[1], status=2, stopped_reason_content="[187]"),
            dict(sites[1], status=1, order_count=99),
        ],
        offline=[{**outage(-7200, None), **sites[2]}],
        faults=[
            {**fault(i, i + 1), **sites[3], "error_code": "404" if i == 1 else "0x2000"} for i in range(50)
        ],
    )
    sections = assemble_periodic_report(baseline, ai.AttributionOutcome("skipped_customer_edge"))["sections"]
    ops = sections["site_operations"]
    assert len(ops) == 4 and [s["site_name"] for s in ops[:2]] == ["全站失联", "难充站"]
    assert "0.00%" in ops[0]["site_summary"] and "1.1 天" in ops[0]["site_summary"]
    queue = sections["overview"]["dispatch_priorities"]
    assert [r["site_name"] for r in queue["P1"]] == ["难充站"] and "氧化" in queue["P1"][0]["action"]
    assert queue["P1"][0]["spare_parts_guidance"] == "枪头清洁工具、锁扣与针脚备件"
    p2 = {r["site_name"]: r for r in queue["P2"]}
    assert p2["抽风站"]["spare_parts_guidance"] == "巡检记录、万用表"
    if idle_flag:
        assert p2["平稳站"]["spare_parts_guidance"] == "无需备件"
    assert ("平稳站" in p2) == idle_flag
    assert "50 次" in p2["抽风站"]["reason"] and "接地线" in p2["抽风站"]["action"]
    q = sections["quality_insights"]
    warning = q["sub_health_warnings"][0]
    assert warning["site_name"] == "抽风站" and warning["risk_pattern_label"] == "频繁报错自愈"
    assert "原代码：404" in warning["top_error_codes_display"] and "电压波动" in warning["advice"]
    ledger = "".join(q["stability_assessment"]["ledger_governance"])
    assert all(key in ledger for key in ("固件版本", "设备型号", "桩品牌", "100.00%", "4 台", "台有过故障"))
    assert "补录" in "".join(q["next_period_priorities"]) and "补录" in "".join(
        q["stability_assessment"]["insights"]
    )


def test_verified_model_overrides_dictionary_only_with_evidence():
    baseline = report(
        faults=[dict(fault(0, None), error_code="0x01"), dict(fault(1, None), error_code="0x02")]
    )
    out = ai.AttributionOutcome(
        "completed",
        cluster_attributions=[
            {"cluster_id": "FC-001", "category": "site_common_cause", "evidence_chain": ["同站供电记录证实"]},
            {"cluster_id": "FC-002", "category": "single_device_network", "evidence_chain": []},
        ],
        unrecovered_fault_notes={"FC-001": "已核对同站记录。"},
        unrecovered_fault_categories={"UF-002": "single_device_network"},
    )
    result = assemble_periodic_report(baseline, out)["sections"]
    first, second = result["root_cause_distribution"]["cluster_attributions"]
    assert first["category"] == "site_common_cause" and second["category"] == "hardware_fault"
    f1, f2 = result["site_operations"][0]["unrecovered_hardware_faults"]
    assert f1["category"] == "site_common_cause" and f1["diagnosis_note"] == "已核对同站记录。"
    assert f2["category"] == "hardware_fault" and "整流模块" in f2["diagnosis_note"]


def test_report_projects_only_safe_text_without_touching_baseline():
    from copy import deepcopy

    code = "PILE-202612031234567890"
    baseline = report(
        faults=[
            dict(
                fault(0, None),
                device_code=code,
                error_reason="联系 13800138000 https://localhost/download token=hidden",
            )
        ]
    )
    before = deepcopy(baseline)
    out = ai.AttributionOutcome("completed", global_summary=f"请复查桩 {code}，电话 13900139000。")
    result = assemble_periodic_report(baseline, out)
    assert baseline == before
    for rendered in (str(result["sections"]), result["report_markdown"]):
        assert code in rendered and "localhost/download" not in rendered
        assert all(value not in rendered for value in ("hidden", "13800138000", "13900139000"))


def test_full_inventory_reaches_markdown_and_governance_beyond_prompt_limits():
    assets = [
        dict(DEVICE, device_id=f"D{i:02}", device_code=f"桩{i:02}", firmware_version=f"批次{i:02}")
        for i in range(35)
    ]
    faults = [{**fault(t, t + 1), **d, "error_code": "0x02"} for d in assets for t in (0, 2, 4)]
    result = assemble_periodic_report(
        report(assets=assets, faults=faults), ai.AttributionOutcome("skipped_customer_edge")
    )
    quality = result["sections"]["quality_insights"]
    assert (
        len(quality["sub_health_warnings"]) == 35
        and len(quality["stability_assessment"]["slices"]["firmware_version"]) == 35
    )
    assert all(name in result["report_markdown"] for name in ("桩34", "批次34"))
    assert all(
        c["category"] == "hardware_fault"
        for c in result["sections"]["root_cause_distribution"]["cluster_attributions"]
    )


def test_p0_dispatch_queue_matches_severity_order_and_ai_cluster_propagates_to_ch2():
    busy = {"device_id": "d1", "device_code": "P-BUSY", "site_id": "10", "site_name": "高单量单故障站"}
    dead = {"device_id": "d2", "device_code": "P-DEAD", "site_id": "20", "site_name": "全站瘫痪零单站"}
    baseline = report(
        assets=[dict(busy, child_device_id="g1", type=1), dict(dead, child_device_id="g2", type=1)],
        orders=[dict(busy, order_no=f"OD{i:014d}", status=2) for i in range(5)],
        faults=[dict(fault(0, None), **busy, child_device_id="g1", error_code="0x01")],
        offline=[dict(outage(-30 * 86400, None), **dead)],
    )
    out = ai.AttributionOutcome(
        "completed",
        cluster_attributions=[
            {
                "cluster_id": "FC-001",
                "category": "site_common_cause",
                "summary": "同站停电联动触发急停保护。",
                "evidence_chain": ["evidence_site_spatial 确认同站多桩同期失电"],
            }
        ],
    )
    result = assemble_periodic_report(baseline, out)
    site_names = [s["site_name"] for s in result["sections"]["site_operations"]]
    p0_names = [item["site_name"] for item in result["sections"]["overview"]["dispatch_priorities"]["P0"]]
    assert site_names == ["全站瘫痪零单站", "高单量单故障站"]
    assert p0_names == ["全站瘫痪零单站", "高单量单故障站"]
    busy_site = next(s for s in result["sections"]["site_operations"] if s["site_id"] == "10")
    uf = busy_site["unrecovered_hardware_faults"][0]
    assert uf["category"] == "site_common_cause"
    assert uf["diagnosis_note"] == "同站停电联动触发急停保护。"


def test_display_uses_beijing_minutes_compact_durations_and_measured_rates():
    assert _format_display_datetime("2026-11-30T16:35:59.123456+00:00") == "2026-12-01 00:35"
    assert _format_display_datetime(None) == "—"
    assert [_format_compact_duration(n) for n in (None, 0, 59, 60, 3599, 3600, 86400, 2925595)] == [
        "—",
        "0 秒",
        "59 秒",
        "约 1 分钟",
        "约 60 分钟",
        "约 1.0 小时",
        "约 1.0 天",
        "约 33.9 天",
    ]
    assert [_percent(r) for r in (None, float("nan"), float("inf"), 0, 0.90577, 0.8378, 0.0606)] == [
        "—",
        "—",
        "—",
        "0.00%",
        "90.58%",
        "83.78%",
        "6.06%",
    ]
    assert (
        _format_status_breakdown({"6": 2, "2": 0, "3": 0, "5": 6})
        == "不可控异常 0 / 异常已人工处理 0 / 可控异常结束 6 / 状态6 2"
    )


def test_markdown_ranks_all_sites_but_only_expands_relevant_evidence():
    devices = [
        dict(DEVICE, site_id=str(i), device_id=f"d{i}", site_name=f"示例站{i}", child_device_id="a", type=1)
        for i in range(4)
    ]
    baseline = report(
        assets=devices,
        faults=[dict(fault(-600, None), **devices[1], error_code="0x01")],
        offline=[dict(outage(-120, None), **devices[2])],
        orders=[dict(devices[3], status=5)],
    )
    result = assemble_periodic_report(baseline, ai.AttributionOutcome("skipped_customer_edge"))
    md, sections = result["report_markdown"], result["sections"]
    assert md.startswith("# 充电桩场地运维周期可用报告\n\n统计周期：2026-07-01 至 2026-07-01")
    assert len(sections["overview"]["plain_summary_lines"]) == 2
    assert not re.search(r"\d{4}-\d\d-\d\dT|\+00:00", md)
    detail, ranking = md.split("### 场站运行总览排行")
    for rank, site in enumerate(sections["site_operations"], 1):
        assert site["total_operational_devices"] == site["total_operational_guns"] == 1
        assert f"| {rank} | {site['site_name']} " in ranking
    assert all(re.search(f"#### 【[^】]+】示例站{i}", detail) for i in (1, 2, 3))
    assert not re.search("#### 【[^】]+】示例站0", detail)
    assert md.count("| 桩编码 | 枪编号 |") == md.count("| 桩编码 | 设备规格 |") == 1
    assert "2026-07-01 07:50" in detail and "2026-07-01 07:58" in detail
    assert "仍有跨窗未恢复故障" in md and "本期未检出高频" in md
    assert "| 证据不足/未知原因 | 0 | 1 | 0.00% |" in md
    assert "| 硬件本体故障 | 0 | 0 | 0.00% | 本周期未检出此类异常。" in md
    assert "分母状态" not in md
    queue = {row["site_name"]: row for row in sections["overview"]["dispatch_priorities"]["P0"]}
    assert queue["示例站1"]["spare_parts_guidance"] == "无需备件"
    assert "旋转复位急停按钮" in queue["示例站1"]["action"]
    assert "万用表" in queue["示例站2"]["spare_parts_guidance"]
    assert "1 台桩持续失联" in queue["示例站2"]["reason"] and "通信指示灯" in queue["示例站2"]["action"]


def test_no_assets_explains_missing_denominator_without_empty_tables():
    md = assemble_periodic_report(report(), ai.AttributionOutcome("skipped_no_anomalies"))["report_markdown"]
    assert "无运营枪口（分母为 0）" in md and "NO_OPERATIONAL_GUNS" not in md
    assert md.count("\n| ---") == 2  # 双栏看板及完整六类守恒表。


def test_model_prose_uses_business_labels_without_changing_counts_or_identifiers():
    baseline = report(faults=[dict(fault(0, None), error_code="0x02")])
    summary = (
        "completed。标准故障字典映射：故障码404，另见0x02和停机码187。"
        "共 404 笔，订单 ORD-187；不能将故障码4041认作同一编码。"
    )
    result = assemble_periodic_report(baseline, ai.AttributionOutcome("completed", global_summary=summary))
    md = result["report_markdown"]
    assert "completed" not in md and "标准故障字典映射：" not in md
    assert all(f"（原代码：{code}）" in md for code in ("404", "0x02", "187"))
    assert "共 404 笔，订单 ORD-187" in md and "故障码4041" in md
    assert result["ai_diagnosis_status"] == "completed"
