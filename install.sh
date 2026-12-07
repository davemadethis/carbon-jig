#!/usr/bin/env bash
# Build cjig.py and install/update the carbon-jig plugin in ~/.gemini/config/plugins/carbon-jig
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST="${CARBON_JIG_PLUGIN_DEST:-$HOME/.gemini/config/plugins/carbon-jig}"

python3 "$REPO_ROOT/scripts/build_cjig.py"

mkdir -p "$(dirname "$DEST")"
rm -rf "$DEST"
cp -R "$REPO_ROOT/plugin" "$DEST"
chmod +x "$DEST"/hooks/*.py "$DEST"/mcp/*.py "$DEST"/templates/cjig/cjig.py "$DEST"/templates/cjig/scripts/*.sh "$DEST"/templates/cjig/scripts/*.py

echo "Installed carbon-jig plugin to: $DEST"
