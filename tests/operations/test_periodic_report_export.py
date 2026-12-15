"""验证交付的 Office 与 PDF 内容、工作表关系、摘要精度与脱敏边界。"""

import re
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from docx import Document
from pypdf import PdfReader

from aiops_diagnostics.operator.periodic_availability_attribution import AttributionOutcome
from aiops_diagnostics.operator.periodic_availability_report import assemble_periodic_report
from aiops_diagnostics.operator.periodic_report_export import (
    DOCX_CONTENT_TYPE,
    PDF_CONTENT_TYPE,
    XLSX_CONTENT_TYPE,
    build_periodic_summary_card,
    render_periodic_availability_report,
)
from operations.test_periodic_availability import DEVICE, START, fault, outage, report
from operations.test_periodic_availability_phase1b import period_report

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
    overview = result["sections"]["overview"]
    overview["kpi_board"].update(device_time_availability=0.8478, true_fault_free_order_rate=0.9275)
    card = build_periodic_summary_card(result=result, **META)
    date_range = "2026-07-01 至 2026-07-08"
    assert card == {
        **META,
        "effective_end": result["effective_end"],
        "is_partial_window": True,
        "cutoff_note": "统计截至 2026-07-01 09:00",
        "site_count": 1,
        "ai_diagnosis_status": "skipped_customer_edge",
        "date_range": date_range,
        "site_name": "全部授权场站",
        "summary": card["summary"],
        "priority_actions": card["priority_actions"],
        "metrics": {
            "gun_time_availability": "84.78%",
            "fault_free_order_rate": "92.75%",
            "unrecovered_hardware_faults": 1,
            "continuous_offline_piles": 1,
        },
        "metric_statuses": {
            "gun_time_availability": "warning",
            "fault_free_order_rate": "normal",
            "unrecovered_hardware_faults": "critical",
            "continuous_offline_piles": "critical",
        },
        "preview": {
            "url": "/v1/site-ops/availability-reports/par_test?view=preview",
            "action_label": "查看交互式预览报告",
            "schema_version": 1,
        },
        "report_file": {
            "title": f"充电桩场地运维可用报告（{date_range}）",
            "format": "docx",
            "url": "/v1/site-ops/availability-reports/par_test/file?format=docx",
        },
    }
    assert f"核对订单 {ORDER_NO}。" in card["summary"] and "[URL_REDACTED]" in card["summary"]
    assert card["priority_actions"][0].startswith("P0 【北站】")
    assert not any(s in repr(card) for s in ("13800138000", "token=bad", "https://", "storage_url"))
    site = result["sections"]["site_operations"][0]
    site["site_name"] = "北站 https://private.example"
    for ids, expected in ((["1"], "北站 [URL_REDACTED]"), (["1", "2"], "北站 [URL_REDACTED]")):
        selected = build_periodic_summary_card(result=result, site_ids=ids, export_format="pdf", **META)
        assert selected["site_name"] == expected and selected["report_file"]["url"].endswith("?format=pdf")
    site["site_name"] = None
    assert build_periodic_summary_card(result=result, site_ids=["s1"], **META)["site_name"] == "1"


@pytest.mark.parametrize(
    ("ratio", "display", "status"),
    [
        (None, "—", "unknown"),
        (0.79999, "80.00%", "critical"),
        (0.80, "80.00%", "warning"),
        (0.89999, "90.00%", "warning"),
        (0.90, "90.00%", "normal"),
    ],
)
def test_card_rate_status_uses_unrounded_measurement(ratio, display, status):
    result = {
        "device_time_availability": ratio,
        "true_fault_free_order_rate": ratio,
        "effective_end": META["window_end"],
    }
    card = build_periodic_summary_card(result=result, export_format="csv", **META)
    for key in ("gun_time_availability", "fault_free_order_rate"):
        assert (card["metrics"][key], card["metric_statuses"][key]) == (display, status)
    for key in ("unrecovered_hardware_faults", "continuous_offline_piles"):
        assert (card["metrics"][key], card["metric_statuses"][key]) == (0, "normal")
    assert card["report_file"]["format"] == "docx"
    assert not card["is_partial_window"] and card["cutoff_note"] is None


