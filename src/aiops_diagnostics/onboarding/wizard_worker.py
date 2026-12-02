"""V2.1 dev-host 异步基建配套与正式发布真机执行器（ADR-0358）。

由 dev-host 侧 `aiops-admin environment-task-worker` 在轮询空闲时调用，负责完成所有
跨 `36` / `41` / 动态已钉扎客户主机的生产真机编排，并逐子步通过受签内部端点向
41 `wizard_jobs` 回写实时进度：
1. ``infra_provision``：
   - ``allowlist``：同步 36 `/etc/aiops-dify-api/allowed-sources.conf` 与 41 `aiops-execution-ingress.conf`；
   - ``execution_node``：在 41 幂等登记 Snail 应用/节点/智能体/订阅、签发回调证书并拉起
     ``aiops-environment-node@<env>.service``；
   - ``cold_install_and_onboard``：按不可变摘要解析客户机 Gateway OCI 镜像，
     驱动 41 `prepare_bundle` 准备隔离工作区/双 KB/双应用/runtime 包，并经钉扎指纹的纯密钥 SSH
     冷装 ``aiops-access-<env>.service`` 与注册双端运行态；
   - ``customer_nginx``：在客户机宝塔扩展目录部署双入口片与 ``0600`` 凭据片（``nginx -t`` 回滚守卫）；
   - ``live_probe``：即时验证公网 HTTPS 匿名问答 ``401`` 与客户既有 ``/upms/tenant/list`` ``200``。
2. ``publish_environment``：启用 41 与客户机目录、同步活跃 ``environment.json`` 与重载服务。
"""

from __future__ import annotations

import logging
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aiops_diagnostics.onboarding import public_smoke, release_worker, wizard_host_steps
from aiops_diagnostics.onboarding.wizard_host_steps import (
    WizardWorkerError,
    _dev_host_cp,
    _dev_host_exec,
    _dev_host_read,
)

_step_customer_nginx = wizard_host_steps._step_customer_nginx


class PinnedCustomerHost(wizard_host_steps.PinnedCustomerHost):
    @classmethod
    def from_central(
        cls, central_target: str, environment: str, *, cwd: Path | None = None
    ) -> PinnedCustomerHost:
        return super().from_central(central_target, environment, cwd=cwd, read_fn=_dev_host_read)


def _step_allowlist(
    root: Path,
    central_target: str,
    egress_ip: str,
    *,
    exec_fn: Callable[..., subprocess.CompletedProcess[str]] = _dev_host_exec,
) -> dict[str, Any]:
    return wizard_host_steps._step_allowlist(
        root, central_target, egress_ip, exec_fn=exec_fn, read_fn=_dev_host_read, cp_fn=_dev_host_cp
    )


def _step_execution_node(
    root: Path,
    central_target: str,
    *,
    environment: str,
    api_domain: str,
    exec_fn: Callable[..., subprocess.CompletedProcess[str]] = _dev_host_exec,
) -> dict[str, Any]:
    return wizard_host_steps._step_execution_node(
        root,
        central_target,
        environment=environment,
        api_domain=api_domain,
        exec_fn=exec_fn,
        cp_fn=_dev_host_cp,
    )


def _step_cold_install_and_onboard(
    root: Path,
    central_target: str,
    request: Callable[[dict[str, Any]], dict[str, Any]],
    job_req: dict[str, Any],
    *,
    pinned_host: PinnedCustomerHost,
) -> dict[str, Any]:
    """委托 release_worker 执行 OCI 容器原生冷装（不再构建或跨海传输 24 MiB 离线包）。"""
    return release_worker.run_oci_cold_install_and_onboard(
        root,
        central_target,
        request,
        job_req,
        pinned_host=pinned_host,
        read_central_fn=_dev_host_read,
    )


def _step_live_probe(gateway_url: str, *, caller: public_smoke.HttpCaller | None = None) -> dict[str, Any]:
    http_fn = caller or public_smoke._default_http_caller
    base = gateway_url.strip().rstrip("/")
    anon_code, _ = http_fn(
        "POST",
        f"{base}/v1/assistant/questions",
        {"Content-Type": "application/json"},
        {"question": "live-probe-check"},
    )
    upms_code, _ = http_fn("GET", f"{base}/upms/tenant/list", {"Accept": "application/json"}, None)
    ok = anon_code == 401 and upms_code == 200
    return {
        "ok": ok,
        "anon_assistant_status": anon_code,
        "upms_tenant_list_status": upms_code,
        "reason": "" if ok else "LIVE_PROBE_CONTRACT_MISMATCH",
    }


