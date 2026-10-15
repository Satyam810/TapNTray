"""
0001_baseline must recreate production exactly: every constraint and index name, every
foreign key's ON DELETE rule, column defaults and the leftover enum. Checked offline by
parsing the SQL that `alembic upgrade 0001_baseline --sql` renders.
"""
import contextlib
import io
import pathlib
import re

import pytest
from alembic import command
from alembic.config import Config

from app.core.config import settings
from tests import prod_baseline_schema as snap

ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def baseline_sql():
    original = settings.DATABASE_URL
    # Offline mode never connects; the URL only selects the Postgres dialect.
    settings.DATABASE_URL = "postgresql+asyncpg://user:pass@localhost:1/offline"
    try:
        cfg = Config(str(ROOT / "alembic.ini"))
        buf = io.StringIO()
        cfg.stdout = buf
        with contextlib.redirect_stdout(buf):
            command.upgrade(cfg, "0001_baseline", sql=True)
        return buf.getvalue()
    finally:
        settings.DATABASE_URL = original


def split_cols(text: str) -> tuple:
    return tuple(c.strip() for c in text.split(","))


def parse(sql: str) -> dict:
    found = {"pk": {}, "fk": {}, "unique": {}, "index": {}, "defaults": {}}
    for table, body in re.findall(r"CREATE TABLE (\w+) \((.*?)\n\);", sql, re.S):
        for raw in body.split("\n"):
            line = raw.strip().rstrip(",").strip()
            if m := re.match(r"CONSTRAINT (\w+) PRIMARY KEY \((.*)\)$", line):
                found["pk"][m.group(1)] = (table, split_cols(m.group(2)))
            elif m := re.match(
                r"CONSTRAINT (\w+) FOREIGN KEY\((\w+)\) REFERENCES (\w+) \((\w+)\)(?: ON DELETE ([A-Z ]+))?$", line
            ):
                found["fk"][m.group(1)] = (table, m.group(2), m.group(3), m.group(5) or "NO ACTION")
            elif m := re.match(r"CONSTRAINT (\w+) UNIQUE \((.*)\)$", line):
                found["unique"][m.group(1)] = (table, split_cols(m.group(2)))
            elif line.startswith("CONSTRAINT"):
                raise AssertionError(f"unparsed constraint line: {line}")
            elif m := re.match(r"(\w+) .*? DEFAULT (.+?)(?: NOT NULL)?$", line):
                found["defaults"][(table, m.group(1))] = m.group(2)
    for unique, name, table, cols in re.findall(r"CREATE (UNIQUE )?INDEX (\w+) ON (\w+) \((.*?)\);", sql):
        found["index"][name] = (table, bool(unique), split_cols(cols))
    return found


@pytest.fixture(scope="module")
def parsed(baseline_sql):
    return parse(baseline_sql)


def test_primary_keys_match_snapshot(parsed):
    assert parsed["pk"] == snap.PRIMARY_KEYS


def test_foreign_key_names_and_on_delete_rules_match_snapshot(parsed):
    assert parsed["fk"] == snap.FOREIGN_KEYS


def test_unique_constraints_match_snapshot(parsed):
    assert parsed["unique"] == snap.UNIQUE_CONSTRAINTS


def test_indexes_match_snapshot(parsed):
    assert parsed["index"] == snap.INDEXES


def test_column_defaults_match_snapshot(parsed):
    assert parsed["defaults"] == snap.COLUMN_DEFAULTS


def test_order_status_enum_labels_match_snapshot(baseline_sql):
    m = re.search(r"CREATE TYPE order_status AS ENUM \((.*?)\);", baseline_sql)
    assert m
    assert tuple(label.strip().strip("'") for label in m.group(1).split(",")) == snap.ORDER_STATUS_ENUM_LABELS


def test_the_four_cascade_fks_that_0002_converts_are_cascade_in_the_baseline(parsed):
    for name in ("orders_shop_id_fkey", "staff_shop_id_fkey", "audit_log_order_id_fkey", "menu_items_shop_id_fkey"):
        assert parsed["fk"][name][3] == "CASCADE", name
