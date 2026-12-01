"""CI 分档、路径路由与 LPT 分片契约回归测试（`.fleet-kit.json` `ci_gate` + `ci.yml`）。

同时验证：
1. 纯 Python 侧对 `.fleet-kit.json` `ci_gate` 配置与 `.github/workflows/ci.yml` 薄壳委托结构的确定性校验
   （在任意隔离容器或无外仓检出的环境均可运行）；
2. 当本机或 Actions 缓存存在统一 L0 CLI（`fleet-ci-gate` / `tp-ci-gate` / `packages/fleet_core/ci_gate.py`，
   或旧版 `packages/policy-gate/ci-gate.mjs`）时，直接运行真实 CLI 复核三点 diff、空 diff 回退与 LPT 均分，
   防止配置解释漂移。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
FLEET_CONFIG = REPO_ROOT / ".fleet-kit.json"


def _ci_gate_config() -> dict:
    config = json.loads(FLEET_CONFIG.read_text(encoding="utf-8"))
    assert "ci_gate" in config, ".fleet-kit.json 缺少 ci_gate 声明段"
    return config["ci_gate"]


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    normalized = pattern.strip().removeprefix("./")
    out = ["^"]
    i = 0
    while i < len(normalized):
        if normalized[i : i + 3] == "**/":
            out.append("(?:.+/)?")
            i += 3
        elif normalized[i : i + 3] == "/**":
            out.append("(?:/.*)?")
            i += 3
        elif normalized[i : i + 2] == "**":
            out.append(".*")
            i += 2
        elif normalized[i] == "*":
            out.append("[^/]*")
            i += 1
        elif normalized[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(normalized[i]))
            i += 1
    out.append("$")
    return re.compile("".join(out))


def _locate_ci_gate_cli() -> Path | None:
    candidates: list[Path] = []
    if env_bin := os.environ.get("FLEET_CI_GATE_BIN"):
        candidates.append(Path(env_bin))
    for binary in ("fleet-ci-gate", "tp-ci-gate"):
        if which := shutil.which(binary):
            candidates.append(Path(which))
    candidates.extend(
        [
            Path.home() / ".local" / "bin" / "fleet-ci-gate",
            REPO_ROOT.parent / "trendpower-sdlc" / ".venv" / "bin" / "fleet-ci-gate",
        ]
    )
    if runner_ws := os.environ.get("RUNNER_WORKSPACE"):
        action_root = Path(runner_ws).parent / "_actions" / "kilbertert" / "fleet-kit" / "v1"
        candidates.extend(
            [
                action_root / "packages" / "fleet_core" / "ci_gate.py",
                action_root / "packages" / "policy-gate" / "ci-gate.mjs",
            ]
        )
    candidates.extend(
        [
            REPO_ROOT.parent / "fleet-kit" / "packages" / "fleet_core" / "ci_gate.py",
            REPO_ROOT.parent / "fleet-kit" / "packages" / "policy-gate" / "ci-gate.mjs",
            Path.home() / "Projects" / "fleet-kit" / "packages" / "policy-gate" / "ci-gate.mjs",
        ]
    )
    for path in candidates:
        if path.exists():
            return path
    return None


def _ci_gate_cmd(cli: Path) -> list[str] | None:
    if cli.suffix == ".mjs":
        return ["node", str(cli)] if shutil.which("node") else None
    if cli.suffix == ".py":
        return [sys.executable, str(cli)]
    if os.access(cli, os.X_OK):
        return [str(cli)]
    return [sys.executable, str(cli)]


def _plan_local(changed: list[str], *, missing_refs: bool = False) -> dict:
    cfg = _ci_gate_config()
    route_names = list(cfg["routes"].keys())
    shards = list(range(1, cfg["sharding"]["shards"] + 1))
    if missing_refs or not changed:
        return {
            "tier": "full",
            "shards": shards,
            "routes": dict.fromkeys(route_names, True),
        }
    docs_res = [_glob_to_regex(g) for g in cfg["docs_globs"]]
    routes = {
        name: any(_glob_to_regex(g).match(path) for g in globs for path in changed)
        for name, globs in cfg["routes"].items()
    }
    if all(any(rx.match(path) for rx in docs_res) for path in changed):
        return {"tier": "docs", "shards": [1], "routes": routes}
    return {"tier": "full", "shards": shards, "routes": routes}


def _decide_outputs(changed: list[str], *, missing_refs: bool = False) -> dict:
    expected = _plan_local(changed, missing_refs=missing_refs)
    cli = _locate_ci_gate_cli()
    cmd = _ci_gate_cmd(cli) if cli is not None else None
    if cmd is not None:
        args = [*cmd, "--repo", str(REPO_ROOT), "--plan", "--json"]
        if not missing_refs:
            args.extend(["--paths", ",".join(changed)])
        result = subprocess.run(args, capture_output=True, text=True, check=False)
        assert result.returncode == 0, result.stdout + result.stderr
        actual = json.loads(result.stdout)
        assert actual["tier"] == expected["tier"]
        assert actual["shards"] == expected["shards"]
        assert actual["routes"] == expected["routes"]
        return actual
    return expected


@pytest.mark.parametrize(
    "changed",
    [
        ["docs/validation/2026-11-04-x.md"],
        ["docs/agents/env-41-runbook.md", "docs/开发进度/2026-11-04-x.md"],
        ["README.md"],
        ["docs/a.md", "CHANGELOG.md", "SOP.md"],
        ["llmdoc/dify/dify-execution-publishing.mdx"],
        [".spec/gateway/spec.md"],
        ["docs/a.md", "llmdoc/gateway/index.mdx", ".spec/root/spec.md"],
    ],
)
def test_documentation_only_changes_take_the_docs_tier(changed: list[str]) -> None:
    plan = _decide_outputs(changed)
    assert plan["tier"] == "docs"
    assert plan["shards"] == [1]


@pytest.mark.parametrize(
    "changed",
    [
        ["src/aiops_diagnostics/gateway/gateway_api.py"],
        ["tests/dify/test_dual_entry.py"],  # 改测试更要验证测试
        ["docs/a.md", "src/aiops_diagnostics/x.py"],  # 混合：只要有一个非文档就全量
        ["pyproject.toml"],
        ["docs/check.py"],  # docs 中可执行内容仍走全量
        ["docs/fixture.json"],
        ["ops/nginx/operator-h5.conf"],
        ["deploy/m2-live-03/checks.sh"],
        ["docsomething.py"],  # `docs` 前缀但不带斜杠，不是文档目录
        ["sub/docs/a.md"],  # 只有根层 docs/ 才算
        ["sub/README.md"],  # 只有根层 .md 才算
        ["llmdoc/script.py"],  # llmdoc 中非 mdx 仍走全量
    ],
)
def test_anything_off_the_whitelist_takes_the_full_tier(changed: list[str]) -> None:
    plan = _decide_outputs(changed)
    assert plan["tier"] == "full"
    assert plan["shards"] == [1, 2, 3, 4, 5, 6]


def test_an_empty_diff_falls_back_to_full() -> None:
    """取不到改动时不能猜成"没改代码"，必须 fail-closed 回退全量并开启全部重型路由。"""
    plan = _decide_outputs([])
    assert plan["tier"] == "full"
    assert all(plan["routes"].values())


def test_a_missing_pr_base_falls_back_to_full() -> None:
    """非 PR 触发（没有 base/head）时判据必须走全量并开启全部重型路由。"""
    plan = _decide_outputs(["docs/a.md"], missing_refs=True)
    assert plan["tier"] == "full"
    assert all(plan["routes"].values())


def test_the_docs_tier_selects_every_test_that_reads_docs_or_llmdoc() -> None:
    """用 pathlib 拼路径读 `docs/`、`llmdoc/` 或 `.spec/` 的测试都必须被 `docs_test_pattern` 覆盖。"""
    pattern = _ci_gate_config()["docs_test_pattern"]
    reading = [
        path
        for path in (REPO_ROOT / "tests").rglob("test_*.py")
        if re.search(r"""["'](?:docs|llmdoc|\.spec)["']\s*/""", path.read_text(encoding="utf-8"))
    ]
    assert reading, "tests/ 里找不到用 pathlib 读 docs/llmdoc/.spec 的测试 —— 这条判据本身失效了"
    missed = [
        str(path.relative_to(REPO_ROOT))
        for path in reading
        if not re.search(pattern, path.read_text(encoding="utf-8"))
    ]
    assert not missed, f"文档档没选中这些读 docs/llmdoc/.spec 的测试，改文档时它们不会跑：{missed}"