def execute_infra_provision_job(
    root: Path,
    central_target: str,
    job: dict[str, Any],
    *,
    request: Callable[[dict[str, Any]], dict[str, Any]],
    pinned_factory: Callable[..., PinnedCustomerHost] | None = None,
    live_probe_fn: Callable[[str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """顺序执行 5 项基建配套并逐子步回写进度，任一步失败即止。"""
    job_id = str(job["job_id"])
    req = dict(job.get("request") or {})
    env = str(job["environment"])
    steps = [
        {"step": name, "state": "pending", "reason": ""}
        for name in (
            "allowlist",
            "execution_node",
            "cold_install_and_onboard",
            "customer_nginx",
            "live_probe",
        )
    ]

    def _update(idx: int, step_state: str, reason: str = "", extra: dict[str, Any] | None = None) -> None:
        steps[idx]["state"] = step_state
        steps[idx]["reason"] = reason
        if extra:
            for k, v in extra.items():
                if k not in {"step", "state", "reason"}:
                    steps[idx][k] = v
        request(
            {
                "wizard_job": "progress",
                "job_id": job_id,
                "step": steps[idx]["step"],
                "step_state": step_state,
                "steps": steps,
                **({"result_patch": extra} if extra else {}),
            }
        )

    def _fail_step(
        idx: int,
        reason: str,
        *,
        result: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        _update(idx, "failed", reason, extra)
        return request(
            {
                "wizard_job": "complete",
                "job_id": job_id,
                "passed": False,
                "error_code": reason,
                "failed_step": steps[idx]["step"],
                "steps": steps,
                "result": result_summary if result is None else result,
            }
        )

    def _err_code(exc: Exception, default: str) -> str:
        return (str(exc).strip()[:120] or default) if isinstance(exc, WizardWorkerError) else default

    result_summary: dict[str, Any] = {}
    try:
        pinned_host = (pinned_factory or PinnedCustomerHost.from_central)(central_target, env, cwd=root)
    except Exception as exc:
        return _fail_step(0, _err_code(exc, "ENVIRONMENT_HOST_LOAD_FAILED"))

    _update(0, "running")
    try:
        r0 = _step_allowlist(root, central_target, str(req["egress_ip"]))
    except Exception as exc:
        return _fail_step(0, _err_code(exc, "ALLOWLIST_EXECUTION_ERROR"))
    if not r0.get("ok"):
        return _fail_step(0, str(r0.get("reason") or "ALLOWLIST_FAILED"))
    _update(0, "passed")

    _update(1, "running")
    try:
        r1 = _step_execution_node(root, central_target, environment=env, api_domain=str(req["api_domain"]))
    except Exception as exc:
        return _fail_step(1, _err_code(exc, "EXECUTION_NODE_ERROR"))
    if not r1.get("ok"):
        return _fail_step(1, str(r1.get("reason") or "EXECUTION_NODE_FAILED"))
    _update(1, "passed")

    _update(2, "running")
    try:
        r2 = _step_cold_install_and_onboard(root, central_target, request, req, pinned_host=pinned_host)
    except Exception as exc:
        return _fail_step(2, str(exc) or "COLD_INSTALL_FAILED")
    for k in (
        "consumer_kb_id",
        "operator_kb_id",
        "workspace_id",
        "consumer_app_id",
        "operator_app_id",
        "tenant_id",
        "tenant_name",
    ):
        if r2.get(k):
            result_summary[k] = r2[k]
    _update(2, "passed", extra=result_summary)

    _update(3, "running")
    try:
        r3 = _step_customer_nginx(root, req, pinned_host=pinned_host)
    except Exception as exc:
        return _fail_step(3, _err_code(exc, "CUSTOMER_NGINX_ERROR"))
    if not r3.get("ok"):
        return _fail_step(3, str(r3.get("reason") or "CUSTOMER_NGINX_FAILED"))
    if result_summary.get("workspace_id") and result_summary.get("consumer_kb_id"):
        try:
            conn_res = request(
                {
                    "wizard_job": "connect_consumer_plugin",
                    "environment": env,
                    "api_domain": str(req["api_domain"]),
                    "tenant_id": str(result_summary.get("tenant_id") or req.get("tenant_id") or ""),
                    "workspace_id": str(result_summary["workspace_id"]),
                    "consumer_kb_id": str(result_summary["consumer_kb_id"]),
                }
            )
        except Exception as exc:
            return _fail_step(3, _err_code(exc, "CONSUMER_PLUGIN_CONNECT_FAILED"))
        if not isinstance(conn_res, dict) or not conn_res.get("ok"):
            return _fail_step(3, "CONSUMER_PLUGIN_CONNECT_FAILED")
    _update(3, "passed")

    _update(4, "running")
    try:
        probe = (live_probe_fn or _step_live_probe)(str(req["gateway_url"]))
    except Exception as exc:
        return _fail_step(4, _err_code(exc, "LIVE_PROBE_ERROR"))
    probe_meta = {
        "anon_assistant_status": probe.get("anon_assistant_status"),
        "upms_tenant_list_status": probe.get("upms_tenant_list_status"),
    }
    if not probe.get("ok"):
        return _fail_step(
            4,
            str(probe.get("reason") or "LIVE_PROBE_FAILED"),
            result={**result_summary, **probe_meta},
            extra=probe_meta,
        )
    _update(4, "passed", extra=probe_meta)
    return request(
        {
            "wizard_job": "complete",
            "job_id": job_id,
            "passed": True,
            "steps": steps,
            "result": {**result_summary, **probe_meta},
        }
    )


def execute_publish_environment_job(
    root: Path,
    central_target: str,
    job: dict[str, Any],
    *,
    request: Callable[[dict[str, Any]], dict[str, Any]],
    pinned_factory: Callable[..., PinnedCustomerHost] | None = None,
) -> dict[str, Any]:
    """执行 Step 5 正式发布：启用 41 主目录 + 同步客户机活跃目录并重载验证。"""
    job_id = str(job["job_id"])
    req = dict(job.get("request") or {})
    env = str(job["environment"])
    steps = [
        {"step": "enable_registry", "state": "pending", "reason": ""},
        {"step": "sync_target_runtime", "state": "pending", "reason": ""},
        {"step": "activate_node_route", "state": "pending", "reason": ""},
    ]

    def _update(idx: int, state: str, reason: str = "") -> None:
        steps[idx]["state"] = state
        steps[idx]["reason"] = reason
        request(
            {
                "wizard_job": "progress",
                "job_id": job_id,
                "step": steps[idx]["step"],
                "step_state": state,
                "steps": steps,
            }
        )

    def _fail_publish(idx: int, reason: str) -> dict[str, Any]:
        _update(idx, "failed", reason)
        return request(
            {
                "wizard_job": "complete",
                "job_id": job_id,
                "passed": False,
                "error_code": reason,
                "failed_step": steps[idx]["step"],
                "steps": steps,
            }
        )

    def _pub_err(exc: Exception, default: str) -> str:
        return (str(exc).strip()[:120] or default) if isinstance(exc, WizardWorkerError) else default

    _update(0, "running")
    try:
        activated = request({"wizard_job": "activate_registry", **req})
    except Exception as exc:
        return _fail_publish(0, _pub_err(exc, "ACTIVATE_REGISTRY_ERROR"))
    if not isinstance(activated, dict) or not activated.get("ok"):
        return _fail_publish(0, "ACTIVATE_REGISTRY_FAILED")
    _update(0, "passed")

    _update(1, "running")
    try:
        pinned_host = (pinned_factory or PinnedCustomerHost.from_central)(central_target, env, cwd=root)
        with tempfile.TemporaryDirectory(prefix="aiops-pub-sync-") as tmpdir:
            tmp = Path(tmpdir)
            env_json = tmp / "environment.json"
            env_json.write_bytes(
                _dev_host_read(central_target, str(activated["environment_json_path"]), cwd=root)
            )
            env_json.chmod(0o600)
            pinned_host.copy_file(env_json, f"/tmp/wizard-{env}-active-environment.json")
        local_port = int(req.get("local_port") or 8788)
        target_env_json = f"/etc/aiops-access-{env}/registry/environment.json"
        sync_cmds = [
            "set -euo pipefail",
            f"mv -f /tmp/wizard-{env}-active-environment.json {target_env_json}",
            f"chown aiops-access-{env}:aiops-access-{env} {target_env_json}",
            f"chmod 600 {target_env_json}",
            f"systemctl restart aiops-access-{env}.service",
            f"for _i in $(seq 1 20); do curl -fsS http://127.0.0.1:{local_port}/health "
            "&& break; sleep 1; done",
            f"curl -fsS http://127.0.0.1:{local_port}/health",
        ]
        sync_res = pinned_host.run_cmd("; ".join(sync_cmds), timeout_sec=120)
    except Exception as exc:
        return _fail_publish(1, _pub_err(exc, "TARGET_SYNC_ERROR"))
    if sync_res.returncode != 0:
        return _fail_publish(1, "TARGET_SYNC_FAILED")
    _update(1, "passed")

    _update(2, "running")
    try:
        node_chk = _dev_host_exec(
            central_target,
            f"systemctl is-active --quiet aiops-environment-node@{env}.service",
            timeout_sec=30,
            cwd=root,
        )
    except Exception as exc:
        return _fail_publish(2, _pub_err(exc, "NODE_CHECK_ERROR"))
    if node_chk.returncode != 0:
        return _fail_publish(2, "NODE_NOT_ACTIVE")
    _update(2, "passed")
    return request(
        {
            "wizard_job": "complete",
            "job_id": str(job["job_id"]),
            "passed": True,
            "steps": steps,
            "result": {
                "published": True,
                "tenant_id": req.get("tenant_id", ""),
                "gateway_url": req.get("gateway_url", ""),
                "registry_revision": activated.get("registry_revision"),
            },
        }
    )


def sync_release_catalog_to_central(
    root: Path,
    central_target: str,
    *,
    request: Callable[[dict[str, Any]], dict[str, Any]],
    fetch_tags: bool = True,
) -> list[dict[str, Any]]:
    return release_worker.sync_release_catalog_to_central(
        root, central_target, request=request, fetch_tags=fetch_tags
    )


def execute_release_probe_job(
    root: Path,
    central_target: str,
    job: dict[str, Any],
    *,
    request: Callable[[dict[str, Any]], dict[str, Any]],
    pinned_factory: Callable[..., PinnedCustomerHost] | None = None,
) -> dict[str, Any]:
    return release_worker.execute_release_probe_job(
        root,
        central_target,
        job,
        request=request,
        pinned_factory=pinned_factory or PinnedCustomerHost.from_central,
    )


def execute_environment_upgrade_job(
    root: Path,
    central_target: str,
    job: dict[str, Any],
    *,
    request: Callable[[dict[str, Any]], dict[str, Any]],
    pinned_factory: Callable[..., PinnedCustomerHost] | None = None,
    exec_central_fn: Callable[..., Any] | None = None,
    cp_central_fn: Callable[..., None] | None = None,
    public_smoke_fn: Callable[[str, str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return release_worker.execute_environment_upgrade_job(
        root,
        central_target,
        job,
        request=request,
        pinned_factory=pinned_factory or PinnedCustomerHost.from_central,
        read_central_fn=_dev_host_read,
        exec_central_fn=exec_central_fn or _dev_host_exec,
        cp_central_fn=cp_central_fn or _dev_host_cp,
        public_smoke_fn=public_smoke_fn,
    )


def execute_environment_rollback_job(
    root: Path,
    central_target: str,
    job: dict[str, Any],
    *,
    request: Callable[[dict[str, Any]], dict[str, Any]],
    pinned_factory: Callable[..., PinnedCustomerHost] | None = None,
    public_smoke_fn: Callable[[str, str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return release_worker.execute_environment_rollback_job(
        root,
        central_target,
        job,
        request=request,
        pinned_factory=pinned_factory or PinnedCustomerHost.from_central,
        public_smoke_fn=public_smoke_fn,
    )


def run_pending_wizard_jobs(
    root: str | Path,
    central_target: str,
    *,
    request: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any] | None:
    """优先认领并执行下一条 V2.1/Day-2 异步向导任务；空闲周期再同步版本目录至控制面。"""
    root_path = Path(root)
    claim_resp = request({"wizard_job": "claim"})
    job = claim_resp.get("job") if isinstance(claim_resp, dict) else None
    if not isinstance(job, dict) or not job.get("job_id"):
        try:
            sync_release_catalog_to_central(root_path, central_target, request=request)
        except Exception as exc:  # noqa: BLE001
            logging.getLogger(__name__).warning("release catalog sync skipped: %s", exc)
        return None
    action = str(job.get("action") or "")
    if action == "infra_provision":
        return execute_infra_provision_job(root_path, central_target, job, request=request)
    if action == "publish_environment":
        return execute_publish_environment_job(root_path, central_target, job, request=request)
    if action == "release_probe":
        return execute_release_probe_job(root_path, central_target, job, request=request)
    if action == "environment_upgrade":
        return execute_environment_upgrade_job(root_path, central_target, job, request=request)
    if action == "environment_rollback":
        return execute_environment_rollback_job(root_path, central_target, job, request=request)
    return request(
        {
            "wizard_job": "complete",
            "job_id": str(job["job_id"]),
            "passed": False,
            "error_code": "ENVIRONMENT_WIZARD_ACTION_UNSUPPORTED",
        }
    )
