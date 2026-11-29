#!/usr/bin/env python3
"""单命令版本准备与一致性检查工具（ADR-0382）。

职责：
- 校验目标版本号为严格裸 SemVer（`MAJOR.MINOR.PATCH`，不含 `v` 前缀或前导零）；
- 在 `--write` 模式下，先于内存中完成全量预检与内容渲染，再原子同步 4 处版本号：
  1. `VERSION`（`<version>\n`）
  2. `pyproject.toml` 的 `[project].version`
  3. `src/aiops_diagnostics/__init__.py` 的 `__version__`
  4. `uv.lock` 中 `name = "aiops-diagnostics"` 对应 `[[package]]` 块的 `version`
- 核验 `RELEASE-NOTES.md` 已由人撰写对应 `## [<version>]` 章节（缺失即 fail-closed 报错，绝不自动编造）；
- 默认核验 `ops/nginx/environment-user-ingress.conf` 与 `ops/nginx/environment-user-ingress-routes.txt`
  与 `user_ingress_manifest` 单一真源完全一致（可用 `--skip-ingress-check` 显式跳过）。
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import datetime
import json
import os
import re
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[2]
_SRC_DIR = str(DEFAULT_REPO_ROOT / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from aiops_diagnostics.gateway import user_ingress_manifest  # noqa: E402

PACKAGE_NAME = "aiops-diagnostics"
SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\Z")

VERSION_RELPATH = Path("VERSION")
PYPROJECT_RELPATH = Path("pyproject.toml")
PACKAGE_INIT_RELPATH = Path("src") / "aiops_diagnostics" / "__init__.py"
UV_LOCK_RELPATH = Path("uv.lock")
RELEASE_NOTES_RELPATH = Path("RELEASE-NOTES.md")
INGRESS_ROUTES_RELPATH = Path("ops") / "nginx" / "environment-user-ingress-routes.txt"
INGRESS_CONF_RELPATH = Path("ops") / "nginx" / "environment-user-ingress.conf"

_INIT_VERSION_LINE_RE = re.compile(r'^__version__ = "([^"]+)"$')
_TOML_ARRAY_TABLE_RE = re.compile(r"^[ \t]*\[\[\s*(.+?)\s*\]\][ \t]*(?:#.*)?$")
_TOML_TABLE_RE = re.compile(r"^[ \t]*\[\s*(.+?)\s*\][ \t]*(?:#.*)?$")
_TOML_STRING_KV_RE = re.compile(
    r"^(?P<prefix>(?P<indent>[ \t]*)(?P<key>[A-Za-z0-9_-]+)[ \t]*=[ \t]*)"
    r'(?P<quote>"|\')'
    r"(?P<value>[^\"'\r\n]*)"
    r"(?P=quote)"
    r"(?P<suffix>[ \t]*(?:#[^\r\n]*)?)$"
)
_FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")


@dataclass(frozen=True)
class CheckItem:
    """单项核验或写入结果。"""

    name: str
    status: str  # "ok" | "updated" | "mismatch" | "error" | "skipped"
    detail: str
    actual: str | None = None
    expected: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "status": self.status,
            "detail": self.detail,
        }
        if self.actual is not None:
            payload["actual"] = self.actual
        if self.expected is not None:
            payload["expected"] = self.expected
        return payload


@dataclass(frozen=True)
class ReleasePrepReport:
    """版本准备/核验总报告。"""

    mode: str  # "check" | "write"
    version: str
    root: str
    ok: bool
    changed_files: tuple[str, ...]
    items: tuple[CheckItem, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "version": self.version,
            "root": self.root,
            "ok": self.ok,
            "changed_files": list(self.changed_files),
            "items": [item.to_dict() for item in self.items],
        }


@dataclass(frozen=True)
class _TomlScanState:
    multiline_delim: str | None = None
    bracket_depth: int = 0


def validate_semver(version: str) -> str:
    """校验裸 SemVer（MAJOR.MINOR.PATCH），非法时抛出 ValueError。"""
    if not isinstance(version, str) or not SEMVER_RE.fullmatch(version):
        raise ValueError(
            f"非法版本号 {version!r}：必须是裸 SemVer（MAJOR.MINOR.PATCH，禁止 v 前缀、前导零或附加后缀）"
        )
    return version


def _split_line_ending(line: str) -> tuple[str, str]:
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n"):
        return line[:-1], "\n"
    return line, ""


def _advance_toml_scan(line_body: str, state: _TomlScanState) -> _TomlScanState:
    """跟踪跨行 TOML 多行字符串与嵌套括号深度，防止误匹配字符串或数组内文本。"""
    i = 0
    n = len(line_body)
    delim = state.multiline_delim
    depth = state.bracket_depth
    while i < n:
        if delim is not None:
            if delim == '"""' and line_body[i] == "\\":
                i += 2
                continue
            if line_body.startswith(delim, i):
                quote_char = delim[0]
                run = 0
                while i + run < n and line_body[i + run] == quote_char:
                    run += 1
                i += min(run, 5)
                delim = None
                continue
            i += 1
            continue

        ch = line_body[i]
        if ch == "#":
            break
        if line_body.startswith('"""', i):
            delim = '"""'
            i += 3
            continue
        if line_body.startswith("'''", i):
            delim = "'''"
            i += 3
            continue
        if ch == '"':
            i += 1
            while i < n:
                if line_body[i] == "\\":
                    i += 2
                    continue
                if line_body[i] == '"':
                    i += 1
                    break
                i += 1
            continue
        if ch == "'":
            i += 1
            while i < n:
                if line_body[i] == "'":
                    i += 1
                    break
                i += 1
            continue
        if ch in "[{":
            depth += 1
        elif ch in "]}":
            depth = max(0, depth - 1)
        i += 1
    return _TomlScanState(multiline_delim=delim, bracket_depth=depth)


