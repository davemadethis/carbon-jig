#!/usr/bin/env python3
"""cjig.py — Compiled carbon-jig single-file CLI and trunk git-hook engine.

AUTO-GENERATED from src/cjig/*.py by scripts/build_cjig.py. Do not edit by hand;
edit src/cjig/ and run `python3 scripts/build_cjig.py`.
Stdlib Python >=3.10 only. Zero AI-tool or third-party dependencies.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any
import argparse
import datetime as dt
import unicodedata
from typing import Any, Callable
import ast
import fcntl
import stat
import time

# ===== MODULE: core.py =====
"""Core git, path, worktree resolution, hashing, and board state utilities for carbon-jig (cjig)."""


CJIG_LAYOUT_VERSION = 1
SCOPED_GITIGNORE = "*\n!.gitignore\n"
PRUNED_WALK_DIRS = {"node_modules", "__pycache__", "build", "dist", "out", "target"}


class CjigError(Exception):
    """Raised on any rule refusal or invalid workflow state."""


def die(msg: str, code: int = 2) -> None:
    print(f"cjig: {msg}", file=sys.stderr)
    sys.exit(code)


def loads_strict_json(raw: str, label: str = "JSON") -> Any:
    """Parse JSON while rejecting duplicate object keys at any nesting depth."""
    def check_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise CjigError(f"{label}: duplicate JSON key '{k}'")
            out[k] = v
        return out

    try:
        return json.loads(raw, object_pairs_hook=check_pairs)
    except json.JSONDecodeError as exc:
        raise CjigError(f"{label}: invalid JSON: {exc}") from exc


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


def resolve_main_worktree(repo: Path, common: Path) -> Path:
    """Resolve the trunk/main checkout directory across linked worktrees."""
    wt_proc = run_git(repo, "worktree", "list", "--porcelain")
    if wt_proc.returncode == 0:
        for ln in wt_proc.stdout.splitlines():
            if ln.startswith("worktree "):
                cand = Path(ln[len("worktree "):].strip())
                if cand.is_dir():
                    return cand.resolve()
                break
    return common.parent.resolve()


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
    main_top = resolve_main_worktree(top, common)
    return top, main_top, common


def iter_repo_files(root: Path) -> list[tuple[Path, str]]:
    """Walk non-dot, non-build repository files while pruning .git/ and .cjig/ subtrees."""
    out: list[tuple[Path, str]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if not d.startswith(".") and d not in PRUNED_WALK_DIRS
        )
        base = Path(dirpath)
        for fname in sorted(filenames):
            if fname.startswith("."):
                continue
            fp = base / fname
            if fp.is_file():
                out.append((fp, fp.relative_to(root).as_posix()))
    out.sort(key=lambda item: item[1])
    return out


def atomic_write_text(target: Path, content: str) -> None:
    """Write text atomically via a PID-scoped temporary file in target.parent + os.replace."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{target.name}.tmp.{os.getpid()}"
    try:
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, target)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def ensure_scoped_gitignore(
    dir_path: Path,
    main_top: Path | None = None,
    *,
    tracked_init: bool = False,
) -> Path:
    dir_path.mkdir(parents=True, exist_ok=True)
    gi = dir_path / ".gitignore"
    if tracked_init:
        atomic_write_text(gi, SCOPED_GITIGNORE)
        return dir_path
    if not gi.exists():
        if main_top is not None:
            try:
                gi_rel = gi.resolve().relative_to(main_top.resolve()).as_posix()
                is_tracked = run_git(main_top, "ls-files", "--error-unmatch", gi_rel).returncode == 0
            except ValueError:
                is_tracked = False
            atomic_write_text(gi, SCOPED_GITIGNORE if is_tracked else "*\n")
        else:
            atomic_write_text(gi, SCOPED_GITIGNORE)
    return dir_path


def state_dir(main_top: Path, *, create: bool = True) -> Path:
    d = main_top / ".cjig" / "state"
    if create:
        ensure_scoped_gitignore(d, main_top, tracked_init=False)
    return d


def setups_dir(main_top: Path, *, create: bool = True) -> Path:
    d = main_top / ".cjig" / "setups"
    if create:
        ensure_scoped_gitignore(d, main_top, tracked_init=False)
    return d


def inspect_enabled_tracking_hazard(repo: Path) -> tuple[bool, str]:
    """Check symlinks, embedded .git/submodules, gitlinks (160000), and case-folded index tracking."""
    cjig_dir = repo / ".cjig"
    sdir = cjig_dir / "state"
    enabled_fp = sdir / "enabled"
    if cjig_dir.is_symlink() or sdir.is_symlink() or enabled_fp.is_symlink():
        return True, "'.cjig/state/enabled' path traverses a symlink"
    if (
        (cjig_dir / ".git").exists()
        or (cjig_dir / ".git").is_symlink()
        or (sdir / ".git").exists()
        or (sdir / ".git").is_symlink()
    ):
        return True, "'.cjig' or '.cjig/state' contains an embedded .git entry"
    ls = run_git(
        repo,
        "ls-files",
        "--stage",
        "-z",
        "--",
        ":(icase).cjig",
        ":(icase).cjig/state",
        ":(icase).cjig/state/enabled",
    )
    if ls.returncode != 0:
        return True, "git ls-files failed"
    for raw_entry in ls.stdout.split("\0"):
        if not raw_entry or "\t" not in raw_entry:
            continue
        meta, rel_path = raw_entry.split("\t", 1)
        tokens = meta.split()
        mode = tokens[0] if tokens else ""
        p_low = rel_path.replace("\\", "/").lower().rstrip("/")
        if p_low in {".cjig", ".cjig/state"}:
            return True, f"'{rel_path}' is tracked in git (mode {mode})"
        if p_low == ".cjig/state/enabled" or p_low.startswith(".cjig/state/enabled/"):
            return True, f"'{rel_path}' is tracked in git (mode {mode})"
        if mode in {"120000", "160000"} and p_low.startswith(".cjig/state/"):
            return True, f"'{rel_path}' is a tracked symlink or submodule in git (mode {mode})"
    return False, ""


def is_enabled_file_tracked(repo: Path) -> bool:
    """True when .cjig/state/enabled (any casing), symlink, or submodule hazard is tracked in git."""
    hazard, _ = inspect_enabled_tracking_hazard(repo)
    return hazard


def is_checkout_enabled(main_top: Path, common: Path, top: Path | None = None) -> bool:
    """True only when an exact-case, untracked .cjig/state/enabled exists (or unmigrated legacy .git/cjig/enabled)."""
    hazard, _ = inspect_enabled_tracking_hazard(main_top)
    if hazard:
        return False
    if top is not None and top.resolve() != main_top.resolve():
        wt_hazard, _ = inspect_enabled_tracking_hazard(top)
        if wt_hazard:
            return False
    cjig_dir = main_top / ".cjig"
    sdir = cjig_dir / "state"
    enabled_fp = sdir / "enabled"
    if enabled_fp.exists():
        if not enabled_fp.is_file():
            return False
        try:
            if (
                ".cjig" not in os.listdir(main_top)
                or "state" not in os.listdir(cjig_dir)
                or "enabled" not in os.listdir(sdir)
            ):
                return False
        except OSError:
            return False
        return True
    return (common / "cjig" / "enabled").is_file()


def read_jsonl_file(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        if ln.strip():
            try:
                rec = json.loads(ln)
                if isinstance(rec, dict):
                    out.append(rec)
            except json.JSONDecodeError:
                pass
    return out


def read_state_jsonl(main_top: Path, common: Path, name: str) -> list[dict[str, Any]]:
    """Read and merge legacy <common>/cjig/<name> records with <main_top>/.cjig/state/<name>."""
    legacy_fp = common / "cjig" / name
    new_fp = state_dir(main_top, create=False) / name
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for fp in (legacy_fp, new_fp):
        for rec in read_jsonl_file(fp):
            key = json.dumps(rec, sort_keys=True, ensure_ascii=False)
            if key not in seen:
                seen.add(key)
                merged.append(rec)
    return merged


def append_state_jsonl(main_top: Path, name: str, rec: dict[str, Any]) -> None:
    """Append a JSONL record exclusively to <main_top>/.cjig/state/<name>."""
    target = state_dir(main_top, create=True) / name
    with target.open("a", encoding="utf-8") as fp:
        fp.write(json.dumps(rec, ensure_ascii=False) + "\n")


def migrate_legacy_git_cjig_state(main_top: Path, common: Path) -> None:
    """Migrate legacy <common>/cjig/ runtime files atomically into <main_top>/.cjig/state/ and clean up."""
    legacy_dir = common / "cjig"
    if not legacy_dir.is_dir():
        return
    sdir = state_dir(main_top, create=True)

    legacy_enabled = legacy_dir / "enabled"
    new_enabled = sdir / "enabled"
    if legacy_enabled.is_file():
        if not new_enabled.is_file():
            atomic_write_text(new_enabled, legacy_enabled.read_text(encoding="utf-8", errors="replace"))
        legacy_enabled.unlink()

    for jname in ("reviews.jsonl", "checks.jsonl"):
        lfp = legacy_dir / jname
        if lfp.is_file():
            merged = read_state_jsonl(main_top, common, jname)
            nfp = sdir / jname
            if merged:
                atomic_write_text(
                    nfp,
                    "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in merged),
                )
            elif not nfp.exists():
                atomic_write_text(nfp, lfp.read_text(encoding="utf-8", errors="replace"))
            lfp.unlink()

    ltriage = legacy_dir / "triage.json"
    ntriage = sdir / "triage.json"
    if ltriage.is_file():
        ldoc: dict[str, Any] = {}
        ndoc: dict[str, Any] = {}
        try:
            parsed_l = json.loads(ltriage.read_text(encoding="utf-8"))
            if isinstance(parsed_l, dict):
                ldoc = parsed_l
        except json.JSONDecodeError:
            pass
        if ntriage.is_file():
            try:
                parsed_n = json.loads(ntriage.read_text(encoding="utf-8"))
                if isinstance(parsed_n, dict):
                    ndoc = parsed_n
            except json.JSONDecodeError:
                pass
        if ldoc or not ntriage.is_file():
            atomic_write_text(ntriage, json.dumps({**ldoc, **ndoc}, indent=2, ensure_ascii=False) + "\n")
        ltriage.unlink()

    ldraft = legacy_dir / "roadmap-draft.json"
    ndraft = sdir / "roadmap-draft.json"
    if ldraft.is_file():
        if not ndraft.is_file():
            atomic_write_text(ndraft, ldraft.read_text(encoding="utf-8", errors="replace"))
        ldraft.unlink()

    lstop = legacy_dir / "stop_cache.json"
    lquick = legacy_dir / "quick-passed"
    nstop = sdir / "stop_cache.json"
    if lstop.is_file() or lquick.is_file():
        scache: dict[str, Any] = {}
        has_lquick = lquick.is_file()
        has_lstop = lstop.is_file()
        if has_lquick:
            qhash = lquick.read_text(encoding="utf-8", errors="ignore").strip()
            if qhash:
                scache[str(main_top.resolve())] = qhash
        if has_lstop:
            try:
                parsed_s = json.loads(lstop.read_text(encoding="utf-8"))
                if isinstance(parsed_s, dict):
                    scache.update(parsed_s)
            except json.JSONDecodeError:
                pass
        if nstop.is_file():
            try:
                parsed_ns = json.loads(nstop.read_text(encoding="utf-8"))
                if isinstance(parsed_ns, dict):
                    scache.update(parsed_ns)
            except json.JSONDecodeError:
                pass
        if scache or not nstop.is_file():
            atomic_write_text(nstop, json.dumps(scache, indent=2, ensure_ascii=False) + "\n")
        if has_lquick:
            lquick.unlink()
        if has_lstop:
            lstop.unlink()

    try:
        legacy_dir.rmdir()
    except OSError:
        pass


def file_safe_job_name(name: str) -> str:
    return name.strip().replace("/", "-")


def validate_job_name_for_open(name: str, open_jobs: dict[str, Any]) -> None:
    clean = name.strip()
    if not clean or any(ch.isspace() for ch in clean):
        raise CjigError(f"invalid job name '{name}'")
    safe = file_safe_job_name(clean)
    if clean.startswith(("_gate-", "gate-")) or safe.startswith(("_gate-", "gate-")):
        raise CjigError(
            f"invalid job name '{name}': '_gate-' and 'gate-' prefixes are reserved for gate scratch checkouts"
        )
    for other in open_jobs:
        if other != clean and file_safe_job_name(other) == safe:
            raise CjigError(
                f"cannot open '{name}': safe stem '{safe}' collides with already-open job '{other}'"
            )


def worktrees_root(main_top: Path, config: dict[str, Any] | None = None) -> Path:
    raw = str((config or {}).get("worktrees_dir", "") or ".cjig/worktrees").strip()
    cand = Path(raw).expanduser()
    return cand.resolve() if cand.is_absolute() else (main_top / cand).resolve()


def ensure_worktrees_gitignore(wt_root: Path, main_top: Path, *, tracked_init: bool = False) -> None:
    wt_root.mkdir(parents=True, exist_ok=True)
    try:
        rel_root = wt_root.resolve().relative_to(main_top.resolve())
    except ValueError:
        return
    gi = wt_root / ".gitignore"
    if tracked_init:
        gi.write_text(SCOPED_GITIGNORE, encoding="utf-8")
        return
    if not gi.exists():
        gi_rel = (rel_root / ".gitignore").as_posix()
        is_tracked = run_git(main_top, "ls-files", "--error-unmatch", gi_rel).returncode == 0
        gi.write_text(SCOPED_GITIGNORE if is_tracked else "*\n", encoding="utf-8")


def ensure_runtime_gitignores(main_top: Path, config: dict[str, Any] | None = None) -> None:
    """Ensure .cjig/{worktrees,state,setups}/.gitignore exist with scoped `*\n!.gitignore\n`."""
    default_wt = (main_top / ".cjig" / "worktrees").resolve()
    wt_root = worktrees_root(main_top, config)
    ensure_worktrees_gitignore(wt_root, main_top, tracked_init=(wt_root == default_wt))
    for sub in ("worktrees", "state", "setups"):
        ensure_scoped_gitignore(main_top / ".cjig" / sub, main_top, tracked_init=True)


def git_worktree_for_branch(main_top: Path, branch: str) -> Path | None:
    proc = run_git(main_top, "worktree", "list", "--porcelain")
    if proc.returncode != 0:
        return None
    cur_wt: Path | None = None
    want_ref = f"refs/heads/{branch}"
    for ln in proc.stdout.splitlines():
        if ln.startswith("worktree "):
            cur_wt = Path(ln[len("worktree "):].strip()).resolve()
        elif ln.startswith("branch ") and cur_wt is not None:
            ref = ln[len("branch "):].strip()
            if ref == want_ref and cur_wt != main_top.resolve() and cur_wt.is_dir():
                return cur_wt
        elif not ln.strip():
            cur_wt = None
    return None


def job_worktree_path(
    main_top: Path,
    common: Path,
    job: str,
    jobs: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
) -> Path:
    """Resolve an open job's worktree outside .git/ with jobs.json, git worktree list, and legacy fallback."""
    jcfg = (jobs or {}).get(job)
    jdict = jcfg if isinstance(jcfg, dict) else {}
    branch = str(jdict.get("branch", job))
    explicit_raw = jdict.get("worktree")
    explicit_wt: Path | None = None
    if explicit_raw:
        ep = Path(str(explicit_raw)).expanduser()
        explicit_wt = ep.resolve() if ep.is_absolute() else (main_top / ep).resolve()
        if explicit_wt.is_dir():
            return explicit_wt

    listed = git_worktree_for_branch(main_top, branch)
    if listed is not None:
        return listed

    default_wt = worktrees_root(main_top, config) / file_safe_job_name(job)
    if default_wt.is_dir():
        return default_wt

    legacy_wt = common / "cjig" / "worktrees" / job
    if legacy_wt.is_dir():
        return legacy_wt

    return explicit_wt or default_wt


def gate_worktree_path(main_top: Path, config: dict[str, Any] | None, job: str) -> Path:
    wt_root = worktrees_root(main_top, config)
    ensure_worktrees_gitignore(wt_root, main_top, tracked_init=False)
    return wt_root / f"_gate-{file_safe_job_name(job)}"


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
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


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
    )) or rel_posix in {"CHANGELOG.md", "README.md", ".cjig/process.md", ".cjig/roadmap.json"}:
        for cfg in flatten_systems(systems_doc).values():
            if matches_any(rel_posix, cfg.get("code", [])):
                return False
        return True
    return False


def compute_code_hunk_hash(repo: Path, base_ref: str, systems_doc: dict[str, Any]) -> str:
    """Content hash of all non-paperwork changes between base_ref and HEAD."""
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

# ===== MODULE: repos_staging.py =====
"""Shared ~/.config/jig/repos.json registry, cross-repo staging, and tool feedback loop."""



KINDS = (
    "spec",
    "doc",
    "decisions",
    "user-story",
    "feature-request",
    "feedback",
    "roadmap",
    "pin-bump",
)
HEADER_KEYS = (
    "staged",
    "target",
    "kind",
    "change",
    "destination",
    "source",
    "status",
)
VALID_CHANGES = {"new", "update", "append", "amend", "replace"}
PROSE_DEST_KINDS = {"feedback", "user-story", "feature-request"}


def repos_file() -> Path:
    raw = os.environ.get("JIG_CONFIG", "").strip()
    if raw:
        cand = Path(raw).expanduser()
        if cand.suffix == ".json" or cand.is_file():
            return cand
        return cand / "repos.json"
    xdg = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))).expanduser()
    return xdg / "jig" / "repos.json"


def feedback_dir() -> Path:
    return repos_file().parent / "feedback"


def _fold_punct(name: str) -> str:
    norm = unicodedata.normalize("NFKD", name)
    ascii_only = "".join(ch for ch in norm if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "", ascii_only.lower())


def inspect_checkout_meta(checkout: Path) -> dict[str, str]:
    """Read live tool, kind, and board name from a checkout without mutating repos.json."""
    candidates = [
        ("cjig", checkout / ".cjig" / "config.json"),
        ("jig", checkout / ".jig" / "process" / "config.json"),
        ("jig", checkout / ".jig" / "config.json"),
    ]
    for tool, cfg_fp in candidates:
        if cfg_fp.is_file():
            try:
                cfg = json.loads(cfg_fp.read_text(encoding="utf-8"))
                if isinstance(cfg, dict):
                    kind = str(cfg.get("kind", "") or "").strip()
                    if not kind:
                        if (checkout / ".cjig" / "para.json").is_file() or (checkout / ".jig" / "process" / "para.json").is_file():
                            kind = "para"
                        else:
                            kind = "standalone"
                    return {
                        "tool": tool,
                        "kind": kind,
                        "board_name": str(cfg.get("name", "") or "").strip(),
                    }
            except json.JSONDecodeError:
                pass
    return {"tool": "none", "kind": "plain", "board_name": ""}


