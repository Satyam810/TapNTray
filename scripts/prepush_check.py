"""
Blocks a push that would leak secrets, real data or production identifiers.

    python scripts/prepush_check.py                  scan `git diff <base>...HEAD`, base origin/develop
                                                     (origin/main if there is no origin/develop)
    python scripts/prepush_check.py --base REF       scan `git diff REF...HEAD`
    python scripts/prepush_check.py --staged         scan the staged diff
    python scripts/prepush_check.py --diff-file F    scan a unified diff from a file (used by the tests)

Only added lines are scanned, in one pass with compiled patterns (no process per line, so a big
diff takes well under a second). Exit 0 = clean, 1 = findings (file:line printed), 2 = usage or
git error. Matched values are never printed, only the location and the rule.
scripts/prepush_check.sh and .ps1 are thin wrappers around this file.
"""
import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import PurePosixPath

DEFAULT_BASES = ("origin/develop", "origin/main")

# Content rules: label, pattern, whether tests/ is exempt
RULES = [
    ("production database host (ep-purple-dew)", re.compile(r"ep-purple-dew"), False),
    ("production database host (ep-late-feather)", re.compile(r"ep-late-feather"), False),
    ("production database user (neondb_owner)", re.compile(r"neondb_owner"), False),
    ("live Razorpay key (rzp_live)", re.compile(r"rzp_live"), False),
    ("Meta access token (EAA...)", re.compile(r"EAA[A-Za-z0-9]{20,}"), False),
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), False),
    ("real phone number (+91 and 10 digits; allowed in tests/)", re.compile(r"\+91[ -]?[0-9]{10}"), True),
]
ENV_TEMPLATES = {".env.example", ".env.sample", ".env.template"}
FILE_RULES = [
    ("database file", re.compile(r"\.(db|sqlite|sqlite3)$")),
    ("spreadsheet (campus data stays local)", re.compile(r"\.(xlsx|xls)$")),
    ("credentials file", re.compile(r"^credentials|\.(pem|key|p12|pfx)$|^(service[-_]account|client_secret).*\.json$")),
    ("database snapshot", re.compile(r"\.(dump|bak)$|\.sql\.gz$|snapshot.*\.(sql|json|gz)$")),
]
DIFF_FILE = re.compile(r"^diff --git a/.* b/(.*)$")
HUNK = re.compile(r"^@@ .*?\+([0-9]+)")


@dataclass
class Diff:
    files: list[str]                       # added or modified (not deleted) files
    added: list[tuple[str, int, str]]      # (path, line number, text)


def parse(diff: str) -> Diff:
    files, added = [], []
    path, deleted, in_hunk, ln = None, False, False, 0

    def close():
        if path is not None and not deleted:
            files.append(path)

    for line in diff.splitlines():
        m = DIFF_FILE.match(line)
        if m:
            close()
            path, deleted, in_hunk = m.group(1), False, False
        elif line.startswith("deleted file mode"):
            deleted = True
        elif line.startswith("@@ "):
            h = HUNK.match(line)
            if h:
                ln, in_hunk = int(h.group(1)), True
        elif in_hunk and line.startswith("+"):
            added.append((path, ln, line[1:]))
            ln += 1
    close()
    return Diff(files, added)


def findings(diff: Diff) -> list[str]:
    out = []
    for path in diff.files:
        name = PurePosixPath(path).name
        if name not in ENV_TEMPLATES and re.match(r"^\.env(\..*)?$", name):
            out.append(f"BLOCKED {path}: env file")
        for label, pattern in FILE_RULES:
            if pattern.search(name):
                out.append(f"BLOCKED {path}: {label}")
                break
    for path, ln, text in diff.added:
        if path.startswith("scripts/prepush_check."):
            continue
        in_tests = path.startswith("tests/")
        for label, pattern, tests_exempt in RULES:
            if tests_exempt and in_tests:
                continue
            if pattern.search(text):
                out.append(f"BLOCKED {path}:{ln}: {label}")
    return out


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True)


def read_diff(args) -> str:
    if args.diff_file:
        with open(args.diff_file, encoding="utf-8", errors="replace") as f:
            return f.read()
    if args.staged:
        cmd = ["diff", "--cached", "--no-color", "-U0"]
    else:
        bases = [args.base] if args.base else list(DEFAULT_BASES)
        base = next((b for b in bases if git("rev-parse", "--verify", "-q", b).returncode == 0), None)
        if base is None:
            raise SystemExit(f"prepush_check: none of {', '.join(bases)} exists; fetch or pass --base")
        cmd = ["diff", "--no-color", "-U0", f"{base}...HEAD"]
    result = git(*cmd)
    if result.returncode != 0:
        raise SystemExit(f"prepush_check: git {' '.join(cmd)} failed: {result.stderr.decode(errors='replace')}")
    return result.stdout.decode("utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Block secrets and real data in a diff before pushing.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--staged", action="store_true", help="scan the staged diff")
    group.add_argument("--diff-file", help="scan a unified diff from a file")
    group.add_argument("--base", help="scan BASE...HEAD (default origin/develop, else origin/main)")
    args = parser.parse_args(argv)
    try:
        diff = read_diff(args)
    except SystemExit as err:
        print(err, file=sys.stderr)
        return 2
    found = findings(parse(diff))
    for line in found:
        print(line)
    if found:
        print("prepush_check: push blocked. Remove the above (or fix the diff) and run again.", file=sys.stderr)
        return 1
    print("prepush_check: clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