def _parse_toml_header(line_body: str) -> tuple[str, str] | None:
    """解析顶层 TOML 表头，返回 `("array_table" | "table", 规范化表名)`。"""
    array_match = _TOML_ARRAY_TABLE_RE.match(line_body)
    if array_match:
        normalized = ".".join(part.strip() for part in array_match.group(1).split("."))
        return ("array_table", normalized)
    table_match = _TOML_TABLE_RE.match(line_body)
    if table_match:
        normalized = ".".join(part.strip() for part in table_match.group(1).split("."))
        return ("table", normalized)
    return None


def read_version_file(text: str) -> str:
    """读取并校验 `VERSION` 文件内容，返回裸版本号字符串。"""
    raw, _ = _split_line_ending(text)
    if "\n" in raw or "\r" in raw or not raw or raw != raw.strip():
        raise ValueError(f"VERSION 文件格式异常：应仅含单行裸版本号，实际内容为 {text!r}")
    return raw


def render_version_file(version: str) -> str:
    """生成规范化的 `VERSION` 文件内容（含末尾换行）。"""
    validate_semver(version)
    return f"{version}\n"


def read_pyproject_version(text: str) -> str:
    """读取 `pyproject.toml` 中的 `[project].version`。"""
    data = tomllib.loads(text)
    project = data.get("project")
    if not isinstance(project, dict) or not isinstance(project.get("version"), str):
        raise ValueError("pyproject.toml 缺少字符串类型的 [project].version 字段")
    return project["version"]


