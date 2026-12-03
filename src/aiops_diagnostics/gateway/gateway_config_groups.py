"""Gateway 配置的强类型分组视图、双角色 Profile 视图与分段校验（P2.7 + ADR-0386）。

将 `GatewayServerSettings` 的 80+ 扁平字段按职责归为五组强类型只读子配置，
新增双角色配置 Profile 视图 `GatewayRoleProfile`（`AIOPS_GATEWAY_ROLE`），
并将 `common.config.Settings` 以 `DataSourcesConfig` 纳入同一配置树：

- `HttpServerConfig`：角色 `role`、监听、工作线程、路径、路由阈值、内部令牌与日志级别
- `CallerAuthConfig`：OAuth2 内省、C 端 3rd_session 与管家公司令牌鉴权
- `DifyIntegrationConfig`：Dify 控制台/发布/检索/调试/试用与内网开户凭据
- `KnowledgeConfig`：kb-service、受限委派、签名媒体与 RAGFlow 控制台
- `OnboardingConfig`：部署/执行环境标识、环境目录、业务连接与执行/路由绑定
- `GatewayRoleProfile`：`compat` / `control-plane` / `customer-edge` 结构化只读角色视图与启动期边界校验
- `DataSourcesConfig`：`common.config.Settings`（MySQL/TDengine/Redis/UPMS/Dis/SSH/模型）的统一类型别名

对外环境变量（`AIOPS_GATEWAY_*`）与 `GatewayServerSettings` 扁平字段名保持 100% 兼容，
不改变任何部署配置键或现有调用方代码。
"""

from __future__ import annotations

import os
import secrets
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

from aiops_diagnostics.common.config import Settings as DataSourcesConfig
from aiops_diagnostics.common.config import provider_env_suffix
from aiops_diagnostics.common.endpoint_policy import (
    canonical_gateway_url,
    require_secure_endpoint,
)
from aiops_diagnostics.common.platform_paths import default_key_dir
from aiops_diagnostics.common.private_files import PrivatePathError, validate_private_file
from aiops_diagnostics.gateway.deployment_environment import (
    canonical_environment,
    require_deployment_identity,
)
from aiops_diagnostics.gateway.gateway_logging import DEFAULT_LOG_LEVEL, parse_log_level

#: Gateway 角色配置 Profile 枚举（ADR-0386）。
GATEWAY_ROLE_COMPAT = "compat"
GATEWAY_ROLE_CONTROL_PLANE = "control-plane"
GATEWAY_ROLE_CUSTOMER_EDGE = "customer-edge"
GATEWAY_ROLES = frozenset(
    {
        GATEWAY_ROLE_COMPAT,
        GATEWAY_ROLE_CONTROL_PLANE,
        GATEWAY_ROLE_CUSTOMER_EDGE,
    }
)

#: ``control-plane`` 角色至少须配置其中一项中心控制/管理面锚点字段。
CONTROL_PLANE_ANCHOR_FIELDS: tuple[str, ...] = (
    "dify_publish_api_key",
    "dify_console_base_url",
    "dify_inner_api_base_url",
    "environment_management_registry_file",
    "environment_onboarding_file",
)

#: ``control-plane`` 角色禁止配置的纯客户边缘限制字段。
CONTROL_PLANE_FORBIDDEN_FIELDS: tuple[str, ...] = ("knowledge_delegation_file",)

#: ``customer-edge`` 角色启动期强制禁止配置的中心管理/Dify 控制台/RAGFlow 治理字段（全部默认空串）。
CUSTOMER_EDGE_FORBIDDEN_FIELDS: tuple[str, ...] = (
    "dify_console_base_url",
    "dify_console_api_key",
    "dify_external_knowledge_api_id",
    "dify_publish_api_key",
    "dify_inner_api_base_url",
    "dify_inner_api_key",
    "dify_workspace_model_api_key",
    "dify_knowledge_api_key",
    "dify_knowledge_bindings",
    "dify_debug_api_key",
    "dify_debug_tenant",
    "dify_debug_knowledge_ids",
    "dify_trial_api_key",
    "dify_trial_debug_tenant",
    "ragflow_credential_key",
    "ragflow_embedding_base_url",
    "ragflow_embedding_api_key",
    "ragflow_console_base_url",
    "ragflow_console_public_url",
    "ragflow_console_public_pem",
    "ragflow_console_cookie_domain",
    "environment_management_registry_file",
    "environment_onboarding_file",
    "environment_installation_file",
    "business_environments_file",
)

