"""
Reference schema of production as captured read-only from the Neon dev branch (a copy of
production) on 2026-10-15. Names and rules only, no data. 0001_baseline must reproduce this
exactly; tests/test_baseline_matches_prod_schema.py checks it offline.
Generated from data/dev_schema_snapshot.txt (gitignored).
"""

# name -> (table, columns)
PRIMARY_KEYS = {
    'admin_users_pkey': ('admin_users', ('id',)),
    'alembic_version_pkc': ('alembic_version', ('version_num',)),
    'areas_pkey': ('areas', ('id',)),
    'audit_log_pkey': ('audit_log', ('id',)),
    'categories_pkey': ('categories', ('id',)),
    'conversation_state_pkey': ('conversation_state', ('phone_number',)),
    'food_courts_pkey': ('food_courts', ('id',)),
    'item_slot_overrides_pkey': ('item_slot_overrides', ('id',)),
    'menu_items_pkey': ('menu_items', ('id',)),
    'order_items_pkey': ('order_items', ('id',)),
    'orders_pkey': ('orders', ('id',)),
    'rate_limit_attempts_pkey': ('rate_limit_attempts', ('id',)),
    'shops_pkey': ('shops', ('id',)),
    'staff_pkey': ('staff', ('id',)),
    'sub_areas_pkey': ('sub_areas', ('id',)),
}

# name -> (table, column, referred table, ON DELETE rule)
FOREIGN_KEYS = {
    'audit_log_order_id_fkey': ('audit_log', 'order_id', 'orders', 'CASCADE'),
    'audit_log_staff_id_fkey': ('audit_log', 'staff_id', 'staff', 'SET NULL'),
    'categories_shop_id_fkey': ('categories', 'shop_id', 'shops', 'NO ACTION'),
    'conversation_state_selected_shop_id_fkey': ('conversation_state', 'selected_shop_id', 'shops', 'SET NULL'),
    'fk_conv_state_area_id': ('conversation_state', 'selected_area_id', 'areas', 'SET NULL'),
    'fk_conv_state_category_id': ('conversation_state', 'selected_category_id', 'categories', 'SET NULL'),
    'fk_conv_state_sub_area_id': ('conversation_state', 'selected_sub_area_id', 'sub_areas', 'SET NULL'),
    'fk_menu_items_category_id': ('menu_items', 'category_id', 'categories', 'NO ACTION'),
    'fk_shops_sub_area_id': ('shops', 'sub_area_id', 'sub_areas', 'NO ACTION'),
    'item_slot_overrides_menu_item_id_fkey': ('item_slot_overrides', 'menu_item_id', 'menu_items', 'CASCADE'),
    'menu_items_shop_id_fkey': ('menu_items', 'shop_id', 'shops', 'CASCADE'),
    'order_items_menu_item_id_fkey': ('order_items', 'menu_item_id', 'menu_items', 'RESTRICT'),
    'order_items_order_id_fkey': ('order_items', 'order_id', 'orders', 'CASCADE'),
    'orders_shop_id_fkey': ('orders', 'shop_id', 'shops', 'CASCADE'),
    'staff_shop_id_fkey': ('staff', 'shop_id', 'shops', 'CASCADE'),
    'sub_areas_area_id_fkey': ('sub_areas', 'area_id', 'areas', 'NO ACTION'),
}

# name -> (table, columns)
UNIQUE_CONSTRAINTS = {
    'admin_users_username_key': ('admin_users', ('username',)),
    'areas_name_key': ('areas', ('name',)),
    'staff_username_key': ('staff', ('username',)),
    'uq_item_slot_override': ('item_slot_overrides', ('menu_item_id', 'slot_start_time')),
}

