import logging
import httpx
from app.core.config import settings

# Configure logger for WhatsApp messages
logger = logging.getLogger("app.services.whatsapp")

async def send_whatsapp_message(phone_number: str, text: str) -> None:
    """
    Sends a real WhatsApp message to the student using Meta's WhatsApp Cloud API.
    Handles failures gracefully to avoid interrupting core business logic.
    """
    # Print to console for server logs visibility
    print(f"\n--- OUTGOING WHATSAPP TO {phone_number} ---")
    try:
        print(text)
    except UnicodeEncodeError:
        safe_text = text.replace("₹", "Rs. ")
        try:
            print(safe_text.encode('ascii', errors='replace').decode('ascii'))
        except Exception:
            print("[Message contained unprintable unicode characters]")
    print("------------------------------------------\n")

    # Clean the phone number (remove +, spaces, hyphens) for Meta's 'to' field
    clean_phone = phone_number.replace("+", "").replace(" ", "").replace("-", "").strip()

    # Skip if credentials are not configured or set to placeholder
    if (not settings.WHATSAPP_PHONE_NUMBER_ID 
        or not settings.WHATSAPP_ACCESS_TOKEN 
        or settings.WHATSAPP_PHONE_NUMBER_ID == "placeholder"
        or settings.WHATSAPP_ACCESS_TOKEN == "placeholder"):
        logger.warning(f"Meta WhatsApp credentials not configured. Mocking send to {phone_number}.")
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
                logger.error(f"Meta WhatsApp API request failed with status {resp.status_code}: {resp.text}")
            else:
                logger.info(f"Successfully sent WhatsApp message to {phone_number} via Meta Cloud API (Response: {resp.text})")
    except Exception as e:
        logger.error(f"Exception occurred while calling Meta WhatsApp API for {phone_number}: {e}", exc_info=True)

