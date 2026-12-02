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
import subprocess
import sys
from pathlib import Path
from typing import Any
import ast
import argparse
import datetime as dt
import fcntl
import shutil
import stat
import time

# ===== MODULE: core.py =====
"""Core git, path, hashing, and board state utilities for carbon-jig (cjig)."""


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
        import json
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


def _iter_repo_files(root: Path) -> list[tuple[Path, str]]:
    out: list[tuple[Path, str]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(p.startswith(".") or p in {"node_modules", "__pycache__", "build", "dist", "out", "target"} for p in rel_parts):
            continue
        out.append((path, path.relative_to(root).as_posix()))
    return out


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
    files = _iter_repo_files(root)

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
                    if not spec.startswith(".") and not matches_any(cand, code_globs):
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

# ===== MODULE: workflow.py =====
"""Workflow commands, content-addressed review/check ledger, queue, and CLI for carbon-jig."""



HOOK_SCRIPT = """#!/usr/bin/env bash
# Installed by carbon-jig (cjig). Runs trunk's copy of .cjig/cjig.py so no branch can weaken the rules.
set -u
top=$(git rev-parse --show-toplevel 2>/dev/null) || exit 0
common=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || exit 0
main_top=$(dirname "$common")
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


def _state_dir(common: Path) -> Path:
    d = common / "cjig"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _append_jsonl(path: Path, rec: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fp:
        fp.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        if ln.strip():
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                pass
    return out


def install_git_hooks(top: Path, common: Path) -> None:
    hooks_dir = common / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    for name in ("pre-commit", "post-checkout", "post-merge"):
        hp = hooks_dir / name
        hp.write_text(HOOK_SCRIPT, encoding="utf-8")
        hp.chmod(hp.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    state = _state_dir(common)
    (state / "enabled").write_text(dt.datetime.now(dt.timezone.utc).isoformat() + "\n", encoding="utf-8")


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
        if setup.is_file() and (common / "cjig" / "enabled").exists():
            subprocess.run(["bash", str(setup)], cwd=str(top), check=False)
        return 0
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    top, main_top, common = find_git_roots()
    cjig_dir = top / ".cjig"
    plugin_root = Path(os.environ.get("CARBON_JIG_TEMPLATE_DIR", "")).resolve() if os.environ.get("CARBON_JIG_TEMPLATE_DIR") else None
    if not plugin_root or not plugin_root.is_dir():
        # Fallback to ~/.gemini/config/plugins/carbon-jig/templates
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
        # Minimal self-copy when invoked directly from .cjig/cjig.py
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
        write_json(rm_path, {"phases": [], "no_phase": []})
    for sub in ("specs", "staging", "decisions", "ideas", "workarounds", "deferred", "handoffs"):
        (cjig_dir / sub).mkdir(parents=True, exist_ok=True)
    (cjig_dir / "staging" / ".gitignore").write_text("*\n!.gitignore\n", encoding="utf-8")

    cl = top / "CHANGELOG.md"
    if not cl.exists():
        cl.write_text(
            "# Changelog\n\nVersions follow MILESTONE.FEATURE.PATCH.\n\n## Unreleased\n",
            encoding="utf-8",
        )
    if not args.no_hooks:
        install_git_hooks(top, common)
    print(f"cjig: initialized {top.name} (trunk={trunk}, risk={args.risk}, archetype={args.archetype})")
    return 0


def cmd_install_hooks(_args: argparse.Namespace) -> int:
    top, _, common = find_git_roots()
    install_git_hooks(top, common)
    print(f"cjig: installed git hooks and enabled checkout at {top}")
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
    # Prefer working-tree systems.json when on trunk so edits can be checked before committing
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

    # Check board-build files coverage
    board_files = [
        p.relative_to(top).as_posix()
        for p in top.rglob("*")
        if p.is_file() and not any(pt.startswith(".") for pt in p.relative_to(top).parts)
        and (p.name.startswith("sdkconfig") or p.name in {"platformio.ini", "idf_component.yml", "west.yml"} or p.suffix in {".ino", ".overlay"})
    ]
    boards = set(systems_doc.get("boards", []))
    board_code_globs: list[str] = []
    for cfg in flat.values():
        if cfg.get("page") in boards:
            board_code_globs.extend(cfg.get("code", []))
    uncovered_boards = [bf for bf in board_files if not matches_any(bf, board_code_globs)]

    # Check AGENTS.md budget
    agents_lines = len((top / "AGENTS.md").read_text(encoding="utf-8").splitlines()) if (top / "AGENTS.md").is_file() else 0

    print(f"Repository: {config.get('name', top.name)} (trunk={trunk}, risk={config.get('risk', 'R0')})")
    print(f"Systems: {len(flat)} | Open jobs: {len(jobs)} | AGENTS.md: {agents_lines} lines")
    if agents_lines > 60:
        print(f"  warning: AGENTS.md is {agents_lines} lines (target <= 45 lines; move overflow to .cjig/process.md)")
    for bf in uncovered_boards:
        print(f"  board-unmapped: '{bf}' covered by no registered board page in systems.json")
    for issue in lint_issues:
        print(f"  {issue}")
    if not lint_issues and not uncovered_boards:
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
    name = args.name
    if name in jobs:
        die(f"job '{name}' is already open")
    spec_fp = main_top / args.spec
    if not spec_fp.is_file():
        die(f"spec not found: {args.spec}")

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
        for p in main_top.rglob("*"):
            if p.is_file() and not any(pt.startswith(".") for pt in p.relative_to(main_top).parts):
                rel = p.relative_to(main_top).as_posix()
                if matches_any(rel, fglobs):
                    for m in pat.finditer(p.read_text(encoding="utf-8", errors="ignore")):
                        highest = max(highest, int(m.group(1)))
        for ocfg in jobs.values():
            for held_n in ocfg.get("reserved", {}).get(cname, []):
                highest = max(highest, int(held_n))
        reserved.setdefault(cname, []).append(highest + 1)

    wt_path = common / "cjig" / "worktrees" / name
    wt_path.parent.mkdir(parents=True, exist_ok=True)
    branch_exists = run_git(main_top, "rev-parse", "--verify", name).returncode == 0
    wt_args = ["worktree", "add", str(wt_path), name] if branch_exists else ["worktree", "add", "-b", name, str(wt_path), trunk]
    run_git(main_top, *wt_args, check=True)

    setup = wt_path / ".cjig" / "scripts" / "setup.sh"
    if setup.is_file() and (common / "cjig" / "enabled").exists():
        subprocess.run(["bash", str(setup)], cwd=str(wt_path), check=False)

    jobs_disk = main_top / ".cjig" / "jobs.json"
    cur_jobs = json.loads(jobs_disk.read_text(encoding="utf-8")) if jobs_disk.is_file() else {}
    cur_jobs[name] = {
        "spec": args.spec,
        "state": "building",
        "owns": args.owns,
        "shares": args.shares,
        "after": args.after,
        "reserved": reserved,
    }
    write_json(jobs_disk, cur_jobs)
    print(f"Opened job '{name}' at worktree: {wt_path}")
    print(f"  spec:   {args.spec}")
    print(f"  owns:   {args.owns}")
    if args.shares:
        print(f"  shares: {args.shares}")
    if reserved:
        print(f"  reserved: {reserved}")
    print(f"Commit .cjig/jobs.json on {trunk} so trunk hooks enforce ownership.")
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
    # Auto-resolve append-only conflicts if configured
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

    # Acquire first free slot lock in order; block on slot 0..width-1 round-robin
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


def _latest_review_for_job(common: Path, job: str) -> list[dict[str, Any]]:
    return [r for r in _read_jsonl(_state_dir(common) / "reviews.jsonl") if r.get("job") == job]


def _strikes_for_job(top: Path, common: Path, job: str) -> tuple[int, int]:
    """Return (code_blocking_strikes, open_evidence_gaps) in current part."""
    recs = _latest_review_for_job(common, job)
    # A committed Bug-for: <job> spec resets the 3-strike gate for one investigator round + 3 fresh strikes
    bug_specs = [
        p for p in (top / ".cjig" / "specs").glob("*.md")
        if re.search(rf"^Bug-for:\s*{re.escape(job)}\s*$", p.read_text(encoding="utf-8", errors="ignore"), re.M)
    ] if (top / ".cjig" / "specs").is_dir() else []
    strikes = sum(1 for r in recs if int(r.get("blocking", 0)) > 0)
    limit = 3 + (4 * len(bug_specs))
    open_ev = int(recs[-1].get("evidence", 0)) if recs else 0
    if recs and recs[-1].get("evidence_cleared"):
        open_ev = 0
    return strikes, max(0, strikes - (limit - 3)) if bug_specs else strikes


def cmd_reviewed(args: argparse.Namespace) -> int:
    top, main_top, common = find_git_roots()
    trunk, _, systems_doc, _ = load_board(main_top)
    job = args.job or current_branch(top) or "trunk"
    recs = _latest_review_for_job(common, job)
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
    _append_jsonl(_state_dir(common) / "reviews.jsonl", rec)
    new_strikes = code_strikes + (1 if args.blocking > 0 else 0)
    print(
        f"cjig: recorded review for '{job}' at {rec['commit'][:8]} (hunk={hunk_hash}): "
        f"blocking={args.blocking}, should_fix={args.should_fix}, optional={args.optional}, "
        f"evidence={args.evidence} [code strikes: {new_strikes}/{strike_cap}]"
    )
    return 0


def cmd_ruled(args: argparse.Namespace) -> int:
    _, _, common = find_git_roots()
    recs = _latest_review_for_job(common, args.job)
    if not recs:
        die(f"no review recorded for '{args.job}'")
    last = dict(recs[-1])
    last["ts"] = dt.datetime.now(dt.timezone.utc).isoformat()
    last["evidence"] = 0
    last["evidence_cleared"] = args.words
    _append_jsonl(_state_dir(common) / "reviews.jsonl", last)
    print(f"cjig: owner ruling cleared evidence gaps on '{args.job}' (no re-review or re-check required)")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    top, main_top, common = find_git_roots()
    trunk, _, systems_doc, _ = load_board(main_top)
    local_sys = top / ".cjig" / "systems.json"
    if local_sys.is_file():
        systems_doc = json.loads(local_sys.read_text(encoding="utf-8"))
    flat = flatten_systems(systems_doc)
    checks_log = _state_dir(common) / "checks.jsonl"
    prior = _read_jsonl(checks_log)
    passed_hashes = {(r.get("part"), r.get("input_hash")) for r in prior if r.get("passed")}

    # Determine owed parts
    if args.parts:
        target_systems = args.parts
    elif args.full:
        target_systems = sorted(flat.keys())
    else:
        diff_p = run_git(top, "diff", "--name-only", trunk)
        changed = [ln.strip() for ln in diff_p.stdout.splitlines() if ln.strip()]
        target_systems, _ = touched_systems_for_paths(changed, systems_doc)

    # Always run fast cjig lint first
    lint_errs = run_code_and_test_lint(top, systems_doc)
    if lint_errs:
        for e in lint_errs:
            print(f"cjig: {e}", file=sys.stderr)
        return 2

    check_sh = top / ".cjig" / "scripts" / "check.sh"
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
        _append_jsonl(checks_log, {
            "ts": now, "commit": sha, "part": sname, "input_hash": ih,
            "passed": rc == 0, "seconds": elapsed,
        })
    if args.full and not to_run:
        _append_jsonl(checks_log, {
            "ts": now, "commit": sha, "part": "__full__", "input_hash": compute_code_hunk_hash(top, trunk, systems_doc),
            "passed": rc == 0, "seconds": elapsed,
        })
    return rc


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
    recs = _latest_review_for_job(common, job)
    # Paperwork-only branch changes (hunk_hash matches empty diff) need no code review!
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

    date_str = dt.date.today().isoformat()
    safe_job = job.replace("/", "-")
    note_path = top / ".cjig" / "handoffs" / f"{safe_job}-{date_str}.md"
    fold_lines = [f"- [x] {pg}: verified current" for pg in covering_pages] or ["- (no system code pages touched)"]
    fold_lines.extend(t4_lines)

    note_body = "\n".join([
        f"# Handoff: {job}",
        "",
        f"- **Spec:** {spec_rel}",
        f"- **Commit:** {head_sha(top)}",
        f"- **Code-Hunk-Hash:** {hunk_hash}",
        f"- **Partial:** {'yes' if args.partial else 'no'}",
        f"- **Deferred:** none",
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
    safe = job.replace("/", "-")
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
    top, main_top, common = find_git_roots()
    trunk, _, systems_doc, jobs = load_board(main_top)
    job = args.job
    if job not in jobs:
        die(f"no open job '{job}'")
    jcfg = jobs[job]
    for dep_job in jcfg.get("after", []):
        if dep_job in jobs:
            die(f"R8: job '{job}' waits on '{dep_job}' to merge first")

    wt = common / "cjig" / "worktrees" / job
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

    # Verify touched system parts have passing input hashes (or run check on scratch merge)
    gate_dir = common / "cjig" / "worktrees" / f"_gate-{job}"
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

    wt = common / "cjig" / "worktrees" / job
    branch = jcfg.get("branch", job)
    tip_repo = wt if wt.is_dir() else main_top
    tip_hash = compute_code_hunk_hash(tip_repo, trunk, systems_doc) if wt.is_dir() else jcfg.get("gated_hunk_hash")
    if jcfg.get("gated_hunk_hash") and tip_hash != jcfg.get("gated_hunk_hash"):
        die(f"job '{job}' code changed since gate ({jcfg['gated_hunk_hash']} != {tip_hash}); re-run cjig gate {job}")

    run_git(main_top, "merge", "--no-commit", "--no-ff", branch, check=True)

    # Remove job from jobs.json, number pending records, remove completed spec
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
        if not found_note or found_note[1].get("Partial") != "yes":
            (main_top / spec_rel).unlink()

    setup = main_top / ".cjig" / "scripts" / "setup.sh"
    if setup.is_file() and (common / "cjig" / "enabled").exists():
        subprocess.run(["bash", str(setup)], cwd=str(main_top), check=False)
    derive = main_top / ".cjig" / "scripts" / "derive.sh"
    if derive.is_file() and config.get("derived_files") and (common / "cjig" / "enabled").exists():
        subprocess.run(["bash", str(derive)], cwd=str(main_top), check=True)

    run_git(main_top, "add", "-A", check=True)
    subj = f"{args.subject}: merge {job}" if args.subject else f"merge {job}"
    run_git(main_top, "commit", "--no-verify", "-m", subj, check=True)

    if wt.is_dir():
        st = run_git(wt, "status", "--porcelain")
        if not st.stdout.strip():
            run_git(main_top, "worktree", "remove", str(wt), check=False)
            run_git(main_top, "branch", "-d", branch, check=False)
    print(f"cjig: merged '{job}' into '{trunk}' and cleaned up worktree/branch.")
    return 0


def cmd_status(_args: argparse.Namespace) -> int:
    _, main_top, common = find_git_roots()
    trunk, config, _, jobs = load_board(main_top)
    print(f"Board: {config.get('name', main_top.name)} | trunk={trunk} | risk={config.get('risk', 'R0')}")
    if not jobs:
        print("  No open jobs.")
        return 0
    for jname, jcfg in jobs.items():
        recs = _latest_review_for_job(common, jname)
        strikes = sum(1 for r in recs if int(r.get("blocking", 0)) > 0)
        print(f"  - {jname}: state={jcfg.get('state')} | spec={jcfg.get('spec')} | strikes={strikes}")
    return 0


def cmd_next(args: argparse.Namespace) -> int:
    top, main_top, common = find_git_roots()
    trunk, _, systems_doc, jobs = load_board(main_top)
    targets = [args.job] if args.job else list(jobs.keys())
    if not targets:
        print("No open jobs. Draft a spec in .cjig/specs/<task>.md and run 'cjig open'.")
        return 0
    for jname in targets:
        if jname not in jobs:
            die(f"no open job '{jname}'")
        jcfg = jobs[jname]
        if jcfg.get("state") == "gated":
            print(f"{jname}: next = merge (owner's word: cjig merge {jname})")
            continue
        wt = common / "cjig" / "worktrees" / jname
        repo = wt if wt.is_dir() else top
        hunk_hash = compute_code_hunk_hash(repo, trunk, systems_doc)
        recs = _latest_review_for_job(common, jname)
        strikes = sum(1 for r in recs if int(r.get("blocking", 0)) > 0)
        matching = [r for r in recs if r.get("hunk_hash") == hunk_hash]
        note = _newest_handoff_note(repo, jname)
        if strikes >= 3:
            print(f"{jname}: next = investigate (3 code strikes -> run /cjig-investigator, new session)")
        elif not matching:
            step = "review-change" if recs else "review-work"
            print(f"{jname}: next = {step} (fresh reviewer session; hunk={hunk_hash})")
        elif int(matching[-1].get("blocking", 0)) > 0:
            print(f"{jname}: next = fix ({matching[-1]['blocking']} blocking finding(s) -> worker session)")
        elif int(matching[-1].get("evidence", 0)) > 0 and not matching[-1].get("evidence_cleared"):
            print(f"{jname}: next = supply evidence or owner ruling (cjig ruled {jname} '<words>'; 0 strikes)")
        elif not note or note[1].get("Code-Hunk-Hash") != hunk_hash:
            print(f"{jname}: next = handoff (cjig handoff --spec {jcfg.get('spec')})")
        else:
            print(f"{jname}: next = gate (hubnode: cjig gate {jname})")
    return 0


def cmd_brief(args: argparse.Namespace) -> int:
    _, main_top, common = find_git_roots()
    trunk, _, _, jobs = load_board(main_top)
    job = args.job
    if job not in jobs:
        die(f"no open job '{job}'")
    jcfg = jobs[job]
    wt = common / "cjig" / "worktrees" / job
    if args.role == "review":
        print(
            f"Fresh-context adversarial review for job '{job}' in worktree {wt}.\n"
            f"Read ONLY: git diff {trunk}...HEAD in {wt}, spec '{jcfg.get('spec')}', AGENTS.md, and .cjig/rules/.\n"
            f"Separate real code/spec defects (--blocking / --should-fix / --optional) from missing note/evidence items (--evidence, 0 strikes).\n"
            f"Rerun no check already shown passing for this commit."
        )
    elif args.role == "work":
        print(
            f"Worker session for job '{job}' in worktree {wt}.\n"
            f"Spec: {jcfg.get('spec')} | owns: {jcfg.get('owns')} | shares: {jcfg.get('shares')}\n"
            f"Read AGENTS.md and `cjig reading-list` for your touched files, run `cjig check` while building, then request review and run `cjig handoff`."
        )
    else:
        print(
            f"Investigator session for job '{job}' in worktree {wt}.\n"
            f"Ask why <=3 times, tag every given [seen] or [assumed], check one layer up for a working sibling path, and write a spec carrying 'Bug-for: {job}'."
        )
    return 0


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

    sp = sub.add_parser("rules", help="run pre-commit rules (R1-R7, D1-D4, F1)")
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

    sp = sub.add_parser("open", help="open a parallel job in its own worktree")
    sp.add_argument("name")
    sp.add_argument("--spec", required=True)
    sp.add_argument("--owns", nargs="*", default=[])
    sp.add_argument("--shares", nargs="*", default=[])
    sp.add_argument("--after", nargs="*", default=[])
    sp.add_argument("--reserve", nargs="*", default=[])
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

    sp = sub.add_parser("next", help="show next step for open job(s)")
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
