# Workflow and coordination rules

## Nodes and roles

- **Hubnode** (owner's session on trunk): drafts specs from conversation, opens jobs (`cjig open`),
  grants shared paths (`cjig share`), runs `cjig gate`, merges (`cjig merge` on owner's word), and
  cuts releases.
- **Subnode** (isolated session or subagent): works in `.git/cjig/worktrees/<job>` as **worker**,
  runs a fresh-context **reviewer** (`cjig brief review <job>`), or runs **investigator** on bugs.
  Working solo with no open jobs uses the same review $\rightarrow$ handoff $\rightarrow$ gate discipline on a branch.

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
  records only `.cjig/handoffs/<job>-<date>.md` (plus `.cjig/deferred/<job>.md`), answering fold-in
  for every touched system page and any `T4` assertion-shrink flags.

## Pre-commit and board rules (run from trunk's `.cjig/cjig.py`)

- **R1** Trunk checkout stays on trunk while jobs are open.
- **R2** Off-trunk commits come from their registered job worktree (or `propose/` branch).
- **R3** A job edits only its `owns`, `shares`, `common`, new files, or append records.
- **R4** Another open job's `owns` is strictly exclusive, deletes and renames included.
- **R5** `.cjig/config.json`, `systems.json`, `jobs.json` and `roadmap.json` change on trunk only.
- **R6** Scarce counters (`reserve` in `config.json`, optional `"unique": true`) require reservation.
- **R7** `WORKAROUND:` comments in code and `.cjig/workarounds/?-<slug>.md` records come and go in
  the same commit (`[seen]`/`[assumed]`).
- **R8** Jobs listed in `after` must merge before `cjig gate`.
- **D3 / D4** Trunk decision records (`.cjig/decisions/NNNN-*.md`) change only on `- **Status:**`;
  released `CHANGELOG.md` headings are frozen (`[YANKED]` aside). Pending `?-*.md` records are
  numbered automatically at `cjig merge`.
- **F1** When `.cjig/para.json` pins `contract_paths` from a metarepo, touching one requires a
  `meta: <proposal | none — reason>` line in the job's spec.
