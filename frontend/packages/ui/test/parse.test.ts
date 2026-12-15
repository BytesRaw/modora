// SPDX-License-Identifier: Apache-2.0
import { expect, test } from "vitest";
import {
  addMonths,
  firstWeekday,
  formatBytes,
  formatDuration,
  parseDay,
  parseDuration,
  parseLocaleNumber,
  parseTime,
  sanitizeHtml,
} from "../src";

test("numbers are read in the user's format", () => {
  expect(parseLocaleNumber("1,234.5", "en-US")).toBe(1234.5);
  expect(parseLocaleNumber("1.234,5", "de-DE")).toBe(1234.5);
  expect(parseLocaleNumber("2.5", "de-DE")).toBe(2.5); // no thousands there: the decimal mark
  expect(parseLocaleNumber("1.234", "de-DE")).toBe(1234);
  expect(parseLocaleNumber("  -12 ", "en-US")).toBe(-12);
  expect(parseLocaleNumber("", "en-US")).toBeNull();
  expect(parseLocaleNumber("12a", "en-US")).toBeNaN();
});

test("durations", () => {
  expect(parseDuration("1:30")).toBe(1.5);
  expect(parseDuration("90m")).toBe(1.5);
  expect(parseDuration("1h 15m")).toBe(1.25);
  expect(parseDuration("2,5")).toBe(2.5);
  expect(parseDuration("soon")).toBeNaN();
  expect(formatDuration(8.5)).toBe("8:30");
  expect(formatDuration(-0.25)).toBe("-0:15");
});

test("days are typed in the locale's order", () => {
  const today = new Date(2026, 11, 15);
  expect(parseDay("22/11/2026", "en-GB", today)).toBe("2026-11-22");
  expect(parseDay("11/22/2026", "en-US", today)).toBe("2026-11-22");
  expect(parseDay("22.11.26", "de-DE", today)).toBe("2026-11-22");
  expect(parseDay("2026-11-22", "en-US", today)).toBe("2026-11-22");
  expect(parseDay("3/4", "en-GB", today)).toBe("2026-04-03"); // no year: this year
  expect(parseDay("31/02/2026", "en-GB", today)).toBeNull();
  expect(parseDay("soon", "en-GB", today)).toBeNull();
  expect(addMonths("2026-01-31", 1)).toBe("2026-02-28");
  expect(firstWeekday("en-US")).toBe(0);
  expect(firstWeekday("de-DE")).toBe(1);
});

test("times", () => {
  expect(parseTime("9")).toBe("09:00");
  expect(parseTime("9:30")).toBe("09:30");
  expect(parseTime("0930")).toBe("09:30");
  expect(parseTime("9.30 pm")).toBe("21:30");
  expect(parseTime("12am")).toBe("00:00");
  expect(parseTime("25:00")).toBeNull();
});

test("file sizes", () => {
  expect(formatBytes(512, "en-US")).toBe("512 B");
  expect(formatBytes(184_320, "en-US")).toBe("184 kB");
  expect(formatBytes(3_100_000, "en-US")).toBe("3.1 MB");
});

test("stored HTML is cleaned before it is shown or edited", () => {
  expect(sanitizeHtml('<p onclick="x()">Hi <b>there</b></p>')).toBe("<p>Hi <b>there</b></p>");
  expect(sanitizeHtml('<img src=x onerror="alert(1)">text')).toBe("text");
  expect(sanitizeHtml("<script>alert(1)</script><p>ok</p>")).toBe("<p>ok</p>");
  expect(sanitizeHtml('<a href="javascript:alert(1)">x</a>')).toBe("<a>x</a>");
  expect(sanitizeHtml('<a href="https://example.com">x</a>')).toBe(
    '<a href="https://example.com" rel="noopener noreferrer nofollow" target="_blank">x</a>',
  );
  expect(sanitizeHtml('<svg><a href="#"><circle/></a></svg><style>p{}</style>')).toBe("");
  expect(sanitizeHtml("<font color=red>kept text</font>")).toBe("kept text");
});
