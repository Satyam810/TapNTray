"""
The dishes on the home page (hero stickers and the "What's cooking" board): real dishes from LPU
campus shops.

The list below is taken from the campus menu data that seeded the database (data/*.xlsx): shop,
dish and price as the shop gave them. When the database has the same shop and dish, its current
price and display name win, and only dishes that are still on sale are shown. Shop names show
without underscores ("Canteen_BH6" -> "Canteen BH6").
"""
from dataclasses import dataclass, replace
from decimal import Decimal

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.messages import format_inr
from app.models import MenuItem, Shop


@dataclass(frozen=True)
class Dish:
    kind: str           # which illustration to draw
    shop: str           # as stored
    item: str           # as stored
    name: str           # as shown
    area: str
    price: Decimal
    live: bool = False  # found in the database

    @property
    def shop_label(self) -> str:
        return self.shop.replace("_", " ")

    @property
    def price_label(self) -> str:
        return format_inr(self.price)


def _d(kind, shop, item, name, area, price) -> Dish:
    return Dish(kind, shop, item, name, area, Decimal(price))


DISHES = [
    _d("dosa", "South City Cafe", "Masala Dosa", "Masala Dosa", "CSE Block", 70),
    _d("chai", "Tealogy café", "GUD WALI CHAI (100ML)", "Gud Wali Chai", "CSE Block", 20),
    _d("maggi", "LovelyBakeStudio", "Maggi Original", "Maggi Original", "CSE Block", 70),
    _d("momos", "Canteen_BH6", "Veg Momos (6 pcs)", "Veg Momos", "Boys Hostel", 70),
    _d("samosa", "Tripti", "Samosa", "Samosa", "Boys Hostel", 15),
    _d("coffee", "LovelyBakeStudio", "Lovely Cold Coffee", "Lovely Cold Coffee", "CSE Block", 130),
    _d("chole", "Chaap Express", "Choley Bhature", "Choley Bhature", "CSE Block", 70),
    _d("biryani", "Food Factory", "Veg Biryani", "Veg Biryani", "Boys Hostel", 110),
    _d("paratha", "Govinda Fresh Bites", "Paneer Paratha", "Paneer Paratha", "Uni-Hospital", 40),
    _d("pavbhaji", "Suto", "Pav Bhaji", "Pav Bhaji", "UniMall", 89),
    _d("burger", "Pakka Adda", "Paneer Burger", "Paneer Burger", "Boys Hostel", 70),
    _d("roll", "Basant Icecream", "Aloo Patty Roll", "Aloo Patty Roll", "CSE Block", 80),
    _d("thali", "Gobindas Kitchen", "Special Thali", "Special Thali", "CSE Block", 90),
    _d("idli", "Hangouts", "Idli 3 pcs", "Idli", "Boys Hostel", 40),
    _d("dosa", "South City Cafe", "Paper Dosa", "Paper Dosa", "CSE Block", 60),
    _d("chai", "Talk of the town", "Chai", "Chai", "CSE Block", 15),
    _d("maggi", "Gupta Canteen", "Maggi", "Maggi", "CSE Block", 30),
    _d("momos", "Canteen_BH6", "Fried Momos", "Fried Momos", "Boys Hostel", 90),
    _d("samosa", "Vishal Dhaba & Cafe", "Samosa (1pc)", "Samosa", "CSE Block", 20),
    _d("coffee", "Nescafe", "Classic Cold Coffee with ice cream", "Classic Cold Coffee", "CSE Block", 90),
    _d("chole", "Khao Piyo", "Papri Choley Chaat", "Papri Choley Chaat", "CSE Block", 50),
    _d("biryani", "Bengali_Bawarchi", "Veg Biryani", "Veg Biryani", "CSE Block", 80),
    _d("paratha", "Talk of the town", "Aloo Pyaz Paratha", "Aloo Pyaz Paratha", "CSE Block", 35),
    _d("pavbhaji", "Gupta Canteen", "Pav Bhaji", "Pav Bhaji", "CSE Block", 70),
    _d("burger", "Pakka Adda", "Veggie Burger", "Veggie Burger", "Boys Hostel", 60),
    _d("roll", "Basant Icecream", "Mix Veg Roll", "Mix Veg Roll", "CSE Block", 60),
    _d("thali", "Bengali_Bawarchi", "Normal Thali", "Normal Thali", "CSE Block", 80),
    _d("chai", "Tealogy café", "IRANI CHAI (200ML)", "Irani Chai", "CSE Block", 40),
    _d("idli", "Chennai Express", "Idli", "Idli", "CSE Block", 50),
    _d("momos", "Gupta Canteen", "Momos (Fried & Steamed)", "Momos", "CSE Block", 60),
]


async def dishes(db: AsyncSession) -> list[Dish]:
    """The curated dishes, with today's price and name from the database where it has them."""
    keys = [(d.shop.lower(), d.item.lower()) for d in DISHES]
    rows = (await db.execute(
        select(func.lower(Shop.name), func.lower(MenuItem.name), MenuItem.display_name,
               MenuItem.current_price, MenuItem.is_active)
        .join(Shop, Shop.id == MenuItem.shop_id)
        .where(tuple_(func.lower(Shop.name), func.lower(MenuItem.name)).in_(keys), MenuItem.variant.is_(None))
    )).all()
    live = {(shop, item): (display, price, active) for shop, item, display, price, active in rows}
    out = []
    for d in DISHES:
        hit = live.get((d.shop.lower(), d.item.lower()))
        if hit is None:
            out.append(d)
        elif hit[2] and hit[1] and hit[1] > 0:       # on sale today: use its live name and price
            out.append(replace(d, name=hit[0] or d.name, price=hit[1], live=True))
    return out
