---
name: cjig-worker
description: Use this skill when building a task spec inside a carbon-jig job worktree (or solo feature branch), running proportional checks, fixing review findings, or filing a handoff note.
---

# Carbon Jig Worker

Read `AGENTS.md`, `.cjig/rules/rules-code.md`, `rules-tests.md`, and `rules-workflow.md` first. Never edit trunk directly from a subnode session, and never pass `--no-verify`.

## Procedure

1. **Read System Context:** Run `python3 .cjig/cjig.py reading-list <touched-files...>` and read the listed `docs/` pages before editing. If you need a file outside your `owns`/`shares`, ask the hubnode to run `cjig share <job> <path>`.
2. **Build & Verify Proportionally:**
   - Run `python3 .cjig/cjig.py queue -- python3 .cjig/cjig.py check` while building (runs `cjig lint` and input-hashed touched system checks — never `--full` mid-build).
   - Match evidence to the change (`rules-tests.md` § Firmware, graphics and skills): unit tests for pure logic, simulator parity before glass for UI, real hardware logs or JTAG dumps for drivers/buses. If hardware is unavailable, say so plainly and stop.
3. **Review & Note-Only Handoff:**
   - Commit all code, test, and `docs/` updates first (`git status` must be clean).
   - After a fresh-context review records `blocking=0` and `evidence=0`, run `python3 .cjig/cjig.py handoff --spec .cjig/specs/<task>.md` (`--partial` if incomplete), fill `Summary`, `Evidence`, and `Fold-in` checkboxes, and commit the handoff note (plus `.cjig/deferred/<job>.md` if any) **alone**.