@pytest.mark.parametrize("fmt", ["docx", "pdf"])
@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("scope_empty", ("64748B", "64748B")),
        ("inventory_empty", ("64748B", "64748B")),
        ("order_only", ("64748B", "64748B")),
        ("observed", ("16A34A", "16A34A")),
        ("fault_only", ("DC2626", "64748B")),
        ("offline_only", ("64748B", "DC2626")),
        ("legacy", ("16A34A", "16A34A")),
    ],
)
def test_document_kpi_colors_distinguish_no_operating_devices(case, expected, fmt):
    baseline = report(
        assets=[dict(DEVICE, child_device_id="a", type=1)] if case == "observed" else [],
        orders=[dict(DEVICE, status=4)] if case == "order_only" else [],
        faults=[fault(10, None)] if case == "fault_only" else [],
        offline=[outage(20, None)] if case == "offline_only" else [],
    )
    if case == "scope_empty":
        baseline["reason_code"] = "SCOPE_EMPTY"
    result = (
        {}
        if case == "legacy"
        else assemble_periodic_report(baseline, AttributionOutcome("skipped_no_anomalies"))
    )
    key_counts = {
        "unrecovered_hardware_faults": int(case == "fault_only"),
        "continuous_offline_piles": int(case == "offline_only"),
    }
    card = build_periodic_summary_card(result=result, **META)
    for key, count in key_counts.items():
        assert card["metrics"][key] == count
        assert card["metric_statuses"][key] == ("critical" if count else "normal")

    payload = render_periodic_availability_report(result=result, fmt=fmt, **META)[2]
    if fmt == "docx":
        word = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        with ZipFile(BytesIO(payload)) as package:
            root = ET.fromstring(package.read("word/document.xml"))
        colors = [top.attrib[word + "color"] for top in root.findall(f".//{word}tcBorders/{word}top")]
        assert tuple(colors[2:4]) == expected
        return

    operations = PdfReader(BytesIO(payload)).pages[0].get_contents().operations
    color, strokes = None, []
    for operands, operator in operations:
        if operator == b"RG":
            color = "".join(f"{round(float(component) * 255):02X}" for component in operands)
        elif operator == b"S" and color in {"64748B", "16A34A", "DC2626", "D97706"}:
            strokes.append(color)
    assert tuple(strokes[2:4]) == expected


def test_dispatch_sorted_redacted_deduplicated_and_filled(result):
    overview = result["sections"]["overview"]
    overview["global_summary"] = "".join(overview["plain_summary_lines"])
    row = {
        "site_name": "西站 https://example.com",
        "spare_parts_guidance": "带枪头",
        "action": "现场试充 token=bad",
    }
    priorities = {"P2": [row], "P0": [row, row], "P1": [row]}
    overview["dispatch_priorities"] = priorities
    result["sections"]["quality_insights"]["next_period_priorities"] = ["检查锁扣", "检查锁扣", "核对信号"]
    card = build_periodic_summary_card(result=result, **META)
    assert all(term in card["summary"] for term in ("硬件故障", "持续离线", "看似在线", "统计截至"))
    # 场站名称和行动分别脱敏，URL 不能吞掉随后的现场建议。
    assert card["priority_actions"] == [
        f"{p} 【西站 [URL_REDACTED]】带枪头 现场试充 token=REDACTED" for p in ("P0", "P1", "P2")
    ]
    del priorities["P1"], priorities["P2"]
    assert build_periodic_summary_card(result=result, **META)["priority_actions"][1:] == [
        "检查锁扣",
        "核对信号",
    ]


def test_empty_and_healthy_cards_do_not_invent_work():
    result = {
        "total_operational_devices": 0,
        "total_valid_orders": 0,
        "sections": {"quality_insights": {"next_period_priorities": ["复核未恢复故障"]}},
    }
    card = build_periodic_summary_card(result=result, **META)
    assert "没有运营桩" in card["summary"] and "没有有效订单" in card["summary"]
    assert card["priority_actions"] == []
    result.update(
        total_operational_devices=1,
        total_valid_orders=1,
        device_time_availability=1.0,
        true_fault_free_order_rate=1.0,
    )
    card = build_periodic_summary_card(result=result, **META)
    assert "运行平稳" in card["summary"] and card["priority_actions"] == []


