"""单命令版本准备工具 `tools/content/prepare_release.py` 单元测试与集成门禁（ADR-0382）。"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from aiops_diagnostics.gateway import user_ingress_manifest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "content" / "prepare_release.py"


def _load_tool():
    """按路径加载 `tools/content/prepare_release.py`（`tools/` 不是安装态包）。"""
    spec = importlib.util.spec_from_file_location("prepare_release", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool():
    return _load_tool()


def _build_minimal_repo(
    root: Path,
    *,
    version: str = "1.44.0",
    release_notes_versions: tuple[str, ...] = ("1.44.0",),
    include_ingress: bool = True,
) -> Path:
    """在 `tmp_path` 下构造完整最小仓库夹具，含多包 `uv.lock` 与真实用户入口模板。"""
    (root / "VERSION").write_text(f"{version}\n", encoding="utf-8")

    (root / "pyproject.toml").write_text(
        f"""[build-system]
requires = ["hatchling>=1.27"]
build-backend = "hatchling.build"

[project]
name = "aiops-diagnostics"
version = "{version}"  # 保留行尾注释
description = \"\"\"
[project]
version = "0.0.0"
\"\"\"
requires-python = ">=3.11"
dependencies = [
  "fastapi>=0.115,<1",
  "pyyaml>=6,<7",
]

[project.scripts]
aiops-gateway = "aiops_diagnostics.gateway_server:main"

[tool.example]
version = "{version}"
""",
        encoding="utf-8",
    )

    init_file = root / "src" / "aiops_diagnostics" / "__init__.py"
    init_file.parent.mkdir(parents=True, exist_ok=True)
    init_file.write_text(
        f'"""Read-only charging order diagnostics."""\n\n'
        f"# 保持工作树裸 semver 注释不变\n"
        f'__version__ = "{version}"\n',
        encoding="utf-8",
    )

    # 刻意放置多个第三方包（含与旧版本号相同的第三方包），确保只改 aiops-diagnostics 块
    (root / "uv.lock").write_text(
        f"""version = 1
revision = 3
requires-python = ">=3.11"

[[package]]
name = "aaa-before-pkg"
version = "{version}"
source = {{ registry = "https://pypi.org/simple" }}

[[package]]
name = "aiops-diagnostics"
version = "{version}"
source = {{ editable = "." }}
dependencies = [
    {{ name = "fastapi" }},
    {{ name = "pyyaml" }},
]

[package.metadata]
requires-dist = [
    {{ name = "fastapi", specifier = ">=0.115,<1" }},
    {{ name = "pyyaml", specifier = ">=6,<7" }},
]

[[package]]
name = "fastapi"
version = "0.115.6"
source = {{ registry = "https://pypi.org/simple" }}

