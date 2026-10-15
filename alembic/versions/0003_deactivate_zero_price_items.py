"""deactivate active menu items priced at 0

Active items with current_price = 0 can be ordered for free. This hides them
(is_active = false) and records exactly which rows were changed in
zero_price_deactivations, so downgrade re-activates those ids and nothing else.
Each affected item is written to the migration log.

Revision ID: 0003_deactivate_zero_price
Revises: 0002_reconcile
Create Date: 2026-10-15
"""
import logging
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0003_deactivate_zero_price"
down_revision: Union[str, Sequence[str], None] = "0002_reconcile"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("SET LOCAL lock_timeout = '5s'")

    op.create_table(
        "zero_price_deactivations",
        sa.Column("menu_item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("shop_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("deactivated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["menu_item_id"], ["menu_items.id"], name="zero_price_deactivations_menu_item_id_fkey",
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("menu_item_id", name="zero_price_deactivations_pkey"),
    )

    op.execute(
        "INSERT INTO zero_price_deactivations (menu_item_id, shop_id, name) "
        "SELECT id, shop_id, name FROM menu_items WHERE is_active AND current_price = 0"
    )
    op.execute(
        "UPDATE menu_items SET is_active = false "
        "WHERE id IN (SELECT menu_item_id FROM zero_price_deactivations)"
    )

    if not context.is_offline_mode():
        rows = op.get_bind().execute(sa.text(
            "SELECT d.menu_item_id, d.shop_id, s.name AS shop_name, d.name "
            "FROM zero_price_deactivations d LEFT JOIN shops s ON s.id = d.shop_id "
            "ORDER BY s.name, d.name"
        )).all()
        log.info("0003: deactivated %d active menu items priced at 0", len(rows))
        for row in rows:
            log.info("0003: deactivated menu_item %s | shop %s (%s) | %s",
                     row.menu_item_id, row.shop_id, row.shop_name, row.name)


def downgrade() -> None:
    """Re-activates exactly the items this migration deactivated."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "UPDATE menu_items SET is_active = true "
        "WHERE id IN (SELECT menu_item_id FROM zero_price_deactivations)"
    )
    op.drop_table("zero_price_deactivations")
