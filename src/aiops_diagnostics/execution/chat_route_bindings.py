"""聊天路由的正式指针（ADR-0410）。

每个（环境、租户、入口、场景）可以激活一个冻结的原生版本。撤回改变状态而不删行，
既保留旧引擎历史，也防止入口把已撤回的绑定当成未配置而回落到直读。
管理行与运维配置文件的活动键不得冲突。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aiops_diagnostics.common.scalar_rules import format_stored_time, now_utc
from aiops_diagnostics.gateway import gateway_db, gateway_schema

#: 表只认这两个状态。没有 `deleted`：撤回不删行（见模块文档第 2 条）。
STATE_ACTIVE = "active"
STATE_RETRACTED = "retracted"
STATES = (STATE_ACTIVE, STATE_RETRACTED)

#: 读取时保留原始引擎名，写入与恢复时只允许原生引擎。
ENGINE_NODE = "node"
ENGINE_DIFY = "dify"
ENGINE_NATIVE = "native"


class RouteBindingError(RuntimeError):
    """路由绑定层面的拒绝。``code`` 是稳定错误码。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class RouteBinding:
    """一条正式绑定。``agent_id`` + ``agent_version_no`` 指向不可变版本快照。"""

    environment: str
    tenant_id: str
    entry: str
    scenario: str
    engine: str
    agent_id: str
    agent_version_no: int
    #: 仅 dify：应用身份、已发布 workflow 身份、服务凭据的**引用**（不是凭据本身）。
    app_id: str = ""
    workflow_id: str = ""
    workflow_key_ref: str = ""
    node_config_file: str = ""
    state: str = STATE_ACTIVE
    #: 乐观并发：每次改写 +1。发布与撤回都按它做 CAS。
    revision: int = 0
    updated_by: str = ""
    updated_at: str = ""

    @property
    def key(self) -> str:
        return f"{self.scenario}:{self.environment}:{self.tenant_id}"

    @property
    def active(self) -> bool:
        return self.state == STATE_ACTIVE


