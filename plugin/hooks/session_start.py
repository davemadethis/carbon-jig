#!/usr/bin/env python3
"""Antigravity SessionStart hook for carbon-jig.

Reads workspacePaths / cwd from stdin JSON. If inside an opted-in .cjig
repository (untracked <main_top>/.cjig/state/enabled, or unmigrated legacy
<common_git_dir>/cjig/enabled) with active worktrees, open jobs, staged items,
or waiting ~/.config/jig/feedback reports, injects a concise systemMessage
orienting the session as hubnode or subnode. Never blocks startup.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path


def resolve_repo(payload: dict) -> Path | None:
    candidates = []
    if payload.get("cwd"):
        candidates.append(payload["cwd"])
    for wp in payload.get("workspacePaths") or []:
        candidates.append(wp)
    for raw in candidates:
        p = Path(raw)
        if not p.is_dir():
            continue
        top = subprocess.run(["git", "-C", str(p), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
        if top.returncode == 0:
            root = Path(top.stdout.strip()).resolve()
            if (root / ".cjig").is_dir():
                return root
    return None


def _resolve_main_top(top: Path, common: Path) -> Path:
    wt_p = subprocess.run(["git", "-C", str(top), "worktree", "list", "--porcelain"], capture_output=True, text=True)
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


def _repos_and_feedback_dirs() -> tuple[Path, Path]:
    raw = os.environ.get("JIG_CONFIG", "").strip()
    if raw:
        cand = Path(raw).expanduser()
        rf = cand if (cand.suffix == ".json" or cand.is_file()) else (cand / "repos.json")
    else:
        xdg = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))).expanduser()
        rf = xdg / "jig" / "repos.json"
    return rf, rf.parent / "feedback"


def _repo_known_names(main_top: Path, rf: Path) -> set[str]:
    names = {main_top.name.lower()}
    cfg_fp = main_top / ".cjig" / "config.json"
    if cfg_fp.is_file():
        try:
            bname = str(json.loads(cfg_fp.read_text(encoding="utf-8")).get("name", "") or "").strip()
            if bname:
                names.add(bname.lower())
        except Exception:
            pass
    if rf.is_file():
        try:
            doc = json.loads(rf.read_text(encoding="utf-8"))
            entries = doc["repos"] if isinstance(doc, dict) and isinstance(doc.get("repos"), dict) else doc
            if isinstance(entries, dict):
                for k, v in entries.items():
                    if isinstance(v, dict) and v.get("path"):
                        ep = Path(str(v["path"])).expanduser()
                        if ep.exists() and ep.resolve() == main_top.resolve():
                            names.add(str(k).lower())
                            for a in v.get("aliases") or []:
                                if isinstance(a, str):
                                    names.add(a.lower())
        except Exception:
            pass
    return names


def _parse_frontmatter_kind_target(fp: Path) -> tuple[str, str]:
    try:
        lines = fp.read_text(encoding="utf-8", errors="ignore").splitlines()
    except Exception:
        return "", ""
    if not lines or lines[0].strip() != "---":
        return "", ""
    kind = ""
    target = ""
    for ln in lines[1:40]:
        if ln.strip() == "---":
            break
        if m := re.match(r"^kind:\s*(.+)$", ln.strip()):
            kind = m.group(1).strip().strip("\"'")
        elif m := re.match(r"^target:\s*(.+)$", ln.strip()):
            target = m.group(1).strip().strip("\"'")
    return kind, target


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except Exception:
        payload = {}

    top = resolve_repo(payload)
    if top is None:
        print("{}")
        return 0

    try:
        common_p = subprocess.run(
            ["git", "-C", str(top), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True, text=True, check=True,
        )
        common = Path(common_p.stdout.strip()).resolve()
        main_top = _resolve_main_top(top, common)
        if not _is_checkout_enabled(main_top, common):
            print("{}")
            return 0
        branch = subprocess.run(["git", "-C", str(top), "branch", "--show-current"], capture_output=True, text=True).stdout.strip()
        jobs_fp = main_top / ".cjig" / "jobs.json"
        jobs = json.loads(jobs_fp.read_text(encoding="utf-8")) if jobs_fp.is_file() else {}

        rf, fb_dir = _repos_and_feedback_dirs()
        known_names = _repo_known_names(main_top, rf)
        triage_fp = main_top / ".cjig" / "state" / "triage.json"
        if not triage_fp.is_file():
            triage_fp = common / "cjig" / "triage.json"
        triage = json.loads(triage_fp.read_text(encoding="utf-8")) if triage_fp.is_file() else {}

        staged_files: dict[str, str] = {}
        for sdir in (
            main_top / ".cjig" / "staging",
            main_top / ".jig" / "project" / "staging",
            main_top / ".jig" / "staging",
        ):
            if sdir.is_dir():
                for f in sorted(sdir.glob("*.md")):
                    kind, _ = _parse_frontmatter_kind_target(f)
                    staged_files.setdefault(f.name, kind or "staged")

        if fb_dir.is_dir():
            for f in sorted(fb_dir.glob("*.md")):
                if f.name in staged_files:
                    continue
                kind, target = _parse_frontmatter_kind_target(f)
                if target.lower() in known_names:
                    staged_files[f.name] = kind or "feedback"

        fb_untriaged = [
            n for n, k in staged_files.items()
            if k == "feedback" and (triage.get(n) or {}).get("call") != "concluded"
        ]
        fb_concluded = [
            n for n, k in staged_files.items()
            if k == "feedback" and (triage.get(n) or {}).get("call") == "concluded"
        ]
        other_staged = [n for n, k in staged_files.items() if k != "feedback"]

        msg = ""
        if top != main_top:
            msg = (
                f"carbon-jig: subnode session in worktree '{top.name}' (branch '{branch}'). "
                f"Read AGENTS.md and activate the matching cjig role skill (`cjig-worker`, `cjig-reviewer`, or `cjig-investigator`)."
            )
        elif jobs or staged_files:
            parts = []
            if jobs:
                parts.append(f"{len(jobs)} open job(s)")
            if other_staged:
                parts.append(f"{len(other_staged)} staged file(s)")
            if fb_untriaged:
                parts.append(f"{len(fb_untriaged)} untriaged feedback report(s)")
            if fb_concluded:
                parts.append(f"{len(fb_concluded)} concluded feedback report(s) awaiting owner decision")
            action_hint = "Run `python3 .cjig/cjig.py status` and `python3 .cjig/cjig.py next` or activate `cjig-hub`."
            if fb_untriaged and "carbon-jig" in known_names:
                action_hint = "Activate `cjig-fix` (or `cjig-hub`) and run `python3 .cjig/cjig.py staging` to triage feedback."
            msg = f"carbon-jig: trunk hubnode checkout ({', '.join(parts)}). {action_hint}"

        if msg:
            print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}))
        else:
            print("{}")
    except Exception:
        print("{}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