[[package]]
name = "zzz-same-old-version"
version = "{version}"
source = {{ registry = "https://pypi.org/simple" }}
""",
        encoding="utf-8",
    )

    notes_parts = ["# 发布说明\n"]
    for ver in release_notes_versions:
        notes_parts.append(f"\n## [{ver}] - 2026-11-29\n\n### Changed\n- 面向用户的变更说明（{ver}）。\n")
    (root / "RELEASE-NOTES.md").write_text("".join(notes_parts), encoding="utf-8")

    if include_ingress:
        nginx_dir = root / "ops" / "nginx"
        nginx_dir.mkdir(parents=True, exist_ok=True)
        (nginx_dir / "environment-user-ingress-routes.txt").write_text(
            user_ingress_manifest.render_routes_txt(),
            encoding="utf-8",
        )
        (nginx_dir / "environment-user-ingress.conf").write_text(
            user_ingress_manifest.render_nginx_conf(),
            encoding="utf-8",
        )

    return root


@pytest.mark.parametrize(
    "bad_version",
    [
        "v1.2.3",
        "1.02.3",
        "01.2.3",
        "1.2.03",
        "1.2",
        "1.2.3.4",
        "1.2.3-rc.1",
        "1.2.3+abc123",
        "1.2.3\n",
        " 1.2.3 ",
        "",
        "abc",
    ],
)
def test_invalid_semver_is_rejected_in_api_and_cli(
    tool, tmp_path: Path, bad_version: str, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _build_minimal_repo(tmp_path, version="1.44.0", release_notes_versions=("1.44.0",))
    before_version = (repo / "VERSION").read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="裸 SemVer"):
        tool.validate_semver(bad_version)

    rc = tool.main(["--root", str(repo), "--version", bad_version, "--write"])
    captured = capsys.readouterr()
    assert rc != 0
    assert "非法版本号" in captured.err
    assert (repo / "VERSION").read_text(encoding="utf-8") == before_version


def test_write_atomically_syncs_all_four_files_and_preserves_other_packages(
    tool, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _build_minimal_repo(
        tmp_path,
        version="1.44.0",
        release_notes_versions=("1.45.0", "1.44.0"),
        include_ingress=True,
    )

    rc = tool.main(["--root", str(repo), "--version", "1.45.0", "--write", "--json"])
    captured = capsys.readouterr()
    assert rc == 0, captured.err

    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["mode"] == "write"
    assert payload["version"] == "1.45.0"
    assert set(payload["changed_files"]) == {
        "VERSION",
        "pyproject.toml",
        "src/aiops_diagnostics/__init__.py",
        "uv.lock",
    }

    # 1. VERSION 精确写入含末尾换行
    assert (repo / "VERSION").read_text(encoding="utf-8") == "1.45.0\n"

    # 2. pyproject.toml 只改 [project].version，保留注释、多行描述、依赖与 [tool.example]
    pyproject_text = (repo / "pyproject.toml").read_text(encoding="utf-8")
    pyproject_data = tomllib.loads(pyproject_text)
    assert pyproject_data["project"]["version"] == "1.45.0"
    assert pyproject_data["project"]["dependencies"] == ["fastapi>=0.115,<1", "pyyaml>=6,<7"]
    assert pyproject_data["tool"]["example"]["version"] == "1.44.0"
    assert "# 保留行尾注释" in pyproject_text
    assert 'version = "0.0.0"' in pyproject_text

    # 3. __init__.py 精确替换 __version__ 且保留注释
    init_text = (repo / "src" / "aiops_diagnostics" / "__init__.py").read_text(encoding="utf-8")
    assert '__version__ = "1.45.0"' in init_text
    assert "# 保持工作树裸 semver 注释不变" in init_text

    # 4. uv.lock 仅改 aiops-diagnostics，顶层 version = 1 与所有第三方依赖版本逐项不变
    lock_data = tomllib.loads((repo / "uv.lock").read_text(encoding="utf-8"))
    assert lock_data["version"] == 1
    pkg_versions = {pkg["name"]: pkg["version"] for pkg in lock_data["package"]}
    assert pkg_versions == {
        "aaa-before-pkg": "1.44.0",
        "aiops-diagnostics": "1.45.0",
        "fastapi": "0.115.6",
        "zzz-same-old-version": "1.44.0",
    }

    # 同步后 --check（以及省略模式的默认 --check）返回 0
    assert tool.main(["--root", str(repo), "--version", "1.45.0", "--check"]) == 0
    assert tool.main(["--root", str(repo), "--version", "1.45.0"]) == 0

    # 再次 --write 具幂等性，不再改写文件
    capsys.readouterr()
    rc_again = tool.main(["--root", str(repo), "--version", "1.45.0", "--write", "--json"])
    payload_again = json.loads(capsys.readouterr().out)
    assert rc_again == 0
    assert payload_again["changed_files"] == []


def test_missing_release_notes_section_fails_closed_without_mutating_files(
    tool, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _build_minimal_repo(
        tmp_path,
        version="1.44.0",
        release_notes_versions=("1.44.0",),
        include_ingress=True,
    )
    # 即使代码围栏里出现 `## [1.45.0]` 示例，也不应被当作正式章节放行
    notes_path = repo / "RELEASE-NOTES.md"
    original_notes = notes_path.read_text(encoding="utf-8") + "\n```markdown\n## [1.45.0] - 2026-11-29\n```\n"
    notes_path.write_text(original_notes, encoding="utf-8")

    snapshots = {
        rel: (repo / rel).read_text(encoding="utf-8")
        for rel in (
            "VERSION",
            "pyproject.toml",
            "src/aiops_diagnostics/__init__.py",
            "uv.lock",
            "RELEASE-NOTES.md",
        )
    }

    rc_write = tool.main(["--root", str(repo), "--version", "1.45.0", "--write"])
    captured = capsys.readouterr()
    assert rc_write != 0
    assert "RELEASE-NOTES.md" in captured.err
    assert "## [1.45.0]" in captured.err
    assert "绝不自动编造" in captured.err

    # 严禁留下半成品或自动写入发布说明
    for rel, expected_text in snapshots.items():
        assert (repo / rel).read_text(encoding="utf-8") == expected_text

    # --check 同样返回非零
    rc_check = tool.main(["--root", str(repo), "--version", "1.45.0", "--check"])
    assert rc_check != 0


@pytest.mark.parametrize(
    ("drift_target", "expected_item_name"),
    [
        ("VERSION", "VERSION"),
        ("pyproject.toml", "pyproject.toml"),
        ("src/aiops_diagnostics/__init__.py", "src/aiops_diagnostics/__init__.py"),
        ("uv.lock", "uv.lock"),
        ("RELEASE-NOTES.md", "RELEASE-NOTES.md"),
        ("ops/nginx/environment-user-ingress.conf", "user_ingress_manifest"),
        ("ops/nginx/environment-user-ingress-routes.txt", "user_ingress_manifest"),
    ],
)
def test_check_fails_when_any_single_file_drifts(
    tool, tmp_path: Path, drift_target: str, expected_item_name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _build_minimal_repo(
        tmp_path,
        version="1.45.0",
        release_notes_versions=("1.45.0",),
        include_ingress=True,
    )
    assert tool.main(["--root", str(repo), "--version", "1.45.0", "--check"]) == 0
    capsys.readouterr()

    target_path = repo / drift_target
    if drift_target == "VERSION":
        target_path.write_text("1.44.9\n", encoding="utf-8")
    elif drift_target == "pyproject.toml":
        target_path.write_text(
            target_path.read_text(encoding="utf-8").replace('version = "1.45.0"', 'version = "1.44.9"', 1),
            encoding="utf-8",
        )
    elif drift_target == "src/aiops_diagnostics/__init__.py":
        updated_init = target_path.read_text(encoding="utf-8").replace(
            '__version__ = "1.45.0"',
            '__version__ = "1.44.9"',
        )
        target_path.write_text(updated_init, encoding="utf-8")
    elif drift_target == "uv.lock":
        target_path.write_text(
            target_path.read_text(encoding="utf-8").replace(
                'name = "aiops-diagnostics"\nversion = "1.45.0"',
                'name = "aiops-diagnostics"\nversion = "1.44.9"',
            ),
            encoding="utf-8",
        )
    elif drift_target == "RELEASE-NOTES.md":
        target_path.write_text("# 发布说明\n\n## [1.44.9] - 2026-11-28\n", encoding="utf-8")
    else:
        target_path.write_text("# drifted ingress\n", encoding="utf-8")

    rc = tool.main(["--root", str(repo), "--version", "1.45.0", "--check", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc != 0
    assert payload["ok"] is False
    failed = {
        item["name"]: item["status"] for item in payload["items"] if item["status"] not in {"ok", "skipped"}
    }
    assert expected_item_name in failed


def test_skip_ingress_check_flag_allows_omitting_nginx_files(tool, tmp_path: Path) -> None:
    repo = _build_minimal_repo(
        tmp_path,
        version="1.44.0",
        release_notes_versions=("1.45.0", "1.44.0"),
        include_ingress=False,
    )
    # 未跳过时因缺失 ops/nginx 文件拒绝写入与核验
    assert tool.main(["--root", str(repo), "--version", "1.45.0", "--write"]) != 0
    assert (repo / "VERSION").read_text(encoding="utf-8") == "1.44.0\n"

    # 显式 --skip-ingress-check 后写入与核验均通过
    assert tool.main(["--root", str(repo), "--version", "1.45.0", "--write", "--skip-ingress-check"]) == 0
    assert tool.main(["--root", str(repo), "--version", "1.45.0", "--check", "--skip-ingress-check"]) == 0


def test_atomic_write_rolls_back_earlier_files_on_mid_flight_error(
    tool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _build_minimal_repo(
        tmp_path,
        version="1.44.0",
        release_notes_versions=("1.45.0", "1.44.0"),
        include_ingress=True,
    )
    real_write_single = tool._atomic_write_single
    call_count = 0

    def _flaky_write_single(path: Path, content: str, mode: int) -> None:
        nonlocal call_count
        call_count += 1
        if call_count == 3:
            raise OSError("simulated disk full on 3rd file")
        real_write_single(path, content, mode)

    monkeypatch.setattr(tool, "_atomic_write_single", _flaky_write_single)

    with pytest.raises(OSError, match="simulated disk full"):
        tool.write_release(repo, "1.45.0")

    # 前两个已写入文件已被回滚为 1.44.0，且没有残留临时文件
    assert (repo / "VERSION").read_text(encoding="utf-8") == "1.44.0\n"
    assert tool.read_pyproject_version((repo / "pyproject.toml").read_text(encoding="utf-8")) == "1.44.0"
    assert (
        tool.read_package_init_version(
            (repo / "src" / "aiops_diagnostics" / "__init__.py").read_text(encoding="utf-8")
        )
        == "1.44.0"
    )
    assert tool.read_uv_lock_version((repo / "uv.lock").read_text(encoding="utf-8")) == "1.44.0"
    leftover_tmp = list(repo.rglob("*.tmp"))
    assert leftover_tmp == []


def test_check_and_write_flags_are_mutually_exclusive(tool, tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exc_info:
        tool.main(["--root", str(tmp_path), "--version", "1.45.0", "--check", "--write"])
    assert exc_info.value.code != 0


def test_real_repository_passes_check_including_ingress_alignment(tool) -> None:
    current_version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()

    report = tool.check_release(ROOT, current_version, skip_ingress_check=False)
    assert report.ok is True, report.to_dict()
    assert all(item.status == "ok" for item in report.items), report.to_dict()

    completed = subprocess.run(
        [sys.executable, str(SCRIPT), "--version", current_version, "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    assert "结果=通过" in completed.stdout


def test_write_against_real_repo_snapshot_makes_surgical_single_line_diffs(tool, tmp_path: Path) -> None:
    """将真实仓库 4 处版本文件、RELEASE-NOTES 与入口文件复制到临时目录，验证真实 uv.lock 仅改 1 行。"""
    relpaths = (
        Path("VERSION"),
        Path("pyproject.toml"),
        Path("src/aiops_diagnostics/__init__.py"),
        Path("uv.lock"),
        Path("RELEASE-NOTES.md"),
        Path("ops/nginx/environment-user-ingress-routes.txt"),
        Path("ops/nginx/environment-user-ingress.conf"),
    )
    originals: dict[Path, str] = {}
    for rel in relpaths:
        src = ROOT / rel
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        content = src.read_text(encoding="utf-8")
        dst.write_text(content, encoding="utf-8")
        originals[rel] = content

    # 在临时副本中追加目标版本发布说明
    notes_dst = tmp_path / "RELEASE-NOTES.md"
    notes_dst.write_text(
        originals[Path("RELEASE-NOTES.md")]
        + "\n## [9.9.9] - 2026-11-29\n\n### Added\n- 临时夹具回归验证条目。\n",
        encoding="utf-8",
    )

    report = tool.write_release(tmp_path, "9.9.9", skip_ingress_check=False)
    assert report.ok is True, report.to_dict()
    assert set(report.changed_files) == {
        "VERSION",
        "pyproject.toml",
        "src/aiops_diagnostics/__init__.py",
        "uv.lock",
    }

    for rel in (
        Path("VERSION"),
        Path("pyproject.toml"),
        Path("src/aiops_diagnostics/__init__.py"),
        Path("uv.lock"),
    ):
        before_lines = originals[rel].splitlines(keepends=True)
        after_lines = (tmp_path / rel).read_text(encoding="utf-8").splitlines(keepends=True)
        assert len(before_lines) == len(after_lines)
        changed_lines = [
            (idx + 1, b, a)
            for idx, (b, a) in enumerate(zip(before_lines, after_lines, strict=True))
            if b != a
        ]
        assert len(changed_lines) == 1, f"{rel} 应当仅改动 1 行，实际：{changed_lines}"

    check_report = tool.check_release(tmp_path, "9.9.9", skip_ingress_check=False)
    assert check_report.ok is True, check_report.to_dict()
