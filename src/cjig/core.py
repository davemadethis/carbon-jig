"""Core git, path, hashing, and board state utilities for carbon-jig (cjig)."""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

CJIG_LAYOUT_VERSION = 1


class CjigError(Exception):
    """Raised on any rule refusal or invalid workflow state."""


def die(msg: str, code: int = 2) -> None:
    print(f"cjig: {msg}", file=sys.stderr)
    sys.exit(code)


def run_git(repo: Path, *args: str, check: bool = False, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=merged_env,
        check=False,
    )
    if check and proc.returncode != 0:
        raise CjigError(f"git {' '.join(args)} failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc


def find_git_roots(cwd: Path | None = None) -> tuple[Path, Path, Path]:
    """Return (worktree_top, main_checkout_top, common_git_dir)."""
    here = (cwd or Path.cwd()).resolve()
    p_top = run_git(here, "rev-parse", "--show-toplevel")
    if p_top.returncode != 0:
        raise CjigError(f"not inside a git repository: {here}")
    top = Path(p_top.stdout.strip()).resolve()
    p_common = run_git(top, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if p_common.returncode != 0:
        raise CjigError("cannot resolve git common dir")
    common = Path(p_common.stdout.strip()).resolve()
    main_top = common.parent.resolve()
    return top, main_top, common


def current_branch(repo: Path) -> str:
    p = run_git(repo, "branch", "--show-current")
    return p.stdout.strip() if p.returncode == 0 else ""


def head_sha(repo: Path, rev: str = "HEAD") -> str:
    p = run_git(repo, "rev-parse", "--verify", rev)
    return p.stdout.strip() if p.returncode == 0 else ""


def git_show_text(repo: Path, rev_path: str) -> str | None:
    p = run_git(repo, "show", rev_path)
    return p.stdout if p.returncode == 0 else None


def read_trunk_json(main_top: Path, trunk: str, rel_path: str, fallback: Any) -> Any:
    raw = git_show_text(main_top, f"{trunk}:{rel_path}")
    if raw is not None:
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass
    disk = main_top / rel_path
    if disk.exists():
        try:
            return json.loads(disk.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return fallback


def load_board(main_top: Path) -> tuple[str, dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Return (trunk_branch, config_dict, systems_dict, jobs_dict) read from trunk first."""
    cfg_disk = main_top / ".cjig" / "config.json"
    trunk = "main"
    if cfg_disk.exists():
        try:
            trunk = json.loads(cfg_disk.read_text(encoding="utf-8")).get("trunk", "main")
        except json.JSONDecodeError:
            pass
    config = read_trunk_json(main_top, trunk, ".cjig/config.json", {"trunk": trunk, "risk": "R0"})
    trunk = config.get("trunk", trunk)
    systems = read_trunk_json(main_top, trunk, ".cjig/systems.json", {"systems": {}, "boards": [], "deep_subsystems": {}, "not_docs": []})
    jobs = read_trunk_json(main_top, trunk, ".cjig/jobs.json", {})
    return trunk, config, systems, jobs


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def matches_any(rel_posix: str, globs: list[str]) -> bool:
    for g in globs:
        if fnmatch.fnmatch(rel_posix, g):
            return True
        if g.endswith("/**"):
            prefix = g[:-3].rstrip("/")
            if rel_posix == prefix or rel_posix.startswith(prefix + "/"):
                return True
    return False


def flatten_systems(systems_doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    flat: dict[str, dict[str, Any]] = {}
    for name, cfg in systems_doc.get("systems", {}).items():
        flat[name] = cfg
        for sub_name, sub_cfg in cfg.get("subsystems", {}).items():
            flat[f"{name}/{sub_name}"] = sub_cfg
    return flat


def is_paperwork_or_doc_path(rel_posix: str, systems_doc: dict[str, Any]) -> bool:
    """True when changing rel_posix cannot break product code or tests (records, notes, docs)."""
    if rel_posix.startswith((
        ".cjig/handoffs/",
        ".cjig/deferred/",
        ".cjig/specs/",
        ".cjig/decisions/",
        ".cjig/ideas/",
        ".cjig/staging/",
        "docs/",
    )) or rel_posix in {"CHANGELOG.md", "README.md", ".cjig/process.md"}:
        # Ensure no system claims this file as executable code
        for cfg in flatten_systems(systems_doc).values():
            if matches_any(rel_posix, cfg.get("code", [])):
                return False
        return True
    return False


def compute_code_hunk_hash(repo: Path, base_ref: str, systems_doc: dict[str, Any]) -> str:
    """Content hash of all non-paperwork changes between base_ref and HEAD.

    Reviews and gate checks bind to this hash rather than raw commit SHAs so
    handoff notes, deferred ledgers, doc edits, and clean trunk catch-ups never
    force redundant re-reviews or full re-checks.
    """
    mb = run_git(repo, "merge-base", base_ref, "HEAD")
    base = mb.stdout.strip() if mb.returncode == 0 else base_ref
    names_proc = run_git(repo, "diff", "--name-only", base, "HEAD")
    code_paths = [
        p.strip()
        for p in names_proc.stdout.splitlines()
        if p.strip() and not is_paperwork_or_doc_path(p.strip(), systems_doc)
    ]
    h = hashlib.sha256()
    for rel in sorted(code_paths):
        p = run_git(repo, "diff", "--no-ext-diff", "--unified=0", base, "HEAD", "--", rel)
        # Strip volatile commit/index header lines so identical hunks hash identically across rebases/merges
        stable_lines = [
            ln for ln in p.stdout.splitlines()
            if not ln.startswith(("index ", "@@ "))
        ]
        h.update(rel.encode("utf-8") + b"\0" + "\n".join(stable_lines).encode("utf-8") + b"\0")
    return h.hexdigest()[:16]


def compute_system_input_hash(repo: Path, sys_name: str, systems_doc: dict[str, Any]) -> str:
    """Hash a system's code, transitive dependencies' code, tests, and check.sh harness."""
    flat = flatten_systems(systems_doc)
    visited: set[str] = set()
    stack = [sys_name]
    globs: list[str] = [".cjig/scripts/check.sh", ".cjig/cjig.py"]
    while stack:
        cur = stack.pop()
        if cur in visited or cur not in flat:
            continue
        visited.add(cur)
        cfg = flat[cur]
        globs.extend(cfg.get("code", []))
        globs.extend(cfg.get("tests", []))
        for dep in cfg.get("depends", []):
            stack.append(dep)
        if "/" in cur:
            parent = cur.split("/", 1)[0]
            stack.append(parent)

    h = hashlib.sha256()
    ls = run_git(repo, "ls-files")
    tracked = [p.strip() for p in ls.stdout.splitlines() if p.strip()]
    for rel in sorted(tracked):
        if matches_any(rel, globs):
            fp = repo / rel
            if fp.is_file():
                h.update(rel.encode("utf-8") + b"\0")
                h.update(hashlib.sha256(fp.read_bytes()).digest())
    return h.hexdigest()[:16]


def touched_systems_for_paths(changed_paths: list[str], systems_doc: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Return (ordered_system_names_with_reverse_deps, ordered_test_entries)."""
    flat = flatten_systems(systems_doc)
    direct: set[str] = set()
    global_trigger = False
    for rel in changed_paths:
        if is_paperwork_or_doc_path(rel, systems_doc):
            continue
        matched = False
        for name, cfg in flat.items():
            if matches_any(rel, cfg.get("code", [])) or matches_any(rel, cfg.get("tests", [])):
                direct.add(name)
                if "/" in name:
                    direct.add(name.split("/", 1)[0])
                matched = True
        if not matched and not rel.startswith(".cjig/"):
            global_trigger = True

    if global_trigger:
        ordered = sorted(flat.keys())
    else:
        expanded = set(direct)
        changed = True
        while changed:
            changed = False
            for name, cfg in flat.items():
                if name not in expanded and any(dep in expanded for dep in cfg.get("depends", [])):
                    expanded.add(name)
                    changed = True
        ordered = sorted(direct) + sorted(expanded - direct)

    tests: list[str] = []
    for s in ordered:
        for t in flat[s].get("tests", []):
            if t not in tests:
                tests.append(t)
    return ordered, tests
