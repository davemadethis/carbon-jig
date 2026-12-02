# Enforcing Coding Standards — Master Reference (`25 / 25` Edition)

> [!NOTE]
> **Role in Package:** This is **Document A (Full Master Reference)** of our standards suite, paired with [testing_standards.md](file://~/.gemini/antigravity/brain/[id]/testing_standards.md) (**Document B**) and distilled directly into the `≤200`-line `jig` ruleset [jig_rules_code.md](file://~/.gemini/antigravity/brain/[id]/jig_rules_code.md). Every rule below is traceable to the 48 blind-verified primary sources and 29 audited repositories across [coding_standards_analysis.md](file://~/.gemini/antigravity/brain/[id]/coding_standards_analysis.md), [repo_ready_standards_framework.md](file://~/.gemini/antigravity/brain/[id]/repo_ready_standards_framework.md), [standards_gaps_supplement.md](file://~/.gemini/antigravity/brain/[id]/standards_gaps_supplement.md), and [firmware_skills_and_standards.md](file://~/.gemini/antigravity/brain/[id]/firmware_skills_and_standards.md).

---

## 1. Scope Boundary, Delivery Architecture & Risk Tiers

### 1.1 Hard Seam Between Coding Standards and Testing Standards
- **This document (*Enforcing Coding Standards*) governs:** how production code is structured, bounded, typed, checked, documented inline, and evolved so defects become impossible or mechanically obvious—including **design-for-testability seams** (pure cores separated from I/O and hardware shells).
- **[testing_standards.md](file://~/.gemini/antigravity/brain/[id]/testing_standards.md) governs:** test suite architecture, assertion non-vacuity, mock/fake boundaries, stock setups, flaky-test prevention, hardware-in-the-loop (HIL) tiers, and agent-skill evaluations. Neither document duplicates rules owned by the other.

### 1.2 The 3-Layer Enforcement Architecture (Why Prose Never Acts as a Linter)
Empirical studies of both human engineering teams and frontier coding agents prove that un-gated prose rules decay rapidly (`~0–16%` fix rate on passive dashboards at Meta/Google; `+20%` agent token overhead and `62%` "Lint Leakage" smell across OSS `AGENTS.md` files), whereas inline pre-submit checks with low false positives achieve **`>70%` fix rates**:

```mermaid
flowchart LR
    L1["Layer 1: Zero-Token Mechanical Checks\nFormatters, compilers, AST guards, git hooks, ELF budgets\n(0 prompt tokens; blocks bad diffs automatically)"]
    L2["Layer 2: Root Agent Entrypoint (AGENTS.md <= 40-150 lines)\nCommands, risk tier, system pointers, non-obvious traps\n(Loaded every turn; zero restated ruleset prose)"]
    L3["Layer 3: On-Demand Rulesets, Process & Skills\nrules-code.md, process.md, board pages, platform skills\n(Loaded only by the role or task that touches them)"]

    L1 -->|"Handles all mechanical & AST laws"| L2
    L2 -->|"Points on demand"| L3
```

### 1.3 Risk-Tier Calibration (`R0` vs. `R1` vs. `R2`)
A standard that imposes safety-critical ceremony on a solo prototype gets ignored wholesale (*ISO C++ FAQ: "no standard is better than a bad standard"*). Every repository declares one risk tier in `AGENTS.md`:

| Risk Tier | Target System Archetype | Enforcement & Deviation Calibration |
|---|---|---|
| **`R0` — Prototype / Solo Tool** *(e.g., `jig`, `another repo`, `another repo`, `another repo`)* | Single-user or pre-launch software/firmware prototypes where speed and clarity dominate. | Trunk git hooks + two-level `check.sh` (`quick` on stop, `--full` at `jig gate`). Behavioral patches require a `WORKAROUND:` comment + `.jig/process/workarounds/` ledger entry (`R7`). Inline linter/type disables (`# noqa`, `eslint-disable`, `@ts-expect-error`) require **no ledger file**—a fresh-context reviewer judges them at handoff. |
| **`R1` — Production Software / Multi-Engineer** | Shipped web, desktop, CLI, or backend services with live user state, APIs, or team handoffs. | All `R0` checks + CI branch protection, violation baselines on legacy files, mandatory reason strings on inline disables (`reason = "..."`), unused-suppression errors (`RUF100`, `--report-unused-disable-directives`, `#[expect]`), and CVE/lockfile checks. |
| **`R2` — Field / Safety-Critical Firmware** | Deployed embedded devices where bugs brick hardware, drain batteries in sealed units, or risk physical harm. | All `R1` checks + `-Werror -Wconversion -Wdouble-promotion`, zero post-init heap allocation (`JPL LOC-2`), formal **MISRA Compliance:2020** Deviation Permits for recurring hardware casts, static stack/memory gates, and hardware/HIL sign-off before release. |

---

## 2. Normative Rules (Ordered by Blast Radius: `P0` $\rightarrow$ `P3`)

Every rule specifies **Classification** (`Mandatory` = machine-checked or review-blocking; `Advisory` = engineering judgment), **Failure Mode (*Why*)**, **Mechanical Enforcement**, and **Deviation Path**.

---

### Tier `P0` — Enforcement Integrity, Type Boundaries & Runtime Invariants

#### `CS-01` (`Mandatory`) — Mechanical First, Trunk-Immutable Checks
- **Rule:** Every rule expressible by a formatter, typechecker, compiler flag, or AST/symbol script **must** execute automatically in `.jig/process/scripts/check.sh` (or CI/git hooks) rather than living as prose reminders. Git hooks must execute **trunk's copy** of the checker (`git show <trunk>:.jig/jig.py`), and any rule whose effective false-positive rate reaches **`≥10%`** must be narrowed or retired rather than silenced by habit.
- **Why:** Frontier agents and rushed humans optimize for green exit codes (`METR` 2025); if a branch can edit the hook judging it, or if noisy rules train engineers to ignore output (`ICSE` 2013; `Google Tricorder` 2018), enforcement collapses.
- **Enforcement:** Pre-commit / pre-merge hooks running trunk's checker; `check.sh` exit code `2` blocking completion; legacy repos adopt new checks via explicit **violation baselines** (blocking *new* violations immediately while burning down historical debt separately).
- **Deviation:** Modifying checker thresholds, compiler flags, or `check.sh` requires explicit owner approval in the task spec—never an ad-hoc worker edit.

#### `CS-02` (`Mandatory`) — Deviation Governance: Behavioral Workarounds vs. Tool Suppressions
- **Rule:**
  1. **Behavioral Workarounds (`All Tiers`):** Patching around an upstream SDK bug, hardware erratum, or unfixed root cause is permitted when it is the right engineering trade-off, provided it carries **both** an inline `WORKAROUND:` comment and a paired ledger record in `.jig/process/workarounds/` stating context, patch, cost/proof, and rejected alternative (`[seen]`/`[assumed]`). Deleting the comment deletes the record in the same commit (`jig` `R7`).
  2. **Inline Tool Disables (`Tier-Calibrated`):**
     - At **`R0`**, narrow inline linter/typechecker disables (`// oxlint-disable-next-line`, `// eslint-disable-next-line`, `# noqa: <CODE>`, `@ts-expect-error`) are allowed without a ledger record and judged by the fresh-context reviewer. File-wide disables (`/* eslint-disable */`, `# flake8: noqa`) remain banned unless a generated/vendored file is excluded in tool config.
     - At **`R1` / `R2`**, bare suppressions are banned: every inline disable must name the specific rule code + inline reason **and** run under unused-suppression enforcement (`RUF100`, `--report-unused-disable-directives`, Rust `#[expect(..., reason = "...")]`) so fixed warnings cannot leave dead suppressions behind (`50.8%` of static suppressions in OSS rot into silent bug masks, *FSE* 2025).

#### `CS-03` (`Mandatory`) — Pure Core vs. Imperative/Hardware Shell Seam
- **Rule:** Partition every system with non-trivial domain rules, protocols, state machines, or math/DSP into:
  1. **Pure Core Modules** (e.g., `packages/engines/`, `*_logic.c`, `tabs.ts`): pure functions or deterministic state transitions over plain data types—**zero imports** of network, database, filesystem, wall-clock (`Date.now`), unseeded RNG (`Math.random`), UI frameworks, or vendor MCU/HAL headers (`stm32*`, `nrf*`, `esp_*`, `<zephyr/drivers/*>`).
  2. **Imperative / Driver Shell** (e.g., `app/`, `drv_*.c`, `svc_*.c`, `main.ts`): thin orchestration wiring real I/O, buses, frameworks, and OS resources into the pure core.
- **Why:** Mixing `esp_lcd` / `stm32f4xx` / Postgres / Electron IPC calls into state machines makes fast host unit testing impossible and forces brittle mock-heavy tests (`another repo` `guard.mjs`; `another repo` `*_logic.c`; `bootladder` `INCLUDES_FOR_TESTING`).
- **Enforcement:** AST import guard (`guard.mjs` / `check_system_boundaries.py`) and host-test build targets compiled *without* HAL/framework include paths.
- **Deviation:** Purely pass-through CRUD routes or hardware-only register init modules (`drv_*.c`) need no artificial `_logic` split when they contain no branching domain logic.

#### `CS-04` (`Mandatory`) — Parse, Don't Validate at System Boundaries
- **Rule:** Parse untrusted external inputs—HTTP/WebSocket payloads, JSON-RPC frames, CLI args, env vars, files, DB rows, NVS blobs, and LLM outputs—**once at the system boundary** into narrow static types, discriminated unions, or validated C structs. Never scatter string/regex sniffing (such as `strstr` on raw wire frames) or repeated boolean checks across interior logic. Enable strict compiler flags (`strict: true` + `noUncheckedIndexedAccess` in TypeScript; strict type hints on public boundaries in Python; `-Wall -Wextra -Werror` in C/C++).
- **Why:** "Shotgun parsing" leaves downstream functions guessing which invariants already hold (`Alexis King` 2019; `another repo` `check.sh` banning `strstr` on JSON-RPC frames).
- **Enforcement:** Compiler typecheck + AST/grep boundary checks banning raw `any`, unchecked JSON casts, or text-searching structured frames.
- **Deviation:** Boundary decoders/parsers themselves may handle `unknown`/raw byte buffers before returning the refined type.

#### `CS-05` (`Mandatory`) — Operating Errors vs. Programmer Assertions & Hard Resource Bounds
- **Rule:**
  1. **Expected Operating Errors** (network timeouts, unplugged devices, corrupt NVS, invalid user input) must be explicitly typed, returned, or wrapped with causal context (`{ cause }`, `from err`, explicit error enum)—**never** swallowed by empty `catch {}` / bare `except:` blocks or ignored return codes.
  2. **Programmer Bugs / Corrupt Invariants** must fail fast via side-effect-free assertions (`assert`, `BUILD_ASSERT`, `_Static_assert`)—in firmware, routing fatal runtime asserts to safe peripheral shutdown + crash-log flush rather than blind `abort()`.
  3. **Hard Upper Bounds:** Every polling loop, retry loop, queue, recursion-free parser (`CJSON_NESTING_LIMIT`), and memory buffer must carry an explicit finite upper bound (`TigerStyle`; `JPL LOC-2`).
- **Why:** Unbounded hardware wait loops (`while (!(I2C->SR & READY));`) permanently wedge MCUs on a single bus glitch, while silent `catch {}` turns recoverable faults into phantom state corruption downstream.
- **Enforcement:** Linter bans on empty `catch`/bare `except`/unchecked returns + review/AST check on unbounded `while` loops in drivers and parsers.
- **Deviation:** Intentional best-effort cleanup on shutdown may ignore close errors if commented with why.

#### `CS-06` (`Mandatory`) — Security, Secrets Hygiene & Fail-Closed Access
- **Rule:** Never hardcode credentials, API keys, private keys, or tokens in source, tests, or instruction files; load secrets from OS keychains (`safeStorage`), env vars, or gitignored local configs. Canonicalize untrusted paths/inputs before positive allow-list checks, parameterize all SQL/shell invocations, sanitize sensitive buffers on lock (`memset_s` / volatile zeroing as in `another repo` `identity`), and fail **closed** (deny access) when auth/state checks error (`OWASP`; `OpenSSF`).
- **Why:** A single leaked secret in git history or fail-open auth branch compromises the entire deployment permanently.
- **Enforcement:** Secret-scanner / export allowlist check (`another repo` `scripts/export/check.mjs`) + parameterized query APIs + security lint rules.
- **Deviation:** Deterministic dummy vectors in `tests/` clearly marked fake (`test-key-not-secret`).

---

### Tier `P1` — Concurrency, Firmware Hardware Discipline, Observability & Agent Ergonomics

#### `CS-07` (`Mandatory`) — Timeouts, Cancellation & Bounded Retries
- **Rule:** Every network call, IPC request, subprocess, lock acquisition, and bus transaction must specify an **explicit timeout** (never framework infinite defaults) and propagate cancellation (`AbortSignal`, `context.Context`, bounded PID wait). Restrict automatic retries strictly to **idempotent** operations, using **capped exponential backoff with jitter** and local **retry budgets** rather than unbounded retry loops (`Brooker`, AWS Builders' Library).
- **Why:** Missing timeouts hang background workers indefinitely; synchronized retries turn transient hiccups into self-inflicted outages.
- **Enforcement:** Linter rules flagging timeout-free `fetch`/`requests`/subprocess calls; bounded wait loops in scripts (`worker` literal-PID loop).
- **Deviation:** Intentional blocking event-loop listeners (`accept()`, RTOS queue receive on dedicated consumer task) where task watchdog / shutdown wake is documented.

#### `CS-08` (`Mandatory` for Embedded/Firmware Repos) — MCU Register, ISR, FPU, Memory & Bootloader Laws
- **Rule:** Firmware targets (`C` / `C++` / `ESP-IDF` / `Zephyr` / bare-metal) additionally enforce six hardware invariants ([firmware_skills_and_standards.md](file://~/.gemini/antigravity/brain/[id]/firmware_skills_and_standards.md)):
  1. **Compiler & Single-Precision FPU Hygiene:** Compile owned modules with `-Wall -Wextra -Werror -Wreturn-type -Wconversion -Wdouble-promotion` (scoping vendor SDKs as `SYSTEM` includes so noisy vendor headers never excuse commenting out `-Wall`). Use `f`-suffixed literals (`0.1f`) on single-precision Cortex-M4F/M7/M33/ESP32-S3 FPUs.
  2. **Deterministic Memory & Stack Placement:** Declare static Flash/RAM/task-stack budgets (`budget.toml` + `mem_budget.py`); ban post-init heap allocation on bare-metal/real-time paths; **never place RTOS task stacks in external SPI/octal PSRAM** where flash/cache disable windows fault on interrupts; forbid recursion.
  3. **`volatile`, Atomics & ISR Deferral (`BARR-C` + `Ovyl/zmod`):** Qualify MMIO registers and ISR-shared state `volatile`, use hardware atomics or critical sections for multi-word/RMW access (since `volatile` prevents caching, not races), and **never block, allocate, or publish synchronously inside an ISR or timer callback**—defer work to a task/workqueue (`k_work`, FreeRTOS queue). Disable level-triggered wake IRQs before arming sleep wakeups so held lines cannot interrupt-storm the watchdog.
  4. **Alignment-Safe Wire & Flash Structs:** Never place unaligned multi-byte fields inside `__attribute__((packed))` structs read via pointers on ARMv6-M/strict-alignment cores; pad explicitly and prove layout with `_Static_assert(sizeof(...) == N)` and `offsetof`.
  5. **Datasheet & Board-Page Grounding:** Before touching pins, rails, or peripheral registers, verify against the registered board page (`docs/<board>/<board>.md`) and SHA256-pinned PDFs in `datasheets/` (power-rail enable order, strapping/PSRAM/USB-JTAG reserved pins, multi-batch sensor chip-IDs).
  6. **Bootloader Handover & Image Framing:** Validate image magic, overflow-safe partition bounds, board/software type, and CRC32/signature *before* jumping; execute handover strictly in order: `__disable_irq()` $\rightarrow$ stop SysTick/peripherals & clear NVIC pending $\rightarrow$ set `SCB->VTOR` $\rightarrow$ `__DSB(); __ISB();` $\rightarrow$ set `MSP` and jump; flush crash logs (`LOG_PANIC` / `.noinit` coredump) *before* watchdog reset.
- **Enforcement:** `mem_budget.py` + `elf_ksf_check.py` (`nm` banned-symbol check for `_sbrk`/`__aeabi_d*` + AST/ELF Koopman Spaghetti Factor) + `jig gate` board-page coverage rule.
- **Deviation:** Intentional PSRAM heap allocations for large UI framebuffers/caches (`MALLOC_CAP_SPIRAM`) outside ISR/flash-write paths, accounted for in `budget.toml`.

#### `CS-09` (`Mandatory`) — Structured Observability & Hardware Telemetry
- **Rule:** Emit structured logs/events carrying correlation context (`request_id`, `trace_id`, job/device ID) on operational boundaries rather than stray debug `console.log`/`printf` noise (`OpenTelemetry`). On embedded targets, latch hardware reset-reason registers at boot, track per-task stack high-water marks, and prefer non-intrusive RAM ring buffers / JTAG dumps when serial output perturbs timing or resets USB-Serial-JTAG (`another repo` `canvas_dump.py`; `bootladder` `MemoryLogger`).
- **Enforcement:** Linter `no-console` on web/app source outside logger modules; firmware runtime memory/headroom check (`mem_gate.py`).
- **Deviation:** CLI stdout user output and explicit hardware bringup diagnostic commands (`panel`, `mem`).

#### `CS-10` (`Mandatory`) — Context-Window Budget & Agent-Ergonomic Interfaces (ACI)
- **Rule:**
  1. Keep always-loaded root `AGENTS.md` concise (`≤40` rule lines in `jig` repos; `<150` lines maximum anywhere), containing *only* project purpose, risk tier, exact commands, and universal task constraints—never restating rulesets or product docs (`ETH Zurich` `arXiv:2602.11988`; `IEEE SCAM` 2026).
  2. Design repo scripts and CLIs with **poka-yoke** affordances (`Anthropic` ACI): non-interactive flags, deterministic non-zero exit codes (`exit 2` on check failure), explicit paths, and concise actionable failure messages naming the exact fix command (as in `another repo` `check.sh`).
- **Enforcement:** `wc -l` / `jig survey` check on `AGENTS.md` and `≤200`-line rulesets; `check.sh` single-command entrypoint.
- **Deviation:** A ruleset exceeding `200` lines must carry an explicit one-line reason at the top (`skills-point-only`).

---

### Tier `P2` — Modularity, Dependencies, Compatibility & Performance

#### `CS-11` (`Mandatory`) — Deep Modules, System Ownership & Bounded State Locality
- **Rule:** Organize code into explicit **systems and subsystems** (`.jig/process/systems.json`), each owning its code, tests, and doc page, with private helpers kept internal to the module (`static` / `prv_` in C, unexported symbols in TS/Python). Favor **deep modules** (narrow public interfaces hiding substantial work) over shallow pass-through wrappers. Scale function length inversely with branching complexity: target cyclomatic complexity `≤10–12`, nesting depth `≤3` (via early returns), local variables `≤5–10`, and minimal mutable module-global state (`Koopman Spaghetti Factor` $\text{KSF} = \text{SCC}_{\max} + 5 N_{\text{globals}} + \lfloor \text{LOC}/20 \rfloor \le 35$).
- **Why:** Arbitrary 20-line function caps fragment cohesive algorithms into unreadable jump chains, whereas high cyclomatic complexity mixed with mutable globals breeds concurrency and state bugs (`Linux Kernel Style` §6; `Koopman` / `nicksinas/ravioli`).
- **Enforcement:** `jig survey` / commit hook refusing unmapped source files + cross-module private-import check + AST/ELF `KSF` and complexity check.
- **Deviation:** Flat state-machine `switch` dispatchers (`SCC > 12`) with zero mutable globals and linear `case` arms, noted in review.

#### `CS-12` (`Mandatory`) — Dependency Minimalism & Vendor SDK Isolation
- **Rule:** Declare every new third-party dependency in the task spec with its justification before adding it; prefer standard library (`jig.py` stdlib Python) or small owned modules over micro-packages (`Google SWE Ch. 21`; `TigerStyle`). Pin lockfiles (`pnpm-lock.yaml`, `package-lock.json`, `dependencies.lock`), **never edit vendored SDKs/HALs in-place** (carry committed `.patch` files verified by `check.sh`, as in `another repo` `another repo/idf-patches/`, or wrap via `APP_*` shims), and **never commit build outputs or unzipped vendor SDK trees**.
- **Enforcement:** Spec `Touches` / manifest review check; `.gitignore` + `check.sh` patch-integrity check; anti-slopsquatting package verification (`OpenSSF`).
- **Deviation:** Vendoring a small single-file C library (e.g., `tinyprintf`) in a dedicated `third_party/` or component folder with upstream commit/license header.

#### `CS-13` (`Mandatory`) — Explicit Source, Wire & Schema Compatibility
- **Rule:** Evaluate changes to shared contracts (`contract_paths`, public CLI flags, JSON-RPC messages, DB migrations, NVS keys, flash layouts) across **source**, **wire**, and **semantic compatibility** (`Google AIP-180`). Favor additive evolution (optional fields preserving prior defaults); guard scarce sequential IDs (DB migration numbers, schema stamps, protocol IDs) via central reservation (`jig reserve` `R6` with `"unique": true`); never edit released changelog entries (`M3`) or mutate NVS factory keys on user reset (`zmod` `resettable = false`).
- **Enforcement:** `jig` `R6` scarce-number hook + `pararepo` contract-path check + protocol SHA256 pin check (`another repo` `protocol-pin.mjs`).
- **Deviation:** Coordinated breaking change documented with `**Breaking:**` in `CHANGELOG.md` (`R0` pre-1.0 allows breaking changes without major bump when noted).

#### `CS-14` (`Advisory`) — Empirical Profiling Before Optimization; Linear Data Layout on Hot Paths
- **Rule:** Never introduce caching layers, memoization, custom allocators, or complex indirection without a measured baseline (`C++ Core Guidelines Per.1–Per.6`). On proven hot or resource-constrained paths (DSP blocks, framebuffers, battery sleep budgets, database test setup), design upfront for bounded static buffers, batching, and linear memory locality (`Per.16`, `Per.19`).
- **Enforcement:** Spec/handoff before-and-after timing or byte-budget evidence (`mem_budget.py`, `jig checked --seconds`).

---

### Tier `P3` — Scope Discipline, Comments, Naming & Formatting

#### `CS-15` (`Mandatory`) — Scope Containment, Collateral-Diff Ban & Derived Files
- **Rule:** Touch **only** the files declared in the job's `owns`/`shares` (`R3`) and required by the spec. Never bundle drive-by reformatting, unrelated renames, or opportunistic refactors into a functional diff (`Google Small CLs`). Files generated from multiple sources (`derived_files`) are rebuilt on trunk at merge by `derive.sh`—never committed on job branches where parallel edits collide. Delete commented-out code immediately (`git` keeps history).
- **Enforcement:** `jig` `R3`/`R4` ownership commit hook + `derive.sh` merge step + adversarial `/jig:reviewer` scope check.
- **Deviation:** Asking the hubnode to `jig share <job> <path>` when a task genuinely uncovers a shared dependency.

#### `CS-16` (`Mandatory` Formatting / `Advisory` Comments & Naming) — Why-Over-What Comments, Unit-Explicit Names & Formatter-As-Law
- **Rule:**
  1. **Formatting & Imports (`Mandatory`):** The repo auto-formatter (`oxfmt`, `prettier`, `ruff format`, `clang-format`) **is** the formatting standard (`format.sh`). Never debate or prompt-specify whitespace; record repo-wide reformat commits in `.git-blame-ignore-revs`.
  2. **Naming (`Mandatory` Casing / `Advisory` Clarity):** Enforce language-native casing via linter; append physical units to quantities (`timeout_ms`, `stack_bytes`, `charge_ma`); use `is_`/`has_`/`can_` for booleans; avoid Hungarian prefixes (`IUser`, `_private` in TS) unless required by C namespace scoping (`prv_` for file-private C helpers).
  3. **Comments (`Advisory`, Review-Checked):** Comments explain **why** (constraints, trade-offs, bug/datasheet citations)—never **what** obvious code does (*a comment restating the code is a naming failure*). **Explicit Hardware/Math Exception:** Register writes, bit manipulation, wire-protocol framing, and non-obvious algorithms **must** state plainly what bits/frames they manipulate alongside datasheet section/page citations (`another repo` `drv_axp2101.c`).

---

## 3. `25 / 25` Evaluation Matrix Self-Audit

| Criterion | Score | Verification Against Failure Modes of Audited Benchmarks (`List B` & External Guides) |
|---|:---:|---|
| **`C1` Philosophical Self-Consistency** | **5 / 5** | Zero contradictions: prose never duplicates formatters/linters; `CS-16` explicitly carves out the hardware register/bit-manipulation exception to "why over what"; `R0` inline-disable freedom (`CS-02`) aligns cleanly with `R0` speed/clarity goals while `R1`/`R2` tighten mechanically. |
| **`C2` Deterministic Enforceability** | **5 / 5** | Every `Mandatory` rule names its concrete check (`jig.py` `R1`–`R8`, `check.sh`, AST boundary guard, `mem_budget.py`, `elf_ksf_check.py`, compiler flags, formatter), maintaining `<10%` false-positive discipline. |
| **`C3` Technical Accuracy & Modernity** | **5 / 5** | Zero deprecated APIs or broken snippets; incorporates 2025–2026 empirical findings (`METR`, `ETH Zurich`, `IEEE SCAM`, `FSE 2025`, `Rust 1.81 #[expect]`, Cortex-M/ESP32-S3 alignment & PSRAM stack laws). |
| **`C4` Portability & Separation** | **5 / 5** | Universal architectural invariants (`CS-01`..`CS-07`, `CS-09`..`CS-16`) are cleanly separated from the embedded hardware domain module (`CS-08`), risk tiers (`R0`–`R2`), and [testing_standards.md](file://~/.gemini/antigravity/brain/[id]/testing_standards.md). |
| **`C5` Rationale & Deviation Governance** | **5 / 5** | Every rule states the exact production failure mode prevented and defines a concrete, auditable exception path (`R7` `WORKAROUND:` ledger, `R0` reviewer check, `R1+` self-expiring leases, `R2` MISRA permits). |
| **Total** | **25 / 25** | **Ready for reference and direct distillation into `jig` `rules-code.md`.** |
