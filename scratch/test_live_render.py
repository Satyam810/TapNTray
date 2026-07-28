import httpx
import time
import sys

LIVE_URL = "https://tapntray.onrender.com/webhook/whatsapp"

print(f"Testing live Render webhook at: {LIVE_URL}")
print("Sending greeting 'hi'...")

max_retries = 30
for i in range(1, max_retries + 1):
    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(LIVE_URL, json={"phone_number": "+919999999999", "message_text": "hi"})
            print(f"\n[Attempt {i} | Status {resp.status_code}]:")
            data = resp.json()
            bot_response = data.get("response", "")
            print(f"Bot Response:\n{bot_response}")

            if "Select an Area" in bot_response and "1. Boys Hostel" in bot_response:
                print("\n==========================================================================")
                print("  SUCCESS! LIVE RENDER DEPLOYMENT CONFIRMED RUNNING NEW AREA HIERARCHY!  ")
                print("==========================================================================")
                sys.exit(0)
            else:
                print("Live Render still running old code/building image. Retrying in 10s...")
    except Exception as e:
        print(f"Attempt {i} failed ({e}). Server may be restarting... Retrying in 10s...")
    
    time.sleep(10)

print("Timed out waiting for Render deploy.")
sys.exit(1)
