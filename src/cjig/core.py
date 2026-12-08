"""Core git, path, worktree resolution, hashing, and board state utilities for carbon-jig (cjig)."""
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
