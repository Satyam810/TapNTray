import qrcode
import qrcode.image.svg

payload = "test_payload"

f1 = qrcode.image.svg.SvgImage
f2 = qrcode.image.svg.SvgPathImage
f3 = qrcode.image.svg.SvgFragmentImage

for name, f in [("SvgImage", f1), ("SvgPathImage", f2), ("SvgFragmentImage", f3)]:
    img = qrcode.make(payload, image_factory=f)
    xml = img.to_string().decode("utf-8")
    print(f"\n--- {name} ---")
    print(xml[:200])
