"""
0002_reconcile's pre-flight foreign-key check. Regression: asyncpg decodes pg_constraint.confdeltype
(Postgres "char") as bytes, so b"c" was compared with "c" and every CASCADE key looked wrong.
"""
import ast
import importlib.util
import pathlib
import re

import pytest

MIGRATION = pathlib.Path(__file__).resolve().parent.parent / "alembic" / "versions" / "0002_reconcile.py"


@pytest.fixture(scope="module")
def reconcile():
    spec = importlib.util.spec_from_file_location("reconcile_0002", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def all_cascade(reconcile, value):
    return {name: value for name in reconcile.EXPECTED_CASCADE_FKS}


@pytest.mark.parametrize("value", ["c", b"c", bytearray(b"c"), memoryview(b"c")])
def test_cascade_is_recognised_as_str_or_bytes(reconcile, value):
    assert reconcile.foreign_key_problems(all_cascade(reconcile, value)) == []


@pytest.mark.parametrize("value", ["r", b"r", "a", b"a", "n"])
def test_non_cascade_rule_is_reported(reconcile, value):
    problems = reconcile.foreign_key_problems(all_cascade(reconcile, value))

    assert len(problems) == len(reconcile.EXPECTED_CASCADE_FKS)
    assert all("is not ON DELETE CASCADE" in p for p in problems)


def test_missing_foreign_key_is_reported(reconcile):
    fks = all_cascade(reconcile, "c")
    del fks["staff_shop_id_fkey"]

    assert reconcile.foreign_key_problems(fks) == ["missing foreign key staff_shop_id_fkey"]


def test_query_casts_confdeltype_to_text(reconcile):
    assert "confdeltype::text" in reconcile.FK_RULES_SQL


def test_query_compares_contype_as_text(reconcile):
    assert "contype::text = 'f'" in reconcile.FK_RULES_SQL


# ── Guard: Postgres "char" catalog columns must always be cast to text ─────────

ROOT = MIGRATION.parent.parent.parent

# pg_catalog columns of the internal one-byte "char" type (PostgreSQL 16). asyncpg decodes
# them as bytes, so a bare read or comparison silently misbehaves.
PG_CHAR_COLUMNS = (
    "relkind", "relpersistence", "relreplident",
    "attalign", "attstorage", "attcompression", "attidentity", "attgenerated",
    "contype", "confupdtype", "confdeltype", "confmatchtype",
    "typtype", "typcategory", "typalign", "typstorage", "typdelim",
    "prokind", "provolatile", "proparallel",
    "deptype", "ev_type", "ev_enabled", "tgenabled", "polcmd", "amtype",
    "castcontext", "castmethod", "defaclobjtype", "srsubstate", "datlocprovider",
    "collprovider", "evtenabled", "aggkind", "oprkind", "privtype", "partstrat",
)
# A bare column use: not followed by ::text, and not an output alias ("... AS confdeltype")
_CHAR_COLUMN = re.compile(r"(?<![Aa][Ss] )\b(" + "|".join(PG_CHAR_COLUMNS) + r")\b(?!::text)")
_SQL_HINT = re.compile(r"\b(SELECT|WHERE|FROM|JOIN)\b", re.IGNORECASE)


def uncast_char_columns(source: str) -> list:
    """SQL-looking string literals in `source` that use a "char" catalog column without ::text."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and _SQL_HINT.search(node.value):
            found += [(m.group(1), node.value.strip()[:80]) for m in _CHAR_COLUMN.finditer(node.value)]
    return found


def test_checker_flags_bare_char_columns():
    bad = 'q = "SELECT conname, confdeltype FROM pg_constraint WHERE contype = \'f\'"'
    good = 'q = "SELECT confdeltype::text AS confdeltype FROM pg_constraint WHERE contype::text = \'f\'"'
    bad_relkind = 'q = "SELECT relname FROM pg_class c JOIN pg_namespace n ON true WHERE relkind = \'r\'"'

    assert [c for c, _ in uncast_char_columns(bad)] == ["confdeltype", "contype"]
    assert uncast_char_columns(good) == []
    assert [c for c, _ in uncast_char_columns(bad_relkind)] == ["relkind"]


def test_no_uncast_char_catalog_columns_in_migrations_or_app():
    files = sorted(
        list((ROOT / "alembic").rglob("*.py"))
        + list((ROOT / "app").rglob("*.py"))
        + list((ROOT / "scripts").rglob("*.py"))
    )
    offenders = {
        str(path.relative_to(ROOT)): hits
        for path in files
        if (hits := uncast_char_columns(path.read_text(encoding="utf-8")))
    }

    assert offenders == {}
