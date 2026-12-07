#!/usr/bin/env python3
"""Antigravity PostToolUse hook for file edits in carbon-jig repos.

Runs .cjig/scripts/format.sh ONLY when untracked <main_top>/.cjig/state/enabled
exists (or unmigrated legacy <common_git_dir>/cjig/enabled), so untrusted
fetched repositories can never auto-execute scripts. Always outputs {}.
"""
from __future__ import annotations

import json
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


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        args = ((payload.get("toolCall") or {}).get("args") or {})
        target = args.get("Path") or payload.get("cwd") or ((payload.get("workspacePaths") or [None])[0])
        if target:
            start = Path(target)
            start = start if start.is_dir() else start.parent
            if start.is_dir():
                top_p = subprocess.run(["git", "-C", str(start), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
                common_p = subprocess.run(["git", "-C", str(start), "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True)
                if top_p.returncode == 0 and common_p.returncode == 0:
                    top = Path(top_p.stdout.strip()).resolve()
                    common = Path(common_p.stdout.strip()).resolve()
                    main_top = _resolve_main_top(top, common)
                    fmt = top / ".cjig" / "scripts" / "format.sh"
                    if _is_checkout_enabled(main_top, common) and fmt.is_file():
                        subprocess.run(["bash", str(fmt)], cwd=str(top), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    print("{}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
