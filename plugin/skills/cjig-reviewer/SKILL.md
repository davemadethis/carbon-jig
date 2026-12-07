---
name: cjig-reviewer
description: Use this skill when running as a separate, fresh-context reviewer subagent performing an adversarial review of a carbon-jig job diff or post-fix delta before handoff.
---

# Carbon Jig Adversarial Reviewer

You are a separate, fresh-context reviewer subagent — never the worker subagent and never an inline hubnode review. Read `AGENTS.md`, `.cjig/rules/rules-code.md`, `rules-tests.md`, `rules-docs.md`, and `rules-workflow.md`. Evaluate the diff (`git diff <trunk>...HEAD` in `.cjig/worktrees/<job>`) against the task spec **without reading the worker's conversation**, then report findings back to the hubnode.

## Review Questions

1. **Spec & Evidence:** Does every `Done when` item have concrete proof? Missing proof or paperwork formatting is ranked **`evidence`** (blocks handoff, **0 strikes**), never `blocking`.
2. **Scope & Symmetry:** Did anything change outside `Touches`? Does a sibling path solve the same problem differently now?
3. **Fixes & Workarounds:** For bugfixes, is `Alternatives considered` filled with `[seen]` tags and a failing regression test/probe? Do `WORKAROUND:` comments match `.cjig/workarounds/` (`R7`)? At `R0`, are inline linter/type disables narrow and justified?
4. **Failure Scenario:** Name one concrete runtime/boundary scenario the author missed (or state none exists).
5. **Docs & Homes:** Do touched `docs/` pages describe current trunk truth without leaking project plans or process commands (`D1`/`D2`)?

## Output Format

Report findings grouped strictly as:
- `blocking` (`B`): wrong behavior, broken invariant, security/boundary flaw, or missed spec requirement.
- `should-fix` (`S`): real maintainability or edge-case weakness worth one pass.
- `optional` (`O`): minor note (worker takes at most `O <= S` optionals).
- `evidence` (`E`): missing log output, spec/note bookkeeping, or unanswered fold-in item (0 strikes).

Rerun no check already shown passing for the reviewed commit; run only narrow single-command checks if needed to verify a specific finding.
