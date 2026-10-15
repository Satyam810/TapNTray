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
"""
import datetime as dt
import json
import os
import re
import sys
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import selectinload

import app.api.webhook as webhook_module
from app.models import AuditLog, ConversationState, Order

PHONE = "919876500001"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
SNAPSHOT_DIR = Path(__file__).parent / "snapshots"
# Random parts of mock Razorpay ids/links, masked before comparing with snapshots.
_RANDOM_IDS = [
    (re.compile(r"https://rzp\.io/i/mock_[0-9a-f]{8}"), "<payment-url>"),
    (re.compile(r"rfnd_mock_[0-9a-f]{12}"), "<refund-id>"),
]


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
    def __init__(self, client, session_factory, frozen_cls, request):
        self.client = client
        self.session_factory = session_factory
        self.frozen_cls = frozen_cls
        self.request = request
        self.outbox: list[dict] = []
        self.transcript: list[dict] = []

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
        out = self.outbox[before:]
        self.transcript.append({"in": label, "out": out})
        return out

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
