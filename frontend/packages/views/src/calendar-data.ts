// SPDX-License-Identifier: Apache-2.0
/** Where records stand on a calendar: days and minutes in the user's time, what a move or a
 * new length writes, and how bars and blocks share the room of a week or a day.
 *
 * Days are `YYYY-MM-DD` strings and times minutes of the day, so a day keeps its hours when
 * clocks change. Records that take whole days (dates, or datetimes with the all-day field
 * set) name their first and last day; those keep the same days in every time zone. */

import { t } from "@modora/i18n";
import type { ArchNode, Fields } from "@modora/core";
import { toLocalInput, toServerDatetime } from "@modora/fields";
import { addDays, addMonths, firstWeekday, fromDay, pad } from "@modora/ui";

/** The agenda, a list of the days that have records, is for narrow screens. */
export type Mode = "month" | "week" | "day" | "agenda";
/** The days an agenda looks ahead. */
export const AHEAD = 28;

/** The fields of a calendar view. */
export interface CalendarSetup {
  start: string;
  stop: string | null;
  allDay: string | null;
  color: string | null;
  /** The dates have a time of day. */
  timed: boolean;
}

export interface Moment {
  day: string;
  /** Minutes since midnight, 0 to 1440. */
  minute: number;
}

/** The time a record takes. A whole-day one ends with its last day, another at `to`. */
export interface Span {
  allDay: boolean;
  from: Moment;
  to: Moment;
}

export interface CalendarEvent extends Span {
  id: number;
  title: string;
  record: Record<string, any>;
}

export const DAY = 24 * 60;
/** Moves in the hours snap to this many minutes. */
export const STEP = 15;
/** How long a record without an end is drawn. */
const LENGTH = 60;

export function setupOf(arch: ArchNode, fields: Fields): CalendarSetup | null {
  const known = (name: unknown) => (typeof name === "string" && fields[name] ? name : null);
  const start = known(arch.attrs.date_start);
  if (!start) return null;
  return { start, stop: known(arch.attrs.date_stop), allDay: known(arch.attrs.all_day), color: known(arch.attrs.color), timed: fields[start].type === "datetime" };
}

const minutesOf = (moment: Moment) => Math.round(fromUtcDay(moment.day) / 60_000) + moment.minute;
const fromUtcDay = (day: string) => Date.parse(`${day}T00:00:00Z`);
const momentOf = (minutes: number): Moment => {
  const day = Math.floor(minutes / DAY);
  return { day: new Date(day * DAY * 60_000).toISOString().slice(0, 10), minute: minutes - day * DAY };
};
/** The minutes from one moment to another. */
export const between = (from: Moment, to: Moment) => minutesOf(to) - minutesOf(from);
export const later = (moment: Moment, minutes: number): Moment => momentOf(minutesOf(moment) + minutes);
export const daysBetween = (from: string, to: string) => Math.round((fromUtcDay(to) - fromUtcDay(from)) / 86_400_000);

function localMoment(value: string): Moment {
  const local = toLocalInput(value);
  return { day: local.slice(0, 10), minute: Number(local.slice(11, 13)) * 60 + Number(local.slice(14, 16)) };
}

/** Where a record stands; `null` without a start. */
export function spanOf(setup: CalendarSetup, record: Record<string, any>): Span | null {
  const start = record[setup.start];
  if (!start) return null;
  const stop = setup.stop ? record[setup.stop] : null;
  if (!setup.timed || (setup.allDay && record[setup.allDay])) {
    const first = String(start).slice(0, 10);
    const last = stop ? String(stop).slice(0, 10) : first;
    return { allDay: true, from: { day: first, minute: 0 }, to: { day: last < first ? first : last, minute: DAY } };
  }
  const from = localMoment(String(start));
  const to = stop ? localMoment(String(stop)) : later(from, LENGTH);
  return { allDay: false, from, to: between(from, to) < 0 ? from : to };
}

/** The values that put a record at a span. */
export function spanValues(setup: CalendarSetup, span: Span): Record<string, unknown> {
  const write = (moment: Moment) => {
    if (!setup.timed) return moment.day;
    if (span.allDay) return `${moment.day} 00:00:00`;
    const at = later(moment, 0); // 24:00 is the next day's 0:00
    return toServerDatetime(`${at.day}T${clock(at.minute)}`);
  };
  return {
    [setup.start]: write(span.from),
    ...(setup.stop ? { [setup.stop]: write(span.to) } : {}),
    ...(setup.allDay ? { [setup.allDay]: span.allDay } : {}),
  };
}

