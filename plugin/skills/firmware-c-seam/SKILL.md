---
name: firmware-c-seam
description: Use this skill when carving testable pure C/C++ firmware logic away from vendor HALs, setting up host CMake/CTest unit tests with sanitizers, or writing Kconfig/budget drift checks.
---

# Firmware Host Logic Seam & Testing (`verified: true`)

Follow `.cjig/rules/rules-code.md` (Pure logic and shell, Firmware) and `rules-tests.md` (Honesty, fakes and flakes, Firmware, graphics and skills).

## Seam Pattern
- Isolate state machines, protocol framing, classifiers, DSP, RTC validation, and crypto in `<feature>_logic.c` / `.h` using fixed-width `<stdint.h>` structs, marked `"pure": true` in `.cjig/systems.json`.
- Build host `tests/CMakeLists.txt` (`ctest --test-dir tests/build --output-on-failure`) including **only** pure directories in `target_include_directories` — zero vendor `CMSIS`/`HAL`/`esp_*`/`zephyr` paths — so accidental hardware `#include`s break host compilation immediately.
- Pass `-Wall -Wextra -Werror -Wreturn-type -Wconversion -Wdouble-promotion` (and `-fsanitize=address,undefined` on host) on all libraries and test targets.

## Stateful Fakes & Drift Checks
- Back storage/flash seams with a flat `uint8_t fake_flash[]` array and assert actual bytes read/written rather than brittle interaction call-offset mocks.
- Commit real-world failure traces as named CSV probes under `tests/<system>/traces/probes/` and replay them in `ctest`.
- Add fast Python `add_test` scripts checking that `Kconfig` / `budget.toml` defaults match C header constants (`kconfig_defaults.py`, `budget_matches.py`).
