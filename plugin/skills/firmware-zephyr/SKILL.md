---
name: firmware-zephyr
description: Use this skill for Zephyr RTOS firmware tasks — covering out-of-tree modules, Kconfig BUILD_ASSERT invariants, ISR-safe k_work deferral, pre-reset watchdog FCB panic flushes, X-macro NVS configs, and low-power overlays.
---

# Zephyr RTOS Subsystem Reference

Follow `.cjig/rules/rules-code.md` (Firmware) and read the registered board page in `.cjig/systems.json` first.

## Module & Kconfig Discipline
- Structure reusable subsystems with `zephyr/module.yml`, `Kconfig`, `CMakeLists.txt`, and file-scoped state (`static struct { ... } prv_inst` with `is_initialized` guards and `prv_` helper prefixes).
- Prove Kconfig timing/size invariants at compile time via `BUILD_ASSERT(FEED_INTERVAL_MS < TIMEOUT_MS, ...)` and `BUILD_ASSERT(BUF_SIZE > 0, ...)`.
- Split production sleep budgets (`prj.conf`: `CONFIG_SERIAL=n`, `CONFIG_UART_CONSOLE=n`, `CONFIG_BT_DEBUG_LOG=n`, `.dts` `sleep` pinctrl) from debug overlays (`prj_logs.conf`), building both in `check.sh --full`.

## Concurrency, Storage & Crash Telemetry
- `k_timer` expiry callbacks run in ISR context: use `atomic_t` flags and submit a `struct k_work` item before publishing to `Zbus` or touching NVS.
- Arm a pre-reset warning timer before hardware watchdog expiry calling `if (atomic_cas(&prv_inst.did_panic, 0, 1)) { LOG_PANIC(); }` so Flash Circular Buffer (`FCB`) backends flush crash logs synchronously once before reset.
- Pin `FCB` and `NVS` flash partitions in erase-sector-aligned `pm_static.yml`, and use an X-macro table with `bool resettable` so factory IDs survive user resets.
- When automating shell commands over BLE Nordic UART Service (`NUS`), pace initial `\r` wake and `log enable` writes by ~2 s so GATT notification buffers settle.
