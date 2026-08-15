import { describe, expect, test } from "bun:test";

import {
  distributionPercentages,
  formatAverageRating,
  MAX_RATING,
  MAX_REVIEW_PAGE_SIZE,
  MIN_RATING,
} from "../services/reviews/reviews.ts";

describe("formatAverageRating", () => {
  test("returns null for an unrated course", () => {
    // Deliberately null rather than "0.0": a zero would render as though the
    // course had been rated zero stars, which is a different claim from
    // "nobody has rated it".
    expect(formatAverageRating(null)).toBeNull();
  });

  test("returns null for NaN rather than the string 'NaN'", () => {
    expect(formatAverageRating(Number.NaN)).toBeNull();
  });

  test("renders one decimal place", () => {
    expect(formatAverageRating(4)).toBe("4.0");
    expect(formatAverageRating(4.25)).toBe("4.3");
    expect(formatAverageRating(3.94)).toBe("3.9");
  });

  test("distinguishes a genuine zero average from unrated", () => {
    // A real 0 average cannot occur (minimum rating is 1), but if the API ever
    // sent one it must not be silently swallowed as "unrated".
    expect(formatAverageRating(0)).toBe("0.0");
  });
});

describe("distributionPercentages", () => {
  const distribution = { one: 1, two: 1, three: 2, four: 6, five: 10 };

  test("returns all zeroes when there are no reviews", () => {
    // Guards the division by zero that would otherwise render "NaN%".
    expect(distributionPercentages({ one: 0, two: 0, three: 0, four: 0, five: 0 }, 0))
      .toEqual({ one: 0, two: 0, three: 0, four: 0, five: 0 });
  });

  test("treats a negative or missing total as no reviews", () => {
    expect(distributionPercentages(distribution, -5))
      .toEqual({ one: 0, two: 0, three: 0, four: 0, five: 0 });
    expect(distributionPercentages(distribution, undefined))
      .toEqual({ one: 0, two: 0, three: 0, four: 0, five: 0 });
  });

  test("computes each star level as a percentage of the total", () => {
    expect(distributionPercentages(distribution, 20)).toEqual({
      one: 5,
      two: 5,
      three: 10,
      four: 30,
      five: 50,
    });
  });

  test("never emits NaN for any input", () => {
    for (const total of [0, -1, 1, 3, 7, 100]) {
      const result = distributionPercentages(distribution, total);
      for (const value of Object.values(result)) {
        expect(Number.isNaN(value)).toBe(false);
      }
    }
  });

  test("a single review is rendered as 100 percent", () => {
    expect(distributionPercentages({ one: 0, two: 0, three: 0, four: 0, five: 1 }, 1).five)
      .toBe(100);
  });
});

describe("client constants match the API contract", () => {
  test("rating bounds mirror the backend validation", () => {
    // Backend: PydanticField(ge=1, le=5). Drifting from this would let the UI
    // submit a value the API rejects.
    expect(MIN_RATING).toBe(1);
    expect(MAX_RATING).toBe(5);
  });

  test("page size cap mirrors the backend Query limit", () => {
    // Backend: Query(default=10, ge=1, le=50).
    expect(MAX_REVIEW_PAGE_SIZE).toBe(50);
  });
});
