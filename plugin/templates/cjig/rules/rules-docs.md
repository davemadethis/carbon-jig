# Documentation rules

## Page contract

Each system in `.cjig/systems.json` owns one descriptive page under `docs/`: flat at
`docs/<system>.md` (or `docs/<system>/<subsystem>.md`), moving into `docs/<system>/<system>.md`
once it holds companion files, subsystem pages or a `datasheets/` directory.

A page states what is true of its system on trunk today in plain present tense — never a plan,
changelog, or repo workflow guide. Keep sections in this order (`.cjig/templates/page.md`):

1. **Lead paragraph** (no heading): what the system is and why it exists.
2. **Body sections**, named for the system's nouns (`Schema`, `Parser`, `Renderer`), never genre
   placeholders (`Overview`, `Notes`, `Misc`).
3. **`## Talks to`** *(optional)*: what crosses the system's boundary.
4. **`## Invariants`** *(optional)*: only load-bearing facts, each stating **why** it must hold and
   **what test or hardware check** holds it (`- Frames <= 4 KB — fits RX ring; held by test_proto`).
   "Held by code review" is not an invariant holder; put un-checked facts in the body.

## Boundaries and homes

- **Product vs. project and process (`D1`, `STAGED_CITE`).** Pages and decision records never cite root
  instruction files (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `README.md`) or project state
  (`.cjig/specs/`, `.cjig/handoffs/`, `.cjig/roadmap.json`), and committed pages/specs never cite
  transient `.cjig/staging/<file>.md` paths (`STAGED_CITE`). When a job renames a `docs/` page,
  `cjig merge` automatically retargets matching `touches` entries in `.cjig/roadmap.json`.
- **Unique headings (`D2`).** Each heading on a `docs/` page is unique so `docs/x.md § Heading`
  addresses are unambiguous.
- **One home per document:** always-loaded rules in `AGENTS.md` (`≤40` lines); system truth in
  `docs/`; how the repo is worked in `.cjig/process.md`; tasks in flight in `.cjig/specs/`;
  lasting choices in `.cjig/decisions/`; open research in `.cjig/ideas/`; code patches in
  `.cjig/workarounds/`; deferred review notes in `.cjig/deferred/`; outsider intro in `README.md`;
  release notes in `CHANGELOG.md`.

## Boards and datasheets

Every hardware board the repo targets has a page made from `.cjig/templates/hardware.md` out of an
external spec sheet or schematic (never copied blindly from code) and listed in `boards` in
`.cjig/systems.json`. Vendor PDFs sit in `<page-folder>/datasheets/` (or the nearest shared parent
`datasheets/`), linked with source URL, retrieval date and 12-char SHA256 prefix. Whether PDFs are
tracked or gitignored follows `reference_files` (`commit` | `ignore`) in `.cjig/config.json`.