class ChatRouteBindingStore:
    """`chat_route_bindings` 表。与网关共用同一个 SQLite 文件，结构委托 gateway_schema。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        gateway_schema.ensure(self.path)

    @contextmanager
    def _connection(self, *, write: bool) -> Iterator[sqlite3.Connection]:
        with gateway_db.connection(self.path, write=write) as connection:
            yield connection

    def _scope(self, connection: sqlite3.Connection | None, *, write: bool):
        return nullcontext(connection) if connection is not None else self._connection(write=write)

    # ------------------------------------------------------------------ 读

    def get(
        self,
        environment: str,
        tenant_id: str,
        entry: str,
        scenario: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> RouteBinding | None:
        with self._scope(connection, write=False) as conn:
            row = conn.execute(
                """
                SELECT * FROM chat_route_bindings
                 WHERE environment = ? AND tenant_id = ? AND entry = ? AND scenario = ?
                """,
                (environment, tenant_id, entry, scenario),
            ).fetchone()
        return _row(row) if row else None

    def by_key(self, key: str) -> RouteBinding | None:
        """按 `scenario:environment:tenant` 找回。找不到 ⇒ None（不是"回落"）。"""
        parts = key.split(":")
        if len(parts) != 3:
            return None
        scenario, environment, tenant_id = parts
        entry = "operator" if scenario == "operator_order_diagnosis" else "consumer"
        return self.get(environment, tenant_id, entry, scenario)

    def all(self) -> tuple[RouteBinding, ...]:
        with self._connection(write=False) as connection:
            rows = connection.execute("SELECT * FROM chat_route_bindings").fetchall()
        return tuple(_row(row) for row in rows)

    # ------------------------------------------------------------------ 写

    def publish(
        self,
        *,
        environment: str,
        tenant_id: str,
        entry: str,
        scenario: str,
        engine: str,
        agent_id: str,
        agent_version_no: int,
        app_id: str = "",
        workflow_id: str = "",
        workflow_key_ref: str = "",
        node_config_file: str = "",
        expected_revision: int | None = None,
        updated_by: str = "",
        source_agent_name: str = "",
        connection: sqlite3.Connection | None = None,
    ) -> RouteBinding:
        """把正式指针推进到这一版。

        `expected_revision` 是**乐观锁**：给定时，只有当前行仍是那个 revision 才写。
        新行（此前没有绑定）用 `expected_revision=0` 表达"我认为这里还是空的"。
        并发改写会以 `ROUTE_BINDING_CONFLICT` 失败，而不是后写覆盖先写。
        """
        if engine != ENGINE_NATIVE:
            raise RouteBindingError("ROUTE_ENGINE_RETIRED", "only native routes may be published")
        now = format_stored_time(now_utc())
        with self._scope(connection, write=True) as conn:
            current = conn.execute(
                """
                SELECT revision FROM chat_route_bindings
                 WHERE environment = ? AND tenant_id = ? AND entry = ? AND scenario = ?
                """,
                (environment, tenant_id, entry, scenario),
            ).fetchone()
            # LEASE 已串行化读后写；仍保留 SQL 中的 CAS 谓词，写不中就是冲突。
            actual = int(current["revision"]) if current else 0
            if expected_revision is not None and actual != expected_revision:
                raise RouteBindingError("ROUTE_BINDING_CONFLICT", "route binding moved")
            next_revision = actual + 1
            if current is None:
                cursor = conn.execute(
                    """
                    INSERT INTO chat_route_bindings
                        (environment, tenant_id, entry, scenario, engine, agent_id,
                         agent_version_no, app_id, workflow_id, workflow_key_ref,
                         state, revision, updated_by, updated_at, node_config_file)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(environment, tenant_id, entry, scenario) DO NOTHING
                    """,
                    (
                        environment,
                        tenant_id,
                        entry,
                        scenario,
                        engine,
                        agent_id,
                        agent_version_no,
                        app_id,
                        workflow_id,
                        workflow_key_ref,
                        STATE_ACTIVE,
                        next_revision,
                        updated_by,
                        now,
                        node_config_file,
                    ),
                )
            else:
                cursor = conn.execute(
                    """
                    UPDATE chat_route_bindings
                       SET engine = ?, agent_id = ?, agent_version_no = ?, app_id = ?,
                           workflow_id = ?, workflow_key_ref = ?, state = ?,
                           revision = ?, updated_by = ?, updated_at = ?, node_config_file = ?
                     WHERE environment = ? AND tenant_id = ? AND entry = ? AND scenario = ?
                       AND revision = ?
                    """,
                    (
                        engine,
                        agent_id,
                        agent_version_no,
                        app_id,
                        workflow_id,
                        workflow_key_ref,
                        STATE_ACTIVE,
                        next_revision,
                        updated_by,
                        now,
                        node_config_file,
                        environment,
                        tenant_id,
                        entry,
                        scenario,
                        actual,
                    ),
                )
            # 没写中 ⇒ 有人在这期间改过这一行。不覆盖对方。
            if cursor.rowcount != 1:
                raise RouteBindingError("ROUTE_BINDING_CONFLICT", "route binding moved")
            if source_agent_name:
                conn.execute(
                    "INSERT INTO dify_app_registry(tenant_id,business_entry,app_id,agent_name,updated_at) "
                    "VALUES(?,?,?,?,?) ON CONFLICT(tenant_id,business_entry) DO UPDATE SET "
                    "app_id=excluded.app_id,agent_name=excluded.agent_name,updated_at=excluded.updated_at",
                    (tenant_id, entry, app_id, source_agent_name, now),
                )
            record = self.get(environment, tenant_id, entry, scenario, connection=conn)
        if record is None:  # pragma: no cover - 刚写完就读不到只可能是文件被换掉
            raise RouteBindingError("ROUTE_BINDING_MISSING", "route binding vanished")
        return record

    def restore(
        self, *, environment: str, tenant_id: str, entry: str, scenario: str, **version
    ) -> RouteBinding:
        """恢复前核对原行；不把历史引擎的撤回记录改写成可执行绑定。"""
        with self._scope(version.pop("connection", None), write=True) as conn:
            current = self.get(environment, tenant_id, entry, scenario, connection=conn)
            if current is None:
                raise RouteBindingError("ROUTE_BINDING_MISSING", "no route binding to restore")
            if current.engine != ENGINE_NATIVE:
                raise RouteBindingError("ROUTE_ENGINE_RETIRED", "historical engine cannot be restored")
            return self.publish(
                environment=environment,
                tenant_id=tenant_id,
                entry=entry,
                scenario=scenario,
                connection=conn,
                **version,
            )

    def retract(
        self,
        *,
        environment: str,
        tenant_id: str,
        entry: str,
        scenario: str,
        expected_revision: int | None = None,
        updated_by: str = "",
        connection: sqlite3.Connection | None = None,
    ) -> RouteBinding:
        """撤回：把这一行改成 `retracted`，**不删行**。

        已经是 `retracted` 时按幂等处理（重复撤回是同一个结果），这不掩盖问题：
        "本来就撤回了"与"这次撤回成功"对调用方是同一个答案，而删除行会是另一个答案
        （请求会掉回直读）。
        """
        now = format_stored_time(now_utc())
        with self._scope(connection, write=True) as conn:
            current = conn.execute(
                """
                SELECT revision FROM chat_route_bindings
                 WHERE environment = ? AND tenant_id = ? AND entry = ? AND scenario = ?
                """,
                (environment, tenant_id, entry, scenario),
            ).fetchone()
            if current is None:
                raise RouteBindingError("ROUTE_BINDING_MISSING", "no route binding to retract")
            if expected_revision is not None and int(current["revision"]) != expected_revision:
                raise RouteBindingError("ROUTE_BINDING_CONFLICT", "route binding moved")
            # 与 `publish` 同一个理由：CAS 落在写语句里。否则一个过期的撤回者
            # 可以把别人刚发布的新版撤掉 —— 它读到的是旧 revision，写的却是新行。
            cursor = conn.execute(
                """
                UPDATE chat_route_bindings
                   SET state = ?, revision = revision + 1, updated_by = ?, updated_at = ?
                 WHERE environment = ? AND tenant_id = ? AND entry = ? AND scenario = ?
                   AND revision = ?
                """,
                (
                    STATE_RETRACTED,
                    updated_by,
                    now,
                    environment,
                    tenant_id,
                    entry,
                    scenario,
                    int(current["revision"]),
                ),
            )
            if cursor.rowcount != 1:
                raise RouteBindingError("ROUTE_BINDING_CONFLICT", "route binding moved")
            record = self.get(environment, tenant_id, entry, scenario, connection=conn)
        if record is None:  # pragma: no cover
            raise RouteBindingError("ROUTE_BINDING_MISSING", "route binding vanished")
        return record


def _row(row: Any) -> RouteBinding:
    return RouteBinding(
        environment=row["environment"],
        tenant_id=row["tenant_id"],
        entry=row["entry"],
        scenario=row["scenario"],
        engine=row["engine"],
        agent_id=row["agent_id"],
        agent_version_no=int(row["agent_version_no"]),
        app_id=row["app_id"],
        workflow_id=row["workflow_id"],
        workflow_key_ref=row["workflow_key_ref"],
        node_config_file=row["node_config_file"],
        state=row["state"],
        revision=int(row["revision"]),
        updated_by=row["updated_by"],
        updated_at=row["updated_at"],
    )
