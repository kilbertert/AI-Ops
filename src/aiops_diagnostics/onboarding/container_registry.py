"""客户机 Gateway OCI 容器镜像注册表抽象、摘要校验与安全运行契约（ADR-0363）。

设计约束：
- 严格要求不可变摘要引用 `<registry>/<repo>@sha256:<64hex>`，禁止 `:latest` 或仅 tag 引用；
- 阿里云 ACR 拉取凭据保存在控制面 `0600` 私有文件 `registry-config.json` 与客户机隔离目录
  `/etc/aiops-access-<env>/docker-config/config.json`，严禁覆盖客户 `/root/.docker/config.json`；
- 容器必须以 `--network host`、`--read-only`、项目专属非 root `--user <uid>:<gid>` 运行，
  使既有 `production.env` 与宿主 `127.0.0.1` Redis/`tsdata`/Nginx 保持零配置改动。
"""

from __future__ import annotations

import base64
import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from aiops_diagnostics.common.private_files import (
    ensure_private_directory,
    validate_private_file,
    write_private_text,
)

REGISTRY_CONFIG_SCHEMA = "aiops-container-registry/1"
IMAGE_METADATA_SCHEMA = "aiops-gateway-image/1"

_IMAGE_REF_RE = re.compile(
    r"^(?P<registry>[A-Za-z0-9][A-Za-z0-9._-]*(?::[0-9]{1,5})?)/"
    r"(?P<repo>[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)*)"
    r"@(?P<digest>sha256:[0-9a-f]{64})$"
)
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_REGISTRY_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(?::[0-9]{1,5})?$")
_REPO_PATH_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]*(?::[0-9]{1,5})?/"
    r"[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)*$"
)
_ENV_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_RELEASE_TAG_RE = re.compile(r"^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")

_GITHUB_IMAGE_CACHE: dict[str, tuple[float, dict[str, Any] | None]] = {}
_GITHUB_CACHE_TTL_SEC = 180.0


class ContainerRegistryRefused(ValueError):
    """OCI 镜像摘要、注册表配置或容器运行时契约不合法的稳定错误码异常。"""


def validate_image_ref(image_ref: str) -> tuple[str, str, str]:
    """严格校验不可变 OCI 镜像引用 `<registry>/<repo>@sha256:<64hex>`。"""
    if not isinstance(image_ref, str):
        raise ContainerRegistryRefused("ENVIRONMENT_IMAGE_REF_INVALID")
    candidate = image_ref.strip()
    if not candidate or any(ch.isspace() for ch in candidate):
        raise ContainerRegistryRefused("ENVIRONMENT_IMAGE_REF_INVALID")
    matched = _IMAGE_REF_RE.fullmatch(candidate)
    if matched is None:
        raise ContainerRegistryRefused("ENVIRONMENT_IMAGE_REF_INVALID")
    return matched.group("registry"), matched.group("repo"), matched.group("digest")


def is_valid_image_ref(image_ref: Any) -> bool:
    try:
        validate_image_ref(str(image_ref))
    except ContainerRegistryRefused:
        return False
    return True


def is_valid_digest(digest: Any) -> bool:
    return isinstance(digest, str) and bool(_DIGEST_RE.fullmatch(digest.strip()))


def parse_registry_config_bytes(raw: bytes) -> dict[str, Any] | None:
    """解析并校验 `registry-config.json`（含空则退回 None）；不外泄密码字段给日志。"""
    if not raw.strip():
        return None
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContainerRegistryRefused("ENVIRONMENT_REGISTRY_CONFIG_INVALID") from exc
    if not isinstance(body, dict) or body.get("schema") != REGISTRY_CONFIG_SCHEMA:
        raise ContainerRegistryRefused("ENVIRONMENT_REGISTRY_CONFIG_INVALID")
    repository = str(body.get("repository") or "").strip()
    registry = str(body.get("registry") or "").strip()
    if not registry and "/" in repository:
        registry = repository.split("/", 1)[0]
    if not _REGISTRY_HOST_RE.fullmatch(registry) or not _REPO_PATH_RE.fullmatch(repository):
        raise ContainerRegistryRefused("ENVIRONMENT_REGISTRY_CONFIG_INVALID")
    return {
        "schema": REGISTRY_CONFIG_SCHEMA,
        "registry": registry,
        "repository": repository,
        "pull_username": str(body.get("pull_username") or "").strip(),
        "pull_password": str(body.get("pull_password") or ""),
        "updated_at": str(body.get("updated_at") or ""),
    }


