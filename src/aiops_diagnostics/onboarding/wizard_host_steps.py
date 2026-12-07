"""向导的主机传输、白名单、执行节点与客户机入口安装步骤。"""

from __future__ import annotations

import ipaddress
import json
import os
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

HOST_36_ALLOWLIST = "/etc/aiops-dify-api/allowed-sources.conf"
CENTRAL_EGRESS_SOURCES = ("36.156.159.175", "47.97.160.153")


class WizardWorkerError(RuntimeError):
    """dev-host 异步基建/发布真机执行失败的稳定错误码异常。"""


def _dev_host_read(central_target: str, remote_path: str, *, cwd: Path | None = None) -> bytes:
    proc = subprocess.run(
        ["dev-host", "read", central_target, remote_path],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        timeout=60,
    )
    if proc.returncode != 0:
        raise WizardWorkerError(f"DEV_HOST_READ_FAILED:{remote_path}")
    return proc.stdout


def _dev_host_exec(
    target: str,
    shell_cmd: str,
    *,
    input_text: str | None = None,
    timeout_sec: int = 120,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["dev-host", "exec", target, "--allow-service-exec", "--timeout", str(timeout_sec), "--", shell_cmd],
        cwd=str(cwd) if cwd else None,
        input=input_text,
        text=True,
        capture_output=True,
        timeout=timeout_sec + 15,
    )
    return proc


def _dev_host_cp(
    target: str,
    local_file: Path,
    remote_dest: str,
    *,
    sha256_hex: str | None = None,
    timeout_sec: int = 480,
    cwd: Path | None = None,
) -> None:
    cmd = ["dev-host", "cp", target, str(local_file), "--dest", remote_dest]
    if sha256_hex:
        cmd.extend(["--artifact-sha256", sha256_hex])
    proc = subprocess.run(
        cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=timeout_sec
    )
    if proc.returncode != 0:
        raise WizardWorkerError(f"DEV_HOST_CP_FAILED:{remote_dest}")


class PinnedCustomerHost:
    """使用 41 受管 `customer-hosts.json` + 钉扎私钥在临时 0700 目录中直连动态客户主机。"""

    def __init__(
        self,
        *,
        host_ip: str,
        ssh_port: int,
        ssh_user: str,
        key_pem: str,
        host_public_key_line: str,
        expected_fingerprint: str = "",
    ) -> None:
        self.host_ip = host_ip
        self.ssh_port = int(ssh_port or 22)
        self.ssh_user = ssh_user or "root"
        self.key_pem = key_pem
        self.host_public_key_line = host_public_key_line.strip()
        self.expected_fingerprint = expected_fingerprint.strip()

    @classmethod
    def from_central(
        cls,
        central_target: str,
        environment: str,
        *,
        cwd: Path | None = None,
        read_fn: Callable[..., bytes] = _dev_host_read,
    ) -> PinnedCustomerHost:
        raw_hosts = read_fn(
            central_target, "/var/lib/aiops-41/environment-registry/customer-hosts.json", cwd=cwd
        )
        hosts_doc = json.loads(raw_hosts.decode("utf-8"))
        hosts_map = hosts_doc.get("hosts") or hosts_doc.get("environments") or {}
        rec = hosts_map.get(environment)
        host_ip = str(rec.get("address") or rec.get("public_ip") or "") if isinstance(rec, dict) else ""
        if not isinstance(rec, dict) or not host_ip or not rec.get("host_public_key_line"):
            raise WizardWorkerError("ENVIRONMENT_HOST_NOT_ENROLLED")
        key_id = str(rec.get("key_id") or "").strip()
        default_key_ref = (
            f"/var/lib/aiops-41/environment-registry/customer-host-keys/id_{key_id}"
            if key_id
            else f"/var/lib/aiops-41/environment-registry/customer-host-keys/{environment}.ed25519"
        )
        key_ref = str(rec.get("key_ref") or default_key_ref)
        key_pem = read_fn(central_target, key_ref, cwd=cwd).decode("utf-8")
        return cls(
            host_ip=host_ip,
            ssh_port=int(rec.get("ssh_port") or 22),
            ssh_user=str(rec.get("ssh_user") or "root"),
            key_pem=key_pem,
            host_public_key_line=str(rec["host_public_key_line"]),
            expected_fingerprint=str(
                rec.get("host_fingerprint_sha256") or rec.get("host_key_fingerprint") or ""
            ),
        )

    def _prepare_ssh_dir(self, tmp: Path) -> tuple[Path, Path]:
        key_file = tmp / "id_ed25519"
        known_file = tmp / "known_hosts"
        key_file.write_text(self.key_pem, encoding="utf-8")
        key_file.chmod(0o600)
        line = self.host_public_key_line
        if not line.startswith(f"{self.host_ip} ") and not line.startswith(f"[{self.host_ip}]:"):
            prefix = f"[{self.host_ip}]:{self.ssh_port}" if self.ssh_port != 22 else self.host_ip
            line = f"{prefix} {line}"
        known_file.write_text(line + "\n", encoding="utf-8")
        known_file.chmod(0o600)
        if self.expected_fingerprint:
            fp_proc = subprocess.run(
                ["ssh-keygen", "-lf", str(known_file)], capture_output=True, text=True, check=True
            )
            if self.expected_fingerprint not in fp_proc.stdout:
                raise WizardWorkerError("ENVIRONMENT_HOST_FINGERPRINT_MISMATCH")
        return key_file, known_file

    def run_cmd(
        self, remote_cmd: str, *, input_data: bytes | str | None = None, timeout_sec: int = 240
    ) -> subprocess.CompletedProcess[bytes]:
        with tempfile.TemporaryDirectory(prefix="aiops-pin-ssh-") as tmpdir:
            tmp = Path(tmpdir)
            tmp.chmod(0o700)
            key_file, known_file = self._prepare_ssh_dir(tmp)
            cmd = [
                "ssh",
                "-i",
                str(key_file),
                "-p",
                str(self.ssh_port),
                "-o",
                "BatchMode=yes",
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                f"UserKnownHostsFile={known_file}",
                "-o",
                "ConnectTimeout=15",
                f"{self.ssh_user}@{self.host_ip}",
                remote_cmd,
            ]
            payload = input_data.encode("utf-8") if isinstance(input_data, str) else input_data
            return subprocess.run(cmd, input=payload, capture_output=True, timeout=timeout_sec)

    def copy_file(self, local_path: Path, remote_path: str, *, timeout_sec: int = 480) -> None:
        with tempfile.TemporaryDirectory(prefix="aiops-pin-scp-") as tmpdir:
            tmp = Path(tmpdir)
            tmp.chmod(0o700)
            key_file, known_file = self._prepare_ssh_dir(tmp)
            cmd = [
                "scp",
                "-i",
                str(key_file),
                "-P",
                str(self.ssh_port),
                "-o",
                "BatchMode=yes",
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                f"UserKnownHostsFile={known_file}",
                "-o",
                "ConnectTimeout=15",
                str(local_path),
                f"{self.ssh_user}@{self.host_ip}:{remote_path}",
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_sec)
            if proc.returncode != 0:
                raise WizardWorkerError("CUSTOMER_SCP_FAILED")


