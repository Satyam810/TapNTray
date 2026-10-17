"""
Replay harness for the WhatsApp bot (fixtures live in conftest.py).

Each test talks to the bot through POST /webhook/whatsapp, exactly like Meta does, then the
queued payload is processed by the background handler against the SQLite test DB. Outgoing
WhatsApp calls are recorded instead of sent. Time is frozen so slot lists are stable.

Patches are applied by identity: every module under app.* that holds a reference to the
original object gets the replacement. That keeps the harness independent of which module
the bot code lives in.

Transcripts are compared with JSON snapshots in tests/bot/snapshots/. To re-record after an
intended copy change: BOT_SNAPSHOT_UPDATE=1 pytest tests/bot

Besides the student's own messages, a transcript can include what the shop and Razorpay do
(vendor accept/reject, a payment webhook, a background job run), so a whole order can be
replayed. Every outgoing WhatsApp payload is checked against Meta's limits as it is recorded.
"""
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import sys
import uuid
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import selectinload

import app.api.webhook as webhook_module
from app.core.config import settings
from app.core.security import create_access_token
from app.models import AuditLog, ConversationState, Order, Staff

PHONE = "919876500001"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
SNAPSHOT_DIR = Path(__file__).parent / "snapshots"
# Random parts of mock Razorpay ids/links, masked before comparing with snapshots.
_RANDOM_IDS = [
    (re.compile(r"https://rzp\.io/i/mock_[0-9a-f]{8}"), "<payment-url>"),
    (re.compile(r"rfnd_mock_[0-9a-f]{12}"), "<refund-id>"),
    (re.compile(r"/orders/receipt/[0-9a-f-]{36}"), "/orders/receipt/<order-id>"),
    (re.compile(r"(?<![a-z])re_[0-9a-f-]{36}"), "re_<order-id>"),   # Reorder rows
]


# Meta WhatsApp Cloud API limits for what we send
MAX_TEXT, MAX_BODY, MAX_BUTTONS, MAX_BUTTON_TITLE = 4096, 1024, 3, 20
MAX_ROWS, MAX_ROW_TITLE, MAX_ROW_DESCRIPTION, MAX_LIST_BUTTON, MAX_SECTION_TITLE = 10, 24, 72, 20, 24


MAX_LINES = 3   # docs/bot-copy.md
BANNED_COPY = re.compile(r"\bRs\.|\bINR\b|please|kindly|reply 'hi'|we'll message you|sorry", re.IGNORECASE)


def check_copy_rules(message: dict) -> None:
    """docs/bot-copy.md: at most 3 lines, ₹ only via format_inr, no filler."""
    body = message["text"]
    assert len(body.split("\n")) <= MAX_LINES, ("more than 3 lines", body)
    assert not BANNED_COPY.search(body), ("banned copy", body)
    for b in message.get("buttons") or []:
        assert not BANNED_COPY.search(b["title"]), ("banned copy", b)
    for r in message.get("rows") or []:
        assert not BANNED_COPY.search(r["title"] + " " + (r.get("description") or "")), ("banned copy", r)


def check_whatsapp_limits(message: dict) -> None:
    check_copy_rules(message)
    kind = message["kind"]
    if kind in ("text", "order_message"):
        assert len(message["text"]) <= MAX_TEXT, message
        return
    assert len(message["text"]) <= MAX_BODY, ("body too long", len(message["text"]))
    if kind == "buttons":
        assert 1 <= len(message["buttons"]) <= MAX_BUTTONS, message["buttons"]
        for b in message["buttons"]:
            assert len(b["title"]) <= MAX_BUTTON_TITLE, ("button title too long", b["title"])
        assert len({b["id"] for b in message["buttons"]}) == len(message["buttons"]), "duplicate button ids"
    elif kind == "list":
        assert 1 <= len(message["rows"]) <= MAX_ROWS, len(message["rows"])
        assert len(message["button"]) <= MAX_LIST_BUTTON, message["button"]
        assert len(message.get("section") or "") <= MAX_SECTION_TITLE, message.get("section")
        for r in message["rows"]:
            assert len(r["title"]) <= MAX_ROW_TITLE, ("row title too long", r["title"])
            assert len(r.get("description") or "") <= MAX_ROW_DESCRIPTION, ("row description too long", r)
        assert len({r["id"] for r in message["rows"]}) == len(message["rows"]), "duplicate row ids"


def patch_everywhere(monkeypatch, original, replacement, packages=("app.",)):
    """Replace every module-level reference to `original` in the given packages."""
    for name, module in list(sys.modules.items()):
        if module is None or not name.startswith(packages):
            continue
        for attr, value in list(vars(module).items()):
            if value is original:
                monkeypatch.setattr(module, attr, replacement)


