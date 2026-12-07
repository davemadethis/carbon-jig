---
name: cjig-hub
description: Use this skill when orchestrating work on trunk in a carbon-jig repository — drafting specs, managing roadmaps and staged items, opening parallel worktree jobs, dispatching worker or reviewer subagents, gating handoffs, or merging on the owner's word.
---

# Carbon Jig Hubnode

Read `.cjig/rules/rules-workflow.md` and `rules-systems.md` first. Only the hubnode edits `.cjig/config.json`, `systems.json`, `jobs.json`, or `roadmap.json` on trunk (`R5`), and **merges happen only on the owner's explicit word**.

## Procedure

1. **Orient, Staging & Feedback:**
   - Run `python3 .cjig/cjig.py status` and `python3 .cjig/cjig.py next` (plus `python3 .cjig/cjig.py staging` and `roadmap` when items are waiting).
   - In the `carbon-jig` repository, activate `cjig-fix` whenever untriaged `kind: feedback` reports are waiting.
   - Hold multi-spec staged batches in `.cjig/roadmap.json` via `python3 .cjig/cjig.py roadmap hold "No phase/<scope>" staged:<file>...`, place unphased scopes into existing phases via `cjig roadmap place <scope> <phase>`, and resolve ready upstream staged items via `cjig staging resolve <file>`.

2. **Spec:**
   - For any change bigger than a one-sentence diff, write `.cjig/specs/<task>.md` from `.cjig/templates/spec.md` (`Done when` must be observable; `Scope:` stays synced with `.cjig/roadmap.json` when held) and commit on trunk.

3. **Open Job & Dispatch Worker Subagent:**
   ```sh
   python3 .cjig/cjig.py open <job> --spec .cjig/specs/<task>.md --owns <paths...> [--shares <paths...>] [--reserve <counter>] [--worktree <path>]
   git add .cjig/jobs.json && git commit -m "open <job>"
   ```
   Job worktrees default to `.cjig/worktrees/<job>` outside `.git/` (`R8` blocks opening or gating while upstream `after` specs/scopes/phases remain unmerged).
   - Immediately after committing `.cjig/jobs.json`, generate the worker brief (`python3 .cjig/cjig.py brief work <job>`) and **always** launch a dedicated worker subagent via `invoke_subagent(TypeName="self", Role="cjig Worker: <job>", Prompt=<brief>)`.
   - **Never** build an opened job's work inline on the hubnode/trunk checkout. Reuse the existing worker subagent via `send_message` for fix rounds, shared-path grants, or handoff completion.

4. **Dispatch Fresh-Context Reviewer Subagent:**
   - Once the worker reports a clean commit on branch `<job>`, generate the review brief (`python3 .cjig/cjig.py brief review <job>`) and **always** launch a **new**, separate fresh-context reviewer subagent via `invoke_subagent(TypeName="self", Role="cjig Reviewer: <job>", Prompt=<brief>)`.
   - Never reuse the worker subagent's conversation and never review inline — the reviewer must see **only** `git diff <trunk>...HEAD` in `.cjig/worktrees/<job>`, the spec, `AGENTS.md`, and `.cjig/rules/`.
   - Record review output in the job worktree: `python3 .cjig/cjig.py reviewed --job <job> --blocking B --should-fix S --optional O --evidence E --ran "<model>"`.
   - Missing note/log evidence (`--evidence E`) costs zero strikes; clear on owner confirmation via `python3 .cjig/cjig.py ruled <job> "<owner words>"`.
   - If `blocking > 0`, message the existing worker subagent via `send_message` to fix and commit, then spawn a new fresh-context reviewer subagent for the re-review.

5. **Gate & Merge:**
   - Run `python3 .cjig/cjig.py gate <job>` on trunk and commit `.cjig/jobs.json`.
   - Wait for the owner's explicit approval, then run `python3 .cjig/cjig.py merge <job>`.
