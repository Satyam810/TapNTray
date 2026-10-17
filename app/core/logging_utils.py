def mask_phone(phone: str | None) -> str:
    """
    Masks a phone number for logs, keeping the country code and last 4 digits:
    "+91 98XXXX5678" style numbers become "+91******5678". Short or empty values are fully masked.
    """
    if not phone:
        return "<none>"
    raw = str(phone).strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    if len(digits) < 8:
        return "*" * len(digits) if digits else "<none>"
    return f"+{digits[:2]}{'*' * (len(digits) - 6)}{digits[-4:]}"
