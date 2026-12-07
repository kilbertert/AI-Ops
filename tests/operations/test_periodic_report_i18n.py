"""从周期作业的结构化结果生成真实文件，检查业务文本而非只看语言字段。"""

import json
import re
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from pypdf import PdfReader

from aiops_diagnostics.common.i18n import (
    DEFAULT_LANGUAGE,
    NON_CHINESE_LANGUAGES,
    SUPPORTED_LANGUAGES,
    chinese_leak,
    language_spec,
)
from aiops_diagnostics.common.model_request import ModelTurnResult, ToolCall
from aiops_diagnostics.operator.periodic_availability_attribution import AttributionOutcome
from aiops_diagnostics.operator.periodic_availability_report import assemble_periodic_report
from aiops_diagnostics.operator.periodic_fault_dictionary import (
    ATTRIBUTION_CATEGORIES,
    DEFAULT_FAULT_DICTIONARY,
    attribution_category_label,
    format_duration_human,
    format_fault_label,
    format_order_stop_label,
    localize_entry,
    lookup_fault,
    lookup_order_stop,
)
from aiops_diagnostics.operator.periodic_fault_dictionary_i18n import FAULT_COPY
from aiops_diagnostics.operator.periodic_report_copy import REPORT_COPY, report_copy
from aiops_diagnostics.operator.periodic_report_export import (
    build_periodic_summary_card,
    render_periodic_availability_report,
)
from operations.test_periodic_availability import fault, outage, report
from operations.test_periodic_availability_phase1b import period_report, run

ASSET = dict(
    site_id="1",
    site_name="Harbor",
    device_id="1971001100123456789",
    device_code="CHG-X",
    child_device_id="a",
    child_device_code="A1",
    type=1,
    firmware_version="3.4",
    pile_brand="ACME",
    device_type_name="Turbo",
    protocol="YKC1.6",
)
ORDER = "ORD-1971001100123456790"


def measured(site="Harbor", *, build=report):
    item = dict(ASSET, site_name=site)
    return build(
        assets=[item],
        orders=[dict(item, order_no=ORDER, status=2, stopped_reason_content="handshake [187]")],
        faults=[dict(fault(1, None), **item, error_code="0x02", error_reason="module A unavailable")],
        offline=[dict(outage(2, None), **item)],
    )


def export_args(result):
    return dict(
        report_id="par_abc",
        result=result,
        **{k: result[k] for k in ("period_type", "window_start", "window_end")},
    )


def file_text(data, fmt):
    if fmt == "pdf":
        return "\n".join(page.extract_text() for page in PdfReader(BytesIO(data)).pages)
    with ZipFile(BytesIO(data)) as zip_file:
        if fmt == "xlsx":
            names = [n for n in zip_file.namelist() if n.startswith("xl/worksheets/")]
        else:
            names = [
                n for n in zip_file.namelist() if n == "word/document.xml" or n.startswith("word/footer")
            ]
        return "\n".join(
            node.text or ""
            for name in names
            for node in ET.fromstring(zip_file.read(name)).iterfind(".//{*}t")
        )


def test_inventory_covers_all_builtin_codes_and_report_messages():
    assert set(REPORT_COPY) == set(SUPPORTED_LANGUAGES)
    assert set(FAULT_COPY) == set(SUPPORTED_LANGUAGES) - {DEFAULT_LANGUAGE}
    entries = DEFAULT_FAULT_DICTIONARY.entries
    for lang in SUPPORTED_LANGUAGES:
        c = report_copy(lang)
        assert c.keys() == REPORT_COPY[DEFAULT_LANGUAGE].keys()
        assert all(c.values())
        if lang != DEFAULT_LANGUAGE:
            assert set(FAULT_COPY[lang]["entries"]) == {e.standard_name for e in entries}
            assert c["title"] != REPORT_COPY[DEFAULT_LANGUAGE]["title"]
            if lang != "en":
                assert c["overview1"] != REPORT_COPY["en"]["overview1"]
        names = c["tabs"].split("~")
        assert len(set(names)) == 4 and all(
            0 < len(name) <= 31 and not re.search(r"[\[\]:*?/\\]", name) for name in names
        )
        texts = [*c.values(), *(attribution_category_label(cat, lang) for cat in ATTRIBUTION_CATEGORIES)]
        for entry in entries:
            local = localize_entry(entry, lang)
            lookup = lookup_fault if entry.event_source == "fault" else lookup_order_stop
            assert lookup(entry.raw_codes[0], language=lang) == local
            assert local.standard_name and local.ops_action and local.spare_parts_tag
            texts.extend([local.standard_name, local.ops_action, local.spare_parts_tag])
        texts.extend(
            (
                format_fault_label("0x03", language=lang),
                format_order_stop_label("187", language=lang),
                format_duration_human(7200, language=lang),
            )
        )
        if lang in NON_CHINESE_LANGUAGES:
            assert not chinese_leak("\n".join(texts))


