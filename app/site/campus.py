"""
The "Find your counter" map on the home page: a hand-drawn sketch of LPU (not to scale) with one
sticker pin per area that has shops. Each pin shows how many of its shops take orders now and
names a few of them. Areas the sketch doesn't place yet are left off the map (they are on /shops).
"""

# Area name as stored -> the pin's place on the drawing (a CSS class in site.css)
PLACES = {
    "Girls Hostel": "gh",
    "CSE Block": "cse",
    "Food Square": "food",
    "UniMall": "mall",
    "Uni-Hospital": "hosp",
    "Boys Hostel": "bh",
}
NAMED = 4      # shop names a pin lists


def map_pins(areas: list[dict]) -> list[dict]:
    pins = []
    for area in areas:
        place = PLACES.get(area["name"].strip())
        if not place:
            continue
        shops = area["shops"]
        open_names = [s["name"].replace("_", " ") for s in shops if s["open"]]
        pins.append({"place": place, "name": area["name"].strip(), "open": len(open_names), "total": len(shops),
                     "names": open_names[:NAMED], "more": max(0, len(open_names) - NAMED)})
    return pins
