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
    container_registry,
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


def test_release_notes_parsing_replaces_chore_release_commit_subject(tmp_path: Path) -> None:
    """验证版本目录优先抽取 RELEASE-NOTES.md 面向用户变更日志，替换 chore(release) 提交标题。"""
    reg_path, assets_dir = _setup_registry_with_jiejia(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    (repo / "ops/nginx").mkdir(parents=True)
    (repo / "ops/nginx/environment-user-ingress.conf").write_text("location = /v1/faq/catalog {}\n")
    (repo / "ops/nginx/environment-user-ingress-proxy.inc").write_text("proxy_pass http://127.0.0.1:8788;\n")
    (repo / "ops/nginx/environment-user-ingress-routes.txt").write_text("GET /v1/faq/catalog\n")

    # 1. 无 RELEASE-NOTES 章节的早期标签：应回退至非 chore(release) 的业务提交标题
    (repo / "legacy.txt").write_text("v1.43.20 feature\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "feat(gateway): 新增旧版健康报告路由"], cwd=repo, check=True)
    rev20 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    subprocess.run(["git", "tag", "-a", "v1.43.20", "-m", "v1.43.20", rev20], cwd=repo, check=True)

    # 2. v1.45.0：tagged 提交标题是 chore(release)，应从 RELEASE-NOTES.md 解析中文分类变更
    notes_v45 = (
        "# 发布说明\n\n"
        "## [1.45.0] - 2026-11-29\n\n"
        "### Added\n"
        "- **双端统一声明式 `AgentSpec` 与原生受控执行器**：新增 [设计文档](docs/adr/0385.md) 支持。\n\n"
        "### Changed\n"
        "- **发版链简化与控制台模块化**：\n"
        "  - 退役离线制品池并按 Tab 拆分管理台。\n"
        "  - 远端应用发布统一经容器内 Store 契约。\n\n"
        "### Fixed\n"
        "- **加固 41 排空探针失败即拒绝策略**：数据库不可读时 fail-closed。\n\n"
        "### Notes\n"
        "- 升级前确认现役绑定已迁移至 v6。\n"
    )
    (repo / "RELEASE-NOTES.md").write_text(notes_v45, encoding="utf-8")
    subprocess.run(["git", "add", "RELEASE-NOTES.md"], cwd=repo, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "chore(release): 准备 v1.45.0 正式版本发布说明与元数据 (#1858)"],
        cwd=repo,
        check=True,
    )
    rev45 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    subprocess.run(["git", "tag", "-a", "v1.45.0", "-m", "v1.45.0", rev45], cwd=repo, check=True)

    # 3. v1.46.0：英文 chore(release) 提交标题
    notes_v46 = (
        "# 发布说明\n\n"
        "## [1.46.0] - 2026-11-29\n\n"
        "### Added\n"
        "- **客户边缘单跳签名只读工具服务端点**：新增 HMAC-SHA256 防篡改校验。\n\n"
        "### Notes\n"
        "- 分阶段先升级客户边缘机。\n\n" + notes_v45.split("\n\n", 1)[1]
    )
    (repo / "RELEASE-NOTES.md").write_text(notes_v46, encoding="utf-8")
    subprocess.run(["git", "add", "RELEASE-NOTES.md"], cwd=repo, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "chore(release): prepare v1.46.0 release metadata (#1863)"],
        cwd=repo,
        check=True,
    )
    rev46 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    subprocess.run(["git", "tag", "-a", "v1.46.0", "-m", "v1.46.0", rev46], cwd=repo, check=True)
    subprocess.run(["git", "update-ref", "refs/remotes/origin/main", rev46], cwd=repo, check=True)

    collected = release_governance.collect_git_annotated_releases(repo)
    by_tag = {item["tag"]: item for item in collected}
    assert set(by_tag) == {"v1.46.0", "v1.45.0", "v1.43.20"}

    assert "chore(release)" not in by_tag["v1.46.0"]["summary"]
    assert "客户边缘单跳签名只读工具服务端点" in by_tag["v1.46.0"]["summary"]
    assert [s["category"] for s in by_tag["v1.46.0"]["changelog_sections"]] == ["新增", "注意事项"]

    assert "chore(release)" not in by_tag["v1.45.0"]["summary"]
    assert [s["category"] for s in by_tag["v1.45.0"]["changelog_sections"]] == [
        "新增",
        "变更",
        "修复",
        "注意事项",
    ]
    # Markdown 相对链接目标应已剥离，只留可读文本
    assert "docs/adr/0385.md" not in by_tag["v1.45.0"]["changelog_sections"][0]["items"][0]
    assert "设计文档" in by_tag["v1.45.0"]["changelog_sections"][0]["items"][0]

    assert by_tag["v1.43.20"]["summary"] == "feat(gateway): 新增旧版健康报告路由"
    assert by_tag["v1.43.20"]["changelog_sections"] == [
        {"category": "版本变更", "items": ["feat(gateway): 新增旧版健康报告路由"]}
    ]

    # save_release_catalog 幂等：重复写入相同条目不刷新 updated_at
    release_governance.save_release_catalog(assets_dir, collected)
    first_cat = release_governance.load_release_catalog(assets_dir)
    release_governance.save_release_catalog(assets_dir, collected)
    second_cat = release_governance.load_release_catalog(assets_dir)
    assert second_cat["updated_at"] == first_cat["updated_at"]

    # 历史记录包含 infra_provision / publish_environment / release_probe（含 health_ok 提升）
    j_infra = wizard_jobs.enqueue_job(
        reg_path,
        environment="jiejia",
        action="infra_provision",
        request={"gateway_url": "https://api.juxichongdian.cn"},
    )
    wizard_jobs.complete_job(
        reg_path, j_infra["job_id"], passed=True, result={"gateway_url": "https://api.juxichongdian.cn"}
    )
    j_pub = wizard_jobs.enqueue_job(
        reg_path,
        environment="jiejia",
        action="publish_environment",
        request={"gateway_url": "https://api.juxichongdian.cn"},
    )
    wizard_jobs.complete_job(reg_path, j_pub["job_id"], passed=True, result={"published": True})
    j_probe = wizard_jobs.enqueue_job(reg_path, environment="jiejia", action="release_probe", request={})
    wizard_jobs.complete_job(
        reg_path,
        j_probe["job_id"],
        passed=True,
        result={
            "current_version": f"1.45.0+{rev45[:12]}",
            "health_ok": True,
            "current_image_digest": f"sha256:{'a' * 64}",
        },
    )

    overview = release_governance.build_release_overview(reg_path, "jiejia", assets_dir=assets_dir)
    ov_by_tag = {e["tag"]: e for e in overview["available_releases"]}
    assert ov_by_tag["v1.46.0"]["changelog_sections"] == by_tag["v1.46.0"]["changelog_sections"]
    actions_seen = {h["action"] for h in overview["history"]}
    assert {"infra_provision", "publish_environment", "release_probe"}.issubset(actions_seen)
    probe_row = next(h for h in overview["history"] if h["action"] == "release_probe")
    assert probe_row["health_ok"] is True
    assert probe_row["current_image_digest"] == f"sha256:{'a' * 64}"