@pytest.mark.parametrize("language", SUPPORTED_LANGUAGES)
def test_frozen_report_all_surfaces(language):
    baseline = measured()
    first = baseline["sites"][0]["unrecovered_hardware_faults"][0]
    first.update(open_record_count=7281, latest_fault_time=first["fault_time"])
    result = assemble_periodic_report(
        baseline, AttributionOutcome("skipped_customer_edge"), language=language
    )
    frozen = result["sections"]["site_operations"][0]["unrecovered_hardware_faults"][0]
    assert (frozen["open_record_count"], frozen["latest_fault_time"]) == (7281, first["fault_time"])
    sections = result["sections"]
    assert sections["overview"]["meta"]["language"] == language
    assert len(sections["overview"]["plain_summary_lines"]) == 2
    causes = sections["root_cause_distribution"]["categories"]
    assert len(causes) == 6 and sum(r["event_count"] for r in causes) == result["effective_abnormal_events"]
    c = report_copy(language)
    args = export_args(result)
    card = build_periodic_summary_card(**args)
    assert card["ai_diagnosis_status"] == "skipped_customer_edge"
    assert card["site_name"] == c["all_sites"]
    md = result["report_markdown"]
    assert all(heading in md for heading in (c["ch1"], c["ch2"], c["ch3"], c["ch4"]))
    assert ORDER in md and ASSET["device_id"] in md
    assert c["repeated_open"].format(n=7281).strip() in md
    texts = [md, json.dumps(card, ensure_ascii=False)]
    for fmt in ("pdf", "docx", "xlsx"):
        name, _, data = render_periodic_availability_report(fmt=fmt, **args)
        assert name.endswith("." + fmt) and not re.search(r'[<>:"/\\|?*]', name)
        text = file_text(data, fmt)
        compact = re.sub(r"\s+", "", text)
        assert ORDER in compact and ASSET["device_id"] in compact
        assert "7,281" in compact
        assert "skipped_customer_edge" not in text
        if fmt == "xlsx":
            with ZipFile(BytesIO(data)) as z:
                wb = ET.fromstring(z.read("xl/workbook.xml"))
                assert [s.get("name") for s in wb.findall(".//{*}sheet")] == c["tabs"].split("~")
        texts.append(text)
    if language in NON_CHINESE_LANGUAGES:
        assert not chinese_leak("\n".join(texts))


@pytest.mark.parametrize("language", SUPPORTED_LANGUAGES)
def test_mixed_scripts_survive_pdf(language):
    site = "万尾金滩(牛鼻湾农庄)"
    narrative = ("ตรวจสอบอุปกรณ์ ที่สถานี (" + site + ") សូមពិនិត្យ ឧបករណ៍ 84.78% P0. ") * 12
    r = assemble_periodic_report(
        measured(site), AttributionOutcome("completed", global_summary=narrative), language=language
    )
    _, _, data = render_periodic_availability_report(**export_args(r), fmt="pdf")
    text = re.sub(r"\s+", "", file_text(data, "pdf"))
    assert all(token in text for token in ("万尾金滩", "牛鼻湾农庄", "84.78%", "P0"))


