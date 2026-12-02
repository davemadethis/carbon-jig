#!/usr/bin/env python3
"""Antigravity Stop hook for carbon-jig.

Runs .cjig/scripts/check.sh (quick level) ONLY when:
1. terminationReason == "NO_TOOL_CALL" and not continuationActive (no infinite loops!)
2. .git/cjig/enabled exists in the checkout
3. The working tree hash changed since the last passing quick check (and isn't
   solely board/staging paperwork).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def allow() -> int:
    print(json.dumps({"decision": "allow"}))
    return 0


def compute_worktree_hash(top: Path, git_dir: Path) -> str:
    idx_src = git_dir / "index"
    fd, tmp_idx = tempfile.mkstemp(prefix="cjig-idx-")
    os.close(fd)
    try:
        if idx_src.is_file():
            shutil.copy2(idx_src, tmp_idx)
        else:
            Path(tmp_idx).unlink(missing_ok=True)
        env = os.environ.copy()
        env["GIT_INDEX_FILE"] = tmp_idx
        a = subprocess.run(["git", "-C", str(top), "add", "-A"], env=env, capture_output=True, text=True)
        if a.returncode != 0:
            return ""
        w = subprocess.run(["git", "-C", str(top), "write-tree"], env=env, capture_output=True, text=True)
        return w.stdout.strip() if w.returncode == 0 else ""
    finally:
        Path(tmp_idx).unlink(missing_ok=True)


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except Exception:
        return allow()

    if payload.get("continuationActive") or payload.get("terminationReason") != "NO_TOOL_CALL":
        return allow()

    repo = None
    for raw in [payload.get("cwd"), *(payload.get("workspacePaths") or [])]:
        if raw and Path(raw).is_dir():
            t = subprocess.run(["git", "-C", str(raw), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
            if t.returncode == 0 and (Path(t.stdout.strip()) / ".cjig").is_dir():
                repo = Path(t.stdout.strip()).resolve()
                break
    if repo is None:
        return allow()

    common_p = subprocess.run(["git", "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True)
    gitdir_p = subprocess.run(["git", "-C", str(repo), "rev-parse", "--absolute-git-dir"], capture_output=True, text=True)
    if common_p.returncode != 0 or gitdir_p.returncode != 0:
        return allow()

    common = Path(common_p.stdout.strip())
    gitdir = Path(gitdir_p.stdout.strip())
    if not (common / "cjig" / "enabled").is_file():
        return allow()

    check_sh = repo / ".cjig" / "scripts" / "check.sh"
    if not check_sh.is_file():
        return allow()

    state_dir = gitdir / "cjig"
    state_dir.mkdir(parents=True, exist_ok=True)
    stamp_fp = state_dir / "quick-passed"
    tree_hash = compute_worktree_hash(repo, gitdir)
    if tree_hash and stamp_fp.is_file() and stamp_fp.read_text(encoding="utf-8").strip() == tree_hash:
        return allow()

    proc = subprocess.run(["bash", str(check_sh)], cwd=str(repo), capture_output=True, text=True)
    if proc.returncode == 0:
        if tree_hash:
            stamp_fp.write_text(tree_hash + "\n", encoding="utf-8")
        return allow()

    output = "\n".join((proc.stderr or proc.stdout).strip().splitlines()[-30:])
    print(json.dumps({
        "decision": "continue",
        "reason": f"carbon-jig quick check failed (fix before finishing):\n{output}",
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
