"""客户机 Gateway 单一 OCI 容器分发、宿主机执行器与无损升级/回滚测试（ADR-0363 收敛版）。

拦截的具体错误：
1. 允许 `:latest` 或未锁定 `@sha256` 的镜像引用进入编排层；
2. 平铺 `systemd` 容器单元遗漏 `EnvironmentFile`、`--network host`、`--read-only` 或 `--cap-drop ALL`；
3. `host_release_agent.py` 切换失败未原子恢复 `container.env`/`unit`/`installed.json`，或改坏受保护配置；
4. 未发布 OCI 镜像或客户机缺失 Docker 时仍静默降级或未明确报错退出。
"""

from __future__ import annotations

import ast
import base64
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from aiops_diagnostics.gateway import gateway_schema
from aiops_diagnostics.onboarding import (
    container_registry,
    host_enrollment,
    registry,
    release_governance,
    release_worker,
    wizard_dispatch,
    wizard_jobs,
    wizard_worker,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_host_agent():
    spec = importlib.util.spec_from_file_location(
        "host_release_agent",
        REPO_ROOT / "src/aiops_diagnostics/onboarding/host_release_agent.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["host_release_agent"] = mod
    spec.loader.exec_module(mod)
    return mod


def _setup_registry(tmp_path: Path) -> tuple[Path, Path]:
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
    host_enrollment.enroll_via_ephemeral_password(
        reg_path,
        ("41", "t-admin", "u-admin"),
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


def test_validate_image_ref_enforces_immutable_sha256_digest() -> None:
    digest = "sha256:" + "a1" * 32
    ref = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{digest}"
    reg, repo, parsed_digest = container_registry.validate_image_ref(ref)
    assert reg == "qushi-registry.cn-hangzhou.cr.aliyuncs.com"
    assert repo == "release/aiops-gateway"
    assert parsed_digest == digest

    for bad in (
        "",
        "qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway:latest",
        "qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway:v1.43.22",
        "qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@sha256:short",
        f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{digest};rm -rf /",
    ):
        assert container_registry.is_valid_image_ref(bad) is False
        with pytest.raises(container_registry.ContainerRegistryRefused):
            container_registry.validate_image_ref(bad)


def test_flat_systemd_unit_and_isolated_docker_auth_templates() -> None:
    cfg_no_auth = container_registry.parse_registry_config_bytes(
        json.dumps(
            {
                "schema": "aiops-container-registry/1",
                "repository": "qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway",
            }
        ).encode("utf-8")
    )
    assert cfg_no_auth is not None
    assert container_registry.render_customer_docker_config_json(cfg_no_auth) is None

    cfg_with_auth = container_registry.parse_registry_config_bytes(
        json.dumps(
            {
                "schema": "aiops-container-registry/1",
                "registry": "registry.cn-hangzhou.aliyuncs.com",
                "repository": "registry.cn-hangzhou.aliyuncs.com/aiops/gateway",
                "pull_username": "aiops_reader",
                "pull_password": "secret-token-value",
            }
        ).encode("utf-8")
    )
    rendered_json = container_registry.render_customer_docker_config_json(cfg_with_auth)
    assert rendered_json is not None
    expected_b64 = base64.b64encode(b"aiops_reader:secret-token-value").decode("ascii")
    assert json.loads(rendered_json) == {
        "auths": {"registry.cn-hangzhou.aliyuncs.com": {"auth": expected_b64}}
    }

    unit = container_registry.render_container_systemd_unit("jiejia")
    assert "EnvironmentFile=/opt/aiops-access-jiejia/container.env" in unit
    assert "ExecStartPre=-/usr/bin/docker rm -f aiops-access-jiejia" in unit
    assert "ExecStart=/usr/bin/docker run --rm --name aiops-access-jiejia" in unit
    assert "--network host" in unit
    assert "--memory 512m --cpus 0.5 --pids-limit 64" in unit
    assert "--read-only" in unit
    assert "--cap-drop ALL" in unit
    assert "--security-opt no-new-privileges:true" in unit
    assert "-v /etc/aiops-access-jiejia:/etc/aiops-access-jiejia:ro" in unit
    assert "-v /var/lib/aiops-access-jiejia:/var/lib/aiops-access-jiejia:rw" in unit
    assert "-e AIOPS_GATEWAY_ROLE=customer-edge" in unit
    assert "--user ${RUN_UID}:${RUN_GID}" in unit
    assert "${IMAGE_REF} serve --host 127.0.0.1 --port ${LOCAL_PORT}" in unit
    assert "run-container.sh" not in unit


def test_host_release_agent_switch_auto_rollback_and_manual_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = _load_host_agent()
    opt_base = tmp_path / "opt"
    etc_base = tmp_path / "etc"
    systemd_dir = tmp_path / "systemd"
    monkeypatch.setattr(agent, "OPT_BASE", opt_base)
    monkeypatch.setattr(agent, "ETC_BASE", etc_base)
    monkeypatch.setattr(agent, "VAR_BASE", tmp_path / "var/lib")
    monkeypatch.setattr(agent, "SYSTEMD_DIR", systemd_dir)
    monkeypatch.setattr(agent, "NGINX_VHOST_EXT_BASE", tmp_path / "nginx_ext")

    env = "jiejia"
    opt_root = opt_base / f"aiops-access-{env}"
    etc_root = etc_base / f"aiops-access-{env}"
    opt_root.mkdir(parents=True)
    etc_root.mkdir(parents=True)
    systemd_dir.mkdir(parents=True)
    (etc_root / "registry").mkdir()

    prod_env = etc_root / "production.env"
    env_json = etc_root / "registry/environment.json"
    auth_conf = etc_root / "nginx-user-ingress-auth.conf"
    prod_env.write_text("SECRET=keep\n", encoding="utf-8")
    env_json.write_text('{"env":"jiejia"}\n', encoding="utf-8")
    auth_conf.write_text("set $k 1;\n", encoding="utf-8")
    protected = [str(prod_env), str(env_json), str(auth_conf)]
    pre_hashes = agent._hash_files(protected)

    old_digest = "sha256:" + "11" * 32
    old_ref = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{old_digest}"
    new_digest = "sha256:" + "22" * 32
    new_ref = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{new_digest}"

    (opt_root / "container.env").write_text(
        agent._render_container_env(env, old_ref, 8788, os.getuid(), os.getgid()), encoding="utf-8"
    )
    (opt_root / "run-container.sh").write_text("#!/bin/sh\necho legacy\n", encoding="utf-8")
    (systemd_dir / f"aiops-access-{env}.service").write_text("[Unit]\nDescription=old\n", encoding="utf-8")
    (opt_root / "installed.json").write_text(
        json.dumps(
            {
                "runtime_mode": "docker",
                "version": "1.43.22+aaaaaaaaaaaa",
                "revision": "a" * 40,
                "image_ref": old_ref,
                "image_digest": old_digest,
                "port": 8788,
            }
        ),
        encoding="utf-8",
    )

    receipt_file = etc_root / "runtime/installed-receipt.json"
    receipt_file.parent.mkdir()
    previous_receipt = json.dumps(
        {
            "schema": 1,
            "runtime_mode": "docker",
            "version": "1.43.22+aaaaaaaaaaaa",
            "revision": "a" * 40,
            "tag": "v1.43.22",
            "image_digest": old_digest,
            "environment": env,
            "runtime_bundle_sha256": "3" * 64,
            "runtime_files": {},
        }
    ).encode()
    receipt_file.write_bytes(previous_receipt)
    receipt_file.chmod(0o600)

    stage_dir = tmp_path / "stage"
    stage_dir.mkdir()
    (stage_dir / f"aiops-access-{env}.service").write_text(
        container_registry.render_container_systemd_unit(env), encoding="utf-8"
    )

    monkeypatch.setattr(agent.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=0))
    monkeypatch.setattr(
        agent, "_poll_health", lambda *_a, **_k: {"ok": True, "version": "1.43.23+bbbbbbbbbbbb"}
    )

    # 1. 成功切换：清理 run-container.sh、平铺 unit、保留 previous_release 并校零改动
    out = agent.cmd_switch(
        {
            "env": env,
            "port": 8788,
            "stage_dir": str(stage_dir),
            "bak_dir": str(tmp_path / "bak1"),
            "api_domain": "",
            "target_ver": "1.43.23+bbbbbbbbbbbb",
            "target_rev": "b" * 40,
            "target_tag": "v1.43.23",
            "image_ref": new_ref,
            "image_digest": new_digest,
            "old_image_ref": old_ref,
            "run_uid": os.getuid(),
            "run_gid": os.getgid(),
            "nginx_changed": False,
            "pre_hashes": pre_hashes,
        }
    )
    assert out["untouched_config_verified"] is True
    assert not (opt_root / "run-container.sh").exists()
    assert new_ref in (opt_root / "container.env").read_text(encoding="utf-8")
    inst = json.loads((opt_root / "installed.json").read_text(encoding="utf-8"))
    assert inst["previous_release"]["image_ref"] == old_ref
    switched_receipt = receipt_file.read_bytes()
    assert json.loads(switched_receipt)["image_digest"] == new_digest

    # 2. 健康检查失败时自动回滚回 v1.43.22+aaaaaaaaaaaa（保留既有 run-container.sh 不提前误删）
    (opt_root / "run-container.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    stage_fail = tmp_path / "stage_fail"
    stage_fail.mkdir()
    (stage_fail / f"aiops-access-{env}.service").write_text("[Unit]\nDescription=bad\n", encoding="utf-8")
    monkeypatch.setattr(
        agent, "_poll_health", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("HEALTH_VERIFY_FAILED"))
    )
    with pytest.raises(SystemExit, match="AUTO_ROLLED_BACK:HEALTH_VERIFY_FAILED"):
        agent.cmd_switch(
            {
                "env": env,
                "port": 8788,
                "stage_dir": str(stage_fail),
                "bak_dir": str(tmp_path / "bak_fail"),
                "api_domain": "",
                "target_ver": "1.43.24+cccccccccccc",
                "target_rev": "c" * 40,
                "target_tag": "v1.43.24",
                "image_ref": (
                    f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@sha256:{'33' * 32}"
                ),
                "image_digest": f"sha256:{'33' * 32}",
                "old_image_ref": new_ref,
                "run_uid": os.getuid(),
                "run_gid": os.getgid(),
                "nginx_changed": False,
                "pre_hashes": pre_hashes,
            }
        )
    assert new_ref in (opt_root / "container.env").read_text(encoding="utf-8")
    assert (opt_root / "run-container.sh").is_file()
    assert receipt_file.read_bytes() == switched_receipt

    # 3. 手动 docker -> docker 回滚回 old_ref
    monkeypatch.setattr(
        agent.pwd, "getpwnam", lambda _u: SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
    )
    monkeypatch.setattr(
        agent, "_poll_health", lambda *_a, **_k: {"ok": True, "version": "1.43.22+aaaaaaaaaaaa"}
    )
    rb_out = agent.cmd_rollback({"env": env, "port": 8788, "api_domain": "", "protected_paths": protected})
    assert receipt_file.read_bytes() == previous_receipt
    assert rb_out["ok"] is True
    assert rb_out["to_version"] == "1.43.22+aaaaaaaaaaaa"
    assert old_ref in (opt_root / "container.env").read_text(encoding="utf-8")


def test_oci_upgrade_rollback_and_guards_via_host_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reg_path, assets_dir = _setup_registry(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    (repo / "ops/nginx").mkdir(parents=True)
    (repo / "ops/nginx/environment-user-ingress.conf").write_text(
        "# （环境 __ENV__）\nlocation = /v1/faq/catalog {\n"
        "  include /etc/aiops-access-__ENV__/environment-user-ingress-proxy.inc;\n}\n"
    )
    (repo / "ops/nginx/environment-user-ingress-proxy.inc").write_text("proxy_pass http://127.0.0.1:8788;\n")
    (repo / "ops/nginx/environment-user-ingress-routes.txt").write_text("GET /v1/faq/catalog\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "v22"], cwd=repo, check=True)
    rev22 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    subprocess.run(["git", "tag", "-a", "v1.43.22", "-m", "v1.43.22", rev22], cwd=repo, check=True)

    (repo / "ops/nginx/environment-user-ingress-routes.txt").write_text(
        "GET /v1/faq/catalog\nGET /v1/shortcuts\n"
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "v23"], cwd=repo, check=True)
    rev23 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    subprocess.run(["git", "tag", "-a", "v1.43.23", "-m", "v1.43.23", rev23], cwd=repo, check=True)
    subprocess.run(["git", "update-ref", "refs/remotes/origin/main", rev23], cwd=repo, check=True)

    digest22 = "sha256:" + "c2" * 32
    ref22 = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{digest22}"
    digest23 = "sha256:" + "c3" * 32
    ref23 = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{digest23}"
    catalog = release_governance.collect_git_annotated_releases(
        repo,
        image_entries={
            rev23: {
                "schema": "aiops-gateway-image/1",
                "tag": "v1.43.23",
                "revision": rev23,
                "image_ref": ref23,
                "image_digest": digest23,
                "image_tag": "v1.43.23",
            }
        },
    )
    release_governance.save_release_catalog(assets_dir, catalog)

    monkeypatch.setattr(
        release_worker.container_registry,
        "discover_release_images_from_github",
        lambda *_a, **_kw: {},
    )
    monkeypatch.setattr(
        release_worker,
        "_read_registry_config_from_central",
        lambda *_a, **_kw: None,
    )

    state_store: dict[str, dict] = {}

    def fake_request(payload: dict) -> dict:
        op = payload.get("wizard_job")
        if op == "save_release_catalog":
            return {"ok": True}
        if op == "save_release_state":
            state_store[payload["environment"]] = payload["state"]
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

    runtime_state = {
        "ver": f"1.43.22+{rev22[:12]}",
        "rev": rev22,
        "img_ref": ref22,
        "digest": digest22,
        "prev": None,
        "docker": True,
    }
    copied: list[str] = []

    class FakeAgentHost:
        def copy_file(self, _local: Path, remote: str) -> None:
            copied.append(remote)

        def run_cmd(
            self, cmd: str, *, input_data: bytes | str | None = None, timeout_sec: int = 120
        ) -> subprocess.CompletedProcess[str]:
            if cmd.startswith("python3 - "):
                assert input_data and "def cmd_switch" in str(input_data)
                parts = shlex.split(cmd)
                subcmd = parts[2]
                if subcmd == "probe":
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps(
                            {
                                "port": 8788,
                                "runtime_mode": "docker",
                                "docker_available": runtime_state["docker"],
                                "current_image_ref": runtime_state["img_ref"],
                                "current_image_digest": runtime_state["digest"],
                                "current_release_name": runtime_state["digest"][:19],
                                "installed_version": runtime_state["ver"],
                                "installed_revision": runtime_state["rev"],
                                "python_minor": "3.12",
                                "health": {
                                    "ok": True,
                                    "version": runtime_state["ver"],
                                    "business_mutations": "disabled",
                                },
                                "user_conf": "",
                                "proxy_inc": "",
                                "previous_release": runtime_state["prev"],
                            }
                        ),
                        stderr="",
                    )
                if subcmd == "pull-verify":
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps(
                            {
                                "pre_hashes": {"/etc/aiops-access-jiejia/production.env": "abc"},
                                "old_image_ref": runtime_state["img_ref"],
                                "run_uid": 996,
                                "run_gid": 986,
                            }
                        ),
                        stderr="",
                    )
                if subcmd == "sync-nginx":
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout=json.dumps({"nginx_changed": True}), stderr=""
                    )
                if subcmd == "switch":
                    runtime_state["prev"] = {
                        "runtime_mode": "docker",
                        "version": f"1.43.22+{rev22[:12]}",
                        "revision": rev22,
                        "image_ref": ref22,
                        "image_digest": digest22,
                        "nginx_backup_dir": "/var/backups/bak",
                        "recorded_at": 100.0,
                    }
                    runtime_state["ver"] = f"1.43.23+{rev23[:12]}"
                    runtime_state["rev"] = rev23
                    runtime_state["img_ref"] = ref23
                    runtime_state["digest"] = digest23
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout=json.dumps({"ok": True, "untouched_config_verified": True}), stderr=""
                    )
                if subcmd == "rollback":
                    runtime_state["ver"] = f"1.43.22+{rev22[:12]}"
                    runtime_state["rev"] = rev22
                    runtime_state["img_ref"] = ref22
                    runtime_state["digest"] = digest22
                    runtime_state["prev"] = None
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps(
                            {"ok": True, "nginx_restored": True, "untouched_config_verified": True}
                        ),
                        stderr="",
                    )
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    ctx = SimpleNamespace(version="1.43.23+cafecafe1234")
    enqueued = wizard_dispatch.dispatch_wizard(
        ctx,
        object(),
        {
            "wizard_action": "environment_upgrade",
            "wizard_payload": {"environment": "jiejia", "target_tag": "v1.43.23"},
        },
        access_fn=lambda _c, _s: ("u-admin", {}, {"*"}),
        path_fn=lambda _c: str(reg_path),
        identity_fn=lambda _c, _caller: ("41", "t-admin", "u-admin"),
    )
    done = wizard_worker.execute_environment_upgrade_job(
        repo,
        "41",
        enqueued,
        request=fake_request,
        pinned_factory=lambda *_a, **_kw: FakeAgentHost(),
        public_smoke_fn=lambda *_a: {"passed": True, "checks": []},
    )
    assert done["passed"] is True
    assert done["distribution_mode"] == "oci"
    assert done["runtime_mode"] == "docker"
    assert done["image_digest"] == digest23
    assert done["to_version"] == f"1.43.23+{rev23[:12]}"
    assert not any(c.endswith("run-container.sh") for c in copied)
    assert state_store["jiejia"]["current_image_digest"] == digest23

    # 验证未发布镜像版本被严格拒绝（无 venv 降级）
    unbuilt_job = wizard_jobs.enqueue_job(
        reg_path,
        environment="jiejia",
        action="environment_upgrade",
        request={
            "environment": "jiejia",
            "target_tag": "v1.43.22",
            "target_revision": rev22,
            "target_version": "1.43.22",
            "target_full_version": f"1.43.22+{rev22[:12]}",
            "gateway_url": "https://api.juxichongdian.cn",
            "api_domain": "api.juxichongdian.cn",
            "tenant_id": "1990990768688599040",
        },
    )
    unbuilt_done = wizard_worker.execute_environment_upgrade_job(
        repo,
        "41",
        unbuilt_job,
        request=fake_request,
        pinned_factory=lambda *_a, **_kw: FakeAgentHost(),
        public_smoke_fn=lambda *_a: {"passed": True, "checks": []},
    )
    assert unbuilt_done["passed"] is False
    assert unbuilt_done["error_code"] == "ENVIRONMENT_RELEASE_IMAGE_NOT_PUBLISHED"

    # 验证 docker -> docker 手动一键回滚
    rb_job = wizard_jobs.enqueue_job(
        reg_path,
        environment="jiejia",
        action="environment_rollback",
        request={
            "environment": "jiejia",
            "target_version": f"1.43.22+{rev22[:12]}",
            "gateway_url": "https://api.juxichongdian.cn",
            "api_domain": "api.juxichongdian.cn",
            "tenant_id": "1990990768688599040",
        },
    )
    rb_done = wizard_worker.execute_environment_rollback_job(
        repo,
        "41",
        rb_job,
        request=fake_request,
        pinned_factory=lambda *_a, **_kw: FakeAgentHost(),
        public_smoke_fn=lambda *_a: {"passed": True, "checks": []},
    )
    assert rb_done["passed"] is True
    assert rb_done["to_version"] == f"1.43.22+{rev22[:12]}"