#: ``customer-edge`` 角色禁止在进程环境或私有 ``production.env`` 中配置的静态模型推理密钥键名。
CUSTOMER_EDGE_FORBIDDEN_MODEL_ENV_KEYS: tuple[str, ...] = (
    "AIOPS_CODEX_API_KEY",
    "AIOPS_CODEX_API_KEY_FILE",
    "AIOPS_CODEX_KEY_DIR",
    "AIOPS_MODEL_KEY",
)

__all__ = [
    "CONFIG_GROUP_TYPES",
    "CONTROL_PLANE_ANCHOR_FIELDS",
    "CONTROL_PLANE_FORBIDDEN_FIELDS",
    "CUSTOMER_EDGE_FORBIDDEN_FIELDS",
    "CUSTOMER_EDGE_FORBIDDEN_MODEL_ENV_KEYS",
    "GATEWAY_ROLES",
    "GATEWAY_ROLE_COMPAT",
    "GATEWAY_ROLE_CONTROL_PLANE",
    "GATEWAY_ROLE_CUSTOMER_EDGE",
    "CallerAuthConfig",
    "DataSourcesConfig",
    "DifyIntegrationConfig",
    "GatewayRoleProfile",
    "HttpServerConfig",
    "KnowledgeConfig",
    "OnboardingConfig",
    "build_group",
    "build_role_profile",
    "parse_gateway_role",
]


def parse_gateway_role(value: str) -> str:
    """校验并返回规范的 ``AIOPS_GATEWAY_ROLE`` 取值；未知值或显式空串 fail-closed 拒绝。"""
    normalized = (value or "").strip()
    if normalized not in GATEWAY_ROLES:
        allowed = ", ".join(sorted(GATEWAY_ROLES))
        raise ValueError(
            f"AIOPS_GATEWAY_ROLE is invalid: {value!r} (expected one of: {allowed}) / 网关角色配置无效"
        )
    return normalized


@dataclass(frozen=True, slots=True)
class HttpServerConfig:
    """网关进程基础运行参数、角色 Profile、监听地址与进程间内部令牌。"""

    data_home: Path
    database_file: Path
    server_config_file: Path | None = None
    bind_host: str = "127.0.0.1"
    port: int = 8787
    max_workers: int = 2
    public_base_url: str = ""
    log_level: str = DEFAULT_LOG_LEVEL
    internal_token_secret: str = field(repr=False, default="")
    internal_token_expire_seconds: int = 300
    download_center_upms_base_url: str = ""
    download_center_mall_base_url: str = ""
    download_center_upload_export_type: int = 3101
    download_center_download_export_type: int = 10086
    download_center_timeout_seconds: float = 15.0
    role: str = GATEWAY_ROLE_COMPAT
    native_relay_file: str = ""
    native_max_workers: int = 8
    native_tenant_max_concurrent: int = 4
    native_tenant_max_queued: int = 8
    native_max_queue_total: int = 32
    native_queue_timeout_seconds: float = 30.0

    def validate(self, *, require_server_config_file: bool = True) -> None:
        parse_gateway_role(self.role)
        if not self.bind_host or any(character.isspace() for character in self.bind_host):
            raise ValueError("AIOPS_GATEWAY_BIND is invalid")
        parse_log_level(self.log_level)
        if not 1 <= self.port <= 65535:
            raise ValueError("AIOPS_GATEWAY_PORT must be between 1 and 65535")
        if not 1 <= self.max_workers <= 16:
            raise ValueError("AIOPS_GATEWAY_MAX_WORKERS must be between 1 and 16")
        for name, low, high in (
            ("native_max_workers", 1, 64),
            ("native_tenant_max_concurrent", 1, 64),
            ("native_tenant_max_queued", 0, 128),
            ("native_max_queue_total", 0, 512),
            ("native_queue_timeout_seconds", 1.0, 300.0),
        ):
            if not low <= getattr(self, name) <= high:
                raise ValueError(f"AIOPS_GATEWAY_{name.upper()} must be between {low} and {high}")
        if not 1 <= self.internal_token_expire_seconds <= 3600:
            raise ValueError("AIOPS_GATEWAY_INTERNAL_TOKEN_EXPIRE_SECONDS must be between 1 and 3600")
        if require_server_config_file and (
            self.server_config_file is None or not self.server_config_file.is_file()
        ):
            raise ValueError("gateway server production.env does not exist")


