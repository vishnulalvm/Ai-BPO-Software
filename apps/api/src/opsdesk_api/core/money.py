"""Amounts of money as people read them."""


def rupees(minor: int, currency: str = "INR") -> str:
    """An amount in the currency's minor unit, written the way the company reads it: 10000000 → ₹1,00,000."""
    whole, part = divmod(minor, 100)
    if currency != "INR":
        return f"{currency} {whole:,}" + (f".{part:02d}" if part else "")
    digits = str(whole)
    head, tail = digits[:-3], digits[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    grouped = ",".join([*([head] if head else []), *groups, tail])
    return f"₹{grouped}" + (f".{part:02d}" if part else "")
