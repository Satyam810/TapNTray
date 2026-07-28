"""add_area_subarea_category_hierarchy

Revision ID: e8f9021a4d92
Revises: 401ae43eb812
Create Date: 2026-07-29 02:23:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'e8f9021a4d92'
down_revision: Union[str, Sequence[str], None] = '401ae43eb812'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

def upgrade() -> None:
    # 1. Create areas table
    op.create_table(
        'areas',
        sa.Column('id', postgresql.UUID(as_uuid=True), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name')
    )
    op.create_index(op.f('ix_areas_is_active'), 'areas', ['is_active'], unique=False)

    # 2. Create sub_areas table
    op.create_table(
        'sub_areas',
        sa.Column('id', postgresql.UUID(as_uuid=True), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('area_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['area_id'], ['areas.id']),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_sub_areas_area_id'), 'sub_areas', ['area_id'], unique=False)
    op.create_index(op.f('ix_sub_areas_is_active'), 'sub_areas', ['is_active'], unique=False)

    # 3. Alter shops table: add sub_area_id and make food_court_id nullable
    op.add_column('shops', sa.Column('sub_area_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.alter_column('shops', 'food_court_id', existing_type=postgresql.UUID(as_uuid=True), nullable=True)
    op.create_foreign_key('fk_shops_sub_area_id', 'shops', 'sub_areas', ['sub_area_id'], ['id'])
    op.create_index(op.f('ix_shops_sub_area_id'), 'shops', ['sub_area_id'], unique=False)

    # 4. Create categories table
    op.create_table(
        'categories',
        sa.Column('id', postgresql.UUID(as_uuid=True), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('shop_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('display_order', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['shop_id'], ['shops.id']),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_categories_shop_id'), 'categories', ['shop_id'], unique=False)
    op.create_index(op.f('ix_categories_is_active'), 'categories', ['is_active'], unique=False)

    # 5. Alter menu_items table: add category_id, variant, notes
    op.add_column('menu_items', sa.Column('category_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column('menu_items', sa.Column('variant', sa.String(), nullable=True))
    op.add_column('menu_items', sa.Column('notes', sa.Text(), nullable=True))
    op.create_foreign_key('fk_menu_items_category_id', 'menu_items', 'categories', ['category_id'], ['id'])
    op.create_index(op.f('ix_menu_items_category_id'), 'menu_items', ['category_id'], unique=False)

    # 6. Alter order_items table: add variant_name
    op.add_column('order_items', sa.Column('variant_name', sa.String(), nullable=True))

    # 7. Alter conversation_state table: add selected_area_id, selected_sub_area_id, selected_category_id
    op.add_column('conversation_state', sa.Column('selected_area_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column('conversation_state', sa.Column('selected_sub_area_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column('conversation_state', sa.Column('selected_category_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key('fk_conv_state_area_id', 'conversation_state', 'areas', ['selected_area_id'], ['id'], ondelete='SET NULL')
    op.create_foreign_key('fk_conv_state_sub_area_id', 'conversation_state', 'sub_areas', ['selected_sub_area_id'], ['id'], ondelete='SET NULL')
    op.create_foreign_key('fk_conv_state_category_id', 'conversation_state', 'categories', ['selected_category_id'], ['id'], ondelete='SET NULL')

def downgrade() -> None:
    op.drop_constraint('fk_conv_state_category_id', 'conversation_state', type_='foreignkey')
    op.drop_constraint('fk_conv_state_sub_area_id', 'conversation_state', type_='foreignkey')
    op.drop_constraint('fk_conv_state_area_id', 'conversation_state', type_='foreignkey')
    op.drop_column('conversation_state', 'selected_category_id')
    op.drop_column('conversation_state', 'selected_sub_area_id')
    op.drop_column('conversation_state', 'selected_area_id')

    op.drop_column('order_items', 'variant_name')

    op.drop_index(op.f('ix_menu_items_category_id'), table_name='menu_items')
    op.drop_constraint('fk_menu_items_category_id', 'menu_items', type_='foreignkey')
    op.drop_column('menu_items', 'notes')
    op.drop_column('menu_items', 'variant')
    op.drop_column('menu_items', 'category_id')

    op.drop_index(op.f('ix_categories_is_active'), table_name='categories')
    op.drop_index(op.f('ix_categories_shop_id'), table_name='categories')
    op.drop_table('categories')

    op.drop_index(op.f('ix_shops_sub_area_id'), table_name='shops')
    op.drop_constraint('fk_shops_sub_area_id', 'shops', type_='foreignkey')
    op.drop_column('shops', 'sub_area_id')

    op.drop_index(op.f('ix_sub_areas_is_active'), table_name='sub_areas')
    op.drop_index(op.f('ix_sub_areas_area_id'), table_name='sub_areas')
    op.drop_table('sub_areas')

    op.drop_index(op.f('ix_areas_is_active'), table_name='areas')
    op.drop_table('areas')
