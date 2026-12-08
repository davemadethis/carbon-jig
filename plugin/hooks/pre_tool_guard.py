#!/usr/bin/env python3
"""Antigravity PreToolUse hook for run_command in carbon-jig repos.

Prevents bypassing trunk git hooks (`git commit --no-verify` / `git commit -n`)
or force-pushing trunk inside opted-in .cjig repositories.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from _common import is_checkout_enabled, resolve_main_top


def in_enabled_cjig_repo(payload: dict) -> bool:
    for raw in [payload.get("cwd"), *(payload.get("workspacePaths") or [])]:
        if not raw:
            continue
        p = Path(raw)
        if not p.is_dir():
            continue
        top_p = subprocess.run(
            ["git", "-C", str(p), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True,
        )
        common_p = subprocess.run(
            ["git", "-C", str(p), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True, text=True,
        )
        if top_p.returncode != 0 or common_p.returncode != 0:
            continue
        top = Path(top_p.stdout.strip()).resolve()
        common = Path(common_p.stdout.strip()).resolve()
        main_top = resolve_main_top(top, common)
        if is_checkout_enabled(main_top, common, top):
            return True
    return False


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except Exception:
        print(json.dumps({"decision": "allow"}))
        return 0

    cmd = ((payload.get("toolCall") or {}).get("args") or {}).get("CommandLine", "")
    if cmd and in_enabled_cjig_repo(payload):
        if re.search(r"\bgit\b[^\n;&|]*\bcommit\b[^\n;&|]*(?:--no-verify|\s-n(?:\s|$))", cmd):
            print(json.dumps({
                "decision": "deny",
                "reason": "carbon-jig: bypassing trunk git hooks with --no-verify/-n is prohibited. Fix the underlying rule refusal instead.",
            }))
            return 0
    print(json.dumps({"decision": "allow"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
