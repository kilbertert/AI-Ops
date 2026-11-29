"""平台维护连接一次，业务应用只保存其引用；配置中不接受浏览器路径。

纯只读配置加载（``profiles`` / ``approved_model_names``）已按 ADR-0384 下沉至
``execution/operator_profiles.py``，本模块保留自助应用绑定查询并复用下沉原语。
"""

from __future__ import annotations

from aiops_diagnostics.dify import DifyAppBinding, DifyAppRegistry, SelfServiceStore
from aiops_diagnostics.execution.operator_profiles import (
    approved_model_names as approved_model_names,
)
from aiops_diagnostics.execution.operator_profiles import (
    profiles as profiles,
)


def app_binding(settings, app_id):
    if getattr(settings, "operator_profiles_file", ""):
        row = SelfServiceStore(settings.database_file).app(app_id)
        # 只有管家行才是 operator 绑定。客户端行也住在这张表里，把它的 app_id 当成
        # operator 绑定会让"这一版走节点引擎"变成一句凭空的事实。
        if row and row["entry"] == "operator":
            return DifyAppBinding(row["tenant_id"], "operator", app_id, row["agent_name"])
    return next((b for b in DifyAppRegistry(settings.database_file).all() if b.app_id == app_id), None)
