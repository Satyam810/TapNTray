"""Read-only catalogue queries used by the bot (areas, shops, categories, menu items, toppings)."""
import uuid
from typing import List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.cart import safe_float_price
from app.menu.stock import available
from app.models import Area, Category, MenuItem, Shop, SubArea
from app.shops.visibility import shop_visible


async def list_areas(db: AsyncSession) -> List[Area]:
    stmt = select(Area).where(Area.is_active == True).order_by(Area.display_order, Area.name)
    return (await db.execute(stmt)).scalars().all()


def has_sellable_items():
    """SQL condition: the shop has at least one item a student can order (active, in stock, active category)."""
    return (
        select(MenuItem.id)
        .join(Category, Category.id == MenuItem.category_id)
        .where(MenuItem.shop_id == Shop.id, Category.is_active == True, available())
        .exists()
    )


async def list_area_shops(db: AsyncSession, area_id: uuid.UUID) -> List[Shop]:
    """Active shops in every active block of the area that have something to sell, by name."""
    stmt = (
        select(Shop)
        .join(SubArea, SubArea.id == Shop.sub_area_id)
        .where(SubArea.area_id == area_id, SubArea.is_active == True, Shop.is_active == True, shop_visible(),
               has_sellable_items())
        .order_by(Shop.name)
    )
    return (await db.execute(stmt)).scalars().all()


async def list_categories(db: AsyncSession, shop_id: uuid.UUID) -> List[Category]:
    stmt = (
        select(Category)
        .where(Category.shop_id == shop_id, Category.is_active == True)
        .order_by(Category.display_order, Category.name)
    )
    return (await db.execute(stmt)).scalars().all()


async def list_menu_items(db: AsyncSession, category_id: uuid.UUID) -> List[MenuItem]:
    stmt = select(MenuItem).where(MenuItem.category_id == category_id, available()).order_by(MenuItem.name)
    return (await db.execute(stmt)).scalars().all()


async def list_item_variants(db: AsyncSession, category_id: uuid.UUID, item_name: str) -> List[MenuItem]:
    """Active rows sharing one item name in a category, deduplicated (see unique_variants)."""
    stmt = select(MenuItem).where(
        MenuItem.category_id == category_id,
        MenuItem.name == item_name,
        available()
    ).order_by(MenuItem.current_price, MenuItem.variant)
    return unique_variants((await db.execute(stmt)).scalars().all())


def get_grouped_distinct_items(items: List[MenuItem]) -> List[dict]:
    """
    Groups menu items by distinct base name, deduplicating identical variants.
    Returns a list of dicts: {"name": str, "display_name": str | None, "variants": [MenuItem]}
    """
    grouped = []
    seen = {}
    for item in items:
        name = (item.name or "Item").strip()
        var_name = (item.variant or "").strip()
        price = safe_float_price(item.current_price)
        var_key = (var_name, price)

        if name not in seen:
            entry = {"name": name, "display_name": item.display_name, "variants": [item], "seen_var_keys": {var_key}}
            seen[name] = entry
            grouped.append(entry)
        else:
            if not seen[name]["display_name"]:
                seen[name]["display_name"] = item.display_name
            if var_key not in seen[name]["seen_var_keys"]:
                seen[name]["seen_var_keys"].add(var_key)
                seen[name]["variants"].append(item)
    for entry in grouped:
        # Sizes always in the same order: cheapest first, then by name (bug #8)
        entry["variants"].sort(key=lambda v: (safe_float_price(v.current_price), (v.variant or "")))
    return grouped


def unique_variants(raw_variants: List[MenuItem]) -> List[MenuItem]:
    """Drops repeated (variant name, price) pairs, keeping the first row of each."""
    variants = []
    seen_keys = set()
    for v in raw_variants:
        var_name = (v.variant or "").strip()
        v_key = (var_name, v.current_price)
        if v_key not in seen_keys:
            seen_keys.add(v_key)
            variants.append(v)
    return variants


async def is_pizza_category(db: AsyncSession, category_id: uuid.UUID) -> bool:
    cat_obj = await db.get(Category, category_id)
    return bool(cat_obj and "pizza" in cat_obj.name.lower())


async def get_shop_topping_items(shop_id: uuid.UUID, db: AsyncSession) -> List[MenuItem]:
    """
    Returns active topping items for a shop if it has a Topping/Toppings category,
    deduplicated by distinct item name and price.
    """
    stmt = select(Category).where(
        Category.shop_id == shop_id,
        Category.name.ilike("%topping%"),
        Category.is_active == True
    )
    cats = (await db.execute(stmt)).scalars().all()
    if not cats:
        return []
    cat_ids = [c.id for c in cats]
    item_stmt = select(MenuItem).where(
        MenuItem.category_id.in_(cat_ids),
        available()
    ).order_by(MenuItem.current_price, MenuItem.name)
    raw_items = (await db.execute(item_stmt)).scalars().all()

    dedup_toppings = []
    seen = set()
    for item in raw_items:
        key = ((item.name or "").strip().lower(), safe_float_price(item.current_price))
        if key not in seen:
            seen.add(key)
            dedup_toppings.append(item)

    return dedup_toppings
