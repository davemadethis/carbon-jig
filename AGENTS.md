# AGENTS.md

## Project
carbon-jig: a native Antigravity plugin (`plugin/`) plus a single-file stdlib-Python repository & worktree harness (`.cjig/cjig.py`) for building software, web, desktop, and firmware repositories with AI agents. Working = `python3 .cjig/cjig.py check --full` passes, `scripts/build_cjig.py --check` holds, and `install.sh` installs cleanly into Antigravity.
Risk: R0 — personal harness and standards suite. Optimize for clarity, speed, and zero false-positive friction.

## Commands
- build:  `python3 scripts/build_cjig.py` (compiles `src/cjig/*.py` into `plugin/templates/cjig/cjig.py` and `.cjig/cjig.py`)
- test:   `python3 -m unittest discover -s tests -p 'smoke.py'`
- lint:   `python3 .cjig/cjig.py lint`
- install: `./install.sh` (installs `plugin/` to `~/.gemini/config/plugins/carbon-jig`)
- check:  `python3 .cjig/cjig.py check` (quick: bundle sync + lint); `python3 .cjig/cjig.py check --full` (runs full throwaway-repo smoke suite)

## Workflow
- Edit `src/cjig/*.py` and `plugin/`; rebuild `.cjig/cjig.py` via `python3 scripts/build_cjig.py`. Never hand-edit compiled `cjig.py`.
- Task bigger than a one-sentence diff → write `.cjig/specs/<task>.md` first.
- Every new rule or hook in `src/cjig/` ships with both a passing and a refused throwaway-repo case in `tests/smoke.py`.
- Keep `plugin/templates/` completely generic — zero names or remnants of specific adopting repositories.

## Code & Tests
- System map, pure-core boundaries (`C1`), test honesty (`T1`–`T4`), descriptive `docs/` contract (`D1`–`D2`), and content-addressed review/check workflows: `.cjig/rules/`.
- Full `25 / 25` normative rationale and empirical citations live in `ref/enforcing_coding_standards.md` and `ref/testing_standards.md`.
