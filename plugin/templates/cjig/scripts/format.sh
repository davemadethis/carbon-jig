#!/usr/bin/env bash
# Auto-formatter entrypoint (invoked by PostToolUse hook only in opted-in checkouts).
set -u
cd "$(dirname "$0")/../.."
# Uncomment repo formatter:
# npx oxfmt --write src test >/dev/null 2>&1 || true
# ruff format -q . >/dev/null 2>&1 || true
exit 0
