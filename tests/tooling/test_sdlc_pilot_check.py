"""AI-Ops 多智能体 SDLC 试点校验器（tools/verification/sdlc_pilot_check.py）测试。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "verification" / "sdlc_pilot_check.py"


def _git(repo: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Pilot Test",
        "GIT_AUTHOR_EMAIL": "pilot-test@example.local",
        "GIT_COMMITTER_NAME": "Pilot Test",
        "GIT_COMMITTER_EMAIL": "pilot-test@example.local",
    }
    proc = subprocess.run(
        ["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null", *args],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return proc.stdout.strip()


def _init_fixture_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")

    skill_dir = repo / ".claude" / "skills" / "verify-sample"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: verify-sample\ndescription: sample\n---\n", encoding="utf-8"
    )

    agents_dir = repo / ".agents" / "skills"
    agents_dir.mkdir(parents=True)
    (repo / ".agents" / "skills.json").write_text(
        json.dumps({"entries": [{"path": ".claude/skills"}]}),
        encoding="utf-8",
    )
    (agents_dir / "verify-sample").symlink_to("../../.claude/skills/verify-sample")

    (repo / "README.md").write_text("# Fixture\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore(init): seed fixture repository")
    return _git(repo, "rev-parse", "HEAD")


def _run_checker(
    repo: Path,
    *args: str,
    env_override: dict[str, str] | None = None,
    clear_ci_env: bool = True,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    if clear_ci_env:
        for k in ("FLEET_ADR_BASE", "AFK_ADR_BASE", "BASE_SHA", "GITHUB_BASE_REF"):
            env.pop(k, None)
    if env_override:
        env.update(env_override)
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", str(repo), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_policy_gate_passes_clean_github_commit_and_valid_zentao_ledger(tmp_path: Path) -> None:
    repo = tmp_path / "clean"
    base = _init_fixture_repo(repo)

    # 1. Routine non-Zentao commit passes without requiring a Zentao ledger.
    (repo / "README.md").write_text("# Updated\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "docs(readme): update overview")
    res_plain = _run_checker(repo, "--policy-gate", "--base", base)
    assert res_plain.returncode == 0, res_plain.stderr
    assert "verified 0 Zentao-tagged commit(s)" in res_plain.stdout

    # 2. Zentao-tagged commit with full 4-field ledger passes via BASE_SHA even without tp-* on PATH.
    (repo / "README.md").write_text("# Updated with ticket\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(
        repo,
        "commit",
        "-m",
        (
            "feat(governance): wire multi-agent check\n\n"
            "Zentao: ZT-244-PILOT\n"
            "Red-before-fix: pytest failed on missing .agents/skills.json\n"
            "Verified: uv run pytest tests/tooling/test_sdlc_pilot_check.py (passed)\n"
            "Untried: live remote deployment intentionally out of unit scope"
        ),
    )
    minimal_path = os.path.dirname(sys.executable) + ":/usr/bin:/bin"
    res_zt = _run_checker(
        repo,
        "--policy-gate",
        env_override={"PATH": minimal_path, "BASE_SHA": base},
    )
    assert res_zt.returncode == 0, res_zt.stderr
    assert "verified 1 Zentao-tagged commit(s)" in res_zt.stdout


def test_policy_gate_blocks_tracked_transient_paths_and_skill_containment_escapes(tmp_path: Path) -> None:
    repo = tmp_path / "dirty-sdlc"
    base = _init_fixture_repo(repo)

    # Able-to-Fail #1: tracked .sdlc-run/ or .cache/sdlc/ artifacts must be rejected.
    sdlc_dir = repo / ".sdlc-run"
    sdlc_dir.mkdir()
    (sdlc_dir / "packet.yaml").write_text("zentao_id: ZT-244-PILOT\n", encoding="utf-8")
    _git(repo, "add", ".sdlc-run/packet.yaml")
    res_tracked = _run_checker(repo, "--policy-gate", "--base", base)
    assert res_tracked.returncode == 2
    assert ".sdlc-run/packet.yaml" in res_tracked.stderr
    _git(repo, "rm", "-f", ".sdlc-run/packet.yaml")

    cache_dir = repo / ".cache" / "sdlc"
    cache_dir.mkdir(parents=True)
    (cache_dir / "index.json").write_text("{}\n", encoding="utf-8")
    _git(repo, "add", ".cache/sdlc/index.json")
    res_cache = _run_checker(repo, "--policy-gate", "--base", base)
    assert res_cache.returncode == 2
    assert ".cache/sdlc/index.json" in res_cache.stderr
    _git(repo, "rm", "-f", ".cache/sdlc/index.json")

    # Able-to-Fail #2: broken symlink under .agents/skills/ rejected.
    broken = repo / ".agents" / "skills" / "broken-skill"
    broken.symlink_to("../../.claude/skills/does-not-exist")
    res_broken = _run_checker(repo, "--policy-gate", "--base", base)
    assert res_broken.returncode == 2
    assert "broken-skill" in res_broken.stderr
    broken.unlink()

    # Able-to-Fail #3: symlink escaping repo root rejected.
    outside_skill = tmp_path / "outside-skill"
    outside_skill.mkdir()
    (outside_skill / "SKILL.md").write_text("---\nname: outside\n---\n", encoding="utf-8")
    escaped_rel = repo / ".agents" / "skills" / "escaped-rel"
    escaped_rel.symlink_to("../../../outside-skill")
    res_escape = _run_checker(repo, "--policy-gate", "--base", base)
    assert res_escape.returncode == 2
    assert "escapes repository root" in res_escape.stderr
    escaped_rel.unlink()

    # Able-to-Fail #4: absolute in-repo symlink rejected as non-portable.
    abs_link = repo / ".agents" / "skills" / "abs-skill"
    abs_link.symlink_to(str((repo / ".claude" / "skills" / "verify-sample").resolve()))
    res_abs = _run_checker(repo, "--policy-gate", "--base", base)
    assert res_abs.returncode == 2
    assert "absolute symlink" in res_abs.stderr.lower()
    abs_link.unlink()

    # Able-to-Fail #5: unlinked skill under .claude/skills/ fails parity check.
    unlinked = repo / ".claude" / "skills" / "verify-unlinked"
    unlinked.mkdir()
    (unlinked / "SKILL.md").write_text("---\nname: verify-unlinked\n---\n", encoding="utf-8")
    res_parity = _run_checker(repo, "--policy-gate", "--base", base)
    assert res_parity.returncode == 2
    assert "verify-unlinked" in res_parity.stderr
    (unlinked / "SKILL.md").unlink()
    unlinked.rmdir()

    # Able-to-Fail #6: non-UTF-8 .agents/skills.json fails cleanly with exit 2 (not traceback).
    skills_json = repo / ".agents" / "skills.json"
    orig_json = skills_json.read_bytes()
    skills_json.write_bytes(b"\xff\xfe\x00invalid")
    res_utf8 = _run_checker(repo, "--policy-gate", "--base", base)
    assert res_utf8.returncode == 2
    assert "SDLC_PILOT_CHECK_FAILED" in res_utf8.stderr
    skills_json.write_bytes(orig_json)

    # Able-to-Fail #7: retargeting alias symlink to a different valid skill directory fails.
    other_skill = repo / ".claude" / "skills" / "verify-other"
    other_skill.mkdir()
    (other_skill / "SKILL.md").write_text("---\nname: verify-other\n---\n", encoding="utf-8")
    (repo / ".agents" / "skills" / "verify-other").symlink_to("../../.claude/skills/verify-other")
    sample_link = repo / ".agents" / "skills" / "verify-sample"
    sample_link.unlink()
    sample_link.symlink_to("../../.claude/skills/verify-other")
    res_mismatch = _run_checker(repo, "--policy-gate", "--base", base)
    assert res_mismatch.returncode == 2
    assert "points to" in res_mismatch.stderr
    assert "expected" in res_mismatch.stderr

    # Able-to-Fail #8: copying canonical skill directory instead of symlinking fails.
    sample_link.unlink()
    sample_link.mkdir()
    (sample_link / "SKILL.md").write_text("---\nname: verify-sample\n---\n", encoding="utf-8")
    res_copy = _run_checker(repo, "--policy-gate", "--base", base)
    assert res_copy.returncode == 2
    assert "must be a relative symlink" in res_copy.stderr
    (sample_link / "SKILL.md").unlink()
    sample_link.rmdir()

    # Able-to-Fail #9: removing .agents/skills/ completely still fails parity check.
    (repo / ".agents" / "skills" / "verify-other").unlink()
    (repo / ".agents" / "skills").rmdir()
    res_no_dir = _run_checker(repo, "--policy-gate", "--base", base)
    assert res_no_dir.returncode == 2
    assert "verify-sample" in res_no_dir.stderr
    (repo / ".agents" / "skills").mkdir()
    sample_link.symlink_to("../../.claude/skills/verify-sample")
    (other_skill / "SKILL.md").unlink()
    other_skill.rmdir()

    # Able-to-Fail #10: extra undeclared skill under .agents/skills/ fails bidirectional parity.
    undeclared = repo / ".agents" / "skills" / "verify-undeclared"
    undeclared.mkdir()
    (undeclared / "SKILL.md").write_text("---\nname: verify-undeclared\n---\n", encoding="utf-8")
    res_extra = _run_checker(repo, "--policy-gate", "--base", base)
    assert res_extra.returncode == 2
    assert "not declared via .agents/skills.json" in res_extra.stderr
    (undeclared / "SKILL.md").unlink()
    undeclared.rmdir()


def test_policy_gate_enforces_base_sha_and_fails_closed_on_bad_base_or_ledger(tmp_path: Path) -> None:
    minimal_path = os.path.dirname(sys.executable) + ":/usr/bin:/bin"

    # Able-to-Fail #7: BASE_SHA (as set by fleet-kit policy-gate GitHub Action) catches incomplete ledger.
    repo_missing = tmp_path / "missing-field"
    base_missing = _init_fixture_repo(repo_missing)
    (repo_missing / "README.md").write_text("# Missing field\n", encoding="utf-8")
    _git(repo_missing, "add", "README.md")
    _git(
        repo_missing,
        "commit",
        "-m",
        (
            "fix(pilot): incomplete ledger\n\n"
            "Zentao: ZT-244-PILOT\n"
            "Verified: pytest passed\n"
            "Untried: none in unit fixture"
        ),
    )
    res_missing = _run_checker(
        repo_missing,
        "--policy-gate",
        env_override={"PATH": minimal_path, "BASE_SHA": base_missing},
    )
    assert res_missing.returncode == 2
    assert "Red-before-fix" in res_missing.stderr

    # Able-to-Fail #8: Unresolvable explicit --base MUST fail closed (exit 2), never silently pass.
    res_bad_base = _run_checker(
        repo_missing,
        "--policy-gate",
        "--base",
        "refs/does-not-exist",
        env_override={"PATH": minimal_path},
    )
    assert res_bad_base.returncode == 2
    assert "cannot be resolved" in res_bad_base.stderr

    # Able-to-Fail #9: Commit mixing two Zentao IDs must fail One-Commit-One-Goal.
    repo_multi = tmp_path / "multi-zt"
    base_multi = _init_fixture_repo(repo_multi)
    (repo_multi / "README.md").write_text("# Two tickets\n", encoding="utf-8")
    _git(repo_multi, "add", "README.md")
    _git(
        repo_multi,
        "commit",
        "-m",
        (
            "fix(pilot): mix ZT-1001 and ZT-1002\n\n"
            "Zentao: ZT-1001\n"
            "Red-before-fix: observed failure on ZT-1002\n"
            "Verified: pytest passed\n"
            "Untried: remote integration"
        ),
    )
    res_multi = _run_checker(
        repo_multi,
        "--policy-gate",
        "--base",
        base_multi,
        env_override={"PATH": minimal_path},
    )
    assert res_multi.returncode == 2
    assert "One Commit, One Goal" in res_multi.stderr


def test_policy_gate_checks_tagged_merge_commits_and_stays_path_independent(tmp_path: Path) -> None:
    repo = tmp_path / "merge-and-path"
    base = _init_fixture_repo(repo)

    # Create a Zentao-tagged merge commit missing required ledger fields.
    _git(repo, "checkout", "-b", "side")
    (repo / "side.txt").write_text("side\n", encoding="utf-8")
    _git(repo, "add", "side.txt")
    _git(repo, "commit", "-m", "chore(side): side branch commit")
    _git(repo, "checkout", "main")
    (repo / "main.txt").write_text("main\n", encoding="utf-8")
    _git(repo, "add", "main.txt")
    _git(repo, "commit", "-m", "chore(main): main branch commit")
    _git(repo, "merge", "--no-ff", "side", "-m", "feat(merge): merge ZT-999 without ledger")

    minimal_path = os.path.dirname(sys.executable) + ":/usr/bin:/bin"
    res_merge = _run_checker(
        repo,
        "--policy-gate",
        "--base",
        base,
        env_override={"PATH": minimal_path},
    )
    assert res_merge.returncode == 2
    assert "Red-before-fix" in res_merge.stderr

    # Routine Git default merge into a ZT-named branch must NOT fail due to the branch name in subject.
    repo_sync = tmp_path / "zt-branch-sync"
    base_sync = _init_fixture_repo(repo_sync)
    _git(repo_sync, "checkout", "-b", "feat/zt-244-sync")
    (repo_sync / "feature.txt").write_text("feature\n", encoding="utf-8")
    _git(repo_sync, "add", "feature.txt")
    _git(repo_sync, "commit", "-m", "chore(feature): work on branch")
    _git(repo_sync, "checkout", "main")
    (repo_sync / "upstream.txt").write_text("upstream\n", encoding="utf-8")
    _git(repo_sync, "add", "upstream.txt")
    _git(repo_sync, "commit", "-m", "chore(main): upstream advance")
    _git(repo_sync, "checkout", "feat/zt-244-sync")
    _git(repo_sync, "merge", "--no-ff", "--no-edit", "main")
    res_sync = _run_checker(
        repo_sync,
        "--policy-gate",
        "--base",
        base_sync,
        env_override={"PATH": minimal_path},
    )
    assert res_sync.returncode == 0, res_sync.stderr
    assert "verified 0 Zentao-tagged commit(s)" in res_sync.stdout

    # --policy-gate must ignore a failing external tp-commit-ledger-check on PATH
    # so local runs exercise the exact same built-in validator used in GitHub Actions.
    repo_valid = tmp_path / "path-independent"
    base_valid = _init_fixture_repo(repo_valid)
    (repo_valid / "README.md").write_text("# Valid\n", encoding="utf-8")
    _git(repo_valid, "add", "README.md")
    _git(
        repo_valid,
        "commit",
        "-m",
        (
            "feat(governance): valid ledger\n\n"
            "Zentao: ZT-244-PILOT\n"
            "Red-before-fix: unit test failed before change\n"
            "Verified: uv run pytest tests/tooling/test_sdlc_pilot_check.py\n"
            "Untried: remote runner"
        ),
    )
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    fake_ledger = fake_bin / "tp-commit-ledger-check"
    fake_ledger.write_text("#!/bin/sh\necho 'forced external failure' >&2\nexit 1\n", encoding="utf-8")
    fake_ledger.chmod(0o755)
    path_with_stub = f"{fake_bin}:{minimal_path}"

    res_gate = _run_checker(
        repo_valid,
        "--policy-gate",
        "--base",
        base_valid,
        env_override={"PATH": path_with_stub},
    )
    assert res_gate.returncode == 0, res_gate.stderr

    res_inner = _run_checker(
        repo_valid,
        "--inner-loop",
        "--base",
        base_valid,
        env_override={"PATH": path_with_stub},
    )
    assert res_inner.returncode == 2
    assert "forced external failure" in res_inner.stderr


def test_inner_loop_flag_runs_partial_guards_independently_and_fails_with_require_sdlc(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "no-host-kit"
    base = _init_fixture_repo(repo)
    minimal_path = os.path.dirname(sys.executable) + ":/usr/bin:/bin"

    res_optional = _run_checker(
        repo,
        "--inner-loop",
        "--base",
        base,
        env_override={"PATH": minimal_path},
    )
    assert res_optional.returncode == 0, res_optional.stderr
    assert "SKIPPED tp-look-for-harm (not installed)" in res_optional.stdout
    assert "SKIPPED tp-stale-tree-guard (not installed)" in res_optional.stdout

    # Partial install: only tp-look-for-harm exists; it must still run even if tp-stale-tree-guard is absent.
    partial_bin = tmp_path / "partial-bin"
    partial_bin.mkdir()
    marker = tmp_path / "harm-ran.txt"
    harm_stub = partial_bin / "tp-look-for-harm"
    harm_stub.write_text(
        f"#!/bin/sh\necho ran > '{marker}'\necho 'tp-look-for-harm: stub ok'\nexit 0\n",
        encoding="utf-8",
    )
    harm_stub.chmod(0o755)

    res_partial = _run_checker(
        repo,
        "--inner-loop",
        "--base",
        base,
        env_override={"PATH": f"{partial_bin}:{minimal_path}"},
    )
    assert res_partial.returncode == 0, res_partial.stderr
    assert marker.exists()
    assert "tp-look-for-harm: stub ok" in res_partial.stdout
    assert "SKIPPED tp-stale-tree-guard (not installed)" in res_partial.stdout

    res_required = _run_checker(
        repo,
        "--inner-loop",
        "--base",
        base,
        "--require-sdlc",
        env_override={"PATH": minimal_path},
    )
    assert res_required.returncode == 2
    assert "--require-sdlc" in res_required.stderr
