#!/usr/bin/env python3
"""Select the project's real user-level E2E suite for AI Workflow v5.1.

Browser applications with a Playwright config run Playwright. The workflow-template
repository, which has no browser application, runs its CLI user-flow smoke suite.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLAYWRIGHT_CONFIGS = (
    "playwright.config.ts",
    "playwright.config.js",
    "playwright.config.mjs",
    "playwright.config.cjs",
)

def resolve_command(root=ROOT):
    root = Path(root)
    if any((root / name).is_file() for name in PLAYWRIGHT_CONFIGS):
        return ["npx", "playwright", "test", "--reporter=line,html"]
    cli_suite = root / "tests" / "test_cli_e2e.py"
    if cli_suite.is_file():
        return [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_cli_e2e.py", "-v"]
    return None

def main():
    command = resolve_command()
    if not command:
        print("No supported user-level E2E suite found. Add a Playwright config or tests/test_cli_e2e.py.", file=sys.stderr)
        return 2
    print("Running user-level E2E:", " ".join(command))
    result = subprocess.run(command, cwd=ROOT)
    return result.returncode

if __name__ == "__main__":
    raise SystemExit(main())