def test_ai_summary_ends_at_sentence_boundary(result):
    result["sections"]["overview"]["global_summary"] = "请先核对失联设备。" + "较长后文" * 60 + "。"
    assert build_periodic_summary_card(result=result, **META)["summary"].startswith("请先核对失联设备。")
    assert "较长后文" not in build_periodic_summary_card(result=result, **META)["summary"]


@pytest.mark.parametrize("fmt", ["docx", "xlsx", "pdf"])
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
        for name in ("Normal", "Title", "Heading 1", "Heading 2"):
            assert doc.styles[name].element.xpath(
                "./w:rPr/w:rFonts[@w:ascii='Microsoft YaHei']"
                "[@w:hAnsi='Microsoft YaHei'][@w:eastAsia='Microsoft YaHei']"
            )
        kpis = doc.tables[0]
        assert [c.text for c in kpis.rows[0].cells] == [
            "0.00%\n运营枪时可用率",
            "0.00%\n真实无故障订单率",
            "1\n未恢复硬件故障",
            "1\n持续离线桩数",
        ]
        assert all(
            cell._tc.xpath("./w:tcPr/w:tcBorders/w:top[@w:color='DC2626']") for cell in kpis.rows[0].cells
        )
        assert all(t.rows[0]._tr.xpath("./w:trPr/w:tblHeader") for t in doc.tables[1:])
        assert not any(t.rows[0].cells[0].text == "说明" for t in doc.tables)
        faults = next(t for t in doc.tables if t.cell(0, len(t.columns) - 1).text == "一线实操建议")
        assert len(faults.columns) == 6 and faults.cell(1, 0).text.endswith(f"ID: {SNOWFLAKE}")
        causes = next(t for t in doc.tables if t.rows[0].cells[-1].text == "证据链")
        assert len(causes.rows) == 7 and causes.cell(1, 0).text == "硬件本体故障"
        dispatch_table = next(t for t in doc.tables if t.cell(0, 0).text == "优先级")
        assert [r.cells[0].text for r in dispatch_table.rows[1:]] == ["P0"]
        assert all(
            line in [p.text for p in doc.paragraphs]
            for line in result["sections"]["overview"]["plain_summary_lines"]
        )
        text = "\n".join(p.text for p in doc.paragraphs)
        text += "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
    elif fmt == "pdf":
        assert mime == PDF_CONTENT_TYPE and data.startswith(b"%PDF-")
        pages = PdfReader(BytesIO(data)).pages
        assert len(pages) >= 1
        for n, page in enumerate(pages, 1):
            assert f"第 {n} 页" in page.extract_text() and "只读报告" in page.extract_text()
        first = pages[0].extract_text()
        assert all(
            label in first
            for label in ("运营枪时可用率", "真实无故障订单率", "未恢复硬件故障", "持续离线桩数")
        )

        text = "".join(page.extract_text() for page in pages)
        # 阅读器把可换行的单元格拆成多行；重组提取文本核对完整内容。
        text = text.replace("\n", "")
        for term in ("一、整体运营", "二、重点异常场站", "三、深度诊断", "四、设备资产", "急停按钮动作故障"):
            assert term in text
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
            assert styles.find("{*}cellXfs")[1].get("numFmtId") == "49"
            first_rows = ET.fromstring(z.read("xl/worksheets/sheet1.xml")).findall(".//{*}row")
            assert first_rows[0][0].get("s") != first_rows[1][0].get("s")

    assert "分母状态" not in text and not re.search(r"\d{4}-\d\d-\d\dT|\+00:00|\d+\.\d{4}%", text)
    if fmt in ("docx", "pdf"):
        assert "本周期未检出此类异常。" in text
        assert "约 0.1 天（7,200 秒）" in text
        assert "资产健康度总结与台账治理建议" in text
    else:
        assert "约 2.0 小时" in text and "台账健康度与治理建议" in text
    for expected in (
        "2026-07-01 07:00",
        "2026-07-01 08:00",
        "不可控异常 1 / 异常已人工处理 0 / 可控异常结束 0",
        "只读",
        "本地安全核算",
        "统计截至",
        "固件",
        "品牌",
        "证据链",
        "原代码：0x01",
        "原代码：187",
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


def test_pdf_escapes_markup_and_repeats_headers_across_pages():
    sites = [
        {"site_id": str(i), "site_name": f"测试站{i}", "site_summary": "现场记录 <script>&"}
        for i in range(80)
    ]
    _, _, data = render_periodic_availability_report(result={"sites": sites}, fmt="pdf", **META)
    pages = [page.extract_text() for page in PdfReader(BytesIO(data)).pages]
    assert sum("场站一分钟诊断" in page for page in pages) >= 2
    assert sum(page.count("<script>&") for page in pages) == len(sites)
    assert "测试站79" in "".join(pages)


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
        "2081678153754288129",
        "2127896781380714497",
        "2127896781380714499",
        "OD202607011234567890",
        "ORD-2026070112345678",
        "TP_1234567890123456",
        "SN-13800138000",
        "CD20260701123456",
        "PILE.001-123456789012",
    )
    for fmt in ("docx", "xlsx", "pdf"):
        _, _, data = render_periodic_availability_report(result=result, fmt=fmt, **META)
        if fmt == "docx":
            doc = Document(BytesIO(data))
            text = "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
        elif fmt == "pdf":
            text = "".join(page.extract_text() for page in PdfReader(BytesIO(data)).pages).replace("\n", "")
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