def test_heavy_marker_and_console_routing_follows_changed_paths() -> None:
    """只有命中对应域或基础配置的改动才在 PR 激活 docker / browser / deploy_tooling / console。"""
    gateway_only = _decide_outputs(["src/aiops_diagnostics/gateway/gateway_api.py"])
    assert gateway_only["tier"] == "full"
    assert gateway_only["routes"] == {
        "docker": False,
        "browser": False,
        "deploy_tooling": False,
        "console": False,
    }

    # 日常 Dify Python 路由与纯 Python 单测不再冷拉上游 Docker 镜像。
    dify_python = _decide_outputs(
        ["src/aiops_diagnostics/dify/dify_trial.py", "tests/dify/test_operator_run_logs.py"]
    )
    assert dify_python["tier"] == "full"
    assert dify_python["routes"] == {
        "docker": False,
        "browser": False,
        "deploy_tooling": False,
        "console": False,
    }

    # 触及 Dify 部署补丁或 Docker 回归测试本身时精确开启 docker 路由。
    dify_patch = _decide_outputs(["deploy/dify-36/patches/1.17.1/09-idempotent-app-import.patch"])
    assert dify_patch["tier"] == "full"
    assert dify_patch["routes"]["docker"] is True
    assert dify_patch["routes"]["deploy_tooling"] is True

    dify_docker_test = _decide_outputs(["tests/dify/test_dify_idempotent_import.py"])
    assert dify_docker_test["routes"]["docker"] is True

    # 前端管理台改动激活 console（PR 必跑 typecheck + vitest）与 deploy_tooling，不激活 docker。
    console_change = _decide_outputs(["services/aiops-console/src/App.tsx"])
    assert console_change["tier"] == "full"
    assert console_change["routes"] == {
        "docker": False,
        "browser": False,
        "deploy_tooling": True,
        "console": True,
    }

    consumer_change = _decide_outputs(["tools/verification/consumer-status/replay_drive.py"])
    assert consumer_change["routes"] == {
        "docker": False,
        "browser": True,
        "deploy_tooling": True,
        "console": False,
    }

    infra_change = _decide_outputs([".github/workflows/ci.yml"])
    assert infra_change["routes"] == {
        "docker": True,
        "browser": True,
        "deploy_tooling": True,
        "console": True,
    }

    docs_only = _decide_outputs(["docs/adr/0392-adopt-fleet-ci-sharding-and-preemptive-review-protocol.md"])
    assert docs_only["tier"] == "docs"
    assert docs_only["routes"] == {
        "docker": False,
        "browser": False,
        "deploy_tooling": False,
        "console": False,
    }


