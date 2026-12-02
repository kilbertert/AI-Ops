"""核心领域分层单向隔离与正交五域叶层纯度 AST 永久回归锁（ADR-0384 / ADR-0400）。

静态 AST 守卫（覆盖顶层导入、相对导入与函数内延迟导入）：
1. ``{common, identity, data, health, conversation, knowledge, publication, consumer, operator, execution}``
   10 个核心包对 ``aiops_diagnostics.onboarding``、``aiops_diagnostics.admin``、
   ``aiops_diagnostics.gateway.routers`` 及 ``aiops_diagnostics.gateway.gateway_api``
   的导入边数必须严格为 **0**。
2. ``common/`` 为全仓纯叶子包，对任意非 ``common`` 的 ``aiops_diagnostics.*`` 导入边严格为 **0**（ADR-0400）。
3. ``data/`` 的仓内依赖仅允许 ``common`` / ``identity`` / ``data``（ADR-0400）。
4. ``S1b`` 读源与 B 端域（``{operator, health, data}``）对 ``S1a`` C 端/会话/知识域
   （``{consumer, conversation, knowledge}``）的导入边严格为 **0**（ADR-0400）。
5. ``consumer/consumer_agent.py`` 与 ``consumer/consumer_trial.py`` 不得残留 ``.candidate`` 属性特判
   （停用候选逻辑须经 ``execution/turn_guard.py`` 的 ``TurnGuard`` 协议注入）。
6. ``gateway/routers/internal_callbacks.py`` 不得反向导入 ``aiops_diagnostics.onboarding``
   （前缀路由经注册式 ``CatalogueTokenDispatcher`` / ``ConsumerCallbackDispatcher`` 装配）。
7. 业务源码中除 ``gateway_store.py`` 自身兼容别名定义外，不得再调用 ``get_standard_diagnosis``
   （统一迁移至 ``get_async_job`` / ``get_ops_analysis_job`` / ``get_studio_trial_job``）。
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = PROJECT_ROOT / "src" / "aiops_diagnostics"
PACKAGE_NAME = "aiops_diagnostics"

#: 必须与 ``onboarding`` / ``admin`` / 控制面路由严格单向隔离的 10 个核心领域与基础包。
CORE_DOMAIN_PACKAGES: tuple[str, ...] = (
    "common",
    "identity",
    "data",
    "health",
    "conversation",
    "knowledge",
    "publication",
    "consumer",
    "operator",
    "execution",
)

#: 10 个核心包严禁反向导入的包/模块前缀。
FORBIDDEN_TARGET_PREFIXES: tuple[str, ...] = (
    "onboarding",
    "admin",
    "gateway.routers",
    "gateway.gateway_api",
)

#: ``data/`` 可依赖的仓内包（ADR-0400）。
DATA_ALLOWED_TARGETS: tuple[str, ...] = ("common", "identity", "data")

#: ``S1b`` 读源与 B 端域包集合，严禁横向导入 ``S1a`` 域（ADR-0400）。
S1B_PACKAGES: tuple[str, ...] = ("operator", "health", "data")
S1A_FORBIDDEN_TARGETS: tuple[str, ...] = ("consumer", "conversation", "knowledge")


def _module_name(path: Path, package_root: Path = PACKAGE_ROOT) -> str:
    rel = path.relative_to(package_root).with_suffix("")
    return ".".join(rel.parts[:-1] if rel.name == "__init__" else rel.parts)


def _iter_aiops_import_targets(path: Path, package_root: Path = PACKAGE_ROOT) -> list[tuple[int, str]]:
    """提取文件内所有指向 ``aiops_diagnostics.*`` 的导入目标（含延迟导入与相对导入）。"""
    source = _module_name(path, package_root)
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
                if alias.name == PACKAGE_NAME:
                    continue
                if alias.name.startswith(prefix):
                    found.append((node.lineno, alias.name[len(prefix) :]))
    return found


def _is_forbidden_target(target: str) -> bool:
    return any(target == prefix or target.startswith(prefix + ".") for prefix in FORBIDDEN_TARGET_PREFIXES)


def _scan_forbidden_imports(package_root: Path = PACKAGE_ROOT) -> list[str]:
    violations: list[str] = []
    for area in CORE_DOMAIN_PACKAGES:
        area_root = package_root / area
        if not area_root.exists():
            continue
        for path in sorted(area_root.rglob("*.py")):
            rel = path.relative_to(package_root)
            for lineno, target in _iter_aiops_import_targets(path, package_root):
                if _is_forbidden_target(target):
                    violations.append(f"{rel}:{lineno} -> aiops_diagnostics.{target}")
    return violations


def test_core_domain_packages_have_zero_reverse_imports() -> None:
    """10 个核心业务/基础包对 ``onboarding``/``admin``/``gateway.{routers,gateway_api}`` 导入边严格为 0。"""
    assert len(CORE_DOMAIN_PACKAGES) == 10
    for area in CORE_DOMAIN_PACKAGES:
        assert (PACKAGE_ROOT / area).is_dir(), f"核心包目录缺失: {area}"
    violations = _scan_forbidden_imports(PACKAGE_ROOT)
    assert violations == [], (
        "10 个核心业务/基础包出现禁止的反向依赖（违反 ADR-0384 分层隔离）：\n" + "\n".join(violations)
    )


def test_domain_isolation_scanner_catches_absolute_relative_and_lazy_imports(tmp_path: Path) -> None:
    """自证 AST 扫描器本身能检出顶层绝对导入、相对导入与函数内延迟导入（防空转守卫）。"""
    pkg = tmp_path / "aiops_diagnostics"
    (pkg / "consumer").mkdir(parents=True)
    (pkg / "consumer" / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "consumer" / "bad.py").write_text(
        "from aiops_diagnostics.onboarding import registry\n"
        "from ..admin import common\n"
        "def f():\n"
        "    import aiops_diagnostics.gateway.gateway_api\n"
        "    from aiops_diagnostics.gateway.routers import assistant\n",
        encoding="utf-8",
    )
    hits = _scan_forbidden_imports(pkg)
    assert any("onboarding" in item for item in hits)
    assert any("admin" in item for item in hits)
    assert any("gateway.gateway_api" in item for item in hits)
    assert any("gateway.routers" in item for item in hits)


def test_consumer_core_has_no_trial_candidate_special_cases() -> None:
    """``consumer_agent.py`` 与 ``consumer_trial.py`` 零 ``.candidate`` 特判（统一经 ``TurnGuard`` 注入）。"""
    offenders: list[str] = []
    for rel in ("consumer/consumer_agent.py", "consumer/consumer_trial.py"):
        path = PACKAGE_ROOT / rel
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == "candidate":
                offenders.append(f"{rel}:{node.lineno}")
    assert offenders == [], "C 端核心主路径残留 .candidate 特判（应经 TurnGuard 注入）：" + ", ".join(
        offenders
    )


def test_internal_callbacks_router_has_no_onboarding_imports() -> None:
    """``gateway/routers/internal_callbacks.py`` 不得硬编码导入 ``onboarding``（经前缀分发注册解耦）。"""
    path = PACKAGE_ROOT / "gateway" / "routers" / "internal_callbacks.py"
    hits = [
        f"internal_callbacks.py:{lineno} -> aiops_diagnostics.{target}"
        for lineno, target in _iter_aiops_import_targets(path)
        if target == "onboarding" or target.startswith("onboarding.")
    ]
    assert hits == [], "internal_callbacks.py 出现禁止的 onboarding 导入：\n" + "\n".join(hits)


def test_production_source_migrated_away_from_get_standard_diagnosis() -> None:
    """全仓业务源码不得再调用 ``get_standard_diagnosis``（仅保留 ``gateway_store.py`` 兼容别名定义）。"""
    offenders: list[str] = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        rel = path.relative_to(PACKAGE_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute) and node.attr == "get_standard_diagnosis") or (
                isinstance(node, ast.FunctionDef)
                and node.name == "get_standard_diagnosis"
                and rel != "gateway/gateway_store.py"
            ):
                offenders.append(f"{rel}:{node.lineno}")
    assert offenders == [], (
        "业务源码残留 get_standard_diagnosis 调用"
        "（请迁移至 get_async_job / get_ops_analysis_job / get_studio_trial_job）：\n" + "\n".join(offenders)
    )


@pytest.mark.parametrize(
    "target",
    ["onboarding", "onboarding.registry", "admin.common", "gateway.routers.assistant", "gateway.gateway_api"],
)
def test_forbidden_target_predicate_matches_declared_targets(target: str) -> None:
    assert _is_forbidden_target(target)


def _matches_any_prefix(target: str, prefixes: tuple[str, ...]) -> bool:
    return any(target == prefix or target.startswith(prefix + ".") for prefix in prefixes)


def _scan_common_leaf_violations(package_root: Path = PACKAGE_ROOT) -> list[str]:
    """扫描 ``common/`` 中指向非 ``common`` 的任何 ``aiops_diagnostics.*`` 导入。"""
    violations: list[str] = []
    common_root = package_root / "common"
    if not common_root.exists():
        return violations
    for path in sorted(common_root.rglob("*.py")):
        rel = path.relative_to(package_root)
        for lineno, target in _iter_aiops_import_targets(path, package_root):
            if target != "common" and not target.startswith("common."):
                violations.append(f"{rel}:{lineno} -> aiops_diagnostics.{target}")
    return violations


def _scan_area_import_violations(
    areas: tuple[str, ...],
    is_violation: Callable[[str], bool],
    package_root: Path = PACKAGE_ROOT,
) -> list[str]:
    """扫描指定目录集合的全部顶层、相对和延迟导入。"""
    violations: list[str] = []
    for area in areas:
        area_root = package_root / area
        if not area_root.exists():
            continue
        for path in sorted(area_root.rglob("*.py")):
            rel = path.relative_to(package_root)
            for lineno, target in _iter_aiops_import_targets(path, package_root):
                if is_violation(target):
                    violations.append(f"{rel}:{lineno} -> aiops_diagnostics.{target}")
    return violations


def _scan_data_layer_violations(package_root: Path = PACKAGE_ROOT) -> list[str]:
    return _scan_area_import_violations(
        ("data",), lambda target: not _matches_any_prefix(target, DATA_ALLOWED_TARGETS), package_root
    )


def _scan_s1b_to_s1a_violations(package_root: Path = PACKAGE_ROOT) -> list[str]:
    return _scan_area_import_violations(
        S1B_PACKAGES, lambda target: _matches_any_prefix(target, S1A_FORBIDDEN_TARGETS), package_root
    )


def test_common_package_is_strict_leaf_with_zero_external_aiops_imports() -> None:
    """``common/`` 必须保持纯叶子包，零非 ``common`` 包导入（ADR-0400）。"""
    assert (PACKAGE_ROOT / "common").is_dir(), "核心基础包目录缺失: common"
    violations = _scan_common_leaf_violations(PACKAGE_ROOT)
    assert violations == [], "common/ 出现禁止的包外导入（违反 ADR-0400 纯叶约束）：\n" + "\n".join(
        violations
    )


def test_common_leaf_scanner_catches_absolute_relative_and_lazy_imports(tmp_path: Path) -> None:
    """自证 ``common/`` 纯叶扫描器能检出绝对/相对/延迟越界导入并放行包内导入。"""
    pkg = tmp_path / "aiops_diagnostics"
    (pkg / "common").mkdir(parents=True)
    (pkg / "common" / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "common" / "good.py").write_text(
        "from . import scalar_rules\n"
        "from aiops_diagnostics.common.turn_metadata import TurnCompletionMetadata\n",
        encoding="utf-8",
    )
    assert _scan_common_leaf_violations(pkg) == []

    (pkg / "common" / "bad.py").write_text(
        "from aiops_diagnostics.gateway import deployment_environment\n"
        "from ..data import sources\n"
        "def f():\n"
        "    import aiops_diagnostics.consumer.presentation\n",
        encoding="utf-8",
    )
    hits = _scan_common_leaf_violations(pkg)
    assert any("gateway" in item for item in hits)
    assert any("data" in item for item in hits)
    assert any("consumer.presentation" in item for item in hits)


def test_data_layer_has_zero_upward_or_control_plane_imports() -> None:
    """``data/`` 对上层业务、网关、执行器、发布与控制面包导入边严格为 0（ADR-0400）。"""
    assert (PACKAGE_ROOT / "data").is_dir(), "数据读源目录缺失: data"
    violations = _scan_data_layer_violations(PACKAGE_ROOT)
    assert violations == [], (
        "data/ 出现禁止的上行或控制面导入（违反 ADR-0400 数据层纯度约束）：\n" + "\n".join(violations)
    )


def test_data_layer_scanner_catches_upward_and_lazy_imports(tmp_path: Path) -> None:
    """自证 ``data/`` 单向扫描器放行 ``common``/``identity``/``data`` 并检出全部禁入上行导入。"""
    pkg = tmp_path / "aiops_diagnostics"
    (pkg / "data").mkdir(parents=True)
    (pkg / "data" / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "data" / "good.py").write_text(
        "from aiops_diagnostics.common.scalar_rules import as_datetime\n"
        "from aiops_diagnostics.identity.query_scope import QueryScope\n"
        "from . import time_window\n",
        encoding="utf-8",
    )
    assert _scan_data_layer_violations(pkg) == []

    (pkg / "data" / "bad.py").write_text(
        "from aiops_diagnostics.operator import device_offline\n"
        "from ..gateway import gateway_db\n"
        "def f():\n"
        "    import aiops_diagnostics.execution.scoped_agent_runner\n"
        "    from aiops_diagnostics.dify import adapter\n"
        "    from aiops_diagnostics.health import health_report\n",
        encoding="utf-8",
    )
    hits = _scan_data_layer_violations(pkg)
    assert any("operator" in item for item in hits)
    assert any("gateway" in item for item in hits)
    assert any("execution.scoped_agent_runner" in item for item in hits)
    assert any("dify" in item for item in hits)
    assert "data/bad.py:6 -> aiops_diagnostics.health" in hits


def test_s1b_read_and_operator_layers_have_zero_s1a_imports() -> None:
    """``S1b``（``operator``/``health``/``data``）对 ``S1a`` 导入边严格为 0（ADR-0400）。"""
    for area in S1B_PACKAGES:
        assert (PACKAGE_ROOT / area).is_dir(), f"S1b 域目录缺失: {area}"
    violations = _scan_s1b_to_s1a_violations(PACKAGE_ROOT)
    assert violations == [], "S1b 域出现禁止的 S1a 跨流导入（违反 ADR-0400 正交域隔离）：\n" + "\n".join(
        violations
    )


def test_s1b_to_s1a_scanner_catches_cross_stream_imports(tmp_path: Path) -> None:
    """自证 ``S1b ↛ S1a`` 扫描器能检出 ``operator``/``health``/``data`` 对 ``S1a`` 的绝对/相对/延迟导入。"""
    pkg = tmp_path / "aiops_diagnostics"
    for area in S1B_PACKAGES:
        (pkg / area).mkdir(parents=True)
        (pkg / area / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "operator" / "good.py").write_text(
        "from aiops_diagnostics.common.scalar_rules import readable_time\n",
        encoding="utf-8",
    )
    assert _scan_s1b_to_s1a_violations(pkg) == []

    (pkg / "operator" / "bad.py").write_text(
        "from aiops_diagnostics.consumer.presentation import readable_time\n",
        encoding="utf-8",
    )
    (pkg / "health" / "bad.py").write_text(
        "from ..knowledge import knowledge_retrieval\n",
        encoding="utf-8",
    )
    (pkg / "data" / "bad.py").write_text(
        "def f():\n    import aiops_diagnostics.conversation.conversation_store\n",
        encoding="utf-8",
    )
    hits = _scan_s1b_to_s1a_violations(pkg)
    assert any("operator/bad.py" in item and "consumer.presentation" in item for item in hits)
    assert any("health/bad.py" in item and "knowledge" in item for item in hits)
    assert any("data/bad.py" in item and "conversation.conversation_store" in item for item in hits)
