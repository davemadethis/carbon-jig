---
name: cjig-investigator
description: Use this skill when investigating a bug reported by the owner or when a job hits its third code-blocking review strike — before writing any fix.
---

# Carbon Jig Bug Investigator

Read `.cjig/rules/rules-workflow.md` and `rules-code.md`. Never patch code before completing the four investigation steps below.

## Investigation Protocol

1. **Ask Why (`≤3` levels, `≤180` chars each):** Trace from observed symptom to structural root cause.
2. **Tag Every Given (`[seen]` vs. `[assumed]`):** List each fact your diagnosis rests on. Convert every load-bearing `[assumed]` claim into `[seen]` via a minimal read, log, trace, or reproduction test before proposing a fix.
3. **Look One Layer Up (Sibling Path):** Find a sibling module or path in the codebase that handles an analogous case cleanly. Prefer making the broken path look like the healthy sibling over bolting a special-case patch onto the symptom.
4. **Correction vs. Workaround Spec:**
   - State plainly whether the change fixes the root cause or adds a bounded `WORKAROUND:` (`R7`).
   - Write `.cjig/specs/bug-<slug>.md` (adding `Bug-for: <job>` on its own line when triggered by strike 3), filling `Done when` (proving the original symptom is gone) and `Alternatives considered` (`[seen]` tags).
   - Present findings to the owner before editing production code when rescuing a 3-strike job.
