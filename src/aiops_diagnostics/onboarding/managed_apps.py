"""受管智能体生命周期：工作区授权、状态核对、受管发布、版本撤回/恢复与知识授权。

支持单控制面跨环境管理（ADR-0372）：
- 本环境应用（`environment == settings.execution_environment`）直接读写控制面本地 `gateway.db`；
- 远端独立客户机环境应用（如 `jiejia`）仅允许控制面目录中显式授权的 `managers` 操作，
  所有状态读取、发布、回滚与知识库授权均经 `remote_app_management` 读写客户机 `gateway.db`。

旧版 `/apps` 顶栏「复制并开通客户 AI 服务」异步任务流已按 ADR-0372 彻底退役，
新客户环境开通统一收敛至 `/aiops/environments` 5 步向导。
"""

from __future__ import annotations

import contextlib
import json
import threading
from dataclasses import asdict
from pathlib import Path

import yaml

from aiops_diagnostics.common.i18n import SUPPORTED_LANGUAGES
from aiops_diagnostics.dify import (
    DIFY_WORKSPACE_UNRESOLVED,
    SCENARIO_CONSUMER,
    SCENARIO_OPERATOR,
    ConsoleApiSettings,
    DifyAppBinding,
    DifyAppRegistry,
    DifyConsoleAdmin,
    DifyDslClient,
    DifyDslSource,
    DifyRunStore,
    DifyWorkspaceError,
    DifyWorkspaces,
    SelfServiceStore,
    SetupConflict,
    ensure_service_key,
    entry_channel_state,
    entry_readiness,
    entry_scenario,
    load_entry_channels,
    workflow_content,
)
from aiops_diagnostics.dify import (
    declared_dataset_ids as _declared_dataset_ids,
)
from aiops_diagnostics.execution import execution_manifest, node_publication
from aiops_diagnostics.execution.agent_runs import AgentRunStore
from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore
from aiops_diagnostics.onboarding import app_bundle, operator_prep, remote_app_management
from aiops_diagnostics.onboarding import self_service_config as config
from aiops_diagnostics.onboarding import self_service_identity as auth
from aiops_diagnostics.onboarding import self_service_prepare as prepare
from aiops_diagnostics.operator import operator_agent, operator_tool_docs, operator_tools
from aiops_diagnostics.publication.agent_manifest import admin_context
from aiops_diagnostics.publication.dify_dsl_sync import SyncOutcome, sync_workflow_from_dify


def available_operator_tools() -> list[dict]:
    return operator_tool_docs.describe_operator_tools()


