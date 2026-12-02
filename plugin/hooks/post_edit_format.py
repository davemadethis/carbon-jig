#!/usr/bin/env python3
"""Antigravity PostToolUse hook for file edits in carbon-jig repos.

Runs .cjig/scripts/format.sh ONLY when .git/cjig/enabled exists (so untrusted
fetched repositories can never auto-execute scripts). Always outputs {}.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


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
                    top = Path(top_p.stdout.strip())
                    common = Path(common_p.stdout.strip())
                    fmt = top / ".cjig" / "scripts" / "format.sh"
                    if (common / "cjig" / "enabled").is_file() and fmt.is_file():
                        subprocess.run(["bash", str(fmt)], cwd=str(top), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    print("{}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
