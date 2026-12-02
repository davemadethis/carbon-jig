# Plugin

The `plugin/` directory packages Carbon Jig as a native Antigravity plugin (`plugin.json`, `hooks.json`, `hooks/`, `skills/`, `templates/`, and `assets/logo.svg`).

## Lifecycle Hooks

`plugin/hooks.json` registers four synchronous command hooks executed only inside opted-in checkouts carrying `.git/cjig/enabled`:

- `session_start.py` (`SessionStart`): reads `cwd` / `workspacePaths` from stdin JSON and injects a concise `systemMessage` when entering a job worktree or an active trunk hubnode.
- `pre_tool_guard.py` (`PreToolUse` on `run_command`): blocks `git commit --no-verify` / `-n` with `{"decision": "deny"}`.
- `post_edit_format.py` (`PostToolUse` on file writes/edits): runs `.cjig/scripts/format.sh` silently and emits `{}`.
- `stop_check.py` (`Stop`): checks `terminationReason == "NO_TOOL_CALL"` and `not continuationActive`, caches passing git tree hashes, and returns `{"decision": "continue"}` with failure output if quick `check.sh` fails.

## Skills and Seed Templates

`plugin/skills/` exposes six workflow skills (`cjig-init`, `cjig-hub`, `cjig-worker`, `cjig-reviewer`, `cjig-investigator`, `cjig-hardware`) and five embedded/platform skills (`firmware-esp-idf`, `firmware-zephyr`, `firmware-c-seam`, `firmware-elf-ksf`, `firmware-drivers-boot`) via progressive disclosure without copying skill files into target repositories. `plugin/templates/` holds `plugin/templates/AGENTS.md`, rulesets, check scripts, and `elf_ksf_check.py`.

## Talks to

- `engine` — invokes `.cjig/cjig.py` and `.cjig/scripts/` inside opted-in repositories.

## Invariants

- Un-enabled repositories (missing `.git/cjig/enabled`) never execute repo scripts from `PostToolUse` or `Stop` hooks — prevents untrusted cloned repos from running code via plugin hooks; held by `tests/smoke.py` (`test_antigravity_hooks_opt_in_and_loop_guard`).
- `Stop` hook immediately allows termination whenever `continuationActive` is `true` — prevents infinite continuation loops; held by `tests/smoke.py` (`test_antigravity_hooks_opt_in_and_loop_guard`).
