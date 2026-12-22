// SPDX-License-Identifier: Apache-2.0
/** Where records stand on a calendar, and what moving them writes. */
import type { ArchNode, Fields } from "@modora/core";
import { describe, expect, it } from "vitest";
import { type CalendarEvent, choicesOf, dayBlocks, fitBars, lastDay, moveSpan, rangeDomain, resizeSpan, setupOf, shownDays, type Span, spanOf, spanValues, toneFor, turn, weekBars } from "../src/calendar-data";

const info = (type: string, extra: Record<string, unknown> = {}) => ({ type, string: type, ...extra }) as unknown as Fields[string];
const FIELDS: Fields = {
  start: info("datetime"),
  stop: info("datetime"),
  whole: info("boolean"),
  day: info("date"),
  user_id: info("many2one"),
  kind: info("selection", { selection: [["call", "Call"], ["visit", "Visit"]] }),
  tag_ids: info("many2many"),
};
const arch = (attrs: Record<string, unknown>): ArchNode => ({ tag: "calendar", attrs, children: [] });
const TIMED = setupOf(arch({ date_start: "start", date_stop: "stop", all_day: "whole", color: "user_id" }), FIELDS)!;
const DAILY = setupOf(arch({ date_start: "day" }), FIELDS)!;
const event = (id: number, span: Partial<Span>): CalendarEvent => ({ id, title: `E${id}`, record: {}, allDay: false, from: { day: "2026-12-22", minute: 600 }, to: { day: "2026-12-22", minute: 660 }, ...span });
/** A moment of the tests' time zone as the server writes it. */
const utc = (local: string) => new Date(local).toISOString().slice(0, 19).replace("T", " ");

describe("where a record stands", () => {
  it("reads and writes the user's time", () => {
    const record = { id: 1, start: utc("2026-12-22T10:00"), stop: utc("2026-12-22T11:30"), whole: false };
    const span = spanOf(TIMED, record)!;
    expect(span).toEqual({ allDay: false, from: { day: "2026-12-22", minute: 600 }, to: { day: "2026-12-22", minute: 690 } });
    expect(spanValues(TIMED, span)).toEqual({ start: record.start, stop: record.stop, whole: false });
    expect(spanValues(TIMED, moveSpan(span, 1, 30)).start).toBe(utc("2026-12-23T10:30"));
  });

  it("keeps whole days the same in every time zone", () => {
    const span = spanOf(TIMED, { id: 1, start: "2026-12-22 00:00:00", stop: "2026-12-24 00:00:00", whole: true })!;
    expect([span.from.day, lastDay(span)]).toEqual(["2026-12-22", "2026-12-24"]);
    expect(spanValues(TIMED, moveSpan(span, 7))).toEqual({ start: "2026-12-29 00:00:00", stop: "2026-12-31 00:00:00", whole: true });
    expect(spanOf(DAILY, { id: 1, day: "2026-12-22" })).toMatchObject({ allDay: true, to: { day: "2026-12-22" } });
    expect(spanValues(DAILY, spanOf(DAILY, { day: "2026-12-22" })!)).toEqual({ day: "2026-12-22" });
    expect(spanOf(DAILY, { day: null })).toBeNull();
  });

  it("does not shrink to nothing, and ends at midnight on its own day", () => {
    const one = event(1, {});
    expect(resizeSpan(one, 0, -600).to.minute).toBe(615);
    expect(resizeSpan({ ...one, allDay: true }, -3).to.day).toBe("2026-12-22");
    const late = { ...one, to: { day: "2026-12-23", minute: 0 } };
    expect(lastDay(late)).toBe("2026-12-22");
    expect(spanValues(TIMED, { ...one, to: { day: "2026-12-22", minute: 1440 } }).stop).toBe(utc("2026-12-23T00:00"));
  });
});

describe("the days shown", () => {
  it("are whole weeks from the locale's first day", () => {
    const us = shownDays("month", "2026-12-22", "en-US");
    expect([us[0], us.at(-1), us.length]).toEqual(["2026-11-29", "2027-01-02", 35]);
    expect(shownDays("month", "2026-12-22", "de-DE")[0]).toBe("2026-11-30");
    expect(shownDays("week", "2026-12-22", "en-US")[0]).toBe("2026-12-20");
    expect(shownDays("day", "2026-12-22")).toEqual(["2026-12-22"]);
    expect(turn("month", "2026-01-31", 1)).toBe("2026-02-01");
    expect(turn("week", "2026-12-30", 1)).toBe("2027-01-06");
  });

  it("are read with one condition, records without an end included", () => {
    expect(rangeDomain(DAILY, ["2026-12-20", "2026-12-26"])).toEqual([["day", ">=", "2026-12-20"], ["day", "<", "2026-12-27"]]);
    expect(rangeDomain(TIMED, ["2026-12-22"])).toEqual(["&", ["start", "<", "2026-12-24"], "|", ["stop", ">=", "2026-12-21"], "&", ["stop", "=", false], ["start", ">=", "2026-12-21"]]);
  });
});

describe("sharing the room", () => {
  const week = shownDays("week", "2026-12-22", "en-US");
  it("gives each bar of a week a lane, cut at the week's ends", () => {
    const long = event(1, { allDay: true, from: { day: "2026-12-18", minute: 0 }, to: { day: "2026-12-22", minute: 1440 } });
    const same = event(2, {});
    const next = event(3, { from: { day: "2026-12-23", minute: 540 }, to: { day: "2026-12-23", minute: 600 } });
    const bars = weekBars([next, same, long], week);
    expect(bars.map((bar) => [bar.event.id, bar.column, bar.span, bar.lane, bar.before, bar.after])).toEqual([
      [1, 0, 3, 0, true, false],
      [2, 2, 1, 1, false, false],
      [3, 3, 1, 0, false, false],
    ]);
  });

  it("keeps the last lane for the count where a day has too many", () => {
    const three = weekBars([event(1, {}), event(2, {}), event(3, {})], week);
    expect(fitBars(three, 7, 3).shown).toHaveLength(3);
    const { shown, under } = fitBars(three, 7, 2);
    expect(shown.map((bar) => bar.event.id)).toEqual([1]);
    expect(under).toEqual([0, 0, 2, 0, 0, 0, 0]);
  });

  it("puts blocks at the same time side by side", () => {
    const at = (id: number, from: number, to: number) => event(id, { from: { day: "2026-12-22", minute: from }, to: { day: "2026-12-22", minute: to } });
    const blocks = dayBlocks([at(1, 540, 660), at(2, 600, 720), at(3, 660, 700), at(4, 800, 860)], "2026-12-22");
    expect(blocks.map((block) => [block.event.id, block.left, block.width])).toEqual([[1, 0, 0.5], [2, 0.5, 0.5], [3, 0, 0.5], [4, 0, 1]]);
  });
});

describe("colours and filters", () => {
  it("follow the value", () => {
    expect(toneFor(FIELDS, "user_id", { id: 3, display_name: "Ann" })).toBe("md-tone-3");
    expect(toneFor(FIELDS, "kind", "visit")).toBe("md-tone-2");
    expect(toneFor(FIELDS, "user_id", null)).toBe("md-tone-other");
    expect(choicesOf(FIELDS, "tag_ids", [{ id: 1, display_name: "A" }, { id: 2, display_name: "B" }]).map((one) => one.key)).toEqual(["1", "2"]);
    expect(choicesOf(FIELDS, "kind", null)).toEqual([{ key: "", label: "None" }]);
  });
});
