"""验证交付的 OOXML 内容、工作表关系、摘要精度与脱敏边界。"""

from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from docx import Document

from aiops_diagnostics.operator.periodic_availability_attribution import AttributionOutcome
from aiops_diagnostics.operator.periodic_availability_report import assemble_periodic_report
from aiops_diagnostics.operator.periodic_report_export import (
    DOCX_CONTENT_TYPE,
    XLSX_CONTENT_TYPE,
    build_periodic_summary_card,
    render_periodic_availability_report,
)
from operations.test_periodic_availability import DEVICE, START, fault, outage, report

SNOWFLAKE = 1234567890123456789
ORDER_NO = "ORD-2099999999999999999"
META = {
    "report_id": "par_test",
    "period_type": "weekly",
    "window_start": START.isoformat(),
    "window_end": "2026-07-08T08:00:00+08:00",
}


@pytest.fixture
def result():
    r = report(
        assets=[dict(DEVICE, child_device_id="a", type=1)],
        faults=[dict(fault(1, None), error_code="0x01")],
        offline=[outage(-3600, None)],
        orders=[dict(DEVICE, status=2, stopped_reason_code="187", order_no=ORDER_NO)],
    )
    assert r["abnormal_order_samples"][0]["order_no"] == ORDER_NO
    full = assemble_periodic_report(
        r,
        AttributionOutcome(
            "skipped_customer_edge",
            global_summary=f"核对订单 {ORDER_NO}。电话：13800138000 https://localhost/key token=bad",
        ),
    )
    full["sections"]["site_operations"][0]["device_time_availability"] = None
    full["sections"]["site_operations"][0]["unrecovered_hardware_faults"][0]["device_id"] = SNOWFLAKE
    full["sections"]["site_operations"][0]["unrecovered_hardware_faults"][0]["device_code"] = (
        "ghp_secretvalue"
    )
    return full


def test_summary_keeps_measured_values_and_cutoff(result):
    card = build_periodic_summary_card(result=result, **META)
    assert card["is_partial_window"] and card["cutoff_note"] == "统计截至 " + result["effective_end"]
    assert card["site_count"] == 1 and card["ai_diagnosis_status"] == "skipped_customer_edge"
    observed = result["device_time_availability"]
    assert card["metrics"]["device_time_availability"] == {"value": observed, "display": f"{observed:.4%}"}
    assert card["metrics"]["effective_abnormal_orders"] == {"value": 1, "total_valid_orders": 1}
    assert card["metrics"]["pending_action_assets"] == {
        "value": 2,
        "unrecovered_fault_count": 1,
        "continuous_offline_count": 1,
    }
    old = build_periodic_summary_card(result={"effective_end": "2026-07-08T00:00:00Z"}, **META)
    assert old["metrics"]["true_fault_free_order_rate"] == {"value": None, "display": "—"}
    assert not old["is_partial_window"] and old["cutoff_note"] is None


@pytest.mark.parametrize("fmt", ["docx", "xlsx"])
def test_rendered_documents(result, fmt):
    filename, mime, data = render_periodic_availability_report(result=result, **META, fmt=fmt)
    assert (
        filename.endswith("." + fmt)
        and "周报" in filename
        and "统计截至" in filename
        and len(filename) <= 180
    )
    assert not set(filename).intersection('":/\\')
    if fmt == "docx":
        assert mime == DOCX_CONTENT_TYPE
        doc = Document(BytesIO(data))
        chapter_titles = [p.text for p in doc.paragraphs if p.style.name == "Heading 1"]
        assert [title[:2] for title in chapter_titles] == ["一、", "二、", "三、", "四、"]
        assert all(
            word in title
            for word, title in zip(
                ("运营大盘", "异常场站", "亚健康", "批次稳定性"), chapter_titles, strict=True
            )
        )
        dispatch_table = next(t for t in doc.tables if t.cell(0, 0).text == "优先级")
        assert [r.cells[0].text for r in dispatch_table.rows[1:]] == ["P0", "P1", "P2"]
        assert all(
            line in [p.text for p in doc.paragraphs]
            for line in result["sections"]["overview"]["plain_summary_lines"]
        )
        text = "\n".join(p.text for p in doc.paragraphs)
        text += "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
    else:
        assert mime == XLSX_CONTENT_TYPE
        with ZipFile(BytesIO(data)) as z:
            wb = ET.fromstring(z.read("xl/workbook.xml"))
            rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
            sheets = wb.findall(".//{*}sheet")
            assert [s.get("name") for s in sheets] == [
                "汇总看板",
                "归因分布与批次切片",
                "场站运行排行",
                "待处置故障与离线清单",
            ]
            text = ""
            sheet_texts = []
            for sheet in sheets:
                rid = sheet.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
                xml = ET.fromstring(z.read("xl/" + rels[rid]))
                assert xml.find(".//{*}pane").get("state") == "frozen"
                assert not xml.findall(".//{*}f")
                sheet_texts.append("\n".join(t.text or "" for t in xml.findall(".//{*}t")))
                for c in xml.findall(".//{*}c"):
                    word = c.findtext("{*}is/{*}t")
                    if word:
                        assert c.get("t") == "inlineStr"
                        if word == str(SNOWFLAKE):
                            assert c.get("s") == "1"
                        text += "\n" + word
                    else:
                        assert c.findtext("{*}v") != str(SNOWFLAKE)
            dashboard, diagnosis, ranking, inventory = sheet_texts
            assert all(word in dashboard for word in ("派单分级", "P0", "P1", "P2", "不可用枪秒"))
            assert all(
                word in diagnosis for word in ("启动充电握手超时", "原代码：187", "台账健康度", "异常表现")
            )
            assert ORDER_NO in diagnosis and f"核对订单 {ORDER_NO}。" in dashboard
            assert "北站" in ranking and "一分钟诊断" in ranking
            assert all(
                word in inventory
                for word in ("北站", "急停按钮动作故障", "原代码：0x01", "无需备件", "2.0 小时")
            )
            styles = ET.fromstring(z.read("xl/styles.xml"))
            assert styles.find(".//{*}xf[@numFmtId='49']") is not None

    for expected in (
        "只读",
        "客户边缘不调用模型",
        "统计截至",
        "固件",
        "品牌",
        "证据链",
        "2.0 小时",
        "原代码：0x01",
        "原代码：187",
        "台账健康度与治理建议",
        "未恢复硬件故障",
        str(SNOWFLAKE),
        f"核对订单 {ORDER_NO}。",
        "[URL_REDACTED]",
        "token=REDACTED",
    ):
        assert expected in text
    assert not any(
        secret in text for secret in ("localhost/key", "token=bad", "13800138000", "ghp_secretvalue")
    )


