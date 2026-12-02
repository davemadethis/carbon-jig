#!/usr/bin/env python3
"""Compile src/cjig/*.py into a single portable stdlib-only plugin/templates/cjig/cjig.py.

With --check, exits 2 if plugin/templates/cjig/cjig.py (or .cjig/cjig.py) is out of date.
"""
from __future__ import annotations

import re
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "src" / "cjig"
MODULES = ["core.py", "repos_staging.py", "roadmap.py", "rules_engine.py", "code_test_lint.py", "workflow.py"]
TARGETS = [
    ROOT / "plugin" / "templates" / "cjig" / "cjig.py",
    ROOT / ".cjig" / "cjig.py",
]

HEADER = '''#!/usr/bin/env python3
"""cjig.py — Compiled carbon-jig single-file CLI and trunk git-hook engine.

AUTO-GENERATED from src/cjig/*.py by scripts/build_cjig.py. Do not edit by hand;
edit src/cjig/ and run `python3 scripts/build_cjig.py`.
Stdlib Python >=3.10 only. Zero AI-tool or third-party dependencies.
"""
from __future__ import annotations
'''

FOOTER = """

if __name__ == "__main__":
    sys.exit(main())
"""


def render_bundle() -> str:
    std_imports: list[str] = []
    bodies: list[str] = []
    for mod_name in MODULES:
        raw = (SRC_DIR / mod_name).read_text(encoding="utf-8")
        out_lines: list[str] = []
        skip_multiline_rel = False
        for ln in raw.splitlines():
            if ln.strip() == "from __future__ import annotations":
                continue
            if skip_multiline_rel:
                if ")" in ln:
                    skip_multiline_rel = False
                continue
            if re.match(r"^from\s+\.[A-Za-z0-9_.]+\s+import\s+\(", ln):
                skip_multiline_rel = True
                continue
            if re.match(r"^from\s+\.[A-Za-z0-9_.]+\s+import\s+", ln):
                continue
            if re.match(r"^(?:import|from)\s+[A-Za-z0-9_.]+" , ln) and not ln.startswith(" "):
                if ln not in std_imports:
                    std_imports.append(ln)
                continue
            out_lines.append(ln)
        bodies.append(f"# ===== MODULE: {mod_name} =====\n" + "\n".join(out_lines).strip())

    return HEADER + "\n" + "\n".join(std_imports) + "\n\n" + "\n\n".join(bodies) + FOOTER


def main() -> int:
    bundle = render_bundle()
    if "--check" in sys.argv[1:]:
        for tgt in TARGETS:
            if not tgt.is_file() or tgt.read_text(encoding="utf-8") != bundle:
                print(
                    f"build_cjig: {tgt.relative_to(ROOT)} does not match src/cjig/; run: python3 scripts/build_cjig.py",
                    file=sys.stderr,
                )
                return 2
        return 0

    for tgt in TARGETS:
        tgt.parent.mkdir(parents=True, exist_ok=True)
        tgt.write_text(bundle, encoding="utf-8")
        tgt.chmod(tgt.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        print(f"build_cjig: wrote {tgt.relative_to(ROOT)} ({len(bundle.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