def test_utc_stored_beijing_windows_format_inclusive_dates_and_readable_cutoff():
    monthly = build_periodic_summary_card(
        report_id="par_dec",
        period_type="monthly",
        window_start="2026-11-30T16:00:00+00:00",
        window_end="2026-12-31T16:00:00+00:00",
        result={"effective_end": "2026-12-04T03:48:08.407008+00:00"},
        export_format="pdf",
    )
    assert monthly["date_range"] == "2026-12-01 至 2026-12-31"
    assert monthly["report_file"]["title"] == "充电桩场地运维可用报告（2026-12-01 至 2026-12-31）"
    assert monthly["cutoff_note"] == "统计截至 2026-12-04 11:48"
    assert "统计截至 2026-12-04 11:48。" in monthly["summary"]

    weekly = build_periodic_summary_card(
        report_id="par_wk",
        period_type="weekly",
        window_start="2026-11-29T16:00:00+00:00",
        window_end="2026-12-06T16:00:00+00:00",
        result={"effective_end": "2026-12-06T16:00:00+00:00"},
    )
    assert weekly["date_range"] == "2026-11-30 至 2026-12-06"
    assert weekly["cutoff_note"] is None

    filename, _, _ = render_periodic_availability_report(
        report_id="par_dec",
        period_type="monthly",
        window_start="2026-11-30T16:00:00+00:00",
        window_end="2026-12-31T16:00:00+00:00",
        result={"effective_end": "2026-12-04T03:48:08.407008+00:00"},
        fmt="pdf",
    )
    assert filename == "运维可用月报 2026-12-01 至 2026-12-31（统计截至 2026-12-04 11-48）.pdf"


def test_summary_card_handles_non_finite_nulls_whitespace_and_numeric_site_id():
    non_finite = build_periodic_summary_card(
        result={
            "device_time_availability": float("nan"),
            "true_fault_free_order_rate": float("inf"),
            "sections": None,
            "ai_diagnosis_trace": None,
            "sites": [{"site_id": "2081678153754288129", "unrecovered_hardware_faults": None}],
        },
        site_ids=["1990990768688599040"],
        **META,
    )
    assert non_finite["metrics"]["gun_time_availability"] == "—"
    assert non_finite["metric_statuses"]["gun_time_availability"] == "unknown"
    assert non_finite["metrics"]["fault_free_order_rate"] == "—"
    assert non_finite["metric_statuses"]["fault_free_order_rate"] == "unknown"
    assert non_finite["site_name"] == "2081678153754288129"

    null_nested = build_periodic_summary_card(
        result={
            "sections": {
                "overview": {
                    "global_summary": "   \n  ",
                    "plain_summary_lines": None,
                    "dispatch_priorities": {
                        "P0": [
                            {
                                "site_id": "2081678153754288129",
                                "spare_parts_guidance": "   ",
                                "action": "   ",
                            },
                            {"site_id": "2081678153754288129", "action": "检查断路器"},
                        ],
                        "P1": None,
                    },
                },
                "quality_insights": {"next_period_priorities": [None, "安排常规巡检"]},
            }
        },
        **META,
    )
    assert null_nested["summary"] and not null_nested["summary"].startswith(" ")
    assert null_nested["priority_actions"] == ["P0 【2081678153754288129】检查断路器", "安排常规巡检"]