@pytest.mark.parametrize(
    "native,existing,requested_tenant",
    [
        (False, False, ""),
        (False, True, ""),
        (True, False, ""),
        (True, True, "tenant"),
        (True, False, "tenant"),
        (True, False, "other"),
    ],
)
def test_oci_cold_install_and_onboard_calls_host_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, native: bool, existing: bool, requested_tenant: str
) -> None:
    from operations.test_onboarding_v21_wizard_worker import _native_seed, _operator_seed

    _, seed, _ = _operator_seed(tmp_path)
    seed = _native_seed({**seed, "environment": "jiejia", "tenant_id": "tenant"})
    seed_buffer = io.BytesIO()
    with tarfile.open(fileobj=seed_buffer, mode="w") as archive:
        raw = json.dumps(seed).encode()
        item = tarfile.TarInfo("runtime/gateway-seed.json")
        item.size = len(raw)
        archive.addfile(item, io.BytesIO(raw))
    files_bytes = {
        "/bundle/template.env": b"AIOPS_BIND=127.0.0.1\n",
        "/bundle/runtime-bundle.tar": seed_buffer.getvalue(),
        "/bundle/nginx-user-ingress-auth.conf": b"set $x 1;\n",
    }
    hashes = {k: hashlib.sha256(v).hexdigest() for k, v in files_bytes.items()}
    digest = "sha256:" + "d4" * 32
    ref = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{digest}"

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    (repo / "ops/nginx").mkdir(parents=True)
    (repo / "ops/nginx/environment-user-ingress.conf").write_text("location = /v1/faq/catalog {}\n")
    (repo / "ops/nginx/environment-user-ingress-proxy.inc").write_text("proxy_pass http://127.0.0.1:8788;\n")
    (repo / "ops/nginx/environment-user-ingress-routes.txt").write_text("GET /v1/faq/catalog\n")
    path = Path("src/aiops_diagnostics/onboarding/wizard_target_seed.py")
    (repo / path).parent.mkdir(parents=True)
    (repo / path).write_text((REPO_ROOT / path).read_text() if native else "NATIVE_SEED_CONTRACT = 2")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "v23"], cwd=repo, check=True)
    rev = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    subprocess.run(["git", "tag", "-a", "v1.43.23", "-m", "v1.43.23", rev], cwd=repo, check=True)
    subprocess.run(["git", "update-ref", "refs/remotes/origin/main", rev], cwd=repo, check=True)

    monkeypatch.setattr(
        release_worker.container_registry,
        "discover_release_images_from_github",
        lambda *_a, **_kw: {
            rev: {
                "schema": "aiops-gateway-image/1",
                "tag": "v1.43.23",
                "revision": rev,
                "image_ref": ref,
                "image_digest": digest,
            }
        },
    )
    monkeypatch.setattr(release_worker, "_read_registry_config_from_central", lambda *_a, **_kw: None)
    monkeypatch.setattr(wizard_worker, "_dev_host_read", lambda _t, p, **_k: files_bytes[p])

    subcmds: list[str] = []

    class _Pin:
        def copy_file(self, _src: Path, _dst: str) -> None:
            return None

        def run_cmd(self, cmd: str, **_k):
            if cmd.startswith("python3 - "):
                sub = shlex.split(cmd)[2]
                subcmds.append(sub)
                if sub == "probe":
                    return SimpleNamespace(
                        returncode=0,
                        stdout=json.dumps({"docker_available": True, "existing_seed_state": existing}),
                        stderr="",
                    )
                if sub == "cold-install":
                    return SimpleNamespace(returncode=0, stdout=json.dumps({"ok": True}), stderr="")
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    if existing:
        with pytest.raises(ValueError, match="ENVIRONMENT_EXISTING_RUNTIME_REQUIRES_MANAGED_UPGRADE"):
            wizard_worker._step_cold_install_and_onboard(
                repo,
                "41",
                lambda _: pytest.fail("Dify prepare before target gate"),
                {"environment": "jiejia", "api_domain": "api.juxichongdian.cn"},
                pinned_host=_Pin(),
            )
        assert subcmds == ["probe"]
        return

    def prepare(payload):
        assert payload["wizard_job"] == "prepare_checked_bundle"
        assert payload["native_seed_contract"] == 3
        return {
            "ok": True,
            "environment": "jiejia",
            "tenant_id": "tenant",
            "config_path": "/bundle/template.env",
            "config_sha256": hashes["/bundle/template.env"],
            "runtime_bundle_path": "/bundle/runtime-bundle.tar",
            "runtime_bundle_sha256": hashes["/bundle/runtime-bundle.tar"],
            "nginx_auth_path": "/bundle/nginx-user-ingress-auth.conf",
            "nginx_auth_sha256": hashes["/bundle/nginx-user-ingress-auth.conf"],
        }

    args = (
        repo,
        "41",
        prepare,
        {
            "environment": "jiejia",
            "api_domain": "api.juxichongdian.cn",
            "tenant_id": requested_tenant,
            "local_port": 8788,
        },
    )
    if not native:
        with pytest.raises(ValueError, match="ENVIRONMENT_UPGRADE_REQUIRED_FOR_NATIVE_SEED"):
            wizard_worker._step_cold_install_and_onboard(*args, pinned_host=_Pin())
        assert subcmds == ["probe"]
        return
    if requested_tenant == "other":
        with pytest.raises(ValueError, match="ENVIRONMENT_SEED_BUNDLE_MISMATCH"):
            wizard_worker._step_cold_install_and_onboard(*args, pinned_host=_Pin())
        assert subcmds == ["probe"]
        return
    out = wizard_worker._step_cold_install_and_onboard(*args, pinned_host=_Pin())
    assert out["ok"] is True
    assert out["runtime_mode"] == "docker"
    assert out["image_digest"] == digest
    assert subcmds == ["probe", "cold-install"]


