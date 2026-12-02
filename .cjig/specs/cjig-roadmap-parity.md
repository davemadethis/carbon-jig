# cjig-roadmap-parity: bring `cjig` roadmap, scope-held staged specs, and dependency enforcement up to original `jig`

Scope: No phase
After: cjig-feedback
Kept separate from .cjig/specs/worktrees-outside-dotgit.md: `worktrees-outside-dotgit` relocates job worktrees out of `.git/`; `cjig-roadmap-parity` adds roadmap validation, `Scope:`/`holds` sync, and intra-scope `after` DAGs.
Kept separate from .cjig/specs/cjig-feedback.md: `cjig-feedback` lands shared `~/.config/jig/repos.json`, base `cjig staging`, and `~/.config/jig/feedback/` first; `cjig-roadmap-parity` layers `roadmap.json` validation, `Scope:` ↔ `holds` sync, `finish_held` tracked staging commits, and intra-scope `after` DAGs on top.
Source: another repo / another repo staging session / 2026-12-02 / the owner (owner) — filed in lieu of `cjig feedback` (staged as cjig-roadmap-parity.md): add `cjig roadmap`, unphased scopes with intra-scope `after` DAGs, and end-to-end `R8` enforcement

## Origin Notes

- The owner, 2026-12-02: "Dont put them in their own phases, make them depend on each other all within their own scope. Allow that repo to decide in which of it's pre-existing phases it can put that scope (it knows what must be built beforehand). If cjig's roadmap feature does not have the ability for scopes to hold staged specs with dependencies declared (who comes after whom) then let me know that, it would be a separate problem."
- The owner, 2026-12-02: "Stage a spec to cjig about it's roadmap functionality and how it needs to catch up to original jig in that respect."

## Incident & Gap Summary

1. **`.cjig/roadmap.json` in `carbon-jig` `v1.0.0` was an inert placeholder (`[seen]`):** No `cjig roadmap` command, schema/cycle/ref validation, `Scope:` ↔ `holds` check, or `cjig next` roadmap walk existed.
2. **`R8` (`after`) ignored unopened waiting specs and staged entries (`[seen]`):** `cmd_gate` checked only `if dep_job in jobs`, allowing downstream work to open or gate while an upstream dependency spec was still unopened or staged.
3. **Unphased scopes & intra-scope DAGs (`[seen]`):** External sessions staging multi-spec features must be able to group specs into a self-contained unphased scope (`No phase/<scope>`) with intra-scope DAG `after` dependencies (including parallel roots feeding a join) without inventing phases in the target repo, so the target hubnode can promote `No phase/<scope>` into `<phase>/<scope>` in one step.

## Intent

Bring `carbon-jig`'s roadmap and staging-to-roadmap pipeline up to parity with original `jig` (`v0.19.0`) — schema validation, `cjig roadmap` (`show`, `--json`, `--id`, `hold`/`unhold`, `place`, `--draft`/`--edit`), `cjig staging` (`resolve` rewriting held `staged:<file>` to `spec:<name>`), derived states, `Scope:` ↔ `holds` hook checks, `Scope:`/`Source:` handoff preservation, `docs/` rename `touches` retargeting, and `cjig next` roadmap walk — plus first-class **unphased scopes** (`No phase/<scope>`) and **intra-scope entry `after` DAGs** with end-to-end `R8` enforcement.

## Done when

