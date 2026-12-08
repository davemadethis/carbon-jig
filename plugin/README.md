# Carbon Jig (`carbon-jig`)

Lightweight deterministic engineering harness for Antigravity and CLI workflows.

## What It Bundles
- **Decision Panel MCP App (`mcp_config.json`, `mcp/`, `rules/AGENTS.md`):** Unified interactive button panel (`present_decisions`) for end-of-turn questions and proposed paths forward, with per-item `Elaborate` (expanded context next turn), `Hold` (persistent held list), and `Other` (custom text box).
- **Lifecycle Hooks (`hooks.json`):** Opt-in (`install-hooks` untracked `.cjig/state/enabled`) `SessionStart` role and staging/feedback orientation, `PreToolUse` `--no-verify` guard, `PostToolUse` formatter, and tree-hash-cached `Stop` quick check (`.cjig/state/stop_cache.json`).
- **Workflow Skills (`skills/cjig-*`):** `cjig-init`, `cjig-hub`, `cjig-worker`, `cjig-reviewer`, `cjig-investigator`, `cjig-hardware`, `cjig-feedback`, `cjig-fix`, `cjig-repos`, and `cjig-stage`.
- **Firmware & Platform Skills (`skills/firmware-*`):** `firmware-esp-idf`, `firmware-zephyr`, `firmware-c-seam`, `firmware-elf-ksf`, and `firmware-drivers-boot`.
- **Repo Seed (`templates/`):** Single-file stdlib `.cjig/cjig.py` + `25 / 25` `rules-code.md`, `rules-tests.md`, `rules-systems.md`, `rules-docs.md`, and `rules-workflow.md`.
