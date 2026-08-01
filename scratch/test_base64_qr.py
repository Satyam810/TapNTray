import qrcode
import io
import base64
import json
import uuid

order_id = uuid.uuid4()
pickup_token = "sample_token_123"

qr_payload = json.dumps({"order_id": str(order_id), "token": pickup_token})

# Generate QR code image
qr_img = qrcode.make(qr_payload)
buf = io.BytesIO()
qr_img.save(buf, format="PNG")
buf.seek(0)
base64_qr = base64.b64encode(buf.getvalue()).decode("utf-8")
img_src = f"data:image/png;base64,{base64_qr}"

print("Generated Base64 QR Image Src length:", len(img_src))
print("Image Tag:", f'<img src="{img_src[:50]}..." style="width: 200px; height: 200px;" />')