def test_github_image_batch_discovery_and_priority_job_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证批量 GitHub Releases 发现 + 附件版本戳缓存重校验，以及待执行任务优先认领。"""
    rev = "d" * 40
    digest = f"sha256:{'e' * 64}"
    img_ref = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{digest}"
    digest_v2 = f"sha256:{'f' * 64}"
    img_ref_v2 = f"acr-new.example.com/release/aiops-gateway@{digest_v2}"
    cache_file = tmp_path / "cache" / "release-image-descriptors.json"

    monkeypatch.setattr(container_registry, "_release_image_cache_path", lambda: cache_file)
    monkeypatch.setattr(container_registry, "_resolve_github_repo_slug", lambda _r: "org/AI-Ops")
    container_registry._GITHUB_IMAGE_CACHE.clear()

    asset_state = {"id": 123, "updated_at": "2026-11-29T16:30:00Z", "image_ref": img_ref, "digest": digest}
    gh_calls: list[list[str]] = []

    def fake_run(cmd: list[str], **_kw):
        gh_calls.append(cmd)
        if cmd[:3] == ["gh", "api", "repos/org/AI-Ops/releases?per_page=30"]:
            body = [
                {
                    "tag_name": "v1.46.0",
                    "draft": False,
                    "assets": [
                        {
                            "id": asset_state["id"],
                            "updated_at": asset_state["updated_at"],
                            "name": "gateway-image.json",
                            "url": f"https://api.github.com/repos/org/AI-Ops/releases/assets/{asset_state['id']}",
                        }
                    ],
                }
            ]
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(body), stderr="")
        if cmd[:2] == ["gh", "api"] and "/releases/assets/" in cmd[2]:
            asset_body = {
                "schema": "aiops-gateway-image/1",
                "tag": "v1.46.0",
                "revision": rev,
                "image_ref": asset_state["image_ref"],
                "image_digest": asset_state["digest"],
            }
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(asset_body), stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="unexpected")

    monkeypatch.setattr(container_registry.subprocess, "run", fake_run)
    first = container_registry.discover_release_images_from_github(
        tmp_path, [{"tag": "v1.46.0", "revision": rev}]
    )
    assert first[rev]["image_ref"] == img_ref
    assert len(gh_calls) == 2
    assert cache_file.is_file()

    # 模拟 oneshot 新进程（清空内存缓存）：仅 1 次批量列表校验附件版本戳，跳过附件下载
    container_registry._GITHUB_IMAGE_CACHE.clear()
    second = container_registry.discover_release_images_from_github(
        tmp_path, [{"tag": "v1.46.0", "revision": rev}]
    )
    assert second[rev]["image_ref"] == img_ref
    assert len(gh_calls) == 3

    # 模拟补发/迁移替换同 tag 附件（asset id / updated_at 变更）：必须失效旧缓存并重新拉取新镜像摘要
    container_registry._GITHUB_IMAGE_CACHE.clear()
    asset_state.update(
        {"id": 456, "updated_at": "2026-11-29T18:00:00Z", "image_ref": img_ref_v2, "digest": digest_v2}
    )
    third = container_registry.discover_release_images_from_github(
        tmp_path, [{"tag": "v1.46.0", "revision": rev}]
    )
    assert third[rev]["image_ref"] == img_ref_v2
    assert len(gh_calls) == 5

    # run_pending_wizard_jobs 存在排队任务时必须优先认领执行，不得被空闲 sync_release_catalog 阻塞
    order: list[str] = []
    monkeypatch.setattr(
        wizard_worker,
        "sync_release_catalog_to_central",
        lambda *_a, **_k: order.append("sync") or [],
    )
    monkeypatch.setattr(
        wizard_worker,
        "execute_release_probe_job",
        lambda *_a, **_k: order.append("probe") or {"passed": True},
    )

    def req_with_job(payload: dict) -> dict:
        if payload.get("wizard_job") == "claim":
            order.append("claim")
            return {
                "job": {
                    "job_id": "wizjob_0123456789abcdef01234567",
                    "environment": "jiejia",
                    "action": "release_probe",
                }
            }
        return {"ok": True}

    wizard_worker.run_pending_wizard_jobs(tmp_path, "41", request=req_with_job)
    assert order == ["claim", "probe"]

    order.clear()
    wizard_worker.run_pending_wizard_jobs(
        tmp_path,
        "41",
        request=lambda p: {"job": None} if p.get("wizard_job") == "claim" else {},
    )
    assert order == ["sync"]


def test_save_release_catalog_dispatch_budget_and_changelog_bounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """验证 20 版本含中文 changelog 的 save_release_catalog 放宽至 256 KiB，且其余任务维持 64 KiB 上限。"""
    import io
    import os
    import pwd
    import sys
    import time

    import typer
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from aiops_diagnostics.admin import onboarding as admin_onboarding
    from aiops_diagnostics.common.http_auth import build_internal_token_headers
    from aiops_diagnostics.onboarding import management as onboarding_management
    from aiops_diagnostics.onboarding import task_ssh_runner

    reg_path, assets_dir = _setup_registry_with_jiejia(tmp_path)
    routes = [f"POST /v1/demo/route-{idx:02d}/diagnostics" for idx in range(31)]
    long_bullet = "**超长发布说明测试条目**：" + ("包含详细面向用户升级说明与回滚核验步骤的中文文本。" * 35)
    assert len(long_bullet) > 600

    # 1. _normalize_changelog_sections 对条目长度、单节条目数与分类节数实施确定性封顶
    normalized = release_governance._normalize_changelog_sections(
        [
            {"category": f"分类{i}", "items": [long_bullet] + [f"条目-{j}" for j in range(15)]}
            for i in range(8)
        ]
    )
    assert len(normalized) == 6
    assert len(normalized[0]["items"]) == 10
    assert len(normalized[0]["items"][0]) <= 600
    assert normalized[0]["items"][0].endswith("…")

    # 2. 构造 20 个正式版本（UTF-8 < 256 KiB 且 ASCII json.dumps > 256 KiB）
    chinese_note = "**升级与回滚指引**：" + ("请先核验边缘机与中心网关版本一致再执行无损切换。" * 18)
    assert len(chinese_note) <= 600
    entries = []
    for i in range(20):
        rev = f"{i:040x}"
        digest = f"sha256:{i:064x}"
        entries.append(
            {
                "tag": f"v1.46.{i}",
                "version": f"1.46.{i}",
                "revision": rev,
                "short_sha": rev[:12],
                "full_version": f"1.46.{i}+{rev[:12]}",
                "summary": f"正式版本 1.46.{i} 面向用户更新摘要：修复发布同步与界面展示",
                "changelog_sections": [
                    {
                        "category": "新增",
                        "items": [long_bullet, chinese_note, chinese_note, chinese_note],
                    },
                    {
                        "category": "修复",
                        "items": [chinese_note, chinese_note, f"版本 1.46.{i} 修复独立管理台版本目录同步"],
                    },
                ],
                "ingress_routes": routes,
                "ingress_sha256": "a" * 64,
                "tool_ingress_sha256": "b" * 64,
                "image_ref": f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{digest}",
                "image_digest": digest,
                "image_tag": f"v1.46.{i}",
                "image_ready": True,
                "distribution_mode": "oci",
            }
        )
    catalog_payload = {"wizard_job": "save_release_catalog", "entries": entries}
    utf8_len = len(json.dumps(catalog_payload, ensure_ascii=False).encode("utf-8"))
    ascii_len = len(json.dumps(catalog_payload))
    assert 65536 < utf8_len < 262144
    assert ascii_len > 262144

    # 3. management.py 放行 save_release_catalog 并落盘，非目录载荷超 64 KiB 仍拒
    task_key = "k" * 32
    app = FastAPI()
    ctx = SimpleNamespace(
        settings=SimpleNamespace(
            environment_task_key=task_key,
            environment_registry_file=str(reg_path),
            environment_onboarding_file="",
        )
    )
    onboarding_management.register(app, ctx, lambda: None)
    client = TestClient(app, raise_server_exceptions=False)
    headers = build_internal_token_headers(task_key, 300, int(time.time()))

    ok_resp = client.post("/v1/internal/environment-tasks", json=catalog_payload, headers=headers)
    assert ok_resp.status_code == 200, ok_resp.text
    assert ok_resp.json() == {"ok": True, "count": 20}
    saved = release_governance.load_release_catalog(assets_dir)
    assert len(saved["entries"]) == 20
    assert saved["entries"][0]["changelog_sections"][0]["items"][0].endswith("…")

    oversized_other = {"wizard_job": "progress", "job_id": "wizjob_x", "step": "a" * 70000}
    denied_resp = client.post("/v1/internal/environment-tasks", json=oversized_other, headers=headers)
    assert denied_resp.status_code != 200

    # 4. admin.onboarding._environment_dispatch 真实衔接 /v1/internal/environment-tasks HTTP 端点
    dispatched: list[dict] = []
    fake_uid = os.getuid()
    monkeypatch.setattr(pwd, "getpwnam", lambda _u: SimpleNamespace(pw_uid=fake_uid))
    monkeypatch.setattr(
        "aiops_diagnostics.common.private_files.validate_private_file",
        lambda _p: None,
    )
    monkeypatch.setattr("dotenv.dotenv_values", lambda *_a, **_k: {})
    monkeypatch.setattr(
        "aiops_diagnostics.gateway.gateway_config.GatewayServerSettings.from_env",
        classmethod(
            lambda _cls: SimpleNamespace(
                environment="41",
                environment_task_key=task_key,
                bind_host="127.0.0.1",
                port=18951,
            )
        ),
    )

    def forward_via_test_client(_gw: str, key: str, payload: dict) -> dict:
        dispatched.append(payload)
        raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs = {
            **build_internal_token_headers(key, 300, int(time.time())),
            "Content-Type": "application/json",
        }
        resp = client.post("/v1/internal/environment-tasks", content=raw_body, headers=hdrs)
        assert resp.status_code == 200, resp.text
        return resp.json()

    monkeypatch.setattr(task_ssh_runner, "call", forward_via_test_client)

    fake_ctx = SimpleNamespace(obj={"config_file": Path("/etc/aiops-41/gateway.env")})
    raw_catalog = json.dumps(catalog_payload, ensure_ascii=False).encode("utf-8")
    assert 65536 < len(raw_catalog) < 262144
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(raw_catalog)))
    admin_onboarding._environment_dispatch(fake_ctx, trial=False)
    assert len(dispatched) == 1
    assert dispatched[0]["wizard_job"] == "save_release_catalog"
    assert json.loads(capsys.readouterr().out) == {"ok": True, "count": 20}

    raw_big_other = json.dumps(oversized_other).encode("utf-8")
    assert len(raw_big_other) > 65536
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(raw_big_other)))
    with pytest.raises(typer.Exit) as exc_info:
        admin_onboarding._environment_dispatch(fake_ctx, trial=False)
    assert exc_info.value.exit_code == 1
    assert json.loads(capsys.readouterr().out) == {"error": "ENVIRONMENT_TASK_DISPATCH_REFUSED"}

    # 5. sync_release_catalog_to_central 收到 error 响应时抛出异常且不污染内存摘要缓存
    monkeypatch.setattr(release_worker, "_LAST_RELEASE_CATALOG_DIGEST", "")
    monkeypatch.setattr(
        release_governance,
        "collect_git_annotated_releases",
        lambda _root, image_entries=None: entries[:1],
    )
    monkeypatch.setattr(
        container_registry,
        "discover_release_images_from_github",
        lambda _root, _releases: {},
    )
    with pytest.raises(RuntimeError, match="ENVIRONMENT_TASK_DISPATCH_REFUSED"):
        release_worker.sync_release_catalog_to_central(
            tmp_path,
            "41",
            request=lambda _p: {"error": "ENVIRONMENT_TASK_DISPATCH_REFUSED"},
            fetch_tags=False,
        )
    assert release_worker._LAST_RELEASE_CATALOG_DIGEST == ""

    sync_calls: list[dict] = []
    release_worker.sync_release_catalog_to_central(
        tmp_path,
        "41",
        request=lambda p: sync_calls.append(p) or {"ok": True, "count": 1},
        fetch_tags=False,
    )
    assert len(sync_calls) == 1
    assert release_worker._LAST_RELEASE_CATALOG_DIGEST != ""


def test_node_toolpack_renderers_match_declared_tools_and_callback():
    from aiops_diagnostics.operator import operator_tools

    root = Path(__file__).resolve().parents[2]
    tools = (root / "src/aiops_diagnostics/operator/operator_tools.json").read_text()
    locations = (root / "deploy/node-runtime/gateway-callback-locations.conf.template").read_text()
    origin = "https://localhost:9444"
    render = runpy.run_path(str(root / "tools/content/render_node_callback.py"))["render_egress"]
    assert release_governance.render_node_egress_callback_conf(
        tools, locations, gateway_url=origin
    ) == render(origin)
    assert release_governance.render_operator_tool_defs_from_json(tools) == [
        {"name": t.name, "description": t.description, "input_schema": t.input_schema()}
        for t in operator_tools.tools()
    ]
    with pytest.raises(ValueError):
        release_governance.render_operator_tool_defs_from_json("{}")
    with pytest.raises(ValueError):
        release_governance.render_node_egress_callback_conf(tools, locations, gateway_url=origin + "/path")


@pytest.mark.parametrize("has_node", [True, False])
def test_day2_stages_target_defs_and_syncs_existing_central_node(tmp_path, monkeypatch, has_node):
    import shlex

    from aiops_diagnostics.operator import operator_tools

    root = Path(__file__).resolve().parents[2]
    rev = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    env = "customer"
    probe = dict(docker_available=True, port=8888, current_version="test", business_mutations="disabled")
    monkeypatch.setattr(release_worker, "_validate_target_release_tag", lambda *_: rev)
    monkeypatch.setattr(release_worker, "sync_release_catalog_to_central", lambda *_, **kw: [])
    monkeypatch.setattr(release_worker, "probe_customer_release_state", lambda *_: probe)
    monkeypatch.setattr(release_worker, "_persist_release_state", lambda *_: None)
    customer_stage = {}
    host = SimpleNamespace(
        run_cmd=lambda *_a, **kw: None,
        copy_file=lambda path, dst: customer_stage.update({Path(dst).name: path.read_bytes()}),
    )
    switched = []

    def customer_agent(_, command, payload, **kw):
        if command == "switch":
            assert (
                json.loads(customer_stage["operator-tools-defs.json"])[-1]["name"]
                == operator_tools.names()[-1]
            )
            switched.append(True)
            return {"operator_manifest_changed": True}
        return {"run_uid": 1, "run_gid": 1}

    monkeypatch.setattr(release_worker, "run_host_agent", customer_agent)
    monkeypatch.setattr(host_release_agent, "ETC_BASE", tmp_path / "etc")
    monkeypatch.setattr(host_release_agent, "OPT_BASE", tmp_path / "opt")
    cfg = host_release_agent.ETC_BASE / "aiops-node-runtime/environments" / env
    base = host_release_agent.OPT_BASE / "aiops-node-runtime/environments" / env
    old = base / "releases/old"
    tool_rel = "src/aiops_diagnostics/operator/operator_tools.json"
    if has_node:
        cfg.mkdir(parents=True)
        (cfg / "runtime.env").write_text(f"AIOPS_ENV_DIST={old}\nAIOPS_NODE_BUILD=old\nUNRELATED=keep\n")
        (cfg / "callback.conf").write_text("old callback")
        (old / "node").mkdir(parents=True)
        (old / "node/aiops-execution-node.jar").write_bytes(b"existing jar")
        (old / tool_rel).parent.mkdir(parents=True)
        (old / tool_rel).write_bytes(b"old declaration")
        (base / "current").symlink_to(old)

    restarts = []
    staged = tmp_path / "received.json"

    def central_cp(_target, path, _remote, **_kw):
        assert has_node
        staged.write_bytes(path.read_bytes())

    def central_exec(_target, cmd, **_kw):
        assert switched
        if "test -f" in cmd:
            stdout = "present" if has_node else "absent"
        elif cmd.startswith("mktemp"):
            stdout = "/tmp/aiops-toolpack.1234567890"
        elif cmd.startswith("unlink"):
            stdout = ""
        else:
            payload = json.loads(shlex.split(cmd)[-1]) | {"stage_file": str(staged)}
            with monkeypatch.context() as m:
                m.setattr(host_release_agent.subprocess, "run", lambda argv, **kw: restarts.append(argv))
                out = host_release_agent.cmd_sync_node_toolpack(payload)
                assert host_release_agent.cmd_sync_node_toolpack(payload) == out
            stdout = json.dumps(out)
        return SimpleNamespace(returncode=0, stdout=stdout)

    job = dict(
        job_id="test",
        environment=env,
        request={
            "target_image_ref": f"acr.example.com/release/gateway@sha256:{'a' * 64}",
            "api_domain": "customer.invalid",
        },
    )
    done = release_worker.execute_environment_upgrade_job(
        root,
        "41",
        job,
        request=lambda obj: obj,
        pinned_factory=lambda *a, **kw: host,
        read_central_fn=lambda *a, **kw: b"",
        public_smoke_fn=lambda *_: {"passed": True},
        exec_central_fn=central_exec,
        cp_central_fn=central_cp,
    )
    assert done["passed"], done
    assert done["result"]["operator_manifest_changed"]
    assert done["result"]["node_synced"] is has_node
    if has_node:
        assert restarts == [["systemctl", "restart", "aiops-environment-node@customer.service"]]
        assert (old / tool_rel).read_bytes() == b"old declaration"
        dist = (base / "current").resolve()
        assert (dist / tool_rel).read_bytes() == subprocess.check_output(
            ["git", "show", f"{rev}:{tool_rel}"], cwd=root
        )
        assert "cpms_order_settlement" in (cfg / "callback.conf").read_text()
        runtime = (cfg / "runtime.env").read_text()
        assert f"AIOPS_ENV_DIST={dist}\n" in runtime and f"AIOPS_NODE_BUILD={rev[:12]}-" in runtime
        assert "UNRELATED=keep\n" in runtime
    else:
        assert not staged.exists() and not base.exists() and not restarts


def test_sync_node_toolpack_rejects_bad_digest_symlinks_and_rolls_back_on_restart_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib

    from aiops_diagnostics.onboarding import host_release_agent

    env = "cust"
    rev = "b" * 40
    etc = tmp_path / "etc"
    opt = tmp_path / "opt"
    cfg = etc / "aiops-node-runtime/environments" / env
    base = opt / "aiops-node-runtime/environments" / env
    old = base / "releases" / ("a" * 40)
    tool_rel = Path("src/aiops_diagnostics/operator/operator_tools.json")
    (old / tool_rel).parent.mkdir(parents=True)
    (old / tool_rel).write_bytes(b"old-tools")
    (old / "node").mkdir()
    (old / "node/aiops-execution-node.jar").write_bytes(b"jar-bytes")
    (base / "current").symlink_to(old)
    cfg.mkdir(parents=True)
    old_runtime = f"AIOPS_ENV_DIST={old}\nAIOPS_NODE_BUILD=old-123\n"
    old_callback = "old-callback\n"
    (cfg / "runtime.env").write_text(old_runtime, encoding="utf-8")
    (cfg / "callback.conf").write_text(old_callback, encoding="utf-8")

    stage_file = tmp_path / "pack.json"
    pack_bytes = json.dumps({"tools": "new-tools", "callback": "new-callback\n"}).encode("utf-8")
    stage_file.write_bytes(pack_bytes)
    good_sha = hashlib.sha256(pack_bytes).hexdigest()

    monkeypatch.setattr(host_release_agent, "ETC_BASE", etc)
    monkeypatch.setattr(host_release_agent, "OPT_BASE", opt)

    # 1. Digest mismatch fails closed
    with pytest.raises(ValueError, match="NODE_TOOLPACK_TRANSFER_INVALID"):
        host_release_agent.cmd_sync_node_toolpack(
            {"env": env, "revision": rev, "stage_file": str(stage_file), "artifact_sha256": "0" * 64}
        )

    # 2. Restart failure rolls back current symlink, runtime config, and callback.conf
    calls: list[list[str]] = []

    def flaky_run(argv: list[str], **kwargs: object) -> object:
        calls.append(list(argv))
        if len(calls) == 1:
            raise subprocess.CalledProcessError(1, argv)
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(host_release_agent.subprocess, "run", flaky_run)
    with pytest.raises(subprocess.CalledProcessError):
        host_release_agent.cmd_sync_node_toolpack(
            {"env": env, "revision": rev, "stage_file": str(stage_file), "artifact_sha256": good_sha}
        )
    assert len(calls) == 2
    assert (base / "current").resolve() == old.resolve()
    assert (cfg / "runtime.env").read_text(encoding="utf-8") == old_runtime
    assert (cfg / "callback.conf").read_text(encoding="utf-8") == old_callback

    # 3. Symlinked callback.conf fails closed
    (cfg / "callback.conf").unlink()
    (cfg / "callback.conf").symlink_to(tmp_path / "other.conf")
    with pytest.raises(ValueError, match="NODE_CONFIG_PATH_INVALID"):
        host_release_agent.cmd_sync_node_toolpack(
            {"env": env, "revision": rev, "stage_file": str(stage_file), "artifact_sha256": good_sha}
        )
