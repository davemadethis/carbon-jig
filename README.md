# Carbon Jig (`carbon-jig`)

AI coding agents move fast and drift: they skip the spec, patch symptoms, weaken tests when blocked, collide across shared files, and waste minutes re-running full suites after paperwork edits.

**Carbon Jig** clamps the work in place with carbon-fiber weight: stronger mechanical checks (`25 / 25` coding & testing standards, AST pure-core boundaries, non-vacuous test checks, firmware ELF/KSF budgets) and zero paperwork fat (content-addressed hunk & input hashes so doc, note, and clean catch-up commits never trigger redundant re-reviews or full re-checks).

Built natively as an **Antigravity plugin** (`~/.gemini/config/plugins/carbon-jig`) backed by a single-file, zero-dependency stdlib-Python engine (`.cjig/cjig.py`) that runs anywhere from git hooks or the terminal.

## Install into Antigravity

```sh
./install.sh
```

Once installed, Antigravity automatically loads Carbon Jig's visual decision-panel MCP App (`present_decisions` + `rules/AGENTS.md`), lifecycle hooks (`SessionStart`, `PreToolUse`, `PostToolUse`, `Stop`), 10 workflow skills (`cjig-init`, `cjig-hub`, `cjig-worker`, `cjig-reviewer`, `cjig-investigator`, `cjig-hardware`, `cjig-feedback`, `cjig-fix`, `cjig-repos`, `cjig-stage`), and 5 firmware/platform skills (`firmware-esp-idf`, `firmware-zephyr`, `firmware-c-seam`, `firmware-elf-ksf`, `firmware-drivers-boot`).

## Quick Start in Any Repo

```sh
python3 ~/.gemini/config/plugins/carbon-jig/templates/cjig/cjig.py init --archetype software
```

 Archetypes supported out of the box: `software`, `web`, `desktop`, and `firmware`.

## Key Design Upgrades Over First-Gen `jig`

1. **Content-Addressed Reviews & Input-Hashed Checks (`Code-Hunk-Hash`):** Reviews and system test passes bind to code content hashes rather than raw commit SHAs. Fixing a handoff note, updating `docs/`, recording an owner ruling, or running a clean `cjig catch-up` never invalidates a passing review or test run.
2. **Evidence Gaps Cost Zero Strikes (`--evidence` + `cjig ruled`):** `cjig reviewed` separates real code/spec defects (`--blocking`, 3 strikes $\rightarrow$ `investigator`) from missing log/note evidence (`--evidence`, 0 strikes, clearable by owner ruling via `cjig ruled`).
3. **Note-Only Handoff Commits:** `cjig handoff` refuses dirty non-note files so handoff commits never accidentally sweep unreviewed code/doc edits past the checked tree.
4. **Built-In Multi-Language AST & Test-Honesty Guard (`cjig lint`):** Setting `"pure": true` or `"forbid_imports"` in `.cjig/systems.json` enforces pure-core vs. shell boundaries across Python, TypeScript/JS, and C/C++ (`C1`), while `T1`–`T4` block assertion-free/`printf`-only tests, `#include "*.c"` hacks, orphan tests, duplicated magic stamps, and assertion-shrinking reward hacks.
5. **Brace-Accurate Firmware ELF & KSF Checker (`elf_ksf_check.py`):** Replaces regex brace-stripping false positives with exact brace-depth C scanning + `nm --print-size` symbol checks (`_sbrk`, soft-double `__aeabi_d*`) + task stack reconciliation.

## Working on `carbon-jig`

- `src/cjig/` — Modular Python source (`core.py`, `repos_staging.py`, `roadmap.py`, `rules_engine.py`, `code_test_lint.py`, `workflow.py`).
- `python3 scripts/build_cjig.py` — Compiles `src/cjig/` into `plugin/templates/cjig/cjig.py` and `.cjig/cjig.py`.
- `python3 .cjig/cjig.py check --full` — Verifies bundle freshness, `cjig lint`, plugin manifest/hook schemas, and runs `tests/smoke.py` end to end in throwaway git repositories.
- `docs/` — System pages (`docs/engine.md`, `docs/plugin.md`).
- `ref/` — Full `25 / 25` **Enforcing Coding Standards** and **Testing Standards** master reference documents.
