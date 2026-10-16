import logging
from dataclasses import dataclass

import httpx
from typing import List, Dict
from app.core.config import settings
from app.core.logging_utils import mask_phone
from app.services import whatsapp_window

logger = logging.getLogger("app.services.whatsapp")

# The only templates the app may send: UTILITY ones about an order the student placed
# (docs/whatsapp-templates.md). Never marketing. Kind -> setting holding the Meta-approved name.
UTILITY_TEMPLATES = {
    "order_ready": "WHATSAPP_TEMPLATE_ORDER_READY",
    "pickup_reminder": "WHATSAPP_TEMPLATE_PICKUP_REMINDER",
    "refund_started": "WHATSAPP_TEMPLATE_REFUND_STARTED",
    "refund_delayed": "WHATSAPP_TEMPLATE_REFUND_DELAYED",
    "order_cancelled_by_shop": "WHATSAPP_TEMPLATE_ORDER_CANCELLED_BY_SHOP",
}


@dataclass(frozen=True)
class Template:
    """An approved utility template and its body parameters {{1}}, {{2}}, ... in order."""
    kind: str
    params: tuple[str, ...]

    def __post_init__(self):
        if self.kind not in UTILITY_TEMPLATES:
            raise ValueError(f"Not an approved utility template: {self.kind}")
        # Meta refuses parameters with new lines, tabs or more than 4 spaces in a row
        object.__setattr__(self, "params", tuple(" ".join(str(p).split()) for p in self.params))

    @property
    def name(self) -> str:
        return getattr(settings, UTILITY_TEMPLATES[self.kind])


async def _log_sent(phone_number: str, kind: str) -> None:
    """Cost log row for a message Meta accepted (app/billing/wa_costs.py). Never raises."""
    from app.billing.wa_costs import record_outbound   # late: app.billing imports the models
    await record_outbound(phone_number, kind)


def _credentials_missing() -> bool:
    return (
        not settings.WHATSAPP_PHONE_NUMBER_ID
        or not settings.WHATSAPP_ACCESS_TOKEN
        or settings.WHATSAPP_PHONE_NUMBER_ID == "placeholder"
        or settings.WHATSAPP_ACCESS_TOKEN == "placeholder"
    )


async def send_order_whatsapp(order, text: str, template: Template | None = None) -> None:
    """
    Sends a WhatsApp message to the student who placed the order. Inside the 24-hour window
    (app/services/whatsapp_window.py) that is `text`; outside it, the approved `template`, or
    nothing when the message has none (free text would be refused).
    Orders without a phone number are logged and skipped; there is no fallback number.
    """
    if not order.phone_number:
        logger.error(f"Order {order.id} has no phone number; skipping WhatsApp message.")
        return
    from app.billing.wa_costs import about_shop   # late: app.billing imports the models
    with about_shop(getattr(order, "shop_id", None)):
        await _send_for_order(order, text, template)


async def _send_for_order(order, text: str, template: Template | None) -> None:
    if await whatsapp_window.in_service_window(order.phone_number):
        await send_whatsapp_message(order.phone_number, text)
    elif template is not None:
        await send_whatsapp_template(order.phone_number, template)
    else:
        logger.info(f"Order {order.id}: outside the 24-hour window and no template for this message; "
                    f"not sent to {mask_phone(order.phone_number)}.")


async def send_whatsapp_template(phone_number: str, template: Template) -> None:
    """Sends an approved utility template (billed by Meta, so only outside the 24-hour window)."""
    masked = mask_phone(phone_number)
    logger.debug(f"Outgoing WhatsApp template {template.name} to {masked}: {template.params}")
    clean_phone = phone_number.replace("+", "").replace(" ", "").replace("-", "").strip()

    if _credentials_missing():
        logger.warning(f"Meta WhatsApp credentials not configured. Mocking template to {masked}.")
        return

    url = f"https://graph.facebook.com/v20.0/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}",
        "Content-Type": "application/json"
    }
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": clean_phone,
        "type": "template",
        "template": {
            "name": template.name,
            "language": {"code": settings.WHATSAPP_TEMPLATE_LANGUAGE},
            "components": [{
                "type": "body",
                "parameters": [{"type": "text", "text": p} for p in template.params],
            }],
        },
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code not in (200, 201, 202):
                logger.error(f"Meta API failed status {resp.status_code} sending template {template.name} "
                             f"to {masked}: {resp.text}")
            else:
                logger.info(f"Sent WhatsApp template {template.name} to {masked}")
                await _log_sent(phone_number, "utility_template")
    except Exception as e:
        logger.error(f"Exception calling Meta API for template to {masked}: {e}", exc_info=True)


async def send_whatsapp_message(phone_number: str, text: str) -> None:
    """
    Sends a plain text WhatsApp message to the student using Meta's WhatsApp Cloud API.
    """
    masked = mask_phone(phone_number)
    logger.debug(f"Outgoing WhatsApp text to {masked}:\n{text}")

    clean_phone = phone_number.replace("+", "").replace(" ", "").replace("-", "").strip()

    if _credentials_missing():
        logger.warning(f"Meta WhatsApp credentials not configured. Mocking send to {masked}.")
        return

    url = f"https://graph.facebook.com/v20.0/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}",
        "Content-Type": "application/json"
    }
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": clean_phone,
        "type": "text",
        "text": {
            "body": text
        }
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code not in (200, 201, 202):
                logger.error(f"Meta API failed status {resp.status_code} sending to {masked}: {resp.text}")
            else:
                logger.info(f"Sent WhatsApp text message to {masked}")
                await _log_sent(phone_number, "service")
    except Exception as e:
        logger.error(f"Exception calling Meta API for {masked}: {e}", exc_info=True)


