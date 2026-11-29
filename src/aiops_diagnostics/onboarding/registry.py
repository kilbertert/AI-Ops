"""平台环境/租户登记写路径与管理入口（只读视图已下沉至 ``common/environment_registry.py``，ADR-0384）。"""

from __future__ import annotations

import json
from pathlib import Path

from aiops_diagnostics.common.environment_registry import (
    ACTOR_PATTERN as ACTOR_PATTERN,
)
from aiops_diagnostics.common.environment_registry import (
    MANAGED_SCHEMA as MANAGED_SCHEMA,
)
from aiops_diagnostics.common.environment_registry import (
    MAX_BYTES as MAX_BYTES,
)
from aiops_diagnostics.common.environment_registry import (
    SCHEMA as SCHEMA,
)
from aiops_diagnostics.common.environment_registry import (
    EnvironmentRegistry as EnvironmentRegistry,
)
from aiops_diagnostics.common.environment_registry import (
    EnvironmentRegistryError as EnvironmentRegistryError,
)
from aiops_diagnostics.common.environment_registry import (
    for_settings as for_settings,
)
from aiops_diagnostics.common.environment_registry import (
    load as load,
)
from aiops_diagnostics.common.environment_registry import (
    require_registered as require_registered,
)
from aiops_diagnostics.common.environment_registry import (
    validate as validate,
)
from aiops_diagnostics.common.environment_registry import (
    validate_managers as validate_managers,
)
from aiops_diagnostics.common.private_files import (
    ensure_private_directory,
    validate_private_directory,
    validate_private_file,
    write_private_text,
)
from aiops_diagnostics.common.scalar_rules import (
    format_stored_time,
    now_utc,
    unique_json_object,
)

#: 兼容别名：与 ``common.environment_registry.EnvironmentRegistryError`` 指向同一异常类，
#: 确保包内外捕获 ``RegistryError`` 与 ``EnvironmentRegistryError`` 双向等价。
RegistryError = EnvironmentRegistryError


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    return unique_json_object(pairs, error_cls=RegistryError, message="登记包含重复字段")


def apply(path: Path, rows: list[dict], *, expected_revision: int, actor: str, managers=None) -> int:
    validate(rows, managed=managers is not None)
    if managers is not None:
        validate_managers(managers, rows)
    return _write(path, rows, expected_revision=expected_revision, actor=actor, managers=managers)


def migrate(path: Path, *, expected_revision: int, actor: str) -> int:
    return _write(path, None, expected_revision=expected_revision, actor=actor, managers=[])


def _write(path, rows, *, expected_revision, actor, managers):
    import copy
    import fcntl
    import os

    if type(expected_revision) is not int or expected_revision < 0:
        raise RegistryError("登记预期版本必须是非负整数")
    if not isinstance(actor, str) or not ACTOR_PATTERN.fullmatch(actor):
        raise RegistryError("操作人标识无效")
    path = Path(path).absolute()
    # 专用私有目录，锁覆盖读取、比较版本和原子替换，避免并发丢失更新。
    if any(parent.is_symlink() for parent in path.parents):
        raise RegistryError("登记路径包含符号链接目录")
    if path.parent.exists():
        validate_private_directory(path.parent)
    else:
        ensure_private_directory(path.parent)
    fd = os.open(str(path) + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        old = load(path) if path.exists() or path.is_symlink() else {"revision": 0, "audit": []}
        if old["revision"] != expected_revision:
            raise RegistryError("ENVIRONMENT_REGISTRY_REVISION_CONFLICT")
        if rows is None:
            if old.get("schema") != SCHEMA:
                raise RegistryError("ENVIRONMENT_REGISTRY_MIGRATION_REQUIRED")
            backup = path.with_name(path.name + f".v1-r{expected_revision}.backup")
            original = json.dumps(old, ensure_ascii=False, indent=2) + "\n"
            if backup.exists() or backup.is_symlink():
                validate_private_file(backup)
                if backup.read_text() != original:
                    raise RegistryError("ENVIRONMENT_REGISTRY_BACKUP_CONFLICT")
            else:
                write_private_text(backup, original)
            rows = copy.deepcopy(old["environments"])
            for row in rows:
                row.update(name=row["id"], company_gateway_url="")
                for tenant in row["tenants"]:
                    tenant["name"] = tenant["id"]
            validate(rows, managed=True)
        elif old.get("schema") == SCHEMA and managers is not None:
            raise RegistryError("ENVIRONMENT_REGISTRY_MIGRATION_REQUIRED")
        if old.get("schema") == MANAGED_SCHEMA and managers is None:
            raise RegistryError("ENVIRONMENT_REGISTRY_DOWNGRADE_REFUSED")
        revision = expected_revision + 1
        body = {
            "schema": MANAGED_SCHEMA if managers is not None else SCHEMA,
            "revision": revision,
            "environments": rows,
            "audit": [
                *old["audit"],
                {"revision": revision, "actor": actor, "at": format_stored_time(now_utc())},
            ],
        }
        if managers is not None:
            body["managers"] = managers
        content = json.dumps(body, ensure_ascii=False, indent=2) + "\n"
        if len(content.encode()) > MAX_BYTES:
            raise RegistryError("登记文件超过大小上限")
        write_private_text(path, content)
        return revision