def rewrite_pyproject_toml(text: str, version: str) -> str:
    """精确替换 `pyproject.toml` `[project]` 段内的 `version` 行，保留其余内容逐字节不变。"""
    validate_semver(version)
    original_data = tomllib.loads(text)
    read_pyproject_version(text)

    lines = text.splitlines(keepends=True)
    out: list[str] = []
    state = _TomlScanState()
    current_header: tuple[str, str] | None = None
    replaced = 0

    for line in lines:
        body, eol = _split_line_ending(line)
        at_top_level = state.multiline_delim is None and state.bracket_depth == 0
        if at_top_level:
            header = _parse_toml_header(body)
            if header is not None:
                current_header = header
                out.append(line)
                state = _advance_toml_scan(body, state)
                continue
            if current_header == ("table", "project"):
                kv_match = _TOML_STRING_KV_RE.match(body)
                if kv_match and kv_match.group("key") == "version":
                    out.append(f'{kv_match.group("prefix")}"{version}"{kv_match.group("suffix")}{eol}')
                    replaced += 1
                    state = _advance_toml_scan(body, state)
                    continue
        out.append(line)
        state = _advance_toml_scan(body, state)

    if replaced != 1:
        raise ValueError(
            f"pyproject.toml 的 [project] 段应当恰好包含 1 行可替换的 version 声明，实际匹配 {replaced} 行"
        )

    updated = "".join(out)
    new_data = tomllib.loads(updated)
    expected_data = copy.deepcopy(original_data)
    expected_data["project"]["version"] = version
    if new_data != expected_data:
        raise ValueError("重写 pyproject.toml 后检测到非预期结构变化，已拒绝写入")
    return updated


def read_package_init_version(text: str) -> str:
    """读取 `src/aiops_diagnostics/__init__.py` 中唯一一行 `__version__`。"""
    matches: list[str] = []
    for line in text.splitlines():
        match = _INIT_VERSION_LINE_RE.match(line)
        if match:
            matches.append(match.group(1))
    if len(matches) != 1:
        raise ValueError(
            f'{PACKAGE_INIT_RELPATH} 应当恰好包含 1 行 `__version__ = "..."`，实际找到 {len(matches)} 行'
        )
    return matches[0]


def rewrite_package_init(text: str, version: str) -> str:
    """精确替换 `src/aiops_diagnostics/__init__.py` 中的 `__version__` 声明。"""
    validate_semver(version)
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    replaced = 0
    for line in lines:
        body, eol = _split_line_ending(line)
        if _INIT_VERSION_LINE_RE.match(body):
            out.append(f'__version__ = "{version}"{eol}')
            replaced += 1
        else:
            out.append(line)
    if replaced != 1:
        raise ValueError(
            f'{PACKAGE_INIT_RELPATH} 应当恰好包含 1 行 `__version__ = "..."`，实际匹配 {replaced} 行'
        )
    updated = "".join(out)
    if read_package_init_version(updated) != version:
        raise ValueError(f"重写 {PACKAGE_INIT_RELPATH} 后版本号回读校验失败")
    return updated


def read_uv_lock_version(text: str, *, package_name: str = PACKAGE_NAME) -> str:
    """读取 `uv.lock` 中指定本项目包的 `version`。"""
    data = tomllib.loads(text)
    packages = data.get("package")
    if not isinstance(packages, list):
        raise ValueError("uv.lock 缺少 [[package]] 列表")
    matches = [pkg for pkg in packages if isinstance(pkg, dict) and pkg.get("name") == package_name]
    if len(matches) != 1:
        raise ValueError(
            f"uv.lock 中 name = {package_name!r} 的 [[package]] 块应当恰好为 1 个，实际找到 {len(matches)} 个"
        )
    declared = matches[0].get("version")
    if not isinstance(declared, str):
        raise ValueError(f"uv.lock 中 {package_name!r} 缺少字符串类型的 version 字段")
    return declared


