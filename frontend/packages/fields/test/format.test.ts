// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";
import { today } from "../../core/src/session";
import { formatNumber } from "../src/format";

describe("cached formatters", () => {
  it("keeps one number format per precision", () => {
    expect(formatNumber(1234.5, 2)).toBe(new Intl.NumberFormat(navigator.language, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(1234.5));
    expect(formatNumber(1234.5, 0)).toBe(new Intl.NumberFormat(navigator.language, { maximumFractionDigits: 0 }).format(1234.5));
    expect(formatNumber(0.125)).toBe(new Intl.NumberFormat(navigator.language, { maximumFractionDigits: 20 }).format(0.125));
    expect(formatNumber(1234.5, 2)).toBe(formatNumber(1234.5, 2));
  });

  it("gives today per time zone", () => {
    const at = (tz: string) => new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
    for (const tz of ["Pacific/Kiritimati", "Pacific/Pago_Pago", "UTC"]) {
      expect(today(tz)).toBe(at(tz));
      expect(today(tz)).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    }
    expect(today(null)).toBe(new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date()));
  });
});
