"""
Typo-tolerant search over shop names and item names (display_name and name), campus-wide or
inside one shop. Only what a student can order is found: active shops in active blocks and
areas, active categories, items that are in stock.

Postgres: pg_trgm word similarity (`name %> query`, so "biriyani" finds "Chicken Biryani") plus
ILIKE, both served by the GIN trigram indexes from migration 0007. SQLite (local runs, tests):
ILIKE only, so typos don't match there.
"""
from dataclasses import dataclass, field

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.cart import safe_float_price
from app.bot.catalog import has_sellable_items
from app.menu.stock import available
from app.models import Area, Category, MenuItem, Shop, SubArea
from app.shops.visibility import shop_visible

WORD_SIMILARITY = 0.45   # pg_trgm word_similarity: "biriyani" vs "Chicken Biryani" is 0.67
MIN_QUERY, MAX_QUERY = 3, 40
MAX_RESULTS, MAX_SHOPS = 10, 3
_CANDIDATES = 80   # item rows read before grouping sizes of one item into one result


@dataclass
class ItemHit:
    """One item (all its sizes) in one shop's category."""
    shop: Shop
    category_id: object
    name: str
    display_name: str | None
    variants: list[MenuItem] = field(default_factory=list)


@dataclass
class Results:
    shops: list[Shop]
    items: list[ItemHit]

    def __bool__(self) -> bool:
        return bool(self.shops or self.items)


def clean_query(text: str) -> str:
    return " ".join((text or "").split())[:MAX_QUERY]


def _pattern(query: str) -> str:
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _is_postgres(db: AsyncSession) -> bool:
    return db.get_bind().dialect.name == "postgresql"


def _match(columns, query: str, postgres: bool):
    """(WHERE condition, ORDER BY score or None) for any of the columns."""
    like = [col.ilike(_pattern(query), escape="\\") for col in columns]
    if not postgres:
        return or_(*like), None
    similar = [col.op("%>")(query) for col in columns]
    score = func.greatest(*[func.coalesce(func.word_similarity(query, col), 0) for col in columns])
    return or_(*similar, *like), score


def _sellable_shop():
    return (Shop.is_active == True, shop_visible(), SubArea.is_active == True, Area.is_active == True)


async def _shops(db: AsyncSession, query: str, postgres: bool) -> list[Shop]:
    condition, score = _match([Shop.name], query, postgres)
    stmt = (
        select(Shop)
        .join(SubArea, SubArea.id == Shop.sub_area_id)
        .join(Area, Area.id == SubArea.area_id)
        .where(*_sellable_shop(), has_sellable_items(), condition)
        .order_by(*([score.desc()] if score is not None else []), Shop.name)
        .limit(MAX_SHOPS)
    )
    return list((await db.execute(stmt)).scalars().all())


async def _items(db: AsyncSession, query: str, postgres: bool, shop_id) -> list[ItemHit]:
    condition, score = _match([MenuItem.name, MenuItem.display_name], query, postgres)
    stmt = (
        select(MenuItem, Shop)
        .join(Shop, Shop.id == MenuItem.shop_id)
        .join(Category, Category.id == MenuItem.category_id)
        .join(SubArea, SubArea.id == Shop.sub_area_id)
        .join(Area, Area.id == SubArea.area_id)
        .where(*_sellable_shop(), Category.is_active == True, available(), condition)
        .order_by(*([score.desc()] if score is not None else []), MenuItem.name, Shop.name, MenuItem.current_price)
        .limit(_CANDIDATES)
    )
    if shop_id is not None:
        stmt = stmt.where(Shop.id == shop_id)
    hits: dict[tuple, ItemHit] = {}
    for item, shop in (await db.execute(stmt)).all():
        name = (item.name or "Item").strip()
        hit = hits.setdefault((shop.id, item.category_id, name),
                              ItemHit(shop, item.category_id, name, item.display_name))
        hit.display_name = hit.display_name or item.display_name
        key = ((item.variant or "").strip(), safe_float_price(item.current_price))
        if key not in {((v.variant or "").strip(), safe_float_price(v.current_price)) for v in hit.variants}:
            hit.variants.append(item)
    for hit in hits.values():
        hit.variants.sort(key=lambda v: (safe_float_price(v.current_price), v.variant or ""))
    return list(hits.values())


async def search(db: AsyncSession, query: str, shop_id=None) -> Results:
    """Up to 3 shops (campus-wide only), then items, 10 results at most."""
    query = clean_query(query)
    postgres = _is_postgres(db)
    if postgres:
        await db.execute(select(func.set_config("pg_trgm.word_similarity_threshold", str(WORD_SIMILARITY), True)))
    shops = [] if shop_id is not None else await _shops(db, query, postgres)
    items = await _items(db, query, postgres, shop_id)
    return Results(shops, items[:MAX_RESULTS - len(shops)])
