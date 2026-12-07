"""发布后的正式路由指针推进原语，供网关控制台、自助开通与环境正式发布共用，避免反向依赖 gateway_api。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import status

from aiops_diagnostics.execution import chat_execution
from aiops_diagnostics.gateway.errors import StandardAPIError


def _declared_in_file(settings: Any, environment: str, tenant_id: str, entry: str, scenario: str) -> bool:
    """这条 key 是不是仍由**文件登记**声明。

    启动期查过一次冲突，但那之后文件可能被重新配上；而发布是唯一会把冲突**写进去**
    的动作，所以它也要查一次 —— 写进去之后再发现，故障是整表加载失败，波及所有租户。
    """
    try:
        bindings = chat_execution.load_bindings(
            str(getattr(settings, "chat_execution_bindings_file", "") or "")
        )
    except chat_execution.ChatBindingError as exc:
        raise StandardAPIError(503, "EXEC_CONFIG_UNAVAILABLE", "bindings unavailable") from exc
    key = f"{scenario}:{environment}:{tenant_id}"
    return any(item.key == key for item in bindings)


def _key_ref_for(key_dir: str, app_id: str) -> str:
    """这个 app 的 Service API 凭据路径，且**必须可读**。

    发布只推路径、不读密钥；但一条指向不存在文件的路径等于"发布了也跑不起来"。
    """
    from aiops_diagnostics.dify import load_workflow_key

    if not key_dir:
        return ""
    path = chat_execution.key_file_for_app(key_dir, app_id)
    try:
        load_workflow_key(path)
    except ValueError as exc:
        raise StandardAPIError(
            status.HTTP_409_CONFLICT,
            "DIFY_KEY_MISSING",
            "the app service key is not provisioned on this server",
        ) from exc
    return path


def advance_route_binding(
    context: Any,
    outcome: Any,
    binding: Any,
    *,
    initiator: tuple[str, str, str],
    expected_revision: int | None = None,
    engine: str | None = None,
) -> None:
    """校验原生版本的冻结规范，然后以初始 revision 原子推进正式指针。"""
    if engine is not None and engine != chat_execution.ENGINE_NATIVE:
        raise StandardAPIError(409, "ROUTE_ENGINE_RETIRED", "only native routes may be published")
    database = str(getattr(context.settings, "chat_route_bindings_file", "") or "")
    environment = str(getattr(context.settings, "execution_environment", "") or "")
    if not database or not environment:
        return
    workflow_id = str(getattr(outcome, "workflow_id", "") or "")
    version_no = outcome.version_no
    if not isinstance(version_no, int):
        raise StandardAPIError(
            status.HTTP_409_CONFLICT,
            "DIFY_ROUTE_NOT_ADVANCED",
            "the published version has no workflow identity to bind",
        )

    from aiops_diagnostics.consumer.consumer_publication import route_scenario
    from aiops_diagnostics.execution.chat_route_bindings import (
        ChatRouteBindingStore,
        RouteBindingError,
    )

    entry = str(getattr(binding, "business_entry", "") or "consumer")
    scenario = getattr(outcome, "route_scenario", "") or (
        chat_execution.SCENARIO_OPERATOR_DIAGNOSIS
        if entry == "operator"
        else route_scenario(context.settings, binding)
    )
    if _declared_in_file(context.settings, environment, binding.tenant_id, entry, scenario):
        raise StandardAPIError(
            status.HTTP_409_CONFLICT,
            "CHAT_ROUTE_BINDING_COLLIDES_WITH_FILE",
            "this route is still declared in the bindings file",
        )
    from aiops_diagnostics.publication.agent_lifecycle import AgentError, AgentStore
    from aiops_diagnostics.publication.agent_spec import AgentSpecError, extract_from_snapshot

    agent_store = (
        context.agent_manager.store if getattr(context, "agent_manager", None) else AgentStore(Path(database))
    )
    try:
        snapshot = agent_store.version(outcome.agent_id, binding.tenant_id, version_no).snapshot
        spec = extract_from_snapshot(snapshot)
    except AgentError as exc:
        raise StandardAPIError(
            409, "CONSUMER_VERSION_UNAVAILABLE", "selected version is unavailable"
        ) from exc
    except AgentSpecError as exc:
        raise StandardAPIError(409, "NATIVE_AGENT_SPEC_INVALID", "invalid agent_spec") from exc
    if scenario == chat_execution.SCENARIO_CONSUMER_SERVICE and isinstance(snapshot, dict):
        frozen = snapshot.get("consumer_service")
        if isinstance(frozen, dict):
            from aiops_diagnostics.common.platform_constants import MIN_SERVICEABLE_CALLBACK_VERSION

            callback_version = frozen.get("callback_version", 1) if isinstance(frozen, dict) else 1
            if type(callback_version) is not int or callback_version < MIN_SERVICEABLE_CALLBACK_VERSION:
                raise StandardAPIError(
                    status.HTTP_409_CONFLICT,
                    "CONSUMER_VERSION_UPGRADE_REQUIRED",
                    f"consumer callback_version < {MIN_SERVICEABLE_CALLBACK_VERSION} is retired; "
                    "upgrade and publish a v6 workflow instead",
                )
            if callback_version != MIN_SERVICEABLE_CALLBACK_VERSION:
                raise StandardAPIError(
                    status.HTTP_409_CONFLICT,
                    "CONSUMER_VERSION_UNSUPPORTED",
                    f"consumer callback_version == {callback_version} is unsupported; "
                    f"only v{MIN_SERVICEABLE_CALLBACK_VERSION} is supported",
                )
            content = frozen.get("content") if isinstance(frozen, dict) else None
            if isinstance(content, dict) and content.get("environment") not in (None, environment):
                raise StandardAPIError(
                    status.HTTP_409_CONFLICT,
                    "CONSUMER_VERSION_ENVIRONMENT_MISMATCH",
                    "selected version belongs to another execution environment",
                )

    expected_scenario = (
        chat_execution.SCENARIO_CONSUMER_SERVICE
        if entry == "consumer"
        else chat_execution.SCENARIO_OPERATOR_DIAGNOSIS
    )
    if spec is None or spec.entry != entry or scenario != expected_scenario:
        raise StandardAPIError(
            409, "NATIVE_AGENT_SPEC_MISSING", "selected version has no matching agent_spec"
        )

    store = ChatRouteBindingStore(Path(database).expanduser().absolute())
    existing = store.get(environment, binding.tenant_id, entry, scenario)
    if (
        outcome.action == "unchanged"
        and existing is not None
        and existing.agent_id == outcome.agent_id
        and existing.agent_version_no == version_no
        and existing.engine == chat_execution.ENGINE_NATIVE
    ):
        if expected_revision is not None and existing.revision != expected_revision:
            raise StandardAPIError(409, "ROUTE_BINDING_CONFLICT", "route binding moved")
        if existing.active:
            return
        raise StandardAPIError(
            status.HTTP_409_CONFLICT,
            "ROUTE_BINDING_RETRACTED",
            "该版本已撤回；要重新上线请用「恢复历史版本」",
        )
    if (
        outcome.action != "restored"
        and existing is not None
        and not existing.active
        and existing.agent_id == outcome.agent_id
        and existing.app_id == binding.app_id
        and isinstance(snapshot, dict)
        and getattr(context, "agent_manager", None)
    ):
        from aiops_diagnostics.publication.agent_lifecycle import AgentError

        try:
            retracted_snap = context.agent_manager.store.version(
                existing.agent_id, binding.tenant_id, existing.agent_version_no
            ).snapshot
        except AgentError:
            retracted_snap = None
        if (
            isinstance(retracted_snap, dict)
            and (
                snapshot.get("workflow") is not None
                or snapshot.get("agent_spec") == retracted_snap.get("agent_spec")
            )
            and snapshot.get("workflow") == retracted_snap.get("workflow")
            and snapshot.get("consumer_service") == retracted_snap.get("consumer_service")
        ):
            if expected_revision is not None and existing.revision != expected_revision:
                raise StandardAPIError(409, "ROUTE_BINDING_CONFLICT", "route binding moved")
            raise StandardAPIError(
                status.HTTP_409_CONFLICT,
                "ROUTE_BINDING_RETRACTED",
                "该版本已撤回；要重新上线请用「恢复历史版本」",
            )
    if expected_revision is None:
        raise StandardAPIError(503, "ROUTE_BINDING_UNAVAILABLE", "initial route revision unavailable")
    try:
        write = store.restore if outcome.action == "restored" else store.publish
        write(
            environment=environment,
            tenant_id=binding.tenant_id,
            entry=entry,
            scenario=scenario,
            engine=chat_execution.ENGINE_NATIVE,
            agent_id=outcome.agent_id,
            agent_version_no=version_no,
            app_id=binding.app_id,
            workflow_id=workflow_id,
            expected_revision=expected_revision,
            updated_by=initiator[0] or initiator[1] or "",
        )
    except RouteBindingError as exc:
        raise StandardAPIError(status.HTTP_409_CONFLICT, exc.code, "route binding was not advanced") from exc
