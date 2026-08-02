import asyncio
import os
import sys
import httpx

LIVE_WEBHOOK_URL = "https://tapntray.onrender.com/webhook/whatsapp"
HEALTH_URL = "https://tapntray.onrender.com/health"

async def test_live_production_webhook_3x():
    print("=" * 80)
    print("      RUNNING 3 CONSECUTIVE END-TO-END PRODUCTION VERIFICATIONS (ALL 9 TURNS)      ")
    print("=" * 80)

    async with httpx.AsyncClient(timeout=30.0) as client:
        # Check production health endpoint
        health_resp = await client.get(HEALTH_URL)
        print(f"\n[PROD HEALTH CHECK] Status Code: {health_resp.status_code} - Body: {health_resp.json()}\n")
        assert health_resp.status_code == 200, "Production health check failed!"

        phone_numbers = ["+919998887701", "+919998887702", "+919998887703"]

        turns = [
            ("1", "hi", "Welcome to Tap N Tray!"),
            ("2", "2", "Schedule Order - Select an Area"),
            ("3", "1", "Select a Block/Sub-Area"),
            ("4", "1", "Select a shop in BH1"),
            ("5", "1", "Welcome to Cafe D Vibes!"),
            ("6", "1", "Menu for Drinkology"),
            ("7", "1", "Added 1 x"),
            ("8", "done", "Available pickup slots:"),
            ("9", "2", "Slot:")  # Turn 9: Selecting slot #2!
        ]

        for prod_run in range(1, 4):
            if prod_run > 1:
                await asyncio.sleep(2.0)
            phone = phone_numbers[prod_run - 1]
            print(f"\n================================================================================")
            print(f"      PRODUCTION RUN {prod_run}/3 (PHONE NUMBER: {phone})")
            print(f"================================================================================")

            success = True
            for turn_idx, msg, expected_substr in turns:
                payload = {
                    "object": "whatsapp_business_account",
                    "entry": [{
                        "id": f"prod_entry_{prod_run}",
                        "changes": [{
                            "value": {
                                "messaging_product": "whatsapp",
                                "metadata": {"display_phone_number": "1234567890", "phone_number_id": "PN_ID"},
                                "contacts": [{"profile": {"name": f"Live Tester {prod_run}"}, "wa_id": phone.lstrip('+')}],
                                "messages": [{
                                    "from": phone.lstrip('+'),
                                    "id": f"wamid_prod_run_{prod_run}_turn_{turn_idx}",
                                    "timestamp": "1700000000",
                                    "text": {"body": msg},
                                    "type": "text"
                                }]
                            },
                            "field": "messages"
                        }]
                    }]
                }

                resp = await client.post(LIVE_WEBHOOK_URL, json=payload)
                if resp.status_code != 200:
                    print(f"  [RUN {prod_run}] Turn {turn_idx} ('{msg}') FAIL: HTTP Status {resp.status_code}")
                    success = False
                    break

                res_json = resp.json()
                reply = res_json.get("response", "")
                err_detail = res_json.get("error", "")

                print(f"\n[RUN {prod_run} - TURN {turn_idx}] Student Sent: '{msg}'")
                print(f"Live Production Bot Output (Status 200):\n{reply}")
                if err_detail:
                    print(f"EXACT ERROR TRACEBACK: {err_detail}")
                print("-" * 50)

                if expected_substr not in reply:
                    print(f"\n[RUN {prod_run} - TURN {turn_idx} FAILED] Expected '{expected_substr}' in output.")
                    success = False
                    break

            if success:
                print(f"\nPRODUCTION RUN {prod_run}/3: PASSED CLEANLY (All 9 turns including slot selection passed).")
            else:
                print(f"\nPRODUCTION RUN {prod_run}/3: FAILED.")
                sys.exit(1)

    print("\n" + "=" * 80)
    print("      ALL 3/3 PRODUCTION VERIFICATION RUNS (ALL 9 TURNS) PASSED CLEANLY!      ")
    print("=" * 80)

if __name__ == "__main__":
    asyncio.run(test_live_production_webhook_3x())
