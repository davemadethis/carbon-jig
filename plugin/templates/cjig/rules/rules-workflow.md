# Workflow and coordination rules

## Nodes and roles

- **Hubnode** (owner's session on trunk): drafts specs from conversation, manages `.cjig/roadmap.json`
  and `.cjig/staging/`, opens jobs (`cjig open`), dispatches worker and fresh-context reviewer
  subagents, grants shared paths (`cjig share`), runs `cjig gate`, merges (`cjig merge` on owner's
  word), and cuts releases. Never builds opened job work or runs reviews inline on trunk.
- **Worker subagent** (subnode in `.cjig/worktrees/<job>`): every opened job always runs in a
  dedicated worker subagent (`cjig brief work <job>` $\rightarrow$ `invoke_subagent`) working
  exclusively inside `.cjig/worktrees/<job>` (gitignored outside `.git/`, overridable via
  `worktrees_dir` in `config.json` or `cjig open --worktree <path>`). Reused via `send_message` for
  fix rounds and handoff; never self-reviews.
- **Fresh-context reviewer & investigator subagents**: every review always runs in a separate,
  fresh-context reviewer subagent (`cjig brief review <job>` $\rightarrow$ `invoke_subagent`, never
  reusing the worker's conversation). Bugs and 3-strike stalls run in an **investigator** subagent
  (`cjig brief investigate <job>`). Working solo with no open jobs uses the same
  review $\rightarrow$ handoff $\rightarrow$ gate discipline on a branch.

## Content-addressed reviews, strikes and handoffs

Reviews and check runs bind to **content hashes**, not brittle commit SHAs alone:
- **`Code-Hunk-Hash`:** hashes all non-paperwork diffs between trunk and `HEAD`. Editing a handoff
  note, deferred file, doc page, decision record or clean `cjig catch-up` leaves `Code-Hunk-Hash`
  unchanged — **spending zero redundant re-reviews or full re-checks**.
- **Separate code defects from evidence gaps:** `cjig reviewed` records `--blocking B`,
  `--should-fix S`, `--optional O`, and `--evidence E`:
  - `--evidence E` blocks `cjig handoff` until supplied or cleared on the owner's word
    (`cjig ruled <job> "<words>"`), and **costs zero strikes**.
  - Only `--blocking > 0` counts toward the **3-strike rule**. At strike 3, `cjig reviewed` refuses
    further reviews until `/cjig-investigator` (`≤3` whys, `[seen]`/`[assumed]` givens, working
    sibling path one layer up) commits a spec carrying `Bug-for: <job>`.
  - One should-fix round per handoff takes at most as many optionals as should-fixes (`O <= S`);
    un-taken items go into `.cjig/deferred/<job>.md` for release retro.
- **Note-only handoff commits:** `cjig handoff` refuses dirty code/doc files so the handoff commit
  records only `.cjig/handoffs/<job>-<date>.md` (plus `.cjig/deferred/<job>.md`), preserving
  `Scope:` and `Source:` from the spec and answering fold-in for touched system pages and `T4` flags.

## Roadmaps, staging, shared `repos.json` and tool feedback

- **Shared registry (`cjig repos`):** reads and writes `~/.config/jig/repos.json` (`$JIG_CONFIG`)
  non-destructively across `carbon-jig` and original `jig`, computing `kind` live and refusing
  punctuation near-misses (`MyApp` vs. `my-app`).
- **Bidirectional staging (`cjig staging`):** validates all 8 `KINDS` (`spec`, `doc`, `decisions`,
  `user-story`, `feature-request`, `feedback`, `roadmap`, `pin-bump`), orders batches by `after:`,
  routes across `.cjig/staging/`, `.jig/project/staging/`, and `.jig/staging/`, and maps incoming
  `.jig/...` destinations onto `.cjig/...` paths on `resolve`.
- **Owner-triggered feedback (`cjig-feedback` / `cjig-fix`):** when a session hits a defect in `cjig`,
  it states what broke and stops — never editing `.cjig/cjig.py` or `.cjig/rules/`. On owner request,
  `cjig-feedback` investigates and files `feedback-<repo>-<date>-<slug>.md` to `carbon-jig` (or
  `~/.config/jig/feedback/` when unregistered) without touching the reporting repo's git tree.
- **Roadmap & intra-scope DAGs (`cjig roadmap`):** phases follow `Prototype` (Greek) $\le$ `Pilot` $\le$
  `Production` order; `no_phase` supports both loose entries and named **unphased scopes**
  (`No phase/<scope>`, promotable via `cjig roadmap place <scope> <phase>`). Held entries
  (`staged:<file>` or `spec:<name>`) support intra-scope `after` DAGs (parallel roots + joins) and stay
  two-way synced with each spec's `Scope:` line.

## Pre-commit and board rules (run from trunk's `.cjig/cjig.py`)

- **R1** Trunk checkout stays on trunk while jobs are open.
- **R2** Off-trunk commits come from their registered job worktree (or `propose/` branch).
- **R3** A job edits only its `owns`, `shares`, `common`, new files, or append records.
- **R4** Another open job's `owns` is strictly exclusive, deletes and renames included.
- **R5** `.cjig/config.json`, `systems.json`, `jobs.json` and `roadmap.json` change on trunk only.
- **R6** Scarce counters (`reserve` in `config.json`, optional `"unique": true`) require reservation.
- **R7** `WORKAROUND:` comments in code and `.cjig/workarounds/?-<slug>.md` records come and go in
  the same commit (`[seen]`/`[assumed]`).
- **R8** Upstream `after` dependencies (open jobs, unopened waiting specs, staged entries, scopes, and
  phases) must merge on trunk before `cjig open` or `cjig gate`.
- **Roadmap & staging hooks:** `.cjig/roadmap.json` rejects duplicate JSON keys, unknown fields, bad
  `touches` pages, dropped scopes still cited in `specs/` or `handoffs/`, self-waits, and dependency
  rings; `STAGED_CITE` forbids committed `docs/` or `specs/` citing `.cjig/staging/<file>.md`, and
  tracked files in `.cjig/staging/` must be held in `roadmap.json`.
- **D3 / D4** Trunk decision records (`.cjig/decisions/NNNN-*.md`) change only on `- **Status:**`;
  released `CHANGELOG.md` headings are frozen (`[YANKED]` aside). Pending `?-*.md` records are
  numbered automatically at `cjig merge`.
- **F1** When `.cjig/para.json` pins `contract_paths` from a metarepo, touching one requires a
  `meta: <proposal | none — reason>` line in the job's spec.
