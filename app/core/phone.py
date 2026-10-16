"""One spelling for phone numbers: digits only, Indian 10-digit numbers get the 91 prefix."""


def normalize_phone(raw: str | None) -> str | None:
    if raw is None:
        return None
    digits = "".join(ch for ch in str(raw) if ch.isdigit())
    if len(digits) == 10:
        digits = "91" + digits
    return digits or None


def phone_variants(raw: str) -> list[str]:
    """Spellings older rows may use for the same number (with or without +, with or without 91)."""
    normal = normalize_phone(raw) or raw
    variants = {normal, f"+{normal}"}
    if normal.startswith("91") and len(normal) == 12:
        variants.add(normal[2:])
    return sorted(variants)
