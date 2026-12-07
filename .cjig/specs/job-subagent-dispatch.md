# job-subagent-dispatch: always dispatch opened jobs to a worker subagent and reviews to a fresh reviewer subagent

Scope: No phase
After:

## Intent
Today `cjig open <job>` creates the `.cjig/worktrees/<job>` worktree and registers `.cjig/jobs.json`, while `cjig-hub` only gives an explicit `invoke_subagent` call for reviewers—leaving worker execution ambiguous between inline hubnode work, a manual separate session, or a subagent.

Update `carbon-jig`'s engine briefs/output, workflow skills, rules, and docs so that:
1. **Every opened job always runs in a dedicated worker subagent** (`invoke_subagent(TypeName="self", Role="cjig Worker: <job>", Prompt=<brief>)`) working exclusively inside `.cjig/worktrees/<job>`.
2. **Every review always runs in a separate, fresh-context reviewer subagent** (`invoke_subagent(TypeName="self", Role="cjig Reviewer: <job>", Prompt=<brief>)`)—never reusing the worker subagent's conversation and never reviewing inline—preserving the fresh-context adversarial review design.

## Done when
- [ ] `src/cjig/workflow.py` (`cmd_open`) prints the worker subagent dispatch next step (`cjig brief work <job>` + `invoke_subagent(TypeName="self", Role="cjig Worker: <job>", ...)`) after opening a job worktree.
- [ ] `src/cjig/workflow.py` (`cmd_brief`) emits self-contained subagent prompts:
  - `brief work <job>` explicitly instructs the worker subagent to operate exclusively inside `{wt}`, never touch trunk, and report back to the hubnode for a separate fresh-context review (never self-reviewing).
  - `brief review <job>` explicitly frames a separate fresh-context reviewer subagent that reads only `git diff <trunk>...HEAD` in `{wt}`, the spec, `AGENTS.md`, and `.cjig/rules/`.
  - `brief investigate <job>` frames an investigator subagent in `{wt}`.
- [ ] `src/cjig/workflow.py` (`cmd_next`) references worker subagent / fresh reviewer subagent dispatch in its next-step hints.
- [ ] `plugin/skills/cjig-hub/SKILL.md` mandates launching a worker subagent via `invoke_subagent` immediately after `cjig open` + committing `.cjig/jobs.json` (never building job work inline on trunk/hubnode), reusing that worker via `send_message` for fix rounds, and always spawning a **new** fresh-context reviewer subagent via `invoke_subagent` for reviews.
- [ ] `plugin/skills/cjig-worker/SKILL.md` and `plugin/skills/cjig-reviewer/SKILL.md` reflect the worker-subagent and fresh-context reviewer-subagent roles cleanly.
- [ ] `plugin/templates/cjig/rules/rules-workflow.md` and `.cjig/rules/rules-workflow.md` are updated identically under `## Nodes and roles` to specify that jobs always open in a worker subagent and reviews always run in a separate fresh-context reviewer subagent, and `plugin/templates/AGENTS.md` matches.
- [ ] `docs/engine.md` and `docs/plugin.md` reflect the updated dispatch contract without leaking plans or process commands (`D1`/`D2`).
- [ ] `python3 scripts/build_cjig.py` rebuilds `.cjig/cjig.py` and `plugin/templates/cjig/cjig.py` with `python3 scripts/build_cjig.py --check` passing cleanly.
- [ ] `tests/smoke.py` includes throwaway-repo assertions verifying `cjig open` output, `cjig brief work|review|investigate` prompts, `cjig next` hints, and plugin skill/rule parity for worker + fresh-reviewer subagent dispatch.
- [ ] `python3 .cjig/cjig.py check --full` passes (or, if run on a host without POSIX `fcntl`, verified via WSL/Linux or documented with exact output).

## Out of scope
- Replacing `.cjig/worktrees/<job>` with Antigravity's `Workspace="share"` / `"branch"` parameter (keep `cjig.py`'s existing worktree layout and `R1`–`R5` ownership hooks).
- Calling Antigravity's `/swarm` tool or `ConversationService` HTTP API directly from `cjig.py` (keep `cjig.py` zero-dependency and runtime-agnostic).
- Windows `fcntl` portability in `cjig queue`.

## Touches
- `src/cjig/workflow.py`
- `plugin/skills/cjig-hub/SKILL.md`
- `plugin/skills/cjig-worker/SKILL.md`
- `plugin/skills/cjig-reviewer/SKILL.md`
- `plugin/templates/cjig/rules/rules-workflow.md`
- `plugin/templates/AGENTS.md`
- `plugin/templates/cjig/cjig.py` (generated via `scripts/build_cjig.py`)
- `.cjig/rules/rules-workflow.md`
- `.cjig/cjig.py` (generated via `scripts/build_cjig.py`)
- `docs/engine.md`
- `docs/plugin.md`
- `tests/smoke.py`

## Alternatives considered
- Have `cjig open` invoke Antigravity's `ConversationService` HTTP endpoint directly — rejected because `ConversationService` creates top-level conversations rather than nested subagents in the Subagents pane, and would couple the zero-dependency CLI engine to Antigravity's local HTTP server. `[seen]`
- Reuse the worker subagent to run its own review — rejected because adversarial review requires a fresh context window that never saw the builder's reasoning. `[seen]`
- Switch subagents to Antigravity's `Workspace="share"` mode — rejected because `cjig` already manages deterministic `.cjig/worktrees/<job>` paths registered in `.cjig/jobs.json` with `R1`–`R5` trunk hooks and `session_start.py` detection. `[seen]`
