"""向导的主机传输、白名单、执行节点与客户机入口安装步骤。"""

from __future__ import annotations

import hashlib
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

LOCKED_NODE_JAR_ON_41 = "/opt/aiops-node-runtime/aiops-execution-node-bb51c98c.jar"
HOST_36_ALLOWLIST = "/etc/aiops-dify-api/allowed-sources.conf"
HOST_41_EXEC_INGRESS = (
    "/www/server/panel/vhost/nginx/extension/api.mall.qushiyun.com/aiops-execution-ingress.conf"
)
SNAIL_PLATFORM_URL_ON_41 = "https://172.30.41.3:8900/snail-ai"
SNAIL_ADMIN_SECRET_ON_41 = "/etc/aiops-node-runtime/secrets/platform_admin"
SNAIL_CA_CERT_ON_41 = "/etc/aiops-node-runtime/tls/ca.crt"
SNAIL_CA_KEY_ON_41 = "/etc/aiops-node-runtime/tls/ca.key"
SNAIL_TRUSTSTORE_ON_41 = "/etc/aiops-node-runtime/tls/public/truststore.p12"
NODE_JAVA_IMAGE = "sha256:23cc5734ff46e776f51ce66eb9ee08444fd47caabec0a95b7eb6e94be2d3696d"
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
    cp_fn: Callable[..., None],
    read_fn: Callable[..., bytes],
) -> dict[str, Any]:
    """同步 36 Dify API 与 41 执行入口出口白名单（带 backup + nginx -t 回滚守卫）。"""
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

    # 2. 更新 41 aiops-execution-ingress.conf（通过本仓 render_execution_ingress.py 渲染）
    cur_41 = read_fn(central_target, HOST_41_EXEC_INGRESS, cwd=root).decode("utf-8", errors="replace")
    sources: list[str] = ["124.243.178.156", "120.55.45.59"]
    for tok in cur_41.splitlines():
        if "$realip_remote_addr" in tok and "^(" in tok:
            inner = tok.split("^(", 1)[1].split(")", 1)[0]
            parsed = [part.replace("[.]", ".") for part in inner.split("|") if part]
            if parsed:
                sources = parsed
            break
    if egress_ip not in sources:
        sources.append(egress_ip)

    with tempfile.TemporaryDirectory(prefix="aiops-exec-ing-") as tmpdir:
        stage_file = Path(tmpdir) / "aiops-execution-ingress.conf"
        render_cmd = [
            sys.executable,
            str(root / "tools/content/render_execution_ingress.py"),
            "--upstream",
            "https://172.30.41.3:8900",
            "--server-name",
            "platform",
            "--ca-file",
            "/etc/aiops-node-runtime/tls/public/ca.crt",
            *[arg for src in sources for arg in ("--allow-source", src)],
            "--out",
            str(stage_file),
        ]
        subprocess.run(render_cmd, cwd=str(root), capture_output=True, text=True, check=True)
        stage_sha = hashlib.sha256(stage_file.read_bytes()).hexdigest()
        cp_fn(
            central_target,
            stage_file,
            "/tmp/wizard-aiops-execution-ingress.conf",
            sha256_hex=stage_sha,
            cwd=root,
        )
    apply_41 = "\n".join(
        [
            "import shutil, subprocess",
            "from pathlib import Path",
            f"dst = Path({HOST_41_EXEC_INGRESS!r})",
            "src = Path('/tmp/wizard-aiops-execution-ingress.conf')",
            "orig = dst.read_text(encoding='utf-8') if dst.exists() else ''",
            "shutil.copyfile(src, dst)",
            "dst.chmod(0o600)",
            "src.unlink(missing_ok=True)",
            "t = subprocess.run(['nginx', '-t'], capture_output=True, text=True)",
            "if t.returncode != 0:",
            "    if orig: dst.write_text(orig, encoding='utf-8')",
            "    raise SystemExit(2)",
            "subprocess.run(['nginx', '-s', 'reload'], check=True)",
        ]
    )
    r41 = exec_fn(central_target, "sudo -n python3 -", input_text=apply_41, timeout_sec=60, cwd=root)
    if r41.returncode != 0:
        return {"ok": False, "reason": "ALLOWLIST_41_FAILED"}
    return {"ok": True}


