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
from aiops_diagnostics.execution import chat_execution, execution_manifest, node_publication
from aiops_diagnostics.execution.agent_runs import AgentRunStore
from aiops_diagnostics.execution.chat_route_bindings import (
    ENGINE_NATIVE,
    ChatRouteBindingStore,
    RouteBindingError,
)
from aiops_diagnostics.onboarding import consumer_prep, operator_prep, remote_app_management
from aiops_diagnostics.onboarding import self_service_config as config
from aiops_diagnostics.onboarding import self_service_identity as auth
from aiops_diagnostics.onboarding import self_service_prepare as prepare
from aiops_diagnostics.operator import operator_agent, operator_tools
from aiops_diagnostics.publication.agent_manifest import admin_context
from aiops_diagnostics.publication.dify_dsl_sync import SyncOutcome, sync_workflow_from_dify

_OPERATOR_TOOL_META: dict[str, tuple[str, str]] = {
    "cpms_order_detail": ("订单基础详情", "订单基础"),
    "cpms_charging_samples": ("充电监测样本", "充电过程"),
    "cpms_charging_timeline": ("充电枪时序遥测", "充电过程"),
    "cpms_order_process_stats": ("充电过程统计", "充电过程"),
    "cpms_order_communications": ("订单通信与事件", "充电过程"),
    "cpms_order_tariff": ("订单历史费率", "计费核验"),
    "cpms_order_billing": ("订单账单明细", "计费核验"),
    "cpms_order_amount_check": ("订单金额核算", "计费核验"),
    "cpms_order_settlement": ("商城结算明细", "结算分析"),
    "cpms_order_settlement_check": ("商城结算核算", "结算分析"),
    "cpms_site_search": ("场站目录检索", "场站与设备"),
    "cpms_station_plan": ("场站充电方案估算", "场站与设备"),
    "cpms_device_offline": ("设备离线分析", "场站与设备"),
}