def test_exports_tolerate_non_finite_scalars_and_null_nested_sections():
    dirty_payload = {
        "device_time_availability": float("nan"),
        "true_fault_free_order_rate": True,
        "unavailable_gun_seconds": float("nan"),
        "sections": {
            "overview": {
                "meta": None,
                "plain_summary_lines": None,
                "dispatch_priorities": {
                    "P0": [{"site_id": "2081678153754288129", "action": "检查断路器"}],
                    "P1": None,
                    "P2": None,
                },
            },
            "site_operations": [
                {
                    "site_id": "2081678153754288129",
                    "site_name": "容错站",
                    "device_time_availability": float("inf"),
                    "true_fault_free_order_rate": False,
                    "unrecovered_hardware_faults": None,
                    "continuously_offline_devices": [
                        {"device_code": "DEV-01", "offline_seconds": float("nan")},
                        {"device_code": "DEV-02", "offline_seconds": float("inf")},
                        {"device_code": "DEV-03", "offline_seconds": float("-inf")},
                        {"device_code": "DEV-04", "offline_seconds": True},
                    ],
                }
            ],
            "root_cause_distribution": {
                "categories": [
                    {
                        "label": "证据不足/未知原因",
                        "event_count": 1,
                        "affected_abnormal_orders": 0,
                        "percentage": float("nan"),
                        "summary": "异常百分比兜底",
                        "evidence_chain": [],
                    }
                ]
            },
            "quality_insights": {
                "sub_health_warnings": None,
                "stability_assessment": None,
                "next_period_priorities": None,
            },
        },
    }
    for fmt in ("docx", "xlsx", "pdf", "html"):
        _, _, content = render_periodic_availability_report(result=dirty_payload, fmt=fmt, **META)
        assert content
        if fmt == "html":
            text = content.decode()
        elif fmt == "pdf":
            text = "".join(p.extract_text() for p in PdfReader(BytesIO(content)).pages).replace("\n", "")
        elif fmt == "docx":
            doc = Document(BytesIO(content))
            text = "\n".join(p.text for p in doc.paragraphs) + "\n".join(
                c.text for t in doc.tables for r in t.rows for c in r.cells
            )
        else:
            with ZipFile(BytesIO(content)) as z:
                text = "\n".join(
                    z.read(n).decode("utf-8") for n in z.namelist() if n.startswith("xl/worksheets/sheet")
                )
        assert "容错站" in text and "DEV-01" in text
        assert not re.search(r"\b(nan|inf)\b|nan%|inf%", text.lower())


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
    for fmt in ("xlsx", "docx", "pdf"):
        _, _, content = render_periodic_availability_report(result=result, fmt=fmt, **META)
        if fmt == "pdf":
            pages = PdfReader(BytesIO(content)).pages
            text = "".join(page.extract_text() for page in pages).replace("\n", "")
            assert re.findall(r"一分钟诊断 (\d+)", text) == [str(n) for n in range(32, 0, -1)]
            assert text.count("约 33.9 天") == len(sites)
            continue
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
                xml = ET.fromstring(z.read("xl/worksheets/sheet4.xml"))
                seconds = [c.findtext("{*}v") for c in xml.findall(".//{*}c") if c.get("r").startswith("H")]
                assert seconds.count("2925595") == len(sites)
        else:
            doc = Document(BytesIO(content))
            ranking = next(t for t in doc.tables if t.cell(0, 0).text == "排名")
            site_column = [r.cells[1].text.split("\n")[0] for r in ranking.rows[1:]]
            faults = [t for t in doc.tables if t.rows[0].cells[-1].text == "一线实操建议"]
            offline = [t for t in doc.tables if t.rows[0].cells[-1].text == "累计失联时长"]
            assert [t.cell(1, 0).text for t in faults] == [f"F-{n}" for n in range(32, 0, -1)]
            assert [t.cell(1, 0).text for t in offline] == [f"O-{n}" for n in range(32, 0, -1)]
            assert all(t.cell(1, 4).text == "约 33.9 天（2,925,595 秒）" for t in offline)
            assert site_column == expected
            continue
        assert [v for v in site_column if v in expected] == expected
        assert [v for v in inventory if v in expected] == expected * 2
        assert durations.count("约 33.9 天") == len(sites)


