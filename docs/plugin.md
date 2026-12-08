# Plugin

The `plugin/` directory packages Carbon Jig as a native Antigravity plugin (`plugin.json`, `hooks.json`, `hooks/`, `mcp_config.json`, `mcp/`, `rules/`, `skills/`, `templates/`, and `assets/logo.svg`).

## Lifecycle Hooks

`plugin/hooks.json` registers four synchronous command hooks sharing `plugin/hooks/_common.py` and executed only inside opted-in checkouts carrying an exact-case, symlink/submodule-free, untracked `<main_top>/.cjig/state/enabled` marker (`git -C <main_top> ls-files --stage -z -- ":(icase).cjig" ...` clean, falling back to legacy `<common_git_dir>/cjig/enabled` only on unmigrated checkouts):

- `session_start.py` (`SessionStart`): reads `cwd` / `workspacePaths` from stdin JSON, resolves `<main_top>` across linked worktrees (`git worktree list --porcelain`), reads `<main_top>/.cjig/state/triage.json` (with legacy `<common_git_dir>/cjig/triage.json` fallback), and injects a concise `systemMessage` when entering a job worktree (`.cjig/worktrees/<job>`) or an active trunk hubnode with open jobs, staged files, or waiting `~/.config/jig/feedback` reports (pointing `carbon-jig` trunk sessions at `cjig-fix` for untriaged feedback and surfacing `concluded` triage items).
- `pre_tool_guard.py` (`PreToolUse` on `run_command`): blocks `git commit --no-verify` / `-n` with `{"decision": "deny"}`.
- `post_edit_format.py` (`PostToolUse` on file writes/edits): runs `.cjig/scripts/format.sh` silently and emits `{}`.
- `stop_check.py` (`Stop`): checks `terminationReason == "NO_TOOL_CALL"` and `not continuationActive`, re-reads and atomically updates passing git working-tree hashes per checkout in `<main_top>/.cjig/state/stop_cache.json`, and returns `{"decision": "continue"}` with failure output if quick `check.sh` fails.

## Decision Panel MCP App and Rule

`plugin/mcp_config.json` launches `plugin/mcp/cjig_ui_server.py`, a zero-dependency stdlib-Python MCP App server serving `ui://cjig/decision-panel.html` (`plugin/mcp/cjig_panel.html`, MIME `text/html;profile=mcp-app`) alongside `present_decisions`, `open_decisions_pane`, `get_decision_panel_state`, `save_decision_draft`, and `submit_decisions`. While the plugin is enabled, `plugin/rules/AGENTS.md` directs turns ending with questions or proposed paths forward into one unified button panel where every item — new, elaborated with expanded context, or carried in the held list — offers concrete choices plus `Elaborate`, `Hold`, and a per-item `Other` text box.

## Skills and Seed Templates

`plugin/skills/` exposes ten workflow skills (`cjig-init`, `cjig-hub`, `cjig-worker`, `cjig-reviewer`, `cjig-investigator`, `cjig-hardware`, `cjig-feedback`, `cjig-fix`, `cjig-repos`, `cjig-stage`) and five embedded/platform skills (`firmware-esp-idf`, `firmware-zephyr`, `firmware-c-seam`, `firmware-elf-ksf`, `firmware-drivers-boot`) via progressive disclosure without copying skill files into target repositories. `cjig-hub`, `cjig-worker`, and `cjig-reviewer` enforce isolated subagent dispatch: opened jobs execute exclusively in dedicated worker subagents inside `.cjig/worktrees/<job>`, and reviews execute in separate fresh-context reviewer subagents. Owner-only skills (`cjig-feedback` and `cjig-repos`) carry `disable-model-invocation: true`. `plugin/templates/` holds `plugin/templates/AGENTS.md`, rulesets, check scripts, scoped `.cjig/{worktrees,state,setups}/.gitignore` guards, and `elf_ksf_check.py`.

## Talks to

- `engine` — invokes `.cjig/cjig.py` and `.cjig/scripts/` inside opted-in repositories and shares `<main_top>/.cjig/state/`.

## Invariants

- Un-enabled repositories (missing untracked `.cjig/state/enabled`, or carrying a force-tracked exact or case-folded `git add -f .cjig/state/enabled` / `.cjig/state/Enabled`) never execute repo scripts or emit orientation messages from `SessionStart`, `PostToolUse`, or `Stop` hooks — prevents untrusted cloned repos from running code via plugin hooks; held by `tests/smoke.py` (`test_antigravity_hooks_opt_in_and_loop_guard`, `test_untrusted_tracked_enabled_refused_across_cli_and_hooks`).
- `Stop` hook immediately allows termination whenever `continuationActive` is `true` — prevents infinite continuation loops; held by `tests/smoke.py` (`test_antigravity_hooks_opt_in_and_loop_guard`).
- Decision panel persists held items across turns while dropping answered/`Other` items and keeping `Elaborate`, `Hold`, and `Other` on every item — prevents lost deferred decisions; held by `tests/smoke.py` (`test_mcp_decision_ui_server_and_state_machine`).
