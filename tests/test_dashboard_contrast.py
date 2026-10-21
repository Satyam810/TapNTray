"""Dashboards v6: WCAG AA contrast of the key colour pairs in both themes (static/dashboard/tokens.css).

Text needs 4.5:1 (all dashboard text is under 18.66px bold, so none counts as "large"); focus rings
need 3:1 against the page. Translucent "soft" backgrounds (dark theme) are blended onto the surface
they sit on before measuring. Run with -s to print the table.
"""
import pathlib
import re

import pytest

TOKENS = pathlib.Path(__file__).resolve().parent.parent / "static" / "dashboard" / "tokens.css"
TEXT = 4.5
UI = 3.0


def _block(css: str, selector: str) -> dict[str, str]:
    start = css.index(selector)
    body = css[css.index("{", start) + 1:css.index("}", start)]
    return dict(re.findall(r"--([\w-]+):\s*([^;]+);", body))


def themes() -> dict[str, dict[str, str]]:
    css = TOKENS.read_text(encoding="utf-8")
    light = _block(css, ":root {")
    dark = {**light, **_block(css, ':root[data-theme="dark"] {')}
    return {"light": light, "dark": dark}


def _rgba(value: str) -> tuple[float, float, float, float]:
    value = value.strip()
    if value.startswith("#"):
        hexes = value[1:]
        return int(hexes[0:2], 16), int(hexes[2:4], 16), int(hexes[4:6], 16), 1.0
    r, g, b, *a = (float(x) for x in re.findall(r"[\d.]+", value))
    return r, g, b, (a[0] if a else 1.0)


def _over(top: str, under: str) -> tuple[float, float, float]:
    r, g, b, a = _rgba(top)
    ur, ug, ub, _ = _rgba(under)
    return r * a + ur * (1 - a), g * a + ug * (1 - a), b * a + ub * (1 - a)


def _luminance(rgb) -> float:
    def channel(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(fg: str, bg: str, base: str) -> float:
    bg_rgb = _over(bg, base)
    fg_rgb = _over(fg, "#{:02X}{:02X}{:02X}".format(*(round(c) for c in bg_rgb)))
    hi, lo = sorted((_luminance(fg_rgb), _luminance(bg_rgb)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# (what, foreground token, background token, minimum)
PAIRS = [
    ("body text on page", "text", "bg", TEXT),
    ("body text on card", "text", "surface", TEXT),
    ("body text on subtle (tabs, table heads)", "text", "sunken", TEXT),
    ("muted text on page", "text-2", "bg", TEXT),
    ("muted text on card", "text-2", "surface", TEXT),
    ("muted text on subtle", "text-2", "sunken", TEXT),
    ("orange link text on card", "orange-text", "surface", TEXT),
    ("NEW / REQUEST pill", "new", "new-soft", TEXT),
    ("amber pill (in 4 min, demo, cooking)", "prep", "prep-soft", TEXT),
    ("green pill (PAID, ready, open)", "ready", "ready-soft", TEXT),
    ("red pill (late, no login)", "late", "late-soft", TEXT),
    ("red text on card (Not set, No login)", "late", "surface", TEXT),
    ("green text on card (Open)", "ready", "surface", TEXT),
    ("Leads badge", "orange-text", "orange-soft", TEXT),
    ("selected row text", "text", "accent-soft", TEXT),
    ("admin primary button", "accent-ink", "accent", TEXT),
    ("Start button", "start-ink", "start-bg", TEXT),
    ("Ready button", "ready-btn-ink", "ready-btn", TEXT),
    ("Start shift (orange) button", "orange-ink", "orange", TEXT),
    ("Scan pickup QR / bulk bar", "raised-ink", "raised", TEXT),
    ("toast", "bg", "text", TEXT),
    ("focus ring on page", "focus", "bg", UI),
    ("focus ring on card", "focus", "surface", UI),
]


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("what, fg, bg, minimum", PAIRS, ids=[p[0] for p in PAIRS])
def test_pair_passes_aa(theme, what, fg, bg, minimum):
    t = themes()[theme]
    base = t["surface"] if bg not in ("bg", "surface") else t["bg"]
    value = ratio(t[fg], t[bg], base)
    print(f"{theme:5}  {value:5.2f}:1  (needs {minimum})  {what}")
    assert value >= minimum, f"{theme}: {what} is {value:.2f}:1, needs {minimum}:1"


def test_dark_theme_is_warm_and_never_pure_white():
    dark = themes()["dark"]
    assert dark["bg"].upper() == "#0E0D0C"
    assert dark["text"].upper() != "#FFFFFF"
    for token in ("surface", "sunken", "raised", "side"):
        assert dark[token].upper() not in ("#FFFFFF", "#FFF"), f"{token} is a pure white surface"