@pytest.mark.parametrize("language", SUPPORTED_LANGUAGES)
def test_model_writes_natural_language_values_in_the_job_language(language):
    seen = []

    def step(**kw):
        seen.append(kw["messages"][0]["content"])
        if kw["tools"]:
            return ModelTurnResult("", (ToolCall("once", "unknown", "{}"),))
        assert report_copy(language)["budget"] in kw["messages"][-1]["content"]
        assert language_spec(language).name in kw["messages"][-1]["content"]
        return ModelTurnResult('{"global_summary":"OK"}')

    _, out = run(step, language=language, max_rounds=2)
    assert out.status == "completed" and language_spec(language).name in seen[0]
    if language in NON_CHINESE_LANGUAGES:
        assert "Do not write Chinese prose" in seen[0]


def test_xlsx_preserves_separate_identifiers_seconds_and_raw_record_columns():
    r = assemble_periodic_report(
        measured("Harbor\x01West"), AttributionOutcome("skipped_customer_edge"), language="en"
    )
    _, _, content = render_periodic_availability_report(**export_args(r), fmt="xlsx")
    c = report_copy("en")
    with ZipFile(BytesIO(content)) as z:
        root = ET.fromstring(z.read("xl/worksheets/sheet4.xml"))
        rows = [
            [cell.findtext("{*}is/{*}t") or cell.findtext("{*}v") for cell in row]
            for row in root.findall(".//{*}row")
        ]
    hdr = next(row for row in rows if c["elapsed"] in row)
    data = rows[rows.index(hdr) + 1]
    values = dict(zip(hdr, data, strict=True))
    assert values[c["site_id"]] == "1" and values[c["site"]] == "HarborWest"
    assert values[c["device_id"]] == ASSET["device_id"] and values[c["device"]] == "CHG-X"
    assert float(values[c["elapsed"]]) == 3598
    assert any(c["parts"] in row and c["gun_id"] in row and c["gun"] in row for row in rows)


def test_localized_empty_scope_is_not_an_asset_quality_finding():
    b = report()
    a = AttributionOutcome("skipped_no_anomalies")
    no_assets = assemble_periodic_report(b, a, language="en")
    forbidden = assemble_periodic_report(dict(b, reason_code="SCOPE_EMPTY"), a, language="en")
    c = report_copy("en")
    assert c["no_assets"] in no_assets["report_markdown"]
    assert c["scope_empty"] in forbidden["report_markdown"]
    assert c["scope_empty"] in build_periodic_summary_card(**export_args(forbidden))["summary"]


def test_localized_card_keeps_urgent_outages_without_orders_and_bounds_ai_prose():
    b = report(assets=[ASSET], offline=[dict(outage(2, None), **ASSET)])
    r = assemble_periodic_report(b, AttributionOutcome("skipped_customer_edge"), language="en")
    assert (
        report_copy("en")["card_impact"].format(faults=0, offline=1).split(".")[0]
        in build_periodic_summary_card(**export_args(r))["summary"]
    )
    r["sections"]["overview"]["global_summary"] = "ตรวจสอบสถานี " * 350
    assert len(build_periodic_summary_card(**export_args(r), language="th")["summary"]) <= 200


def test_non_default_legacy_records_tolerate_partial_rows_and_nonfinite_durations():
    r = measured()
    r["sections"] = {
        "overview": {"dispatch_priorities": {"P0": [{"site_id": "7", "action": "Inspect"}]}},
        "site_operations": [
            {
                "site_id": "7",
                "site_name": "Harbor",
                "continuously_offline_devices": [{"device_code": "ABC", "offline_seconds": float("nan")}],
            }
        ],
        "root_cause_distribution": {
            "categories": [
                dict(
                    label="Pending",
                    percentage=float("nan"),
                    event_count=1,
                    affected_abnormal_orders=0,
                    summary="Awaiting evidence",
                )
            ]
        },
    }
    for fmt in ("xlsx", "docx", "pdf"):
        _, _, content = render_periodic_availability_report(**export_args(r), fmt=fmt, language="en")
        text = file_text(content, fmt)
        assert "Harbor" in text and "ABC" in text and not re.search(r"\b(nan|inf)\b", text.lower())


