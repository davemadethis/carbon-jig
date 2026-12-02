#!/usr/bin/env bash
set -u
cd "$(dirname "$0")/../.."
fail() { echo "check: $1" >&2; exit 2; }
full=0; [ "${1:-}" = "--full" ] && full=1

python3 scripts/build_cjig.py --check || fail "compiled cjig.py out of date (run: python3 scripts/build_cjig.py)"
python3 .cjig/cjig.py lint || fail "cjig lint failed (python3 .cjig/cjig.py lint)"
python3 -c '
import json
from pathlib import Path
pj = json.loads(Path("plugin/plugin.json").read_text())
allowed = {"name","displayName","version","description","logo","suggestedPrompts","author","homepage","repository","disabled"}
extra = set(pj) - allowed
assert not extra, f"unknown plugin.json keys: {extra}"
assert len(pj.get("suggestedPrompts", [])) <= 3
assert (Path("plugin") / pj["logo"]).is_file()
hj = json.loads(Path("plugin/hooks.json").read_text())
assert hj, "hooks.json empty"
' || fail "plugin manifest or hooks.json schema check failed"

if [ "$full" = 1 ]; then
  python3 -m unittest discover -s tests -p 'smoke.py' -v || fail "smoke suite failed"
fi
exit 0
