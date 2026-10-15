"""menu cleanup: approved safe rules + menu_items.display_name

Applies only the approved automatic cleanup rules, as an explicit list of changes keyed by
row id (0004_menu_cleanup_data.json, generated read-only from the Neon dev branch, a copy of
production, with 0003 already taken into account):

- duplicate_category_copy: deactivate the redundant copy of a whole duplicated category
  (Kitchen Ette, Biryani House, Amul) and its items; the copy with more orders is kept.
- same_category_duplicate: deactivate extra rows that repeat name + variant + price in the
  same category (the most-ordered row is kept). Nothing is ever deleted.
- trim_spaces: trim / collapse spaces in names and variants.
- all_caps_to_normal_case: ALL CAPS names to normal case (see normal_case(): every word
  capitalised, except known short codes in KEEP_UPPER_CODES and units such as 200ML, 1L, 2PC).
- display_name: new nullable menu_items.display_name (max 24 chars, the WhatsApp list row limit)
  filled with a suggested short name for names longer than 24 characters.
- display_name_spelling: display_name with a certain spelling fix (SPELLING_FIXES, e.g.
  Panner -> Paneer) for names of 24 chars or less. The full name is never respelled.

Every change is written to menu_cleanup_log, so downgrade restores exactly the old values.
A pre-flight compares every referenced row with the expected values and aborts (changing
nothing) if any differ.

Databases with no menu data (fresh installs, CI) get only the schema part. Databases with
different menu data must pass `-x skip_menu_cleanup=1` to skip the data part on purpose.

Revision ID: 0004_menu_cleanup
Revises: 0003_deactivate_zero_price
Create Date: 2026-10-16
"""
import json
import logging
import pathlib
import re
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0004_menu_cleanup"
down_revision: Union[str, Sequence[str], None] = "0003_deactivate_zero_price"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")

DATA_FILE = pathlib.Path(__file__).with_name("0004_menu_cleanup_data.json")
DISPLAY_NAME_MAX = 24

# The only (table, column) pairs this migration may touch; also guards the SQL built below
ALLOWED_COLUMNS = {
    ("categories", "is_active"),
    ("menu_items", "is_active"),
    ("menu_items", "name"),
    ("menu_items", "variant"),
    ("menu_items", "display_name"),
}
BOOLEAN_COLUMNS = {"is_active"}

# ── Rules used to build the change set (kept here as the single source of truth) ──

# Short codes that stay in capitals when an ALL CAPS name is converted to normal case
KEEP_UPPER_CODES = frozenset({
    "KFC", "BBQ", "BH", "CK", "BLT", "RR", "DB", "OG", "NY", "XL", "XXL", "CCD", "MRP", "USA", "UK",
})
# Units stay as written: 200ML, 1L, 1LTR, 500G, 250GM, 1KG, 2PC, 5PCS, 8INCH, 12OZ
UNIT_TOKEN = re.compile(r"^\d+(?:\.\d+)?(?:ML|L|LTR|G|GM|GMS|KG|PC|PCS|INCH|OZ)$", re.IGNORECASE)

# Certain misspellings, fixed in display_name only (the full name is left as the vendor wrote it)
SPELLING_FIXES = {
    "panner": "paneer", "spicey": "spicy", "blackcruent": "blackcurrant", "sandwhich": "sandwich",
    "cappucino": "cappuccino", "expresso": "espresso", "choclate": "chocolate", "chochlate": "chocolate",
    "macroni": "macaroni", "schake": "shake", "bluebery": "blueberry", "alphanso": "alphonso",
    "uttpam": "uttapam", "scoth": "scotch",
}


def is_all_caps(name: str) -> bool:
    letters = re.sub(r"[^A-Za-z]", "", name or "")
    return len(letters) >= 4 and letters.isupper()


def normal_case(name: str) -> str:
    """'GREEN TEA (200ML)' -> 'Green Tea (200ML)'; known codes (KFC, BBQ, ...) and units stay as written."""
    def fix(match):
        token = match.group(0)
        if token.upper() in KEEP_UPPER_CODES:
            return token.upper()
        if UNIT_TOKEN.match(token) or not token.isalpha():
            return token
        return token[0].upper() + token[1:].lower()
    return re.sub(r"[A-Za-z0-9]+", fix, name)


def fix_spelling(text: str) -> str:
    """Replaces whole words from SPELLING_FIXES, keeping the original capitalisation style."""
    def fix(match):
        word = match.group(0)
        right = SPELLING_FIXES.get(word.lower())
        if right is None:
            return word
        if word.isupper():
            return right.upper()
        if word[0].isupper():
            return right[0].upper() + right[1:]
        return right
    return re.sub(r"[A-Za-z]+", fix, text)


def load_data() -> dict:
    with DATA_FILE.open(encoding="utf-8") as f:
        return json.load(f)


def x_flag(name: str) -> bool:
    return str(context.get_x_argument(as_dictionary=True).get(name, "")).lower() in ("1", "true", "yes")