def load_registry_config(path: Path) -> dict[str, Any] | None:
    """从控制面私有目录读取并验证 `registry-config.json` 权限及内容。"""
    if not path.is_file():
        return None
    validate_private_file(path)
    return parse_registry_config_bytes(path.read_bytes())


def render_customer_docker_config_json(cfg: dict[str, Any] | None) -> str | None:
    """当配置包含独立拉取凭据时生成隔离 `DOCKER_CONFIG/config.json`，否则返回 None。"""
    if not isinstance(cfg, dict):
        return None
    registry = str(cfg.get("registry") or "").strip()
    user = str(cfg.get("pull_username") or "").strip()
    password = str(cfg.get("pull_password") or "")
    if not registry or not user or not password:
        return None
    if not _REGISTRY_HOST_RE.fullmatch(registry) or "\n" in user or "\n" in password:
        raise ContainerRegistryRefused("ENVIRONMENT_REGISTRY_CONFIG_INVALID")
    token = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
    doc = {"auths": {registry: {"auth": token}}}
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def render_container_env(env: str, image_ref: str, local_port: int, uid: int, gid: int) -> str:
    """生成 `/opt/aiops-access-<env>/container.env`（零密钥、锁死不可变镜像摘要）。"""
    env_clean = env.strip().lower()
    if not _ENV_ID_RE.fullmatch(env_clean):
        raise ContainerRegistryRefused("ENVIRONMENT_WIZARD_INVALID")
    validate_image_ref(image_ref)
    if not isinstance(local_port, int) or local_port <= 0 or local_port > 65535:
        raise ContainerRegistryRefused("ENVIRONMENT_PORT_INVALID")
    if uid <= 0 or gid <= 0:
        raise ContainerRegistryRefused("ENVIRONMENT_UID_INVALID")
    return "\n".join(
        [
            f"ENV_NAME={env_clean}",
            f"IMAGE_REF={image_ref.strip()}",
            f"LOCAL_PORT={local_port}",
            f"RUN_UID={uid}",
            f"RUN_GID={gid}",
            "",
        ]
    )


