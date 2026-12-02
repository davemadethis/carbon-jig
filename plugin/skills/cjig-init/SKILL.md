---
name: cjig-init
description: Use this skill when the user wants to initialize carbon-jig in a new repository, adopt an existing repository onto carbon-jig, or map systems in .cjig/systems.json.
---

# Initialize or Adopt Carbon Jig

Read `~/.gemini/config/plugins/carbon-jig/templates/cjig/rules/rules-systems.md` and `rules-docs.md` for the target structure.

## Steps

1. **New or small repository (`init`):**
   - Ensure `git init` has been run on the target directory.
   - Run `python3 ~/.gemini/config/plugins/carbon-jig/templates/cjig/cjig.py init --archetype <software|web|desktop|firmware> --risk <R0|R1|R2>`.
   - Fill `AGENTS.md` (`≤40` lines: one-sentence project summary, build/test/lint/run commands), wire `.cjig/scripts/check.sh` and `format.sh`, map initial systems in `.cjig/systems.json` (marking pure cores `"pure": true`), and create initial `docs/<system>.md` pages from `.cjig/templates/page.md`.
   - In TypeScript/JS repositories, include `".cjig"` in `tsconfig*.json` `"exclude"` (and test/linter ignore globs) so trunk checks never traverse open `.cjig/worktrees/<job>` checkouts (`cjig survey` verifies this).
   - Verify `python3 .cjig/cjig.py survey` and `python3 .cjig/cjig.py check` exit `0`, and commit on trunk.

2. **Existing repository with history (`adopt`):**
   - Run `init --no-hooks` in a dry inspect or inspect existing manifests/tests/docs first.
   - Propose the `.cjig/systems.json` map (`page`, `code`, `tests`, `pure`), `AGENTS.md` draft, and `check.sh` quick vs. `--full` split to the owner **before** moving existing docs or installing hooks.
   - On owner approval, apply in clean commits, run `python3 .cjig/cjig.py install-hooks`, and verify `python3 .cjig/cjig.py survey` + `check` exit `0`.
