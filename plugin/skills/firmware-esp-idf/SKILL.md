---
name: firmware-esp-idf
description: Use this skill for ESP-IDF 5.x firmware tasks on ESP32-family targets — covering GPIO init, octal PSRAM pin/stack rules, SPI bus locks, sleep wake IRQs, non-resetting USB-JTAG GDB dumps, and sdkconfig overlays.
---

# ESP-IDF 5.x Hardware Reference (`verified: true`)

Follow `.cjig/rules/rules-code.md` (Firmware) and read the registered board page in `.cjig/systems.json` first.

## Init & Pin Constraints
- Call `gpio_config()` and immediately `gpio_set_level()` so outputs start deterministic before peripheral rails power up.
- Turn on external PMU rails and verify readback before calling `init` on any peripheral on those rails; release boot-latched pad holds (`gpio_hold_dis()`) at driver init start.
- Set explicit pull-up/pull-down on inputs; reserve `GPIO33–37` on octal PSRAM/flash ESP32-S3 modules (`SPIIO4–7`/`SPIDQS`) and `GPIO19`/`GPIO20` when native USB-Serial-JTAG is active.
- Keep `CONFIG_SPIRAM_ALLOW_STACK_EXTERNAL_MEMORY` unset (large buffers in `MALLOC_CAP_SPIRAM` are fine; FreeRTOS task stacks stay in internal SRAM). Bound `cJSON` stack depth with `CJSON_NESTING_LIMIT=16`.

## Build & Failure Modes That Bite
- Clean inherited `IDF_*` env vars and prepend the target Python before sourcing `export.sh` in `check.sh`.
- Stamp and delete `<build_dir>/sdkconfig` when `sdkconfig.defaults` or overlay files change so `idf.py` regenerates them.
- Require ESP-IDF `v5.3.6+` plus `spi_bus_lock.c` TOCTOU fix `a16c00376b` (`v5.3.2–5.3.5` can wedge `spi_device_acquire_bus` permanently).
- Disable open-drain CPU GPIO interrupts before arming `gpio_wakeup_enable()` for light sleep (otherwise held low level triggers an interrupt-watchdog reset loop on wake).
- Opening macOS `/dev/tty.usbmodem*` resets ESP32-S3 (`USB_UART_CHIP_RESET`). To dump live RAM/framebuffers without reset: run `openocd -c "set ESP_FLASH_SIZE 0" -f board/esp32s3-builtin.cfg`, dump via GDB matching the flashed `.elf`, and resume both cores over OpenOCD's Tcl port before detaching.
