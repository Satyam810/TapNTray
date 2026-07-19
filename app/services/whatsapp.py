import logging

# Configure logger for WhatsApp messages
logger = logging.getLogger("app.services.whatsapp")

async def send_whatsapp_message(phone_number: str, text: str) -> None:
    """
    Simulates sending a WhatsApp message to the student by logging it.
    This will be replaced with real AiSensy/WhatsApp API calls in the future.
    """
    logger.info(f"--- OUTGOING WHATSAPP TO {phone_number} ---")
    logger.info(f"\n{text}\n")
    logger.info("------------------------------------------")
    
    # Also print to standard console output for visibility during manual curl tests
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