def test_prefixed_ids_and_gun_code_preserved_verbatim():
    result = {
        "effective_end": "2026-07-08T00:00:00+00:00",
        "ai_diagnosis_status": "completed",
        "abnormal_order_samples": [
            {
                "order_no": "OD202607011234567890",
                "site_id": "2081678153754288129",
                "device_id": "2127896781380714497",
                "child_device_id": "2127896781380714499",
                "stopped_reason_content": "充电无流",
            },
            {
                "order_no": "ORD-2026070112345678",
                "site_id": "2081678153754288129",
                "device_id": "TP_1234567890123456",
                "child_device_id": "SN-13800138000",
                "stopped_reason_content": "输出异常",
            },
        ],
        "sections": {
            "overview": {
                "meta": {"effective_end": "2026-07-08T00:00:00+00:00"},
                "kpi_board": {"device_time_availability": 0.99, "true_fault_free_order_rate": 0.98},
                "noise_funnel": {"effective_abnormal_orders": 2},
            },
            "site_operations": [
                {
                    "site_id": "2081678153754288129",
                    "site_name": "测试场站",
                    "unrecovered_hardware_faults": [
                        {
                            "device_id": "2127896781380714497",
                            "device_code": "CD20260701123456",
                            "child_device_id": "2127896781380714499",
                            "child_device_code": "PILE.001-123456789012",
                            "error_code": "E101",
                            "fault_time": "2026-07-01 10:00:00",
                            "category_label": "硬件故障",
                            "error_reason": "模块报错",
                            "diagnosis_note": "待更换",
                        }
                    ],
                    "continuously_offline_devices": [],
                }
            ],
        },
    }
    expected_ids = (
        "OD202607011234567890",
        "ORD-2026070112345678",
        "TP_1234567890123456",
        "SN-13800138000",
        "CD20260701123456",
        "PILE.001-123456789012",
    )
    for fmt in ("docx", "xlsx"):
        _, _, data = render_periodic_availability_report(result=result, fmt=fmt, **META)
        if fmt == "docx":
            doc = Document(BytesIO(data))
            text = "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
        else:
            with ZipFile(BytesIO(data)) as z:
                text = "\n".join(
                    z.read(name).decode("utf-8")
                    for name in z.namelist()
                    if name.startswith("xl/worksheets/sheet")
                )
        for identifier in expected_ids:
            assert identifier in text, f"{fmt} mangled {identifier}"
        assert "REDACTED" not in text


def test_rejects_unknown_format():
    with pytest.raises(ValueError, match="format"):
        render_periodic_availability_report(result={}, fmt="csv", **META)


def test_exports_follow_frozen_site_order_and_keep_tail_records():
    sites = [
        {
            "site_id": f"site-{n}",
            "site_name": f"场站{n}",
            "site_summary": f"一分钟诊断 {n}",
            "unrecovered_hardware_faults": [{"device_code": f"F-{n}", "error_code": "0x02"}],
            "continuously_offline_devices": [{"device_code": f"O-{n}", "offline_seconds": 2925595}],
        }
        for n in range(32, 0, -1)
    ]
    result = {"sections": {"site_operations": sites}}
    expected = [site["site_name"] for site in sites]
    for fmt in ("xlsx", "docx"):
        _, _, content = render_periodic_availability_report(result=result, fmt=fmt, **META)
        if fmt == "xlsx":
            with ZipFile(BytesIO(content)) as z:

                def column(sheet, pos):
                    root = ET.fromstring(z.read(f"xl/worksheets/sheet{sheet}.xml"))
                    return [
                        c.text
                        for r in root.findall(".//{*}row")
                        for c in r.findall(f"{{*}}c[@r='{pos}{r.get('r')}']/{{*}}is/{{*}}t")
                    ]

                site_column = column(3, "B")
                inventory = column(4, "B")
                durations = column(4, "I")
        else:
            doc = Document(BytesIO(content))
            tables = {t.rows[0].cells[-1].text: t for t in doc.tables}
            site_column = [r.cells[1].text for r in tables["场站一分钟诊断"].rows[1:]]
            inventory = [
                r.cells[1].text for key in ("诊断与实操建议", "失联时长") for r in tables[key].rows[1:]
            ]
            durations = [r.cells[-1].text for r in tables["失联时长"].rows[1:]]
        assert [v for v in site_column if v in expected] == expected
        assert [v for v in inventory if v in expected] == expected * 2
        assert durations.count("2,925,595 秒（约 33.9 天）") == len(sites)
