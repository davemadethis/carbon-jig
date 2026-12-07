# AGENTS.md

<!-- Keep under 40 lines. Only what every task needs and cannot infer from reading the code.
     Mechanical rules run in .cjig/scripts/check.sh; full rulesets live in .cjig/rules/;
     repo-specific style lives in .cjig/process.md; product facts live in docs/. -->

## Project
TODO: one sentence — what this builds and what "working" means.
Risk: R0 — personal prototype, single user. Optimize for speed and clarity, not assurance.

## Commands
- build:  `TODO`
- test:   `TODO`
- lint:   `python3 .cjig/cjig.py lint` (plus language linter)
- run:    `TODO`
- check:  `python3 .cjig/cjig.py check` (proportional + input-hashed; Stop hook runs quick `check.sh`). `cjig check --full` runs the complete suite at `cjig gate`, per batch, or before release.
- setup:  `.cjig/scripts/setup.sh` (runs in new worktrees and merges; run after changing dependencies)

## Workflow
- Task bigger than a one-sentence diff → write `.cjig/specs/<task>.md` first. Plan before editing.
- Read `python3 .cjig/cjig.py reading-list <files>` before editing unfamiliar systems; update touched `docs/` pages before handoff.
- Commit often; git hooks run trunk's `.cjig/cjig.py`. Never `--no-verify`.
- Opened jobs always run in a dedicated worker subagent (`cjig brief work <job>`) inside `.cjig/worktrees/<job>` — never inline on trunk.
- Mergeable chunk → `cjig check` passes → separate fresh-context reviewer subagent (`cjig brief review <job>`) → `cjig reviewed` → `cjig handoff` (note-only commit) → `cjig gate` → `cjig merge` (on owner's word).
- Bug reported by owner or 3rd code-blocking review strike → `/cjig-investigator` before editing (`≤3` whys, `[seen]`/`[assumed]`, sibling path).

## Code & Tests
- System boundaries, pure cores (`"pure": true`), errors, bounds, comments (*why*, except hardware bit/register framing), `WORKAROUND:` ledger (`R7`), and firmware rules: `.cjig/rules/rules-code.md`.
- Touched test selection, public-API behavior tests, stateful fakes (never mock internal modules or hardware buses), stock setups, and non-vacuous assertions (`T1`–`T4`): `.cjig/rules/rules-tests.md`.
- System map, page contract, decisions, and workflow rules: `.cjig/rules/rules-systems.md`, `rules-docs.md`, `rules-workflow.md`.
- No new dependencies without naming them and why in the spec.
