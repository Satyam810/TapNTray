#!/usr/bin/env bash
# Blocks a push that would leak secrets, real data or production identifiers.
#
#   scripts/prepush_check.sh                  scan `git diff origin/<current branch>...HEAD`
#                                             (origin/main when the branch is not on origin yet)
#   scripts/prepush_check.sh --staged         scan the staged diff
#   scripts/prepush_check.sh --diff-file F    scan a unified diff from a file (used by the tests)
#
# Only added lines are scanned. Exit 0 = clean, 1 = findings (file:line printed), 2 = usage error.
# Matched values are never printed, only the location and the rule.
set -euo pipefail

mode=branch
diff_file=
while [ $# -gt 0 ]; do
  case "$1" in
    --staged) mode=staged ;;
    --diff-file) mode=file; diff_file="${2:?--diff-file needs a path}"; shift ;;
    *) echo "usage: $0 [--staged | --diff-file FILE]" >&2; exit 2 ;;
  esac
  shift
done

case "$mode" in
  staged) diff=$(git diff --cached --no-color -U0) ;;
  file) diff=$(cat "$diff_file") ;;
  branch)
    branch=$(git rev-parse --abbrev-ref HEAD)
    base="origin/$branch"
    git rev-parse --verify -q "$base" >/dev/null || base=origin/main
    diff=$(git diff --no-color -U0 "$base...HEAD")
    ;;
esac

# Records: "F<TAB>path" for each added or modified file, "L<TAB>path<TAB>line<TAB>text" for each added line.
records=$(printf '%s\n' "$diff" | awk '
  function flush() { if (path != "" && !deleted) print "F\t" path; path = ""; deleted = 0 }
  /^diff --git / { flush(); p = $0; sub(/^diff --git a\/.* b\//, "", p); path = p; inhunk = 0; next }
  /^deleted file mode/ { deleted = 1; next }
  /^@@ / { match($0, /\+[0-9]+/); ln = substr($0, RSTART + 1, RLENGTH - 1) + 0; inhunk = 1; next }
  inhunk && /^\+/ { print "L\t" path "\t" ln "\t" substr($0, 2); ln++; next }
  END { flush() }
')

found=0
report() { echo "BLOCKED $1: $2"; found=1; }

# Files that must never be pushed
while IFS=$'\t' read -r kind path; do
  [ "$kind" = F ] || continue
  base=${path##*/}
  case "$base" in
    .env.example|.env.sample|.env.template) ;;
    .env|.env.*) report "$path" "env file" ;;
  esac
  case "$base" in
    *.db|*.sqlite|*.sqlite3) report "$path" "database file" ;;
    *.xlsx|*.xls) report "$path" "spreadsheet (campus data stays local)" ;;
    credentials*|*.pem|*.key|*.p12|*.pfx|service-account*.json|service_account*.json|client_secret*.json)
      report "$path" "credentials file" ;;
    *.dump|*.bak|*.sql.gz|*snapshot*.sql|*snapshot*.json|*snapshot*.gz) report "$path" "database snapshot" ;;
  esac
done <<< "$records"

# Content rules: label, regex, whether tests/ is exempt
scan() {
  local label=$1 regex=$2 skip_tests=$3 kind path line text
  while IFS=$'\t' read -r kind path line text; do
    [ "$kind" = L ] || continue
    case "$path" in scripts/prepush_check.*) continue ;; esac
    if [ "$skip_tests" = 1 ]; then case "$path" in tests/*) continue ;; esac; fi
    if printf '%s' "$text" | grep -Eq -- "$regex"; then report "$path:$line" "$label"; fi
  done <<< "$records"
}

scan "production database host (ep-purple-dew)" 'ep-purple-dew' 0
scan "production database host (ep-late-feather)" 'ep-late-feather' 0
scan "production database user (neondb_owner)" 'neondb_owner' 0
scan "live Razorpay key (rzp_live)" 'rzp_live' 0
scan "Meta access token (EAA...)" 'EAA[A-Za-z0-9]{20,}' 0
scan "private key block" '-----BEGIN [A-Z ]*PRIVATE KEY-----' 0
scan "real phone number (+91 and 10 digits; allowed in tests/)" '\+91[ -]?[0-9]{10}' 1

if [ "$found" -ne 0 ]; then
  echo "prepush_check: push blocked. Remove the above (or fix the diff) and run again." >&2
  exit 1
fi
echo "prepush_check: clean"
