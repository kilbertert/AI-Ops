"""ZT-13265 客户数据只读批量测试集执行器单测。"""

from __future__ import annotations

import importlib.util
import json
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "tools/verification/batch_customer_eval.py"
_SPEC = importlib.util.spec_from_file_location("batch_customer_eval", _SCRIPT_PATH)
assert _SPEC and _SPEC.loader
runner = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(runner)


def test_filter_problem_orders_strictly_keeps_only_non_test_abnormal_orders() -> None:
    rows = [
        {"order_no": "O-NORMAL", "status": 1, "is_test": 0},
        {"order_no": "O-CHARGING", "status": 0, "is_test": 0},
        {"order_no": "O-TEST", "status": 5, "is_test": 1},
        {"order_no": "O-MISSING-IS-TEST", "status": 5},
        {"order_no": "O-NULL-IS-TEST", "status": 5, "is_test": None},
        {"order_no": "O-ABNORMAL-5", "status": 5, "is_test": 0, "stopped_reason_content": "模块故障"},
        {"order_no": "O-ABNORMAL-5", "status": 5, "is_test": 0, "stopped_reason_content": "模块故障"},
        {"order_no": "O-ABNORMAL-2", "status": 2, "is_test": 0, "balance_insufficient_stop": 1},
        {"order_no": "O-ABNORMAL-3", "status": 3, "is_test": 0, "stopped_reason_content": "通信中断"},
    ]

    all_problem = runner.filter_problem_orders(rows, max_orders=10)
    assert [r["order_no"] for r in all_problem] == ["O-ABNORMAL-5", "O-ABNORMAL-2", "O-ABNORMAL-3"]

    no_biz_stop = runner.filter_problem_orders(rows, max_orders=10, exclude_business_stops=True)
    assert [r["order_no"] for r in no_biz_stop] == ["O-ABNORMAL-5", "O-ABNORMAL-3"]

    capped = runner.filter_problem_orders(rows, max_orders=1)
    assert len(capped) == 1


def test_problem_order_json_rejects_non_integer_statuses_and_non_exact_test_flags(tmp_path: Path) -> None:
    path = tmp_path / "orders.jsonl"
    path.write_text(
        "\n".join(
            [
                '{"order_no":"FRACTIONAL-STATUS","status":2.9,"is_test":0}',
                '{"order_no":"FLOAT-STATUS","status":3.0,"is_test":0}',
                '{"order_no":"FLOAT-TEST-FLAG","status":5,"is_test":0.0}',
                '{"order_no":"OUT-OF-RANGE-STATUS","status":1e309,"is_test":0}',
                '{"order_no":"BOOL-STATUS","status":true,"is_test":0}',
                '{"order_no":"VALID-INT","status":2,"is_test":0}',
                '{"order_no":"VALID-STRING","status":"3","is_test":"0"}',
                '{"order_no":"VALID-FALSE","status":5,"is_test":false}',
            ]
        ),
        encoding="utf-8",
    )

    selected = runner.filter_problem_orders(runner._load_json_rows(path))
    assert [row["order_no"] for row in selected] == ["VALID-INT", "VALID-STRING", "VALID-FALSE"]


