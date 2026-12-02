---
name: firmware-elf-ksf
description: Use this skill when auditing firmware .elf/.map Flash and RAM budgets, RTOS task stack allocations, unwanted heap or soft-double symbol pulls, or C Koopman Spaghetti Factor (KSF).
---

# Firmware ELF, Memory Budget & KSF Audit (`verified: true`)

Run `.cjig/scripts/elf_ksf_check.py` when modifying memory budgets, linker files, stacks, compiler flags, or complex C modules.

## Checklist
1. **Link Map & Declarative Budget:** Emit `-Wl,-Map=output.map` and check every build profile (`build/`, `build_nav/`) against `budget.toml` (`flash.app_max <= flash.slot`, every non-zero entry naming `{ bytes, owner, source }`).
2. **Three-Way Stack Reconciliation:** Reconcile `budget.toml` `[stacks]` against every `xTaskCreate*` / `K_THREAD_STACK_DEFINE` in source and on-target stack high-water telemetry (`uxTaskGetStackHighWaterMark`), returning distinct exit codes when hardware is unplugged (`3`) vs. headroom breached (`2`).
3. **Symbol Forensics (`nm --print-size`):** Fail `check.sh` if `_sbrk`/`malloc` appear on static targets or if software `double` helpers (`__aeabi_dadd`, `__aeabi_dmul`, `__adddf3`) appear on single-precision FPU targets (fix missing `0.1f` suffixes). Diff sorted `nm` symbol lists across build-system migrations.
4. **Brace-Accurate Koopman Spaghetti Factor (`KSF`):** Keep per-file `KSF = max_strict_cyclomatic + 5 * exported_globals + loc // 20 <= 45` via `elf_ksf_check.py` (which tracks exact brace depth so nested `if`/`for` blocks never misclassify local variables as globals).