def render_container_systemd_unit(env: str) -> str:
    """生成直跑 Docker 容器的平铺 systemd unit（EnvironmentFile 注入，无需中间壳脚本）。"""
    env_clean = env.strip().lower()
    if not _ENV_ID_RE.fullmatch(env_clean):
        raise ContainerRegistryRefused("ENVIRONMENT_WIZARD_INVALID")
    ctr = f"aiops-access-{env_clean}"
    etc_dir = f"/etc/aiops-access-{env_clean}"
    var_dir = f"/var/lib/aiops-access-{env_clean}"
    opt_dir = f"/opt/aiops-access-{env_clean}"
    docker_cmd = " ".join(
        [
            "/usr/bin/docker run --rm",
            f"--name {ctr}",
            "--network host",
            "--user ${RUN_UID}:${RUN_GID}",
            "--read-only",
            "--tmpfs /tmp:rw,noexec,nosuid,size=64m",
            "--security-opt no-new-privileges:true",
            "--cap-drop ALL",
            "--memory 384m --cpus 0.5 --pids-limit 64",
            f"-v {etc_dir}:{etc_dir}:ro",
            f"-v {var_dir}:{var_dir}:rw",
            "-e LANG=C.UTF-8",
            "-e PYTHONNOUSERSITE=1",
            f"-e AIOPS_HOME={var_dir}",
            f"-e AIOPS_DATA_HOME={var_dir}",
            f"-e AIOPS_CONFIG_HOME={var_dir}/config",
            f"-e AIOPS_AGENT_RUN_ROOT={var_dir}/runs",
            f"-e AIOPS_GATEWAY_DATABASE_FILE={var_dir}/gateway/gateway.db",
            f"-e AIOPS_GATEWAY_CHAT_ROUTE_BINDINGS_FILE={var_dir}/gateway/gateway.db",
            f"-e AIOPS_GATEWAY_CHAT_DIFY_KEY_DIR={var_dir}/keys",
            f"-e AIOPS_GATEWAY_SERVER_CONFIG_FILE={etc_dir}/production.env",
            f"-e AIOPS_GATEWAY_ENVIRONMENT={env_clean}",
            "-e AIOPS_GATEWAY_ROLE=customer-edge",
            "${IMAGE_REF}",
            "serve --host 127.0.0.1 --port ${LOCAL_PORT}",
        ]
    )
    return "\n".join(
        [
            "[Unit]",
            f"Description=AI-Ops managed access {env_clean} (OCI container)",
            "After=network-online.target docker.service",
            "Wants=network-online.target",
            "Requires=docker.service",
            "",
            "[Service]",
            f"EnvironmentFile={opt_dir}/container.env",
            f"ExecStartPre=-/usr/bin/docker rm -f {ctr}",
            f"ExecStart={docker_cmd}",
            f"ExecStop=/usr/bin/docker stop -t 15 {ctr}",
            "Restart=on-failure",
            "RestartSec=3",
            "TimeoutStopSec=25",
            "",
            "[Install]",
            "WantedBy=multi-user.target",
            "",
        ]
    )


def render_control_plane_passwd(run_uid: int, run_gid: int, env: str = "41") -> str:
    """生成控制面 OCI 容器最小只读 `/etc/passwd` 映射（仅含 root/nobody/服务账号，满足 OpenSSH getpwuid）。"""
    env_clean = env.strip().lower()
    if not _ENV_ID_RE.fullmatch(env_clean):
        raise ContainerRegistryRefused("ENVIRONMENT_WIZARD_INVALID")
    if isinstance(run_uid, bool) or isinstance(run_gid, bool) or run_uid < 1 or run_gid < 1:
        raise ContainerRegistryRefused("ENVIRONMENT_WIZARD_INVALID")
    user = f"aiops{env_clean}"
    var_dir = f"/var/lib/aiops-{env_clean}"
    return "\n".join(
        [
            "root:x:0:0:root:/root:/usr/sbin/nologin",
            "nobody:x:65534:65534:nobody:/nonexistent:/usr/sbin/nologin",
            f"{user}:x:{run_uid}:{run_gid}:AI-Ops Control Plane:{var_dir}:/usr/sbin/nologin",
            "",
        ]
    )


def render_control_plane_container_env(
    env: str,
    image_ref: str,
    local_port: int,
    uid: int,
    gid: int,
    *,
    role: str = "control-plane",
) -> str:
    """生成控制面 `/opt/aiops-<env>/container.env`（零密钥、锁死不可变镜像摘要并声明默认控制面角色）。"""
    role_clean = role.strip().lower()
    if role_clean not in {"control-plane", "compat"}:
        raise ContainerRegistryRefused("ENVIRONMENT_WIZARD_INVALID")
    base = render_container_env(env, image_ref, local_port, uid, gid)
    return base + f"AIOPS_GATEWAY_ROLE={role_clean}\n"


