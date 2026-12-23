// SPDX-License-Identifier: Apache-2.0
import { expect, it } from "vitest";
import { isQuiet } from "../src/session";

const at = (time: string) => new Date(`2026-12-22T${time}:00Z`);

it("knows the quiet hours, over midnight and in the user's time zone", () => {
  expect(isQuiet({ quiet: null, tz: "UTC" }, at("23:00"))).toBe(false);
  const night = { quiet: [20.5, 7] as [number, number], tz: "UTC" };
  expect(["20:29", "20:30", "00:00", "06:59", "07:00"].map((time) => isQuiet(night, at(time)))).toEqual([false, true, true, true, false]);
  const lunch = { quiet: [12, 13] as [number, number], tz: "UTC" };
  expect(["11:59", "12:00", "13:00"].map((time) => isQuiet(lunch, at(time)))).toEqual([false, true, false]);
  expect(isQuiet({ ...lunch, tz: "Asia/Dubai" }, at("08:30"))).toBe(true);
});
