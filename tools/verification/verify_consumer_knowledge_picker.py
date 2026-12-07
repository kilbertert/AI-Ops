"""在隔离的 Dify 环境验证知识插件、选库与发布。"""

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "content"))

from aiops_diagnostics.consumer.knowledge_access import PROVIDER, catalogue_token
from aiops_diagnostics.dify import ConsoleApiSettings, DifyConsoleAdmin


def install_signed_plugin(root, base, headers, workspace, check):
    import dify_acceptance_stack as stack

    admin = DifyConsoleAdmin(ConsoleApiSettings(base, stack.ADMIN_API_KEY, install_timeout=180))
    boundary = "picker-upload-boundary"
    blob = (root / "knowledge.signed.difypkg").read_bytes()
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="pkg"; '
            'filename="knowledge.difypkg"\r\nContent-Type: application/octet-stream\r\n\r\n'
        ).encode()
        + blob
        + f"\r\n--{boundary}--\r\n".encode()
    )
    request = urllib.request.Request(
        base + "/console/api/workspaces/current/plugin/upload/pkg",
        data=body,
        headers={**headers, "Content-Type": "multipart/form-data; boundary=" + boundary},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        uploaded = json.load(response)
    (root / "picker-upload.json").write_text(json.dumps(uploaded))
    identifier = uploaded["unique_identifier"]
    check("signed knowledge plugin verified", uploaded["manifest"]["verified"] is True)
    code, installed = stack.http_json(
        base + "/console/api/workspaces/current/plugin/install/pkg",
        "POST",
        {"plugin_unique_identifiers": [identifier]},
        headers,
    )
    check("plugin installation accepted", code == 200)
    admin._await_install_task(workspace, installed["task_id"], expected=[identifier])
    check("knowledge plugin installed", identifier in admin.installed_plugin_ids(workspace))
    return identifier


def verify_picker(root, base, env, setup, app, gateway, database, content, knowledge, check):
    import dify_acceptance_stack as stack

    headers = setup["console_headers"]
    workspace = stack._console_workspace(base, headers)
    identifier = install_signed_plugin(root, base, headers, workspace, check)
    credential = {
        "gateway_url": gateway,
        "catalogue_token": catalogue_token("synthetic-catalogue-secret", "dify-chat-acceptance", workspace),
    }
    code, body = stack.http_json(
        base + "/console/api/workspaces/current/tool-provider/builtin/" + PROVIDER + "/add",
        "POST",
        {
            "credentials": credential,
            "name": "本工作区目录",
            "type": "api-key",
            "visibility": "all_team_members",
        },
        headers,
    )
    (root / "picker-credential-result.json").write_text(json.dumps(body))
    check("catalogue credential validated", code == 200)
    code, options = stack.http_json(
        base
        + "/console/api/workspaces/current/plugin/parameters/dynamic-options?"
        + urlencode(
            {
                "plugin_id": "trendpower/consumer_knowledge",
                "provider": PROVIDER,
                "action": "consumer_knowledge",
                "parameter": "knowledge_base_ids",
                "provider_type": "tool",
            }
        ),
        headers=headers,
    )
    (root / "picker-options.json").write_text(json.dumps(options))
    check(
        "dynamic choices show two owned libraries",
        code == 200 and {o["value"] for o in options["options"]} == {"kb-own", "kb-b"},
    )
    draft_url = base + "/console/api/apps/" + app["app_id"] + "/workflows/draft"

    def select(libraries):
        code, draft = stack.http_json(draft_url, headers=headers)
        assert code == 200
        from upgrade_consumer_flow import agent_conversation, live_documents, select_knowledge

        from aiops_diagnostics.consumer.agent_contract import AGENT_PLUGIN

        admin = DifyConsoleAdmin(ConsoleApiSettings(base, stack.ADMIN_API_KEY, install_timeout=180))
        if AGENT_PLUGIN not in admin.installed_plugin_ids(workspace):
            code, installed = stack.http_json(
                base + "/console/api/workspaces/current/plugin/install/marketplace",
                "POST",
                {"plugin_unique_identifiers": [AGENT_PLUGIN]},
                headers,
            )
            check("官方 Agent 策略已受理", code in {200, 201})
            if installed.get("task_id"):
                admin._await_install_task(workspace, installed["task_id"], expected=[AGENT_PLUGIN])
            check("官方 Agent 策略已就绪", AGENT_PLUGIN in admin.installed_plugin_ids(workspace))
        selected = select_knowledge({"workflow": draft}, libraries, identifier)
        draft = agent_conversation(live_documents(selected), identifier)["workflow"]
        code, body = stack.http_json(
            draft_url,
            "POST",
            {k: draft[k] for k in ("graph", "features", "hash", "conversation_variables")}
            | {
                "environment_variable_patch": {
                    "environment_variables": draft["environment_variables"],
                    "deleted_environment_variable_ids": [],
                }
            },
            headers,
        )
        check("node selection saved", code == 200)

    session = headers["Authorization"].removeprefix("Bearer ")

    def manage(path, body, key):
        return stack.http_json(
            gateway + "/v1/dify/management/" + path,
            "POST",
            {"app_id": app["app_id"], **body},
            {"Authorization": "Bearer " + key, "X-AIOps-Console-Session": session},
        )

    def action(name, **fields):
        code, current = manage("status", {}, stack.PUBLISH_KEY)
        check("当前应用受管", code == 200 and current.get("managed"))
        fields["revision"] = current["route_revision"]
        if name == "publish":
            fields["draft"] = current["draft_sha256"]
        return manage("version" if name == "restore" else name, fields, stack.PUBLISH_KEY)

    def preview(question):
        code, opened = manage(
            "trial", {"order_no": stack.ORDER_LATEST, "question": question}, stack.TRIAL_KEY
        )
        check("候选试用受理", code == 202)
        deadline = time.monotonic() + 100
        while time.monotonic() < deadline:
            code, result = manage("trial/result", {"trial_id": opened["trial_id"]}, stack.TRIAL_KEY)
            if code != 200 or result.get("status") not in {"queued", "running"}:
                return result
            time.sleep(0.2)
        raise TimeoutError("候选试用未结束")

    app_headers = {"Authorization": "Bearer " + stack.TOKEN, "X-Business-Entry": "consumer"}

    def ask(question="怎么开始充电？"):
        count = len(knowledge.requests)
        code, qa = stack.http_json(
            gateway + "/v1/assistant/questions", "POST", {"question": question}, app_headers
        )
        assert code == 202, qa
        until = time.monotonic() + 90
        while time.monotonic() < until:
            code, answer = stack.http_json(
                gateway + "/v1/assistant/questions/" + qa["qa_id"], headers=app_headers
            )
            if answer.get("status") not in {"running", "queued"}:
                break
            time.sleep(0.2)
        assert code == 200 and answer.get("status") == "completed", answer
        return answer, knowledge.requests[count:]

    select(["kb-own"])
    code, published = action("publish")
    check("picker version published", code == 200)
    first = published["version_no"]
    _, calls = ask()
    check("App searches selected A", len(calls) == 1 and "/kb-own/" in calls[0][0])
    # 只改变一次性栈的测试账号角色；真实会话仍由Dify登录签发。
    import uuid

    def role(value):
        assert value in {"normal", "dataset_operator", "editor", "owner"}
        sql = f"UPDATE tenant_account_joins SET role='{value}' WHERE tenant_id='{uuid.UUID(workspace)}'"
        result = stack._compose(
            env,
            "exec",
            "-T",
            "db_postgres",
            "psql",
            "-U",
            env["DB_USERNAME"],
            "-d",
            env["DB_DATABASE"],
            "-c",
            sql,
            timeout=20,
        )
        assert result.returncode == 0

    options_url = (
        base
        + "/console/api/workspaces/current/plugin/parameters/dynamic-options?"
        + urlencode(
            {
                "plugin_id": "trendpower/consumer_knowledge",
                "provider": PROVIDER,
                "action": "consumer_knowledge",
                "parameter": "knowledge_base_ids",
                "provider_type": "tool",
            }
        )
    )
    for denied_role in ("normal", "dataset_operator"):
        role(denied_role)
        check(
            denied_role + " cannot list knowledge choices",
            stack.http_json(options_url, headers=headers)[0] == 403,
        )
    role("editor")
    code, choices = stack.http_json(options_url, headers=headers)
    check("editor can list owned knowledge choices", code == 200 and len(choices["options"]) == 2)
    check(
        "editor cannot use foreign credential",
        stack.http_json(options_url + "&credential_id=" + str(uuid.uuid4()), headers=headers)[0] == 403,
    )
    check(
        "editor cannot manage provider credentials",
        stack.http_json(
            base + "/console/api/workspaces/current/tool-provider/builtin/" + PROVIDER + "/add",
            "POST",
            {"credentials": credential, "name": "not-allowed", "type": "api-key"},
            headers,
        )[0]
        == 403,
    )
    started_web = stack._compose(env, "up", "-d", "web", timeout=120)
    check("Dify editor ready for browser", started_web.returncode == 0)
    (root / "picker-browser-ready.json").write_text(json.dumps({"headers": headers, "app_id": app["app_id"]}))
    until = time.monotonic() + 170
    while not (root / "picker-browser-result.json").exists() and time.monotonic() < until:
        time.sleep(0.2)
    browser = json.loads((root / "picker-browser-result.json").read_text())
    check("browser selects B in knowledge node", browser.get("passed") is True)
    code, draft = stack.http_json(draft_url, headers=headers)
    from aiops_diagnostics.consumer.knowledge_access import selected_libraries

    actual_node = next(n["data"] for n in draft["graph"]["nodes"] if n["id"] == "answer")
    (root / "picker-browser-node.json").write_text(json.dumps(actual_node))
    check(
        "browser selection persisted",
        list(
            selected_libraries(
                {"tool_configurations": actual_node["agent_parameters"]["tools"]["value"][0]["settings"]}
            )
        )
        == ["kb-b"],
    )
    # 管理API需要该隔离工作区原有owner；浏览器editor已完成选库/保存，不改变这条前提。
    role("owner")
    _, calls = ask()
    check("draft B keeps published A", len(calls) == 1 and "/kb-own/" in calls[0][0])
    before = len(knowledge.requests)
    result = preview("怎么开始充电？")
    (root / "picker-trial-result.json").write_text(json.dumps(result, ensure_ascii=False))
    check(
        "trial searches B and delivers reviewed answer",
        result.get("status") == "completed"
        and "审核后的B库指导" in str(result)
        and len(knowledge.requests) == before + 1
        and "/kb-b/" in knowledge.requests[-1][0],
    )
    check("publish B", action("publish")[0] == 200)
    answer, calls = ask()
    check(
        "App reads B after publish",
        len(calls) == 1 and "/kb-b/" in calls[0][0] and "审核后的B库指导" in str(answer),
    )
    check("restore A", action("restore", version_no=first)[0] == 200)
    _, calls = ask()
    check("restore searches A", len(calls) == 1 and "/kb-own/" in calls[0][0])
    import hashlib

    code, candidate = stack.http_json(draft_url, headers=headers)
    check("v6 draft available", code == 200)
    for variable in candidate["environment_variables"]:
        if variable["name"] in {"cpms_status_enabled", "cpms_billing_enabled"}:
            variable["value"] = "true"
    body = {k: candidate[k] for k in ("graph", "features", "hash", "conversation_variables")}
    body["environment_variable_patch"] = {
        "environment_variables": candidate["environment_variables"],
        "deleted_environment_variable_ids": [],
    }
    check("save live document flow", stack.http_json(draft_url, "POST", body, headers)[0] == 200)
    code, published = action("publish")
    check("publish live document flow", code == 200)
    targets = root / "consumer-targets.json"
    before = hashlib.sha256(targets.read_bytes()).hexdigest()
    content.unlink()  # 新模式连文件都不需要存在，发布/试用不能再读它。
    knowledge.document_rows = []
    answer, _ = ask()
    check("empty library has no old FAQ answer", answer["result"]["retrieval_status"] == "not_found")
    video = "https://www.youtube.com/shorts/t57PMqSw7iE"
    knowledge.document_rows = [
        {
            "doc_id": "new-document",
            "chunk_id": "new-chunk",
            "docnm_kwd": "新增兼容性资料.md",
            "content": "新增资料：印尼项目需要协议集成测试。\n视频：" + video,
            "score": 0.95,
        }
    ]
    answer, _ = ask()
    check("new unregistered document is answered", "新增资料" in str(answer) and video in str(answer))
    check(
        "video comes directly from retrieved document",
        any(b["kind"] == "video" and b["media"]["url"] == video for b in answer["result"]["blocks"]),
    )
    knowledge.document_rows[0]["content"] = "更新后的兼容性资料已生效。"
    answer, _ = ask()
    check(
        "document update works without publish",
        "更新后的兼容性资料" in str(answer) and video not in str(answer),
    )
    knowledge.document_rows = []
    answer, _ = ask()
    check(
        "deleted document does not fall back to old content",
        answer["result"]["retrieval_status"] == "not_found",
    )
    code, current = action("publish")
    check(
        "document changes do not create workflow versions",
        code == 200 and current["action"] == "unchanged" and current["version_no"] == published["version_no"],
    )
    check(
        "server target unchanged and reviewed file absent",
        hashlib.sha256(targets.read_bytes()).hexdigest() == before and not content.exists(),
    )
    answer, calls = ask("我上一个订单现在是什么情况")
    check("live documents preserve CPMS status", "充电状态记录" in str(answer) and not calls)
    answer, calls = ask("查询我的最新订单退款记录")
    check("live documents preserve CPMS billing", "订单账务记录" in str(answer) and not calls)

    # 通过真实Dify校验start语言枚举；模型为合成，只证明协议与事实渲染。
    for language in ("zh-Hant", "en", "de", "fr", "es", "pt", "vi", "mn", "th", "km"):
        app_headers["Accept-Language"] = language
        answer, calls = ask("我上一个订单现在是什么情况")
        check(
            "multilingual CPMS " + language,
            answer.get("status") == "completed"
            and answer.get("language") == language
            and stack.ORDER_LATEST in str(answer)
            and not calls,
        )
    app_headers.pop("Accept-Language")
    if (root / "prompt-browser-enabled").exists():
        (root / "prompt-browser-ready.json").write_text(
            json.dumps({"headers": headers, "app_id": app["app_id"]})
        )
        deadline = time.monotonic() + 180
        receipt = root / "prompt-browser-result.json"
        while not receipt.exists() and time.monotonic() < deadline:
            time.sleep(0.2)
        check("浏览器保存 Agent 指令", receipt.exists() and json.loads(receipt.read_text())["passed"])
        marker = "提示词页面保存核对"
        question = "查询 " + stack.ORDER_LATEST + " 状态"
        check("草稿未改变正式回答", marker not in str(ask(question)[0]))
        result = preview(question)
        check("预览读取新提示词", result.get("status") == "completed" and marker in str(result["result"]))
        check("发布提示词", action("publish")[0] == 200 and marker in str(ask(question)[0]))
        check(
            "恢复提示词",
            action("restore", version_no=published["version_no"])[0] == 200
            and marker not in str(ask(question)[0]),
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="私有 JSON 验收报告")
    parser.add_argument("--knowledge-plugin", required=True, type=Path, help="已签名的知识插件包")
    parser.add_argument("--plugin-public-key", required=True, type=Path, help="匹配签名包的公钥")
    parser.add_argument(
        "--prompt-browser", action="store_true", help="在浏览器编辑客服指令并核对预览、发布与恢复"
    )
    args = parser.parse_args(argv)
    if not args.knowledge_plugin.is_file() or not args.plugin_public_key.is_file():
        parser.error("必须提供已签名插件与匹配公钥的文件路径")
    from knowledge_picker_stack import run

    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
