"""
A tiny fixed campus for the bot replay tests. IDs are fixed so that button/list ids
(var_<uuid>, top_<uuid>) in the recorded transcripts never change between runs.
"""
import uuid
from datetime import time
from decimal import Decimal

from app.models import Area, Category, MenuItem, Shop, ShopOpeningHours, SubArea


def uid(n: int) -> uuid.UUID:
    # The "a" prefix matters: an all-digit hex string gets numeric affinity in SQLite.
    return uuid.UUID(f"aaaaaaaa-0000-4000-8000-{n:012x}")


NORTH, SOUTH, CLOSED_AREA = uid(0x101), uid(0x102), uid(0x103)
BLOCK_A, BLOCK_EMPTY, BLOCK_B = uid(0x201), uid(0x202), uid(0x203)
ALPHA, BETA, CLOSED_SHOP, DELTA, GAMMA = uid(0x301), uid(0x302), uid(0x303), uid(0x304), uid(0x305)
BEVERAGES, SNACKS, EMPTY_CAT, PIZZA, TOPPINGS = uid(0x401), uid(0x402), uid(0x403), uid(0x404), uid(0x405)
CORNER_MAINS, GRILL_MAINS = uid(0x406), uid(0x407)

COFFEE_SMALL, COFFEE_MEDIUM, COFFEE_LARGE, COFFEE_XL = uid(0x501), uid(0x502), uid(0x503), uid(0x504)
TEA = uid(0x505)
MARGHERITA_REGULAR, MARGHERITA_LARGE, FARMHOUSE = uid(0x601), uid(0x602), uid(0x603)
CHEESE, CHEESE_DUP, OLIVES = uid(0x701), uid(0x702), uid(0x703)
SAMOSA, BIRYANI, KEBAB = uid(0x704), uid(0x705), uid(0x706)
SNACK_COUNT = 17


def snack_id(n: int) -> uuid.UUID:
    return uid(0x800 + n)


def _item(id_, shop, cat, name, price, variant=None, capacity=None, display_name=None):
    return MenuItem(id=id_, shop_id=shop, category_id=cat, name=name, variant=variant, display_name=display_name,
                    current_price=Decimal(price), default_slot_capacity=capacity)


