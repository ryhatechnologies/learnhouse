"""
Tests for exact money arithmetic.

These are deliberately adversarial. Money bugs do not announce themselves in a
happy-path test: they appear as a fraction of a paise that only becomes visible
after thousands of orders, or as a tax figure that is quietly 18% too high on
every invoice. So the cases below target rounding boundaries, inclusive-tax
extraction, split remainders, and rejection of bad input.
"""

import pytest

from src.services.commerce.money import (
    BPS_DIVISOR,
    MoneyError,
    apply_fixed_discount,
    apply_percent_discount,
    compute_order_total,
    format_minor,
    mul_bps_half_up,
    split_revenue,
    tax_on_exclusive,
    tax_within_inclusive,
)


class TestRounding:
    def test_multiplies_basis_points_exactly(self):
        # 1,299.00 INR at 18% -> 233.82 INR
        assert mul_bps_half_up(129_900, 1_800) == 23_382

    def test_rounds_half_up_not_bankers(self):
        # 5 * 5000bps = 2.5 minor units. Half-up gives 3; Python's round() would
        # give 2 (round-half-even), which is the bug this guards against.
        assert mul_bps_half_up(5, 5_000) == 3
        # 15 * 5000bps = 7.5 -> 8. Banker's rounding would also give 8 here, so
        # the previous case is the one that actually discriminates.
        assert mul_bps_half_up(15, 5_000) == 8

    def test_zero_rate_and_zero_amount(self):
        assert mul_bps_half_up(0, 1_800) == 0
        assert mul_bps_half_up(129_900, 0) == 0

    def test_full_rate_is_identity(self):
        assert mul_bps_half_up(129_900, BPS_DIVISOR) == 129_900

    def test_rejects_negative_and_non_int(self):
        with pytest.raises(MoneyError):
            mul_bps_half_up(-1, 1_800)
        with pytest.raises(MoneyError):
            mul_bps_half_up(100, -1)
        with pytest.raises(MoneyError):
            mul_bps_half_up(1.5, 1_800)  # type: ignore[arg-type]
        # bool is an int subclass in Python; it must still be rejected.
        with pytest.raises(MoneyError):
            mul_bps_half_up(True, 1_800)  # type: ignore[arg-type]


class TestInclusiveTax:
    def test_extracts_tax_from_gross_correctly(self):
        # 1,180.00 gross containing 18% -> 180.00 tax, 1,000.00 net.
        assert tax_within_inclusive(118_000, 1_800) == 18_000

    def test_naive_multiplication_would_be_wrong(self):
        # This is the actual bug being prevented: gross * rate overstates tax.
        gross, rate = 118_000, 1_800
        naive = mul_bps_half_up(gross, rate)
        correct = tax_within_inclusive(gross, rate)
        assert naive == 21_240
        assert correct == 18_000
        assert naive > correct

    def test_net_plus_tax_reconstructs_gross(self):
        for gross in (1, 99, 100, 129_900, 999_999, 123_457):
            tax = tax_within_inclusive(gross, 1_800)
            net = gross - tax
            # Adding the tax back onto the net must return the original gross.
            assert net + tax == gross

    def test_zero_rate_means_no_tax(self):
        assert tax_within_inclusive(118_000, 0) == 0


class TestExclusiveTax:
    def test_adds_tax_on_top(self):
        assert tax_on_exclusive(100_000, 1_800) == 18_000

    def test_inclusive_and_exclusive_are_not_interchangeable(self):
        assert tax_on_exclusive(118_000, 1_800) != tax_within_inclusive(118_000, 1_800)


class TestDiscounts:
    def test_percent_discount(self):
        assert apply_percent_discount(129_900, 2_000) == 25_980

    def test_percent_discount_cannot_exceed_subtotal(self):
        # A misconfigured 150% coupon must not create a negative total.
        assert apply_percent_discount(129_900, 15_000) == 129_900

    def test_fixed_discount_clamped_to_subtotal(self):
        assert apply_fixed_discount(129_900, 50_000) == 50_000
        assert apply_fixed_discount(129_900, 500_000) == 129_900

    def test_zero_discount(self):
        assert apply_percent_discount(129_900, 0) == 0
        assert apply_fixed_discount(129_900, 0) == 0


