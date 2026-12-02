# worktrees-outside-dotgit: move job worktrees out of `.git/` so Antigravity does not guard every worker write

Scope: No phase
Kept separate from .cjig/specs/cjig-feedback.md: `worktrees-outside-dotgit` relocates job and gate worktrees out of `.git/`; `cjig-feedback` adds shared `repos.json`, cross-repo staging, and feedback skills.
Kept separate from .cjig/specs/cjig-roadmap-parity.md: `worktrees-outside-dotgit` relocates worktree paths and adds globber warnings; `cjig-roadmap-parity` adds roadmap validation, `Scope:`/`holds` sync, and intra-scope `after` DAGs.
Source: another repo hubnode chat / 2026-12-02 / the owner (owner) — filed in lieu of `cjig feedback` (staged as worktrees-outside-dotgit.md): Antigravity `.git/**` write guard and sandbox blocked worker edits inside `.git/cjig/worktrees/<job>`

## Incident Report

- **Date / Context:** 2026-12-02, dogfooding `carbon-jig` `v1.0.0` in `~/Documents/GitHub/another repo` (`archetype=desktop`, `risk=R0`).
- **Trigger:** Hubnode opened Phase 1 job `another repo-foundation` via `python3 .cjig/cjig.py open another repo-foundation ...` and dispatched a `self` subagent worker into the worktree created by `cjig open` at `.git/cjig/worktrees/another repo-foundation`.
- **Observed failure (`[seen]`):**
  1. **Per-file Antigravity `.git/**` write guard popups:** Every `write_file` call inside `.git/cjig/worktrees/another repo-foundation/` triggered a manual permission prompt regardless of workspace trust.
  2. **Terminal sandbox friction inside `.git/`:** Sandboxed `run_command` calls (`cjig open`, builds, test runners writing temp/build files) hit `Operation not permitted` on paths inside `.git/`.
  3. **Root cause (`[seen]`):** `src/cjig/workflow.py` hardcoded job and gate worktrees inside `common / "cjig" / "worktrees" / ...` across `open`, `gate`, `merge`, `next`, and `brief`.
- **What did NOT fail (`[seen]`):** `.git/cjig/enabled` and `.git/hooks/` are never edited by workers during normal development, so keeping the opt-in sentinel inside `.git/` continues to protect untrusted clones cleanly.

## Original `jig` Cross-Check (`[seen]`)

1. **Trunk globber safeguard:** Defaulting worktrees to `.cjig/worktrees/<job>` (gitignored via `.cjig/worktrees/.gitignore` containing `*\n!.gitignore\n`) hides worktrees from `git`, `rg`, `fd`, and `_iter_repo_files`. Because `tsc`, `vitest`, `jest`, and `eslint` may traverse dot-directories unless excluded, `cjig survey` (and `cjig check` when open worktrees exist under `.cjig/worktrees/`) warns if `tsconfig*.json` lacks `.cjig` in `"exclude"` or `vitest.config.*` / `jest.config.*` / `eslint.config.*` lacks `.cjig` ignores. `.cjig/config.json` (`"worktrees_dir"`) and `cjig open --worktree <path>` (`jobs.json` `"worktree"`) allow overriding the worktree location.
2. **Job-name stem & gate-scratch collision guards:** `file_safe_job_name(name)` (`name.replace("/", "-")`) refuses job names starting with `_gate-` or `gate-` and refuses opening a job whose `file_safe_job_name(name)` collides with an already-open job (`a/b` vs. `a-b`).
3. **Worktree lookup & cleanup parity:** Resolve open job worktrees via `jobs[name].get("worktree")`, `git worktree list --porcelain` (`branch refs/heads/<branch>`), default `.cjig/worktrees/<safe_job>`, and legacy fallback `common / "cjig" / "worktrees" / <job>`. On `cjig merge`, leave dirty worktrees (`git status --porcelain` non-empty) and their branches intact with a warning, and report count/names of gitignored build artifacts removed alongside a clean worktree.

## Intent

