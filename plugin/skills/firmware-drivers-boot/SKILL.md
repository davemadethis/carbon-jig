---
name: firmware-drivers-boot
description: Use this skill when writing or reviewing MCU peripheral drivers (I2C, SPI, PMU, RTC, display, sensors) against datasheets, or touching bootloaders, flash partitions, and OTA image loaders.
---

# Datasheet Drivers & Safe Bootloader Handover (`verified: true`)

Follow `.cjig/rules/rules-code.md` (Firmware) and verify against SHA256-pinned PDFs in `<board>/datasheets/`.

## Driver Verification
- Verify register addresses, bit masks, reset values, startup delays, and bounded polling timeouts against the datasheet PDF; read back critical PMU hold/charge limits at boot because silicon reset values can differ from summary tables.
- Probe all production-batch `CHIP_ID` values when boards ship alternate pin-compatible sensors (`BMA423` vs. `BMA456`).
- On external I²C RTCs, verify oscillator-stop (`VL`), `STOP`, and `TEST` bits are clear, BCD fields are in range, timestamp `>=` build time, and re-read after `>1 s` to confirm counting. Mask latched low-battery open-drain level IRQs until hysteresis clears so shared PMU IRQ lines stay responsive.
- Write initial black/UI pixels to display RAM *before* enabling scan/backlight to avoid power-on stripe noise, accounting for `MADCTL` `MX`/`MY` and controller row offsets.

## Bootloader & Image Envelope
- Pad wire/flash header structs explicitly (`_Static_assert(sizeof(...) == N)`) — never place unaligned `uint32_t` fields inside `__attribute__((packed))` headers on Cortex-M0/ARMv6-M.
- Store flash addresses in unsigned `uint32_t`/`uintptr_t`, check `image_size > partition->size - OVERHEAD` *before* addition to prevent `0xFFFFFFFF` wrap, and validate header magic + `software_type` + footer magic + `CRC32`/signature before boot.
- Execute handover strictly in order: (1) `__disable_irq()`, (2) stop SysTick/peripherals & clear NVIC `ICER`/`ICPR`, (3) write `SCB->VTOR`, (4) `__DSB(); __ISB();`, (5) set `MSP` and jump in assembly.