@pytest.mark.parametrize("live", ["production.env", "keys", "unit", "db"])
def test_cold_install_refuses_existing_state_before_host_mutation(tmp_path, monkeypatch, live):
    host = _load_host_agent()
    for name in ("OPT_BASE", "ETC_BASE", "VAR_BASE", "SYSTEMD_DIR"):
        monkeypatch.setattr(host, name, tmp_path / name)
    env = "edge"
    path = {
        "production.env": host._etc_root(env) / "production.env",
        "db": host._var_root(env) / "gateway/gateway.db",
        "keys": host._var_root(env) / "keys/key",
        "unit": host._systemd_unit(env),
    }[live]
    path.parent.mkdir(parents=True)
    path.write_text("previous")
    monkeypatch.setattr(
        host.subprocess, "run", lambda *a, **k: pytest.fail("cold-install touched installed host")
    )
    with pytest.raises(RuntimeError, match="ENVIRONMENT_EXISTING_RUNTIME_REQUIRES_MANAGED_UPGRADE"):
        host.cmd_cold_install(
            {
                "env": env,
                "port": 8788,
                "image_ref": "unused",
                "image_digest": "unused",
                "stage_dir": str(tmp_path),
            }
        )
    assert path.read_text() == "previous"


@pytest.mark.parametrize(
    "seed",
    [
        {"environment": "jiejia", "tenant_id": "tenant"},
        {"environment": "jiejia", "tenant_id": "tenant", "native_seed_contract": 3},
        {
            "environment": "other",
            "tenant_id": "tenant",
            "native_seed_contract": 3,
            "consumer_agent_spec": None,
            "native_operator_model": None,
        },
    ],
)
def test_native_cold_prepare_requires_contract_in_actual_seed_bytes(tmp_path, seed):
    path = tmp_path / "bundle.tar"
    with tarfile.open(path, "w") as archive:
        raw = json.dumps(seed).encode()
        entry = tarfile.TarInfo("runtime/gateway-seed.json")
        entry.size = len(raw)
        archive.addfile(entry, io.BytesIO(raw))
    with pytest.raises(ValueError, match="ENVIRONMENT_SEED_BUNDLE_MISMATCH"):
        release_worker._check_seed_archive(path, "jiejia", "tenant", 3)


def test_host_release_agent_remains_readonly_sqlite_and_no_app_commands() -> None:
    """确认 host_release_agent.py 仅允许 ?mode=ro 只读排空查询、零写库、零 cmd_app_*。"""
    agent_path = REPO_ROOT / "src/aiops_diagnostics/onboarding/host_release_agent.py"
    source = agent_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    assert "cmd_app_" not in source
    assert "_open_gateway_db" not in source
    assert "_drop_to_owner" not in source
    assert ".commit(" not in source
    write_sql_re = re.compile(
        r"\b(INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|BEGIN\s+IMMEDIATE|"
        r"REPLACE\s+INTO|CREATE\s+TABLE|DROP\s+TABLE|ALTER\s+TABLE)\b",
        re.IGNORECASE,
    )
    assert not write_sql_re.search(source)
    connect_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "sqlite3"
        and node.func.attr == "connect"
    ]
    assert len(connect_calls) == 1
    uri_kw = next((kw for kw in connect_calls[0].keywords if kw.arg == "uri"), None)
    assert uri_kw is not None
    assert isinstance(uri_kw.value, ast.Constant) and uri_kw.value.value is True
    assert "?mode=ro" in source
    agent = _load_host_agent()
    assert set(agent._COMMANDS) == {
        "probe",
        "pull-verify",
        "sync-nginx",
        "switch",
        "rollback",
        "cold-install",
    }


