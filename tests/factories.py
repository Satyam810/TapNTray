import json
import secrets
import uuid
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

import bcrypt
import pyotp

from app.core.security import create_access_token
from app.models import (
    AdminUser, Area, MenuItem, Order, OrderItem, OrderStatus, Shop, ShopOpeningHours, Staff, SubArea,
)

# Cheap bcrypt cost for fixtures only; the app itself uses the library default.
_FAST_SALT_ROUNDS = 4


def fast_hash(value: str) -> str:
    return bcrypt.hashpw(value.encode(), bcrypt.gensalt(rounds=_FAST_SALT_ROUNDS)).decode()


class Factory:
    def __init__(self, session):
        self.session = session

    async def _save(self, *objs):
        self.session.add_all(objs)
        await self.session.commit()
        return objs[0] if len(objs) == 1 else objs

    async def shop(self, name: str = "Test Canteen", hours: bool = True) -> Shop:
        """A shop open 09:00-17:00 every day; hours=False leaves it without hours (closed online)."""
        area = Area(id=uuid.uuid4(), name=f"Area {uuid.uuid4().hex[:6]}")
        sub_area = SubArea(id=uuid.uuid4(), area_id=area.id, name="Block A")
        shop = Shop(id=uuid.uuid4(), sub_area_id=sub_area.id, name=name)
        await self._save(area, sub_area, shop)
        if hours:   # after the shop: no ORM relationship orders these INSERTs
            await self._save(*[ShopOpeningHours(shop_id=shop.id, weekday=d, opens_at=time(9), closes_at=time(17))
                               for d in range(7)])
        return shop

    async def staff(self, shop: Shop, username: str | None = None, password: str = "staff-pass") -> Staff:
        staff = Staff(
            id=uuid.uuid4(),
            shop_id=shop.id,
            username=username or f"staff{uuid.uuid4().hex[:6]}",
            password_hash=fast_hash(password),
        )
        return await self._save(staff)

    def staff_headers(self, staff: Staff) -> dict:
        token = create_access_token({"staff_id": str(staff.id), "shop_id": str(staff.shop_id)})
        return {"Authorization": f"Bearer {token}"}

    async def menu_item(self, shop: Shop, name: str = "Veg Thali", price: str = "80.00",
                        slot_capacity: int | None = None) -> MenuItem:
        item = MenuItem(
            id=uuid.uuid4(),
            shop_id=shop.id,
            name=name,
            current_price=Decimal(price),
            default_slot_capacity=slot_capacity,
        )
        return await self._save(item)

    async def order(
        self,
        shop: Shop,
        item: MenuItem,
        status: OrderStatus = OrderStatus.confirmed,
        qty: int = 1,
        phone: str | None = "+919876500001",
        scheduled_days_ahead: int | None = None,
        slot: tuple[str, str] | None = None,
        checkout_amount: str | None = "82.00",
    ) -> Order:
        order = Order(
            id=uuid.uuid4(),
            student_reg_no="PLACEHOLDER_REG_NO",
            phone_number=phone,
            shop_id=shop.id,
            status=status,
            order_number=1,
            pickup_token=secrets.token_urlsafe(32),
            checkout_amount=Decimal(checkout_amount) if checkout_amount else None,
            razorpay_payment_link_id=f"plink_mock_{uuid.uuid4().hex[:12]}",
        )
        if scheduled_days_ahead is not None:
            day = datetime.now(timezone(timedelta(hours=5, minutes=30))).date() + timedelta(days=scheduled_days_ahead)
            order.scheduled_date = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
        if slot:
            order.scheduled_slot_start, order.scheduled_slot_end = slot
        order_item = OrderItem(
            id=uuid.uuid4(),
            order_id=order.id,
            menu_item_id=item.id,
            qty=qty,
            price_at_order_time=item.current_price,
        )
        await self._save(order, order_item)
        return order

    async def admin(self, username: str = "root", password: str = "admin-pass",
                    master_pin: str = "246810", phone: str | None = None) -> tuple[AdminUser, pyotp.TOTP]:
        totp_secret = pyotp.random_base32()
        admin = AdminUser(
            id=uuid.uuid4(),
            username=username,
            password_hash=fast_hash(password),
            master_pin_hash=fast_hash(master_pin),
            totp_secret=totp_secret,
            recovery_codes_hash=json.dumps([]),
            admin_phone=phone,
        )
        await self._save(admin)
        return admin, pyotp.TOTP(totp_secret)

    def admin_headers(self, admin: AdminUser) -> dict:
        token = create_access_token({"admin_id": str(admin.id), "is_admin": True, "role": admin.role})
        return {"Authorization": f"Bearer {token}"}
