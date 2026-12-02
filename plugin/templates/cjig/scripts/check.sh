#!/usr/bin/env bash
# Two-level repository check (exit 2 blocks completion; stderr reports exact command to fix).
#   check.sh          quick check (Stop hook + edit loop; <300s)
#   check.sh --full   complete check (gate, merge batch on trunk, pre-release)
set -u
cd "$(dirname "$0")/../.."

fail() { echo "check: $1" >&2; exit 2; }
full=0; [ "${1:-}" = "--full" ] && full=1
jobs=${CJIG_QUEUE_WIDTH:-$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)}

# 1. Structural & test-honesty rules (C1-C2, T1-T3)
python3 .cjig/cjig.py lint || fail "cjig lint failed (python3 .cjig/cjig.py lint)"

# 2. Project quick build / typecheck / unit tests (uncomment or customize per repo)
# npm run typecheck >/dev/null 2>&1 || fail "typecheck failed (npm run typecheck)"
# npm test -- --maxWorkers="$jobs" >/dev/null 2>&1 || fail "unit tests failed (npm test)"

if [ "$full" = 1 ]; then
  # 3. Complete suite (integration, simulator parity, firmware ELF/memory budget)
  # [ -f docs/memory/budget.toml ] && python3 .cjig/scripts/elf_ksf_check.py src || fail "ELF/KSF check failed"
  :
fi

exit 0