def test_host_release_agent_tool_ingress_sync_rollback_and_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证 cmd_probe/cmd_sync_nginx/cmd_switch/cmd_rollback 对 aiops-tool-ingress.conf 的原子同步与回滚。"""
    agent = _load_host_agent()
    opt_base = tmp_path / "opt"
    etc_base = tmp_path / "etc"
    systemd_dir = tmp_path / "systemd"
    nginx_ext = tmp_path / "nginx_ext"
    monkeypatch.setattr(agent, "OPT_BASE", opt_base)
    monkeypatch.setattr(agent, "ETC_BASE", etc_base)
    monkeypatch.setattr(agent, "VAR_BASE", tmp_path / "var/lib")
    monkeypatch.setattr(agent, "SYSTEMD_DIR", systemd_dir)
    monkeypatch.setattr(agent, "NGINX_VHOST_EXT_BASE", nginx_ext)

    env = "jiejia"
    api_domain = "api.juxichongdian.cn"
    opt_root = opt_base / f"aiops-access-{env}"
    etc_root = etc_base / f"aiops-access-{env}"
    ext_dir = nginx_ext / api_domain
    for d in (opt_root, etc_root / "registry", systemd_dir, ext_dir):
        d.mkdir(parents=True)

    user_conf_v1 = "location = /v1/faq/catalog { return 200; }\n"
    proxy_inc_v1 = "proxy_pass http://127.0.0.1:8788;\n"
    relay = (REPO_ROOT / "deploy/gateway-tool-ingress.conf.template").read_text().partition("\n")[2]
    relay = "\n".join(line for line in relay.splitlines() if "X-AIOps-Candidate-Token" not in line) + "\n"
    dify = (REPO_ROOT / "ops/nginx/dify-consumer-callback.conf").read_text()
    # 旧 6-location 回调片：能力、配置/领取/完成、授权/取证、CPMS、消费者工具、原生中继。
    retired = [
        "~ ^/v1/internal/charging-status/(execution-config|claims|completions)/run_[A-Za-z0-9_-]+$",
        "= /v1/internal/execution-node/capabilities",
        "= /v1/internal/charging-status/dify-read",
        '~ "^/v1/internal/operator-runs/run_[A-Za-z0-9_-]+/'
        '(completions|stream-chunks|tools/(fixture)/(authorization|evidence))$"',
        '~ "^/v1/internal/operator-runs/run_[A-Za-z0-9_-]+/cpms/(fixture)$"',
        "~ ^/v1/internal/consumer-tools/run_[A-Za-z0-9_-]+/chSite/page$",
    ]
    legacy = "".join(
        "    location " + path + " {\n        proxy_pass ${AIOPS_PRODUCTION_GATEWAY};\n    }\n"
        for path in retired
    )

    def rendered(locations):
        return release_governance.render_tool_ingress_conf(
            locations, dify, local_port=8788, sources=["192.0.2.1"]
        )

    raw_backup = rendered(legacy + relay)
    tool_conf_v1 = rendered(relay)
    tool_conf_v2 = "# next revision\n" + tool_conf_v1
    tool_conf_bad = "# broken\nnot_a_directive;\n"

    (ext_dir / "aiops-user-ingress.conf").write_text(user_conf_v1, encoding="utf-8")
    (etc_root / "environment-user-ingress-proxy.inc").write_text(proxy_inc_v1, encoding="utf-8")
    (ext_dir / "aiops-tool-ingress.conf").write_text(raw_backup, encoding="utf-8")

    # 1. cmd_probe 返回 tool_conf（无 api_domain 或文件不存在时返回空串，兼容既有字段）
    monkeypatch.setattr(agent.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=0))
    probed = agent.cmd_probe({"env": env, "api_domain": api_domain})
    assert probed["tool_conf"] == raw_backup
    assert probed["user_conf"] == user_conf_v1
    assert probed["proxy_inc"] == proxy_inc_v1
    assert agent.cmd_probe({"env": env, "api_domain": ""})["tool_conf"] == ""
    assert agent.cmd_probe({"env": env, "api_domain": "absent.example"})["tool_conf"] == ""

    # 2. cmd_sync_nginx：三文件均未变更时返回 False/False
    stage_same = tmp_path / "stage_same"
    stage_same.mkdir()
    (stage_same / "aiops-user-ingress.conf").write_text(user_conf_v1, encoding="utf-8")
    (stage_same / "environment-user-ingress-proxy.inc").write_text(proxy_inc_v1, encoding="utf-8")
    (stage_same / "aiops-tool-ingress.conf").write_text(raw_backup, encoding="utf-8")
    same_res = agent.cmd_sync_nginx(
        {
            "env": env,
            "api_domain": api_domain,
            "stage_dir": str(stage_same),
            "bak_dir": str(tmp_path / "bak_same"),
        }
    )
    assert same_res == {"nginx_changed": False, "tool_nginx_changed": False}

    # 3. cmd_sync_nginx：仅 tool_conf 变更但 nginx -t 失败时自动原子恢复原文件
    stage_bad = tmp_path / "stage_bad"
    stage_bad.mkdir()
    (stage_bad / "aiops-user-ingress.conf").write_text(user_conf_v1, encoding="utf-8")
    (stage_bad / "environment-user-ingress-proxy.inc").write_text(proxy_inc_v1, encoding="utf-8")
    (stage_bad / "aiops-tool-ingress.conf").write_text(tool_conf_bad, encoding="utf-8")
    bak_bad = tmp_path / "bak_bad"

    def _fail_nginx_test(cmd, *_a, **_k):
        if len(cmd) >= 2 and cmd[1] == "-t":
            return SimpleNamespace(returncode=1, stdout="", stderr="invalid directive")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(agent.subprocess, "run", _fail_nginx_test)
    with pytest.raises(RuntimeError, match="NGINX_TEST_FAILED"):
        agent.cmd_sync_nginx(
            {
                "env": env,
                "api_domain": api_domain,
                "stage_dir": str(stage_bad),
                "bak_dir": str(bak_bad),
            }
        )
    assert (ext_dir / "aiops-tool-ingress.conf").read_text(encoding="utf-8") == tool_conf_v1
    assert (os.stat(bak_bad).st_mode & 0o777) == 0o700

    # 4. cmd_sync_nginx：仅 tool_conf 变更且 nginx -t 成功 -> 0644 原子写入并备份原文件
    nginx_cmds: list[list[str]] = []

    def _ok_subproc(cmd, *_a, **_k):
        nginx_cmds.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(agent.subprocess, "run", _ok_subproc)
    stage_v2 = tmp_path / "stage_v2"
    stage_v2.mkdir()
    (stage_v2 / "aiops-user-ingress.conf").write_text(user_conf_v1, encoding="utf-8")
    (stage_v2 / "environment-user-ingress-proxy.inc").write_text(proxy_inc_v1, encoding="utf-8")
    (stage_v2 / "aiops-tool-ingress.conf").write_text(tool_conf_v2, encoding="utf-8")
    (stage_v2 / f"aiops-access-{env}.service").write_text(
        container_registry.render_container_systemd_unit(env), encoding="utf-8"
    )
    bak_v2 = tmp_path / "bak_v2"
    sync_res = agent.cmd_sync_nginx(
        {
            "env": env,
            "api_domain": api_domain,
            "stage_dir": str(stage_v2),
            "bak_dir": str(bak_v2),
        }
    )
    assert sync_res == {"nginx_changed": True, "tool_nginx_changed": True}
    assert (ext_dir / "aiops-tool-ingress.conf").read_text(encoding="utf-8") == tool_conf_v2
    assert (os.stat(ext_dir / "aiops-tool-ingress.conf").st_mode & 0o777) == 0o644
    assert (bak_v2 / "aiops-tool-ingress.conf").read_text(encoding="utf-8") == tool_conf_v1

    # 5. cmd_switch 异常时自动回滚并恢复 aiops-tool-ingress.conf
    old_digest = "sha256:" + "11" * 32
    old_ref = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{old_digest}"
    new_digest = "sha256:" + "22" * 32
    new_ref = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{new_digest}"
    (opt_root / "container.env").write_text(
        agent._render_container_env(env, old_ref, 8788, 996, 986), encoding="utf-8"
    )
    (systemd_dir / f"aiops-access-{env}.service").write_text("[Unit]\nDescription=old\n", encoding="utf-8")
    (opt_root / "installed.json").write_text(
        json.dumps(
            {
                "runtime_mode": "docker",
                "version": "1.43.22+aaaaaaaaaaaa",
                "revision": "a" * 40,
                "image_ref": old_ref,
                "image_digest": old_digest,
                "port": 8788,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        agent, "_poll_health", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("HEALTH_VERIFY_FAILED"))
    )
    with pytest.raises(SystemExit, match="AUTO_ROLLED_BACK:HEALTH_VERIFY_FAILED"):
        agent.cmd_switch(
            {
                "env": env,
                "port": 8788,
                "stage_dir": str(stage_v2),
                "bak_dir": str(bak_v2),
                "api_domain": api_domain,
                "target_ver": "1.43.23+bbbbbbbbbbbb",
                "target_rev": "b" * 40,
                "target_tag": "v1.43.23",
                "image_ref": new_ref,
                "image_digest": new_digest,
                "old_image_ref": old_ref,
                "run_uid": 996,
                "run_gid": 986,
                "nginx_changed": True,
                "pre_hashes": {},
            }
        )
    assert (ext_dir / "aiops-tool-ingress.conf").read_text(encoding="utf-8") == tool_conf_v1
    assert old_ref in (opt_root / "container.env").read_text(encoding="utf-8")

    # 6. 再次同步并切换成功，再执行手动 cmd_rollback -> 同样恢复 aiops-tool-ingress.conf
    stage_v2_ok = tmp_path / "stage_v2_ok"
    stage_v2_ok.mkdir()
    (stage_v2_ok / "aiops-user-ingress.conf").write_text(user_conf_v1, encoding="utf-8")
    (stage_v2_ok / "environment-user-ingress-proxy.inc").write_text(proxy_inc_v1, encoding="utf-8")
    (stage_v2_ok / "aiops-tool-ingress.conf").write_text(tool_conf_v2, encoding="utf-8")
    (stage_v2_ok / f"aiops-access-{env}.service").write_text(
        container_registry.render_container_systemd_unit(env), encoding="utf-8"
    )
    (ext_dir / "aiops-tool-ingress.conf").write_text(raw_backup)
    bak_v2_ok = tmp_path / "bak_v2_ok"
    assert agent.cmd_sync_nginx(
        {
            "env": env,
            "api_domain": api_domain,
            "stage_dir": str(stage_v2_ok),
            "bak_dir": str(bak_v2_ok),
        }
    ) == {"nginx_changed": True, "tool_nginx_changed": True}
    monkeypatch.setattr(
        agent, "_poll_health", lambda *_a, **_k: {"ok": True, "version": "1.43.23+bbbbbbbbbbbb"}
    )
    sw_ok = agent.cmd_switch(
        {
            "env": env,
            "port": 8788,
            "stage_dir": str(stage_v2_ok),
            "bak_dir": str(bak_v2_ok),
            "api_domain": api_domain,
            "target_ver": "1.43.23+bbbbbbbbbbbb",
            "target_rev": "b" * 40,
            "target_tag": "v1.43.23",
            "image_ref": new_ref,
            "image_digest": new_digest,
            "old_image_ref": old_ref,
            "run_uid": 996,
            "run_gid": 986,
            "nginx_changed": True,
            "pre_hashes": {},
        }
    )
    assert sw_ok["ok"] is True
    assert (ext_dir / "aiops-tool-ingress.conf").read_text(encoding="utf-8") == tool_conf_v2
    assert any(cmd[-2:] == ["-s", "reload"] for cmd in nginx_cmds)

    monkeypatch.setattr(agent.pwd, "getpwnam", lambda _u: SimpleNamespace(pw_uid=996, pw_gid=986))
    monkeypatch.setattr(
        agent, "_poll_health", lambda *_a, **_k: {"ok": True, "version": "1.43.22+aaaaaaaaaaaa"}
    )
    rb_res = agent.cmd_rollback({"env": env, "port": 8788, "api_domain": api_domain, "protected_paths": []})
    assert rb_res["ok"] is True
    assert rb_res["nginx_restored"] is True
    assert (ext_dir / "aiops-tool-ingress.conf").read_text(encoding="utf-8") == tool_conf_v1
    assert (bak_v2_ok / "aiops-tool-ingress.conf").read_text() == raw_backup
    assert "execution-node" not in tool_conf_v1 and "operator-runs" not in tool_conf_v1
    (bak_v2_ok / "aiops-tool-ingress.conf").write_text(
        raw_backup.replace("location = /v1/internal/remote-tools/execute {", "location = /retired {")
    )
    with pytest.raises(ValueError, match="RELEASE_REMOTE_TOOL_LOCATION_MISSING"):
        agent._restore_nginx_backup(bak_v2_ok, env, api_domain)
    assert (ext_dir / "aiops-tool-ingress.conf").read_text() == tool_conf_v1


def test_oci_upgrade_auto_syncs_tool_ingress_when_present_and_skips_when_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """升级时客户机存在 aiops-tool-ingress.conf 则按目标修订精准同步，不存在则不强行新增暴露面。"""
    reg_path, assets_dir = _setup_registry(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    for rel in (
        "ops/nginx",
        "deploy",
        "src/aiops_diagnostics/operator",
    ):
        (repo / rel).mkdir(parents=True)
    (repo / "ops/nginx/environment-user-ingress.conf").write_text(
        "# （环境 __ENV__）\nlocation = /v1/faq/catalog {\n"
        "  include /etc/aiops-access-__ENV__/environment-user-ingress-proxy.inc;\n}\n",
        encoding="utf-8",
    )
    (repo / "ops/nginx/environment-user-ingress-proxy.inc").write_text(
        "proxy_pass http://127.0.0.1:8788;\n", encoding="utf-8"
    )
    (repo / "ops/nginx/environment-user-ingress-routes.txt").write_text(
        "GET /v1/faq/catalog\n", encoding="utf-8"
    )
    (repo / "deploy/gateway-tool-ingress.conf.template").write_text(
        (REPO_ROOT / "deploy/gateway-tool-ingress.conf.template").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (repo / "ops/nginx/dify-consumer-callback.conf").write_text(
        (REPO_ROOT / "ops/nginx/dify-consumer-callback.conf").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    tools_v22 = {
        "schema": "aiops-operator-tools/1",
        "tools": [
            {
                "name": "cpms_order_detail",
                "description": "Read authorized order detail.",
                "inputs": ["order_no"],
                "model_inputs": [],
                "applies_to": ["order"],
                "source": "cpms",
                "request": {"method": "GET", "path_template": "/chOrderInfo/getOrderInfoDetail/{order_no}"},
                "response": {
                    "kind": "single",
                    "row_path": "data",
                    "require_envelope_identity": True,
                    "flags": {},
                },
                "evidence_fields": ["orderNo"],
            }
        ],
    }
    (repo / "src/aiops_diagnostics/operator/operator_tools.json").write_text(
        json.dumps(tools_v22), encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "v22"], cwd=repo, check=True)
    rev22 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    subprocess.run(["git", "tag", "-a", "v1.43.22", "-m", "v1.43.22", rev22], cwd=repo, check=True)

    template = repo / "deploy/gateway-tool-ingress.conf.template"
    template.write_text(template.read_text().replace("proxy_read_timeout 45s", "proxy_read_timeout 50s"))
    tools_v23 = {
        "schema": "aiops-operator-tools/1",
        "tools": [
            *tools_v22["tools"],
            {
                "name": "cpms_order_settlement",
                "description": "Read mall settlement evidence.",
                "inputs": ["order_no"],
                "model_inputs": [],
                "applies_to": ["order"],
                "source": "cpms",
                "request": {"method": "GET", "path_template": "/chOrderInfo/settlement/{order_no}"},
                "response": {
                    "kind": "single",
                    "row_path": "data",
                    "require_envelope_identity": True,
                    "flags": {},
                },
                "evidence_fields": ["settlement"],
            },
        ],
    }
    (repo / "src/aiops_diagnostics/operator/operator_tools.json").write_text(
        json.dumps(tools_v23), encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "v23"], cwd=repo, check=True)
    rev23 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    subprocess.run(["git", "tag", "-a", "v1.43.23", "-m", "v1.43.23", rev23], cwd=repo, check=True)
    subprocess.run(["git", "update-ref", "refs/remotes/origin/main", rev23], cwd=repo, check=True)

    digest22 = "sha256:" + "e2" * 32
    ref22 = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{digest22}"
    digest23 = "sha256:" + "e3" * 32
    ref23 = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{digest23}"
    catalog = release_governance.collect_git_annotated_releases(
        repo,
        image_entries={
            rev23: {
                "schema": "aiops-gateway-image/1",
                "tag": "v1.43.23",
                "revision": rev23,
                "image_ref": ref23,
                "image_digest": digest23,
                "image_tag": "v1.43.23",
            }
        },
    )
    release_governance.save_release_catalog(assets_dir, catalog)
    monkeypatch.setattr(
        release_worker.container_registry, "discover_release_images_from_github", lambda *_a, **_kw: {}
    )
    monkeypatch.setattr(release_worker, "_read_registry_config_from_central", lambda *_a, **_kw: None)

    v22_tool_conf = release_worker._render_revision_tool_ingress(
        repo, rev22, 8790, ["47.110.1.1", "120.26.2.2"]
    )["tool_conf"]
    v23_expected_sha = next(e["tool_ingress_sha256"] for e in catalog if e["revision"] == rev23)
    assert v23_expected_sha

    def _run_case(initial_tool_conf: str) -> tuple[dict, dict[str, str], dict]:
        copied: dict[str, str] = {}
        state_store: dict[str, dict] = {}
        runtime = {
            "ver": f"1.43.22+{rev22[:12]}",
            "rev": rev22,
            "img_ref": ref22,
            "digest": digest22,
            "tool_conf": initial_tool_conf,
        }

        def _req(payload: dict) -> dict:
            op = payload.get("wizard_job")
            if op == "save_release_catalog":
                return {"ok": True}
            if op == "save_release_state":
                state_store[payload["environment"]] = payload["state"]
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

        class _Host:
            def copy_file(self, local: Path, remote: str) -> None:
                copied[remote] = local.read_text(encoding="utf-8")

            def run_cmd(
                self, cmd: str, *, input_data: bytes | str | None = None, timeout_sec: int = 120
            ) -> subprocess.CompletedProcess[str]:
                if cmd.startswith("python3 - "):
                    subcmd = shlex.split(cmd)[2]
                    if subcmd == "probe":
                        return subprocess.CompletedProcess(
                            cmd,
                            0,
                            stdout=json.dumps(
                                {
                                    "port": 8790,
                                    "runtime_mode": "docker",
                                    "docker_available": True,
                                    "current_image_ref": runtime["img_ref"],
                                    "current_image_digest": runtime["digest"],
                                    "current_release_name": runtime["digest"][:19],
                                    "installed_version": runtime["ver"],
                                    "installed_revision": runtime["rev"],
                                    "python_minor": "3.12",
                                    "health": {
                                        "ok": True,
                                        "version": runtime["ver"],
                                        "business_mutations": "disabled",
                                    },
                                    "user_conf": "",
                                    "tool_conf": runtime["tool_conf"],
                                    "proxy_inc": "",
                                    "previous_release": None,
                                }
                            ),
                            stderr="",
                        )
                    if subcmd == "pull-verify":
                        return subprocess.CompletedProcess(
                            cmd,
                            0,
                            stdout=json.dumps(
                                {
                                    "pre_hashes": {},
                                    "old_image_ref": runtime["img_ref"],
                                    "run_uid": 996,
                                    "run_gid": 986,
                                }
                            ),
                            stderr="",
                        )
                    if subcmd == "sync-nginx":
                        tool_staged = next(
                            (v for k, v in copied.items() if k.endswith("/aiops-tool-ingress.conf")),
                            None,
                        )
                        tool_changed = tool_staged is not None and tool_staged != runtime["tool_conf"]
                        if tool_changed and tool_staged is not None:
                            runtime["tool_conf"] = tool_staged
                        return subprocess.CompletedProcess(
                            cmd,
                            0,
                            stdout=json.dumps(
                                {"nginx_changed": tool_changed, "tool_nginx_changed": tool_changed}
                            ),
                            stderr="",
                        )
                    if subcmd == "switch":
                        runtime["ver"] = f"1.43.23+{rev23[:12]}"
                        runtime["rev"] = rev23
                        runtime["img_ref"] = ref23
                        runtime["digest"] = digest23
                        return subprocess.CompletedProcess(
                            cmd,
                            0,
                            stdout=json.dumps({"ok": True, "untouched_config_verified": True}),
                            stderr="",
                        )
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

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
                "target_image_ref": ref23,
                "gateway_url": "https://api.juxichongdian.cn",
                "api_domain": "api.juxichongdian.cn",
                "tenant_id": "1990990768688599040",
            },
        )
        done = wizard_worker.execute_environment_upgrade_job(
            repo,
            "41",
            job,
            request=_req,
            pinned_factory=lambda *_a, **_kw: _Host(),
            public_smoke_fn=lambda *_a: {"passed": True, "checks": []},
        )
        return done, copied, state_store["jiejia"]

    # Case A: 客户机已有 aiops-tool-ingress.conf -> 自动渲染目标修订并投递
    done_present, copied_present, state_present = _run_case(v22_tool_conf)
    assert done_present["passed"] is True
    assert done_present["nginx_changed"] is True
    assert done_present["result"]["tool_nginx_changed"] is True
    staged_key = "/var/backups/aiops-upgrade-stage-jiejia/aiops-tool-ingress.conf"
    assert staged_key in copied_present
    staged_conf = copied_present[staged_key]
    assert "/v1/internal/remote-tools/execute" in staged_conf
    assert "cpms_order_settlement" not in staged_conf
    assert "chOrderInfo/settlement/[A-Za-z0-9_-]{1,80}" not in staged_conf
    assert 'if ($realip_remote_addr !~ "^(47[.]110[.]1[.]1|120[.]26[.]2[.]2)$")' in staged_conf
    assert "http://127.0.0.1:8790" in staged_conf
    assert state_present["tool_ingress_present"] is True
    assert state_present["current_tool_ingress_sha256"] == v23_expected_sha

    # Case B: 客户机原本无 aiops-tool-ingress.conf -> 跳过投递，不新增暴露面
    done_absent, copied_absent, state_absent = _run_case("")
    assert done_absent["passed"] is True
    assert done_absent["result"]["tool_nginx_changed"] is False
    assert not any(k.endswith("aiops-tool-ingress.conf") for k in copied_absent)
    assert state_absent["tool_ingress_present"] is False
    assert state_absent["current_tool_ingress_sha256"] == ""


def test_render_control_plane_systemd_unit_contract(tmp_path: Path) -> None:
    """控制面 41 容器单元须锁死只读边界、默认 control-plane 并允许 gateway.env 回退 compat。"""
    unit = container_registry.render_control_plane_systemd_unit()
    assert "Description=AI-Ops control-plane gateway 41 (OCI container)" in unit
    assert "EnvironmentFile=/opt/aiops-41/container.env" in unit
    assert "EnvironmentFile=/etc/aiops-41/gateway.env" not in unit
    assert "ExecStartPre=-/usr/bin/docker rm -f aiops-gateway-41" in unit
    assert "ExecStart=/usr/bin/docker run --rm --name aiops-gateway-41" in unit
    assert "--network host" in unit
    assert "--user ${RUN_UID}:${RUN_GID}" in unit
    assert "--read-only" in unit
    assert "--tmpfs /tmp:rw,noexec,nosuid,size=64m" in unit
    assert "--security-opt no-new-privileges:true" in unit
    assert "--cap-drop ALL" in unit
    assert "--env-file /opt/aiops-41/container.env --env-file /etc/aiops-41/gateway.env" in unit
    assert "-v /etc/aiops-41:/etc/aiops-41:ro" in unit
    assert "-v /etc/aiops-41/container.passwd:/etc/passwd:ro" in unit
    assert "-v /var/lib/aiops-41:/var/lib/aiops-41:rw" in unit
    assert "-e AIOPS_GATEWAY_DATABASE_FILE=/var/lib/aiops-41/gateway/gateway.db" in unit
    assert "-e AIOPS_GATEWAY_SERVER_CONFIG_FILE=/etc/aiops-41/production.env" in unit
    assert "-e AIOPS_GATEWAY_ENVIRONMENT=41" in unit
    assert "-e AIOPS_GATEWAY_ROLE=" not in unit
    assert "${IMAGE_REF} serve" in unit
    assert ":latest" not in unit
    assert "run-container.sh" not in unit

    ctr_env = container_registry.render_control_plane_container_env(
        "41",
        "qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@sha256:" + "ab" * 32,
        8788,
        998,
        996,
    )
    assert "AIOPS_GATEWAY_ROLE=control-plane\n" in ctr_env
    deploy_script = (REPO_ROOT / "deploy/deploy-41.sh").read_text(encoding="utf-8")
    assert '("AIOPS_GATEWAY_ROLE", "control-plane")' in deploy_script

    # 验证按 Docker `--env-file` 顺序合并时：默认落在 control-plane，而 gateway.env 写入 compat 可覆盖生效
    from dotenv import dotenv_values

    c_file = tmp_path / "container.env"
    g_default = tmp_path / "gateway-default.env"
    g_compat = tmp_path / "gateway-compat.env"
    c_file.write_text(ctr_env, encoding="utf-8")
    g_default.write_text("AIOPS_GATEWAY_ENVIRONMENT=41\n", encoding="utf-8")
    g_compat.write_text("AIOPS_GATEWAY_ENVIRONMENT=41\nAIOPS_GATEWAY_ROLE=compat\n", encoding="utf-8")
    merged_default = {**dotenv_values(c_file), **dotenv_values(g_default)}
    merged_compat = {**dotenv_values(c_file), **dotenv_values(g_compat)}
    assert merged_default["AIOPS_GATEWAY_ROLE"] == "control-plane"
    assert merged_compat["AIOPS_GATEWAY_ROLE"] == "compat"

    passwd_txt = container_registry.render_control_plane_passwd(998, 996)
    assert "aiops41:x:998:996:AI-Ops Control Plane:/var/lib/aiops-41:/usr/sbin/nologin\n" in passwd_txt
    assert "root:x:0:0:" in passwd_txt
    assert "nobody:x:65534:65534:" in passwd_txt
    with pytest.raises(container_registry.ContainerRegistryRefused):
        container_registry.render_control_plane_passwd(0, 996)
    with pytest.raises(container_registry.ContainerRegistryRefused):
        container_registry.render_control_plane_passwd(True, 996)

    for bad_env in ("", "../41", "41;rm -rf /", "UPPER_BAD"):
        with pytest.raises(container_registry.ContainerRegistryRefused):
            container_registry.render_control_plane_systemd_unit(bad_env)


def _insert_agent_run(conn: sqlite3.Connection, run_id: str, state: str) -> None:
    conn.execute(
        "INSERT INTO agent_runs ("
        "run_id, scope_fingerprint, scope_json, order_no, operation, environment, "
        "app_id, agent_id, expected_node_id, state, gateway_version, created_at, expires_at"
        ") VALUES (?, 'fp', '{}', 'ORD1', 'diagnose', 'jiejia', 'app1', 'agt1', 'node1', ?, '1.43.22', "
        "'2026-11-29T00:00:00Z', '2026-11-29T01:00:00Z')",
        (run_id, state),
    )


def _insert_async_job(conn: sqlite3.Connection, diagnosis_id: str, status: str) -> None:
    conn.execute(
        "INSERT INTO async_jobs ("
        "diagnosis_id, scope_fingerprint, order_no, question, status, created_at, updated_at, deadline_at"
        ") VALUES (?, 'fp', 'ORD1', 'test', ?, '2026-11-29T00:00:00Z', '2026-11-29T00:00:00Z', "
        "'2026-11-29T01:00:00Z')",
        (diagnosis_id, status),
    )


@pytest.mark.parametrize("invalid_path", ["directory", "dangling_symlink", "invalid_sqlite"])
def test_host_release_agent_drain_refuses_existing_invalid_database_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, invalid_path: str
) -> None:
    agent = _load_host_agent()
    env = "test"
    api_domain = "test.example.test"
    monkeypatch.setattr(agent, "VAR_BASE", tmp_path / "var")
    monkeypatch.setattr(agent, "NGINX_VHOST_EXT_BASE", tmp_path / "nginx")
    monkeypatch.setattr(agent, "_nginx_bin", lambda: "test-nginx")
    monkeypatch.setattr(agent, "OPT_BASE", tmp_path / "opt")
    monkeypatch.setattr(agent, "ETC_BASE", tmp_path / "etc")
    monkeypatch.setattr(agent, "SYSTEMD_DIR", tmp_path / "systemd")
    db_path = agent._var_root(env) / "gateway" / "gateway.db"
    db_path.parent.mkdir(parents=True)
    if invalid_path == "directory":
        db_path.mkdir()
    elif invalid_path == "dangling_symlink":
        db_path.symlink_to(tmp_path / "missing.db")
    else:
        db_path.write_bytes(b"not a SQLite database")

    stage = tmp_path / "stage"
    stage.mkdir()
    backup = tmp_path / "backup"
    backup.mkdir()
    name = "aiops-user-ingress.conf"
    ingress = agent.NGINX_VHOST_EXT_BASE / api_domain / name
    ingress.parent.mkdir(parents=True)
    ingress.write_bytes(b"candidate ingress\n")
    (backup / name).write_bytes(b"previous ingress\n")
    commands: list[list[str]] = []
    monkeypatch.setattr(
        agent.subprocess,
        "run",
        lambda cmd, *_a, **_k: commands.append(list(cmd)) or SimpleNamespace(returncode=0),
    )

    with pytest.raises(RuntimeError, match="^IN_FLIGHT_DRAIN_FAILED:"):
        agent.cmd_switch(
            {
                "env": env,
                "port": 8788,
                "stage_dir": str(stage),
                "bak_dir": str(backup),
                "api_domain": api_domain,
                "target_ver": "test",
                "target_rev": "test",
                "target_tag": "test",
                "image_ref": "test",
                "image_digest": "test",
                "run_uid": 1,
                "run_gid": 1,
                "nginx_changed": True,
                "drain_timeout_sec": 0,
            }
        )

    assert ingress.read_bytes() == b"previous ingress\n"
    assert not stage.exists()
    assert commands == [["test-nginx", "-t"], ["test-nginx", "-s", "reload"]]
    assert not (db_path.parent / "gateway.db-wal").exists()
    assert not (db_path.parent / "gateway.db-shm").exists()


def test_host_release_agent_in_flight_drain_guard_and_force_drain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """在飞排空守卫：真实 gateway_schema 建库验证 0 活跃放行、短时排空、超时保旧容器与 force_drain。"""
    agent = _load_host_agent()
    opt_base = tmp_path / "opt"
    etc_base = tmp_path / "etc"
    var_base = tmp_path / "var/lib"
    systemd_dir = tmp_path / "systemd"
    nginx_ext = tmp_path / "nginx_ext"
    monkeypatch.setattr(agent, "OPT_BASE", opt_base)
    monkeypatch.setattr(agent, "ETC_BASE", etc_base)
    monkeypatch.setattr(agent, "VAR_BASE", var_base)
    monkeypatch.setattr(agent, "SYSTEMD_DIR", systemd_dir)
    monkeypatch.setattr(agent, "NGINX_VHOST_EXT_BASE", nginx_ext)

    env = "jiejia"
    api_domain = "api.juxichongdian.cn"
    opt_root = opt_base / f"aiops-access-{env}"
    etc_root = etc_base / f"aiops-access-{env}"
    gw_dir = var_base / f"aiops-access-{env}" / "gateway"
    ext_dir = nginx_ext / api_domain
    for d in (opt_root, etc_root, gw_dir, systemd_dir, ext_dir):
        d.mkdir(parents=True)

    db_path = gw_dir / "gateway.db"

    # 1. 库文件不存在与空库缺表时安全返回 0 且绝不创建库/WAL/SHM
    zero_counts = {
        "agent_runs": 0,
        "async_jobs": 0,
        "assistant_questions": 0,
        "health_report_jobs": 0,
        "total": 0,
    }
    assert agent._count_in_flight_jobs(db_path) == zero_counts
    assert not db_path.exists()

    empty_db = tmp_path / "empty.db"
    sqlite3.connect(empty_db).close()
    assert agent._count_in_flight_jobs(empty_db) == zero_counts

    # 2. 按真实 gateway_schema.ensure() 建库：agent_runs 用 state 列，其余 3 表用 status 列
    gateway_schema.ensure(db_path)
    init_conn = sqlite3.connect(db_path)
    try:
        _insert_agent_run(init_conn, "run_done", "completed")
        _insert_async_job(init_conn, "diag_done", "completed")
        init_conn.commit()
    finally:
        init_conn.close()
    # 空闲已 checkpoint 时只读探测必须返回 0 且不产生 WAL/SHM 侧文件
    assert sorted(p.name for p in gw_dir.iterdir()) == ["gateway.db"]
    assert agent._count_in_flight_jobs(db_path) == zero_counts
    assert sorted(p.name for p in gw_dir.iterdir()) == ["gateway.db"]

    # 3. 写入真实在飞记录（含活跃写连接未 checkpoint WAL）：核对全部 4 张重启敏感表
    live_writer = sqlite3.connect(db_path)
    try:
        _insert_agent_run(live_writer, "run_issued", "issued")
        _insert_agent_run(live_writer, "run_active", "running")
        _insert_async_job(live_writer, "diag_queued", "queued")
        _insert_async_job(live_writer, "diag_active", "running")
        live_writer.commit()
        assert agent._count_in_flight_jobs(db_path) == {
            "agent_runs": 2,
            "async_jobs": 2,
            "assistant_questions": 0,
            "health_report_jobs": 0,
            "total": 4,
        }
    finally:
        live_writer.close()

    # 准备客户机宿主机状态夹具
    old_digest = "sha256:" + "11" * 32
    old_ref = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{old_digest}"
    new_digest = "sha256:" + "22" * 32
    new_ref = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{new_digest}"
    old_unit = "[Unit]\nDescription=old-unit\n"
    old_ctr_env = agent._render_container_env(env, old_ref, 8788, 996, 986)
    old_inst = {
        "runtime_mode": "docker",
        "version": "1.43.22+aaaaaaaaaaaa",
        "revision": "a" * 40,
        "image_ref": old_ref,
        "image_digest": old_digest,
        "port": 8788,
    }
    (opt_root / "container.env").write_text(old_ctr_env, encoding="utf-8")
    (systemd_dir / f"aiops-access-{env}.service").write_text(old_unit, encoding="utf-8")
    (opt_root / "installed.json").write_text(json.dumps(old_inst), encoding="utf-8")

    # 模拟 cmd_sync_nginx 已更新 Nginx 文件并留存备份
    user_conf_v1 = "location = /v1/faq/catalog { return 200; }\n"
    user_conf_v2 = "location = /v1/faq/catalog { return 200; }\nlocation = /v1/new { return 200; }\n"
    (ext_dir / "aiops-user-ingress.conf").write_text(user_conf_v2, encoding="utf-8")
    bak_timeout = tmp_path / "bak_timeout"
    bak_timeout.mkdir()
    (bak_timeout / "aiops-user-ingress.conf").write_text(user_conf_v1, encoding="utf-8")
    stage_timeout = tmp_path / "stage_timeout"
    stage_timeout.mkdir()
    (stage_timeout / f"aiops-access-{env}.service").write_text(
        container_registry.render_container_systemd_unit(env), encoding="utf-8"
    )

    recorded_cmds: list[list[str]] = []
    monkeypatch.setattr(
        agent.subprocess,
        "run",
        lambda cmd, *_a, **_k: recorded_cmds.append(list(cmd)) or SimpleNamespace(returncode=0),
    )
    monkeypatch.setattr(
        agent, "_poll_health", lambda *_a, **_k: {"ok": True, "version": "1.43.23+bbbbbbbbbbbb"}
    )

    # 4. 超时仍有活跃任务 -> 抛 IN_FLIGHT_JOBS_ACTIVE，不重启旧容器，恢复并 reload Nginx 备份且清理 stage
    with pytest.raises(
        RuntimeError,
        match=r"^IN_FLIGHT_JOBS_ACTIVE:agent_runs=2,async_jobs=2,assistant_questions=0,health_report_jobs=0$",
    ):
        agent.cmd_switch(
            {
                "env": env,
                "port": 8788,
                "stage_dir": str(stage_timeout),
                "bak_dir": str(bak_timeout),
                "api_domain": api_domain,
                "target_ver": "1.43.23+bbbbbbbbbbbb",
                "target_rev": "b" * 40,
                "target_tag": "v1.43.23",
                "image_ref": new_ref,
                "image_digest": new_digest,
                "old_image_ref": old_ref,
                "run_uid": 996,
                "run_gid": 986,
                "nginx_changed": True,
                "pre_hashes": {},
                "drain_timeout_sec": 0.03,
                "drain_poll_interval": 0.01,
            }
        )
    assert not any(cmd[0] == "systemctl" for cmd in recorded_cmds)
    assert any(cmd[-2:] == ["-s", "reload"] for cmd in recorded_cmds)
    assert (opt_root / "container.env").read_text(encoding="utf-8") == old_ctr_env
    assert (systemd_dir / f"aiops-access-{env}.service").read_text(encoding="utf-8") == old_unit
    assert json.loads((opt_root / "installed.json").read_text(encoding="utf-8"))["image_ref"] == old_ref
    assert (ext_dir / "aiops-user-ingress.conf").read_text(encoding="utf-8") == user_conf_v1
    assert not stage_timeout.exists()

    # 5. 短时排空后放行：后台线程在 ~40ms 后将活跃任务标记为 completed
    def _finish_jobs_soon() -> None:
        time.sleep(0.04)
        c = sqlite3.connect(db_path)
        try:
            c.execute("UPDATE agent_runs SET state = 'completed' WHERE state IN ('issued', 'running')")
            c.execute("UPDATE async_jobs SET status = 'completed' WHERE status IN ('queued', 'running')")
            c.commit()
        finally:
            c.close()

    finisher = threading.Thread(target=_finish_jobs_soon, daemon=True)
    finisher.start()
    drained = agent._wait_for_drain(db_path, timeout_sec=2.0, poll_interval=0.01)
    finisher.join(timeout=2.0)
    assert drained == zero_counts

    # 6. 0 活跃时正常放行切换
    stage_ok = tmp_path / "stage_ok"
    stage_ok.mkdir()
    (stage_ok / f"aiops-access-{env}.service").write_text(
        container_registry.render_container_systemd_unit(env), encoding="utf-8"
    )
    ok_res = agent.cmd_switch(
        {
            "env": env,
            "port": 8788,
            "stage_dir": str(stage_ok),
            "bak_dir": str(tmp_path / "bak_ok"),
            "api_domain": "",
            "target_ver": "1.43.23+bbbbbbbbbbbb",
            "target_rev": "b" * 40,
            "target_tag": "v1.43.23",
            "image_ref": new_ref,
            "image_digest": new_digest,
            "old_image_ref": old_ref,
            "run_uid": 996,
            "run_gid": 986,
            "nginx_changed": False,
            "pre_hashes": {},
            "drain_timeout_sec": 1.0,
            "drain_poll_interval": 0.01,
        }
    )
    assert ok_res["ok"] is True
    assert any(cmd == ["systemctl", "restart", f"aiops-access-{env}.service"] for cmd in recorded_cmds)
    assert new_ref in (opt_root / "container.env").read_text(encoding="utf-8")

    # 7. 存在活跃任务但 force_drain=True -> 直接跳过排空并放行切换
    force_conn = sqlite3.connect(db_path)
    try:
        _insert_agent_run(force_conn, "run_force_active", "running")
        force_conn.commit()
    finally:
        force_conn.close()
    assert agent._count_in_flight_jobs(db_path)["total"] == 1

    recorded_cmds.clear()
    stage_force = tmp_path / "stage_force"
    stage_force.mkdir()
    (stage_force / f"aiops-access-{env}.service").write_text(
        container_registry.render_container_systemd_unit(env), encoding="utf-8"
    )
    force_digest = "sha256:" + "33" * 32
    force_ref = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{force_digest}"
    monkeypatch.setattr(
        agent, "_poll_health", lambda *_a, **_k: {"ok": True, "version": "1.43.24+cccccccccccc"}
    )
    force_res = agent.cmd_switch(
        {
            "env": env,
            "port": 8788,
            "stage_dir": str(stage_force),
            "bak_dir": str(tmp_path / "bak_force"),
            "api_domain": "",
            "target_ver": "1.43.24+cccccccccccc",
            "target_rev": "c" * 40,
            "target_tag": "v1.43.24",
            "image_ref": force_ref,
            "image_digest": force_digest,
            "old_image_ref": new_ref,
            "run_uid": 996,
            "run_gid": 986,
            "nginx_changed": False,
            "pre_hashes": {},
            "force_drain": True,
            "drain_timeout_sec": 0.01,
            "drain_poll_interval": 0.01,
        }
    )
    assert force_res["ok"] is True
    assert any(cmd == ["systemctl", "restart", f"aiops-access-{env}.service"] for cmd in recorded_cmds)
    assert force_ref in (opt_root / "container.env").read_text(encoding="utf-8")


def test_execute_environment_upgrade_forwards_force_drain_and_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """release_worker 必须将 force_drain 与 drain_timeout_sec 准确透传给 host_release_agent switch。"""
    reg_path, assets_dir = _setup_registry(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    (repo / "ops/nginx").mkdir(parents=True)
    (repo / "ops/nginx/environment-user-ingress.conf").write_text("# （环境 __ENV__）\n", encoding="utf-8")
    (repo / "ops/nginx/environment-user-ingress-proxy.inc").write_text(
        "proxy_pass http://127.0.0.1:8788;\n", encoding="utf-8"
    )
    (repo / "ops/nginx/environment-user-ingress-routes.txt").write_text(
        "GET /v1/faq/catalog\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "v23"], cwd=repo, check=True)
    rev23 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    subprocess.run(["git", "tag", "-a", "v1.43.23", "-m", "v1.43.23", rev23], cwd=repo, check=True)
    subprocess.run(["git", "update-ref", "refs/remotes/origin/main", rev23], cwd=repo, check=True)

    digest23 = "sha256:" + "f3" * 32
    ref23 = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{digest23}"
    catalog = release_governance.collect_git_annotated_releases(
        repo,
        image_entries={
            rev23: {
                "schema": "aiops-gateway-image/1",
                "tag": "v1.43.23",
                "revision": rev23,
                "image_ref": ref23,
                "image_digest": digest23,
                "image_tag": "v1.43.23",
            }
        },
    )
    release_governance.save_release_catalog(assets_dir, catalog)
    monkeypatch.setattr(
        release_worker.container_registry, "discover_release_images_from_github", lambda *_a, **_kw: {}
    )
    monkeypatch.setattr(release_worker, "_read_registry_config_from_central", lambda *_a, **_kw: None)

    captured_switch_payloads: list[dict] = []

    class _CapturingHost:
        def copy_file(self, _local: Path, _remote: str) -> None:
            return None

        def run_cmd(
            self, cmd: str, *, input_data: bytes | str | None = None, timeout_sec: int = 120
        ) -> subprocess.CompletedProcess[str]:
            if cmd.startswith("python3 - "):
                parts = shlex.split(cmd)
                subcmd = parts[2]
                payload = json.loads(parts[3])
                if subcmd == "probe":
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps(
                            {
                                "port": 8788,
                                "runtime_mode": "docker",
                                "docker_available": True,
                                "current_image_ref": ref23,
                                "current_image_digest": digest23,
                                "current_release_name": digest23[:19],
                                "installed_version": f"1.43.23+{rev23[:12]}",
                                "installed_revision": rev23,
                                "python_minor": "3.12",
                                "health": {
                                    "ok": True,
                                    "version": f"1.43.23+{rev23[:12]}",
                                    "business_mutations": "disabled",
                                },
                                "user_conf": "",
                                "tool_conf": "",
                                "proxy_inc": "",
                                "previous_release": None,
                            }
                        ),
                        stderr="",
                    )
                if subcmd == "pull-verify":
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps(
                            {"pre_hashes": {}, "old_image_ref": ref23, "run_uid": 996, "run_gid": 986}
                        ),
                        stderr="",
                    )
                if subcmd == "sync-nginx":
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout=json.dumps({"nginx_changed": False, "tool_nginx_changed": False}),
                        stderr="",
                    )
                if subcmd == "switch":
                    captured_switch_payloads.append({"payload": payload, "timeout_sec": timeout_sec})
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout=json.dumps({"ok": True, "untouched_config_verified": True}), stderr=""
                    )
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    def _req(payload: dict) -> dict:
        op = payload.get("wizard_job")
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
        return {"ok": True}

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
            "target_image_ref": ref23,
            "gateway_url": "https://api.juxichongdian.cn",
            "api_domain": "api.juxichongdian.cn",
            "tenant_id": "1990990768688599040",
            "force_drain": True,
            "drain_timeout_sec": 120,
        },
    )
    done = release_worker.execute_environment_upgrade_job(
        repo,
        "41",
        job,
        request=_req,
        pinned_factory=lambda *_a, **_kw: _CapturingHost(),
        read_central_fn=lambda *_a, **_kw: b"",
        public_smoke_fn=lambda *_a: {"passed": True, "checks": []},
    )
    assert done["passed"] is True
    assert len(captured_switch_payloads) == 1
    assert captured_switch_payloads[0]["payload"]["force_drain"] is True
    assert captured_switch_payloads[0]["payload"]["drain_timeout_sec"] == 120


def test_host_release_agent_drain_covers_assistant_questions_health_jobs_and_sqlite_locks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """排空覆盖 assistant_questions 与 health_report_jobs，且 SQLite 锁竞争必须重试/超时拒切。"""
    import sqlite3

    from aiops_diagnostics.gateway import gateway_schema
    from aiops_diagnostics.onboarding import host_release_agent as agent

    opt_base = tmp_path / "opt"
    etc_base = tmp_path / "etc"
    var_base = tmp_path / "var"
    systemd_dir = tmp_path / "systemd"
    nginx_ext = tmp_path / "nginx_ext"
    monkeypatch.setattr(agent, "OPT_BASE", opt_base)
    monkeypatch.setattr(agent, "ETC_BASE", etc_base)
    monkeypatch.setattr(agent, "VAR_BASE", var_base)
    monkeypatch.setattr(agent, "SYSTEMD_DIR", systemd_dir)
    monkeypatch.setattr(agent, "NGINX_VHOST_EXT_BASE", nginx_ext)

    env = "jiejia"
    opt_root = opt_base / f"aiops-access-{env}"
    gw_dir = var_base / f"aiops-access-{env}" / "gateway"
    for d in (opt_root, etc_base / f"aiops-access-{env}", gw_dir, systemd_dir):
        d.mkdir(parents=True)
    db_path = gw_dir / "gateway.db"
    gateway_schema.ensure(db_path)

    # 1. 仅存在活跃 assistant_questions -> 必须阻断切换
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO assistant_questions (
                qa_id, scope_fingerprint, question, status,
                created_at, updated_at, deadline_at
            ) VALUES ('qa-1', 'fp', 'q', 'running',
                      '2026-11-29T00:00:00Z', '2026-11-29T00:00:00Z', '2026-11-29T01:00:00Z')
            """
        )
        conn.commit()
    assert agent._count_in_flight_jobs(db_path) == {
        "agent_runs": 0,
        "async_jobs": 0,
        "assistant_questions": 1,
        "health_report_jobs": 0,
        "total": 1,
    }

    # 2. 结清 assistant_questions 后仅存在活跃 health_report_jobs -> 同样阻断切换
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE assistant_questions SET status = 'completed'")
        conn.execute(
            """
            INSERT INTO health_report_jobs (
                job_id, scope_fingerprint, order_no, rule_version, status,
                created_at, updated_at, deadline_at
            ) VALUES ('hr-1', 'fp', 'ORD-1', 'v1', 'queued',
                      '2026-11-29T00:00:00Z', '2026-11-29T00:00:00Z', '2026-11-29T01:00:00Z')
            """
        )
        conn.commit()
    assert agent._count_in_flight_jobs(db_path) == {
        "agent_runs": 0,
        "async_jobs": 0,
        "assistant_questions": 0,
        "health_report_jobs": 1,
        "total": 1,
    }

    recorded_cmds: list[list[str]] = []
    monkeypatch.setattr(
        agent.subprocess,
        "run",
        lambda cmd, *_a, **_k: recorded_cmds.append(list(cmd)) or SimpleNamespace(returncode=0),
    )
    stage_hr = tmp_path / "stage_hr"
    stage_hr.mkdir()
    new_digest = "sha256:" + "44" * 32
    new_ref = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{new_digest}"
    with pytest.raises(
        RuntimeError,
        match=r"^IN_FLIGHT_JOBS_ACTIVE:agent_runs=0,async_jobs=0,assistant_questions=0,health_report_jobs=1$",
    ):
        agent.cmd_switch(
            {
                "env": env,
                "port": 8788,
                "stage_dir": str(stage_hr),
                "bak_dir": str(tmp_path / "bak_hr"),
                "api_domain": "",
                "target_ver": "1.43.25+dddddddddddd",
                "target_rev": "d" * 40,
                "target_tag": "v1.43.25",
                "image_ref": new_ref,
                "image_digest": new_digest,
                "run_uid": 996,
                "run_gid": 986,
                "nginx_changed": False,
                "pre_hashes": {},
                "drain_timeout_sec": 0.02,
                "drain_poll_interval": 0.01,
            }
        )
    assert recorded_cmds == []
    assert not stage_hr.exists()

    # 3. 结清所有作业，模拟 SQLite 瞬时锁后释放 -> 窗口内重试成功
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE health_report_jobs SET status = 'completed'")
        conn.commit()
    real_count = agent._count_in_flight_jobs
    attempts = {"n": 0}

    def _transient_lock(path: Path) -> dict[str, int]:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise sqlite3.OperationalError("database is locked")
        return real_count(path)

    monkeypatch.setattr(agent, "_count_in_flight_jobs", _transient_lock)
    res_retry = agent._wait_for_drain(db_path, timeout_sec=1.0, poll_interval=0.01)
    assert res_retry["total"] == 0
    assert attempts["n"] == 3

    # 4. 持续锁超时 -> 绝不静默归零，抛 IN_FLIGHT_JOBS_ACTIVE:db_locked=1 且零 systemctl restart
    monkeypatch.setattr(
        agent,
        "_count_in_flight_jobs",
        lambda _p: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked")),
    )
    stage_lock = tmp_path / "stage_lock"
    stage_lock.mkdir()
    with pytest.raises(RuntimeError, match=r"^IN_FLIGHT_JOBS_ACTIVE:db_locked=1$"):
        agent.cmd_switch(
            {
                "env": env,
                "port": 8788,
                "stage_dir": str(stage_lock),
                "bak_dir": str(tmp_path / "bak_lock"),
                "api_domain": "",
                "target_ver": "1.43.25+dddddddddddd",
                "target_rev": "d" * 40,
                "target_tag": "v1.43.25",
                "image_ref": new_ref,
                "image_digest": new_digest,
                "run_uid": 996,
                "run_gid": 986,
                "nginx_changed": False,
                "pre_hashes": {},
                "drain_timeout_sec": 0.03,
                "drain_poll_interval": 0.01,
            }
        )
    assert recorded_cmds == []
    assert not stage_lock.exists()

    # 5. Gateway OCI Dockerfile 必须内置 openssh-client 支撑 41 进程内 SSH 与客户机隧道
    dockerfile_text = (REPO_ROOT / "ops/environments/gateway/Dockerfile").read_text(encoding="utf-8")
    assert "fonts-wqy-zenhei" in next(
        line for line in dockerfile_text.splitlines() if "apt-get install" in line
    )
    assert "openssh-client" in dockerfile_text