def test_reader_versions_share_narrative_six_causes_and_merged_idle_dispatch():
    assets = [
        dict(
            DEVICE,
            site_id=str(i),
            site_name=name,
            device_id=str(SNOWFLAKE + i),
            device_code=f"桩-{i}",
            child_device_id=str(SNOWFLAKE + 100 + i),
            type=1,
        )
        for i, name in enumerate(("急修站", "第一空闲站", "第二空闲站", "反复保护站"))
    ]
    baseline = period_report(
        assets=assets,
        faults=[
            {**fault(1, None), **assets[0], "error_code": "0x02"},
            *[{**fault(t, t + 1), **assets[3], "error_code": "0x2000"} for t in (1, 3, 5)],
        ],
    )
    res = assemble_periodic_report(baseline, AttributionOutcome("skipped_customer_edge"))
    overview = res["sections"]["overview"]
    assert "P2 隐患与闲置跟踪有 3 站，其中 2 站" in overview["plain_summary_lines"][1]
    assert len(res["sections"]["site_operations"]) == 4
    texts = [res["report_markdown"]]
    for fmt in ("docx", "pdf"):
        _, _, blob = render_periodic_availability_report(result=res, fmt=fmt, **META)
        if fmt == "pdf":
            texts.append("".join(page.extract_text() for page in PdfReader(BytesIO(blob)).pages))
        else:
            doc = Document(BytesIO(blob))
            dispatch = next(t for t in doc.tables if t.cell(0, 0).text == "优先级")
            assert [c.text for c in dispatch.rows[0].cells] == [
                "优先级",
                "场站名称",
                "核心问题现象（客观事实）",
                "备件/工具提示",
                "第一步现场行动",
            ]
            assert [r.cells[0].text for r in dispatch.rows[1:]] == ["P0", "P2", "P2"]
            texts.append("\n".join(el.text for el in doc.element.body.xpath(".//w:t")))
    for raw in texts:
        text = re.sub(r"\s+", "", raw)
        dispatch = text.split("本期紧急派单分级清单", 1)[1].split("二、重点异常场站", 1)[0]
        assert not re.search(r"\d{19}", dispatch)
        assert dispatch.count("2个零订单闲置场站（第一空闲站、第二空闲站）") == 1
        assert dispatch.count("燃油车占位") == 1 and "处置完成后现场试充验证" not in dispatch
        assert all(
            x not in text
            for x in (
                "skipped_customer_edge",
                "标准故障字典映射：",
                "按当前证据归集",
                "主型号",
                "三句话看本期运营",
                "怎么看这些指标",
            )
        )
        assert all(str(x) in text.split("未恢复硬件故障清单")[1] for x in (SNOWFLAKE, SNOWFLAKE + 100))
        assert "【P2】反复保护站" in text and "【P2】第一空闲站" not in text
        for p in [
            *overview["plain_summary_lines"],
            overview["dispatch_intro"],
            overview["kpi_interpretation"],
            "下面按问题严重程度逐站梳理",
            "前两章看的是",
            "把运营桩按固件版本",
            "晚间用电高峰",
        ]:
            assert re.sub(r"\s+", "", p) in text
        causes = text.split("异常事件六大标准归因分布")[1].split("亚健康设备预警榜单")[0]
        assert all(r["label"] in causes for r in res["sections"]["root_cause_distribution"]["categories"])
    card = build_periodic_summary_card(result=res, **META)
    assert card["ai_diagnosis_status"] == "skipped_customer_edge"
    assert "skipped_customer_edge" not in card["summary"]
    assert all("skipped_customer_edge" not in item for item in card["priority_actions"])


