"""客户机 Gateway OCI 容器宿主机执行器（纯 Python 标准库，无三方依赖）。

设计目标（ADR-0363 / ADR-0380 / ADR-0382 收口版）：
- 仅负责宿主机侧容器镜像拉取、Nginx 入口同步、systemd 切换/回滚与原生冷装，严禁对业务
  SQLite 数据库执行任何写操作（远端应用发布已收敛至容器内 `aiops-admin environment-app-bundle`，
  本模块仅允许在切换前以 `?mode=ro` 纯只读方式探测在飞诊断排空计数）；
- 取代控制面里用字符串拼接远程 Python/Bash 的写法：本地 IDE、Ruff 与单元测试均可直接检查本文件；
- 由控制面经受钉扎 SSH 的 stdin 投递到目标机 `/usr/bin/python3 - <subcmd> <json>` 执行，
  客户机无需预装 AI-Ops 包；
- 仅支持 OCI 不可变容器镜像模式（`@sha256:...`），不保留历史跨海 venv 分支。
"""

from __future__ import annotations

import hashlib
import json
import os
import pwd
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

OPT_BASE = Path("/opt")
ETC_BASE = Path("/etc")
VAR_BASE = Path("/var/lib")
SYSTEMD_DIR = Path("/etc/systemd/system")
NGINX_VHOST_EXT_BASE = Path("/www/server/panel/vhost/nginx/extension")
NGINX_DEFAULT_BIN = "/www/server/nginx/sbin/nginx"


def _opt_root(env: str) -> Path:
    return OPT_BASE / f"aiops-access-{env}"


def _etc_root(env: str) -> Path:
    return ETC_BASE / f"aiops-access-{env}"


def _var_root(env: str) -> Path:
    return VAR_BASE / f"aiops-access-{env}"


def _systemd_unit(env: str) -> Path:
    return SYSTEMD_DIR / f"aiops-access-{env}.service"


def _nginx_bin() -> str:
    return shutil.which("nginx") or NGINX_DEFAULT_BIN


def _docker_env(env: str) -> dict[str, str]:
    d_env = dict(os.environ)
    dcfg = _etc_root(env) / "docker-config"
    if (dcfg / "config.json").is_file():
        d_env["DOCKER_CONFIG"] = str(dcfg)
    return d_env


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _write_atomic(
    path: Path, content: str | bytes, mode: int, *, owner: tuple[int, int] | None = None
) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        tmp = Path(handle.name)
        try:
            handle.write(content.encode("utf-8") if isinstance(content, str) else content)
            handle.flush()
            os.fchmod(handle.fileno(), mode)
            if owner:
                try:
                    os.fchown(handle.fileno(), *owner)
                except PermissionError:
                    if os.geteuid() == 0:
                        raise
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def _hash_files(paths: list[str]) -> dict[str, str]:
    return {p: hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in paths if Path(p).is_file()}


def _verify_hashes(pre_hashes: dict[str, str]) -> None:
    for path_str, expected in pre_hashes.items():
        path = Path(path_str)
        if not path.is_file():
            raise RuntimeError(f"CONFIG_MISSING:{path_str}")
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != expected:
            raise RuntimeError(f"CONFIG_MODIFIED:{path_str}")


def _poll_health(port: int, target_ver: str | None = None, attempts: int = 30) -> dict[str, Any]:
    for _ in range(attempts):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                ver_ok = target_ver is None or body.get("version") == target_ver
                if body.get("ok") is True and ver_ok and body.get("business_mutations") == "disabled":
                    return body
        except Exception:
            pass
        time.sleep(1)
    raise RuntimeError("HEALTH_VERIFY_FAILED")


def _render_container_env(env: str, image_ref: str, port: int, uid: int, gid: int) -> str:
    return "\n".join(
        [
            f"ENV_NAME={env}",
            f"IMAGE_REF={image_ref}",
            f"LOCAL_PORT={port}",
            f"RUN_UID={uid}",
            f"RUN_GID={gid}",
            "",
        ]
    )


_RELAY_PATH = "/v1/internal/remote-tools/execute"
_RETAINED_TOOL_PATHS = {
    _RELAY_PATH,
    "/v1/internal/consumer-knowledge",
    "/v1/internal/consumer-knowledge/catalogue",
    "/v1/internal/charging-status/dify-read",
    *("/v1/internal/consumer-data/" + cap for cap in ("agent", "knowledge", "status", "billing")),
}


def _location_end(lines, start):
    """仅处理受管模板的逐行 location，遇到嵌套 location 或不完整边界即拒绝。"""
    depth = 1
    for end in range(start + 1, len(lines)):
        code = lines[end].partition("#")[0].strip()
        if re.search(r"\b(?:location|include)\b", code):
            break
        depth += code.count("{") - code.count("}")
        if depth <= 0:
            if depth == 0 and code == "}":
                return end + 1
            break
    raise ValueError("RELEASE_REMOTE_TOOL_LOCATION_MISSING")


def extract_relay_location(template):
    lines = template.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.strip() == f"location = {_RELAY_PATH} {{"]
    if len(starts) != 1:
        raise ValueError("RELEASE_REMOTE_TOOL_LOCATION_MISSING")
    start = starts[0]
    return "".join(lines[start : _location_end(lines, start)])