def test_host_release_agent_rollback_restores_pre_upgrade_unit_when_nginx_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """从无角色旧单元升级至 customer-edge 且 nginx 未变时，cmd_rollback 须还原旧单元并重载。"""
    agent = _load_host_agent()
    env = "jiejia"
    opt_root = tmp_path / "opt" / f"aiops-access-{env}"
    etc_root = tmp_path / "etc" / f"aiops-access-{env}"
    var_root = tmp_path / "var" / f"aiops-access-{env}"
    unit_file = tmp_path / "systemd" / f"aiops-access-{env}.service"
    for directory in (opt_root, etc_root, var_root / "gateway", unit_file.parent):
        directory.mkdir(parents=True, exist_ok=True)

    old_digest = "sha256:" + "11" * 32
    new_digest = "sha256:" + "22" * 32
    old_ref = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{old_digest}"
    new_ref = f"qushi-registry.cn-hangzhou.cr.aliyuncs.com/release/aiops-gateway@{new_digest}"
    old_unit = container_registry.render_container_systemd_unit(env).replace(
        " -e AIOPS_GATEWAY_ROLE=customer-edge", ""
    )
    new_unit = container_registry.render_container_systemd_unit(env)
    assert "AIOPS_GATEWAY_ROLE=customer-edge" not in old_unit
    assert "AIOPS_GATEWAY_ROLE=customer-edge" in new_unit
    unit_file.write_text(old_unit, encoding="utf-8")
    (opt_root / "container.env").write_text(
        container_registry.render_container_env(env, old_ref, 8788, 996, 986), encoding="utf-8"
    )
    (opt_root / "installed.json").write_text(
        json.dumps(
            {
                "runtime_mode": "docker",
                "version": "1.45.0+aaaaaaaaaaaa",
                "revision": "a" * 40,
                "image_ref": old_ref,
                "image_digest": old_digest,
                "port": 8788,
            }
        ),
        encoding="utf-8",
    )

    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / f"aiops-access-{env}.service").write_text(new_unit, encoding="utf-8")
    bak_dir = tmp_path / "bak"

    monkeypatch.setattr(agent, "_opt_root", lambda _e: opt_root)
    monkeypatch.setattr(agent, "_etc_root", lambda _e: etc_root)
    monkeypatch.setattr(agent, "_var_root", lambda _e: var_root)
    monkeypatch.setattr(agent, "_systemd_unit", lambda _e: unit_file)
    monkeypatch.setattr(agent, "_nginx_bin", lambda: "/usr/sbin/nginx")
    monkeypatch.setattr(agent, "_poll_health", lambda _p, target_ver="": {"ok": True, "version": target_ver})
    monkeypatch.setattr(agent.pwd, "getpwnam", lambda _name: SimpleNamespace(pw_uid=996, pw_gid=986))

    cmds: list[list[str]] = []
    monkeypatch.setattr(
        agent.subprocess,
        "run",
        lambda cmd, *_a, **_k: cmds.append(list(cmd)) or SimpleNamespace(returncode=0),
    )

    sw = agent.cmd_switch(
        {
            "env": env,
            "port": 8788,
            "stage_dir": str(stage),
            "bak_dir": str(bak_dir),
            "api_domain": "",
            "target_ver": "1.46.0+bbbbbbbbbbbb",
            "target_rev": "b" * 40,
            "target_tag": "v1.46.0",
            "image_ref": new_ref,
            "image_digest": new_digest,
            "old_image_ref": old_ref,
            "run_uid": 996,
            "run_gid": 986,
            "nginx_changed": False,
            "pre_hashes": {},
            "force_drain": True,
        }
    )
    assert sw["ok"] is True
    assert unit_file.read_text(encoding="utf-8") == new_unit
    installed = json.loads((opt_root / "installed.json").read_text(encoding="utf-8"))
    assert installed["previous_release"]["nginx_backup_dir"] == ""
    assert Path(installed["previous_release"]["unit_backup_path"]).is_file()

    cmds.clear()
    rb = agent.cmd_rollback({"env": env, "port": 8788, "api_domain": "", "protected_paths": []})
    assert rb["ok"] is True
    assert rb["unit_restored"] is True
    assert unit_file.read_text(encoding="utf-8") == old_unit
    assert ["systemctl", "daemon-reload"] in cmds
    assert cmds.index(["systemctl", "daemon-reload"]) < cmds.index(
        ["systemctl", "restart", f"aiops-access-{env}.service"]
    )


