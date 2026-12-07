"""只选择原生聊天绑定；保留历史执行记录的身份、撤回与回读守卫。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from aiops_diagnostics.common.platform_constants import MIN_SERVICEABLE_CALLBACK_VERSION
from aiops_diagnostics.common.private_files import PrivatePathError, validate_private_file
from aiops_diagnostics.data.order_status import KNOWN_STATUS_CODES, StatusRole, role_of
from aiops_diagnostics.dify import key_file_for_app as key_file_for_app
from aiops_diagnostics.execution.agent_runs import (
    SUCCEEDED,
    AgentRun,
    AgentRunConfig,
    AgentRunConfigError,
    AgentRunDispatchError,
    SnailDispatcher,
)
from aiops_diagnostics.identity.scope_context import ScopeContext
from aiops_diagnostics.operator import operator_tools

GatewaySettingsLike = Any

#: QA 的 ``internal_run_id`` 前缀。它**只是**给人看的标签；
#: 「哪条 run 承载哪个 QA」由 `agent_runs.qa_id` 这一列决定，不从字符串反推。
CHAT_RUN_PREFIX = "consumer-order-chat-node:"

#: Dify 路线（APP-RUNTIME-02）的 QA 前缀。两条路线各有自己的前缀，因为它们的读取判据
#: 完全不同 —— 一个看 `agent_runs`，一个看 `chat_dify_runs`。
DIFY_RUN_PREFIX = "consumer-order-chat-dify:"

#: 中心原生运行器（ADR-0385，``engine="native"``）的 QA 前缀，复用 ``agent_runs`` 账本。
NATIVE_RUN_PREFIX = "native-agent:"

#: 绑定表的 schema。不匹配就拒绝整份文件，不做兼容读取。
BINDINGS_SCHEMA = "aiops-chat-execution/1"

#: 本片唯一实现的场景。别的取值在**加载时**拒绝，而不是静默当成本场景：
#: 一份写错场景名的绑定若被当成本场景，就是「配了一个不生效的开关」。
SCENARIO_OWN_ORDER_STATUS = "consumer_own_order_status"
SCENARIO_CONSUMER_SERVICE = "consumer_service"
SCENARIO_OPERATOR_DIAGNOSIS = "operator_order_diagnosis"
#: 管家受控工具名。**唯一来源是 `operator_tools.json`** —— 这里只是把它取出来，
#: 不再是一份平行的常量表（那曾是「加一个工具要改五处」里的其中两处）。
OPERATOR_TOOL_NAMES = operator_tools.names()

#: 唯一允许的入口。operator/代查不走这条路线（它们的授权判据完全不同）。
ENTRY_CONSUMER = "consumer"

#: 快照必须**恰好**是这五个字段：多一个字段意味着有人往里塞了别的来源。
SNAPSHOT_FIELDS = frozenset({"order_no", "status_code", "status_role", "observed_at", "source"})

#: 绑定文件的上限。它是运维手写的登记表，不是数据集。
MAX_BINDINGS_BYTES = 262144

#: 保留旧引擎名以识别历史记录。ADR-0410 只允许原生绑定承接聊天。
ENGINE_NODE = "node"
ENGINE_DIFY = "dify"
ENGINE_NATIVE = "native"
ENGINES = (ENGINE_NATIVE,)


class ChatBindingError(ValueError):
    """绑定表缺失、不可读、权限不对或不自洽。调用方把它变成**启动失败**。"""


class ChatRunUnavailable(RuntimeError):
    """本场景不能走节点，或节点的结果此刻不能交付。

    ``code`` 是回给调用方的稳定错误码，``http_status`` 是它在 HTTP 面的形状。
    与 `AgentRunDispatchError` 的区别：后者是「平台那一跳失败」，这个是「这一条请求
    不该/不能交给节点」或「这条结果不能再交出去」。两者在聊天入口都**落到失败终态**，
    不回落。
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int = 503,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class ChatBinding:
    """一条可信服务端登记：指定（环境，租户，入口，场景）使用的原生规范。

    只由服务端配置决定。客户端、模型、请求体都不能影响其中任何一项 ——
    它们连「有没有这条绑定」都看不见。
    """

    environment: str
    tenant_id: str
    entry: str
    scenario: str
    #: 节点引擎用；Dify 登记留空。
    config_file: str = ""
    manifest_file: str = ""
    #: 正式流量只使用 native。
    engine: str = ENGINE_NATIVE
    #: 仅 `dify` 使用：已发布 Workflow 的固定身份与它的服务 API 凭据文件。
    #: 两者成对出现，缺一即整份绑定表校验失败 —— 半配就是「配了一半就开门」。
    workflow_id: str = ""
    workflow_key_file: str = ""
    #: **只有管理行**（`chat_route_bindings`）才有：它由哪一版 AgentVersion 发布而来。
    #: 文件行恒为 0。回读守卫拿它核"这条绑定仍指向签发时那一版"。
    agent_version_no: int = 0
    agent_id: str = ""
    app_id: str = ""
    route_revision: int = 0
    trial_app_id: str = ""
    manifest_text: str = ""
    content_file: str = ""
    content_snapshot: dict | None = None
    knowledge_base_ids: tuple[str, ...] = ()
    live_order_status: bool = False
    live_billing_record: bool = False
    photo_enabled: bool = False
    callback_version: int = MIN_SERVICEABLE_CALLBACK_VERSION
    #: 仅 ``engine == "native"`` 使用：冻结的双端统一声明式 ``AgentSpec`` 字典（ADR-0385）。
    agent_spec: dict[str, Any] | None = None

    @property
    def key(self) -> str:
        """写进 run 记录的那把钥匙。回读与回调都按它找回**签发时那一条**绑定。"""
        if self.trial_app_id:
            return "operator-trial:" + self.trial_app_id
        return f"{self.scenario}:{self.environment}:{self.tenant_id}"


