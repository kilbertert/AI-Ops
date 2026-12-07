"""无需 Docker 或浏览器，验证选库命令与隔离 Gateway 的受管闭环。"""

import json
import subprocess
import sys
import time
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit

import yaml


def test_picker_cli_help():
    script = Path(__file__).resolve().parents[2] / "tools/verification/verify_consumer_knowledge_picker.py"
    result = subprocess.run(
        [sys.executable, str(script), "--help"], capture_output=True, text=True, check=True
    )
    for flag in ("--out", "--knowledge-plugin", "--plugin-public-key", "--prompt-browser"):
        assert flag in result.stdout


def test_managed_picker_publish_trial_and_latest_order(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(root / "tools/verification"))
    monkeypatch.syspath_prepend(str(root / "tools/content"))
    import dify_acceptance_stack as stack
    import knowledge_picker_stack as picker
    import upgrade_consumer_flow as upgrade

    app_id = "cccccccc-1111-2222-3333-444444444444"
    app_path = "/console/api/apps/" + app_id
    workflow = "dddddddd-1111-2222-3333-444444444444"
    port = stack._free_port()
    source = (
        (stack.DIFY_DIR / "consumer-service.dsl.yml")
        .read_text()
        .replace("http://gateway.invalid", f"http://127.0.0.1:{port}")
        .replace("__MODEL__", "synthetic")
    )
    plugin = "trendpower/consumer_knowledge:0.0.2@" + "a" * 64
    selected = upgrade.select_knowledge(yaml.safe_load(source), ["kb-own"], plugin)
    exported = upgrade.agent_conversation(upgrade.live_documents(selected), plugin)
    exported["version"] = "0.7.0"  # 控制台导出的版本，不是旧模板的导入版本。
    dsl = yaml.safe_dump(exported)

    class Console(BaseHTTPRequestHandler):
        def send_json(self, data):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == app_path + "/export":
                self.send_json({"data": dsl})
            elif path == app_path:
                self.send_json({"mode": "advanced-chat", "workflow": {"id": workflow}})
            else:
                self.send_error(404)

        def do_POST(self):
            if self.path == app_path + "/workflows/publish":
                self.send_json({"result": "success"})
            else:
                self.send_error(404)

    def check(name, passed):
        assert passed, name

    def completed(read):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            status, job = read()
            assert status == 200, job
            if job["status"] not in {"queued", "running"}:
                assert job["status"] == "completed", job
                return job["result"]
            time.sleep(0.1)
        raise AssertionError(f"任务未结束: {job}")

    with ExitStack() as close:

        def serve(handler):
            server = stack._serve(handler)
            close.callback(server.server_close)
            close.callback(server.shutdown)
            return f"http://127.0.0.1:{server.server_port}"

        key = "synthetic-workflow-service-key"
        _, _, target = picker.seed_picker(
            tmp_path, {"app_id": app_id, "service_key": key}, "workspace-a", check
        )
        company = serve(picker.Company)
        gateway, address, diag = stack._start_gateway(
            root=tmp_path,
            model_url=serve(picker.Model) + "/v1",
            cpms_base=company,
            dify_base=serve(Console),
            workflow_id=workflow,
            key=key,
            port=port,
            managed_route=True,
            service_app_id=app_id,
            knowledge_base=serve(picker.Knowledge),
            service_publication_target=str(target),
        )
        try:
            assert "error" not in diag, (tmp_path / "gateway/gateway.log").read_text()

            def manage(path, key=stack.PUBLISH_KEY, **body):
                return stack.http_json(
                    address + "/v1/dify/management/" + path,
                    "POST",
                    {"app_id": app_id, **body},
                    {"Authorization": "Bearer " + key, "X-AIOps-Console-Session": "picker-session"},
                )

            code, status = manage("status")
            assert code == 200 and status["managed"] is True, status
            code, published = manage(
                "publish", revision=status["route_revision"], draft=status["draft_sha256"]
            )
            assert code == 200, published
            code, trial = manage(
                "trial", stack.TRIAL_KEY, order_no=stack.ORDER_LATEST, question="怎么开始充电？"
            )
            assert code == 202, trial
            report = completed(lambda: manage("trial/result", stack.TRIAL_KEY, trial_id=trial["trial_id"]))
            assert report["report"]["summary"] == "按设备提示启动。"

            questions = address + "/v1/assistant/questions"
            headers = {"Authorization": "Bearer " + stack.TOKEN, "X-Business-Entry": "consumer"}
            code, qa = stack.http_json(questions, "POST", {"question": "我上一个订单现在是什么情况"}, headers)
            assert code == 202, qa
            result = completed(lambda: stack.http_json(questions + "/" + qa["qa_id"], headers=headers))
            assert result["blocks"][0]["text"] == "充电状态记录 " + stack.ORDER_LATEST
        finally:
            stack._stop(gateway)