def _step_allowlist(
    root: Path,
    central_target: str,
    egress_ip: str,
    *,
    exec_fn: Callable[..., subprocess.CompletedProcess[str]],
) -> dict[str, Any]:
    """同步 Dify API 出口白名单（带 backup + nginx -t 回滚守卫）。"""
    # 1. 更新 36 /etc/aiops-dify-api/allowed-sources.conf
    py_36 = "\n".join(
        [
            "from pathlib import Path; import shutil, subprocess, sys",
            f"p = Path({HOST_36_ALLOWLIST!r})",
            f"ip = {egress_ip!r}",
            "orig = p.read_text(encoding='utf-8') if p.exists() else 'allow 127.0.0.1;\\n'",
            "lines = [ln.rstrip() for ln in orig.splitlines() if ln.strip()]",
            "entry = f'allow {ip};'",
            "if entry not in lines:",
            "    bak = p.with_suffix('.conf.wizard-bak')",
            "    bak.write_text(orig, encoding='utf-8')",
            "    lines.append(entry)",
            "    p.write_text('\\n'.join(lines) + '\\n', encoding='utf-8')",
            "    p.chmod(0o644)",
            "    t = subprocess.run(['nginx', '-t'], capture_output=True, text=True)",
            "    if t.returncode != 0:",
            "        p.write_text(orig, encoding='utf-8')",
            "        p.chmod(0o644)",
            "        raise SystemExit(2)",
            "p.chmod(0o644)",
            "subprocess.run(['nginx', '-s', 'reload'], check=True)",
        ]
    )
    r36 = exec_fn("36", "sudo -n python3 -", input_text=py_36, timeout_sec=60, cwd=root)
    if r36.returncode != 0:
        return {"ok": False, "reason": "ALLOWLIST_36_FAILED"}

    return {"ok": True}


def _resolve_customer_tool_sources(job_req: dict[str, Any]) -> list[str]:
    """合并中控 36/41 出口 IP 与调用方附加 allow_sources（去重、限 8 个有效 IPv4）。"""
    sources: list[str] = list(CENTRAL_EGRESS_SOURCES)
    extra = job_req.get("allow_sources") or []
    if isinstance(extra, (str, bytes)) or not isinstance(extra, list):
        raise WizardWorkerError("INVALID_ALLOW_SOURCES: allow_sources 必须是 IPv4 字符串列表")
    for raw in extra:
        candidate = str(raw).strip()
        if not candidate:
            continue
        try:
            normalized = str(ipaddress.IPv4Address(candidate))
        except ipaddress.AddressValueError as exc:
            raise WizardWorkerError(f"INVALID_ALLOW_SOURCES: 非法 IPv4 地址 {candidate}") from exc
        if normalized not in sources:
            sources.append(normalized)
        if len(sources) >= 8:
            break
    return sources


