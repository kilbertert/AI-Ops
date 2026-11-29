"""受管开通、身份核验与凭据落盘共享的稳定拒绝异常。

抽至 ``common`` 叶子层以切断 ``dify/service_keys``、``execution/node_capabilities``
对 ``onboarding/self_service_identity`` 的反向依赖（ADR-0376）。
"""

from __future__ import annotations


class SetupRefused(ValueError):
    """受管控制面或凭据操作拒绝时抛出的稳定错误码异常。"""