@pytest.mark.parametrize("language", SUPPORTED_LANGUAGES)
def test_five_dispatch_columns_merge_idle_sites_without_altering_site_inventory(language):
    assets = [dict(ASSET, site_id=str(i), site_name=f"Depot-{i}", device_id=f"d{i}") for i in (1, 2)]
    r = assemble_periodic_report(
        period_report(assets=assets),
        AttributionOutcome("skipped_no_anomalies"),
        language=language,
    )
    c = report_copy(language)
    dispatch = r["report_markdown"].split(c["dispatch"], 1)[1].split(c["ch2"], 1)[0]
    rows = [s for s in dispatch.splitlines() if s.startswith("| P2 ")]
    assert (
        len(rows) == 1
        and len(rows[0].split("|")) == 7
        and all(name in rows[0] for name in ("Depot-1", "Depot-2"))
    )
    assert len(r["sections"]["site_operations"]) == 2


@pytest.mark.parametrize("language", sorted(NON_CHINESE_LANGUAGES | {"zh-Hant"}))
def test_dispatch_assigns_facts_kit_and_action_to_separate_columns(language):
    r = assemble_periodic_report(measured(), AttributionOutcome("skipped_customer_edge"), language=language)
    (record,) = r["sections"]["overview"]["dispatch_priorities"]["P0"]
    c = report_copy(language)
    assert record["spare_parts_guidance"] == c["part_rectifier"] + "; " + c["tool_meter"]
    assert record["action"] == c["check_rectifier"] and record["action"] not in record["reason"]
    assert "CHG-X" in record["reason"] and "0x02" in record["reason"]


@pytest.mark.parametrize("language", SUPPORTED_LANGUAGES)
def test_pdf_preserves_shaped_glyphs_and_filename_end_date(language):
    r = assemble_periodic_report(
        measured(build=period_report),
        AttributionOutcome("skipped_customer_edge"),
        language=language,
    )
    name, _, pdf = render_periodic_availability_report(**export_args(r), fmt="pdf", language=language)
    text = file_text(pdf, "pdf")
    assert "\uffff" not in text and "\ufffd" not in text, f"corrupted glyph in {language} PDF"
    assert "2026-07-01" in name and name.endswith(".pdf") and len(name.encode("utf-8")) <= 255


def test_parse_and_resolve_display_timezone_handles_valid_and_malformed_inputs():
    from aiops_diagnostics.common.scalar_rules import (
        DEFAULT_DISPLAY_TIMEZONE,
        parse_iana_timezone,
        resolve_display_timezone,
    )

    assert parse_iana_timezone("Asia/Shanghai") == "Asia/Shanghai"
    assert parse_iana_timezone("  Europe/Berlin ") == "Europe/Berlin"
    assert parse_iana_timezone("America/Sao_Paulo") == "America/Sao_Paulo"
    assert parse_iana_timezone("UTC") == "UTC"
    for bad in (None, "", "   ", "../etc/passwd", "/etc/localtime", "Mars/Olympus", "A" * 65, 123):
        assert parse_iana_timezone(bad) is None
        assert resolve_display_timezone(bad) == DEFAULT_DISPLAY_TIMEZONE


def test_legacy_report_without_meta_timezone_defaults_to_asia_shanghai():
    r = assemble_periodic_report(measured(), AttributionOutcome("skipped_customer_edge"), language="en")
    r["sections"]["overview"]["meta"].pop("timezone", None)
    card = build_periodic_summary_card(**export_args(r), language="en")
    assert card["date_range"] == "2026-07-01 to 2026-07-01"


@pytest.mark.parametrize("language", SUPPORTED_LANGUAGES)
@pytest.mark.parametrize(("requested", "count"), [(None, 1), (["1"], 1), (["1", "2"], 2), (["forbidden"], 0)])
def test_scope_depends_on_request_but_only_names_authorized_sites(language, requested, count):
    assets = [dict(ASSET, site_id=str(i + 1), site_name="East|\r\nWest\x01") for i in range(count)]
    b = report(assets=assets)
    if not count:
        b["reason_code"] = "SCOPE_EMPTY"
    r = assemble_periodic_report(
        b, AttributionOutcome("skipped_no_anomalies"), language=language, requested_site_ids=requested
    )
    meta = r["sections"]["overview"]["meta"]
    assert meta["scope_mode"] == ("all" if requested is None else "selected")
    assert "requested_site_ids" not in meta and "site_ids" not in meta
    assert "forbidden" not in repr(r)
    c = report_copy(language)
    subtitle = r["report_markdown"].splitlines()[2]
    if language == "zh":
        label = "全部授权场站" if requested is None else ("选定场站：East West" if count == 1 else "选定场站")
        assert f"运营范围：{label}（共 {count} 个场站 /" in subtitle
    else:
        label = (
            f"{c['all_sites']} ({count})"
            if requested is None
            else (c["selected_scope"] if not count else c["selected"].format(n=count))
        )
        if requested is not None and count == 1:
            label += ": East West"
        assert f" | {label} | " in subtitle
    expected = (
        c["all_sites"]
        if requested is None
        else (
            "East West"
            if count == 1
            else (c["selected_scope"] if not count else c["selected"].format(n=count))
        )
    )
    assert build_periodic_summary_card(**export_args(r))["site_name"] == expected