export const clock = (minute: number) => `${pad(Math.floor(minute / 60) % 24)}:${pad(minute % 60)}`;

/** The last day a span touches (one that ends at midnight does not touch the next). */
export function lastDay(span: Span): string {
  if (span.allDay || span.to.minute > 0 || span.to.day <= span.from.day) return span.to.day;
  return addDays(span.to.day, -1);
}

/** The span moved by whole days and minutes. */
export function moveSpan(span: Span, days: number, minutes = 0): Span {
  if (span.allDay) return { ...span, from: { ...span.from, day: addDays(span.from.day, days) }, to: { ...span.to, day: addDays(span.to.day, days) } };
  const by = days * DAY + minutes;
  return { ...span, from: later(span.from, by), to: later(span.to, by) };
}

/** The span with its end moved; it keeps at least a day, or one step. */
export function resizeSpan(span: Span, days: number, minutes = 0): Span {
  if (span.allDay) {
    const day = addDays(span.to.day, days);
    return { ...span, to: { ...span.to, day: day < span.from.day ? span.from.day : day } };
  }
  const to = later(span.to, days * DAY + minutes);
  return { ...span, to: between(span.from, to) < STEP ? later(span.from, STEP) : to };
}

/** The days a calendar shows around `day`: whole weeks for a month. */
export function shownDays(mode: Mode, day: string, locale?: string): string[] {
  if (mode === "day") return [day];
  if (mode === "agenda") return Array.from({ length: AHEAD }, (_, i) => addDays(day, i));
  const first = firstWeekday(locale);
  const weekStart = (of: string) => addDays(of, -((fromDay(of).getDay() - first + 7) % 7));
  if (mode === "week") return Array.from({ length: 7 }, (_, i) => addDays(weekStart(day), i));
  const month = `${day.slice(0, 8)}01`;
  const start = weekStart(month);
  const end = addDays(addMonths(month, 1), -1);
  const weeks = Math.ceil((daysBetween(start, end) + 1) / 7);
  return Array.from({ length: weeks * 7 }, (_, i) => addDays(start, i));
}

/** The day to show after (`by` 1) or before (-1) this one. */
export function turn(mode: Mode, day: string, by: number): string {
  return mode === "month" ? addMonths(`${day.slice(0, 8)}01`, by) : addDays(day, mode === "week" ? 7 * by : mode === "agenda" ? AHEAD * by : by);
}

/** The records that touch the shown days. The bounds are a day wider than shown: whole-day
 * records have no time zone, the others the user's. */
export function rangeDomain(setup: CalendarSetup, days: string[]): unknown[] {
  const [from, until] = [addDays(days[0], setup.timed ? -1 : 0), addDays(days[days.length - 1], setup.timed ? 2 : 1)];
  if (!setup.stop) return [[setup.start, ">=", from], [setup.start, "<", until]];
  return ["&", [setup.start, "<", until], "|", [setup.stop, ">=", from], "&", [setup.stop, "=", false], [setup.start, ">=", from]];
}

const order = (a: CalendarEvent, b: CalendarEvent) =>
  between(b.from, a.from) || Number(b.allDay) - Number(a.allDay) || between(b.from, b.to) - between(a.from, a.to) || a.id - b.id;

export interface Bar {
  event: CalendarEvent;
  /** The first column (0) and how many it covers. */
  column: number;
  span: number;
  lane: number;
  /** It begins before, or goes on after, these days. */
  before: boolean;
  after: boolean;
}

/** The bars of a row of days, each in the first lane that is free. */
export function weekBars(events: CalendarEvent[], days: string[]): Bar[] {
  const [first, last] = [days[0], days[days.length - 1]];
  const free: number[] = []; // by lane: the first column still free
  const bars: Bar[] = [];
  const shown = events.filter((event) => event.from.day <= last && lastDay(event) >= first);
  // what began before these days keeps to the top, like the longest of a day
  const length = (event: CalendarEvent) => daysBetween(event.from.day, lastDay(event));
  shown.sort((a, b) => (a.from.day < b.from.day ? -1 : a.from.day > b.from.day ? 1 : length(b) - length(a) || order(a, b)));
  for (const event of shown) {
    const column = Math.max(0, daysBetween(first, event.from.day));
    const end = Math.min(days.length - 1, daysBetween(first, lastDay(event)));
    let lane = free.findIndex((at) => at <= column);
    if (lane < 0) lane = free.length;
    free[lane] = end + 1;
    bars.push({ event, column, span: end - column + 1, lane, before: event.from.day < first, after: lastDay(event) > last });
  }
  return bars;
}