# --------------------------------------------------------------------------
# 绑定表：按租户登记，启动时整表校验
# --------------------------------------------------------------------------


def load_bindings(path: str | Path | None) -> tuple[ChatBinding, ...]:
    """读整张绑定表并**逐条**校验。任何一条不合格 ⇒ 整份拒绝（不降级、不跳过）。"""
    if not path:
        return ()
    declared = Path(str(path)).expanduser().absolute()
    try:
        validate_private_file(declared)
        if declared.stat().st_size > MAX_BINDINGS_BYTES:
            raise ChatBindingError("chat execution bindings are too large")
        raw = json.loads(declared.read_text(encoding="utf-8"))
    except (OSError, ValueError, PrivatePathError) as exc:
        raise ChatBindingError("chat execution bindings are unavailable") from exc
    if not isinstance(raw, dict) or raw.get("schema") != BINDINGS_SCHEMA:
        raise ChatBindingError("unsupported chat execution bindings schema")
    rows = raw.get("bindings")
    if not isinstance(rows, list) or not rows:
        raise ChatBindingError("chat execution bindings declare no entries")
    bindings: list[ChatBinding] = []
    seen: set[str] = set()
    for row in rows:
        binding = _parse_binding(row)
        if binding.key in seen:
            # 同一（环境，租户，入口，场景）出现两次，就是"这个场景该走哪个引擎"没有唯一答案。
            # 用文件顺序或"后写的赢"来裁决等于让配置的顺序承载语义 —— 拒绝。
            raise ChatBindingError("duplicate chat execution binding")
        seen.add(binding.key)
        _validate_binding(binding)
        bindings.append(binding)
    return tuple(bindings)


def _parse_binding(row: object) -> ChatBinding:
    if not isinstance(row, dict):
        raise ChatBindingError("chat execution binding is not an object")
    if row.get("engine") != ENGINE_NATIVE:
        raise ChatBindingError("ROUTE_ENGINE_RETIRED: only native bindings are executable")
    required = ("environment", "tenant_id", "entry", "scenario")
    values: dict[str, str] = {}
    for field in required:
        value = row.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ChatBindingError(f"chat execution binding {field} is missing")
        values[field] = value.strip()
    if row.get("config_file") or row.get("manifest_file") or row.get("workflow_key_file"):
        raise ChatBindingError("native chat execution binding must not declare node or dify key files")
    if row.get("active") is False:
        # 停用一条绑定就是把它从这里拿掉；留一条 active:false 会让人以为它还在生效。
        raise ChatBindingError("inactive chat execution bindings must be removed")
    from aiops_diagnostics.publication.agent_spec import AgentSpec, AgentSpecError

    if values["entry"] not in {ENTRY_CONSUMER, "operator"}:
        raise ChatBindingError("native chat execution binding entry must be consumer or operator")
    if values["scenario"] not in {
        SCENARIO_CONSUMER_SERVICE,
        SCENARIO_OPERATOR_DIAGNOSIS,
    }:
        raise ChatBindingError("unsupported chat execution binding scenario")
    try:
        spec = AgentSpec.from_dict(row.get("agent_spec"))
    except AgentSpecError as exc:
        raise ChatBindingError(f"native chat execution binding agent_spec is invalid: {exc}") from exc
    if spec.entry != values["entry"]:
        raise ChatBindingError("native agent_spec entry differs from binding entry")
    return ChatBinding(
        engine=ENGINE_NATIVE,
        agent_id=str(row.get("agent_id") or ""),
        app_id=str(row.get("app_id") or ""),
        agent_version_no=int(row.get("agent_version_no") or 0),
        knowledge_base_ids=spec.knowledge_base_ids,
        live_order_status=spec.live_order_status,
        live_billing_record=spec.live_billing_record,
        content_snapshot=spec.content_snapshot,
        agent_spec=spec.to_dict(),
        **values,
    )


def _validate_binding(binding: ChatBinding) -> None:
    if binding.engine != ENGINE_NATIVE:
        raise ChatBindingError("ROUTE_ENGINE_RETIRED: only native bindings are executable")
    _validate_native_binding(binding)