@dataclass(frozen=True, slots=True)
class CallerAuthConfig:
    """调用方身份校验配置（OAuth2 内省、C 端 3rd_session 与管家公司令牌）。"""

    introspection_url: str = ""
    introspection_client_id: str = ""
    introspection_client_secret: str = field(repr=False, default="")
    standard_api_audience: str = "aiops-api"
    introspection_timeout_seconds: int = 5
    third_session_service_token: str = field(repr=False, default="")
    third_session_key_prefix: str = "app:3rd_session:"
    company_check_token_url: str = ""
    company_token_client_id: str = ""
    company_token_client_secret: str = field(repr=False, default="")
    company_source_key: str = field(repr=False, default="")
    company_jwt_key: str = field(repr=False, default="")
    trust_company_payload: bool = True
    company_gateway_trust_file: str = ""

    def validate(self, *, min_source_key_length: int) -> None:
        if not 1 <= self.introspection_timeout_seconds <= 30:
            raise ValueError("AIOPS_GATEWAY_INTROSPECTION_TIMEOUT_SECONDS must be between 1 and 30")
        if self.company_check_token_url and not (
            self.company_token_client_id and self.company_token_client_secret
        ):
            raise ValueError(
                "AIOPS_GATEWAY_COMPANY_TOKEN_CLIENT_ID and _CLIENT_SECRET are required "
                "when a company check_token URL is set"
            )
        if self.company_jwt_key and self.company_check_token_url:
            raise ValueError(
                "AIOPS_GATEWAY_COMPANY_JWT_KEY and AIOPS_GATEWAY_COMPANY_CHECK_TOKEN_URL are "
                "mutually exclusive: token validity must have exactly one authority"
            )
        if self.company_source_key and not (self.company_check_token_url or self.company_jwt_key):
            raise ValueError(
                "AIOPS_GATEWAY_COMPANY_CHECK_TOKEN_URL or AIOPS_GATEWAY_COMPANY_JWT_KEY is required "
                "when a source key is set"
            )
        if self.company_source_key and len(self.company_source_key) < min_source_key_length:
            raise ValueError(
                f"AIOPS_GATEWAY_COMPANY_SOURCE_KEY must be at least {min_source_key_length} characters"
            )