def to_text(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def compare_rows(kind: str, expected: dict, actual: dict) -> list:
    """Problems between expected and live rows (id -> {field: value}); values compared as text."""
    problems = []
    for row_id, fields in expected.items():
        live = actual.get(row_id)
        if live is None:
            problems.append(f"{kind} {row_id} is missing")
            continue
        for field, value in fields.items():
            if to_text(live.get(field)) != to_text(value):
                problems.append(f"{kind} {row_id}: {field} is {live.get(field)!r}, expected {value!r}")
    return problems


def fetch_rows(bind, sql: str, ids: list) -> dict:
    if not ids:
        return {}
    stmt = sa.text(sql).bindparams(sa.bindparam("ids", expanding=True))
    return {row["id"]: dict(row) for row in bind.execute(stmt, {"ids": ids}).mappings()}


def preflight(bind, data: dict) -> list:
    items = fetch_rows(
        bind,
        "SELECT id::text AS id, shop_id::text AS shop_id, category_id::text AS category_id, name, variant, "
        "current_price::text AS price, is_active FROM menu_items WHERE id::text IN :ids",
        list(data["expected_items"]),
    )
    categories = fetch_rows(
        bind,
        "SELECT id::text AS id, shop_id::text AS shop_id, name, is_active FROM categories WHERE id::text IN :ids",
        list(data["expected_categories"]),
    )
    return (compare_rows("menu_item", data["expected_items"], items)
            + compare_rows("category", data["expected_categories"], categories))


def apply_change(bind, change: dict) -> None:
    table, column = change["table"], change["column"]
    if (table, column) not in ALLOWED_COLUMNS:
        raise RuntimeError(f"0004: change on {table}.{column} is not allowed")
    cast = "::boolean" if column in BOOLEAN_COLUMNS else ""
    result = bind.execute(
        sa.text(
            f"UPDATE {table} SET {column} = CAST(:new AS TEXT){cast} "
            f"WHERE id::text = :id AND {column} IS NOT DISTINCT FROM CAST(:old AS TEXT){cast}"
        ),
        {"id": change["id"], "old": to_text(change["old"]), "new": to_text(change["new"])},
    )
    if result.rowcount != 1:
        raise RuntimeError(f"0004: {table} {change['id']} {column} changed during the migration; aborting")


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("SET LOCAL lock_timeout = '5s'")

    op.add_column("menu_items", sa.Column("display_name", sa.String(DISPLAY_NAME_MAX), nullable=True))
    op.create_table(
        "menu_cleanup_log",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("table_name", sa.String(), nullable=False),
        sa.Column("row_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("column_name", sa.String(), nullable=False),
        sa.Column("old_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=True),
        sa.Column("rule", sa.String(), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="menu_cleanup_log_pkey"),
    )

    if context.is_offline_mode():
        op.execute("-- 0004 menu data cleanup is skipped in offline (--sql) mode")
        return

    bind = op.get_bind()
    if x_flag("skip_menu_cleanup"):
        log.warning("0004: -x skip_menu_cleanup set; schema changed, menu data left as is")
        return
    if not bind.execute(sa.text("SELECT count(*) FROM menu_items")).scalar():
        log.info("0004: no menu data (fresh database); nothing to clean up")
        return

    data = load_data()
    problems = preflight(bind, data)
    if problems:
        shown = "\n  - ".join(problems[:25])
        more = f"\n  ... and {len(problems) - 25} more" if len(problems) > 25 else ""
        raise RuntimeError(
            f"0004_menu_cleanup pre-flight check failed ({len(problems)} problems); nothing was changed:\n  - {shown}{more}\n"
            "If this database intentionally has different menu data, rerun with -x skip_menu_cleanup=1."
        )

    for change in data["changes"]:
        apply_change(bind, change)
    bind.execute(
        sa.text(
            "INSERT INTO menu_cleanup_log (table_name, row_id, column_name, old_value, new_value, rule) "
            "VALUES (:table_name, CAST(:row_id AS uuid), :column_name, :old_value, :new_value, :rule)"
        ),
        [
            {"table_name": c["table"], "row_id": c["id"], "column_name": c["column"],
             "old_value": to_text(c["old"]), "new_value": to_text(c["new"]), "rule": c["rule"]}
            for c in data["changes"]
        ],
    )
    by_rule = {}
    for c in data["changes"]:
        by_rule[c["rule"]] = by_rule.get(c["rule"], 0) + 1
    log.info("0004: applied %d menu changes: %s", len(data["changes"]),
             ", ".join(f"{rule} {n}" for rule, n in by_rule.items()))


def downgrade() -> None:
    """Restores exactly the logged old values, then removes display_name and the log table."""
    op.execute("SET LOCAL lock_timeout = '5s'")

    if context.is_offline_mode():
        op.execute("-- 0004 menu data restore needs a live connection; skipped in offline (--sql) mode")
    else:
        bind = op.get_bind()
        rows = bind.execute(sa.text(
            "SELECT table_name, row_id::text AS row_id, column_name, old_value, new_value "
            "FROM menu_cleanup_log ORDER BY id DESC"
        )).mappings().all()
        conflicts = []
        for row in rows:
            table, column = row["table_name"], row["column_name"]
            if (table, column) not in ALLOWED_COLUMNS:
                raise RuntimeError(f"0004 downgrade: unexpected log entry for {table}.{column}")
            if column == "display_name":
                continue  # the column is dropped below
            cast = "::boolean" if column in BOOLEAN_COLUMNS else ""
            result = bind.execute(
                sa.text(
                    f"UPDATE {table} SET {column} = CAST(:old AS TEXT){cast} "
                    f"WHERE id::text = :id AND {column} IS NOT DISTINCT FROM CAST(:new AS TEXT){cast}"
                ),
                {"id": row["row_id"], "old": row["old_value"], "new": row["new_value"]},
            )
            if result.rowcount != 1:
                conflicts.append(f"{table} {row['row_id']} {column}")
        if conflicts and not x_flag("force_menu_cleanup_downgrade"):
            raise RuntimeError(
                f"0004 downgrade: {len(conflicts)} values were edited after the cleanup, so restoring them "
                f"would overwrite those edits; nothing was changed. First: {conflicts[:10]}. "
                "Rerun with -x force_menu_cleanup_downgrade=1 to restore the rest and keep those edits."
            )

    op.drop_table("menu_cleanup_log")
    op.drop_column("menu_items", "display_name")
