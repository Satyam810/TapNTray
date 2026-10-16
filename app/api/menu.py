"""
Vendor menu API (docs/plans/vendor-dashboard-api.md section 2): categories, items, out of stock
today, bulk changes, menu check and change history. Always the staff member's own shop
(staff.shop_id); an item or category of another shop answers 404, like one that doesn't exist.
Orders keep order_items.price_at_order_time, so nothing here changes an existing order.
"""
import uuid
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete as sa_delete, exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_staff
from app.core.database import get_db
from app.menu import history
from app.menu.stock import BadStockTime, available, back_at, describe, in_stock, stock_label, stock_state
from app.models import Category, ItemSlotOverride, MenuChange, MenuItem, OrderItem, Staff
from app.schemas.menu import (
    ActiveChange, BulkPrice, BulkStock, CategoryCreate, CategoryOrder, CategoryResponse, CategoryUpdate, MenuCheck,
    MenuItemCreate, MenuItemResponse, MenuItemUpdate, MenuProblem, MenuWarning, StockChange,
)

router = APIRouter(prefix="/menu", tags=["Menu"])

SHOWN_NAME_MAX = 24
PAISA = Decimal("0.01")

# Item attribute -> name of the field in the change history
HISTORY_FIELDS = {
    "name": "name",
    "display_name": "display_name",
    "variant": "variant",
    "current_price": "price",
    "category_id": "category",
    "is_active": "active",
    "prep_time_minutes": "prep_time_minutes",
    "default_slot_capacity": "slot_capacity",
    "refund_eligible_after_prep": "refund_after_prep",
}


@router.get("/public/search")
async def public_search_menu(
    q: str = "",
    db: AsyncSession = Depends(get_db)
):
    """
    Public menu search endpoint for landing page visitors.
    Returns sellable menu items matching search query 'q' along with outlet shop name.
    """
    if not q or len(q.strip()) < 2:
        return []

    search_term = f"%{q.strip()}%"
    stmt = (
        select(MenuItem)
        .options(selectinload(MenuItem.shop))
        .where(
            available(),
            MenuItem.name.ilike(search_term)
        )
        .limit(25)
    )
    results = (await db.execute(stmt)).scalars().all()

    return [
        {
            "id": str(item.id),
            "name": item.name,
            "price": float(item.current_price),
            "prep_time": item.prep_time_minutes,
            "shop_name": item.shop.name if item.shop else "Campus Outlet"
        }
        for item in results
    ]


# ── helpers ──

