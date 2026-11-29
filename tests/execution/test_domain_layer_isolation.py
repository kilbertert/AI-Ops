"""10 核心业务/基础包零 ``onboarding``/``admin``/控制面反向依赖 AST 永久回归锁（ADR-0384）。

静态 AST 守卫（覆盖顶层导入、相对导入与函数内延迟导入）：
1. ``{common, identity, data, health, conversation, knowledge, publication, consumer, operator, execution}``
   10 个核心包对 ``aiops_diagnostics.onboarding``、``aiops_diagnostics.admin``、
   ``aiops_diagnostics.gateway.routers`` 及 ``aiops_diagnostics.gateway.gateway_api``
   的导入边数必须严格为 **0**。
2. ``consumer/consumer_agent.py`` 与 ``consumer/consumer_trial.py`` 不得残留 ``.candidate`` 属性特判
   （停用候选逻辑须经 ``execution/turn_guard.py`` 的 ``TurnGuard`` 协议注入）。
3. ``gateway/routers/internal_callbacks.py`` 不得反向导入 ``aiops_diagnostics.onboarding``
   （前缀路由经注册式 ``CatalogueTokenDispatcher`` / ``ConsumerCallbackDispatcher`` 装配）。
4. 业务源码中除 ``gateway_store.py`` 自身兼容别名定义外，不得再调用 ``get_standard_diagnosis``
   （统一迁移至 ``get_async_job`` / ``get_ops_analysis_job`` / ``get_studio_trial_job``）。
"""

from __future__ import annotations

import ast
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