@dataclass(frozen=True, slots=True)
class DifyIntegrationConfig:
    """Dify 控制台、发布/检索/调试/试用路由及内网工作区开户配置。"""

    dify_chat_base_url: str = ""
    dify_console_base_url: str = ""
    dify_console_api_key: str = field(repr=False, default="")
    dify_external_knowledge_api_id: str = ""
    dify_publish_api_key: str = field(repr=False, default="")
    dify_knowledge_api_key: str = field(repr=False, default="")
    dify_knowledge_bindings: str = ""
    dify_knowledge_autoregister: bool = True
    dify_debug_api_key: str = field(repr=False, default="")
    dify_debug_tenant: str = ""
    dify_debug_knowledge_ids: str = ""
    dify_trial_api_key: str = field(repr=False, default="")
    dify_trial_debug_tenant: str = ""
    dify_inner_api_base_url: str = ""
    dify_inner_api_key: str = field(repr=False, default="")
    dify_workspace_model_api_key: str = field(repr=False, default="")
    dify_workspace_model_endpoint: str = "https://api.deepseek.com/v1"
    chat_dify_key_dir: str = ""
    operator_trial_login_url: str = ""
    operator_trial_key: str = field(repr=False, default="")

    def validate(self, *, parse_knowledge_bindings: Any) -> None:
        if bool(self.operator_trial_login_url) != bool(self.operator_trial_key):
            raise ValueError("operator trial login URL and key must be configured together")
        if self.operator_trial_key:
            if len(self.operator_trial_key) < 32:
                raise ValueError("operator trial key must contain at least 32 characters")
            canonical_gateway_url(self.operator_trial_login_url)
        if self.dify_chat_base_url:
            canonical_gateway_url(self.dify_chat_base_url)
        if self.dify_knowledge_bindings and not self.dify_knowledge_api_key:
            raise ValueError(
                "AIOPS_GATEWAY_DIFY_KNOWLEDGE_API_KEY is required when Dify knowledge bindings are set"
            )
        if self.dify_knowledge_api_key and not self.dify_knowledge_bindings:
            raise ValueError(
                "AIOPS_GATEWAY_DIFY_KNOWLEDGE_BINDINGS is required when a Dify knowledge API key is set"
            )
        if self.dify_console_base_url and not self.dify_console_api_key:
            raise ValueError(
                "AIOPS_GATEWAY_DIFY_CONSOLE_API_KEY is required when a Dify console base URL is set"
            )
        if self.dify_console_api_key and not self.dify_console_base_url:
            raise ValueError(
                "AIOPS_GATEWAY_DIFY_CONSOLE_BASE_URL is required when a Dify console API key is set"
            )
        if self.dify_console_base_url:
            require_secure_endpoint(self.dify_console_base_url, what="AIOPS_GATEWAY_DIFY_CONSOLE_BASE_URL")
        if self.dify_publish_api_key and not (self.dify_console_base_url and self.dify_console_api_key):
            raise ValueError(
                "AIOPS_GATEWAY_DIFY_CONSOLE_BASE_URL/API_KEY are required when the Dify publish "
                "route is enabled (the route pulls from that console)"
            )
        for other_name, other in (
            ("AIOPS_GATEWAY_DIFY_KNOWLEDGE_API_KEY", self.dify_knowledge_api_key),
            ("AIOPS_GATEWAY_DIFY_DEBUG_API_KEY", self.dify_debug_api_key),
        ):
            if (
                self.dify_publish_api_key
                and other
                and secrets.compare_digest(self.dify_publish_api_key, other)
            ):
                raise ValueError(
                    f"AIOPS_GATEWAY_DIFY_PUBLISH_API_KEY must differ from {other_name} "
                    "(one key must not authorise both reading knowledge and publishing)"
                )
        if self.dify_debug_api_key and not self.dify_debug_tenant:
            raise ValueError("AIOPS_GATEWAY_DIFY_DEBUG_TENANT is required when a Dify debug API key is set")
        if self.dify_debug_tenant and not self.dify_debug_api_key:
            raise ValueError("AIOPS_GATEWAY_DIFY_DEBUG_API_KEY is required when a Dify debug tenant is set")
        if self.dify_debug_api_key and secrets.compare_digest(
            self.dify_debug_api_key, self.dify_knowledge_api_key
        ):
            raise ValueError(
                "AIOPS_GATEWAY_DIFY_DEBUG_API_KEY must differ from AIOPS_GATEWAY_DIFY_KNOWLEDGE_API_KEY"
            )
        if self.dify_debug_api_key and not self.dify_knowledge_api_key:
            raise ValueError(
                "AIOPS_GATEWAY_DIFY_KNOWLEDGE_API_KEY is required when a Dify debug identity is set "
                "(the debug identity narrows that route; it does not create it)"
            )
        if self.dify_trial_api_key and not self.dify_trial_debug_tenant:
            raise ValueError(
                "AIOPS_GATEWAY_DIFY_TRIAL_DEBUG_TENANT is required when the Dify trial route is enabled"
            )
        if self.dify_trial_debug_tenant and not self.dify_trial_api_key:
            raise ValueError(
                "AIOPS_GATEWAY_DIFY_TRIAL_API_KEY is required when a Dify trial debug tenant is set"
            )
        for other_name, other in (
            ("AIOPS_GATEWAY_DIFY_KNOWLEDGE_API_KEY", self.dify_knowledge_api_key),
            ("AIOPS_GATEWAY_DIFY_DEBUG_API_KEY", self.dify_debug_api_key),
            ("AIOPS_GATEWAY_DIFY_PUBLISH_API_KEY", self.dify_publish_api_key),
            ("AIOPS_GATEWAY_DIFY_CONSOLE_API_KEY", self.dify_console_api_key),
        ):
            if self.dify_trial_api_key and other and secrets.compare_digest(self.dify_trial_api_key, other):
                raise ValueError(
                    f"AIOPS_GATEWAY_DIFY_TRIAL_API_KEY must differ from {other_name} "
                    "(one key must not authorise both running a trial and another Dify surface)"
                )
        parse_knowledge_bindings(self.dify_knowledge_bindings)


@dataclass(frozen=True, slots=True)
class KnowledgeConfig:
    """知识库检索、受限知识委派、签名媒体与 RAGFlow 控制台跳转配置。"""

    kb_service_base_url: str = ""
    knowledge_delegation_file: str = ""
    kb_service_timeout_seconds: float = 10.0
    kb_search_max_results: int = 10
    media_signing_secret: str = field(repr=False, default="")
    media_ttl_seconds: int = 600
    ragflow_credential_key: str = field(repr=False, default="")
    ragflow_tenant_domain: str = "kb.internal"
    ragflow_embedding_base_url: str = ""
    ragflow_embedding_api_key: str = field(repr=False, default="")
    ragflow_embedding_model: str = "text-embedding-3-large"
    ragflow_console_base_url: str = ""
    ragflow_console_public_url: str = ""
    ragflow_console_public_pem: str = ""
    ragflow_console_cookie_domain: str = ""
    knowledge_hop_ttl_seconds: float = 60.0

    def validate(self) -> None:
        if self.knowledge_delegation_file and self.kb_service_base_url:
            raise ValueError("delegated knowledge cannot also expose shared kb-service")
        if not 1 <= self.kb_search_max_results <= 20:
            raise ValueError("AIOPS_GATEWAY_KB_SEARCH_MAX_RESULTS must be between 1 and 20")


