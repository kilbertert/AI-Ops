"""本机管家节点 Profile 与已批准模型名的纯只读配置加载器（ADR-0384）。

从 ``onboarding/self_service_config.py`` 下沉纯只读配置校验（``profiles``、
``approved_model_names``）至 ``execution/``，消除 ``execution/chat_execution.py`` 与
``execution/node_publication.py`` 对 ``onboarding`` 的反向依赖。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from aiops_diagnostics.common.private_files import validate_private_file
from aiops_diagnostics.execution.execution_manifest import load as load_execution_manifest


def approved_model_names(settings: Any) -> tuple[str, ...]:
    """读取 profile 中已批准的端模型名（管家 ``model`` 与 ``consumer_models``）。

    只读名字，不做 ``profiles()`` 的目标/清单/凭据全量校验；读不到时返回空元组，
    避免发布门因配置读取失败错误拒绝合法发布（启动校验由 ``create_gateway_app`` 调用 ``profiles()`` 兜底）。
    """
    path_value = getattr(settings, "operator_profiles_file", "")
    if not path_value:
        return ()
    try:
        path = Path(path_value)
        validate_private_file(path)
        body = json.loads(path.read_text())
    except (OSError, ValueError):
        return ()
    names: set[str] = set()
    for row in body.get("profiles") or []:
        if not isinstance(row, dict):
            continue
        for model in [row.get("model"), *(row.get("consumer_models") or [])]:
            if isinstance(model, dict) and isinstance(model.get("name"), str) and model["name"]:
                names.add(model["name"])
    return tuple(sorted(names))


def profiles(settings: Any) -> dict[str, dict[str, Any]]:
    """校验并加载本机 ``operator-profiles/1`` 私有配置文件。"""
    path = Path(settings.operator_profiles_file)
    validate_private_file(path)
    if path.stat().st_size > 262144:
        raise ValueError("operator profiles too large")
    body = json.loads(path.read_text())
    if body.get("schema") != "operator-profiles/1" or not isinstance(body.get("profiles"), list):
        raise ValueError("invalid operator profiles")
    result: dict[str, dict[str, Any]] = {}
    for row in body["profiles"]:
        key = row["id"]
        if not re.fullmatch(r"[a-z0-9_-]{1,48}", key) or key in result:
            raise ValueError("invalid profile identity")
        target = row["target"]
        if target["entry"] != "operator" or target["environment"] != settings.execution_environment:
            raise ValueError("profile environment mismatch")
        node_config = Path(target["config_file"])
        validate_private_file(node_config)
        if json.loads(node_config.read_text())["environment"] != target["environment"]:
            raise ValueError("node profile environment mismatch")
        if load_execution_manifest(target["manifest_file"]) is None:
            raise ValueError("profile manifest missing")
        consumer_models = row.get("consumer_models", [])
        if not isinstance(consumer_models, list) or len(consumer_models) > 20:
            raise ValueError("invalid consumer models")
        seen: set[tuple[str, str]] = set()
        for model in [row["model"], *consumer_models]:
            if not isinstance(model, dict) or not all(
                model.get(k) for k in ("plugin", "provider", "name", "credential_file")
            ):
                raise ValueError("profile model missing")
            identity = (model["provider"], model["name"])
            if identity in seen:
                raise ValueError("duplicate approved model")
            seen.add(identity)
            credential = Path(model["credential_file"])
            validate_private_file(credential)
            values = json.loads(credential.read_text())
            if not values.get("api_key") or values.get("function_calling_type") != "tool_call":
                raise ValueError("profile credentials missing tool capability")
            if int(values["max_tokens_to_sample"]) < int(model["completion_params"]["max_tokens"]):
                raise ValueError("profile output budget invalid")
        result[key] = row
    if not result:
        raise ValueError("operator profiles empty")
    return result