def render_control_plane_systemd_unit(env: str = "41") -> str:
    """生成控制面 Gateway（默认 41）同构平铺 OCI 容器 systemd unit（ADR-0382）。

    双平面运行边界：
    - 容器内进程（`host_enrollment` / `wizard_runtime` / `remote_app_management`）所需的
      `ssh` / `scp` / `ssh-keygen` / `ssh-keyscan` 由 `ops/environments/gateway/Dockerfile`
      内置 `openssh-client` 提供，并通过只读挂载 `/etc/aiops-<env>/container.passwd:/etc/passwd:ro`
      为 `--user ${RUN_UID}:${RUN_GID}` 提供最小 UID 映射（避免 OpenSSH 报 `No user exists for uid`），
      上述依赖均由 `deploy/deploy-41.sh --oci-image` 在切换前实跑验证；客户机主机登记与私钥目录随
      `/var/lib/aiops-<env>:rw` 挂载进容器。
    - 角色默认由 `/opt/aiops-<env>/container.env` 提供 `AIOPS_GATEWAY_ROLE=control-plane`，
      并通过 `--env-file /opt/aiops-<env>/container.env --env-file /etc/aiops-<env>/gateway.env`
      顺序注入，使运维在 `gateway.env` 显式改写 `AIOPS_GATEWAY_ROLE=compat` 并重启时可秒级生效，
      且不把 `gateway.env` 中的凭据注入宿主机 `systemd` 进程环境。
    - 异步 `wizard_jobs` 执行器（`wizard_worker.py` / `dev-host`）运行在开发宿主
      `aiops-admin environment-task-worker`，不进入服务宿主 `41` 容器。
    """
    env_clean = env.strip().lower()
    if not _ENV_ID_RE.fullmatch(env_clean):
        raise ContainerRegistryRefused("ENVIRONMENT_WIZARD_INVALID")
    ctr = f"aiops-gateway-{env_clean}"
    etc_dir = f"/etc/aiops-{env_clean}"
    var_dir = f"/var/lib/aiops-{env_clean}"
    opt_dir = f"/opt/aiops-{env_clean}"
    docker_cmd = " ".join(
        [
            "/usr/bin/docker run --rm",
            f"--name {ctr}",
            "--network host",
            "--user ${RUN_UID}:${RUN_GID}",
            "--read-only",
            "--tmpfs /tmp:rw,noexec,nosuid,size=64m",
            "--security-opt no-new-privileges:true",
            "--cap-drop ALL",
            "--memory 768m --cpus 1.0 --pids-limit 128",
            f"--env-file {opt_dir}/container.env",
            f"--env-file {etc_dir}/gateway.env",
            f"-v {etc_dir}:{etc_dir}:ro",
            f"-v {etc_dir}/container.passwd:/etc/passwd:ro",
            f"-v {var_dir}:{var_dir}:rw",
            "-e LANG=C.UTF-8",
            "-e PYTHONNOUSERSITE=1",
            f"-e AIOPS_HOME={var_dir}",
            f"-e AIOPS_DATA_HOME={var_dir}",
            f"-e AIOPS_CONFIG_HOME={var_dir}/config",
            f"-e AIOPS_CODEX_KEY_DIR={var_dir}/keys",
            f"-e AIOPS_AGENT_RUN_ROOT={var_dir}/runs",
            f"-e AIOPS_GATEWAY_DATABASE_FILE={var_dir}/gateway/gateway.db",
            f"-e AIOPS_GATEWAY_CHAT_ROUTE_BINDINGS_FILE={var_dir}/gateway/gateway.db",
            f"-e AIOPS_GATEWAY_CHAT_DIFY_KEY_DIR={var_dir}/keys",
            f"-e AIOPS_GATEWAY_SERVER_CONFIG_FILE={etc_dir}/production.env",
            f"-e AIOPS_GATEWAY_ENVIRONMENT={env_clean}",
            "${IMAGE_REF}",
            "serve",
        ]
    )
    return "\n".join(
        [
            "[Unit]",
            f"Description=AI-Ops control-plane gateway {env_clean} (OCI container)",
            "After=network-online.target docker.service",
            "Wants=network-online.target",
            "Requires=docker.service",
            "",
            "[Service]",
            f"EnvironmentFile={opt_dir}/container.env",
            f"ExecStartPre=-/usr/bin/docker rm -f {ctr}",
            f"ExecStart={docker_cmd}",
            f"ExecStop=/usr/bin/docker stop -t 15 {ctr}",
            "Restart=on-failure",
            "RestartSec=3",
            "TimeoutStopSec=25",
            "",
            "[Install]",
            "WantedBy=multi-user.target",
            "",
        ]
    )


