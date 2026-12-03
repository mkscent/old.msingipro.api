import ipaddress


def clean_ip(value: str | None) -> str | None:
    """A valid IP string for an INET column, or None."""
    try:
        return str(ipaddress.ip_address(value)) if value else None
    except ValueError:
        return None


def mask_phone(phone: str) -> str:
    return f"{phone[:4]}*****{phone[-3:]}"
