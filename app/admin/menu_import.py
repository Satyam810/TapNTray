"""
Menu import for one shop (docs/plans/admin-panel.md, "Menu import"): read a CSV or .xlsx file,
compare it with the shop's menu, and later apply that comparison in one transaction.

- Columns (header row, any order, any case): category, name, variant (optional), price.
- An item is the same item when name and variant match, ignoring case and outer spaces.
- Each row is new, a changed price, unchanged, or an error with its row number (as the
  spreadsheet shows it, so the header is row 1).
- The preview's hash covers the rows and the current prices they were compared with. Apply
  recomputes it and refuses (409) if the file or the menu changed since the preview.
.xlsx is read with the standard library (zip + XML), with size caps, so no new dependency.
"""
import csv
import hashlib
import io
import json
import re
import uuid
import zipfile
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Category, MenuItem

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 2000
MAX_UNZIPPED = 20 * 1024 * 1024
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
HEADERS = {
    "category": "category", "categories": "category",
    "name": "name", "item": "name", "item name": "name",
    "variant": "variant", "size": "variant",
    "price": "price", "price (inr)": "price", "price (₹)": "price", "rate": "price",
}
REQUIRED = ("category", "name", "price")
MAX_PRICE = Decimal("100000")


class ImportFileError(ValueError):
    """The file can't be read at all (wrong type, too big, no header)."""


@dataclass
class Row:
    row: int
    kind: str                     # new | changed | unchanged | error
    category: str = ""
    name: str = ""
    variant: str = ""
    price: str = ""
    old_price: str | None = None
    message: str | None = None
    item_id: str | None = None


# ── reading ──

def _col_index(ref: str) -> int:
    letters = re.match(r"[A-Z]+", ref or "")
    if not letters:
        return -1
    n = 0
    for ch in letters.group(0):
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _xlsx_rows(data: bytes) -> list[list[str]]:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ImportFileError("This isn't a valid .xlsx file.")
    with z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
            raise ImportFileError("The spreadsheet is too large once unpacked.")
        sheets = sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
        if not sheets:
            raise ImportFileError("The spreadsheet has no sheet.")
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(f"{NS}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{NS}t")))
        first = sorted(sheets, key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)))[0]
        rows: list[list[str]] = []
        for row in ET.fromstring(z.read(first)).iter(f"{NS}row"):
            cells: dict[int, str] = {}
            for i, c in enumerate(row.iter(f"{NS}c")):
                kind, v = c.attrib.get("t"), c.find(f"{NS}v")
                if kind == "inlineStr":
                    value = "".join(t.text or "" for t in c.iter(f"{NS}t"))
                else:
                    value = v.text if v is not None and v.text else ""
                    if kind == "s" and value.isdigit() and int(value) < len(shared):
                        value = shared[int(value)]
                index = _col_index(c.attrib.get("r", ""))
                cells[index if index >= 0 else i] = value
            rows.append([cells.get(i, "") for i in range(max(cells) + 1)] if cells else [])
            if len(rows) > MAX_ROWS + 1:
                raise ImportFileError(f"At most {MAX_ROWS} rows.")
        return rows


