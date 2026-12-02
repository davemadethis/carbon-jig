---
name: cjig-hardware
description: Use this skill when specifying a hardware board or PCB into docs/, hashing component datasheets, checking pinouts/configs against firmware source, or registering a board in .cjig/systems.json.
---

# Carbon Jig Hardware Board Specifier

Read `.cjig/rules/rules-docs.md` (Boards and datasheets) and `rules-code.md` (Firmware). Never generate a board page from firmware source code alone — a page copied from code matches bugs in the code.

## Procedure

1. **Collect External Source:** Require a vendor spec sheet, schematic/KiCad `.kicad_sch`/`.kicad_pcb` file, or BOM from the owner. Save vendor PDFs to `docs/<board>/datasheets/` (recording relative link, source URL, date, and 12-char `shasum -a 256` prefix). Check `reference_files` (`commit` | `ignore`) in `.cjig/config.json`, asking the owner once if unset.
2. **Draft Board Page:** Copy `.cjig/templates/hardware.md` to `docs/<board>/<board>.md` (or `docs/<board>.md` if no companion files exist yet). Mark parts `no` under `Verified` until driven on physical hardware.
3. **Diff Against Code:** Compare the external hardware definition against `sdkconfig*`, `Kconfig*`, `.dts`/`.overlay`, and pin/rail headers. List every mismatch (`definition vs. file:line`) and ask the owner which side wins before editing code.
4. **Register Board System:** Add the page path to `"boards"` in `.cjig/systems.json` and map its board-build files under its system's `"code"`.
