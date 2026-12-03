import re

_DIGITS = re.compile(r"\D")
_KE_MOBILE = re.compile(r"^254[17]\d{8}$")


def normalize_ke_phone(raw: str) -> str | None:
    """Kenyan mobile number to E.164 (+2547XXXXXXXX / +2541XXXXXXXX), else None.

    Accepts 07…, 01…, 7…, 1…, 2547…, +254 7… with spaces or dashes.
    """
    digits = _DIGITS.sub("", raw)
    if len(digits) == 10 and digits[0] == "0":
        digits = "254" + digits[1:]
    elif len(digits) == 9:
        digits = "254" + digits
    return f"+{digits}" if _KE_MOBILE.fullmatch(digits) else None
