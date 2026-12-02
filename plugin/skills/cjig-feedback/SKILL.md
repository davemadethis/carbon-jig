---
name: cjig-feedback
description: Owner-triggered investigation and filing of carbon-jig harness, rule, hook, or skill bugs back to carbon-jig (or jig) without dirtying the reporting repository.
disable-model-invocation: true
---

# File Investigated Carbon Jig Feedback

Invoke **only** when the owner explicitly asks to file feedback on `carbon-jig` (or `jig`). When a session hits a defect in `.cjig/cjig.py`, `.cjig/rules/`, hooks, or a skill on its own, state what broke and stop: never start feedback autonomously, never edit `.cjig/cjig.py` or `.cjig/rules/`, never add a `WORKAROUND:` comment for `cjig`, and never commit or leave untracked files in the reporting repository (if a job is blocked, ask the hubnode to park it).

## Procedure

1. **Investigate the Tool (`cjig-investigator`):**
   Point `cjig-investigator` at `.cjig/cjig.py`, `.cjig/rules/`, hook output, and the skill involved. Write one section per distinct issue with all five investigator steps:
   - **Why (`≤3` levels, `<180` chars each):** Trace from observed symptom to root cause in `cjig`.
   - **Givens (`[seen]` / `[assumed]`):** Tag every claim; convert load-bearing assumptions to `[seen]` from `.cjig/cjig.py` lines and command output.
   - **One layer up:** Name a working sibling path in `cjig` (or note none exists).
   - **Workaround or correction:** State whether `carbon-jig` needs a root-cause fix or a bounded workaround.
   - **Proposed Spec:** `Intent`, observable `Done when` the plugin owner can verify in throwaway repos, and `Alternatives considered`.

2. **File via `cjig feedback` (Zero Dirty Files in Reporting Repo):**
   Pipe the Markdown body directly on stdin so no temporary file is written inside the reporting repository:
   ```sh
   python3 .cjig/cjig.py feedback \
     --slug <short-kebab-slug> \
     --source "<repo session / YYYY-MM-DD / owner>" \
     --body-file - <<'EOF'
   # <issue title>
   ...
   EOF
   ```
   `cjig feedback` stamps `from` + `cjig_version` (`git hash-object .cjig/cjig.py`[:12]), validates headers via `read_staged`, avoids filename collisions (`feedback-<from>-<YYYY-MM-DD>-<slug>.md`), and writes directly into `<carbon-jig>/.cjig/staging/` when registered in `~/.config/jig/repos.json` — or `~/.config/jig/feedback/` (never `/tmp/`) when unregistered.

3. **Confirm Clean Tree:**
   Verify `git status --porcelain` in the reporting repository is unchanged and report the written destination path to the owner.