def _step_customer_nginx(
    root: Path,
    job_req: dict[str, Any],
    *,
    pinned_host: PinnedCustomerHost,
) -> dict[str, Any]:
    """在客户机宝塔/Nginx 扩展目录部署工具入口 + 正式用户入口，含 nginx -t 自动回滚守卫。"""
    env = str(job_req["environment"])
    api_domain = str(job_req["api_domain"])
    local_port = int(job_req.get("local_port") or 8788)
    sources = _resolve_customer_tool_sources(job_req)
    user_tpl = (root / "ops/nginx/environment-user-ingress.conf").read_text(encoding="utf-8")
    inc_tpl = (root / "ops/nginx/environment-user-ingress-proxy.inc").read_text(encoding="utf-8")
    user_conf = user_tpl.replace("__ENV__", env).replace(
        "http://127.0.0.1:8788", f"http://127.0.0.1:{local_port}"
    )
    proxy_inc = inc_tpl.replace("http://127.0.0.1:8788", f"http://127.0.0.1:{local_port}")

    ext_dir = f"/www/server/panel/vhost/nginx/extension/{api_domain}"
    render_script = root / "tools/content/render_node_callback.py"
    with tempfile.TemporaryDirectory(prefix="aiops-cust-ngx-") as tmpdir:
        tmp = Path(tmpdir)
        tool_conf_file = tmp / "aiops-tool-ingress.conf"
        cmd = [
            sys.executable,
            str(render_script),
            "--ingress",
            "--gateway",
            f"http://127.0.0.1:{local_port}",
        ]
        for src in sources:
            cmd.extend(["--allow-source", src])
        cmd.extend(["--out", str(tool_conf_file)])
        subprocess.run(
            cmd,
            cwd=str(root),
            env={**os.environ, "PYTHONPATH": str(root / "src")},
            check=True,
            capture_output=True,
            text=True,
        )
        rendered_tool_conf = tool_conf_file.read_text(encoding="utf-8")
        for name, content in (
            ("aiops-tool-ingress.conf", rendered_tool_conf),
            ("aiops-user-ingress.conf", user_conf),
            ("environment-user-ingress-proxy.inc", proxy_inc),
        ):
            f = tmp / name
            f.write_text(content, encoding="utf-8")
            pinned_host.copy_file(f, f"/tmp/wizard-{env}-{name}")

    apply_cmd = f"""
set -euo pipefail
NGINX_BIN="$(command -v nginx || echo /www/server/nginx/sbin/nginx)"
mkdir -p {shlex.quote(ext_dir)} /etc/aiops-access-{env}
bak_dir=$(mktemp -d)
trap 'rm -rf "$bak_dir"' EXIT
for f in aiops-tool-ingress.conf aiops-user-ingress.conf; do
    [ -f "{ext_dir}/$f" ] && cp -a "{ext_dir}/$f" "$bak_dir/$f" || true
done
cp -f /tmp/wizard-{env}-aiops-tool-ingress.conf "{ext_dir}/aiops-tool-ingress.conf"
cp -f /tmp/wizard-{env}-aiops-user-ingress.conf "{ext_dir}/aiops-user-ingress.conf"
cp -f "/tmp/wizard-{env}-environment-user-ingress-proxy.inc" \\
    "/etc/aiops-access-{env}/environment-user-ingress-proxy.inc"
chmod 644 "{ext_dir}/aiops-tool-ingress.conf" \\
    "{ext_dir}/aiops-user-ingress.conf" \\
    "/etc/aiops-access-{env}/environment-user-ingress-proxy.inc"
rm -f "/tmp/wizard-{env}-aiops-tool-ingress.conf" \\
    "/tmp/wizard-{env}-aiops-user-ingress.conf" \\
    "/tmp/wizard-{env}-environment-user-ingress-proxy.inc"
if ! "$NGINX_BIN" -t >/dev/null 2>&1; then
    for f in aiops-tool-ingress.conf aiops-user-ingress.conf; do
        if [ -f "$bak_dir/$f" ]; then cp -f "$bak_dir/$f" "{ext_dir}/$f"; else rm -f "{ext_dir}/$f"; fi
    done
    exit 2
fi
"$NGINX_BIN" -s reload
"""
    res = pinned_host.run_cmd(apply_cmd, timeout_sec=60)
    if res.returncode != 0:
        return {"ok": False, "rolled_back": True, "reason": "CUSTOMER_NGINX_DEPLOY_FAILED"}
    return {"ok": True}