def _not_found(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


async def _own_item(db: AsyncSession, staff: Staff, item_id: UUID) -> MenuItem:
    item = await db.get(MenuItem, item_id)
    if item is None or item.shop_id != staff.shop_id:
        raise _not_found("Menu item")
    return item


async def _own_items(db: AsyncSession, staff: Staff, item_ids: list[UUID], *, lock: bool = False) -> list[MenuItem]:
    """All the given items of the staff's shop; 404 if any is missing or belongs to another shop."""
    ids = list(dict.fromkeys(item_ids))
    stmt = select(MenuItem).where(MenuItem.id.in_(ids), MenuItem.shop_id == staff.shop_id).order_by(MenuItem.name)
    if lock:
        stmt = stmt.with_for_update()
    items = (await db.execute(stmt.execution_options(populate_existing=True))).scalars().all()
    if len(items) != len(ids):
        raise _not_found("Menu item")
    return list(items)


async def _own_category(db: AsyncSession, staff: Staff, category_id: UUID) -> Category:
    category = await db.get(Category, category_id)
    if category is None or category.shop_id != staff.shop_id:
        raise _not_found("Category")
    return category


async def _category_name(db: AsyncSession, category_id: UUID | None) -> str | None:
    return None if category_id is None else await db.scalar(select(Category.name).where(Category.id == category_id))


def _same_item_key(name: str, variant: str | None) -> tuple[str, str]:
    return name.strip().lower(), (variant or "").strip().lower()


async def _duplicate_warnings(db: AsyncSession, item: MenuItem) -> list[MenuWarning]:
    """Another item of the shop with the same name and variant (any case): a warning, not an error."""
    others = (await db.execute(
        select(MenuItem.id, MenuItem.name, MenuItem.variant)
        .where(MenuItem.shop_id == item.shop_id, MenuItem.id != item.id,
               func.lower(MenuItem.name) == item.name.strip().lower())
    )).all()
    key = _same_item_key(item.name, item.variant)
    same = [i for i, name, variant in others if _same_item_key(name, variant) == key]
    if not same:
        return []
    label = f"{item.name} ({item.variant})" if item.variant else item.name
    return [MenuWarning(code="duplicate_name", message=f'Another item is already called "{label}".',
                        item_ids=same)]


def _item_out(item: MenuItem, warnings: list[MenuWarning] | None = None) -> MenuItemResponse:
    return MenuItemResponse(
        id=item.id, shop_id=item.shop_id, category_id=item.category_id, name=item.name,
        display_name=item.display_name, variant=item.variant, current_price=item.current_price,
        is_active=item.is_active, in_stock=in_stock(item), back_at=back_at(item), stock_label=stock_label(item),
        prep_time_minutes=item.prep_time_minutes, default_slot_capacity=item.default_slot_capacity,
        refund_eligible_after_prep=item.refund_eligible_after_prep, created_at=item.created_at,
        updated_at=item.updated_at, warnings=warnings or [],
    )


async def _reloaded(db: AsyncSession, item_ids: list[UUID]) -> list[MenuItemResponse]:
    """The items as saved, in one query (bulk routes)."""
    items = (await db.execute(
        select(MenuItem).where(MenuItem.id.in_(item_ids)).order_by(MenuItem.name)
        .execution_options(populate_existing=True)
    )).scalars().all()
    return [_item_out(item) for item in items]


async def _refreshed(db: AsyncSession, item: MenuItem, warnings=None) -> MenuItemResponse:
    await db.refresh(item)
    return _item_out(item, warnings)


async def _set_field(db: AsyncSession, staff: Staff, item: MenuItem, attr: str, value) -> None:
    old = getattr(item, attr)
    if attr == "category_id":
        old_log, new_log = await _category_name(db, old), await _category_name(db, value)
    else:
        old_log, new_log = old, value
    history.record(db, shop_id=item.shop_id, staff_id=staff.id, field=HISTORY_FIELDS[attr],
                   old=old_log, new=new_log, item=item)
    setattr(item, attr, value)


def _set_stock(db: AsyncSession, staff: Staff, item: MenuItem, state) -> None:
    old = describe(item.out_of_stock_until, item.out_of_stock_manual) if not in_stock(item) else "in stock"
    item.out_of_stock_until, item.out_of_stock_manual = state.until, state.manual
    history.record(db, shop_id=item.shop_id, staff_id=staff.id, field="stock",
                   old=old, new=describe(state.until, state.manual), item=item)


async def _stock_state_or_422(db: AsyncSession, staff: Staff, payload):
    try:
        return await stock_state(db, staff.shop_id, payload.mode, payload.until)
    except BadStockTime as err:
        raise HTTPException(status_code=422, detail=str(err))


# ── categories ──

def _category_conflict() -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A category with this name already exists")


async def _category_name_taken(db: AsyncSession, shop_id: UUID, name: str, except_id: UUID | None = None) -> bool:
    stmt = select(Category.id).where(Category.shop_id == shop_id, func.lower(Category.name) == name.lower())
    if except_id is not None:
        stmt = stmt.where(Category.id != except_id)
    return (await db.scalar(stmt)) is not None


async def _category_out(db: AsyncSession, category: Category) -> CategoryResponse:
    count = await db.scalar(select(func.count(MenuItem.id)).where(MenuItem.category_id == category.id))
    return CategoryResponse(id=category.id, name=category.name, display_order=category.display_order,
                            is_active=category.is_active, item_count=count or 0)


@router.get("/categories", response_model=list[CategoryResponse])
async def list_categories(staff: Staff = Depends(get_current_staff), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(
        select(Category, func.count(MenuItem.id))
        .outerjoin(MenuItem, MenuItem.category_id == Category.id)
        .where(Category.shop_id == staff.shop_id)
        .group_by(Category.id)
        .order_by(Category.display_order, Category.name)
    )).all()
    return [CategoryResponse(id=c.id, name=c.name, display_order=c.display_order, is_active=c.is_active,
                             item_count=n) for c, n in rows]


@router.post("/categories", response_model=CategoryResponse, status_code=status.HTTP_201_CREATED)
async def create_category(payload: CategoryCreate, staff: Staff = Depends(get_current_staff),
                          db: AsyncSession = Depends(get_db)):
    if await _category_name_taken(db, staff.shop_id, payload.name):
        raise _category_conflict()
    last = await db.scalar(select(func.max(Category.display_order)).where(Category.shop_id == staff.shop_id))
    category = Category(id=uuid.uuid4(), shop_id=staff.shop_id, name=payload.name,
                        display_order=(last + 1) if last is not None else 0)
    db.add(category)
    try:
        # The history row points at the category, and the ORM has no relationship between them to
        # order the INSERTs by, so the category goes in first.
        await db.flush()
        history.record(db, shop_id=staff.shop_id, staff_id=staff.id, field="created", old=None, new=payload.name,
                       category=category)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise _category_conflict()
    return await _category_out(db, category)


@router.put("/categories/order", response_model=list[CategoryResponse])
async def reorder_categories(payload: CategoryOrder, staff: Staff = Depends(get_current_staff),
                             db: AsyncSession = Depends(get_db)):
    """`ids` must list every category of the shop exactly once, in the new order."""
    categories = {c.id: c for c in (await db.execute(
        select(Category).where(Category.shop_id == staff.shop_id))).scalars()}
    if not set(payload.ids) <= set(categories):
        raise _not_found("Category")
    if len(payload.ids) != len(set(payload.ids)) or set(payload.ids) != set(categories):
        raise HTTPException(status_code=422,
                            detail="List every category of your shop exactly once")
    for position, category_id in enumerate(payload.ids):
        category = categories[category_id]
        history.record(db, shop_id=staff.shop_id, staff_id=staff.id, field="position",
                       old=category.display_order, new=position, category=category)
        category.display_order = position
    await db.commit()
    return await list_categories(staff, db)


@router.patch("/categories/{category_id}", response_model=CategoryResponse)
async def update_category(category_id: UUID, payload: CategoryUpdate, staff: Staff = Depends(get_current_staff),
                          db: AsyncSession = Depends(get_db)):
    """Rename, or hide / show (a hidden category and its items don't appear in the bot)."""
    category = await _own_category(db, staff, category_id)
    if payload.name is not None and payload.name != category.name:
        if await _category_name_taken(db, staff.shop_id, payload.name, except_id=category.id):
            raise _category_conflict()
        history.record(db, shop_id=staff.shop_id, staff_id=staff.id, field="name", old=category.name,
                       new=payload.name, category=category)
        category.name = payload.name
    if payload.is_active is not None:
        history.record(db, shop_id=staff.shop_id, staff_id=staff.id, field="active", old=category.is_active,
                       new=payload.is_active, category=category)
        category.is_active = payload.is_active
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise _category_conflict()
    return await _category_out(db, category)


# ── items ──

@router.get("", response_model=list[MenuItemResponse])
async def get_menu_items(staff: Staff = Depends(get_current_staff), db: AsyncSession = Depends(get_db)):
    """All menu items of the staff's shop, inactive and out of stock ones too."""
    items = (await db.execute(
        select(MenuItem).where(MenuItem.shop_id == staff.shop_id).order_by(MenuItem.name, MenuItem.variant)
    )).scalars().all()
    return [_item_out(item) for item in items]


@router.post("", response_model=MenuItemResponse, status_code=status.HTTP_201_CREATED)
async def create_menu_item(payload: MenuItemCreate, staff: Staff = Depends(get_current_staff),
                           db: AsyncSession = Depends(get_db)):
    if payload.category_id is not None:
        await _own_category(db, staff, payload.category_id)
    item = MenuItem(id=uuid.uuid4(), shop_id=staff.shop_id, **payload.model_dump())
    db.add(item)
    await db.flush()
    history.record(db, shop_id=staff.shop_id, staff_id=staff.id, field="created", old=None,
                   new=f"{item.current_price:.2f}", item=item)
    warnings = await _duplicate_warnings(db, item)
    await db.commit()
    return await _refreshed(db, item, warnings)


@router.get("/check", response_model=MenuCheck)
async def check_menu(staff: Staff = Depends(get_current_staff), db: AsyncSession = Depends(get_db)):
    """Problems in the active menu: zero prices, duplicates, one item at two prices, names too long for WhatsApp."""
    items = (await db.execute(
        select(MenuItem).where(MenuItem.shop_id == staff.shop_id, MenuItem.is_active.is_(True))
        .order_by(MenuItem.name, MenuItem.variant)
    )).scalars().all()
    problems: list[MenuProblem] = []

    zero = [i for i in items if i.current_price <= 0]
    if zero:
        problems.append(MenuProblem(code="zero_price", message=f"{len(zero)} item(s) have no price.",
                                    item_ids=[i.id for i in zero]))

    groups: dict[tuple[str, str], list[MenuItem]] = {}
    for item in items:
        groups.setdefault(_same_item_key(item.name, item.variant), []).append(item)
    for group in groups.values():
        if len(group) < 2:
            continue
        first = group[0]
        label = f"{first.name} ({first.variant})" if first.variant else first.name
        ids = [i.id for i in group]
        problems.append(MenuProblem(code="duplicate", message=f'"{label}" is listed {len(group)} times.',
                                    item_ids=ids))
        prices = sorted({i.current_price for i in group})
        if len(prices) > 1:
            shown = ", ".join(f"₹{p:.2f}" for p in prices)
            problems.append(MenuProblem(code="price_mismatch", message=f'"{label}" has different prices: {shown}.',
                                        item_ids=ids))

    long = [i for i in items if not i.display_name and len(i.name) > SHOWN_NAME_MAX]
    if long:
        problems.append(MenuProblem(
            code="long_name", item_ids=[i.id for i in long],
            message=f"{len(long)} name(s) are longer than {SHOWN_NAME_MAX} characters and get cut in WhatsApp. "
                    "Add a short name."))
    return MenuCheck(ok=not problems, problems=problems)


@router.get("/history")
async def get_history(limit: int = Query(50, ge=1, le=200), staff: Staff = Depends(get_current_staff),
                      db: AsyncSession = Depends(get_db)):
    """Menu changes, newest first: who, when, what, old -> new."""
    rows = (await db.execute(
        select(MenuChange, Staff.username)
        .outerjoin(Staff, Staff.id == MenuChange.staff_id)
        .where(MenuChange.shop_id == staff.shop_id)
        .order_by(MenuChange.created_at.desc(), MenuChange.id)
        .limit(limit)
    )).all()
    return [
        {"at": change.created_at, "staff": username, "subject": change.subject,
         "item_id": change.menu_item_id, "category_id": change.category_id,
         "field": change.field, "old": change.old_value, "new": change.new_value}
        for change, username in rows
    ]


@router.post("/bulk/price", response_model=list[MenuItemResponse])
async def bulk_price(payload: BulkPrice, staff: Staff = Depends(get_current_staff),
                     db: AsyncSession = Depends(get_db)):
    """All or nothing: if any new price would be 0 or less, nothing changes (422)."""
    items = await _own_items(db, staff, payload.item_ids, lock=True)
    new_prices = {}
    for item in items:
        if payload.amount is not None:
            price = item.current_price + payload.amount
        else:
            price = item.current_price * (1 + payload.percent / 100)
        new_prices[item.id] = price.quantize(PAISA, rounding=ROUND_HALF_UP)
    bad = [i.name for i in items if new_prices[i.id] <= 0]
    if bad:
        await db.rollback()
        raise HTTPException(status_code=422,
                            detail=f"Price would be ₹0 or less for: {', '.join(bad)}")
    for item in items:
        await _set_field(db, staff, item, "current_price", new_prices[item.id])
    await db.commit()
    return await _reloaded(db, [item.id for item in items])


@router.post("/bulk/stock", response_model=list[MenuItemResponse])
async def bulk_stock(payload: BulkStock, staff: Staff = Depends(get_current_staff),
                     db: AsyncSession = Depends(get_db)):
    items = await _own_items(db, staff, payload.item_ids)
    state = await _stock_state_or_422(db, staff, payload)
    for item in items:
        _set_stock(db, staff, item, state)
    await db.commit()
    return await _reloaded(db, [item.id for item in items])


@router.put("/{item_id}", response_model=MenuItemResponse)
async def update_menu_item(item_id: UUID, payload: MenuItemUpdate, staff: Staff = Depends(get_current_staff),
                           db: AsyncSession = Depends(get_db)):
    """Edit any field; `category_id` moves the item. Each changed field goes to the history."""
    item = await _own_item(db, staff, item_id)
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("category_id") is not None:
        await _own_category(db, staff, changes["category_id"])
    for attr, value in changes.items():
        await _set_field(db, staff, item, attr, value)
    await db.flush()
    warnings = await _duplicate_warnings(db, item) if {"name", "variant"} & changes.keys() else []
    await db.commit()
    return await _refreshed(db, item, warnings)


@router.put("/{item_id}/stock", response_model=MenuItemResponse)
async def set_stock(item_id: UUID, payload: StockChange, staff: Staff = Depends(get_current_staff),
                    db: AsyncSession = Depends(get_db)):
    """Out of stock for 1 hour, until tomorrow's opening, until a time, or until turned on; or back now.
    Sending it again changes the time (app/menu/stock.py)."""
    item = await _own_item(db, staff, item_id)
    _set_stock(db, staff, item, await _stock_state_or_422(db, staff, payload))
    await db.commit()
    return await _refreshed(db, item)


@router.post("/{item_id}/active", response_model=MenuItemResponse)
async def set_active(item_id: UUID, payload: ActiveChange, staff: Staff = Depends(get_current_staff),
                     db: AsyncSession = Depends(get_db)):
    item = await _own_item(db, staff, item_id)
    await _set_field(db, staff, item, "is_active", payload.active)
    await db.commit()
    return await _refreshed(db, item)


@router.delete("/{item_id}")
async def delete_menu_item(item_id: UUID, staff: Staff = Depends(get_current_staff),
                           db: AsyncSession = Depends(get_db)):
    """Deletes an item that was never ordered; an item with orders is made inactive instead."""
    item = await _own_item(db, staff, item_id)
    ordered = await db.scalar(select(exists().where(OrderItem.menu_item_id == item.id)))
    if ordered:
        await _set_field(db, staff, item, "is_active", False)
        await db.commit()
        return {"id": str(item_id), "action": "deactivated",
                "message": "Menu item has order history. Soft-deactivated (hidden from customers)."}

    history.record(db, shop_id=staff.shop_id, staff_id=staff.id, field="deleted", old=item.name, new=None,
                   subject=item.name)
    # Plain DELETEs: the ORM would lazy-load the item's relationships, which async sessions can't do
    await db.execute(sa_delete(ItemSlotOverride).where(ItemSlotOverride.menu_item_id == item.id))
    await db.execute(sa_delete(MenuItem).where(MenuItem.id == item.id))
    await db.commit()
    return {"id": str(item_id), "action": "deleted", "message": "Menu item permanently deleted."}
