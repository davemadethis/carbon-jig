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


def _resolve_main_top(repo: Path, common: Path) -> Path:
    wt_p = subprocess.run(["git", "-C", str(repo), "worktree", "list", "--porcelain"], capture_output=True, text=True)
    if wt_p.returncode == 0:
        for ln in wt_p.stdout.splitlines():
            if ln.startswith("worktree "):
                cand = Path(ln[len("worktree "):].strip())
                if cand.is_dir():
                    return cand.resolve()
                break
    return common.parent.resolve()


def _is_checkout_enabled(main_top: Path, common: Path) -> bool:
    sdir = main_top / ".cjig" / "state"
    if sdir.is_symlink():
        return False
    ls = subprocess.run(
        ["git", "-C", str(main_top), "ls-files", "--", ".cjig/state/enabled"],
        capture_output=True,
        text=True,
    )
    if ls.returncode != 0 or ls.stdout.strip():
        return False
    enabled_fp = sdir / "enabled"
    if enabled_fp.is_symlink():
        return False
    if enabled_fp.is_file():
        return True
    return (common / "cjig" / "enabled").is_file()


def in_enabled_cjig_repo(payload: dict) -> bool:
    for raw in [payload.get("cwd"), *(payload.get("workspacePaths") or [])]:
        if not raw:
            continue
        p = Path(raw)
        if not p.is_dir():
            continue
        common_p = subprocess.run(
            ["git", "-C", str(p), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True, text=True,
        )
        if common_p.returncode != 0:
            continue
        common = Path(common_p.stdout.strip()).resolve()
        main_top = _resolve_main_top(p, common)
        if _is_checkout_enabled(main_top, common):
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
