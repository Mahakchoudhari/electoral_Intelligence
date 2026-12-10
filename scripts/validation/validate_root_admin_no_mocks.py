#!/usr/bin/env python3
"""Fail if Root Admin production frontend still imports retired mock adapters."""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROOT_ADMIN = REPO / "frontend" / "src" / "modules" / "root-admin"

FORBIDDEN_PATTERNS = [
    re.compile(r"mocks/mockRepository"),
    re.compile(r"from\s+['\"].*mocks/"),
    re.compile(r"getMockState\s*\("),
    re.compile(r"withSimulatedDelay\s*\("),
    re.compile(r"subscribeMockRepository\s*\("),
    re.compile(r"subscribeMock\s*:"),
]


def _iter_files() -> list[Path]:
    files: list[Path] = []
    for sub in ("pages", "services", "hooks", "layouts", "components", "routes"):
        base = ROOT_ADMIN / sub
        if not base.exists():
            continue
        files.extend(base.rglob("*.js"))
        files.extend(base.rglob("*.jsx"))
    return sorted({p.resolve() for p in files if p.is_file()})


def main() -> int:
    if not ROOT_ADMIN.is_dir():
        print(f"FAIL: missing Root Admin module at {ROOT_ADMIN}")
        return 1

    mocks_dir = ROOT_ADMIN / "mocks"
    if mocks_dir.exists():
        print(f"FAIL: obsolete mocks directory still present: {mocks_dir}")
        return 1

    violations: list[str] = []
    for path in _iter_files():
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(REPO)
        for pattern in FORBIDDEN_PATTERNS:
            for match in pattern.finditer(text):
                line_no = text.count("\n", 0, match.start()) + 1
                violations.append(f"{rel}:{line_no}: {match.group(0)}")

    if violations:
        print("FAIL: Root Admin production code still references retired mocks:")
        for item in violations:
            print(f"  - {item}")
        return 1

    print("PASS: Root Admin production frontend has no mock adapter imports.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
