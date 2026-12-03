# Handoff: worktrees-outside-dotgit (parity batch: worktrees + feedback + roadmap)

- **Spec:** .cjig/specs/worktrees-outside-dotgit.md
- **Specs-Included:** .cjig/specs/worktrees-outside-dotgit.md, .cjig/specs/cjig-feedback.md, .cjig/specs/cjig-roadmap-parity.md
- **Scope:** No phase
- **Source:** another repo hubnode chat / 2026-12-02 / the owner (owner) — filed in lieu of `cjig feedback` (staged as worktrees-outside-dotgit.md): Antigravity `.git/**` write guard and sandbox blocked worker edits inside `.git/cjig/worktrees/<job>`
- **Source:** another repo hubnode chat / 2026-12-02 / the owner (owner) (staged as cjig-feedback.md): add original `jig` feedback mechanism, shared `repos.json`, and bidirectional `jig` ↔ `carbon-jig` staging
- **Source:** another repo / another repo staging session / 2026-12-02 / the owner (owner) — filed in lieu of `cjig feedback` (staged as cjig-roadmap-parity.md): add `cjig roadmap`, unphased scopes with intra-scope `after` DAGs, and end-to-end `R8` enforcement
- **Commit:** 905e26fb3cd9fb793998613fa76f730d465ccdfb
- **Code-Hunk-Hash:** 9ebe13daff11c293
- **Partial:** no
- **Deferred:** none

## Summary
- Relocated job and `_gate-<job>` worktrees outside `.git/` to gitignored `.cjig/worktrees/<job>` by default (`job_worktree_path`, `gate_worktree_path`, `--worktree` / `worktrees_dir` override, legacy `.git/cjig/worktrees/` fallback, `file_safe_job_name` stem/prefix collision guards, dirty-worktree merge preservation, and `tsconfig`/test-runner globber warnings).
- Added shared `~/.config/jig/repos.json` registry (`cjig repos`), bidirectional `jig` ↔ `carbon-jig` staging (`cjig staging`), investigated feedback filing (`cjig feedback` + `~/.config/jig/feedback/` fallback), `SessionStart`/`status`/`next` feedback triage surfacing, and four new plugin skills (`cjig-feedback`, `cjig-fix`, `cjig-repos`, `cjig-stage`).
- Implemented `.cjig/roadmap.json` validation (`Prototype -> Pilot -> Production`, duplicate-key rejection, `touches` verification + `cmd_merge` rename retargeting, `Scope:` ↔ `holds` sync, `STAGED_CITE` & unheld-staging hook refusals, cycle/self-wait detection), unphased scopes (`No phase/<scope>` + `cjig roadmap place`), intra-scope `after` DAGs + ASCII charts (`cjig roadmap show`), and end-to-end `R8` blocking across open jobs, unopened waiting specs, and staged entries.

## Evidence
- `python3 scripts/build_cjig.py --check` exited `0` (5,067-line bundle synced).
- `bash .cjig/scripts/check.sh --full` exited `0` (`9/9` throwaway-repo smoke tests passing, covering both passing and refused cases across all three specs).
- Fresh-context adversarial review (`[id]`): Round 1 findings (`B1`–`B3`, `S1`–`S3`, `O1`–`O2`, `E1`–`E2`) fixed in `905e26f`; Round 2 delta review verified `blocking=0, should_fix=0, optional=0, evidence=0` (`Code-Hunk-Hash=9ebe13daff11c293`).

## Fold-in
- [x] docs/plugin.md: verified current
- [x] docs/engine.md: verified current
