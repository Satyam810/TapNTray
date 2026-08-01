import qrcode
import qrcode.image.svg
import io
import json
import uuid

order_id = uuid.uuid4()
pickup_token = "sample_token_123"

qr_payload = json.dumps({"order_id": str(order_id), "token": pickup_token})
factory = qrcode.image.svg.SvgImage
img = qrcode.make(qr_payload, image_factory=factory)
buf = io.BytesIO()
img.save(buf)
svg_xml = buf.getvalue().decode("utf-8")

if svg_xml.startswith("<?xml"):
    svg_xml = svg_xml[svg_xml.find(">")+1:].strip()

print("Clean embedded SVG starts with:")
print(svg_xml[:150])