async def seed_campus(session) -> None:
    """
    Areas (by name): North Campus, South Campus (no sub-areas); "Zz Closed Area" is inactive.
    North Campus sub-areas: Block A, Block B, Block Empty (no shops). The bot lists an area's shops
    from all its blocks together.
    Block A shops (by name): Alpha Cafe, Beta Pizza, Closed Corner (paused), Delta Empty (no categories,
    so nothing to sell: not listed). Block B: Gamma Grill (no opening hours: listed as closed).
    Alpha Cafe: Beverages (Coffee in 4 sizes, Tea with slot capacity 1), Snacks (17 items, 2 menu pages),
                Empty Cat (no items). Closed Corner: Mains (Samosa). Gamma Grill: Mains (Chicken Biryani,
                display name "Biryani"; Kebab).
    Beta Pizza: Pizza (Farmhouse, Margherita Regular/Large), Toppings (Olives 20, Cheese 30 twice).

    Pickup slots (15 min): Alpha Cafe open 09:00-17:00 every day, at most 3 online orders per slot.
    Beta Pizza open 09:00-13:00 and 14:00-17:00 (lunch break) with auto-accept paused, so every
    Beta order is a request. Closed Corner has online orders closed. Gamma Grill has no hours
    rows, so it takes no online orders.
    """
    session.add_all([
        Area(id=NORTH, name="North Campus"),
        Area(id=SOUTH, name="South Campus"),
        Area(id=CLOSED_AREA, name="Zz Closed Area", is_active=False),
        SubArea(id=BLOCK_A, area_id=NORTH, name="Block A"),
        SubArea(id=BLOCK_EMPTY, area_id=NORTH, name="Block Empty"),
        SubArea(id=BLOCK_B, area_id=NORTH, name="Block B"),
        Shop(id=ALPHA, sub_area_id=BLOCK_A, name="Alpha Cafe", max_orders_per_slot=3,
             pickup_instructions="Counter 2, show the QR code"),
        Shop(id=BETA, sub_area_id=BLOCK_A, name="Beta Pizza", auto_accept_enabled=False),
        Shop(id=CLOSED_SHOP, sub_area_id=BLOCK_A, name="Closed Corner", is_accepting_orders=False),
        Shop(id=DELTA, sub_area_id=BLOCK_A, name="Delta Empty"),
        Shop(id=GAMMA, sub_area_id=BLOCK_B, name="Gamma Grill"),
    ])
    await session.flush()
    session.add_all(
        [ShopOpeningHours(id=uid(0x900 + d), shop_id=ALPHA, weekday=d, opens_at=time(9), closes_at=time(17))
         for d in range(7)]
        + [ShopOpeningHours(id=uid(0x910 + d), shop_id=BETA, weekday=d, opens_at=time(9), closes_at=time(13))
           for d in range(7)]
        + [ShopOpeningHours(id=uid(0x920 + d), shop_id=BETA, weekday=d, opens_at=time(14), closes_at=time(17))
           for d in range(7)]
        # Open, so the replay reaches its empty menu (a shop without hours is closed online)
        + [ShopOpeningHours(id=uid(0x930 + d), shop_id=DELTA, weekday=d, opens_at=time(9), closes_at=time(17))
           for d in range(7)]
    )
    session.add_all([
        Category(id=BEVERAGES, shop_id=ALPHA, name="Beverages", display_order=0),
        Category(id=SNACKS, shop_id=ALPHA, name="Snacks", display_order=1),
        Category(id=EMPTY_CAT, shop_id=ALPHA, name="Empty Cat", display_order=2),
        Category(id=PIZZA, shop_id=BETA, name="Pizza", display_order=0),
        Category(id=TOPPINGS, shop_id=BETA, name="Toppings", display_order=1),
        Category(id=CORNER_MAINS, shop_id=CLOSED_SHOP, name="Mains", display_order=0),
        Category(id=GRILL_MAINS, shop_id=GAMMA, name="Mains", display_order=0),
    ])
    await session.flush()
    # Added one by one so insertion (rowid) order is fixed for queries without ORDER BY.
    items = [
        _item(COFFEE_SMALL, ALPHA, BEVERAGES, "Coffee", "20.00", "Small"),
        _item(COFFEE_MEDIUM, ALPHA, BEVERAGES, "Coffee", "25.00", "Medium"),
        _item(COFFEE_LARGE, ALPHA, BEVERAGES, "Coffee", "30.00", "Large"),
        _item(COFFEE_XL, ALPHA, BEVERAGES, "Coffee", "35.00", "Extra Large Mug"),
        _item(TEA, ALPHA, BEVERAGES, "Tea", "15.00", capacity=1),
        _item(FARMHOUSE, BETA, PIZZA, "Farmhouse", "200.00"),
        _item(MARGHERITA_REGULAR, BETA, PIZZA, "Margherita", "100.00", "Regular"),
        _item(MARGHERITA_LARGE, BETA, PIZZA, "Margherita", "150.00", "Large"),
        _item(CHEESE, BETA, TOPPINGS, "Cheese", "30.00"),
        _item(CHEESE_DUP, BETA, TOPPINGS, "Cheese", "30.00"),
        _item(OLIVES, BETA, TOPPINGS, "Olives", "20.00"),
        _item(SAMOSA, CLOSED_SHOP, CORNER_MAINS, "Samosa", "12.00"),
        _item(BIRYANI, GAMMA, GRILL_MAINS, "Chicken Biryani Full Plate", "140.00", display_name="Biryani"),
        _item(KEBAB, GAMMA, GRILL_MAINS, "Kebab", "90.00"),
    ]
    items += [
        _item(snack_id(n), ALPHA, SNACKS, f"Snack {n:02d}", f"{10 + n}.50")
        for n in range(1, SNACK_COUNT + 1)
    ]
    for item in items:
        session.add(item)
        await session.flush()
    await session.commit()