@dataclass(frozen=True, slots=True)
class OnboardingConfig:
    """环境身份、多环境接入目录、业务连接与聊天/节点路由绑定配置。"""

    environment: str = ""
    execution_environment: str = ""
    charging_status_base_url: str = ""
    business_environments_file: str = ""
    environment_registry_file: str = ""
    environment_management_registry_file: str = ""
    environment_onboarding_file: str = ""
    environment_installation_file: str = ""
    environment_task_key: str = field(repr=False, default="")
    environment_manifest_file: str = ""
    consumer_order_chat_enabled: bool = False
    consumer_chatflow_enabled: bool = False
    consumer_publication_targets_file: str = ""
    agent_run_config_file: str = ""
    execution_manifest_file: str = ""
    chat_execution_bindings_file: str = ""
    chat_route_bindings_file: str = ""
    chat_node_targets_file: str = ""
    operator_profiles_file: str = ""
    operator_tsdata_url: str = ""

    def validate(
        self,
        *,
        settings: Any,
        safe_profile_name: Any,
        parse_charging_endpoints: Any,
        other_keys: tuple[str, ...],
        include_route_bindings_store: bool = True,
    ) -> str:
        """校验环境接入与执行绑定，返回归一化后的部署环境标识。"""
        normalized_env = canonical_environment(self.environment) if self.environment else ""
        if self.environment_task_key and (
            len(self.environment_task_key) < 32
            or any(value and secrets.compare_digest(self.environment_task_key, value) for value in other_keys)
        ):
            raise ValueError("environment task key must be independent and at least 32 characters")
        if self.charging_status_base_url:
            parse_charging_endpoints(self.charging_status_base_url)
            if not safe_profile_name.fullmatch(self.execution_environment):
                raise ValueError("charging status requires a logical execution environment")
        if self.environment_management_registry_file:
            from aiops_diagnostics.common.environment_registry import MANAGED_SCHEMA, load

            body = load(self.environment_management_registry_file)
            if body["schema"] != MANAGED_SCHEMA:
                raise ValueError("environment management requires managed registry")
            if (
                self.environment_registry_file
                and Path(self.environment_registry_file).resolve()
                != Path(self.environment_management_registry_file).resolve()
            ):
                raise ValueError("management and runtime must share the same environment registry")
        if self.environment_registry_file:
            if self.business_environments_file:
                raise ValueError("runtime environment registry cannot use a separate business catalogue")
            from aiops_diagnostics.common.environment_registry import for_settings

            row = for_settings(settings).entry()
            if Path(row["config_ref"]).resolve() != Path(settings.server_config_file).resolve():
                raise ValueError("environment registry configuration does not match this Gateway")
            if self.execution_environment and self.execution_environment != normalized_env:
                raise ValueError("execution environment does not match business environment")
        if self.business_environments_file:
            from aiops_diagnostics.common import business_environments

            try:
                for entry in business_environments.load(self.business_environments_file):
                    canonical_gateway_url(entry["base_url"])
            except (business_environments.BusinessCatalogueError, ValueError) as exc:
                raise ValueError(f"business environment catalogue is unusable: {exc}") from exc
        if self.consumer_order_chat_enabled and not self.charging_status_base_url:
            raise ValueError("consumer order chat requires its charging status endpoint")
        if self.agent_run_config_file and not (self.charging_status_base_url and self.execution_environment):
            raise ValueError("agent run delegation requires charging status settings")
        if self.execution_manifest_file and not self.agent_run_config_file:
            raise ValueError("execution manifest requires agent run delegation")
        if self.consumer_chatflow_enabled and not (
            settings.dify_chat_base_url and self.execution_environment
        ):
            raise ValueError("consumer chatflow requires Dify and execution environment")
        if self.chat_execution_bindings_file:
            from aiops_diagnostics.execution import chat_execution

            if not (self.charging_status_base_url and self.execution_environment):
                raise ValueError("chat execution requires charging status settings")
            try:
                bindings = chat_execution.load_bindings(self.chat_execution_bindings_file)
            except chat_execution.ChatBindingError as exc:
                raise ValueError(f"chat execution bindings are unusable: {exc}") from exc
            if (
                any(item.engine == chat_execution.ENGINE_DIFY for item in bindings)
                and not settings.dify_chat_base_url
            ):
                raise ValueError("dify chat execution requires a dify base url")
        if include_route_bindings_store:
            self.validate_route_bindings_store(settings=settings)
        if self.execution_manifest_file:
            from aiops_diagnostics.execution.execution_manifest import (
                ExecutionManifestError,
            )
            from aiops_diagnostics.execution.execution_manifest import (
                load as load_execution_manifest,
            )

            try:
                load_execution_manifest(self.execution_manifest_file)
            except ExecutionManifestError as exc:
                raise ValueError(f"execution manifest is invalid: {exc}") from exc
        return normalized_env

    def validate_route_bindings_store(self, *, settings: Any) -> None:
        """校验并按需初始化 ``chat_route_bindings_file`` 路由表（须在纯字段/URL 校验通过后执行）。"""
        if not self.chat_route_bindings_file:
            return
        from aiops_diagnostics.execution import chat_execution
        from aiops_diagnostics.execution.chat_route_bindings import (
            ChatRouteBindingStore,
            RouteBindingError,
        )

        try:
            chat_execution.assert_no_binding_collision(settings)
            managed = chat_execution._bindings_from_store(self.chat_route_bindings_file)
        except (chat_execution.ChatBindingError, RouteBindingError) as exc:
            raise ValueError(f"chat route bindings are unusable: {exc}") from exc
        if (
            any(item.engine == chat_execution.ENGINE_DIFY for item in managed)
            and not settings.dify_chat_base_url
        ):
            raise ValueError("dify chat execution requires a dify base url")
        try:
            ChatRouteBindingStore(Path(self.chat_route_bindings_file).expanduser().absolute())
        except (OSError, sqlite3.Error) as exc:  # pragma: no cover - 权限/磁盘问题
            raise ValueError(f"chat route bindings are unusable: {type(exc).__name__}") from exc


