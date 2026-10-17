"""bot search: pg_trgm and trigram indexes on shop and item names

The WhatsApp bot's Search (app/bot/search.py) matches typed words against shop names and item
names with pg_trgm word similarity, so "biriyani" finds "Chicken Biryani". GIN trigram indexes
keep that and the ILIKE fallback off a sequential scan. Only adds things.

The tables are small (a few thousand items), so the indexes are built in the migration's
transaction, not CONCURRENTLY.

Revision ID: 0007_search_trgm
Revises: 0006_vendor_dashboard
Create Date: 2026-10-16
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0007_search_trgm"
down_revision: Union[str, Sequence[str], None] = "0006_vendor_dashboard"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Read by tests/test_models_match_migrated_schema.py. (name, table, columns); all GIN gin_trgm_ops.
NEW_INDEXES = (
    ("ix_shops_name_trgm", "shops", ["name"]),
    ("ix_menu_items_name_trgm", "menu_items", ["name"]),
    ("ix_menu_items_display_name_trgm", "menu_items", ["display_name"]),
)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    for name, table, columns in NEW_INDEXES:
        op.create_index(name, table, columns, postgresql_using="gin",
                        postgresql_ops={column: "gin_trgm_ops" for column in columns})


def downgrade() -> None:
    for name, table, _columns in reversed(NEW_INDEXES):
        op.drop_index(name, table_name=table)
    # The pg_trgm extension stays: other objects may use it, and keeping it is harmless.
