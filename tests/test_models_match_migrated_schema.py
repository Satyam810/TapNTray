"""
The models' unique constraints and indexes must equal what the database has after the
migrations: the captured production schema (tests/prod_baseline_schema.py) with 0002's,
0005's, 0006's, 0007's, 0009's, 0011's and 0013's index and unique-constraint changes applied (0003 and 0004 add none).

This is the offline counterpart of `alembic check` for these objects. Example it catches:
`unique=True, index=True` on a column makes SQLAlchemy declare ONE unique index, while
production has a unique constraint plus a separate non-unique index.
"""
import importlib.util
import pathlib

import pytest
from sqlalchemy import Column, UniqueConstraint

from app.models import Base
from tests import prod_baseline_schema as prod

VERSIONS = pathlib.Path(__file__).resolve().parent.parent / "alembic" / "versions"
RECONCILE = VERSIONS / "0002_reconcile.py"
PICKUP_SLOTS = VERSIONS / "0005_pickup_slots_v2.py"
VENDOR_DASHBOARD = VERSIONS / "0006_vendor_dashboard.py"
SEARCH_TRGM = VERSIONS / "0007_search_trgm.py"
ADMIN_PANEL = VERSIONS / "0009_admin_panel.py"
VENDOR_LEADS = VERSIONS / "0011_vendor_leads.py"
EARNING_PLANS = VERSIONS / "0013_earning_plans.py"

# Tables that exist in the database but have no model
NON_MODEL_TABLES = {"alembic_version"}
# Tables 0002 drops
DROPPED_TABLES = {"food_courts"}


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def reconcile():
    return _load(RECONCILE, "reconcile_0002_for_models")


PICKUP = _load(PICKUP_SLOTS, "pickup_slots_0005_for_models")
DASHBOARD = _load(VENDOR_DASHBOARD, "vendor_dashboard_0006_for_models")
SEARCH = _load(SEARCH_TRGM, "search_trgm_0007_for_models")
ADMIN = _load(ADMIN_PANEL, "admin_panel_0009_for_models")
LEADS = _load(VENDOR_LEADS, "vendor_leads_0011_for_models")
EARNING = _load(EARNING_PLANS, "earning_plans_0013_for_models")


def _elements(index) -> tuple:
    return tuple(e.name if isinstance(e, Column) else str(e) for e in index.expressions)


def model_unique_constraints() -> dict:
    found = {}
    for table in Base.metadata.sorted_tables:
        for constraint in table.constraints:
            if isinstance(constraint, UniqueConstraint):
                found[constraint.name] = (table.name, tuple(c.name for c in constraint.columns))
    return found


def model_indexes() -> dict:
    return {
        index.name: (table.name, bool(index.unique), _elements(index))
        for table in Base.metadata.sorted_tables
        for index in table.indexes
    }


def expected_unique_constraints() -> dict:
    expected = {
        name: value for name, value in prod.UNIQUE_CONSTRAINTS.items()
        if value[0] not in NON_MODEL_TABLES | DROPPED_TABLES
    }
    for name, table, columns in PICKUP.NEW_UNIQUE_CONSTRAINTS + EARNING.NEW_UNIQUE_CONSTRAINTS:
        expected[name] = (table, tuple(columns))
    return expected


def expected_indexes(reconcile) -> dict:
    expected = {
        name: value for name, value in prod.INDEXES.items()
        if value[0] not in NON_MODEL_TABLES | DROPPED_TABLES
    }
    for name, _table, _columns in reconcile.DROPPED_INDEXES:
        del expected[name]
    for name, table, columns in reconcile.NEW_INDEXES:
        expected[name] = (table, False, tuple(columns))
    for name, table, columns, _where in reconcile.NEW_UNIQUE_INDEXES:
        expected[name] = (table, True, tuple(columns))
    for name, table, columns in PICKUP.NEW_INDEXES:
        expected[name] = (table, False, tuple(columns))
    for name, table, columns, _where in PICKUP.NEW_UNIQUE_INDEXES:
        expected[name] = (table, True, tuple(columns))
    for name, table, columns in (DASHBOARD.NEW_INDEXES + SEARCH.NEW_INDEXES + ADMIN.NEW_INDEXES + LEADS.NEW_INDEXES
                                 + EARNING.NEW_INDEXES):
        expected[name] = (table, False, tuple(columns))
    return expected


def test_every_model_unique_constraint_is_explicitly_named():
    # An unnamed constraint gets a database-generated name; production's names are fixed.
    unnamed = [
        f"{table.name}{tuple(c.name for c in constraint.columns)}"
        for table in Base.metadata.sorted_tables
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint) and not isinstance(constraint.name, str)
    ]
    assert unnamed == []


def test_unique_constraints_match_migrated_schema():
    assert model_unique_constraints() == expected_unique_constraints()


def test_indexes_match_migrated_schema(reconcile):
    assert model_indexes() == expected_indexes(reconcile)


def test_no_column_declares_both_unique_and_index():
    # unique=True + index=True becomes a single unique index, not production's constraint + index pair
    both = [
        f"{table.name}.{column.name}"
        for table in Base.metadata.sorted_tables
        for column in table.columns
        if column.unique and column.index
    ]
    assert both == []
