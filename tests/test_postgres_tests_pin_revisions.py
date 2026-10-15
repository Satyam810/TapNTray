"""
Offline guard for the Postgres-only tests (they run only in CI, so a mistake there shows up late).

A test about one migration must upgrade/downgrade to that migration's explicit revision, never
to "head": otherwise the next migration moves "head" and the test's expectations break (this
happened to 0004's tests when 0005 was added). Tests that need the current schema may use
"head", but then they must not name any revision, so they can't assert a fixed version.
"""
import ast
import pathlib

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

ROOT = pathlib.Path(__file__).resolve().parent.parent
POSTGRES_TESTS = sorted((ROOT / "tests").glob("*_postgres.py"))
REVISIONS = {
    rev.revision
    for rev in ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).walk_revisions("base", "heads")
}


def string_constants(tree: ast.AST) -> list[str]:
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def names_bound_to_revisions(tree: ast.AST) -> list[str]:
    bound = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and node.value.value in REVISIONS:
            bound += [t.id for t in node.targets if isinstance(t, ast.Name)]
    return bound


def test_there_are_postgres_tests_to_check():
    assert POSTGRES_TESTS, "no tests/*_postgres.py found; the glob or the naming changed"


@pytest.mark.parametrize("path", POSTGRES_TESTS, ids=lambda p: p.name)
def test_no_revision_is_called_head(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))

    assert [n for n in names_bound_to_revisions(tree) if "HEAD" in n.upper()] == [], (
        f"{path.name}: name the migration under test (e.g. TARGET), not HEAD"
    )


@pytest.mark.parametrize("path", POSTGRES_TESTS, ids=lambda p: p.name)
def test_pinned_tests_never_move_to_head(path):
    constants = string_constants(ast.parse(path.read_text(encoding="utf-8")))
    pinned = sorted(REVISIONS.intersection(constants))

    if pinned:
        assert not {"head", "heads"}.intersection(constants), (
            f"{path.name} expects revisions {pinned} but also upgrades/downgrades to 'head'; "
            "use the explicit revision so later migrations can't break it"
        )


def test_ci_runs_every_postgres_test_even_after_an_earlier_failure():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    marker = "- name: Postgres-only tests"
    assert marker in ci, "ci.yml needs one step that runs all Postgres-only tests"
    step = ci[ci.index(marker):].split("\n      - name:")[0]

    assert "pytest -q tests/*_postgres.py" in step
    assert "if: ${{ !cancelled() }}" in step
