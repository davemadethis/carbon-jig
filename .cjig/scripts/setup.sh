#!/usr/bin/env bash
# Worktree setup: runs automatically in new job worktrees and after merges.
set -u
cd "$(dirname "$0")/../.."
# Uncomment package install / symlink step if needed:
# [ -f pnpm-lock.yaml ] && pnpm install --frozen-lockfile --prefer-offline >/dev/null 2>&1 || true
exit 0
