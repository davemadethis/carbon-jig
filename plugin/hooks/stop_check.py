#!/usr/bin/env python3
"""Antigravity Stop hook for carbon-jig.

Runs .cjig/scripts/check.sh (quick level) ONLY when:
1. terminationReason == "NO_TOOL_CALL" and not continuationActive (no infinite loops!)
2. Untracked <main_top>/.cjig/state/enabled exists (or unmigrated legacy <common>/cjig/enabled)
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

SCOPED_GITIGNORE = "*\n!.gitignore\n"


def allow() -> int:
    print(json.dumps({"decision": "allow"}))
    return 0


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


def _save_stop_cache(main_top: Path, cache: dict[str, str]) -> None:
    sdir = main_top / ".cjig" / "state"
    sdir.mkdir(parents=True, exist_ok=True)
    gi = sdir / ".gitignore"
    if not gi.exists():
        gi.write_text(SCOPED_GITIGNORE, encoding="utf-8")
    (sdir / "stop_cache.json").write_text(json.dumps(cache, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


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
    main_top = _resolve_main_top(repo, common)
    if not _is_checkout_enabled(main_top, common):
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
            cache[repo_key] = tree_hash
            _save_stop_cache(main_top, cache)
        return allow()

    output = "\n".join((proc.stderr or proc.stdout).strip().splitlines()[-30:])
    print(json.dumps({
        "decision": "continue",
        "reason": f"carbon-jig quick check failed (fix before finishing):\n{output}",
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
