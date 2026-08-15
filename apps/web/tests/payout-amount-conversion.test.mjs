import { describe, expect, test } from "bun:test";

import { payoutRequestError } from "../services/commerce/earnings.ts";

/**
 * The earnings form takes rupees from the user and must send integer paise.
 *
 * This mirrors the conversion in EarningsPage exactly. It is tested separately
 * because a rounding mistake here silently changes the amount of money a creator
 * withdraws — parseFloat("12.10") * 100 is 1209.9999999999998 in binary floating
 * point, so a bare Math.floor or a truncating cast loses a paise on ordinary
 * input.
 */
const toMinor = (rupees) => {
  const parsed = Number.parseFloat(rupees);
  return Number.isFinite(parsed) ? Math.round(parsed * 100) : Number.NaN;
};

describe("rupees to paise conversion", () => {
  test("converts whole rupees exactly", () => {
    expect(toMinor("1")).toBe(100);
    expect(toMinor("700")).toBe(70000);
    expect(toMinor("1299")).toBe(129900);
  });

  test("survives the float-drift cases", () => {
    // Each of these has a non-terminating binary representation. Math.round is
    // what keeps them exact; truncation would drop a paise.
    expect(toMinor("12.10")).toBe(1210);
    expect(toMinor("0.07")).toBe(7);
    expect(toMinor("1.15")).toBe(115);
    expect(toMinor("8.29")).toBe(829);
    expect(toMinor("35.35")).toBe(3535);
  });

  test("handles sub-rupee amounts", () => {
    expect(toMinor("0.01")).toBe(1);
    expect(toMinor("0.99")).toBe(99);
  });

  test("yields NaN for non-numeric input rather than zero", () => {
    // Zero would look like a valid free payout; NaN is rejected by the validator.
    expect(Number.isNaN(toMinor(""))).toBe(true);
    expect(Number.isNaN(toMinor("abc"))).toBe(true);
  });

  test("a converted amount is always an integer", () => {
    for (const r of ["0.01", "1.99", "12.10", "700.55", "1299.01", "88888.88"]) {
      expect(Number.isInteger(toMinor(r))).toBe(true);
    }
  });
});

describe("validation against the converted amount", () => {
  const balance = { available_minor: 70000, accrued_minor: 70000, currency: "INR" };

  test("accepts an amount exactly equal to the balance", () => {
    expect(payoutRequestError(toMinor("700"), balance)).toBeNull();
  });

  test("rejects one paise over the balance", () => {
    expect(payoutRequestError(toMinor("700.01"), balance)).toBe(
      "Amount exceeds your available balance"
    );
  });

  test("rejects non-numeric input via NaN", () => {
    expect(payoutRequestError(toMinor("abc"), balance)).toBe("Enter a valid amount");
  });

  test("rejects a request when the balance failed to load", () => {
    // A failed balance fetch must not read as unlimited funds.
    expect(payoutRequestError(toMinor("700"), null)).toBe("Balance is unavailable");
  });
});
