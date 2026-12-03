# Changelog

Versions follow MILESTONE.FEATURE.PATCH.

## Unreleased

## v1.0.1 - 2026-12-02

- Relocated job and `_gate-<job>` worktrees out of `.git/` into gitignored `.cjig/worktrees/<job>` by default (`worktrees_dir` / `cjig open --worktree` overrides, legacy `.git/cjig/worktrees/` fallback, `_gate-` and stem-collision guards, dirty-worktree preservation on `merge`, and `tsconfig`/test-runner globber warnings).
- Added shared `~/.config/jig/repos.json` registry (`cjig repos`), bidirectional `jig` ↔ `carbon-jig` staging (`cjig staging`), investigated feedback filing (`cjig feedback` + `~/.config/jig/feedback/` fallback), `.git/cjig/enabled` opt-in guard + feedback triage surfacing in `session_start.py`, and four new workflow skills (`cjig-feedback`, `cjig-fix`, `cjig-repos`, `cjig-stage`).
- Brought `.cjig/roadmap.json` up to parity with `jig` (`Prototype -> Pilot -> Production` phase ordering, duplicate-key rejection, `touches` verification + doc-rename retargeting, two-way `Scope:` ↔ `holds` sync, `STAGED_CITE` & unheld-staging hook refusals, cycle/self-wait detection) plus unphased scopes (`No phase/<scope>` + `cjig roadmap place`), intra-scope `after` DAGs (`cjig roadmap show`), and end-to-end `R8` blocking against unopened upstream specs.
