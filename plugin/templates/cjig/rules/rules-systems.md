# Systems rules

## Systems

A repository is a tree of **systems** and optional **subsystems** (two levels deep unless
`deep_subsystems` in `.cjig/systems.json` records the owner's rationale for a third). Each system
owns three things: its `code`, its `tests` and its `page`. Every change is scoped, checked and
documented through the systems it touches.

## The map

`.cjig/systems.json` maps the tree and changes on trunk only (R5):

```json
{
  "systems": {
    "engines": {
      "page": "docs/engines.md",
      "code": ["packages/engines/src/**"],
      "tests": ["packages/engines/test/**"],
      "pure": true
    },
    "app": {
      "page": "docs/app/app.md",
      "code": ["app/src/**"],
      "tests": ["app/test/**"],
      "depends": ["engines"],
      "forbid_imports": ["\\bbetter-auth\\b"]
    }
  },
  "boards": [],
  "deep_subsystems": {},
  "not_docs": []
}
```

- `page`: the system's documentation page (`rules-docs.md`). One system per page.
- `code`: globs of product source and build/config files (`sdkconfig*`, `Kconfig*`) it owns.
- `tests`: test files or runner targets that verify it.
- `depends` *(optional)*: systems whose changes can break this one.
- `pure` *(optional boolean)*: when `true`, `cjig lint` enforces zero I/O, clock, randomness, UI or
  hardware HAL imports inside `code` (`rules-code.md`, C1).
- `forbid_imports` *(optional regex list)*: patterns banned inside this system's `code` (`C1`).
- `subsystems` *(optional)*: nested systems of the same shape.

## What follows from the map

- `python3 .cjig/cjig.py systems [<target>]` prints all systems or the system claiming a path.
- `python3 .cjig/cjig.py reading-list <files...>` prints the systems, parent/system pages to read
  before editing, and the touched test set.
- `python3 .cjig/cjig.py check` hashes each touched system's `code`, transitive `depends`, `tests`
  and check script, reusing cached passes on identical inputs and running only what changed.
- `python3 .cjig/cjig.py survey` and `cjig lint` flag product code in no system (`C2`), a system
  missing `page`/`code`/`tests`, and test files in `tests/`/`test/` claimed by no system (`T2`).
  Root tooling (`scripts/`, `tools/`, `ci/`) and build outputs need no system.