def test_ci_workflow_delegates_to_fleet_kit_actions_and_preserves_verify_gate() -> None:
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    jobs = doc["jobs"]
    assert set(jobs) == {"plan", "test", "package-and-console", "verify"}

    plan_uses = [step.get("uses", "") for step in jobs["plan"]["steps"]]
    assert "kilbertert/fleet-kit/actions/ci-plan@v1" in plan_uses

    test_uses = [step.get("uses", "") for step in jobs["test"]["steps"]]
    assert "kilbertert/fleet-kit/actions/ci-shard@v1" in test_uses

    verify_job = jobs["verify"]
    assert verify_job["name"] == "verify"
    assert "always()" in verify_job["if"]
    assert "needs.plan.result != 'skipped'" in verify_job["if"]
    # 手动取消在途 CI 绝不能把必需检查 verify 标为 skipped（否则 Ruleset 误判放行）。
    assert "!cancelled()" not in verify_job["if"]
    first_step = verify_job["steps"][0]
    assert first_step.get("if") == "cancelled()"
    verify_uses = [step.get("uses", "") for step in verify_job["steps"]]
    assert "kilbertert/fleet-kit/actions/ci-verify@v1" in verify_uses


def test_sharding_weights_exist_and_shards_partition_disjointly() -> None:
    """所有静态权重路径必须存在，且 LPT 全量分片并集等于全量测试文件、两两零重叠。"""
    cfg = _ci_gate_config()["sharding"]
    for rel_path in cfg["weights"]:
        assert (REPO_ROOT / rel_path).is_file(), f"ci_gate.sharding.weights 中声明的文件不存在：{rel_path}"

    cli = _locate_ci_gate_cli()
    cmd = _ci_gate_cmd(cli) if cli is not None else None
    if cmd is None:
        return

    all_disk = sorted(p.relative_to(REPO_ROOT).as_posix() for p in (REPO_ROOT / "tests").rglob("test_*.py"))
    seen: list[str] = []
    total_shards = cfg["shards"]
    for idx in range(1, total_shards + 1):
        res = subprocess.run(
            [
                *cmd,
                "--repo",
                str(REPO_ROOT),
                "--shard-files",
                "--shard",
                f"{idx}/{total_shards}",
                "--tier",
                "full",
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stdout + res.stderr
        payload = json.loads(res.stdout)
        assert payload["files"], f"shard {idx}/{total_shards} 不能为空"
        seen.extend(payload["files"])

    assert len(seen) == len(set(seen)), "分片间存在重复测试文件"
    assert sorted(seen) == all_disk, "分片并集未完整覆盖 tests/**/test_*.py"
