"""P0-2 开通底座加固回归测试（ADR-0357）。

拦截的具体错误：
1. 空机冷装缺锁定非登录服务账号 aiops 或缺 ensurepip/venv 时直接失败回滚；
2. 取消 tenant-onboard 后 15 分钟内再次提交被卡死在旧 cancelled 任务；
3. 开发机工作区存在未跟踪文件（如客户文档）导致 task_ssh_runner 误拒执行；
4. 订单标准验收问句漏掉过程统计触发假失败，或发布后公网 HTTPS 冒烟放过非 HTTPS/匿名非 401/泄露令牌。
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from tooling.test_gateway_install_task import task

from aiops_diagnostics.onboarding import task_ssh_runner as worker
from aiops_diagnostics.onboarding.public_smoke import (
    build_standard_validation_questions,
    run_post_publish_https_smoke,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_install_module():
    gateway_dir = REPO_ROOT / "ops/environments/gateway"
    if str(gateway_dir) not in sys.path:
        sys.path.insert(0, str(gateway_dir))
    spec = importlib.util.spec_from_file_location("aiops_gateway_install_p02", gateway_dir / "install.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_ensure_service_identity_bootstraps_locked_nologin_account_when_missing(monkeypatch) -> None:
    install = _load_install_module()
    calls: list[tuple[str, ...]] = []
    created = {"present": False}

    def fake_getpwnam(user: str):
        if not created["present"]:
            raise KeyError(user)
        return SimpleNamespace(pw_uid=998, pw_gid=998, pw_shell="/usr/sbin/nologin")

    def fake_command(*args: str, **kwargs):
        calls.append(tuple(args))
        if args and args[0] == "useradd":
            created["present"] = True
        return ""

    monkeypatch.setattr(install.pwd, "getpwnam", fake_getpwnam)
    monkeypatch.setattr(install.probe, "command", fake_command)

    acc = install.ensure_service_identity("jiejia", "aiops")
    assert acc.pw_uid == 998
    assert calls[0][:2] == ("useradd", "--system")
    assert "--shell" in calls[0]
    assert calls[1] == ("passwd", "-l", "aiops")


def test_ensure_python_venv_installs_venv_package_when_ensurepip_missing(monkeypatch) -> None:
    install = _load_install_module()
    probe_calls: list[tuple[str, ...]] = []
    run_count = {"n": 0}

    def fake_run(args, **kwargs):
        run_count["n"] += 1
        return SimpleNamespace(returncode=1 if run_count["n"] == 1 else 0, stdout="", stderr="")

    def fake_command(*args: str, **kwargs):
        probe_calls.append(tuple(args))
        if "version_info" in " ".join(args):
            return "3.12\n"
        return ""

    monkeypatch.setattr(install.subprocess, "run", fake_run)
    monkeypatch.setattr(
        install.shutil, "which", lambda name: "/usr/bin/apt-get" if name == "apt-get" else None
    )
    monkeypatch.setattr(install.probe, "command", fake_command)

    install.ensure_python_venv("/usr/bin/python3.12")
    assert any("python3.12-venv" in call for call in probe_calls)
    assert run_count["n"] == 2


def test_task_ssh_runner_ignores_untracked_files_but_rejects_dirty_tracked(tmp_path, monkeypatch) -> None:
    seen_git_args: list[list[str]] = []

    def fake_check_output(args, **kwargs):
        seen_git_args.append(list(args))
        return ""

    monkeypatch.setattr(worker.subprocess, "check_output", fake_check_output)
    monkeypatch.setattr(worker.subprocess, "run", lambda *a, **kw: None)
    monkeypatch.setattr(
        worker,
        "central_call",
        lambda root, target, payload: (
            {"advanced": 0} if payload == {"advance_candidates": True} else {"claimed": False, "task": None}
        ),
    )

    assert worker.run(tmp_path, "", "", central_target="41") is None
    assert seen_git_args[0] == ["git", "status", "--porcelain", "--untracked-files=no"]

    monkeypatch.setattr(worker.subprocess, "check_output", lambda args, **kw: " M src/file.py\n")
    with pytest.raises(ValueError, match="clean merged checkout required"):
        worker.run(tmp_path, "", "", central_target="41")


def test_standard_validation_questions_enforce_process_stats_evidence() -> None:
    qs = build_standard_validation_questions(
        order_no="2125879212020924417",
        device_id="2121870666501521409",
        start="2026-11-25T00:00:00+08:00",
        end="2026-11-26T23:59:59+08:00",
        consumer_order_no="2092158656121733121",
    )
    assert "2125879212020924417" in qs["order"]["question"]
    assert "过程统计" in qs["order"]["question"]
    assert "2121870666501521409" in qs["offline"]["question"]
    assert "2092158656121733121" in qs["consumer"]["question"]


def test_post_publish_https_smoke_checks_all_four_paths_without_leaking_tokens() -> None:
    calls: list[tuple[str, str]] = []

    def fake_http(method: str, url: str, headers: dict[str, str], body):
        calls.append((method, url))
        if method == "GET" and url.endswith("/upms/tenant/list"):
            return 200, '{"code":0,"data":[]}'
        if method == "POST" and url.endswith("/v1/assistant/questions"):
            if "third-session" not in headers and "Authorization" not in headers:
                return 401, '{"error":{"code":"INVALID_ACCESS_TOKEN"}}'
            if "third-session" in headers:
                return 202, '{"qa_id":"qa_c1","status":"queued"}'
            return 202, '{"qa_id":"qa_o1","status":"queued"}'
        if method == "GET" and "/v1/assistant/questions/" in url:
            qa_id = url.rsplit("/", 1)[1]
            return 200, json.dumps({"qa_id": qa_id, "status": "completed", "error": None})
        raise AssertionError(f"unexpected call {method} {url}")

    report = run_post_publish_https_smoke(
        "https://api.example.invalid",
        "1990990768688599040",
        consumer_session="SECRET_CONSUMER_SESSION_XYZ",
        operator_token="Bearer SECRET_OPERATOR_TOKEN_ABC",
        http_caller=fake_http,
        sleep_fn=lambda _: None,
    )
    assert report["passed"] is True
    assert report["business_accuracy"] == "unconfirmed"
    assert [c["id"] for c in report["checks"]] == [
        "public-https-anon-rejected",
        "public-https-customer-route-intact",
        "public-https-consumer-qa",
        "public-https-operator-qa",
    ]
    dumped = json.dumps(report)
    assert "SECRET_CONSUMER_SESSION_XYZ" not in dumped
    assert "SECRET_OPERATOR_TOKEN_ABC" not in dumped

    with pytest.raises(ValueError, match="https"):
        run_post_publish_https_smoke(
            "http://api.example.invalid", "1990990768688599040", http_caller=fake_http
        )


def test_overview_v21_runtime_apps_without_publish(tmp_path):
    from aiops_diagnostics.dify import SelfServiceStore
    from aiops_diagnostics.onboarding import overview

    db = tmp_path / "gateway.db"
    store = SelfServiceStore(db)
    for entry, targets in [("operator", {}), ("consumer", {"knowledge_base_ids": ["kb-jiejia"]})]:
        store.register(
            app_id=entry,
            tenant_id="tenant",
            environment="jiejia",
            entry=entry,
            workspace_id="ws",
            agent_name=entry,
            profile_id="",
            actor="worker",
            targets=targets,
        )
    ctx = SimpleNamespace(settings=SimpleNamespace(environment="41", database_file=db))
    body = {
        "revision": 1,
        "environments": [{"id": "jiejia", "enabled": True, "tenants": [{"id": "tenant", "enabled": True}]}],
    }

    def tenant(tasks):
        return overview._assemble_overview(ctx, body, {"jiejia"}, [], {}, {"jiejia": tasks})["environments"][
            0
        ]["tenants"][0]

    row = tenant([])
    assert row["apps"]["operator"] == {
        "app_id": "operator",
        "version_no": None,
        "state": "active",
        "source": "runtime",
    }
    assert row["apps"]["consumer"]["app_id"] == "consumer"
    assert row["knowledge"]["knowledge_base_id"] == "kb-jiejia"
    body["environments"][0]["enabled"] = False
    assert tenant([])["apps"]["operator"]["state"] == "disabled"
    body["environments"][0]["enabled"] = True
    assert (
        tenant(
            [
                {
                    "id": "cancelled",
                    "action": "environment-publish",
                    "tenant_id": "tenant",
                    "state": "cancelled",
                    "result": {},
                }
            ]
        )["apps"]["operator"]["state"]
        == "unprepared"
    )


def test_wizard_second_tenant_preserves_sibling_registry_and_runtime(tmp_path):
    from aiops_diagnostics.dify import SelfServiceStore
    from aiops_diagnostics.knowledge import knowledge_delegation
    from aiops_diagnostics.onboarding import registry
    from aiops_diagnostics.onboarding import wizard_provision as wizard

    env = "jiejia"
    path = tmp_path / "registry" / "environment.json"
    registry.apply(path, [], expected_revision=0, actor="test", managers=[])
    payload = {"environment": env, "api_domain": "gateway.example.com"}
    store = SelfServiceStore(tmp_path / "gateway.db")
    apps = []
    for tenant in ("first", "second", "second"):
        app = "app-" + tenant
        name = wizard._wizard_app_name(store, apps, env, tenant, "consumer")
        assert name == "aiops-consumer-jiejia" + ("-second" if tenant == "second" else "")
        if store.app(app) is None:
            store.register(
                app_id=app,
                tenant_id=tenant,
                workspace_id="ws-" + tenant,
                entry="consumer",
                agent_name="consumer-" + app,
                environment=env,
                profile_id="",
                actor="test",
            )
            apps.append({"id": app, "name": name})
        activated = wizard.activate_environment_registry(None, path, {**payload, "tenant_id": tenant})
        wdir = Path(activated["environment_json_path"]).parent
        target = {"environment": env, "tenant_id": tenant, "app_id": app}
        targets = {"schema": "aiops-consumer-targets/1", "targets": [target]}
        scope = (env, tenant, "ws-" + tenant, app, "kb-" + tenant, 1)
        cap = {
            "knowledge_id": knowledge_delegation.identifier(scope),
            "token": knowledge_delegation.credential("secret", scope),
        }
        deleg = {
            "schema": "aiops-knowledge-delegation/1",
            "base_url": "https://localhost:8443",
            "capabilities": [cap],
        }
        wizard._merge_tenant_runtime(wdir, env, tenant, app, targets, deleg)
    assert json.loads(Path(activated["environment_json_path"]).read_text())["environments"][0]["tenants"] == [
        {"id": "first", "enabled": True},
        {"id": "second", "enabled": True},
    ]
    assert [
        r["tenant_id"] for r in json.loads((wdir / "runtime/consumer-targets.json").read_text())["targets"]
    ] == ["first", "second"]
    assert [
        knowledge_delegation.parse_id(r["knowledge_id"])[1]
        for r in json.loads((wdir / "runtime/knowledge-delegation.json").read_text())["capabilities"]
    ] == ["first", "second"]


@pytest.mark.parametrize("pending", [False, True])
def test_install_task_distinguishes_clean_rollback_from_pending_recovery(tmp_path, monkeypatch, pending):
    archive = tmp_path / "artifact"
    archive.touch()
    expected = dict.fromkeys(
        ("artifact_sha256", "config_sha256", "registry_sha256", "runtime_sha256"), "a" * 64
    )
    spec = {
        "id": "task_" + "a" * 32,
        "environment": "a",
        "expires_at": 9999999999,
        "expected": expected,
        "archives": dict.fromkeys(
            ("application", "candidate", "runtime"), {"path": str(archive), "sha256": "b" * 64}
        ),
    }
    inst = SimpleNamespace(
        root=tmp_path,
        environment="a",
        revision="rev",
        read_record=lambda _: {**expected, "python": "3.12"},
        command=None,
        candidate_directory=lambda raw: raw,
        candidate_configuration=lambda raw: raw,
        candidate_runtime=lambda path, digest, dest: (path, digest),
        site_observation=lambda: (None, {"checks": []}, None),
        apply=None,
    )
    metadata = {"plan_id": "plan", "plan_digest": "digest"}
    monkeypatch.setattr(task.install, "trusted", lambda *a, **kw: None)
    monkeypatch.setattr(
        task.probe,
        "candidate_files",
        lambda *a: ({"production.env": b"", "environment.json": b"{}"}, metadata),
    )
    monkeypatch.setattr(task.probe, "runtime_files", lambda *a: ({}, metadata))
    monkeypatch.setattr(task.probe, "manifest", lambda *a: {"revision": "rev"})
    monkeypatch.setattr(task.probe, "managed_python", lambda *a, **kw: "python")

    def reject(*args):
        if pending:
            (inst.root / "pending.json").touch()
        raise subprocess.CalledProcessError(
            1, ["validate"], output="private: runtime operator protocol mismatch"
        )

    monkeypatch.setattr(inst, "apply", reject)
    if pending:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            task.execute(inst, spec)
        assert caught.value.output == "private: runtime operator protocol mismatch"
        recovery = task.execute(inst, spec, observe_only=True)
        assert (recovery["state"], recovery["error_code"]) == (
            "reconcile",
            "ENVIRONMENT_INSTALLATION_RECOVERY_REQUIRED",
        )
        return
    result = task.execute(inst, spec)
    assert (result["state"], result["installation"], result["error_code"]) == (
        "blocked",
        "rolled_back",
        "ENVIRONMENT_INSTALLATION_PROTOCOL_MISMATCH",
    )
    assert task.execute(inst, spec, observe_only=True) == result
    assert "private" not in json.dumps(result)


@pytest.mark.parametrize(
    "signal",
    [
        "private: runtime operator protocol mismatch",
        "AIOPS_INSTALLER_ERROR_CODE=ENVIRONMENT_INSTALLATION_PROTOCOL_MISMATCH",
    ],
)
def test_install_worker_classifies_only_remote_stderr(tmp_path, monkeypatch, signal):
    (tmp_path / ".dev-host.toml").write_text('[[targets]]\nname="target"\nhost="managed"\n')
    stage = {
        "observe_only": True,
        "target": {"host": "managed", "user": "aiops", "port": 8080},
        "environment": "site",
        "archives": {},
        "expected": {},
        "expires_at": 0,
        "installer": {"revision": "a" * 40, "sha256": "b" * 64},
    }
    monkeypatch.setattr(worker.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout="present"))

    def failed(command, **kw):
        assert kw["stderr"] == subprocess.PIPE
        raise subprocess.CalledProcessError(1, command, stderr=signal)

    monkeypatch.setattr(worker.subprocess, "check_output", failed)
    result = worker.installation_run(
        tmp_path,
        lambda payload: stage if payload["installation"] == "stage" else payload["result"],
        "task_" + "a" * 32,
        "b" * 32,
    )
    assert result["state"] == "reconcile"
    assert result["error_code"] == "ENVIRONMENT_INSTALLATION_PROTOCOL_MISMATCH"
    assert "private" not in json.dumps(result)


@pytest.mark.parametrize(
    ("diagnostic", "signal"),
    [
        (
            "private: runtime operator protocol mismatch",
            "AIOPS_INSTALLER_ERROR_CODE=ENVIRONMENT_INSTALLATION_PROTOCOL_MISMATCH\n",
        ),
        ("invalid service identity", ""),
        (
            "candidate cannot replace active tenant",
            "AIOPS_INSTALLER_ERROR_CODE=ENVIRONMENT_INSTALLATION_ACTIVE_TENANT_PROTECTED\n",
        ),
        ("service stop unconfirmed", "AIOPS_INSTALLER_ERROR_CODE=ENVIRONMENT_INSTALLATION_HEALTH_FAILED\n"),
        ("private: unclassified", ""),
    ],
)
def test_generated_installer_wrapper_redacts_failed_child(tmp_path, monkeypatch, capsys, diagnostic, signal):
    archive = tmp_path / "installer.tar.gz"
    revision = "a" * 40
    program = f"import sys\nprint('private stdout')\nprint({diagnostic!r}, file=sys.stderr)\nsys.exit(9)"
    with tarfile.open(archive, "w:gz") as bundle:
        for name, raw in {
            "REVISION": revision.encode(),
            "probe.py": b"",
            "task.py": program.encode(),
        }.items():
            member = tarfile.TarInfo(name)
            member.size = len(raw)
            bundle.addfile(member, io.BytesIO(raw))
    directory = tmp_path / "installer"
    script = worker.remote_scripts.run_installer_task(
        str(tmp_path),
        hashlib.sha256(archive.read_bytes()).hexdigest(),
        revision,
        [str(directory / "task.py")],
        {},
    )
    # 仅模拟目标服务上的目录属主，仍经真实归档校验、子进程和输出管道。
    stat = Path.stat

    def temp_owner(path, *args, **kwargs):
        current = stat(path, *args, **kwargs)
        return SimpleNamespace(st_mode=current.st_mode, st_uid=0) if path == directory else current

    monkeypatch.setattr(Path, "stat", temp_owner)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.delitem(sys.modules, "probe", raising=False)
    with pytest.raises(SystemExit) as stopped:
        exec(script, {})
    assert stopped.value.code == 9
    assert capsys.readouterr() == ("", signal)


@pytest.mark.parametrize(
    ("program", "signal"),
    [
        (
            "import subprocess\n"
            "print('private stdout')\n"
            "raise subprocess.CalledProcessError(\n"
            "    1,\n"
            "    ['runuser', '--environment', 'health-env'],\n"
            "    output='private: runtime operator protocol mismatch\\n',\n"
            ")\n",
            "AIOPS_INSTALLER_ERROR_CODE=ENVIRONMENT_INSTALLATION_PROTOCOL_MISMATCH\n",
        ),
        (
            "import subprocess\n"
            "try:\n"
            "    raise subprocess.CalledProcessError(\n"
            "        1,\n"
            "        ['validate'],\n"
            "        output=b'private: candidate cannot replace active tenant\\n',\n"
            "    )\n"
            "except subprocess.CalledProcessError as inner:\n"
            "    raise RuntimeError('private outer wrapper') from inner\n",
            "AIOPS_INSTALLER_ERROR_CODE=ENVIRONMENT_INSTALLATION_ACTIVE_TENANT_PROTECTED\n",
        ),
        (
            "import subprocess\n"
            "raise subprocess.CalledProcessError(\n"
            "    1,\n"
            "    ['runuser', '--environment', 'health-env'],\n"
            '    output=\'{"result": "refused", "error_type": "ValueError", '
            '"error_code": "ENVIRONMENT_INSTALLATION_PROTOCOL_MISMATCH"}\',\n'
            ")\n",
            "AIOPS_INSTALLER_ERROR_CODE=ENVIRONMENT_INSTALLATION_PROTOCOL_MISMATCH\n",
        ),
        (
            "import subprocess\n"
            "raise subprocess.CalledProcessError(\n"
            "    1,\n"
            "    ['runuser', '--environment', 'health-env'],\n"
            "    output='private: invalid service identity\\n',\n"
            ")\n",
            "",
        ),
    ],
)
def test_generated_installer_wrapper_classifies_legacy_nested_exceptions(
    tmp_path, monkeypatch, capsys, program, signal
):
    archive = tmp_path / "installer.tar.gz"
    revision = "a" * 40
    with tarfile.open(archive, "w:gz") as bundle:
        for name, raw in {
            "REVISION": revision.encode(),
            "probe.py": b"",
            "task.py": program.encode(),
        }.items():
            member = tarfile.TarInfo(name)
            member.size = len(raw)
            bundle.addfile(member, io.BytesIO(raw))
    directory = tmp_path / "installer"
    script = worker.remote_scripts.run_installer_task(
        str(tmp_path),
        hashlib.sha256(archive.read_bytes()).hexdigest(),
        revision,
        [str(directory / "task.py")],
        {},
    )
    stat = Path.stat

    def temp_owner(path, *args, **kwargs):
        current = stat(path, *args, **kwargs)
        return SimpleNamespace(st_mode=current.st_mode, st_uid=0) if path == directory else current

    monkeypatch.setattr(Path, "stat", temp_owner)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.delitem(sys.modules, "probe", raising=False)
    with pytest.raises(SystemExit) as stopped:
        exec(script, {})
    assert stopped.value.code == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err == signal
    assert "private" not in err


def test_installation_error_code_avoids_bare_service_false_positive_and_covers_active_tenant() -> None:
    from aiops_diagnostics.onboarding.artifacts import installation_error_code

    assert (
        installation_error_code("invalid service identity") == "ENVIRONMENT_INSTALLATION_OBSERVATION_REQUIRED"
    )
    assert (
        installation_error_code("service stop unconfirmed on target")
        == "ENVIRONMENT_INSTALLATION_HEALTH_FAILED"
    )
    assert (
        installation_error_code("candidate cannot replace active tenant")
        == "ENVIRONMENT_INSTALLATION_ACTIVE_TENANT_PROTECTED"
    )
    nested = RuntimeError("wrapper")
    nested.__cause__ = subprocess.CalledProcessError(
        1,
        ["runuser", "--environment", "health-env"],
        stderr="benign warning",
        output=b"runtime operator protocol mismatch",
    )
    assert installation_error_code(nested) == "ENVIRONMENT_INSTALLATION_PROTOCOL_MISMATCH"
    assert (
        installation_error_code(
            '{"result": "refused", "error_type": "ValueError", '
            '"error_code": "ENVIRONMENT_INSTALLATION_PROTOCOL_MISMATCH"}'
        )
        == "ENVIRONMENT_INSTALLATION_PROTOCOL_MISMATCH"
    )


def test_runtime_check_cli_emits_whitelisted_error_code_without_raw_message(tmp_path) -> None:
    script = Path(__file__).resolve().parents[2] / "ops/environments/gateway/runtime_check.py"
    cfg = tmp_path / "production.env"
    cfg.write_text("# empty\n")
    registry_file = tmp_path / "environment.json"
    registry_file.write_text("{}")
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    # 触发 validate_candidate 之前的非法配置路径不应泄露原始错误文本，但协议错配须输出白名单错误码。
    probe = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            (
                "import runpy, sys\n"
                "import aiops_diagnostics.onboarding.projection as proj\n"
                "def boom(*a, **kw):\n"
                "    raise ValueError('secret-token: runtime operator protocol mismatch')\n"
                "proj.validate_candidate = boom\n"
                f"sys.argv = [{str(script)!r}, {str(cfg)!r}, {str(tmp_path)!r}, 'demo', 'trial', "
                f"{str(tmp_path)!r}, {str(registry_file)!r}, {str(runtime_dir)!r}]\n"
                f"runpy.run_path({str(script)!r}, run_name='__main__')\n"
            ),
        ],
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 1
    body = json.loads(probe.stdout)
    assert body == {
        "result": "refused",
        "error_type": "ValueError",
        "error_code": "ENVIRONMENT_INSTALLATION_PROTOCOL_MISMATCH",
    }
    assert "secret-token" not in probe.stdout
    assert "secret-token" not in probe.stderr
