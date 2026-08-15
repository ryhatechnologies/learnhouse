import { describe, expect, test } from "bun:test";

import { formatMinorUnits } from "../lib/format.ts";
import {
  isPayoutInFlight,
  payoutRequestError,
} from "../services/commerce/earnings.ts";

describe("formatMinorUnits", () => {
  test("converts paise to rupees, not the raw integer", () => {
    // The bug this guards: rendering 129900 as "₹129,900.00" instead of
    // "₹1,299.00" — a 100x overstatement of every price on screen.
    const formatted = formatMinorUnits(129900, "INR", "en");
    expect(formatted).toContain("1,299");
    expect(formatted).not.toContain("129,900");
  });

  test("renders sub-rupee amounts with both decimal places", () => {
    // 5 paise must be 0.05, never 0.5.
    expect(formatMinorUnits(5, "INR", "en")).toContain("0.05");
  });

  test("renders zero as a real amount", () => {
    expect(formatMinorUnits(0, "INR", "en")).toContain("0.00");
  });

  test("keeps the two-decimal shape across magnitudes", () => {
    for (const [minor, expected] of [
      [1, "0.01"],
      [10, "0.10"],
      [100, "1.00"],
      [1050, "10.50"],
      [100000, "1,000.00"],
    ]) {
      expect(formatMinorUnits(minor, "INR", "en")).toContain(expected);
    }
  });

  test("honours the requested currency", () => {
    expect(formatMinorUnits(129900, "USD", "en")).toContain("1,299");
  });
});

describe("isPayoutInFlight", () => {
  test("in-flight statuses still reserve the balance", () => {
    // These are why available_minor is lower than accrued_minor; treating them
    // as settled would let the same balance be withdrawn twice.
    expect(isPayoutInFlight("REQUESTED")).toBe(true);
    expect(isPayoutInFlight("APPROVED")).toBe(true);
    expect(isPayoutInFlight("PROCESSING")).toBe(true);
  });

  test("settled and released statuses do not", () => {
    expect(isPayoutInFlight("PAID")).toBe(false);
    expect(isPayoutInFlight("FAILED")).toBe(false);
    expect(isPayoutInFlight("CANCELLED")).toBe(false);
  });
});

describe("payoutRequestError", () => {
  const balance = { available_minor: 70000, accrued_minor: 70000, currency: "INR" };

  test("accepts an amount within the available balance", () => {
    expect(payoutRequestError(70000, balance)).toBeNull();
    expect(payoutRequestError(1, balance)).toBeNull();
  });

  test("rejects more than is available", () => {
    // One paise over must fail, not round down to the balance.
    expect(payoutRequestError(70001, balance)).toBe(
      "Amount exceeds your available balance"
    );
  });

  test("rejects zero and negative amounts", () => {
    expect(payoutRequestError(0, balance)).toBe("Amount must be greater than zero");
    expect(payoutRequestError(-500, balance)).toBe(
      "Amount must be greater than zero"
    );
  });

  test("rejects a fractional amount", () => {
    // Minor units are integers; 100.5 paise is not a real amount and the API
    // would reject it.
    expect(payoutRequestError(100.5, balance)).toBe("Enter a valid amount");
    expect(payoutRequestError(Number.NaN, balance)).toBe("Enter a valid amount");
  });

  test("refuses when the balance is unknown", () => {
    // A failed balance fetch must not read as "unlimited".
    expect(payoutRequestError(1000, null)).toBe("Balance is unavailable");
  });

  test("enforces the minimum payout when one is set", () => {
    expect(payoutRequestError(50000, balance, 100000)).toBe(
      "Amount is below the minimum payout"
    );
    expect(payoutRequestError(100000, { ...balance, available_minor: 200000 }, 100000))
      .toBeNull();
  });

  test("checks the minimum before the balance ceiling", () => {
    // Both conditions fail here; the minimum is the more actionable message.
    const small = { available_minor: 500, accrued_minor: 500, currency: "INR" };
    expect(payoutRequestError(600, small, 100000)).toBe(
      "Amount is below the minimum payout"
    );
  });
});