def test_http_batches_use_real_routes_hash_orders_and_handle_inconclusive_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen_paths: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen_paths.append(f"GET {self.path}")
            if self.path == "/v1/orders/2126448639682609999/access":
                body = json.dumps({"order_no": "redacted", "accessible": True}).encode("utf-8")
                code = 200
            elif self.path == "/v1/orders/O-BAD-JSON/access":
                body = b"<html>not-json</html>"
                code = 200
            elif self.path == "/v1/standard/analyses/an_1":
                body = json.dumps({"analysis_id": "an_1", "status": "inconclusive"}).encode("utf-8")
                code = 200
            elif self.path == "/v1/site-ops/availability-reports/pr_1":
                body = json.dumps(
                    {
                        "report_id": "pr_1",
                        "status": "completed",
                        "result": {
                            "ai_diagnosis_status": "degraded_model_unavailable",
                            "report_markdown": "private report body",
                        },
                    }
                ).encode("utf-8")
                code = 200
            else:
                body = b"{}"
                code = 404
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            seen_paths.append(f"POST {self.path}")
            if self.path == "/v1/standard/analyses":
                body = json.dumps({"analysis_id": "an_1", "status": "queued"}).encode("utf-8")
                code = 202
            elif self.path == "/v1/site-ops/availability-reports":
                body = json.dumps({"report_id": "pr_1", "status": "queued"}).encode("utf-8")
                code = 202
            else:
                body = b"{}"
                code = 404
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        headers = {"Authorization": "Bearer secret-token-never-logged"}
        po = runner.run_problem_order_http_batch(
            [
                {"order_no": "2126448639682609999", "status": 5, "site_id": "S-1"},
                {"order_no": "O-BAD-JSON", "status": 5, "site_id": "S-1"},
            ],
            gateway_url=base,
            headers=headers,
            delay_ms=0,
        )
        assert po["total"] == 2 and po["passed"] == 1 and po["failed"] == 1
        assert po["error_codes"] == {"INVALID_JSON_RESPONSE": 1}
        assert "GET /v1/orders/2126448639682609999/access" in seen_paths
        dumped = json.dumps(po)
        assert "2126448639682609999" not in dumped
        assert "secret-token-never-logged" not in dumped
        assert po["samples"][0]["order_hash"].startswith("sha256:")

        so_std = runner.run_site_ops_http_batch(
            [{"id": "S-1", "name": "Secret Station Name"}],
            gateway_url=base,
            headers=headers,
            target="standard-analyses",
            cards=("failure_rate", "offline"),
            window_start="2026-11-23T00:00:00+00:00",
            window_end="2026-11-30T00:00:00+00:00",
            delay_ms=0,
        )
        assert so_std["total_calls"] == 2 and so_std["passed"] == 2
        assert "Secret Station Name" not in json.dumps(so_std)
        assert "report_id" not in so_std["samples"][0]

        so_new = runner.run_site_ops_http_batch(
            [{"id": "S-1"}],
            gateway_url=base,
            headers=headers,
            target="periodic-availability",
            period_type="weekly",
            window_start="2026-11-23T00:00:00+00:00",
            window_end="2026-11-30T00:00:00+00:00",
            delay_ms=0,
        )
        assert so_new["total_calls"] == 1 and so_new["passed"] == 1
        assert so_new["samples"][0]["report_id"] == "pr_1"
        assert so_new["samples"][0]["ai_diagnosis_status"] == "degraded_model_unavailable"
        assert "private report body" not in json.dumps(so_new)
        assert "POST /v1/site-ops/availability-reports" in seen_paths
        assert "GET /v1/site-ops/availability-reports/pr_1" in seen_paths

        orders_file = tmp_path / "orders.json"
        orders_file.write_text(
            json.dumps([{"order_no": "O-BAD-JSON", "status": 5, "is_test": 0}]), encoding="utf-8"
        )
        out_file = tmp_path / "out.json"
        monkeypatch.setenv("AIOPS_EVAL_BEARER", "tok")
        rc = runner.main(
            [
                "--mode",
                "problem-orders",
                "--transport",
                "http",
                "--tenant-id",
                "T-1",
                "--gateway-url",
                base,
                "--orders-file",
                str(orders_file),
                "--delay-ms",
                "0",
                "--out",
                str(out_file),
            ]
        )
        assert rc == 1
        assert out_file.is_file()
    finally:
        server.shutdown()
        server.server_close()


