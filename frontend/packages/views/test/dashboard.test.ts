// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";
import { bound, changeOf, comparedPeriods, lastSpan, periodStart } from "../src/dashboard-data";

const day = (text: string) => new Date(`${text}T15:30:00`);
const iso = (date: Date) => `${date.getFullYear()}-${date.getMonth() + 1}-${date.getDate()}`;

describe("the periods of a dashboard", () => {
  it("start on the first day of the day, week, month, quarter and year", () => {
    const now = day("2026-12-22"); // a Tuesday
    expect(iso(periodStart(now, "day"))).toBe("2026-12-22");
    expect(iso(periodStart(now, "week"))).toBe("2026-12-21");
    expect(iso(periodStart(now, "month"))).toBe("2026-12-1");
    expect(iso(periodStart(now, "quarter", -1))).toBe("2026-7-1");
    expect(iso(periodStart(now, "year", 1))).toBe("2027-1-1");
    expect(iso(periodStart(day("2026-12-20"), "week"))).toBe("2026-12-14"); // Sunday ends a week
  });

  it("compare with the same stretch of the period before", () => {
    expect(comparedPeriods("month", day("2026-12-22"))).toEqual({ current: ["2026-12-01", "2026-12-23"], previous: ["2026-11-01", "2026-11-23"] });
    expect(comparedPeriods("day", day("2026-01-01"))).toEqual({ current: ["2026-01-01", "2026-01-02"], previous: ["2025-12-31", "2026-01-01"] });
    // a shorter month before: all of it, and nothing of this one
    expect(comparedPeriods("month", day("2026-03-31")).previous).toEqual(["2026-02-01", "2026-03-01"]);
    // across a change of the clocks
    expect(comparedPeriods("quarter", day("2026-04-10")).previous).toEqual(["2026-01-01", "2026-01-11"]);
  });

  it("count the running period among the last ones", () => {
    const now = day("2026-12-22");
    expect(lastSpan("12 months", now)).toEqual(["2026-01-01", "2027-01-01"]);
    expect(lastSpan("1 month", now)).toEqual(["2026-12-01", "2027-01-01"]);
    expect(lastSpan("30 days", now)).toEqual(["2026-11-23", "2026-12-23"]);
    expect(lastSpan("8 weeks", now)).toEqual(["2026-11-02", "2026-12-28"]);
  });

  it("compare days with dates, and with datetimes in UTC", () => {
    expect(bound("2026-12-01", "date")).toBe("2026-12-01");
    expect(bound("2026-12-01", "datetime")).toBe(new Date("2026-12-01T00:00").toISOString().slice(0, 19).replace("T", " "));
  });
});

it("says how a number changed", () => {
  expect(changeOf(150, 100)).toEqual({ ratio: 0.5, direction: "up" });
  expect(changeOf(null, 100)).toEqual({ ratio: -1, direction: "down" });
  expect(changeOf(5, 0)).toEqual({ ratio: null, direction: "up" });
  expect(changeOf(0, null)).toEqual({ ratio: null, direction: "same" });
  expect(changeOf(-50, -100)).toEqual({ ratio: 0.5, direction: "up" });
});
