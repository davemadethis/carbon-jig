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
mj = json.loads(Path("plugin/mcp_config.json").read_text())
assert "cjig-ui" in mj.get("mcpServers", {}), "mcp_config.json missing cjig-ui server"
assert Path("plugin/mcp/cjig_ui_server.py").is_file(), "missing cjig_ui_server.py"
assert Path("plugin/mcp/cjig_panel.html").is_file(), "missing cjig_panel.html"
rule_txt = Path("plugin/rules/AGENTS.md").read_text()
assert not rule_txt.startswith("---"), "plugin/rules/AGENTS.md must be plain markdown without frontmatter"
assert "present_decisions" in rule_txt
' || fail "plugin manifest, hooks.json, mcp_config.json, or rules check failed"

if [ "$full" = 1 ]; then
  python3 -m unittest discover -s tests -p 'smoke.py' -v || fail "smoke suite failed"
fi
exit 0
