"""Shared worktree resolution, untrusted-clone opt-in guard, and atomic state I/O for carbon-jig hooks."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

SCOPED_GITIGNORE = "*\n!.gitignore\n"


def resolve_main_top(repo: Path, common: Path) -> Path:
    """Resolve the trunk/main checkout directory across linked worktrees."""
    wt_p = subprocess.run(
        ["git", "-C", str(repo), "worktree", "list", "--porcelain"],
        capture_output=True,
        text=True,
    )
    if wt_p.returncode == 0:
        for ln in wt_p.stdout.splitlines():
            if ln.startswith("worktree "):
                cand = Path(ln[len("worktree "):].strip())
                if cand.is_dir():
                    return cand.resolve()
                break
    return common.parent.resolve()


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
    ls = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "ls-files",
            "--stage",
            "-z",
            "--",
            ":(icase).cjig",
            ":(icase).cjig/state",
            ":(icase).cjig/state/enabled",
        ],
        capture_output=True,
        text=True,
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


def atomic_write_json(target: Path, data: Any) -> None:
    atomic_write_text(target, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def ensure_runtime_state_dir(main_top: Path) -> Path:
    """Create <main_top>/.cjig/state with self-ignoring `*\n` until `.cjig/state/.gitignore` is tracked."""
    sdir = main_top / ".cjig" / "state"
    sdir.mkdir(parents=True, exist_ok=True)
    gi = sdir / ".gitignore"
    if not gi.exists():
        is_tracked = (
            subprocess.run(
                ["git", "-C", str(main_top), "ls-files", "--error-unmatch", ".cjig/state/.gitignore"],
                capture_output=True,
                text=True,
            ).returncode
            == 0
        )
        atomic_write_text(gi, SCOPED_GITIGNORE if is_tracked else "*\n")
    return sdir
