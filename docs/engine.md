# Engine

The `cjig` engine (`src/cjig/`, compiled by `scripts/build_cjig.py` into `.cjig/cjig.py`) is the zero-dependency stdlib-Python CLI and trunk git-hook runner that coordinates worktrees, roadmaps, cross-repo staging, system boundaries, and content-addressed reviews and test runs.

## Core and Worktree Resolution

`src/cjig/core.py` resolves the active worktree, the main trunk checkout (`git worktree list --porcelain` first worktree entry with common-dir parent fallback), and the shared git common directory. Shared repo-local runtime state lives under `<main_top>/.cjig/state/` (`enabled`, `reviews.jsonl`, `checks.jsonl`, `triage.json`, `roadmap-draft.json`, `stop_cache.json`) and hash-keyed stock test fixtures under `<main_top>/.cjig/setups/`, alongside `job_worktree_path` placing job and `_gate-<job>` checkouts under `<main_top>/.cjig/worktrees/` (with `worktrees_dir` / `--worktree` overrides, `git worktree list` lookup, legacy `.git/cjig/worktrees/` fallback, and `file_safe_job_name` stem collision guards); each runtime subdirectory carries a scoped `.gitignore` (`*\n!.gitignore\n`) and is pruned during `iter_repo_files` directory walks. `is_checkout_enabled` accepts `<main_top>/.cjig/state/enabled` only when it exists on disk and is untracked in git (`git ls-files -- .cjig/state/enabled` empty, falling back to legacy `<common_git_dir>/cjig/enabled` only when unmigrated), while `read_state_jsonl` and `migrate_legacy_git_cjig_state` transparently merge or migrate legacy `<common_git_dir>/cjig/` records on `cjig install-hooks`. Pre-commit hooks execute trunk's committed `.cjig/cjig.py` (`git show <trunk>:.cjig/cjig.py`) so no branch can weaken the rules judging it. `Code-Hunk-Hash` hashes non-paperwork diffs against trunk, while system input hashes cover each system's `code`, transitive `depends`, `tests`, and check harness.

## Registry, Staging and Roadmap

`src/cjig/repos_staging.py` manages the shared `~/.config/jig/repos.json` registry (`cjig repos`, preserving sibling `jig` keys and refusing punctuation near-misses), validates and routes all 8 staged `KINDS` across `.cjig/` and original `.jig/` checkouts (`cjig staging`), persists feedback triage conclusions in `<main_top>/.cjig/state/triage.json` (with legacy `<common_git_dir>/cjig/triage.json` read fallback), and files investigated tool reports (`cjig feedback`) to registered targets or `~/.config/jig/feedback/`. `src/cjig/roadmap.py` validates phase order (`Prototype` $\le$ `Pilot` $\le$ `Production`), unphased scopes (`No phase/<scope>`), intra-scope `after` DAGs, duplicate-key rejection, `Scope:` ↔ `holds` sync, `STAGED_CITE` checks, `<main_top>/.cjig/state/roadmap-draft.json` draft/edit round-trips, ASCII dependency charts (`cjig roadmap show`), and end-to-end `R8` dependency blocking across open jobs, waiting specs, and staged entries.

## Rules and Code/Test Lint

`src/cjig/rules_engine.py` checks commit-time coordination, roadmap, and record invariants (`R1`–`R8`, `D1`–`D4`, `F1`), plus note-only handoff commit purity. `src/cjig/code_test_lint.py` enforces system private-helper boundaries and `"pure": true` import purity across Python, TypeScript/JS, and C/C++ (`C1`), complete system and test mapping (`C2`, `T2`), non-vacuous test assertions and no `#include "*.c"` (`T1`), shared stamp imports (`T3`), assertion-shrink handoff flags (`T4`), and `.cjig/worktrees/` globber-exclusion warnings on `tsconfig*.json` and test/linter configs.

## Workflow and Queue

`src/cjig/workflow.py` drives `init`, `install-hooks`, `repos`, `staging`, `feedback`, `roadmap`, `open`, `share`, `catch-up`, `queue`, `check`, `reviewed`, `ruled`, `handoff`, `gate`, `merge`, `status`, `next`, and `brief`, appending review and check ledgers to `<main_top>/.cjig/state/{reviews,checks}.jsonl` so `reviewed`, `ruled`, and `check` require zero `.git/cjig/` writes. `open`, `brief` (`work`, `review`, `investigate`), and `next` emit self-contained dispatch prompts and next-step hints binding opened jobs to dedicated worker subagents inside `.cjig/worktrees/<job>` and reviews to separate fresh-context reviewer subagents. `cjig queue` coordinates machine-wide OS `flock` slots and exports `CJIG_QUEUE_WIDTH`.

## Talks to

- `plugin` — ships the compiled `cjig.py` inside `plugin/templates/cjig/cjig.py` and shares `<main_top>/.cjig/state/` with Antigravity lifecycle hooks.

## Invariants

- Compiled `plugin/templates/cjig/cjig.py` and `.cjig/cjig.py` match `src/cjig/*.py` byte-for-byte — prevents drift between modular source and shipped hook runner; held by `scripts/build_cjig.py --check`.
- Job worktrees, runtime state (`.cjig/state/`), and stock setups (`.cjig/setups/`) live under `.cjig/` outside `.git/` with zero `.git/cjig/` files written across `init` through `merge`, transparent `install-hooks` legacy migration, and clean trunk `git status` — eliminates `.git/**` editor write guards; held by `tests/smoke.py` (`test_workflow_evidence_and_paperwork_hash_stability`, `test_worktree_guards_globber_and_dirty_merge`, `test_runtime_under_dot_cjig_lifecycle_and_legacy_migration`).
- Untrusted-clone safety requires `.cjig/state/enabled` to be untracked in git (`git ls-files -- .cjig/state/enabled` empty) before enabling repo scripts — prevents malicious `git add -f .cjig/state/enabled` clones from running code; held by `tests/smoke.py` (`test_untrusted_tracked_enabled_refused_across_cli_and_hooks`).
- Shared `repos.json` round-trips preserve unknown `jig` entry keys and `cjig feedback` leaves reporting repositories clean — enables non-destructive `jig` ↔ `carbon-jig` coexistence; held by `tests/smoke.py` (`test_repos_feedback_and_bidirectional_staging`).
- Unphased scopes, intra-scope `after` DAGs, and `R8` checks block out-of-order opens/gates even when upstream work is unopened — enforces true dependency ordering; held by `tests/smoke.py` (`test_roadmap_unphased_scope_dag_and_r8_unopened`).