@pytest.mark.parametrize("missing", ["dir", "tool_file"])
def test_host_release_agent_rollback_refuses_missing_recorded_nginx_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    """备份目录或必选工具入口备份缺失时，须在变更任何文件前拒绝回滚并保留 previous_release。"""
    agent = _load_host_agent()
    env = "demo"
    api_domain = "api.customer.example"
    opt_root = tmp_path / "opt" / f"aiops-access-{env}"
    etc_root = tmp_path / "etc" / f"aiops-access-{env}"
    var_root = tmp_path / "var" / f"aiops-access-{env}"
    ext_dir = tmp_path / "nginx" / api_domain
    unit_file = tmp_path / "systemd" / f"aiops-access-{env}.service"
    for directory in (opt_root, etc_root / "runtime", var_root / "gateway", ext_dir, unit_file.parent):
        directory.mkdir(parents=True, exist_ok=True)

    old_digest = "sha256:" + "11" * 32
    new_digest = "sha256:" + "22" * 32
    old_ref = f"registry.example/release/aiops-gateway@{old_digest}"
    new_ref = f"registry.example/release/aiops-gateway@{new_digest}"
    unit_text = container_registry.render_container_systemd_unit(env)
    unit_file.write_text(unit_text, encoding="utf-8")
    (opt_root / "container.env").write_text(
        container_registry.render_container_env(env, old_ref, 8788, 996, 986), encoding="utf-8"
    )
    (opt_root / "installed.json").write_text(
        json.dumps(
            {
                "runtime_mode": "docker",
                "version": "1.57.1+aaaaaaaaaaaa",
                "revision": "a" * 40,
                "image_ref": old_ref,
                "image_digest": old_digest,
                "port": 8788,
            }
        ),
        encoding="utf-8",
    )
    user_conf = "# user-v1\n"
    proxy_inc = "# proxy-v1\n"
    tool_conf = (
        "location ^~ /v1/internal/ {\n"
        "    location = /v1/internal/remote-tools/execute {\n"
        "        proxy_pass http://127.0.0.1:8788;\n"
        "    }\n"
        "    location ~ ^/v1/internal/ { return 404; }\n"
        "}\n"
    )
    (ext_dir / "aiops-user-ingress.conf").write_text(user_conf, encoding="utf-8")
    (etc_root / "environment-user-ingress-proxy.inc").write_text(proxy_inc, encoding="utf-8")
    (ext_dir / "aiops-tool-ingress.conf").write_text(tool_conf, encoding="utf-8")

    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / f"aiops-access-{env}.service").write_text(unit_text, encoding="utf-8")
    (stage / "aiops-user-ingress.conf").write_text("# user-v2\n", encoding="utf-8")
    (stage / "environment-user-ingress-proxy.inc").write_text("# proxy-v2\n", encoding="utf-8")
    (stage / "aiops-tool-ingress.conf").write_text(tool_conf.replace("8788", "8788 # v2"), encoding="utf-8")
    bak_dir = tmp_path / "bak"

    monkeypatch.setattr(agent, "_opt_root", lambda _e: opt_root)
    monkeypatch.setattr(agent, "_etc_root", lambda _e: etc_root)
    monkeypatch.setattr(agent, "_var_root", lambda _e: var_root)
    monkeypatch.setattr(agent, "_systemd_unit", lambda _e: unit_file)
    monkeypatch.setattr(agent, "NGINX_VHOST_EXT_BASE", tmp_path / "nginx")
    monkeypatch.setattr(agent, "_nginx_bin", lambda: "/usr/sbin/nginx")
    monkeypatch.setattr(agent, "_poll_health", lambda _p, target_ver="": {"ok": True, "version": target_ver})
    monkeypatch.setattr(agent.pwd, "getpwnam", lambda _name: SimpleNamespace(pw_uid=996, pw_gid=986))
    monkeypatch.setattr(
        agent.subprocess,
        "run",
        lambda *_a, **_k: SimpleNamespace(returncode=0, stdout="", stderr=""),
    )

    staged = agent.cmd_sync_nginx(
        {
            "env": env,
            "api_domain": api_domain,
            "stage_dir": str(stage),
            "bak_dir": str(bak_dir),
            "tool_ingress_sha256": "",
        }
    )
    assert staged["nginx_changed"] is True
    sw = agent.cmd_switch(
        {
            "env": env,
            "port": 8788,
            "stage_dir": str(stage),
            "bak_dir": str(bak_dir),
            "api_domain": api_domain,
            "target_ver": "1.58.0+bbbbbbbbbbbb",
            "target_rev": "b" * 40,
            "target_tag": "v1.58.0",
            "image_ref": new_ref,
            "image_digest": new_digest,
            "old_image_ref": old_ref,
            "run_uid": 996,
            "run_gid": 986,
            "nginx_changed": True,
            "pre_hashes": {},
            "force_drain": True,
        }
    )
    assert sw["ok"] is True

    installed_before = (opt_root / "installed.json").read_text(encoding="utf-8")
    container_env_before = (opt_root / "container.env").read_text(encoding="utf-8")
    user_conf_before = (ext_dir / "aiops-user-ingress.conf").read_text(encoding="utf-8")

    if missing == "dir":
        import shutil

        shutil.rmtree(bak_dir)
    else:
        (bak_dir / "aiops-tool-ingress.conf").unlink()

    with pytest.raises(RuntimeError, match="NGINX_BACKUP_MISSING"):
        agent.cmd_rollback({"env": env, "port": 8788, "api_domain": api_domain, "protected_paths": []})

    assert (opt_root / "installed.json").read_text(encoding="utf-8") == installed_before
    assert (opt_root / "container.env").read_text(encoding="utf-8") == container_env_before
    assert (ext_dir / "aiops-user-ingress.conf").read_text(encoding="utf-8") == user_conf_before