@dataclass(frozen=True, slots=True)
class GatewayRoleProfile:
    """Gateway 双角色配置 Profile 结构化只读视图与启动期 Fail-Closed 校验（ADR-0386）。"""

    role: str
    environment: str
    is_compat: bool
    is_control_plane: bool
    is_customer_edge: bool
    allows_dify_management: bool
    allows_central_model_keys: bool
    requires_explicit_environment: bool
    forbidden_setting_fields: tuple[str, ...]
    forbidden_model_env_keys: tuple[str, ...]
    control_plane_anchor_fields: tuple[str, ...]

    def validate(
        self,
        settings: Any,
        *,
        env_names: Mapping[str, str] | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> str:
        """按当前角色执行启动期配置自洽与最小边界校验，返回归一化角色名。"""
        role = parse_gateway_role(self.role)
        if parse_gateway_role(getattr(settings, "role", role)) != role:
            raise ValueError("GatewayRoleProfile does not match settings.role / 角色视图与配置不一致")
        if role == GATEWAY_ROLE_COMPAT:
            return GATEWAY_ROLE_COMPAT

        def _label(field_name: str) -> str:
            return env_names[field_name] if env_names and field_name in env_names else field_name

        try:
            require_deployment_identity(str(getattr(settings, "environment", "") or ""))
        except ValueError as exc:
            raise ValueError(
                f"AIOPS_GATEWAY_ROLE={role} requires explicit canonical AIOPS_GATEWAY_ENVIRONMENT "
                f"/ 显式角色必须配置规范的部署环境标识: {exc}"
            ) from exc

        if role == GATEWAY_ROLE_CONTROL_PLANE:
            forbidden = [
                _label(name)
                for name in CONTROL_PLANE_FORBIDDEN_FIELDS
                if str(getattr(settings, name, "") or "").strip()
            ]
            if forbidden:
                joined = ", ".join(sorted(forbidden))
                raise ValueError(
                    f"AIOPS_GATEWAY_ROLE=control-plane forbids pure customer-edge setting(s): {joined} "
                    "/ 中心控制面角色禁止配置纯客户边缘限制项"
                )
            has_anchor = any(
                str(getattr(settings, name, "") or "").strip() for name in CONTROL_PLANE_ANCHOR_FIELDS
            )
            if not has_anchor:
                anchors = ", ".join(_label(name) for name in CONTROL_PLANE_ANCHOR_FIELDS)
                raise ValueError(
                    "AIOPS_GATEWAY_ROLE=control-plane requires at least one central management "
                    f"setting ({anchors}) / 中心控制面角色至少须配置一项中心控制或 Dify 管理面配置"
                )
            if bool(str(getattr(settings, "dify_inner_api_base_url", "") or "").strip()) != bool(
                str(getattr(settings, "dify_inner_api_key", "") or "").strip()
            ):
                raise ValueError(
                    "AIOPS_GATEWAY_ROLE=control-plane requires AIOPS_GATEWAY_DIFY_INNER_API_BASE_URL "
                    "and AIOPS_GATEWAY_DIFY_INNER_API_KEY to be configured together "
                    "/ 中心控制面配置 Dify inner_api 时地址与密钥必须成对提供"
                )
            if bool(str(getattr(settings, "ragflow_embedding_base_url", "") or "").strip()) != bool(
                str(getattr(settings, "ragflow_embedding_api_key", "") or "").strip()
            ):
                raise ValueError(
                    "AIOPS_GATEWAY_ROLE=control-plane requires AIOPS_GATEWAY_RAGFLOW_EMBEDDING_BASE_URL "
                    "and AIOPS_GATEWAY_RAGFLOW_EMBEDDING_API_KEY to be configured together "
                    "/ 中心控制面配置 RAGFlow embedding 时地址与密钥必须成对提供"
                )
            return GATEWAY_ROLE_CONTROL_PLANE

        file_values = _read_private_config_file(settings)
        forbidden = []
        for name in CUSTOMER_EDGE_FORBIDDEN_FIELDS:
            label = _label(name)
            env_key = env_names[name] if env_names and name in env_names else ""
            # 同时核查生效配置与私有 production.env 原文，防止进程环境用空串覆盖磁盘残留中心密钥。
            in_settings = bool(str(getattr(settings, name, "") or "").strip())
            in_file = bool(env_key and str(file_values.get(env_key) or "").strip())
            if in_settings or in_file:
                forbidden.append(label)
        if forbidden:
            joined = ", ".join(sorted(forbidden))
            raise ValueError(
                f"AIOPS_GATEWAY_ROLE=customer-edge forbids central management or Dify/RAGFlow "
                f"control-plane setting(s): {joined} / 客户边缘角色禁止配置中心管理与 Dify 控制台密钥"
            )

        offending_model_keys = _detect_customer_edge_model_keys(
            settings=settings,
            environ=os.environ if environ is None else environ,
            file_values=file_values,
        )
        if offending_model_keys:
            joined = ", ".join(offending_model_keys)
            raise ValueError(
                f"AIOPS_GATEWAY_ROLE=customer-edge forbids outbound model inference key setting(s): "
                f"{joined} / 客户边缘角色禁止配置外联模型推理 API 密钥或密钥目录"
            )
        return GATEWAY_ROLE_CUSTOMER_EDGE


def _read_private_config_file(settings: Any) -> dict[str, str | None]:
    config_file = getattr(settings, "server_config_file", None)
    if config_file is None:
        return {}
    config_path = Path(config_file)
    if not config_path.is_file():
        return {}
    try:
        validate_private_file(config_path)
    except PrivatePathError as exc:
        raise ValueError(str(exc)) from exc
    return dict(dotenv_values(config_path, interpolate=False))


def _same_directory(left: str, right: str) -> bool:
    if not left.strip() or not right.strip():
        return False
    try:
        left_path = Path(left.strip()).expanduser()
        right_path = Path(right.strip()).expanduser()
        if left_path.is_symlink() or right_path.is_symlink():
            return False
        return left_path.resolve() == right_path.resolve()
    except OSError:
        return False


def _detect_customer_edge_model_keys(
    *,
    settings: Any,
    environ: Mapping[str, str],
    file_values: Mapping[str, str | None] | None = None,
) -> tuple[str, ...]:
    """静态核查进程环境、私有 ``server_config_file`` 与隐式/显式密钥目录是否存在模型 API Key。

    仅返回违规键名/槽位标识集合，绝不返回或记录任何密钥明文。
    """
    resolved_file_values = _read_private_config_file(settings) if file_values is None else dict(file_values)

    def _is_set(key: str) -> bool:
        env_raw = environ.get(key)
        file_raw = resolved_file_values.get(key)
        return bool((env_raw or "").strip()) or bool((file_raw or "").strip())

    def _candidates(key: str) -> list[str]:
        found: list[str] = []
        for raw in (environ.get(key), resolved_file_values.get(key)):
            text = (raw or "").strip()
            if text and text not in found:
                found.append(text)
        return found

    offending: set[str] = set()
    for key in CUSTOMER_EDGE_FORBIDDEN_MODEL_ENV_KEYS:
        if key == "AIOPS_CODEX_KEY_DIR":
            # 1) 私有 production.env 中显式配置 AIOPS_CODEX_KEY_DIR 一律拒绝；
            if (resolved_file_values.get(key) or "").strip():
                offending.add(key)
                continue
            # 2) 进程环境配置 AIOPS_CODEX_KEY_DIR 时：若与既有受管客户单元共享的
            #    chat_dify_key_dir 相同路径（过渡迁移），放行目录变量本身并继续扫描目录内模型槽位文件；
            #    若指向独立模型密钥目录，则直接拒绝。
            env_dir = (environ.get(key) or "").strip()
            dify_dir = str(getattr(settings, "chat_dify_key_dir", "") or "").strip()
            if env_dir and not _same_directory(env_dir, dify_dir):
                offending.add(key)
            continue
        if _is_set(key):
            offending.add(key)

    for key_env_name in _candidates("AIOPS_CODEX_API_KEY_ENV"):
        if _is_set(key_env_name):
            offending.add(key_env_name)

    model_slots: set[str] = {"default", "aiops-api"}
    for slot in _candidates("AIOPS_CODEX_KEY_SLOT"):
        model_slots.add(slot)

    for providers_raw in _candidates("AIOPS_PROVIDERS"):
        for item in providers_raw.split(","):
            provider_name = item.strip()
            if not provider_name:
                continue
            model_slots.add(provider_name)
            suffix = provider_env_suffix(provider_name)
            direct_api_key = f"AIOPS_PROVIDER_{suffix}_API_KEY"
            if _is_set(direct_api_key):
                offending.add(direct_api_key)
            for key_env_name in _candidates(f"AIOPS_PROVIDER_{suffix}_KEY_ENV"):
                if _is_set(key_env_name):
                    offending.add(key_env_name)
            for slot in _candidates(f"AIOPS_PROVIDER_{suffix}_KEY_SLOT"):
                model_slots.add(slot)

    # 扫描显式或隐式模型密钥目录（对齐 common/config.py::Settings._from_values 与 default_key_dir）
    key_dirs: list[Path] = []

    def _add_dir(raw: str | Path | None) -> None:
        if raw is None:
            return
        text = str(raw).strip()
        if not text:
            return
        candidate = Path(text).expanduser()
        if candidate not in key_dirs:
            key_dirs.append(candidate)

    for raw in _candidates("AIOPS_CODEX_KEY_DIR"):
        _add_dir(raw)
    config_home = (
        (environ.get("AIOPS_CONFIG_HOME") or "").strip()
        or (resolved_file_values.get("AIOPS_CONFIG_HOME") or "").strip()
        or (environ.get("AIOPS_HOME") or "").strip()
        or (resolved_file_values.get("AIOPS_HOME") or "").strip()
    )
    if config_home:
        _add_dir(Path(config_home) / "keys")
    else:
        xdg = (environ.get("XDG_CONFIG_HOME") or "").strip()
        if xdg:
            _add_dir(Path(xdg) / "keys")
        elif environ is os.environ:
            _add_dir(default_key_dir())
    config_file = getattr(settings, "server_config_file", None)
    if config_file is not None:
        _add_dir(Path(config_file).expanduser().parent / "keys")

    for directory in key_dirs:
        if directory.is_symlink():
            offending.add("AIOPS_CODEX_KEY_DIR")
            continue
        if not directory.is_dir():
            continue
        for slot in sorted(model_slots):
            slot_path = directory / f"{slot}.key"
            if slot_path.is_symlink() or slot_path.exists():
                offending.add(f"AIOPS_CODEX_KEY_DIR({slot}.key)")

    return tuple(sorted(offending))


def build_role_profile(settings: Any) -> GatewayRoleProfile:
    """从 `GatewayServerSettings` 实例构造冻结只读的 ``GatewayRoleProfile`` 视图。"""
    role = parse_gateway_role(str(getattr(settings, "role", GATEWAY_ROLE_COMPAT)))
    environment = str(getattr(settings, "environment", "") or "").strip()
    is_compat = role == GATEWAY_ROLE_COMPAT
    is_control_plane = role == GATEWAY_ROLE_CONTROL_PLANE
    is_customer_edge = role == GATEWAY_ROLE_CUSTOMER_EDGE
    if is_customer_edge:
        forbidden_fields = CUSTOMER_EDGE_FORBIDDEN_FIELDS
        forbidden_model_keys = CUSTOMER_EDGE_FORBIDDEN_MODEL_ENV_KEYS
    elif is_control_plane:
        forbidden_fields = CONTROL_PLANE_FORBIDDEN_FIELDS
        forbidden_model_keys = ()
    else:
        forbidden_fields = ()
        forbidden_model_keys = ()
    return GatewayRoleProfile(
        role=role,
        environment=environment,
        is_compat=is_compat,
        is_control_plane=is_control_plane,
        is_customer_edge=is_customer_edge,
        allows_dify_management=not is_customer_edge,
        allows_central_model_keys=not is_customer_edge,
        requires_explicit_environment=not is_compat,
        forbidden_setting_fields=forbidden_fields,
        forbidden_model_env_keys=forbidden_model_keys,
        control_plane_anchor_fields=CONTROL_PLANE_ANCHOR_FIELDS if is_control_plane else (),
    )


CONFIG_GROUP_TYPES: dict[str, type[Any]] = {
    "http": HttpServerConfig,
    "caller_auth": CallerAuthConfig,
    "dify": DifyIntegrationConfig,
    "knowledge": KnowledgeConfig,
    "onboarding": OnboardingConfig,
}


def build_group(group_cls: type[Any], settings: Any) -> Any:
    """从 `GatewayServerSettings` 实例投影出指定分组的强类型只读视图。"""
    return group_cls(**{item.name: getattr(settings, item.name) for item in fields(group_cls)})
