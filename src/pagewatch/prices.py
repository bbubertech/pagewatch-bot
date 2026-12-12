"""Read prices the way shops print them, in any of the usual local formats.

"$1,299.90", "1.299,90 TL", "€ 12,50", "12.50 €", "1 299,00 zł" and "₺1.299" all come
out as an amount and, where the text says so, an ISO currency code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CURRENCIES = {
    "$": "USD",
    "usd": "USD",
    "us$": "USD",
    "€": "EUR",
    "eur": "EUR",
    "£": "GBP",
    "gbp": "GBP",
    "₺": "TRY",
    "tl": "TRY",
    "try": "TRY",
    "zł": "PLN",
    "pln": "PLN",
    "chf": "CHF",
}

# A number with optional thousands separators (dot, comma, space, narrow space,
# apostrophe) and an optional decimal part.
_NUMBER = re.compile(r"\d{1,3}(?:[.,\u00a0\u202f ']\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?")
_SYMBOLS = sorted(CURRENCIES, key=len, reverse=True)


@dataclass(frozen=True, slots=True)
class Price:
    amount: Decimal
    currency: str | None = None

    def format(self) -> str:
        text = f"{self.amount:,.2f}"
        return f"{text} {self.currency}" if self.currency else text


def parse_price(text: str) -> Price | None:
    """The first price in the text, or None if there is no number in it."""
    match = _NUMBER.search(text)
    if not match:
        return None
    amount = _to_decimal(match.group())
    if amount is None:
        return None
    return Price(amount=amount, currency=_currency(text))


def _to_decimal(raw: str) -> Decimal | None:
    s = re.sub(r"[\u00a0\u202f ']", "", raw)
    has_dot, has_comma = "." in s, "," in s

    if has_dot and has_comma:
        # Whichever comes last is the decimal mark: 1.299,90 or 1,299.90.
        decimal_mark = "," if s.rfind(",") > s.rfind(".") else "."
        thousands = "." if decimal_mark == "," else ","
        s = s.replace(thousands, "").replace(decimal_mark, ".")
    elif has_dot or has_comma:
        mark = "." if has_dot else ","
        head, _, tail = s.rpartition(mark)
        # One separator followed by exactly three digits is a thousands separator
        # (1.299 or 1,299); otherwise it is the decimal mark (12,5 or 12.50).
        if s.count(mark) > 1 or (len(tail) == 3 and head):
            s = s.replace(mark, "")
        else:
            s = s.replace(mark, ".")

    try:
        return Decimal(s).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None


def _currency(text: str) -> str | None:
    lowered = text.lower()
    for symbol in _SYMBOLS:
        if symbol.isalpha():
            if re.search(rf"(?<![a-z]){re.escape(symbol)}(?![a-z])", lowered):
                return CURRENCIES[symbol]
        elif symbol in lowered:
            return CURRENCIES[symbol]
    return None


def describe_change(before: Price, after: Price) -> str:
    """'down 12.5%, 1,299.90 → 1,137.41 TRY' for a message."""
    if before.amount == 0:
        direction = "now"
        return f"{direction} {after.format()}"
    pct = (after.amount - before.amount) / before.amount * 100
    word = "down" if pct < 0 else "up" if pct > 0 else "unchanged"
    pct_text = f"{abs(pct).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}%"
    amount = f"{before.amount:,.2f} → {after.format()}"
    return (
        f"{word} {pct_text}, {amount}" if word != "unchanged" else f"unchanged at {after.format()}"
    )