def rewrite_uv_lock(text: str, version: str, *, package_name: str = PACKAGE_NAME) -> str:
    """仅替换 `uv.lock` 中 `name = <package_name>` 对应 `[[package]]` 块的 `version` 行。"""
    validate_semver(version)
    original_data = tomllib.loads(text)
    read_uv_lock_version(text, package_name=package_name)

    lines = text.splitlines(keepends=True)
    state = _TomlScanState()
    current_header: tuple[str, str] | None = None

    # 将每个顶层 [[package]] 块（不含其后的 [package.*] 子表）收拢为行号列表
    package_blocks: list[list[int]] = []
    for idx, line in enumerate(lines):
        body, _ = _split_line_ending(line)
        at_top_level = state.multiline_delim is None and state.bracket_depth == 0
        if at_top_level:
            header = _parse_toml_header(body)
            if header is not None:
                current_header = header
                if header == ("array_table", "package"):
                    package_blocks.append([])
                state = _advance_toml_scan(body, state)
                continue
            if current_header == ("array_table", "package") and package_blocks:
                package_blocks[-1].append(idx)
        state = _advance_toml_scan(body, state)

    target_version_line_indices: list[int] = []
    matched_blocks = 0
    for block_indices in package_blocks:
        block_name: str | None = None
        block_version_lines: list[int] = []
        for idx in block_indices:
            body, _ = _split_line_ending(lines[idx])
            kv_match = _TOML_STRING_KV_RE.match(body)
            if not kv_match:
                continue
            key = kv_match.group("key")
            if key == "name":
                block_name = kv_match.group("value")
            elif key == "version":
                block_version_lines.append(idx)
        if block_name == package_name:
            matched_blocks += 1
            if len(block_version_lines) != 1:
                raise ValueError(
                    f"uv.lock 中 {package_name!r} 的 [[package]] 块应当恰好有 1 行 version，"
                    f"实际找到 {len(block_version_lines)} 行"
                )
            target_version_line_indices.append(block_version_lines[0])

    if matched_blocks != 1 or len(target_version_line_indices) != 1:
        raise ValueError(
            f"uv.lock 中应当恰好定位到 1 个 {package_name!r} 的 [[package]] 块，实际匹配 {matched_blocks} 个"
        )

    target_idx = target_version_line_indices[0]
    target_body, target_eol = _split_line_ending(lines[target_idx])
    kv_match = _TOML_STRING_KV_RE.match(target_body)
    if kv_match is None or kv_match.group("key") != "version":
        raise ValueError(f"uv.lock 目标行（第 {target_idx + 1} 行）不是有效的 version 声明")

    out = list(lines)
    out[target_idx] = f'{kv_match.group("prefix")}"{version}"{kv_match.group("suffix")}{target_eol}'
    updated = "".join(out)

    new_data = tomllib.loads(updated)
    expected_data = copy.deepcopy(original_data)
    for pkg in expected_data.get("package", []):
        if isinstance(pkg, dict) and pkg.get("name") == package_name:
            pkg["version"] = version
    if new_data != expected_data:
        raise ValueError("重写 uv.lock 后检测到非预期结构或第三方依赖版本变化，已拒绝写入")
    return updated


def find_release_notes_heading(text: str, version: str) -> str | None:
    """在 `RELEASE-NOTES.md` 中查找目标版本章节标题（`## [X.Y.Z]` 或 `## [X.Y.Z] - YYYY-MM-DD`）。"""
    validate_semver(version)
    heading_re = re.compile(rf"^## \[{re.escape(version)}\](?:\s+-\s+(?P<date>\d{{4}}-\d{{2}}-\d{{2}}))?\s*$")
    active_fence: str | None = None
    for raw_line in text.splitlines():
        fence_match = _FENCE_RE.match(raw_line)
        if fence_match:
            marker = fence_match.group(1)
            if active_fence is None:
                active_fence = marker[0] * len(marker)
            elif marker[0] == active_fence[0] and len(marker) >= len(active_fence):
                active_fence = None
            continue
        if active_fence is not None:
            continue
        match = heading_re.match(raw_line)
        if not match:
            continue
        date_str = match.group("date")
        if date_str is not None:
            try:
                datetime.date.fromisoformat(date_str)
            except ValueError:
                continue
        return raw_line.strip()
    return None


