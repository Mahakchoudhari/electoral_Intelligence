#!/usr/bin/env python3
"""Static FE honesty crawl for Root Admin production-readiness.

Fails when:
- Enabled (non-disabled) controls appear to invoke known forever-501 endpoints
- Mock repository / demo-repository copy remains in production pages
- Capability-gated write UIs advertise writes while calling stub 501 paths

Does not start a browser. Pair with Playwright UAT checklist when credentials exist.

Usage:
  .venv/bin/python scripts/validation/validate_root_admin_fe_honesty.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROOT_ADMIN = REPO / "frontend" / "src" / "modules" / "root-admin"

# Forever-blocked API paths that must never be wired to enabled buttons.
FOREVER_501_SNIPPETS = (
    "database/refresh",
    "import-batches/refresh",
    "settings/demo/reset",
    "settings/reset-demo",
    "resetDemo",
    "refreshDatabase",
)

MOCK_COPY_PATTERNS = (
    re.compile(r"Demo Repository Active", re.I),
    re.compile(r"mockRepository"),
    re.compile(r"getMockState\s*\("),
    re.compile(r"withSimulatedDelay\s*\("),
    re.compile(r"silent mock", re.I),
    re.compile(r"dummy data", re.I),
)

# Heuristic: button/onClick that mentions a write verb without disabled nearby.
ENABLED_WRITE_HINTS = (
    re.compile(
        r"<button(?![^>]*\bdisabled\b)[^>]*>[^<]*(?:Save|Commit|Apply|Resolve|Rollback|Create Boundary)[^<]*</button>",
        re.I | re.S,
    ),
)


def _iter_files() -> list[Path]:
    files: list[Path] = []
    for sub in ("pages", "services", "hooks", "components", "routes"):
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

    violations: list[str] = []
    notes: list[str] = []

    for path in _iter_files():
        text = path.read_text(encoding="utf-8")
        rel = str(path.relative_to(REPO))

        for pattern in MOCK_COPY_PATTERNS:
            for match in pattern.finditer(text):
                line_no = text.count("\n", 0, match.start()) + 1
                violations.append(f"{rel}:{line_no}: mock/demo copy → {match.group(0)!r}")

        for snippet in FOREVER_501_SNIPPETS:
            if snippet not in text:
                continue
            # Allow documentation comments that explicitly say disabled/501.
            for i, line in enumerate(text.splitlines(), 1):
                if snippet not in line:
                    continue
                lowered = line.lower()
                if any(
                    tok in lowered
                    for tok in ("501", "disabled", "not available", "forever", "ops-only", "deprecated")
                ):
                    continue
                # Active call sites are a violation.
                if any(tok in line for tok in ("fetch(", "api.", "post(", "Post(", "onClick")):
                    violations.append(f"{rel}:{i}: forever-501 path used in live call → {snippet}")

        # Phase-1 honesty: GIS editor may keep disabled write controls while A lands.
        if rel.endswith("BoundaryEditorPage.jsx"):
            if "disabled" not in text and ("Save" in text or "upload-apply" in text.lower()):
                violations.append(f"{rel}: GIS write controls present without disabled attributes")
            if re.search(r"Phase 1.*read-only", text, re.I):
                notes.append(f"{rel}: still shows Phase-1 read-only banner (expected until Workstream A)")

        if rel.endswith("ImportsPage.jsx"):
            if re.search(r"commitImportBatch|commit\(", text) and "disabled" not in text:
                # Broad note — commit buttons must stay disabled until C lands.
                if re.search(r"<button(?![^>]*disabled)[^>]*>[^<]*Commit", text, re.I | re.S):
                    violations.append(f"{rel}: enabled Commit button without disabled attribute")

        if rel.endswith("ResultsPage.jsx"):
            if "Mutations" in text and "disabled" not in text.lower():
                violations.append(f"{rel}: results mutations UI missing disabled marker")

    # Capability client must not invent write=true locally.
    settings_api = ROOT_ADMIN / "services" / "api" / "settingsApi.js"
    if settings_api.exists():
        body = settings_api.read_text(encoding="utf-8")
        if "production_refresh: true" in body or "demo_reset_available: true" in body:
            violations.append(f"{settings_api.relative_to(REPO)}: hard-coded dangerous capability true")

    print("=== Root Admin FE honesty ===")
    for note in notes:
        print(f"NOTE: {note}")

    if violations:
        print("FAIL: FE honesty violations:")
        for item in violations:
            print(f"  - {item}")
        return 1

    print("PASS: no mock copy; forever-501 paths not wired to live FE calls.")
    if notes:
        print(f"INFO: {len(notes)} transitional Phase-1 banners noted (not failures).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