def test_baseline_only_export_keeps_translated_sub_health_details():
    baseline = report(
        assets=[dict(DEVICE, child_device_id="a", type=1)],
        faults=[dict(fault(t, t + 1), error_code="0x2000") for t in (0, 2, 4)],
    )
    _, _, blob = render_periodic_availability_report(result=baseline, fmt="docx", **META)
    doc = Document(BytesIO(blob))
    warnings = next(t for t in doc.tables if t.cell(0, 1).text == "设备桩编码")
    assert len(warnings.rows) == 2
    assert warnings.cell(1, 2).text == "频繁报错自愈"
    assert warnings.cell(1, 5).text == "交流输入过压/欠压保护（原代码：0x2000）"


def test_persisted_inventory_is_folded_before_summary_and_all_files(result):
    from aiops_diagnostics.operator import periodic_report_export as export

    site = result["sections"]["site_operations"][0]
    first = site["unrecovered_hardware_faults"][0]
    legacy = dict(first, fault_time="2026-07-01T00:00:02+00:00")
    legacy.pop("open_record_count")
    site["unrecovered_hardware_faults"] = [legacy] * 7280 + [first]
    assert build_periodic_summary_card(result=result, **META)["metrics"]["unrecovered_hardware_faults"] == 1
    (merged,) = export._dedupe_open_faults(site["unrecovered_hardware_faults"])
    assert (merged["fault_time"], merged["latest_fault_time"], merged["open_record_count"]) == (
        first["fault_time"],
        legacy["fault_time"],
        7281,
    )
    assert export._dedupe_open_faults([merged, legacy])[0]["open_record_count"] == 7282
    from operations.test_periodic_report_i18n import file_text

    for fmt in ("pdf", "docx", "xlsx"):
        _, _, blob = render_periodic_availability_report(result=result, fmt=fmt, **META)
        assert "重复未闭合7,281条" in re.sub(r"\s+", "", file_text(blob, fmt))
    assert "open_record_count" not in legacy and first["open_record_count"] == 1


def test_export_cache_is_single_flight_content_keyed_and_bounded(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from time import sleep

    from aiops_diagnostics.operator import periodic_report_export as export

    calls = []
    rendering = False

    def render(report_id, period, start, end, result, fmt, language, timezone, site_ids):
        nonlocal rendering
        assert not rendering
        rendering = True
        sleep(0.002)
        calls.append((report_id, result.copy(), fmt, language, timezone))
        rendering = False
        return ("report", "test", bytes(result.get("size", 1)))

    def get(report_id="a", result=None, **kw):
        return render_periodic_availability_report(
            **{**META, "report_id": report_id, **kw}, result=result or {}
        )

    export._clear_export_cache()
    monkeypatch.setattr(export, "_render_file", render)
    try:
        gate = Barrier(4)

        def concurrent(key):
            gate.wait()
            return get(key)

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(concurrent, ("a", "b", "a", "b")))
        assert len(calls) == 2
        for key in ("a", "b", "c", "d", "a", "e", "b"):
            get(key)
        assert len(calls) == 6  # b was the least recently read when e arrived
        get("b", result={"v": 1})
        get("b", fmt="pdf")
        get("b", language="en")
        get("b", timezone="UTC")
        get("b", site_ids=[])
        get("b", site_ids=[1])
        get("b", site_ids=["1"])
        assert len(calls) == 12
        export._clear_export_cache()
        monkeypatch.setattr(export, "_EXPORT_CACHE_BYTES", 8)
        for key, size in (("a", 4), ("b", 4), ("a", 4), ("c", 4), ("b", 4), ("d", 9), ("d", 9)):
            get(key, result={"size": size})
        assert len(calls) == 18
        for bad in ("abc", b"1", 123, {"1": True}):
            with pytest.raises(ValueError, match="site_ids"):
                get("b", site_ids=bad)
    finally:
        export._clear_export_cache()