# name -> (table, unique, columns); indexes not backing a primary key or unique constraint
INDEXES = {
    'ix_admin_users_username': ('admin_users', False, ('username',)),
    'ix_areas_is_active': ('areas', False, ('is_active',)),
    'ix_audit_log_order_id': ('audit_log', False, ('order_id',)),
    'ix_audit_log_staff_id': ('audit_log', False, ('staff_id',)),
    'ix_categories_is_active': ('categories', False, ('is_active',)),
    'ix_categories_shop_id': ('categories', False, ('shop_id',)),
    'ix_item_slot_overrides_menu_item_id': ('item_slot_overrides', False, ('menu_item_id',)),
    'ix_item_slot_overrides_slot_start_time': ('item_slot_overrides', False, ('slot_start_time',)),
    'ix_menu_items_category_id': ('menu_items', False, ('category_id',)),
    'ix_menu_items_is_active': ('menu_items', False, ('is_active',)),
    'ix_menu_items_shop_id': ('menu_items', False, ('shop_id',)),
    'ix_order_items_menu_item_id': ('order_items', False, ('menu_item_id',)),
    'ix_order_items_order_id': ('order_items', False, ('order_id',)),
    'ix_orders_pickup_token': ('orders', False, ('pickup_token',)),
    'ix_orders_scheduled_date': ('orders', False, ('scheduled_date',)),
    'ix_orders_scheduled_slot_start': ('orders', False, ('scheduled_slot_start',)),
    'ix_orders_shop_id': ('orders', False, ('shop_id',)),
    'ix_orders_status': ('orders', False, ('status',)),
    'ix_orders_student_reg_no': ('orders', False, ('student_reg_no',)),
    'ix_rate_limit_attempts_created_at': ('rate_limit_attempts', False, ('created_at',)),
    'ix_rate_limit_attempts_endpoint': ('rate_limit_attempts', False, ('endpoint',)),
    'ix_rate_limit_attempts_identifier': ('rate_limit_attempts', False, ('identifier',)),
    'ix_shops_is_active': ('shops', False, ('is_active',)),
    'ix_shops_sub_area_id': ('shops', False, ('sub_area_id',)),
    'ix_staff_shop_id': ('staff', False, ('shop_id',)),
    'ix_sub_areas_area_id': ('sub_areas', False, ('area_id',)),
    'ix_sub_areas_is_active': ('sub_areas', False, ('is_active',)),
}

# (table, column) -> server default as Postgres reports it (casts to varchar stripped)
COLUMN_DEFAULTS = {
    ('admin_users', 'created_at'): 'now()',
    ('admin_users', 'id'): 'gen_random_uuid()',
    ('admin_users', 'role'): "'super_admin'",
    ('areas', 'created_at'): 'now()',
    ('areas', 'id'): 'gen_random_uuid()',
    ('areas', 'is_active'): 'true',
    ('audit_log', 'created_at'): 'now()',
    ('audit_log', 'id'): 'gen_random_uuid()',
    ('categories', 'created_at'): 'now()',
    ('categories', 'display_order'): '0',
    ('categories', 'id'): 'gen_random_uuid()',
    ('categories', 'is_active'): 'true',
    ('conversation_state', 'updated_at'): 'now()',
    ('food_courts', 'created_at'): 'now()',
    ('food_courts', 'id'): 'gen_random_uuid()',
    ('item_slot_overrides', 'created_at'): 'now()',
    ('item_slot_overrides', 'id'): 'gen_random_uuid()',
    ('item_slot_overrides', 'updated_at'): 'now()',
    ('menu_items', 'created_at'): 'now()',
    ('menu_items', 'id'): 'gen_random_uuid()',
    ('menu_items', 'is_active'): 'true',
    ('menu_items', 'refund_eligible_after_prep'): 'true',
    ('menu_items', 'updated_at'): 'now()',
    ('order_items', 'id'): 'gen_random_uuid()',
    ('order_items', 'qty'): '1',
    ('orders', 'created_at'): 'now()',
    ('orders', 'id'): 'gen_random_uuid()',
    ('orders', 'is_advance_scheduled'): 'false',
    ('orders', 'reminder_sent'): 'false',
    ('orders', 'status'): "'pending_vendor'",
    ('orders', 'updated_at'): 'now()',
    ('rate_limit_attempts', 'created_at'): 'now()',
    ('rate_limit_attempts', 'id'): 'gen_random_uuid()',
    ('shops', 'created_at'): 'now()',
    ('shops', 'id'): 'gen_random_uuid()',
    ('shops', 'is_accepting_orders'): 'true',
    ('shops', 'is_active'): 'true',
    ('staff', 'created_at'): 'now()',
    ('staff', 'id'): 'gen_random_uuid()',
    ('sub_areas', 'created_at'): 'now()',
    ('sub_areas', 'id'): 'gen_random_uuid()',
    ('sub_areas', 'is_active'): 'true',
}

ORDER_STATUS_ENUM_LABELS = ('pending_vendor', 'rejected', 'vendor_expired', 'awaiting_payment', 'payment_expired', 'confirmed', 'preparing', 'ready', 'picked_up', 'abandoned', 'scheduled', 'scheduled_awaiting_payment', 'cancelled')
