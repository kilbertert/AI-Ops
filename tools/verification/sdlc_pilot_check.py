#!/usr/bin/env python3
"""AI-Ops 多智能体 SDLC 试点确定性校验器（纯 Python 3 标准库，兼容 CI 与本机开发机）。

支持两种运行模式：
1. `--policy-gate`（接入 `.fleet-kit.json` 的 `policy_gate.custom_checks`，可在无 `.venv` 的 CI 环境运行）：
   - 拦阻任何 `.sdlc-run/` 与 `.cache/sdlc/` 临时任务包/日志/索引进入 Git 跟踪；
   - 校验 `.agents/skills.json` 与 `.agents/skills/*` 跨宿主技能指针全部为仓内相对路径、无越界/断链，
     并与 `.agents/skills.json` 声明目录中的 `SKILL.md` 保持一一同步；
   - 当提交区间内存在关联外部任务单（含 `ZT-<id>`、`禅道#<id>` 或 `Zentao:`）的提交时，
     校验其 Commit Body 4 段验证账本（`Zentao` / `Red-before-fix` / `Verified` / `Untried`）
     与单提交单目标（One Commit, One Goal）；无外部单号的日常维护提交不受影响。
2. 本地内循环模式（默认，或 `--inner-loop`）：
   - 执行全部 `--policy-gate` 检查；
   - 当宿主机已安装 `fleet-domain-topology`、`tp-look-for-harm`、`tp-stale-tree-guard` 或传入
     `--require-sdlc` 时，自动联动执行正交域拓扑自检与 Trust Pyramid 守卫。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

REQUIRED_LEDGER_FIELDS: tuple[str, ...] = (
    "Zentao",
    "Red-before-fix",
    "Verified",
    "Untried",
)

_CONVENTIONAL_SUBJECT_RE = re.compile(
    r"^(?P<type>feat|fix|docs|style|refactor|perf|test|chore|build|ci|revert)"
    r"(?:\((?P<scope>[a-z0-9][a-z0-9._/-]*)\))?"
    r"(?P<breaking>!)?"
    r":\s+(?P<description>\S.*)$"
)
_LEDGER_FIELD_RE = re.compile(
    r"^(?P<key>Zentao|Red-before-fix|Verified|Untried)\s*:\s*(?P<value>.*)$",
    re.IGNORECASE,
)
_ZT_CODE_RE = re.compile(r"\bZT-(?P<id>[0-9]+(?:-[A-Za-z0-9]+)*)\b", re.IGNORECASE)
_ZT_CN_RE = re.compile(r"禅道\s*#?(?P<id>[0-9]+)")
_ZT_URL_RE = re.compile(r"\b(?:bug|story|task)-view-(?P<id>[0-9]+)\b", re.IGNORECASE)
_ALL_ZERO_SHA_RE = re.compile(r"^0{40,64}$")
_GIT_DEFAULT_MERGE_SUBJECT_RE = re.compile(
    r"^Merge (?:remote-tracking )?(?:branch|tag|pull request #\d+ from)\s+.+$"
)
_PLACEHOLDER_ANGLE_RE = re.compile(r"<[^>\n]+>")
_PLACEHOLDER_TOKENS: frozenset[str] = frozenset(
    {
        "",
        "-",
        "--",
        "...",
        "tbd",
        "todo",
        "wip",
        "fixme",
        "placeholder",
        "pending",
        "none",
        "null",
        "nil",
        "n/a",
        "na",
        "xxx",
        "???",
        "ok",
        "pass",
        "passed",
        "yes",
        "no",
        "same",
    }
)
_CANONICAL_FIELD_BY_LOWER = {field.lower(): field for field in REQUIRED_LEDGER_FIELDS}


def _run_git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def extract_zentao_ids(text: str) -> tuple[str, ...]:
    found: list[str] = []
    seen: set[str] = set()

    def _add(token: str) -> None:
        if token not in seen:
            seen.add(token)
            found.append(token)

    for m in _ZT_CODE_RE.finditer(text):
        _add(f"ZT-{m.group('id').upper()}")
    for m in _ZT_CN_RE.finditer(text):
        _add(f"ZT-{m.group('id')}")
    for m in _ZT_URL_RE.finditer(text):
        _add(f"ZT-{m.group('id')}")
    return tuple(found)


def _is_placeholder(value: str) -> bool:
    cleaned = value.strip()
    if not cleaned or _PLACEHOLDER_ANGLE_RE.search(cleaned):
        return True
    return cleaned.lower().strip(" .!?:;[]()") in _PLACEHOLDER_TOKENS


def validate_ledger_message(raw_message: str) -> list[str]:
    """Validate 4-field Commit Body verification ledger for a Zentao-tagged commit."""
    lines = [line for line in raw_message.replace("\r\n", "\n").split("\n") if not line.startswith("#")]
    cleaned = "\n".join(lines).strip()
    if not cleaned:
        return ["Commit message is empty"]

    msg_lines = cleaned.split("\n")
    subject = msg_lines[0].strip()
    errors: list[str] = []

    subject_match = _CONVENTIONAL_SUBJECT_RE.match(subject)
    if not subject_match:
        errors.append("Commit subject must follow Conventional Commits '<type>(<scope>): <summary>'")
    elif _is_placeholder(subject_match.group("description")):
        errors.append("Commit subject description must not be a placeholder")

    if len(msg_lines) < 3 or msg_lines[1].strip() != "":
        errors.append("Commit message must include a blank line before the Commit Body ledger")
        body_lines = msg_lines[1:]
    else:
        body_lines = msg_lines[2:]

    fields: dict[str, str] = {}
    current_key: str | None = None
    for line in body_lines:
        match = _LEDGER_FIELD_RE.match(line)
        if match:
            canonical = _CANONICAL_FIELD_BY_LOWER[match.group("key").lower()]
            if canonical in fields:
                errors.append(f"Duplicate ledger field '{canonical}:' in commit body")
            fields[canonical] = match.group("value").strip()
            current_key = canonical
            continue
        if current_key is not None and line.startswith((" ", "\t")) and line.strip():
            fields[current_key] = f"{fields[current_key]} {line.strip()}".strip()
        else:
            current_key = None

    for req in REQUIRED_LEDGER_FIELDS:
        if req not in fields:
            errors.append(f"Missing required Commit Body ledger field '{req}:'")
        elif _is_placeholder(fields[req]):
            errors.append(f"Ledger field '{req}:' must contain concrete evidence, not placeholder")

    zt_val = fields.get("Zentao", "")
    if "Zentao" in fields and not _is_placeholder(zt_val) and not extract_zentao_ids(zt_val):
        errors.append("Ledger field 'Zentao:' must include a valid ticket ID (e.g. ZT-244-PILOT)")

    all_zt = extract_zentao_ids(cleaned)
    if len(all_zt) > 1:
        errors.append(
            f"Multiple distinct Zentao IDs in one commit ({', '.join(all_zt)}); enforce One Commit, One Goal"
        )
    return errors


def check_no_tracked_sdlc_run(repo: Path) -> list[str]:
    proc = _run_git(repo, "ls-files", ".sdlc-run", ".cache/sdlc")
    if proc.returncode != 0:
        return [f"Unable to inspect tracked SDLC transient paths: {proc.stderr.strip()}"]
    tracked = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if tracked:
        return [
            "Transient .sdlc-run/ or .cache/sdlc/ artifacts must never be tracked in Git: "
            + ", ".join(tracked)
        ]
    return []


def _validate_in_repo_path(path: Path, repo_root: Path, label: str) -> str | None:
    """Reject broken symlinks, absolute symlinks, and any target escaping repo_root."""
    if path.is_symlink():
        raw_target = os.readlink(path)
        if raw_target.startswith("/") or os.path.isabs(raw_target):
            return f"Non-portable absolute symlink not allowed for {label}: -> {raw_target}"
        if not path.exists():
            return f"Broken symlink for {label}: -> {raw_target}"
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        return f"Unresolvable path for {label}: {exc}"
    if not resolved.is_relative_to(repo_root):
        return f"Path escapes repository root for {label}: {resolved}"
    return None


def check_workspace_skills(repo: Path) -> list[str]:
    errors: list[str] = []
    repo_root = repo.resolve()
    skills_json = repo / ".agents" / "skills.json"

    if not (skills_json.exists() or skills_json.is_symlink()):
        return ["Missing multi-agent skill manifest: .agents/skills.json"]
    if err := _validate_in_repo_path(skills_json, repo_root, ".agents/skills.json"):
        return [err]
    if not skills_json.is_file():
        return [".agents/skills.json must be a regular file"]

    try:
        payload = json.loads(skills_json.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return [f"Invalid JSON or encoding in .agents/skills.json: {exc}"]

    entries = payload.get("entries") if isinstance(payload, dict) else None
    if not isinstance(entries, list) or not entries:
        return [".agents/skills.json must declare a non-empty 'entries' array"]

    manifest_skills: dict[str, Path] = {}
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            errors.append(f".agents/skills.json entries[{idx}] must be an object with string 'path'")
            continue
        raw_path = entry["path"].strip()
        if not raw_path or raw_path.startswith(("/", "~")):
            errors.append(f".agents/skills.json entries[{idx}].path must be workspace-relative: {raw_path!r}")
            continue
        entry_path = repo / raw_path
        if err := _validate_in_repo_path(entry_path, repo_root, f".agents/skills.json entries[{idx}]"):
            errors.append(err)
            continue
        resolved_dir = entry_path.resolve()
        if not resolved_dir.is_dir():
            errors.append(f".agents/skills.json entry path is not a directory: {raw_path!r}")
            continue
        for child in sorted(resolved_dir.iterdir()):
            if child.name.startswith("."):
                continue
            if child.is_dir() or child.is_symlink():
                if err := _validate_in_repo_path(child, repo_root, f"{raw_path}/{child.name}"):
                    errors.append(err)
                    continue
                skill_md = child / "SKILL.md"
                if skill_md.exists() or skill_md.is_symlink():
                    if err := _validate_in_repo_path(
                        skill_md, repo_root, f"{raw_path}/{child.name}/SKILL.md"
                    ):
                        errors.append(err)
                        continue
                    if skill_md.is_file():
                        resolved_skill = child.resolve()
                        prev = manifest_skills.get(child.name)
                        if prev is not None and prev != resolved_skill:
                            errors.append(
                                f"Duplicate skill name '{child.name}' declared by multiple "
                                ".agents/skills.json entries"
                            )
                        else:
                            manifest_skills[child.name] = resolved_skill

    skills_dir = repo / ".agents" / "skills"
    linked_skills: dict[str, Path] = {}
    seen_link_names: set[str] = set()
    if skills_dir.exists() or skills_dir.is_symlink():
        if err := _validate_in_repo_path(skills_dir, repo_root, ".agents/skills"):
            errors.append(err)
        elif not skills_dir.is_dir():
            errors.append(".agents/skills exists but is not a directory")
        else:
            for item in sorted(skills_dir.iterdir()):
                if item.name.startswith("."):
                    continue
                seen_link_names.add(item.name)
                label = f".agents/skills/{item.name}"
                if err := _validate_in_repo_path(item, repo_root, label):
                    errors.append(err)
                    continue
                target_skill_md = item / "SKILL.md"
                if not (target_skill_md.exists() or target_skill_md.is_symlink()):
                    errors.append(f"Missing SKILL.md under {label}")
                    continue
                if err := _validate_in_repo_path(target_skill_md, repo_root, f"{label}/SKILL.md"):
                    errors.append(err)
                    continue
                if not target_skill_md.is_file():
                    errors.append(f"SKILL.md under {label} is not a file")
                    continue
                resolved_item = item.resolve()
                canonical_target = manifest_skills.get(item.name)
                if canonical_target is not None:
                    if not item.is_symlink():
                        errors.append(
                            f"{label} must be a relative symlink to {canonical_target.relative_to(repo_root)}"
                        )
                        continue
                    if resolved_item != canonical_target:
                        errors.append(
                            f"{label} points to {resolved_item.relative_to(repo_root)}, "
                            f"expected {canonical_target.relative_to(repo_root)}"
                        )
                        continue
                linked_skills[item.name] = resolved_item

    missing_links = sorted(manifest_skills.keys() - seen_link_names)
    if missing_links:
        errors.append(
            "Skills declared via .agents/skills.json missing relative links in .agents/skills/: "
            + ", ".join(missing_links)
        )

    extra_links = sorted(linked_skills.keys() - manifest_skills.keys())
    if extra_links:
        errors.append(
            "Skills in .agents/skills/ not declared via .agents/skills.json: " + ", ".join(extra_links)
        )

    if not manifest_skills and not linked_skills:
        errors.append("No readable SKILL.md discovered via .agents/skills.json or .agents/skills/")
    return errors


def _commit_has_zentao_marker(message: str) -> bool:
    if extract_zentao_ids(message):
        return True
    return bool(re.search(r"(?mi)^Zentao\s*:", message))


def resolve_base_ref(
    repo: Path,
    cli_base: str | None,
    *,
    env: dict[str, str] | None = None,
) -> tuple[str | None, bool, str]:
    """Resolve comparison base ref and whether it was explicitly supplied.

    Priority:
      1. `--base` CLI flag (explicit)
      2. `FLEET_ADR_BASE` / `AFK_ADR_BASE` / `BASE_SHA` env vars (explicit; ignores all-zero SHA)
      3. `origin/<GITHUB_BASE_REF>` when `GITHUB_BASE_REF` is set (explicit)
      4. `origin/main` auto-fallback when resolvable in the repository (implicit)
    """
    source_env = os.environ if env is None else env
    if cli_base is not None:
        cleaned = cli_base.strip()
        return (cleaned or None), True, "--base"

    for key in ("FLEET_ADR_BASE", "AFK_ADR_BASE", "BASE_SHA"):
        val = (source_env.get(key) or "").strip()
        if val and not _ALL_ZERO_SHA_RE.match(val):
            return val, True, f"env:{key}"

    gh_base = (source_env.get("GITHUB_BASE_REF") or "").strip()
    if gh_base:
        return f"origin/{gh_base}", True, "env:GITHUB_BASE_REF"

    probe = _run_git(repo, "rev-parse", "--verify", "origin/main^{commit}")
    if probe.returncode == 0:
        return "origin/main", False, "fallback:origin/main"
    return None, False, "none"


def check_commit_ledgers(
    repo: Path,
    *,
    base: str | None,
    base_explicit: bool,
    base_source: str,
    head: str,
    require_ledger: bool = False,
    use_external_ledger: bool = False,
) -> tuple[list[str], str]:
    """Validate Zentao-tagged commits (or all commits when require_ledger=True)."""
    if not base:
        if base_explicit or require_ledger:
            return [
                f"Cannot verify commit ledgers: base ref from {base_source} is empty or unavailable"
            ], "commit-ledger: failed (missing base)"
        return [], "commit-ledger: skipped (no base ref)"

    verify_base = _run_git(repo, "rev-parse", "--verify", f"{base}^{{commit}}")
    if verify_base.returncode != 0:
        if base_explicit or require_ledger:
            detail = verify_base.stderr.strip() or f"unresolvable ref {base!r}"
            return [
                f"Base ref {base!r} ({base_source}) cannot be resolved (fail-closed): {detail}"
            ], "commit-ledger: failed (unresolvable base)"
        return [], f"commit-ledger: skipped (base {base!r} unavailable)"

    proc = _run_git(repo, "log", "--format=%H%x1f%P%x1f%B%x1e", f"{base}..{head}")
    if proc.returncode != 0:
        return [
            f"Failed to read git commits for {base}..{head}: {proc.stderr.strip()}"
        ], "commit-ledger: failed"

    tp_ledger_bin = shutil.which("tp-commit-ledger-check") if use_external_ledger else None
    errors: list[str] = []
    checked = 0

    for record in proc.stdout.split("\x1e"):
        stripped = record.strip()
        if not stripped or "\x1f" not in stripped:
            continue
        parts = stripped.split("\x1f", 2)
        if len(parts) != 3:
            continue
        sha, parents, message = parts[0].strip(), parts[1].strip(), parts[2].strip()
        is_merge = len(parents.split()) > 1
        if not require_ledger:
            subject, _, body = message.partition("\n")
            if is_merge and _GIT_DEFAULT_MERGE_SUBJECT_RE.match(subject.strip()):
                if not _commit_has_zentao_marker(body):
                    continue
            elif not _commit_has_zentao_marker(message):
                continue
        checked += 1
        builtin_errors = validate_ledger_message(message)
        for err in builtin_errors:
            errors.append(f"Commit {sha[:10]}: {err}")
        if tp_ledger_bin and not builtin_errors:
            res = subprocess.run(
                [tp_ledger_bin, "--commit", sha, "--repo", str(repo)],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode != 0:
                detail = (res.stdout + "\n" + res.stderr).strip()
                errors.append(f"Commit {sha[:10]} failed tp-commit-ledger-check: {detail}")

    return errors, f"commit-ledger: verified {checked} Zentao-tagged commit(s) (base={base})"


def run_external_sdlc_guards(
    repo: Path,
    *,
    base: str,
    head: str,
    packet: Path | None,
    max_files: int,
    allow_harm_categories: Sequence[str],
    allow_harm_reason: str | None,
    require_sdlc: bool,
) -> tuple[list[str], list[str]]:
    """Run installed host SDLC guards independently.

    Executes `fleet-domain-topology`, `tp-look-for-harm`, and `tp-stale-tree-guard`.
    """
    errors: list[str] = []
    notes: list[str] = []

    topo_bin = shutil.which("fleet-domain-topology")
    if topo_bin:
        res = subprocess.run(
            [topo_bin, "--repo", str(repo), "--self-check"],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            errors.append(f"fleet-domain-topology --self-check failed: {(res.stdout + res.stderr).strip()}")
        else:
            notes.append("fleet-domain-topology: ok")
    elif require_sdlc:
        errors.append("Host binary 'fleet-domain-topology' not installed; required by --require-sdlc")
    else:
        notes.append("SKIPPED fleet-domain-topology (not installed)")

    harm_bin = shutil.which("tp-look-for-harm")
    if harm_bin:
        harm_cmd = [str(harm_bin), "--repo", str(repo), "--base", base, "--head", head]
        for cat in allow_harm_categories:
            harm_cmd.extend(["--allow-category", cat])
        if allow_harm_reason:
            harm_cmd.extend(["--allow-reason", allow_harm_reason])
        harm_res = subprocess.run(harm_cmd, capture_output=True, text=True, check=False)
        if harm_res.returncode != 0:
            errors.append(f"tp-look-for-harm failed:\n{(harm_res.stdout + harm_res.stderr).strip()}")
        else:
            notes.append(harm_res.stdout.strip() or "tp-look-for-harm: ok")
    elif require_sdlc:
        errors.append("Host binary 'tp-look-for-harm' not installed; required by --require-sdlc")
    else:
        notes.append("SKIPPED tp-look-for-harm (not installed)")

    stale_bin = shutil.which("tp-stale-tree-guard")
    if stale_bin:
        stale_cmd = [
            str(stale_bin),
            "--repo",
            str(repo),
            "--base",
            base,
            "--head",
            head,
            "--max-files",
            str(max_files),
        ]
        if packet is not None:
            stale_cmd.extend(["--packet", str(packet)])
        stale_res = subprocess.run(stale_cmd, capture_output=True, text=True, check=False)
        if stale_res.returncode != 0:
            errors.append(f"tp-stale-tree-guard failed:\n{(stale_res.stdout + stale_res.stderr).strip()}")
        else:
            notes.append(stale_res.stdout.strip() or "tp-stale-tree-guard: ok")
    elif require_sdlc:
        errors.append("Host binary 'tp-stale-tree-guard' not installed; required by --require-sdlc")
    else:
        notes.append("SKIPPED tp-stale-tree-guard (not installed)")

    return errors, notes


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sdlc_pilot_check.py",
        description="Deterministic multi-agent SDLC pilot checker for AI-Ops.",
    )
    parser.add_argument("--repo", type=Path, default=Path("."), help="Repository root path.")
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--policy-gate",
        action="store_true",
        help="CI/policy-gate mode (pure stdlib; checks transient hygiene, .agents skills, Zentao ledgers).",
    )
    mode_group.add_argument(
        "--inner-loop",
        action="store_true",
        help="Local inner-loop mode (default when --policy-gate is omitted).",
    )
    parser.add_argument(
        "--base",
        default=None,
        help="Base git ref/SHA (auto-resolves FLEET_ADR_BASE / AFK_ADR_BASE / BASE_SHA / origin/main).",
    )
    parser.add_argument("--head", default="HEAD", help="Head git ref/SHA (default: HEAD).")
    parser.add_argument("--packet", type=Path, default=None, help="Optional RequirementPacket YAML path.")
    parser.add_argument("--max-files", type=int, default=30, help="Max changed files for stale-tree guard.")
    parser.add_argument(
        "--require-ledger",
        action="store_true",
        help="Require 4-field Commit Body ledger on every commit in range, not only Zentao-tagged commits.",
    )
    parser.add_argument(
        "--require-sdlc",
        action="store_true",
        help="Fail closed if trendpower-sdlc CLI or fleet-domain-topology binaries are absent on PATH.",
    )
    parser.add_argument(
        "--allow-harm-category",
        action="append",
        default=[],
        help="Forwarded to tp-look-for-harm --allow-category.",
    )
    parser.add_argument(
        "--allow-harm-reason",
        default=None,
        help="Forwarded to tp-look-for-harm --allow-reason.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    repo = args.repo.resolve()

    base, base_explicit, base_source = resolve_base_ref(repo, args.base)

    errors: list[str] = []
    notes: list[str] = []

    errors.extend(check_no_tracked_sdlc_run(repo))
    errors.extend(check_workspace_skills(repo))
    ledger_errors, ledger_note = check_commit_ledgers(
        repo,
        base=base,
        base_explicit=base_explicit,
        base_source=base_source,
        head=args.head,
        require_ledger=args.require_ledger,
        use_external_ledger=not args.policy_gate,
    )
    errors.extend(ledger_errors)
    notes.append(ledger_note)

    if not args.policy_gate:
        if not base:
            if args.require_sdlc:
                errors.append("Cannot run external SDLC guards without a resolvable base ref")
            else:
                notes.append("SKIPPED external guards: no base ref available")
        elif not ledger_errors:
            ext_errors, ext_notes = run_external_sdlc_guards(
                repo,
                base=base,
                head=args.head,
                packet=args.packet,
                max_files=args.max_files,
                allow_harm_categories=args.allow_harm_category,
                allow_harm_reason=args.allow_harm_reason,
                require_sdlc=args.require_sdlc,
            )
            errors.extend(ext_errors)
            notes.extend(ext_notes)

    if errors:
        print("SDLC_PILOT_CHECK_FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 2

    mode = "policy-gate" if args.policy_gate else "inner-loop"
    print(f"sdlc-pilot-check ok (mode={mode}; {'; '.join(notes)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
