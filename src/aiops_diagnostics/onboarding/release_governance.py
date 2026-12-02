"""Day-2 已上线客户环境版本目录、无损升级与回滚状态账本（ADR-0361）。

约束：
- 官方可选目标版本严格限定为 `origin/main` 祖先上的不可变 SemVer 注释标签（`vX.Y.Z`）；
- 所有状态文件均落盘为 `0600` 私有 JSON，严禁存储或回传服务端绝对文件路径或任何凭据；
- 返回给管理面的差异对比明确包含目标版本相对客户机现役 Nginx 入口的路由变更清单。
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from aiops_diagnostics.common.private_files import (
    ensure_private_directory,
    validate_private_file,
    write_private_text,
)
from aiops_diagnostics.onboarding import (
    container_registry,
    host_enrollment,
    registry,
    wizard_jobs,
)
from aiops_diagnostics.operator import operator_tools

RELEASE_CATALOG_SCHEMA = "aiops-release-catalog/1"
ENV_RELEASE_STATE_SCHEMA = "aiops-environment-releases/1"

_RELEASE_TAG_RE = re.compile(r"^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
_ENV_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_NODE_PLACEHOLDER_RE = re.compile(r"\$\{(AIOPS_[A-Z0-9_]+)\}")
_TOOL_NAME_RE = re.compile(r"[a-z][a-z0-9_]{2,63}")
_TOOL_INGRESS_REALIP_RE = re.compile(
    r'if\s*\(\s*\$realip_remote_addr\s*!~\s*(?P<q>["\'])\^\((?P<alts>[^"\'\r\n]+)\)\$(?P=q)\s*\)'
)
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_LEAD_BOLD_RE = re.compile(r"^\*\*(.+?)\*\*")
_RELEASE_PREP_SUBJECT_RE = re.compile(r"^chore\(release\)\s*:", re.IGNORECASE)
_CHANGELOG_CATEGORY_MAP: dict[str, str] = {
    "added": "新增",
    "changed": "变更",
    "fixed": "修复",
    "removed": "移除",
    "security": "安全",
    "notes": "注意事项",
}
_SUMMARY_PRIORITY_CATEGORIES = ("新增", "变更", "修复", "安全", "移除", "更新")
_MAX_CHANGELOG_SECTIONS = 6
_MAX_CHANGELOG_ITEMS_PER_SECTION = 10
_MAX_CHANGELOG_ITEM_CHARS = 600


def _join_wrapped_text(base: str, continuation: str) -> str:
    if not base:
        return continuation
    if not continuation:
        return base
    sep = "" if (ord(base[-1]) > 127 and ord(continuation[0]) > 127) else " "
    return f"{base}{sep}{continuation}"


def _clean_markdown_links(text: str) -> str:
    return _MD_LINK_RE.sub(r"\1", text).strip()


def _is_release_prep_subject(subject: str) -> bool:
    return bool(_RELEASE_PREP_SUBJECT_RE.match(str(subject or "").strip()))


def _truncate_changelog_item(text: str, max_chars: int = _MAX_CHANGELOG_ITEM_CHARS) -> str:
    cleaned = str(text or "").strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 1].rstrip(" ；，,:") + "…"


def _normalize_changelog_sections(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for sec in raw:
        if len(out) >= _MAX_CHANGELOG_SECTIONS:
            break
        if not isinstance(sec, dict):
            continue
        category = str(sec.get("category") or "").strip() or "更新"
        raw_items = sec.get("items")
        if not isinstance(raw_items, list):
            continue
        items: list[str] = []
        for item in raw_items:
            cleaned = _truncate_changelog_item(item)
            if cleaned:
                items.append(cleaned)
            if len(items) >= _MAX_CHANGELOG_ITEMS_PER_SECTION:
                break
        if items:
            out.append({"category": category, "items": items})
    return out


def _derive_summary_from_sections(sections: list[dict[str, Any]], max_len: int = 140) -> str:
    ordered: list[str] = []
    for cat in _SUMMARY_PRIORITY_CATEGORIES:
        for sec in sections:
            if sec["category"] == cat:
                ordered.extend(sec["items"])
    if not ordered:
        for sec in sections:
            ordered.extend(sec["items"])

    snippets: list[str] = []
    seen: set[str] = set()
    for item in ordered:
        bold_match = _LEAD_BOLD_RE.match(item)
        piece = bold_match.group(1) if bold_match else re.split(r"[。；\n]", item, maxsplit=1)[0]
        cleaned = piece.replace("**", "").replace("`", "").strip(" ：:;-")
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            snippets.append(cleaned)
        if len(snippets) >= 3:
            break
    summary = "；".join(snippets)
    if len(summary) > max_len:
        summary = summary[: max_len - 1].rstrip(" ；，,:") + "…"
    return summary


def parse_release_notes_section(text: str, version: str) -> dict[str, Any] | None:
    """从 `RELEASE-NOTES.md` 解析指定 SemVer 版本的面向用户发布说明与结构化分类条目。"""
    ver = str(version or "").strip().lstrip("v")
    if not text or not ver:
        return None
    heading_re = re.compile(rf"^## \[{re.escape(ver)}\](?:\s+-\s+(?P<date>\d{{4}}-\d{{2}}-\d{{2}}))?\s*$")
    active_fence: str | None = None
    in_section = False
    release_date = ""
    section_lines: list[str] = []

    for raw_line in text.splitlines():
        fence_match = _FENCE_RE.match(raw_line)
        if fence_match:
            marker = fence_match.group(1)
            if active_fence is None:
                active_fence = marker[0] * len(marker)
            elif marker[0] == active_fence[0] and len(marker) >= len(active_fence):
                active_fence = None
            if in_section:
                section_lines.append(raw_line)
            continue
        if active_fence is not None:
            if in_section:
                section_lines.append(raw_line)
            continue
        if not in_section:
            matched = heading_re.match(raw_line)
            if matched:
                in_section = True
                release_date = str(matched.group("date") or "")
            continue
        if raw_line.startswith("## ["):
            break
        section_lines.append(raw_line)

    if not in_section:
        return None

    sections_by_cat: dict[str, list[str]] = {}
    category_order: list[str] = []
    current_category = "更新"
    current_items: list[str] | None = None

    def _ensure_category(cat: str) -> list[str]:
        if cat not in sections_by_cat:
            sections_by_cat[cat] = []
            category_order.append(cat)
        return sections_by_cat[cat]

    for raw_line in section_lines:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith(">"):
            continue
        if stripped.startswith("### "):
            heading_key = stripped[4:].strip().lower()
            current_category = _CHANGELOG_CATEGORY_MAP.get(heading_key, stripped[4:].strip() or "更新")
            current_items = None
            continue
        sub_bullet = re.match(r"^\s{2,}[-*]\s+(.+)$", raw_line)
        if sub_bullet:
            cleaned = _clean_markdown_links(sub_bullet.group(1))
            if not cleaned:
                continue
            items_list = _ensure_category(current_category)
            if items_list and items_list[-1].rstrip().endswith(("：", ":")):
                items_list[-1] = f"{items_list[-1].rstrip()}{cleaned}"
            else:
                items_list.append(cleaned)
            current_items = items_list
            continue
        top_bullet = re.match(r"^[-*]\s+(.+)$", raw_line)
        if top_bullet:
            cleaned = _clean_markdown_links(top_bullet.group(1))
            if not cleaned:
                continue
            items_list = _ensure_category(current_category)
            items_list.append(cleaned)
            current_items = items_list
            continue
        if current_items:
            cleaned = _clean_markdown_links(stripped)
            if cleaned:
                current_items[-1] = _join_wrapped_text(current_items[-1], cleaned)

    structured = _normalize_changelog_sections(
        [
            {"category": cat, "items": sections_by_cat[cat]}
            for cat in category_order
            if sections_by_cat.get(cat)
        ]
    )
    if not structured:
        return None
    return {
        "summary": _derive_summary_from_sections(structured),
        "changelog_sections": structured,
        "release_date": release_date,
    }


class ReleaseGovernanceRefused(ValueError):
    """Day-2 版本校验、目录读取或升级/回滚前置校验失败的稳定错误码异常。"""


def is_valid_release_tag(tag: Any) -> bool:
    return isinstance(tag, str) and bool(_RELEASE_TAG_RE.fullmatch(tag.strip()))


def assets_dir_for_registry(registry_path: str | Path) -> Path:
    """定位控制面受管运行资产目录，兼容独立单测隔离临时目录。"""
    resolved = Path(registry_path).resolve()
    onboarding_assets = resolved.parent.parent / "onboarding-assets"
    if onboarding_assets.is_dir():
        return onboarding_assets
    # 生产固定布局 `/etc/aiops-41/registry/registry.json` -> `/var/lib/aiops-41/onboarding-assets`
    prod_assets = Path("/var/lib/aiops-41/onboarding-assets")
    if resolved == Path("/etc/aiops-41/registry/registry.json") and prod_assets.is_dir():
        return prod_assets
    if (resolved.parent / "release-catalog.json").is_file():
        return resolved.parent
    return onboarding_assets if onboarding_assets.parent.name == "aiops-41" else resolved.parent


def _catalog_path(assets_dir: Path) -> Path:
    return assets_dir / "release-catalog.json"


def _env_states_path(assets_dir: Path) -> Path:
    return assets_dir / "environment-releases.json"


def load_release_catalog(assets_dir: Path) -> dict[str, Any]:
    path = _catalog_path(assets_dir)
    if not path.is_file():
        return {"schema": RELEASE_CATALOG_SCHEMA, "updated_at": None, "entries": []}
    validate_private_file(path)
    body = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(body, dict) or not isinstance(body.get("entries"), list):
        return {"schema": RELEASE_CATALOG_SCHEMA, "updated_at": None, "entries": []}
    return {
        "schema": RELEASE_CATALOG_SCHEMA,
        "updated_at": body.get("updated_at"),
        "entries": list(wizard_jobs.sanitize_public_dict(body["entries"])),
    }


def save_release_catalog(assets_dir: Path, entries: list[dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(entries, list):
        raise ReleaseGovernanceRefused("ENVIRONMENT_RELEASE_CATALOG_INVALID")
    sanitized: list[dict[str, Any]] = []
    for raw in entries:
        if not isinstance(raw, dict):
            raise ReleaseGovernanceRefused("ENVIRONMENT_RELEASE_CATALOG_INVALID")
        tag = str(raw.get("tag") or "").strip()
        rev = str(raw.get("revision") or "").strip().lower()
        if not is_valid_release_tag(tag) or not _HEX40_RE.fullmatch(rev):
            raise ReleaseGovernanceRefused("ENVIRONMENT_RELEASE_CATALOG_INVALID")
        clean = dict(wizard_jobs.sanitize_public_dict(raw))
        clean["tag"] = tag
        clean["version"] = str(clean.get("version") or tag[1:])
        clean["revision"] = rev
        clean["short_sha"] = rev[:12]
        clean["full_version"] = str(clean.get("full_version") or f"{clean['version']}+{rev[:12]}")
        routes = [str(r).strip() for r in (clean.get("ingress_routes") or []) if str(r).strip()]
        clean["ingress_routes"] = routes
        clean["ingress_sha256"] = str(clean.get("ingress_sha256") or "")
        clean["tool_ingress_sha256"] = str(clean.get("tool_ingress_sha256") or "")
        clean["changelog_sections"] = _normalize_changelog_sections(clean.get("changelog_sections"))
        raw_img_ref = str(clean.get("image_ref") or "").strip()
        if raw_img_ref and container_registry.is_valid_image_ref(raw_img_ref):
            reg_host, reg_repo, img_digest = container_registry.validate_image_ref(raw_img_ref)
            clean["image_ref"] = raw_img_ref
            clean["image_digest"] = img_digest
            clean["image_repo"] = f"{reg_host}/{reg_repo}"
            clean["image_tag"] = str(clean.get("image_tag") or tag)
            clean["image_ready"] = True
            clean["distribution_mode"] = "oci"
        else:
            clean["image_ref"] = ""
            clean["image_digest"] = ""
            clean["image_repo"] = ""
            clean["image_tag"] = ""
            clean["image_ready"] = False
            clean["distribution_mode"] = "unbuilt"
        sanitized.append(clean)

    ensure_private_directory(assets_dir)
    cat_path = _catalog_path(assets_dir)
    if cat_path.is_file():
        try:
            existing = load_release_catalog(assets_dir)
            if existing.get("entries") == sanitized and isinstance(existing.get("updated_at"), (int, float)):
                return {"ok": True, "count": len(sanitized)}
        except Exception:
            pass
    payload = {
        "schema": RELEASE_CATALOG_SCHEMA,
        "updated_at": time.time(),
        "entries": sanitized,
    }
    write_private_text(cat_path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return {"ok": True, "count": len(sanitized)}


def load_environment_release_states(assets_dir: Path) -> dict[str, Any]:
    path = _env_states_path(assets_dir)
    if not path.is_file():
        return {"schema": ENV_RELEASE_STATE_SCHEMA, "environments": {}}
    validate_private_file(path)
    body = json.loads(path.read_text(encoding="utf-8"))
    envs = body.get("environments") if isinstance(body, dict) else None
    if not isinstance(envs, dict):
        return {"schema": ENV_RELEASE_STATE_SCHEMA, "environments": {}}
    return {
        "schema": ENV_RELEASE_STATE_SCHEMA,
        "environments": dict(wizard_jobs.sanitize_public_dict(envs)),
    }


def save_environment_release_state(
    assets_dir: Path, environment: str, state: dict[str, Any]
) -> dict[str, Any]:
    env = environment.strip().lower()
    if not _ENV_ID_RE.fullmatch(env) or not isinstance(state, dict):
        raise ReleaseGovernanceRefused("ENVIRONMENT_WIZARD_INVALID")
    ensure_private_directory(assets_dir)
    doc = load_environment_release_states(assets_dir)
    clean_state = dict(wizard_jobs.sanitize_public_dict(state))
    # 严禁保留服务端绝对路径（例如 release_dir 仅内部使用，展示层只暴露 safe 字段或脱敏版本名）。
    rollback = clean_state.get("rollback_target")
    if isinstance(rollback, dict):
        safe_rb = {
            "version": str(rollback.get("version") or ""),
            "revision": str(rollback.get("revision") or ""),
            "release_name": str(rollback.get("release_name") or ""),
            "runtime_mode": str(rollback.get("runtime_mode") or ""),
            "image_digest": str(rollback.get("image_digest") or ""),
            "recorded_at": rollback.get("recorded_at"),
            "has_nginx_backup": bool(rollback.get("has_nginx_backup")),
        }
        clean_state["rollback_target"] = safe_rb if safe_rb["version"] else None
    clean_state["environment"] = env
    clean_state["updated_at"] = time.time()
    doc["environments"][env] = clean_state
    write_private_text(_env_states_path(assets_dir), json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    return {"ok": True, "environment": env}


def parse_ingress_routes_text(raw_text: str) -> list[str]:
    routes: list[str] = []
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        routes.append(stripped)
    return routes


def render_ingress_sha256(user_conf: str, proxy_inc: str) -> str:
    combined = user_conf.rstrip() + "\n---\n" + proxy_inc.rstrip() + "\n"
    return hashlib.sha256(combined.encode("utf-8")).hexdigest()


def _parse_escaped_ipv4_atom(atom: str) -> str | None:
    """只接受 `[.]` 或 `\\.` 转义点分隔的规范 IPv4 字面量，拒绝未转义点号、网段或通配符。"""
    parts = re.split(r"(?:\[\.\]|\\\.)", atom)
    if len(parts) != 4:
        return None
    candidate = ".".join(parts)
    try:
        if str(ipaddress.IPv4Address(candidate)) != candidate:
            return None
    except ValueError:
        return None
    return candidate


def extract_allowed_tool_sources(tool_conf: str) -> list[str]:
    """从现役 `aiops-tool-ingress.conf` 解析 `if ($realip_remote_addr !~ "^(...)$")` 规范 IPv4 列表。

    规则：
    - 还原 `[.]` / `\\.` 为 `.` 并严格校验为规范 IPv4；
    - 去重并保持首次出现顺序；
    - 若存在非法项或多处守卫允许集合不一致，则 fail-closed 返回空列表。
    """
    if not isinstance(tool_conf, str) or not tool_conf.strip():
        return []
    active_text = "\n".join(line for line in tool_conf.splitlines() if not line.lstrip().startswith("#"))
    matches = list(_TOOL_INGRESS_REALIP_RE.finditer(active_text))
    if not matches:
        return []

    expected: list[str] | None = None
    for match in matches:
        parsed: list[str] = []
        seen: set[str] = set()
        for atom in match.group("alts").split("|"):
            ip = _parse_escaped_ipv4_atom(atom)
            if ip is None:
                return []
            if ip not in seen:
                seen.add(ip)
                parsed.append(ip)
        if not parsed:
            return []
        if expected is None:
            expected = parsed
        elif set(parsed) != set(expected):
            return []
    return expected or []


def _extract_tool_names_and_paths(tools_json_text: str) -> tuple[str, str]:
    """按 `render_node_callback.py` 完全一致的逐工具精确正则规则推导工具名与路径白名单。"""
    try:
        body = json.loads(tools_json_text)
    except json.JSONDecodeError as exc:
        raise ValueError("OPERATOR_TOOLS_DECLARATION_INVALID") from exc
    if not isinstance(body, dict) or not isinstance(body.get("tools"), list) or not body["tools"]:
        raise ValueError("OPERATOR_TOOLS_DECLARATION_INVALID")
    names: list[str] = []
    paths: list[str] = []
    seen: set[str] = set()
    for item in body["tools"]:
        if not isinstance(item, dict):
            raise ValueError("OPERATOR_TOOLS_DECLARATION_INVALID")
        name = str(item.get("name") or "").strip()
        if not _TOOL_NAME_RE.fullmatch(name) or name in seen:
            raise ValueError(f"OPERATOR_TOOL_NAME_INVALID:{name}")
        seen.add(name)
        req = item.get("request")
        if not isinstance(req, dict):
            raise ValueError(f"OPERATOR_TOOL_REQUEST_INVALID:{name}")
        method = str(req.get("method") or "GET").strip()
        if method != "GET":
            raise ValueError(f"OPERATOR_TOOL_METHOD_INVALID:{name}")
        path_template = str(req.get("path_template") or "")
        if not path_template.startswith("/") or ".." in path_template or "?" in path_template:
            raise ValueError(f"OPERATOR_TOOL_PATH_INVALID:{name}")
        names.append(name)
        escaped = re.escape(path_template.lstrip("/"))
        paths.append(re.sub(r"\\\{[a-z_]{1,32}\\\}", "[A-Za-z0-9_-]{1,80}", escaped))
    return "|".join(names), "|".join(paths)


def render_operator_tool_defs_from_json(tools_json_text: str) -> list[dict[str, str]]:
    return [
        {"name": t.name, "description": t.description, "input_schema": t.input_schema()}
        for t in operator_tools._parse(tools_json_text)
    ]


def render_node_egress_callback_conf(tools_json_text: str, locations_tpl: str, *, gateway_url: str) -> str:
    """共享节点的固定环境出口；只能代理声明工具，不提供CONNECT或任意URL。"""
    gateway = gateway_url
    origin = urlsplit(gateway)
    host = origin.hostname or ""
    canonical_netloc = f"{host}:{origin.port}" if origin.port else host
    if (
        origin.scheme != "https"
        or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?", host)
        or not 1 <= (origin.port or 443) <= 65535
        or origin.netloc != canonical_netloc
        or origin.path
        or origin.query
        or origin.fragment
        or gateway != f"{origin.scheme}://{canonical_netloc}"
    ):
        raise ValueError("环境出口须为固定HTTPS源，不含凭据、路径或query")
    names, paths = _extract_tool_names_and_paths(tools_json_text)
    values = {
        "AIOPS_PRODUCTION_GATEWAY": gateway,
        "AIOPS_NODE_TOOL_NAMES": names,
        "AIOPS_NODE_TOOL_PATHS": paths,
    }
    routes = _NODE_PLACEHOLDER_RE.sub(lambda m: values[m[1]], locations_tpl)
    routes = re.sub(
        r"limit_except (GET|POST) \{ deny all; \}",
        lambda m: f"if ($request_method != {m[1]}) {{ return 405; }}",
        routes,
    ).replace(
        f"proxy_pass {gateway};",
        f"proxy_pass {gateway};\n        proxy_set_header Host {origin.netloc};\n"
        "        proxy_set_header X-AI-Ops-Node-Build $http_x_ai_ops_node_build;",
    )
    return f"""pid /tmp/nginx.pid;
