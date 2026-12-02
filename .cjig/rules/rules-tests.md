# Test rules

How a repository divides into systems is `rules-systems.md`; how `cjig check`, `check.sh` and
`cjig queue` schedule runs is `rules-workflow.md`. This ruleset governs how a system's tests are
laid out, what they prove, and how verification stays fast, proportional and honest.

## Layout, touched set and isolation

**Tests follow systems.** Each system owns the test files or targets in its `tests` list in
`.cjig/systems.json`. Put new job tests in their own file when parallel jobs would otherwise
collide. Every test file under `tests/` or `test/` (shared helpers, trace vectors and setup
builders aside) is claimed by at least one system (`T2`).

**Proportional, input-hashed runs.** While building, run `python3 .cjig/cjig.py check`: it checks
`cjig lint` and runs touched systems plus reverse `depends`, skipping any system whose input hash
(`code` + `depends` + `tests` + harness) already passed. Only `cjig gate`, a merge batch on trunk,
or a release runs `--full`, which likewise reuses unchanged part passes.

**Cores, hermeticity and stock setups.** Pass `CJIG_QUEUE_WIDTH` to the test runner (`--maxWorkers`,
`-j`, `-n`) so concurrent worktrees share CPU cores cleanly. Run hermetically in temp directories
with tool config pointed outside the working tree, zero live network calls in `check.sh`, and a
clean `git status` afterward. Build expensive fixtures (migrated template databases, seeded git
families) once as hash-keyed **stock setups** under `.git/cjig/setups/` and copy per test.

## What tests prove

**Public behavior, not internal wiring.** Test through a system's public interface around
observable behaviors (*given state, when action, then result*) so internal refactors pass with zero
test rewrites. Keep tests readable top to bottom: table-driven `{input, want}` vectors are welcome;
branching `if` logic or recomputing production formulas inside `want` is not.

**Positive space, negative space and bug probes.** Cover healthy paths alongside malformed inputs,
boundaries (`0`, `1`, `max`, `max + 1`), out-of-order states, and named regression probes from
prior failures. Every bugfix on testable logic starts with a failing test or trace reproducing the
symptom (`[seen]`) committed alongside the fix.

**Shared stamps and drift checks.** Read exported structural constants (`LAYOUT_VERSION`,
`SCHEMA_VERSION`, `*_MAGIC`) from source rather than duplicating bare literals that rot (`T3`),
while keeping domain/spec target figures explicit literals. Where two committed artifacts must
agree (Kconfig defaults vs. headers, `budget.toml` vs. task stacks, data vs. diagrams), wire a fast
drift script into `check.sh`.

## Honesty, fakes and flakes

**Integrity of existing assertions.** Never delete, skip (`.skip`, `TEST_IGNORE`), comment out or
weaken an existing assertion, mock the unit under test, monkey-patch timers/equality, or loosen
`check.sh` to force green output. Legitimate contract changes update assertions openly and state
why; `cjig handoff` flags shrunk assertions or added skips on existing test files (`T4`).

**Non-vacuous state assertions.** Every test function executes at least one failure-propagating
assertion on return values, output buffers or fake state (`T1`). `printf`-only failure branches
that exit `0`, empty assertion blocks behind call-count mocks, and `#include "module.c"` hacks in
tests are refused.

**Real collaborators inside; stateful fakes at the edge.** Never mock internal modules or pure
cores — instantiate the real code. At true external boundaries (network daemons, clocks, RNG, OS
keychains, flash blocks), use small stateful in-memory fakes or injected callbacks.

**Zero sleep waits, pattern polls or blind retries.** Never pace tests with bare `sleep` calls or
poll process names (`pgrep -f`) / log lines that hang if a child dies early; await deterministic
events, fake clocks, exit notices, or a bounded literal-PID check (`kill -0 <pid>`). Configure zero
blind retries; at `R0`, fix or delete flaky tests immediately (`R1`/`R2` cap quarantine count & TTL).

## Firmware, graphics and skills

**Three-tier hardware honesty.** Run pure firmware logic (`*_logic.c`, parsers, classifiers,
crypto) in host C/C++ tests with `-Wall -Wextra -Werror` (and sanitizers) in `check.sh`. Never mock
an I²C, SPI, UART or register bus to call a `drv_*` driver "tested": drivers prove themselves on
hardware. Verify UI layout and pixel parity in the host simulator first, then on glass; an emulator
pass never proves an unmodeled peripheral. Where opening serial resets the chip, inspect state via
non-resetting JTAG/SWD memory dumps matched to the flashed `.elf`. Prove every `cjig` rule and hook
in throwaway repos, and keep `verified: false` on hardware skills until proven on silicon.

## Rules checked on tests

- **T1** Every test function executes a failure-propagating assertion; no test `#include`s `*.c`.
- **T2** Every test file in `tests/`/`test/` belongs to a system in `systems.json`, and every system owns tests.
- **T3** No test duplicates an exported structural stamp (`*_VERSION`, `*_MAGIC`) as a bare literal.
- **T4** Shrunk assertions or added skips in existing tests are flagged on the handoff note.
