# cjig-feedback: add original `jig` feedback loop, shared `repos.json`, and bidirectional staging

Scope: No phase
Kept separate from .cjig/specs/worktrees-outside-dotgit.md: `worktrees-outside-dotgit` relocates job worktrees out of `.git/`; `cjig-feedback` adds shared `repos.json`, staging, and feedback skills.
Kept separate from .cjig/specs/cjig-roadmap-parity.md: `cjig-feedback` lands the shared `~/.config/jig/repos.json` registry, base `cjig staging` (`list`/`check`/`resolve`/`drop`/forward) with bidirectional `jig` ↔ `carbon-jig` path compatibility, `~/.config/jig/feedback/` fallback routing, and `cjig-feedback` / `cjig-fix` / `cjig-repos` / `cjig-stage` skills first; `cjig-roadmap-parity` layers `roadmap.json` validation, `Scope:` ↔ `holds` sync, `finish_held` commits, and intra-scope DAGs on top.
Source: another repo hubnode chat / 2026-12-02 / the owner (owner) (staged as cjig-feedback.md): add original `jig` feedback mechanism, shared `repos.json`, and bidirectional `jig` ↔ `carbon-jig` staging

## Origin Notes

- The owner, 2026-12-02: "Stage a spec for cjig:feedback and note that the original jig has a feedback mechanism that cjig should base it on, so that hub should ask to see it before it resolves the spec."
- The owner, 2026-12-02: "Also make sure that a requirement of carbon-jig is that it can stage to an original jig repo and it can be staged to by an original jig repo."
- Cross-repo audit, 2026-12-02: Inspected original `jig` (`v0.19.0`) directly so `carbon-jig` has complete `[seen]` ground truth.

## Intent

Give `carbon-jig` full parity with original `jig`'s end-to-end tool-feedback loop and cross-repo staging transport — owner-triggered investigation and filing (`cjig-feedback` + CLI helper), shared `~/.config/jig/repos.json` lookup (`cjig repos`) with `~/.config/jig/feedback/` fallback, bidirectional `jig` ↔ `carbon-jig` staging (`cjig staging`), and hubnode triage in `carbon-jig` (`cjig-fix`) — while leaving adopting repositories' tracked git trees untouched and keeping `plugin/templates/` completely generic.

## Givens (`[seen]` in `carbon-jig` `v1.0.0` and original `jig` `v0.19.0`)

- `[seen]` `src/cjig/workflow.py` previously lacked `repos`, `staging`, and `feedback` commands, and `plugin/skills/` lacked `cjig-feedback`, `cjig-fix`, `cjig-repos`, and `cjig-stage`.
- `[seen]` Original `jig` implements feedback as a 4-part system built on `investigator` + `repos.json` + `staging` (`kind: feedback`):
  1. **Owner-Only Filing Wrapper (`cjig-feedback`, `disable-model-invocation: true`):** Runs only when the owner explicitly asks; wraps `cjig-investigator` pointed at `.cjig/cjig.py`, `.cjig/rules/`, hooks, and skills; files `feedback-<repo>-<YYYY-MM-DD>-<slug>.md` carrying `staged`, `target`, `kind: feedback`, `change: new`, `destination: a fix in carbon-jig`, `source`, `from`, `cjig_version` (12 hex chars of `git hash-object .cjig/cjig.py`), `status: staged`; modifies zero files in the reporting repo.
  2. **Shared Machine Repo Registry & Fallback Folder:** `$JIG_CONFIG` if set, else `${XDG_CONFIG_HOME:-~/.config}/jig/repos.json`, with fallback folder `repos_file().parent / "feedback"`. Preserves all unknown entry keys (`aliases`, `designer`, `version`, etc.), reads `kind` live from `.cjig/config.json` or `.jig/process/config.json` / `.jig/config.json` rather than persisting `kind`, matches names case-insensitively across listed names + `aliases` + checkout `config.json` `name`, refuses punctuation-only near-misses (`NorthStar` vs. `north-star`), and prints `"tool reports wait in ~/.config/jig/feedback while the carbon-jig repo isn't registered"` when `repo_path("carbon-jig")` is `None`.
  3. **Staging Engine & Bidirectional `jig` ↔ `carbon-jig` Interoperability:** Validates `KINDS = ("spec", "doc", "decisions", "user-story", "feature-request", "feedback", "roadmap", "pin-bump")` and `HEADER_KEYS = ("staged", "target", "kind", "change", "destination", "source", "status")`; requires `from:` for `feedback`; supports outbound detection across `.cjig/staging/`, `.jig/project/staging/`, and `.jig/staging/`; maps incoming `.jig/...` relative destinations onto `.cjig/...` paths on `resolve`; orders batches by `after:` with cycle detection; verifies `Source: <source> (staged as <file name>)` and `Touches` overlap (`Kept separate from <spec>: <reason>`) when resolving `feedback` in `carbon-jig`.
  4. **Hubnode Triage Workflow (`cjig-fix`):** Groups feedback reports by root cause, runs `cjig-investigator`, applies the `General?` filter, and executes one of 5 decisions (`Too specific`, `Correction`, `Workaround for one repo`, `Already fixed`, `Can't reproduce` via `cjig staging --conclude <file> --about "..."` stored in `<git-common-dir>/cjig/triage.json`).

## Done when

