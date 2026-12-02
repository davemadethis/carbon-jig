# Engine

The `cjig` engine (`src/cjig/`, compiled by `scripts/build_cjig.py` into `.cjig/cjig.py`) is the zero-dependency stdlib-Python CLI and trunk git-hook runner that coordinates worktrees, checks system boundaries, and records content-addressed reviews and test runs.

## Core and Board State

`src/cjig/core.py` resolves the active worktree, the main trunk checkout, and the shared git common directory. Pre-commit hooks execute trunk's committed `.cjig/cjig.py` (`git show <trunk>:.cjig/cjig.py`) so no branch can weaken the rules judging it. `Code-Hunk-Hash` hashes non-paperwork diffs against trunk, while system input hashes cover each system's `code`, transitive `depends`, `tests`, and check harness.

## Rules and Code/Test Lint

`src/cjig/rules_engine.py` checks commit-time coordination and record invariants (`R1`–`R8`, `D1`–`D4`, `F1`), plus note-only handoff commit purity. `src/cjig/code_test_lint.py` enforces system private-helper boundaries and `"pure": true` import purity across Python, TypeScript/JS, and C/C++ (`C1`), complete system and test mapping (`C2`, `T2`), non-vacuous test assertions and no `#include "*.c"` (`T1`), shared stamp imports (`T3`), and assertion-shrink handoff flags (`T4`).

## Workflow and Queue

`src/cjig/workflow.py` drives `init`, `open`, `share`, `catch-up`, `queue`, `check`, `reviewed`, `ruled`, `handoff`, `gate`, `merge`, `status`, `next`, and `brief`. `cjig queue` coordinates machine-wide OS `flock` slots and exports `CJIG_QUEUE_WIDTH`.

## Talks to

- `plugin` — ships the compiled `cjig.py` inside `plugin/templates/cjig/cjig.py` and runs quick checks from Antigravity lifecycle hooks.

## Invariants

- Compiled `plugin/templates/cjig/cjig.py` and `.cjig/cjig.py` match `src/cjig/*.py` byte-for-byte — prevents drift between modular source and shipped hook runner; held by `scripts/build_cjig.py --check`.
- Paperwork and documentation commits leave `Code-Hunk-Hash` unchanged — eliminates redundant re-reviews and full re-checks; held by `tests/smoke.py` (`test_workflow_evidence_and_paperwork_hash_stability`).
- `WORKAROUND:` comments in code and `.cjig/workarounds/` records move together while `R0` inline linter disables pass untouched — tracks behavioral debt without lint noise; held by `tests/smoke.py` (`test_r7_workaround_and_r0_inline_disable`).
