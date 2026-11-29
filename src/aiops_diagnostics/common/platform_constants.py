"""跨 Gateway 与 Dify 独立旁路服务共享的平台哨兵常量。

仅保留无外部依赖的纯字符串常量，供 Gateway（``dify_workspaces``）、控制台发布桥
（``dify_console_bridge``）与登录代理（``dify_login_proxy``）共同引用，彻底消除
原 ``dify_console_publish`` 因受限打包被迫复制常量以及 ``PLATFORM_TENANT_ID``
跨领域重名歧义（与快捷动作 ``SHORTCUT_PLATFORM_SCOPE = "__platform__"`` 严格区分）。
"""

from __future__ import annotations

#: 平台账号在 Dify workspace 目录里的哨兵租户键（对应 ``dify_workspaces.tenant_id='platform'``）。
DIFY_PLATFORM_WORKSPACE_ID = "platform"

#: 公司用户体系中平台管理员的 ``sys_user.type`` 字符串值。
PLATFORM_USER_TYPE = "-1"

#: 受管 Dify 应用导入幂等请求 ID 的固定 UUIDv5 命名空间。
DIFY_IMPORT_NAMESPACE = "6e5a60f0-9495-4c43-a714-d954c2609aeb"

#: 自动登记的 ``knowledge_id`` 前缀与分隔符（#925 / #1000），跨知识检索与 Dify 数据集同步共用。
AUTO_KNOWLEDGE_PREFIX = "tenant-"
AUTO_KNOWLEDGE_SEPARATOR = ":"

#: C 端客服回调协议最低可服务版本（ADR-0383）：仅支持 v6 官方 Function Calling Agent，
#: 历史 v1–5 已退役且拒绝新发布或恢复激活。
MIN_SERVICEABLE_CALLBACK_VERSION = 6


def auto_knowledge_id(tenant_id: str, dataset_id: str = "") -> str:
    """派生租户或单库级别的稳定外部知识库标识。"""
    base = f"{AUTO_KNOWLEDGE_PREFIX}{tenant_id}"
    return f"{base}{AUTO_KNOWLEDGE_SEPARATOR}{dataset_id}" if dataset_id else base


def parse_auto_knowledge_id(knowledge_id: str) -> tuple[str, str] | None:
    """解析派生 ``knowledge_id`` 为 ``(tenant_id, dataset_id)``；非派生形式返回 ``None``。"""
    if not knowledge_id.startswith(AUTO_KNOWLEDGE_PREFIX):
        return None
    tenant_id, separator, dataset_id = knowledge_id[len(AUTO_KNOWLEDGE_PREFIX) :].partition(
        AUTO_KNOWLEDGE_SEPARATOR
    )
    if not tenant_id:
        return None
    if separator and not dataset_id:
        return None
    return tenant_id, dataset_id