- [ ] `cjig repos` (`list`, `add`, `rename`, `remove`, `alias`, `which`) is implemented using stdlib Python only, reading/writing `~/.config/jig/repos.json` (`$JIG_CONFIG` / `$XDG_CONFIG_HOME/jig/repos.json`), preserving all unknown entry keys (`aliases`, `designer`, `version`, etc.) across `jig` ↔ `cjig`, matching names/aliases/board-names case-insensitively, refusing punctuation-only near-misses, and printing the `~/.config/jig/feedback` fallback notice when `carbon-jig` is unregistered.
- [ ] `cjig staging` (`list`, `check <file>…`, `resolve <file>`, `drop <file> [--reason ...]`, `--conclude <file> --about ...`) validates all 8 `jig` `KINDS` (`feedback` requiring `from:`), runs standalone outside any repo for `staging check`, orders batches by `after:` with cycle detection, reads/resolves/drops from both `.cjig/staging/` and `~/.config/jig/feedback/` (when addressed here), forwards foreign `target:` files across `.cjig/staging/`, `.jig/project/staging/`, and `.jig/staging/`, and maps incoming `.jig/...` destinations onto `.cjig/...` paths on `resolve`.
- [ ] `cjig feedback` CLI helper stamps `from` + `cjig_version` (`git hash-object .cjig/cjig.py`[:12]), validates the report, avoids filename collisions, routes to registered `<target>` staging or `~/.config/jig/feedback/`, and leaves `git status --porcelain` in the reporting repo completely empty.
- [ ] `cjig status`, `cjig next`, and `plugin/hooks/session_start.py` surface staged files and waiting `~/.config/jig/feedback/*.md` reports addressed to the current repo (pointing `carbon-jig` trunk sessions at `cjig-fix` for untriaged feedback and surfacing `concluded` reports for owner decision).
- [ ] Four plugin skills (`plugin/skills/cjig-feedback/SKILL.md` with `disable-model-invocation: true`, `plugin/skills/cjig-fix/SKILL.md`, `plugin/skills/cjig-repos/SKILL.md` with `disable-model-invocation: true`, and `plugin/skills/cjig-stage/SKILL.md` preserving `The owner, <YYYY-MM-DD>: "<exact words>"` and `; unreviewed` provenance rules) plus updates to `cjig-hub`, `rules-workflow.md`, `docs/engine.md`, and `docs/plugin.md` are shipped with `plugin/templates/` completely generic, and `python3 scripts/build_cjig.py --check` passes.
- [ ] `tests/smoke.py` (with `JIG_CONFIG` pointed at throwaway temp dirs so the host's real `~/.config/jig/repos.json` is never touched) tests both passing and refused cases:
  - `cjig repos` preserving `jig` `aliases`/`designer` keys, case-insensitive alias lookup, and punctuation near-miss refusal;
  - `cjig feedback` routing to `<carbon-jig>/.cjig/staging/` when registered and `~/.config/jig/feedback/` when unregistered, slug collision avoidance, missing-`from` / bad-header refusal in `cjig staging check`, and zero dirtying of the reporting repo;
  - Bidirectional staging: `cjig` forwarding/staging into an original `jig` repo layout (`.jig/project/staging/` and `.jig/staging/`) and `cjig staging resolve` landing a file staged by original `jig` (with `.jig/project/specs/...` destination mapping);
  - `cjig-fix` resolution flow: `cjig staging resolve` refusing `kind: feedback` until a `.cjig/specs/*.md` spec carries `Source: <source> (staged as <file>): <symptom>`, then unlinking the report cleanly once carried.
- [ ] `python3 .cjig/cjig.py check --full` exits `0`.

## Out of scope

- Relocating job worktrees outside `.git/` (tracked separately in `.cjig/specs/worktrees-outside-dotgit.md`).
- Full `.cjig/roadmap.json` schema, `Scope:` ↔ `holds` hooks, `finish_held` tracked staging commits, and intra-scope DAGs (tracked separately in `.cjig/specs/cjig-roadmap-parity.md`).
- Networked GitHub issue creation (feedback stays 100% local via `repos.json` + `staging/` / `feedback/`).

## Touches

- `src/cjig/core.py`, `src/cjig/repos_staging.py`, `src/cjig/workflow.py`
- `scripts/build_cjig.py`
- `plugin/templates/cjig/cjig.py`, `.cjig/cjig.py`
- `plugin/templates/cjig/rules/rules-workflow.md`, `.cjig/rules/rules-workflow.md`
- `plugin/hooks/session_start.py`
- `plugin/skills/cjig-feedback/SKILL.md`, `plugin/skills/cjig-fix/SKILL.md`, `plugin/skills/cjig-repos/SKILL.md`, `plugin/skills/cjig-stage/SKILL.md`, `plugin/skills/cjig-hub/SKILL.md`
- `docs/engine.md`, `docs/plugin.md`, `README.md`, `plugin/README.md`
- `tests/smoke.py`

## Alternatives considered

- **Record `carbon-jig` friction in the adopting repo's `.cjig/ideas/` or `.cjig/deferred/`** — rejected: mixes harness feedback into the adopting repo's product records and never routes back to `carbon-jig` (`[seen]`).
- **Invent a separate `~/.config/cjig/repos.json` registry instead of sharing `~/.config/jig/repos.json`** — rejected: breaks bidirectional `carbon-jig` ↔ `jig` staging across one machine (`[seen]`).
- **Write unregistered feedback reports to `/tmp/`** — rejected: OS temp cleanup deletes staged reports; `~/.config/jig/feedback/` persists beside `repos.json` (`[seen]`).
