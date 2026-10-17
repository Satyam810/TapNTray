"""
scripts/prepush_check.* must block secrets and real data in a diff and let clean diffs through,
quickly: the core is scripts/prepush_check.py (one pass, no process per line); .sh and .ps1 wrap it.
"""
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# Sensitive strings are assembled from parts so this file itself stays clean for the scanner.
PROD_HOST = "ep-purple" + "-dew"
LIVE_KEY = "rzp_" + "live_abc123"
META_TOKEN = "EA" + "A" + "x" * 24
PHONE = "+91" + "98765" + "43210"


def _added(path: str, *lines: str) -> str:
    body = "".join(f"+{line}\n" for line in lines)
    return (
        f"diff --git a/{path} b/{path}\n"
        "index 111..222 100644\n"
        f"--- a/{path}\n+++ b/{path}\n"
        f"@@ -0,0 +1,{len(lines)} @@\n{body}"
    )


def _new_file(path: str) -> str:
    return (
        f"diff --git a/{path} b/{path}\n"
        "new file mode 100644\nindex 000..222\nBinary files /dev/null and b/" + path + " differ\n"
    )


def _deleted_file(path: str) -> str:
    return f"diff --git a/{path} b/{path}\ndeleted file mode 100644\nindex 111..000\nBinary files a/{path} and /dev/null differ\n"


def _bash():
    return shutil.which("bash")


def _powershell():
    return shutil.which("pwsh") or shutil.which("powershell")


def _run_py(diff_file: Path):
    return subprocess.run(
        [sys.executable, "scripts/prepush_check.py", "--diff-file", str(diff_file)],
        cwd=ROOT, capture_output=True, text=True,
    )


def _run_sh(diff_file: Path):
    return subprocess.run(
        [_bash(), "scripts/prepush_check.sh", "--diff-file", diff_file.as_posix()],
        cwd=ROOT, capture_output=True, text=True,
    )


def _run_ps1(diff_file: Path):
    return subprocess.run(
        [_powershell(), "-NoProfile", "-NonInteractive", "-File", "scripts/prepush_check.ps1", "-DiffFile", str(diff_file)],
        cwd=ROOT, capture_output=True, text=True,
    )


RUNNERS = [
    pytest.param(_run_py, id="py"),
    pytest.param(_run_sh, marks=pytest.mark.skipif(not _bash(), reason="bash not available"), id="sh"),
    pytest.param(_run_ps1, marks=pytest.mark.skipif(not _powershell(), reason="powershell not available"), id="ps1"),
]


@pytest.fixture(params=RUNNERS)
def check(request, tmp_path):
    def _check(diff: str):
        f = tmp_path / "fake.diff"
        f.write_text(diff, encoding="utf-8", newline="\n")
        return request.param(f)
    return _check


def test_clean_diff_passes(check):
    result = check(_added("app/main.py", "x = 1", "print_me = 'hello'") + _added(".env.example", "FOO=bar"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "clean" in result.stdout


def test_deleted_forbidden_file_is_allowed(check):
    assert check(_deleted_file(".env")).returncode == 0


@pytest.mark.parametrize("path", [".env", ".env.local", "data/tapntray.db", "data/menu.xlsx", "credentials.json", "backup/db-snapshot.sql", "keys/server.pem"])
def test_forbidden_files_are_blocked(check, path):
    result = check(_new_file(path))
    assert result.returncode == 1
    assert f"BLOCKED {path}" in result.stdout


@pytest.mark.parametrize("secret", [PROD_HOST, "ep-late" + "-feather", "neondb" + "_owner", LIVE_KEY, META_TOKEN])
def test_secret_strings_are_blocked_with_file_and_line(check, secret):
    diff = _added("app/core/config.py", "a = 1", f"URL = '{secret}'")
    result = check(diff)
    assert result.returncode == 1
    assert "BLOCKED app/core/config.py:2" in result.stdout
    assert f"URL = '{secret}'" not in result.stdout  # the offending line is never echoed


def test_real_phone_number_blocked_outside_tests(check):
    result = check(_added("app/bot/handlers.py", f"owner = '{PHONE}'"))
    assert result.returncode == 1
    assert "BLOCKED app/bot/handlers.py:1" in result.stdout


def test_phone_number_allowed_in_test_fixtures(check):
    assert check(_added("tests/bot/fixtures.py", f"PHONE = '{PHONE}'")).returncode == 0


def test_line_numbers_follow_hunk_offsets(check):
    diff = (
        "diff --git a/app/x.py b/app/x.py\n--- a/app/x.py\n+++ b/app/x.py\n"
        f"@@ -10,0 +42,2 @@\n+ok = 1\n+bad = '{PROD_HOST}'\n"
    )
    result = check(diff)
    assert "BLOCKED app/x.py:43" in result.stdout


def test_big_diff_is_fast(tmp_path):
    # ~5000 added lines over 200 files: the old per-line shell loop took minutes on Windows
    diff = "".join(_added(f"app/mod_{n}.py", *[f"value_{n}_{i} = {i}" for i in range(25)]) for n in range(200))
    diff += _added("app/late.py", f"URL = '{PROD_HOST}'")
    f = tmp_path / "big.diff"
    f.write_text(diff, encoding="utf-8", newline="\n")

    started = time.monotonic()
    result = _run_py(f)

    assert time.monotonic() - started < 10
    assert result.returncode == 1
    [line] = result.stdout.strip().splitlines()
    assert line.startswith("BLOCKED app/late.py:1: production database host")


def test_default_base_is_origin_develop():
    from scripts.prepush_check import DEFAULT_BASES

    assert DEFAULT_BASES[0] == "origin/develop"