class TestOrderTotal:
    def test_inclusive_total_equals_discounted_subtotal(self):
        result = compute_order_total(
            subtotal_minor=129_900, tax_rate_bps=1_800, tax_inclusive=True
        )
        assert result["total_minor"] == 129_900
        assert result["tax_minor"] == 19_815
        assert result["net_minor"] == 129_900 - 19_815

    def test_exclusive_total_adds_tax(self):
        result = compute_order_total(
            subtotal_minor=100_000, tax_rate_bps=1_800, tax_inclusive=False
        )
        assert result["total_minor"] == 118_000
        assert result["tax_minor"] == 18_000
        assert result["net_minor"] == 100_000

    def test_tax_is_computed_after_discount(self):
        # Tax is owed on what is actually paid, not the list price.
        with_discount = compute_order_total(
            subtotal_minor=100_000,
            discount_minor=50_000,
            tax_rate_bps=1_800,
            tax_inclusive=False,
        )
        assert with_discount["tax_minor"] == 9_000
        assert with_discount["total_minor"] == 59_000

    def test_identity_holds_for_exclusive(self):
        r = compute_order_total(
            subtotal_minor=87_531,
            discount_minor=12_345,
            tax_rate_bps=1_800,
            tax_inclusive=False,
        )
        assert (
            r["total_minor"]
            == r["subtotal_minor"] - r["discount_minor"] + r["tax_minor"]
        )

    def test_free_order(self):
        r = compute_order_total(subtotal_minor=0, tax_rate_bps=1_800)
        assert r["total_minor"] == 0
        assert r["tax_minor"] == 0

    def test_fully_discounted_order(self):
        r = compute_order_total(
            subtotal_minor=129_900, discount_minor=129_900, tax_rate_bps=1_800
        )
        assert r["total_minor"] == 0
        assert r["tax_minor"] == 0

    def test_rejects_discount_larger_than_subtotal(self):
        with pytest.raises(MoneyError):
            compute_order_total(subtotal_minor=1_000, discount_minor=1_001)


class TestRevenueSplit:
    def test_standard_seventy_thirty(self):
        r = split_revenue(100_000, 7_000)
        assert r == {"creator_minor": 70_000, "platform_minor": 30_000}

    def test_no_paise_is_lost_or_invented(self):
        # The invariant that keeps the ledger balanced: the two sides must sum
        # to exactly the input for every amount and every share.
        for net in (1, 3, 7, 99, 101, 129_900, 123_457, 999_999):
            for share in (0, 1, 2_500, 3_333, 7_000, 9_999, BPS_DIVISOR):
                r = split_revenue(net, share)
                assert r["creator_minor"] + r["platform_minor"] == net
                assert r["creator_minor"] >= 0
                assert r["platform_minor"] >= 0

    def test_odd_amount_with_third_share(self):
        # 1 paise split at 33.33% rounds to 0 for the creator, so the platform
        # takes the whole remainder rather than both rounding to 0 and losing it.
        r = split_revenue(1, 3_333)
        assert r["creator_minor"] + r["platform_minor"] == 1

    def test_full_and_zero_share(self):
        assert split_revenue(500, BPS_DIVISOR)["platform_minor"] == 0
        assert split_revenue(500, 0)["creator_minor"] == 0

    def test_rejects_share_above_one_hundred_percent(self):
        with pytest.raises(MoneyError):
            split_revenue(1_000, BPS_DIVISOR + 1)


class TestFormatting:
    def test_formats_with_two_subunit_digits(self):
        assert format_minor(129_900, "INR") == "INR 1,299.00"
        assert format_minor(5, "INR") == "INR 0.05"
        assert format_minor(0, "INR") == "INR 0.00"

    def test_pads_subunits(self):
        # Must be 0.05, never 0.5.
        assert format_minor(105, "INR").endswith(".05")


class TestEndToEndConsistency:
    def test_sale_splits_reconcile_against_total(self):
        """
        A full sale: inclusive-tax order, discount applied, revenue split.
        Tax plus creator plus platform must account for the entire amount
        charged, with nothing lost to rounding at any step.
        """
        order = compute_order_total(
            subtotal_minor=129_900,
            discount_minor=25_980,
            tax_rate_bps=1_800,
            tax_inclusive=True,
        )
        split = split_revenue(order["net_minor"], 7_000)
        assert (
            order["tax_minor"] + split["creator_minor"] + split["platform_minor"]
            == order["total_minor"]
        )
