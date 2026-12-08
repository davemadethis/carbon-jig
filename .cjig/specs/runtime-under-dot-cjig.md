# runtime-under-dot-cjig: move remaining cjig runtime state and stock setups from `.git/cjig/` to `.cjig/`

Scope: No phase
Source: another repo hubnode session, the owner + Antigravity, 2026-12-02: "`.cjig` doesn't need to be gitignored. also everything thats part of cjig should be in `.cjig` not `.git` (agreed, top level). regular jig put worktrees in `.git` for it's own reasons, but sounds like cjig should put it in it's own `.cjig` in repo's root."

## Intent

Complete the move of Carbon Jig's repo-local runtime directories out of `<common_git_dir>/cjig/` (`.git/cjig/`) into `<main_top>/.cjig/`. Job and gate worktrees already moved to `<main_top>/.cjig/worktrees/` in `v1.0.1`; this spec moves all remaining runtime state (`state/enabled`, `state/reviews.jsonl`, `state/checks.jsonl`, `state/triage.json`, `state/roadmap-draft.json`, `state/stop_cache.json`) and hash-keyed stock setups (`setups/`) under `<main_top>/.cjig/` using scoped per-directory `.gitignore` guards (`*\n!.gitignore\n`) so `cjig reviewed`, `cjig check`, `cjig init`, `cjig roadmap --edit`, feedback triage, and Antigravity lifecycle hooks never write inside `.git/cjig/`.

## Design

1. **Shared runtime directories anchored on `main_top`:**
   - Replace `_state_dir(common)` (`common / "cjig"`) across `src/cjig/` (`workflow.py`, `repos_staging.py`, `roadmap.py`, `core.py`) and `plugin/hooks/` (`session_start.py`, `post_edit_format.py`, `stop_check.py`) with `<main_top>/.cjig/state/` (and stock setups at `<main_top>/.cjig/setups/`).
   - Resolve `main_top` consistently from any linked job worktree (`find_git_roots()` in `src/cjig/core.py`; `git worktree list --porcelain` first `worktree ` entry in `plugin/hooks/*.py`) so trunk, worker worktrees, and gate worktrees share one `state/` and `setups/` directory on the trunk checkout.

2. **Scoped `.gitignore` guards (`.cjig/` itself remains tracked):**
   - Ship `plugin/templates/cjig/state/.gitignore` and `plugin/templates/cjig/setups/.gitignore` (alongside existing `plugin/templates/cjig/worktrees/.gitignore` and `staging/.gitignore`), plus `.cjig/state/.gitignore` and `.cjig/setups/.gitignore` in `carbon-jig` itself, each containing:
     ```gitignore
     *
     !.gitignore
     ```
   - `cjig init` and `cjig install-hooks` ensure `.cjig/worktrees/.gitignore`, `.cjig/state/.gitignore`, and `.cjig/setups/.gitignore` exist and write zero files to `.git/cjig/`.

3. **Untrusted-clone security invariant (`enabled` must be untracked):**
   - Moving `enabled` into `<main_top>/.cjig/state/enabled` must preserve the untrusted-clone guarantee: if a malicious repository force-commits `.cjig/state/enabled` (`git add -f .cjig/state/enabled`), cloning that repository must **not** auto-enable repo script execution (`setup.sh`, `derive.sh`, `format.sh`, `check.sh`, or `SessionStart` hooks).
   - Both `src/cjig/` and `plugin/hooks/{session_start,post_edit_format,stop_check}.py` treat `<main_top>/.cjig/state/enabled` as valid **only** when the file exists on disk **and** `git -C <main_top> ls-files -- .cjig/state/enabled` outputs nothing (untracked in git index), falling back to legacy `<common_git_dir>/cjig/enabled` only when unmigrated. `cjig install-hooks` refuses or strips any git-tracked `.cjig/state/enabled` warning cleanly if tracked.

4. **Backward compatibility & `install-hooks` migration:**
   - Readers of `reviews.jsonl` and `checks.jsonl` merge records from legacy `<common_git_dir>/cjig/<name>.jsonl` (if present) with `<main_top>/.cjig/state/<name>.jsonl`, while new appends go exclusively to `<main_top>/.cjig/state/<name>.jsonl` (creating `.cjig/state/.gitignore` automatically).
   - Readers of `triage.json` and `roadmap-draft.json` fall back to `<common_git_dir>/cjig/` if the file exists only there, writing updates to `<main_top>/.cjig/state/`.
   - `cjig install-hooks` migrates legacy `enabled`, `reviews.jsonl`, `checks.jsonl`, `triage.json`, `roadmap-draft.json`, and `stop_cache.json` from `<common_git_dir>/cjig/` into `<main_top>/.cjig/state/`, removing the migrated legacy files and `rmdir`-cleaning `<common_git_dir>/cjig` if empty.

