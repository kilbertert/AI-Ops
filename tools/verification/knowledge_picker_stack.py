"""一次性选库环境；合成公司身份、知识服务和模型，不继承宿主业务配置。"""

import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import dify_acceptance_stack as stack
import yaml


class Company(stack.CpmsHandler):
    def reply(self, data):
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != "/__aiops/internal/operator-token":
            return self.send_error(404)
        if self.headers.get("Authorization") != "Bearer " + stack.OPERATOR_TRIAL_KEY:
            return self.send_error(401)
        session = json.loads(self.rfile.read(int(self.headers["Content-Length"]))).get("session")
        if not isinstance(session, str) or not session.strip():
            return self.send_error(401)
        self.reply({"token": stack.OPERATOR_TOKEN, "user_id": stack.OPERATOR_USER, "tenant_id": stack.TENANT})

    def do_GET(self):
        if self.path != "/upms/user/info":
            return super().do_GET()
        if self.headers.get("Authorization") != "Bearer " + stack.OPERATOR_TOKEN:
            return self.send_error(401)
        self.reply(
            {
                "code": 0,
                "data": {"sysUser": {"id": stack.OPERATOR_USER, "tenantId": stack.TENANT, "type": "1"}},
            }
        )


class Knowledge(BaseHTTPRequestHandler):
    requests = []
    document_rows = None

    def reply(self, data):
        body = json.dumps({"data": data}, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/kb/knowledge-bases":
            self.reply([{"id": "kb-own", "name": "FAQ A"}, {"id": "kb-b", "name": "FAQ B"}])
        else:
            self.send_error(404)

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.requests.append((self.path,))
        rows = self.document_rows
        if rows is None:
            rows = [
                {
                    "doc_id": "help",
                    "chunk_id": "help-1",
                    "docnm_kwd": "充电指南.md",
                    "score": 0.95,
                    "content": "审核后的B库指导" if "/kb-b/" in self.path else "按设备提示启动。",
                }
            ]
        self.reply({"chunks": rows})

    def log_message(self, *_):
        pass


class Model(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = body["messages"]
        tools = [m for m in messages if m.get("role") == "tool"]
        text = str(next((m["content"] for m in reversed(messages) if m["role"] == "user"), ""))
        delta = {"content": "验收模型已就绪"}
        question = text.splitlines()[0] if text else ""
        previous = json.loads(tools[-1]["content"]) if tools else {}
        latest = previous.get("latest_order_no") if isinstance(previous, dict) else ""
        if body.get("tools") and (not tools or latest):
            name, args = (
                ("billing" if "退款" in question else "status", {"order_no": latest or stack.ORDER_LATEST})
                if latest or stack.ORDER_LATEST in question
                else ("orders", {})
                if "订单" in question
                else ("knowledge", {"query": "充电帮助"})
            )
            delta = {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                ]
            }
        elif tools:
            data = json.loads(tools[-1]["content"])
            sources = data.get("sources") or []
            answer = (
                sources[0]["content"]
                if sources
                else ("订单账务记录" if "退款" in question else "充电状态记录") + " " + data["order_ids"][0]
                if data.get("order_ids")
                else "未找到可用资料"
            )
            if "提示词页面保存核对" in messages[0]["content"]:
                answer += " 提示词页面保存核对"
            delta = {"content": answer}
        streaming = body.get("stream")
        choice = {
            "delta" if streaming else "message": {"role": "assistant", **delta},
            "finish_reason": "tool_calls" if "tool_calls" in delta else "stop",
            "index": 0,
        }
        result = json.dumps({"id": "fixture", "model": "synthetic", "choices": [choice]})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream" if streaming else "application/json")
        self.end_headers()
        self.wfile.write((("data: " + result + "\n\ndata: [DONE]\n\n") if streaming else result).encode())

    def log_message(self, *_):
        pass


def _prepare(root, plugin, key):
    shutil.copyfile(plugin, root / "knowledge.signed.difypkg")
    shutil.copyfile(key, root / "public.pem")
    (root / "public.pem").chmod(0o644)
    # 使用与正式部署相同的 editor 权限补丁，不在已运行的容器内改代码。
    patch = stack.REPO / "deploy/dify-36/patches/1.17.1/08-consumer-knowledge-editor-options.patch"
    module = "controllers/console/workspace/plugin.py"
    file = root / module
    file.parent.mkdir(parents=True)
    file.write_bytes(
        subprocess.check_output(
            [
                "docker",
                "run",
                "--rm",
                "--entrypoint",
                "cat",
                "langgenius/dify-api:1.17.1",
                "/app/api/" + module,
            ]
        )
    )
    subprocess.run(
        ["patch", "-p1", "--fuzz=0", "--batch", "-d", str(root)], input=patch.read_bytes(), check=True
    )
    file.chmod(0o644)
    # 用项目专属具名卷替代 bind volume；compose down -v 可完整回收，宿主不清别人的文件。
    volumes = {
        "app": "/app/api/storage",
        "plugin": "/app/storage",
        "db": "/var/lib/postgresql/data",
        "vec": "/var/lib/weaviate",
    }
    services = {}
    for name, names in {
        "init_permissions": ["app", "plugin"],
        "api": ["app"],
        "worker": ["app"],
        "db_postgres": ["db"],
        "weaviate": ["vec"],
        "plugin_daemon": ["plugin"],
    }.items():
        mounts = [k + ":" + volumes[k] for k in names]
        if name in {"api", "worker"}:
            mounts.append(f"{file}:/app/api/{module}:ro")
        if name == "plugin_daemon":
            mounts.append(f"{root}/public.pem:/tmp/picker-public.pem:ro")
        services[name] = {"volumes": mounts}
    (root / "override.yml").write_text(
        yaml.safe_dump({"services": services, "volumes": dict.fromkeys(volumes, {})})
    )


def seed_picker(root, app, workspace, check):
    from aiops_diagnostics.common.private_files import write_private_text
    from aiops_diagnostics.consumer.knowledge_access import KnowledgeGrants
    from aiops_diagnostics.dify import SelfServiceStore
    from aiops_diagnostics.publication.agent_lifecycle import AgentConfig, AgentManager, AgentStore
    from aiops_diagnostics.publication.agent_manifest import admin_context

    database = root / "gateway/data/gateway.db"
    database.parent.mkdir(mode=0o700, parents=True)
    manager = AgentManager(AgentStore(database))
    admin = admin_context(stack.TENANT)
    agent = manager.create(
        admin,
        name="选库验收",
        description="隔离验证",
        config=AgentConfig(
            agent_type="customer",
            prompt="验收",
            knowledge_base_ids=(),
            model="aiops-api",
            output_contract="blocks-v1",
        ),
    )
    manager.publish(admin, agent.agent_id, expected_revision=agent.revision)
    check(
        "工作区与租户",
        stack._seed_workspace(database, stack.TENANT, workspace, "dify-chat-acceptance"),
    )
    check(
        "应用登记",
        stack._seed_registry(
            database,
            [
                {
                    "tenant_id": stack.TENANT,
                    "business_entry": "consumer",
                    "app_id": app["app_id"],
                    "agent_name": "选库验收",
                }
            ],
        ),
    )
    SelfServiceStore(database).register(
        app_id=app["app_id"],
        tenant_id=stack.TENANT,
        workspace_id=workspace,
        agent_name="选库验收",
        profile_id="",
        actor="isolated-acceptance",
        entry="consumer",
        environment="env-local",
        targets={
            "knowledge_base_ids": ["kb-own"],
            "live_order_status": True,
            "live_billing_record": True,
        },
    )
    content = root / "reviewed.json"
    write_private_text(
        content,
        json.dumps(
            {
                "schema": "aiops-consumer-reviewed/1",
                "state": "published",
                "tenant_id": stack.TENANT,
                "environment": "env-local",
                "entries": {},
                "support": {},
                "media": {},
            }
        ),
    )
    target = root / "consumer-targets.json"
    write_private_text(
        target,
        json.dumps(
            {
                "schema": "aiops-consumer-targets/1",
                "targets": [
                    {
                        "app_id": app["app_id"],
                        "tenant_id": stack.TENANT,
                        "environment": "env-local",
                        "content_file": str(content),
                        "knowledge_base_ids": ["kb-own"],
                        "live_order_status": True,
                        "live_billing_record": True,
                    }
                ],
            }
        ),
    )
    keys = root / "gateway/keys"
    keys.mkdir(mode=0o700)
    write_private_text(keys / (app["app_id"] + ".key"), app["service_key"])
    grants = KnowledgeGrants(database)
    for library in ("kb-own", "kb-b"):
        grants.grant(stack.TENANT, "env-local", library, "isolated-acceptance")
    return database, content, target


def inside(root, verify_picker):
    report = {"passed": False, "checks": [], "root": str(root)}

    def check(name, passed):
        report["checks"].append({"name": name, "passed": bool(passed)})
        if not passed:
            raise ValueError(name)

    try:
        with ExitStack() as close:

            def serve(handler):
                server = stack._serve(handler)
                close.callback(server.server_close)
                close.callback(server.shutdown)
                return f"http://127.0.0.1:{server.server_port}"

            model, cpms, kb = serve(Model) + "/v1", serve(Company), serve(Knowledge)
            env = stack._dify_env(
                root, model_url=model, port=5001, project=os.environ["DIFY_TEST_NAMESPACE"], network="unused"
            )
            env["DIFY_TEST_COMPOSE_OVERRIDE"] = str(root / "override.yml")
            with (root / "dify.env").open("a") as f:
                f.write(
                    "FORCE_VERIFYING_SIGNATURE=true\nTHIRD_PARTY_SIGNATURE_VERIFICATION_ENABLED=true\n"
                    "THIRD_PARTY_SIGNATURE_VERIFICATION_PUBLIC_KEYS=/tmp/picker-public.pem\n"
                )

            def down():
                result = stack._compose(env, "down", "-v", "--remove-orphans", timeout=180)
                check("隔离栈与数据卷已回收", result.returncode == 0)

            close.callback(down)
            base = "http://127.0.0.1:5001"
            check(
                "Dify 就绪",
                stack._compose(env, "up", "-d", "--wait", "api", "worker").returncode == 0
                and stack._wait_ready(base, time.monotonic() + 120),
            )
            port = stack._free_port()
            setup = stack._setup_dify(base, env, model_url=model, gateway_base=f"http://127.0.0.1:{port}")
            check("隔离工作区与模型", all(s["ok"] for s in setup["steps"]))
            stack.DSL = stack.DIFY_DIR / "consumer-service.dsl.yml"
            app = stack._import_second_app(base, setup["console_headers"], f"http://127.0.0.1:{port}")
            check("客服应用", bool(app.get("workflow_id") and app.get("service_key")))
            workspace = stack._console_workspace(base, setup["console_headers"])
            database, content, target = seed_picker(root, app, workspace, check)
            gateway, address, diag = stack._start_gateway(
                root=root,
                model_url=model,
                cpms_base=cpms,
                dify_base=base,
                workflow_id=app["workflow_id"],
                key=app["service_key"],
                port=port,
                console_key=stack.ADMIN_API_KEY,
                managed_route=True,
                service_app_id=app["app_id"],
                knowledge_base=kb,
                service_publication_target=str(target),
            )
            close.callback(stack._stop, gateway)
            check("Gateway 就绪", not diag.get("error"))
            verify_picker(root, base, env, setup, app, address, database, content, Knowledge, check)
        report["passed"] = True
    except Exception as exc:
        report["error"] = type(exc).__name__
    finally:
        (root / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


def run(args):
    os.umask(0o077)
    root = Path(tempfile.mkdtemp(prefix="knowledge-picker-"))
    name = "picker-" + secrets.token_hex(8)
    report = {"passed": False, "root": str(root)}
    try:
        _prepare(root, args.knowledge_plugin, args.plugin_public_key)
        if args.prompt_browser:
            (root / "prompt-browser-enabled").touch()
        docker = Path(shutil.which("docker")).resolve()
        mounts = {
            Path(sys.prefix),
            Path(sys.base_prefix),
            stack.REPO / "src",
            stack.REPO / "tools",
            stack.REPO / "deploy/dify-chat",
            docker,
            Path("/usr/libexec/docker/cli-plugins"),
        }
        command = [
            "docker",
            "run",
            "--rm",
            "--name",
            name,
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            "--group-add",
            str(Path("/var/run/docker.sock").stat().st_gid),
            "-v",
            "/var/run/docker.sock:/var/run/docker.sock",
            "-v",
            f"{root}:{root}",
            "-e",
            f"DIFY_TEST_NAMESPACE={name}",
            "-e",
            f"HOME={root}",
            "-e",
            f"PYTHONPATH={stack.REPO / 'src'}",
            "-e",
            "DIFY_TEST_WEB_IMAGE",
            "-w",
            str(stack.REPO / "tools/verification"),
        ]
        for path in sorted(mounts):
            command += ["-v", f"{path}:{path}:ro"]
        for port in (3000, 5001):
            command += ["-p", f"127.0.0.1::{port}"]
        command += [
            "python:3.13-slim",
            sys.executable,
            "-c",
            "import os,sys; from pathlib import Path; from knowledge_picker_stack import inside; "
            "from verify_consumer_knowledge_picker import verify_picker; os.umask(0o077); "
            "sys.exit(inside(Path(sys.argv[1]), verify_picker))",
            str(root),
        ]
        with subprocess.Popen(command) as process:
            pending = {"picker": "verify_consumer_knowledge_browser.py"}
            if args.prompt_browser:
                pending["prompt"] = "verify_consumer_knowledge_browser.py"
            while process.poll() is None:
                for key, script in list(pending.items()):
                    if (root / f"{key}-browser-ready.json").exists():
                        subprocess.run(
                            [
                                sys.executable,
                                str(stack.REPO / "tools/verification" / script),
                                str(root),
                                name,
                                *(["--prompt"] if key == "prompt" else []),
                            ],
                            check=False,
                            timeout=400,
                        )
                        del pending[key]
                time.sleep(0.2)
        if (root / "report.json").exists():
            report = json.loads((root / "report.json").read_text())
        report["passed"] = report["passed"] and process.returncode == 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        report["error"] = type(exc).__name__
    finally:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return 0 if report["passed"] else 1
