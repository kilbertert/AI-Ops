"""Dify 单向外部协议适配器接缝与三大深模块门面回归锁（ADR-0376）。

静态 AST 守卫（覆盖顶层导入、相对导入与函数内延迟导入）：
1. ``src/aiops_diagnostics/dify/**/*.py`` 对 ``consumer``、``operator``、``onboarding``、
   ``publication``、``execution``、``admin`` 以及 ``gateway`` 控制面模块
   （``gateway.routers`` / ``gateway_api`` / ``gateway_runtime`` / ``gateway_store`` /
   ``dify_publish_ops`` 等）的导入边数必须为 **0**，且只允许依赖叶子原语。
2. ``src/aiops_diagnostics/`` 下所有非 ``dify`` 包对 ``aiops_diagnostics.dify*`` 的导入
   只能命中公开门面（``aiops_diagnostics.dify`` 或 ``aiops_diagnostics.dify.ports``），
   严禁越过门面直连内部实现子模块。
3. ``dify`` 门面模块顶层不得引入未打入 ``aiops-dify-edge`` 镜像的第三方依赖（如 ``yaml``）。
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from aiops_diagnostics import dify as dify_facade
from aiops_diagnostics.dify import (
    DifyChatRuntimePort,
    DifyRunSpec,
    DifyRunStore,
    DifyStudioPort,
    DifyWorkspacePort,
    DifyWorkspaces,
)
from aiops_diagnostics.dify import (
    ports as dify_ports,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = PROJECT_ROOT / "src" / "aiops_diagnostics"
DIFY_ROOT = PACKAGE_ROOT / "dify"
PACKAGE_NAME = "aiops_diagnostics"

#: ``dify/`` 严禁反向依赖的上层业务包。
FORBIDDEN_UPWARD_PACKAGES = frozenset(
    {
        "consumer",
        "operator",
        "onboarding",
        "publication",
        "execution",
        "admin",
    }
)

#: ``dify/`` 严禁反向依赖的 Gateway 控制面/装配模块前缀。
FORBIDDEN_GATEWAY_PREFIXES = (
    "gateway.routers",
    "gateway.gateway_api",
    "gateway.gateway_runtime",
    "gateway.gateway_store",
    "gateway.dify_publish_ops",
)

#: ``dify/`` 允许依赖的包外叶子模块白名单（严格单向无环边界）。
ALLOWED_EXTERNAL_PREFIXES = (
    "common",
    "identity.scope_context",
    "gateway.gateway_db",
    "gateway.gateway_schema",
    "gateway.deployment_environment",
)

#: 公开允许包外导入的 ``dify`` 门面模块名。
PUBLIC_DIFY_MODULES = frozenset({"dify", "dify.ports"})


def _module_name(path: Path) -> str:
    rel = path.relative_to(PACKAGE_ROOT).with_suffix("")
    return ".".join(rel.parts[:-1] if rel.name == "__init__" else rel.parts)


def _internal_dify_submodules() -> set[str]:
    return {path.stem for path in DIFY_ROOT.glob("*.py") if path.stem not in {"__init__", "ports"}}


def _iter_aiops_import_targets(path: Path) -> list[tuple[int, str]]:
    """提取文件内所有指向 ``aiops_diagnostics.*`` 的导入目标（含延迟导入与相对导入）。"""
    source = _module_name(path)
    is_pkg = path.name == "__init__.py"
    pkg_parts = source.split(".") if is_pkg else source.split(".")[:-1]
    prefix = PACKAGE_NAME + "."
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[tuple[int, str]] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level > 0:
                up = node.level - 1
                base_parts = pkg_parts[: len(pkg_parts) - up] if up else list(pkg_parts)
                if node.module:
                    base_parts.extend(node.module.split("."))
                base = ".".join(base_parts)
                if base:
                    if node.module or not is_pkg or base != source:
                        found.append((node.lineno, base))
                    for alias in node.names:
                        if alias.name != "*":
                            found.append((node.lineno, f"{base}.{alias.name}"))
                else:
                    for alias in node.names:
                        if alias.name != "*":
                            found.append((node.lineno, alias.name))
            elif node.module == PACKAGE_NAME:
                for alias in node.names:
                    if alias.name != "*":
                        found.append((node.lineno, alias.name))
            elif node.module and node.module.startswith(prefix):
                base = node.module[len(prefix) :]
                found.append((node.lineno, base))
                for alias in node.names:
                    if alias.name != "*":
                        found.append((node.lineno, f"{base}.{alias.name}"))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith(prefix):
                    found.append((node.lineno, alias.name[len(prefix) :]))
    return found


def _is_allowed_dify_external(target: str) -> bool:
    if target == "dify" or target.startswith("dify."):
        return True
    if target == "gateway":
        # `from aiops_diagnostics.gateway import gateway_db, gateway_schema` 会同时产出
        # `gateway` 与 `gateway.gateway_db`；此处放行容器名，由具体子目标校验禁止项。
        return True
    return any(target == allowed or target.startswith(allowed + ".") for allowed in ALLOWED_EXTERNAL_PREFIXES)


def test_dify_package_has_no_upward_imports() -> None:
    """``src/aiops_diagnostics/dify/**/*.py`` 对上层业务包与 Gateway 控制面导入边数 == 0。"""
    forbidden_hits: list[str] = []
    unexpected_hits: list[str] = []

    for path in sorted(DIFY_ROOT.rglob("*.py")):
        rel = path.relative_to(PACKAGE_ROOT)
        for lineno, target in _iter_aiops_import_targets(path):
            top = target.split(".", 1)[0]
            if top in FORBIDDEN_UPWARD_PACKAGES or any(
                target == prefix or target.startswith(prefix + ".") for prefix in FORBIDDEN_GATEWAY_PREFIXES
            ):
                forbidden_hits.append(f"{rel}:{lineno} -> {target}")
            elif not _is_allowed_dify_external(target):
                unexpected_hits.append(f"{rel}:{lineno} -> {target}")

    assert forbidden_hits == [], "dify 包出现禁止的向上反向依赖：\n" + "\n".join(forbidden_hits)
    assert unexpected_hits == [], "dify 包引入了白名单外的包外依赖：\n" + "\n".join(unexpected_hits)


def test_non_dify_packages_import_only_from_dify_public_facade() -> None:
    """非 ``dify`` 包只能从 ``aiops_diagnostics.dify`` 或 ``aiops_diagnostics.dify.ports`` 导入。"""
    internal_submodules = _internal_dify_submodules()
    offenders: list[str] = []

    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        if path.is_relative_to(DIFY_ROOT):
            continue
        rel = path.relative_to(PACKAGE_ROOT)
        for lineno, target in _iter_aiops_import_targets(path):
            if target == "dify" or target in PUBLIC_DIFY_MODULES:
                continue
            if not target.startswith("dify."):
                continue
            parts = target.split(".")
            submodule = parts[1]
            if submodule == "ports":
                continue
            if submodule in internal_submodules or len(parts) > 2:
                offenders.append(f"{rel}:{lineno} -> aiops_diagnostics.{target}")

    assert offenders == [], (
        "非 dify 包越过公开门面直连内部实现模块（请改为从 aiops_diagnostics.dify 导入）：\n"
        + "\n".join(offenders)
    )


def test_dify_facade_has_no_top_level_yaml_import() -> None:
    """``dify/`` 顶层不导入 ``yaml``，确保 ``aiops-dify-edge`` 容器零额外依赖导入门面。"""
    offenders: list[str] = []
    for path in sorted(DIFY_ROOT.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "yaml" or alias.name.startswith("yaml."):
                        offenders.append(f"{path.name}:{node.lineno}")
            elif isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == "yaml":
                offenders.append(f"{path.name}:{node.lineno}")
    assert offenders == [], "dify 顶层导入了 yaml（会破坏 aiops-dify-edge 容器启动）：" + ", ".join(offenders)


def test_dify_facade_and_edge_entries_import_without_site_packages() -> None:
    """在 ``python -S`` 下可无错导入 ``dify`` 门面与边缘入口，防止间接引入 ``dotenv`` 等依赖。"""
    src_dir = str(PROJECT_ROOT / "src")
    bridge_dir = str(PROJECT_ROOT / "services" / "dify-console-bridge")
    login_dir = str(PROJECT_ROOT / "services" / "dify-login-proxy")
    script = (
        "import sys\n"
        f"sys.path[:0] = [{src_dir!r}, {bridge_dir!r}, {login_dir!r}]\n"
        "from aiops_diagnostics.dify import (\n"
        "    DifyChatRuntimePort,\n"
        "    DifyInnerApi,\n"
        "    DifyStudioPort,\n"
        "    DifyWorkspacePort,\n"
        "    GatewayWorkspaceClient,\n"
        ")\n"
        "from aiops_diagnostics.onboarding.registry import EnvironmentRegistry\n"
        "import dify_console_bridge.__main__\n"
        "from dify_console_bridge import (\n"
        "    bridge, client, config, environments, self_service_bridge, workflows,\n"
        ")\n"
        "import dify_login_proxy.__main__\n"
        "from dify_login_proxy import (\n"
        "    company, core, environments as lp_env, provision, server, service,\n"
        ")\n"
    )
    result = subprocess.run(
        [sys.executable, "-S", "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        "在零第三方依赖（python -S）下导入 dify 门面或边缘服务失败"
        "（会破坏 aiops-dify-edge 镜像构建与运行）：\n"
        f"{result.stderr}"
    )


def test_dify_facade_exports_three_deep_module_ports() -> None:
    assert dify_facade.DifyWorkspacePort is dify_ports.DifyWorkspacePort
    assert dify_facade.DifyStudioPort is dify_ports.DifyStudioPort
    assert dify_facade.DifyChatRuntimePort is dify_ports.DifyChatRuntimePort


def test_dify_workspace_port_delegates_resolve_and_grant(tmp_path: Path) -> None:
    db = tmp_path / "gateway.db"
    workspaces = DifyWorkspaces(db)
    workspaces.claim("TENANT-1", "test", owner="test", lease_seconds=60.0)
    workspaces.mark_created("TENANT-1", "test", "ws-1")

    joined: list[dict[str, str]] = []

    class FakeInner:
        def join_member(self, *, workspace_id: str, account_id: str, email: str, role: str) -> None:
            joined.append(
                {"workspace_id": workspace_id, "account_id": account_id, "email": email, "role": role}
            )

    port = DifyWorkspacePort(workspaces=workspaces, inner=FakeInner())  # type: ignore[arg-type]
    assert port.resolve("TENANT-1", "test") == "ws-1"
    outcome = port.grant_tenant_access(
        tenant_id="TENANT-1",
        environment="test",
        account_id="acc-1",
        email="ops@example.com",
    )
    assert outcome.joined is True
    assert outcome.workspace_id == "ws-1"
    assert joined == [
        {"workspace_id": "ws-1", "account_id": "acc-1", "email": "ops@example.com", "role": "editor"}
    ]


def test_dify_studio_port_workflow_extraction_and_settings(tmp_path: Path) -> None:
    settings = SimpleNamespace(
        dify_console_base_url="http://127.0.0.1:5001",
        dify_console_api_key="console-key",
        chat_dify_key_dir=str(tmp_path / "keys"),
        database_file=tmp_path / "gateway.db",
    )
    studio = DifyStudioPort.from_settings(settings)
    source = studio.dsl_source(app_id="11111111-1111-1111-1111-111111111111", workspace_id="ws-1")
    assert source.app_id == "11111111-1111-1111-1111-111111111111"
    assert source.workspace_id == "ws-1"
    assert studio.key_path("11111111-1111-1111-1111-111111111111") == (
        tmp_path / "keys" / "11111111-1111-1111-1111-111111111111.key"
    )
    wf = studio.extract_workflow_content(
        "workflow:\n"
        "  graph:\n"
        "    nodes:\n"
        "      - id: n1\n"
        "        data:\n"
        "          title: start\n"
        "          selected: true\n"
        "    edges: []\n"
    )
    assert wf == {"graph": {"nodes": [{"id": "n1", "data": {"title": "start"}}], "edges": []}}


def test_dify_chat_runtime_port_manages_runs_and_chatflow(tmp_path: Path) -> None:
    db = tmp_path / "gateway.db"
    runs = DifyRunStore(db)
    calls: list[tuple[str, str]] = []

    class FakeChatflow:
        def run(self, **kwargs):
            calls.append(("run", kwargs["query"]))
            return SimpleNamespace(answer="ok")

        def upload_photo(self, **kwargs):
            calls.append(("upload", kwargs["user"]))
            return "file-1"

        def stop(self, **kwargs):
            calls.append(("stop", kwargs["task_id"]))
            return True

    port = DifyChatRuntimePort(run_store=runs, chatflow_client=FakeChatflow())  # type: ignore[arg-type]
    run = port.runs.issue_spec(
        DifyRunSpec(
            run_id="run-1",
            qa_id="qa-1",
            scope_fingerprint="fp",
            scope_json="{}",
            binding_key="bk",
            order_no="ORD-1",
            environment="test",
            tenant_id="T1",
            app_id="app-1",
            workflow_id="wf-1",
            grant_id="g-1",
        )
    )
    assert port.still_valid(run) is True
    assert port.upload_photo(key="k", user="u1", image=b"png") == "file-1"
    assert port.stop_chatflow(key="k", task_id="t-1", user="u1") is True
    assert (
        port.run_chatflow(
            key="k",
            workflow_id="wf-1",
            user="u1",
            query="hi",
            inputs={},
            on_started=lambda *_: None,
        ).answer
        == "ok"
    )
    assert calls == [("upload", "u1"), ("stop", "t-1"), ("run", "hi")]

    with pytest.raises(ValueError, match="DifyRunStore"):
        _ = DifyChatRuntimePort().runs
