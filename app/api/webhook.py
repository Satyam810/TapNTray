"""
WhatsApp Cloud API webhook: Meta's verification handshake and incoming messages.

Incoming messages are acknowledged at once and queued; whatsapp_queue_worker hands each
payload to the bot (app/bot/dispatcher.py). The Razorpay webhook is in app/api/razorpay_webhook.py.
"""
import asyncio
import hashlib
import hmac
import logging

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse

from app.bot.dispatcher import process_whatsapp_payload_background
from app.bot.parsing import parse_whatsapp_payload
from app.core.config import is_placeholder_value, settings

logger = logging.getLogger("app.api.webhook")

router = APIRouter(prefix="/webhook", tags=["Webhook"])

processed_message_ids = set()


def deduplicate_message(msg_id: str) -> bool:
    if not msg_id:
        return False
    if msg_id in processed_message_ids:
        return True
    if len(processed_message_ids) > 10000:
        processed_message_ids.clear()
    processed_message_ids.add(msg_id)
    return False


@router.get("/whatsapp")
async def verify_whatsapp_webhook(
    mode: str = Query(None, alias="hub.mode"),
    token: str = Query(None, alias="hub.verify_token"),
    challenge: str = Query(None, alias="hub.challenge")
):
    if mode == "subscribe" and token == settings.WHATSAPP_WEBHOOK_VERIFY_TOKEN:
        logger.info("Webhook verified successfully by Meta.")
        return PlainTextResponse(content=challenge)

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Verification token mismatch"
    )


whatsapp_queue = None


async def whatsapp_queue_worker():
    while True:
        try:
            if whatsapp_queue is None:
                await asyncio.sleep(1)
                continue
            payload = await whatsapp_queue.get()
            await process_whatsapp_payload_background(payload)
            whatsapp_queue.task_done()
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Error processing webhook from queue: {e}")
            await asyncio.sleep(1)


def verify_whatsapp_signature(body: bytes, signature_header: str | None) -> bool:
    """
    Checks Meta's X-Hub-Signature-256 header: "sha256=" + HMAC-SHA256(app secret, raw body).
    """
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(
        settings.WHATSAPP_APP_SECRET.encode("utf-8"),
        body,
        hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected.encode("utf-8"), signature_header.encode("utf-8"))


@router.post("/whatsapp")
async def whatsapp_webhook(request: Request):
    body_bytes = await request.body()

    if settings.ENV == "development" and is_placeholder_value(settings.WHATSAPP_APP_SECRET):
        logger.warning("WHATSAPP_APP_SECRET is not set (development): skipping WhatsApp webhook signature check.")
    elif not verify_whatsapp_signature(body_bytes, request.headers.get("X-Hub-Signature-256")):
        logger.warning("Rejected WhatsApp webhook with missing or invalid X-Hub-Signature-256.")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid signature"
        )

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Payload must be valid JSON"
        )

    phone_number, message_text, message_id = parse_whatsapp_payload(payload)
    if message_id and deduplicate_message(message_id):
        return {"status": "ok", "detail": "Message already processed"}

    if whatsapp_queue is not None:
        whatsapp_queue.put_nowait(payload)

    return {"status": "ok", "detail": "Event received"}
