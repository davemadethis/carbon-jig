#!/usr/bin/env python3
"""Antigravity SessionStart hook for carbon-jig.

Reads workspacePaths / cwd from stdin JSON. If inside a .cjig repository with
active worktrees, open jobs, or staged items, injects a concise systemMessage
orienting the session as hubnode or subnode. Never blocks startup.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def resolve_repo(payload: dict) -> Path | None:
    candidates = []
    if payload.get("cwd"):
        candidates.append(payload["cwd"])
    for wp in payload.get("workspacePaths") or []:
        candidates.append(wp)
    for raw in candidates:
        p = Path(raw)
        if not p.is_dir():
            continue
        top = subprocess.run(["git", "-C", str(p), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
        if top.returncode == 0:
            root = Path(top.stdout.strip()).resolve()
            if (root / ".cjig").is_dir():
                return root
    return None


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except Exception:
        payload = {}

    top = resolve_repo(payload)
    if top is None:
        print("{}")
        return 0

    try:
        common_p = subprocess.run(
            ["git", "-C", str(top), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True, text=True, check=True,
        )
        common = Path(common_p.stdout.strip()).resolve()
        main_top = common.parent.resolve()
        branch = subprocess.run(["git", "-C", str(top), "branch", "--show-current"], capture_output=True, text=True).stdout.strip()
        jobs_fp = main_top / ".cjig" / "jobs.json"
        jobs = json.loads(jobs_fp.read_text(encoding="utf-8")) if jobs_fp.is_file() else {}
        staging_dir = main_top / ".cjig" / "staging"
        staged = [f.name for f in staging_dir.iterdir() if not f.name.startswith(".")] if staging_dir.is_dir() else []

        msg = ""
        if top != main_top:
            msg = (
                f"carbon-jig: subnode session in worktree '{top.name}' (branch '{branch}'). "
                f"Read AGENTS.md and activate the matching cjig role skill (`cjig-worker`, `cjig-reviewer`, or `cjig-investigator`)."
            )
        elif jobs or staged:
            parts = []
            if jobs:
                parts.append(f"{len(jobs)} open job(s)")
            if staged:
                parts.append(f"{len(staged)} staged file(s)")
            msg = (
                f"carbon-jig: trunk hubnode checkout ({', '.join(parts)}). "
                f"Run `python3 .cjig/cjig.py status` and `python3 .cjig/cjig.py next` or activate `cjig-hub`."
            )

        if msg:
            print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}))
        else:
            print("{}")
    except Exception:
        print("{}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