5. **Rules & documentation updates:**
   - Update `.cjig/rules/rules-tests.md` and `plugin/templates/cjig/rules/rules-tests.md` (`.git/cjig/setups/` $\rightarrow$ `.cjig/setups/`).
   - Update `docs/engine.md`, `docs/plugin.md`, and `plugin/README.md` to reflect `.cjig/state/enabled` (untracked opt-in marker), `.cjig/state/`, and `.cjig/setups/` (`D1`/`D2` compliant, `plugin/` 100% generic).

## Done when

- [ ] `cjig init` and `cjig install-hooks` create `.cjig/worktrees/.gitignore`, `.cjig/state/.gitignore`, and `.cjig/setups/.gitignore` (`*\n!.gitignore\n`), write `.cjig/state/enabled` instead of `.git/cjig/enabled`, and write nothing to `.git/cjig/`.
- [ ] `cjig reviewed`, `cjig ruled`, `cjig check`, `cjig handoff`, `cjig gate`, `cjig merge`, `cjig roadmap --edit`, and feedback `triage.json` read/write state under `<main_top>/.cjig/state/` (so `cjig reviewed` and `cjig check` need zero write access to `.git/`), while transparently reading/migrating legacy `<common_git_dir>/cjig/` state on existing checkouts.
- [ ] `src/cjig/` and `plugin/hooks/{session_start,post_edit_format,stop_check}.py` verify `.cjig/state/enabled` is untracked (`git ls-files -- .cjig/state/enabled` empty), refusing to run repo scripts or emit `SessionStart` messages in a cloned repo that force-tracked `git add -f .cjig/state/enabled`.
- [ ] `cjig survey` and `cjig lint` continue pruning `.cjig/` during directory walks so files inside `.cjig/state/`, `.cjig/setups/`, `.cjig/worktrees/`, and `.cjig/staging/` are never reported as unmapped source/docs, and trunk `git status` stays clean.
- [ ] `.cjig/rules/rules-tests.md`, `plugin/templates/cjig/rules/rules-tests.md`, `docs/engine.md`, `docs/plugin.md`, and `plugin/README.md` reflect `.cjig/state/` and `.cjig/setups/`, and `python3 scripts/build_cjig.py` compiles `.cjig/cjig.py` and `plugin/templates/cjig/cjig.py` in sync.
- [ ] `tests/smoke.py` covers both passing and refused throwaway-repo cases: full `init` $\rightarrow$ `open` $\rightarrow$ worktree commit $\rightarrow$ `check` $\rightarrow$ `reviewed` $\rightarrow$ `handoff` $\rightarrow$ `gate` $\rightarrow$ `merge` with zero `.git/cjig/` files created, legacy `.git/cjig/` migration via `install-hooks`, and refusal of a force-committed `git add -f .cjig/state/enabled` in an untrusted repo.
- [ ] `python3 .cjig/cjig.py check --full` exits `0`.

## Out of scope

- Moving `.git/hooks/` (Git requires repository hooks in `<common_git_dir>/hooks` unless `core.hooksPath` is altered).
- Moving machine-global queue locks (`$XDG_STATE_HOME/cjig/queue`, which coordinate across repositories).

## Touches

- `src/cjig/core.py`, `src/cjig/workflow.py`, `src/cjig/repos_staging.py`, `src/cjig/roadmap.py`, `src/cjig/code_test_lint.py`
- `.cjig/cjig.py`, `plugin/templates/cjig/cjig.py`
- `.cjig/state/.gitignore`, `.cjig/setups/.gitignore`, `plugin/templates/cjig/state/.gitignore`, `plugin/templates/cjig/setups/.gitignore`
- `.cjig/rules/rules-tests.md`, `plugin/templates/cjig/rules/rules-tests.md`
- `plugin/hooks/_common.py`, `plugin/hooks/session_start.py`, `plugin/hooks/pre_tool_guard.py`, `plugin/hooks/post_edit_format.py`, `plugin/hooks/stop_check.py`, `plugin/README.md`
- `docs/engine.md`, `docs/plugin.md`
- `tests/smoke.py`

## Alternatives considered

- **Put runtime dirs in top-level `.cjig-worktrees/` / `.cjig-state/` siblings** — rejected by owner (the owner, 2026-12-02): everything belonging to `cjig` should live inside `.cjig/` at the repo root. `[seen]`
- **Gitignore `.cjig/` as a whole** — rejected by owner; `.cjig/` holds tracked board/specs/rules/handoffs, so only its local runtime subdirs (`worktrees/`, `state/`, `setups/`, `staging/`) carry `*\n!.gitignore\n`. `[seen]`
- **Trust `.cjig/state/enabled` without checking `git ls-files`** — rejected: unlike `.git/cjig/enabled` (which Git refuses to track inside `.git/`), a malicious repo author can `git add -f .cjig/state/enabled` past `.gitignore`; requiring `.cjig/state/enabled` to be untracked preserves zero-code-execution safety on untrusted clones. `[seen]`
