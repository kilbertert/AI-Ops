"""Day-2 已上线客户环境版本治理、无损滚动升级与安全回滚测试（ADR-0361）。

拦截的具体错误：
1. 未打官方注释 SemVer 标签或不在 origin/main 祖先上的提交被纳入发布目录；
2. 控制面 41 误开放页面自升级/回滚，绕过受保护 GitHub CD；
3. 客户机升级修改了 production.env / registry/environment.json / nginx-user-ingress-auth.conf；
4. 切换后 /health 校验失败时未自动切回旧 release、未恢复 Nginx 备份或未保留失败回执；
5. 缺少 confirm_rollback 或缺少 rollback_target 时仍执行回滚。
"""

from __future__ import annotations

import json
import runpy
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from aiops_diagnostics.onboarding import (
    host_enrollment,
    host_release_agent,
    registry,
    release_governance,
    release_worker,
    wizard_dispatch,
    wizard_jobs,
    wizard_worker,
)
from aiops_diagnostics.onboarding import self_service_identity as auth


def _setup_registry_with_jiejia(tmp_path: Path) -> tuple[Path, Path]:
    reg_dir = tmp_path / "etc" / "registry"
    assets_dir = tmp_path / "etc" / "onboarding-assets"
    reg_dir.mkdir(parents=True, mode=0o700)
    assets_dir.mkdir(parents=True, mode=0o700)
    reg_path = reg_dir / "registry.json"
    registry.apply(
        reg_path,
        [
            {
                "id": "41",
                "name": "核心环境41",
                "enabled": True,
                "gateway_url": "https://gw41.example",
                "cpms_base_url": "https://cpms41.example",
                "company_gateway_url": "https://api41.example",
                "config_ref": str(tmp_path / "env-41.env"),
                "tenants": [],
            },
            {
                "id": "jiejia",
                "name": "捷佳测试",
                "enabled": True,
                "gateway_url": "https://api.juxichongdian.cn",
                "cpms_base_url": "https://api.juxichongdian.cn/cpms",
                "company_gateway_url": "https://api.juxichongdian.cn",
                "config_ref": str(tmp_path / "env-jiejia.env"),
                "tenants": [{"id": "1990990768688599040", "name": "捷佳", "enabled": True}],
            },
        ],
        expected_revision=0,
        actor="test",
        managers=[
            {"environment": "41", "tenant_id": "t-admin", "user_id": "u-admin", "environments": ["*"]},
        ],
    )
    identity = ("41", "t-admin", "u-admin")
    host_enrollment.enroll_via_ephemeral_password(
        reg_path,
        identity,
        environment="jiejia",
        address="203.0.113.10",
        password="ephemeral-password",
        bootstrap_runner=lambda **_kw: {
            "hostname": "jiejia-gw",
            "host_public_key_line": "203.0.113.10 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKey",
            "host_fingerprint_sha256": "SHA256:" + "A" * 43,
            "python_minor": "3.12",
            "service_user_present": True,
            "venv_ready": True,
            "nginx_flavor": "baota",
            "nginx_extension_dir": "/www/server/panel/vhost/nginx/extension",
        },
        keygen_runner=lambda _p, comment: (
            "-----BEGIN OPENSSH PRIVATE KEY-----\nMOCK\n-----END OPENSSH PRIVATE KEY-----\n",
            f"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKey {comment}",
        ),
    )
    return reg_path, assets_dir