def _load_repos_envelope() -> tuple[str, dict[str, Any], dict[str, dict[str, Any]]]:
    rf = repos_file()
    if not rf.is_file():
        return "flat", {}, {}
    try:
        raw = json.loads(rf.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CjigError(f"{rf}: invalid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise CjigError(f"{rf}: top-level JSON value must be an object")

    if "repos" in raw and isinstance(raw["repos"], dict) and "path" not in raw["repos"]:
        mode = "wrapped"
        meta = {k: v for k, v in raw.items() if k != "repos"}
        src_entries = raw["repos"]
    else:
        mode = "flat"
        meta = {}
        src_entries = {}
        for k, v in raw.items():
            if isinstance(v, dict) and "path" in v:
                src_entries[k] = v
            elif isinstance(v, str):
                src_entries[k] = {"path": v}
            else:
                meta[k] = v

    entries: dict[str, dict[str, Any]] = {}
    for k, v in src_entries.items():
        if isinstance(v, dict):
            copied = dict(v)
            copied.pop("kind", None)
            entries[str(k)] = copied
        elif isinstance(v, str):
            entries[str(k)] = {"path": v}
    return mode, meta, entries


def load_repos() -> dict[str, dict[str, Any]]:
    _, _, entries = _load_repos_envelope()
    return entries


def save_repos(entries: dict[str, dict[str, Any]], mode: str | None = None, meta: dict[str, Any] | None = None) -> None:
    rf = repos_file()
    if mode is None or meta is None:
        cur_mode, cur_meta, _ = _load_repos_envelope()
        mode = mode or cur_mode
        meta = cur_meta if meta is None else meta

    clean_entries: dict[str, dict[str, Any]] = {}
    for name, entry in entries.items():
        ed = dict(entry)
        ed.pop("kind", None)
        clean_entries[name] = ed

    out_doc = {**meta, "repos": clean_entries} if mode == "wrapped" else {**meta, **clean_entries}
    write_json(rf, out_doc)


def resolve_repo_query(
    query: str,
    entries: dict[str, dict[str, Any]] | None = None,
    *,
    strict_near_miss: bool = True,
) -> tuple[str, dict[str, Any]] | None:
    """Match repo name case-insensitively across names, aliases, and checkout config name."""
    if entries is None:
        entries = load_repos()
    q = query.strip()
    if not q:
        return None
    q_low = q.lower()

    # Pass 1: exact case-insensitive match on listed key, aliases, or checkout board name
    board_names: dict[str, str] = {}
    for name, entry in entries.items():
        if name.lower() == q_low:
            return name, entry
        aliases = [str(a) for a in entry.get("aliases", []) if isinstance(a, str)]
        if any(a.lower() == q_low for a in aliases):
            return name, entry
        raw_p = str(entry.get("path", "") or "").strip()
        if raw_p:
            cp = Path(raw_p).expanduser()
            if cp.is_dir():
                bname = inspect_checkout_meta(cp)["board_name"]
                board_names[name] = bname
                if bname and bname.lower() == q_low:
                    return name, entry

    # Pass 2: punctuation/diacritic near-miss refusal (e.g. MyApp vs my-app)
    if strict_near_miss:
        q_fold = _fold_punct(q)
        if q_fold:
            for name, entry in entries.items():
                cands = [name, *[str(a) for a in entry.get("aliases", []) if isinstance(a, str)]]
                if board_names.get(name):
                    cands.append(board_names[name])
                if any(_fold_punct(c) == q_fold for c in cands if c):
                    raise CjigError(
                        f"near-miss repo name '{q}': registered as '{name}' "
                        f"(use '{name}' or add an alias via 'cjig repos alias {name} {q}')"
                    )
    return None


def repo_path(name: str, *, strict_near_miss: bool = False) -> Path | None:
    found = resolve_repo_query(name, strict_near_miss=strict_near_miss)
    if found is None:
        return None
    raw_p = str(found[1].get("path", "") or "").strip()
    if not raw_p:
        return None
    p = Path(raw_p).expanduser()
    return p.resolve() if p.exists() else p


def names_this_repo(target: str, main_top: Path) -> bool:
    t_low = target.strip().lower()
    if not t_low:
        return False
    known: set[str] = {main_top.name.lower()}
    meta = inspect_checkout_meta(main_top)
    if meta["board_name"]:
        known.add(meta["board_name"].lower())
    try:
        entries = load_repos()
    except CjigError:
        entries = {}
    for name, entry in entries.items():
        raw_p = str(entry.get("path", "") or "").strip()
        if raw_p:
            ep = Path(raw_p).expanduser()
            if ep.exists() and ep.resolve() == main_top.resolve():
                known.add(name.lower())
                for a in entry.get("aliases", []):
                    if isinstance(a, str):
                        known.add(a.lower())
    return t_low in known


def cmd_repos(args: argparse.Namespace) -> int:
    action = args.repos_cmd or "list"
    mode, meta, entries = _load_repos_envelope()

    if action == "list":
        if not entries:
            print(f"No repositories registered in {repos_file()}.")
        else:
            for name in sorted(entries):
                entry = entries[name]
                raw_p = str(entry.get("path", "") or "")
                p = Path(raw_p).expanduser()
                exists = p.is_dir()
                info = inspect_checkout_meta(p) if exists else {"tool": "missing", "kind": "missing", "board_name": ""}
                aliases = entry.get("aliases") or []
                alias_str = f" (aliases: {', '.join(str(a) for a in aliases)})" if aliases else ""
                status_tag = "" if exists else " [missing]"
                print(f"  {name}: {raw_p} [{info['tool']}:{info['kind']}]{alias_str}{status_tag}")
        if repo_path("carbon-jig", strict_near_miss=False) is None:
            print("tool reports wait in ~/.config/jig/feedback while the carbon-jig repo isn't registered")
        return 0

    if action == "which":
        if not args.arg1:
            die("usage: cjig repos which <name>")
        matched = resolve_repo_query(args.arg1, entries, strict_near_miss=True)
        if matched is None:
            die(f"repository '{args.arg1}' is not registered in {repos_file()}")
        raw_p = str(matched[1].get("path", "") or "")
        p = Path(raw_p).expanduser()
        if not p.is_dir():
            die(f"registered path for '{matched[0]}' does not exist: {raw_p}")
        print(str(p.resolve()))
        return 0

    if action == "add":
        if not args.arg1:
            die("usage: cjig repos add <name> [path]")
        name = args.arg1.strip()
        raw_target = args.arg2 or "."
        target_p = Path(raw_target).expanduser().resolve()
        if not target_p.is_dir():
            die(f"directory does not exist: {target_p}")
        existing = resolve_repo_query(name, entries, strict_near_miss=True)
        if existing is not None and existing[0] != name:
            die(f"'{name}' already resolves to registered repo '{existing[0]}'")
        prev = dict(entries.get(name, {}))
        prev["path"] = str(target_p)
        entries[name] = prev
        save_repos(entries, mode, meta)
        print(f"cjig: registered '{name}' -> {target_p}")
        return 0

    if action == "rename":
        if not args.arg1 or not args.arg2:
            die("usage: cjig repos rename <old> <new>")
        matched = resolve_repo_query(args.arg1, entries, strict_near_miss=True)
        if matched is None:
            die(f"repository '{args.arg1}' is not registered")
        old_key, entry = matched
        new_key = args.arg2.strip()
        if new_key != old_key:
            collision = resolve_repo_query(new_key, {k: v for k, v in entries.items() if k != old_key}, strict_near_miss=True)
            if collision is not None:
                die(f"cannot rename to '{new_key}': collides with '{collision[0]}'")
            entries.pop(old_key)
            entries[new_key] = entry
            save_repos(entries, mode, meta)
        print(f"cjig: renamed '{old_key}' -> '{new_key}'")
        return 0

    if action == "remove":
        if not args.arg1:
            die("usage: cjig repos remove <name>")
        matched = resolve_repo_query(args.arg1, entries, strict_near_miss=True)
        if matched is None:
            die(f"repository '{args.arg1}' is not registered")
        entries.pop(matched[0])
        save_repos(entries, mode, meta)
        print(f"cjig: removed '{matched[0]}'")
        return 0

    if action == "alias":
        if not args.arg1 or not args.arg2:
            die("usage: cjig repos alias <name> <alias> [--remove]")
        matched = resolve_repo_query(args.arg1, entries, strict_near_miss=True)
        if matched is None:
            die(f"repository '{args.arg1}' is not registered")
        key, entry = matched
        alias = args.arg2.strip()
        cur_aliases = [str(a) for a in entry.get("aliases", []) if isinstance(a, str)]
        if args.remove_alias:
            cur_aliases = [a for a in cur_aliases if a.lower() != alias.lower()]
            if cur_aliases:
                entry["aliases"] = cur_aliases
            else:
                entry.pop("aliases", None)
            save_repos(entries, mode, meta)
            print(f"cjig: removed alias '{alias}' from '{key}'")
            return 0
        other_entries = {k: v for k, v in entries.items() if k != key}
        collision = resolve_repo_query(alias, other_entries, strict_near_miss=True)
        if collision is not None:
            die(f"alias '{alias}' collides with registered repo '{collision[0]}'")
        if not any(a.lower() == alias.lower() for a in cur_aliases):
            cur_aliases.append(alias)
        entry["aliases"] = cur_aliases
        save_repos(entries, mode, meta)
        print(f"cjig: added alias '{alias}' -> '{key}'")
        return 0

    die(f"unknown repos subcommand '{action}'")
    return 2


def _strip_inline_yaml_comment(val: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(val):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or val[idx - 1].isspace():
                return val[:idx].rstrip()
    return val.strip()


def _unquote_yaml_scalar(val: str) -> str:
    s = _strip_inline_yaml_comment(val)
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    return s


def _parse_after_value(raw: str | list[str]) -> list[str]:
    if isinstance(raw, list):
        tokens = [str(x).strip() for x in raw]
    else:
        s = _strip_inline_yaml_comment(raw)
        if s.startswith("[") and s.endswith("]"):
            s = s[1:-1]
        tokens = [_unquote_yaml_scalar(tok) for tok in s.split(",")]
    out: list[str] = []
    for tok in tokens:
        clean = tok.strip()
        if not clean:
            continue
        norm = clean if clean.endswith(".md") else f"{clean}.md"
        if norm not in out:
            out.append(norm)
    return out


def _is_safe_relative_dest(dest: str) -> bool:
    if not dest or dest.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", dest):
        return False
    if any(ch.isspace() for ch in dest) or any(ch in dest for ch in "*?:;<>|\"'\\"):
        return False
    parts = dest.rstrip("/").split("/")
    if not parts or any(p in {"", ".", ".."} for p in parts):
        return False
    return True


def read_staged(path: Path) -> dict[str, Any]:
    """Parse and validate a staged Markdown file's YAML header and body."""
    if not path.is_file():
        raise CjigError(f"staged file not found: {path}")
    raw = path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        raise CjigError(f"{path.name}: missing opening '---' YAML frontmatter")

    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        raise CjigError(f"{path.name}: missing closing '---' YAML frontmatter")

    headers: dict[str, Any] = {}
    cur_list_key: str | None = None
    for ln in lines[1:end_idx]:
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        if cur_list_key and re.match(r"^\s*-\s+", ln):
            item_val = _unquote_yaml_scalar(re.sub(r"^\s*-\s+", "", ln))
            headers.setdefault(cur_list_key, []).append(item_val)
            continue
        cur_list_key = None
        if ":" not in ln:
            raise CjigError(f"{path.name}: malformed YAML header line '{ln}'")
        key, val_part = ln.split(":", 1)
        k = key.strip()
        v = _strip_inline_yaml_comment(val_part)
        if not k:
            raise CjigError(f"{path.name}: empty header key")
        if v == "":
            headers[k] = []
            cur_list_key = k
        else:
            headers[k] = _unquote_yaml_scalar(v)

    for req in HEADER_KEYS:
        val = headers.get(req)
        if val is None or (isinstance(val, str) and not val.strip()) or val == []:
            if req == "from":
                raise CjigError(f"{path.name}: no from: a report names the repo it came from")
            raise CjigError(f"{path.name}: missing required header '{req}'")

    if str(headers["staged"]).lower() != "true":
        raise CjigError(f"{path.name}: 'staged' must be 'true' (got '{headers['staged']}')")
    if str(headers["status"]).lower() != "staged":
        raise CjigError(f"{path.name}: 'status' must be 'staged' (got '{headers['status']}')")

    kind = str(headers["kind"]).strip()
    if kind not in KINDS:
        raise CjigError(f"{path.name}: unknown kind '{kind}' (expected one of {', '.join(KINDS)})")

    change = str(headers["change"]).strip()
    if change not in VALID_CHANGES:
        raise CjigError(f"{path.name}: invalid change '{change}'")

    if kind == "feedback":
        frm = headers.get("from")
        if not frm or not str(frm).strip():
            raise CjigError(f"{path.name}: no from: a report names the repo it came from")

    dest = str(headers["destination"]).strip()
    if kind not in PROSE_DEST_KINDS and not _is_safe_relative_dest(dest):
        raise CjigError(
            f"{path.name}: destination '{dest}' must be a safe repo-relative path for kind '{kind}'"
        )

    after_list = _parse_after_value(headers["after"]) if "after" in headers else []
    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    if not body.strip():
        raise CjigError(f"{path.name}: staged body is empty")

    return {
        "path": path,
        "name": path.name,
        "headers": headers,
        "target": str(headers["target"]).strip(),
        "kind": kind,
        "change": change,
        "destination": dest,
        "source": str(headers["source"]).strip(),
        "from": str(headers.get("from", "") or "").strip(),
        "cjig_version": str(headers.get("cjig_version", "") or "").strip(),
        "jig_version": str(headers.get("jig_version", "") or "").strip(),
        "after": after_list,
        "body": body,
    }


def target_staging_dir(checkout: Path) -> Path:
    """Detect existing staging directory in order: .cjig/staging, .jig/project/staging, .jig/staging."""
    if (checkout / ".cjig").is_dir():
        d = checkout / ".cjig" / "staging"
        d.mkdir(parents=True, exist_ok=True)
        gi = d / ".gitignore"
        if not gi.exists():
            gi.write_text("*\n", encoding="utf-8")
        return d
    if (checkout / ".jig" / "project").is_dir():
        d = checkout / ".jig" / "project" / "staging"
        d.mkdir(parents=True, exist_ok=True)
        return d
    if (checkout / ".jig").is_dir():
        d = checkout / ".jig" / "staging"
        d.mkdir(parents=True, exist_ok=True)
        return d
    raise CjigError(f"target checkout '{checkout}' has neither .cjig/ nor .jig/ directory")


def map_incoming_destination(dest: str, *, target_is_cjig: bool = True) -> str:
    """Map original jig relative paths onto carbon-jig paths when resolving in a .cjig repo."""
    if not target_is_cjig:
        return dest
    clean = dest.strip()
    exact_map = {
        ".jig/project/roadmap.json": ".cjig/roadmap.json",
        ".jig/roadmap.json": ".cjig/roadmap.json",
        ".jig/roadmap.md": ".cjig/roadmap.json",
        ".jig/process/config.json": ".cjig/config.json",
        ".jig/config.json": ".cjig/config.json",
        ".jig/product/decisions": ".cjig/decisions",
        ".jig/decisions": ".cjig/decisions",
        ".jig/project/specs": ".cjig/specs",
        ".jig/specs": ".cjig/specs",
    }
    if clean in exact_map:
        return exact_map[clean]
    prefix_map = (
        (".jig/project/specs/", ".cjig/specs/"),
        (".jig/specs/", ".cjig/specs/"),
        (".jig/product/decisions/", ".cjig/decisions/"),
        (".jig/decisions/", ".cjig/decisions/"),
        (".jig/process/workarounds/", ".cjig/workarounds/"),
        (".jig/workarounds/", ".cjig/workarounds/"),
        (".jig/product/ideas/", ".cjig/ideas/"),
        (".jig/ideas/", ".cjig/ideas/"),
    )
    for old_pfx, new_pfx in prefix_map:
        if clean.startswith(old_pfx):
            return new_pfx + clean[len(old_pfx) :]
    return clean


def collect_inbound_staged(main_top: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Collect staged files from local staging folders + matching ~/.config/jig/feedback/*.md."""
    items: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_names: set[str] = set()

    local_dirs = [
        main_top / ".cjig" / "staging",
        main_top / ".jig" / "project" / "staging",
        main_top / ".jig" / "staging",
    ]
    for sdir in local_dirs:
        if not sdir.is_dir():
            continue
        for fp in sorted(sdir.glob("*.md")):
            if fp.name in seen_names:
                continue
            try:
                rec = read_staged(fp)
                rec["origin"] = "local"
                items.append(rec)
                seen_names.add(fp.name)
            except CjigError as exc:
                errors.append(str(exc))

    fb = feedback_dir()
    if fb.is_dir():
        for fp in sorted(fb.glob("*.md")):
            if fp.name in seen_names:
                continue
            try:
                rec = read_staged(fp)
                if names_this_repo(rec["target"], main_top):
                    rec["origin"] = "feedback"
                    items.append(rec)
                    seen_names.add(fp.name)
            except CjigError:
                continue

    return items, errors


def batch_order(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[list[str]], list[str]]:
    """Order staged items topologically by 'after', surfacing cycles and cycle-blocked files."""
    by_name = {it["name"]: it for it in items}
    present = set(by_name)
    deps: dict[str, set[str]] = {
        name: {d for d in it.get("after", []) if d in present}
        for name, it in by_name.items()
    }
    ready = sorted([n for n, ds in deps.items() if not ds])
    ordered: list[dict[str, Any]] = []
    resolved_set: set[str] = set()

    while ready:
        cur = ready.pop(0)
        ordered.append(by_name[cur])
        resolved_set.add(cur)
        for other, ds in deps.items():
            if other not in resolved_set and other not in ready and cur in ds:
                if ds.issubset(resolved_set):
                    ready.append(other)
                    ready.sort()

    remaining = sorted(present - resolved_set)
    if not remaining:
        return ordered, [], []

    # Tarjan SCC on remaining subgraph to separate cycle members from cycle-blocked nodes
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[list[str]] = []

    def strongconnect(node: str) -> None:
        nonlocal index_counter
        indices[node] = index_counter
        lowlink[node] = index_counter
        index_counter += 1
        stack.append(node)
        on_stack.add(node)
        for nxt in sorted(deps[node] & set(remaining)):
            if nxt not in indices:
                strongconnect(nxt)
                lowlink[node] = min(lowlink[node], lowlink[nxt])
            elif nxt in on_stack:
                lowlink[node] = min(lowlink[node], indices[nxt])
        if lowlink[node] == indices[node]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == node:
                    break
            sccs.append(sorted(comp))

    for n in remaining:
        if n not in indices:
            strongconnect(n)

    cycles: list[list[str]] = []
    cycle_members: set[str] = set()
    for comp in sccs:
        if len(comp) > 1 or (len(comp) == 1 and comp[0] in deps[comp[0]]):
            cycles.append(comp)
            cycle_members.update(comp)
    cycle_blocked = sorted(set(remaining) - cycle_members)
    return ordered, cycles, cycle_blocked


def load_triage(main_top: Path, common: Path | None = None) -> dict[str, dict[str, Any]]:
    tp = state_dir(main_top, create=False) / "triage.json"
    if not tp.is_file() and common is not None:
        legacy_tp = common / "cjig" / "triage.json"
        if legacy_tp.is_file():
            tp = legacy_tp
    if not tp.is_file():
        return {}
    try:
        doc = json.loads(tp.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except json.JSONDecodeError:
        return {}


def save_triage(main_top: Path, data: dict[str, dict[str, Any]]) -> None:
    write_json(state_dir(main_top, create=True) / "triage.json", data)


def extract_spec_headers(spec_text: str) -> dict[str, Any]:
    """Extract Scope:, After:, Source: lines, and Kept separate from lines from a spec."""
    scope = ""
    after: list[str] = []
    sources: list[str] = []
    kept_separate: list[str] = []
    in_source_block = False

    for ln in spec_text.splitlines():
        s = ln.strip()
        if s.startswith("## "):
            break
        if in_source_block:
            if s.startswith("- "):
                sources.append(s[2:].strip())
                continue
            in_source_block = False
        if m := re.match(r"^Scope:\s*(.+)$", s):
            scope = m.group(1).strip()
        elif m := re.match(r"^After:\s*(.+)$", s):
            after.extend([tok.strip() for tok in m.group(1).split(",") if tok.strip()])
        elif re.match(r"^Source:\s*$", s):
            in_source_block = True
        elif m := re.match(r"^Source:\s*(.+)$", s):
            sources.append(m.group(1).strip())
        elif m := re.match(r"^Kept separate from\s+([^:]+):\s*(.+)$", s):
            kept_separate.append(m.group(1).strip())

    return {
        "scope": scope,
        "after": after,
        "sources": sources,
        "kept_separate": kept_separate,
    }


def extract_spec_touches(spec_text: str) -> list[str]:
    touches: list[str] = []
    in_touches = False
    for ln in spec_text.splitlines():
        s = ln.strip()
        if s.startswith("## "):
            in_touches = s.lower() == "## touches"
            continue
        if in_touches and s.startswith("-"):
            backticked = re.findall(r"`([^`]+)`", s)
            if backticked:
                touches.extend([b.strip() for b in backticked if b.strip()])
            else:
                raw = s.lstrip("-").strip()
                if raw:
                    touches.append(raw)
    return touches


def _spec_ref_matches(ref: str, spec_stem: str) -> bool:
    clean = ref.strip().strip("`")
    return clean in {
        spec_stem,
        f"{spec_stem}.md",
        f".cjig/specs/{spec_stem}.md",
    }


def _touches_overlap(a_list: list[str], b_list: list[str]) -> bool:
    for a in a_list:
        ap = a.rstrip("/")
        for b in b_list:
            bp = b.rstrip("/")
            if ap == bp or ap.startswith(bp + "/") or bp.startswith(ap + "/"):
                return True
    return False


def _verify_provenance_and_overlap(main_top: Path, item: dict[str, Any]) -> None:
    """Verify Source: <source> (staged as <name>) is carried in .cjig/specs/ or .cjig/handoffs/."""
    mark = f"{item['source']} (staged as {item['name']})"
    alt_mark = f"(staged as {item['name']})"
    carrying_specs: list[Path] = []

    specs_dir = main_top / ".cjig" / "specs"
    if specs_dir.is_dir():
        for sp in sorted(specs_dir.glob("*.md")):
            txt = sp.read_text(encoding="utf-8", errors="ignore")
            hdrs = extract_spec_headers(txt)
            for src_line in hdrs["sources"]:
                if src_line == mark or src_line.startswith(mark + ":"):
                    carrying_specs.append(sp)
                    break
            else:
                for ln in txt.splitlines():
                    s = ln.strip()
                    if s == f"Source: {mark}" or s.startswith(f"Source: {mark}:"):
                        carrying_specs.append(sp)
                        break

    carried_in_handoff = False
    handoffs_dir = main_top / ".cjig" / "handoffs"
    if handoffs_dir.is_dir():
        for hp in sorted(handoffs_dir.glob("*.md")):
            htxt = hp.read_text(encoding="utf-8", errors="ignore")
            if "- **Partial:** yes" in htxt:
                continue
            if mark in htxt or (alt_mark in htxt and item["source"] in htxt):
                carried_in_handoff = True
                break

    if not carrying_specs and not carried_in_handoff:
        raise CjigError(
            f"cannot resolve '{item['name']}': no spec in .cjig/specs/ (or completed handoff note) carries "
            f"'Source: {mark}'"
        )

    # Check Touches overlap across waiting specs
    if carrying_specs and specs_dir.is_dir():
        all_specs = sorted(specs_dir.glob("*.md"))
        for csp in carrying_specs:
            ctxt = csp.read_text(encoding="utf-8", errors="ignore")
            chdrs = extract_spec_headers(ctxt)
            ctouches = extract_spec_touches(ctxt)
            if not ctouches:
                continue
            for osp in all_specs:
                if osp == csp:
                    continue
                otxt = osp.read_text(encoding="utf-8", errors="ignore")
                ohdrs = extract_spec_headers(otxt)
                otouches = extract_spec_touches(otxt)
                if _touches_overlap(ctouches, otouches):
                    answered = any(_spec_ref_matches(r, osp.stem) for r in chdrs["kept_separate"]) or any(
                        _spec_ref_matches(r, csp.stem) for r in ohdrs["kept_separate"]
                    )
                    if not answered:
                        raise CjigError(
                            f"spec '{csp.name}' overlaps Touches with waiting spec '{osp.name}'; "
                            f"consolidate or add 'Kept separate from .cjig/specs/{osp.name}: <reason>'"
                        )


def _locate_staged_by_arg(main_top: Path, arg: str) -> dict[str, Any]:
    cand_path = Path(arg)
    if cand_path.is_file():
        rec = read_staged(cand_path.resolve())
        rec["origin"] = "feedback" if cand_path.resolve().parent == feedback_dir().resolve() else "local"
        return rec
    want = arg if arg.endswith(".md") else f"{arg}.md"
    items, errs = collect_inbound_staged(main_top)
    for it in items:
        if it["name"] == want:
            return it
    for e in errs:
        if e.startswith(f"{want}:"):
            raise CjigError(e)
    raise CjigError(f"staged file not found: {arg}")


def resolve_staged_dep_to_spec_stem(main_top: Path, dep_name: str) -> str:
    """Resolve an upstream staged filename (e.g. 01-core-a.md) to its landed spec stem (e.g. core-a)."""
    want_mark = f"(staged as {dep_name})"
    specs_dir = main_top / ".cjig" / "specs"
    if specs_dir.is_dir():
        for sp in sorted(specs_dir.glob("*.md")):
            if want_mark in sp.read_text(encoding="utf-8", errors="ignore"):
                return sp.stem
    handoffs_dir = main_top / ".cjig" / "handoffs"
    if handoffs_dir.is_dir():
        for hp in sorted(handoffs_dir.glob("*.md")):
            htxt = hp.read_text(encoding="utf-8", errors="ignore")
            if want_mark in htxt:
                if m := re.search(r"^-\s+\*\*Spec:\*\*\s*(\S+)\s*$", htxt, re.M):
                    return Path(m.group(1).strip()).stem
    return dep_name[:-3] if dep_name.endswith(".md") else dep_name


def _map_outgoing_destination_for_jig(dest: str, dst_staging_dir: Path) -> str:
    clean = dest.strip()
    posix_dir = dst_staging_dir.as_posix()
    if "/.jig/project/staging" in posix_dir:
        exact = {
            ".cjig/roadmap.json": ".jig/project/roadmap.json",
            ".cjig/config.json": ".jig/process/config.json",
            ".cjig/decisions": ".jig/product/decisions",
            ".cjig/specs": ".jig/project/specs",
        }
        if clean in exact:
            return exact[clean]
        prefixes = (
            (".cjig/specs/", ".jig/project/specs/"),
            (".cjig/decisions/", ".jig/product/decisions/"),
            (".cjig/workarounds/", ".jig/process/workarounds/"),
            (".cjig/ideas/", ".jig/product/ideas/"),
        )
        for old_p, new_p in prefixes:
            if clean.startswith(old_p):
                return new_p + clean[len(old_p) :]
    elif "/.jig/staging" in posix_dir:
        if clean.startswith(".cjig/"):
            return ".jig/" + clean[len(".cjig/") :]
    return clean


def _rewrite_frontmatter_destination(raw_text: str, new_dest: str) -> str:
    lines = raw_text.splitlines()
    if not lines or lines[0].strip() != "---":
        return raw_text
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            break
        if re.match(r"^destination:\s*", lines[idx]):
            lines[idx] = f"destination: {new_dest}"
            break
    return "\n".join(lines).rstrip() + "\n"


def _inject_spec_provenance(body: str, item: dict[str, Any], *, after_stems: list[str] | None = None) -> str:
    mark = f"{item['source']} (staged as {item['name']})"
    resolved_after = (
        after_stems
        if after_stems is not None
        else [a[:-3] if a.endswith(".md") else a for a in item.get("after", [])]
    )
    lines = body.splitlines()
    has_mark = f"(staged as {item['name']})" in body
    has_after = bool(re.search(r"^After:\s*\S+", body, re.M))

    insert_at = 1 if lines and lines[0].startswith("# ") else 0
    while insert_at < len(lines) and (
        not lines[insert_at].strip()
        or lines[insert_at].startswith(("Scope:", "After:", "Kept separate from "))
    ):
        insert_at += 1

    additions: list[str] = []
    if resolved_after and not has_after:
        additions.append(f"After: {', '.join(resolved_after)}")
    if not has_mark:
        additions.append(f"Source: {mark}")
    if not additions:
        return body if body.endswith("\n") else body + "\n"

    prefix = lines[:insert_at]
    suffix = lines[insert_at:]
    if prefix and prefix[-1].strip() != "" and not prefix[-1].startswith(("Scope:", "After:", "Kept separate from ")):
        prefix.append("")
    merged = [*prefix, *additions, *( [""] if suffix and suffix[0].strip() != "" else [] ), *suffix]
    return "\n".join(merged).rstrip() + "\n"


def _unlink_staged_file(main_top: Path, fp: Path) -> None:
    try:
        rel = fp.resolve().relative_to(main_top.resolve()).as_posix()
        is_tracked = run_git(main_top, "ls-files", "--error-unmatch", rel).returncode == 0
        if is_tracked:
            run_git(main_top, "rm", "-f", "--quiet", rel, check=False)
            return
    except ValueError:
        pass
    fp.unlink(missing_ok=True)


def _collision_free_path(directory: Path, stem: str, suffix: str = ".md", extra_dir: Path | None = None) -> Path:
    cand = directory / f"{stem}{suffix}"
    alt = (extra_dir / f"{stem}{suffix}") if extra_dir else None
    idx = 2
    while cand.exists() or (alt is not None and alt.exists()):
        cand = directory / f"{stem}-{idx}{suffix}"
        alt = (extra_dir / f"{stem}-{idx}{suffix}") if extra_dir else None
        idx += 1
    return cand


def cmd_staging(
    args: argparse.Namespace,
    *,
    on_spec_resolved: Callable[..., None] | None = None,
    is_staged_held: Callable[[Path, str], bool] | None = None,
) -> int:
    action = args.staging_cmd or ("conclude" if args.conclude else "list")

    # `cjig staging check <file>...` works standalone outside any git repository!
    if action == "check":
        if not args.files:
            die("usage: cjig staging check <file>...")
        parsed: list[dict[str, Any]] = []
        for raw_f in args.files:
            rec = read_staged(Path(raw_f))
            parsed.append(rec)
        _, cycles, _ = batch_order(parsed)
        if cycles:
            ring_desc = "; ".join(" -> ".join([*c, c[0]]) for c in cycles)
            die(f"staged 'after' dependency cycle: {ring_desc}")
        for rec in parsed:
            print(f"ok: {rec['name']} (kind={rec['kind']}, target={rec['target']})")
        return 0

    _, main_top, common = find_git_roots()
    triage = load_triage(main_top, common)

    if action == "conclude" or args.conclude:
        target_arg = args.conclude or (args.files[0] if args.files else "")
        if not target_arg or not args.about:
            die("usage: cjig staging --conclude <file> --about '<what is missing>'")
        item = _locate_staged_by_arg(main_top, target_arg)
        triage[item["name"]] = {
            "call": "concluded",
            "about": args.about.strip(),
            "ts": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        save_triage(main_top, triage)
        print(f"cjig: marked '{item['name']}' concluded ({args.about.strip()})")
        return 0

    if action == "list":
        items, errs = collect_inbound_staged(main_top)
        ordered, cycles, blocked = batch_order(items)
        if not items and not errs:
            print("No staged files.")
            return 0
        for it in ordered:
            loc_tag = " [~/.config/jig/feedback]" if it.get("origin") == "feedback" else ""
            after_tag = f" (after: {', '.join(it['after'])})" if it.get("after") else ""
            tri = triage.get(it["name"])
            tri_tag = f" [concluded: {tri.get('about', '')}]" if tri and tri.get("call") == "concluded" else ""
            frm_tag = f" from={it['from']}" if it.get("from") else ""
            print(f"  - {it['name']}: kind={it['kind']}{frm_tag} -> {it['destination']}{after_tag}{loc_tag}{tri_tag}")
        for cyc in cycles:
            print(f"  ! cycle: {' -> '.join([*cyc, cyc[0]])}", file=sys.stderr)
        for blk in blocked:
            print(f"  ! blocked by cycle: {blk}", file=sys.stderr)
        for err in errs:
            print(f"  ! invalid: {err}", file=sys.stderr)
        return 2 if (errs or cycles) else 0

    if action == "drop":
        if not args.files:
            die("usage: cjig staging drop <file> [--reason '...']")
        item = _locate_staged_by_arg(main_top, args.files[0])
        if is_staged_held and is_staged_held(main_top, item["name"]):
            die(f"cannot drop '{item['name']}': held in .cjig/roadmap.json (run 'cjig roadmap unhold staged:{item['name']}' first)")
        _unlink_staged_file(main_top, item["path"])
        if item["name"] in triage:
            triage.pop(item["name"], None)
            save_triage(main_top, triage)
        reason_sfx = f" — {args.reason}" if args.reason else ""
        print(f"cjig: dropped '{item['name']}'{reason_sfx}")
        return 0

    if action == "resolve":
        if not args.files:
            die("usage: cjig staging resolve <file>")
        item = _locate_staged_by_arg(main_top, args.files[0])
        all_items, _ = collect_inbound_staged(main_top)
        _, cycles, blocked = batch_order(all_items)
        cycle_names = {n for c in cycles for n in c} | set(blocked)
        if item["name"] in cycle_names:
            die(f"cannot resolve '{item['name']}': part of or blocked by an 'after' dependency cycle")

        present_names = {it["name"] for it in all_items}
        unresolved_deps = [d for d in item.get("after", []) if d in present_names]
        if unresolved_deps:
            die(f"cannot resolve '{item['name']}': upstream staged file(s) still unresolved: {', '.join(unresolved_deps)}")

        # Outbound forwarding when target names another repository
        if not names_this_repo(item["target"], main_top):
            t_checkout = repo_path(item["target"], strict_near_miss=True)
            if t_checkout is not None:
                if not t_checkout.is_dir():
                    die(f"registered path for '{item['target']}' does not exist: {t_checkout}")
                dst_dir = target_staging_dir(t_checkout)
                dst_fp = dst_dir / item["name"]
                if dst_fp.exists():
                    die(f"destination already has '{item['name']}': {dst_fp}")
                raw_src = item["path"].read_text(encoding="utf-8")
                if item["kind"] not in PROSE_DEST_KINDS:
                    out_dest = _map_outgoing_destination_for_jig(item["destination"], dst_dir)
                    if out_dest != item["destination"]:
                        raw_src = _rewrite_frontmatter_destination(raw_src, out_dest)
                dst_fp.write_text(raw_src, encoding="utf-8")
                _unlink_staged_file(main_top, item["path"])
                print(f"cjig: forwarded '{item['name']}' -> {dst_fp}")
                return 0
            if item["kind"] == "feedback":
                fb = feedback_dir()
                fb.mkdir(parents=True, exist_ok=True)
                dst_fp = _collision_free_path(fb, item["path"].stem)
                shutil.copy2(item["path"], dst_fp)
                _unlink_staged_file(main_top, item["path"])
                print(f"cjig: '{item['target']}' not registered; parked feedback at {dst_fp}")
                return 0
            die(
                f"target repository '{item['target']}' is not registered in {repos_file()} "
                f"(run: cjig repos add {item['target']} <path>)"
            )

        # Inbound resolution in this repository
        if item["kind"] in PROSE_DEST_KINDS:
            _verify_provenance_and_overlap(main_top, item)
            _unlink_staged_file(main_top, item["path"])
            if item["name"] in triage:
                triage.pop(item["name"], None)
                save_triage(main_top, triage)
            print(f"cjig: resolved {item['kind']} '{item['name']}'")
            return 0

        target_is_cjig = (main_top / ".cjig").is_dir()
        mapped_dest = map_incoming_destination(item["destination"], target_is_cjig=target_is_cjig)
        if not _is_safe_relative_dest(mapped_dest):
            die(f"mapped destination '{mapped_dest}' is not a safe relative path")

        dst_path = main_top / mapped_dest
        if dst_path.is_dir() or mapped_dest.endswith("/"):
            dst_path = dst_path / item["name"]
        if item["change"] == "new" and dst_path.exists() and not args.force:
            die(f"destination already exists: {dst_path.relative_to(main_top)} (pass --force or use change: update)")

        after_stems = [resolve_staged_dep_to_spec_stem(main_top, a) for a in item.get("after", [])]
        if item["kind"] == "spec" and on_spec_resolved is not None:
            on_spec_resolved(main_top, item["name"], dst_path.stem, after_stems, dry_run=True)

        dst_path.parent.mkdir(parents=True, exist_ok=True)
        body_out = item["body"] if item["body"].endswith("\n") else item["body"] + "\n"
        if item["kind"] == "spec":
            body_out = _inject_spec_provenance(body_out, item, after_stems=after_stems)

        if item["change"] == "append" and dst_path.is_file():
            existing_txt = dst_path.read_text(encoding="utf-8")
            sep = "" if existing_txt.endswith("\n") else "\n"
            dst_path.write_text(existing_txt + sep + "\n" + body_out, encoding="utf-8")
        else:
            dst_path.write_text(body_out, encoding="utf-8")

        was_tracked = False
        try:
            rel_st = item["path"].resolve().relative_to(main_top.resolve()).as_posix()
            was_tracked = run_git(main_top, "ls-files", "--error-unmatch", rel_st).returncode == 0
        except ValueError:
            pass

        _unlink_staged_file(main_top, item["path"])
        if item["name"] in triage:
            triage.pop(item["name"], None)
            save_triage(main_top, triage)

        if item["kind"] == "spec" and on_spec_resolved is not None:
            on_spec_resolved(main_top, item["name"], dst_path.stem, after_stems, dry_run=False)

        if was_tracked:
            run_git(main_top, "add", str(dst_path.relative_to(main_top)), check=False)

        print(f"cjig: resolved '{item['name']}' -> {dst_path.relative_to(main_top)}")
        return 0

    die(f"unknown staging action '{action}'")
    return 2


def _compute_cjig_version(repo_top: Path | None) -> str:
    if repo_top is not None:
        cjig_fp = repo_top / ".cjig" / "cjig.py"
        if cjig_fp.is_file():
            p = run_git(repo_top, "hash-object", str(cjig_fp))
            if p.returncode == 0 and p.stdout.strip():
                return p.stdout.strip()[:12]
            return hashlib.sha256(cjig_fp.read_bytes()).hexdigest()[:12]
    self_fp = Path(__file__).resolve()
    return hashlib.sha256(self_fp.read_bytes()).hexdigest()[:12]


def cmd_feedback(args: argparse.Namespace) -> int:
    if args.body_file == "-":
        body = sys.stdin.read()
    else:
        bf = Path(args.body_file).expanduser()
        if not bf.is_file():
            die(f"body file not found: {bf}")
        body = bf.read_text(encoding="utf-8")
    if not body.strip():
        die("feedback body cannot be empty")

    repo_top: Path | None = None
    from_repo = args.from_repo or ""
    try:
        _, main_top, _ = find_git_roots()
        repo_top = main_top
        if not from_repo:
            meta = inspect_checkout_meta(main_top)
            from_repo = meta["board_name"] or main_top.name
    except CjigError:
        if not from_repo:
            from_repo = Path.cwd().name

    safe_slug = re.sub(r"[^a-z0-9-]+", "-", args.slug.strip().lower()).strip("-")
    safe_from = re.sub(r"[^a-z0-9-]+", "-", from_repo.strip().lower()).strip("-") or "repo"
    if not safe_slug:
        die("invalid --slug")

    target = args.target.strip() or "carbon-jig"
    cjig_ver = _compute_cjig_version(repo_top)
    date_str = dt.date.today().isoformat()
    stem = f"feedback-{safe_from}-{date_str}-{safe_slug}"

    target_checkout = repo_path(target, strict_near_miss=True)
    fb = feedback_dir()
    if target_checkout is not None and target_checkout.is_dir():
        dest_dir = target_staging_dir(target_checkout)
        out_path = _collision_free_path(dest_dir, stem, extra_dir=fb)
    else:
        fb.mkdir(parents=True, exist_ok=True)
        out_path = _collision_free_path(fb, stem)

    source_clean = args.source.strip().replace('"', '\\"')
    frontmatter = "\n".join([
        "---",
        "staged: true",
        f"target: {target}",
        "kind: feedback",
        "change: new",
        f"destination: a fix in {target}",
        f'source: "{source_clean}"',
        f"from: {from_repo}",
        f"cjig_version: {cjig_ver}",
        "status: staged",
        "---",
        "",
    ])
    assembled = frontmatter + body.lstrip("\n").rstrip() + "\n"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(assembled, encoding="utf-8")
    try:
        read_staged(out_path)
    except CjigError:
        out_path.unlink(missing_ok=True)
        raise

    print(str(out_path))
    return 0

# ===== MODULE: roadmap.py =====
"""Roadmap validation, unphased scopes, intra-scope entry DAGs, ASCII views, and R8 dependencies."""



TOP_ROADMAP_KEYS = {"products", "phases", "no_phase"}
PHASE_KEYS = {"product", "name", "note", "exit", "after", "needed_by", "scopes"}
EXIT_KEYS = {"text", "done"}
SCOPE_KEYS = {"id", "text", "labels", "touches", "after", "needed_by", "holds"}
ENTRY_OBJ_KEYS = {"entry", "after", "note"}
GREEK_PROTOTYPE_WORDS = {"alpha", "beta", "gamma", "delta", "epsilon", "α", "β", "γ", "δ"}


def phase_type_info(name: str) -> tuple[int, str]:
    """Return (order_rank, type_label): Prototype (0) <= Pilot (1) <= Production (2)."""
    tokens = [t for t in re.split(r"[\s_-]+", name.strip().lower()) if t]
    first = tokens[0] if tokens else ""
    if first in GREEK_PROTOTYPE_WORDS:
        return 0, "Prototype"
    if first == "pilot":
        return 1, "Pilot"
    return 2, "Production"


def normalize_entry_item(raw: Any, label: str = "holds") -> dict[str, Any]:
    if isinstance(raw, str):
        entry = raw.strip()
        after: list[str] = []
        note = ""
    elif isinstance(raw, dict):
        extra = set(raw) - ENTRY_OBJ_KEYS
        if extra:
            raise CjigError(f"{label}: unknown entry key(s): {', '.join(sorted(extra))}")
        if not isinstance(raw.get("entry"), str) or not raw["entry"].strip():
            raise CjigError(f"{label}: entry object requires non-empty string 'entry'")
        entry = raw["entry"].strip()
        raw_after = raw.get("after", [])
        if not isinstance(raw_after, list) or not all(isinstance(x, str) and x.strip() for x in raw_after):
            raise CjigError(f"{label}: entry '{entry}' 'after' must be a list of non-empty strings")
        after = [x.strip() for x in raw_after]
        note = str(raw.get("note", "") or "")
    else:
        raise CjigError(f"{label}: held entry must be a string or {{'entry', 'after'}} object")

    if entry.startswith("staged:"):
        fname = entry[len("staged:") :].strip()
        if not fname or "/" in fname or not fname.endswith(".md"):
            raise CjigError(f"{label}: invalid staged entry '{entry}' (expected 'staged:<file>.md')")
        entry = f"staged:{fname}"
    elif entry.startswith("spec:"):
        stem = entry[len("spec:") :].strip()
        if stem.endswith(".md"):
            stem = stem[:-3]
        if not stem or "/" in stem:
            raise CjigError(f"{label}: invalid spec entry '{entry}' (expected 'spec:<name>')")
        entry = f"spec:{stem}"
    else:
        raise CjigError(f"{label}: entry '{entry}' must start with 'staged:' or 'spec:'")

    return {"entry": entry, "after": after, "note": note}


def serialize_entry_item(norm: dict[str, Any]) -> Any:
    if not norm.get("after") and not norm.get("note"):
        return norm["entry"]
    out: dict[str, Any] = {"entry": norm["entry"]}
    if norm.get("after"):
        out["after"] = list(norm["after"])
    if norm.get("note"):
        out["note"] = norm["note"]
    return out


def _validate_scope_obj(
    sc: Any,
    holder_prefix: str,
    doc_exists_fn: Callable[[str], bool] | None,
) -> dict[str, Any]:
    if not isinstance(sc, dict):
        raise CjigError(f"roadmap.json ({holder_prefix}): scope must be an object")
    extra = set(sc) - SCOPE_KEYS
    if extra:
        raise CjigError(f"roadmap.json ({holder_prefix}): unknown scope field(s): {', '.join(sorted(extra))}")
    sid = sc.get("id")
    if not isinstance(sid, str) or not sid.strip() or "/" in sid or any(c.isspace() for c in sid):
        raise CjigError(f"roadmap.json ({holder_prefix}): scope requires clean non-empty 'id' without '/' or spaces")
    sid = sid.strip()
    full_id = f"{holder_prefix}/{sid}"

    if "text" in sc and not isinstance(sc["text"], str):
        raise CjigError(f"roadmap.json ({full_id}): 'text' must be a string")
    for list_key in ("labels", "touches", "after", "needed_by"):
        if list_key in sc:
            val = sc[list_key]
            if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val):
                raise CjigError(f"roadmap.json ({full_id}): '{list_key}' must be a list of non-empty strings")
    if "holds" not in sc or not isinstance(sc["holds"], list):
        raise CjigError(f"roadmap.json ({full_id}): scope requires list 'holds'")

    for tp in sc.get("touches", []):
        clean_tp = tp.strip()
        if not clean_tp.startswith("docs/"):
            raise CjigError(f"roadmap.json ({full_id}): touches path '{clean_tp}' must live under docs/")
        if doc_exists_fn is not None and not doc_exists_fn(clean_tp):
            raise CjigError(f"roadmap.json ({full_id}): touches nonexistent docs page '{clean_tp}'")

    norm_holds = [normalize_entry_item(h, full_id) for h in sc["holds"]]
    return {
        "id": sid,
        "full_id": full_id,
        "phase": holder_prefix,
        "text": sc.get("text", ""),
        "labels": list(sc.get("labels", [])),
        "touches": [t.strip() for t in sc.get("touches", [])],
        "after": [a.strip() for a in sc.get("after", [])],
        "needed_by": [n.strip() for n in sc.get("needed_by", [])],
        "holds": norm_holds,
    }


def validate_roadmap_doc(
    doc: Any,
    *,
    doc_exists_fn: Callable[[str], bool] | None = None,
) -> dict[str, Any]:
    """Validate .cjig/roadmap.json shape, phase types, touches, after refs, self-waits, and cycles."""
    if not isinstance(doc, dict):
        raise CjigError("roadmap.json: top-level value must be a JSON object")
    extra_top = set(doc) - TOP_ROADMAP_KEYS
    if extra_top:
        raise CjigError(f"roadmap.json: unknown top-level field(s): {', '.join(sorted(extra_top))}")
    if "phases" not in doc or not isinstance(doc["phases"], list):
        raise CjigError("roadmap.json: missing list 'phases'")
    if "no_phase" not in doc or not isinstance(doc["no_phase"], list):
        raise CjigError("roadmap.json: missing list 'no_phase'")
    if "products" in doc and (not isinstance(doc["products"], list) or not all(isinstance(p, str) and p.strip() for p in doc["products"])):
        raise CjigError("roadmap.json: 'products' must be a list of non-empty strings")

    phases_norm: list[dict[str, Any]] = []
    seen_phases: set[tuple[str, str]] = set()
    last_rank_by_product: dict[str, tuple[int, str, str]] = {}
    all_scopes: dict[str, dict[str, Any]] = {}
    short_scope_map: dict[str, list[str]] = {}
    held_owner: dict[str, str] = {}
    all_entries: dict[str, dict[str, Any]] = {}
    stem_to_entry: dict[str, str] = {}

    def register_entry(ent: dict[str, Any], holder_id: str) -> None:
        key = ent["entry"]
        if key in held_owner:
            raise CjigError(
                f"roadmap.json: entry '{key}' held in both '{held_owner[key]}' and '{holder_id}'"
            )
        held_owner[key] = holder_id
        all_entries[key] = {**ent, "holder": holder_id}
        stem = key.split(":", 1)[1]
        if stem.endswith(".md"):
            stem = stem[:-3]
        stem_to_entry.setdefault(stem, key)

    for ph in doc["phases"]:
        if not isinstance(ph, dict):
            raise CjigError("roadmap.json: each phase must be an object")
        extra_ph = set(ph) - PHASE_KEYS
        if extra_ph:
            raise CjigError(f"roadmap.json: unknown phase field(s): {', '.join(sorted(extra_ph))}")
        pname = ph.get("name")
        if not isinstance(pname, str) or not pname.strip() or "/" in pname:
            raise CjigError("roadmap.json: each phase requires a non-empty 'name' without '/'")
        pname = pname.strip()
        if pname.lower() == "no phase":
            raise CjigError("roadmap.json: 'No phase' is reserved")
        prod = str(ph.get("product", "") or "").strip()
        if (prod, pname.lower()) in seen_phases:
            raise CjigError(f"roadmap.json: duplicate phase name '{pname}'")
        seen_phases.add((prod, pname.lower()))

        rank, ptype = phase_type_info(pname)
        if prod in last_rank_by_product:
            prev_rank, prev_type, prev_name = last_rank_by_product[prod]
            if rank < prev_rank:
                raise CjigError(
                    f"roadmap.json: phase '{pname}' ({ptype}) cannot follow '{prev_name}' ({prev_type}); "
                    f"phase order is Prototype -> Pilot -> Production"
                )
        last_rank_by_product[prod] = (rank, ptype, pname)

        if "note" in ph and not isinstance(ph["note"], str):
            raise CjigError(f"roadmap.json ({pname}): 'note' must be a string")
        for lk in ("after", "needed_by"):
            if lk in ph and (not isinstance(ph[lk], list) or not all(isinstance(x, str) and x.strip() for x in ph[lk])):
                raise CjigError(f"roadmap.json ({pname}): '{lk}' must be a list of non-empty strings")

        exits_norm: list[dict[str, Any]] = []
        if "exit" in ph:
            if not isinstance(ph["exit"], list):
                raise CjigError(f"roadmap.json ({pname}): 'exit' must be a list")
            for ex in ph["exit"]:
                if not isinstance(ex, dict) or set(ex) != EXIT_KEYS or not isinstance(ex.get("text"), str) or not ex["text"].strip() or not isinstance(ex.get("done"), bool):
                    raise CjigError(f"roadmap.json ({pname}): each exit item must be {{'text': non-empty str, 'done': bool}}")
                exits_norm.append({"text": ex["text"].strip(), "done": ex["done"]})

        if "scopes" not in ph or not isinstance(ph["scopes"], list):
            raise CjigError(f"roadmap.json ({pname}): phase requires list 'scopes'")
        seen_sids: set[str] = set()
        sc_list: list[dict[str, Any]] = []
        for sc in ph["scopes"]:
            sc_norm = _validate_scope_obj(sc, pname, doc_exists_fn)
            if sc_norm["id"].lower() in seen_sids:
                raise CjigError(f"roadmap.json ({pname}): duplicate scope id '{sc_norm['id']}'")
            seen_sids.add(sc_norm["id"].lower())
            all_scopes[sc_norm["full_id"]] = sc_norm
            short_scope_map.setdefault(sc_norm["id"], []).append(sc_norm["full_id"])
            for ent in sc_norm["holds"]:
                register_entry(ent, sc_norm["full_id"])
            sc_list.append(sc_norm)

        phases_norm.append({
            "product": prod,
            "name": pname,
            "type": ptype,
            "note": ph.get("note", ""),
            "exit": exits_norm,
            "after": [a.strip() for a in ph.get("after", [])],
            "needed_by": [n.strip() for n in ph.get("needed_by", [])],
            "scopes": sc_list,
        })

    no_phase_scopes: list[dict[str, Any]] = []
    no_phase_entries: list[dict[str, Any]] = []
    seen_unphased_sids: set[str] = set()
    for item in doc["no_phase"]:
        if isinstance(item, dict) and "id" in item:
            sc_norm = _validate_scope_obj(item, "No phase", doc_exists_fn)
            if sc_norm["id"].lower() in seen_unphased_sids:
                raise CjigError(f"roadmap.json (No phase): duplicate unphased scope id '{sc_norm['id']}'")
            seen_unphased_sids.add(sc_norm["id"].lower())
            all_scopes[sc_norm["full_id"]] = sc_norm
            short_scope_map.setdefault(sc_norm["id"], []).append(sc_norm["full_id"])
            for ent in sc_norm["holds"]:
                register_entry(ent, sc_norm["full_id"])
            no_phase_scopes.append(sc_norm)
        else:
            ent = normalize_entry_item(item, "No phase")
            register_entry(ent, "No phase")
            no_phase_entries.append(ent)

    phase_by_name = {p["name"]: p for p in phases_norm}

    def resolve_ref(raw_ref: str, self_node: str, self_phase: str = "", self_scope: str = "") -> str:
        r = raw_ref.strip()
        if r in phase_by_name:
            target = f"phase:{r}"
        elif r in all_scopes:
            target = f"scope:{r}"
        elif r in short_scope_map and len(short_scope_map[r]) == 1:
            target = f"scope:{short_scope_map[r][0]}"
        elif r in short_scope_map and len(short_scope_map[r]) > 1:
            raise CjigError(f"roadmap.json: ambiguous scope reference '{r}' (matches {', '.join(short_scope_map[r])})")
        elif r in all_entries:
            target = f"entry:{r}"
        elif r in stem_to_entry:
            target = f"entry:{stem_to_entry[r]}"
        elif r.endswith(".md") and f"staged:{r}" in all_entries:
            target = f"entry:staged:{r}"
        elif "/" in r:
            # Handle <phase>/<scope>/<entry> or No phase/<entry>
            parts = r.split("/")
            if len(parts) == 3:
                sc_cand = f"{parts[0]}/{parts[1]}"
                ent_part = parts[2]
                if sc_cand in all_scopes:
                    if ent_part in all_entries:
                        target = f"entry:{ent_part}"
                    elif ent_part in stem_to_entry:
                        target = f"entry:{stem_to_entry[ent_part]}"
                    else:
                        raise CjigError(f"roadmap.json: unknown 'after' reference '{r}'")
                else:
                    raise CjigError(f"roadmap.json: unknown 'after' reference '{r}'")
            elif len(parts) == 2 and parts[0] == "No phase":
                ent_part = parts[1]
                if ent_part in all_entries:
                    target = f"entry:{ent_part}"
                elif ent_part in stem_to_entry:
                    target = f"entry:{stem_to_entry[ent_part]}"
                else:
                    raise CjigError(f"roadmap.json: unknown 'after' reference '{r}'")
            else:
                raise CjigError(f"roadmap.json: unknown 'after' reference '{r}'")
        else:
            raise CjigError(f"roadmap.json: unknown 'after' reference '{r}'")

        if target == self_node:
            raise CjigError(f"roadmap.json: self-wait on '{raw_ref}'")
        if self_phase and target == f"phase:{self_phase}":
            raise CjigError(f"roadmap.json: '{self_node.split(':', 1)[1]}' cannot wait on its own containing phase '{self_phase}'")
        if self_scope and target == f"scope:{self_scope}":
            raise CjigError(f"roadmap.json: '{self_node.split(':', 1)[1]}' cannot wait on its own containing scope '{self_scope}'")
        if self_node.startswith("scope:"):
            sc_id = self_node.split(":", 1)[1]
            held_keys = {e["entry"] for e in all_scopes[sc_id]["holds"]}
            if target.startswith("entry:") and target.split(":", 1)[1] in held_keys:
                raise CjigError(f"roadmap.json: scope '{sc_id}' cannot wait on its own held entry '{raw_ref}'")
        if self_node.startswith("phase:"):
            ph_name = self_node.split(":", 1)[1]
            if target.startswith("scope:") and all_scopes[target.split(":", 1)[1]]["phase"] == ph_name:
                raise CjigError(f"roadmap.json: phase '{ph_name}' cannot wait on its own scope '{raw_ref}'")
        return target

    # Build unified dependency graph to detect any direct or transitive cycles (including containment)
    graph: dict[str, set[str]] = {}
    labels: dict[str, str] = {}

    for ph in phases_norm:
        pnode = f"phase:{ph['name']}"
        labels[pnode] = ph["name"]
        graph.setdefault(pnode, set())
        for sc in ph["scopes"]:
            graph[pnode].add(f"scope:{sc['full_id']}")
        for a in ph["after"]:
            t = resolve_ref(a, pnode)
            graph[pnode].add(t)

    for full_id, sc in all_scopes.items():
        snode = f"scope:{full_id}"
        labels[snode] = full_id
        graph.setdefault(snode, set())
        for ent in sc["holds"]:
            graph[snode].add(f"entry:{ent['entry']}")
        if sc["phase"] != "No phase":
            # Inherit phase waits for cycle detection across phases/scopes
            for pa in phase_by_name[sc["phase"]]["after"]:
                graph[snode].add(resolve_ref(pa, f"phase:{sc['phase']}"))
        for a in sc["after"]:
            t = resolve_ref(a, snode, self_phase=(sc["phase"] if sc["phase"] != "No phase" else ""))
            graph[snode].add(t)

    for ekey, ent in all_entries.items():
        enode = f"entry:{ekey}"
        labels[enode] = ekey
        graph.setdefault(enode, set())
        holder = ent["holder"]
        holder_phase = ""
        holder_scope = ""
        if holder != "No phase":
            holder_scope = holder
            sc_obj = all_scopes[holder]
            if sc_obj["phase"] != "No phase":
                holder_phase = sc_obj["phase"]
            for sa in sc_obj["after"]:
                graph[enode].add(resolve_ref(sa, f"scope:{holder}", self_phase=holder_phase))
        for a in ent["after"]:
            t = resolve_ref(a, enode, self_phase=holder_phase, self_scope=holder_scope)
            graph[enode].add(t)

    # DFS cycle finder reporting the exact ring members
    state_map: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    trail: list[str] = []

    def dfs(u: str) -> None:
        state_map[u] = 1
        trail.append(u)
        for v in sorted(graph.get(u, ())):
            st = state_map.get(v, 0)
            if st == 1:
                idx = trail.index(v)
                ring = [labels.get(x, x) for x in trail[idx:]] + [labels.get(v, v)]
                raise CjigError(f"roadmap.json: dependency cycle (ring): {' -> '.join(ring)}")
            if st == 0:
                dfs(v)
        trail.pop()
        state_map[u] = 2

    for node in sorted(graph):
        if state_map.get(node, 0) == 0:
            dfs(node)

    return {
        "products": list(doc.get("products", [])),
        "phases": phases_norm,
        "no_phase_scopes": no_phase_scopes,
        "no_phase_entries": no_phase_entries,
        "all_scopes": all_scopes,
        "all_entries": all_entries,
        "stem_to_entry": stem_to_entry,
        "short_scope_map": short_scope_map,
    }


def load_roadmap_from_disk(main_top: Path, *, validate_docs: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    rm_fp = main_top / ".cjig" / "roadmap.json"
    if not rm_fp.is_file():
        raw_doc: dict[str, Any] = {"products": [], "phases": [], "no_phase": []}
    else:
        raw_doc = loads_strict_json(rm_fp.read_text(encoding="utf-8"), ".cjig/roadmap.json")
    doc_fn = (lambda rel: (main_top / rel).is_file()) if validate_docs else None
    parsed = validate_roadmap_doc(raw_doc, doc_exists_fn=doc_fn)
    return raw_doc, parsed


def _completed_spec_stems(main_top: Path) -> set[str]:
    done: set[str] = set()
    hdir = main_top / ".cjig" / "handoffs"
    if not hdir.is_dir():
        return done
    for hp in sorted(hdir.glob("*.md")):
        txt = hp.read_text(encoding="utf-8", errors="ignore")
        if re.search(r"^-\s+\*\*Partial:\*\*\s*yes\s*$", txt, re.M):
            continue
        m = re.search(r"^-\s+\*\*Spec:\*\*\s*(\S+)\s*$", txt, re.M)
        if m:
            sp_rel = m.group(1).strip()
            stem = Path(sp_rel).stem
            if not (main_top / sp_rel).is_file():
                done.add(stem)
        if m_name := re.match(r"^(.+)-\d{4}-\d{2}-\d{2}\.md$", hp.name):
            job_stem = m_name.group(1)
            if not (main_top / ".cjig" / "specs" / f"{job_stem}.md").is_file():
                done.add(job_stem)
    return done


def _under_way_spec_stems(jobs: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for jname, jcfg in jobs.items():
        if isinstance(jcfg, dict):
            sp = str(jcfg.get("spec", "") or "").strip()
            if sp:
                out.add(Path(sp).stem)
            out.add(jname)
    return out


def derive_roadmap_view(main_top: Path, jobs: dict[str, Any], parsed: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compute derived states (waiting/under way/done, open/taken/done + blocked, current/next/done/empty)."""
    if parsed is None:
        _, parsed = load_roadmap_from_disk(main_top, validate_docs=False)

    done_specs = _completed_spec_stems(main_top)
    active_specs = _under_way_spec_stems(jobs)

    entry_states: dict[str, str] = {}
    for ekey in parsed["all_entries"]:
        if ekey.startswith("staged:"):
            entry_states[ekey] = "waiting"
        else:
            stem = ekey.split(":", 1)[1]
            if stem in active_specs:
                entry_states[ekey] = "under way"
            elif stem in done_specs and not (main_top / ".cjig" / "specs" / f"{stem}.md").is_file():
                entry_states[ekey] = "done"
            else:
                entry_states[ekey] = "waiting"

    scope_states: dict[str, str] = {}
    for full_id, sc in parsed["all_scopes"].items():
        holds = sc["holds"]
        if not holds:
            scope_states[full_id] = "open"
        else:
            sts = [entry_states[h["entry"]] for h in holds]
            if all(s == "done" for s in sts):
                scope_states[full_id] = "done"
            elif any(s in {"under way", "done"} for s in sts):
                scope_states[full_id] = "taken"
            else:
                scope_states[full_id] = "open"

    phase_raw_done: dict[str, bool] = {}
    for ph in parsed["phases"]:
        empty = not ph["scopes"] and not ph["exit"]
        if empty:
            phase_raw_done[ph["name"]] = False
        else:
            scopes_done = all(scope_states[s["full_id"]] == "done" for s in ph["scopes"])
            exits_done = all(ex["done"] for ex in ph["exit"])
            phase_raw_done[ph["name"]] = scopes_done and exits_done

    def ref_is_done(raw_ref: str) -> bool:
        r = raw_ref.strip()
        if r in phase_raw_done:
            return phase_raw_done[r]
        if r in scope_states:
            return scope_states[r] == "done"
        if r in parsed["short_scope_map"] and len(parsed["short_scope_map"][r]) == 1:
            return scope_states[parsed["short_scope_map"][r][0]] == "done"
        if r in entry_states:
            return entry_states[r] == "done"
        if r in parsed["stem_to_entry"]:
            return entry_states[parsed["stem_to_entry"][r]] == "done"
        if r.endswith(".md") and f"staged:{r}" in entry_states:
            return entry_states[f"staged:{r}"] == "done"
        if "/" in r:
            parts = r.split("/")
            tail = parts[-1]
            if tail in entry_states:
                return entry_states[tail] == "done"
            if tail in parsed["stem_to_entry"]:
                return entry_states[parsed["stem_to_entry"][tail]] == "done"
        return r in done_specs and not (main_top / ".cjig" / "specs" / f"{r}.md").is_file()

    phase_views: list[dict[str, Any]] = []
    assigned_current = False
    phase_blocked_map: dict[str, bool] = {}
    for ph in parsed["phases"]:
        pname = ph["name"]
        empty = not ph["scopes"] and not ph["exit"]
        p_blocked = any(not ref_is_done(a) for a in ph["after"])
        phase_blocked_map[pname] = p_blocked
        if empty:
            pstate = "empty"
        elif phase_raw_done[pname]:
            pstate = "done"
        elif not p_blocked and not assigned_current:
            pstate = "current"
            assigned_current = True
        else:
            pstate = "next"
        phase_views.append({**ph, "state": pstate, "blocked": p_blocked})

    def build_scope_view(sc: dict[str, Any], phase_blocked: bool) -> dict[str, Any]:
        s_blocked = phase_blocked or any(not ref_is_done(a) for a in sc["after"])
        holds_view: list[dict[str, Any]] = []
        for h in sc["holds"]:
            ekey = h["entry"]
            e_blocked = s_blocked or any(not ref_is_done(a) for a in h["after"])
            holds_view.append({
                "entry": ekey,
                "state": entry_states[ekey],
                "blocked": e_blocked,
                "after": list(h["after"]),
                "note": h.get("note", ""),
            })
        return {
            **sc,
            "state": scope_states[sc["full_id"]],
            "blocked": s_blocked,
            "holds": holds_view,
        }

    out_phases: list[dict[str, Any]] = []
    for pv in phase_views:
        sc_views = [build_scope_view(sc, pv["blocked"]) for sc in pv["scopes"]]
        out_phases.append({**pv, "scopes": sc_views})

    out_unphased_scopes = [build_scope_view(sc, False) for sc in parsed["no_phase_scopes"]]
    out_loose_entries = [
        {
            "entry": e["entry"],
            "state": entry_states[e["entry"]],
            "blocked": any(not ref_is_done(a) for a in e["after"]),
            "after": list(e["after"]),
            "note": e.get("note", ""),
        }
        for e in parsed["no_phase_entries"]
    ]

    return {
        "products": parsed["products"],
        "phases": out_phases,
        "no_phase": {
            "scopes": out_unphased_scopes,
            "entries": out_loose_entries,
        },
    }


def is_staged_held_in_roadmap(main_top: Path, staged_name: str) -> bool:
    try:
        _, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
    except CjigError:
        return False
    return f"staged:{staged_name}" in parsed["all_entries"]


def update_spec_scope_header(spec_path: Path, new_scope: str) -> None:
    if not spec_path.is_file():
        return
    txt = spec_path.read_text(encoding="utf-8")
    lines = txt.splitlines()
    for idx, ln in enumerate(lines):
        if ln.startswith("## "):
            break
        if re.match(r"^Scope:\s*", ln):
            lines[idx] = f"Scope: {new_scope}"
            spec_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
            return
    insert_at = 1 if lines and lines[0].startswith("# ") else 0
    prefix = lines[:insert_at]
    suffix = lines[insert_at:]
    merged = [*prefix, "", f"Scope: {new_scope}", *( [""] if suffix and suffix[0].strip() != "" else [] ), *suffix]
    spec_path.write_text("\n".join(merged).rstrip() + "\n", encoding="utf-8")


def rewrite_held_staged_to_spec(
    main_top: Path,
    staged_name: str,
    spec_stem: str,
    after_stems: list[str],
    *,
    dry_run: bool = False,
) -> None:
    """When `cjig staging resolve` turns a held staged:<file> into .cjig/specs/<stem>.md, update roadmap.json."""
    rm_fp = main_top / ".cjig" / "roadmap.json"
    if not rm_fp.is_file():
        return
    raw_doc, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
    old_key = f"staged:{staged_name}"
    old_file_stem = staged_name[:-3] if staged_name.endswith(".md") else staged_name
    new_key = f"spec:{spec_stem}"
    if old_key not in parsed["all_entries"]:
        return

    holder_scope = parsed["all_entries"][old_key]["holder"]
    old_aliases = {
        old_key,
        staged_name,
        old_file_stem,
        f"{holder_scope}/{old_key}",
        f"{holder_scope}/{staged_name}",
        f"{holder_scope}/{old_file_stem}",
    }

    def rewrite_after_list(alist: list[str]) -> list[str]:
        out: list[str] = []
        for a in alist:
            mapped = new_key if a in old_aliases else a
            if mapped not in out:
                out.append(mapped)
        return out

    def merge_resolved_after(existing_after: list[str]) -> list[str]:
        merged: list[str] = []
        for a in existing_after:
            if a not in merged:
                merged.append(a)
        for st in after_stems:
            cand = parsed["stem_to_entry"].get(st, st)
            already = any(
                x in {st, f"spec:{st}", f"staged:{st}.md", cand}
                or x.endswith(f"/{st}")
                or x.endswith(f"/spec:{st}")
                for x in merged
            )
            if not already:
                merged.append(cand)
        return merged

    def rewrite_holds_list(hlist: list[Any]) -> list[Any]:
        new_h: list[Any] = []
        for item in hlist:
            norm = normalize_entry_item(item)
            if norm["entry"] == old_key:
                norm["entry"] = new_key
                norm["after"] = merge_resolved_after(norm["after"])
            else:
                norm["after"] = rewrite_after_list(norm["after"])
            new_h.append(serialize_entry_item(norm))
        return new_h

    for ph in raw_doc.get("phases", []):
        ph["after"] = rewrite_after_list(ph.get("after", []))
        for sc in ph.get("scopes", []):
            sc["after"] = rewrite_after_list(sc.get("after", []))
            sc["holds"] = rewrite_holds_list(sc.get("holds", []))

    new_np: list[Any] = []
    for item in raw_doc.get("no_phase", []):
        if isinstance(item, dict) and "id" in item:
            item["after"] = rewrite_after_list(item.get("after", []))
            item["holds"] = rewrite_holds_list(item.get("holds", []))
            new_np.append(item)
        else:
            norm = normalize_entry_item(item)
            if norm["entry"] == old_key:
                norm["entry"] = new_key
                norm["after"] = merge_resolved_after(norm["after"])
            else:
                norm["after"] = rewrite_after_list(norm["after"])
            new_np.append(serialize_entry_item(norm))
    raw_doc["no_phase"] = new_np

    validate_roadmap_doc(raw_doc)
    if dry_run:
        return
    write_json(rm_fp, raw_doc)
    spec_fp = main_top / ".cjig" / "specs" / f"{spec_stem}.md"
    update_spec_scope_header(spec_fp, holder_scope)


def unsatisfied_dependencies(
    main_top: Path,
    jobs: dict[str, Any],
    spec_rel: str,
    explicit_after: list[str] | None = None,
) -> list[str]:
    """Check R8 across open jobs, unopened waiting specs, staged files, and roadmap scopes/phases."""
    reasons: list[str] = []
    spec_stem = Path(spec_rel).stem if spec_rel else ""
    deps: list[str] = list(explicit_after or [])

    if spec_rel and (main_top / spec_rel).is_file():
        hdrs = extract_spec_headers((main_top / spec_rel).read_text(encoding="utf-8", errors="ignore"))
        for a in hdrs["after"]:
            if a not in deps:
                deps.append(a)

    parsed: dict[str, Any] | None = None
    view: dict[str, Any] | None = None
    if (main_top / ".cjig" / "roadmap.json").is_file():
        try:
            _, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
            view = derive_roadmap_view(main_top, jobs, parsed)
        except CjigError as exc:
            reasons.append(str(exc))
            return reasons

    if parsed is not None and spec_stem:
        ekey = f"spec:{spec_stem}"
        if ekey in parsed["all_entries"]:
            ent = parsed["all_entries"][ekey]
            for a in ent["after"]:
                if a not in deps:
                    deps.append(a)
            holder = ent["holder"]
            if holder != "No phase" and holder in parsed["all_scopes"]:
                sc = parsed["all_scopes"][holder]
                for sa in sc["after"]:
                    if sa not in deps:
                        deps.append(sa)
                if sc["phase"] != "No phase":
                    for ph in parsed["phases"]:
                        if ph["name"] == sc["phase"]:
                            for pa in ph["after"]:
                                if pa not in deps:
                                    deps.append(pa)

    done_specs = _completed_spec_stems(main_top)
    inbound_staged, _ = collect_inbound_staged(main_top)
    staged_names = {it["name"] for it in inbound_staged}

    phase_state_map = {p["name"]: p["state"] for p in (view["phases"] if view else [])}
    scope_state_map: dict[str, str] = {}
    if view is not None:
        for p in view["phases"]:
            for s in p["scopes"]:
                scope_state_map[s["full_id"]] = s["state"]
        for s in view["no_phase"]["scopes"]:
            scope_state_map[s["full_id"]] = s["state"]

    for raw_dep in deps:
        dep = raw_dep.strip()
        if not dep:
            continue
        if dep in jobs:
            reasons.append(f"upstream job '{dep}' is still open")
            continue
        if dep in phase_state_map:
            if phase_state_map[dep] != "done":
                reasons.append(f"upstream phase '{dep}' is '{phase_state_map[dep]}', not 'done'")
            continue
        if dep in scope_state_map:
            if scope_state_map[dep] != "done":
                reasons.append(f"upstream scope '{dep}' is '{scope_state_map[dep]}', not 'done'")
            continue
        if parsed and dep in parsed["short_scope_map"] and len(parsed["short_scope_map"][dep]) == 1:
            fid = parsed["short_scope_map"][dep][0]
            if scope_state_map.get(fid) != "done":
                reasons.append(f"upstream scope '{fid}' is '{scope_state_map.get(fid)}', not 'done'")
            continue

        # Normalize scope-qualified entry refs (<phase>/<scope>/<entry>, No phase/<scope>/<entry>, No phase/<entry>)
        if "/" in dep and not dep.startswith(("staged:", "spec:")):
            parts = dep.split("/")
            if len(parts) == 3 and (not parsed or f"{parts[0]}/{parts[1]}" in scope_state_map):
                dep = parts[2]
            elif len(parts) == 2 and parts[0] == "No phase":
                dep = parts[1]

        if dep.startswith("staged:"):
            sname = dep[len("staged:") :]
            reasons.append(f"upstream staged entry 'staged:{sname}' has not been resolved and merged")
            continue

        clean_stem = dep[len("spec:") :] if dep.startswith("spec:") else dep
        if clean_stem.endswith(".md"):
            clean_stem = clean_stem[:-3]

        if parsed and clean_stem in parsed["stem_to_entry"]:
            mapped = parsed["stem_to_entry"][clean_stem]
            if mapped.startswith("staged:"):
                reasons.append(f"upstream staged dependency '{mapped}' is not yet resolved and merged")
                continue
            clean_stem = mapped.split(":", 1)[1]

        if f"{clean_stem}.md" in staged_names:
            reasons.append(f"upstream staged file '{clean_stem}.md' is still in staging")
            continue
        if clean_stem in jobs:
            reasons.append(f"upstream job '{clean_stem}' is still open")
            continue
        if (main_top / ".cjig" / "specs" / f"{clean_stem}.md").is_file():
            reasons.append(f"upstream spec '{clean_stem}' is waiting on trunk (not yet opened and merged)")
            continue
        hdir = main_top / ".cjig" / "handoffs"
        if hdir.is_dir():
            partial_notes = list(hdir.glob(f"{clean_stem.replace('/', '-')}-*.md"))
            if partial_notes and clean_stem not in done_specs:
                reasons.append(f"upstream '{clean_stem}' has only a partial handoff on trunk")
                continue
        if clean_stem not in done_specs:
            reasons.append(f"upstream dependency '{raw_dep}' is not complete on trunk")

    return reasons


def retarget_roadmap_touches_on_rename(main_top: Path, trunk: str, branch: str) -> list[str]:
    """Update scope 'touches' entries in .cjig/roadmap.json when docs/ pages are renamed in a merged job."""
    rm_fp = main_top / ".cjig" / "roadmap.json"
    if not rm_fp.is_file():
        return []
    diff_p = run_git(main_top, "diff", "-M", "--name-status", f"{trunk}...{branch}")
    renames: dict[str, str] = {}
    for ln in diff_p.stdout.splitlines():
        parts = ln.split("\t")
        if len(parts) >= 3 and parts[0].startswith("R") and parts[1].startswith("docs/") and parts[2].startswith("docs/"):
            renames[parts[1].strip()] = parts[2].strip()
    if not renames:
        return []

    raw_doc = json.loads(rm_fp.read_text(encoding="utf-8"))
    updated: list[str] = []
    all_scope_lists = [*(ph.get("scopes", []) for ph in raw_doc.get("phases", [])), [x for x in raw_doc.get("no_phase", []) if isinstance(x, dict) and "id" in x]]
    for sc_list in all_scope_lists:
        for sc in sc_list:
            touches = sc.get("touches", [])
            new_t = [renames.get(t, t) for t in touches]
            if new_t != touches:
                sc["touches"] = new_t
                updated.append(sc.get("id", "scope"))
    if updated:
        write_json(rm_fp, raw_doc)
    return updated


def check_roadmap_commit_rules(
    top: Path,
    main_top: Path,
    trunk: str,
    in_main_checkout: bool,
    merging: bool,
    changes: list[tuple[str, str]],
    staged_file_text_fn: Callable[[Path, str], str],
) -> list[str]:
    """Enforce roadmap schema, duplicate keys, touches, Scope<->holds sync, dropped scopes, STAGED_CITE, and held staging."""
    errors: list[str] = []
    changed_paths = {rel for _, rel in changes}
    deleted_paths = {rel for st, rel in changes if st == "D"}
    added_or_mod = {rel for st, rel in changes if st != "D"}

    # 1. STAGED_CITE: forbid committed docs/ or .cjig/specs/ citing transient .cjig/staging/<file>.md
    against = trunk if merging else "HEAD"
    for st, rel in changes:
        if st == "D":
            continue
        if (rel.startswith("docs/") or rel.startswith(".cjig/specs/")) and rel.endswith(".md"):
            new_txt = staged_file_text_fn(top, rel)
            old_txt = (git_show_text(top, f"{against}:{rel}") or "") if st != "A" else ""
            old_lines = set(old_txt.splitlines())
            in_fence = False
            for lineno, ln in enumerate(new_txt.splitlines(), 1):
                if ln.strip().startswith("```"):
                    in_fence = not in_fence
                    continue
                if in_fence or ln in old_lines:
                    continue
                if m := re.search(r"\.cjig/staging/[A-Za-z0-9_.-]+\.md\b", ln):
                    errors.append(
                        f"STAGED_CITE: {rel}:{lineno} cites transient staging path '{m.group(0)}' (resolve to .cjig/specs/ or docs/ first)"
                    )

    if not in_main_checkout:
        return errors

    roadmap_relevant = bool(
        changed_paths & {".cjig/roadmap.json"}
        or any(r.startswith((".cjig/specs/", ".cjig/staging/", ".cjig/handoffs/", "docs/")) for r in changed_paths)
    )
    if not roadmap_relevant:
        return errors

    def staged_or_disk_exists(rel: str) -> bool:
        if rel in deleted_paths:
            return False
        if rel in added_or_mod:
            return True
        return (top / rel).is_file()

    def read_staged_or_disk(rel: str) -> str:
        if rel in added_or_mod:
            return staged_file_text_fn(top, rel)
        fp = top / rel
        return fp.read_text(encoding="utf-8", errors="replace") if fp.is_file() else ""

    # 2. Parse & validate .cjig/roadmap.json strictly (rejecting duplicate JSON keys!)
    parsed: dict[str, Any] | None = None
    if staged_or_disk_exists(".cjig/roadmap.json"):
        raw_rm = read_staged_or_disk(".cjig/roadmap.json")
        try:
            rm_doc = loads_strict_json(raw_rm, ".cjig/roadmap.json")
            parsed = validate_roadmap_doc(rm_doc, doc_exists_fn=staged_or_disk_exists)
        except CjigError as exc:
            errors.append(str(exc))
            return errors

    if parsed is None:
        return errors

    # 3. Unheld tracked .cjig/staging/ files check
    ls_stg = run_git(top, "ls-files", "--cached", ".cjig/staging")
    tracked_staging = {ln.strip() for ln in ls_stg.stdout.splitlines() if ln.strip()}
    for st, rel in changes:
        if rel.startswith(".cjig/staging/"):
            if st == "D":
                tracked_staging.discard(rel)
            else:
                tracked_staging.add(rel)
    for rel in sorted(tracked_staging):
        fname = Path(rel).name
        if fname == ".gitignore":
            continue
        if f"staged:{fname}" not in parsed["all_entries"]:
            errors.append(
                f"unheld staging file '{rel}' is tracked in git without being held in .cjig/roadmap.json "
                f"(run 'cjig roadmap hold <scope> staged:{fname}' or 'cjig staging resolve {fname}')"
            )

    # 4. Collect live .cjig/specs/*.md and .cjig/handoffs/*.md (reflecting staged index)
    live_specs: dict[str, str] = {}
    specs_dir = top / ".cjig" / "specs"
    if specs_dir.is_dir():
        for sp in sorted(specs_dir.glob("*.md")):
            rel = sp.relative_to(top).as_posix()
            if rel not in deleted_paths:
                live_specs[sp.stem] = read_staged_or_disk(rel)
    for rel in sorted(added_or_mod):
        if rel.startswith(".cjig/specs/") and rel.endswith(".md"):
            live_specs[Path(rel).stem] = read_staged_or_disk(rel)

    live_handoffs: dict[str, str] = {}
    handoffs_dir = top / ".cjig" / "handoffs"
    if handoffs_dir.is_dir():
        for hp in sorted(handoffs_dir.glob("*.md")):
            rel = hp.relative_to(top).as_posix()
            if rel not in deleted_paths:
                live_handoffs[rel] = read_staged_or_disk(rel)
    for rel in sorted(added_or_mod):
        if rel.startswith(".cjig/handoffs/") and rel.endswith(".md"):
            live_handoffs[rel] = read_staged_or_disk(rel)

    done_stems: set[str] = set()
    for rel, htxt in live_handoffs.items():
        if re.search(r"^-\s+\*\*Partial:\*\*\s*yes\s*$", htxt, re.M):
            continue
        if m := re.search(r"^-\s+\*\*Spec:\*\*\s*(\S+)\s*$", htxt, re.M):
            st_stem = Path(m.group(1).strip()).stem
            if st_stem not in live_specs:
                done_stems.add(st_stem)
        if m_n := re.match(r"^(.+)-\d{4}-\d{2}-\d{2}\.md$", Path(rel).name):
            if m_n.group(1) not in live_specs:
                done_stems.add(m_n.group(1))

    # 5. Two-way Scope: <-> holds invariant
    for ekey, ent in parsed["all_entries"].items():
        holder = ent["holder"]
        if not ekey.startswith("spec:"):
            continue
        stem = ekey.split(":", 1)[1]
        if stem in done_stems and stem not in live_specs:
            continue
        if stem not in live_specs:
            errors.append(
                f"Scope/holds mismatch: roadmap scope '{holder}' holds '{ekey}', but '.cjig/specs/{stem}.md' does not exist"
            )
            continue
        hdrs = extract_spec_headers(live_specs[stem])
        spec_scope = hdrs["scope"] or "No phase"
        if spec_scope != holder:
            errors.append(
                f"Scope/holds mismatch: '.cjig/specs/{stem}.md' has 'Scope: {spec_scope}' while roadmap holds '{ekey}' under '{holder}'"
            )

    for stem, stxt in sorted(live_specs.items()):
        hdrs = extract_spec_headers(stxt)
        spec_scope = hdrs["scope"]
        if not spec_scope or spec_scope == "No phase":
            continue
        ekey = f"spec:{stem}"
        if spec_scope not in parsed["all_scopes"]:
            errors.append(
                f"Scope/holds mismatch: '.cjig/specs/{stem}.md' cites nonexistent roadmap scope '{spec_scope}'"
            )
        elif parsed["all_entries"].get(ekey, {}).get("holder") != spec_scope:
            errors.append(
                f"Scope/holds mismatch: '.cjig/specs/{stem}.md' cites 'Scope: {spec_scope}', which does not hold '{ekey}' in .cjig/roadmap.json"
            )

    # 6. Dropped/renamed scope protection across specs/ and handoffs/
    if ".cjig/roadmap.json" in changed_paths:
        old_rm_txt = git_show_text(main_top, f"{trunk}:.cjig/roadmap.json")
        if old_rm_txt:
            try:
                old_parsed = validate_roadmap_doc(json.loads(old_rm_txt))
                dropped_scopes = set(old_parsed["all_scopes"]) - set(parsed["all_scopes"])
                for dropped in sorted(dropped_scopes):
                    for stem, stxt in sorted(live_specs.items()):
                        if extract_spec_headers(stxt)["scope"] == dropped:
                            errors.append(
                                f"dropped scope '{dropped}' is still cited by '.cjig/specs/{stem}.md'; re-point it in the same commit"
                            )
                    for rel, htxt in sorted(live_handoffs.items()):
                        if re.search(rf"^-\s+\*\*Scope:\*\*\s*{re.escape(dropped)}\s*$", htxt, re.M):
                            errors.append(
                                f"dropped scope '{dropped}' is still cited by handoff note '{rel}'; re-point it in the same commit"
                            )
            except Exception:
                pass

    return errors


def _entry_topo_layers(holds: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    if not holds:
        return []
    by_key = {h["entry"]: h for h in holds}
    stem_map: dict[str, str] = {}
    for k in by_key:
        st = k.split(":", 1)[1]
        if st.endswith(".md"):
            st = st[:-3]
        stem_map[st] = k

    local_deps: dict[str, set[str]] = {}
    for k, h in by_key.items():
        ds: set[str] = set()
        for a in h.get("after", []):
            if a in by_key:
                ds.add(a)
            elif a in stem_map:
                ds.add(stem_map[a])
            elif a.endswith(".md") and a[:-3] in stem_map:
                ds.add(stem_map[a[:-3]])
        local_deps[k] = ds

    depth: dict[str, int] = {}

    def get_depth(k: str, seen: set[str]) -> int:
        if k in depth:
            return depth[k]
        if k in seen or not local_deps[k]:
            depth[k] = 0
            return 0
        d = 1 + max(get_depth(dep, seen | {k}) for dep in local_deps[k])
        depth[k] = d
        return d

    for k in by_key:
        get_depth(k, set())

    max_d = max(depth.values(), default=0)
    layers: list[list[dict[str, Any]]] = [[] for _ in range(max_d + 1)]
    for h in holds:
        layers[depth[h["entry"]]].append(h)
    return layers


def render_roadmap_summary(
    view: dict[str, Any],
    *,
    phase_filter: str | None = None,
    type_filter: str | None = None,
    state_filter: str | None = None,
    label_filter: str | None = None,
) -> str:
    lines: list[str] = []
    for ph in view["phases"]:
        if phase_filter and ph["name"].lower() != phase_filter.lower():
            continue
        if type_filter and ph["type"].lower() != type_filter.lower():
            continue
        blk_tag = ", blocked" if ph["blocked"] else ""
        after_tag = f" (after: {', '.join(ph['after'])})" if ph["after"] else ""
        lines.append(f"Phase: {ph['name']} [{ph['type']} | {ph['state']}{blk_tag}]{after_tag}")
        for sc in ph["scopes"]:
            if state_filter and sc["state"].lower() != state_filter.lower():
                continue
            if label_filter and label_filter not in sc.get("labels", []):
                continue
            s_blk = ", blocked" if sc["blocked"] else ""
            s_after = f" after=[{', '.join(sc['after'])}]" if sc["after"] else ""
            lines.append(f"  Scope {sc['full_id']} [{sc['state']}{s_blk}]{s_after}: {sc.get('text', '')}".rstrip(": "))
            for h in sc["holds"]:
                h_blk = ", blocked" if h["blocked"] else ""
                h_after = f" <- after [{', '.join(h['after'])}]" if h["after"] else ""
                lines.append(f"    - {h['entry']} ({h['state']}{h_blk}){h_after}")
        for ex in ph["exit"]:
            mark = "x" if ex["done"] else " "
            lines.append(f"  Exit [{mark}]: {ex['text']}")

    np_scopes = view["no_phase"]["scopes"]
    np_entries = view["no_phase"]["entries"]
    if not phase_filter and not type_filter and (np_scopes or np_entries):
        lines.append("No phase:")
        for sc in np_scopes:
            if state_filter and sc["state"].lower() != state_filter.lower():
                continue
            if label_filter and label_filter not in sc.get("labels", []):
                continue
            s_blk = ", blocked" if sc["blocked"] else ""
            lines.append(f"  Scope {sc['full_id']} [{sc['state']}{s_blk}]: {sc.get('text', '')}".rstrip(": "))
            for h in sc["holds"]:
                h_blk = ", blocked" if h["blocked"] else ""
                h_after = f" <- after [{', '.join(h['after'])}]" if h["after"] else ""
                lines.append(f"    - {h['entry']} ({h['state']}{h_blk}){h_after}")
        for e in np_entries:
            e_blk = ", blocked" if e["blocked"] else ""
            e_after = f" <- after [{', '.join(e['after'])}]" if e["after"] else ""
            lines.append(f"  - {e['entry']} ({e['state']}{e_blk}){e_after}")

    return "\n".join(lines) if lines else "Roadmap is empty."


def render_roadmap_ascii(view: dict[str, Any], width: int = 100) -> str:
    """Render ASCII topological dependency box chart across phases, scopes, and intra-scope DAGs."""
    lines: list[str] = []

    def render_scope_box(sc: dict[str, Any]) -> list[str]:
        s_blk = "|blocked" if sc["blocked"] else ""
        hdr = f"{sc['full_id']} [{sc['state']}{s_blk}]"
        layers = _entry_topo_layers(sc["holds"])
        col_strs: list[str] = []
        for layer in layers:
            cells = [
                f"[{h['entry']} ({h['state']}{'|blk' if h['blocked'] else ''})]"
                for h in layer
            ]
            col_strs.append(" + ".join(cells))
        dag_line = " --> ".join(col_strs) if col_strs else "(no held entries)"
        inner_w = min(max(len(hdr), len(dag_line), 24), max(40, width - 6))
        border = "+" + "-" * (inner_w + 2) + "+"
        out = [
            f"  {border}",
            f"  | {hdr.ljust(inner_w)} |",
            f"  | {dag_line.ljust(inner_w)} |",
            f"  {border}",
        ]
        if sc["after"]:
            out.insert(0, f"  waits on: {', '.join(sc['after'])}")
        return out

    for ph in view["phases"]:
        blk = "|blocked" if ph["blocked"] else ""
        lines.append(f"=== {ph['name']} ({ph['type']} | {ph['state']}{blk}) ===")
        if not ph["scopes"]:
            lines.append("  (no scopes)")
        for sc in ph["scopes"]:
            lines.extend(render_scope_box(sc))
        lines.append("")

    if view["no_phase"]["scopes"] or view["no_phase"]["entries"]:
        lines.append("=== No phase ===")
        for sc in view["no_phase"]["scopes"]:
            lines.extend(render_scope_box(sc))
        for e in view["no_phase"]["entries"]:
            e_after = f" (after: {', '.join(e['after'])})" if e["after"] else ""
            lines.append(f"  * [{e['entry']} ({e['state']})]{e_after}")
    return "\n".join(lines).rstrip() if lines else "Roadmap is empty."


def roadmap_next_steps(main_top: Path, jobs: dict[str, Any]) -> list[str]:
    """Walk phases up to 'current' first, then loose staged/specs, and finally 'No phase' items last."""
    hints: list[str] = []
    if not (main_top / ".cjig" / "roadmap.json").is_file():
        return hints
    try:
        _, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
        view = derive_roadmap_view(main_top, jobs, parsed)
    except CjigError as exc:
        return [f"roadmap error: {exc}"]

    # 1. Active unblocked phases up to 'current'
    for ph in view["phases"]:
        if ph["state"] in {"done", "empty"} or ph["blocked"]:
            continue
        for sc in ph["scopes"]:
            if sc["state"] == "done" or sc["blocked"]:
                continue
            for h in sc["holds"]:
                if h["state"] == "waiting" and not h["blocked"]:
                    ekey = h["entry"]
                    if ekey.startswith("spec:"):
                        stem = ekey.split(":", 1)[1]
                        hints.append(
                            f"roadmap next ({sc['full_id']}): cjig open {stem} --spec .cjig/specs/{stem}.md"
                        )
                        return hints
                    sname = ekey.split(":", 1)[1]
                    hints.append(
                        f"roadmap next ({sc['full_id']}): cjig staging resolve {sname}"
                    )
                    return hints
        if ph["state"] == "current":
            break

    # 2. Unheld waiting specs on trunk (if unblocked)
    specs_dir = main_top / ".cjig" / "specs"
    held_spec_stems = {
        k.split(":", 1)[1] for k in parsed["all_entries"] if k.startswith("spec:")
    }
    active_stems = _under_way_spec_stems(jobs)
    if specs_dir.is_dir():
        for sp in sorted(specs_dir.glob("*.md")):
            if sp.stem not in held_spec_stems and sp.stem not in active_stems:
                unsat = unsatisfied_dependencies(main_top, jobs, f".cjig/specs/{sp.name}")
                if not unsat:
                    hints.append(f"waiting spec: cjig open {sp.stem} --spec .cjig/specs/{sp.name}")
                    return hints

    # 3. 'No phase' scopes and entries offered LAST (asking which phase they belong in)
    for sc in view["no_phase"]["scopes"]:
        if sc["state"] != "done":
            hints.append(
                f"unphased scope '{sc['full_id']}' waiting for phase placement: "
                f"run 'cjig roadmap place {sc['id']} <phase>' (or open after placing)"
            )
            return hints
    for e in view["no_phase"]["entries"]:
        if e["state"] == "waiting" and not e["blocked"]:
            hints.append(
                f"unphased entry '{e['entry']}' in No phase: place in a scope via 'cjig roadmap hold <phase>/<scope> {e['entry']}'"
            )
            return hints

    return hints


def _migrate_inbound_staged_to_cjig(main_top: Path, fname: str) -> Path:
    local_stg = main_top / ".cjig" / "staging" / fname
    if local_stg.is_file():
        return local_stg
    for cand in (
        main_top / ".jig" / "project" / "staging" / fname,
        main_top / ".jig" / "staging" / fname,
        feedback_dir() / fname,
    ):
        if cand.is_file():
            local_stg.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(cand, local_stg)
            cand.unlink(missing_ok=True)
            return local_stg
    return local_stg


def _canonicalize_entry_arg(main_top: Path, raw_arg: str) -> tuple[str, list[str]]:
    """Normalize CLI entry argument into ('staged:<file.md>' | 'spec:<stem>', auto_after_list)."""
    s = raw_arg.strip()
    if s.startswith("staged:") or (s.endswith(".md") and not s.startswith(".cjig/specs/")):
        fname = s[len("staged:") :] if s.startswith("staged:") else Path(s).name
        if not fname.endswith(".md"):
            fname = f"{fname}.md"
        local_stg = _migrate_inbound_staged_to_cjig(main_top, fname)
        if not local_stg.is_file():
            raise CjigError(f"staged file not found: .cjig/staging/{fname}")
        rec = read_staged(local_stg)
        return f"staged:{fname}", list(rec.get("after", []))

    stem = s[len("spec:") :] if s.startswith("spec:") else Path(s).stem
    if stem.endswith(".md"):
        stem = stem[:-3]
    spec_fp = main_top / ".cjig" / "specs" / f"{stem}.md"
    if not spec_fp.is_file():
        raise CjigError(f"spec file not found: .cjig/specs/{stem}.md")
    hdrs = extract_spec_headers(spec_fp.read_text(encoding="utf-8", errors="ignore"))
    return f"spec:{stem}", list(hdrs["after"])


def _sync_held_files_on_disk(main_top: Path, parsed: dict[str, Any]) -> None:
    """Sync held specs' Scope: headers and `git add -f` held staged files (`finish_held`)."""
    for ekey, ent in parsed["all_entries"].items():
        holder = ent["holder"]
        if ekey.startswith("spec:"):
            stem = ekey.split(":", 1)[1]
            spec_fp = main_top / ".cjig" / "specs" / f"{stem}.md"
            if spec_fp.is_file():
                update_spec_scope_header(spec_fp, holder)
        elif ekey.startswith("staged:"):
            fname = ekey.split(":", 1)[1]
            stg_fp = _migrate_inbound_staged_to_cjig(main_top, fname)
            if stg_fp.is_file():
                run_git(main_top, "add", "-f", f".cjig/staging/{fname}", check=False)


def cmd_roadmap(args: argparse.Namespace) -> int:
    top, main_top, common = find_git_roots()
    trunk, _, _, jobs = load_board(main_top)
    rm_fp = main_top / ".cjig" / "roadmap.json"
    new_draft_fp = state_dir(main_top, create=False) / "roadmap-draft.json"
    legacy_draft_fp = common / "cjig" / "roadmap-draft.json"

    if args.draft:
        if top.resolve() != main_top.resolve():
            die("run 'cjig roadmap --draft' on trunk")
        raw_doc, _ = load_roadmap_from_disk(main_top, validate_docs=False)
        draft_out = state_dir(main_top, create=True) / "roadmap-draft.json"
        write_json(draft_out, raw_doc)
        print(str(draft_out))
        return 0

    if args.edit:
        if top.resolve() != main_top.resolve():
            die("run 'cjig roadmap --edit' on trunk")
        if args.file:
            src_fp = Path(args.file).expanduser().resolve()
        elif new_draft_fp.is_file():
            src_fp = new_draft_fp
        elif legacy_draft_fp.is_file():
            src_fp = legacy_draft_fp
        else:
            src_fp = new_draft_fp
        if not src_fp.is_file():
            die(f"roadmap draft file not found: {src_fp} (run 'cjig roadmap --draft' first)")
        new_doc = loads_strict_json(src_fp.read_text(encoding="utf-8"), str(src_fp))
        new_parsed = validate_roadmap_doc(new_doc, doc_exists_fn=lambda rel: (main_top / rel).is_file())
        if rm_fp.is_file():
            _, old_parsed = load_roadmap_from_disk(main_top, validate_docs=False)
            dropped = set(old_parsed["all_scopes"]) - set(new_parsed["all_scopes"])
            for dsc in sorted(dropped):
                specs_dir = main_top / ".cjig" / "specs"
                if specs_dir.is_dir():
                    for sp in sorted(specs_dir.glob("*.md")):
                        if extract_spec_headers(sp.read_text(encoding="utf-8", errors="ignore"))["scope"] == dsc:
                            die(f"cannot drop scope '{dsc}': still cited by .cjig/specs/{sp.name}")
                hdir = main_top / ".cjig" / "handoffs"
                if hdir.is_dir():
                    for hp in sorted(hdir.glob("*.md")):
                        if re.search(rf"^-\s+\*\*Scope:\*\*\s*{re.escape(dsc)}\s*$", hp.read_text(encoding="utf-8", errors="ignore"), re.M):
                            die(f"cannot drop scope '{dsc}': still cited by .cjig/handoffs/{hp.name}")
        write_json(rm_fp, new_doc)
        _sync_held_files_on_disk(main_top, new_parsed)
        if not args.file and src_fp in {new_draft_fp, legacy_draft_fp}:
            src_fp.unlink(missing_ok=True)
        print("cjig: validated and applied .cjig/roadmap.json")
        return 0

    sub = args.roadmap_cmd

    if sub == "show":
        _, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
        view = derive_roadmap_view(main_top, jobs, parsed)
        print(render_roadmap_ascii(view, width=args.width))
        return 0

    if sub == "hold":
        if top.resolve() != main_top.resolve():
            die("run 'cjig roadmap hold' on trunk")
        if not args.holder or not args.entries:
            die("usage: cjig roadmap hold <holder> <entry>... [--after <dep>...]")
        raw_doc, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
        holder_arg = args.holder.strip()

        # Resolve target holder container list & canonical holder_id
        target_holds_list: list[Any] | None = None
        canonical_holder = ""
        if holder_arg == "No phase":
            canonical_holder = "No phase"
            target_holds_list = raw_doc.setdefault("no_phase", [])
        elif holder_arg.startswith("No phase/"):
            sid = holder_arg.split("/", 1)[1].strip()
            canonical_holder = f"No phase/{sid}"
            np_list = raw_doc.setdefault("no_phase", [])
            for item in np_list:
                if isinstance(item, dict) and item.get("id") == sid:
                    target_holds_list = item.setdefault("holds", [])
                    break
            if target_holds_list is None:
                new_sc: dict[str, Any] = {"id": sid, "text": args.text or "", "holds": []}
                np_list.append(new_sc)
                target_holds_list = new_sc["holds"]
        elif "/" in holder_arg:
            ph_name, sid = holder_arg.split("/", 1)
            for ph in raw_doc.get("phases", []):
                if ph.get("name") == ph_name:
                    for sc in ph.get("scopes", []):
                        if sc.get("id") == sid:
                            canonical_holder = f"{ph_name}/{sid}"
                            target_holds_list = sc.setdefault("holds", [])
                            break
                    if target_holds_list is None and args.create_scope:
                        new_sc = {"id": sid, "text": args.text or "", "holds": []}
                        ph.setdefault("scopes", []).append(new_sc)
                        canonical_holder = f"{ph_name}/{sid}"
                        target_holds_list = new_sc["holds"]
                    break
            if target_holds_list is None:
                die(f"roadmap scope '{holder_arg}' not found (pass --create-scope if adding a new scope to an existing phase)")
        else:
            matches = parsed["short_scope_map"].get(holder_arg, [])
            if len(matches) == 1:
                canonical_holder = matches[0]
                if canonical_holder.startswith("No phase/"):
                    sid = canonical_holder.split("/", 1)[1]
                    for item in raw_doc.get("no_phase", []):
                        if isinstance(item, dict) and item.get("id") == sid:
                            target_holds_list = item.setdefault("holds", [])
                else:
                    ph_name, sid = canonical_holder.split("/", 1)
                    for ph in raw_doc.get("phases", []):
                        if ph.get("name") == ph_name:
                            for sc in ph.get("scopes", []):
                                if sc.get("id") == sid:
                                    target_holds_list = sc.setdefault("holds", [])
            elif len(matches) > 1:
                die(f"ambiguous scope '{holder_arg}': matches {', '.join(matches)}")
            else:
                die(f"unknown scope '{holder_arg}' (use 'No phase/<scope>' to create an unphased scope)")

        assert target_holds_list is not None

        def remove_existing_entry(ekey: str) -> list[str]:
            prior_after: list[str] = []
            for ph in raw_doc.get("phases", []):
                for sc in ph.get("scopes", []):
                    kept = []
                    for h in sc.get("holds", []):
                        n = normalize_entry_item(h)
                        if n["entry"] == ekey:
                            prior_after = n["after"]
                        else:
                            kept.append(h)
                    sc["holds"][:] = kept
            kept_np = []
            for item in raw_doc.get("no_phase", []):
                if isinstance(item, dict) and "id" in item:
                    kept_h = []
                    for h in item.get("holds", []):
                        n = normalize_entry_item(h)
                        if n["entry"] == ekey:
                            prior_after = n["after"]
                        else:
                            kept_h.append(h)
                    item["holds"][:] = kept_h
                    kept_np.append(item)
                else:
                    n = normalize_entry_item(item)
                    if n["entry"] == ekey:
                        prior_after = n["after"]
                    else:
                        kept_np.append(item)
            raw_doc["no_phase"][:] = kept_np
            return prior_after

        def rewrite_no_phase_refs(ekey: str, new_holder: str) -> None:
            stem = ekey.split(":", 1)[1]
            old_refs = {f"No phase/{ekey}", f"No phase/{stem}"}
            new_ref = f"{new_holder}/{ekey}" if new_holder != "No phase" else ekey
            for ph in raw_doc.get("phases", []):
                ph["after"] = [new_ref if a in old_refs else a for a in ph.get("after", [])]
                for sc in ph.get("scopes", []):
                    sc["after"] = [new_ref if a in old_refs else a for a in sc.get("after", [])]
                    for idx, h in enumerate(sc.get("holds", [])):
                        n = normalize_entry_item(h)
                        if any(a in old_refs for a in n["after"]):
                            n["after"] = [new_ref if a in old_refs else a for a in n["after"]]
                            sc["holds"][idx] = serialize_entry_item(n)

        canonical_batch = [_canonicalize_entry_arg(main_top, raw_ent) for raw_ent in args.entries]
        known_entries = set(parsed["all_entries"]) | {ek for ek, _ in canonical_batch}
        for ekey, auto_after in canonical_batch:
            prior_after = remove_existing_entry(ekey)
            merged_after: list[str] = []
            for a in [*prior_after, *auto_after, *(args.after or [])]:
                clean_a = f"staged:{a}" if a.endswith(".md") and f"staged:{a}" in known_entries else (a[:-3] if a.endswith(".md") else a)
                if clean_a and clean_a not in merged_after:
                    merged_after.append(clean_a)
            target_holds_list.append(serialize_entry_item({"entry": ekey, "after": merged_after, "note": ""}))
            if canonical_holder != "No phase":
                rewrite_no_phase_refs(ekey, canonical_holder)

        new_parsed = validate_roadmap_doc(raw_doc, doc_exists_fn=lambda rel: (main_top / rel).is_file())
        write_json(rm_fp, raw_doc)
        _sync_held_files_on_disk(main_top, new_parsed)
        print(f"cjig: held {len(args.entries)} entry(ies) under '{canonical_holder}'")
        return 0

    if sub == "unhold":
        if top.resolve() != main_top.resolve():
            die("run 'cjig roadmap unhold' on trunk")
        raw_doc, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
        to_remove: set[str] = set()
        for raw_ent in args.entries:
            s = raw_ent.strip()
            if s in parsed["all_entries"]:
                to_remove.add(s)
            elif s in parsed["stem_to_entry"]:
                to_remove.add(parsed["stem_to_entry"][s])
            elif f"staged:{s}" in parsed["all_entries"]:
                to_remove.add(f"staged:{s}")
            elif f"spec:{s}" in parsed["all_entries"]:
                to_remove.add(f"spec:{s}")
            else:
                die(f"entry '{s}' is not held in .cjig/roadmap.json")

        for ph in raw_doc.get("phases", []):
            for sc in ph.get("scopes", []):
                sc["holds"] = [h for h in sc.get("holds", []) if normalize_entry_item(h)["entry"] not in to_remove]
        new_np = []
        for item in raw_doc.get("no_phase", []):
            if isinstance(item, dict) and "id" in item:
                item["holds"] = [h for h in item.get("holds", []) if normalize_entry_item(h)["entry"] not in to_remove]
                new_np.append(item)
            elif normalize_entry_item(item)["entry"] not in to_remove:
                new_np.append(item)
        raw_doc["no_phase"] = new_np

        validate_roadmap_doc(raw_doc, doc_exists_fn=lambda rel: (main_top / rel).is_file())
        write_json(rm_fp, raw_doc)
        for ekey in to_remove:
            if ekey.startswith("spec:"):
                stem = ekey.split(":", 1)[1]
                update_spec_scope_header(main_top / ".cjig" / "specs" / f"{stem}.md", "No phase")
            elif ekey.startswith("staged:"):
                fname = ekey.split(":", 1)[1]
                run_git(main_top, "rm", "--cached", "--quiet", f".cjig/staging/{fname}", check=False)
        print(f"cjig: unheld {', '.join(sorted(to_remove))}")
        return 0

    if sub == "place":
        if top.resolve() != main_top.resolve():
            die("run 'cjig roadmap place' on trunk")
        raw_doc, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
        sc_arg = args.scope.strip()
        sid = sc_arg.split("/", 1)[1] if sc_arg.startswith("No phase/") else sc_arg
        old_full = f"No phase/{sid}"
        target_phase = args.target_phase.strip()
        new_full = f"{target_phase}/{sid}"

        moved_scope: dict[str, Any] | None = None
        kept_np: list[Any] = []
        for item in raw_doc.get("no_phase", []):
            if isinstance(item, dict) and item.get("id") == sid:
                moved_scope = item
            else:
                kept_np.append(item)
        if moved_scope is None:
            die(f"unphased scope '{old_full}' not found in no_phase")

        dest_ph: dict[str, Any] | None = None
        for ph in raw_doc.get("phases", []):
            if ph.get("name") == target_phase:
                dest_ph = ph
                break
        if dest_ph is None:
            die(f"phase '{target_phase}' not found in .cjig/roadmap.json")

        raw_doc["no_phase"] = kept_np
        dest_ph.setdefault("scopes", []).append(moved_scope)

        def rewrite_ref_str(r: str) -> str:
            if r == old_full:
                return new_full
            if r.startswith(old_full + "/"):
                return new_full + r[len(old_full) :]
            return r

        for ph in raw_doc.get("phases", []):
            ph["after"] = [rewrite_ref_str(a) for a in ph.get("after", [])]
            ph["needed_by"] = [rewrite_ref_str(a) for a in ph.get("needed_by", [])]
            for sc in ph.get("scopes", []):
                sc["after"] = [rewrite_ref_str(a) for a in sc.get("after", [])]
                sc["needed_by"] = [rewrite_ref_str(a) for a in sc.get("needed_by", [])]
                for idx, h in enumerate(sc.get("holds", [])):
                    n = normalize_entry_item(h)
                    n["after"] = [rewrite_ref_str(a) for a in n["after"]]
                    sc["holds"][idx] = serialize_entry_item(n)

        for item in raw_doc.get("no_phase", []):
            if isinstance(item, dict) and "id" in item:
                item["after"] = [rewrite_ref_str(a) for a in item.get("after", [])]

        new_parsed = validate_roadmap_doc(raw_doc, doc_exists_fn=lambda rel: (main_top / rel).is_file())
        write_json(rm_fp, raw_doc)
        _sync_held_files_on_disk(main_top, new_parsed)

        # Also update any completed handoff notes citing No phase/<sid>
        hdir = main_top / ".cjig" / "handoffs"
        if hdir.is_dir():
            for hp in hdir.glob("*.md"):
                htxt = hp.read_text(encoding="utf-8")
                updated = re.sub(
                    rf"^(-\s+\*\*Scope:\*\*\s*){re.escape(old_full)}\s*$",
                    rf"\g<1>{new_full}",
                    htxt,
                    flags=re.M,
                )
                if updated != htxt:
                    hp.write_text(updated, encoding="utf-8")

        print(f"cjig: placed '{old_full}' -> '{new_full}'")
        return 0

    # Default: query (`--json` / `--id` / text summary)
    _, parsed = load_roadmap_from_disk(main_top, validate_docs=False)
    view = derive_roadmap_view(main_top, jobs, parsed)

    if args.json_out:
        if args.item_id:
            q = args.item_id.strip()
            for ph in view["phases"]:
                if ph["name"] == q:
                    print(json.dumps(ph, indent=2, ensure_ascii=False))
                    return 0
                for sc in ph["scopes"]:
                    if sc["full_id"] == q or sc["id"] == q:
                        print(json.dumps(sc, indent=2, ensure_ascii=False))
                        return 0
                    for h in sc["holds"]:
                        if h["entry"] == q or h["entry"].split(":", 1)[1] == q:
                            print(json.dumps(h, indent=2, ensure_ascii=False))
                            return 0
            for sc in view["no_phase"]["scopes"]:
                if sc["full_id"] == q or sc["id"] == q:
                    print(json.dumps(sc, indent=2, ensure_ascii=False))
                    return 0
                for h in sc["holds"]:
                    if h["entry"] == q or h["entry"].split(":", 1)[1] == q:
                        print(json.dumps(h, indent=2, ensure_ascii=False))
                        return 0
            for e in view["no_phase"]["entries"]:
                if e["entry"] == q or e["entry"].split(":", 1)[1] == q:
                    print(json.dumps(e, indent=2, ensure_ascii=False))
                    return 0
            die(f"roadmap id '{q}' not found")
        print(json.dumps(view, indent=2, ensure_ascii=False))
        return 0

    print(
        render_roadmap_summary(
            view,
            phase_filter=args.phase,
            type_filter=args.rtype,
            state_filter=args.state,
            label_filter=args.label,
        )
    )
    return 0

# ===== MODULE: rules_engine.py =====
"""Pre-commit, commit-msg, doc, decision, and family contract rules (R1-R8, D1-D4, F1)."""



COMMON_ALWAYS = [
    ".cjig/decisions/**",
    ".cjig/ideas/**",
    "CHANGELOG.md",
    ".cjig/handoffs/**",
    ".cjig/deferred/**",
]
BOARD_CONTROL_FILES = {
    ".cjig/config.json",
    ".cjig/systems.json",
    ".cjig/jobs.json",
    ".cjig/roadmap.json",
}
CODE_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".c", ".h", ".cc", ".cpp", ".hpp", ".rs", ".go", ".sh"}


def staged_changes(repo: Path, against: str = "HEAD") -> list[tuple[str, str]]:
    """Return list of (status_letter, path) for staged changes; renames expand to both paths."""
    has_head = run_git(repo, "rev-parse", "--verify", against).returncode == 0
    args = ["diff", "--cached", "--name-status"] + ([against] if has_head else [])
    proc = run_git(repo, *args)
    changes: list[tuple[str, str]] = []
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if not parts:
            continue
        st = parts[0]
        if st.startswith("R") and len(parts) >= 3:
            changes.append(("D", parts[1]))
            changes.append(("A", parts[2]))
        elif len(parts) >= 2:
            changes.append((st[0], parts[1]))
    return changes


def staged_file_text(repo: Path, rel: str) -> str:
    p = run_git(repo, "show", f":{rel}")
    if p.returncode == 0:
        return p.stdout
    fp = repo / rel
    return fp.read_text(encoding="utf-8", errors="replace") if fp.is_file() else ""


def check_commit_rules(top: Path, main_top: Path) -> list[str]:
    """Check R1-R7, D1-D4, and F1 against the staged index."""
    trunk, config, systems_doc, jobs = load_board(main_top)
    branch = current_branch(top)
    in_main_checkout = top.resolve() == main_top.resolve()
    merging = (top / ".git").exists() and (
        run_git(top, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0
    )
    against = trunk if merging else "HEAD"
    changes = staged_changes(top, against=against)
    if not changes:
        return []

    errors: list[str] = []
    open_jobs = {k: v for k, v in jobs.items() if isinstance(v, dict)}
    matched_job = None

    # R1 & R2: Worktree / trunk isolation while jobs are open
    if open_jobs:
        if in_main_checkout and branch != trunk:
            errors.append(f"R1: trunk checkout must stay on '{trunk}' while jobs are open (currently on '{branch}')")
        if not in_main_checkout:
            for jname, jcfg in open_jobs.items():
                if jcfg.get("branch", jname) == branch:
                    matched_job = (jname, jcfg)
                    break
            if matched_job is None and not branch.startswith("propose/"):
                errors.append(f"R2: branch '{branch}' is on no open job while jobs are open")

    if not in_main_checkout and matched_job is None:
        for jname, jcfg in open_jobs.items():
            if jcfg.get("branch", jname) == branch:
                matched_job = (jname, jcfg)
                break

    # R3, R4, R5: Ownership and trunk-only board files
    common_globs = list(config.get("common", [])) + COMMON_ALWAYS
    if matched_job is not None:
        jname, jcfg = matched_job
        my_owns = jcfg.get("owns", [])
        my_shares = jcfg.get("shares", [])
        other_owns: dict[str, str] = {}
        for oname, ocfg in open_jobs.items():
            if oname != jname:
                for g in ocfg.get("owns", []):
                    other_owns[g] = oname

        for st, rel in changes:
            if rel in BOARD_CONTROL_FILES:
                errors.append(f"R5: '{rel}' is edited on trunk '{trunk}' by the hubnode only")
                continue
            for og, owner_job in other_owns.items():
                if matches_any(rel, [og]):
                    errors.append(f"R4: '{rel}' is owned exclusively by open job '{owner_job}'")
                    break
            else:
                if rel.startswith(".cjig/workarounds/"):
                    continue  # governed by R7
                existed_on_trunk = git_show_text(main_top, f"{trunk}:{rel}") is not None
                if existed_on_trunk:
                    if not (matches_any(rel, my_owns) or matches_any(rel, my_shares) or matches_any(rel, common_globs)):
                        errors.append(
                            f"R3: '{rel}' is not in job '{jname}' owns or shares (ask hubnode: cjig share {jname} {rel})"
                        )

    # Handoff commit purity (eliminates handoff-churn bug!)
    handoff_touched = [rel for _, rel in changes if rel.startswith(".cjig/handoffs/")]
    if handoff_touched and not merging:
        non_note = [
            rel for _, rel in changes
            if not rel.startswith((".cjig/handoffs/", ".cjig/deferred/"))
        ]
        if non_note:
            errors.append(
                f"handoff commit files only the handoff note and deferred list; commit work first ({', '.join(non_note)})"
            )

    # R6: Scarce reserved numbers
    reserves = config.get("reserve", {})
    held_reserves = (matched_job[1].get("reserved", {}) if matched_job else {})
    for counter_name, rcfg in reserves.items():
        pat_str = rcfg.get("pattern")
        file_globs = rcfg.get("files", [])
        unique = bool(rcfg.get("unique", False))
        if not pat_str or not file_globs:
            continue
        pat = re.compile(pat_str, re.M)
        my_nums = {int(x) for x in held_reserves.get(counter_name, [])}
        for st, rel in changes:
            if st == "D" or not matches_any(rel, file_globs):
                continue
            new_txt = staged_file_text(top, rel)
            old_txt = git_show_text(main_top, f"{trunk}:{rel}") or ""
            trunk_nums = {int(m.group(1)) for m in pat.finditer(old_txt)}
            new_matches = [int(m.group(1)) for m in pat.finditer(new_txt)]
            for num in set(new_matches):
                if num not in trunk_nums and (matched_job is not None or open_jobs):
                    if num not in my_nums:
                        errors.append(
                            f"R6: '{rel}' takes {counter_name}={num} without holding it (run: cjig reserve <job> {counter_name})"
                        )
                if unique and new_matches.count(num) > 1:
                    errors.append(f"R6: '{rel}' defines unique counter {counter_name}={num} more than once")

    # R7: WORKAROUND: comment <-> .cjig/workarounds/ ledger record move together
    wa_records_added = [rel for st, rel in changes if st == "A" and rel.startswith(".cjig/workarounds/") and rel.endswith(".md")]
    wa_records_deleted = [rel for st, rel in changes if st == "D" and rel.startswith(".cjig/workarounds/") and rel.endswith(".md")]
    wa_record_texts = [staged_file_text(top, r) for r in wa_records_added]

    for st, rel in changes:
        if (
            rel.endswith("cjig.py")
            or rel.startswith(("src/cjig/", "tests/", "test/", "plugin/templates/"))
            or Path(rel).suffix not in CODE_SUFFIXES
        ):
            continue
        comment_wa_re = re.compile(r"(?:^|\s)(?:#|//|/\*+)\s*WORKAROUND:")
        old_txt = git_show_text(top, f"{against}:{rel}") or "" if st != "A" else ""
        new_txt = "" if st == "D" else staged_file_text(top, rel)
        old_count = len(comment_wa_re.findall(old_txt))
        new_count = len(comment_wa_re.findall(new_txt))
        if new_count > old_count:
            if not any(rel in txt for txt in wa_record_texts):
                errors.append(
                    f"R7: '{rel}' adds a WORKAROUND: comment without a matching record in .cjig/workarounds/ naming '{rel}'"
                )
        elif new_count < old_count and old_count > 0 and new_count == 0:
            if not wa_records_deleted:
                errors.append(
                    f"R7: '{rel}' removes its WORKAROUND: comment without deleting its .cjig/workarounds/ record in the same commit"
                )

    # D1 & D2: Documentation page rules (one-way links, unique headings)
    not_docs = systems_doc.get("not_docs", [])
    for st, rel in changes:
        if st == "D" or not rel.startswith("docs/") or not rel.endswith(".md") or matches_any(rel, not_docs):
            continue
        if "/datasheets/" in rel:
            continue
        new_txt = staged_file_text(top, rel)
        old_txt = git_show_text(top, f"{against}:{rel}") or ""
        old_lines = set(old_txt.splitlines())
        in_fence = False
        headings: list[str] = []
        old_headings: list[str] = []
        for ln in old_txt.splitlines():
            if ln.strip().startswith("```"):
                in_fence = not in_fence
            elif not in_fence and ln.startswith("#"):
                old_headings.append(re.sub(r"[`*_]", "", ln.lstrip("#").strip()))
        in_fence = False
        for lineno, ln in enumerate(new_txt.splitlines(), 1):
            if ln.strip().startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            if ln.startswith("#"):
                headings.append(re.sub(r"[`*_]", "", ln.lstrip("#").strip()))
            if ln not in old_lines:
                if re.search(r"(?:\.cjig/(?:specs|handoffs|roadmap\.json)|(?<![/\w-])(?:AGENTS|CLAUDE|GEMINI)\.md\b)", ln):
                    errors.append(f"D1: {rel}:{lineno} names a root instruction or project file ({ln.strip()})")
        for h in set(headings):
            if headings.count(h) > max(1, old_headings.count(h)):
                errors.append(f"D2: {rel} has duplicate heading '{h}'")

    # D3: Decision record immutability on trunk
    for st, rel in changes:
        if not rel.startswith(".cjig/decisions/") or not rel.endswith(".md") or rel.endswith("README.md"):
            continue
        trunk_txt = git_show_text(main_top, f"{trunk}:{rel}")
        if trunk_txt is None:
            continue
        if st == "D":
            errors.append(f"D3: decision record '{rel}' cannot be deleted once on trunk; supersede it instead")
        else:
            new_txt = staged_file_text(top, rel)
            strip_status = lambda t: [ln for ln in t.splitlines() if not ln.startswith("- **Status:**")]
            if strip_status(trunk_txt) != strip_status(new_txt):
                errors.append(f"D3: decision record '{rel}' may change only on its '- **Status:**' line")

    # D4: Released CHANGELOG sections frozen
    if any(rel == "CHANGELOG.md" and st != "D" for st, rel in changes):
        trunk_cl = git_show_text(main_top, f"{trunk}:CHANGELOG.md")
        if trunk_cl:
            new_cl = staged_file_text(top, "CHANGELOG.md")
            rel_sec_re = re.compile(r"(^## v\d+\.\d+\.\d+ - \d{4}-\d{2}-\d{2}.*?)(?=^## |\Z)", re.M | re.S)
            old_secs = {m.group(1).splitlines()[0]: m.group(1).strip() for m in rel_sec_re.finditer(trunk_cl)}
            new_secs = {m.group(1).splitlines()[0].replace(" [YANKED]", ""): m.group(1).strip() for m in rel_sec_re.finditer(new_cl)}
            for hdr, body in old_secs.items():
                if hdr not in new_secs:
                    errors.append(f"D4: released CHANGELOG section '{hdr}' was removed")
                elif new_secs[hdr] != body and "[YANKED]" not in new_cl:
                    errors.append(f"D4: released CHANGELOG section '{hdr}' is frozen")

    # F1: Pararepo contract_paths protection
    para_cfg = top / ".cjig" / "para.json"
    if para_cfg.exists() and matched_job is not None:
        try:
            para = json.loads(para_cfg.read_text(encoding="utf-8"))
            cpaths = para.get("contract_paths", [])
            touched_contracts = [rel for _, rel in changes if matches_any(rel, cpaths)]
            if touched_contracts:
                spec_rel = matched_job[1].get("spec", "")
                spec_fp = top / spec_rel
                spec_txt = spec_fp.read_text(encoding="utf-8") if spec_fp.is_file() else ""
                if not re.search(r"^meta:\s*\S+", spec_txt, re.M):
                    errors.append(
                        f"F1: touches contract path ({touched_contracts[0]}) without a 'meta: <proposal|none — reason>' line in {spec_rel}"
                    )
        except Exception:
            pass

    errors.extend(
        check_roadmap_commit_rules(
            top,
            main_top,
            trunk,
            in_main_checkout,
            merging,
            changes,
            staged_file_text,
        )
    )

    return errors

# ===== MODULE: code_test_lint.py =====
"""Mechanical code & test AST/symbol checks (C1-C2, T1-T4) + brace-accurate C KSF."""



IMPURE_PY_MODULES = {
    "socket", "ssl", "http", "urllib", "subprocess", "sqlite3",
    "random", "secrets", "time", "datetime", "tkinter", "ctypes",
}
IMPURE_TS_GLOBALS = {
    "Date", "fetch", "XMLHttpRequest", "WebSocket", "EventSource",
    "setTimeout", "setInterval", "setImmediate", "crypto", "window", "navigator",
}
IMPURE_C_HEADERS_RE = re.compile(
    r'^\s*#\s*include\s*[<"](?:stm32|nrf|esp_|freertos/|zephyr/drivers/|driver/|hal_)',
    re.M,
)
TEST_FILE_RE = re.compile(
    r"(?:^|/)(?:test_[^/]+\.(?:py|c|cc|cpp)|[^/]+_test\.(?:py|c|cc|cpp|go|rs)|[^/]+\.(?:test|spec)\.[jt]sx?|smoke\.py)$"
)
HELPER_DIR_PARTS = {"helpers", "fixtures", "traces", "stub", "lvgl_stub", "setups", "node_modules", "dist", "build", "out"}
PRODUCT_CODE_EXTS = {".py", ".ts", ".tsx", ".js", ".mjs", ".c", ".cc", ".cpp", ".rs", ".go"}
TOOLING_ROOTS = ("scripts/", "tools/", "ci/", "tests/", "test/", "plugin/")

PY_ASSERT_CALLS = {
    "assertEqual", "assertNotEqual", "assertTrue", "assertFalse", "assertIs",
    "assertIsNone", "assertIsNotNone", "assertIn", "assertNotIn", "assertRaises",
    "assertAlmostEqual", "assertGreater", "assertLess", "fail",
}
C_ASSERT_RE = re.compile(
    r"\b(?:assert|TEST_ASSERT\w*|ASSERT_\w+|EXPECT_\w+|CHECK\w*|FAIL\w*|exit\s*\(\s*[1-9])\b"
)
TS_ASSERT_RE = re.compile(r"\b(?:expect|assert)\s*(?:\.\w+)?\s*\(")
STAMP_NAME_RE = re.compile(
    r"^(?:[A-Z0-9_]+_)?(?:LAYOUT_VERSION|SCHEMA_VERSION|HEADER_MAGIC|FOOTER_MAGIC|PROTOCOL_VERSION)$"
)


def _strip_c_comments(code: str) -> str:
    return re.sub(r"//.*|/\*[\s\S]*?\*/", lambda m: "\n" * m.group(0).count("\n"), code)


def _iter_c_functions(code: str):
    clean = _strip_c_comments(code)
    sig_re = re.compile(r"(?:^|\n)[^\n;{}]*?\b([A-Za-z_]\w*)\s*\([^;{}]*\)\s*\{")
    pos = 0
    while m := sig_re.search(clean, pos):
        name = m.group(1)
        if name in {"if", "for", "while", "switch"}:
            pos = m.end()
            continue
        brace_start = m.end() - 1
        depth, idx = 1, m.end()
        while idx < len(clean) and depth > 0:
            if clean[idx] == "{":
                depth += 1
            elif clean[idx] == "}":
                depth -= 1
            idx += 1
        line = clean.count("\n", 0, m.start()) + 1
        yield name, line, clean[brace_start + 1 : idx - 1]
        pos = idx


def run_code_and_test_lint(root: Path, systems_doc: dict[str, Any]) -> list[str]:
    """Run C1, C2, T1, T2, and T3 checks across the repository."""
    errors: list[str] = []
    flat = flatten_systems(systems_doc)
    files = iter_repo_files(root)

    # 0. System schema sanity: every system must declare page, code, tests
    for sname, cfg in flat.items():
        for key in ("page", "code", "tests"):
            if key not in cfg or (key in {"code", "tests"} and not cfg[key]):
                errors.append(f"systems.json: system '{sname}' has empty or missing '{key}'")

    # C2: Every product source file belongs to a system
    all_claimed_code: list[str] = []
    all_claimed_tests: list[str] = []
    for cfg in flat.values():
        all_claimed_code.extend(cfg.get("code", []))
        all_claimed_tests.extend(cfg.get("tests", []))

    if flat:
        for path, rel in files:
            if path.suffix not in PRODUCT_CODE_EXTS:
                continue
            if TEST_FILE_RE.search(rel) or rel.startswith(TOOLING_ROOTS):
                continue
            if not matches_any(rel, all_claimed_code) and not matches_any(rel, all_claimed_tests):
                errors.append(f"{rel} C2: product source file claimed by no system in .cjig/systems.json")

    # C1: Cross-system private imports, "pure": true boundaries, and declarative forbid_imports
    for sys_name, cfg in flat.items():
        is_pure = bool(cfg.get("pure", False))
        code_globs = cfg.get("code", [])
        forbid_patterns = cfg.get("forbid_imports", [])
        for path, rel in files:
            if not matches_any(rel, code_globs) or TEST_FILE_RE.search(rel):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")

            for fpat in forbid_patterns:
                for m in re.finditer(fpat, text):
                    ln = text.count("\n", 0, m.start()) + 1
                    errors.append(f"{rel}:{ln} C1 ({sys_name}): matches forbidden pattern '{fpat}'")

            for m in re.finditer(r"(?:from|import)\s+([A-Za-z0-9_./\"'@-]+)", text):
                spec = m.group(1).strip("\"'")
                parts = [p for p in re.split(r"[./]", spec) if p]
                if any(p.startswith("_") and p not in {"__init__", "__future__"} for p in parts):
                    cand = "/".join(parts) + ".py"
                    sibling_fp = path.parent / cand
                    same_sys_sibling = (
                        sibling_fp.is_file()
                        and matches_any(sibling_fp.relative_to(root).as_posix(), code_globs)
                    )
                    if not spec.startswith(".") and not matches_any(cand, code_globs) and not same_sys_sibling:
                        ln = text.count("\n", 0, m.start()) + 1
                        errors.append(f"{rel}:{ln} C1: imports private module '{spec}' across system boundary")

            if not is_pure:
                continue

            if path.suffix == ".py":
                try:
                    tree = ast.parse(text, filename=rel)
                except SyntaxError:
                    continue
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            if alias.name.split(".")[0] in IMPURE_PY_MODULES:
                                errors.append(f"{rel}:{node.lineno} C1 (pure:{sys_name}): imports '{alias.name}'")
                    elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                        if node.module.split(".")[0] in IMPURE_PY_MODULES:
                            errors.append(f"{rel}:{node.lineno} C1 (pure:{sys_name}): imports from '{node.module}'")
            elif path.suffix in {".ts", ".tsx", ".js", ".mjs"}:
                stripped = re.sub(r"//.*|/\*[\s\S]*?\*/", "", text)
                for g in IMPURE_TS_GLOBALS:
                    for m in re.finditer(rf"(?<![.\w]){re.escape(g)}\b", stripped):
                        ln = stripped.count("\n", 0, m.start()) + 1
                        errors.append(f"{rel}:{ln} C1 (pure:{sys_name}): uses impure global '{g}'")
                for m in re.finditer(r"\bMath\.random\b", stripped):
                    ln = stripped.count("\n", 0, m.start()) + 1
                    errors.append(f"{rel}:{ln} C1 (pure:{sys_name}): uses Math.random")
            elif path.suffix in {".c", ".h", ".cc", ".cpp", ".hpp"}:
                for m in IMPURE_C_HEADERS_RE.finditer(text):
                    ln = text.count("\n", 0, m.start()) + 1
                    errors.append(f"{rel}:{ln} C1 (pure:{sys_name}): includes hardware/RTOS header in pure module")

    # T1 & T2: Non-vacuous tests + no orphan tests
    source_files_for_t3: list[Path] = []
    for path, rel in files:
        if not TEST_FILE_RE.search(rel):
            if path.suffix in {".py", ".h", ".ts"}:
                source_files_for_t3.append(path)
            continue
        if set(path.relative_to(root).parts) & HELPER_DIR_PARTS:
            continue

        if flat and rel.startswith(("tests/", "test/")) and not matches_any(rel, all_claimed_tests):
            errors.append(f"{rel} T2: test file claimed by no system in .cjig/systems.json")

        text = path.read_text(encoding="utf-8", errors="ignore")
        if path.suffix in {".c", ".cc", ".cpp"}:
            for m in re.finditer(r'^\s*#\s*include\s+"([^"]+\.c)"', text, re.M):
                ln = text.count("\n", 0, m.start()) + 1
                errors.append(f"{rel}:{ln} T1: test includes implementation file '{m.group(1)}' directly")
            all_funcs = list(_iter_c_functions(text))
            helpers_with_assert = {n for n, _, b in all_funcs if C_ASSERT_RE.search(b)}
            for name, line, body in all_funcs:
                is_test = name.startswith("test_") or name in {"TEST", "TEST_F"}
                has_printf_fail = bool(re.search(r'printf\s*\(\s*"[^"]*(?:fail|bad|incorrect|error)', body, re.I))
                calls_helper = any(re.search(rf"\b{re.escape(h)}\s*\(", body) for h in helpers_with_assert if h != name)
                if (is_test or has_printf_fail) and not C_ASSERT_RE.search(body) and not calls_helper:
                    if is_test and any(re.search(rf"\b{re.escape(o)}\s*\(", body) for o, _, _ in all_funcs if o != name) and not has_printf_fail:
                        continue
                    errors.append(f"{rel}:{line} T1: '{name}' has no failure-propagating assertion")
        elif path.suffix == ".py":
            try:
                tree = ast.parse(text, filename=rel)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                    has_assert = any(
                        isinstance(sub, ast.Assert)
                        or (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr in PY_ASSERT_CALLS)
                        or (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id.startswith(("assert", "check_")))
                        for sub in ast.walk(node)
                    )
                    if not has_assert:
                        errors.append(f"{rel}:{node.lineno} T1: '{node.name}' executes no assertion")
        elif path.suffix in {".ts", ".tsx", ".js", ".mjs"}:
            if not TS_ASSERT_RE.search(text):
                errors.append(f"{rel}:1 T1: test file contains no expect(...) or assert(...) calls")

    # T3: Hardcoded structural stamps in tests
    stamps: dict[str, tuple[str, str]] = {}
    for src in source_files_for_t3:
        srel = src.relative_to(root).as_posix()
        stxt = src.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(
            r"^\s*(?:#define\s+([A-Z0-9_]+)\s+(0x[0-9A-Fa-f]+U?|\d{2,})|(?:export\s+const\s+)?([A-Z0-9_]+)\s*=\s*(0x[0-9A-Fa-f]+|\d{2,}))",
            stxt,
            re.M,
        ):
            cname = m.group(1) or m.group(3)
            val = (m.group(2) or m.group(4)).rstrip("Uu")
            if STAMP_NAME_RE.match(cname):
                stamps[val] = (cname, srel)

    if stamps:
        for path, rel in files:
            if not TEST_FILE_RE.search(rel):
                continue
            for lineno, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if line.lstrip().startswith(("#", "//")):
                    continue
                for val, (cname, srel) in stamps.items():
                    if re.search(rf"(?<![\w.]){re.escape(val)}(?![\w.])", line) and cname not in line:
                        errors.append(f"{rel}:{lineno} T3: hard-codes '{val}' matching {cname} ({srel}); import the constant")

    return errors


ASSERT_LINE_RE = re.compile(r"\b(?:assert\w*|expect|TEST_ASSERT\w*|ASSERT_\w+|EXPECT_\w+)\b")
SKIP_LINE_RE = re.compile(r"\b(?:it\.skip|describe\.skip|test\.skip|pytest\.mark\.skip|unittest\.skip|TEST_IGNORE)\b")


def detect_t4_assertion_shrink(root: Path, base_ref: str) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(root), "diff", "--unified=0", f"{base_ref}..HEAD"],
        capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        return []
    flags: list[str] = []
    cur_file: str | None = None
    removed_asserts = added_asserts = added_skips = 0

    def flush() -> None:
        if cur_file and TEST_FILE_RE.search(cur_file):
            if removed_asserts > added_asserts or added_skips > 0:
                flags.append(
                    f"- [ ] {cur_file} (T4: -{removed_asserts}/+{added_asserts} assertions, +{added_skips} skips): ___"
                )

    for line in proc.stdout.splitlines():
        if line.startswith("+++ b/"):
            flush()
            cur_file = line[6:]
            removed_asserts = added_asserts = added_skips = 0
        elif line.startswith("-") and not line.startswith("---"):
            if ASSERT_LINE_RE.search(line):
                removed_asserts += 1
        elif line.startswith("+") and not line.startswith("+++"):
            if ASSERT_LINE_RE.search(line):
                added_asserts += 1
            if SKIP_LINE_RE.search(line):
                added_skips += 1
    flush()
    return flags


def _parse_jsonc_lenient(raw: str) -> dict[str, Any] | None:
    stripped = re.sub(r"//[^\n]*|/\*[\s\S]*?\*/", "", raw)
    stripped = re.sub(r",\s*([}\]])", r"\1", stripped)
    try:
        val = json.loads(stripped)
        return val if isinstance(val, dict) else None
    except json.JSONDecodeError:
        return None


def check_worktree_globber_hazards(root: Path, config: dict[str, Any] | None = None) -> list[str]:
    """Warn if tsconfig/vitest/jest/eslint configs may traverse .cjig/worktrees/<job>/."""
    wt_root = worktrees_root(root, config)
    try:
        wt_rel = wt_root.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return []
    wt_top_dir = wt_rel.split("/", 1)[0]

    warnings: list[str] = []
    wt_resolved = wt_root.resolve()
    for path, rel in iter_repo_files(root):
        if not wt_resolved.is_relative_to(path.parent.resolve()):
            continue
        name = path.name
        if re.match(r"^tsconfig(?:\.[^/]+)?\.json$", name):
            doc = _parse_jsonc_lenient(path.read_text(encoding="utf-8", errors="ignore"))
            if doc is None:
                continue
            if isinstance(doc.get("files"), list) and "include" not in doc:
                continue
            excludes = [str(x) for x in doc.get("exclude", []) if isinstance(x, str)]
            has_exclude = any(
                ex.rstrip("/") in {wt_top_dir, wt_rel, f"**/{wt_top_dir}"}
                or ex in {f"{wt_top_dir}/**", f"{wt_rel}/**", f"**/{wt_top_dir}/**"}
                for ex in excludes
            )
            if not has_exclude:
                warnings.append(
                    f"warning: '{rel}' lacks '{wt_top_dir}' in \"exclude\" (open worktrees in {wt_rel}/ may be traversed by tsc)"
                )
        elif re.match(r"^(?:vitest|jest|eslint)\.config\.[A-Za-z0-9]+$", name):
            txt = path.read_text(encoding="utf-8", errors="ignore")
            if wt_top_dir not in txt and wt_rel not in txt:
                warnings.append(
                    f"warning: '{rel}' lacks '{wt_top_dir}' ignore pattern (open worktrees in {wt_rel}/ may be traversed)"
                )
    return warnings

# ===== MODULE: workflow.py =====
"""Workflow commands, content-addressed review/check ledger, queue, and CLI for carbon-jig."""



HOOK_SCRIPT = """#!/usr/bin/env bash
# Installed by carbon-jig (cjig). Runs trunk's copy of .cjig/cjig.py so no branch can weaken the rules.
set -u
top=$(git rev-parse --show-toplevel 2>/dev/null) || exit 0
common=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || exit 0
main_top=$(git worktree list --porcelain 2>/dev/null | sed -n 's/^worktree //p;q')
[ -n "$main_top" ] || main_top=$(dirname "$common")
trunk="main"
if [ -f "$main_top/.cjig/config.json" ]; then
  trunk=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("trunk","main"))' "$main_top/.cjig/config.json" 2>/dev/null || echo main)
fi
tmp=$(mktemp "${TMPDIR:-/tmp}/cjig-hook.XXXXXX.py")
trap 'rm -f "$tmp"' EXIT
if git -C "$main_top" show "$trunk:.cjig/cjig.py" >"$tmp" 2>/dev/null; then
  python3 "$tmp" _hook "$(basename "$0")" "$@"
  exit $?
elif [ -f "$top/.cjig/cjig.py" ]; then
  python3 "$top/.cjig/cjig.py" _hook "$(basename "$0")" "$@"
  exit $?
fi
exit 0
"""


def install_git_hooks(main_top: Path, common: Path, top: Path | None = None) -> None:
    for check_repo in ([main_top, top] if top is not None and top.resolve() != main_top.resolve() else [main_top]):
        hazard, detail = inspect_enabled_tracking_hazard(check_repo)
        if hazard:
            raise CjigError(
                f"refusing to enable checkout: {detail} "
                "(remove it from the index with 'git rm --cached .cjig/state/enabled')"
            )
    cfg_disk = main_top / ".cjig" / "config.json"
    cfg: dict[str, Any] | None = None
    if cfg_disk.is_file():
        try:
            parsed_cfg = json.loads(cfg_disk.read_text(encoding="utf-8"))
            if isinstance(parsed_cfg, dict):
                cfg = parsed_cfg
        except json.JSONDecodeError:
            pass
    ensure_runtime_gitignores(main_top, cfg)
    migrate_legacy_git_cjig_state(main_top, common)

    hooks_dir = common / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    for name in ("pre-commit", "post-checkout", "post-merge"):
        hp = hooks_dir / name
        hp.write_text(HOOK_SCRIPT, encoding="utf-8")
        hp.chmod(hp.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    sdir = state_dir(main_top, create=True)
    for existing_name in list(os.listdir(sdir)):
        if existing_name.lower() == "enabled" and existing_name != "enabled":
            (sdir / existing_name).unlink(missing_ok=True)
    enabled_fp = sdir / "enabled"
    if not enabled_fp.is_file() or "enabled" not in os.listdir(sdir):
        atomic_write_text(enabled_fp, dt.datetime.now(dt.timezone.utc).isoformat() + "\n")


def cmd_hook(args: argparse.Namespace) -> int:
    top, main_top, common = find_git_roots()
    event = args.event
    if event == "pre-commit":
        errs = check_commit_rules(top, main_top)
        if errs:
            for e in errs:
                print(f"cjig: {e}", file=sys.stderr)
            return 2
        return 0
    if event in {"post-checkout", "post-merge"}:
        setup = top / ".cjig" / "scripts" / "setup.sh"
        if setup.is_file() and is_checkout_enabled(main_top, common, top):
            subprocess.run(["bash", str(setup)], cwd=str(top), check=False)
        return 0
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    top, main_top, common = find_git_roots()
    cjig_dir = top / ".cjig"
    plugin_root = Path(os.environ.get("CARBON_JIG_TEMPLATE_DIR", "")).resolve() if os.environ.get("CARBON_JIG_TEMPLATE_DIR") else None
    if not plugin_root or not plugin_root.is_dir():
        cand = Path.home() / ".gemini" / "config" / "plugins" / "carbon-jig" / "templates"
        if cand.is_dir():
            plugin_root = cand

    trunk = current_branch(top) or "main"
    cjig_dir.mkdir(parents=True, exist_ok=True)
    if plugin_root and (plugin_root / "cjig").is_dir():
        for src in (plugin_root / "cjig").rglob("*"):
            rel = src.relative_to(plugin_root / "cjig")
            dst = cjig_dir / rel
            if src.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
            elif not dst.exists() or args.force:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        agents_tpl = plugin_root / "AGENTS.md"
        if agents_tpl.is_file() and not (top / "AGENTS.md").exists():
            shutil.copy2(agents_tpl, top / "AGENTS.md")
    else:
        self_file = Path(__file__).resolve()
        if self_file.name == "cjig.py" and self_file != (cjig_dir / "cjig.py").resolve():
            shutil.copy2(self_file, cjig_dir / "cjig.py")

    cfg_path = cjig_dir / "config.json"
    if not cfg_path.exists():
        write_json(cfg_path, {
            "name": top.name,
            "trunk": trunk,
            "risk": args.risk,
            "archetype": args.archetype,
            "common": [],
            "append_files": [],
            "reserve": {},
            "derived_files": [],
            "reference_files": "",
            "version": CJIG_LAYOUT_VERSION,
        })
    sys_path = cjig_dir / "systems.json"
    if not sys_path.exists():
        write_json(sys_path, {"systems": {}, "boards": [], "deep_subsystems": {}, "not_docs": []})
    jobs_path = cjig_dir / "jobs.json"
    if not jobs_path.exists():
        write_json(jobs_path, {})
    rm_path = cjig_dir / "roadmap.json"
    if not rm_path.exists():
        write_json(rm_path, {"products": [], "phases": [], "no_phase": []})
    for sub in ("specs", "staging", "worktrees", "state", "setups", "decisions", "ideas", "workarounds", "deferred", "handoffs"):
        (cjig_dir / sub).mkdir(parents=True, exist_ok=True)
    (cjig_dir / "staging" / ".gitignore").write_text(SCOPED_GITIGNORE, encoding="utf-8")
    init_cfg: dict[str, Any] | None = None
    if cfg_path.is_file():
        try:
            parsed_init_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(parsed_init_cfg, dict):
                init_cfg = parsed_init_cfg
        except json.JSONDecodeError:
            pass
    ensure_runtime_gitignores(top, init_cfg)

    cl = top / "CHANGELOG.md"
    if not cl.exists():
        cl.write_text(
            "# Changelog\n\nVersions follow MILESTONE.FEATURE.PATCH.\n\n## Unreleased\n",
            encoding="utf-8",
        )
    if not args.no_hooks:
        install_git_hooks(main_top, common, top)
    print(f"cjig: initialized {top.name} (trunk={trunk}, risk={args.risk}, archetype={args.archetype})")
    return 0


def cmd_install_hooks(_args: argparse.Namespace) -> int:
    top, main_top, common = find_git_roots()
    install_git_hooks(main_top, common, top)
    print(f"cjig: installed git hooks and enabled checkout at {main_top}")
    return 0


def cmd_rules(_args: argparse.Namespace) -> int:
    top, main_top, _ = find_git_roots()
    errs = check_commit_rules(top, main_top)
    for e in errs:
        print(f"cjig: {e}", file=sys.stderr)
    return 2 if errs else 0


def cmd_lint(_args: argparse.Namespace) -> int:
    top, main_top, _ = find_git_roots()
    _, _, systems_doc, _ = load_board(main_top)
    local_sys = top / ".cjig" / "systems.json"
    if local_sys.is_file():
        try:
            systems_doc = json.loads(local_sys.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            die(f".cjig/systems.json invalid JSON: {e}")
    errs = run_code_and_test_lint(top, systems_doc)
    for e in errs:
        print(f"cjig: {e}", file=sys.stderr)
    return 2 if errs else 0


def cmd_survey(_args: argparse.Namespace) -> int:
    top, main_top, _ = find_git_roots()
    trunk, config, systems_doc, jobs = load_board(main_top)
    local_sys = top / ".cjig" / "systems.json"
    if local_sys.is_file():
        systems_doc = json.loads(local_sys.read_text(encoding="utf-8"))
    flat = flatten_systems(systems_doc)
    lint_issues = run_code_and_test_lint(top, systems_doc)
    globber_warnings = check_worktree_globber_hazards(top, config)

    board_files = [
        rel
        for p, rel in iter_repo_files(top)
        if p.name.startswith("sdkconfig") or p.name in {"platformio.ini", "idf_component.yml", "west.yml"} or p.suffix in {".ino", ".overlay"}
    ]
    boards = set(systems_doc.get("boards", []))
    board_code_globs: list[str] = []
    for cfg in flat.values():
        if cfg.get("page") in boards:
            board_code_globs.extend(cfg.get("code", []))
    uncovered_boards = [bf for bf in board_files if not matches_any(bf, board_code_globs)]

    agents_lines = len((top / "AGENTS.md").read_text(encoding="utf-8").splitlines()) if (top / "AGENTS.md").is_file() else 0

    print(f"Repository: {config.get('name', top.name)} (trunk={trunk}, risk={config.get('risk', 'R0')})")
    print(f"Systems: {len(flat)} | Open jobs: {len(jobs)} | AGENTS.md: {agents_lines} lines")
    if agents_lines > 60:
        print(f"  warning: AGENTS.md is {agents_lines} lines (target <= 45 lines; move overflow to .cjig/process.md)")
    for gw in globber_warnings:
        print(f"  {gw}")
    for bf in uncovered_boards:
        print(f"  board-unmapped: '{bf}' covered by no registered board page in systems.json")
    for issue in lint_issues:
        print(f"  {issue}")
    if not lint_issues and not uncovered_boards and not globber_warnings:
        print("Survey clean.")
    return 0


def cmd_systems(args: argparse.Namespace) -> int:
    top, main_top, _ = find_git_roots()
    _, _, systems_doc, _ = load_board(main_top)
    local_sys = top / ".cjig" / "systems.json"
    if local_sys.is_file():
        systems_doc = json.loads(local_sys.read_text(encoding="utf-8"))
    flat = flatten_systems(systems_doc)
    if not args.query:
        for name, cfg in flat.items():
            pure_tag = " [pure]" if cfg.get("pure") else ""
            deps = f" -> depends: {', '.join(cfg['depends'])}" if cfg.get("depends") else ""
            print(f"{name}{pure_tag}: page={cfg.get('page')} | tests={len(cfg.get('tests', []))}{deps}")
        return 0
    q = args.query
    if q in flat:
        print(json.dumps({q: flat[q]}, indent=2))
        return 0
    claiming = {n: c for n, c in flat.items() if matches_any(q, c.get("code", [])) or matches_any(q, c.get("tests", [])) or c.get("page") == q}
    if claiming:
        print(json.dumps(claiming, indent=2))
        return 0
    die(f"no system claims '{q}'")
    return 2


def cmd_reading_list(args: argparse.Namespace) -> int:
    top, main_top, _ = find_git_roots()
    _, _, systems_doc, _ = load_board(main_top)
    local_sys = top / ".cjig" / "systems.json"
    if local_sys.is_file():
        systems_doc = json.loads(local_sys.read_text(encoding="utf-8"))
    flat = flatten_systems(systems_doc)
    sys_names, tests = touched_systems_for_paths(args.files, systems_doc)
    pages: list[str] = []
    for s in sys_names:
        if "/" in s:
            parent = s.split("/", 1)[0]
            if parent in flat and flat[parent].get("page") not in pages:
                pages.append(flat[parent]["page"])
        pg = flat[s].get("page")
        if pg and pg not in pages:
            pages.append(pg)
    print("Systems:", ", ".join(sys_names) if sys_names else "(none)")
    print("Read pages:", ", ".join(pages) if pages else "(none)")
    print("Touched tests:", ", ".join(tests) if tests else "(none)")
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    top, main_top, common = find_git_roots()
    if top.resolve() != main_top.resolve():
        die("run 'cjig open' from the trunk checkout")
    trunk, config, _, jobs = load_board(main_top)
    if current_branch(main_top) != trunk:
        die(f"trunk checkout must be on '{trunk}' to open a job")
    name = args.name.strip()
    if name in jobs:
        die(f"job '{name}' is already open")
    validate_job_name_for_open(name, jobs)

    spec_fp = main_top / args.spec
    if not spec_fp.is_file():
        die(f"spec not found: {args.spec}")

    # R8: enforce upstream dependencies across open jobs, unopened waiting specs, staged entries, and roadmap
    unsat = unsatisfied_dependencies(main_top, jobs, args.spec, args.after)
    if unsat:
        die(f"R8: cannot open '{name}': {'; '.join(unsat)}")

    # Check owns collisions against all live open jobs and their branch diffs
    for oname, ocfg in jobs.items():
        obranch = ocfg.get("branch", oname)
        diff_p = run_git(main_top, "diff", "--name-only", f"{trunk}...{obranch}")
        live_touched = [ln.strip() for ln in diff_p.stdout.splitlines() if ln.strip()]
        for g in args.owns:
            if g in ocfg.get("owns", []) or any(matches_any(lt, [g]) for lt in live_touched):
                die(f"cannot own '{g}': already owned or modified by open job '{oname}' (use --shares instead)")

    # Allocate scarce numbers if requested
    reserved: dict[str, list[int]] = {}
    res_cfg = config.get("reserve", {})
    for cname in args.reserve:
        if cname not in res_cfg:
            die(f"unknown reserve counter '{cname}' in .cjig/config.json")
        pat = re.compile(res_cfg[cname]["pattern"], re.M)
        fglobs = res_cfg[cname]["files"]
        highest = 0
        for p, rel in iter_repo_files(main_top):
            if matches_any(rel, fglobs):
                for m in pat.finditer(p.read_text(encoding="utf-8", errors="ignore")):
                    highest = max(highest, int(m.group(1)))
        for ocfg in jobs.values():
            for held_n in ocfg.get("reserved", {}).get(cname, []):
                highest = max(highest, int(held_n))
        reserved.setdefault(cname, []).append(highest + 1)

    custom_wt_record: str | None = None
    if args.worktree:
        raw_wt = Path(args.worktree).expanduser()
        wt_path = raw_wt.resolve() if raw_wt.is_absolute() else (main_top / raw_wt).resolve()
        wt_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            custom_wt_record = wt_path.relative_to(main_top.resolve()).as_posix()
        except ValueError:
            custom_wt_record = str(wt_path)
    else:
        wt_root = worktrees_root(main_top, config)
        ensure_worktrees_gitignore(wt_root, main_top, tracked_init=False)
        wt_path = wt_root / file_safe_job_name(name)

    branch_exists = run_git(main_top, "rev-parse", "--verify", name).returncode == 0
    wt_args = ["worktree", "add", str(wt_path), name] if branch_exists else ["worktree", "add", "-b", name, str(wt_path), trunk]
    run_git(main_top, *wt_args, check=True)

    setup = wt_path / ".cjig" / "scripts" / "setup.sh"
    if setup.is_file() and is_checkout_enabled(main_top, common):
        subprocess.run(["bash", str(setup)], cwd=str(wt_path), check=False)

    jobs_disk = main_top / ".cjig" / "jobs.json"
    cur_jobs = json.loads(jobs_disk.read_text(encoding="utf-8")) if jobs_disk.is_file() else {}
    job_rec: dict[str, Any] = {
        "spec": args.spec,
        "state": "building",
        "owns": args.owns,
        "shares": args.shares,
        "after": args.after,
        "reserved": reserved,
    }
    if custom_wt_record:
        job_rec["worktree"] = custom_wt_record
    cur_jobs[name] = job_rec
    write_json(jobs_disk, cur_jobs)
    print(f"Opened job '{name}' at worktree: {wt_path}")
    print(f"  spec:   {args.spec}")
    print(f"  owns:   {args.owns}")
    if args.shares:
        print(f"  shares: {args.shares}")
    if reserved:
        print(f"  reserved: {reserved}")
    print(f"Commit .cjig/jobs.json on {trunk} so trunk hooks enforce ownership.")
    print(
        f"Next: generate worker brief (`cjig brief work {name}`) and dispatch a worker subagent "
        f'via invoke_subagent(TypeName="self", Role="cjig Worker: {name}", Prompt=<brief>).'
    )
    return 0


def cmd_share(args: argparse.Namespace) -> int:
    top, main_top, _ = find_git_roots()
    if top.resolve() != main_top.resolve():
        die("run 'cjig share' on trunk")
    jobs_disk = main_top / ".cjig" / "jobs.json"
    jobs = json.loads(jobs_disk.read_text(encoding="utf-8"))
    if args.job not in jobs:
        die(f"no open job '{args.job}'")
    for p in args.paths:
        for oname, ocfg in jobs.items():
            if oname != args.job and p in ocfg.get("owns", []):
                die(f"'{p}' is exclusively owned by open job '{oname}'")
        if p not in jobs[args.job]["shares"]:
            jobs[args.job]["shares"].append(p)
    write_json(jobs_disk, jobs)
    print(f"cjig: added {args.paths} to '{args.job}' shares (commit .cjig/jobs.json on trunk)")
    return 0


def cmd_catch_up(_args: argparse.Namespace) -> int:
    top, main_top, _ = find_git_roots()
    trunk, config, _, _ = load_board(main_top)
    if current_branch(top) == trunk:
        die("cjig catch-up merges trunk into a job branch; already on trunk")
    p = run_git(top, "merge", "--no-edit", trunk)
    if p.returncode == 0:
        print(f"cjig: caught up cleanly with {trunk}")
        return 0
    append_globs = list(config.get("append_files", [])) + ["CHANGELOG.md"]
    unmerged = run_git(top, "diff", "--name-only", "--diff-filter=U").stdout.splitlines()
    for rel in unmerged:
        if not matches_any(rel.strip(), append_globs):
            die(f"catch-up stopped with conflicts in: {', '.join(unmerged)} (resolve, test, and review-change)")
    die(f"catch-up has conflicts in {', '.join(unmerged)}; resolve by hand")
    return 2


def cmd_queue(args: argparse.Namespace) -> int:
    cmd = list(args.command)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    qdir = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state"))) / "cjig" / "queue"
    qdir.mkdir(parents=True, exist_ok=True)
    cfg_path = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "cjig" / "queue.json"
    qcfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
    cores = os.cpu_count() or 4
    budget = max(1, cores - int(qcfg.get("reserve", 0)))
    width = max(1, int(qcfg.get("width", 3)))
    per_slot_width = max(1, budget // width)

    if not cmd:
        print(f"cjig queue: cores={cores}, budget={budget}, slots={width}, min_cores_per_run={per_slot_width}")
        return 0

    slot_fds = [os.open(str(qdir / f"slot-{i}.lock"), os.O_CREAT | os.O_RDWR, 0o644) for i in range(width)]
    chosen_fd = None
    waited = False
    while chosen_fd is None:
        for fd in slot_fds:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                chosen_fd = fd
                break
            except BlockingIOError:
                continue
        if chosen_fd is None:
            if not waited:
                print("cjig queue: waiting for a free machine slot...", file=sys.stderr)
                waited = True
            time.sleep(0.25)

    try:
        active = 1
        for fd in slot_fds:
            if fd != chosen_fd:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except BlockingIOError:
                    active += 1
        alloc_cores = budget if active == 1 else per_slot_width
        env = os.environ.copy()
        env["CJIG_QUEUE_WIDTH"] = str(alloc_cores)
        proc = subprocess.run(cmd, env=env, check=False)
        return proc.returncode
    finally:
        for fd in slot_fds:
            try:
                os.close(fd)
            except OSError:
                pass


def _latest_review_for_job(main_top: Path, common: Path, job: str) -> list[dict[str, Any]]:
    return [r for r in read_state_jsonl(main_top, common, "reviews.jsonl") if r.get("job") == job]


def cmd_reviewed(args: argparse.Namespace) -> int:
    top, main_top, common = find_git_roots()
    trunk, _, systems_doc, _ = load_board(main_top)
    job = args.job or current_branch(top) or "trunk"
    recs = _latest_review_for_job(main_top, common, job)
    bug_specs = [
        p for p in (top / ".cjig" / "specs").glob("*.md")
        if re.search(rf"^Bug-for:\s*{re.escape(job)}\s*$", p.read_text(encoding="utf-8", errors="ignore"), re.M)
    ] if (top / ".cjig" / "specs").is_dir() else []
    code_strikes = sum(1 for r in recs if int(r.get("blocking", 0)) > 0)
    strike_cap = 3 + (4 * len(bug_specs))
    if code_strikes >= strike_cap:
        die(
            f"job '{job}' hit {code_strikes} code-blocking strikes; run /cjig-investigator and commit a spec with 'Bug-for: {job}' before recording another review"
        )

    hunk_hash = compute_code_hunk_hash(top, trunk, systems_doc)
    rec = {
        "ts": dt.datetime.now(dt.timezone.utc).isoformat(),
        "job": job,
        "commit": head_sha(top),
        "hunk_hash": hunk_hash,
        "blocking": args.blocking,
        "should_fix": args.should_fix,
        "optional": args.optional,
        "evidence": args.evidence,
        "ran": args.ran,
        "change": bool(args.change),
    }
    append_state_jsonl(main_top, "reviews.jsonl", rec)
    new_strikes = code_strikes + (1 if args.blocking > 0 else 0)
    print(
        f"cjig: recorded review for '{job}' at {rec['commit'][:8]} (hunk={hunk_hash}): "
        f"blocking={args.blocking}, should_fix={args.should_fix}, optional={args.optional}, "
        f"evidence={args.evidence} [code strikes: {new_strikes}/{strike_cap}]"
    )
    return 0


def cmd_ruled(args: argparse.Namespace) -> int:
    _, main_top, common = find_git_roots()
    recs = _latest_review_for_job(main_top, common, args.job)
    if not recs:
        die(f"no review recorded for '{args.job}'")
    last = dict(recs[-1])
    last["ts"] = dt.datetime.now(dt.timezone.utc).isoformat()
    last["evidence"] = 0
    last["evidence_cleared"] = args.words
    append_state_jsonl(main_top, "reviews.jsonl", last)
    print(f"cjig: owner ruling cleared evidence gaps on '{args.job}' (no re-review or re-check required)")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    top, main_top, common = find_git_roots()
    trunk, config, systems_doc, jobs = load_board(main_top)
    local_sys = top / ".cjig" / "systems.json"
    if local_sys.is_file():
        systems_doc = json.loads(local_sys.read_text(encoding="utf-8"))
    flat = flatten_systems(systems_doc)
    prior = read_state_jsonl(main_top, common, "checks.jsonl")
    passed_hashes = {(r.get("part"), r.get("input_hash")) for r in prior if r.get("passed")}

    if top.resolve() == main_top.resolve() and jobs:
        for gw in check_worktree_globber_hazards(top, config):
            print(f"cjig: {gw}", file=sys.stderr)

    if args.parts:
        target_systems = args.parts
    elif args.full:
        target_systems = sorted(flat.keys())
    else:
        diff_p = run_git(top, "diff", "--name-only", trunk)
        changed = [ln.strip() for ln in diff_p.stdout.splitlines() if ln.strip()]
        target_systems, _ = touched_systems_for_paths(changed, systems_doc)

    lint_errs = run_code_and_test_lint(top, systems_doc)
    if lint_errs:
        for e in lint_errs:
            print(f"cjig: {e}", file=sys.stderr)
        return 2

    check_sh = top / ".cjig" / "scripts" / "check.sh"
    if check_sh.is_file() and (is_enabled_file_tracked(top) or is_enabled_file_tracked(main_top)):
        die(
            "refusing to run .cjig/scripts/check.sh: '.cjig/state/enabled' is tracked in git "
            "(untrusted force-tracked opt-in marker)"
        )
    reused: list[str] = []
    to_run: list[tuple[str, str]] = []
    for sname in target_systems:
        if sname not in flat:
            continue
        ih = compute_system_input_hash(top, sname, systems_doc)
        if (sname, ih) in passed_hashes and not args.force:
            reused.append(sname)
        else:
            to_run.append((sname, ih))

    if reused:
        print(f"cjig check: reused cached pass for unchanged systems: {', '.join(reused)}")

    if not to_run and target_systems:
        print("cjig check: all owed system parts already verified on identical inputs.")
        return 0

    t0 = time.monotonic()
    rc = 0
    if check_sh.is_file():
        cmd = ["bash", str(check_sh)] + (["--full"] if args.full else [])
        proc = subprocess.run(cmd, cwd=str(top), check=False)
        rc = proc.returncode

    elapsed = round(time.monotonic() - t0, 2)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    sha = head_sha(top)
    for sname, ih in to_run:
        append_state_jsonl(main_top, "checks.jsonl", {
            "ts": now, "commit": sha, "part": sname, "input_hash": ih,
            "passed": rc == 0, "seconds": elapsed,
        })
    if args.full and not to_run:
        append_state_jsonl(main_top, "checks.jsonl", {
            "ts": now, "commit": sha, "part": "__full__", "input_hash": compute_code_hunk_hash(top, trunk, systems_doc),
            "passed": rc == 0, "seconds": elapsed,
        })
    return rc


def _preserve_spec_meta_on_handoff(spec_fp: Path, note_fp: Path) -> None:
    if not spec_fp.is_file() or not note_fp.is_file():
        return
    hdrs = extract_spec_headers(spec_fp.read_text(encoding="utf-8", errors="ignore"))
    ntxt = note_fp.read_text(encoding="utf-8")
    nlines = ntxt.splitlines()
    has_scope = any(ln.startswith("- **Scope:**") for ln in nlines)
    has_source = any(ln.startswith("- **Source:**") for ln in nlines)
    updated_lines: list[str] = []
    changed = False
    for ln in nlines:
        if hdrs["scope"] and ln.startswith("- **Scope:**"):
            want_ln = f"- **Scope:** {hdrs['scope']}"
            if ln != want_ln:
                changed = True
            updated_lines.append(want_ln)
        else:
            updated_lines.append(ln)
    extra: list[str] = []
    if hdrs["scope"] and not has_scope:
        extra.append(f"- **Scope:** {hdrs['scope']}")
    if hdrs["sources"] and not has_source:
        for src_ln in hdrs["sources"]:
            extra.append(f"- **Source:** {src_ln}")
    if not extra and not changed:
        return
    if extra:
        out: list[str] = []
        inserted = False
        for ln in updated_lines:
            out.append(ln)
            if not inserted and ln.startswith("- **Spec:**"):
                out.extend(extra)
                inserted = True
        if not inserted:
            out = [*extra, *updated_lines]
        updated_lines = out
    note_fp.write_text("\n".join(updated_lines).rstrip() + "\n", encoding="utf-8")


def cmd_handoff(args: argparse.Namespace) -> int:
    top, main_top, common = find_git_roots()
    trunk, _, systems_doc, jobs = load_board(main_top)
    dirty = run_git(top, "status", "--porcelain")
    non_note_dirty = [
        ln[3:] for ln in dirty.stdout.splitlines()
        if ln.strip() and not ln[3:].startswith((".cjig/handoffs/", ".cjig/deferred/"))
    ]
    if non_note_dirty:
        die(f"commit work before handoff; handoff files only the note and deferred list ({', '.join(non_note_dirty)})")

    job = current_branch(top) or "trunk"
    jcfg = jobs.get(job, {})
    spec_rel = args.spec or jcfg.get("spec", "")
    if not spec_rel:
        die("specify --spec <path> (no open job spec found for current branch)")

    hunk_hash = compute_code_hunk_hash(top, trunk, systems_doc)
    recs = _latest_review_for_job(main_top, common, job)
    empty_hash = compute_code_hunk_hash(main_top, trunk, systems_doc)
    if hunk_hash != empty_hash:
        matching = [r for r in recs if r.get("hunk_hash") == hunk_hash]
        if not matching:
            die(f"current code hunks ({hunk_hash}) have no recorded review; run fresh-context review first")
        latest = matching[-1]
        if int(latest.get("blocking", 0)) > 0:
            die(f"latest review has {latest['blocking']} blocking finding(s); fix first")
        if int(latest.get("evidence", 0)) > 0:
            die(f"latest review has {latest['evidence']} open evidence gap(s); supply evidence or run 'cjig ruled {job} ...'")

    mb = run_git(top, "merge-base", trunk, "HEAD").stdout.strip() or trunk
    changed_files = [ln.strip() for ln in run_git(top, "diff", "--name-only", mb, "HEAD").stdout.splitlines() if ln.strip()]
    flat = flatten_systems(systems_doc)
    covering_pages: list[str] = []
    for rel in changed_files:
        for cfg in flat.values():
            if matches_any(rel, cfg.get("code", [])):
                pg = cfg.get("page")
                if pg and pg not in covering_pages:
                    covering_pages.append(pg)
    t4_lines = detect_t4_assertion_shrink(top, mb)

    spec_meta = {"scope": "", "sources": []}
    spec_fp = top / spec_rel
    if not spec_fp.is_file() and (main_top / spec_rel).is_file():
        spec_fp = main_top / spec_rel
    if spec_fp.is_file():
        spec_meta = extract_spec_headers(spec_fp.read_text(encoding="utf-8", errors="ignore"))

    date_str = dt.date.today().isoformat()
    safe_job = file_safe_job_name(job)
    note_path = top / ".cjig" / "handoffs" / f"{safe_job}-{date_str}.md"
    fold_lines = [f"- [x] {pg}: verified current" for pg in covering_pages] or ["- (no system code pages touched)"]
    fold_lines.extend(t4_lines)

    meta_lines = [f"- **Spec:** {spec_rel}"]
    if spec_meta["scope"]:
        meta_lines.append(f"- **Scope:** {spec_meta['scope']}")
    for src_ln in spec_meta["sources"]:
        meta_lines.append(f"- **Source:** {src_ln}")
    meta_lines.extend([
        f"- **Commit:** {head_sha(top)}",
        f"- **Code-Hunk-Hash:** {hunk_hash}",
        f"- **Partial:** {'yes' if args.partial else 'no'}",
        "- **Deferred:** none",
    ])

    note_body = "\n".join([
        f"# Handoff: {job}",
        "",
        *meta_lines,
        "",
        "## Summary",
        "Built and verified spec deliverables.",
        "",
        "## Evidence",
        "Checks passed (`cjig check`).",
        "",
        "## Fold-in",
        *fold_lines,
        "",
    ])
    note_path.parent.mkdir(parents=True, exist_ok=True)
    note_path.write_text(note_body, encoding="utf-8")
    print(f"cjig: wrote handoff note {note_path.relative_to(top)} (Code-Hunk-Hash={hunk_hash})")
    print("Review/fill Summary, Evidence, and Fold-in lines, then commit the note alone.")
    return 0


def _newest_handoff_note(repo: Path, job: str) -> tuple[Path, dict[str, str]] | None:
    hdir = repo / ".cjig" / "handoffs"
    if not hdir.is_dir():
        return None
    safe = file_safe_job_name(job)
    notes = sorted(hdir.glob(f"{safe}-*.md"))
    if not notes:
        return None
    note = notes[-1]
    meta: dict[str, str] = {}
    for ln in note.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^-\s+\*\*([^*]+):\*\*\s*(.+)$", ln)
        if m:
            meta[m.group(1).strip()] = m.group(2).strip()
        if re.match(r"^-\s+\[\s\]\s+", ln):
            meta["__unanswered__"] = ln
    return note, meta


def cmd_gate(args: argparse.Namespace) -> int:
    _, main_top, common = find_git_roots()
    trunk, config, systems_doc, jobs = load_board(main_top)
    job = args.job
    if job not in jobs:
        die(f"no open job '{job}'")
    jcfg = jobs[job]
    unsat = unsatisfied_dependencies(main_top, jobs, str(jcfg.get("spec", "")), jcfg.get("after", []))
    if unsat:
        die(f"R8: job '{job}' waits on upstream work: {'; '.join(unsat)}")

    wt = job_worktree_path(main_top, common, job, jobs, config)
    target_repo = wt if wt.is_dir() else main_top
    found = _newest_handoff_note(target_repo, job)
    if not found:
        die(f"job '{job}' has no committed handoff note")
    note_fp, meta = found
    if "__unanswered__" in meta:
        die(f"handoff note {note_fp.name} has unanswered fold-in checkbox: {meta['__unanswered__']}")

    current_hash = compute_code_hunk_hash(target_repo, trunk, systems_doc)
    if meta.get("Code-Hunk-Hash") and meta["Code-Hunk-Hash"] != current_hash:
        die(f"job '{job}' code changed since handoff note ({meta['Code-Hunk-Hash']} != {current_hash}); hand off again")

    gate_dir = gate_worktree_path(main_top, config, job)
    if gate_dir.exists():
        run_git(main_top, "worktree", "remove", "--force", str(gate_dir))
    branch = jcfg.get("branch", job)
    run_git(main_top, "worktree", "add", "--detach", str(gate_dir), branch, check=True)
    try:
        m = run_git(gate_dir, "merge", "--no-edit", trunk)
        if m.returncode != 0:
            die(f"job '{job}' conflicts with '{trunk}'; run 'cjig catch-up' in {job} first")
        rc = subprocess.run([sys.executable, str(gate_dir / ".cjig" / "cjig.py"), "check"], cwd=str(gate_dir), check=False).returncode
        if rc != 0:
            die(f"gate check failed for '{job}'")
    finally:
        run_git(main_top, "worktree", "remove", "--force", str(gate_dir))

    jobs_disk = main_top / ".cjig" / "jobs.json"
    cur_jobs = json.loads(jobs_disk.read_text(encoding="utf-8"))
    cur_jobs[job]["state"] = "gated"
    cur_jobs[job]["gated_hunk_hash"] = current_hash
    write_json(jobs_disk, cur_jobs)
    print(f"cjig: job '{job}' passed gate (Code-Hunk-Hash={current_hash}); commit .cjig/jobs.json on {trunk}, then 'cjig merge {job}' on owner's word.")
    return 0


def _number_pending_records(repo: Path, folder_rel: str, prefix: str) -> list[str]:
    folder = repo / folder_rel
    if not folder.is_dir():
        return []
    existing_nums = [
        int(m.group(1))
        for p in folder.glob("*.md")
        if (m := re.match(r"^(\d+)-", p.name))
    ]
    nxt = max(existing_nums, default=0) + 1
    renamed: list[str] = []
    for pending in sorted(folder.glob("?-*.md")):
        slug = pending.name[2:]
        new_name = f"{nxt:04d}-{slug}" if prefix == "D-" else f"{nxt:02d}-{slug}"
        new_path = folder / new_name
        txt = pending.read_text(encoding="utf-8")
        txt = re.sub(r"^#\s*\?\.", f"# {nxt:04d}.", txt, count=1)
        new_path.write_text(txt, encoding="utf-8")
        pending.unlink()
        renamed.append(f"{folder_rel}/{new_name}")
        nxt += 1
    return renamed


def cmd_merge(args: argparse.Namespace) -> int:
    top, main_top, common = find_git_roots()
    if top.resolve() != main_top.resolve():
        die("run 'cjig merge' from the trunk checkout")
    trunk, config, systems_doc, jobs = load_board(main_top)
    job = args.job
    if job not in jobs:
        die(f"no open job '{job}'")
    jcfg = jobs[job]
    if jcfg.get("state") != "gated":
        die(f"job '{job}' is '{jcfg.get('state')}', not 'gated' (run: cjig gate {job})")

    wt = job_worktree_path(main_top, common, job, jobs, config)
    branch = jcfg.get("branch", job)
    tip_repo = wt if wt.is_dir() else main_top
    tip_hash = compute_code_hunk_hash(tip_repo, trunk, systems_doc) if wt.is_dir() else jcfg.get("gated_hunk_hash")
    if jcfg.get("gated_hunk_hash") and tip_hash != jcfg.get("gated_hunk_hash"):
        die(f"job '{job}' code changed since gate ({jcfg['gated_hunk_hash']} != {tip_hash}); re-run cjig gate {job}")

    retarget_roadmap_touches_on_rename(main_top, trunk, branch)
    run_git(main_top, "merge", "--no-commit", "--no-ff", branch, check=True)

    jobs_disk = main_top / ".cjig" / "jobs.json"
    cur_jobs = json.loads(jobs_disk.read_text(encoding="utf-8"))
    cur_jobs.pop(job, None)
    write_json(jobs_disk, cur_jobs)

    _number_pending_records(main_top, ".cjig/decisions", "D-")
    _number_pending_records(main_top, ".cjig/ideas", "idea-")
    _number_pending_records(main_top, ".cjig/workarounds", "W-")

    spec_rel = jcfg.get("spec", "")
    found_note = _newest_handoff_note(main_top, job)
    if spec_rel and (main_top / spec_rel).is_file():
        if found_note is not None:
            _preserve_spec_meta_on_handoff(main_top / spec_rel, found_note[0])
        if not found_note or found_note[1].get("Partial") != "yes":
            (main_top / spec_rel).unlink()

    setup = main_top / ".cjig" / "scripts" / "setup.sh"
    if setup.is_file() and is_checkout_enabled(main_top, common):
        subprocess.run(["bash", str(setup)], cwd=str(main_top), check=False)
    derive = main_top / ".cjig" / "scripts" / "derive.sh"
    if derive.is_file() and config.get("derived_files") and is_checkout_enabled(main_top, common):
        subprocess.run(["bash", str(derive)], cwd=str(main_top), check=True)

    run_git(main_top, "add", "-A", check=True)
    subj = f"{args.subject}: merge {job}" if args.subject else f"merge {job}"
    run_git(main_top, "commit", "--no-verify", "-m", subj, check=True)

    if wt.is_dir():
        st = run_git(wt, "status", "--porcelain")
        if st.stdout.strip():
            print(
                f"cjig: warning: worktree '{wt}' has uncommitted changes; kept worktree and branch '{branch}' intact."
            )
        else:
            ig = run_git(wt, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory")
            ignored_items = [ln.strip() for ln in ig.stdout.splitlines() if ln.strip()]
            run_git(main_top, "worktree", "remove", "--force", str(wt), check=False)
            run_git(main_top, "branch", "-d", branch, check=False)
            if ignored_items:
                preview = ", ".join(ignored_items[:5]) + ("..." if len(ignored_items) > 5 else "")
                print(f"cjig: removed {len(ignored_items)} gitignored path(s) alongside worktree ({preview})")
    print(f"cjig: merged '{job}' into '{trunk}'.")
    return 0


def cmd_status(_args: argparse.Namespace) -> int:
    _, main_top, common = find_git_roots()
    trunk, config, _, jobs = load_board(main_top)
    print(f"Board: {config.get('name', main_top.name)} | trunk={trunk} | risk={config.get('risk', 'R0')}")
    if not jobs:
        print("  No open jobs.")
    else:
        for jname, jcfg in jobs.items():
            recs = _latest_review_for_job(main_top, common, jname)
            strikes = sum(1 for r in recs if int(r.get("blocking", 0)) > 0)
            wt = job_worktree_path(main_top, common, jname, jobs, config)
            print(f"  - {jname}: state={jcfg.get('state')} | spec={jcfg.get('spec')} | strikes={strikes} | wt={wt}")

    inbound, stg_errs = collect_inbound_staged(main_top)
    triage = load_triage(main_top, common)
    if inbound or stg_errs:
        fb_count = sum(1 for it in inbound if it["kind"] == "feedback")
        concluded_count = sum(
            1 for it in inbound if triage.get(it["name"], {}).get("call") == "concluded"
        )
        fb_note = f" ({fb_count} feedback, {concluded_count} concluded)" if fb_count else ""
        print(f"  Staged: {len(inbound)} file(s){fb_note}")
        for err in stg_errs:
            print(f"  ! invalid staged file: {err}")
    return 0


def cmd_next(args: argparse.Namespace) -> int:
    top, main_top, common = find_git_roots()
    trunk, config, systems_doc, jobs = load_board(main_top)

    if not args.job and top.resolve() == main_top.resolve():
        inbound, _ = collect_inbound_staged(main_top)
        triage = load_triage(main_top, common)
        fb_untriaged = [
            it for it in inbound
            if it["kind"] == "feedback" and triage.get(it["name"], {}).get("call") != "concluded"
        ]
        fb_concluded = [
            it for it in inbound
            if it["kind"] == "feedback" and triage.get(it["name"], {}).get("call") == "concluded"
        ]
        if fb_untriaged:
            print(
                f"feedback triage: {len(fb_untriaged)} untriaged report(s) waiting -> "
                f"activate cjig-fix (`cjig staging`)"
            )
        for cit in fb_concluded:
            about = triage.get(cit["name"], {}).get("about", "")
            print(
                f"owner decision on '{cit['name']}': concluded ({about}) -> "
                f"`cjig staging drop {cit['name']}` or keep waiting"
            )

    targets = [args.job] if args.job else list(jobs.keys())
    if targets:
        for jname in targets:
            if jname not in jobs:
                die(f"no open job '{jname}'")
            jcfg = jobs[jname]
            if jcfg.get("state") == "gated":
                print(f"{jname}: next = merge (owner's word: cjig merge {jname})")
                continue
            wt = job_worktree_path(main_top, common, jname, jobs, config)
            repo = wt if wt.is_dir() else top
            hunk_hash = compute_code_hunk_hash(repo, trunk, systems_doc)
            recs = _latest_review_for_job(main_top, common, jname)
            strikes = sum(1 for r in recs if int(r.get("blocking", 0)) > 0)
            matching = [r for r in recs if r.get("hunk_hash") == hunk_hash]
            note = _newest_handoff_note(repo, jname)
            ahead_p = run_git(repo, "rev-list", "--count", f"{trunk}..HEAD")
            commits_ahead = int(ahead_p.stdout.strip() or "0") if ahead_p.returncode == 0 else 0
            wt_dirty = bool(run_git(repo, "status", "--porcelain").stdout.strip())
            if strikes >= 3:
                print(
                    f"{jname}: next = investigate (3 code strikes -> dispatch fresh investigator subagent "
                    f"via `cjig brief investigate {jname}`)"
                )
            elif commits_ahead == 0 and not recs:
                suffix = " — uncommitted edits in worktree" if wt_dirty else ""
                print(f"{jname}: next = work (dispatch worker subagent via `cjig brief work {jname}`{suffix})")
            elif not matching:
                step = "review-change" if recs else "review-work"
                print(
                    f"{jname}: next = {step} (dispatch fresh reviewer subagent via `cjig brief review {jname}`; "
                    f"hunk={hunk_hash})"
                )
            elif int(matching[-1].get("blocking", 0)) > 0:
                print(
                    f"{jname}: next = fix ({matching[-1]['blocking']} blocking finding(s) -> "
                    f"worker subagent via send_message or `cjig brief work {jname}`)"
                )
            elif int(matching[-1].get("evidence", 0)) > 0 and not matching[-1].get("evidence_cleared"):
                print(f"{jname}: next = supply evidence or owner ruling (cjig ruled {jname} '<words>'; 0 strikes)")
            elif not note or note[1].get("Code-Hunk-Hash") != hunk_hash:
                print(f"{jname}: next = handoff (worker subagent: cjig handoff --spec {jcfg.get('spec')})")
            else:
                print(f"{jname}: next = gate (hubnode: cjig gate {jname})")
        return 0

    rm_hints = roadmap_next_steps(main_top, jobs)
    inbound_all, _ = collect_inbound_staged(main_top)
    non_fb_staged = [
        it for it in inbound_all
        if it["kind"] != "feedback" and not is_staged_held_in_roadmap(main_top, it["name"])
    ]
    if rm_hints:
        for h in rm_hints:
            print(h)
        return 0
    if non_fb_staged:
        print(f"staged next: cjig staging resolve {non_fb_staged[0]['name']} ({len(non_fb_staged)} loose staged file(s))")
        return 0
    if not inbound_all:
        print("No open jobs. Draft a spec in .cjig/specs/<task>.md and run 'cjig open'.")
    return 0


def cmd_brief(args: argparse.Namespace) -> int:
    _, main_top, common = find_git_roots()
    trunk, config, _, jobs = load_board(main_top)
    job = args.job
    if job not in jobs:
        die(f"no open job '{job}'")
    jcfg = jobs[job]
    wt = job_worktree_path(main_top, common, job, jobs, config)
    if args.role == "review":
        print(
            f"Fresh-context adversarial reviewer subagent for job '{job}' in worktree {wt}.\n"
            f"You are a separate, fresh-context reviewer subagent (never the worker). "
            f"Read ONLY: git diff {trunk}...HEAD in {wt}, spec '{jcfg.get('spec')}', AGENTS.md, and .cjig/rules/.\n"
            f"Separate real code/spec defects (--blocking / --should-fix / --optional) from missing note/evidence items (--evidence, 0 strikes).\n"
            f"Rerun no check already shown passing for this commit, and report findings back to the hubnode."
        )
    elif args.role == "work":
        print(
            f"Worker subagent for job '{job}' in worktree {wt}.\n"
            f"Spec: {jcfg.get('spec')} | owns: {jcfg.get('owns')} | shares: {jcfg.get('shares')}\n"
            f"Operate exclusively inside {wt} and never modify files in the trunk checkout ({main_top}).\n"
            f"Read AGENTS.md and `cjig reading-list` for your touched files, run `cjig check` while building, "
            f"commit clean changes on branch '{job}', and report back to the hubnode for a separate fresh-context review "
            f"(never self-review; run `cjig handoff` only after review clears)."
        )
    else:
        print(
            f"Investigator subagent for job '{job}' in worktree {wt}.\n"
            f"Operate inside {wt} without touching trunk ({main_top}). "
            f"Ask why <=3 times, tag every given [seen] or [assumed], check one layer up for a working sibling path, "
            f"and write a spec carrying 'Bug-for: {job}'."
        )
    return 0


def _dispatch_repos(args: argparse.Namespace) -> int:
    rargs = list(args.repos_args)
    known = {"list", "add", "rename", "remove", "alias", "which"}
    if not rargs:
        args.repos_cmd = "list"
        args.arg1 = None
        args.arg2 = None
    elif rargs[0] in known:
        args.repos_cmd = rargs[0]
        args.arg1 = rargs[1] if len(rargs) > 1 else None
        args.arg2 = rargs[2] if len(rargs) > 2 else None
    else:
        die(f"unknown repos subcommand '{rargs[0]}'")
    return cmd_repos(args)


def _dispatch_staging(args: argparse.Namespace) -> int:
    sargs = list(args.staging_args)
    known = {"list", "check", "resolve", "drop", "conclude"}
    if args.conclude:
        args.staging_cmd = "conclude"
        args.files = sargs
    elif not sargs:
        args.staging_cmd = "list"
        args.files = []
    elif sargs[0] in known:
        args.staging_cmd = sargs[0]
        args.files = sargs[1:]
    else:
        die(f"unknown staging subcommand '{sargs[0]}'")
    return cmd_staging(
        args,
        on_spec_resolved=rewrite_held_staged_to_spec,
        is_staged_held=is_staged_held_in_roadmap,
    )


def _dispatch_roadmap(args: argparse.Namespace) -> int:
    rmargs = list(args.roadmap_args)
    args.roadmap_cmd = None
    args.holder = None
    args.entries = []
    args.scope = None
    args.target_phase = None
    if rmargs:
        cmd0 = rmargs[0]
        if cmd0 == "show":
            args.roadmap_cmd = "show"
        elif cmd0 == "hold":
            if len(rmargs) < 3:
                die("usage: cjig roadmap hold <holder> <entry>...")
            args.roadmap_cmd = "hold"
            args.holder = rmargs[1]
            args.entries = rmargs[2:]
        elif cmd0 == "unhold":
            if len(rmargs) < 2:
                die("usage: cjig roadmap unhold <entry>...")
            args.roadmap_cmd = "unhold"
            args.entries = rmargs[1:]
        elif cmd0 == "place":
            if len(rmargs) != 3:
                die("usage: cjig roadmap place <scope> <phase>")
            args.roadmap_cmd = "place"
            args.scope = rmargs[1]
            args.target_phase = rmargs[2]
        else:
            die(f"unknown roadmap subcommand '{cmd0}'")
    return cmd_roadmap(args)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cjig", description="carbon-jig: lightweight deterministic repo & multi-agent harness")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("init", help="initialize .cjig/ and git hooks")
    sp.add_argument("--risk", default="R0", choices=["R0", "R1", "R2"])
    sp.add_argument("--archetype", default="software", choices=["software", "web", "desktop", "firmware"])
    sp.add_argument("--no-hooks", action="store_true")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("install-hooks", help="install git hooks and enable checkout")
    sp.set_defaults(func=cmd_install_hooks)

    sp = sub.add_parser("rules", help="run pre-commit rules (R1-R8, D1-D4, F1, roadmap)")
    sp.set_defaults(func=cmd_rules)

    sp = sub.add_parser("lint", help="run mechanical code & test checks (C1-C2, T1-T3)")
    sp.set_defaults(func=cmd_lint)

    sp = sub.add_parser("survey", help="inventory repo against carbon-jig shape")
    sp.set_defaults(func=cmd_survey)

    sp = sub.add_parser("systems", help="query .cjig/systems.json")
    sp.add_argument("query", nargs="?")
    sp.set_defaults(func=cmd_systems)

    sp = sub.add_parser("reading-list", help="print systems, pages, and tests for files")
    sp.add_argument("files", nargs="+")
    sp.set_defaults(func=cmd_reading_list)

    sp = sub.add_parser("repos", help="manage shared ~/.config/jig/repos.json registry")
    sp.add_argument("repos_args", nargs="*")
    sp.add_argument("--remove", dest="remove_alias", action="store_true")
    sp.set_defaults(func=_dispatch_repos)

    sp = sub.add_parser("staging", help="inspect, validate, resolve, forward, or drop staged files")
    sp.add_argument("staging_args", nargs="*")
    sp.add_argument("--conclude", metavar="FILE")
    sp.add_argument("--about", default="")
    sp.add_argument("--reason", default="")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(func=_dispatch_staging)

    sp = sub.add_parser("feedback", help="file investigated tool feedback to carbon-jig or ~/.config/jig/feedback")
    sp.add_argument("--slug", required=True)
    sp.add_argument("--source", required=True)
    sp.add_argument("--body-file", required=True)
    sp.add_argument("--target", default="carbon-jig")
    sp.add_argument("--from", dest="from_repo", default="")
    sp.set_defaults(func=cmd_feedback)

    sp = sub.add_parser("roadmap", help="query, chart, hold, place, or edit .cjig/roadmap.json")
    sp.add_argument("roadmap_args", nargs="*")
    sp.add_argument("--json", dest="json_out", action="store_true")
    sp.add_argument("--id", dest="item_id")
    sp.add_argument("--phase")
    sp.add_argument("--type", dest="rtype")
    sp.add_argument("--state")
    sp.add_argument("--label")
    sp.add_argument("--draft", action="store_true")
    sp.add_argument("--edit", action="store_true")
    sp.add_argument("--file")
    sp.add_argument("--width", type=int, default=100)
    sp.add_argument("--after", nargs="*", default=[])
    sp.add_argument("--text", default="")
    sp.add_argument("--create-scope", action="store_true")
    sp.set_defaults(func=_dispatch_roadmap)

    sp = sub.add_parser("open", help="open a parallel job in its own worktree")
    sp.add_argument("name")
    sp.add_argument("--spec", required=True)
    sp.add_argument("--owns", nargs="*", default=[])
    sp.add_argument("--shares", nargs="*", default=[])
    sp.add_argument("--after", nargs="*", default=[])
    sp.add_argument("--reserve", nargs="*", default=[])
    sp.add_argument("--worktree")
    sp.set_defaults(func=cmd_open)

    sp = sub.add_parser("share", help="add shared paths to an open job")
    sp.add_argument("job")
    sp.add_argument("paths", nargs="+")
    sp.set_defaults(func=cmd_share)

    sp = sub.add_parser("catch-up", help="merge trunk into current job branch")
    sp.set_defaults(func=cmd_catch_up)

    sp = sub.add_parser("queue", help="run a check/test command in the machine slot queue")
    sp.add_argument("--full", action="store_true")
    sp.add_argument("--token", action="store_true")
    sp.add_argument("command", nargs=argparse.REMAINDER)
    sp.set_defaults(func=cmd_queue)

    sp = sub.add_parser("check", help="run input-hashed proportional or --full checks")
    sp.add_argument("--full", action="store_true")
    sp.add_argument("--force", action="store_true")
    sp.add_argument("--part", dest="parts", action="append")
    sp.set_defaults(func=cmd_check)

    sp = sub.add_parser("reviewed", help="record a fresh-context review against code hunk hash")
    sp.add_argument("--job")
    sp.add_argument("--blocking", type=int, required=True)
    sp.add_argument("--should-fix", type=int, default=0)
    sp.add_argument("--optional", type=int, default=0)
    sp.add_argument("--evidence", type=int, default=0)
    sp.add_argument("--ran", default="unknown")
    sp.add_argument("--change", action="store_true")
    sp.set_defaults(func=cmd_reviewed)

    sp = sub.add_parser("ruled", help="clear open evidence gaps on the owner's word")
    sp.add_argument("job")
    sp.add_argument("words")
    sp.set_defaults(func=cmd_ruled)

    sp = sub.add_parser("handoff", help="write handoff note bound to reviewed code hunk hash")
    sp.add_argument("--spec")
    sp.add_argument("--partial", action="store_true")
    sp.set_defaults(func=cmd_handoff)

    sp = sub.add_parser("gate", help="verify job handoff merged with trunk")
    sp.add_argument("job")
    sp.set_defaults(func=cmd_gate)

    sp = sub.add_parser("merge", help="merge a gated job on the owner's word")
    sp.add_argument("job")
    sp.add_argument("--subject")
    sp.set_defaults(func=cmd_merge)

    sp = sub.add_parser("status", help="show open jobs and board state")
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("next", help="show next step for open job(s) and roadmap")
    sp.add_argument("job", nargs="?")
    sp.set_defaults(func=cmd_next)

    sp = sub.add_parser("brief", help="print clean subagent/subnode brief")
    sp.add_argument("role", choices=["work", "review", "investigate"])
    sp.add_argument("job")
    sp.set_defaults(func=cmd_brief)

    sp = sub.add_parser("_hook")
    sp.add_argument("event")
    sp.add_argument("extra", nargs="*")
    sp.set_defaults(func=cmd_hook)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except CjigError as err:
        die(str(err))
        return 2

if __name__ == "__main__":
    sys.exit(main())
