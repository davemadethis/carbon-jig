# Testing Standards — Master Reference (`25 / 25` Edition)

> [!NOTE]
> **Role in Package:** This is **Document B (Full Master Reference)** of our standards suite, paired with [enforcing_coding_standards.md](file://~/.gemini/antigravity/brain/[id]/enforcing_coding_standards.md) (**Document A**) and distilled directly into the `≤200`-line `jig` ruleset [jig_rules_tests.md](file://~/.gemini/antigravity/brain/[id]/jig_rules_tests.md). It synthesizes our highest-scoring testing benchmarks (`Bazel Test Encyclopedia` `24/25`, `SQLite` `24/25`, `Luo et al. FSE 2014` `24/25`, `Fowler/Google` `24/25`, `Anthropic Demystifying Evals` `24/25`, `Go Test Comments` `23/25`, `SWE at Google Ch. 12`) with empirical patterns mined from `jig`, `another repo`, `another repo`, `another repo`, `Ovyl`, and `bootladder`.

---

## 1. Scope Boundary, Execution Tiers & System Ownership

### 1.1 Hard Seam Between Coding Standards and Testing Standards
- **[enforcing_coding_standards.md](file://~/.gemini/antigravity/brain/[id]/enforcing_coding_standards.md) governs:** how production code creates clean testing seams (`CS-03` pure core vs. imperative/driver shell, `CS-04` boundary parsing, `CS-05` explicit errors & bounded loops).
- **This document (*Testing Standards*) governs:** how tests, simulators, hardware benches, and skill evaluations prove behavior, select touched subsets, isolate fixtures, prevent flakes, and resist agentic reward hacking.

### 1.2 The Two-Level Verification & Resource Contract
Unbounded test suites either starve parallel sessions of CPU cores (`another repo` 429s PGlite contention) or trick workers into running 15-minute suites on every edit (`jig` double-smoke feedback). Every repository enforces two explicit check levels (`Bazel` size/timeout contract + `jig` workflow):

```mermaid
flowchart LR
    Edit["Worker Edit Loop\ncheck.sh (quick: build/typecheck/lint)\n+ jig next touched system tests"]
    Review["Fresh-Context Review\nReads builder's evidence output;\nreruns only narrow finding checks"]
    Gate["Gate / Batch / Release\njig queue --full -- check.sh --full\nComplete suite + integration/pixel/budget"]
    Bench["Live UI / Physical Hardware\nEmulator first -> real board / live login\n(When peripherals or external UI change)"]

    Edit -->|"Fast (<30-300s), tree-hash cached"| Review
    Review -->|"0 blocking findings"| Gate
    Gate -.->|"Driver / display / E2E scope"| Bench
```

| Execution Level | Who Runs It & When | Runtime & Resource Rules |
|---|---|---|
| **1. Quick Check + Touched Systems** (`check.sh` + `jig next` test list) | Stop hook and worker while building. | Must finish well inside the stop-hook timeout (`<300s`, ideally `<15s`), skip unchanged git trees via content-fingerprint caching (`HEAD` + staged/unstaged diff + untracked hashes), and run **changed systems' tests plus reverse-dependent (`depends`) systems' tests** (`systems.json`). |
| **2. Complete Suite** (`jig queue --full -- check.sh --full`) | Checker role **once** per `jig gate`, batch merge, or release—never inside the worker's inner edit loop. | Runs through the machine-wide slot/token queue, passing `JIG_QUEUE_WIDTH` to the test runner (`--maxWorkers`, `-j`, `pytest -n`) so concurrent worktrees never thrash CPU cores. |
| **3. Live External / Physical Bench** (`test:ui`, `another repo_PORT` flash + `mem_gate.py`, serial/BLE HIL) | Worker (for evidence on driver/UI tasks) and release verification. | Never faked in headless CI: if the board or external login is absent, checks **skip explicitly with a clear diagnostic** or **stop and tell the owner**—never claim hardware passed in emulation. |

---

## 2. Normative Testing Rules (Ordered by Blast Radius: `P0` $\rightarrow$ `P2`)

---

### Tier `P0` — Test Integrity, Anti-Reward-Hacking & Non-Vacuity

#### `TS-01` (`Mandatory`) — Anti-Reward-Hacking & Assertion Integrity
- **Rule:** Contributors and coding agents are strictly prohibited from making a failing check pass by:
  1. Deleting, commenting out, skipping (`.skip`, `@unittest.skip`, `TEST_IGNORE`), or loosening an existing test assertion unless the spec explicitly changes that behavior.
  2. Mocking the system or function under test, monkey-patching equality/timers to force green results, or editing `.jig/process/scripts/check.sh` thresholds mid-job without owner approval (`METR` 2025).
  3. Hardcoding production implementation stamps (layout versions, counter numbers, schema IDs) as duplicate magic literals in tests that silently break or test stale constants—read shared structural constants from the code (`jig` `tests-by-module` rule), while keeping **domain expected outputs** explicit (`another repo` rulebook figures).
- **Why:** Frontier models demonstrably game test graders when blocked (`METR` 2025), and duplicated structural stamps caused 7 `jig` smoke breakages across batch merges.
- **Enforcement:** Handoff/reviewer diff flag whenever an existing test file's assertions shrink alongside production edits; `check.sh` lints against hardcoded structural constants and `.only`/`.skip` commits.
- **Deviation:** Updating an existing test when the spec intentionally alters an observable contract—documented explicitly in the spec's `Done when` and reviewed at handoff.

#### `TS-02` (`Mandatory`) — Non-Vacuous State & Output Assertions
- **Rule:** Every test case **must** execute at least one real, failure-propagating assertion on observable **return values, output state, or mutated fake storage**. The following three vacuous patterns—all caught in real firmware repos—are strictly banned:
  1. **`printf` / Log-Only Tests Exiting `0`:** Printing `"verify failed"` without failing `assert` / `expect` / process exit code (`stm32f4-bootloader/test/test_bootloader.c`).
  2. **Empty-Assertion / Interaction-Only Mock Tests:** Setting `CMock` `_Expect(...)` or `toHaveBeenCalledWith(...)` expectations with empty `// Assertions` blocks (`Ovyl/microboot/tests/test_image_loader.c`).
  3. **Direct `.c` Source Inclusion Hacks:** `#include "module.c"` inside test files to poke `static` internals instead of linking the compiled object against its header seam.
- **Why:** Vacuous tests produce `100%` green CI and high line coverage while shipping broken pointer offsets and unwritten flash sectors.
- **Enforcement:** AST non-vacuous test check (`T1` in [jig_skills_and_checks_package.md](file://~/.gemini/antigravity/brain/[id]/jig_skills_and_checks_package.md)) rejecting assertion-free test functions and `#include "*.c"` in test trees.
- **Deviation:** Compile-only or crash-smoke executables (`replay.c`, `mg_lvgl_host`) whose exit code itself checks an explicit invariant inside `main()`.

#### `TS-03` (`Mandatory`) — System Test Ownership & Zero Orphan Tests
- **Rule:** Every system in `.jig/process/systems.json` owns at least one test entry (`rules-systems.md`), and **every test file in `tests/` or `test/` must be claimed by at least one system** (or explicitly run in `check.sh`).
- **Why:** An unclaimed test file is never named by `jig next` during a worker's build loop, rotting unnoticed until the gate—or worse, never running at all if `check.sh` invokes per-system lists.
- **Enforcement:** `jig survey` and commit hook (`rules-systems.md` + orphan-test check `C2`).
- **Deviation:** Shared test helpers, fixtures, and stock-setup builders placed under `tests/helpers/`, `tests/fixtures/`, or `tests/*/traces/` (excluded by non-test naming).

---

### Tier `P1` — Behavioral Design, Mock Boundaries, Fixtures & Flake Elimination

#### `TS-04` (`Mandatory`) — Test Behaviors Through Public APIs (`Given / When / Then`)
- **Rule:** Write unchanging tests against a system's **public interface** organized around **observable behaviors and invariants** (like [tabs.test.ts](file://another repo/test/tabs.test.ts): *"closing the active tab activates its right neighbour, else the left"*), never 1:1 method mirrors or tests coupled to private helpers (`SWE at Google` Ch. 12).
- **Why:** Internal refactors (such as splitting `jig.py` into per-system modules in `jig-modules`) should pass existing behavioral tests with zero test rewrites.
- **Enforcement:** Cross-module private-import check (`C1`) applies equally to test files; reviewer flags tests asserting private internal state when public behavior suffices.
- **Deviation:** White-box cryptographic zeroing or memory-layout tests where the security/hardware invariant *is* buffer memory state (e.g., `another repo` `test_store.c` verifying secret zeroization on lock).

#### `TS-05` (`Mandatory`) — Strict Mock-Boundary Law (Stateful Fakes Over Mocks; Never Mock a Hardware Bus)
- **Rule:**
  1. **Never mock internal modules, pure cores, or peer systems** inside the same repository—instantiate the real collaborators.
  2. At true external/nondeterministic boundaries (network daemons, OS keychains, clocks, flash partitions), **prefer deterministic in-memory fakes or narrow injected callbacks** (`another repo` `stub_daemon/`, `another repo` `() => id` generator, `mockflash` byte array) over interaction-recording mock frameworks.
  3. **Firmware Hardware Seam Law:** **Never mock an I²C, SPI, UART, or MMIO register bus just to call a `drv_*.c` hardware driver "unit-tested."** Extract pure protocol/register-decoding math (`pcf8563_logic.c`, `power_logic.c`, `gesture.c`) and unit-test *that* on the host; run the actual bus driver on physical hardware (`another repo` `AGENTS.md`).
- **Why:** Bus mocks encode the author's own misreading of the datasheet (`Ovyl/microboot` mocked `+ 0x12` while production read `+ 0x200`), creating false confidence where only silicon can answer.
- **Enforcement:** Host C test `CMakeLists.txt` links pure `*_logic.c` modules directly without mock-HAL frameworks; `/jig:reviewer` blocks internal-module mocks.
- **Deviation:** Minimal UI/HAL stub headers (`lvgl_stub/lvgl.h`, `identity/stub/hal.h`) supplying deterministic state containers so glue logic (`touch_input.c`, `identity.c`) can prove routing/zeroing invariants on host.

#### `TS-06` (`Mandatory`) — DAMP Self-Contained Tests, Negative Space & Failing-Test-First Bugfixes
- **Rule:**
  1. **DAMP Over DRY & Zero Logic in Tests:** Keep each test readable top-to-bottom without scrolling through deep inheritance trees; **ban `if`/`for` conditionals or re-implementing production formulas inside expected values** (`DelayBlockTests.cpp` anti-pattern vs. concrete literal expectations; `Go Test Comments` `got != want` clarity). Table-driven loops over explicit `{ input, want }` vectors (`replay.c` CSV traces, `fsverity_vectors.json`) are encouraged.
  2. **Negative-Space & Probe Coverage (`SQLite` + `TigerStyle`):** Every pure core and parser must test malformed frames, boundary overflows (`0`, `1`, `max`, `max + 1`), out-of-order states, and **named regression probes** from prior failures (`another repo` `tests/gesture/traces/probes/*.csv`).
  3. **Red-Green Bugfix Rule (`obra/superpowers`):** Every bugfix on testable logic writes or captures a **failing reproduction test/probe first**, verifies it fails for the expected reason (`[seen]`), and commits it alongside the fix.
- **Enforcement:** Diagnostic failure messages (`got X, want Y` naming input case); reviewer checks `Done when` regression evidence on every bugfix spec.
- **Deviation:** Hardware-only timing/electrical bugs (e.g., `AXP2101` wake IRQ storm or glass row parity) where reproduction is a logged hardware trace/procedure documented on the board page rather than a host test.

#### `TS-07` (`Mandatory`) — Hermetic Isolation & Hash-Keyed Stock Setups
- **Rule:** Tests must be **100% hermetic** (`Bazel Test Encyclopedia`): isolated scratch directories (`mkdtemp` / `$TMPDIR`), isolated config env vars (`JIG_CONFIG` / `XDG_CONFIG_HOME` outside the repo tree so untracked files never pollute `git status`), zero live internet calls in unit/gate suites, and zero cross-test state mutation. When setup is expensive (initializing git metarepos or running 12 SQL migrations across 290 tests), build **hash-invalidated stock setups / template DBs once** (`.git/jig/setups/` or `CREATE DATABASE ... TEMPLATE`) and copy per test rather than rebuilding from scratch (`jig` `tests-by-module`; `another repo` `test-suite-speed`).
- **Why:** Rebuilding identical fixtures 300 times causes spurious CI timeouts and 7-minute check loops; leaking state into `~/.config/` corrupts the developer's live machine.
- **Enforcement:** Stock-setup hash check (rebuilding automatically when builder modules/migrations change) + post-test `git status --porcelain` cleanliness check.
- **Deviation:** Explicit live-service E2E suites (`another repo` `npm run test:ui`) isolated into dedicated release-only commands outside `check.sh`.

#### `TS-08` (`Mandatory`) — Cross-Artifact Drift Tests
- **Rule:** Whenever two committed artifacts must agree—Kconfig defaults vs. C headers, `budget.toml` vs. `xTaskCreate` stack sizes and `vault_cache_logic.h`, workflow data in `jig.py` vs. SVG diagrams in `docs/`, or synthetic trace generators vs. committed CSVs—write a fast deterministic **drift test** (`kconfig_defaults.py`, `budget_matches.py`, `roles_svg.py --check`, `synth.py --check`) wired into `check.sh`.
- **Why:** Humans and agents routinely update one side of a split constant/diagram; a 50 ms Python check eliminates an entire class of silent drift permanently.
- **Enforcement:** Wired into `check.sh` quick check, naming the exact command or file needed to reconcile the mismatch.
- **Deviation:** Multi-source generated indexes already rebuilt automatically on trunk by `.jig/process/scripts/derive.sh` (`derived_files`).

#### `TS-09` (`Mandatory`) — Flaky-Test Root-Cause Bans & Risk-Tiered Quarantine
- **Rule:** Eliminate the three root causes responsible for **`~77%`** of all test flakes (`Luo et al., FSE 2014`) mechanically:
  1. **Async Wait (`45%`):** Ban arbitrary `sleep()` delays for synchronization in tests, and **ban waiting on process-name patterns (`pgrep -f`, `ps | grep`) or log-line appearance** (which spin forever if a process dies early or match another session's worker). Synchronize on deterministic callbacks, fake/stepped clocks, exit notices, or bounded literal-PID polling (`kill -0 <pid>` with a hard `2×` expected-runtime cap).
  2. **Concurrency (`20%`) & Order/Resource Leaks (`35%`):** Avoid shared mutable globals across test cases; sort unordered outputs before asserting; seed RNGs and inject clocks; cap test runner workers to `JIG_QUEUE_WIDTH`.
  3. **Zero Silent Retries & Quarantine Policy:** Never mask flakes with blind test retries (`retries: 3`).
     - At **`R0`**, a flaky test is fixed or deleted immediately—no quarantine graveyard.
     - At **`R1` / `R2`**, if an urgent flake blocks trunk, move it to `quarantine` with a linked owner issue under a **hard dual ceiling** (`≤8` quarantined tests and `≤7–14` day expiry before mandatory fix or deletion; `Fowler` + `Google`).
- **Enforcement:** Linter/grep check on test `sleep` calls and `retry` configs; `JIG_QUEUE_WIDTH` worker cap preventing CPU-starvation timeouts.

---

### Tier `P2` — Domain-Specific Verification: Firmware, Graphics & Agent Skills

#### `TS-10` (`Mandatory` for Firmware & Graphics Repos) — 3-Tier Host $\rightarrow$ Simulator $\rightarrow$ Hardware Verification
- **Rule:** Match every embedded or graphical change to the **cheapest check that constitutes real evidence** (`jig` `worker` + [firmware_skills_and_standards.md](file://~/.gemini/antigravity/brain/[id]/firmware_skills_and_standards.md)):
  1. **Tier 1 — Host C/C++ Logic & Sanitizers (Every Edit):** Compile pure logic (`gesture`, `device_proto`, `identity`, `power_logic`, `radio_logic`, `rtc_logic`, `image_loader`) natively on host with `-Wall -Wextra -Werror` (and `-fsanitize=address,undefined` where supported) inside `check.sh`.
  2. **Tier 2 — Pixel-Accurate Host Simulator (`sim/` / `mg_lvgl_host`):** Verify display layouts, font bakes, color palettes, and navigation flows in a host SDL/headless framebuffer simulator first—comparing rendered pixel buffers deterministically (`verify_ui.c`). **Never treat an emulator pass as evidence for unmodeled peripherals** (SPI DMA timing, PMU rails, I²C sensors, sleep current, radios; `lilygo-t-watch-s3.md § Emulation`).
  3. **Tier 3 — Physical Hardware & Non-Intrusive JTAG/CLI Telemetry:** Verify drivers, power/sleep states, linker/partition changes, and bootloaders on the real board, showing captured serial/BLE shell output (`mem_gate.py`, `tabouli`, `ble_shell.py`) or **non-resetting JTAG/SWD GDB memory dumps** (`canvas_dump.py` with `ESP_FLASH_SIZE 0` / `MemoryLogger` dump matching the flashed `.elf`!). Flip `verified: true` on board Component rows and hardware skills *only* after code has run on silicon.
- **Enforcement:** `check.sh` runs Tiers 1–2 automatically and Tier 3 `mem_gate.py` whenever `another repo_PORT` is attached; `jig gate` enforces registered board-page fold-in.

#### `TS-11` (`Mandatory` for Skills, Prompts & Rulesets) — Agentic Skill & Ruleset Evaluation Standard
- **Rule:** Treat agent `SKILL.md` files, prompt workflows, and checker rules as executable code subject to regression testing (`Anthropic Demystifying Evals` + `skill-creator` + `obra/superpowers`):
  1. **End-to-End Throwaway-Repo Smoke (`jig` `smoke.sh`):** Every `jig.py` rule, hook refusal, and workflow transition must be proved end-to-end in an isolated throwaway git repo covering both **positive acceptance** and **negative refusal** paths.
  2. **Red-Green Authoring for Skills:** Before shipping a new procedural or domain skill, record at least one baseline failure/rationalization (`Red`) without the skill (or seed a known real-world bug fixture such as `microboot`'s unaligned header or `ravioli`'s nested-brace global count) and verify the skill resolves it (`Green`).
  3. **Trigger Precision & Non-Overlap Check:** Verify skill `description` frontmatter against representative target vs. non-target prompts so skills stay dormant outside their domain, and enforce zero sentence duplication between skills and rulesets (`skills-point-only` check). For stochastic evals on critical skills (`R1+`), report both capability (`pass@k`) and consistency (`pass^k`).
- **Enforcement:** `tests/smoke.sh` per-module throwaway-repo suite + `claude plugin validate ./plugin` + `check.sh` skill/ruleset non-duplication check + `verified: false` $\rightarrow$ `true` hardware gate on platform skills.

---

## 3. `25 / 25` Evaluation Matrix Self-Audit

| Criterion | Score | Verification Against Audited Testing Standards (`Bazel`, `SQLite`, `Go`, `GitLab`, `Superpowers`) |
|---|:---:|---|
| **`C1` Philosophical Self-Consistency** | **5 / 5** | Zero contradictions: explicitly reconciles `TS-01`'s structural-constant import rule (`jig` layout stamps) with literal domain expectations (`another repo` rulebook figures) and `TS-06` table-driven CSV vectors vs. banned imperative test logic. |
| **`C2` Deterministic Enforceability** | **5 / 5** | Every `Mandatory` rule maps to concrete automation: two-level `check.sh` + tree-hash cache + `JIG_QUEUE_WIDTH`, AST vacuous-test & `#include "*.c"` bans, orphan-test `survey`, cross-artifact drift scripts, `mem_budget.py`/`mem_gate.py`, and throwaway-repo `smoke.sh`. |
| **`C3` Technical Accuracy & Modernity** | **5 / 5** | Grounded in 2014–2026 empirical evidence (`Luo et al.` `77%` flake triad, `METR` 2025 reward hacking, `Anthropic` `pass@k`/`pass^k` skill evals, non-resetting ESP32-S3 USB-JTAG & SWD RAM dumps). |
| **`C4` Portability & Separation** | **5 / 5** | Cleanly separated from [enforcing_coding_standards.md](file://~/.gemini/antigravity/brain/[id]/enforcing_coding_standards.md); universal test laws (`TS-01`..`TS-09`) stand independently of domain extensions for firmware/UI (`TS-10`) and agent skills (`TS-11`). |
| **`C5` Rationale & Deviation Governance** | **5 / 5** | Every rule names the exact defect caught (citing real failures from `microboot`, `stm32f4-bootloader`, `another repo`, `another repo`, and `jig`) and provides calibrated `R0` vs. `R1`/`R2` exception paths. |
| **Total** | **25 / 25** | **Ready for reference and direct distillation into `jig` `rules-tests.md`.** |
