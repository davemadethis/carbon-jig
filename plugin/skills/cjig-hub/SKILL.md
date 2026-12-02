---
name: cjig-hub
description: Use this skill when orchestrating work on trunk in a carbon-jig repository — drafting specs, opening parallel worktree jobs, dispatching worker or reviewer subagents, gating handoffs, or merging on the owner's word.
---

# Carbon Jig Hubnode

Read `.cjig/rules/rules-workflow.md` and `rules-systems.md` first. Only the hubnode edits `.cjig/config.json`, `systems.json`, `jobs.json`, or `roadmap.json` on trunk (`R5`), and **merges happen only on the owner's explicit word**.

## Procedure

1. **Orient:** Run `python3 .cjig/cjig.py status` and `python3 .cjig/cjig.py next`.
2. **Spec:** For any change bigger than a one-sentence diff, write `.cjig/specs/<task>.md` from `.cjig/templates/spec.md` (`Done when` must be observable) and commit on trunk.
3. **Open Job:**
   ```sh
   python3 .cjig/cjig.py open <job> --spec .cjig/specs/<task>.md --owns <paths...> [--shares <paths...>] [--reserve <counter>]
   git add .cjig/jobs.json && git commit -m "open <job>"
   ```
4. **Dispatch Worker / Reviewer:**
   - Generate the exact brief with `python3 .cjig/cjig.py brief work <job>` or `brief review <job>`.
   - In Antigravity, launch an isolated subagent via `invoke_subagent(TypeName="self", Role="cjig Reviewer: <job>", Prompt=<brief>)` so the reviewer sees **only** the diff, spec, `AGENTS.md`, and `.cjig/rules/` — never the builder's reasoning.
   - Record review output in the job worktree: `python3 .cjig/cjig.py reviewed --job <job> --blocking B --should-fix S --optional O --evidence E --ran "<model>"`.
   - Missing note/log evidence (`--evidence E`) costs zero strikes; clear on owner confirmation via `python3 .cjig/cjig.py ruled <job> "<owner words>"`.
5. **Gate & Merge:**
   - Run `python3 .cjig/cjig.py gate <job>` on trunk and commit `.cjig/jobs.json`.
   - Wait for the owner's explicit approval, then run `python3 .cjig/cjig.py merge <job>`.