async def send_whatsapp_interactive_buttons(phone_number: str, body_text: str, buttons: List[Dict[str, str]]) -> None:
    """
    Sends an Interactive Button message (up to 3 buttons) via Meta WhatsApp Cloud API.
    buttons example: [{"id": "1", "title": "Regular ₹106"}, ...]
    """
    masked = mask_phone(phone_number)
    logger.debug(
        f"Outgoing WhatsApp buttons to {masked}:\n{body_text}\n"
        + "\n".join(f"  [BUTTON {b['id']}]: {b['title']}" for b in buttons)
    )

    clean_phone = phone_number.replace("+", "").replace(" ", "").replace("-", "").strip()

    if _credentials_missing():
        logger.warning(f"Meta WhatsApp credentials not configured. Mocking interactive buttons to {masked}.")
        return

    url = f"https://graph.facebook.com/v20.0/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}",
        "Content-Type": "application/json"
    }

    formatted_buttons = []
    for b in buttons:
        # Title limit is 20 chars in Meta API
        btn_title = b["title"][:20]
        formatted_buttons.append({
            "type": "reply",
            "reply": {
                "id": str(b["id"]),
                "title": btn_title
            }
        })

    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": clean_phone,
        "type": "interactive",
        "interactive": {
            "type": "button",
            "body": {"text": body_text},
            "action": {
                "buttons": formatted_buttons
            }
        }
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code not in (200, 201, 202):
                logger.error(f"Meta API failed status {resp.status_code} for {masked}: {resp.text}. Falling back to plain text.")
                fallback_lines = [body_text + "\n"]
                for b in buttons:
                    fallback_lines.append(f"{b['title']}")
                await send_whatsapp_message(phone_number, "\n".join(fallback_lines))
            else:
                logger.info(f"Sent WhatsApp interactive buttons to {masked}")
                await _log_sent(phone_number, "service")
    except Exception as e:
        logger.error(f"Exception calling Meta API for {masked}: {e}. Falling back to plain text.", exc_info=True)
        fallback_lines = [body_text + "\n"]
        for b in buttons:
            fallback_lines.append(f"{b['title']}")
        await send_whatsapp_message(phone_number, "\n".join(fallback_lines))


async def send_whatsapp_interactive_list(
    phone_number: str,
    body_text: str,
    button_label: str,
    rows: List[Dict[str, str]],
    section_title: str = "Options",
) -> None:
    """
    Sends an Interactive List message (up to 10 rows) via Meta WhatsApp Cloud API.
    rows example: [{"id": "1", "title": "Regular", "description": "₹106"}, ...]
    """
    masked = mask_phone(phone_number)
    logger.debug(
        f"Outgoing WhatsApp list to {masked}:\n{body_text}\n  [ACTION BUTTON]: {button_label}\n"
        + "\n".join(
            f"  * [{r['id']}] {r['title']}" + (f" ({r['description']})" if r.get('description') else "")
            for r in rows
        )
    )

    clean_phone = phone_number.replace("+", "").replace(" ", "").replace("-", "").strip()

    if _credentials_missing():
        logger.warning(f"Meta WhatsApp credentials not configured. Mocking interactive list to {masked}.")
        return

    url = f"https://graph.facebook.com/v20.0/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}",
        "Content-Type": "application/json"
    }

    formatted_rows = []
    for r in rows:
        row_obj = {
            "id": str(r["id"]),
            "title": str(r["title"])[:24]
        }
        if r.get("description"):
            row_obj["description"] = str(r["description"])[:72]
        formatted_rows.append(row_obj)

    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": clean_phone,
        "type": "interactive",
        "interactive": {
            "type": "list",
            "body": {"text": body_text},
            "action": {
                "button": button_label[:20],
                "sections": [
                    {
                        "title": section_title[:24],
                        "rows": formatted_rows
                    }
                ]
            }
        }
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code not in (200, 201, 202):
                logger.error(f"Meta API failed status {resp.status_code} for {masked}: {resp.text}. Falling back to plain text.")
                fallback_lines = [body_text + "\n"]
                for r in rows:
                    desc = f" - {r['description']}" if r.get("description") else ""
                    fallback_lines.append(f"{r['title']}{desc}")
                await send_whatsapp_message(phone_number, "\n".join(fallback_lines))
            else:
                logger.info(f"Sent WhatsApp interactive list to {masked}")
                await _log_sent(phone_number, "service")
    except Exception as e:
        logger.error(f"Exception calling Meta API for {masked}: {e}. Falling back to plain text.", exc_info=True)
        fallback_lines = [body_text + "\n"]
        for r in rows:
            desc = f" - {r['description']}" if r.get("description") else ""
            fallback_lines.append(f"{r['title']}{desc}")
        await send_whatsapp_message(phone_number, "\n".join(fallback_lines))
