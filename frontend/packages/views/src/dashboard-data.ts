// SPDX-License-Identifier: Apache-2.0
/** The periods of a dashboard's numbers and tiles, in the user's time. */

import { locale } from "@modora/i18n";
import { toServerDatetime } from "@modora/fields";

export type Unit = "day" | "week" | "month" | "quarter" | "year";
/** From a day, until (without) another: local dates, `YYYY-MM-DD`. */
export type Span = [string, string];

const iso = (day: Date) => `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
const local = (day: string) => new Date(`${day}T00:00:00`);
const days = (day: Date, count: number) => new Date(day.getFullYear(), day.getMonth(), day.getDate() + count);

/** The first day of the period `day` falls in, moved by `count` periods. */
export function periodStart(day: Date, unit: Unit, count = 0): Date {
  if (unit === "day") return days(day, count);
  if (unit === "week") return days(day, count * 7 - ((day.getDay() + 6) % 7)); // from Monday
  const step = { month: 1, quarter: 3, year: 12 }[unit];
  return new Date(day.getFullYear(), Math.floor(day.getMonth() / step) * step + count * step, 1);
}

/** The running period up to and including today, and the same stretch of the one before: on
 * 22 December, 1 to 22 December and 1 to 22 November. */
export function comparedPeriods(unit: Unit, now = new Date()): { current: Span; previous: Span } {
  const start = periodStart(now, unit);
  const before = periodStart(now, unit, -1);
  const passed = Math.round((days(now, 1).getTime() - start.getTime()) / 86_400_000);
  const until = days(before, passed);
  return { current: [iso(start), iso(days(now, 1))], previous: [iso(before), iso(until < start ? until : start)] };
}

/** `"12 months"`: the twelve up to the end of the running one. */
export function lastSpan(last: string, now = new Date()): Span {
  const [count, word] = last.split(" ");
  const unit = word.replace(/s$/, "") as Unit;
  return [iso(periodStart(now, unit, 1 - Number(count))), iso(periodStart(now, unit, 1))];
}

/** A day as the server compares it with a date, or with a datetime (UTC). */
export function bound(day: string, type: string): string {
  return type === "datetime" ? toServerDatetime(`${day}T00:00`) : day;
}

/** "1 – 22 Nov": what a number is compared with. */
export function spanLabel([from, until]: Span): string {
  const last = days(local(until), -1);
  const format = new Intl.DateTimeFormat(locale(), { day: "numeric", month: "short" });
  return iso(last) === from ? format.format(last) : format.formatRange(local(from), last);
}

export interface Change {
  /** By how much of the value before; `null` when that was nothing. */
  ratio: number | null;
  direction: "up" | "down" | "same";
}

export function changeOf(value: number | null, previous: number | null): Change {
  const [now, before] = [value ?? 0, previous ?? 0];
  return { ratio: before ? (now - before) / Math.abs(before) : null, direction: now > before ? "up" : now < before ? "down" : "same" };
}
