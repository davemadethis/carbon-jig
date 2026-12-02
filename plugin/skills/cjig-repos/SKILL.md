---
name: cjig-repos
description: Manage the shared ~/.config/jig/repos.json machine repository registry across carbon-jig and original jig checkouts.
disable-model-invocation: true
---

# Manage Shared Repository Registry (`cjig-repos`)

Invoke **only** when the owner asks to inspect or update the machine repository registry (`$JIG_CONFIG` or `${XDG_CONFIG_HOME:-~/.config}/jig/repos.json`), shared non-destructively between `carbon-jig` and original `jig`.

## Commands

- **List registered checkouts:** `python3 .cjig/cjig.py repos` (prints live `[cjig:<kind>]` / `[jig:<kind>]` status and warns if `carbon-jig` is unregistered so feedback parks in `~/.config/jig/feedback/`).
- **Register checkout:** `python3 .cjig/cjig.py repos add <name> [path]`
- **Add or remove alias:** `python3 .cjig/cjig.py repos alias <name> <alias>` (`--remove` to delete)
- **Rename or remove entry:** `python3 .cjig/cjig.py repos rename <old> <new>` / `python3 .cjig/cjig.py repos remove <name>`
- **Resolve checkout path:** `python3 .cjig/cjig.py repos which <name>`

## Shared-Registry Guardrails

- Never hand-edit `~/.config/jig/repos.json` to strip unknown fields: `cjig repos` preserves all sibling keys (`aliases`, `designer`, `version`, etc.) written by `jig` and computes `kind` live from `.cjig/config.json` or `.jig/process/config.json` / `.jig/config.json`.
- Lookups match case-insensitively across entry names, `aliases`, and checkout `config.json` `name`, and refuse punctuation-only near-misses (`MyApp` vs. `my-app`) rather than guessing; add an explicit alias when two spellings are desired.