def check_user_ingress_alignment(repo_root: Path) -> CheckItem:
    """校验客户环境用户 Nginx 入口配置与 `user_ingress_manifest` 渲染输出完全一致。"""
    expected_routes = user_ingress_manifest.render_routes_txt()
    expected_conf = user_ingress_manifest.render_nginx_conf()

    routes_path = repo_root / INGRESS_ROUTES_RELPATH
    conf_path = repo_root / INGRESS_CONF_RELPATH

    problems: list[str] = []
    for rel, path, expected in (
        (INGRESS_ROUTES_RELPATH, routes_path, expected_routes),
        (INGRESS_CONF_RELPATH, conf_path, expected_conf),
    ):
        if not path.is_file():
            problems.append(f"缺失 {rel}")
        elif path.read_text(encoding="utf-8") != expected:
            problems.append(f"已漂移 {rel}")

    if problems:
        return CheckItem(
            name="user_ingress_manifest",
            status="mismatch",
            detail=(
                "客户环境用户入口与 public_openapi.OPERATIONS 不一致（"
                + "；".join(problems)
                + "）；请运行 `uv run python -m aiops_diagnostics.gateway.user_ingress_manifest --write`"
            ),
        )
    return CheckItem(
        name="user_ingress_manifest",
        status="ok",
        detail=f"{INGRESS_ROUTES_RELPATH} 与 {INGRESS_CONF_RELPATH} 与单一真源完全一致",
    )


def _check_release_notes(repo_root: Path, version: str) -> CheckItem:
    notes_path = repo_root / RELEASE_NOTES_RELPATH
    if not notes_path.is_file():
        return CheckItem(
            name=str(RELEASE_NOTES_RELPATH),
            status="error",
            detail=(
                f"缺失 {RELEASE_NOTES_RELPATH}；按规则每次修改 VERSION 的 PR 必须在同 PR "
                f"撰写面向用户的 `## [{version}] - YYYY-MM-DD` 章节（本工具不会自动编造发布说明）"
            ),
            expected=f"## [{version}] - YYYY-MM-DD",
        )
    heading = find_release_notes_heading(notes_path.read_text(encoding="utf-8"), version)
    if heading is None:
        return CheckItem(
            name=str(RELEASE_NOTES_RELPATH),
            status="mismatch",
            detail=(
                f"{RELEASE_NOTES_RELPATH} 缺少 `## [{version}]` 章节；按规则每次修改 VERSION 的 PR "
                f"必须在同 PR 由人撰写面向用户的 `## [{version}] - YYYY-MM-DD` 发布说明，绝不自动编造"
            ),
            expected=f"## [{version}] - YYYY-MM-DD",
        )
    return CheckItem(
        name=str(RELEASE_NOTES_RELPATH),
        status="ok",
        detail=f"已包含目标版本发布说明章节：{heading}",
        actual=heading,
        expected=f"## [{version}]",
    )


def _atomic_write_single(path: Path, content: str, mode: int) -> None:
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def atomic_write_files(planned: list[tuple[Path, str, str]]) -> list[Path]:
    """原子写入多个文件；任一文件写入失败时回滚先前已替换的全部文件。"""
    written: list[tuple[Path, str, int]] = []
    changed: list[Path] = []
    try:
        for path, original_text, new_text in planned:
            if new_text == original_text:
                continue
            mode = path.stat().st_mode & 0o777
            _atomic_write_single(path, new_text, mode)
            written.append((path, original_text, mode))
            changed.append(path)
    except Exception:
        for rollback_path, original_text, mode in reversed(written):
            with contextlib.suppress(OSError):
                _atomic_write_single(rollback_path, original_text, mode)
        raise
    return changed


