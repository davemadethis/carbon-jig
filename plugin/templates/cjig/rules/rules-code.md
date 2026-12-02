# Code rules

How a repository divides into systems is `rules-systems.md`; how their pages are written is
`rules-docs.md`; how their tests prove them is `rules-tests.md`. This ruleset governs how a
system's code is laid out, bounded, checked and written.

## Layout and boundaries

**One system, one public boundary.** Reach another system only through its public interface — its
package entry, public header or exported module — never its internal helpers (`_`-prefixed modules,
`prv_` or `static` C symbols, unexported files). Favor deep modules (narrow interfaces hiding real
work) over shallow pass-through wrappers. Let function length vary inversely with branching: keep
nesting `≤3` levels via early returns, local variables `≤5–10`, and mutable module state minimal.

**Pure logic and shell.** Put domain rules, state machines, parsers, math, layout geometry and
protocol framing in pure modules (`*_logic.c`, `engines/`, pure state modules) marked `"pure":
true` in `systems.json` so they import no network, database, filesystem, wall clock, randomness,
UI toolkit or MCU/HAL header (C1). A thin shell (`drv_*`, `svc_*`, route or window glue) wires I/O
and hardware into that core.

**Parse at the edge.** Parse untrusted inputs — wire frames, HTTP bodies, CLI flags, env vars, DB
rows, NVS blobs, model outputs — once at the boundary into narrow static types or validated
structs. Interior code takes the refined type, never raw text (`strstr` on structured frames) or
unchecked `any`. Enable strict compiler modes (`strict` + `noUncheckedIndexedAccess` in TS,
boundary type checks in Python, `-Wall -Wextra -Werror` in C/C++).

## Checks and exceptions

**Tools hold mechanical rules.** Formatting, import order, type safety, compiler warnings and AST
invariants run in `.cjig/scripts/check.sh`, `.cjig/scripts/format.sh` and `cjig lint` — never as
prose in `AGENTS.md`. Repo conventions no tool can check live in `.cjig/process.md`. Any check
reaching `≥10%` false positives is narrowed or retired, never worked around by habit.

**Workarounds vs. inline disables.** A behavioral patch in code around an upstream, OS or hardware
defect carries both a `WORKAROUND:` comment and a paired record in `.cjig/workarounds/`
(`rules-workflow.md`, R7). At `R0`, narrow single-line linter/type disables (`# noqa`,
`eslint-disable-next-line`, `oxlint-disable-next-line`, `@ts-expect-error`, `NOLINT`) need no
record and are judged in review; file-wide disables remain banned. At `R1` and `R2`, enable
unused-disable errors in `check.sh` and require an inline reason on every disable.

**Scope and dead code.** Touch only what the spec requires inside the job's paths (`R3`). Leave
drive-by reformatting and unrelated renames for a separate job. Delete dead and commented-out code;
git keeps history. Multi-source generated files rebuild on trunk via `derive.sh` at merge.

## Errors, bounds and external calls

**Operating errors vs. broken invariants.** Expected failures return or raise an explicit typed
error carrying causal context — never an empty `catch`, bare `except` or unchecked status code.
Broken programmer invariants fail fast via side-effect-free assertions (`assert`, `_Static_assert`,
`BUILD_ASSERT`); on firmware, fatal asserts put peripherals safe and flush crash state before reset.

**Finite bounds and timeouts.** Every polling wait, retry loop, queue, parser nesting depth and
buffer carries an explicit upper bound. Every remote call, IPC request, bus transfer, lock wait and
subprocess sets an explicit timeout and propagates cancellation; automatic retries apply only to
idempotent operations with capped backoff, jitter and a local retry budget.

**Dependencies, vendored trees and secrets.** Justify every new dependency in the spec and pin
lockfiles. Never edit vendored SDKs/HALs in place (carry committed `.patch` files checked by
`check.sh` or wrap via an owned shim), and never commit build artifacts. Load credentials from OS
stores, env vars or gitignored config; canonicalize paths, parameterize queries/commands, zero
secret buffers on lock, and fail closed on error. Profile before adding caches or indirection.

## Names and comments

**Names carry the what; comments carry the why.** Use language-standard casing, nouns for values,
verbs for mutations, `is`/`has`/`can` for booleans, and unit suffixes (`timeout_ms`, `limit_bytes`,
`charge_ma`). Comments state constraints, trade-offs and bug/spec citations — never obvious code.
**Exception:** register writes, bit manipulation, wire framing and non-obvious math state plainly
what bits/fields they touch alongside datasheet or spec section citations.

## Firmware

Applies when `boards` in `.cjig/systems.json` lists a board:
- **Warnings and FPU.** Compile owned C/C++ with `-Wall -Wextra -Werror -Wreturn-type -Wconversion
  -Wdouble-promotion` (vendor headers marked `SYSTEM`). Suffix `float` literals (`0.1f`) on SP-FPUs.
- **Memory, stacks and alignment.** Check Flash, RAM and task stacks (`xTaskCreate` / static stacks
  and `.elf` symbols) against a declarative budget (`elf_ksf_check.py`), banning recursion and
  unexpected `_sbrk`/`malloc` on static paths. Never place RTOS task stacks in external SPI/octal
  PSRAM. Pad wire/flash structs explicitly and prove layout with `_Static_assert(sizeof(...) == N)`.
- **ISRs, `volatile` and rails.** Mark MMIO and ISR-shared state `volatile`, guard multi-byte/RMW
  state with atomics or critical sections, defer work from ISRs to tasks/workqueues, mask level
  wake IRQs before arming sleep wakeups, and read the board page + `datasheets/` before edits.
- **Bootloader handover.** Check magic, overflow-safe bounds, target type and CRC/signature before
  jump; hand over in order: disable IRQs $\rightarrow$ stop SysTick/peripherals & clear pending
  $\rightarrow$ set `VTOR` $\rightarrow$ barriers $\rightarrow$ set `MSP` & jump; flush panic logs before WDT reset.

## Rules checked on code

- **C1** Systems import no sibling's private helpers; `"pure": true` systems import no I/O, clock,
  randomness, UI or HAL headers; `forbid_imports` patterns hold (`cjig lint`).
- **C2** Every product source file belongs to a system in `systems.json` (`cjig lint`).
- **C3** Every failure in `check.sh` exits `2` naming the failed check and fix command on stderr.