@pytest.mark.parametrize("language", SUPPORTED_LANGUAGES)
def test_legacy_export_recovers_selection_without_mutating_result(language):
    r = assemble_periodic_report(measured(), AttributionOutcome("skipped_customer_edge"), language=language)
    meta = r["sections"]["overview"]["meta"]
    del meta["scope_mode"]
    args = export_args(r)
    c = report_copy(language)
    for fmt in ("xlsx", "docx"):
        _, _, data = render_periodic_availability_report(**args, fmt=fmt, site_ids=["1", "forbidden"])
        text = file_text(data, fmt)
        expected = (
            c["report_scope"] + "\nHarbor"
            if fmt == "xlsx"
            else ("选定场站：Harbor" if language == "zh" else c["selected"].format(n=1) + ": Harbor")
        )
        assert expected in text and c["all_sites"] not in text and "forbidden" not in text
    assert "scope_mode" not in meta


@pytest.mark.parametrize("language", SUPPORTED_LANGUAGES)
@pytest.mark.parametrize(("hours", "idle"), [(17.7, False), (24, True), (36, True)])
def test_partial_period_discloses_cutoff_but_only_delays_idle_dispatch(language, hours, idle):
    warning_site = dict(ASSET, site_id="2", device_id="w")
    b = period_report(
        assets=[ASSET, warning_site],
        observed_hours=hours,
        faults=[dict(fault(i, i + 1), **warning_site) for i in (1, 3, 5)],
    )
    r = assemble_periodic_report(
        b, AttributionOutcome("skipped_customer_edge"), language=language, timezone="UTC"
    )
    overview = r["sections"]["overview"]
    c = report_copy(language)
    p2 = {row["site_id"]: row["idle_only"] for row in overview["dispatch_priorities"]["P2"]}
    assert p2 == ({"1": True, "2": False} if idle else {"2": False})
    station = next(s for s in r["sections"]["site_operations"] if s["site_id"] == "1")
    assert station["idle_only"] is idle
    cutoff, zh_duration = {
        17.7: ("07-01 17:42", "约 17.7 小时"),
        24: ("07-02 00:00", "约 1.0 天"),
        36: ("07-02 12:00", "约 1.5 天"),
    }[hours]
    note = c["partial_window_note"].format(
        time="2026-" + cutoff,
        duration=zh_duration if language == "zh" else format_duration_human(hours * 3600, language=language),
    )
    assert overview["plain_summary_lines"][0].endswith(note)
    assert note in r["report_markdown"].split(c["ch2"], 1)[0]


def test_selected_site_name_with_known_snowflake_id_survives_all_formats():
    sid = "2080622942717681665"
    name = f"Depot {sid}"
    b = report(assets=[dict(ASSET, site_id=sid, site_name=name)])
    r = assemble_periodic_report(
        b, AttributionOutcome("skipped_no_anomalies"), language="zh", requested_site_ids=(sid,)
    )
    assert f"选定场站：{name}" in r["report_markdown"].splitlines()[2]
    assert build_periodic_summary_card(**export_args(r), site_ids=(sid,))["site_name"] == name
    for fmt in ("pdf", "docx", "xlsx"):
        _, _, blob = render_periodic_availability_report(**export_args(r), site_ids=(sid,), fmt=fmt)
        assert name in file_text(blob, fmt)