def test_host_release_agent_rollback_allows_release_without_tool_ingress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """升级前确无 aiops-tool-ingress.conf（仅备份用户入口片）的发布仍可正常回滚。"""
    agent = _load_host_agent()
    env = "demo"
    api_domain = "api.customer.example"
    opt_root = tmp_path / "opt" / f"aiops-access-{env}"
    etc_root = tmp_path / "etc" / f"aiops-access-{env}"
    var_root = tmp_path / "var" / f"aiops-access-{env}"
    ext_dir = tmp_path / "nginx" / api_domain
    unit_file = tmp_path / "systemd" / f"aiops-access-{env}.service"
    for directory in (opt_root, etc_root / "runtime", var_root / "gateway", ext_dir, unit_file.parent):
        directory.mkdir(parents=True, exist_ok=True)

    old_digest = "sha256:" + "11" * 32
    new_digest = "sha256:" + "22" * 32
    old_ref = f"registry.example/release/aiops-gateway@{old_digest}"
    new_ref = f"registry.example/release/aiops-gateway@{new_digest}"
    unit_text = container_registry.render_container_systemd_unit(env)
    unit_file.write_text(unit_text, encoding="utf-8")
    (opt_root / "container.env").write_text(
        container_registry.render_container_env(env, old_ref, 8788, 996, 986), encoding="utf-8"
    )
    (opt_root / "installed.json").write_text(
        json.dumps(
            {
                "runtime_mode": "docker",
                "version": "1.57.1+aaaaaaaaaaaa",
                "revision": "a" * 40,
                "image_ref": old_ref,
                "image_digest": old_digest,
                "port": 8788,
            }
        ),
        encoding="utf-8",
    )
    (ext_dir / "aiops-user-ingress.conf").write_text("# user-v1\n", encoding="utf-8")
    (etc_root / "environment-user-ingress-proxy.inc").write_text("# proxy-v1\n", encoding="utf-8")

    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / f"aiops-access-{env}.service").write_text(unit_text, encoding="utf-8")
    (stage / "aiops-user-ingress.conf").write_text("# user-v2\n", encoding="utf-8")
    (stage / "environment-user-ingress-proxy.inc").write_text("# proxy-v2\n", encoding="utf-8")
    bak_dir = tmp_path / "bak"

    monkeypatch.setattr(agent, "_opt_root", lambda _e: opt_root)
    monkeypatch.setattr(agent, "_etc_root", lambda _e: etc_root)
    monkeypatch.setattr(agent, "_var_root", lambda _e: var_root)
    monkeypatch.setattr(agent, "_systemd_unit", lambda _e: unit_file)
    monkeypatch.setattr(agent, "NGINX_VHOST_EXT_BASE", tmp_path / "nginx")
    monkeypatch.setattr(agent, "_nginx_bin", lambda: "/usr/sbin/nginx")
    monkeypatch.setattr(agent, "_poll_health", lambda _p, target_ver="": {"ok": True, "version": target_ver})
    monkeypatch.setattr(agent.pwd, "getpwnam", lambda _name: SimpleNamespace(pw_uid=996, pw_gid=986))
    monkeypatch.setattr(
        agent.subprocess,
        "run",
        lambda *_a, **_k: SimpleNamespace(returncode=0, stdout="", stderr=""),
    )

    staged = agent.cmd_sync_nginx(
        {
            "env": env,
            "api_domain": api_domain,
            "stage_dir": str(stage),
            "bak_dir": str(bak_dir),
            "tool_ingress_sha256": "",
        }
    )
    assert staged["nginx_changed"] is True
    assert not (bak_dir / "aiops-tool-ingress.conf").exists()
    sw = agent.cmd_switch(
        {
            "env": env,
            "port": 8788,
            "stage_dir": str(stage),
            "bak_dir": str(bak_dir),
            "api_domain": api_domain,
            "target_ver": "1.58.0+bbbbbbbbbbbb",
            "target_rev": "b" * 40,
            "target_tag": "v1.58.0",
            "image_ref": new_ref,
            "image_digest": new_digest,
            "old_image_ref": old_ref,
            "run_uid": 996,
            "run_gid": 986,
            "nginx_changed": True,
            "pre_hashes": {},
            "force_drain": True,
        }
    )
    assert sw["ok"] is True
    rb = agent.cmd_rollback({"env": env, "port": 8788, "api_domain": api_domain, "protected_paths": []})
    assert rb["ok"] is True
    assert rb["nginx_restored"] is True
    assert (ext_dir / "aiops-user-ingress.conf").read_text(encoding="utf-8") == "# user-v1\n"