error_log /dev/null;
events {{ worker_connections 128; }}
http {{
    access_log off;
    client_body_temp_path /tmp/client;
    proxy_temp_path /tmp/proxy;
    fastcgi_temp_path /tmp/fastcgi;
    uwsgi_temp_path /tmp/uwsgi;
    scgi_temp_path /tmp/scgi;
    server {{
        listen 9443 ssl;
        ssl_certificate /etc/aiops-tls/server.crt;
        ssl_certificate_key /etc/aiops-tls/server.key;
        ssl_protocols TLSv1.2 TLSv1.3;
        # location匹配的是解码/规范化URI；声明路径必须与原始路径相同。
        set $aiops_callback_path $request_uri;
        if ($request_uri ~ "^([^?]*)") {{ set $aiops_callback_path $1; }}
        if ($aiops_callback_path != $uri) {{ return 400; }}
        client_max_body_size 256k;
        proxy_pass_request_headers off;
        proxy_http_version 1.1;
        proxy_ssl_server_name on;
        proxy_ssl_name {host};
        proxy_ssl_trusted_certificate /etc/ssl/certs/ca-certificates.crt;
        proxy_ssl_verify on;
        proxy_ssl_verify_depth 3;
        proxy_connect_timeout 5s;
        proxy_send_timeout 45s;
        proxy_next_upstream off;
        proxy_cache off;
        proxy_buffering off;
{routes}
        location / {{ return 404; }}
    }}
}}
"""


def render_tool_ingress_conf(
    tools_json_text: str,
    locations_tpl: str,
    consumer_tpl: str,
    *,
    local_port: int,
    sources: list[str],
) -> str:
    """用与 `tools/content/render_node_callback.py::render_ingress` 完全一致的规则渲染工具入口片段。"""
    if isinstance(local_port, bool) or not isinstance(local_port, int) or not 1 <= local_port <= 65535:
        raise ValueError("上游端口无效")
    gateway = f"http://127.0.0.1:{local_port}"
    if not 1 <= len(sources) <= 8 or len(set(sources)) != len(sources):
        raise ValueError("需要1至8个不重复的来源IP")
    for source in sources:
        if not isinstance(source, str) or str(ipaddress.IPv4Address(source)) != source:
            raise ValueError("来源必须为规范IPv4地址，不接受网段或转发头")

    tool_names_pattern, tool_paths_pattern = _extract_tool_names_and_paths(tools_json_text)
    allowed = "|".join(source.replace(".", "[.]") for source in sources)
    values = {
        "AIOPS_PRODUCTION_GATEWAY": gateway,
        "AIOPS_NODE_TOOL_NAMES": tool_names_pattern,
        "AIOPS_NODE_TOOL_PATHS": tool_paths_pattern,
    }
    missing = {m.group(1) for m in _NODE_PLACEHOLDER_RE.finditer(locations_tpl)} - set(values)
    if missing:
        raise ValueError(f"TOOL_INGRESS_PLACEHOLDER_MISSING:{','.join(sorted(missing))}")

    node = _NODE_PLACEHOLDER_RE.sub(lambda m: values[m.group(1)], locations_tpl)
    node = re.sub(
        r"limit_except (GET|POST) \{ deny all; \}",
        lambda m: f"if ($request_method != {m[1]}) {{ return 405; }}",
        node,
    )
    consumer = consumer_tpl.replace("http://172.18.0.1:8788", gateway).replace(
        "proxy_set_header Authorization $http_authorization;",
        "proxy_set_header Authorization $http_authorization;\n"
        "    proxy_set_header Content-Type $http_content_type;",
    )
    legacy_marker = "location = /v1/internal/consumer-data/agent {"
    if legacy_marker in consumer:
        legacy = consumer[consumer.index(legacy_marker) :]
        consumer += legacy.replace(
            "/v1/internal/consumer-data/agent", "/v1/internal/charging-status/dify-read"
        )
    guard = (
        '    if ($https != "on") { return 403; }\n'
        f'    if ($realip_remote_addr !~ "^({allowed})$") {{ return 403; }}\n'
    )
    routes = re.sub(r"(^\s*location [^\n]+\{\n)", lambda m: m[1] + guard, node + consumer, flags=re.M)
    header = "\n".join(
        [
            "# AI-Ops工具入口；只安装于已批准的TLS虚拟主机，不修改公司应用。",
            "location ^~ /v1/internal/ {",
            "    access_log off;",
            "    error_log /dev/null;",
            "    client_max_body_size 256k;",
            "    proxy_pass_request_headers off;",
            "    proxy_next_upstream off;",
            "    proxy_cache off;",
            "    proxy_buffering off;",
            "    proxy_connect_timeout 5s;",
            "    proxy_send_timeout 60s;",
            "    proxy_read_timeout 60s;",
            "",
        ]
    )
    return header + routes + "\n    location ~ ^/v1/internal/ { return 404; }\n}\n"


def normalize_tool_ingress_conf(tool_conf: str, *, local_port: int | None = None) -> str:
    """将宿主特定的端口与来源 IP 归一化为固定占位，便于跨宿主对比版本工具入口摘要。"""
    text = tool_conf
    if local_port is not None:
        text = text.replace(f"http://127.0.0.1:{local_port}", "http://127.0.0.1:8788")
    else:
        text = re.sub(r"http://127\.0\.0\.1:[0-9]{1,5}", "http://127.0.0.1:8788", text)
    text = _TOOL_INGRESS_REALIP_RE.sub(
        'if ($realip_remote_addr !~ "^(__AIOPS_ALLOWED_SOURCES__)$")',
        text,
    )
    return text.rstrip() + "\n"


def render_tool_ingress_sha256(tool_conf: str, *, local_port: int | None = None) -> str:
    if not isinstance(tool_conf, str) or not tool_conf.strip():
        return ""
    norm = normalize_tool_ingress_conf(tool_conf, local_port=local_port)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def compute_ingress_diff(
    current_routes: list[str] | None,
    target_routes: list[str] | None,
    current_sha: str = "",
    target_sha: str = "",
) -> dict[str, Any]:
    cur_list = [str(r).strip() for r in (current_routes or []) if str(r).strip()]
    tgt_list = [str(r).strip() for r in (target_routes or []) if str(r).strip()]
    cur_set = set(cur_list)
    tgt_set = set(tgt_list)
    added = [r for r in tgt_list if r not in cur_set]
    removed = [r for r in cur_list if r not in tgt_set]
    if current_sha and target_sha:
        changed = current_sha != target_sha or bool(added or removed)
    else:
        changed = bool(added or removed)
    return {
        "changed": changed,
        "added_routes": added,
        "removed_routes": removed,
    }


def _git_output(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        timeout=15,
    )


def collect_git_annotated_releases(
    repo_root: Path,
    *,
    image_entries: dict[str, dict[str, Any]] | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """从仓库收集 origin/main 祖先上的官方不可变注释 SemVer 标签。"""
    tag_proc = _git_output(repo_root, "tag", "-l", "v*", "--sort=-v:refname")
    if tag_proc.returncode != 0:
        return []

    valid_tags: list[tuple[str, str]] = []
    for raw_tag in tag_proc.stdout.splitlines():
        tag = raw_tag.strip()
        if not is_valid_release_tag(tag):
            continue
        obj_type = _git_output(repo_root, "cat-file", "-t", tag)
        if obj_type.returncode != 0 or obj_type.stdout.strip() != "tag":
            continue
        rev_proc = _git_output(repo_root, "rev-parse", "--verify", f"{tag}^{{commit}}")
        if rev_proc.returncode != 0:
            continue
        revision = rev_proc.stdout.strip().lower()
        if not _HEX40_RE.fullmatch(revision):
            continue
        anc_proc = _git_output(repo_root, "merge-base", "--is-ancestor", revision, "origin/main")
        if anc_proc.returncode != 0:
            continue
        valid_tags.append((tag, revision))
        if len(valid_tags) >= limit + 1:
            break

    main_notes_proc = _git_output(repo_root, "show", "origin/main:RELEASE-NOTES.md")
    main_notes_text = main_notes_proc.stdout if main_notes_proc.returncode == 0 else ""

    releases: list[dict[str, Any]] = []
    for idx, (tag, revision) in enumerate(valid_tags[:limit]):
        version = tag[1:]
        meta_proc = _git_output(repo_root, "log", "-1", "--format=%cI%n%s", revision)
        released_at = ""
        raw_subject = ""
        if meta_proc.returncode == 0:
            lines = meta_proc.stdout.splitlines()
            released_at = lines[0].strip() if len(lines) >= 1 else ""
            raw_subject = lines[1].strip() if len(lines) >= 2 else ""

        rev_notes_proc = _git_output(repo_root, "show", f"{revision}:RELEASE-NOTES.md")
        parsed_notes = (
            parse_release_notes_section(rev_notes_proc.stdout, version)
            if rev_notes_proc.returncode == 0
            else None
        )
        if parsed_notes is None and main_notes_text:
            parsed_notes = parse_release_notes_section(main_notes_text, version)

        if parsed_notes is not None:
            summary = parsed_notes["summary"]
            changelog_sections = parsed_notes["changelog_sections"]
        else:
            subjects: list[str] = []
            if idx + 1 < len(valid_tags):
                prev_rev = valid_tags[idx + 1][1]
                range_proc = _git_output(
                    repo_root, "log", "--no-merges", "-n", "15", "--format=%s", f"{prev_rev}..{revision}"
                )
                if range_proc.returncode == 0:
                    subjects = [ln.strip() for ln in range_proc.stdout.splitlines() if ln.strip()]
            elif raw_subject:
                subjects = [raw_subject]
                if _is_release_prep_subject(raw_subject):
                    parent_proc = _git_output(
                        repo_root, "log", "--no-merges", "-n", "2", "--format=%s", revision
                    )
                    if parent_proc.returncode == 0:
                        subjects = [ln.strip() for ln in parent_proc.stdout.splitlines() if ln.strip()]
            non_prep = [s for s in subjects if not _is_release_prep_subject(s)]
            if non_prep:
                subjects = non_prep
            summary = subjects[0] if subjects else raw_subject
            changelog_sections = [{"category": "版本变更", "items": subjects[:12]}] if subjects else []

        routes_proc = _git_output(
            repo_root, "show", f"{revision}:ops/nginx/environment-user-ingress-routes.txt"
        )
        ingress_routes = parse_ingress_routes_text(routes_proc.stdout) if routes_proc.returncode == 0 else []
        conf_proc = _git_output(repo_root, "show", f"{revision}:ops/nginx/environment-user-ingress.conf")
        inc_proc = _git_output(repo_root, "show", f"{revision}:ops/nginx/environment-user-ingress-proxy.inc")
        ingress_sha256 = (
            render_ingress_sha256(conf_proc.stdout, inc_proc.stdout)
            if conf_proc.returncode == 0 and inc_proc.returncode == 0
            else ""
        )
        tools_proc = _git_output(
            repo_root, "show", f"{revision}:src/aiops_diagnostics/operator/operator_tools.json"
        )
        locs_proc = _git_output(
            repo_root, "show", f"{revision}:deploy/node-runtime/gateway-callback-locations.conf.template"
        )
        consumer_proc = _git_output(repo_root, "show", f"{revision}:ops/nginx/dify-consumer-callback.conf")
        tool_ingress_sha256 = ""
        if tools_proc.returncode == 0 and locs_proc.returncode == 0 and consumer_proc.returncode == 0:
            try:
                canonical_tool_conf = render_tool_ingress_conf(
                    tools_proc.stdout,
                    locs_proc.stdout,
                    consumer_proc.stdout,
                    local_port=8788,
                    sources=["127.0.0.1"],
                )
                tool_ingress_sha256 = render_tool_ingress_sha256(canonical_tool_conf, local_port=8788)
            except ValueError:
                tool_ingress_sha256 = ""

        img_meta = (image_entries or {}).get(revision) if isinstance(image_entries, dict) else None
        clean_img = container_registry.sanitize_image_descriptor(img_meta) if img_meta else None
        releases.append(
            {
                "tag": tag,
                "version": version,
                "revision": revision,
                "short_sha": revision[:12],
                "full_version": f"{version}+{revision[:12]}",
                "released_at": released_at,
                "summary": summary,
                "changelog_sections": changelog_sections,
                "ingress_routes": ingress_routes,
                "ingress_sha256": ingress_sha256,
                "tool_ingress_sha256": tool_ingress_sha256,
                "image_ref": clean_img["image_ref"] if clean_img else "",
                "image_digest": clean_img["image_digest"] if clean_img else "",
                "image_repo": clean_img["image_repo"] if clean_img else "",
                "image_tag": clean_img["image_tag"] if clean_img else "",
                "image_ready": bool(clean_img),
                "distribution_mode": "oci" if clean_img else "unbuilt",
            }
        )
    return releases


def _resolve_registry_env(registry_path: str | Path, environment: str) -> dict[str, Any] | None:
    try:
        body = registry.load(registry_path)
    except Exception:
        return None
    for bucket in body.get("environments") or []:
        if isinstance(bucket, dict) and str(bucket.get("id") or "") == environment:
            return bucket
    return None


def build_release_overview(
    registry_path: str | Path,
    environment: str,
    *,
    identity: tuple[str, str, str] | None = None,
    control_version: str = "",
    assets_dir: Path | None = None,
) -> dict[str, Any]:
    """构建 Dify「版本与发版」页所需的只读版本视图、入口路由差异与历史。"""
    env = str(environment or "").strip().lower()
    if not _ENV_ID_RE.fullmatch(env):
        raise ReleaseGovernanceRefused("ENVIRONMENT_WIZARD_INVALID")

    resolved_assets = assets_dir or assets_dir_for_registry(registry_path)
    catalog_doc = load_release_catalog(resolved_assets)
    states_doc = load_environment_release_states(resolved_assets)
    env_state = dict(states_doc.get("environments", {}).get(env) or {})

    enrolled = False
    if identity is not None:
        host_status = host_enrollment.get_host_status(registry_path, identity, env)
        enrolled = bool(host_status.get("enrolled"))
    else:
        try:
            host_body = host_enrollment._load_hosts_unlocked(registry_path)
            host_entry = (host_body.get("hosts") or {}).get(env)
            enrolled = isinstance(host_entry, dict) and host_entry.get("status") in {"enrolled", "verified"}
        except Exception:
            enrolled = False
    reg_env = _resolve_registry_env(registry_path, env)
    gateway_url = str((reg_env or {}).get("company_gateway_url") or "")

    is_control = env == "41"
    current_version = control_version if is_control else str(env_state.get("current_version") or "")
    current_revision = str(env_state.get("current_revision") or "")
    if not current_revision and "+" in current_version:
        current_revision = current_version.split("+", 1)[1].strip()
    current_routes = list(env_state.get("current_ingress_routes") or [])
    current_ingress_sha = str(env_state.get("current_ingress_sha256") or "")
    current_tool_ingress_sha = str(env_state.get("current_tool_ingress_sha256") or "")
    tool_ingress_present = bool(env_state.get("tool_ingress_present") or current_tool_ingress_sha)

    catalog_entries: list[dict[str, Any]] = []
    for entry in catalog_doc.get("entries") or []:
        rev = str(entry.get("revision") or "")
        diff = compute_ingress_diff(
            current_routes,
            entry.get("ingress_routes") or [],
            current_sha=current_ingress_sha,
            target_sha=str(entry.get("ingress_sha256") or ""),
        )
        target_tool_sha = str(entry.get("tool_ingress_sha256") or "")
        tool_ingress_changed = bool(
            current_tool_ingress_sha and target_tool_sha and current_tool_ingress_sha != target_tool_sha
        )
        # 若当前主机记录的网关版本与目标完整版本相同但缺 ingress sha（老手工升级），仍允许对比路由列表。
        img_ref = str(entry.get("image_ref") or "").strip()
        img_ready = container_registry.is_valid_image_ref(img_ref)
        catalog_entries.append(
            {
                "tag": entry["tag"],
                "version": entry["version"],
                "revision": rev,
                "short_sha": entry.get("short_sha") or rev[:12],
                "full_version": entry.get("full_version") or f"{entry['version']}+{rev[:12]}",
                "released_at": entry.get("released_at") or "",
                "summary": entry.get("summary") or "",
                "changelog_sections": _normalize_changelog_sections(entry.get("changelog_sections")),
                "ingress_routes": list(entry.get("ingress_routes") or []),
                "ingress_diff": diff,
                "tool_ingress_sha256": target_tool_sha,
                "tool_ingress_changed": tool_ingress_changed,
                "image_ref": img_ref if img_ready else "",
                "image_digest": str(entry.get("image_digest") or "") if img_ready else "",
                "image_repo": str(entry.get("image_repo") or "") if img_ready else "",
                "image_tag": str(entry.get("image_tag") or "") if img_ready else "",
                "image_ready": img_ready,
                "distribution_mode": "oci" if img_ready else "unbuilt",
            }
        )

    latest = catalog_entries[0] if catalog_entries else None
    update_available = bool(latest and current_version and current_version != latest["full_version"])
    history = wizard_jobs.list_jobs_for_environment(
        registry_path,
        env,
        actions=(
            "infra_provision",
            "publish_environment",
            "release_probe",
            "environment_upgrade",
            "environment_rollback",
        ),
        limit=20,
    )

    return {
        "schema": "aiops-release-overview/1",
        "environment": env,
        "is_control": is_control,
        "control_version": control_version,
        "enrolled": enrolled,
        "gateway_url": gateway_url,
        "current_version": current_version,
        "current_revision": current_revision,
        "python_minor": str(env_state.get("python_minor") or ""),
        "runtime_mode": str(
            env_state.get("runtime_mode") or ("docker" if current_version and not is_control else "")
        ),
        "current_image_digest": str(env_state.get("current_image_digest") or ""),
        "current_image_ref": str(env_state.get("current_image_ref") or ""),
        "docker_available": env_state.get("docker_available"),
        "business_mutations": str(
            env_state.get("business_mutations") or ("disabled" if current_version else "")
        ),
        "health_ok": env_state.get("health_ok"),
        "last_probed_at": env_state.get("last_probed_at"),
        "current_ingress_routes": current_routes,
        "tool_ingress_present": tool_ingress_present,
        "current_tool_ingress_sha256": current_tool_ingress_sha,
        "rollback_target": env_state.get("rollback_target"),
        "catalog_updated_at": catalog_doc.get("updated_at"),
        "available_releases": catalog_entries,
        "latest_release": latest,
        "update_available": update_available,
        "history": history,
    }