def _step_execution_node(
    root: Path,
    central_target: str,
    *,
    environment: str,
    api_domain: str,
    exec_fn: Callable[..., subprocess.CompletedProcess[str]],
    cp_fn: Callable[..., None],
) -> dict[str, Any]:
    """在 41 幂等登记 Snail 资源、签发回调证书并启用 node 服务。"""
    revision = subprocess.check_output(["git", "rev-parse", "origin/main"], cwd=str(root), text=True).strip()
    callback_conf = subprocess.run(
        [
            sys.executable,
            str(root / "tools/content/render_node_callback.py"),
            "--environment-egress",
            "--gateway",
            f"https://{api_domain}",
        ],
        cwd=str(root),
        env={**os.environ, "PYTHONPATH": str(root / "src")},
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    compose_bytes = (root / "deploy/node-runtime/environment.compose.yaml").read_bytes()
    unit_bytes = (root / "deploy/node-runtime/aiops-environment-node@.service").read_bytes()
    images_lock_bytes = (root / "deploy/m2-live-03/images.lock.json").read_bytes()
    op_tools_init = (root / "src/aiops_diagnostics/operator/__init__.py").read_bytes()
    op_tools_py = (root / "src/aiops_diagnostics/operator/operator_tools.py").read_bytes()
    op_tools_json = (root / "src/aiops_diagnostics/operator/operator_tools.json").read_bytes()
    pkg_init = (root / "src/aiops_diagnostics/__init__.py").read_bytes()

    stage_tar_path: Path | None = None
    with tempfile.TemporaryDirectory(prefix="aiops-node-stage-") as tmpdir:
        tmp = Path(tmpdir)
        dist_src = tmp / "dist"
        for rel, data in (
            ("deploy/node-runtime/environment.compose.yaml", compose_bytes),
            ("deploy/m2-live-03/images.lock.json", images_lock_bytes),
            ("src/aiops_diagnostics/__init__.py", pkg_init),
            ("src/aiops_diagnostics/operator/__init__.py", op_tools_init),
            ("src/aiops_diagnostics/operator/operator_tools.py", op_tools_py),
            ("src/aiops_diagnostics/operator/operator_tools.json", op_tools_json),
        ):
            dest = dist_src / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        stage_tar_path = tmp / f"node-stage-{environment}.tar.gz"
        subprocess.run(["tar", "-czf", str(stage_tar_path), "-C", str(dist_src), "."], check=True)
        tar_sha = hashlib.sha256(stage_tar_path.read_bytes()).hexdigest()
        cp_fn(
            central_target,
            stage_tar_path,
            f"/tmp/wizard-node-stage-{environment}.tar.gz",
            sha256_hex=tar_sha,
            cwd=root,
        )
        cb_path = tmp / f"callback-{environment}.conf"
        cb_path.write_text(callback_conf, encoding="utf-8")
        cp_fn(
            central_target,
            cb_path,
            f"/tmp/wizard-callback-{environment}.conf",
            sha256_hex=hashlib.sha256(cb_path.read_bytes()).hexdigest(),
            cwd=root,
        )
        unit_path = tmp / "aiops-environment-node@.service"
        unit_path.write_bytes(unit_bytes)
        cp_fn(
            central_target,
            unit_path,
            "/tmp/wizard-env-node@.service",
            sha256_hex=hashlib.sha256(unit_bytes).hexdigest(),
            cwd=root,
        )

    remote_script = f"""
import hashlib, json, os, pwd, secrets, shutil, ssl, subprocess, tarfile, time
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

ENV = {environment!r}
REV = {revision!r}
JAR_SRC = Path({LOCKED_NODE_JAR_ON_41!r})
SNAIL_BASE = {SNAIL_PLATFORM_URL_ON_41!r}
CA_CRT = Path({SNAIL_CA_CERT_ON_41!r})
CA_KEY = Path({SNAIL_CA_KEY_ON_41!r})
TRUSTSTORE = Path({SNAIL_TRUSTSTORE_ON_41!r})
ADMIN_PASS = Path({SNAIL_ADMIN_SECRET_ON_41!r}).read_text(encoding='utf-8').strip()

aiops_pw = pwd.getpwnam('aiops41')

def own_private(p: Path, mode: int = 0o600):
    os.chown(p, aiops_pw.pw_uid, aiops_pw.pw_gid)
    p.chmod(mode)

def mkdir_priv(p: Path, uid=None, gid=None, mode=0o700):
    p.mkdir(parents=True, exist_ok=True)
    os.chown(p, aiops_pw.pw_uid if uid is None else uid, aiops_pw.pw_gid if gid is None else gid)
    p.chmod(mode)

# 1. 部署节点发行包 + current 符号链接
dist_base = Path(f'/opt/aiops-node-runtime/environments/{{ENV}}')
rel_dir = dist_base / 'releases' / REV
(dist_base / 'releases').mkdir(parents=True, exist_ok=True)
target_jar = rel_dir / 'node' / 'aiops-execution-node.jar'
if not target_jar.is_file():
    rel_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(f'/tmp/wizard-node-stage-{{ENV}}.tar.gz', 'r:gz') as tf:
        tf.extractall(rel_dir)
    (rel_dir / 'node').mkdir(exist_ok=True)
    shutil.copyfile(JAR_SRC, target_jar)
    (rel_dir / 'REVISION').write_text(REV + '\\n', encoding='utf-8')
for _p in [rel_dir, *rel_dir.rglob('*')]:
    if _p.is_symlink():
        continue
    os.chown(_p, 0, 0)
    _p.chmod(0o755 if _p.is_dir() else 0o644)
Path(f'/tmp/wizard-node-stage-{{ENV}}.tar.gz').unlink(missing_ok=True)
cur_link = dist_base / 'current'
tmp_link = dist_base / '.current.tmp'
tmp_link.unlink(missing_ok=True)
tmp_link.symlink_to(rel_dir)
tmp_link.replace(cur_link)

unit_dst = Path('/etc/systemd/system/aiops-environment-node@.service')
shutil.move('/tmp/wizard-env-node@.service', unit_dst)
unit_dst.chmod(0o644)

# 2. 准备 41 节点配置目录与证书
cfg_dir = Path(f'/etc/aiops-node-runtime/environments/{{ENV}}')
mkdir_priv(cfg_dir)
mkdir_priv(cfg_dir / 'tls')
mkdir_priv(cfg_dir / 'tls/callback')
mkdir_priv(cfg_dir / 'tls/public')
shutil.move(f'/tmp/wizard-callback-{{ENV}}.conf', cfg_dir / 'callback.conf')
own_private(cfg_dir / 'callback.conf', 0o600)
shutil.copyfile(CA_CRT, cfg_dir / 'tls/public/ca.crt')
own_private(cfg_dir / 'tls/public/ca.crt', 0o600)
shutil.copyfile(TRUSTSTORE, cfg_dir / 'tls/public/truststore.p12')
own_private(cfg_dir / 'tls/public/truststore.p12', 0o600)

srv_crt = cfg_dir / 'tls/callback/server.crt'
srv_key = cfg_dir / 'tls/callback/server.key'
if not srv_crt.is_file() or not srv_key.is_file():
    csr = f'/tmp/wizard-{{ENV}}.csr'
    ext = f'/tmp/wizard-{{ENV}}.ext'
    Path(ext).write_text('subjectAltName=DNS:gateway-egress\\n', encoding='utf-8')
    subprocess.run(['openssl', 'genrsa', '-out', str(srv_key), '2048'], check=True)
    subprocess.run(
        ['openssl', 'req', '-new', '-key', str(srv_key), '-subj', '/CN=gateway-egress', '-out', csr],
        check=True,
    )
    subprocess.run(
        [
            'openssl', 'x509', '-req', '-in', csr,
            '-CA', str(CA_CRT), '-CAkey', str(CA_KEY), '-CAcreateserial',
            '-out', str(srv_crt), '-days', '825', '-extfile', ext,
        ],
        check=True,
    )
    Path(csr).unlink(missing_ok=True)
    Path(ext).unlink(missing_ok=True)
own_private(srv_crt, 0o600)
own_private(srv_key, 0o600)

state_dir = Path(f'/var/lib/aiops-node-runtime/environments/{{ENV}}')
mkdir_priv(state_dir, uid=999, gid=987, mode=0o700)

# 3. 调 Snail 平台管理接口幂等创建 App / Node / Agent / OpenId / Subscription
ssl_ctx = ssl.create_default_context(cafile=str(CA_CRT))
def snail_call(path, body=None, token='', method=None, extra_headers=None):
    data = json.dumps(body).encode('utf-8') if body is not None else None
    headers = {{'Content-Type': 'application/json'}}
    if token:
        headers['Snail-Ai-Auth'] = token
    if extra_headers:
        headers.update(extra_headers)
    eff_method = method or ('POST' if body is not None else 'GET')
    req = Request(SNAIL_BASE + path, data=data, headers=headers, method=eff_method)
    try:
        with urlopen(req, timeout=20, context=ssl_ctx) as resp:
            return resp.status, json.loads(resp.read().decode('utf-8'))
    except HTTPError as exc:
        return exc.code, json.loads(exc.read().decode('utf-8', errors='replace') or '{{}}')

st, login_res = snail_call('/user/login', {{'username': 'admin', 'password': ADMIN_PASS}})
assert st == 200 and login_res.get('status') == 1, 'snail login failed'
token = login_res['data']['token']

app_name = f'aiops-environment-{{ENV}}'
node_id = f'node-{{ENV}}'
node_token = f'aiops_node_{{secrets.token_hex(16)}}'

agent_runs_path = cfg_dir / 'agent-runs.json'
node_env_path = cfg_dir / 'node.env'
app_id = app_name
if agent_runs_path.is_file():
    existing_runs = json.loads(agent_runs_path.read_text(encoding='utf-8'))
    app_id = existing_runs.get('snail_app_id') or app_name

def _records(payload):
    d = payload.get('data')
    return d.get('records') if isinstance(d, dict) and 'records' in d else (d if isinstance(d, list) else [])

# 查询或创建应用（Snail /app/page 返回键名为 token）
_, apps_list = snail_call('/app/page?page=1&size=100', None, token, 'GET')
rows = _records(apps_list)
app_row = next((r for r in rows if r.get('appId') == app_id or r.get('appName') == app_name), None)
if app_row is None:
    app_body = {{
        'appId': app_id,
        'appName': app_name,
        'description': f'AI-Ops environment {{ENV}}',
        'routeStrategy': 'LEAST_LOAD',
    }}
    st_app, app_res = snail_call('/app', app_body, token, 'POST')
    assert st_app == 200 and app_res.get('status') == 1, f'create snail app failed: {{st_app}}'
    app_token = str(app_res['data']['token'])
else:
    app_id = str(app_row['appId'])
    app_token = str(app_row.get('token') or app_row.get('appToken') or '')
assert app_token, 'missing snail app token'

# 查询或创建模型配置（同步提取 Snail configJson 模型选项，避免与 GuardedChatModel OPTIONS 漂移）
_, chats = snail_call('/ai-model/by-type/CHAT', None, token, 'GET')
chat_models = chats.get('data') or []
selected_cm = chat_models[0] if chat_models else None
for cm in chat_models:
    if 'deepseek' in str(cm.get('modelKey') or '').lower():
        selected_cm = cm
        break
model_cfg_id = selected_cm['id'] if selected_cm else 3
model_key = str((selected_cm or {{}}).get('modelKey') or 'deepseek-v4-flash')
raw_cfg = (selected_cm or {{}}).get('configJson') or {{}}
if isinstance(raw_cfg, str):
    try:
        raw_cfg = json.loads(raw_cfg)
    except Exception:
        raw_cfg = {{}}
if not isinstance(raw_cfg, dict):
    raw_cfg = {{}}
model_options = {{}}
for src_key, alt_key, dst_key in (
    ('temperature', 'temperature', 'temperature'),
    ('maxTokens', 'max_tokens', 'max_tokens'),
    ('topP', 'top_p', 'top_p'),
    ('frequencyPenalty', 'frequency_penalty', 'frequency_penalty'),
    ('presencePenalty', 'presence_penalty', 'presence_penalty'),
    ('seed', 'seed', 'seed'),
):
    val = raw_cfg.get(src_key)
    if val is None:
        val = raw_cfg.get(alt_key)
    if val is not None:
        model_options[dst_key] = val
stop_val = raw_cfg.get('stopSequences')
if not isinstance(stop_val, list):
    stop_val = raw_cfg.get('stop_sequences')
if isinstance(stop_val, list):
    model_options['stop_sequences'] = stop_val

# 查询或创建 Agent
agent_name = f'aiops-agent-{{ENV}}'
_, ag_list = snail_call('/agent/page?current=1&size=100', None, token, 'GET')
ag_rows = _records(ag_list)
ag_row = next((r for r in ag_rows if r.get('name') == agent_name or r.get('appId') == app_id), None)
if ag_row is None:
    ag_body = {{
        'name': agent_name,
        'appId': app_id,
        'chatModelId': model_cfg_id,
        'instruction': '用 charging_status_snapshot 工具取一次快照，并原样作答。',
        'mcpEnabled': False,
        'skillEnabled': False,
        'memoryEnabled': False,
        'webSearchEnabled': False,
        'ragEnabled': False,
    }}
    st_ag, ag_created = snail_call('/agent', ag_body, token, 'POST')
    assert st_ag == 200 and ag_created.get('status') == 1, f'create snail agent failed: {{st_ag}}'
    ag_data = ag_created.get('data')
    agent_id = int(ag_data['id'] if isinstance(ag_data, dict) else ag_data)
else:
    agent_id = int(ag_row['id'])

# OpenApiUser 与订阅（按 Snail OpenAPI v1 规范传 Snail-Ai-App-Id + Snail-Ai-Token）
open_headers = {{'Snail-Ai-App-Id': app_id, 'Snail-Ai-Token': app_token}}
st_reg, reg_res = snail_call(
    '/openapi/v1/user/register',
    {{'externalId': app_id, 'nickname': f'env-{{ENV}}'}},
    method='POST',
    extra_headers=open_headers,
)
assert st_reg == 200 and reg_res.get('status') == 1, f'register openapi user failed: {{st_reg}}'
open_id = str(reg_res['data']['openId'])
assert open_id, 'missing snail openId'
st_sub, _ = snail_call(
    '/openapi/v1/user/agent',
    {{'openId': open_id, 'agentId': agent_id}},
    method='POST',
    extra_headers=open_headers,
)
assert st_sub == 200, f'subscribe agent failed: {{st_sub}}'

# 读取既有的 node_token 避免重复建错
if node_env_path.is_file():
    for ln in node_env_path.read_text(encoding='utf-8').splitlines():
        if ln.startswith('AIOPS_NODE_TOKEN='):
            node_token = ln.split('=', 1)[1].strip() or node_token
token_sha = hashlib.sha256(node_token.encode()).hexdigest()

tool_desc = (
    'Return the charging status snapshot for the order already authorized for this '
    'conversation. Takes no arguments; the order and identity come from the Gateway.'
)
empty_schema = '{{"type":"object","properties":{{}},"required":[],"additionalProperties":false}}'
manifest_obj = {{
    'schema': 'm3-exec-config/1',
    'name': f'aiops-environment-{{ENV}}',
    'history_policy': 'none',
    'model': {{
        'provider_key': 'openai',
        'adapter_key': 'openai-compatible',
        'model_key': model_key,
        'endpoint': 'https://model-proxy:9101',
    }},
    'model_options': model_options,
    'system_messages': ['用 charging_status_snapshot 工具取一次快照，并原样作答。'],
    'tools': [{{'name': 'charging_status_snapshot', 'description': tool_desc, 'input_schema': empty_schema}}],
}}
manifest_file = cfg_dir / 'exec-manifest.json'
manifest_file.write_text(json.dumps(manifest_obj, ensure_ascii=False) + '\\n', encoding='utf-8')
own_private(manifest_file)

(cfg_dir / 'agent-runs.json').write_text(json.dumps({{
    'environment': ENV,
    'snail_base_url': 'https://api.mall.qushiyun.com',
    'snail_app_id': app_id,
    'snail_app_token': app_token,
    'snail_agent_id': agent_id,
    'snail_open_id': open_id,
    'expected_node_id': node_id,
    'nodes': [{{'node_id': node_id, 'environment': ENV, 'token_sha256': token_sha}}],
}}, ensure_ascii=False) + '\\n', encoding='utf-8')
own_private(cfg_dir / 'agent-runs.json')

(cfg_dir / 'node.json').write_text(json.dumps({{
    'environment': ENV,
    'config_file': str(cfg_dir / 'agent-runs.json'),
    'manifest_file': str(cfg_dir / 'exec-manifest.json'),
    'proxy_base_url': 'https://gateway-egress:9443',
}}, ensure_ascii=False, indent=2) + '\\n', encoding='utf-8')
own_private(cfg_dir / 'node.json')

node_env_path.write_text(
    'AIOPS_EXEC_MANIFEST=/etc/m2live/exec-manifest.json\\n'
    f'SNAIL_AI_APP_ID={{app_id}}\\n'
    f'SNAIL_AI_TOKEN={{app_token}}\\n'
    f'AIOPS_NODE_TOKEN={{node_token}}\\n',
    encoding='utf-8',
)
own_private(node_env_path)

jar_sha12 = hashlib.sha256(JAR_SRC.read_bytes()).hexdigest()[:12]
(cfg_dir / 'runtime.env').write_text(
    'AIOPS_NODE_UID=999\\n'
    'AIOPS_NODE_GID=987\\n'
    f'AIOPS_NODE_JAVA_IMAGE={NODE_JAVA_IMAGE}\\n'
    f'AIOPS_NODE_BUILD={{REV[:12]}}-{{jar_sha12}}\\n'
    f'AIOPS_ENV_NODE_NAME={{node_id}}\\n'
    f'AIOPS_ENV_NODE_HOST={{node_id}}\\n'
    'AIOPS_SHARED_PLATFORM_HOST=platform\\n'
    'AIOPS_SHARED_PLATFORM_NETWORK=aiops-node-runtime_trial\\n'
    'AIOPS_SHARED_MODEL_NETWORK=aiops-node-runtime_modellink\\n'
    f'AIOPS_ENV_CONFIG={{cfg_dir}}\\n'
    f'AIOPS_ENV_STATE={{state_dir}}\\n'
    f'AIOPS_ENV_DIST={{rel_dir}}\\n',
    encoding='utf-8',
)
own_private(cfg_dir / 'runtime.env')

inst_file = Path('/etc/aiops-41/environment-installation.json')
inst_body = json.loads(inst_file.read_text(encoding='utf-8'))
targets = [r for r in inst_body.get('targets', []) if r.get('id') != f'host-{{ENV}}']
targets.append({{
    'id': f'host-{{ENV}}',
    'node_file': str(cfg_dir / 'node.json'),
    'capacity': {{'shared': [{{'host': '41', 'service': 'aiops-gateway-41.service', 'kind': 'systemd'}}]}},
}})
inst_body['targets'] = targets
inst_file.write_text(json.dumps(inst_body, ensure_ascii=False, indent=2) + '\\n', encoding='utf-8')
own_private(inst_file)

subprocess.run(['systemctl', 'daemon-reload'], check=True)
subprocess.run(['systemctl', 'enable', f'aiops-environment-node@{{ENV}}.service'], check=True)
subprocess.run(['systemctl', 'restart', f'aiops-environment-node@{{ENV}}.service'], check=True)
cname = f'aiops-environment-{{ENV}}-environment-node-1'
started_ok = False
for _attempt in range(13):
    time.sleep(5)
    chk = subprocess.run(
        ['docker', 'inspect', '-f', '{{{{.State.Status}}}} {{{{.RestartCount}}}}', cname],
        capture_output=True,
        text=True,
    )
    state_parts = chk.stdout.strip().split()
    if len(state_parts) != 2 or state_parts[0] != 'running' or state_parts[1] != '0':
        logs = subprocess.run(['docker', 'logs', '--tail', '20', cname], capture_output=True, text=True)
        tail = (logs.stderr or logs.stdout)[-400:]
        raise AssertionError(f'node container {{cname}} unhealthy: {{chk.stdout.strip()}}\\n{{tail}}')
    logs = subprocess.run(['docker', 'logs', '--tail', '40', cname], capture_output=True, text=True)
    log_text = (logs.stdout or '') + '\\n' + (logs.stderr or '')
    if 'Started ExecutionNodeApplication' in log_text:
        started_ok = True
        break
assert started_ok, f'node container {{cname}} did not finish startup within 65s'
time.sleep(6)
hb_logs = subprocess.run(['docker', 'logs', '--tail', '30', cname], capture_output=True, text=True)
hb_text = (hb_logs.stdout or '') + '\\n' + (hb_logs.stderr or '')
assert 'Heartbeat rejected' not in hb_text, f'node container {{cname}} heartbeat rejected'
"""
    res = exec_fn(central_target, "sudo -n python3 -", input_text=remote_script, timeout_sec=180, cwd=root)
    if res.returncode != 0:
        return {"ok": False, "reason": "EXECUTION_NODE_SETUP_FAILED"}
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
    tool_conf = "\n".join(
        [
            f"# AI-Ops managed tool ingress for {env} ({api_domain})",
            "location ^~ /_aiops_internal/ {",
            *[f"    allow {src};" for src in sources],
            "    allow 127.0.0.1;",
            "    deny all;",
            "    if ($request_method !~ ^(GET|POST)$) { return 405; }",
            f"    proxy_pass http://127.0.0.1:{local_port};",
            "    proxy_set_header Host $host;",
            "    proxy_set_header X-Real-IP $remote_addr;",
            "}",
            "",
        ]
    )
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
        if render_script.is_file():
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
        else:
            rendered_tool_conf = tool_conf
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