def make_frozen_datetime(moment: dt.datetime):
    class FrozenDatetime(dt.datetime):
        frozen = moment

        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return cls.frozen.astimezone(IST).replace(tzinfo=None)
            return cls.frozen.astimezone(tz)

    return FrozenDatetime


def ist(year, month, day, hour, minute=0) -> dt.datetime:
    return dt.datetime(year, month, day, hour, minute, tzinfo=IST)


# A weekday morning: today's slots from 10:30 onward are open.
DEFAULT_NOW = ist(2026, 1, 15, 10, 0)


def text_message(body: str) -> dict:
    return {"type": "text", "text": {"body": body}}


def button_reply(reply_id: str, title: str = "") -> dict:
    return {"type": "interactive", "interactive": {"type": "button_reply",
                                                   "button_reply": {"id": reply_id, "title": title}}}


def list_reply(reply_id: str, title: str = "") -> dict:
    return {"type": "interactive", "interactive": {"type": "list_reply",
                                                   "list_reply": {"id": reply_id, "title": title}}}


def whatsapp_payload(phone: str, message: dict | None) -> dict:
    value = {"statuses": [{"id": "wamid.status", "status": "delivered"}]}
    if message is not None:
        value = {"messages": [{"from": phone, "id": f"wamid.test.{uuid.uuid4().hex}", **message}]}
    return {"entry": [{"changes": [{"value": value}]}]}


