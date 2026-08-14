"""
Exact money arithmetic for pricing, discounts, tax, and revenue splits.

Every function here takes and returns integer minor units (paise, cents) and
integer basis points. There are no floats anywhere in this module, and that is
deliberate: `0.1 + 0.2 != 0.3` in binary floating point, and a fraction of a
paise repeated across thousands of orders is the difference between a ledger
that balances and one that does not.

Rounding is stated explicitly at every step rather than left to the language
default. Python's built-in `round()` uses banker's rounding (round-half-even),
so `round(2.5)` is 2 while `round(3.5)` is 4 — correct for statistics, wrong and
surprising for currency. These helpers use half-up, which is what an invoice
reader expects and what tax authorities generally specify.

This module is pure: no database, no I/O, no clock. That is what makes it
cheap to test against adversarial inputs.
"""

from __future__ import annotations

BPS_DIVISOR = 10_000
"""Basis points denominator. 10000 bps = 100%."""


class MoneyError(ValueError):
    """Raised when an amount or rate is outside the domain of these functions."""


def _require_non_negative(amount_minor: int, label: str) -> None:
    if not isinstance(amount_minor, int) or isinstance(amount_minor, bool):
        raise MoneyError(f"{label} must be an int, got {type(amount_minor).__name__}")
    if amount_minor < 0:
        raise MoneyError(f"{label} must not be negative, got {amount_minor}")


def _require_bps(rate_bps: int, label: str) -> None:
    if not isinstance(rate_bps, int) or isinstance(rate_bps, bool):
        raise MoneyError(f"{label} must be an int, got {type(rate_bps).__name__}")
    if rate_bps < 0:
        raise MoneyError(f"{label} must not be negative, got {rate_bps}")


def mul_bps_half_up(amount_minor: int, rate_bps: int) -> int:
    """
    Multiply an amount by a basis-point rate, rounding half up.

    Implemented with integer arithmetic only: adding half the divisor before
    the floor division is exactly half-up rounding without ever creating a
    float. 1999 * 1800bps = 359.82 -> 360.
    """
    _require_non_negative(amount_minor, "amount_minor")
    _require_bps(rate_bps, "rate_bps")
    return (amount_minor * rate_bps + BPS_DIVISOR // 2) // BPS_DIVISOR


def apply_percent_discount(subtotal_minor: int, percent_bps: int) -> int:
    """
    Discount amount for a percentage off, clamped to the subtotal.

    Clamping matters: a misconfigured 150% coupon must not produce a discount
    larger than the price and hand the customer a negative total.
    """
    _require_non_negative(subtotal_minor, "subtotal_minor")
    _require_bps(percent_bps, "percent_bps")
    return min(mul_bps_half_up(subtotal_minor, percent_bps), subtotal_minor)


def apply_fixed_discount(subtotal_minor: int, discount_minor: int) -> int:
    """Fixed discount, clamped so it can never exceed the subtotal."""
    _require_non_negative(subtotal_minor, "subtotal_minor")
    _require_non_negative(discount_minor, "discount_minor")
    return min(discount_minor, subtotal_minor)


def tax_on_exclusive(net_minor: int, rate_bps: int) -> int:
    """
    Tax added on top of a net price.

    net 100000 at 1800bps -> 18000 tax, total 118000.
    """
    return mul_bps_half_up(net_minor, rate_bps)


def tax_within_inclusive(gross_minor: int, rate_bps: int) -> int:
    """
    Tax already contained inside a gross price.

    This is NOT `gross * rate`, which is the most common tax bug in commerce
    code. For a gross price G containing rate r, the net is G / (1 + r) and the
    tax is G - net, so the correct extraction is `G * r / (10000 + r)`.

    Using the naive form on a gross of 118000 at 1800bps yields 21240 instead of
    the correct 18000 — an 18% overstatement of tax owed on every order.
    """
    _require_non_negative(gross_minor, "gross_minor")
    _require_bps(rate_bps, "rate_bps")
    denominator = BPS_DIVISOR + rate_bps
    return (gross_minor * rate_bps + denominator // 2) // denominator


def compute_order_total(
    *,
    subtotal_minor: int,
    discount_minor: int = 0,
    tax_rate_bps: int = 0,
    tax_inclusive: bool = True,
) -> dict[str, int]:
    """
    Compute the authoritative money breakdown for an order.

    Returns keys `subtotal_minor`, `discount_minor`, `tax_minor`,
    `total_minor`, and `net_minor`, satisfying:

        total_minor == subtotal_minor - discount_minor + (tax when exclusive)

    Tax is computed AFTER the discount, because tax is owed on what the customer
    actually pays, not on the pre-discount list price.

    For inclusive pricing the total equals the discounted subtotal and the tax is
    the portion sitting inside it; for exclusive pricing the tax is added on top.
    """
    _require_non_negative(subtotal_minor, "subtotal_minor")
    _require_non_negative(discount_minor, "discount_minor")
    _require_bps(tax_rate_bps, "tax_rate_bps")
    if discount_minor > subtotal_minor:
        raise MoneyError(
            f"discount_minor ({discount_minor}) exceeds subtotal_minor ({subtotal_minor})"
        )

    discounted = subtotal_minor - discount_minor

    if tax_inclusive:
        tax_minor = tax_within_inclusive(discounted, tax_rate_bps)
        total_minor = discounted
        net_minor = discounted - tax_minor
    else:
        tax_minor = tax_on_exclusive(discounted, tax_rate_bps)
        total_minor = discounted + tax_minor
        net_minor = discounted

    return {
        "subtotal_minor": subtotal_minor,
        "discount_minor": discount_minor,
        "tax_minor": tax_minor,
        "total_minor": total_minor,
        "net_minor": net_minor,
    }


def split_revenue(net_minor: int, creator_share_bps: int) -> dict[str, int]:
    """
    Split net revenue between creator and platform with no leftover paise.

    The creator's share is rounded half up and the platform takes the exact
    remainder rather than being rounded independently. Rounding both sides
    separately is how split logic loses or invents a paise per order, which then
    shows up as a ledger that will not balance.

    Guarantees `creator_minor + platform_minor == net_minor` exactly.
    """
    _require_non_negative(net_minor, "net_minor")
    _require_bps(creator_share_bps, "creator_share_bps")
    if creator_share_bps > BPS_DIVISOR:
        raise MoneyError(
            f"creator_share_bps must not exceed {BPS_DIVISOR}, got {creator_share_bps}"
        )

    creator_minor = mul_bps_half_up(net_minor, creator_share_bps)
    platform_minor = net_minor - creator_minor
    return {"creator_minor": creator_minor, "platform_minor": platform_minor}


def format_minor(amount_minor: int, currency: str = "INR") -> str:
    """
    Render minor units for display. Presentation only — never feed the result
    back into arithmetic.
    """
    _require_non_negative(amount_minor, "amount_minor")
    units, subunits = divmod(amount_minor, 100)
    return f"{currency} {units:,}.{subunits:02d}"