def _csv_rows(data: bytes) -> list[list[str]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ImportFileError("Save the CSV as UTF-8 and try again.")
    rows = list(csv.reader(io.StringIO(text)))
    if len(rows) > MAX_ROWS + 1:
        raise ImportFileError(f"At most {MAX_ROWS} rows.")
    return rows


def read_rows(filename: str, data: bytes) -> list[list[str]]:
    if len(data) > MAX_BYTES:
        raise ImportFileError("The file is larger than 2 MB.")
    name = (filename or "").lower()
    if name.endswith(".xlsx"):
        return _xlsx_rows(data)
    if name.endswith(".csv"):
        return _csv_rows(data)
    raise ImportFileError("Upload a .csv or .xlsx file.")


# ── comparing ──

def _key(name: str, variant: str | None) -> tuple[str, str]:
    return name.strip().lower(), (variant or "").strip().lower()


def _price(text: str) -> Decimal | None:
    clean = str(text).replace("₹", "").replace(",", "").strip()
    try:
        value = Decimal(clean)
    except InvalidOperation:
        return None
    if not value.is_finite() or value <= 0 or value >= MAX_PRICE:
        return None
    rounded = value.quantize(Decimal("0.01"))
    return rounded if rounded == value else None


def _columns(header: list[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for i, raw in enumerate(header):
        field = HEADERS.get(" ".join(str(raw).strip().lower().split()))
        if field and field not in found:
            found[field] = i
    missing = [c for c in REQUIRED if c not in found]
    if missing:
        raise ImportFileError(f"Missing column(s): {', '.join(missing)}. The first row must name the columns.")
    return found


async def compare(db: AsyncSession, shop_id: uuid.UUID, rows: list[list[str]]) -> dict:
    if not rows or not any(str(c).strip() for c in rows[0]):
        raise ImportFileError("The file is empty.")
    cols = _columns(rows[0])
    existing: dict[tuple[str, str], list[MenuItem]] = {}
    for item in (await db.execute(select(MenuItem).where(MenuItem.shop_id == shop_id))).scalars():
        existing.setdefault(_key(item.name, item.variant), []).append(item)

    out: list[Row] = []
    seen: dict[tuple[str, str], int] = {}
    for number, raw in enumerate(rows[1:], start=2):
        cell = lambda f: str(raw[cols[f]]).strip() if f in cols and cols[f] < len(raw) else ""  # noqa: E731
        category, name, variant, price_text = cell("category"), cell("name"), cell("variant"), cell("price")
        if not any((category, name, variant, price_text)):
            continue
        row = Row(number, "error", category, name, variant, price_text)
        price = _price(price_text)
        key = _key(name, variant)
        if not name or len(name) > 100:
            row.message = "Name is empty or longer than 100 characters."
        elif not category or len(category) > 100:
            row.message = "Category is empty or longer than 100 characters."
        elif len(variant) > 40:
            row.message = "Variant is longer than 40 characters."
        elif price is None:
            row.message = "Price must be a number above 0 with at most 2 decimals."
        elif key in seen:
            row.message = f"Same item as row {seen[key]}."
        elif len(existing.get(key, [])) > 1:
            row.message = "Matches more than one item in the menu. Fix the duplicates first."
        else:
            seen[key] = number
            row.price = f"{price:.2f}"
            match = existing.get(key, [None])[0]
            if match is None:
                row.kind = "new"
            else:
                row.item_id, row.old_price = str(match.id), f"{match.current_price:.2f}"
                row.kind = "unchanged" if match.current_price == price else "changed"
        out.append(row)

    summary = {"new": 0, "changed": 0, "unchanged": 0, "errors": 0}
    for r in out:
        summary["errors" if r.kind == "error" else r.kind] += 1
    digest = hashlib.sha256(json.dumps([asdict(r) for r in out], sort_keys=True).encode()).hexdigest()
    return {"hash": digest, "summary": summary, "rows": [asdict(r) for r in out]}


async def apply(db: AsyncSession, scope, diff: dict) -> dict:
    """Creates categories and items, updates prices. Records menu history through the scope. No commit."""
    categories = {c.name.strip().lower(): c for c in (await db.execute(
        select(Category).where(Category.shop_id == scope.shop_id))).scalars()}
    last = await db.scalar(select(func.max(Category.display_order)).where(Category.shop_id == scope.shop_id))
    position = (last + 1) if last is not None else 0
    created = updated = 0
    for row in diff["rows"]:
        if row["kind"] == "new":
            category = categories.get(row["category"].lower())
            if category is None:
                category = Category(id=uuid.uuid4(), shop_id=scope.shop_id, name=row["category"],
                                    display_order=position)
                position += 1
                categories[row["category"].lower()] = category
                db.add(category)
                await db.flush()
                scope.record(db, field="created", old=None, new=category.name, category=category)
            item = MenuItem(id=uuid.uuid4(), shop_id=scope.shop_id, category_id=category.id, name=row["name"],
                            variant=row["variant"] or None, current_price=Decimal(row["price"]))
            db.add(item)
            await db.flush()
            scope.record(db, field="created", old=None, new=row["price"], item=item)
            created += 1
        elif row["kind"] == "changed":
            item = await db.get(MenuItem, uuid.UUID(row["item_id"]), with_for_update=True)
            scope.record(db, field="price", old=item.current_price, new=Decimal(row["price"]), item=item)
            item.current_price = Decimal(row["price"])
            updated += 1
    return {"created": created, "updated": updated}