def available_operator_tools() -> list[dict[str, str]]:
    """从权威 ``operator/operator_tools.json`` 构造原生管家工作台可用工具清单。"""
    items: list[dict[str, str]] = []
    for tool in operator_tools.tools():
        title, category = _OPERATOR_TOOL_META.get(tool.name, (tool.name, "其他"))
        items.append(
            {
                "name": tool.name,
                "title": title,
                "description": tool.description,
                "category": category,
            }
        )
    return items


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
        engine = (
            route.engine
            if route and route.app_id == app_id and route.engine
            else ("node" if entry == "operator" else ("native" if app_id.startswith("native-") else "dify"))
        )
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
                frozen = (
                    snap.get("consumer_service") if isinstance(snap.get("consumer_service"), dict) else {}
                )
                model = str(frozen.get("model") or snap.get("model") or "")
        return {
            "app_id": app_id,
            "environment": self.settings.environment,
            "environment_name": env_name,
            "tenant_id": tenant_id,
            "tenant_name": tenant_name,
            "entry": entry,
            "engine": engine,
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
        if st.get("version_no") is None and not published_prompt:
            published_prompt = operator_agent.sop()
            published_tools = [t.name for t in operator_tools.tools()]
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
            "available_tools": available_operator_tools(),
            "model": st["model"],
            "model_options": st["model_options"],
            "channel": st["channel"],
            "can_diagnose": can_diagnose,
            "readiness_reason": readiness_reason,
        }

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
                raise auth.SetupRefused(str(exc)) from exc
            from aiops_diagnostics.execution.node_capabilities import require_compatible

            require_compatible(self.settings.database_file, t, json.loads(manifest_text))
            binding = config.app_binding(self.settings, app_id)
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

    # ── 客户端客服原生工作台（ADR-0378） ─────────────────────────────────

    def _resolve_or_init_consumer_row(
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
                if row["entry"] != "consumer":
                    raise auth.SetupRefused("SETUP_SOURCE_NOT_CONSUMER")
                if req_env and req_env != caller_env:
                    raise auth.SetupRefused("SETUP_ENVIRONMENT_MISMATCH")
                if req_tenant and req_tenant != row["tenant_id"]:
                    raise auth.SetupRefused("SETUP_TENANT_FORBIDDEN")
                return row
            if not req_app_id.startswith("native-consumer-"):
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

        if req_app_id and req_app_id != consumer_prep.native_consumer_app_id(target_env, target_tenant):
            raise auth.SetupRefused("SETUP_APP_NOT_MANAGED")

        local_env = str(self.settings.execution_environment)
        control_env = str(self.settings.environment)
        storage_env = local_env if target_env == control_env else target_env

        if not req_app_id:
            if target_env == control_env:
                active_route = self.route_for(target_tenant, "consumer")
                if active_route and active_route.app_id:
                    routed_row = self.managed(active_route.app_id)
                    if routed_row and routed_row["entry"] == "consumer":
                        return self.authorize_app(caller, routed_row["app_id"])
            for row in self.store.apps(entry="consumer"):
                row_env = str(row.get("environment") or "").strip() or local_env
                if row_env == storage_env and row["tenant_id"] == target_tenant:
                    return self.authorize_app(caller, row["app_id"])

        workspace_id = ""
        with contextlib.suppress(DifyWorkspaceError, ValueError):
            workspace_id = DifyWorkspaces(self.settings.database_file).resolve(target_tenant, target_env)
        prepared = consumer_prep.prepare_native_consumer(
            self.settings.database_file,
            environment=storage_env,
            tenant_id=target_tenant,
            actor=caller.user_id,
            workspace_id=workspace_id,
        )
        return self.authorize_app(caller, prepared["app_id"])

    def _default_native_consumer_model(self, fallback: str = "") -> str:
        if fallback:
            return fallback
        with contextlib.suppress(Exception):
            from aiops_diagnostics.common.config import Settings

            provider = Settings.from_config(self.settings.server_config_file).agent.select_provider(None)
            if provider.model:
                return provider.model
        return "deepseek-v4-1-flash-261017"

    def consumer_studio(
        self,
        caller,
        *,
        app_id: str | None = None,
        environment: str | None = None,
        tenant_id: str | None = None,
    ) -> dict:
        """读取或零 Dify 初始化客户端客服原生工作台全量视图（兼容 UUID 与 ``native-consumer-*``）。"""
        row = self._resolve_or_init_consumer_row(
            caller, app_id=app_id, environment=environment, tenant_id=tenant_id
        )
        if self.is_remote_app(row):
            return remote_app_management.remote_consumer_studio(self, caller, row)

        tenant_id_val = row["tenant_id"]
        app_id_val = row["app_id"]
        env_name, tenant_name = auth.environment_display(
            self.context, self.settings.environment, tenant_id_val
        )
        route = self.route_for(tenant_id_val, "consumer")
        published = bool(route and route.active and route.app_id == app_id_val)
        version_no = route.agent_version_no if route and route.app_id == app_id_val else None
        route_revision = route.revision if route else 0
        engine = (
            route.engine
            if route and route.app_id == app_id_val and route.engine
            else ("native" if app_id_val.startswith("native-") else "dify")
        )
        snapshot: dict = {}
        if route and route.app_id == app_id_val and route.agent_id and route.agent_version_no:
            with contextlib.suppress(Exception):
                snapshot = self.context.agent_manager.store.version(
                    route.agent_id, tenant_id_val, route.agent_version_no
                ).snapshot

        workflow: dict = {}
        if (
            engine == "dify"
            and not snapshot.get("workflow")
            and not app_id_val.startswith("native-")
            and self.settings.dify_console_base_url
            and row.get("workspace_id")
        ):
            with contextlib.suppress(Exception):
                source = DifyDslSource(
                    self.settings.dify_console_base_url,
                    app_id_val,
                    self.settings.dify_console_api_key,
                    row["workspace_id"],
                )
                workflow = workflow_content(DifyDslClient(source).export_dsl())

        targets = json.loads(row.get("targets_json") or "{}")
        defaults = consumer_prep.extract_consumer_studio_defaults(
            snapshot=snapshot,
            workflow=workflow,
            targets=targets,
        )
        available_kbs: list[dict] = []
        with contextlib.suppress(auth.SetupRefused):
            available_kbs = list(self.knowledge(caller, app_id_val).get("libraries") or [])
        channel = self._channel_state(tenant_id_val, "consumer")
        return {
            "managed": True,
            "app_id": app_id_val,
            "environment": self.settings.environment,
            "environment_name": env_name,
            "tenant_id": tenant_id_val,
            "tenant_name": tenant_name,
            "remote_managed": False,
            "native_managed": app_id_val.startswith("native-"),
            "engine": engine,
            "published": published,
            "version_no": version_no,
            "route_revision": route_revision,
            "instruction": defaults["instruction"],
            "opening_statement": defaults["opening_statement"],
            "suggested_questions": defaults["suggested_questions"],
            "maximum_iterations": defaults["maximum_iterations"],
            "knowledge_base_ids": defaults["knowledge_base_ids"],
            "live_order_status": defaults["live_order_status"],
            "live_billing_record": defaults["live_billing_record"],
            "available_knowledge_bases": available_kbs,
            "model": self._default_native_consumer_model(defaults["model"]),
            "channel": channel["state"],
            "channel_note": channel.get("note") or "",
        }

    def publish_consumer_studio(
        self,
        caller,
        *,
        app_id: str,
        revision: int,
        instruction: str,
        opening_statement: str,
        suggested_questions: list[str],
        maximum_iterations: int,
        knowledge_base_ids: list[str],
        live_order_status: bool,
        live_billing_record: bool,
    ) -> dict:
        """零 Dify 原生客服直连发版：冻结快照写入 ``agent_versions`` 并原子切换 ``engine="native"``。"""
        if not isinstance(instruction, str) or not instruction.strip():
            raise auth.SetupRefused("CONSUMER_INSTRUCTION_REQUIRED")
        if len(instruction) > 16000:
            raise auth.SetupRefused("CONSUMER_INSTRUCTION_TOO_LONG")
        if type(maximum_iterations) is not int or not 1 <= maximum_iterations <= 8:
            raise auth.SetupRefused("CONSUMER_ITERATIONS_INVALID")

        cleaned_opening = (opening_statement or "").strip()[:2000]
        cleaned_questions = [q.strip()[:200] for q in (suggested_questions or []) if q.strip()][:10]
        dedup_kbs = list(dict.fromkeys(knowledge_base_ids or []))

        with self.lock:
            row = self.authorize_app(caller, app_id)
            if row["entry"] != "consumer":
                raise auth.SetupRefused("SETUP_SOURCE_NOT_CONSUMER")
            if self.is_remote_app(row):
                return remote_app_management.remote_publish_consumer_studio(
                    self,
                    caller,
                    row,
                    revision=revision,
                    instruction=instruction,
                    opening_statement=cleaned_opening,
                    suggested_questions=cleaned_questions,
                    maximum_iterations=maximum_iterations,
                    knowledge_base_ids=dedup_kbs,
                    live_order_status=bool(live_order_status),
                    live_billing_record=bool(live_billing_record),
                )

            tenant_id = row["tenant_id"]
            exec_env = self.settings.execution_environment
            current = self.route_for(tenant_id, "consumer")
            if (current.revision if current else 0) != revision:
                raise SetupConflict("SETUP_ROUTE_CHANGED")

            file_bindings = chat_execution.load_bindings(
                str(getattr(self.settings, "chat_execution_bindings_file", "") or "")
            )
            route_key = f"{SCENARIO_CONSUMER}:{exec_env}:{tenant_id}"
            if any(item.key == route_key for item in file_bindings):
                raise SetupConflict("CHAT_ROUTE_BINDING_COLLIDES_WITH_FILE")

            if dedup_kbs:
                from aiops_diagnostics.consumer.consumer_knowledge import owned_libraries
                from aiops_diagnostics.consumer.knowledge_access import publication_libraries, require_owned

                try:
                    owned = owned_libraries(self.context.runtime, tenant_id, app_id)
                except ValueError as exc:
                    raise auth.SetupRefused("CONSUMER_KNOWLEDGE_INVALID") from exc
                owned_ids = {r["knowledge_base_id"] for r in owned}
                if any(kb not in owned_ids for kb in dedup_kbs):
                    raise auth.SetupRefused("CONSUMER_KNOWLEDGE_INVALID")
                try:
                    require_owned(dedup_kbs, publication_libraries(owned))
                except ValueError as exc:
                    raise auth.SetupRefused("CONSUMER_KNOWLEDGE_NOT_ALLOWED") from exc

            from aiops_diagnostics.consumer import consumer_documents
            from aiops_diagnostics.publication.agent_lifecycle import AgentConfig

            agent_store = self.context.agent_manager.store
            agent = None
            if current and current.app_id == app_id and current.agent_id:
                with contextlib.suppress(Exception):
                    agent = agent_store.get(current.agent_id, tenant_id)
            if agent is None:
                agent = next(
                    (a for a in agent_store.list(tenant_id) if a.name == row["agent_name"]),
                    None,
                )

            prev_model = ""
            if current and current.app_id == app_id and current.agent_id and current.agent_version_no:
                with contextlib.suppress(Exception):
                    prev_snap = agent_store.version(
                        current.agent_id, tenant_id, current.agent_version_no
                    ).snapshot
                    prev_cs = prev_snap.get("consumer_service") or {}
                    prev_model = str(prev_cs.get("model") or prev_snap.get("model") or "")
            model_name = self._default_native_consumer_model(prev_model)

            agent_cfg = AgentConfig(
                agent_type="customer",
                prompt=instruction.strip()[:8000],
                knowledge_base_ids=tuple(dedup_kbs),
                model=model_name,
                output_contract="blocks-v1",
                opening_statement=cleaned_opening,
                suggested_questions=tuple(cleaned_questions),
            )
            if agent is None:
                agent = agent_store.create(
                    tenant_id,
                    row["agent_name"],
                    "Native consumer studio agent",
                    agent_cfg,
                    caller.user_id,
                )
            else:
                if agent.status == "published":
                    agent = agent_store.fork_draft(agent.agent_id, tenant_id, agent.revision)
                agent = agent_store.update(
                    agent.agent_id,
                    tenant_id,
                    agent.revision,
                    name=agent.name,
                    description=agent.description or "Native consumer studio agent",
                    config=agent_cfg,
                )

            snapshot = {
                "app_id": app_id,
                "workspace_id": row.get("workspace_id") or "",
                "workflow_id": "",
                "engine": ENGINE_NATIVE,
                "model": model_name,
                "consumer_service": {
                    "engine": ENGINE_NATIVE,
                    "callback_version": 6,
                    "photo_enabled": False,
                    "content": {
                        "schema": consumer_documents.SCHEMA,
                        "tenant_id": tenant_id,
                        "environment": exec_env,
                        "state": "published",
                        "mode": "documents",
                    },
                    "knowledge_base_ids": dedup_kbs,
                    "live_order_status": bool(live_order_status),
                    "live_billing_record": bool(live_billing_record),
                    "instruction": instruction,
                    "opening_statement": cleaned_opening,
                    "suggested_questions": cleaned_questions,
                    "maximum_iterations": maximum_iterations,
                    "model": model_name,
                },
            }
            chat_execution.validate_consumer_snapshot(
                snapshot,
                app_id=app_id,
                workflow_id="",
                tenant_id=tenant_id,
                environment=exec_env,
                engine=ENGINE_NATIVE,
            )
            version = agent_store.publish(agent.agent_id, tenant_id, agent.revision, snapshot, caller.user_id)
            try:
                updated = self.routes.publish(
                    environment=exec_env,
                    tenant_id=tenant_id,
                    entry="consumer",
                    scenario=SCENARIO_CONSUMER,
                    engine=ENGINE_NATIVE,
                    agent_id=agent.agent_id,
                    agent_version_no=version.version_no,
                    app_id=app_id,
                    workflow_id="",
                    workflow_key_ref="",
                    expected_revision=revision,
                    updated_by=caller.user_id,
                    source_agent_name=row["agent_name"],
                )
            except RouteBindingError as exc:
                raise SetupConflict(exc.code) from exc

            self.store.register(
                app_id=app_id,
                tenant_id=tenant_id,
                workspace_id=row.get("workspace_id") or "",
                agent_name=row["agent_name"],
                profile_id="",
                actor=caller.user_id,
                entry="consumer",
                environment=exec_env,
                targets={
                    "knowledge_base_ids": dedup_kbs,
                    "live_order_status": bool(live_order_status),
                    "live_billing_record": bool(live_billing_record),
                    "photo_enabled": False,
                },
            )
            self.context.store.record_publish_audit(
                app_id=app_id,
                action="published",
                reason_code="",
                tenant_id=tenant_id,
                business_entry="consumer",
                agent_name=row["agent_name"],
                company_user_id=caller.user_id,
                company_username="",
                dify_account_id="",
                version_no=version.version_no,
            )
            return {
                "app_id": app_id,
                "engine": ENGINE_NATIVE,
                "version_no": version.version_no,
                "route_revision": updated.revision,
                "published": True,
                "instruction": instruction,
                "opening_statement": cleaned_opening,
                "suggested_questions": cleaned_questions,
                "maximum_iterations": maximum_iterations,
                "knowledge_base_ids": dedup_kbs,
                "live_order_status": bool(live_order_status),
                "live_billing_record": bool(live_billing_record),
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
        route = self.route(row["tenant_id"])
        published_prompt = ""
        published_tools = []
        if route and route.app_id == app_id:
            snapshot = self.context.agent_manager.store.version(
                route.agent_id, row["tenant_id"], route.agent_version_no
            ).snapshot
            manifest = json.loads(snapshot["node_manifest"])
            published_prompt = node_publication.business_prompt(manifest["system_messages"][0])
            published_tools = [item["name"] for item in manifest["tools"]]
        return {
            "published_prompt": published_prompt,
            "published_tools": published_tools,
            "managed": True,
            "entry": "operator",
            "app_id": app_id,
            "platform": caller.platform,
            "model": template.model_key,
            "model_options": json.loads(Path(t.manifest_file).read_text())["model_options"],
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
        engine = (
            route.engine
            if route and route.app_id == row["app_id"] and route.engine
            else ("native" if row["app_id"].startswith("native-") else "dify")
        )
        model = ""
        draft_sha256 = ""
        knowledge_base_ids = list(targets.get("knowledge_base_ids") or [])
        if route and route.app_id == row["app_id"] and route.agent_id and route.agent_version_no:
            with contextlib.suppress(Exception):
                snap = self.context.agent_manager.store.version(
                    route.agent_id, row["tenant_id"], route.agent_version_no
                ).snapshot
                frozen_cs = (
                    snap.get("consumer_service") if isinstance(snap.get("consumer_service"), dict) else {}
                )
                model = str(frozen_cs.get("model") or snap.get("model") or "")
                if isinstance(frozen_cs.get("knowledge_base_ids"), list):
                    knowledge_base_ids = [
                        str(k) for k in frozen_cs["knowledge_base_ids"] if isinstance(k, str)
                    ]
        if (
            engine == "dify"
            and not row["app_id"].startswith("native-")
            and self.settings.dify_console_base_url
        ):
            try:
                doc = self.console._call(row["workspace_id"], "/console/api/apps/" + row["app_id"])
                if isinstance(doc, dict):
                    model = str((doc.get("model_config") or {}).get("model", {}).get("name") or "") or model
            except Exception:  # noqa: BLE001 - 读模型名失败只降级展示
                pass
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
            "engine": engine,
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
            return DifyRunStore(self.settings.database_file).has_succeeded_for_tenant(tenant_id)
        except Exception:  # noqa: BLE001 - fail-closed：查不出来按未接入显示
            return False

    # ── 知识库授权 ────────────────────────────────────────────────────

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

    def publish(self, caller, app_id: str, revision: int, expected_draft=None):
        with self.lock:
            row = self.authorize_app(caller, app_id)
            if self.is_remote_app(row):
                return remote_app_management.remote_publish(self, caller, row, revision, expected_draft)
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
            from aiops_diagnostics.execution.node_capabilities import require_compatible

            require_compatible(self.settings.database_file, t, json.loads(Path(t.manifest_file).read_text()))
            binding = config.app_binding(self.settings, app_id)
            outcome = node_publication.publish(
                self.context.agent_manager,
                admin_context(row["tenant_id"]),
                binding,
                source,
                t,
                operator_preview={"pre_prompt": mc["pre_prompt"], "tools": mc["agent_mode"]["tools"]},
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

    def change_version(self, caller, app_id: str, revision: int, version=None):
        with self.lock:
            row = self.authorize_app(caller, app_id)
            if self.is_remote_app(row):
                return remote_app_management.remote_change_version(self, caller, row, revision, version)
            current = self.route_for(row["tenant_id"], row["entry"])
            if not current or current.app_id != app_id or current.revision != revision:
                raise SetupConflict("SETUP_ROUTE_CHANGED")
            if version is None:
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
                action = "retracted"
                version_no = current.agent_version_no
            else:
                snapshot = self.context.agent_manager.store.version(
                    current.agent_id, current.tenant_id, version
                ).snapshot
                if snapshot.get("app_id") != app_id or snapshot.get("workspace_id") != row["workspace_id"]:
                    raise auth.SetupRefused("SETUP_VERSION_MISMATCH")
                if current.entry == "consumer":
                    frozen = snapshot.get("consumer_service")
                    content = frozen.get("content") if isinstance(frozen, dict) else None
                    if isinstance(content, dict) and content.get("environment") not in (
                        None,
                        current.environment,
                    ):
                        raise auth.SetupRefused("SETUP_VERSION_ENVIRONMENT_MISMATCH")
                outcome = SyncOutcome(
                    row["tenant_id"],
                    current.entry,
                    app_id,
                    row["agent_name"],
                    "synced",
                    version,
                    workflow_id=str(snapshot.get("workflow_id") or ""),
                    agent_id=current.agent_id,
                )
                if current.entry == "operator":
                    execution_manifest.from_text(snapshot["node_manifest"])
                    binding = config.app_binding(self.settings, app_id)
                    t = node_publication.managed_target(
                        self.settings, row["profile_id"], app_id, row["tenant_id"]
                    )
                    from aiops_diagnostics.execution.node_capabilities import require_compatible

                    require_compatible(self.settings.database_file, t, json.loads(snapshot["node_manifest"]))
                    node_publication.advance(
                        self.context, outcome, binding, t, revision, register_source=True
                    )
                else:
                    frozen_cs = snapshot.get("consumer_service")
                    is_native_snap = snapshot.get("engine") == ENGINE_NATIVE or (
                        isinstance(frozen_cs, dict) and frozen_cs.get("engine") == ENGINE_NATIVE
                    )
                    if is_native_snap:
                        chat_execution.validate_consumer_snapshot(
                            snapshot,
                            app_id=app_id,
                            workflow_id="",
                            tenant_id=current.tenant_id,
                            environment=current.environment,
                            engine=ENGINE_NATIVE,
                        )
                        try:
                            self.routes.publish(
                                environment=current.environment,
                                tenant_id=current.tenant_id,
                                entry="consumer",
                                scenario=current.scenario,
                                engine=ENGINE_NATIVE,
                                agent_id=current.agent_id,
                                agent_version_no=version,
                                app_id=app_id,
                                workflow_id="",
                                workflow_key_ref="",
                                expected_revision=revision,
                                updated_by=caller.user_id,
                                source_agent_name=row["agent_name"],
                            )
                        except RouteBindingError as exc:
                            raise SetupConflict(exc.code) from exc
                    else:
                        from aiops_diagnostics.publication.route_advancement import advance_route_binding

                        advance_route_binding(
                            self.context,
                            outcome,
                            DifyAppBinding(row["tenant_id"], "consumer", app_id, row["agent_name"]),
                            initiator=(caller.user_id, "", ""),
                            expected_revision=revision,
                        )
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
                "engine": retired.engine,
                "revision": retired.revision,
                "state": retired.state,
                "version_no": version_no,
            }


draft_fingerprint = remote_app_management.draft_fingerprint
