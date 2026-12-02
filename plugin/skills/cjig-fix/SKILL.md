---
name: cjig-fix
description: Triage, investigate, filter for generality, and resolve or drop incoming tool feedback reports on trunk in the carbon-jig repository.
---

# Carbon Jig Feedback Triage (`cjig-fix`)

Runs **only** on trunk inside the `carbon-jig` repository (refuse elsewhere; outside `carbon-jig`, `cjig staging resolve <report>` forwards reports to `carbon-jig`).

## Procedure

1. **Inventory & Group:**
   Run `python3 .cjig/cjig.py staging` (which surfaces both `.cjig/staging/*.md` and matching `~/.config/jig/feedback/*.md` reports). Read every `kind: feedback` report and group issues sharing one root cause (a multi-issue report may belong to multiple groups).

2. **Investigate Locally (`cjig-investigator`):**
   For each root-cause group, inspect `src/cjig/`, `plugin/`, and `.cjig/rules/`. Treat reporter claims as `[assumed]` until verified in `carbon-jig` (`[seen]`), and check `cjig_version` / `jig_version` in case an issue was already fixed on trunk.

3. **`General?` Filter (Before Writing Any Spec):**
   Ask whether fixing this helps another ordinary repository (`standalone`, `para`, or `meta`) using `carbon-jig` according to its rulesets, versus overfitting to one repository's custom preference or intentional rule bypass.

4. **Execute One of Five Decisions (Print One-Line Reason Immediately Per Group):**
   Drops write no git commit, so printed reasons are how the owner overrules a call:
   - **Too specific (`General?` = no):** `python3 .cjig/cjig.py staging drop <file> --reason "<what cjig promises + how reporting repo meets its custom need>"`.
   - **Correction:** Commit `.cjig/specs/<slug>.md` on trunk carrying `Source: <source> (staged as <file name>): <symptom>` for every report in the group, resolve any `Touches` overlaps with waiting specs (`Kept separate from .cjig/specs/<other>.md: <reason>` or consolidate), then run `python3 .cjig/cjig.py staging resolve <file>`.
   - **Workaround for one repo:** `python3 .cjig/cjig.py staging drop <file> --reason "<why + what reporting repo should do instead>"`.
   - **Already fixed:** `python3 .cjig/cjig.py staging drop <file> --reason "fixed in <commit>"`.
   - **Can't reproduce:** Keep staged, state what is missing to reproduce, and record triage state via `python3 .cjig/cjig.py staging --conclude <file> --about "<what is missing>"` so `cjig next` presents the owner choice (`drop` vs. keep waiting) instead of re-triaging in a loop.
