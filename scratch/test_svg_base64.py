import qrcode
import qrcode.image.svg
import base64
import json
import uuid

order_id = uuid.uuid4()
pickup_token = "sample_token_123"

qr_payload = json.dumps({"order_id": str(order_id), "token": pickup_token})
factory = qrcode.image.svg.SvgPathImage
img = qrcode.make(qr_payload, image_factory=factory)
svg_bytes = img.to_string()
base64_svg = base64.b64encode(svg_bytes).decode("utf-8")
data_uri = f"data:image/svg+xml;base64,{base64_svg}"

print("Data URI length:", len(data_uri))
print("Img Tag:", f'<img src="{data_uri[:60]}..." style="width: 200px; height: 200px;" />')
