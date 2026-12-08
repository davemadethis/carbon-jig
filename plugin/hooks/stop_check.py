#!/usr/bin/env python3
"""Antigravity Stop hook for carbon-jig.

Runs .cjig/scripts/check.sh (quick level) ONLY when:
1. terminationReason == "NO_TOOL_CALL" and not continuationActive (no infinite loops!)
2. Exact-case untracked <main_top>/.cjig/state/enabled exists (or unmigrated legacy <common>/cjig/enabled)
3. The working tree hash changed since the last passing quick check cached in
   <main_top>/.cjig/state/stop_cache.json.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from _common import atomic_write_json, ensure_runtime_state_dir, is_checkout_enabled, resolve_main_top


def allow() -> int:
    print(json.dumps({"decision": "allow"}))
    return 0


def _load_stop_cache(main_top: Path, common: Path, gitdir: Path, repo_key: str) -> dict[str, str]:
    cache: dict[str, str] = {}
    for fp in (common / "cjig" / "stop_cache.json", main_top / ".cjig" / "state" / "stop_cache.json"):
        if fp.is_file():
            try:
                doc = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(doc, dict):
                    for k, v in doc.items():
                        if isinstance(k, str) and isinstance(v, str):
                            cache[k] = v
            except Exception:
                pass
    if repo_key not in cache:
        legacy_qp = gitdir / "cjig" / "quick-passed"
        if legacy_qp.is_file():
            try:
                qval = legacy_qp.read_text(encoding="utf-8").strip()
                if qval:
                    cache[repo_key] = qval
            except Exception:
                pass
    return cache


def _record_stop_cache_pass(main_top: Path, common: Path, gitdir: Path, repo_key: str, tree_hash: str) -> None:
    sdir = ensure_runtime_state_dir(main_top)
    fresh = _load_stop_cache(main_top, common, gitdir, repo_key)
    fresh[repo_key] = tree_hash
    atomic_write_json(sdir / "stop_cache.json", fresh)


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

    common = Path(common_p.stdout.strip()).resolve()
    gitdir = Path(gitdir_p.stdout.strip()).resolve()
    main_top = resolve_main_top(repo, common)
    if not is_checkout_enabled(main_top, common, repo):
        return allow()

    check_sh = repo / ".cjig" / "scripts" / "check.sh"
    if not check_sh.is_file():
        return allow()

    repo_key = str(repo.resolve())
    cache = _load_stop_cache(main_top, common, gitdir, repo_key)
    tree_hash = compute_worktree_hash(repo, gitdir)
    if tree_hash and cache.get(repo_key) == tree_hash:
        return allow()

    proc = subprocess.run(["bash", str(check_sh)], cwd=str(repo), capture_output=True, text=True)
    if proc.returncode == 0:
        if tree_hash:
            _record_stop_cache_pass(main_top, common, gitdir, repo_key, tree_hash)
        return allow()

    output = "\n".join((proc.stderr or proc.stdout).strip().splitlines()[-30:])
    print(json.dumps({
        "decision": "continue",
        "reason": f"carbon-jig quick check failed (fix before finishing):\n{output}",
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
