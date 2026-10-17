"""
The illustrated campus map on the home page. The drawing is a sketch, not to scale; each area with
shops gets a pin, lit when at least one of its shops takes orders for today. Areas the sketch
doesn't know yet take the spare spots in SPARE.
"""

# Pin positions in the map's 640 × 440 viewBox, by area name as stored in the database
PINS = {
    "Girls Hostel": (112, 128),
    "Food Square": (262, 196),
    "UniMall": (360, 262),
    "CSE Block": (488, 160),
    "Uni-Hospital": (176, 318),
    "Boys Hostel": (536, 330),
}
SPARE = [(392, 96), (300, 360), (584, 82), (72, 262), (440, 384)]


def map_pins(areas: list[dict]) -> list[dict]:
    """One pin per area: where it goes, how many shops are open now, and when the first closed one opens."""
    spare = iter(SPARE)
    pins = []
    for area in areas:
        spot = PINS.get(area["name"].strip()) or next(spare, None)
        if spot is None:
            continue
        open_now = sum(1 for shop in area["shops"] if shop["open"])
        opens = next((shop["opens"] for shop in area["shops"] if not shop["open"] and shop["opens"]), None)
        pins.append({"name": area["name"], "x": spot[0], "y": spot[1], "open": open_now,
                     "total": len(area["shops"]), "opens": opens})
    return pins
