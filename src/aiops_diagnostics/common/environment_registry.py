"""平台环境/租户只读登记视图与准入校验原语（ADR-0384）。

从 ``onboarding/registry.py`` 下沉纯只读校验、加载、冻结视图（``EnvironmentRegistry``）
及准入检查（``require_registered`` / ``for_settings``）至基础层 ``common/``，
使 10 个核心业务/基础包在不反向依赖 ``onboarding`` 的前提下共享同一权威准入契约。
写路径（``apply`` / ``migrate`` / 锁与备份）保留在 ``onboarding/registry.py``。

本模块严格只使用 Python 标准库与零第三方依赖的内部原语，保证 ``aiops-dify-edge``
等轻量化容器在 ``python3 -S`` 环境下可直接导入。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from aiops_diagnostics.common.endpoint_policy import require_secure_endpoint
from aiops_diagnostics.common.private_files import (
    PrivatePathError,
    validate_private_directory,
    validate_private_file,
)
from aiops_diagnostics.common.scalar_rules import (
    REFERENCE_PATTERN,
    format_stored_time,
    parse_stored_time,
    unique_json_object,
)
from aiops_diagnostics.gateway.deployment_environment import canonical_environment

SCHEMA = "aiops-environment-registry/1"
MANAGED_SCHEMA = "aiops-environment-registry/2"
MAX_BYTES = 8 * 1024 * 1024
ACTOR_PATTERN = re.compile(r"[A-Za-z0-9_.@-]{1,128}")


class EnvironmentRegistryError(ValueError):
    """环境/租户登记校验、加载或准入拒绝基类异常（ADR-0384）。"""


def _unique_registry_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    return unique_json_object(pairs, error_cls=EnvironmentRegistryError, message="登记包含重复字段")


def _display_name(value: object) -> None:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 128
        or value != value.strip()
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
    ):
        raise EnvironmentRegistryError("名称须为1至128个可显示字符")


def validate(rows: object, *, managed: bool = False) -> list[dict]:
    if not isinstance(rows, list) or not (0 if managed else 1) <= len(rows) <= 64:
        raise EnvironmentRegistryError("环境清单数量无效")
    identifiers: set[str] = set()
    endpoints: set[tuple[str, str, int]] = set()
    for row in rows:
        fields = {"id", "enabled", "gateway_url", "cpms_base_url", "config_ref", "tenants"}
        if managed:
            fields |= {"name", "company_gateway_url"}
        if not isinstance(row, dict) or set(row) != fields:
            raise EnvironmentRegistryError("环境登记字段不完整或含未知字段")
        identifier = row["id"]
        if not isinstance(identifier, str) or canonical_environment(identifier) != identifier:
            raise EnvironmentRegistryError("环境编号不规范")
        if identifier in identifiers or type(row["enabled"]) is not bool:
            raise EnvironmentRegistryError("环境编号重复或启用状态无效")
        identifiers.add(identifier)
        for key in ("gateway_url", "cpms_base_url"):
            value = row[key]
            if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 for c in value):
                raise EnvironmentRegistryError("业务地址无效")
            if urlsplit(value).port == 0:
                raise EnvironmentRegistryError("业务地址端口不能为0")
            if require_secure_endpoint(value, what=key) != value:
                raise EnvironmentRegistryError("业务地址必须使用规范形式")
        parsed = urlsplit(row["gateway_url"])
        endpoint = (
            parsed.scheme,
            (parsed.hostname or "").lower(),
            parsed.port or (443 if parsed.scheme == "https" else 80),
        )
        if parsed.path or parsed.port == 0 or endpoint in endpoints:
            raise EnvironmentRegistryError("环境Gateway须独立且不含路径")
        endpoints.add(endpoint)
        if not isinstance(row["config_ref"], str) or not Path(row["config_ref"]).is_absolute():
            raise EnvironmentRegistryError("环境配置引用须为绝对路径")
        if managed:
            _display_name(row["name"])
            company_endpoint = row["company_gateway_url"]
            if company_endpoint:
                if (
                    not isinstance(company_endpoint, str)
                    or urlsplit(company_endpoint).scheme != "https"
                    or any(c.isspace() or ord(c) < 32 for c in company_endpoint)
                    or require_secure_endpoint(company_endpoint, what="公司网关") != company_endpoint
                ):
                    raise EnvironmentRegistryError("公司网关须为规范HTTPS地址")
            elif not isinstance(company_endpoint, str):
                raise EnvironmentRegistryError("公司网关地址无效")
        tenants = row["tenants"]
        if not isinstance(tenants, list) or len(tenants) > 10000:
            raise EnvironmentRegistryError("租户清单无效")
        seen: set[str] = set()
        for tenant in tenants:
            tenant_fields = {"id", "enabled", "name"} if managed else {"id", "enabled"}
            if not isinstance(tenant, dict) or set(tenant) != tenant_fields:
                raise EnvironmentRegistryError("租户登记字段无效")
            tid = tenant["id"]
            if not isinstance(tid, str) or not REFERENCE_PATTERN.fullmatch(tid):
                raise EnvironmentRegistryError("租户编号无效")
            if tid in seen or type(tenant["enabled"]) is not bool:
                raise EnvironmentRegistryError("租户编号重复或启用状态无效")
            if managed:
                _display_name(tenant["name"])
            seen.add(tid)
    return rows


def validate_managers(managers: object, rows: list[dict]) -> None:
    if not isinstance(managers, list) or len(managers) > 256:
        raise EnvironmentRegistryError("环境管理授权无效")
    environments = {r["id"] for r in rows}
    seen: set[tuple[str, str, str]] = set()
    for manager in managers:
        if not isinstance(manager, dict) or set(manager) != {
            "environment",
            "tenant_id",
            "user_id",
            "environments",
        }:
            raise EnvironmentRegistryError("环境管理授权字段无效")
        for key in ("environment", "tenant_id", "user_id"):
            if not isinstance(manager[key], str) or not REFERENCE_PATTERN.fullmatch(manager[key]):
                raise EnvironmentRegistryError("环境管理主体无效")
        scope = manager["environments"]
        if (
            not isinstance(scope, list)
            or not scope
            or (
                scope != ["*"]
                and (
                    manager["environment"] not in environments
                    or any(not isinstance(v, str) or v not in environments for v in scope)
                )
            )
            or len(scope) != len(set(scope))
        ):
            raise EnvironmentRegistryError("环境管理范围无效")
        identity = (manager["environment"], manager["tenant_id"], manager["user_id"])
        if identity in seen:
            raise EnvironmentRegistryError("环境管理主体重复")
        seen.add(identity)


def load(path: str | Path) -> dict:
    try:
        resolved = Path(path)
        if any(parent.is_symlink() for parent in resolved.absolute().parents):
            raise EnvironmentRegistryError("登记路径包含符号链接目录")
        validate_private_directory(resolved.parent)
        validate_private_file(resolved)
        if resolved.stat().st_size > MAX_BYTES:
            raise EnvironmentRegistryError("登记文件超过大小上限")
        body = json.loads(resolved.read_text(encoding="utf-8"), object_pairs_hook=_unique_registry_object)
        if not isinstance(body, dict):
            raise EnvironmentRegistryError("登记文件形状错误")
        managed = body.get("schema") == MANAGED_SCHEMA
        fields = {"schema", "revision", "environments", "audit"} | ({"managers"} if managed else set())
        if set(body) != fields:
            raise EnvironmentRegistryError("登记文件形状错误")
        if (
            body["schema"] not in (SCHEMA, MANAGED_SCHEMA)
            or type(body["revision"]) is not int
            or body["revision"] < 1
        ):
            raise EnvironmentRegistryError("登记版本无效")
        if not isinstance(body["audit"], list) or len(body["audit"]) != body["revision"]:
            raise EnvironmentRegistryError("登记审计不完整")
        for revision, record in enumerate(body["audit"], 1):
            if (
                not isinstance(record, dict)
                or set(record) != {"revision", "actor", "at"}
                or type(record["revision"]) is not int
                or record["revision"] != revision
            ):
                raise EnvironmentRegistryError("登记审计版本错误")
            if not isinstance(record["actor"], str) or not ACTOR_PATTERN.fullmatch(record["actor"]):
                raise EnvironmentRegistryError("登记审计操作人错误")
            if (
                not isinstance(record["at"], str)
                or format_stored_time(parse_stored_time(record["at"])) != record["at"]
            ):
                raise EnvironmentRegistryError("登记审计时间错误")
        validate(body["environments"], managed=managed)
        if managed:
            validate_managers(body["managers"], body["environments"])
        return body
    except (OSError, ValueError, TypeError, PrivatePathError) as exc:
        raise EnvironmentRegistryError("ENVIRONMENT_REGISTRY_UNAVAILABLE") from exc


class EnvironmentRegistry:
    """只读环境/租户登记视图：启动即冻结端点四元组，准入每次重读当前启停状态。"""

    def __init__(self, path: str | Path, environment: str):
        self.path = path
        self.environment = canonical_environment(environment)
        self._configuration: tuple[str, str, str, str] | None = None
        row = self.entry()
        self._configuration = (
            row["gateway_url"],
            row["cpms_base_url"],
            row["config_ref"],
            row.get("company_gateway_url", ""),
        )

    def _load_entry(self) -> tuple[dict, dict]:
        body = load(self.path)
        row = next((r for r in body["environments"] if r["id"] == self.environment), None)
        if row is None:
            raise EnvironmentRegistryError("ENVIRONMENT_NOT_REGISTERED")
        if self._configuration is not None and self._configuration != (
            row["gateway_url"],
            row["cpms_base_url"],
            row["config_ref"],
            row.get("company_gateway_url", ""),
        ):
            raise EnvironmentRegistryError("ENVIRONMENT_CONFIGURATION_CHANGED")
        return body, row

    def entry(self) -> dict:
        return self._load_entry()[1]

    def require_enabled(self) -> dict:
        row = self.entry()
        if not row["enabled"]:
            raise EnvironmentRegistryError("TENANT_ENVIRONMENT_NOT_ENABLED")
        return row

    def enabled_tenant_ids(self) -> frozenset[str]:
        row = self.require_enabled()
        return frozenset(t["id"] for t in row["tenants"] if t["enabled"])

    def is_manager(self, tenant_id: str, user_id: str) -> bool:
        body, _ = self._load_entry()
        if body.get("schema") != MANAGED_SCHEMA or not tenant_id or not user_id:
            return False
        return any(
            m["environment"] == self.environment and m["tenant_id"] == tenant_id and m["user_id"] == user_id
            for m in body["managers"]
        )

    def require(self, tenant_id: str) -> dict:
        row = self.require_enabled()
        if not any(t["id"] == tenant_id and t["enabled"] for t in row["tenants"]):
            raise EnvironmentRegistryError("TENANT_ENVIRONMENT_NOT_ENABLED")
        return row


def require_registered(runtime: object, tenant_id: str) -> dict | None:
    """复用启动时冻结的环境连接，工具与后台交付不能重新选址。"""
    if not getattr(getattr(runtime, "gateway_settings", None), "environment_registry_file", ""):
        return None
    registry = getattr(runtime, "environment_registry", None)
    if registry is None:
        raise EnvironmentRegistryError("ENVIRONMENT_REGISTRY_UNAVAILABLE")
    return registry.require(tenant_id)


def for_settings(settings: object) -> EnvironmentRegistry:
    """每个设置实例只绑定一次连接；租户启停仍逐次读取当前登记。"""
    registry = getattr(settings, "_environment_registry", None)
    if registry is None:
        registry = EnvironmentRegistry(settings.environment_registry_file, settings.environment)
        settings._environment_registry = registry
    return registry