- [ ] `src/cjig/` implements validated `.cjig/roadmap.json` parsing & commit-hook rules (`roadmap_shape`, duplicate-key rejection, `touches` `docs/` check + `cmd_merge` rename retargeting, `Scope:` ↔ `holds` two-way sync, `Scope:`/`Source:` preservation onto handoff notes before `cmd_merge` unlinks completed specs, dropped-scope protection across `specs/` and `handoffs/`, `STAGED_CITE` / unheld-tracked-staging refusals, and self-wait & cycle detection).
- [ ] `no_phase` supports both loose entries and named **unphased scopes** (`No phase/<scope>`), with a clean promotion command/edit (`cjig roadmap place <scope> <phase>` and `roadmap --edit`) moving `No phase/<scope>` into `<phase>/<scope>` and rewriting held specs' `Scope:` lines and `after` references atomically.
- [ ] Held entries inside a scope support DAG `after` dependencies (preserving parallel roots + joins across both `staged:<file>` and `spec:<name>`), rendered accurately in `cjig roadmap` and `cjig roadmap show` ASCII column charts.
- [ ] `cjig staging` (`list`, `check`, `resolve`, `drop`) validates staged YAML headers (`staged`, `target`, `kind`, `change`, `destination`, `source`, `after`), enforces topological `after` resolution order, and rewrites held `staged:<file>` entries in `.cjig/roadmap.json` to `spec:<name>` on `resolve` (carrying staged `after:` edges into spec `After:` / roadmap entry `after`).
- [ ] `cjig open`, `cjig gate` (`R8`), and `cjig next` read `.cjig/roadmap.json` + spec `After:`/`Scope:` state: `cjig next` proposes the earliest unblocked phased spec before `No phase` work, and `cjig open` / `cjig gate` refuse work whose upstream `after` ref (scope, phase, or intra-scope spec/staged entry) is not yet complete on trunk (fixing the `dep_job in jobs` loophole when upstream work is unopened).
- [ ] `plugin/templates/cjig/` (`cjig.py`, `templates/spec.md`, `rules/rules-workflow.md`, `rules/rules-docs.md`) and `plugin/skills/cjig-hub/SKILL.md` + `plugin/skills/cjig-init/SKILL.md` are updated and rebuilt (`python3 scripts/build_cjig.py --check` passes), keeping `plugin/templates/` completely generic.
- [ ] `tests/smoke.py` covers passing and refused throwaway-repo cases for: schema/cycle/duplicate-key/dropped-scope/`STAGED_CITE`/unheld-staging hook refusals, staging → `hold` → `resolve` → unphased scope placement into an existing phase, intra-scope parallel+join `after` DAGs, `docs/` rename `touches` retargeting on `merge`, and `R8` blocking against unopened upstream specs.
- [ ] `python3 .cjig/cjig.py check --full` exits `0`.

## Out of scope

- Metarepo / pararepo cross-repo family roadmaps (`move-in`, `propose/`, `docs/glossary.md` product ownership); standalone repository roadmaps (accepting `"products": []` in schema for forward compatibility) are the scope of this spec.
- Implementing `cjig feedback` transport itself (tracked separately in `.cjig/specs/cjig-feedback.md`).

## Touches

- `src/cjig/core.py`, `src/cjig/repos_staging.py`, `src/cjig/roadmap.py`, `src/cjig/rules_engine.py`, `src/cjig/workflow.py`
- `scripts/build_cjig.py`
- `plugin/templates/cjig/cjig.py`, `.cjig/cjig.py`
- `plugin/templates/cjig/templates/spec.md`, `.cjig/templates/spec.md`, `plugin/templates/cjig/rules/rules-workflow.md`, `.cjig/rules/rules-workflow.md`, `plugin/templates/cjig/rules/rules-docs.md`, `.cjig/rules/rules-docs.md`, `plugin/templates/AGENTS.md`
- `plugin/skills/cjig-hub/SKILL.md`, `plugin/skills/cjig-init/SKILL.md`, `plugin/skills/cjig-stage/SKILL.md`
- `docs/engine.md`, `docs/plugin.md`
- `tests/smoke.py`

## Alternatives considered

- **Force external sessions staging features to invent phases in the target repo's `.cjig/roadmap.json`** — rejected by owner (`2026-12-02`): only the target repo knows its pre-existing phases and prerequisites (`[seen]`).
- **Rely on linear array order inside `holds: [...]` with no per-entry `after` DAG** — rejected: forces independent prerequisites into a false serial order instead of letting parallel worktrees build them concurrently before their join spec (`[seen]`).
- **Keep `R8` checking only `dep_job in jobs`** — rejected: silently passes whenever an upstream dependency spec has not been opened as a job yet (`[seen]` in `src/cjig/workflow.py:717–719`).
