# Handoff: runtime-under-dot-cjig

- **Spec:** .cjig/specs/runtime-under-dot-cjig.md
- **Scope:** No phase
- **Source:** another repo hubnode session, the owner + Antigravity, 2026-12-02: "`.cjig` doesn't need to be gitignored. also everything thats part of cjig should be in `.cjig` not `.git` (agreed, top level). regular jig put worktrees in `.git` for it's own reasons, but sounds like cjig should put it in it's own `.cjig` in repo's root."
- **Commit:** 819295c9cc318351d73cd820749eeb47660db2a3
- **Code-Hunk-Hash:** 5b247f25328da212
- **Partial:** no
- **Deferred:** .cjig/deferred/runtime-under-dot-cjig.md

## Summary
Moved Carbon Jig's remaining repo-local runtime state (`enabled`, `reviews.jsonl`, `checks.jsonl`, `triage.json`, `roadmap-draft.json`, `stop_cache.json`) and hash-keyed stock test setups out of `.git/cjig/` into `<main_top>/.cjig/state/` and `<main_top>/.cjig/setups/` across `src/cjig/{core,workflow,repos_staging,roadmap,code_test_lint}.py` and `plugin/hooks/{_common,session_start,pre_tool_guard,post_edit_format,stop_check}.py`, guarded by scoped `.gitignore` files (`*\n!.gitignore\n` when initialized/tracked, self-ignoring `*\n` when lazily created before `.gitignore` is tracked) and `os.walk` `.cjig/` directory pruning, with transparent legacy `<common_git_dir>/cjig/` read fallback, atomic `cjig install-hooks` migration, and case-insensitive (`:(icase)`), symlink/gitlink-rejecting untracked `.cjig/state/enabled` enforcement.

## Evidence
- `bash .cjig/scripts/check.sh --full` exited `0` (`Ran 13 tests in 54.162s — OK`, including `test_runtime_under_dot_cjig_lifecycle_and_legacy_migration` covering full `init` -> `open` -> commit -> `check` -> `reviewed` -> `ruled` -> `handoff` -> `gate` -> `merge` with zero `.git/cjig/` files, `.cjig/setups/` walk pruning, lazy runtime self-ignoring `.gitignore`, custom `worktrees_dir`, and `install-hooks` atomic migration, plus `test_untrusted_tracked_enabled_refused_across_cli_and_hooks` covering both exact-case `.cjig/state/enabled`, case-folded `.cjig/state/Enabled`, and symlinked `.cjig/state` refusals across `cjig` and all 4 Antigravity hooks).
- `grep -rn --exclude-dir=__pycache__ -i -E 'owner|another repo-sim|esp32s3-watch' plugin/` exited `1` (`0` matches).
- Fresh-context adversarial review (`cjig-reviewer` Round 2 on `819295c`): `blocking=0, should_fix=0, optional=1, evidence=0` (`hunk=5b247f25328da212`).

## Fold-in
- [x] docs/engine.md: updated with `<main_top>/.cjig/{state,setups}/` architecture, atomic `install-hooks` legacy migration, and hardened `:(icase)` untracked `enabled` invariants (`D1`/`D2` clean)
- [x] docs/plugin.md: updated with `plugin/hooks/_common.py`, `<main_top>/.cjig/state/{enabled,triage.json,stop_cache.json}`, scoped template `.gitignore` guards, and untrusted-clone hook invariant (`D1`/`D2` clean)
