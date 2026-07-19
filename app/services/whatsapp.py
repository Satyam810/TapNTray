import logging
import httpx
from app.core.config import settings

# Configure logger for WhatsApp messages
logger = logging.getLogger("app.services.whatsapp")

async def send_whatsapp_message(phone_number: str, text: str) -> None:
    """
    Sends a real WhatsApp message to the student using AiSensy's Project API.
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

    # Clean the phone number (remove +, spaces, hyphens) for AiSensy's 'to' field
    clean_phone = phone_number.replace("+", "").replace(" ", "").replace("-", "").strip()

    # Skip if credentials are not configured or set to placeholder
    if (not settings.AISENSY_PROJECT_ID 
        or not settings.AISENSY_PROJECT_API_PASSWORD 
        or settings.AISENSY_PROJECT_ID == "placeholder"
        or settings.AISENSY_PROJECT_API_PASSWORD == "placeholder"):
        logger.warning(f"AiSensy credentials not configured. Mocking send to {phone_number}.")
        return

    url = f"https://apis.aisensy.com/project-apis/v1/project/{settings.AISENSY_PROJECT_ID}/messages"
    headers = {
        "X-AiSensy-Project-API-Pwd": settings.AISENSY_PROJECT_API_PASSWORD,
        "Content-Type": "application/json",
        "Accept": "application/json"
    }
    payload = {
        "to": clean_phone,
        "type": "text",
        "recipient_type": "individual",
        "text": {
            "body": text
        }
    }

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code not in (200, 201, 202):
                logger.error(f"AiSensy API request failed with status {resp.status_code}: {resp.text}")
            else:
                logger.info(f"Successfully sent WhatsApp message to {phone_number} via AiSensy Project API (Response: {resp.text})")
    except Exception as e:
        logger.error(f"Exception occurred while calling AiSensy API for {phone_number}: {e}", exc_info=True)