def test_release_tag_validation_and_git_annotated_collection(tmp_path: Path) -> None:
    assert release_governance.is_valid_release_tag("v1.43.20") is True
    assert release_governance.is_valid_release_tag("v1.43") is False
    assert release_governance.is_valid_release_tag("deadbeef") is False
    assert release_governance.is_valid_release_tag("v1.43.20-dirty") is False

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    (repo / "ops/nginx").mkdir(parents=True)
    (repo / "ops/nginx/environment-user-ingress.conf").write_text("location = /v1/faq/catalog {}\n")
    (repo / "ops/nginx/environment-user-ingress-proxy.inc").write_text("proxy_pass http://127.0.0.1:8788;\n")
    (repo / "ops/nginx/environment-user-ingress-routes.txt").write_text("GET /v1/faq/catalog\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "feat: base"], cwd=repo, check=True)
    base_rev = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    subprocess.run(["git", "update-ref", "refs/remotes/origin/main", base_rev], cwd=repo, check=True)

    # 轻量标签必须被拒绝，只有 annotated tag 才合法
    subprocess.run(["git", "tag", "v1.43.18", base_rev], cwd=repo, check=True)
    subprocess.run(["git", "tag", "-a", "v1.43.19", "-m", "AI-Ops 1.43.19", base_rev], cwd=repo, check=True)

    # 不在 origin/main 祖先上的注释标签也必须被拒绝
    subprocess.run(["git", "checkout", "-q", "-b", "side"], cwd=repo, check=True)
    (repo / "side.txt").write_text("unmerged")
    subprocess.run(["git", "add", "side.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "unmerged"], cwd=repo, check=True)
    subprocess.run(["git", "tag", "-a", "v1.43.99", "-m", "unmerged"], cwd=repo, check=True)

    collected = release_governance.collect_git_annotated_releases(repo)
    assert [item["tag"] for item in collected] == ["v1.43.19"]
    assert collected[0]["revision"] == base_rev
    assert collected[0]["ingress_routes"] == ["GET /v1/faq/catalog"]


def test_dispatch_release_overview_guards_control_41_and_validates_inputs(tmp_path: Path) -> None:
    reg_path, assets_dir = _setup_registry_with_jiejia(tmp_path)
    rev19 = "a" * 40
    rev20 = "b" * 40
    release_governance.save_release_catalog(
        assets_dir,
        [
            {
                "tag": "v1.43.20",
                "revision": rev20,
                "summary": "health-v3 routes",
                "ingress_routes": ["GET /v1/faq/catalog", "POST /v1/health-report-jobs"],
                "ingress_sha256": "2" * 64,
            },
            {
                "tag": "v1.43.19",
                "revision": rev19,
                "summary": "base",
                "ingress_routes": ["GET /v1/faq/catalog"],
                "ingress_sha256": "1" * 64,
            },
        ],
    )
    release_governance.save_environment_release_state(
        assets_dir,
        "jiejia",
        {
            "current_version": f"1.43.19+{rev19[:12]}",
            "current_revision": rev19,
            "python_minor": "3.12",
            "business_mutations": "disabled",
            "current_ingress_routes": ["GET /v1/faq/catalog"],
            "current_ingress_sha256": "1" * 64,
        },
    )

    ctx = SimpleNamespace(version="1.43.20+deadbeefcafe")
    session = object()

    def access_fn(_c: object, _s: object) -> tuple[str, dict, set[str]]:
        return ("u-admin", {}, {"*"})

    def path_fn(_c: object) -> str:
        return str(reg_path)

    def identity_fn(_c: object, _caller: object) -> tuple[str, str, str]:
        return ("41", "t-admin", "u-admin")

    overview = wizard_dispatch.dispatch_wizard(
        ctx,
        session,
        {"wizard_action": "release_overview", "wizard_payload": {"environment": "jiejia"}},
        access_fn=access_fn,
        path_fn=path_fn,
        identity_fn=identity_fn,
    )
    assert overview["is_control"] is False
    assert overview["enrolled"] is True
    assert overview["update_available"] is True
    assert overview["latest_release"]["tag"] == "v1.43.20"
    assert overview["latest_release"]["ingress_diff"] == {
        "changed": True,
        "added_routes": ["POST /v1/health-report-jobs"],
        "removed_routes": [],
    }

    # 41 控制面严禁通过该接口自升级或回滚
    with pytest.raises(auth.SetupRefused, match="ENVIRONMENT_CONTROL_PLANE_USE_CD"):
        wizard_dispatch.dispatch_wizard(
            ctx,
            session,
            {
                "wizard_action": "environment_upgrade",
                "wizard_payload": {"environment": "41", "target_tag": "v1.43.20"},
            },
            access_fn=access_fn,
            path_fn=path_fn,
            identity_fn=identity_fn,
        )

    # 未给 confirm_rollback=True 拒绝回滚；无 rollback_target 拒绝回滚
    with pytest.raises(auth.SetupRefused, match="ENVIRONMENT_ROLLBACK_CONFIRM_REQUIRED"):
        wizard_dispatch.dispatch_wizard(
            ctx,
            session,
            {
                "wizard_action": "environment_rollback",
                "wizard_payload": {"environment": "jiejia", "confirm_rollback": False},
            },
            access_fn=access_fn,
            path_fn=path_fn,
            identity_fn=identity_fn,
        )
    with pytest.raises(auth.SetupRefused, match="ENVIRONMENT_ROLLBACK_UNAVAILABLE"):
        wizard_dispatch.dispatch_wizard(
            ctx,
            session,
            {
                "wizard_action": "environment_rollback",
                "wizard_payload": {"environment": "jiejia", "confirm_rollback": True},
            },
            access_fn=access_fn,
            path_fn=path_fn,
            identity_fn=identity_fn,
        )


def test_wizard_worker_upgrade_rejects_missing_docker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reg_path, assets_dir = _setup_registry_with_jiejia(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    (repo / "ops/nginx").mkdir(parents=True)
    (repo / "ops/nginx/environment-user-ingress.conf").write_text("# (__ENV__)\n")
    (repo / "ops/nginx/environment-user-ingress-proxy.inc").write_text("proxy_pass http://127.0.0.1:8788;\n")
    (repo / "ops/nginx/environment-user-ingress-routes.txt").write_text("GET /v1/faq/catalog\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "v23"], cwd=repo, check=True)
    rev23 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    subprocess.run(["git", "tag", "-a", "v1.43.23", "-m", "v1.43.23", rev23], cwd=repo, check=True)
    subprocess.run(["git", "update-ref", "refs/remotes/origin/main", rev23], cwd=repo, check=True)

    catalog = release_governance.collect_git_annotated_releases(repo)
    catalog[0].update(
        {
            "distribution": "oci",
            "image_ready": True,
            "image_ref": f"acr.example.com/release/aiops-gateway@sha256:{'a' * 64}",
            "image_digest": f"sha256:{'a' * 64}",
        }
    )
    release_governance.save_release_catalog(assets_dir, catalog)

    monkeypatch.setattr(
        release_worker,
        "sync_release_catalog_to_central",
        lambda *_a, **_kw: catalog,
    )
    monkeypatch.setattr(
        release_worker,
        "_read_registry_config_from_central",
        lambda *_a, **_kw: {
            "image_repo": "acr.example.com/release/aiops-gateway",
            "requires_pull_auth": False,
        },
    )

    class _NoDockerHost:
        def run_cmd(self, cmd: str, *, timeout_sec: int = 120, input_data=None):
            if "probe" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=json.dumps({"docker_available": False, "port": 8788}), stderr=""
                )
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    def fake_request(payload: dict) -> dict:
        op = payload.get("wizard_job")
        if op == "save_release_catalog":
            return {"ok": True}
        if op == "progress":
            return wizard_jobs.update_job_progress(
                reg_path,
                payload["job_id"],
                step=payload["step"],
                step_state=payload["step_state"],
                steps_payload=payload["steps"],
            )
        if op == "complete":
            return wizard_jobs.complete_job(
                reg_path,
                payload["job_id"],
                passed=payload["passed"],
                result=payload.get("result") or {},
                error_code=payload.get("error_code") or "",
                failed_step=payload.get("failed_step") or "",
                steps_payload=payload.get("steps"),
            )
        return {}

    job = wizard_jobs.enqueue_job(
        reg_path,
        environment="jiejia",
        action="environment_upgrade",
        request={
            "environment": "jiejia",
            "target_tag": "v1.43.23",
            "target_revision": rev23,
            "target_version": "1.43.23",
            "target_full_version": f"1.43.23+{rev23[:12]}",
            "gateway_url": "https://api.juxichongdian.cn",
            "api_domain": "api.juxichongdian.cn",
            "tenant_id": "1990990768688599040",
        },
    )
    done = wizard_worker.execute_environment_upgrade_job(
        repo,
        "41",
        job,
        request=fake_request,
        pinned_factory=lambda *_a, **_kw: _NoDockerHost(),
    )
    assert done["passed"] is False
    assert done["error_code"] == "ENVIRONMENT_DOCKER_REQUIRED"
    assert done["failed_step"] == "resolve_artifact"


def test_cross_region_cp_defaults_to_480s() -> None:
    import inspect

    assert inspect.signature(wizard_worker._dev_host_cp).parameters["timeout_sec"].default == 480
    assert (
        inspect.signature(wizard_worker.PinnedCustomerHost.copy_file).parameters["timeout_sec"].default == 480
    )


def test_extract_allowed_tool_sources_and_render_revision_tool_ingress_exact_parity(tmp_path: Path) -> None:
    """校验来源 IPv4 严格解析与目标修订纯内存渲染和 render_node_callback.render_ingress 逐字节一致。"""
    # 1. _extract_allowed_tool_sources 正反例
    assert release_worker._extract_allowed_tool_sources(
        '    if ($realip_remote_addr !~ "^(47[.]110[.]1[.]1)$") { return 403; }\n'
    ) == ["47.110.1.1"]
    assert release_worker._extract_allowed_tool_sources(
        '# if ($realip_remote_addr !~ "^(9[.]9[.]9[.]9)$") { return 403; }\n'
        "    if ($realip_remote_addr !~ "
        '"^(47[.]110[.]1[.]1|120[.]26[.]2[.]2|47[.]110[.]1[.]1)$") { return 403; }\n'
        '    if ($realip_remote_addr !~ "^(47\\.110\\.1\\.1|120\\.26\\.2\\.2)$") { return 403; }\n'
    ) == ["47.110.1.1", "120.26.2.2"]

    for bad_conf in (
        "",
        "allow 47.110.1.1;\ndeny all;\n",
        'if ($realip_remote_addr !~ "^(47.110.1.1)$") { return 403; }\n',
        'if ($realip_remote_addr !~ "^(47[.]110[.]1[.]0/24)$") { return 403; }\n',
        'if ($realip_remote_addr !~ "^(01[.]2[.]3[.]4)$") { return 403; }\n',
        'if ($realip_remote_addr !~ "^(256[.]1[.]1[.]1)$") { return 403; }\n',
        'if ($realip_remote_addr !~ "^(47[.]110[.]1[.]1|.*)$") { return 403; }\n',
        'if ($realip_remote_addr !~ "^(47[.]110[.]1[.]1)$") { return 403; }\n'
        'if ($realip_remote_addr !~ "^(120[.]26[.]2[.]2)$") { return 403; }\n',
    ):
        assert release_worker._extract_allowed_tool_sources(bad_conf) == []

    # 2. _render_revision_tool_ingress 精确渲染 + 与 render_node_callback.render_ingress 逐字节一致
    repo_root = Path(__file__).resolve().parents[2]
    render_ingress = runpy.run_path(str(repo_root / "tools/content/render_node_callback.py"))[
        "render_ingress"
    ]

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    for rel in (
        "src/aiops_diagnostics/operator/operator_tools.json",
        "deploy/node-runtime/gateway-callback-locations.conf.template",
        "ops/nginx/dify-consumer-callback.conf",
    ):
        dst = repo / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text((repo_root / rel).read_text(encoding="utf-8"), encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, check=True)
    rev1 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

    # 故意把工作树改成脏内容，验证 _render_revision_tool_ingress 严格走 git show 且不改工作树
    dirty_marker = '{"broken": true}\n'
    (repo / "src/aiops_diagnostics/operator/operator_tools.json").write_text(dirty_marker, encoding="utf-8")

    sources = ["47.110.1.1", "120.26.2.2"]
    rendered = release_worker._render_revision_tool_ingress(repo, rev1, 8788, sources)
    expected = render_ingress("http://127.0.0.1:8788", sources)
    assert rendered["tool_conf"] == expected
    assert "location = /v1/internal/remote-tools/execute {" in rendered["tool_conf"]
    assert "if ($request_method != POST) { return 405; }" in rendered["tool_conf"]
    assert "X-AI-Ops-Payload-Signature $http_x_ai_ops_payload_signature;" in rendered["tool_conf"]
    assert release_worker._extract_allowed_tool_sources(rendered["tool_conf"]) == sources
    tools_file = repo / "src/aiops_diagnostics/operator/operator_tools.json"
    assert tools_file.read_text(encoding="utf-8") == dirty_marker

    # 不同端口与不同来源 IP 归一化后 sha256 必须一致
    rendered_other_host = release_worker._render_revision_tool_ingress(repo, rev1, 8792, ["192.0.2.10"])
    assert rendered_other_host["tool_ingress_sha256"] == rendered["tool_ingress_sha256"]

    # 新增工具后 sha256 必须变化
    orig_tools_path = repo_root / "src/aiops_diagnostics/operator/operator_tools.json"
    tools_doc = json.loads(orig_tools_path.read_text("utf-8"))
    tools_doc["tools"].append(
        {
            "name": "cpms_synthetic_extra",
            "request": {"method": "GET", "path_template": "/chExtra/query/{order_no}"},
        }
    )
    (repo / "src/aiops_diagnostics/operator/operator_tools.json").write_text(
        json.dumps(tools_doc), encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add tool"], cwd=repo, check=True)
    rev2 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    rendered_v2 = release_worker._render_revision_tool_ingress(repo, rev2, 8788, sources)
    assert rendered_v2["tool_ingress_sha256"] != rendered["tool_ingress_sha256"]
    assert "cpms_synthetic_extra" in rendered_v2["tool_conf"]
    assert "chExtra/query/[A-Za-z0-9_-]{1,80}" in rendered_v2["tool_conf"]


def test_release_governance_tool_ingress_diff_probe_and_legacy_compat(tmp_path: Path) -> None:
    """验证 collect/save/overview/probe 的工具入口差异字段与旧目录平滑兼容。"""
    reg_path, assets_dir = _setup_registry_with_jiejia(tmp_path)
    repo_root = Path(__file__).resolve().parents[2]
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    for rel in ("ops/nginx", "deploy/node-runtime", "src/aiops_diagnostics/operator"):
        (repo / rel).mkdir(parents=True)
    (repo / "ops/nginx/environment-user-ingress.conf").write_text("location = /v1/faq/catalog {}\n")
    (repo / "ops/nginx/environment-user-ingress-proxy.inc").write_text("proxy_pass http://127.0.0.1:8788;\n")
    (repo / "ops/nginx/environment-user-ingress-routes.txt").write_text("GET /v1/faq/catalog\n")
    (repo / "deploy/node-runtime/gateway-callback-locations.conf.template").write_text(
        (repo_root / "deploy/node-runtime/gateway-callback-locations.conf.template").read_text("utf-8")
    )
    (repo / "ops/nginx/dify-consumer-callback.conf").write_text(
        (repo_root / "ops/nginx/dify-consumer-callback.conf").read_text("utf-8")
    )
    t1 = {
        "schema": "aiops-operator-tools/1",
        "tools": [
            {
                "name": "cpms_order_detail",
                "request": {"method": "GET", "path_template": "/chOrderInfo/getOrderInfoDetail/{order_no}"},
            }
        ],
    }
    (repo / "src/aiops_diagnostics/operator/operator_tools.json").write_text(json.dumps(t1))
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "v19"], cwd=repo, check=True)
    rev19 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    subprocess.run(["git", "tag", "-a", "v1.43.19", "-m", "v1.43.19", rev19], cwd=repo, check=True)

    t2 = {
        "schema": "aiops-operator-tools/1",
        "tools": [
            *t1["tools"],
            {
                "name": "cpms_order_settlement",
                "request": {"method": "GET", "path_template": "/chOrderInfo/settlement/{order_no}"},
            },
        ],
    }
    (repo / "src/aiops_diagnostics/operator/operator_tools.json").write_text(json.dumps(t2))
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "v20"], cwd=repo, check=True)
    rev20 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    subprocess.run(["git", "tag", "-a", "v1.43.20", "-m", "v1.43.20", rev20], cwd=repo, check=True)
    subprocess.run(["git", "update-ref", "refs/remotes/origin/main", rev20], cwd=repo, check=True)

    collected = release_governance.collect_git_annotated_releases(repo)
    assert [r["tag"] for r in collected] == ["v1.43.20", "v1.43.19"]
    sha20 = collected[0]["tool_ingress_sha256"]
    sha19 = collected[1]["tool_ingress_sha256"]
    assert sha20 and sha19 and sha20 != sha19
    release_governance.save_release_catalog(assets_dir, collected)

    # probe_customer_release_state 对非空 tool_conf 规范化出与目录一致的 sha256
    rendered_v19 = release_worker._render_revision_tool_ingress(repo, rev19, 8791, ["47.110.1.1"])[
        "tool_conf"
    ]

    class _ProbeHost:
        def __init__(self, tool_conf: str) -> None:
            self.tool_conf = tool_conf

        def run_cmd(self, cmd: str, **_kw):
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps(
                    {
                        "port": 8791,
                        "runtime_mode": "docker",
                        "docker_available": True,
                        "installed_version": f"1.43.19+{rev19[:12]}",
                        "installed_revision": rev19,
                        "health": {"ok": True, "version": f"1.43.19+{rev19[:12]}"},
                        "user_conf": "",
                        "tool_conf": self.tool_conf,
                        "proxy_inc": "",
                    }
                ),
                stderr="",
            )

    probed_present = release_worker.probe_customer_release_state(
        _ProbeHost(rendered_v19), "jiejia", "api.juxichongdian.cn", collected
    )
    assert probed_present["tool_ingress_present"] is True
    assert probed_present["current_tool_ingress_sha256"] == sha19

    probed_absent = release_worker.probe_customer_release_state(
        _ProbeHost(""), "jiejia", "api.juxichongdian.cn", collected
    )
    assert probed_absent["tool_ingress_present"] is False
    assert probed_absent["current_tool_ingress_sha256"] == ""

    release_governance.save_environment_release_state(
        assets_dir,
        "jiejia",
        {
            "current_version": f"1.43.19+{rev19[:12]}",
            "current_revision": rev19,
            "tool_ingress_present": True,
            "current_tool_ingress_sha256": sha19,
        },
    )
    overview = release_governance.build_release_overview(reg_path, "jiejia", assets_dir=assets_dir)
    assert overview["tool_ingress_present"] is True
    assert overview["current_tool_ingress_sha256"] == sha19
    by_tag = {e["tag"]: e for e in overview["available_releases"]}
    assert by_tag["v1.43.20"]["tool_ingress_sha256"] == sha20
    assert by_tag["v1.43.20"]["tool_ingress_changed"] is True
    assert by_tag["v1.43.19"]["tool_ingress_sha256"] == sha19
    assert by_tag["v1.43.19"]["tool_ingress_changed"] is False
    assert set(by_tag["v1.43.20"]["ingress_diff"]) == {"changed", "added_routes", "removed_routes"}

    # 旧目录与旧状态（无 tool_ingress_* 字段）平滑默认 False / 空串
    release_governance.save_release_catalog(
        assets_dir,
        [{"tag": "v1.43.20", "revision": rev20, "ingress_routes": ["GET /v1/faq/catalog"]}],
    )
    release_governance.save_environment_release_state(
        assets_dir,
        "jiejia",
        {"current_version": f"1.43.19+{rev19[:12]}", "current_revision": rev19},
    )
    legacy_overview = release_governance.build_release_overview(reg_path, "jiejia", assets_dir=assets_dir)
    assert legacy_overview["tool_ingress_present"] is False
    assert legacy_overview["current_tool_ingress_sha256"] == ""
    assert legacy_overview["available_releases"][0]["tool_ingress_sha256"] == ""
    assert legacy_overview["available_releases"][0]["tool_ingress_changed"] is False