class SelfService:
    def __init__(self, context):
        self.context = context
        self.settings = context.settings
        self.store = SelfServiceStore(context.settings.database_file)
        self.console = DifyConsoleAdmin(
            ConsoleApiSettings(self.settings.dify_console_base_url, self.settings.dify_console_api_key)
        )
        self.routes = ChatRouteBindingStore(self.settings.database_file)
        self.lock = threading.RLock()

    # ── 受管应用目录 ──────────────────────────────────────────────────

    def is_remote_app(self, row: dict) -> bool:
        env = str(row.get("environment") or "").strip()
        return bool(env) and env != str(self.settings.execution_environment)

    def managed(self, app_id: str):
        """判断 Dify 应用是否受管，并返回登记行（含端、场景与所属环境）。"""
        row = self.store.app(app_id)
        if row:
            return row
        return self._adopt_operator(app_id) or self._adopt_consumer(app_id)

    def _adopt_operator(self, app_id: str):
        binding = config.app_binding(self.settings, app_id)
        t = node_publication.target_for(self.settings, binding) if binding else None
        if not t or t.entry != "operator":
            return None
        profile_id = next(
            (
                k
                for k, p in config.profiles(self.settings).items()
                if p["target"]
                == {key: value for key, value in asdict(t).items() if key not in {"app_id", "tenant_id"}}
            ),
            None,
        )
        if not profile_id:
            return None
        return {
            "app_id": app_id,
            "tenant_id": binding.tenant_id,
            "agent_name": binding.agent_name,
            "workspace_id": DifyWorkspaces(self.settings.database_file).resolve(
                binding.tenant_id, self.settings.environment
            ),
            "profile_id": profile_id,
            "revision": 1,
            "entry": "operator",
            "scenario": SCENARIO_OPERATOR,
            "environment": self.settings.execution_environment,
            "targets_json": "{}",
        }

    def _adopt_consumer(self, app_id: str):
        """现役客户端应用：注册表里有绑定、且管理表里有一条 active 的客户端路由。"""
        binding = next(
            (
                b
                for b in DifyAppRegistry(self.settings.database_file).all()
                if b.app_id == app_id and b.business_entry == "consumer"
            ),
            None,
        )
        if binding is None:
            return None
        route = self.route_for(binding.tenant_id, "consumer")
        if route is None or route.app_id != app_id:
            return None
        from aiops_diagnostics.consumer.consumer_publication import file_target

        declared = file_target(self.settings, binding)
        targets = (
            {
                key: declared[key]
                for key in ("knowledge_base_ids", "live_order_status", "live_billing_record", "photo_enabled")
            }
            if declared
            else {}
        )
        return {
            "app_id": app_id,
            "tenant_id": binding.tenant_id,
            "agent_name": binding.agent_name,
            "workspace_id": DifyWorkspaces(self.settings.database_file).resolve(
                binding.tenant_id, self.settings.environment
            ),
            "profile_id": "",
            "revision": 1,
            "entry": "consumer",
            "scenario": SCENARIO_CONSUMER,
            "environment": self.settings.execution_environment,
            "targets_json": json.dumps(targets, ensure_ascii=False, sort_keys=True),
        }

    def _caller_matches_row_env(self, caller, row: dict) -> bool:
        caller_env = str(getattr(caller, "environment", "") or self.settings.environment)
        if not self.is_remote_app(row):
            return caller_env == str(self.settings.environment)
        return caller_env == str(row.get("environment") or "").strip()

    def authorize_app(self, caller, app_id: str):
        row = self.managed(app_id)
        if row is None:
            raise auth.SetupRefused("SETUP_APP_NOT_MANAGED")
        if not self._caller_matches_row_env(caller, row):
            raise auth.SetupRefused("SETUP_ENVIRONMENT_MISMATCH")
        if row["tenant_id"] != caller.tenant_id:
            auth.require_target(self.context, caller, row["tenant_id"])
        return row

    def workspace_scope(self, caller, workspace_id: str) -> tuple[str, str]:
        """校验发起人是否有权进入当前登录环境下的指定 Dify 工作区，返回 `(tenant_id, environment)`。"""
        caller_env = str(getattr(caller, "environment", "") or self.settings.environment)
        spaces = DifyWorkspaces(self.settings.database_file)
        try:
            tenant = spaces.tenant_for_workspace(workspace_id, caller_env)
        except DifyWorkspaceError as exc:
            if exc.code == DIFY_WORKSPACE_UNRESOLVED:
                try:
                    other = spaces.entry_for_workspace(workspace_id)
                except DifyWorkspaceError:
                    other = None
                if other is not None and other["environment"] != caller_env:
                    raise auth.SetupRefused("SETUP_ENVIRONMENT_MISMATCH") from exc
            raise
        if tenant != caller.tenant_id:
            auth.require_target(self.context, caller, tenant)
        return tenant, caller_env

    def workspace(self, caller, workspace_id: str) -> str:
        """兼容入口：返回工作区所属租户编号。"""
        return self.workspace_scope(caller, workspace_id)[0]

    def adopt_draft(self, caller, app_id: str) -> bool:
        """本租户原生副本沿用已开通的连接；应用内容仍经发布器校验。"""
        try:
            workspace_id = DifyWorkspaces(self.settings.database_file).resolve(
                caller.tenant_id, self.settings.environment
            )
        except DifyWorkspaceError:
            return False
        doc = self.console._call(workspace_id, "/console/api/apps/" + app_id)
        mc = doc.get("model_config") or {}
        if not any(t.get("provider_name") == "cpms-node" for t in mc.get("agent_mode", {}).get("tools", [])):
            return False
        configured = {
            r["profile_id"]
            for r in self.store.apps()
            if r["tenant_id"] == caller.tenant_id and not self.is_remote_app(r)
        }
        if len(configured) != 1 or _declared_dataset_ids(mc):
            raise auth.SetupRefused("SETUP_APP_NOT_MANAGED")
        profile_id = configured.pop()
        source = DifyDslSource(
            self.settings.dify_console_base_url, app_id, self.settings.dify_console_api_key, workspace_id
        )
        node_publication.candidate(
            source, node_publication.managed_target(self.settings, profile_id, app_id, caller.tenant_id)
        )
        self.store.register(
            app_id=app_id,
            tenant_id=caller.tenant_id,
            workspace_id=workspace_id,
            agent_name="operator-" + app_id,
            profile_id=profile_id,
            actor=caller.user_id,
            entry="operator",
            environment=self.settings.execution_environment,
        )
        return True

    # ── 正式指针 ──────────────────────────────────────────────────────

    def route(self, tenant: str):
        """管家端的正式路由。"""
        return self.route_for(tenant, "operator")

    def route_for(self, tenant: str, entry: str):
        return self.routes.get(self.settings.execution_environment, tenant, entry, entry_scenario(entry))

    # ── 原生工作台与双端目录（ADR-0377） ───────────────────────────────

    def _authorized_studio_scope(
        self, caller, environment: str | None = None, tenant_id: str | None = None
    ) -> tuple[str, set[str]]:
        """严守 ADR-0373 同环境/租户权限边界，返回 ``(environment, allowed_tenants)``。"""
        caller_env = str(getattr(caller, "environment", "") or self.settings.environment)
        target_env = (environment or "").strip() or caller_env
        if target_env != caller_env:
            raise auth.SetupRefused("SETUP_ENVIRONMENT_MISMATCH")

        requested_tenant = (tenant_id or "").strip()
        if requested_tenant:
            if requested_tenant != caller.tenant_id:
                auth.require_target(self.context, caller, requested_tenant)
            return target_env, {requested_tenant}

        if not caller.platform:
            return target_env, {caller.tenant_id}

        visible = {t["id"] for t in auth.tenants(self.context, caller)}
        control_env = str(getattr(self.settings, "environment", "") or "")
        registry_file = getattr(self.settings, "environment_registry_file", "")
        managed_reg = auth.management_registry_path(self.context)
        if registry_file or (target_env and target_env != control_env and managed_reg):
            from aiops_diagnostics.onboarding.registry import EnvironmentRegistry, RegistryError, for_settings

            try:
                reg = (
                    EnvironmentRegistry(managed_reg, target_env)
                    if target_env and target_env != control_env
                    else for_settings(self.settings)
                )
                visible &= set(reg.enabled_tenant_ids())
            except RegistryError as exc:
                raise auth.SetupRefused("TENANT_ENVIRONMENT_NOT_ENABLED") from exc
        return target_env, visible

    def _default_local_operator_profile_id(self, environment: str) -> str:
        configured = config.profiles(self.settings)
        preferred = f"operator-{environment}"
        if preferred in configured:
            return preferred
        return next(iter(configured))

    def _local_app_summary(self, row: dict) -> dict:
        tenant_id = row["tenant_id"]
        app_id = row["app_id"]
        entry = row["entry"]
        env_name, tenant_name = auth.environment_display(self.context, self.settings.environment, tenant_id)
        route = self.route_for(tenant_id, entry)
        published = bool(route and route.active and route.app_id == app_id)
        version_no = route.agent_version_no if route and route.app_id == app_id else None
        route_revision = route.revision if route else 0
        channel = self._channel_state(tenant_id, entry)
        model = ""
        if entry == "operator":
            profile_id = row.get("profile_id") or ""
            if profile_id:
                with contextlib.suppress(Exception):
                    t = node_publication.managed_target(self.settings, profile_id, app_id, tenant_id)
                    model = execution_manifest.load(t.manifest_file).model_key
        elif route and route.app_id == app_id and route.agent_id and route.agent_version_no:
            with contextlib.suppress(Exception):
                snap = self.context.agent_manager.store.version(
                    route.agent_id, tenant_id, route.agent_version_no
                ).snapshot
                model = str(snap.get("model") or "")
        return {
            "app_id": app_id,
            "environment": self.settings.environment,
            "environment_name": env_name,
            "tenant_id": tenant_id,
            "tenant_name": tenant_name,
            "entry": entry,
            "agent_name": row["agent_name"],
            "published": published,
            "version_no": version_no,
            "route_revision": route_revision,
            "remote_managed": False,
            "model": model,
            "workspace_id": str(row.get("workspace_id") or ""),
            "native_managed": app_id.startswith("native-"),
            "channel": channel["state"],
            "channel_note": channel.get("note") or "",
        }

    def studio_apps(self, caller, environment: str | None = None, tenant_id: str | None = None) -> dict:
        """返回当前登录环境获授权的双端受管应用目录（零 Dify HTTP 依赖，故障域隔离）。"""
        target_env, allowed_tenants = self._authorized_studio_scope(caller, environment, tenant_id)
        local_env = str(self.settings.execution_environment)
        control_env = str(self.settings.environment)
        rows_by_id: dict[str, dict] = {}
        for row in self.store.apps():
            row_env = str(row.get("environment") or "").strip() or local_env
            effective_env = control_env if row_env == local_env else row_env
            if effective_env != target_env or row["tenant_id"] not in allowed_tenants:
                continue
            rows_by_id[row["app_id"]] = row
        if target_env == control_env:
            for binding in self.context.runtime.dify_app_registry.all():
                if binding.app_id in rows_by_id or binding.tenant_id not in allowed_tenants:
                    continue
                adopted = self.managed(binding.app_id)
                if adopted is not None:
                    rows_by_id[adopted["app_id"]] = adopted

        items: list[dict] = []
        for row in sorted(
            rows_by_id.values(),
            key=lambda r: (str(r["tenant_id"]), 0 if r["entry"] == "operator" else 1, str(r["app_id"])),
        ):
            if self.is_remote_app(row):
                items.append(remote_app_management.remote_app_summary(self, row))
            else:
                items.append(self._local_app_summary(row))
        return {"apps": items}

    def _operator_readiness(self, caller, row: dict, session: str) -> tuple[bool, str]:
        if self.is_remote_app(row):
            env_name, _tenant_name = auth.environment_display(
                self.context, row["environment"], row["tenant_id"]
            )
            return (
                False,
                f"当前智能体运行于独立客户节点（{env_name}）：支持在此编辑提示词、配置工具并直接发布/回滚生效；"
                "订单诊断请前往业务系统管家抽屉使用",
            )
        if caller.tenant_id != row["tenant_id"]:
            return False, "请使用该客户的公司账号预览订单"
        from aiops_diagnostics.operator.operator_cpms import OperatorRefused

        try:
            self.context.self_service_operator_identity(session)
        except OperatorRefused as exc:
            if str(exc) == "OPERATOR_SITE_SCOPE_REQUIRED":
                return False, "当前账号未分配可诊断场站，请联系公司管理员分配或切换账号"
            return False, "公司登录或场站权限暂时无法核验，请重新登录"
        return True, ""

    def _resolve_or_init_operator_row(
        self,
        caller,
        *,
        app_id: str | None = None,
        environment: str | None = None,
        tenant_id: str | None = None,
    ) -> dict:
        req_app_id = (app_id or "").strip()
        caller_env = str(getattr(caller, "environment", "") or self.settings.environment)
        req_env = (environment or "").strip()
        req_tenant = (tenant_id or "").strip()

        if req_app_id:
            existing = self.managed(req_app_id)
            if existing is not None:
                row = self.authorize_app(caller, req_app_id)
                if row["entry"] != "operator":
                    raise auth.SetupRefused("SETUP_APP_NOT_OPERATOR")
                if req_env and req_env != caller_env:
                    raise auth.SetupRefused("SETUP_ENVIRONMENT_MISMATCH")
                if req_tenant and req_tenant != row["tenant_id"]:
                    raise auth.SetupRefused("SETUP_TENANT_FORBIDDEN")
                return row
            if not req_app_id.startswith("native-operator-"):
                raise auth.SetupRefused("SETUP_APP_NOT_MANAGED")

        target_env, allowed_tenants = self._authorized_studio_scope(
            caller, req_env or None, req_tenant or None
        )
        if req_tenant:
            target_tenant = req_tenant
        elif not caller.platform and caller.tenant_id and caller.tenant_id != "-1":
            target_tenant = caller.tenant_id
        elif len(allowed_tenants) == 1:
            target_tenant = next(iter(allowed_tenants))
        else:
            raise auth.SetupRefused("SETUP_TENANT_REQUIRED")

        if req_app_id and req_app_id != operator_prep.native_operator_app_id(target_env, target_tenant):
            raise auth.SetupRefused("SETUP_APP_NOT_MANAGED")

        local_env = str(self.settings.execution_environment)
        control_env = str(self.settings.environment)
        storage_env = local_env if target_env == control_env else target_env

        if not req_app_id:
            if target_env == control_env:
                active_route = self.route_for(target_tenant, "operator")
                if active_route and active_route.app_id:
                    routed_row = self.managed(active_route.app_id)
                    if routed_row and routed_row["entry"] == "operator":
                        return self.authorize_app(caller, routed_row["app_id"])
            for row in self.store.apps(entry="operator"):
                row_env = str(row.get("environment") or "").strip() or local_env
                if row_env == storage_env and row["tenant_id"] == target_tenant:
                    return self.authorize_app(caller, row["app_id"])

        workspace_id = ""
        with contextlib.suppress(DifyWorkspaceError, ValueError):
            workspace_id = DifyWorkspaces(self.settings.database_file).resolve(target_tenant, target_env)
        profile_id = (
            self._default_local_operator_profile_id(storage_env)
            if target_env == control_env
            else f"operator-{target_env}"
        )
        prepared = operator_prep.prepare_native_operator(
            self.settings.database_file,
            environment=storage_env,
            tenant_id=target_tenant,
            profile_id=profile_id,
            actor=caller.user_id,
            workspace_id=workspace_id,
        )
        return self.authorize_app(caller, prepared["app_id"])

    def operator_studio(
        self,
        caller,
        *,
        app_id: str | None = None,
        environment: str | None = None,
        tenant_id: str | None = None,
        session: str = "",
    ) -> dict:
        """读取或零 Dify 初始化原生管家工作台全量视图（兼容既有 UUID 与 ``native-operator-*``）。"""
        row = self._resolve_or_init_operator_row(
            caller, app_id=app_id, environment=environment, tenant_id=tenant_id
        )
        st = self.status(caller, row["app_id"])
        published_prompt = str(st.get("published_prompt") or "")
        published_tools = list(st.get("published_tools") or [])
        declared = set(operator_tools.names())
        raw_tools = st.get("template_tools")
        supported = set(raw_tools) if isinstance(raw_tools, list) else declared
        reason = (
            "当前环境执行节点模板尚未包含该工具，请先前往「环境与租户 → 版本与发版」"
            "升级该环境并同步执行节点工具包"
        )
        tools_view = [
            {
                **item,
                "supported_by_environment": item["name"] in supported,
                "unavailable_reason": "" if item["name"] in supported else reason,
            }
            for item in available_operator_tools()
        ]
        environment_tools = [item["name"] for item in tools_view if item["supported_by_environment"]]
        default_sop = operator_agent.sop()
        if st.get("version_no") is None and not published_prompt:
            published_prompt = default_sop
            published_tools = environment_tools
        can_diagnose, readiness_reason = self._operator_readiness(caller, row, session)
        return {
            "managed": True,
            "app_id": row["app_id"],
            "environment": st["environment"],
            "environment_name": st["environment_name"],
            "tenant_id": row["tenant_id"],
            "tenant_name": st["tenant_name"],
            "remote_managed": bool(st["remote_managed"]),
            "native_managed": str(row["app_id"]).startswith("native-"),
            "published": bool(st["published"]),
            "version_no": st["version_no"],
            "route_revision": st["route_revision"],
            "published_prompt": published_prompt,
            "published_tools": published_tools,
            "available_tools": tools_view,
            "environment_supported_tools": environment_tools,
            "environment_tool_sync_required": len(environment_tools) != len(tools_view)
            or remote_app_management.executor_sync_required(declared, supported, st.get("node_capabilities")),
            "default_sop": default_sop,
            "model": st["model"],
            "model_options": st["model_options"],
            "channel": st["channel"],
            "can_diagnose": can_diagnose,
            "readiness_reason": readiness_reason,
        }

    def _freeze_active_native_operator(self, route, binding, target, workspace_id, manifest_text):
        """已迁移应用按冻结的原生规范校验；发布不能替换执行引擎或换绑智能体。"""
        from aiops_diagnostics.publication.agent_spec import AgentSpecError, compile_operator_manifest_to_spec

        manager = self.context.agent_manager
        if (route.environment, route.tenant_id, route.entry, route.scenario) != (
            target.environment,
            target.tenant_id,
            target.entry,
            target.scenario,
        ) or manager.store.get(route.agent_id, route.tenant_id).name != binding.agent_name:
            raise SetupConflict("SETUP_ROUTE_CHANGED")
        try:
            spec = compile_operator_manifest_to_spec(manifest_text)
        except AgentSpecError as exc:
            raise SetupConflict("AGENT_SPEC_INVALID") from exc
        outcome = node_publication.publish_frozen(
            manager, admin_context(route.tenant_id), binding, workspace_id, manifest_text, None
        )
        frozen = manager.store.version(outcome.agent_id, route.tenant_id, outcome.version_no).snapshot
        if outcome.agent_id != route.agent_id or frozen.get("agent_spec") != spec.to_dict():
            raise SetupConflict("AGENT_SPEC_INVALID")
        return outcome

    def publish_operator_studio(
        self, caller, app_id: str, revision: int, prompt: str, tools: list[str]
    ) -> dict:
        """零 Dify 原生管家直连发版：编译冻结 ``node_manifest`` 并原子推进路由（支持本机与远端）。"""
        with self.lock:
            row = self.authorize_app(caller, app_id)
            if row["entry"] != "operator":
                raise auth.SetupRefused("SETUP_APP_NOT_OPERATOR")
            if self.is_remote_app(row):
                return remote_app_management.remote_publish_operator_studio(
                    self, caller, row, revision, prompt, tools
                )
            current = self.route(row["tenant_id"])
            if (current.revision if current else 0) != revision:
                raise SetupConflict("SETUP_ROUTE_CHANGED")
            if not row.get("profile_id"):
                raise auth.SetupRefused("SETUP_APP_NOT_MANAGED")
            self.store.register(
                app_id=app_id,
                tenant_id=row["tenant_id"],
                workspace_id=row.get("workspace_id") or "",
                agent_name=row["agent_name"],
                profile_id=row["profile_id"],
                actor=caller.user_id,
                entry="operator",
                environment=self.settings.execution_environment,
            )
            t = node_publication.managed_target(self.settings, row["profile_id"], app_id, row["tenant_id"])
            try:
                manifest_text = node_publication.compile_native_operator_manifest(t, prompt, tools)
            except ValueError as exc:
                if str(exc) == "CPMS tool missing from node template":
                    raise auth.SetupRefused("OPERATOR_TOOL_NOT_SUPPORTED_BY_ENVIRONMENT") from exc
                raise auth.SetupRefused(str(exc)) from exc
            binding = config.app_binding(self.settings, app_id)
            if current and current.active and current.engine == "native" and current.app_id == app_id:
                outcome = self._freeze_active_native_operator(
                    current, binding, t, row["workspace_id"], manifest_text
                )
            else:
                from aiops_diagnostics.execution.node_capabilities import require_compatible

                require_compatible(self.settings.database_file, t, json.loads(manifest_text))
                profile = config.profiles(self.settings)[row["profile_id"]]
                default_model = str((profile.get("model") or {}).get("name") or "")
                outcome = node_publication.publish_native_operator(
                    self.context.agent_manager,
                    admin_context(row["tenant_id"]),
                    binding,
                    row.get("workspace_id") or "",
                    t,
                    prompt,
                    tools,
                    default_model=default_model,
                )
            node_publication.advance(self.context, outcome, binding, t, revision, register_source=True)
            updated = self.route(row["tenant_id"])
            self.context.store.record_publish_audit(
                app_id=app_id,
                action="published",
                reason_code="",
                tenant_id=t.tenant_id,
                business_entry="operator",
                agent_name=binding.agent_name,
                company_user_id=caller.user_id,
                company_username="",
                dify_account_id="",
                version_no=outcome.version_no,
            )
            return {
                "app_id": app_id,
                "version_no": outcome.version_no,
                "route_revision": updated.revision if updated else revision + 1,
                "published": True,
                "published_prompt": prompt,
                "published_tools": list(tools),
            }

    # ── 状态 ──────────────────────────────────────────────────────────

    def status(self, caller, app_id: str):
        row = self.authorize_app(caller, app_id)
        if self.is_remote_app(row):
            return remote_app_management.remote_status(self, caller, row)
        env_name, tenant_name = auth.environment_display(
            self.context, self.settings.environment, row["tenant_id"]
        )
        if row["entry"] != "operator":
            return {
                **self._consumer_status(caller, row),
                "environment": self.settings.environment,
                "environment_name": env_name,
                "tenant_name": tenant_name,
                "remote_managed": False,
            }
        if not row["profile_id"]:
            raise auth.SetupRefused("SETUP_APP_NOT_MANAGED")
        profile = config.profiles(self.settings)[row["profile_id"]]
        t = node_publication.managed_target(self.settings, row["profile_id"], app_id, row["tenant_id"])
        template = execution_manifest.load(t.manifest_file)
        raw_manifest = json.loads(Path(t.manifest_file).read_text())
        route = self.route(row["tenant_id"])
        published_prompt = ""
        published_tools = []
        if route and route.app_id == app_id:
            snapshot = self.context.agent_manager.store.version(
                route.agent_id, row["tenant_id"], route.agent_version_no
            ).snapshot
            if snapshot.get("node_manifest"):
                manifest = json.loads(snapshot["node_manifest"])
                published_prompt = node_publication.business_prompt(manifest["system_messages"][0])
                published_tools = [item["name"] for item in manifest["tools"]]
            elif isinstance(snapshot.get("agent_spec"), dict):
                published_prompt = str(snapshot["agent_spec"].get("system_prompt") or "")
                published_tools = list(snapshot["agent_spec"].get("allowed_tools") or [])
        return {
            "published_prompt": published_prompt,
            "published_tools": published_tools,
            "managed": True,
            "entry": "operator",
            "app_id": app_id,
            "platform": caller.platform,
            "model": template.model_key,
            "model_options": raw_manifest["model_options"],
            "template_tools": remote_app_management.template_tool_names(raw_manifest),
            "published": bool(route and route.active and route.app_id == app_id),
            "version_no": route.agent_version_no if route and route.app_id == app_id else None,
            "route_revision": route.revision if route else 0,
            "profile": profile["name"],
            "channel": self._channel_state(row["tenant_id"], "operator")["state"],
            "environment": self.settings.environment,
            "environment_name": env_name,
            "tenant_name": tenant_name,
            "remote_managed": False,
        }

    def _consumer_status(self, caller, row):
        targets = json.loads(row.get("targets_json") or "{}")
        route = self.route_for(row["tenant_id"], "consumer")
        model = ""
        draft_sha256 = ""
        knowledge_base_ids = []
        try:
            doc = self.console._call(row["workspace_id"], "/console/api/apps/" + row["app_id"])
            if isinstance(doc, dict):
                model = str((doc.get("model_config") or {}).get("model", {}).get("name") or "")
        except Exception:  # noqa: BLE001 - 读模型名失败只降级展示
            model = ""
        try:
            from aiops_diagnostics.consumer import consumer_publication

            source = DifyDslSource(
                self.settings.dify_console_base_url,
                row["app_id"],
                self.settings.dify_console_api_key,
                row["workspace_id"],
            )
            workflow = workflow_content(DifyDslClient(source).export_dsl())
            draft_sha256 = consumer_publication.workflow_of(workflow)
            knowledge_base_ids = list(prepare.consumer_source_ids({"workflow": workflow}))
        except Exception:  # noqa: BLE001 - 读不到草稿摘要只降级展示（发布时会拒绝缺摘要的客户端发布）
            draft_sha256 = ""
        channel = self._channel_state(row["tenant_id"], "consumer")
        published = bool(route and route.active and route.app_id == row["app_id"])
        return {
            "managed": True,
            "entry": "consumer",
            "app_id": row["app_id"],
            "platform": caller.platform,
            "model": model,
            "model_options": {},
            "published": published,
            "version_no": route.agent_version_no if route and route.app_id == row["app_id"] else None,
            "route_revision": route.revision if route else 0,
            "profile": "",
            "knowledge_base_ids": knowledge_base_ids,
            "live_app_id": route.app_id if route and route.active else None,
            "live_version_no": route.agent_version_no if route and route.active else None,
            "live_order_status": bool(targets.get("live_order_status")),
            "live_billing_record": bool(targets.get("live_billing_record")),
            "channel": channel["state"],
            "channel_note": channel["note"],
            "draft_sha256": draft_sha256,
            "readiness": entry_readiness(
                {"app_id": row["app_id"], "published": published, "state": ""}, channel
            ),
        }

    def _channels(self):
        return load_entry_channels(
            getattr(self.settings, "environment_manifest_file", ""),
            self.settings.execution_environment,
        )

    def _channel_state(self, tenant_id: str, entry: str) -> dict:
        declared = self._channels()
        if (tenant_id, entry) in declared:
            return entry_channel_state(declared, tenant_id, entry)
        return entry_channel_state(
            declared, tenant_id, entry, observed=self._channel_observed(tenant_id, entry)
        )

    def _channel_observed(self, tenant_id: str, entry: str) -> bool:
        try:
            if entry == "operator":
                return AgentRunStore(self.settings.database_file).has_succeeded_for_tenant(tenant_id)
            return DifyRunStore(self.settings.database_file).has_succeeded_for_tenant(
                tenant_id
            ) or AgentRunStore(self.settings.database_file).has_succeeded_for_consumer_tenant(tenant_id)
        except Exception:  # noqa: BLE001 - fail-closed：查不出来按未接入显示
            return False

    # ── 知识库授权 ────────────────────────────────────────────────────

    def _shortcuts(self, caller, app_id, operation, *args):
        row = self.authorize_app(caller, app_id)
        remote = self.is_remote_app(row)
        if remote:
            command = {
                "list": remote_app_management.remote_shortcuts_list,
                "save": remote_app_management.remote_shortcuts_save,
                "action": remote_app_management.remote_shortcuts_action,
            }[operation]
            result = command(self, caller, row, *args)
        else:
            result = app_bundle.manage_shortcuts(
                self.context.shortcut_manager,
                row["tenant_id"],
                row["entry"],
                caller.user_id,
                operation,
                args[0] if args else {},
            )
            result["supported_languages"] = list(SUPPORTED_LANGUAGES)
        return {
            **result,
            "app_id": app_id,
            "environment": row["environment"] or self.settings.execution_environment,
            "tenant_id": row["tenant_id"],
            "business_entry": row["entry"],
            "remote_managed": remote,
        }

    def shortcuts_list(self, caller, app_id):
        return self._shortcuts(caller, app_id, "list")

    def shortcuts_save(self, caller, app_id, payload):
        return self._shortcuts(caller, app_id, "save", payload)

    def shortcuts_action(self, caller, app_id, payload):
        return self._shortcuts(caller, app_id, "action", payload)

    def knowledge(self, caller, app_id: str):
        row = self.authorize_app(caller, app_id)
        if row["entry"] != "consumer":
            raise auth.SetupRefused("SETUP_SOURCE_NOT_CONSUMER")
        if self.is_remote_app(row):
            return remote_app_management.remote_knowledge(self, caller, row)
        from aiops_diagnostics.consumer.consumer_knowledge import owned_libraries

        try:
            libraries = owned_libraries(self.context.runtime, row["tenant_id"], row["app_id"])
        except ValueError as exc:
            raise auth.SetupRefused("SETUP_KNOWLEDGE_FAILED") from exc
        return {
            "libraries": [
                {
                    "id": r["knowledge_base_id"],
                    "name": r.get("name") or r["knowledge_base_id"],
                    "allowed": r["audience"] == "customer",
                }
                for r in libraries
            ]
        }

    def set_knowledge_access(self, caller, app_id: str, knowledge_base_id: str, allowed: bool):
        row = self.authorize_app(caller, app_id)
        if row["entry"] != "consumer":
            raise auth.SetupRefused("SETUP_SOURCE_NOT_CONSUMER")
        if self.is_remote_app(row):
            return remote_app_management.remote_set_knowledge_access(
                self, caller, row, knowledge_base_id, allowed
            )
        from aiops_diagnostics.consumer.knowledge_access import KnowledgeGrants

        libraries = self.knowledge(caller, app_id)
        if knowledge_base_id not in {r["id"] for r in libraries["libraries"]}:
            raise auth.SetupRefused("SETUP_KNOWLEDGE_CROSS_TENANT")
        grants = KnowledgeGrants(self.settings.database_file)
        scope = row["tenant_id"], self.settings.execution_environment, knowledge_base_id
        if allowed:
            grants.grant(*scope, caller.user_id)
        else:
            grants.revoke(*scope)
        return {
            "id": knowledge_base_id,
            "allowed": knowledge_base_id in grants.granted(*scope[:2]),
        }

    # ── 发布 ──────────────────────────────────────────────────────────

    def publish(
        self,
        caller,
        app_id: str,
        revision: int,
        expected_draft: str | None = None,
        *,
        from_published: bool = False,
    ):
        with self.lock:
            row = self.authorize_app(caller, app_id)
            if self.is_remote_app(row):
                return remote_app_management.remote_publish(
                    self, caller, row, revision, expected_draft, from_published=from_published
                )
            if from_published:
                raise SetupConflict("NATIVE_REMOTE_UNSUPPORTED")
            if row["entry"] == "consumer":
                from aiops_diagnostics.consumer.agent_contract import ConsumerFlowError

                try:
                    return self._publish_consumer(caller, row, revision, expected_draft)
                except ConsumerFlowError as exc:
                    self.context.store.record_publish_audit(
                        app_id=app_id,
                        action="refused",
                        reason_code="CONSUMER_FLOW_INVALID",
                        tenant_id=row["tenant_id"],
                        business_entry="consumer",
                        agent_name=row["agent_name"],
                        company_user_id=caller.user_id,
                    )
                    raise ConsumerFlowError(
                        str(exc) + "；请核对当前应用草稿的选库，本次提示词与选库未发布"
                    ) from exc
            doc = self.console._call(row["workspace_id"], "/console/api/apps/" + app_id)
            mc = doc["model_config"]
            if _declared_dataset_ids(mc):
                raise auth.SetupRefused("SETUP_KNOWLEDGE_NOT_SUPPORTED")
            if expected_draft is not None and expected_draft != draft_fingerprint(mc):
                raise SetupConflict("SETUP_DRAFT_CHANGED")
            current = self.route(row["tenant_id"])
            if (current.revision if current else 0) != revision:
                raise SetupConflict("SETUP_ROUTE_CHANGED")
            self.store.register(
                app_id=app_id,
                tenant_id=row["tenant_id"],
                workspace_id=row["workspace_id"],
                agent_name=row["agent_name"],
                profile_id=row["profile_id"],
                actor=caller.user_id,
                entry="operator",
                environment=self.settings.execution_environment,
            )
            source = DifyDslSource(
                self.settings.dify_console_base_url,
                app_id,
                self.settings.dify_console_api_key,
                row["workspace_id"],
            )
            t = node_publication.managed_target(self.settings, row["profile_id"], app_id, row["tenant_id"])
            binding = config.app_binding(self.settings, app_id)
            preview = {"pre_prompt": mc["pre_prompt"], "tools": mc["agent_mode"]["tools"]}
            if current and current.active and current.engine == "native" and current.app_id == app_id:
                manifest_text = node_publication.candidate(source, t, operator_preview=preview)
                outcome = self._freeze_active_native_operator(
                    current, binding, t, row["workspace_id"], manifest_text
                )
            else:
                from aiops_diagnostics.execution.node_capabilities import require_compatible

                require_compatible(
                    self.settings.database_file, t, json.loads(Path(t.manifest_file).read_text())
                )
                outcome = node_publication.publish(
                    self.context.agent_manager,
                    admin_context(row["tenant_id"]),
                    binding,
                    source,
                    t,
                    operator_preview=preview,
                )
            node_publication.advance(self.context, outcome, binding, t, revision, register_source=True)
            self.context.store.record_publish_audit(
                app_id=app_id,
                action="published",
                reason_code="",
                tenant_id=t.tenant_id,
                business_entry="operator",
                agent_name=binding.agent_name,
                company_user_id=caller.user_id,
                company_username="",
                dify_account_id="",
                version_no=outcome.version_no,
            )
            return {"version_no": outcome.version_no, "action": outcome.action, "app_id": app_id}

    def _publish_consumer(self, caller, row, revision: int, expected_draft=None):
        from aiops_diagnostics.consumer import consumer_documents, consumer_publication
        from aiops_diagnostics.consumer.consumer_knowledge import owned_libraries
        from aiops_diagnostics.publication.route_advancement import advance_route_binding

        targets = json.loads(row.get("targets_json") or "{}")
        binding = DifyAppBinding(row["tenant_id"], "consumer", row["app_id"], row["agent_name"])
        target = consumer_publication.target_for(self.settings, binding)
        if target is None:
            raise auth.SetupRefused("SETUP_APP_NOT_MANAGED")
        source = DifyDslSource(
            self.settings.dify_console_base_url,
            row["app_id"],
            self.settings.dify_console_api_key,
            row["workspace_id"],
        )
        document = yaml.safe_load(DifyDslClient(source).export_dsl())
        workflow = workflow_content(yaml.safe_dump(document, allow_unicode=True))
        if not consumer_documents.enabled(workflow):
            raise auth.SetupRefused("SETUP_CONSUMER_CONTENT_REQUIRED")
        if expected_draft is not None and expected_draft != consumer_publication.workflow_of(workflow):
            raise SetupConflict("SETUP_DRAFT_CHANGED")
        ensure_service_key(
            self.console,
            self.settings.chat_dify_key_dir,
            row["workspace_id"],
            row["app_id"],
            database=self.settings.database_file,
        )
        settings = consumer_publication.frozen_settings(target, documents=True)
        bootstrap = consumer_publication.bootstrap_config(settings["knowledge_base_ids"], targets)
        outcome = sync_workflow_from_dify(
            self.context.agent_manager,
            admin_context(row["tenant_id"]),
            binding,
            source,
            consumer_settings=settings,
            consumer_callback_base=self.settings.public_base_url,
            consumer_libraries=lambda: owned_libraries(self.context.runtime, row["tenant_id"], row["app_id"]),
            bootstrap=bootstrap,
            expected_workflow=workflow,
            bootstrap_agent_id=self.store.recoverable_consumer_draft(
                row["app_id"], row["tenant_id"], row["workspace_id"], self.settings.execution_environment
            ),
        )
        if outcome.action == "refused":
            raise auth.SetupRefused("SETUP_AGENT_UNAVAILABLE")
        advance_route_binding(
            self.context,
            outcome,
            binding,
            initiator=(caller.user_id, "", ""),
            expected_revision=revision,
        )
        self.context.store.record_publish_audit(
            app_id=row["app_id"],
            action="published",
            reason_code="",
            tenant_id=row["tenant_id"],
            business_entry="consumer",
            agent_name=row["agent_name"],
            company_user_id=caller.user_id,
            company_username="",
            dify_account_id="",
            version_no=outcome.version_no,
        )
        return {"version_no": outcome.version_no, "action": outcome.action, "app_id": row["app_id"]}

    # ── 版本 ──────────────────────────────────────────────────────────

    def versions(self, caller, app_id: str):
        row = self.authorize_app(caller, app_id)
        if self.is_remote_app(row):
            return remote_app_management.remote_versions(self, caller, row)
        agent = next(
            (
                a
                for a in self.context.agent_manager.store.list(row["tenant_id"])
                if a.name == row["agent_name"]
            ),
            None,
        )
        if not agent:
            return []
        with self.store.connection() as db:
            versions = db.execute(
                "SELECT version_no,snapshot_json FROM agent_versions "
                "WHERE agent_id=? AND tenant_id=? ORDER BY version_no DESC",
                (agent.agent_id, row["tenant_id"]),
            ).fetchall()
        return [v["version_no"] for v in versions if json.loads(v["snapshot_json"]).get("app_id") == app_id]

    def change_version(self, caller, app_id: str, revision: int, version=None, *, engine: str | None = None):
        with self.lock:
            row = self.authorize_app(caller, app_id)
            if self.is_remote_app(row):
                expected_remote = "dify" if row["entry"] == "consumer" else "node"
                if engine is not None and (version is None or engine not in ("native", expected_remote)):
                    raise SetupConflict("INVALID_ROUTE_ENGINE")
                return remote_app_management.remote_change_version(
                    self, caller, row, revision, version, engine=engine
                )
            current = self.route_for(row["tenant_id"], row["entry"])
            if not current or current.app_id != app_id or current.revision != revision:
                raise SetupConflict("SETUP_ROUTE_CHANGED")
            if version is None:
                if engine is not None:
                    raise SetupConflict("INVALID_ROUTE_ENGINE")
                retired = self.routes.retract(
                    environment=current.environment,
                    tenant_id=current.tenant_id,
                    entry=current.entry,
                    scenario=current.scenario,
                    expected_revision=revision,
                    updated_by=caller.user_id,
                )
                if current.entry == "operator":
                    self.context.operator_cpms.retract(current)
                if (
                    current.engine in {"dify", "native"}
                    and getattr(self.context, "runtime", None) is not None
                ):
                    self.context.runtime.settle_retracted_runs(route=current)
                action = "retracted"
                version_no = current.agent_version_no
            else:
                allowed_engines = {"dify", "native"} if current.entry == "consumer" else {"node", "native"}
                if engine is not None and engine not in allowed_engines:
                    raise SetupConflict("INVALID_ROUTE_ENGINE")
                snapshot = self.context.agent_manager.store.version(
                    current.agent_id, current.tenant_id, version
                ).snapshot
                if snapshot.get("app_id") != app_id or snapshot.get("workspace_id") != row["workspace_id"]:
                    raise auth.SetupRefused("SETUP_VERSION_MISMATCH")
                if engine is None and current.engine == "native" and "agent_spec" in snapshot:
                    engine = "native"
                has_workflow = bool(str(snapshot.get("workflow_id") or "").strip())
                if current.entry == "consumer":
                    target_engine = engine or ("dify" if has_workflow else "native")
                    from aiops_diagnostics.common.platform_constants import MIN_SERVICEABLE_CALLBACK_VERSION

                    frozen = snapshot.get("consumer_service")
                    if target_engine == "dify":
                        if not has_workflow:
                            raise SetupConflict("SETUP_VERSION_MISMATCH")
                        callback_version = (
                            frozen.get("callback_version", 1) if isinstance(frozen, dict) else 1
                        )
                        if (
                            type(callback_version) is not int
                            or callback_version < MIN_SERVICEABLE_CALLBACK_VERSION
                        ):
                            raise SetupConflict("CONSUMER_VERSION_UPGRADE_REQUIRED")
                        if callback_version != MIN_SERVICEABLE_CALLBACK_VERSION:
                            raise SetupConflict("CONSUMER_VERSION_UNSUPPORTED")
                    else:
                        from aiops_diagnostics.publication.agent_spec import AgentSpec, AgentSpecError

                        try:
                            parsed_spec = AgentSpec.from_dict(snapshot.get("agent_spec"))
                        except AgentSpecError as exc:
                            raise SetupConflict("AGENT_SPEC_INVALID") from exc
                        if parsed_spec.entry != "consumer":
                            raise SetupConflict("AGENT_SPEC_INVALID")
                    content = frozen.get("content") if isinstance(frozen, dict) else None
                    if isinstance(content, dict) and content.get("environment") not in (
                        None,
                        current.environment,
                    ):
                        raise auth.SetupRefused("SETUP_VERSION_ENVIRONMENT_MISMATCH")
                else:
                    target_engine = engine or ("node" if snapshot.get("node_manifest") else "native")
                outcome = SyncOutcome(
                    row["tenant_id"],
                    current.entry,
                    app_id,
                    row["agent_name"],
                    "restored",
                    version,
                    workflow_id=str(snapshot.get("workflow_id") or ""),
                    agent_id=current.agent_id,
                )
                if current.entry == "operator":
                    if target_engine == "node":
                        if not snapshot.get("node_manifest"):
                            raise SetupConflict("SETUP_VERSION_MISMATCH")
                        execution_manifest.from_text(snapshot["node_manifest"])
                        binding = config.app_binding(self.settings, app_id)
                        t = node_publication.managed_target(
                            self.settings, row["profile_id"], app_id, row["tenant_id"]
                        )
                        from aiops_diagnostics.execution.node_capabilities import require_compatible

                        require_compatible(
                            self.settings.database_file, t, json.loads(snapshot["node_manifest"])
                        )
                        node_publication.advance(
                            self.context, outcome, binding, t, revision, register_source=True
                        )
                    else:
                        from aiops_diagnostics.publication.agent_spec import AgentSpec, AgentSpecError
                        from aiops_diagnostics.publication.route_advancement import advance_route_binding

                        try:
                            parsed_spec = AgentSpec.from_dict(snapshot.get("agent_spec"))
                        except AgentSpecError as exc:
                            raise SetupConflict("AGENT_SPEC_INVALID") from exc
                        if parsed_spec.entry != "operator":
                            raise SetupConflict("AGENT_SPEC_INVALID")
                        advance_route_binding(
                            self.context,
                            outcome,
                            DifyAppBinding(row["tenant_id"], "operator", app_id, row["agent_name"]),
                            initiator=(caller.user_id, "", ""),
                            expected_revision=revision,
                            engine="native",
                        )
                else:
                    from aiops_diagnostics.publication.route_advancement import advance_route_binding

                    advance_route_binding(
                        self.context,
                        outcome,
                        DifyAppBinding(row["tenant_id"], "consumer", app_id, row["agent_name"]),
                        initiator=(caller.user_id, "", ""),
                        expected_revision=revision,
                        engine=target_engine,
                    )
                if (
                    current.engine == "native"
                    and target_engine != "native"
                    and getattr(self.context, "runtime", None) is not None
                ):
                    self.context.runtime.settle_retracted_runs(route=current)
                retired = self.route_for(row["tenant_id"], row["entry"])
                action = "restored"
                version_no = version
            self.context.store.record_publish_audit(
                app_id=app_id,
                action=action,
                tenant_id=row["tenant_id"],
                business_entry=row["entry"],
                agent_name=row["agent_name"],
                company_user_id=caller.user_id,
                version_no=version_no,
            )
            return {
                "app_id": app_id,
                "entry": row["entry"],
                "revision": retired.revision,
                "state": retired.state,
                "version_no": version_no,
            }


draft_fingerprint = remote_app_management.draft_fingerprint
