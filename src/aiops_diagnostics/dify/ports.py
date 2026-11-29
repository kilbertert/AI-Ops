"""Dify 外部协议适配器三大深模块门面（ADR-0376）。

本模块收口 ``aiops_diagnostics.dify`` 的全部对外契约，把原 20+ 内部协议/存储子模块
聚合为三个按生命周期职责划分的深模块端口：

- :class:`DifyWorkspacePort`：工作区解析、租约占位、成员入组、目录同步与就绪检查；
- :class:`DifyStudioPort`：应用详情/导入导出、工作流发布、Service Key 幂等签发、
  外部知识连接/数据集同步/检索适配与调试身份；
- :class:`DifyChatRuntimePort`：Chatflow/Workflow 流式调用、传图、停止与 ``DifyRunStore``。

包外调用方只允许从 ``aiops_diagnostics.dify`` 或 ``aiops_diagnostics.dify.ports``
导入，禁止越过门面直连内部实现模块（由 ``tests/dify/test_dify_adapter_seam.py`` 静态锁定）。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from aiops_diagnostics.common.platform_constants import (
    DIFY_IMPORT_NAMESPACE,
    DIFY_PLATFORM_WORKSPACE_ID,
)
from aiops_diagnostics.common.setup_errors import SetupRefused
from aiops_diagnostics.dify.dify_app_registry import (
    DifyAppBinding,
    DifyAppRegistry,
    DifyAppRegistryError,
    validate_bindings,
)
from aiops_diagnostics.dify.dify_chat_workflow import (
    WORKFLOW_ID_PATTERN,
    DifyWorkflowClient,
    DifyWorkflowError,
    WorkflowRun,
    load_workflow_key,
)
from aiops_diagnostics.dify.dify_chatflow import (
    ChatflowReply,
    DifyChatflowClient,
)
from aiops_diagnostics.dify.dify_console_admin import (
    ConsoleApiError,
    ConsoleApiSettings,
    DifyConsoleAdmin,
)
from aiops_diagnostics.dify.dify_debug_identity import (
    PRODUCTION_IDENTITY,
    DifyIdentity,
    debug_dify_identity,
)
from aiops_diagnostics.dify.dify_dsl_client import (
    DIFY_APP_DETAIL_PATH,
    DIFY_DATASET_PATH,
    DIFY_EXPORT_PATH,
    DIFY_TOOL_PROVIDERS_PATH,
    DIFY_WORKFLOW_PUBLISH_PATH,
    DIFY_WORKSPACE_HEADER,
    DifyDslAuthRejected,
    DifyDslClient,
    DifyDslError,
    DifyDslMalformed,
    DifyDslSource,
    DifyDslUnreachable,
    DifyDslVersionUnsupported,
)
from aiops_diagnostics.dify.dify_dsl_mapping import (
    SUPPORTED_DSL_MAJOR,
    SUPPORTED_DSL_MINOR,
    declared_dataset_ids,
    declared_tools,
    dsl_kind,
    optional_dsl_opening_statement,
    optional_dsl_suggested_questions,
    parse_dsl_document,
    require_supported_dsl_version,
    required_dsl_model,
    required_dsl_prompt,
    resolve_declared_datasets,
    workflow_content,
)
from aiops_diagnostics.dify.dify_ensure_workspace import (
    DEFAULT_LEASE_SECONDS,
    PLATFORM_OWNER_EMAIL,
    EnsureError,
    EnsureOutcome,
    ensure_workspace,
    reconcile_by_name,
)
from aiops_diagnostics.dify.dify_ensure_workspace import (
    render as render_workspace_outcome,
)
from aiops_diagnostics.dify.dify_inner_api import (
    CreatedWorkspace,
    DifyInnerApi,
    InnerApiError,
    InnerApiSettings,
)
from aiops_diagnostics.dify.dify_knowledge_api import (
    DIFY_FILTER_UNSUPPORTED,
    DIFY_INVALID_REQUEST,
    DIFY_KNOWLEDGE_LIST_PATH,
    DIFY_RETRIEVAL_PATH,
    DifyRequestError,
    DifyRetrievalRequest,
    dify_records,
    parse_dify_retrieval_request,
)
from aiops_diagnostics.dify.dify_knowledge_datasets import (
    DEFAULT_EXTERNAL_RETRIEVAL_MODEL,
)
from aiops_diagnostics.dify.dify_knowledge_datasets import (
    NAME_MAX_LENGTH as DIFY_DATASET_NAME_MAX_LENGTH,
)
from aiops_diagnostics.dify.dify_knowledge_datasets import (
    PERMISSION_ALL_TEAM as DIFY_DATASET_PERMISSION_ALL_TEAM,
)
from aiops_diagnostics.dify.dify_knowledge_datasets import (
    Action as DifyDatasetAction,
)
from aiops_diagnostics.dify.dify_knowledge_datasets import (
    Library as DifyKnowledgeLibrary,
)
from aiops_diagnostics.dify.dify_knowledge_datasets import (
    Plan as DifyDatasetPlan,
)
from aiops_diagnostics.dify.dify_knowledge_datasets import (
    SyncError as DifyDatasetSyncError,
)
from aiops_diagnostics.dify.dify_knowledge_datasets import (
    check_names as check_dify_dataset_names,
)
from aiops_diagnostics.dify.dify_knowledge_datasets import (
    libraries_for as libraries_for_dify,
)
from aiops_diagnostics.dify.dify_knowledge_datasets import (
    plan as plan_knowledge_datasets,
)
from aiops_diagnostics.dify.dify_knowledge_datasets import (
    run as sync_knowledge_datasets,
)
from aiops_diagnostics.dify.dify_knowledge_migration import (
    MigrationError as DifyKnowledgeMigrationError,
)
from aiops_diagnostics.dify.dify_knowledge_migration import (
    plan as plan_knowledge_migration,
)
from aiops_diagnostics.dify.dify_knowledge_migration import (
    verify as verify_knowledge_migration,
)
from aiops_diagnostics.dify.dify_run_store import (
    CANCELLED as DIFY_RUN_CANCELLED,
)
from aiops_diagnostics.dify.dify_run_store import (
    DIFY_RUN_TTL_SECONDS,
    DifyRun,
    DifyRunError,
    DifyRunSpec,
    DifyRunStore,
    still_valid,
)
from aiops_diagnostics.dify.dify_run_store import (
    EXPIRED as DIFY_RUN_EXPIRED,
)
from aiops_diagnostics.dify.dify_run_store import (
    FAILED as DIFY_RUN_FAILED,
)
from aiops_diagnostics.dify.dify_run_store import (
    RUNNING as DIFY_RUN_RUNNING,
)
from aiops_diagnostics.dify.dify_run_store import (
    SUCCEEDED as DIFY_RUN_SUCCEEDED,
)
from aiops_diagnostics.dify.dify_tenant_access import (
    DEFAULT_ROLE as DEFAULT_TENANT_ACCESS_ROLE,
)
from aiops_diagnostics.dify.dify_tenant_access import (
    GrantError,
    GrantOutcome,
    grant_tenant_access,
)
from aiops_diagnostics.dify.dify_tools_catalog import DeclaredTool
from aiops_diagnostics.dify.dify_trial import (
    TrialInitiator,
    TrialRefused,
    TrialResult,
    build_trial_scope,
)
from aiops_diagnostics.dify.dify_workspace_directory import (
    GatewayWorkspaceClient,
    WorkspaceUnavailable,
    join_account,
)
from aiops_diagnostics.dify.dify_workspace_ready import (
    CREDENTIAL_NAME as WORKSPACE_CREDENTIAL_NAME,
)
from aiops_diagnostics.dify.dify_workspace_ready import (
    DEFAULT_APP_NAME,
    DEFAULT_PLUGIN_IDENTIFIERS,
    ReadyOutcome,
    ReadySettings,
    bundled_template,
    ensure_ready,
)
from aiops_diagnostics.dify.dify_workspaces import (
    DIFY_WORKSPACE_CREATING,
    DIFY_WORKSPACE_FAILED,
    DIFY_WORKSPACE_UNKNOWN,
    DIFY_WORKSPACE_UNRESOLVED,
    DifyWorkspaceError,
    DifyWorkspaces,
    workspace_name,
)
from aiops_diagnostics.dify.dify_workspaces import (
    _identifier as normalize_workspace_identifier,
)
from aiops_diagnostics.dify.dual_entry import (
    CHANNEL_CONNECTED,
    CHANNEL_PENDING,
    SCENARIO_CONSUMER,
    SCENARIO_OPERATOR,
    DualEntryError,
    entries_for_scope,
    scope_for_entries,
)
from aiops_diagnostics.dify.dual_entry import (
    DRAFT as ENTRY_DRAFT,
)
from aiops_diagnostics.dify.dual_entry import (
    ENTRIES as DUAL_ENTRIES,
)
from aiops_diagnostics.dify.dual_entry import (
    FAILED as ENTRY_FAILED,
)
from aiops_diagnostics.dify.dual_entry import (
    LABELS as DUAL_LABELS,
)
from aiops_diagnostics.dify.dual_entry import (
    READY as ENTRY_READY,
)
from aiops_diagnostics.dify.dual_entry import (
    SCENARIOS as DUAL_SCENARIOS,
)
from aiops_diagnostics.dify.dual_entry import (
    SCOPES as DUAL_SCOPES,
)
from aiops_diagnostics.dify.dual_entry import (
    channel_state as entry_channel_state,
)
from aiops_diagnostics.dify.dual_entry import (
    channels as load_entry_channels,
)
from aiops_diagnostics.dify.dual_entry import (
    label as entry_label,
)
from aiops_diagnostics.dify.dual_entry import (
    readiness as entry_readiness,
)
from aiops_diagnostics.dify.dual_entry import (
    scenario as entry_scenario,
)
from aiops_diagnostics.dify.knowledge_connection import (
    PATH as KNOWLEDGE_CONNECTION_PATH,
)
from aiops_diagnostics.dify.knowledge_connection import (
    ensure as ensure_knowledge_connection,
)
from aiops_diagnostics.dify.self_service_store import (
    SelfServiceStore,
    SetupConflict,
)
from aiops_diagnostics.dify.service_keys import (
    MAX_KEYS as SERVICE_KEY_MAX_KEYS,
)
from aiops_diagnostics.dify.service_keys import (
    KeyOperations,
    key_file_for_app,
    key_path,
)
from aiops_diagnostics.dify.service_keys import (
    ensure as ensure_service_key,
)
from aiops_diagnostics.dify.service_keys import (
    list_keys as list_service_keys,
)
from aiops_diagnostics.dify.service_keys import (
    storage_ready as service_key_storage_ready,
)

IMPORT_NAMESPACE = DIFY_IMPORT_NAMESPACE


class DifyWorkspacePort:
    """Dify 工作区解析、租约占位、成员入组、目录同步与就绪检查深模块门面。"""

    def __init__(
        self,
        *,
        workspaces: DifyWorkspaces | None = None,
        inner: DifyInnerApi | None = None,
        console: DifyConsoleAdmin | None = None,
        directory_client: GatewayWorkspaceClient | None = None,
        console_base_url: str = "",
        console_api_key: str = "",
    ) -> None:
        self._workspaces = workspaces
        self._inner = inner
        self._console = console
        self._directory_client = directory_client
        self._console_base_url = console_base_url
        self._console_api_key = console_api_key

    @classmethod
    def from_settings(
        cls,
        settings: Any,
        *,
        workspaces: DifyWorkspaces | None = None,
        inner: DifyInnerApi | None = None,
        console: DifyConsoleAdmin | None = None,
        directory_client: GatewayWorkspaceClient | None = None,
    ) -> DifyWorkspacePort:
        db_file = getattr(settings, "database_file", None)
        resolved_workspaces = workspaces or (DifyWorkspaces(db_file) if db_file else None)
        inner_base = str(getattr(settings, "dify_inner_api_base_url", "") or "")
        inner_key = str(getattr(settings, "dify_inner_api_key", "") or "")
        resolved_inner = inner or (
            DifyInnerApi(InnerApiSettings(inner_base, inner_key)) if inner_base and inner_key else None
        )
        console_base = str(getattr(settings, "dify_console_base_url", "") or "")
        console_key = str(getattr(settings, "dify_console_api_key", "") or "")
        resolved_console = console or (
            DifyConsoleAdmin(ConsoleApiSettings(console_base, console_key))
            if console_base and console_key
            else None
        )
        return cls(
            workspaces=resolved_workspaces,
            inner=resolved_inner,
            console=resolved_console,
            directory_client=directory_client,
            console_base_url=console_base,
            console_api_key=console_key,
        )

    @property
    def workspaces(self) -> DifyWorkspaces:
        if self._workspaces is None:
            raise ValueError("DifyWorkspacePort requires workspaces store")
        return self._workspaces

    @property
    def inner(self) -> DifyInnerApi:
        if self._inner is None:
            raise ValueError("DifyWorkspacePort requires DifyInnerApi client")
        return self._inner

    def resolve(self, tenant_id: str, environment: str) -> str:
        return self.workspaces.resolve(tenant_id, environment)

    def tenant_for_workspace(self, workspace_id: str) -> str:
        return self.workspaces.tenant_for_workspace(workspace_id)

    def entry_for_workspace(self, workspace_id: str) -> tuple[str, str]:
        return self.workspaces.entry_for_workspace(workspace_id)

    def list_for_environment(self, environment: str) -> list[dict[str, Any]]:
        return self.workspaces.list_for_environment(environment)

    def claim(self, tenant_id: str, environment: str, **kwargs: Any) -> Any:
        return self.workspaces.claim(tenant_id, environment, **kwargs)

    def ensure_workspace(
        self,
        *,
        tenant_id: str,
        environment: str,
        lease_seconds: float = DEFAULT_LEASE_SECONDS,
        owner: str | None = None,
        company: str = "",
        log: Any = None,
        reconcile_unknown_only: bool = False,
    ) -> EnsureOutcome:
        return ensure_workspace(
            tenant_id=tenant_id,
            environment=environment,
            workspaces=self.workspaces,
            inner=self.inner,
            console_base_url=self._console_base_url,
            console_api_key=self._console_api_key,
            lease_seconds=lease_seconds,
            owner=owner,
            company=company,
            log=log,
            reconcile_unknown_only=reconcile_unknown_only,
        )

    def reconcile_by_name(
        self,
        *,
        name: str,
        timeout: float = 15.0,
        workspace_id: str = "",
    ) -> list[dict[str, Any]]:
        return reconcile_by_name(
            console_base_url=self._console_base_url,
            console_api_key=self._console_api_key,
            name=name,
            timeout=timeout,
            workspace_id=workspace_id,
        )

    def grant_tenant_access(
        self,
        *,
        tenant_id: str,
        environment: str,
        account_id: str,
        email: str,
        role: str = DEFAULT_TENANT_ACCESS_ROLE,
    ) -> GrantOutcome:
        return grant_tenant_access(
            tenant_id=tenant_id,
            environment=environment,
            workspaces=self.workspaces,
            inner=self.inner,
            account_id=account_id,
            email=email,
            role=role,
        )

    def ensure_ready(
        self,
        *,
        tenant_id: str,
        environment: str,
        settings: ReadySettings,
        app_name: str = DEFAULT_APP_NAME,
        template_yaml: str | None = None,
        log: Any = None,
    ) -> ReadyOutcome:
        if self._console is None:
            raise ValueError("DifyWorkspacePort requires DifyConsoleAdmin client")
        return ensure_ready(
            tenant_id=tenant_id,
            environment=environment,
            workspaces=self.workspaces,
            console=self._console,
            settings=settings,
            template_yaml=bundled_template() if template_yaml is None else template_yaml,
            app_name=app_name,
            log=log,
        )

    def join_account(
        self,
        *,
        workspace_id: str,
        account_id: str,
        email: str,
        role: str = DEFAULT_TENANT_ACCESS_ROLE,
    ) -> str:
        return join_account(
            inner=self.inner,
            workspace_id=workspace_id,
            account_id=account_id,
            email=email,
            role=role,
        )


class DifyStudioPort:
    """Dify Studio 编排、DSL 导入导出、工作流发布、Service Key 与外部知识适配门面。"""

    def __init__(
        self,
        *,
        console: DifyConsoleAdmin | None = None,
        console_base_url: str = "",
        console_api_key: str = "",
        key_dir: str | Path = "",
        database: Path | None = None,
        app_registry: DifyAppRegistry | None = None,
    ) -> None:
        self._console_base_url = console_base_url
        self._console_api_key = console_api_key
        self._console = console or (
            DifyConsoleAdmin(ConsoleApiSettings(console_base_url, console_api_key))
            if console_base_url and console_api_key
            else None
        )
        self._key_dir = key_dir
        self._database = database
        self._app_registry = app_registry

    @classmethod
    def from_settings(
        cls,
        settings: Any,
        *,
        console: DifyConsoleAdmin | None = None,
        app_registry: DifyAppRegistry | None = None,
    ) -> DifyStudioPort:
        db_file = getattr(settings, "database_file", None)
        return cls(
            console=console,
            console_base_url=str(getattr(settings, "dify_console_base_url", "") or ""),
            console_api_key=str(getattr(settings, "dify_console_api_key", "") or ""),
            key_dir=str(getattr(settings, "chat_dify_key_dir", "") or ""),
            database=Path(db_file) if db_file else None,
            app_registry=app_registry,
        )

    @property
    def console(self) -> DifyConsoleAdmin:
        if self._console is None:
            raise ValueError("DifyStudioPort requires DifyConsoleAdmin client")
        return self._console

    @property
    def app_registry(self) -> DifyAppRegistry:
        if self._app_registry is not None:
            return self._app_registry
        if self._database is None:
            raise ValueError("DifyStudioPort requires database or app_registry")
        self._app_registry = DifyAppRegistry(self._database)
        return self._app_registry

    def dsl_source(self, *, app_id: str, workspace_id: str) -> DifyDslSource:
        return DifyDslSource(
            base_url=self._console_base_url,
            api_key=self._console_api_key,
            app_id=app_id,
            workspace_id=workspace_id,
        )

    def dsl_client(self, *, app_id: str, workspace_id: str) -> DifyDslClient:
        return DifyDslClient(self.dsl_source(app_id=app_id, workspace_id=workspace_id))

    def export_dsl(self, *, workspace_id: str, app_id: str, workflow_id: str | None = None) -> str:
        return self.dsl_client(app_id=app_id, workspace_id=workspace_id).export_dsl(workflow_id=workflow_id)

    def import_app_dsl(self, workspace_id: str, *, yaml_content: str, name: str | None = None) -> str:
        return self.console.import_app_dsl(workspace_id, yaml_content=yaml_content, name=name)

    def publish_workflow(self, *, workspace_id: str, app_id: str) -> str:
        client = self.dsl_client(app_id=app_id, workspace_id=workspace_id)
        if not client.publish_workflow(app_id):
            raise DifyDslMalformed("Dify did not confirm the workflow publish")
        return client.published_workflow_id(app_id)

    def delete_app(self, workspace_id: str, app_id: str) -> None:
        self.console.delete_app(workspace_id, app_id)

    def extract_workflow_content(self, dsl_text: str) -> dict[str, Any]:
        return workflow_content(dsl_text)

    def declared_dataset_ids(self, model_config: dict[str, Any]) -> tuple[str, ...]:
        return declared_dataset_ids(model_config)

    def ensure_service_key(
        self,
        workspace_id: str,
        app_id: str,
        *,
        key_dir: str | Path | None = None,
        database: Path | None = None,
    ) -> str:
        return ensure_service_key(
            self.console,
            self._key_dir if key_dir is None else key_dir,
            workspace_id,
            app_id,
            database=self._database if database is None else database,
        )

    def list_service_keys(self, workspace_id: str, app_id: str) -> dict[str, str]:
        return list_service_keys(self.console, workspace_id, app_id)

    def storage_ready(self, key_dir: str | Path | None = None) -> None:
        service_key_storage_ready(self._key_dir if key_dir is None else key_dir)

    def key_path(self, app_id: str, *, key_dir: str | Path | None = None) -> Path:
        return key_path(self._key_dir if key_dir is None else key_dir, app_id)

    def ensure_knowledge_connection(
        self,
        workspace_id: str,
        settings: Any,
        *,
        pending: dict[str, Any] | None = None,
        save: Callable[[], None] | None = None,
        name: str = "",
    ) -> str:
        return ensure_knowledge_connection(
            self.console, workspace_id, settings, pending=pending, save=save, name=name
        )

    def sync_knowledge_datasets(
        self,
        *,
        workspace_id: str,
        libraries: list[DifyKnowledgeLibrary],
        external_knowledge_api_id: str,
        dry_run: bool,
        retire_orphans: bool = False,
        log: Callable[[str], None] = lambda _line: None,
    ) -> dict[str, Any]:
        return sync_knowledge_datasets(
            workspace_id=workspace_id,
            libraries=libraries,
            console=self.console,
            external_knowledge_api_id=external_knowledge_api_id,
            dry_run=dry_run,
            retire_orphans=retire_orphans,
            log=log,
        )

    def libraries_for(self, tenant_id: str, rows: Iterable[Mapping[str, Any]]) -> list[DifyKnowledgeLibrary]:
        return libraries_for_dify(tenant_id, rows)

    def parse_retrieval_request(self, payload: Any, *, max_top_k: int) -> DifyRetrievalRequest:
        return parse_dify_retrieval_request(payload, max_top_k=max_top_k)

    def render_retrieval_records(
        self,
        chunks: Sequence[Any],
        *,
        score_threshold: float = 0.0,
        public_base_url: str = "",
    ) -> list[dict[str, Any]]:
        return dify_records(
            chunks,
            score_threshold=score_threshold,
            public_base_url=public_base_url,
        )

    def debug_identity(self, settings: Any) -> DifyIdentity:
        return debug_dify_identity(settings)


class DifyChatRuntimePort:
    """Dify Chatflow/Workflow 流式调用、传图、停止与执行账本深模块门面。"""

    def __init__(
        self,
        *,
        base_url: str = "",
        run_store: DifyRunStore | None = None,
        chatflow_client: DifyChatflowClient | None = None,
        workflow_client: DifyWorkflowClient | None = None,
    ) -> None:
        self._base_url = base_url
        self._run_store = run_store
        self._chatflow_client = chatflow_client
        self._workflow_client = workflow_client

    @classmethod
    def from_settings(
        cls,
        settings: Any,
        *,
        run_store: DifyRunStore | None = None,
        chatflow_client: DifyChatflowClient | None = None,
        workflow_client: DifyWorkflowClient | None = None,
    ) -> DifyChatRuntimePort:
        db_file = getattr(settings, "database_file", None)
        return cls(
            base_url=str(getattr(settings, "dify_chat_base_url", "") or ""),
            run_store=run_store or (DifyRunStore(Path(db_file)) if db_file else None),
            chatflow_client=chatflow_client,
            workflow_client=workflow_client,
        )

    @property
    def runs(self) -> DifyRunStore:
        if self._run_store is None:
            raise ValueError("DifyChatRuntimePort requires DifyRunStore")
        return self._run_store

    @property
    def chatflow(self) -> DifyChatflowClient:
        if self._chatflow_client is None:
            if not self._base_url:
                raise ValueError("DifyChatRuntimePort requires base_url for DifyChatflowClient")
            self._chatflow_client = DifyChatflowClient(self._base_url)
        return self._chatflow_client

    @property
    def workflow(self) -> DifyWorkflowClient:
        if self._workflow_client is None:
            if not self._base_url:
                raise ValueError("DifyChatRuntimePort requires base_url for DifyWorkflowClient")
            self._workflow_client = DifyWorkflowClient(self._base_url)
        return self._workflow_client

    def run_chatflow(
        self,
        *,
        key: str,
        workflow_id: str,
        user: str,
        query: str,
        inputs: dict[str, Any],
        conversation_id: str = "",
        photo_id: str = "",
        agent_final_node: str = "",
        on_started: Callable[[str, str, str, str], None],
    ) -> ChatflowReply:
        return self.chatflow.run(
            key=key,
            workflow_id=workflow_id,
            user=user,
            query=query,
            inputs=inputs,
            conversation_id=conversation_id,
            photo_id=photo_id,
            agent_final_node=agent_final_node,
            on_started=on_started,
        )

    def upload_photo(
        self,
        *,
        key: str,
        user: str,
        image: bytes,
    ) -> str:
        return self.chatflow.upload_photo(
            key=key,
            user=user,
            image=image,
        )

    def stop_chatflow(self, *, key: str, task_id: str, user: str) -> bool:
        return self.chatflow.stop(key=key, task_id=task_id, user=user)

    def run_workflow(
        self,
        *,
        workflow_key: str,
        workflow_id: str,
        inputs: dict[str, Any],
        user: str,
        on_started: Callable[[str, str], None],
    ) -> WorkflowRun:
        return self.workflow.run(
            workflow_key=workflow_key,
            workflow_id=workflow_id,
            inputs=inputs,
            user=user,
            on_started=on_started,
        )

    def stop_workflow(self, *, workflow_key: str, task_id: str, user: str) -> bool:
        return self.workflow.stop(workflow_key=workflow_key, task_id=task_id, user=user)

    def load_workflow_key(self, path: str | Path) -> str:
        return load_workflow_key(path)

    def still_valid(self, run: DifyRun, *, now: datetime | None = None) -> bool:
        return still_valid(run, now=now)


__all__ = [
    # 三大深模块端口
    "DifyChatRuntimePort",
    "DifyStudioPort",
    "DifyWorkspacePort",
    # Workspace 契约
    "CreatedWorkspace",
    "DEFAULT_APP_NAME",
    "DEFAULT_LEASE_SECONDS",
    "DEFAULT_PLUGIN_IDENTIFIERS",
    "DEFAULT_TENANT_ACCESS_ROLE",
    "DIFY_PLATFORM_WORKSPACE_ID",
    "DIFY_WORKSPACE_CREATING",
    "DIFY_WORKSPACE_FAILED",
    "DIFY_WORKSPACE_UNKNOWN",
    "DIFY_WORKSPACE_UNRESOLVED",
    "DifyInnerApi",
    "DifyWorkspaceError",
    "DifyWorkspaces",
    "EnsureError",
    "EnsureOutcome",
    "GatewayWorkspaceClient",
    "GrantError",
    "GrantOutcome",
    "InnerApiError",
    "InnerApiSettings",
    "PLATFORM_OWNER_EMAIL",
    "ReadyOutcome",
    "ReadySettings",
    "WORKSPACE_CREDENTIAL_NAME",
    "WorkspaceUnavailable",
    "bundled_template",
    "ensure_ready",
    "ensure_workspace",
    "grant_tenant_access",
    "join_account",
    "normalize_workspace_identifier",
    "reconcile_by_name",
    "render_workspace_outcome",
    "workspace_name",
    # Studio / DSL / Service Keys / Knowledge / Debug Identity 契约
    "ConsoleApiError",
    "ConsoleApiSettings",
    "DEFAULT_EXTERNAL_RETRIEVAL_MODEL",
    "DIFY_APP_DETAIL_PATH",
    "DIFY_DATASET_NAME_MAX_LENGTH",
    "DIFY_DATASET_PATH",
    "DIFY_DATASET_PERMISSION_ALL_TEAM",
    "DIFY_EXPORT_PATH",
    "DIFY_FILTER_UNSUPPORTED",
    "DIFY_IMPORT_NAMESPACE",
    "DIFY_INVALID_REQUEST",
    "DIFY_KNOWLEDGE_LIST_PATH",
    "DIFY_RETRIEVAL_PATH",
    "DIFY_TOOL_PROVIDERS_PATH",
    "DIFY_WORKFLOW_PUBLISH_PATH",
    "DIFY_WORKSPACE_HEADER",
    "DeclaredTool",
    "DifyAppBinding",
    "DifyAppRegistry",
    "DifyAppRegistryError",
    "DifyConsoleAdmin",
    "DifyDatasetAction",
    "DifyDatasetPlan",
    "DifyDatasetSyncError",
    "DifyDslAuthRejected",
    "DifyDslClient",
    "DifyDslError",
    "DifyDslMalformed",
    "DifyDslSource",
    "DifyDslUnreachable",
    "DifyDslVersionUnsupported",
    "DifyIdentity",
    "DifyKnowledgeLibrary",
    "DifyKnowledgeMigrationError",
    "DifyRequestError",
    "DifyRetrievalRequest",
    "IMPORT_NAMESPACE",
    "KNOWLEDGE_CONNECTION_PATH",
    "KeyOperations",
    "PRODUCTION_IDENTITY",
    "SERVICE_KEY_MAX_KEYS",
    "SUPPORTED_DSL_MAJOR",
    "SUPPORTED_DSL_MINOR",
    "check_dify_dataset_names",
    "debug_dify_identity",
    "declared_dataset_ids",
    "declared_tools",
    "dify_records",
    "dsl_kind",
    "ensure_knowledge_connection",
    "ensure_service_key",
    "key_file_for_app",
    "key_path",
    "libraries_for_dify",
    "list_service_keys",
    "optional_dsl_opening_statement",
    "optional_dsl_suggested_questions",
    "parse_dify_retrieval_request",
    "parse_dsl_document",
    "plan_knowledge_datasets",
    "plan_knowledge_migration",
    "require_supported_dsl_version",
    "required_dsl_model",
    "required_dsl_prompt",
    "resolve_declared_datasets",
    "service_key_storage_ready",
    "sync_knowledge_datasets",
    "validate_bindings",
    "verify_knowledge_migration",
    "workflow_content",
    # Chat Runtime / 执行账本 / 试用 / 双端与受管目录存储契约
    "CHANNEL_CONNECTED",
    "CHANNEL_PENDING",
    "ChatflowReply",
    "DIFY_RUN_CANCELLED",
    "DIFY_RUN_EXPIRED",
    "DIFY_RUN_FAILED",
    "DIFY_RUN_RUNNING",
    "DIFY_RUN_SUCCEEDED",
    "DIFY_RUN_TTL_SECONDS",
    "DUAL_ENTRIES",
    "DUAL_LABELS",
    "DUAL_SCENARIOS",
    "DUAL_SCOPES",
    "DifyChatflowClient",
    "DifyRun",
    "DifyRunError",
    "DifyRunSpec",
    "DifyRunStore",
    "DifyWorkflowClient",
    "DifyWorkflowError",
    "DualEntryError",
    "ENTRY_DRAFT",
    "ENTRY_FAILED",
    "ENTRY_READY",
    "SCENARIO_CONSUMER",
    "SCENARIO_OPERATOR",
    "SelfServiceStore",
    "SetupConflict",
    "SetupRefused",
    "TrialInitiator",
    "TrialRefused",
    "TrialResult",
    "WORKFLOW_ID_PATTERN",
    "WorkflowRun",
    "build_trial_scope",
    "entries_for_scope",
    "entry_channel_state",
    "entry_label",
    "entry_readiness",
    "entry_scenario",
    "load_entry_channels",
    "load_workflow_key",
    "scope_for_entries",
    "still_valid",
]