def sanitize_image_descriptor(raw: Any) -> dict[str, Any] | None:
    """校验并提取单条版本 OCI 镜像描述符，只保留非敏感字段。"""
    if not isinstance(raw, dict):
        return None
    img_ref = str(raw.get("image_ref") or "").strip()
    if not is_valid_image_ref(img_ref):
        return None
    reg, repo, digest = validate_image_ref(img_ref)
    rev = str(raw.get("revision") or "").strip().lower()
    if rev and not _HEX40_RE.fullmatch(rev):
        return None
    tag = str(raw.get("tag") or "").strip()
    if tag and not _RELEASE_TAG_RE.fullmatch(tag):
        return None
    return {
        "schema": IMAGE_METADATA_SCHEMA,
        "tag": tag,
        "revision": rev,
        "image_ref": img_ref,
        "image_digest": digest,
        "image_repo": f"{reg}/{repo}",
        "image_tag": str(raw.get("image_tag") or tag),
        "ingress_sha256": str(raw.get("ingress_sha256") or ""),
    }


def _resolve_github_repo_slug(repo_root: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    remote = proc.stdout.strip()
    matched = re.search(r"github\.com[:/](?P<slug>[A-Za-z0-9._-]+/[A-Za-z0-9._-]+?)(?:\.git)?$", remote)
    return matched.group("slug") if matched else ""


def _release_image_cache_path() -> Path:
    return Path.home() / ".cache" / "aiops-diagnostics" / "release-image-descriptors.json"


def _load_disk_image_cache() -> dict[str, dict[str, Any]]:
    path = _release_image_cache_path()
    if not path.is_file():
        return {}
    try:
        validate_private_file(path)
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
        out: dict[str, dict[str, Any]] = {}
        for k, v in raw.items():
            if not isinstance(k, str) or not isinstance(v, dict):
                continue
            parsed = sanitize_image_descriptor(v)
            if parsed is not None:
                parsed["asset_stamp"] = str(v.get("asset_stamp") or "")
                out[k] = parsed
        return out
    except Exception:
        return {}


def _save_disk_image_cache(entries: dict[str, dict[str, Any]]) -> None:
    if not entries:
        return
    try:
        path = _release_image_cache_path()
        ensure_private_directory(path.parent)
        write_private_text(path, json.dumps(entries, ensure_ascii=False, indent=2) + "\n")
    except Exception:
        return


def _batch_list_release_assets(repo_root: Path, slug: str) -> tuple[dict[str, tuple[str, str]], bool] | None:
    """单次调用 GitHub Releases API 批量映射 tag -> (gateway-image.json 附件地址, 附件版本戳)。"""
    try:
        proc = subprocess.run(
            ["gh", "api", f"repos/{slug}/releases?per_page=30"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        items = json.loads(proc.stdout)
        if not isinstance(items, list):
            return None
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, ValueError):
        return None
    assets_by_tag: dict[str, tuple[str, str]] = {}
    for rel in items:
        if not isinstance(rel, dict) or rel.get("draft"):
            continue
        tag_name = str(rel.get("tag_name") or "").strip()
        if not tag_name:
            continue
        assets = rel.get("assets")
        if not isinstance(assets, list):
            continue
        for asset in assets:
            if isinstance(asset, dict) and asset.get("name") == "gateway-image.json":
                url = str(asset.get("url") or "").strip()
                stamp = f"{asset.get('id') or ''}:{asset.get('updated_at') or ''}"
                if url:
                    assets_by_tag[tag_name] = (url, stamp)
                break
    return assets_by_tag, len(items) >= 30


def discover_release_images_from_github(
    repo_root: Path,
    releases: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """从 GitHub Releases 附件 `gateway-image.json` 发现正式版本的不可变镜像摘要（带附件版本戳重校验）。"""
    slug = _resolve_github_repo_slug(repo_root)
    if not slug:
        return {}

    now = time.time()
    disk_cache = _load_disk_image_cache()
    disk_dirty = False
    discovered: dict[str, dict[str, Any]] = {}
    candidates: list[tuple[str, str, str]] = []

    for item in releases:
        tag = str(item.get("tag") or "").strip()
        rev = str(item.get("revision") or "").strip().lower()
        if not tag or not _HEX40_RE.fullmatch(rev):
            continue
        cache_key = f"{slug}:{tag}:{rev}"
        cached = _GITHUB_IMAGE_CACHE.get(cache_key)
        if cached and (now - cached[0]) < _GITHUB_CACHE_TTL_SEC:
            if cached[1] is not None:
                discovered[rev] = cached[1]
            continue
        candidates.append((tag, rev, cache_key))

    if not candidates:
        return discovered

    batch_res = _batch_list_release_assets(repo_root, slug)
    batch_assets = batch_res[0] if batch_res is not None else None
    batch_has_more = batch_res[1] if batch_res is not None else True

    for tag, rev, cache_key in candidates:
        asset_url = ""
        asset_stamp = ""
        if batch_assets is not None and tag in batch_assets:
            asset_url, asset_stamp = batch_assets[tag]
        elif batch_assets is None or batch_has_more:
            try:
                rel_proc = subprocess.run(
                    [
                        "gh",
                        "api",
                        f"repos/{slug}/releases/tags/{tag}",
                        "--jq",
                        (
                            '.assets[] | select(.name == "gateway-image.json") '
                            '| [.url, (.id|tostring), (.updated_at // "")] | @tsv'
                        ),
                    ],
                    cwd=str(repo_root),
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if rel_proc.returncode == 0 and rel_proc.stdout.strip():
                    parts = rel_proc.stdout.strip().splitlines()[0].split("\t")
                    asset_url = parts[0].strip() if parts else ""
                    if len(parts) >= 3:
                        asset_stamp = f"{parts[1].strip()}:{parts[2].strip()}"
            except (OSError, subprocess.SubprocessError):
                asset_url = ""

        # 命中磁盘缓存需同时核验附件版本戳一致，防止 backfill 替换附件后继续返回旧仓库镜像
        disk_hit = disk_cache.get(cache_key)
        if (
            disk_hit is not None
            and asset_url
            and asset_stamp
            and disk_hit.get("asset_stamp") == asset_stamp
            and (not disk_hit.get("revision") or disk_hit["revision"] == rev)
        ):
            normalized = {k: v for k, v in disk_hit.items() if k != "asset_stamp"}
            normalized["revision"] = rev
            normalized["tag"] = tag
            _GITHUB_IMAGE_CACHE[cache_key] = (now, normalized)
            discovered[rev] = normalized
            continue

        desc: dict[str, Any] | None = None
        if asset_url:
            try:
                dl_proc = subprocess.run(
                    ["gh", "api", asset_url, "-H", "Accept: application/octet-stream"],
                    cwd=str(repo_root),
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if dl_proc.returncode == 0 and dl_proc.stdout.strip():
                    raw_meta = json.loads(dl_proc.stdout)
                    parsed = sanitize_image_descriptor(raw_meta)
                    if parsed and (not parsed.get("revision") or parsed["revision"] == rev):
                        parsed["revision"] = rev
                        parsed["tag"] = tag
                        desc = parsed
            except (OSError, subprocess.SubprocessError, json.JSONDecodeError, ValueError):
                desc = None

        _GITHUB_IMAGE_CACHE[cache_key] = (now, desc)
        if desc is not None:
            discovered[rev] = desc
            if asset_stamp:
                disk_cache[cache_key] = {**desc, "asset_stamp": asset_stamp}
                disk_dirty = True

    if disk_dirty:
        _save_disk_image_cache(disk_cache)
    return discovered
