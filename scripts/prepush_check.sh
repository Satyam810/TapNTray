#!/usr/bin/env bash
# Blocks a push that would leak secrets, real data or production identifiers.
# Thin wrapper: the rules live in scripts/prepush_check.py.
#
#   scripts/prepush_check.sh                  scan `git diff origin/develop...HEAD` (origin/main without develop)
#   scripts/prepush_check.sh --base REF       scan `git diff REF...HEAD`
#   scripts/prepush_check.sh --staged         scan the staged diff
#   scripts/prepush_check.sh --diff-file F    scan a unified diff from a file (used by the tests)
#
# Exit 0 = clean, 1 = findings (file:line printed), 2 = usage or git error.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
for py in "$here/../venv/Scripts/python.exe" "$here/../venv/bin/python" python3 python; do
  if command -v "$py" >/dev/null 2>&1; then
    exec "$py" "$here/prepush_check.py" "$@"
  fi
done
echo "prepush_check: no Python found" >&2
exit 2
