"""Parsing of incoming WhatsApp payloads and numbered replies."""
import re
from typing import Optional, Tuple

GREETINGS = {"hi", "hii", "hiii", "hello", "hey", "start", "restart", "menu"}
CANCEL_COMMANDS = ("cancel", "cancel order", "cancel_order")


def parse_whatsapp_payload(payload: dict) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    phone_number = None
    message_text = None
    message_id = None

    try:
        entry = payload.get("entry", [])[0]
        change = entry.get("changes", [])[0]
        val = change.get("value", {})

        if "statuses" in val and not val.get("messages"):
            return None, None, None

        msg_list = val.get("messages", [])
        if msg_list:
            msg = msg_list[0]
            phone_number = msg.get("from")
            message_id = msg.get("id")
            msg_type = msg.get("type")

            if msg_type == "text":
                message_text = msg.get("text", {}).get("body")
            elif msg_type == "interactive":
                interactive = msg.get("interactive", {})
                itype = interactive.get("type")
                if itype == "button_reply":
                    reply_obj = interactive.get("button_reply", {})
                    message_text = reply_obj.get("id") or reply_obj.get("title")
                elif itype == "list_reply":
                    reply_obj = interactive.get("list_reply", {})
                    message_text = reply_obj.get("id") or reply_obj.get("title")
            elif msg_type == "button":
                button = msg.get("button", {})
                message_text = button.get("text") or button.get("payload")
            else:
                message_text = "hi"
    except (IndexError, KeyError, TypeError):
        pass

    return phone_number, message_text, message_id


def parse_item_selection(text: str) -> Optional[Tuple[int, int]]:
    cleaned = text.strip().lower().rstrip(".,;")
    match = re.match(r"^(\d+)(?:\s*[x\*]\s*(\d+))?$", cleaned)
    if match:
        try:
            item_idx = int(match.group(1))
            qty = int(match.group(2)) if match.group(2) else 1
            if item_idx > 0 and qty > 0:
                return item_idx, qty
        except ValueError:
            pass

    # Fallback: check if message starts with a digit (e.g. "1. general menu" or "1 general menu")
    start_match = re.match(r"^(\d+)\b", cleaned)
    if start_match:
        try:
            idx = int(start_match.group(1))
            if idx > 0:
                return idx, 1
        except ValueError:
            pass

    return None