@pytest.mark.parametrize(
    "outcome", ["drain", "nginx-test", "external-edit", "user-edit", "post-switch", "manual"]
)
def test_customer_ingress_rollback_restores_missing_files(tmp_path, monkeypatch, outcome):
    env, domain = "test", "fixture.invalid"
    ext, etc, stage, backup = (tmp_path / n for n in ("extensions", "etc", "stage", "backup"))
    ext_domain = ext / domain
    ext_domain.mkdir(parents=True)
    stage.mkdir()
    user_name = "aiops-user-ingress.conf"
    tool_name = "aiops-tool-ingress.conf"
    proxy_name = "environment-user-ingress-proxy.inc"
    user = ext_domain / user_name
    tool = ext_domain / tool_name
    proxy = etc / f"aiops-access-{env}" / proxy_name
    if outcome != "user-edit":
        user.write_bytes(b"old fixture")
    for name in (user_name, tool_name, proxy_name):
        (stage / name).write_bytes(b"candidate fixture")
    monkeypatch.setattr(host_release_agent, "NGINX_VHOST_EXT_BASE", ext)
    monkeypatch.setattr(host_release_agent, "ETC_BASE", etc)
    monkeypatch.setattr(host_release_agent, "OPT_BASE", tmp_path / "opt")
    monkeypatch.setattr(host_release_agent, "VAR_BASE", tmp_path / "var")
    monkeypatch.setattr(host_release_agent, "SYSTEMD_DIR", tmp_path / "systemd")
    monkeypatch.setattr(host_release_agent, "_nginx_bin", lambda: "fixture")
    calls = []

    def run(args, **_kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=int(outcome == "nginx-test"))

    def blocked(*_args, **_kwargs):
        raise RuntimeError("IN_FLIGHT_JOBS_ACTIVE:db_locked=1")

    monkeypatch.setattr(host_release_agent.subprocess, "run", run)
    if outcome != "post-switch":
        monkeypatch.setattr(host_release_agent, "_wait_for_drain", blocked)
    else:

        def bad_health(*_args, **_kwargs):
            raise RuntimeError("fixture health failed")

        monkeypatch.setattr(host_release_agent, "_poll_health", bad_health)
        opt = tmp_path / "opt" / f"aiops-access-{env}"
        opt.mkdir(parents=True)
        (opt / "container.env").write_text("old fixture env\n")
        (opt / "installed.json").write_text('{"version": "old fixture"}')
        systemd = tmp_path / "systemd"
        systemd.mkdir()
        unit_name = f"aiops-access-{env}.service"
        (systemd / unit_name).write_bytes(b"old fixture unit")
        (stage / unit_name).write_bytes(b"new fixture unit")
    payload = {"env": env, "api_domain": domain, "stage_dir": str(stage), "bak_dir": str(backup)}
    if outcome == "nginx-test":
        with pytest.raises(RuntimeError, match="NGINX_TEST_FAILED"):
            host_release_agent.cmd_sync_nginx(payload)
    else:
        info = host_release_agent.cmd_sync_nginx(payload)
        assert proxy.exists() and tool.exists()
        if outcome == "manual":
            assert host_release_agent._restore_nginx_backup(backup, env, domain)
            assert user.read_bytes() == b"old fixture"
            assert proxy.exists() and tool.exists()
            return
        if outcome == "external-edit":
            tool.write_bytes(b"externally edited fixture")
        if outcome == "user-edit":
            user.write_bytes(b"externally edited user fixture")
        error = SystemExit if outcome == "post-switch" else RuntimeError
        message = "AUTO_ROLLED_BACK" if outcome == "post-switch" else "IN_FLIGHT_JOBS_ACTIVE"
        with pytest.raises(error, match=message):
            host_release_agent.cmd_switch(
                {
                    **payload,
                    **info,
                    "port": 8788,
                    "target_ver": "fixture",
                    "target_rev": "fixture",
                    "target_tag": "fixture",
                    "image_ref": "fixture",
                    "image_digest": "fixture",
                    "run_uid": 1000,
                    "run_gid": 1000,
                }
            )
        assert not stage.exists()
        if outcome == "post-switch":
            assert (opt / "container.env").read_text() == "old fixture env\n"
            assert json.loads((opt / "installed.json").read_text())["version"] == "old fixture"
            assert (systemd / unit_name).read_bytes() == b"old fixture unit"
            assert calls[-3:] == [
                ["fixture", "-t"],
                ["fixture", "-s", "reload"],
                ["systemctl", "restart", unit_name],
            ]
        else:
            assert calls[-2:] == [["fixture", "-t"], ["fixture", "-s", "reload"]]
    if outcome == "user-edit":
        assert user.read_bytes() == b"externally edited user fixture"
        assert proxy.read_bytes() == b"candidate fixture"
    else:
        assert user.read_bytes() == b"old fixture"
        assert not proxy.exists()
    if outcome == "external-edit":
        assert tool.read_bytes() == b"externally edited fixture"
    else:
        assert not tool.exists()
    if outcome != "post-switch":
        assert all(call[0] == "fixture" for call in calls)
