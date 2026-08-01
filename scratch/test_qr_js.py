import json
import uuid

order_id = uuid.uuid4()
pickup_token = "sample_token_123"

# Current implementation on line 727:
current_js = f"const qrVal = JSON.stringify({json.dumps({'order_id': str(order_id), 'token': pickup_token})});"
print("Current JS output:")
print(current_js)
