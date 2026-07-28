import logging
import httpx
from typing import List, Dict, Optional
from app.core.config import settings

logger = logging.getLogger("app.services.whatsapp")

async def send_whatsapp_message(phone_number: str, text: str) -> None:
    """
    Sends a plain text WhatsApp message to the student using Meta's WhatsApp Cloud API.
    """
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

    clean_phone = phone_number.replace("+", "").replace(" ", "").replace("-", "").strip()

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
                logger.error(f"Meta API failed status {resp.status_code}: {resp.text}")
            else:
                logger.info(f"Sent WhatsApp text message to {phone_number}")
    except Exception as e:
        logger.error(f"Exception calling Meta API for {phone_number}: {e}", exc_info=True)


async def send_whatsapp_interactive_buttons(phone_number: str, body_text: str, buttons: List[Dict[str, str]]) -> None:
    """
    Sends an Interactive Button message (up to 3 buttons) via Meta WhatsApp Cloud API.
    buttons example: [{"id": "1", "title": "1. Regular - Rs. 106"}, ...]
    """
    print(f"\n--- OUTGOING WHATSAPP INTERACTIVE BUTTONS TO {phone_number} ---")
    print(body_text)
    for b in buttons:
        print(f"  [BUTTON {b['id']}]: {b['title']}")
    print("------------------------------------------------------------\n")

    clean_phone = phone_number.replace("+", "").replace(" ", "").replace("-", "").strip()

    if (not settings.WHATSAPP_PHONE_NUMBER_ID 
        or not settings.WHATSAPP_ACCESS_TOKEN 
        or settings.WHATSAPP_PHONE_NUMBER_ID == "placeholder"
        or settings.WHATSAPP_ACCESS_TOKEN == "placeholder"):
        logger.warning(f"Meta WhatsApp credentials not configured. Mocking interactive buttons to {phone_number}.")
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
                logger.error(f"Meta API failed status {resp.status_code}: {resp.text}. Falling back to plain text.")
                fallback_lines = [body_text + "\n"]
                for b in buttons:
                    fallback_lines.append(f"{b['title']}")
                await send_whatsapp_message(phone_number, "\n".join(fallback_lines))
            else:
                logger.info(f"Sent WhatsApp interactive buttons to {phone_number}")
    except Exception as e:
        logger.error(f"Exception calling Meta API for {phone_number}: {e}. Falling back to plain text.", exc_info=True)
        fallback_lines = [body_text + "\n"]
        for b in buttons:
            fallback_lines.append(f"{b['title']}")
        await send_whatsapp_message(phone_number, "\n".join(fallback_lines))


async def send_whatsapp_interactive_list(
    phone_number: str, 
    body_text: str, 
    button_label: str, 
    rows: List[Dict[str, str]]
) -> None:
    """
    Sends an Interactive List message (up to 10 rows) via Meta WhatsApp Cloud API.
    rows example: [{"id": "1", "title": "Regular", "description": "Rs. 106.00"}, ...]
    """
    print(f"\n--- OUTGOING WHATSAPP INTERACTIVE LIST TO {phone_number} ---")
    print(body_text)
    print(f"  [ACTION BUTTON]: {button_label}")
    for r in rows:
        desc = f" ({r['description']})" if r.get('description') else ""
        print(f"  * [{r['id']}] {r['title']}{desc}")
    print("----------------------------------------------------------\n")

    clean_phone = phone_number.replace("+", "").replace(" ", "").replace("-", "").strip()

    if (not settings.WHATSAPP_PHONE_NUMBER_ID 
        or not settings.WHATSAPP_ACCESS_TOKEN 
        or settings.WHATSAPP_PHONE_NUMBER_ID == "placeholder"
        or settings.WHATSAPP_ACCESS_TOKEN == "placeholder"):
        logger.warning(f"Meta WhatsApp credentials not configured. Mocking interactive list to {phone_number}.")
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
                        "title": "Select Size/Variant",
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
                logger.error(f"Meta API failed status {resp.status_code}: {resp.text}. Falling back to plain text.")
                fallback_lines = [body_text + "\n"]
                for r in rows:
                    desc = f" - {r['description']}" if r.get("description") else ""
                    fallback_lines.append(f"{r['title']}{desc}")
                await send_whatsapp_message(phone_number, "\n".join(fallback_lines))
            else:
                logger.info(f"Sent WhatsApp interactive list to {phone_number}")
    except Exception as e:
        logger.error(f"Exception calling Meta API for {phone_number}: {e}. Falling back to plain text.", exc_info=True)
        fallback_lines = [body_text + "\n"]
        for r in rows:
            desc = f" - {r['description']}" if r.get("description") else ""
            fallback_lines.append(f"{r['title']}{desc}")
        await send_whatsapp_message(phone_number, "\n".join(fallback_lines))