def _rollback_tool_include(raw):
    """只恢复生成器的外层拒绝规则和精确工具入口；原始备份保持原样。"""
    text = raw.decode()
    lines = text.splitlines(keepends=True)
    wrapper = "location ^~ /v1/internal/ {"
    default = "location ~ ^/v1/internal/ { return 404; }"
    result, kept = [], set()
    opened = closed = deny = False
    i = 0
    while i < len(lines):
        line = lines[i]
        code = line.partition("#")[0].strip()
        if not code:
            pass
        elif code == wrapper and not opened:
            opened = True
        elif not opened or closed:
            raise ValueError("INVALID_TOOL_INGRESS_BACKUP")
        elif code == "}" and deny:
            closed = True
        elif deny:
            raise ValueError("INVALID_TOOL_INGRESS_BACKUP")
        elif code == default:
            deny = True
        elif code.startswith("location ") and code.endswith("{"):
            end = _location_end(lines, i)
            exact = re.fullmatch(r"location\s+=\s+(/[^\s{}]+)\s*\{", code)
            if exact and exact[1] in _RETAINED_TOOL_PATHS:
                if exact[1] in kept:
                    raise ValueError("INVALID_TOOL_INGRESS_BACKUP")
                kept.add(exact[1])
                result.extend(lines[i:end])
            i = end
            continue
        elif not re.fullmatch(
            r"(?:access_log|error_log|client_max_body_size|proxy_[a-z_]+)\s+[^;{}]+;", code
        ):
            raise ValueError("INVALID_TOOL_INGRESS_BACKUP")
        result.append(line)
        i += 1
    if _RELAY_PATH not in kept or not closed:
        raise ValueError("RELEASE_REMOTE_TOOL_LOCATION_MISSING")
    return "".join(result).encode()


def _restore_nginx_backup(
    bak_dir: Path | None, env: str, api_domain: str, *, failed_candidate: bool = False
) -> bool:
    if not bak_dir or not bak_dir.is_dir() or not api_domain:
        return False
    ext_dir = NGINX_VHOST_EXT_BASE / api_domain
    user_files = (
        ("aiops-user-ingress.conf", ext_dir / "aiops-user-ingress.conf"),
        ("environment-user-ingress-proxy.inc", _etc_root(env) / "environment-user-ingress-proxy.inc"),
    )
    tool_file = ("aiops-tool-ingress.conf", ext_dir / "aiops-tool-ingress.conf")

    def marker(name: str) -> Path:
        return bak_dir / f"{name}.applied.sha256"

    def drifted(name: str, dst: Path) -> bool:
        staged = marker(name)
        if not staged.is_file():
            return False
        if dst.is_symlink():
            return True
        if not dst.exists():
            return (bak_dir / name).is_file()
        if not dst.is_file():
            return True
        fingerprint = hashlib.sha256(dst.read_bytes()).hexdigest().encode("ascii")
        return fingerprint != staged.read_bytes().strip()

    # 用户入口与代理 include 成对恢复；单边被接管时不破坏现有依赖。
    restore_user = not failed_candidate or not any(drifted(name, dst) for name, dst in user_files)
    entries = (*user_files, tool_file) if restore_user else (tool_file,)
    if failed_candidate:
        entries = tuple((name, dst) for name, dst in entries if not drifted(name, dst))
    restored = False
    tool_name, _ = tool_file
    tool_src = bak_dir / tool_name
    safe_tool = None
    if tool_file in entries and tool_src.is_file():
        safe_tool = _rollback_tool_include(tool_src.read_bytes())
    for name, dst in entries:
        src = bak_dir / name
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            _write_atomic(
                dst,
                safe_tool if name == tool_name else src.read_bytes(),
                (src.stat().st_mode & 0o777) or 0o644,
            )
            restored = True
        elif failed_candidate and marker(name).is_file() and dst.is_file():
            dst.unlink()
            restored = True
    return restored


def _parse_container_env_image(ctr_env_path: Path) -> str:
    if not ctr_env_path.is_file():
        return ""
    for line in ctr_env_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("IMAGE_REF="):
            return line.split("=", 1)[1].strip()
    return ""


def _table_has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    rows = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    return any(len(row) > 1 and row[1] == column for row in rows)


_IN_FLIGHT_SPECS: tuple[tuple[str, str, str], ...] = (
    ("agent_runs", "state", "SELECT COUNT(*) FROM agent_runs WHERE state IN ('issued', 'running')"),
    ("async_jobs", "status", "SELECT COUNT(*) FROM async_jobs WHERE status IN ('queued', 'running')"),
    (
        "assistant_questions",
        "status",
        "SELECT COUNT(*) FROM assistant_questions WHERE status IN ('queued', 'running')",
    ),
    (
        "health_report_jobs",
        "status",
        "SELECT COUNT(*) FROM health_report_jobs WHERE status IN ('queued', 'running')",
    ),
)


def _zero_in_flight_counts() -> dict[str, int]:
    return {
        "agent_runs": 0,
        "async_jobs": 0,
        "assistant_questions": 0,
        "health_report_jobs": 0,
        "total": 0,
    }


def _count_in_flight_jobs(db_path: Path) -> dict[str, int]:
    """只读统计重启影响的在飞任务；仅在库路径不存在或表缺失时按零处理。"""
    try:
        mode = db_path.lstat().st_mode
    except FileNotFoundError:
        return _zero_in_flight_counts()
    if stat.S_ISLNK(mode):
        mode = db_path.stat().st_mode
    if not stat.S_ISREG(mode):
        raise RuntimeError("IN_FLIGHT_DRAIN_FAILED:db_not_regular")
    wal_path = Path(f"{db_path}-wal")
    shm_path = Path(f"{db_path}-shm")
    # 当 -wal 与 -shm 均不存在（库已干净 checkpoint 且空闲）时附带 immutable=1，
    # 避免 root 侧 ?mode=ro 打开 WAL 模式库时在可写目录遗留 root 属主的 -wal/-shm 文件。
    uri = (
        f"file:{db_path}?mode=ro"
        if (wal_path.exists() or shm_path.exists())
        else f"file:{db_path}?mode=ro&immutable=1"
    )
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=3.0)
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        counts = _zero_in_flight_counts()
        for table, column, sql in _IN_FLIGHT_SPECS:
            if table in tables and _table_has_column(conn, table, column):
                try:
                    row = conn.execute(sql).fetchone()
                    counts[table] = int(row[0]) if row else 0
                except sqlite3.OperationalError as exc:
                    if "no such table" in str(exc).lower():
                        counts[table] = 0
                    else:
                        raise
        counts["total"] = (
            counts["agent_runs"]
            + counts["async_jobs"]
            + counts["assistant_questions"]
            + counts["health_report_jobs"]
        )
        return counts
    finally:
        if conn is not None:
            conn.close()