Relocate `carbon-jig` job worktrees and temporary `_gate-<job>` checkouts outside `.git/` into `.cjig/worktrees/` by default (configurable via `config.json` `"worktrees_dir"` or `cjig open --worktree <path>`) so Antigravity agents and sandboxed commands can edit, build, and test inside job worktrees with zero `.git/**` prompts while keeping trunk clean and preserving `R1`–`R5` worktree isolation.

## Done when

- [ ] A single helper (`job_worktree_path` in `src/cjig/core.py`) replaces all hardcoded `common / "cjig" / "worktrees"` sites in `src/cjig/workflow.py` (`open`, `gate`, `merge`, `next`, `brief`) so new job and gate worktrees live outside `.git/` (default `.cjig/worktrees/<job>`, gitignored via `.cjig/worktrees/.gitignore`, with optional `--worktree <path>` stored in `jobs.json`, `"worktrees_dir"` in `config.json`, and fallback lookup for legacy `.git/cjig/worktrees/<job>`).
- [ ] `cjig open` enforces `file_safe` collision guards (`_gate-` / `gate-` prefix refusal and `a/b` vs. `a-b` open-job stem collision refusal), and `cjig merge` resolves worktrees via `jobs.json` / `git worktree list --porcelain`, keeping dirty worktrees intact and reporting ignored files removed with clean ones.
- [ ] Trunk `git status` stays clean while jobs are open, `cjig lint` and `cjig survey` ignore `.cjig/worktrees/**`, `cjig survey` warns when `tsconfig*.json` (or `vitest`/`jest`/`eslint` config) lacks `.cjig` exclusion while using `.cjig/worktrees`, and `R1`–`R5` pre-commit hooks still distinguish the trunk checkout from job worktrees accurately (`find_git_roots` returns `worktree_top != main_checkout_top`).
- [ ] Antigravity lifecycle hooks (`plugin/hooks/session_start.py`, `post_edit_format.py`, `stop_check.py`) detect job worktrees at the new path and continue gating execution on `.git/cjig/enabled`.
- [ ] `plugin/templates/cjig/cjig.py` and `.cjig/cjig.py` are rebuilt cleanly (`python3 scripts/build_cjig.py --check` passes), and `plugin/templates/cjig/rules/rules-workflow.md` + `docs/engine.md` reflect the new worktree path.
- [ ] `tests/smoke.py` verifies both:
  - Opening, editing, reviewing, gating, and merging a job whose worktree is strictly outside `.git/` (asserting `".git" not in wt.parts` and trunk `git status` remains clean).
  - Refusal/guard behavior still holds (`R1`/`R2`/`R3`/`R4`/`R5` enforced in the relocated worktree, `_gate-` / stem-twin `cjig open` refused, `tsconfig.json` missing `.cjig` exclude flagged by `survey`, dirty worktree preserved on `merge`, and un-enabled checkouts remain blocked).
- [ ] `python3 .cjig/cjig.py check --full` exits `0`.

## Out of scope

- Changing `.git/cjig/enabled` (remains inside `.git/` as the untracked local opt-in sentinel so untrusted cloned repos cannot enable hooks via tracked files).
- Implementing `cjig feedback` (tracked separately in `.cjig/specs/cjig-feedback.md`).

## Touches

- `src/cjig/core.py`, `src/cjig/code_test_lint.py`, `src/cjig/workflow.py`
- `plugin/templates/cjig/cjig.py`, `.cjig/cjig.py`, `.cjig/worktrees/.gitignore`, `plugin/templates/cjig/worktrees/.gitignore`
- `plugin/templates/cjig/rules/rules-workflow.md`, `.cjig/rules/rules-workflow.md`, `docs/engine.md`
- `plugin/hooks/session_start.py`
- `tests/smoke.py`

## Alternatives considered

- **Keep worktrees in `.git/cjig/worktrees/<job>` and ask users to approve `.git/` writes** — rejected: Antigravity's `.git/**` write guard fires per file and cannot be disabled from chat, making multi-file subagent builds unusable (`[seen]`).
- **Put worktrees outside the workspace directory by default (e.g., `/tmp/` or `../`)** — rejected as default: paths outside the active workspace trigger Antigravity out-of-workspace permission/sandbox blocks (`[seen]`). Keeping `.cjig/worktrees/` inside the workspace avoids both `.git/**` guards and out-of-workspace blocks.
