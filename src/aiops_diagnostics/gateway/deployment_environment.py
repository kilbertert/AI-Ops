"""部署环境标识的兼容入口；校验规则由 common 统一维护。"""

from aiops_diagnostics.common.deployment_environment import (
    ENVIRONMENT_FORMAT_MESSAGE,
    ENVIRONMENT_PATTERN,
    canonical_environment,
    require_deployment_identity,
)

__all__ = [
    "ENVIRONMENT_FORMAT_MESSAGE",
    "ENVIRONMENT_PATTERN",
    "canonical_environment",
    "require_deployment_identity",
]
