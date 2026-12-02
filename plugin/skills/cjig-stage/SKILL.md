---
name: cjig-stage
description: Stage specs, docs, decisions, user stories, or multi-spec scopes into a carbon-jig or original jig repository with validated YAML headers and provenance.
---

# Cross-Repo Staging (`cjig-stage`)

Use this skill when staging files into another repository (or into `.cjig/staging/` of the current repository), across both `carbon-jig` (`.cjig/staging/`) and original `jig` (`.jig/project/staging/` or `.jig/staging/`).

## Provenance Rules (`source:`)

- **Owner-directed:** When staging directly from the owner's instruction, record `The owner, <YYYY-MM-DD>: "<exact words>"` in `source:` (or in the spec's `Source:` section).
- **Unreviewed agent/cross-repo draft:** When an agent drafts or forwards material the owner has not yet reviewed word-for-word, append `; unreviewed` to `source:` (e.g., `source: "<repo session / YYYY-MM-DD / agent>; unreviewed"`).

## Staged File Header

```yaml
---
staged: true
target: <repo-name>
kind: spec          # spec | doc | decisions | user-story | feature-request | feedback | roadmap | pin-bump
change: new         # new | update | append
destination: .cjig/specs/<slug>.md
source: "The owner, YYYY-MM-DD: \"<exact words>\""
after: [prereq-a.md, prereq-b.md]   # optional intra-batch DAG dependencies
status: staged
---
```

## Multi-Spec Feature Staging (Never Impose Target Phases)

When staging a multi-spec feature into another repository:
1. Do **not** invent or edit `phases` in the target repository's roadmap — only the target hubnode knows which phase satisfies its platform prerequisites.
2. Declare explicit `after:` dependencies in each staged spec's YAML frontmatter (supporting parallel roots feeding a join).
3. Validate all files before delivery: `python3 .cjig/cjig.py staging check <files...>`.
4. Deliver into `<target>/.cjig/staging/` (resolved via `python3 .cjig/cjig.py repos which <target>`, or staged locally and forwarded via `python3 .cjig/cjig.py staging resolve <file>`). The target hubnode can hold the entire batch as an unphased scope (`cjig roadmap hold "No phase/<scope>" staged:...`) and later slot it into an existing phase via `cjig roadmap place <scope> <phase>`.