def check_release(
    repo_root: Path,
    version: str,
    *,
    skip_ingress_check: bool = False,
    package_name: str = PACKAGE_NAME,
) -> ReleasePrepReport:
    """只读核验 4 处版本号、`RELEASE-NOTES.md` 章节与 `user_ingress_manifest` 对齐。"""
    validate_semver(version)
    root = repo_root.resolve()
    items: list[CheckItem] = []

    version_specs = (
        (VERSION_RELPATH, read_version_file),
        (PYPROJECT_RELPATH, read_pyproject_version),
        (PACKAGE_INIT_RELPATH, read_package_init_version),
        (UV_LOCK_RELPATH, lambda text: read_uv_lock_version(text, package_name=package_name)),
    )
    for rel, reader in version_specs:
        path = root / rel
        if not path.is_file():
            items.append(
                CheckItem(
                    name=str(rel),
                    status="error",
                    detail=f"文件缺失：{rel}",
                    expected=version,
                )
            )
            continue
        try:
            actual = reader(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
            items.append(
                CheckItem(
                    name=str(rel),
                    status="error",
                    detail=f"读取或解析失败：{exc}",
                    expected=version,
                )
            )
            continue
        if actual != version:
            items.append(
                CheckItem(
                    name=str(rel),
                    status="mismatch",
                    detail=f"版本号不一致：当前为 {actual!r}，期望 {version!r}",
                    actual=actual,
                    expected=version,
                )
            )
        else:
            items.append(
                CheckItem(
                    name=str(rel),
                    status="ok",
                    detail=f"版本号一致：{actual}",
                    actual=actual,
                    expected=version,
                )
            )

    items.append(_check_release_notes(root, version))
    if skip_ingress_check:
        items.append(
            CheckItem(
                name="user_ingress_manifest",
                status="skipped",
                detail="已按 --skip-ingress-check 跳过客户环境用户入口对齐校验",
            )
        )
    else:
        items.append(check_user_ingress_alignment(root))

    ok = all(item.status in {"ok", "skipped"} for item in items)
    return ReleasePrepReport(
        mode="check",
        version=version,
        root=str(root),
        ok=ok,
        changed_files=(),
        items=tuple(items),
    )


def write_release(
    repo_root: Path,
    version: str,
    *,
    skip_ingress_check: bool = False,
    package_name: str = PACKAGE_NAME,
) -> ReleasePrepReport:
    """预检通过后原子同步 4 处版本号；任一预检失败时不修改磁盘任何文件。"""
    validate_semver(version)
    root = repo_root.resolve()
    planned: list[tuple[Path, str, str]] = []
    # 保持报告项按固定顺序输出：(rel, error_item | None, before_version | None)
    ordered_entries: list[tuple[Path, CheckItem | None, str | None]] = []
    preflight_failed = False

    rewrite_specs = (
        (VERSION_RELPATH, read_version_file, lambda _text: render_version_file(version)),
        (PYPROJECT_RELPATH, read_pyproject_version, lambda text: rewrite_pyproject_toml(text, version)),
        (PACKAGE_INIT_RELPATH, read_package_init_version, lambda text: rewrite_package_init(text, version)),
        (
            UV_LOCK_RELPATH,
            lambda text: read_uv_lock_version(text, package_name=package_name),
            lambda text: rewrite_uv_lock(text, version, package_name=package_name),
        ),
    )

    for rel, reader, rewriter in rewrite_specs:
        path = root / rel
        if not path.is_file():
            preflight_failed = True
            ordered_entries.append(
                (
                    rel,
                    CheckItem(
                        name=str(rel),
                        status="error",
                        detail=f"文件缺失，无法同步：{rel}",
                        expected=version,
                    ),
                    None,
                )
            )
            continue
        try:
            original_text = path.read_text(encoding="utf-8")
            before_version = reader(original_text)
            new_text = rewriter(original_text)
        except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
            preflight_failed = True
            ordered_entries.append(
                (
                    rel,
                    CheckItem(
                        name=str(rel),
                        status="error",
                        detail=f"预检失败：{exc}",
                        expected=version,
                    ),
                    None,
                )
            )
            continue
        planned.append((path, original_text, new_text))
        ordered_entries.append((rel, None, before_version))

    notes_item = _check_release_notes(root, version)
    if notes_item.status != "ok":
        preflight_failed = True

    if skip_ingress_check:
        ingress_item = CheckItem(
            name="user_ingress_manifest",
            status="skipped",
            detail="已按 --skip-ingress-check 跳过客户环境用户入口对齐校验",
        )
    else:
        ingress_item = check_user_ingress_alignment(root)
        if ingress_item.status != "ok":
            preflight_failed = True

    items: list[CheckItem] = []
    if preflight_failed:
        for rel, error_item, before_version in ordered_entries:
            if error_item is not None:
                items.append(error_item)
            else:
                items.append(
                    CheckItem(
                        name=str(rel),
                        status="skipped",
                        detail=f"因前置校验未通过，未写入文件（保持原版本 {before_version}）",
                        actual=before_version,
                        expected=version,
                    )
                )
        items.append(notes_item)
        items.append(ingress_item)
        return ReleasePrepReport(
            mode="write",
            version=version,
            root=str(root),
            ok=False,
            changed_files=(),
            items=tuple(items),
        )

    changed_paths = atomic_write_files(planned)
    changed_relpaths = tuple(str(path.relative_to(root)) for path in changed_paths)
    changed_set = set(changed_relpaths)

    for rel, _error_item, before_version in ordered_entries:
        rel_str = str(rel)
        if rel_str in changed_set:
            items.append(
                CheckItem(
                    name=rel_str,
                    status="updated",
                    detail=f"已原子同步：{before_version} -> {version}",
                    actual=version,
                    expected=version,
                )
            )
        else:
            items.append(
                CheckItem(
                    name=rel_str,
                    status="ok",
                    detail=f"已是目标版本，无需改动：{version}",
                    actual=version,
                    expected=version,
                )
            )

    items.append(notes_item)
    items.append(ingress_item)
    return ReleasePrepReport(
        mode="write",
        version=version,
        root=str(root),
        ok=True,
        changed_files=changed_relpaths,
        items=tuple(items),
    )


def format_report_text(report: ReleasePrepReport) -> str:
    """将报告格式化为清晰可读的逐项中文摘要。"""
    status_tags = {
        "ok": "OK",
        "updated": "UPDATED",
        "mismatch": "FAIL",
        "error": "ERROR",
        "skipped": "SKIP",
    }
    mode_label = "只读核验" if report.mode == "check" else "原子同步"
    result_label = "通过" if report.ok else "失败"
    lines = [
        f"[prepare_release] 模式={mode_label} 目标版本={report.version} 结果={result_label}",
        f"  仓库根：{report.root}",
    ]
    for item in report.items:
        tag = status_tags.get(item.status, item.status.upper())
        lines.append(f"  [{tag:<7}] {item.name}: {item.detail}")
    if report.changed_files:
        lines.append("  已变更文件：" + ", ".join(report.changed_files))
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="单命令版本准备工具：原子同步 4 处版本号并核验 RELEASE-NOTES.md 与用户入口对齐"
    )
    parser.add_argument(
        "--version",
        required=True,
        help="目标裸 SemVer 版本号（MAJOR.MINOR.PATCH，例如 1.45.0）",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--check",
        action="store_true",
        help="只读核验 4 处版本、RELEASE-NOTES.md 与 user_ingress_manifest（默认模式）",
    )
    mode_group.add_argument(
        "--write",
        action="store_true",
        help="预检通过后原子同步 4 处版本号（缺失 RELEASE-NOTES.md 目标章节时拒绝写入）",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_REPO_ROOT,
        help="目标仓库根目录（默认为当前仓库根，主要用于测试隔离）",
    )
    parser.add_argument(
        "--skip-ingress-check",
        action="store_true",
        help="跳过 ops/nginx/environment-user-ingress* 与 user_ingress_manifest 的一致性校验",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="以 JSON 格式输出结构化摘要报告",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        version = validate_semver(args.version)
    except ValueError as exc:
        if args.json:
            print(
                json.dumps(
                    {
                        "mode": "write" if args.write else "check",
                        "version": args.version,
                        "root": str(args.root.resolve()),
                        "ok": False,
                        "error": str(exc),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(f"[prepare_release] 错误：{exc}", file=sys.stderr)
        return 2

    try:
        if args.write:
            report = write_release(args.root, version, skip_ingress_check=args.skip_ingress_check)
        else:
            report = check_release(args.root, version, skip_ingress_check=args.skip_ingress_check)
    except OSError as exc:
        if args.json:
            print(
                json.dumps(
                    {
                        "mode": "write" if args.write else "check",
                        "version": version,
                        "root": str(args.root.resolve()),
                        "ok": False,
                        "error": f"文件读写失败（已尝试回滚）：{exc}",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(f"[prepare_release] 错误：文件读写失败（已尝试回滚）：{exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        stream = sys.stdout if report.ok else sys.stderr
        print(format_report_text(report), file=stream)
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
