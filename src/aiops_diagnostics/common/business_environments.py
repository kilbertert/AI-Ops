"""平台已批准的业务环境清单（只读加载，下沉至 ``common/``，ADR-0384）。

开通新客户时自动取到已批准的业务连接（CPMS 地址），不再按租户修改服务器环境变量并重启网关。
环境变量 ``AIOPS_GATEWAY_CHARGING_STATUS_BASE_URL`` 仍是权威覆盖，清单仅作为未按租户钉死时的回退来源。
清单项只能由部署侧私有文件声明，多于一项且未显式声明唯一默认时拒绝（fail-closed）。
"""

from __future__ import annotations

import json
from pathlib import Path

from aiops_diagnostics.common.private_files import PrivatePathError, validate_private_file

SCHEMA = "aiops-business-environments/1"
MAX_CATALOGUE_BYTES = 64 * 1024


class BusinessCatalogueError(RuntimeError):
    """清单不可用。启动时就应当失败，而不是在第一次开通时才失败。"""


def load(path: str | Path | None) -> tuple[dict, ...]:
    """读整份清单并逐条校验形状。任何一条不合格则整份拒绝（不降级、不跳过）。"""
    if not path:
        return ()
    declared = Path(str(path)).expanduser().absolute()
    try:
        validate_private_file(declared)
        if declared.stat().st_size > MAX_CATALOGUE_BYTES:
            raise BusinessCatalogueError("business environment catalogue is too large")
        raw = json.loads(declared.read_text(encoding="utf-8"))
    except (OSError, ValueError, PrivatePathError) as exc:
        raise BusinessCatalogueError("business environment catalogue is unavailable") from exc
    if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
        raise BusinessCatalogueError("unsupported business environment catalogue schema")
    rows = raw.get("environments")
    if not isinstance(rows, list):
        raise BusinessCatalogueError("business environment catalogue declares no list")
    entries: list[dict] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            raise BusinessCatalogueError("business environment entry is not an object")
        identifier = row.get("id")
        base_url = row.get("base_url")
        if not isinstance(identifier, str) or not identifier or identifier in seen:
            raise BusinessCatalogueError("business environment id is missing or duplicated")
        if not isinstance(base_url, str) or not base_url.strip():
            raise BusinessCatalogueError("business environment base_url is missing")
        # 地址合法性由调用方（gateway_config.validate）复用 canonical_gateway_url 校验，避免包内环。
        seen.add(identifier)
        entries.append(
            {**row, "id": identifier, "base_url": base_url.strip(), "default": row.get("default") is True}
        )
    if sum(1 for entry in entries if entry["default"]) > 1:
        raise BusinessCatalogueError("business environment catalogue declares two defaults")
    return tuple(entries)


def approved_base_url(entries: tuple[dict, ...]) -> str:
    """从已批准清单里取出唯一可用地址；取不到或无法唯一确定时返回空串。"""
    if not entries:
        return ""
    if len(entries) == 1:
        return entries[0]["base_url"]
    defaults = [entry for entry in entries if entry["default"]]
    return defaults[0]["base_url"] if len(defaults) == 1 else ""


def is_ambiguous(entries: tuple[dict, ...]) -> bool:
    return len(entries) > 1 and not approved_base_url(entries)
