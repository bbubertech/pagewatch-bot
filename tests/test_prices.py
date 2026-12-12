from decimal import Decimal

import pytest

from pagewatch.prices import Price, describe_change, parse_price


@pytest.mark.parametrize(
    ("text", "amount", "currency"),
    [
        ("$1,299.90", "1299.90", "USD"),
        ("1.299,90 TL", "1299.90", "TRY"),
        ("€ 12,50", "12.50", "EUR"),
        ("12.50 €", "12.50", "EUR"),
        ("1 299,00 zł", "1299.00", "PLN"),
        ("₺1.299", "1299.00", "TRY"),
        ("£3", "3.00", "GBP"),
        ("CHF 1'250.00", "1250.00", "CHF"),
        ("Price: 49,9 EUR incl. VAT", "49.90", "EUR"),
        ("2.499.000 TL", "2499000.00", "TRY"),
        ("1,234,567.89 USD", "1234567.89", "USD"),
        ("Only 7 left", "7.00", None),
    ],
)
def test_reads_local_formats(text: str, amount: str, currency: str | None) -> None:
    assert parse_price(text) == Price(Decimal(amount), currency)


def test_returns_none_without_a_number() -> None:
    assert parse_price("Out of stock") is None


def test_does_not_take_letters_inside_words_for_a_currency() -> None:
    # "try" inside "Country" must not read as Turkish lira.
    assert parse_price("Country of origin: 12 items") == Price(Decimal("12.00"), None)


@pytest.mark.parametrize(
    ("before", "after", "text"),
    [
        ("1299.90", "1137.41", "down 12.5%, 1,299.90 → 1,137.41 TRY"),
        ("100", "120", "up 20.0%, 100.00 → 120.00 TRY"),
        ("100", "100", "unchanged at 100.00 TRY"),
    ],
)
def test_describes_a_change(before: str, after: str, text: str) -> None:
    assert describe_change(Price(Decimal(before), "TRY"), Price(Decimal(after), "TRY")) == text