def test_host_release_agent_rollback_refuses_legacy_receipt_with_tool_marker_but_no_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """旧版回执无 nginx_backup_files 且仅有 aiops-tool-ingress.conf.applied.sha256 缺原备份时须拒绝。"""
    agent = _load_host_agent()
    env = "demo"
    api_domain = "api.customer.example"
    opt_root = tmp_path / "opt" / f"aiops-access-{env}"
    etc_root = tmp_path / "etc" / f"aiops-access-{env}"
    var_root = tmp_path / "var" / f"aiops-access-{env}"
    ext_dir = tmp_path / "nginx" / api_domain
    bak_dir = tmp_path / "bak"
    for directory in (opt_root, etc_root / "runtime", var_root / "gateway", ext_dir, bak_dir):
        directory.mkdir(parents=True, exist_ok=True)

    old_digest = "sha256:" + "11" * 32
    new_digest = "sha256:" + "22" * 32
    old_ref = f"registry.example/release/aiops-gateway@{old_digest}"
    new_ref = f"registry.example/release/aiops-gateway@{new_digest}"
    (opt_root / "container.env").write_text(
        container_registry.render_container_env(env, new_ref, 8788, 996, 986), encoding="utf-8"
    )
    (opt_root / "installed.json").write_text(
        json.dumps(
            {
                "runtime_mode": "docker",
                "version": "1.58.0+bbbbbbbbbbbb",
                "revision": "b" * 40,
                "image_ref": new_ref,
                "image_digest": new_digest,
                "port": 8788,
                "previous_release": {
                    "runtime_mode": "docker",
                    "version": "1.57.1+aaaaaaaaaaaa",
                    "revision": "a" * 40,
                    "image_ref": old_ref,
                    "image_digest": old_digest,
                    "nginx_backup_dir": str(bak_dir),
                },
            }
        ),
        encoding="utf-8",
    )
    (bak_dir / "aiops-user-ingress.conf").write_text("# user-v1\n", encoding="utf-8")
    (bak_dir / "aiops-tool-ingress.conf.applied.sha256").write_text("a" * 64 + "\n", encoding="utf-8")
    (ext_dir / "aiops-tool-ingress.conf").write_text("# live-tool\n", encoding="utf-8")

    monkeypatch.setattr(agent, "_opt_root", lambda _e: opt_root)
    monkeypatch.setattr(agent, "_etc_root", lambda _e: etc_root)
    monkeypatch.setattr(agent, "_var_root", lambda _e: var_root)
    monkeypatch.setattr(agent, "NGINX_VHOST_EXT_BASE", tmp_path / "nginx")
    monkeypatch.setattr(
        agent.subprocess,
        "run",
        lambda *_a, **_k: SimpleNamespace(returncode=0, stdout="", stderr=""),
    )

    installed_before = (opt_root / "installed.json").read_text(encoding="utf-8")
    with pytest.raises(RuntimeError, match="NGINX_BACKUP_MISSING"):
        agent.cmd_rollback({"env": env, "port": 8788, "api_domain": api_domain, "protected_paths": []})
    assert (opt_root / "installed.json").read_text(encoding="utf-8") == installed_before
