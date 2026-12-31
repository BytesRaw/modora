// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";
import { today } from "../../core/src/session";
import type { FieldInfo } from "@modora/core";
import { decimalsOf, formatNumber, formatValue } from "../src/format";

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

describe("the decimals of a number", () => {
  const amount = { type: "monetary" } as FieldInfo;
  it("shows those its currency has", () => {
    expect(formatValue(amount, 12)).toBe(formatNumber(12, 2));
    expect(formatValue(amount, 1.234)).toBe(formatNumber(1.234, 3)); // dinars
  });
  it("shows those a quantity has", () => {
    const quantity = { type: "float", digits: [16, 6] } as unknown as FieldInfo;
    expect(formatValue(quantity, 1)).toBe(formatNumber(1, 2));
    expect(formatValue(quantity, 0.125)).toBe(formatNumber(0.125, 3));
    expect(decimalsOf({ type: "integer" } as FieldInfo)).toEqual([0, 0]);
  });
});