/** Which bars show in a week with room for `room` lanes. A day with more keeps its last lane
 * for "2 more"; `under` counts what that stands for, by day. */
export function fitBars(bars: Bar[], columns: number, room: number): { shown: Bar[]; under: number[] } {
  const depth = Array.from({ length: columns }, () => 0);
  const each = (bar: Bar, run: (column: number) => void) => {
    for (let i = bar.column; i < bar.column + bar.span; i++) run(i);
  };
  for (const bar of bars) each(bar, (i) => (depth[i] = Math.max(depth[i], bar.lane + 1)));
  const under = depth.map(() => 0);
  const shown = bars.filter((bar) => {
    const full = depth.slice(bar.column, bar.column + bar.span).some((lanes) => lanes > room);
    if (!full || bar.lane < room - 1) return true;
    each(bar, (i) => under[i]++);
    return false;
  });
  return { shown, under };
}

export interface Block {
  event: CalendarEvent;
  top: number;
  bottom: number;
  /** Its place among those at the same time: the left and width, as shares of the day. */
  left: number;
  width: number;
}

/** The blocks of a day in its hours; those at the same time stand side by side. */
export function dayBlocks(events: CalendarEvent[], day: string): Block[] {
  const own = events
    .filter((event) => !event.allDay && event.from.day <= day && lastDay(event) >= day)
    .map((event) => {
      const top = event.from.day < day ? 0 : event.from.minute;
      const bottom = event.to.day > day ? DAY : event.to.minute;
      return { event, top, bottom: Math.max(bottom, top + STEP), left: 0, width: 1 };
    })
    .sort((a, b) => a.top - b.top || b.bottom - a.bottom || a.event.id - b.event.id);
  let cluster: Block[] = [];
  let columns: number[] = []; // by column: the minute it is free again
  const close = () => {
    for (const block of cluster) {
      block.left /= columns.length;
      block.width = 1 / columns.length;
    }
    cluster = [];
    columns = [];
  };
  for (const block of own) {
    if (columns.length && columns.every((until) => until <= block.top)) close();
    let column = columns.findIndex((until) => until <= block.top);
    if (column < 0) column = columns.length;
    columns[column] = block.bottom;
    block.left = column;
    cluster.push(block);
  }
  close();
  return own;
}

// ------------------------------------------------------------------ colours and filters

export interface Choice {
  /** The same for the same value: a record's id, a selection's key. */
  key: string;
  label: string;
}

/** The values of a field as choices: a record's, a selection's, every one of several. */
export function choicesOf(fields: Fields, name: string, value: unknown): Choice[] {
  const field = fields[name];
  if (Array.isArray(value)) return value.length ? value.flatMap((one) => choicesOf(fields, name, one)) : [{ key: "", label: t("None") }];
  if (field?.type === "boolean") return [{ key: String(Boolean(value)), label: value ? field.string : t("Not {string}", { string: field.string.toLowerCase() }) }];
  if (value === null || value === undefined || value === false) return [{ key: "", label: t("None") }];
  if (typeof value === "object") {
    const { id, display_name: label } = value as { id: number; display_name?: string };
    return [{ key: String(id), label: label ?? `#${id}` }];
  }
  if (field?.type === "selection") return [{ key: String(value), label: field.selection?.find(([key]) => key === value)?.[1] ?? String(value) }];
  return [{ key: String(value), label: String(value) }];
}

/** The class of a value's colour. It follows the value, whatever else shows. */
export function toneFor(fields: Fields, name: string | null, value: unknown): string {
  if (!name) return "md-tone-1";
  const [{ key }] = choicesOf(fields, name, value);
  const field = fields[name];
  if (key === "") return "md-tone-other";
  if (field.type === "selection") return `md-tone-${(Math.max(0, field.selection?.findIndex(([one]) => one === key) ?? 0) % 8) + 1}`;
  if (field.type === "boolean") return key === "true" ? "md-tone-1" : "md-tone-other";
  const number = Number(key);
  return Number.isInteger(number) ? `md-tone-${((((number - 1) % 8) + 8) % 8) + 1}` : "md-tone-1";
}