class Bot:
    def __init__(self, client, session_factory, frozen_cls, request, razorpay=None):
        self.client = client
        self.session_factory = session_factory
        self.frozen_cls = frozen_cls
        self.request = request
        self.razorpay = razorpay
        self.outbox: list[dict] = []
        self.transcript: list[dict] = []
        self._staff_headers: dict = {}

    def _record(self, label: str, before: int) -> list[dict]:
        out = self.outbox[before:]
        for message in out:
            check_whatsapp_limits(message)
        recipients = [m["to"] for m in out]
        assert len(recipients) == len(set(recipients)), ("more than one message per step", label, out)
        self.transcript.append({"in": label, "out": out})
        return out

    # ── time ──
    def set_now(self, moment: dt.datetime):
        self.frozen_cls.frozen = moment

    @property
    def now(self) -> dt.datetime:
        return self.frozen_cls.frozen

    # ── conversation ──
    async def send(self, message: dict | None, label: str, phone: str = PHONE) -> list[dict]:
        before = len(self.outbox)
        queue = webhook_module.whatsapp_queue
        resp = await self.client.post("/webhook/whatsapp", json=whatsapp_payload(phone, message))
        assert resp.status_code == 200, resp.text
        while not queue.empty():
            payload = queue.get_nowait()
            await webhook_module.process_whatsapp_payload_background(payload)
        return self._record(label, before)

    async def say(self, *texts: str, phone: str = PHONE) -> list[dict]:
        out = []
        for text in texts:
            out = await self.send(text_message(text), text, phone)
        return out

    async def tap(self, reply_id: str, kind: str = "button") -> list[dict]:
        msg = button_reply(reply_id) if kind == "button" else list_reply(reply_id)
        return await self.send(msg, f"[{kind}] {reply_id}")

    def last_text(self) -> str:
        return self.outbox[-1]["text"]

    # ── the shop, Razorpay and the background jobs ──
    async def _headers_for_shop(self, shop_id) -> dict:
        if shop_id not in self._staff_headers:
            staff = Staff(id=uuid.uuid4(), shop_id=shop_id, username=f"staff{uuid.uuid4().hex[:6]}",
                          password_hash="not-used")
            await self.add(staff)
            token = create_access_token({"staff_id": str(staff.id), "shop_id": str(shop_id)})
            self._staff_headers[shop_id] = {"Authorization": f"Bearer {token}"}
        return self._staff_headers[shop_id]

    async def vendor(self, action: str, order: Order) -> dict:
        """The shop taps accept / reject / mark-ready / cancel on the dashboard."""
        before = len(self.outbox)
        resp = await self.client.post(f"/orders/{order.id}/{action}",
                                      headers=await self._headers_for_shop(order.shop_id))
        self._record(f"[shop {action}]", before)
        return {"status": resp.status_code, "body": resp.json()}

    async def pay(self, order: Order, payment_id: str = "pay_1", amount: Decimal | None = None,
                  event_id: str | None = None) -> dict:
        """Razorpay reports the student's payment (payment_link.paid webhook)."""
        fresh = await self.order(order.id)
        paise = int((amount or fresh.checkout_amount) * 100)
        body = {"event": "payment_link.paid", "payload": {
            "payment_link": {"entity": {"id": fresh.razorpay_payment_link_id, "reference_id": str(fresh.id)}},
            "payment": {"entity": {"id": payment_id, "amount": paise, "notes": {"order_id": str(fresh.id)}}},
        }}
        raw = json.dumps(body).encode()
        sig = hmac.new(settings.RAZORPAY_WEBHOOK_SECRET.encode(), raw, hashlib.sha256).hexdigest()
        before = len(self.outbox)
        resp = await self.client.post("/webhook/razorpay", content=raw, headers={
            "X-Razorpay-Signature": sig, "Content-Type": "application/json",
            "X-Razorpay-Event-Id": event_id or f"evt_{payment_id}"})
        self._record(f"[Razorpay: paid Rs. {paise / 100:.2f}]", before)
        return resp.json()

    async def run_job(self, name: str) -> int:
        """One run of a background job (app/jobs/orders.py) at the frozen time."""
        from app.jobs import orders as jobs
        before = len(self.outbox)
        changed = await getattr(jobs, name)(self.session_factory, self.now.astimezone(dt.timezone.utc))
        self._record(f"[job {name}]", before)
        return changed

    async def order(self, order_id) -> Order:
        async with self.session_factory() as s:
            return (await s.execute(select(Order).where(Order.id == order_id)
                                    .options(selectinload(Order.order_items)))).scalar_one()

    async def last_order(self, phone: str = PHONE) -> Order:
        async with self.session_factory() as s:
            return (await s.execute(select(Order).where(Order.phone_number == phone)
                                    .options(selectinload(Order.order_items))
                                    .order_by(Order.order_number.desc()))).scalars().first()

    async def fill_slot(self, shop_id, start: str, end: str, item_id, n: int = 1):
        """Other students take n spots in a slot (auto-accepted orders, not part of the transcript)."""
        from app.slots.booking import book_order
        from app.slots.engine import SlotTime
        slot = SlotTime(dt.time.fromisoformat(start), dt.time.fromisoformat(end))
        async with self.session_factory() as s:
            for _ in range(n):
                phone = f"91980{uuid.uuid4().int % 10**7:07d}"
                await book_order(s, shop_id=shop_id, slot=slot, phone=phone, cart={item_id: 1},
                                 now_utc=self.now.astimezone(dt.timezone.utc))
                await s.commit()

    # ── db ──
    async def state(self, phone: str = PHONE) -> ConversationState | None:
        async with self.session_factory() as s:
            return (await s.execute(
                select(ConversationState).where(ConversationState.phone_number == phone)
            )).scalar_one_or_none()

    async def all_states(self) -> list[ConversationState]:
        async with self.session_factory() as s:
            return list((await s.execute(select(ConversationState))).scalars().all())

    async def set_state_age(self, minutes: float, phone: str = PHONE):
        async with self.session_factory() as s:
            st = await s.get(ConversationState, phone)
            st.updated_at = self.now.astimezone(dt.timezone.utc) - dt.timedelta(minutes=minutes)
            await s.commit()

    async def orders(self) -> list[Order]:
        async with self.session_factory() as s:
            return list((await s.execute(
                select(Order).options(selectinload(Order.order_items), selectinload(Order.audit_logs))
                .order_by(Order.order_number)
            )).scalars().all())

    async def audit_actions(self) -> list[str]:
        async with self.session_factory() as s:
            return [a.action for a in (await s.execute(select(AuditLog))).scalars().all()]

    async def add(self, *objs):
        async with self.session_factory() as s:
            s.add_all(objs)
            await s.commit()

    # ── snapshot ──
    def check_snapshot(self):
        name = self.request.node.name
        path = SNAPSHOT_DIR / f"{name}.json"
        raw = json.dumps(self.transcript, ensure_ascii=False)
        for pattern, mask in _RANDOM_IDS:
            raw = pattern.sub(mask, raw)
        actual = json.loads(raw)
        if os.environ.get("BOT_SNAPSHOT_UPDATE") == "1":
            SNAPSHOT_DIR.mkdir(exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(actual, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
            return
        assert path.exists(), f"Missing snapshot {path.name}; record it with BOT_SNAPSHOT_UPDATE=1"
        with open(path, encoding="utf-8") as fh:
            expected = json.load(fh)
        assert len(actual) == len(expected), "transcript length changed"
        for i, (got, want) in enumerate(zip(actual, expected)):
            assert got == want, f"turn {i} ({want['in']!r}) differs"
