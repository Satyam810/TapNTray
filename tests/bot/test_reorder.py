"""
Replay tests: Reorder.

The main menu shows [Reorder] once the student has a paid order. It lists the last 5 paid
orders (newest first); picking one rebuilds the cart at today's prices, leaves out what isn't
sold today and says which ("Tea not available today"), then the normal checkout follows.
"""
import datetime as dt
from decimal import Decimal

from sqlalchemy import update

from app.models import MenuItem, Order, OrderStatus, Shop
from app.services.payment import calculate_checkout_amount
from app.slots.booking import book_order
from app.slots.engine import SlotTime
from tests.bot import campus as c
from tests.bot.harness import PHONE

MAIN_BUTTONS = [{"id": "browse", "title": "Browse"}, {"id": "search", "title": "Search"},
                {"id": "reorder", "title": "Reorder"}]


async def paid_order(bot) -> Order:
    """2× Snack 01 and 1× Tea at Alpha Cafe, paid; the conversation is then closed."""
    await bot.say("hi", "browse", "1", "1", "2", "1 x2")
    await bot.tap("edit_cart")
    await bot.tap("add_more", kind="list")
    await bot.say("1", "2")    # Beverages, Tea
    await bot.tap("done")
    await bot.tap("when_asap")
    order = await bot.last_order()
    await bot.pay(order)
    return order


async def set_item(bot, item_id, **fields):
    async with bot.session_factory() as s:
        await s.execute(update(MenuItem).where(MenuItem.id == item_id).values(**fields))
        await s.commit()


async def test_reorder_rebuilds_the_cart_then_pays(bot, campus):
    first = await paid_order(bot)
    out = await bot.say("hi")
    assert out[0]["buttons"] == MAIN_BUTTONS

    out = await bot.tap("reorder")
    assert out == [{"to": PHONE, "kind": "list", "text": "Pick an order to repeat. Today's prices apply.",
                    "button": "Past orders", "section": "Past orders",
                    "rows": [{"id": f"re_{first.id}", "title": "#1 Alpha Cafe",
                              "description": f"15 Jan · 2× Snack 01, Tea · ₹{first.checkout_amount}"}]}]

    out = await bot.tap(f"re_{first.id}", kind="list")
    total = calculate_checkout_amount(Decimal("38.00"))
    assert out[0]["text"] == (f"Alpha Cafe\n2× Snack 01 ₹23, 1× Tea ₹15\n"
                              f"Total ₹{total} incl. ₹{total - Decimal('38.00')} payment fee")
    assert (await bot.state()).current_step == "awaiting_pickup_choice"
    await bot.tap("when_asap")
    second = await bot.last_order()
    assert second.order_number == 2 and second.status == OrderStatus.awaiting_payment
    await bot.pay(second, payment_id="pay_2")
    assert bot.last_text().startswith("Paid ✓ Order #2 confirmed for")
    bot.check_snapshot()


async def test_reorder_at_todays_prices_without_what_is_not_sold_today(bot, campus):
    first = await paid_order(bot)
    await set_item(bot, c.TEA, out_of_stock_manual=True)
    await set_item(bot, c.snack_id(1), current_price=Decimal("12.00"))
    await bot.say("hi")
    await bot.tap("reorder")
    out = await bot.tap(f"re_{first.id}", kind="list")

    assert out[0]["text"] == "Alpha Cafe · Tea not available today\n2× Snack 01 ₹24\nTotal ₹24.58 incl. ₹0.58 payment fee"
    assert list((await bot.state()).cart_json["items"]) == [str(c.snack_id(1))]
    bot.check_snapshot()


async def test_reorder_with_nothing_available_goes_to_the_categories(bot, campus):
    first = await paid_order(bot)
    await set_item(bot, c.TEA, is_active=False)
    await set_item(bot, c.snack_id(1), out_of_stock_manual=True)
    await bot.say("hi")
    await bot.tap("reorder")
    out = await bot.tap(f"re_{first.id}", kind="list")

    assert out[0]["text"] == "Nothing from order #1 is available today.\nAlpha Cafe: pick a category"
    assert (await bot.state()).current_step == "awaiting_category"
    bot.check_snapshot()


async def test_reorder_from_a_shop_that_closed(bot, campus):
    first = await paid_order(bot)
    async with bot.session_factory() as s:
        await s.execute(update(Shop).where(Shop.id == c.ALPHA).values(is_accepting_orders=False))
        await s.commit()
    await bot.say("hi")
    await bot.tap("reorder")
    out = await bot.tap(f"re_{first.id}", kind="list")

    assert out == [{"to": PHONE, "kind": "buttons", "text": "Alpha Cafe is closed.",
                    "buttons": [{"id": "menu", "title": "Menu"}]}]
    bot.check_snapshot()


async def test_only_the_last_five_paid_orders_of_this_student(bot, campus):
    now = bot.now.astimezone(dt.timezone.utc)
    async with bot.session_factory() as s:
        for n, start in enumerate(("10:30", "10:45", "11:00", "11:15", "11:30", "11:45", "12:00")):
            hour, minute = map(int, start.split(":"))
            slot = SlotTime(dt.time(hour, minute), dt.time(hour, minute + 15) if minute < 45 else dt.time(hour + 1))
            phone = PHONE if n < 6 else "919800000999"   # the last one is someone else's
            result = await book_order(s, shop_id=c.ALPHA, slot=slot, phone=phone, cart={c.TEA: 1},
                                      now_utc=now + dt.timedelta(minutes=n))
            status = OrderStatus.cancelled if n == 5 else OrderStatus.picked_up   # cancelled: not offered
            await s.execute(update(Order).where(Order.id == result.order.id)
                            .values(status=status, created_at=now + dt.timedelta(minutes=n), paid_at=now))
            await s.commit()

    await bot.say("hi")
    out = await bot.tap("reorder")
    assert [r["title"] for r in out[0]["rows"]] == ["#5 Alpha Cafe", "#4 Alpha Cafe", "#3 Alpha Cafe",
                                                   "#2 Alpha Cafe", "#1 Alpha Cafe"]
    assert out[0]["rows"][0]["description"].startswith("15 Jan · Tea · ₹")
    # Someone else's order id is not accepted
    async with bot.session_factory() as s:
        other = (await s.execute(Order.__table__.select().where(Order.phone_number == "919800000999"))).first()
    assert await bot.tap(f"re_{other.id}", kind="list") == [{
        "to": PHONE, "kind": "buttons", "text": "Didn't get that. Tap an option below.",
        "buttons": [{"id": "menu", "title": "Menu"}]}]
