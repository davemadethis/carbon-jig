"""Workflow commands, content-addressed review/check ledger, queue, and CLI for carbon-jig."""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .code_test_lint import check_worktree_globber_hazards, detect_t4_assertion_shrink, run_code_and_test_lint
from .core import (
    CJIG_LAYOUT_VERSION,
    SCOPED_GITIGNORE,
    CjigError,
    append_state_jsonl,
    atomic_write_text,
    compute_code_hunk_hash,
    compute_system_input_hash,
    current_branch,
    die,
    ensure_runtime_gitignores,
    ensure_worktrees_gitignore,
    file_safe_job_name,
    find_git_roots,
    flatten_systems,
    gate_worktree_path,
    git_show_text,
    head_sha,
    inspect_enabled_tracking_hazard,
    is_checkout_enabled,
    is_enabled_file_tracked,
    is_paperwork_or_doc_path,
    iter_repo_files,
    job_worktree_path,
    load_board,
    matches_any,
    migrate_legacy_git_cjig_state,
    read_state_jsonl,
    run_git,
    state_dir,
    touched_systems_for_paths,
    validate_job_name_for_open,
    worktrees_root,
    write_json,
)
from .repos_staging import (
    cmd_feedback,
    cmd_repos,
    cmd_staging,
    collect_inbound_staged,
    extract_spec_headers,
    load_triage,
)
from .roadmap import (
    cmd_roadmap,
    is_staged_held_in_roadmap,
    retarget_roadmap_touches_on_rename,
    rewrite_held_staged_to_spec,
    roadmap_next_steps,
    unsatisfied_dependencies,
)
from .rules_engine import check_commit_rules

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