def _validate_native_binding(binding: ChatBinding) -> None:
    """原生引擎登记：仅校验冻结 ``AgentSpec`` 结构与入口一致性，不要求节点配置或 Dify 密钥文件。"""
    from aiops_diagnostics.publication.agent_spec import AgentSpec, AgentSpecError

    try:
        spec = AgentSpec.from_dict(binding.agent_spec)
    except AgentSpecError as exc:
        raise ChatBindingError(f"native chat execution binding agent_spec is invalid: {exc}") from exc
    if spec.entry != binding.entry:
        raise ChatBindingError("native agent_spec entry differs from binding entry")
    expected_scenario = (
        SCENARIO_OPERATOR_DIAGNOSIS if binding.entry == "operator" else SCENARIO_CONSUMER_SERVICE
    )
    if binding.scenario != expected_scenario:
        raise ChatBindingError(f"native {binding.entry} binding only supports {expected_scenario} scenario")


def validate_consumer_snapshot(
    snapshot: Any,
    *,
    app_id: str,
    workflow_id: str,
    tenant_id: str,
    environment: str,
) -> dict[str, Any]:
    """校验消费者发布快照的冻结内容是否完整且归属当前执行环境。"""
    if not isinstance(snapshot, dict):
        raise ChatBindingError("consumer publication has no frozen content")
    frozen = snapshot.get("consumer_service")
    if (
        snapshot.get("app_id") != app_id
        or snapshot.get("workflow_id") != workflow_id
        or not isinstance(frozen, dict)
        or not isinstance(frozen.get("content"), dict)
        or not isinstance(frozen.get("knowledge_base_ids"), list)
        or any(
            not isinstance(k, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", k)
            for k in frozen.get("knowledge_base_ids", [])
        )
        or frozen["content"].get("tenant_id") != tenant_id
        or frozen["content"].get("environment") != environment
        or frozen["content"].get("state") != "published"
        or type(frozen.get("live_order_status")) is not bool
        or type(frozen.get("live_billing_record")) is not bool
        or type(frozen.get("callback_version")) is not int
        or frozen.get("callback_version") != MIN_SERVICEABLE_CALLBACK_VERSION
        or type(frozen.get("photo_enabled", False)) is not bool
    ):
        raise ChatBindingError("consumer publication has no frozen content")
    return frozen


def _bindings_from_store(path: str | Path, key_dir: str = "") -> tuple[ChatBinding, ...]:
    """把管理表里 `active` 的行读成绑定。`retracted` 的**不出现**在这里。

    这一点是撤回语义的全部：撤回之后这条 key 查不到活动绑定，聊天入口因此不派发；
    但它仍然在表里留着 `retracted` 那一行，回答得了"这一版被撤回了"，而删行会让
    请求掉回直读。
    """
    from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore

    store = ChatRouteBindingStore(Path(str(path)).expanduser().absolute())
    bindings: list[ChatBinding] = []
    for row in store.all():
        if not row.active:
            continue
        binding = ChatBinding(
            environment=row.environment,
            tenant_id=row.tenant_id,
            entry=row.entry,
            scenario=row.scenario,
            config_file="",
            manifest_file="",
            engine=row.engine,
            workflow_id=row.workflow_id,
            workflow_key_file="",
            agent_version_no=row.agent_version_no,
            agent_id=row.agent_id,
            app_id=row.app_id,
            route_revision=row.revision,
        )
        if row.engine != ENGINE_NATIVE:
            # 保留历史遗留引擎的活动记录为不可执行条目：不阻断共享网关启动或其他原生租户，
            # 仅在精确命中该 (environment, tenant_id, entry, scenario) 时由 select_binding 拒绝（409）。
            bindings.append(binding)
            continue
        from dataclasses import replace

        from aiops_diagnostics.publication.agent_lifecycle import AgentError, AgentStore
        from aiops_diagnostics.publication.agent_spec import (
            AgentSpecError,
            extract_from_snapshot,
        )

        try:
            snapshot = (
                AgentStore(store.path).version(row.agent_id, row.tenant_id, row.agent_version_no).snapshot
            )
        except AgentError as exc:
            raise ChatBindingError("native publication version is unavailable") from exc
        try:
            spec = extract_from_snapshot(snapshot)
        except AgentSpecError as exc:
            raise ChatBindingError(f"native publication agent_spec is invalid: {exc}") from exc
        if spec is None:
            raise ChatBindingError("native publication has no agent_spec")
        frozen = snapshot.get("consumer_service") if isinstance(snapshot, dict) else None
        content_snapshot = spec.content_snapshot
        photo_enabled = False
        callback_version = MIN_SERVICEABLE_CALLBACK_VERSION
        if isinstance(frozen, dict):
            if isinstance(frozen.get("content"), dict):
                content_snapshot = frozen["content"]
                if (
                    content_snapshot.get("tenant_id") != row.tenant_id
                    or content_snapshot.get("environment") != row.environment
                    or content_snapshot.get("state") != "published"
                ):
                    raise ChatBindingError("native consumer content scope mismatch")
            if type(frozen.get("callback_version")) is int:
                callback_version = frozen["callback_version"]
        binding = replace(
            binding,
            workflow_key_file="",
            agent_spec=spec.to_dict(),
            knowledge_base_ids=spec.knowledge_base_ids,
            live_order_status=spec.live_order_status,
            live_billing_record=spec.live_billing_record,
            content_snapshot=content_snapshot,
            photo_enabled=photo_enabled,
            callback_version=callback_version,
        )
        _validate_binding(binding)
        bindings.append(binding)
    return tuple(bindings)


def binding_for_version(path: str | Path, row, version_no: int, key_dir: str = "") -> ChatBinding:
    """按签发时的不可变版本重建原生规范，不用当前版本替代旧运行的证据。"""

    from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore
    from aiops_diagnostics.publication.agent_lifecycle import AgentStore

    if row.engine != ENGINE_NATIVE:
        raise ChatBindingError("ROUTE_ENGINE_RETIRED: only native bindings are executable")
    store_path = Path(str(path)).expanduser().absolute()
    snapshot = (
        AgentStore(ChatRouteBindingStore(store_path).path)
        .version(row.agent_id, row.tenant_id, version_no)
        .snapshot
    )
    from aiops_diagnostics.publication.agent_spec import AgentSpecError, extract_from_snapshot

    try:
        spec = extract_from_snapshot(snapshot)
    except AgentSpecError as exc:
        raise ChatBindingError("pinned native publication version is invalid") from exc
    if spec is None or (snapshot.get("app_id") and snapshot.get("app_id") != row.app_id):
        raise ChatBindingError("pinned publication version is unavailable")
    frozen = snapshot.get("consumer_service") if isinstance(snapshot, dict) else None
    content_snapshot = spec.content_snapshot
    photo_enabled = False
    callback_version = MIN_SERVICEABLE_CALLBACK_VERSION
    if isinstance(frozen, dict):
        if isinstance(frozen.get("content"), dict):
            content_snapshot = frozen["content"]
        if type(frozen.get("callback_version")) is int:
            callback_version = frozen["callback_version"]
    binding = ChatBinding(
        environment=row.environment,
        tenant_id=row.tenant_id,
        entry=row.entry,
        scenario=row.scenario,
        engine=ENGINE_NATIVE,
        workflow_id=str(snapshot.get("workflow_id") or ""),
        workflow_key_file="",
        agent_version_no=version_no,
        agent_id=row.agent_id,
        app_id=row.app_id,
        route_revision=row.revision,
        callback_version=callback_version,
        photo_enabled=photo_enabled,
        content_snapshot=content_snapshot,
        knowledge_base_ids=spec.knowledge_base_ids,
        live_order_status=spec.live_order_status,
        live_billing_record=spec.live_billing_record,
        agent_spec=spec.to_dict(),
    )
    _validate_binding(binding)
    return binding


def _bindings(settings: GatewaySettingsLike) -> tuple[ChatBinding, ...]:
    """此刻生效的绑定 = 文件登记 + 管理表，**但同一个 key 不许同时出现在两边**。

    管理表（`chat_route_bindings`）是发布/撤回推进的正式指针；文件登记保留给节点
    路线与既有 Dify 部署（兼容是硬要求）。两边都声明同一个 key 时**不裁决优先级**：
    那会让"这次到底谁在跑"从一个事实变成一个猜测。
    """
    raw = str(getattr(settings, "chat_execution_bindings_file", "") or "")
    from_file = load_bindings(raw) if raw else ()
    database = str(getattr(settings, "chat_route_bindings_file", "") or "")
    key_dir = str(getattr(settings, "chat_dify_key_dir", "") or "")
    from_store = _bindings_from_store(database, key_dir) if database else ()
    if from_file and from_store:
        overlap = {item.key for item in from_file} & {item.key for item in from_store}
        if overlap:
            raise ChatBindingError("a chat route binding is declared in both places")
    return tuple(from_file) + tuple(from_store)


def assert_no_binding_collision(settings: GatewaySettingsLike) -> None:
    """启动期判据：同一个 key 不许同时被文件与管理表声明。违反 ⇒ 启动失败。

    只比 `active` 行：一条已撤回的管理行不参与路由，与文件行并存不冲突 —— 那正是
    "撤回之后改回手填登记"的迁移路径。
    """
    raw = str(getattr(settings, "chat_execution_bindings_file", "") or "")
    database = str(getattr(settings, "chat_route_bindings_file", "") or "")
    if not raw or not database:
        return
    from_file = {item.key for item in load_bindings(raw)}
    from_store = {item.key for item in _bindings_from_store(database)}
    if from_file & from_store:
        raise ChatBindingError("a chat route binding is declared in both places")


def select_binding(
    settings: GatewaySettingsLike,
    caller: ScopeContext,
    *,
    scenario: str = SCENARIO_OWN_ORDER_STATUS,
    entry: str = ENTRY_CONSUMER,
) -> ChatBinding | None:
    """这一条请求该用哪条绑定。**没有登记就是没有绑定**，不猜、不从别的开关推导。

    绑定表读不出来是**拒绝**而不是"当作没配"：后者会让一条本该走节点的请求悄悄
    回落到直读 —— 用户拿到的仍是答案，只是它不是这次派发的结果。
    """
    environment = str(getattr(settings, "execution_environment", "") or "")
    tenant_id = caller.effective_tenant_id
    try:
        bindings = _bindings(settings)
    except ChatBindingError as exc:
        raise ChatRunUnavailable("EXEC_CONFIG_UNAVAILABLE", "agent run unavailable", retryable=True) from exc
    for binding in bindings:
        if (
            binding.environment == environment
            and binding.tenant_id == tenant_id
            and binding.entry == entry
            and binding.scenario == scenario
        ):
            if binding.engine != ENGINE_NATIVE:
                raise ChatRunUnavailable(
                    "ROUTE_ENGINE_RETIRED", "this route engine is retired", http_status=409
                )
            return binding
    # 没有**活动**绑定，但这条路由可能**被撤回过**。这两种情况必须分开：
    #   * 从来没配过 ⇒ `None`，走原直读（兼容与隔离）；
    #   * 被撤回过 ⇒ **拒绝**，绝不回落直读。
    # 撤回的目的是"停止交付"，而直读会照样给出一个答案——那是最难发现的一种失败：
    # 用户拿到了结果，只是它来自另一条路径。
    if _retracted(settings, environment, tenant_id, scenario=scenario, entry=entry):
        raise ChatRunUnavailable("CHAT_ROUTE_RETRACTED", "this version has been retracted", http_status=410)
    return None


def _retracted(
    settings: GatewaySettingsLike,
    environment: str,
    tenant_id: str,
    *,
    scenario: str = SCENARIO_OWN_ORDER_STATUS,
    entry: str = ENTRY_CONSUMER,
) -> bool:
    """这条（环境，入口，场景）在管理表里是不是 `retracted`。"""
    database = str(getattr(settings, "chat_route_bindings_file", "") or "")
    if not database:
        return False
    from pathlib import Path

    from aiops_diagnostics.execution.chat_route_bindings import ChatRouteBindingStore

    try:
        row = ChatRouteBindingStore(Path(database).expanduser().absolute()).get(
            environment, tenant_id, entry, scenario
        )
    except Exception as exc:  # noqa: BLE001 - 管理状态不可知，不能回落业务读取。
        raise ChatRunUnavailable(
            "EXEC_CONFIG_UNAVAILABLE", "route state unavailable", retryable=True
        ) from exc
    return row is not None and not row.active


def binding_for_key(settings: GatewaySettingsLike, key: str | None) -> ChatBinding | None:
    """按 run 上冻结的那把钥匙找回**签发时**那一条绑定。

    找不到 ⇒ ``None``：那条 run 的绑定已经被拿掉（停用），结果不能再交付。
    这不是「回落到当前配置」—— 回落等于用另一份配置给旧结果背书。
    """
    if not key:
        return None
    if key.startswith("operator-trial:"):
        return trial_binding(settings, key.removeprefix("operator-trial:"))
    try:
        bindings = _bindings(settings)
    except ChatBindingError as exc:
        raise ChatRunUnavailable("EXEC_CONFIG_UNAVAILABLE", "agent run unavailable", retryable=True) from exc
    for binding in bindings:
        if binding.key == key:
            if binding.engine != ENGINE_NATIVE:
                raise ChatRunUnavailable(
                    "ROUTE_ENGINE_RETIRED", "this route engine is retired", http_status=409
                )
            return binding
    return None


def trial_binding(settings, app_id):
    from dataclasses import replace

    from aiops_diagnostics.dify import SelfServiceStore

    db_file = getattr(settings, "database_file", "")
    if not db_file or not Path(str(db_file)).exists():
        return None
    row = SelfServiceStore(db_file).app(app_id)
    if not row or row["entry"] != "operator" or row["environment"] != settings.execution_environment:
        return None
    try:
        for binding in _bindings(settings):
            if (
                binding.entry == "operator"
                and binding.scenario == "operator_order_diagnosis"
                and binding.environment == row["environment"]
                and binding.tenant_id == row["tenant_id"]
                and binding.app_id == app_id
            ):
                if binding.engine != ENGINE_NATIVE:
                    raise ChatRunUnavailable(
                        "ROUTE_ENGINE_RETIRED", "this route engine is retired", http_status=409
                    )
                return replace(binding, trial_app_id=app_id)
    except ChatBindingError as exc:
        raise ChatRunUnavailable("EXEC_CONFIG_UNAVAILABLE", "trial binding unavailable") from exc
    if not row["profile_id"] or not getattr(settings, "operator_profiles_file", ""):
        return None
    # 未发布的受管副本从本机已批准模板构造试用规范；不创建正式指针。
    from aiops_diagnostics.execution import execution_manifest
    from aiops_diagnostics.execution.operator_profiles import profiles
    from aiops_diagnostics.publication.agent_spec import compile_operator_to_spec

    target = profiles(settings)[row["profile_id"]]["target"]
    if target["environment"] != row["environment"] or target["entry"] != "operator":
        raise ChatRunUnavailable("OPERATOR_TRIAL_SCOPE_MISMATCH", "profile scope changed", http_status=409)
    template = execution_manifest.load(target["manifest_file"])
    if template is None:
        raise ChatRunUnavailable("EXEC_CONFIG_UNAVAILABLE", "missing operator trial template")
    spec = compile_operator_to_spec(
        "预览", template.tool_names, model=template.model_key, source_digest=template.identity
    )
    return ChatBinding(
        environment=row["environment"],
        tenant_id=row["tenant_id"],
        entry="operator",
        scenario=SCENARIO_OPERATOR_DIAGNOSIS,
        engine=ENGINE_NATIVE,
        agent_spec=spec.to_dict(),
        app_id=app_id,
        trial_app_id=app_id,
        route_revision=row["revision"],
    )


def callback_config(store: Any, run_id: str, settings: GatewaySettingsLike) -> AgentRunConfig | None:
    """这条 run 的回调（领取/完成）该用**哪份配置**。

    判据落在**这条 run 自己**身上，而不是「哪个键非空」：

    * run 上冻着绑定钥匙 ⇒ 它是聊天入口签发的 ⇒ 用**那条**绑定；
    * 否则用委派绑定。

    返回 ``None`` 表示「这条 run 对应的绑定当前没配置」—— 调用方按不可用处理，
    **不**悄悄换另一份配置去认证。
    """
    record = store.peek(run_id)
    if record is None:
        return None
    if getattr(record, "qa_id", None):
        binding = binding_for_key(settings, getattr(record, "chat_binding", None))
    else:
        binding = _delegation_binding(settings)
    if binding is None:
        return None
    if record.route_revision and record.route_revision != binding.route_revision:
        return None
    try:
        return AgentRunConfig.load(Path(binding.config_file))
    except AgentRunConfigError:
        return None


def _delegation_binding(settings: GatewaySettingsLike) -> ChatBinding:
    return ChatBinding(
        environment=str(getattr(settings, "execution_environment", "") or ""),
        tenant_id="",
        entry=ENTRY_CONSUMER,
        scenario=SCENARIO_OWN_ORDER_STATUS,
        config_file=str(getattr(settings, "agent_run_config_file", "") or ""),
        manifest_file=str(getattr(settings, "execution_manifest_file", "") or ""),
    )


# --------------------------------------------------------------------------
# 签发与派发（两个入口共用）
# --------------------------------------------------------------------------


def issue_for_store(
    *,
    store: Any,
    settings: GatewaySettingsLike,
    binding: ChatBinding,
    caller: ScopeContext,
    order_no: str,
    gateway_version: str,
    language: str | None = None,
) -> tuple[AgentRun, AgentRunConfig]:
    """签发一条**绑定在案**的 run，并返回本次使用的配置（派发需要它）。"""
    from aiops_diagnostics.execution import execution_manifest

    if binding.environment != str(getattr(settings, "execution_environment", "") or ""):
        raise ChatRunUnavailable("AGENT_RUN_ENVIRONMENT_MISMATCH", "agent run unavailable", retryable=True)
    try:
        config = AgentRunConfig.load(Path(binding.config_file))
    except AgentRunConfigError as exc:
        raise ChatRunUnavailable(
            "AGENT_RUN_CONFIG_UNAVAILABLE", "agent run unavailable", retryable=True
        ) from exc
    if config.environment != binding.environment:
        raise ChatRunUnavailable("AGENT_RUN_ENVIRONMENT_MISMATCH", "agent run unavailable", retryable=True)
    try:
        manifest = (
            execution_manifest.from_text(binding.manifest_text)
            if binding.manifest_text
            else execution_manifest.load(binding.manifest_file)
        )
    except execution_manifest.ExecutionManifestError as exc:
        raise ChatRunUnavailable("EXEC_CONFIG_UNAVAILABLE", "agent run unavailable", retryable=True) from exc
    if manifest is None:
        # 签发时也做非空防御：`AgentRunStore.complete` 对没有期望身份的记录会按旧协议
        # 直接转 succeeded，「节点只领了业务」于是变成成功。聊天路线不接受这份旧语义。
        raise ChatRunUnavailable("EXEC_CONFIG_UNAVAILABLE", "agent run unavailable", retryable=True)
    run = store.issue(
        scope=caller,
        order_no=order_no,
        config=config,
        gateway_version=gateway_version,
        expected_agent_version=manifest.identity,
        chat_binding=binding.key,
        execution_manifest=binding.manifest_text or None,
        route_revision=binding.route_revision,
        language=language,
    )
    return run, config


def dispatch_run(*, store: Any, config: AgentRunConfig, run: AgentRun, dispatcher: Any = None) -> None:
    """派发一次。失败把记录钉成 failed 并抛 `ChatRunUnavailable`。"""
    try:
        (dispatcher or SnailDispatcher()).dispatch(config, run.run_id)
    except AgentRunDispatchError as exc:
        store.fail(run.run_id, "platform_unavailable")
        raise ChatRunUnavailable("AGENT_RUN_UNAVAILABLE", "agent run unavailable") from exc


def settled_run(*, store: Any, run_id: str) -> AgentRun:
    """等一条已经派发的 run 落定，并断言它真的成功了。

    「平台回了话」不等于「节点跑完了」—— 这是 M3 那一片的核心教训，这里沿用同一判据。
    """
    try:
        settled = store.get(run_id)
    except (ValueError, TypeError) as exc:
        raise ChatRunUnavailable("AGENT_RUN_NO_RESULT", "agent run produced no result") from exc
    if settled is None:
        raise ChatRunUnavailable("AGENT_RUN_UNAVAILABLE", "agent run unavailable", retryable=True)
    if settled.state != SUCCEEDED:
        raise ChatRunUnavailable("AGENT_RUN_NO_RESULT", "agent run produced no result")
    return settled


# --------------------------------------------------------------------------
# 最终放行：**一份**判据，三个调用方
# --------------------------------------------------------------------------


def final_release(
    *,
    store: Any,
    settings: GatewaySettingsLike,
    caller: ScopeContext,
    run_id: str,
) -> AgentRun:
    """交出去之前的最后一道判定。委派入口、聊天 worker、聊天回读**共用这一份**。

    顺序是刻意的（R2-1）：**先**完成可能阻塞的外部授权，**再**读记录做本地判定 ——
    所以这里不碰授权，只做本地判定，调用方必须已经授权完（并在这之后调用）。

    绑定在这一刻**重新解析**（`callback_config` 按 run 上冻着的钥匙找回签发时那一条）：
    节点被停用、配置被换掉、绑定被拿掉，都在这里变成拒绝，而不是拿签发时那一份
    内存里的对象继续背书。

    判据（一条都不能少，少一条就是给某种失效开了后门）：

    * 记录仍是 ``succeeded``、未过期、且属于**这个**调用者；
    * 记录里的执行位置与**此刻**的配置逐项相等（环境/app/agent/预期节点）；
    * 实际领取的节点就是预期节点，且此刻**仍然有效**；
    * 清单期望的身份**已核对一致**（``matched``），不是"签发时说好了要一致"；
    * 快照自洽：五字段齐全、状态码与角色相符、观察时间落在领取与完成之间。

    失败时把记录钉成 ``failed``（``refuse``）：这一笔授权不会再被交出去。

    读取顺序是**三次**，不是两次（Codex 复核必修 1）：``get`` → 读绑定/配置 → **再 ``get``**。
    少了最后一次，配置读取期间发生的撤销/到期会被漏掉 —— 复核实测 GET 仍 ``200`` + 正文，
    而库里已经是 ``revoked`` / ``expired``。``get`` 本身就是读事务并且顺手收敛过期，
    所以这里不加锁、不加分布式协议，只是**不要把早先读到的那一份当最终依据**。
    """
    seen = store.get(run_id)  # 第一次：确认它曾经是 succeeded（否则连读配置都不必）
    if seen is None or seen.state != SUCCEEDED:
        raise ChatRunUnavailable("AGENT_RUN_NO_RESULT", "agent run produced no result", http_status=404)
    try:
        config = callback_config(store, run_id, settings)
    except ChatBindingError as exc:
        raise ChatRunUnavailable(
            "AGENT_RUN_CONFIG_UNAVAILABLE", "agent run unavailable", retryable=True
        ) from exc
    if config is None:
        store.refuse(run_id, "binding_unavailable")
        raise ChatRunUnavailable("AGENT_RUN_CONFIG_UNAVAILABLE", "agent run unavailable", retryable=True)
    # 第二次：配置读完之后重读。这是唯一被允许据以放行的对象；上面那份只用来决定
    # "值不值得继续读配置"。撤销/到期/别人钉的终态都在这里变成拒绝。
    latest = store.get(run_id)
    if latest is None or latest.state != SUCCEEDED:
        raise ChatRunUnavailable("AGENT_RUN_NO_RESULT", "agent run produced no result", http_status=404)
    _refuse_unless_consistent(store, latest, settings, caller, config)
    _refuse_unless_snapshot_valid(store, latest)
    return latest


def _refuse_unless_consistent(
    store: Any,
    run: AgentRun,
    settings: GatewaySettingsLike,
    caller: ScopeContext,
    config: AgentRunConfig,
) -> None:
    # 凭据**轮换**是合法的：同一个 ``node_id`` 可以有多条登记（旧 token 停用、新 token 生效）。
    # 所以"这个节点此刻有效"必须问「**存在**一条 active、同环境、同实际节点的登记吗」，
    # 而不是"取第一条看看"。取第一条会让一次正常轮换把成功结果判成失败
    # （Codex 复核必修 2 实测：GET 403，且 succeeded 被改成 failed）。
    node_valid = any(
        item.node_id == run.actual_node_id and item.active and item.environment == run.environment
        for item in config.node_token_hashes.values()
    )
    if (
        run.scope_fingerprint != caller.scope_fingerprint
        or run.environment != settings.execution_environment
        or config.environment != run.environment
        or config.snail_app_id != run.app_id
        or str(config.snail_agent_id) != run.agent_id
        or config.expected_node_id != run.expected_node_id
        # 归属是独立的一条：上面的 node_valid 只回答"这台节点此刻有效"，
        # 不回答"这条结果确实是它交回来的"。
        or run.actual_node_id != run.expected_node_id
        or not node_valid
        or (run.expected_agent_version is not None and not run.exec_config_confirmed)
    ):
        store.refuse(run.run_id, "consumer_release_mismatch")
        raise ChatRunUnavailable("AGENT_RUN_NOT_ACTIVE", "agent run refused", http_status=403)


def _refuse_unless_snapshot_valid(store: Any, run: AgentRun) -> None:
    snapshot = run.snapshot
    try:
        if not isinstance(snapshot, dict) or set(snapshot) != SNAPSHOT_FIELDS:
            raise ValueError("invalid snapshot fields")
        code = snapshot["status_code"]
        if isinstance(code, bool) or not isinstance(code, (str, int)) or len(str(code)) > 32:
            raise ValueError("invalid status code")
        expected_role = (
            role_of(code).value
            if str(code) in {str(value) for value in KNOWN_STATUS_CODES}
            else StatusRole.UNKNOWN.value
        )
        observed = datetime.fromisoformat(snapshot["observed_at"])
        if (
            snapshot["order_no"] != run.order_no
            or snapshot["status_role"] != expected_role
            or snapshot["source"] != "cpms.chargingInfo"
            or observed.utcoffset() != timedelta(0)
            or run.claimed_at is None
            or run.completed_at is None
            or not run.claimed_at <= observed <= run.completed_at
        ):
            raise ValueError("inconsistent snapshot")
    except (ValueError, TypeError, KeyError) as exc:
        store.refuse(run.run_id, "snapshot_invalid")
        raise ChatRunUnavailable(
            "AGENT_RUN_NO_RESULT", "agent run produced no result", http_status=502
        ) from exc


# --------------------------------------------------------------------------
# 结果适配与回读一致性
# --------------------------------------------------------------------------


def answer_from_run(run: AgentRun, *, language: str | None = None) -> dict[str, Any]:
    """把该 run 的**成功快照**适配成原回答格式。不读第二个来源。

    快照的字段集合与确定性直读那条路一致，所以渲染复用同一个 `status_answer` ——
    App 看到的 blocks 形状不会因为「谁来读」而变。

    语言默认取**签发时记录**的那一个（`run.language`），与 `binding_key` /
    `route_revision` 同一种「按签发时那一条」的纪律。旧行是 ``None``，回落到默认
    语言 —— 与今天旧记录的实际行为一致，不回填、不猜。
    """
    from aiops_diagnostics.common.i18n import DEFAULT_LANGUAGE
    from aiops_diagnostics.consumer.presentation import status_answer

    if run.snapshot is None:
        raise ChatRunUnavailable("AGENT_RUN_NO_RESULT", "agent run produced no result")
    return status_answer(run.snapshot, language or run.language or DEFAULT_LANGUAGE)


def answer_matches_snapshot(result: Any, snapshot: dict[str, Any], *, language: str) -> bool:
    """缓存下来的 QA 正文是不是**这条快照**按**签发时那门语言**的渲染。

    回读时按 `language` 重算一次，不一致就拒绝：一份被改过（或被写错 run）的正文
    不能被当成同一条 run 的结果交出去。语言是**签发时记录**的，不是请求头 ——
    用请求头去比对会把一次正常的换语言回读判成篡改。

    这里不再枚举一组语言去试：枚举越多越慢、也越容易误放行，而「这条 run 用的
    哪门语言」在签发时就已经知道。
    """
    from aiops_diagnostics.consumer.presentation import status_answer

    return result == status_answer(snapshot, language)


__all__ = [
    "BINDINGS_SCHEMA",
    "CHAT_RUN_PREFIX",
    "DIFY_RUN_PREFIX",
    "ENGINE_DIFY",
    "ENGINE_NATIVE",
    "ENGINE_NODE",
    "ENGINES",
    "NATIVE_RUN_PREFIX",
    "ChatBinding",
    "ChatBindingError",
    "ChatRunUnavailable",
    "answer_from_run",
    "answer_matches_snapshot",
    "binding_for_key",
    "callback_config",
    "dispatch_run",
    "final_release",
    "issue_for_store",
    "load_bindings",
    "select_binding",
    "settled_run",
]
