"""读取单份或多份 pytest JUnit XML；保留既有数量/跳过基线，不解析终端排版。"""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from pathlib import Path
from xml.etree import ElementTree


def _resolve_xml_files(paths: Path | Sequence[Path]) -> list[Path]:
    items = [paths] if isinstance(paths, Path) else list(paths)
    found: list[Path] = []
    seen: set[Path] = set()
    for item in items:
        if not item.exists():
            raise FileNotFoundError(f"JUnit XML 报告路径不存在：{item}")
        candidates = sorted(p for p in item.rglob("*.xml") if p.is_file()) if item.is_dir() else [item]
        for candidate in candidates:
            resolved = candidate.resolve()
            if resolved not in seen:
                seen.add(resolved)
                found.append(candidate)
    if not found:
        raise ValueError("未找到任何 JUnit XML 报告文件")
    return found


def check_results(path: Path | Sequence[Path], floor: int, max_skipped: int = 10) -> str:
    xml_files = _resolve_xml_files(path)
    passed = 0
    failed = 0
    skipped = 0
    for xml_file in xml_files:
        root = ElementTree.parse(xml_file).getroot()
        for case in root.iter("testcase"):
            if case.find("failure") is not None or case.find("error") is not None:
                failed += 1
            elif case.find("skipped") is not None:
                skipped += 1
            else:
                passed += 1
    summary = f"passed={passed} skipped={skipped} failed={failed}"
    if failed or passed < floor or skipped > max_skipped:
        raise ValueError(f"{summary}；要求 passed>={floor}、skipped<={max_skipped} 且无失败")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", nargs="+", type=Path)
    parser.add_argument("--floor", type=int, required=True)
    parser.add_argument("--max-skipped", type=int, default=10)
    parser.add_argument("--tier", choices=("full", "docs"), required=True)
    args = parser.parse_args()
    try:
        summary = check_results(args.reports, args.floor, max_skipped=args.max_skipped)
    except (OSError, ElementTree.ParseError, ValueError) as exc:
        parser.exit(1, f"CI 测试结果不满足基线：{exc}\n")
    print(f"tier={args.tier} {summary}")
    if target := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(target).open("a", encoding="utf-8") as output:
            output.write(f"\n测试计数：`tier={args.tier} {summary}`\n")


if __name__ == "__main__":
    main()
