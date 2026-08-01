import qrcode
import qrcode.image.svg
import io
import json
import uuid

order_id = uuid.uuid4()
pickup_token = "sample_token_123"

qr_payload = json.dumps({"order_id": str(order_id), "token": pickup_token})

# Generate pure SVG QR code image factory
factory = qrcode.image.svg.SvgImage
img = qrcode.make(qr_payload, image_factory=factory)

buf = io.BytesIO()
img.save(buf)
svg_xml = buf.getvalue().decode("utf-8")

print("Generated SVG XML Length:", len(svg_xml))
print("Starts with:", svg_xml[:100])
