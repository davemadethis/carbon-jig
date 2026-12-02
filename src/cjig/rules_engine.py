"""Pre-commit, commit-msg, doc, decision, and family contract rules (R1-R8, D1-D4, F1)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .core import (
    current_branch,
    flatten_systems,
    git_show_text,
    load_board,
    matches_any,
    run_git,
)
from .roadmap import check_roadmap_commit_rules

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