def _is_sqlite_busy_error(exc: sqlite3.OperationalError) -> bool:
    msg = str(exc).lower()
    if "locked" in msg or "busy" in msg:
        return True
    code = getattr(exc, "sqlite_errorcode", 0)
    return isinstance(code, int) and (code & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def _wait_for_drain(
    db_path: Path,
    *,
    timeout_sec: float = 45.0,
    poll_interval: float = 1.0,
) -> dict[str, int]:
    """在有界窗口内只读轮询等待在飞任务归零；遇 SQLite 锁竞争在窗口内重试，超时 fail-closed。"""
    timeout = max(0.0, float(timeout_sec))
    interval = max(0.001, float(poll_interval))
    deadline = time.monotonic() + timeout
    while True:
        try:
            counts = _count_in_flight_jobs(db_path)
        except sqlite3.OperationalError as exc:
            if _is_sqlite_busy_error(exc):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError("IN_FLIGHT_JOBS_ACTIVE:db_locked=1") from exc
                time.sleep(min(interval, remaining))
                continue
            raise RuntimeError(f"IN_FLIGHT_DRAIN_FAILED:{exc}") from exc
        except (OSError, sqlite3.DatabaseError) as exc:
            raise RuntimeError(f"IN_FLIGHT_DRAIN_FAILED:{exc}") from exc
        if counts["total"] == 0:
            return counts
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return counts
        time.sleep(min(interval, remaining))


def _existing_seed_state(env):
    """冷装只写空的项目运行根；仅暂存目录或拉取镜像用的 docker-config 不算运行状态。"""
    opt, etc, var = _opt_root(env), _etc_root(env), _var_root(env)
    return any(
        p.exists() or p.is_symlink()
        for p in (
            opt / "installed.json",
            opt / "container.env",
            _systemd_unit(env),
            etc / "production.env",
            etc / "runtime",
            etc / "registry",
            etc / "nginx-user-ingress-auth.conf",
            var / "gateway",
            var / "gateway.db",
            var / "keys",
        )
    )


def cmd_probe(payload: dict[str, Any]) -> dict[str, Any]:
    """只读探测客户机容器运行态、/health、Nginx 入口文件与可回滚版本。"""
    env = str(payload["env"])
    api_domain = str(payload.get("api_domain") or "")
    root = _opt_root(env)
    etc = _etc_root(env)
    inst = _read_json(root / "installed.json")
    port = int(inst.get("port") or 8788)
    ctr_env_p = root / "container.env"
    cur_img_ref = _parse_container_env_image(ctr_env_p) or str(inst.get("image_ref") or "")
    runtime_mode = "docker" if (inst.get("runtime_mode") == "docker" or ctr_env_p.is_file()) else "venv"

    docker_bin = shutil.which("docker")
    docker_ok = (
        bool(docker_bin)
        and subprocess.run(
            [docker_bin, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
        ).returncode
        == 0
    )

    health: dict[str, Any] = {}
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as resp:
            health = json.loads(resp.read().decode("utf-8"))
    except Exception:
        health = {}

    uconf_p = (NGINX_VHOST_EXT_BASE / api_domain / "aiops-user-ingress.conf") if api_domain else None
    tconf_p = (NGINX_VHOST_EXT_BASE / api_domain / "aiops-tool-ingress.conf") if api_domain else None
    pinc_p = etc / "environment-user-ingress-proxy.inc"

    prev = inst.get("previous_release")
    prev_out = None
    if isinstance(prev, dict) and prev.get("runtime_mode") == "docker" and prev.get("image_ref"):
        prev_out = prev

    cur_digest = str(inst.get("image_digest") or (cur_img_ref.split("@", 1)[1] if "@" in cur_img_ref else ""))
    return {
        "port": port,
        "runtime_mode": runtime_mode,
        "docker_available": docker_ok,
        "existing_seed_state": _existing_seed_state(env),
        "current_image_ref": cur_img_ref,
        "current_image_digest": cur_digest,
        "current_release_name": cur_digest[:19] if cur_digest else "",
        "installed_version": str(inst.get("version") or ""),
        "installed_revision": str(inst.get("revision") or ""),
        "python_minor": str(inst.get("python") or "3.12") or "3.12",
        "health": health,
        "user_conf": uconf_p.read_text(encoding="utf-8") if uconf_p and uconf_p.is_file() else "",
        "tool_conf": tconf_p.read_text(encoding="utf-8") if tconf_p and tconf_p.is_file() else "",
        "proxy_inc": pinc_p.read_text(encoding="utf-8") if pinc_p.is_file() else "",
        "previous_release": prev_out,
    }


def cmd_pull_verify(payload: dict[str, Any]) -> dict[str, Any]:
    """拉取不可变 @sha256 镜像、非 root 只读校验 __version__，并采集受保护配置哈希。"""
    env = str(payload["env"])
    image_ref = str(payload["image_ref"])
    target_ver = str(payload["target_ver"])
    protected = list(payload.get("protected_paths") or [])

    pre_hashes = _hash_files(protected)
    pw = pwd.getpwnam(f"aiops-access-{env}")
    d_env = _docker_env(env)

    subprocess.run(["docker", "pull", image_ref], env=d_env, check=True)
    smoke_ver = subprocess.check_output(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=32m",
            "--user",
            f"{pw.pw_uid}:{pw.pw_gid}",
            "--security-opt",
            "no-new-privileges:true",
            "--cap-drop",
            "ALL",
            "--entrypoint",
            "/opt/aiops/venv/bin/python",
            image_ref,
            "-c",
            "import aiops_diagnostics; print(aiops_diagnostics.__version__)",
        ],
        env=d_env,
        text=True,
    ).strip()
    if smoke_ver != target_ver:
        raise RuntimeError(f"IMAGE_VERSION_MISMATCH:{smoke_ver}")

    return {
        "pre_hashes": pre_hashes,
        "old_image_ref": _parse_container_env_image(_opt_root(env) / "container.env"),
        "run_uid": pw.pw_uid,
        "run_gid": pw.pw_gid,
    }


def cmd_sync_nginx(payload: dict[str, Any]) -> dict[str, Any]:
    """按需更新受控 Nginx 用户入口与工具入口文件并执行 `nginx -t` 守卫（失败自动回退备份）。"""
    env = str(payload["env"])
    api_domain = str(payload.get("api_domain") or "")
    stage = Path(str(payload["stage_dir"]))
    bak = Path(str(payload["bak_dir"]))
    nginx_bin = _nginx_bin()

    if not api_domain:
        return {"nginx_changed": False, "tool_nginx_changed": False}

    ext_dir = NGINX_VHOST_EXT_BASE / api_domain
    uconf_dst = ext_dir / "aiops-user-ingress.conf"
    tconf_dst = ext_dir / "aiops-tool-ingress.conf"
    pinc_dst = _etc_root(env) / "environment-user-ingress-proxy.inc"
    uconf_new = (stage / "aiops-user-ingress.conf").read_bytes()
    pinc_new = (stage / "environment-user-ingress-proxy.inc").read_bytes()
    tconf_stage = stage / "aiops-tool-ingress.conf"
    has_tconf_stage = tconf_stage.is_file()
    tconf_new = tconf_stage.read_bytes() if has_tconf_stage else b""

    uconf_existed = uconf_dst.is_file()
    pinc_existed = pinc_dst.is_file()
    tconf_existed = tconf_dst.is_file()
    uconf_cur = uconf_dst.read_bytes() if uconf_existed else b""
    pinc_cur = pinc_dst.read_bytes() if pinc_existed else b""
    tconf_cur = tconf_dst.read_bytes() if tconf_existed else b""

    user_changed = (uconf_new != uconf_cur) or (pinc_new != pinc_cur)
    tool_changed = has_tconf_stage and (tconf_new != tconf_cur)
    changed = user_changed or tool_changed
    if not changed:
        subprocess.run([nginx_bin, "-t"], check=True, capture_output=True, text=True)
        return {"nginx_changed": False, "tool_nginx_changed": False}

    ext_dir.mkdir(parents=True, exist_ok=True)
    pinc_dst.parent.mkdir(parents=True, exist_ok=True)
    bak.mkdir(parents=True, exist_ok=True)
    os.chmod(bak, 0o700)
    backed_up: list[str] = []
    if uconf_existed:
        shutil.copy2(uconf_dst, bak / "aiops-user-ingress.conf")
        backed_up.append("aiops-user-ingress.conf")
    if pinc_existed:
        shutil.copy2(pinc_dst, bak / "environment-user-ingress-proxy.inc")
        backed_up.append("environment-user-ingress-proxy.inc")
    if has_tconf_stage and tconf_existed:
        shutil.copy2(tconf_dst, bak / "aiops-tool-ingress.conf")
        _rollback_tool_include(tconf_cur)
        backed_up.append("aiops-tool-ingress.conf")

    applied: list[str] = []
    for selected, existed, dst, content in (
        (user_changed, uconf_existed, uconf_dst, uconf_new),
        (user_changed, pinc_existed, pinc_dst, pinc_new),
        (tool_changed, tconf_existed, tconf_dst, tconf_new),
    ):
        if not selected:
            continue
        if existed or (not dst.exists() and not dst.is_symlink()):
            staged = bak / f"{dst.name}.applied.sha256"
            _write_atomic(staged, hashlib.sha256(content).hexdigest() + "\n", 0o600)
            applied.append(dst.name)
        _write_atomic(dst, content, 0o644)
    _write_atomic(
        bak / "nginx-backup-manifest.json",
        json.dumps({"backed_up": backed_up, "applied": applied}, sort_keys=True) + "\n",
        0o600,
    )
    chk = subprocess.run([nginx_bin, "-t"], capture_output=True, text=True)
    if chk.returncode != 0:
        _restore_nginx_backup(bak, env, api_domain, failed_candidate=True)
        raise RuntimeError("NGINX_TEST_FAILED")
    return {"nginx_changed": True, "tool_nginx_changed": tool_changed}


def cmd_switch(payload: dict[str, Any]) -> dict[str, Any]:
    """在飞排空守卫后原子切换 `container.env` 与直跑 systemd unit、重启核验 /health，失败自动回退。"""
    env = str(payload["env"])
    port = int(payload["port"])
    bak_dir = Path(str(payload["bak_dir"]))
    stage = Path(str(payload["stage_dir"]))
    api_domain = str(payload.get("api_domain") or "")
    target_ver = str(payload["target_ver"])
    target_rev = str(payload["target_rev"])
    target_tag = str(payload["target_tag"])
    image_ref = str(payload["image_ref"])
    image_digest = str(payload["image_digest"])
    uid = int(payload["run_uid"])
    gid = int(payload["run_gid"])
    nginx_changed = bool(payload.get("nginx_changed"))
    pre_hashes = dict(payload.get("pre_hashes") or {})
    force_drain = bool(payload.get("force_drain", False))
    drain_timeout_sec = float(payload.get("drain_timeout_sec", 45))
    drain_poll_interval = float(payload.get("drain_poll_interval", 1.0))

    def _abort_before_switch() -> None:
        if nginx_changed and _restore_nginx_backup(bak_dir, env, api_domain, failed_candidate=True):
            nb = _nginx_bin()
            subprocess.run([nb, "-t"], check=False)
            subprocess.run([nb, "-s", "reload"], check=False)
        shutil.rmtree(stage, ignore_errors=True)

    if not force_drain:
        try:
            in_flight = _wait_for_drain(
                _var_root(env) / "gateway" / "gateway.db",
                timeout_sec=drain_timeout_sec,
                poll_interval=drain_poll_interval,
            )
        except RuntimeError:
            _abort_before_switch()
            raise
        if in_flight["total"] > 0:
            _abort_before_switch()
            detail = (
                f"IN_FLIGHT_JOBS_ACTIVE:agent_runs={in_flight['agent_runs']},"
                + f"async_jobs={in_flight['async_jobs']},"
                + f"assistant_questions={in_flight['assistant_questions']},"
                + f"health_report_jobs={in_flight['health_report_jobs']}"
            )
            raise RuntimeError(detail)

    root = _opt_root(env)
    svc = f"aiops-access-{env}.service"
    unit_p = _systemd_unit(env)
    inst_f = root / "installed.json"
    ctr_env_p = root / "container.env"
    old_inst = _read_json(inst_f)
    old_img_ref = str(payload.get("old_image_ref") or old_inst.get("image_ref") or "")

    bak_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(bak_dir, 0o700)
    unit_bak = bak_dir / f"{svc}.bak"
    if unit_p.is_file():
        shutil.copy2(unit_p, unit_bak)
    ctr_bak = bak_dir / "container.env.bak"
    if ctr_env_p.is_file():
        shutil.copy2(ctr_env_p, ctr_bak)

    nginx_bin = _nginx_bin()
    container_mutated = False
    manifest_path = _etc_root(env) / "runtime/operator-manifest.json"
    manifest_backup = bak_dir / "operator-manifest.json.bak"
    manifest_changed = False
    receipt_file = manifest_path.with_name("installed-receipt.json")
    receipt_backup = bak_dir / "installed-receipt.json.bak"
    if receipt_file.is_symlink():
        raise RuntimeError("INSTALLATION_RECEIPT_PATH_INVALID")
    receipt = _read_json(receipt_file) if receipt_file.exists() else None
    if receipt is not None:
        _write_atomic(receipt_backup, receipt_file.read_bytes(), 0o600)

    def _auto_rollback() -> None:
        if receipt is not None:
            _write_atomic(receipt_file, receipt_backup.read_bytes(), 0o600, owner=(uid, gid))
        if manifest_changed:
            _write_atomic(manifest_path, manifest_backup.read_bytes(), 0o600, owner=(uid, gid))
        if ctr_bak.is_file():
            shutil.copy2(ctr_bak, ctr_env_p)
        if unit_bak.is_file():
            shutil.copy2(unit_bak, unit_p)
            subprocess.run(["systemctl", "daemon-reload"], check=False)
        if old_inst:
            _write_atomic(inst_f, json.dumps(old_inst, ensure_ascii=False) + "\n", 0o600)
        if nginx_changed and _restore_nginx_backup(bak_dir, env, api_domain, failed_candidate=True):
            subprocess.run([nginx_bin, "-t"], check=False)
            subprocess.run([nginx_bin, "-s", "reload"], check=False)
        if container_mutated:
            subprocess.run(["systemctl", "restart", svc], check=False)

    try:
        defs_path = stage / "operator-tools-defs.json"
        if defs_path.is_file() and manifest_path.is_file():
            new_tools = json.loads(defs_path.read_bytes())
            if (
                not isinstance(new_tools, list)
                or not new_tools
                or not all(
                    isinstance(item, dict)
                    and all(
                        isinstance(item.get(key), str) and item[key].strip()
                        for key in ("name", "description", "input_schema")
                    )
                    for item in new_tools
                )
            ):
                raise ValueError("OPERATOR_TOOL_DEFS_INVALID")
            if manifest_path.is_symlink():
                raise ValueError("OPERATOR_MANIFEST_PATH_INVALID")
            original = manifest_path.read_bytes()
            manifest = json.loads(original)
            if (
                receipt is not None
                and receipt["runtime_files"]["operator-manifest.json"] != hashlib.sha256(original).hexdigest()
            ):
                raise ValueError("INSTALLATION_RECEIPT_DRIFT")
            if manifest.get("tools") != new_tools:
                _write_atomic(manifest_backup, original, 0o600)
                manifest["tools"] = new_tools
                _write_atomic(
                    manifest_path, json.dumps(manifest, ensure_ascii=False) + "\n", 0o600, owner=(uid, gid)
                )
                manifest_changed = True
        ctr_env_txt = _render_container_env(env, image_ref, port, uid, gid)
        _write_atomic(ctr_env_p, ctr_env_txt, 0o644)

        new_unit = (stage / svc).read_bytes()
        cur_unit = unit_p.read_bytes() if unit_p.is_file() else b""
        if new_unit != cur_unit:
            _write_atomic(unit_p, new_unit, 0o644)
            subprocess.run(["systemctl", "daemon-reload"], check=True)

        new_inst = dict(old_inst)
        new_inst.update(
            {
                "runtime_mode": "docker",
                "release": image_digest[:19],
                "version": target_ver,
                "revision": target_rev,
                "tag": target_tag,
                "image_ref": image_ref,
                "image_digest": image_digest,
            }
        )
        if old_inst.get("runtime_mode") == "docker" and old_img_ref:
            nginx_backup_files: list[str] = []
            nginx_applied_files: list[str] = []
            if nginx_changed:
                manifest_bak = bak_dir / "nginx-backup-manifest.json"
                if not manifest_bak.is_symlink() and manifest_bak.is_file():
                    manifest_doc = json.loads(manifest_bak.read_text(encoding="utf-8"))
                    nginx_backup_files = list(manifest_doc.get("backed_up") or [])
                    nginx_applied_files = list(manifest_doc.get("applied") or [])
                else:
                    for name in (
                        "aiops-user-ingress.conf",
                        "environment-user-ingress-proxy.inc",
                        "aiops-tool-ingress.conf",
                    ):
                        if (bak_dir / name).is_file():
                            nginx_backup_files.append(name)
                        if (bak_dir / f"{name}.applied.sha256").is_file():
                            nginx_applied_files.append(name)
            new_inst["previous_release"] = {
                "runtime_mode": "docker",
                "version": str(old_inst.get("version") or ""),
                "revision": str(old_inst.get("revision") or ""),
                "image_ref": old_img_ref,
                "image_digest": str(old_inst.get("image_digest") or ""),
                "nginx_backup_dir": str(bak_dir) if nginx_changed else "",
                "nginx_backup_files": nginx_backup_files,
                "nginx_applied_files": nginx_applied_files,
                "manifest_backup_path": str(manifest_backup) if manifest_changed else "",
                "receipt_backup_path": str(receipt_backup) if receipt is not None else "",
                "tag": old_inst.get("tag", ""),
                "unit_backup_path": str(unit_bak) if unit_bak.is_file() else "",
                "recorded_at": time.time(),
            }

        _write_atomic(inst_f, json.dumps(new_inst, ensure_ascii=False, indent=2) + "\n", 0o600)
        if receipt is not None:
            receipt.update(version=target_ver, revision=target_rev, tag=target_tag, image_digest=image_digest)
            if manifest_changed:
                receipt["runtime_files"]["operator-manifest.json"] = hashlib.sha256(
                    manifest_path.read_bytes()
                ).hexdigest()
            _write_atomic(receipt_file, json.dumps(receipt), 0o600, owner=(uid, gid))
        container_mutated = True
        subprocess.run(["systemctl", "restart", svc], check=True)
        health = _poll_health(port, target_ver=target_ver)
        if nginx_changed:
            subprocess.run([nginx_bin, "-s", "reload"], check=True)
        _verify_hashes(pre_hashes)
        # 切换与核验全绿后再清理旧版 run-container.sh，确保自动回滚时旧 systemd unit 仍可用
        (root / "run-container.sh").unlink(missing_ok=True)
        shutil.rmtree(stage, ignore_errors=True)
        return {
            "ok": True,
            "untouched_config_verified": True,
            "health": health,
            "operator_manifest_changed": manifest_changed,
        }
    except Exception as exc:
        _auto_rollback()
        shutil.rmtree(stage, ignore_errors=True)
        raise SystemExit(f"AUTO_ROLLED_BACK:{exc}") from exc


def cmd_rollback(payload: dict[str, Any]) -> dict[str, Any]:
    """一键安全回滚至上一已验证 OCI 容器镜像摘要并恢复 Nginx 备份。"""
    env = str(payload["env"])
    port = int(payload["port"])
    api_domain = str(payload.get("api_domain") or "")
    protected = list(payload.get("protected_paths") or [])

    root = _opt_root(env)
    svc = f"aiops-access-{env}.service"
    inst_f = root / "installed.json"
    inst = _read_json(inst_f)
    prev = inst.get("previous_release")
    if not isinstance(prev, dict) or prev.get("runtime_mode") != "docker":
        raise RuntimeError("PREVIOUS_RELEASE_MISSING")

    prev_img = str(prev.get("image_ref") or "").strip()
    target_ver = str(prev.get("version") or "").strip()
    if not prev_img or not target_ver:
        raise RuntimeError("PREVIOUS_RELEASE_MISSING")

    d_env = _docker_env(env)
    insp = subprocess.run(["docker", "image", "inspect", prev_img], env=d_env, capture_output=True)
    if insp.returncode != 0:
        subprocess.run(["docker", "pull", prev_img], env=d_env, check=True)

    bak_raw = str(prev.get("nginx_backup_dir") or "").strip()
    if bak_raw:
        bak_p = Path(bak_raw)
        if not api_domain or bak_p.is_symlink() or not bak_p.is_dir():
            raise RuntimeError("NGINX_BACKUP_MISSING")
        allowed_ingress = {
            "aiops-user-ingress.conf",
            "environment-user-ingress-proxy.inc",
            "aiops-tool-ingress.conf",
        }
        if "nginx_backup_files" in prev:
            req_files = prev.get("nginx_backup_files")
            req_applied = prev.get("nginx_applied_files") or []
            if (
                not isinstance(req_files, list)
                or not isinstance(req_applied, list)
                or any(name not in allowed_ingress for name in req_files)
                or any(name not in allowed_ingress for name in req_applied)
            ):
                raise RuntimeError("NGINX_BACKUP_MISSING")
            for name in req_files:
                candidate = bak_p / name
                if candidate.is_symlink() or not candidate.is_file():
                    raise RuntimeError("NGINX_BACKUP_MISSING")
            for name in req_applied:
                marker_p = bak_p / f"{name}.applied.sha256"
                if marker_p.is_symlink() or not marker_p.is_file():
                    raise RuntimeError("NGINX_BACKUP_MISSING")
        else:
            has_any = any(
                (not (bak_p / name).is_symlink() and (bak_p / name).is_file())
                or (
                    not (bak_p / f"{name}.applied.sha256").is_symlink()
                    and (bak_p / f"{name}.applied.sha256").is_file()
                )
                for name in allowed_ingress
            )
            tool_live = NGINX_VHOST_EXT_BASE / api_domain / "aiops-tool-ingress.conf"
            tool_backed = (
                not (bak_p / "aiops-tool-ingress.conf").is_symlink()
                and (bak_p / "aiops-tool-ingress.conf").is_file()
            )
            tool_marked = (
                not (bak_p / "aiops-tool-ingress.conf.applied.sha256").is_symlink()
                and (bak_p / "aiops-tool-ingress.conf.applied.sha256").is_file()
            )
            if not has_any or ((tool_live.exists() or tool_marked) and not tool_backed):
                raise RuntimeError("NGINX_BACKUP_MISSING")
        tool_bak = bak_p / "aiops-tool-ingress.conf"
        if tool_bak.is_symlink():
            raise RuntimeError("NGINX_BACKUP_MISSING")
        if tool_bak.is_file():
            _rollback_tool_include(tool_bak.read_bytes())

    pre_hashes = _hash_files(protected)
    pw = pwd.getpwnam(f"aiops-access-{env}")
    if prev.get("receipt_backup_path"):
        backup = Path(prev["receipt_backup_path"])
        if backup.is_symlink() or not backup.is_file():
            raise RuntimeError("INSTALLATION_RECEIPT_BACKUP_MISSING")
        _write_atomic(
            _etc_root(env) / "runtime/installed-receipt.json",
            backup.read_bytes(),
            0o600,
            owner=(pw.pw_uid, pw.pw_gid),
        )
    manifest_restored = False
    if prev.get("manifest_backup_path"):
        backup = Path(prev["manifest_backup_path"])
        if backup.is_symlink() or not backup.is_file():
            raise RuntimeError("OPERATOR_MANIFEST_BACKUP_MISSING")
        _write_atomic(
            _etc_root(env) / "runtime/operator-manifest.json",
            backup.read_bytes(),
            0o600,
            owner=(pw.pw_uid, pw.pw_gid),
        )
        manifest_restored = True

    _write_atomic(
        root / "container.env", _render_container_env(env, prev_img, port, pw.pw_uid, pw.pw_gid), 0o644
    )

    unit_restored = False
    unit_bak_raw = str(prev.get("unit_backup_path") or "").strip()
    if unit_bak_raw:
        unit_bak_p = Path(unit_bak_raw)
        if not unit_bak_p.is_symlink() and unit_bak_p.is_file():
            unit_p = _systemd_unit(env)
            old_unit_bytes = unit_bak_p.read_bytes()
            cur_unit_bytes = unit_p.read_bytes() if unit_p.is_file() else b""
            if old_unit_bytes != cur_unit_bytes:
                _write_atomic(unit_p, old_unit_bytes, 0o644)
                subprocess.run(["systemctl", "daemon-reload"], check=True)
                unit_restored = True

    ngx_restored = _restore_nginx_backup(Path(bak_raw) if bak_raw else None, env, api_domain)
    nginx_bin = _nginx_bin()
    if ngx_restored:
        subprocess.run([nginx_bin, "-t"], check=True)

    prev_digest = str(prev.get("image_digest") or (prev_img.split("@", 1)[1] if "@" in prev_img else ""))
    new_inst = dict(inst)
    new_inst.update(
        {
            "runtime_mode": "docker",
            "release": prev_digest[:19],
            "image_ref": prev_img,
            "image_digest": prev_digest,
            "version": target_ver,
            "revision": str(prev.get("revision") or ""),
            "previous_release": None,
        }
    )
    _write_atomic(inst_f, json.dumps(new_inst, ensure_ascii=False, indent=2) + "\n", 0o600)
    subprocess.run(["systemctl", "restart", svc], check=True)
    _poll_health(port, target_ver=target_ver)
    if ngx_restored:
        subprocess.run([nginx_bin, "-s", "reload"], check=True)
    _verify_hashes(pre_hashes)
    return {
        "ok": True,
        "to_version": target_ver,
        "runtime_mode": "docker",
        "nginx_restored": ngx_restored,
        "manifest_restored": manifest_restored,
        "unit_restored": unit_restored,
        "untouched_config_verified": True,
    }


def _bundle_receipt(archive, env, version, revision, tag, image_digest):
    import tarfile

    required = {
        "runtime/" + name
        for name in (
            "registrations.json",
            "operator-manifest.json",
            "operator-profiles.json",
            "consumer-targets.json",
            "knowledge-delegation.json",
            "gateway-seed.json",
        )
    } | {"registry/environment.json"}
    if not 0 < archive.stat().st_size <= 8 * 1024**2:
        raise ValueError("INVALID_RUNTIME_BUNDLE")
    seen, members = set(), {}
    with tarfile.open(archive, "r:") as bundle:
        for item in bundle:
            name = item.name
            key_file = name.startswith("dify-keys/") and name.endswith(".key") and len(Path(name).parts) == 2
            if (
                name in seen
                or (name not in required and not key_file)
                or not item.isfile()
                or item.mode & 0o777 != 0o600
                or not 0 < item.size <= 2**20
            ):
                raise ValueError("INVALID_RUNTIME_BUNDLE")
            seen.add(name)
            if name.startswith("runtime/"):
                members[name.removeprefix("runtime/")] = hashlib.file_digest(
                    bundle.extractfile(item), "sha256"
                ).hexdigest()
    if not required <= seen:
        raise ValueError("INVALID_RUNTIME_BUNDLE")
    return {
        "schema": 1,
        "runtime_mode": "docker",
        "environment": env,
        "version": version,
        "revision": revision,
        "tag": tag,
        "image_digest": image_digest,
        "runtime_files": members,
        "runtime_bundle_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
    }


def cmd_cold_install(payload: dict[str, Any]) -> dict[str, Any]:
    """全新客户机容器原生冷装（拉取 @sha256、初始化只读权限目录、容器内种库并启动服务）。"""
    env = str(payload["env"])
    port = int(payload["port"])
    image_ref = str(payload["image_ref"])
    image_digest = str(payload["image_digest"])
    rev = str(payload.get("revision") or "")
    tag = str(payload.get("tag") or "")
    stage = Path(str(payload["stage_dir"]))

    seed_contract = payload.get("native_seed_contract")
    if _existing_seed_state(env):
        raise RuntimeError("ENVIRONMENT_EXISTING_RUNTIME_REQUIRES_MANAGED_UPGRADE")
    version_check = "import aiops_diagnostics; print(aiops_diagnostics.__version__)"
    if type(seed_contract) is not int or seed_contract != 3:
        raise RuntimeError("ENVIRONMENT_UPGRADE_REQUIRED_FOR_NATIVE_SEED")
    version_check = (
        "from aiops_diagnostics.onboarding.wizard_target_seed import NATIVE_SEED_CONTRACT; "
        "import sys; NATIVE_SEED_CONTRACT == 3 or "
        "sys.exit('ENVIRONMENT_UPGRADE_REQUIRED_FOR_NATIVE_SEED'); "
    ) + version_check

    svc_user = f"aiops-access-{env}"
    if subprocess.run(["id", "-u", svc_user], capture_output=True).returncode != 0:
        subprocess.run(
            ["useradd", "--system", "--no-create-home", "--shell", "/usr/sbin/nologin", svc_user],
            check=True,
        )
    pw = pwd.getpwnam(svc_user)
    uid, gid = pw.pw_uid, pw.pw_gid
    d_env = _docker_env(env)

    subprocess.run(["docker", "pull", image_ref], env=d_env, check=True)
    ver = subprocess.check_output(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=32m",
            "--user",
            f"{uid}:{gid}",
            "--security-opt",
            "no-new-privileges:true",
            "--cap-drop",
            "ALL",
            "--entrypoint",
            "/opt/aiops/venv/bin/python",
            image_ref,
            "-c",
            version_check,
        ],
        env=d_env,
        text=True,
    ).strip()

    cfg_root = _etc_root(env)
    var_root = _var_root(env)
    opt_root = _opt_root(env)
    for d in (cfg_root / "runtime", cfg_root / "registry", var_root / "keys", var_root / "gateway", opt_root):
        d.mkdir(parents=True, exist_ok=True)
    os.chmod(cfg_root, 0o755)
    os.chmod(opt_root, 0o755)

    receipt = _bundle_receipt(stage / "runtime-bundle.tar", env, ver, rev, tag, image_digest)
    subprocess.run(["tar", "-xf", str(stage / "runtime-bundle.tar"), "-C", str(cfg_root)], check=True)
    dify_keys = cfg_root / "dify-keys"
    if dify_keys.is_dir():
        for item in dify_keys.iterdir():
            shutil.move(str(item), str(var_root / "keys" / item.name))
        dify_keys.rmdir()

    _write_atomic(
        cfg_root / "nginx-user-ingress-auth.conf",
        (stage / "nginx-user-ingress-auth.conf").read_bytes(),
        0o600,
    )
    _write_atomic(cfg_root / "production.env", (stage / "template.env").read_bytes(), 0o600)
    os.chown(cfg_root / "production.env", uid, gid)

    for private_dir in (
        cfg_root / "runtime",
        cfg_root / "registry",
        var_root,
        var_root / "keys",
        var_root / "gateway",
    ):
        os.chmod(private_dir, 0o700)
        os.chown(private_dir, uid, gid)
        for child in private_dir.rglob("*"):
            os.chown(child, uid, gid)
            os.chmod(child, 0o700 if child.is_dir() else 0o600)

    seed_code = (
        "import json; "
        "from aiops_diagnostics.onboarding.wizard_provision import seed_target_gateway_db; "
        f"seed_target_gateway_db('{var_root}/gateway/gateway.db', "
        f"json.loads(open('{cfg_root}/runtime/gateway-seed.json').read()))"
    )
    subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=32m",
            "--user",
            f"{uid}:{gid}",
            "--security-opt",
            "no-new-privileges:true",
            "--cap-drop",
            "ALL",
            "-v",
            f"{cfg_root}/runtime:{cfg_root}/runtime:ro",
            "-v",
            f"{var_root}:{var_root}:rw",
            "--entrypoint",
            "/opt/aiops/venv/bin/python",
            image_ref,
            "-c",
            seed_code,
        ],
        env=d_env,
        check=True,
    )
    for child in (var_root / "gateway").rglob("*"):
        os.chown(child, uid, gid)

    receipt["config_sha256"] = hashlib.sha256((stage / "template.env").read_bytes()).hexdigest()
    receipt["registry_sha256"] = hashlib.sha256(
        (cfg_root / "registry/environment.json").read_bytes()
    ).hexdigest()
    _write_atomic(cfg_root / "runtime/installed-receipt.json", json.dumps(receipt), 0o600, owner=(uid, gid))
    svc = f"aiops-access-{env}.service"
    _write_atomic(opt_root / "container.env", _render_container_env(env, image_ref, port, uid, gid), 0o644)
    _write_atomic(_systemd_unit(env), (stage / svc).read_bytes(), 0o644)
    _write_atomic(
        opt_root / "installed.json",
        json.dumps(
            {
                "schema": 1,
                "runtime_mode": "docker",
                "environment": env,
                "port": port,
                "user": svc_user,
                "version": ver,
                "revision": rev,
                "tag": tag,
                "image_ref": image_ref,
                "image_digest": image_digest,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        0o600,
    )
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "enable", svc], check=False, capture_output=True)
    subprocess.run(["systemctl", "restart", svc], check=True)
    health = _poll_health(port, target_ver=ver)
    shutil.rmtree(stage, ignore_errors=True)
    return {"ok": True, "version": ver, "health": health}


_COMMANDS = {
    "probe": cmd_probe,
    "pull-verify": cmd_pull_verify,
    "sync-nginx": cmd_sync_nginx,
    "switch": cmd_switch,
    "rollback": cmd_rollback,
    "cold-install": cmd_cold_install,
}


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 2 or args[0] not in _COMMANDS:
        raise SystemExit(f"用法: host_release_agent.py <{'|'.join(_COMMANDS)}> <json_payload>")
    payload = json.loads(args[1])
    out = _COMMANDS[args[0]](payload)
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