def test_invalid_limits_cards_sites_and_cli_args_fail_closed() -> None:
    with pytest.raises(ValueError):
        runner.filter_problem_orders([], max_orders=0)
    with pytest.raises(ValueError):
        runner.run_site_ops_http_batch(
            [{"id": "S-1"}],
            gateway_url="http://127.0.0.1:1",
            headers={},
            target="invalid",
            window_start="2026-11-23T00:00:00+00:00",
            window_end="2026-11-30T00:00:00+00:00",
        )
    with pytest.raises(ValueError):
        runner.run_site_ops_http_batch(
            [{"id": "S-1"}],
            gateway_url="http://127.0.0.1:1",
            headers={},
            target="standard-analyses",
            cards=(),
            window_start="2026-11-23T00:00:00+00:00",
            window_end="2026-11-30T00:00:00+00:00",
        )
    with pytest.raises(ValueError):
        runner.run_site_ops_http_batch(
            [{"name": "missing-id"}],
            gateway_url="http://127.0.0.1:1",
            headers={},
            target="periodic-availability",
            window_start="2026-11-23T00:00:00+00:00",
            window_end="2026-11-30T00:00:00+00:00",
        )
    with pytest.raises(ValueError):
        runner.run_local_readonly_batch(tenant_id="  ", mode="all")
    with pytest.raises(ValueError):
        runner.run_local_readonly_batch(tenant_id="T-1", max_sites=-1)
    with pytest.raises(SystemExit):
        runner.main(["--tenant-id", "T-1", "--max-sites", "-1"])
    with pytest.raises(SystemExit):
        runner.main(["--tenant-id", "T-1", "--window-days", "0"])
    with pytest.raises(SystemExit):
        runner.main(["--tenant-id", "T-1", "--delay-ms", "-5"])


def test_periodic_poll_timeout_retains_accepted_report_id(monkeypatch: pytest.MonkeyPatch) -> None:
    methods = []
    ticks = iter((0.0, 0.0, 30.0))

    def http_json(method, url, **kwargs):
        methods.append((method, url))
        if method == "POST":
            return 202, {"report_id": "pr_pending", "status": "queued"}
        # Only the accepted POST is guaranteed to provide the ID.
        return 200, {"status": "running"}

    monkeypatch.setattr(runner, "_http_json", http_json)
    monkeypatch.setattr(
        runner, "time", SimpleNamespace(monotonic=lambda: next(ticks), perf_counter=lambda: 0.0)
    )
    result = runner.run_site_ops_http_batch(
        [{"id": "S-1"}],
        gateway_url="http://127.0.0.1:1",
        headers={},
        target="periodic-availability",
        window_start="2026-11-23T00:00:00+00:00",
        window_end="2026-11-30T00:00:00+00:00",
        delay_ms=0,
    )
    assert result["failed"] == 1 and result["error_codes"] == {"poll_timeout": 1}
    sample = result["samples"][0]
    assert sample["report_id"] == "pr_pending"
    assert sample["ai_diagnosis_status"] is None
    assert methods == [
        ("POST", "http://127.0.0.1:1/v1/site-ops/availability-reports"),
        ("GET", "http://127.0.0.1:1/v1/site-ops/availability-reports/pr_pending"),
    ]


def test_polling_does_not_start_another_get_after_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 0.0
    calls = []

    def http_json(method, url, *, headers, timeout):
        nonlocal now
        calls.append((now, timeout))
        now += 0.75
        return 200, {"status": "running"}

    def sleep(seconds):
        nonlocal now
        now += seconds

    monkeypatch.setattr(runner, "_http_json", http_json)
    monkeypatch.setattr(runner, "time", SimpleNamespace(monotonic=lambda: now, sleep=sleep))
    status, body = runner._poll_until_terminal("http://127.0.0.1:1", headers={}, timeout_seconds=1.0)

    assert status == 200
    assert body == {"status": "poll_timeout"}
    assert [started for started, _ in calls] == [0.0]
    assert [timeout for _, timeout in calls] == [1.0]
    assert now == 1.0


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("elapsed", [0.5, 1.0])
def test_poll_distinguishes_deadline_from_early_transport_timeout(
    monkeypatch: pytest.MonkeyPatch, wrapped: bool, elapsed: float
) -> None:
    now = 0.0

    def open_request(request, *, timeout):
        nonlocal now
        assert timeout == 1.0
        now += elapsed
        timeout_error = TimeoutError()
        if wrapped:
            raise urllib.error.URLError(timeout_error)
        raise timeout_error

    monkeypatch.setattr(runner, "_NO_REDIRECT_OPENER", SimpleNamespace(open=open_request))
    monkeypatch.setattr(runner, "time", SimpleNamespace(monotonic=lambda: now))
    status, body = runner._poll_until_terminal("http://127.0.0.1:1", headers={}, timeout_seconds=1.0)

    assert status == 0
    if elapsed == 1.0:
        assert body == {"status": "poll_timeout"}
    else:
        assert body == {"error": {"code": "TRANSPORT_TIMEOUT"}}
