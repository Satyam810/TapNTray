import qrcode
import qrcode.image.svg

payload = '{"order_id": "test", "token": "test"}'
factory = qrcode.image.svg.SvgPathImage
img = qrcode.make(payload, image_factory=factory)
svg_str = img.to_string().decode("utf-8")

print("SvgPathImage output:")
print(svg_str)
